"""Servidor WebSocket da ponte (Fases 2 a 4, RF-PON-01; docs/PROTOCOLO.md v3).

Arranque, a partir da raiz do repositório::

    python3 -m ponte.servidor [--config ponte/ponte.toml]

Antes do upgrade (``process_request``, PROTOCOLO §2 e §3): IP de origem fora de
``redes_permitidas`` -> 403 (RF-CFG-05), caminho diferente de ``/ws`` -> 404,
``max_ligacoes`` ligações autenticadas ou ``max_pendentes_por_ip`` ligações
ainda sem ``bem_vindo`` vindas do mesmo IP -> 503 (RF-CFG-04, RF-ERR-02).
Depois: ``ola`` com token em 5 s (RF-CFG-04), ``eco``, ``ping``/``pong``, fecho
por inatividade (4006) e substituição da ligação do mesmo dispositivo (4005).

Fase 3 (secção 8): os frames binários são o áudio do pedido ativo, gerido por
``pedidos.py``. Depois de ``audio_fim``, o STT (motor criado por
``criar_stt``, RF-PON-10) corre numa tarefa separada, para o ciclo continuar a
ler e a responder a ``ping``. O áudio vai para um WAV temporário em ``/tmp``
(tmpfs no contentor), apagado depois do STT. Se a língua detetada não for pt
nem en, o mesmo WAV é transcrito outra vez com a língua forçada a
``[stt].lingua_alternativa``, no tempo que sobrar dos 120 s (§8.3, regra 8;
RF-PON-03). Se a ligação fechar, a tarefa é cancelada (o ``whisper-cli`` em
curso, da primeira ou da segunda passagem, é morto) e o áudio descartado
(RF-ERR-03).

Fase 4 (secção 9): depois da ``transcricao``, a pergunta vai ao opencode
noutra tarefa, na conversa do dispositivo (``conversas.py``; RF-CON-01 a
RF-CON-03), com o agente ``[opencode].agente`` e a indicação
``[lingua: xx]`` (RF-PON-06). A sessão de cada dispositivo é criada sob um
trinco, para duas ligações do mesmo dispositivo não criarem duas. O prazo é
``[opencode].tempo_limite`` (máx. 60 s, RF-ERR-04): esgotado, a ponte pede ao
opencode que pare e responde ``opencode_tempo_esgotado``. ``audio_cancelar``
e a queda da ligação também o fazem parar, sem resposta. A ponte nunca apaga
sessões no opencode. Cada pedido aceite fica numa linha do log de pedidos
(``registo_pedidos.py``; RF-PON-11).

O token e a palavra-passe nunca vão para o log (RF-CFG-08). O logger interno
do ``websockets`` fica fixo em INFO, porque em DEBUG escreveria o conteúdo dos
frames (incluindo o ``ola`` com o token).
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import http
import logging
import os
import signal
import sys
import tempfile
import time
from collections.abc import AsyncIterator, Coroutine
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from websockets.asyncio.server import Server, ServerConnection, serve
from websockets.exceptions import ConnectionClosed
from websockets.http11 import Request, Response

from . import protocolo
from .audio import analisar_energia, escrever_wav_pcm
from .config import CONFIG_POR_OMISSAO, Config, ConfigServidor, ErroConfig, carregar_config, exigir_token
from .conversas import Conversa, Conversas, formatar_pergunta
from .motores import ErroMotorDesconhecido, criar_stt
from .opencode_cliente import ClienteOpencode, ErroOpencode, ErroSessaoInexistente, ErroTempoLimite, Opencode
from .pedidos import (
    Acao, CancelarSTT, Enviar, InterromperOpencode, Pedidos, Perguntar, Registar, RegistarPedido,
    ReiniciarConversa, RepetirSTT, Transcrever,
)
from .protocolo import (
    AudioCancelar, AudioFim, AudioInicio, Codigo, ConversaReiniciar, Eco, ErroMensagem, ErroOla, Fecho, Ola, Ping,
)
from .rede import ip_permitido
from .registo_pedidos import RegistoPedidos
from .stt.base import ErroSTT, MotorSTT

log = logging.getLogger("ponte.servidor")

# Logger próprio para o websockets, preso em INFO: nunca regista frames.
_log_ws = logging.getLogger("ponte.websockets")
_log_ws.setLevel(logging.INFO)

# 1011 (RFC 6455, erro interno) não está na tabela do PROTOCOLO §7: só a rede
# de segurança de `_tratar` o usa, para falhas que não deviam acontecer.
_FECHO_ERRO_INTERNO = 1011
_FIRMWARE_MAX_LOG = 32  # caracteres do campo `firmware` escritos no log
# WAV temporário só aqui (tmpfs no contentor); nunca em disco permanente (§8.3.14).
PASTA_TMP = Path("/tmp")
# Margem do prazo do cliente HTTP sobre o prazo do pedido: quem decide o
# `opencode_tempo_esgotado` é `Pedidos.verificar_tempo`, no ciclo da ligação.
_MARGEM_OPENCODE = 0.5
_INTERVALO_MANUTENCAO = 3600.0  # s: conversas expiradas e retenção do log (1x por dia)
_MOTIVO_MAX_LOG = 300


def _ip_origem(ligacao: ServerConnection) -> str | None:
    """IP da ligação TCP (nunca de cabeçalhos HTTP, PROTOCOLO §3)."""
    try:
        endereco = ligacao.remote_address
    except Exception:  # noqa: BLE001 - transporte já fechado
        return None
    if isinstance(endereco, (tuple, list)) and endereco:
        return str(endereco[0])
    return None


@dataclass
class _NoOpencode:
    """Pergunta de um pedido em curso no opencode."""

    tarefa: asyncio.Task[None] | None = None
    sessao: str | None = None  # conhecida depois de abrir ou criar a conversa
    conversa: Conversa | None = None


@dataclass
class _Trinco:
    """Trinco de um dispositivo e quantas perguntas o estão a usar ou à espera dele."""

    trinco: asyncio.Lock = field(default_factory=asyncio.Lock)
    uso: int = 0


@dataclass
class _Contexto:
    """Estado de uma ligação autenticada."""

    ligacao: ServerConnection
    ola: Ola
    pedidos: Pedidos
    tarefas_stt: dict[int, asyncio.Task[None]] = field(default_factory=dict)
    opencode: dict[int, _NoOpencode] = field(default_factory=dict)

    @property
    def dispositivo(self) -> str:
        return self.ola.dispositivo


class ServidorPonte:
    """Servidor WebSocket do protocolo v3.

    ``config`` é a ``Config`` completa (o motor de STT vem de ``[motores].stt``,
    RF-PON-10). Aceita também só a ``ConfigServidor``, com o resto por omissão.
    ``stt``, ``opencode``, ``registo``, ``conversas``, ``pasta_tmp``,
    ``tempo_sem_blocos`` e ``tempo_stt`` servem para os testes injetarem
    motores falsos e tempos reduzidos. Sem ``registo``, o log de pedidos segue
    ``[registo]`` (desligado se ``pasta`` for ``None``).
    """

    def __init__(
        self,
        config: Config | ConfigServidor,
        token: str,
        *,
        stt: MotorSTT | None = None,
        opencode: Opencode | None = None,
        registo: RegistoPedidos | None = None,
        conversas: Conversas | None = None,
        pasta_tmp: Path = PASTA_TMP,
        tempo_sem_blocos: float = protocolo.TEMPO_SEM_BLOCOS,
        tempo_stt: float | None = None,
    ) -> None:
        if not protocolo.TOKEN_MIN_CARACTERES <= len(token) <= protocolo.TOKEN_MAX_CARACTERES:
            raise ErroConfig(
                f"token tem de ter de {protocolo.TOKEN_MIN_CARACTERES} a "
                f"{protocolo.TOKEN_MAX_CARACTERES} caracteres"
            )
        if isinstance(config, ConfigServidor):
            config = Config(servidor=config)
        self._config_completa = config
        self._config = config.servidor
        self._token = token
        self._stt: MotorSTT = stt if stt is not None else criar_stt(config)
        self._opencode: Opencode = opencode if opencode is not None else ClienteOpencode(config.opencode)
        if registo is None and config.registo.pasta is not None:
            registo = RegistoPedidos(config.registo.pasta, config.registo.dias)
        self._registo = registo
        self._conversas = conversas if conversas is not None else Conversas(config.sessao.tempo_limite)
        self._trincos: dict[str, _Trinco] = {}
        self._pasta_tmp = pasta_tmp
        self._tempo_sem_blocos = tempo_sem_blocos
        # Mensagem terminal até 120 s depois de audio_fim (§8.3, regra 9).
        self._tempo_stt = (
            tempo_stt if tempo_stt is not None
            else min(config.whispercpp.tempo_limite, protocolo.TEMPO_STT_MAX)
        )
        # Antes do upgrade (§2): pendentes (sem bem_vindo, com o IP) e autenticadas.
        self._pendentes: dict[ServerConnection, str | None] = {}
        self._autenticadas: set[ServerConnection] = set()
        self._por_dispositivo: dict[str, ServerConnection] = {}
        self._tarefas: set[asyncio.Task[Any]] = set()
        self._manutencao: asyncio.Task[None] | None = None
        self._servidor: Server | None = None

    @property
    def stt(self) -> MotorSTT:
        """Motor de STT em uso (escolhido em ``[motores].stt``)."""
        return self._stt

    @property
    def tempo_stt(self) -> float:
        """Segundos até ``stt_falhou``: min(``[whispercpp].tempo_limite``, 120)."""
        return self._tempo_stt

    @property
    def conversas(self) -> Conversas:
        return self._conversas

    # ----------------------------------------------------------- ciclo ---

    async def iniciar(self) -> None:
        cfg = self._config
        if self._registo is not None:
            await self._limpar_registo(diario=False)  # retenção no arranque (RF-PON-11)
        self._servidor = await serve(
            self._tratar,
            cfg.escuta or None,
            cfg.porta,
            process_request=self._process_request,
            max_size=protocolo.MAX_FRAME_TEXTO,  # acima disso: 1009 (PROTOCOLO §2)
            compression=None,  # o max_size aplica-se aos bytes recebidos, sem descompressão
            ping_interval=None,  # keepalive em JSON, iniciado pelo dispositivo (§6)
            server_header=None,  # não divulgar versões
            logger=_log_ws,
        )
        self._manutencao = asyncio.create_task(self._manter(), name="manutencao")
        oc = self._config_completa.opencode
        if not oc.palavra_passe:
            # RF-CFG-06: o opencode serve tem de ter palavra-passe; sem ela a
            # ponte não envia autenticação e um opencode protegido dá 401.
            log.warning("opencode: sem palavra-passe (define OPENCODE_SERVER_PASSWORD no ponte/.env); "
                        "um opencode protegido vai responder 401 e os pedidos dão opencode_falhou")
        log.info(
            "à escuta em %s:%d%s (redes permitidas: %s; máx. %d ligações autenticadas e %d pendentes por IP)",
            cfg.escuta or "*", self.porta, cfg.caminho,
            ", ".join(str(r) for r in cfg.redes_permitidas), cfg.max_ligacoes, cfg.max_pendentes_por_ip,
        )
        log.info(
            "opencode: %s, agente=%s, tempo limite %g s; conversas expiram em %g s; log de pedidos: %s",
            oc.url, oc.agente, min(oc.tempo_limite, protocolo.TEMPO_OPENCODE_MAX),
            self._conversas.tempo_limite, self._registo.pasta if self._registo else "desligado",
        )

    @property
    def porta(self) -> int:
        """Porta efetiva (útil com ``porta = 0`` nos testes)."""
        if self._servidor is None or not self._servidor.sockets:
            return self._config.porta
        return int(self._servidor.sockets[0].getsockname()[1])

    async def parar(self) -> None:
        """Fecha as ligações com 1001 (ponte a encerrar) e o socket."""
        if self._servidor is None:
            return
        if self._manutencao is not None:
            self._manutencao.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._manutencao
            self._manutencao = None
        self._servidor.close(close_connections=True, code=Fecho.A_ENCERRAR)
        await self._servidor.wait_closed()
        self._servidor = None
        # Fechos 4005 e pedidos de interrupção ao opencode (no máx. 2 s cada).
        while self._tarefas:
            for t in list(self._tarefas):
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await t

    def _em_fundo(self, coro: Coroutine[Any, Any, Any], nome: str) -> None:
        tarefa = asyncio.create_task(coro, name=nome)
        self._tarefas.add(tarefa)
        tarefa.add_done_callback(self._tarefas.discard)

    async def _manter(self) -> None:
        """Esquece as conversas expiradas e aplica a retenção do log uma vez por dia."""
        while True:
            await asyncio.sleep(_INTERVALO_MANUTENCAO)
            n = self._conversas.limpar()
            if n:
                log.info("%d conversa(s) expirada(s) esquecida(s)", n)
            self._limpar_trincos()
            if self._registo is not None:
                await self._limpar_registo(diario=True)

    async def _limpar_registo(self, *, diario: bool) -> None:
        assert self._registo is not None
        funcao = self._registo.limpar_se_mudou_o_dia if diario else self._registo.limpar
        try:
            await asyncio.to_thread(funcao)
        except OSError as e:
            log.warning("registo de pedidos: não consegui aplicar a retenção (%s)", type(e).__name__)

    # --------------------------------------------------- antes do upgrade ---

    def _process_request(self, ligacao: ServerConnection, pedido: Request) -> Response | None:
        cfg = self._config
        ip = _ip_origem(ligacao)
        if not ip_permitido(ip, cfg.redes_permitidas):
            log.warning(
                "ligação recusada (403, fora de redes_permitidas): ip=%s hora=%s",
                ip, datetime.now().astimezone().isoformat(timespec="seconds"),
            )
            return ligacao.respond(http.HTTPStatus.FORBIDDEN, "Proibido\n")

        if pedido.path.split("?", 1)[0] != cfg.caminho:
            log.info("pedido recusado (404, caminho errado): ip=%s", ip)
            return ligacao.respond(http.HTTPStatus.NOT_FOUND, "Não encontrado\n")

        # §2: só as autenticadas contam para max_ligacoes; as pendentes contam
        # por IP, para um cliente sem token não bloquear a placa (RF-ERR-02).
        if len(self._autenticadas) >= cfg.max_ligacoes:
            log.warning("ligação recusada (503, %d ligações autenticadas): ip=%s", len(self._autenticadas), ip)
            return ligacao.respond(http.HTTPStatus.SERVICE_UNAVAILABLE, "Demasiadas ligações\n")
        pendentes_ip = sum(1 for outro in self._pendentes.values() if outro == ip)
        if pendentes_ip >= cfg.max_pendentes_por_ip:
            log.warning("ligação recusada (503, %d ligações sem autenticação deste IP): ip=%s", pendentes_ip, ip)
            return ligacao.respond(http.HTTPStatus.SERVICE_UNAVAILABLE, "Demasiadas ligações\n")

        # Pendente desde o pedido HTTP até bem_vindo ou ao fecho da ligação TCP.
        self._pendentes[ligacao] = ip
        ligacao.connection_lost_waiter.add_done_callback(lambda _f: self._esquecer_ligacao(ligacao))
        return None

    def _esquecer_ligacao(self, ligacao: ServerConnection) -> None:
        self._pendentes.pop(ligacao, None)
        self._autenticadas.discard(ligacao)

    # --------------------------------------------------- depois do upgrade ---

    async def _tratar(self, ligacao: ServerConnection) -> None:
        ip = _ip_origem(ligacao)
        try:
            await self._sessao(ligacao, ip)
        except Exception as e:  # noqa: BLE001 - rede de segurança
            # Só o tipo da exceção: a mensagem pode conter o conteúdo dos
            # frames ou o token (RF-CFG-08).
            log.error("erro interno ao tratar a ligação (%s): ip=%s; a fechar (1011)", type(e).__name__, ip)
            with contextlib.suppress(Exception):
                await ligacao.close(_FECHO_ERRO_INTERNO, "erro interno")
        finally:
            self._esquecer_ligacao(ligacao)

    async def _sessao(self, ligacao: ServerConnection, ip: str | None) -> None:
        ola = await self._autenticar(ligacao, ip)
        if ola is None:
            return
        self._registar(ola.dispositivo, ligacao)
        try:
            await self._ciclo(ligacao, ola, ip)
        finally:
            if self._por_dispositivo.get(ola.dispositivo) is ligacao:
                del self._por_dispositivo[ola.dispositivo]

    async def _autenticar(self, ligacao: ServerConnection, ip: str | None) -> Ola | None:
        try:
            frame = await asyncio.wait_for(ligacao.recv(), self._config.tempo_ola)
        except TimeoutError:
            log.info("ola não chegou a tempo: ip=%s", ip)
            await self._recusar(ligacao, Codigo.NAO_AUTENTICADO, Fecho.OLA_TEMPO_ESGOTADO, "ola não chegou a tempo")
            return None
        except ConnectionClosed:
            return None

        try:
            ola = protocolo.ola_de_frame(frame, self._token)
        except ErroOla as e:
            # e.mensagem nunca contém o token.
            log.warning("autenticação recusada (%d %s): ip=%s", e.fecho, e.codigo, ip)
            await self._recusar(ligacao, e.codigo, e.fecho, e.mensagem)
            return None

        try:
            await ligacao.send(protocolo.msg_bem_vindo())
        except ConnectionClosed:
            return None
        # Deixa de ser pendente e passa a contar para max_ligacoes (§2).
        if ligacao in self._pendentes:
            del self._pendentes[ligacao]
            self._autenticadas.add(ligacao)
        # firmware não tem formato no protocolo: vai com %r (escapa quebras de
        # linha e caracteres de controlo) e truncado, para não injetar linhas.
        firmware = None if ola.firmware is None else ola.firmware[:_FIRMWARE_MAX_LOG]
        log.info("ligação autenticada: dispositivo=%s firmware=%r ip=%s", ola.dispositivo, firmware, ip)
        return ola

    async def _recusar(self, ligacao: ServerConnection, codigo: Codigo, fecho: Fecho, mensagem: str) -> None:
        """Envia ``erro`` e fecha (4001 a 4004, PROTOCOLO §7)."""
        with contextlib.suppress(ConnectionClosed):
            await ligacao.send(protocolo.msg_erro(codigo, mensagem))
        await ligacao.close(fecho, codigo.value)

    def _registar(self, dispositivo: str, ligacao: ServerConnection) -> None:
        """Nova ligação do mesmo dispositivo fecha a anterior com 4005."""
        antiga = self._por_dispositivo.get(dispositivo)
        self._por_dispositivo[dispositivo] = ligacao
        if antiga is not None and antiga is not ligacao:
            log.info("dispositivo=%s religou; a ligação anterior é fechada (4005)", dispositivo)
            self._em_fundo(antiga.close(Fecho.SUBSTITUIDA, "substituida"), f"4005-{dispositivo}")

    async def _ciclo(self, ligacao: ServerConnection, ola: Ola, ip: str | None) -> None:
        opcoes = self._config_completa.stt_opcoes
        ctx = _Contexto(ligacao, ola, Pedidos(
            relogio=time.monotonic,
            energia_minima=opcoes.energia_minima,
            blocos_minimos=opcoes.blocos_minimos,
            tempo_sem_blocos=self._tempo_sem_blocos,
            lingua_alternativa=opcoes.lingua_alternativa,
            tempo_opencode=self._config_completa.opencode.tempo_limite,
            dispositivo=ola.dispositivo,
        ))
        try:
            await self._ciclo_mensagens(ctx, ip)
        finally:
            # Ligação fechada (qualquer código): descarta o pedido, mata o STT e
            # pede ao opencode que pare, sem enviar nada; a conversa mantém-se
            # (RF-ERR-03, §8.3.11). Só depois de as tarefas terminarem (WAV
            # apagado) é que a sessão acaba.
            await self._executar(ctx, ctx.pedidos.fechar())
            pendentes = [*ctx.tarefas_stt.values(), *(n.tarefa for n in ctx.opencode.values() if n.tarefa)]
            for tarefa in pendentes:
                tarefa.cancel()  # o whisper-cli é morto no finally do motor
            for tarefa in pendentes:
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await tarefa

    async def _ciclo_mensagens(self, ctx: _Contexto, ip: str | None) -> None:
        ultima_mensagem = time.monotonic()
        while True:
            # Espera até à inatividade (4006) ou ao prazo do pedido (gravação
            # ou opencode), o que vier primeiro. Os blocos de áudio também
            # contam como mensagens para a inatividade (§6).
            limite_inativo = ultima_mensagem + self._config.tempo_inativo
            prazo = ctx.pedidos.prazo()
            limite = limite_inativo if prazo is None else min(limite_inativo, prazo)
            try:
                frame = await asyncio.wait_for(ctx.ligacao.recv(), max(0.0, limite - time.monotonic()))
            except TimeoutError:
                if time.monotonic() >= limite_inativo:
                    log.info("dispositivo=%s inativo; a fechar (4006)", ctx.dispositivo)
                    await ctx.ligacao.close(Fecho.INATIVIDADE, "inatividade")
                    return
                if not await self._executar(ctx, ctx.pedidos.verificar_tempo()):
                    return
                continue
            except ConnectionClosed as e:
                codigo = e.sent.code if e.sent is not None else (e.rcvd.code if e.rcvd is not None else None)
                log.info("dispositivo=%s desligou (código %s): ip=%s", ctx.dispositivo, codigo, ip)
                return
            ultima_mensagem = time.monotonic()
            if not await self._executar(ctx, self._acoes_do_frame(frame, ctx.pedidos)):
                return

    def _acoes_do_frame(self, frame: str | bytes, pedidos: Pedidos) -> list[Acao]:
        """Traduz um frame recebido depois da autenticação em ações."""
        if isinstance(frame, bytes):
            return pedidos.bloco(frame)  # áudio do pedido ativo, ou descartado (§2)
        try:
            m = protocolo.ler_mensagem(frame)
        except ErroMensagem as e:
            return [Enviar(protocolo.msg_erro(e.codigo, e.mensagem, e.id))]
        if isinstance(m, Ping):
            return [Enviar(protocolo.msg_pong(m.id))]
        if isinstance(m, Eco):
            return [Enviar(protocolo.msg_eco(m.texto, m.id))]
        if isinstance(m, AudioInicio):
            return pedidos.inicio(m)
        if isinstance(m, AudioFim):
            return pedidos.fim(m)
        if isinstance(m, AudioCancelar):
            return pedidos.cancelar(m)
        if isinstance(m, ConversaReiniciar):
            return pedidos.reiniciar_conversa(m)
        raise AssertionError(f"mensagem sem tratamento: {type(m).__name__}")

    async def _executar(self, ctx: _Contexto, acoes: list[Acao]) -> bool:
        """Executa as ações pela ordem. Devolve ``False`` se a ligação fechou.

        Depois de um envio falhar, as ações seguintes que não enviam nada
        (log, log de pedidos, interrupções) continuam a correr.
        """
        aberta = True
        for a in acoes:
            if isinstance(a, Registar):
                log.info("dispositivo=%s %s", ctx.dispositivo, a.mensagem)
            elif isinstance(a, Enviar):
                if not aberta:
                    continue
                try:
                    await ctx.ligacao.send(a.texto)
                except ConnectionClosed:
                    aberta = False
            elif isinstance(a, Transcrever):
                tarefa = asyncio.create_task(
                    self._transcrever(ctx, a.pedido, a.pcm), name=f"stt-{ctx.dispositivo}-{a.pedido}",
                )
                ctx.tarefas_stt[a.pedido] = tarefa
                tarefa.add_done_callback(
                    lambda t, n=a.pedido: ctx.tarefas_stt.pop(n, None) if ctx.tarefas_stt.get(n) is t else None
                )
            elif isinstance(a, RepetirSTT):
                pass  # tratada em _transcrever, que ainda tem o WAV
            elif isinstance(a, CancelarSTT):
                tarefa = ctx.tarefas_stt.get(a.pedido)
                if tarefa is not None:
                    tarefa.cancel()  # o finally da tarefa mata o processo e apaga o WAV
            elif isinstance(a, Perguntar):
                no = _NoOpencode()
                ctx.opencode[a.pedido] = no
                no.tarefa = asyncio.create_task(
                    self._perguntar(ctx, a, no), name=f"opencode-{ctx.dispositivo}-{a.pedido}",
                )
                no.tarefa.add_done_callback(
                    lambda _t, n=a.pedido, x=no: ctx.opencode.pop(n, None) if ctx.opencode.get(n) is x else None
                )
            elif isinstance(a, InterromperOpencode):
                self._interromper(ctx, a)
            elif isinstance(a, ReiniciarConversa):
                havia = self._conversas.reiniciar(ctx.dispositivo)
                self._limpar_trincos(ctx.dispositivo)
                log.info("dispositivo=%s conversa esquecida na ponte (%s; a sessão fica no opencode)",
                         ctx.dispositivo, "havia uma" if havia else "não havia")
            elif isinstance(a, RegistarPedido):
                if self._registo is not None:
                    await self._registo.registar(a.registo)
        return aberta

    # ---------------------------------------------------------------- STT ---

    async def _transcrever(self, ctx: _Contexto, pedido: int, pcm: bytes) -> None:
        """STT de um pedido, numa tarefa à parte do ciclo da ligação.

        Termina com ``transcricao`` (seguida da pergunta ao opencode),
        ``nao_percebi`` ou ``stt_falhou``, a menos que seja cancelada (ligação
        fechada ou ``audio_cancelar``): nesse caso não envia nada. Se houver
        segunda passagem (§8.3, regra 8), usa o mesmo WAV e o tempo que sobrar
        de ``tempo_stt``. O WAV é apagado em qualquer caso, só no fim.
        """
        pedidos = ctx.pedidos
        # Filtro de energia antes do STT (RF-PON-05, §8.3 regra 7): ~0,1 s no
        # pior caso para 30 s de áudio, por isso noutra thread.
        try:
            energia = await asyncio.to_thread(analisar_energia, pcm, pedidos.blocos_minimos)
        except Exception as e:  # noqa: BLE001 - o pedido tem de terminar na mesma
            await self._executar(ctx, pedidos.falhou(
                pedido, f"erro inesperado na análise de energia ({type(e).__name__})"))
            return
        chamar_stt, acoes_energia = pedidos.filtrar_energia(pedido, energia)
        await self._executar(ctx, acoes_energia)
        if not chamar_stt:
            return

        caminho: Path | None = None
        escrita: asyncio.Future[None] | None = None
        acoes: list[Acao]
        try:
            try:
                fd, nome = tempfile.mkstemp(prefix="ponte-pedido-", suffix=".wav", dir=self._pasta_tmp)
                os.close(fd)
                caminho = Path(nome)
                # Até ~1 MB: escrito noutra thread para não parar o ciclo asyncio.
                # O shield deixa a escrita acabar mesmo se a tarefa for
                # cancelada; o finally apaga o WAV quando ela acabar.
                escrita = asyncio.ensure_future(asyncio.to_thread(escrever_wav_pcm, pcm, caminho))
                del pcm
                await asyncio.shield(escrita)
                ciclo = asyncio.get_running_loop()
                limite = ciclo.time() + self._tempo_stt  # partilhado pelas duas passagens
                t = await asyncio.wait_for(self._stt.transcrever(caminho), self._tempo_stt)
                acoes = pedidos.concluir(pedido, t)
                repetir = next((a for a in acoes if isinstance(a, RepetirSTT)), None)
                if repetir is not None:
                    await self._executar(ctx, acoes)  # só a linha de log
                    restante = limite - ciclo.time()
                    if restante <= 0:
                        raise TimeoutError
                    t = await asyncio.wait_for(
                        self._stt.transcrever(caminho, lingua=repetir.lingua), restante)
                    acoes = pedidos.concluir(pedido, t, forcada=repetir.lingua)
            except TimeoutError:
                acoes = pedidos.falhou(pedido, f"excedeu {self._tempo_stt:g} s")
            except ErroSTT as e:
                # A mensagem do motor (caminhos, stderr do whisper-cli) só vai para o log.
                acoes = pedidos.falhou(pedido, str(e)[:300])
            except Exception as e:  # noqa: BLE001 - o pedido tem de terminar na mesma
                acoes = pedidos.falhou(pedido, f"erro inesperado ({type(e).__name__})")
        finally:
            if caminho is not None:
                _apagar(caminho)
                if escrita is not None and not escrita.done():
                    escrita.add_done_callback(lambda _f, c=caminho: _apagar(c))
        try:
            await self._executar(ctx, acoes)
        except Exception as e:  # noqa: BLE001 - a mensagem terminal tem de sair
            # Só o tipo: a mensagem pode conter o texto transcrito.
            log.error(
                "dispositivo=%s pedido %d: erro inesperado ao enviar o resultado (%s); a enviar stt_falhou",
                ctx.dispositivo, pedido, type(e).__name__,
            )
            pedidos.falhou(pedido, type(e).__name__)  # liberta o pedido, se ainda estiver ativo
            with contextlib.suppress(ConnectionClosed):
                await ctx.ligacao.send(protocolo.msg_erro(Codigo.STT_FALHOU, "a transcrição falhou", pedido=pedido))

    # ----------------------------------------------------------- opencode ---

    @contextlib.asynccontextmanager
    async def _trinco(self, dispositivo: str) -> AsyncIterator[None]:
        """Trinco por dispositivo (cria a sessão uma só vez); apagado quando
        ninguém o usa e o dispositivo já não tem conversa."""
        t = self._trincos.setdefault(dispositivo, _Trinco())
        t.uso += 1
        try:
            async with t.trinco:
                yield
        finally:
            t.uso -= 1
            self._limpar_trincos(dispositivo)

    def _limpar_trincos(self, dispositivo: str | None = None) -> None:
        nomes = [dispositivo] if dispositivo is not None else list(self._trincos)
        for d in nomes:
            t = self._trincos.get(d)
            if t is not None and t.uso == 0 and self._conversas.atual(d) is None:
                del self._trincos[d]

    async def _perguntar(self, ctx: _Contexto, p: Perguntar, no: _NoOpencode) -> None:
        """Pergunta ao opencode na conversa do dispositivo (§9; RF-PON-06, RF-CON-01).

        Termina com ``resposta``, ``opencode_falhou`` ou ``opencode_tempo_esgotado``,
        a menos que seja cancelada (``InterromperOpencode``): nesse caso não
        envia nada. Enquanto corre, é a dona da sessão (``Conversa.dono``).
        """
        try:
            acoes = await self._obter_resposta(ctx, p, no)
            await self._executar(ctx, acoes)  # pode pedir ao opencode que pare (ainda é a dona)
        finally:
            if no.conversa is not None and no.conversa.dono is no:
                no.conversa.dono = None
            self._limpar_trincos(ctx.dispositivo)

    async def _obter_resposta(self, ctx: _Contexto, p: Perguntar, no: _NoOpencode) -> list[Acao]:
        dispositivo = ctx.dispositivo
        # O prazo do pedido (tempo_opencode depois da `transcricao`) é imposto
        # aqui: o ciclo da ligação pode estar parado num recv() começado antes
        # de o pedido passar a esperar pelo opencode. O cliente HTTP recebe um
        # prazo um pouco maior, para ser sempre este a decidir.
        limite = ctx.pedidos.prazo()
        restante = ctx.pedidos.tempo_opencode if limite is None else max(0.0, limite - time.monotonic())
        prazo = asyncio.get_running_loop().time() + restante + _MARGEM_OPENCODE
        conversa: Conversa | None = None
        try:
            async with asyncio.timeout(restante):
                # O trinco impede que duas ligações do mesmo dispositivo criem
                # duas sessões para a mesma conversa.
                async with self._trinco(dispositivo):
                    conversa = self._conversas.abrir(dispositivo)
                    nova = conversa.sessao is None
                    if nova:
                        conversa.sessao = await self._opencode.criar_sessao(
                            f"ponte de voz {dispositivo}", prazo=prazo)
                        log.info("dispositivo=%s pedido %d: conversa nova no opencode", dispositivo, p.pedido)
                    no.sessao = conversa.sessao
                    # Esta pergunta passa a ser a dona da sessão: só ela a pode
                    # parar (uma ligação antiga, 4005, não para a da nova).
                    no.conversa, conversa.dono = conversa, no
                texto = await self._opencode.enviar_mensagem(
                    conversa.sessao, formatar_pergunta(p.texto, p.lingua),
                    prazo=prazo, conhecidas=() if nova else None,
                )
                return ctx.pedidos.responder(p.pedido, texto)
        except (TimeoutError, ErroTempoLimite):
            return ctx.pedidos.opencode_tempo_esgotado(p.pedido)
        except ErroSessaoInexistente as e:
            # A sessão deixou de existir no opencode (404): esquece a conversa
            # na ponte, para o pedido seguinte criar outra.
            if conversa is not None and self._conversas.esquecer(conversa):
                log.warning("dispositivo=%s: a sessão da conversa já não existe no opencode; "
                            "conversa esquecida, o pedido seguinte começa outra", dispositivo)
            return ctx.pedidos.opencode_falhou(p.pedido, str(e)[:_MOTIVO_MAX_LOG])
        except ErroOpencode as e:
            # Mensagem do cliente: nunca tem a palavra-passe nem o corpo da resposta (RF-CFG-08).
            return ctx.pedidos.opencode_falhou(p.pedido, str(e)[:_MOTIVO_MAX_LOG])
        except Exception as e:  # noqa: BLE001 - o pedido tem de terminar na mesma
            return ctx.pedidos.opencode_falhou(p.pedido, f"erro inesperado ({type(e).__name__})")
        finally:
            if conversa is not None:
                self._conversas.fechar(conversa, chegou=conversa.sessao is not None)

    def _interromper(self, ctx: _Contexto, a: InterromperOpencode) -> None:
        """Para a pergunta do pedido: cancela a tarefa e, se a sessão já é
        conhecida, pede ao opencode que pare (``POST .../interrupt``, em
        fundo, no máx. 2 s). Nunca apaga a sessão (§9.1)."""
        no = ctx.opencode.get(a.pedido)
        if no is None:
            return
        if no.tarefa is not None and no.tarefa is not asyncio.current_task():
            no.tarefa.cancel()
        if no.sessao is None:
            return
        if no.conversa is not None and no.conversa.dono is not no:
            # Outra pergunta (p. ex. da ligação nova, depois de um 4005) já usa
            # esta sessão: parar a sessão pararia essa pergunta (RF-CON-01).
            log.info("dispositivo=%s pedido %d: a sessão já tem outra pergunta; sem interrupção (%s)",
                     ctx.dispositivo, a.pedido, a.motivo)
            return
        log.info("dispositivo=%s pedido %d: a pedir ao opencode que pare (%s)",
                 ctx.dispositivo, a.pedido, a.motivo)
        self._em_fundo(self._opencode.interromper(no.sessao), f"interromper-{ctx.dispositivo}-{a.pedido}")


def _apagar(caminho: Path) -> None:
    with contextlib.suppress(OSError):
        caminho.unlink(missing_ok=True)


async def correr(config: Config, token: str) -> None:
    """Corre até SIGINT/SIGTERM; depois retira o mDNS e fecha com 1001."""
    servidor = ServidorPonte(config, token)
    log.info("motor de STT: %s (%s)", config.stt, type(servidor.stt).__name__)
    await servidor.iniciar()

    anunciante = None
    if config.servidor.anunciar_mdns:
        from .anuncio import Anunciante  # zeroconf só é importado se for preciso

        anunciante = Anunciante(config.servidor)
        await anunciante.iniciar()

    parar = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sinal in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError):
            loop.add_signal_handler(sinal, parar.set)
    try:
        await parar.wait()
    finally:
        log.info("a encerrar")
        if anunciante is not None:
            await anunciante.parar()
        await servidor.parar()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python3 -m ponte.servidor", description=__doc__.splitlines()[0])
    ap.add_argument("--config", type=Path, default=CONFIG_POR_OMISSAO, help="ficheiro ponte.toml")
    a = ap.parse_args(argv)

    try:
        config = carregar_config(a.config)
        token = exigir_token(config)
        criar_stt(config)  # falha já se [motores].stt for desconhecido (RF-PON-10)
    except (ErroConfig, ErroMotorDesconhecido) as e:
        print(f"erro: {e}", file=sys.stderr)
        return 2

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        asyncio.run(correr(config, token))
    except OSError as e:  # porta ocupada, endereço inválido...
        print(f"erro: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
