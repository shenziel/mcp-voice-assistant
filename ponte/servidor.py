"""Servidor WebSocket da ponte (Fases 2 e 3, RF-PON-01; docs/PROTOCOLO.md v2).

Arranque, a partir da raiz do repositório::

    python3 -m ponte.servidor [--config ponte/ponte.toml]

Antes do upgrade (``process_request``): IP de origem fora de
``redes_permitidas`` -> 403 (RF-CFG-05), caminho diferente de ``/ws`` -> 404,
demasiadas ligações -> 503. Depois: ``ola`` com token em 5 s (RF-CFG-04),
``eco``, ``ping``/``pong``, fecho por inatividade (4006) e substituição da
ligação do mesmo dispositivo (4005).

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

O token nunca vai para o log (RF-CFG-08). O logger interno do ``websockets``
fica fixo em INFO, porque em DEBUG escreveria o conteúdo dos frames (incluindo
o ``ola`` com o token).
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
from datetime import datetime
from pathlib import Path

from websockets.asyncio.server import Server, ServerConnection, serve
from websockets.exceptions import ConnectionClosed
from websockets.http11 import Request, Response

from . import protocolo
from .audio import analisar_energia, escrever_wav_pcm
from .config import CONFIG_POR_OMISSAO, Config, ConfigServidor, ErroConfig, carregar_config, exigir_token
from .motores import ErroMotorDesconhecido, criar_stt
from .pedidos import Acao, CancelarSTT, Enviar, Pedidos, Registar, RepetirSTT, Transcrever
from .protocolo import AudioCancelar, AudioFim, AudioInicio, Codigo, Eco, ErroMensagem, ErroOla, Fecho, Ola, Ping
from .rede import ip_permitido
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


def _ip_origem(ligacao: ServerConnection) -> str | None:
    """IP da ligação TCP (nunca de cabeçalhos HTTP, PROTOCOLO §3)."""
    try:
        endereco = ligacao.remote_address
    except Exception:  # noqa: BLE001 - transporte já fechado
        return None
    if isinstance(endereco, (tuple, list)) and endereco:
        return str(endereco[0])
    return None


class ServidorPonte:
    """Servidor WebSocket do protocolo v2.

    ``config`` é a ``Config`` completa (o motor de STT vem de ``[motores].stt``,
    RF-PON-10). Aceita também só a ``ConfigServidor``, com o resto por omissão.
    ``stt``, ``pasta_tmp``, ``tempo_sem_blocos`` e ``tempo_stt`` servem para
    os testes injetarem motores falsos e tempos reduzidos.
    """

    def __init__(
        self,
        config: Config | ConfigServidor,
        token: str,
        *,
        stt: MotorSTT | None = None,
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
        self._pasta_tmp = pasta_tmp
        self._tempo_sem_blocos = tempo_sem_blocos
        # Mensagem terminal até 120 s depois de audio_fim (§8.3, regra 9).
        self._tempo_stt = (
            tempo_stt if tempo_stt is not None
            else min(config.whispercpp.tempo_limite, protocolo.TEMPO_STT_MAX)
        )
        self._admitidas: set[ServerConnection] = set()
        self._por_dispositivo: dict[str, ServerConnection] = {}
        self._tarefas: set[asyncio.Task[None]] = set()
        self._servidor: Server | None = None

    @property
    def stt(self) -> MotorSTT:
        """Motor de STT em uso (escolhido em ``[motores].stt``)."""
        return self._stt

    @property
    def tempo_stt(self) -> float:
        """Segundos até ``stt_falhou``: min(``[whispercpp].tempo_limite``, 120)."""
        return self._tempo_stt

    # ----------------------------------------------------------- ciclo ---

    async def iniciar(self) -> None:
        cfg = self._config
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
        log.info(
            "à escuta em %s:%d%s (redes permitidas: %s; máx. %d ligações)",
            cfg.escuta or "*", self.porta, cfg.caminho,
            ", ".join(str(r) for r in cfg.redes_permitidas), cfg.max_ligacoes,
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
        self._servidor.close(close_connections=True, code=Fecho.A_ENCERRAR)
        await self._servidor.wait_closed()
        self._servidor = None
        for t in list(self._tarefas):
            with contextlib.suppress(asyncio.CancelledError):
                await t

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

        if len(self._admitidas) >= cfg.max_ligacoes:
            log.warning("ligação recusada (503, %d ligações abertas): ip=%s", len(self._admitidas), ip)
            return ligacao.respond(http.HTTPStatus.SERVICE_UNAVAILABLE, "Demasiadas ligações\n")

        # Conta desde a admissão até a ligação TCP fechar (com ou sem upgrade).
        self._admitidas.add(ligacao)
        ligacao.connection_lost_waiter.add_done_callback(lambda _f: self._admitidas.discard(ligacao))
        return None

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
            tarefa = asyncio.create_task(antiga.close(Fecho.SUBSTITUIDA, "substituida"))
            self._tarefas.add(tarefa)
            tarefa.add_done_callback(self._tarefas.discard)

    async def _ciclo(self, ligacao: ServerConnection, ola: Ola, ip: str | None) -> None:
        pedidos = Pedidos(
            relogio=time.monotonic,
            energia_minima=self._config_completa.stt_opcoes.energia_minima,
            blocos_minimos=self._config_completa.stt_opcoes.blocos_minimos,
            tempo_sem_blocos=self._tempo_sem_blocos,
            lingua_alternativa=self._config_completa.stt_opcoes.lingua_alternativa,
        )
        tarefas_stt: dict[int, asyncio.Task[None]] = {}
        try:
            await self._ciclo_mensagens(ligacao, ola, ip, pedidos, tarefas_stt)
        finally:
            # Ligação fechada (qualquer código): descarta o pedido e mata o STT,
            # sem enviar nada (RF-ERR-03, §8.3.11). Só depois de as tarefas
            # terminarem (WAV apagado) é que a sessão acaba.
            self._registar_acoes(ola, pedidos.fechar())
            pendentes = list(tarefas_stt.values())
            for tarefa in pendentes:
                tarefa.cancel()  # o whisper-cli é morto no finally do motor
            for tarefa in pendentes:
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await tarefa

    async def _ciclo_mensagens(
        self, ligacao: ServerConnection, ola: Ola, ip: str | None,
        pedidos: Pedidos, tarefas_stt: dict[int, asyncio.Task[None]],
    ) -> None:
        ultima_mensagem = time.monotonic()
        while True:
            # Espera até à inatividade (4006) ou ao fim do prazo da gravação,
            # o que vier primeiro. Os blocos de áudio também contam como
            # mensagens para a inatividade (§6).
            limite_inativo = ultima_mensagem + self._config.tempo_inativo
            prazo = pedidos.prazo()
            limite = limite_inativo if prazo is None else min(limite_inativo, prazo)
            try:
                frame = await asyncio.wait_for(ligacao.recv(), max(0.0, limite - time.monotonic()))
            except TimeoutError:
                if time.monotonic() >= limite_inativo:
                    log.info("dispositivo=%s inativo; a fechar (4006)", ola.dispositivo)
                    await ligacao.close(Fecho.INATIVIDADE, "inatividade")
                    return
                if not await self._executar(ligacao, ola, pedidos, tarefas_stt, pedidos.verificar_tempo()):
                    return
                continue
            except ConnectionClosed as e:
                codigo = e.sent.code if e.sent is not None else (e.rcvd.code if e.rcvd is not None else None)
                log.info("dispositivo=%s desligou (código %s): ip=%s", ola.dispositivo, codigo, ip)
                return
            ultima_mensagem = time.monotonic()
            acoes = self._acoes_do_frame(frame, pedidos)
            if not await self._executar(ligacao, ola, pedidos, tarefas_stt, acoes):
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
        raise AssertionError(f"mensagem sem tratamento: {type(m).__name__}")

    def _registar_acoes(self, ola: Ola, acoes: list[Acao]) -> None:
        for a in acoes:
            if isinstance(a, Registar):
                log.info("dispositivo=%s %s", ola.dispositivo, a.mensagem)

    async def _executar(
        self, ligacao: ServerConnection, ola: Ola, pedidos: Pedidos,
        tarefas_stt: dict[int, asyncio.Task[None]], acoes: list[Acao],
    ) -> bool:
        """Executa as ações pela ordem. Devolve ``False`` se a ligação fechou."""
        for a in acoes:
            if isinstance(a, Registar):
                log.info("dispositivo=%s %s", ola.dispositivo, a.mensagem)
            elif isinstance(a, Enviar):
                try:
                    await ligacao.send(a.texto)
                except ConnectionClosed:
                    return False
            elif isinstance(a, Transcrever):
                tarefa = asyncio.create_task(
                    self._transcrever(ligacao, ola, pedidos, a.pedido, a.pcm),
                    name=f"stt-{ola.dispositivo}-{a.pedido}",
                )
                tarefas_stt[a.pedido] = tarefa
                tarefa.add_done_callback(
                    lambda t, n=a.pedido: tarefas_stt.pop(n, None) if tarefas_stt.get(n) is t else None
                )
            elif isinstance(a, RepetirSTT):
                pass  # tratada em _transcrever, que ainda tem o WAV
            elif isinstance(a, CancelarSTT):
                tarefa = tarefas_stt.get(a.pedido)
                if tarefa is not None:
                    tarefa.cancel()  # o finally da tarefa mata o processo e apaga o WAV
        return True

    async def _transcrever(
        self, ligacao: ServerConnection, ola: Ola, pedidos: Pedidos, pedido: int, pcm: bytes,
    ) -> None:
        """STT de um pedido, numa tarefa à parte do ciclo da ligação.

        Termina sempre com exatamente uma mensagem terminal (``transcricao``,
        ``nao_percebi`` ou ``stt_falhou``), a menos que seja cancelada (ligação
        fechada ou ``audio_cancelar``): nesse caso não envia nada. Se houver
        segunda passagem (§8.3, regra 8), usa o mesmo WAV e o tempo que sobrar
        de ``tempo_stt``. O WAV é apagado em qualquer caso, só no fim.
        """
        # Filtro de energia antes do STT (RF-PON-05, §8.3 regra 7): ~0,1 s no
        # pior caso para 30 s de áudio, por isso noutra thread.
        try:
            energia = await asyncio.to_thread(analisar_energia, pcm, pedidos.blocos_minimos)
        except Exception as e:  # noqa: BLE001 - o pedido tem de terminar na mesma
            await self._executar(ligacao, ola, pedidos, {}, pedidos.falhou(
                pedido, f"erro inesperado na análise de energia ({type(e).__name__})"))
            return
        chamar_stt, acoes_energia = pedidos.filtrar_energia(pedido, energia)
        await self._executar(ligacao, ola, pedidos, {}, acoes_energia)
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
                    await self._executar(ligacao, ola, pedidos, {}, acoes)  # só a linha de log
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
            await self._executar(ligacao, ola, pedidos, {}, acoes)
        except Exception as e:  # noqa: BLE001 - a mensagem terminal tem de sair
            # Só o tipo: a mensagem pode conter o texto transcrito.
            log.error(
                "dispositivo=%s pedido %d: erro inesperado ao enviar o resultado (%s); a enviar stt_falhou",
                ola.dispositivo, pedido, type(e).__name__,
            )
            pedidos.falhou(pedido, type(e).__name__)  # liberta o pedido, se ainda estiver ativo
            with contextlib.suppress(ConnectionClosed):
                await ligacao.send(protocolo.msg_erro(Codigo.STT_FALHOU, "a transcrição falhou", pedido=pedido))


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
