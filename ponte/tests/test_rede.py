"""Restrição à rede local sem rede (RF-CFG-05, docs/PROTOCOLO.md §3)."""

from __future__ import annotations

import ipaddress

import pytest

from ponte.rede import REDES_POR_OMISSAO, analisar_redes, ip_permitido, normalizar_ip

CASA = analisar_redes(["192.168.1.0/24", "127.0.0.0/8", "::1/128"])


def test_ipv4_mapeado_em_ipv6_e_normalizado() -> None:
    assert normalizar_ip("::ffff:192.168.1.5") == ipaddress.IPv4Address("192.168.1.5")
    assert ip_permitido("::ffff:192.168.1.5", CASA)
    assert not ip_permitido("::ffff:8.8.8.8", CASA)


@pytest.mark.parametrize("ip", ["192.168.1.5", "127.0.0.1", "::1"])
def test_permitidos_na_rede_de_casa(ip: str) -> None:
    assert ip_permitido(ip, CASA)


@pytest.mark.parametrize("ip", ["8.8.8.8", "192.168.2.5", "2001:db8::1", "fe80::1", "", None, "não-é-ip"])
def test_recusados_na_rede_de_casa(ip: str | None) -> None:
    assert not ip_permitido(ip, CASA)


def test_omissao_redes_privadas_e_localhost() -> None:
    assert [str(r) for r in REDES_POR_OMISSAO] == [
        "127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "::1/128", "fe80::/10", "fc00::/7",
    ]
    for ip in ("10.1.2.3", "172.20.0.1", "192.168.50.1", "127.0.0.1", "::1", "fe80::1%eth0", "fd12::1"):
        assert ip_permitido(ip, REDES_POR_OMISSAO), ip
    for ip in ("8.8.8.8", "172.32.0.1", "2001:4860:4860::8888", "::ffff:1.1.1.1"):
        assert not ip_permitido(ip, REDES_POR_OMISSAO), ip


def test_rede_invalida() -> None:
    with pytest.raises(ValueError, match="rede inválida"):
        analisar_redes(["192.168.1.5/24"])  # bits de host ligados
    with pytest.raises(ValueError, match="rede inválida"):
        analisar_redes(["casa"])
