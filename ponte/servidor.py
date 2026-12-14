"""Servidor WebSocket da ponte (Fase 2, RF-PON-01; docs/PROTOCOLO.md v1).

Arranque, a partir da raiz do repositório::

    python3 -m ponte.servidor [--config ponte/ponte.toml]

Antes do upgrade (``process_request``): IP de origem fora de
``redes_permitidas`` -> 403 (RF-CFG-05), caminho diferente de ``/ws`` -> 404,
demasiadas ligações -> 503. Depois: ``ola`` com token em 5 s (RF-CFG-04),
``eco``, ``ping``/``pong``, fecho por inatividade (4006) e substituição da
ligação do mesmo dispositivo (4005).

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
import signal
import sys
from datetime import datetime
from pathlib import Path

from websockets.asyncio.server import Server, ServerConnection, serve
from websockets.exceptions import ConnectionClosed
from websockets.http11 import Request, Response

from . import protocolo
from .config import CONFIG_POR_OMISSAO, ConfigServidor, ErroConfig, carregar_config, exigir_token
from .protocolo import Codigo, ErroOla, Fecho, Ola
from .rede import ip_permitido

log = logging.getLogger("ponte.servidor")

# Logger próprio para o websockets, preso em INFO: nunca regista frames.
_log_ws = logging.getLogger("ponte.websockets")
_log_ws.setLevel(logging.INFO)

# 1011 (RFC 6455, erro interno) não está na tabela do PROTOCOLO §7: só a rede
# de segurança de `_tratar` o usa, para falhas que não deviam acontecer.
_FECHO_ERRO_INTERNO = 1011
_FIRMWARE_MAX_LOG = 32  # caracteres do campo `firmware` escritos no log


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
    """Servidor WebSocket do protocolo v1."""

    def __init__(self, config: ConfigServidor, token: str) -> None:
        if not protocolo.TOKEN_MIN_CARACTERES <= len(token) <= protocolo.TOKEN_MAX_CARACTERES:
            raise ErroConfig(
                f"token tem de ter de {protocolo.TOKEN_MIN_CARACTERES} a "
                f"{protocolo.TOKEN_MAX_CARACTERES} caracteres"
            )
        self._config = config
        self._token = token
        self._admitidas: set[ServerConnection] = set()
        self._por_dispositivo: dict[str, ServerConnection] = {}
        self._tarefas: set[asyncio.Task[None]] = set()
        self._servidor: Server | None = None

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
        while True:
            try:
                frame = await asyncio.wait_for(ligacao.recv(), self._config.tempo_inativo)
            except TimeoutError:
                log.info("dispositivo=%s inativo; a fechar (4006)", ola.dispositivo)
                await ligacao.close(Fecho.INATIVIDADE, "inatividade")
                return
            except ConnectionClosed as e:
                codigo = e.sent.code if e.sent is not None else (e.rcvd.code if e.rcvd is not None else None)
                log.info("dispositivo=%s desligou (código %s): ip=%s", ola.dispositivo, codigo, ip)
                return
            try:
                await ligacao.send(protocolo.responder(frame))
            except ConnectionClosed:
                return


async def correr(config: ConfigServidor, token: str) -> None:
    """Corre até SIGINT/SIGTERM; depois retira o mDNS e fecha com 1001."""
    servidor = ServidorPonte(config, token)
    await servidor.iniciar()

    anunciante = None
    if config.anunciar_mdns:
        from .anuncio import Anunciante  # zeroconf só é importado se for preciso

        anunciante = Anunciante(config)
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
    except ErroConfig as e:
        print(f"erro: {e}", file=sys.stderr)
        return 2

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        asyncio.run(correr(config.servidor, token))
    except OSError as e:  # porta ocupada, endereço inválido...
        print(f"erro: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
