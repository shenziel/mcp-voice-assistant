"""Anúncio mDNS da ponte (RF-CFG-01, docs/PROTOCOLO.md secção 1).

Anuncia o nome ``ponte.local`` (registo A, IPv4) e o serviço
``_ponte-voz._tcp.local.`` (instância ``Ponte de voz``, porta 8765, TXT
``versao=3`` e ``caminho=/ws``) com a biblioteca ``zeroconf``. Desliga-se com
``[servidor].anunciar_mdns = false``.

Em Docker, o contentor usa ``network_mode: host`` (decisão de 2026-12-11), por
isso vê as interfaces do anfitrião. As interfaces virtuais (Docker, bridges,
veth) são ignoradas, para o dispositivo não receber um IP inalcançável.

O anúncio acompanha a mudança de IP (PROTOCOLO §1; RF-CFG-01, RF-CFG-02,
RF-ERR-01; docs/DECISOES.md 2026-12-19): os IPv4 são relidos a cada 30 s e, se
mudarem, o anúncio é retirado e feito de novo com os endereços atuais, sem
reiniciar a ponte, com uma linha no log. Uma falha do mDNS fica numa só linha
por mudança de endereços, sem traceback (o incidente foi um ``OSError``
Errno 101 do zeroconf depois de o IP mudar); a ponte tenta de novo, em
silêncio, a cada 30 s. O logger ``zeroconf`` passa por um filtro que tira os
tracebacks das suas mensagens.
"""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import logging
from collections.abc import Callable, Sequence
from typing import Any

import ifaddr
from zeroconf import IPVersion, ServiceInfo
from zeroconf.asyncio import AsyncZeroconf

from . import protocolo
from .config import ConfigServidor

log = logging.getLogger("ponte.anuncio")

TIPO_SERVICO = "_ponte-voz._tcp.local."
NOME_INSTANCIA = "Ponte de voz"
PREFIXOS_INTERFACES_VIRTUAIS = ("docker", "br-", "veth", "virbr", "cni", "flannel", "tun", "tap")
INTERVALO_RELEITURA = 30.0  # s entre leituras dos IPv4 (PROTOCOLO §1)

LerEnderecos = Callable[[str], list[str]]
FabricaZeroconf = Callable[[list[str]], Any]  # devolve um objeto como AsyncZeroconf


class SemTraceback(logging.Filter):
    """Tira o traceback dos registos (o texto da exceção continua na mensagem).

    O zeroconf regista erros de socket com ``exc_info``; depois de uma mudança
    de IP isso enchia o log de tracebacks (PROTOCOLO §1)."""

    def filter(self, record: logging.LogRecord) -> bool:
        if record.exc_info:
            erro = record.exc_info[1]
            if erro is not None and str(erro) not in record.getMessage():
                record.msg = f"{record.getMessage()} ({type(erro).__name__}: {erro})"
                record.args = None
            record.exc_info = None
            record.exc_text = None
        return True


_FILTRO_ZEROCONF = SemTraceback()


def silenciar_tracebacks_zeroconf() -> None:
    logger = logging.getLogger("zeroconf")
    if _FILTRO_ZEROCONF not in logger.filters:
        logger.addFilter(_FILTRO_ZEROCONF)


def _zeroconf_real(enderecos: list[str]) -> AsyncZeroconf:
    return AsyncZeroconf(interfaces=enderecos, ip_version=IPVersion.V4Only)


def _resumo(e: BaseException) -> str:
    return f"{type(e).__name__}: {e}"


def nome_servidor(nome_mdns: str) -> str:
    """``ponte`` -> ``ponte.local.``"""
    return f"{nome_mdns}.local."


def criar_service_info(
    nome_mdns: str = "ponte",
    porta: int = protocolo.PORTA_POR_OMISSAO,
    caminho: str = protocolo.CAMINHO_POR_OMISSAO,
    enderecos: Sequence[str] = (),
) -> ServiceInfo:
    """``ServiceInfo`` do serviço da ponte (sem rede; testável)."""
    return ServiceInfo(
        TIPO_SERVICO,
        f"{NOME_INSTANCIA}.{TIPO_SERVICO}",
        port=porta,
        properties={"versao": str(protocolo.VERSAO_PROTOCOLO), "caminho": caminho},
        server=nome_servidor(nome_mdns),
        parsed_addresses=list(enderecos),
    )


def enderecos_ipv4_locais(escuta: str = "") -> list[str]:
    """IPv4 a anunciar no registo A de ``ponte.local``.

    Se ``escuta`` for um IPv4 concreto, usa só esse. Caso contrário, todos os
    IPv4 das interfaces físicas, sem loopback, link-local nem interfaces virtuais.
    """
    if escuta and escuta not in ("0.0.0.0", "::"):
        try:
            ip = ipaddress.ip_address(escuta)
        except ValueError:
            ip = None
        if isinstance(ip, ipaddress.IPv4Address):
            return [str(ip)]
    enderecos: list[str] = []
    for adaptador in ifaddr.get_adapters():
        nome = adaptador.nice_name or adaptador.name or ""
        if nome.startswith(PREFIXOS_INTERFACES_VIRTUAIS):
            continue
        for a in adaptador.ips:
            if not a.is_IPv4 or not isinstance(a.ip, str):
                continue
            ip4 = ipaddress.IPv4Address(a.ip)
            if ip4.is_loopback or ip4.is_link_local or ip4.is_unspecified:
                continue
            if str(ip4) not in enderecos:
                enderecos.append(str(ip4))
    return enderecos


