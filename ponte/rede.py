"""Restrição à rede local (RF-CFG-05, docs/PROTOCOLO.md secção 3).

Sem rede: só verifica o IP de origem da ligação TCP contra ``redes_permitidas``.
Os endereços IPv4 mapeados em IPv6 (``::ffff:a.b.c.d``) são normalizados para
IPv4. Cabeçalhos como ``X-Forwarded-For`` nunca são consultados.
"""

from __future__ import annotations

import ipaddress
from collections.abc import Iterable

Endereco = ipaddress.IPv4Address | ipaddress.IPv6Address
Rede = ipaddress.IPv4Network | ipaddress.IPv6Network

# Omissão no código: redes privadas e localhost (PROTOCOLO §3).
REDES_POR_OMISSAO_TEXTO: tuple[str, ...] = (
    "127.0.0.0/8",
    "10.0.0.0/8",
    "172.16.0.0/12",
    "192.168.0.0/16",
    "::1/128",
    "fe80::/10",
    "fc00::/7",
)


def analisar_redes(valores: Iterable[str]) -> tuple[Rede, ...]:
    """Converte a lista da configuração. Levanta ``ValueError`` se for inválida."""
    redes: list[Rede] = []
    for v in valores:
        if not isinstance(v, str):
            raise ValueError(f"rede inválida {v!r} (tem de ser texto, p. ex. '192.168.1.0/24')")
        try:
            redes.append(ipaddress.ip_network(v.strip(), strict=True))
        except ValueError as e:
            raise ValueError(f"rede inválida {v!r}: {e}") from None
    return tuple(redes)


REDES_POR_OMISSAO: tuple[Rede, ...] = analisar_redes(REDES_POR_OMISSAO_TEXTO)


def normalizar_ip(endereco: str) -> Endereco | None:
    """IP de origem como objeto ``ipaddress``; ``::ffff:a.b.c.d`` passa a IPv4.

    Devolve ``None`` se o texto não for um IP.
    """
    try:
        ip = ipaddress.ip_address(endereco.strip().strip("[]"))
    except ValueError:
        return None
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    return ip


def ip_permitido(endereco: str | None, redes: Iterable[Rede]) -> bool:
    """``True`` se a origem pertencer a alguma das redes (versões iguais)."""
    if not endereco:
        return False
    ip = normalizar_ip(endereco)
    if ip is None:
        return False
    return any(ip.version == r.version and ip in r for r in redes)
