"""Anúncio mDNS da ponte (RF-CFG-01, docs/PROTOCOLO.md secção 1).

Anuncia o nome ``ponte.local`` (registo A, IPv4) e o serviço
``_ponte-voz._tcp.local.`` (instância ``Ponte de voz``, porta 8765, TXT
``versao=2`` e ``caminho=/ws``) com a biblioteca ``zeroconf``. Desliga-se com
``[servidor].anunciar_mdns = false``.

Em Docker, o contentor usa ``network_mode: host`` (decisão de 2026-12-11), por
isso vê as interfaces do anfitrião. As interfaces virtuais (Docker, bridges,
veth) são ignoradas, para o dispositivo não receber um IP inalcançável.
"""

from __future__ import annotations

import ipaddress
import logging
from collections.abc import Sequence

import ifaddr
from zeroconf import IPVersion, ServiceInfo
from zeroconf.asyncio import AsyncZeroconf

from . import protocolo
from .config import ConfigServidor

log = logging.getLogger("ponte.anuncio")

TIPO_SERVICO = "_ponte-voz._tcp.local."
NOME_INSTANCIA = "Ponte de voz"
PREFIXOS_INTERFACES_VIRTUAIS = ("docker", "br-", "veth", "virbr", "cni", "flannel", "tun", "tap")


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
    """Regista e retira o serviço mDNS."""

    def __init__(self, config: ConfigServidor) -> None:
        self._config = config
        self._zc: AsyncZeroconf | None = None
        self._info: ServiceInfo | None = None

    async def iniciar(self) -> bool:
        """Anuncia. Uma falha fica no log e não impede a ponte de arrancar:
        o dispositivo usa o endereço da NVS (RF-CFG-02)."""
        cfg = self._config
        enderecos = enderecos_ipv4_locais(cfg.escuta)
        if not enderecos:
            log.warning("mDNS: nenhum IPv4 local encontrado; anúncio desligado")
            return False
        info = criar_service_info(cfg.nome_mdns, cfg.porta, cfg.caminho, enderecos)
        zc: AsyncZeroconf | None = None
        try:
            zc = AsyncZeroconf(interfaces=enderecos, ip_version=IPVersion.V4Only)
            await zc.async_register_service(info, allow_name_change=True)
        except Exception as e:  # noqa: BLE001 - o servidor continua sem mDNS
            log.error("mDNS: não foi possível anunciar %s: %s", info.server, e)
            await self._fechar_zc(zc)
            return False
        self._zc, self._info = zc, info
        log.info(
            "mDNS: anunciado %s (%s) e %s na porta %d",
            info.server, ", ".join(enderecos), info.name, cfg.porta,
        )
        return True

    async def parar(self) -> None:
        zc, info = self._zc, self._info
        self._zc = self._info = None
        if zc is None:
            return
        try:
            if info is not None:
                await zc.async_unregister_service(info)
        except Exception as e:  # noqa: BLE001
            log.warning("mDNS: erro ao retirar o anúncio: %s", e)
        await self._fechar_zc(zc)

    @staticmethod
    async def _fechar_zc(zc: AsyncZeroconf | None) -> None:
        if zc is None:
            return
        try:
            await zc.async_close()
        except Exception as e:  # noqa: BLE001
            log.warning("mDNS: erro ao fechar: %s", e)