class Anunciante:
    """Regista o serviço mDNS e volta a anunciá-lo quando os IPv4 mudam.

    ``enderecos``, ``fabrica_zc`` e ``intervalo`` servem para os testes (sem rede).
    """

    def __init__(
        self,
        config: ConfigServidor,
        *,
        enderecos: LerEnderecos = enderecos_ipv4_locais,
        fabrica_zc: FabricaZeroconf = _zeroconf_real,
        intervalo: float = INTERVALO_RELEITURA,
    ) -> None:
        self._config = config
        self._ler = enderecos
        self._fabrica = fabrica_zc
        self._intervalo = intervalo
        self._zc: Any = None
        self._info: ServiceInfo | None = None
        self._lidos: list[str] | None = None  # última leitura (None = ainda não leu)
        self._erro_leitura: str | None = None  # para registar uma falha de leitura só uma vez
        self._tarefa: asyncio.Task[None] | None = None
        silenciar_tracebacks_zeroconf()

    @property
    def anunciados(self) -> list[str]:
        """IPv4 do anúncio ativo ([] se não houver anúncio)."""
        if self._info is None:
            return []
        return list(self._info.parsed_addresses())

    async def iniciar(self) -> bool:
        """Anuncia e começa a reler os IPv4 a cada ``intervalo`` segundos.

        Uma falha fica no log e não impede a ponte de arrancar: o dispositivo
        usa o endereço da NVS (RF-CFG-02) até o anúncio resultar."""
        ok = await self.verificar()
        if self._tarefa is None:
            self._tarefa = asyncio.create_task(self._vigiar(), name="mdns")
        return ok

    async def _vigiar(self) -> None:
        while True:
            await asyncio.sleep(self._intervalo)
            try:
                await self.verificar()
            except Exception as e:  # noqa: BLE001 - nunca para a vigilância
                log.warning("mDNS: erro inesperado ao verificar os endereços (%s)", _resumo(e))

    async def verificar(self) -> bool:
        """Lê os IPv4 e, se mudaram (ou o último anúncio falhou), anuncia de novo.

        Devolve ``True`` se há um anúncio ativo com os endereços atuais.
        """
        try:
            novos = list(self._ler(self._config.escuta))
        except Exception as e:  # noqa: BLE001
            resumo = _resumo(e)
            if resumo != self._erro_leitura:
                log.warning("mDNS: não consegui ler os endereços IPv4 (%s)", resumo)
                self._erro_leitura = resumo
            return self._zc is not None
        self._erro_leitura = None
        mudou = novos != self._lidos
        if not mudou and (self._zc is not None or not novos):
            return self._zc is not None  # nada a fazer
        antigos = self._lidos
        self._lidos = novos
        if mudou and antigos is not None:
            log.info("mDNS: os endereços IPv4 mudaram de %s para %s; a anunciar de novo",
                     ", ".join(antigos) or "nenhum", ", ".join(novos) or "nenhum")
        await self._retirar()
        if not novos:
            if mudou:
                log.warning("mDNS: nenhum IPv4 local encontrado; anúncio retirado até haver rede")
            return False
        return await self._anunciar(novos, registar_falha=mudou)

    async def _anunciar(self, enderecos: list[str], *, registar_falha: bool) -> bool:
        cfg = self._config
        info = criar_service_info(cfg.nome_mdns, cfg.porta, cfg.caminho, enderecos)
        zc: Any = None
        try:
            zc = self._fabrica(enderecos)
            await zc.async_register_service(info, allow_name_change=True)
        except Exception as e:  # noqa: BLE001 - o servidor continua sem mDNS
            if registar_falha:  # uma só linha por mudança de endereços, sem traceback
                log.error("mDNS: não foi possível anunciar %s em %s (%s); nova tentativa a cada %g s",
                          info.server, ", ".join(enderecos), _resumo(e), self._intervalo)
            await self._fechar_zc(zc)
            return False
        self._zc, self._info = zc, info
        log.info(
            "mDNS: anunciado %s (%s) e %s na porta %d",
            info.server, ", ".join(enderecos), info.name, cfg.porta,
        )
        return True

    async def _retirar(self) -> None:
        zc, info = self._zc, self._info
        self._zc = self._info = None
        if zc is None:
            return
        try:
            if info is not None:
                await zc.async_unregister_service(info)
        except Exception as e:  # noqa: BLE001 - p. ex. Errno 101 com o IP antigo
            log.warning("mDNS: erro ao retirar o anúncio (%s)", _resumo(e))
        await self._fechar_zc(zc)

    async def parar(self) -> None:
        if self._tarefa is not None:
            self._tarefa.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._tarefa
            self._tarefa = None
        await self._retirar()

    @staticmethod
    async def _fechar_zc(zc: Any) -> None:
        if zc is None:
            return
        try:
            await zc.async_close()
        except Exception as e:  # noqa: BLE001
            log.warning("mDNS: erro ao fechar (%s)", _resumo(e))
