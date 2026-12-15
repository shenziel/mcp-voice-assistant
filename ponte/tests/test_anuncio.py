"""Anúncio mDNS sem rede (RF-CFG-01, docs/PROTOCOLO.md v2 §1: TXT versao=2)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from ponte import anuncio
from ponte.anuncio import NOME_INSTANCIA, TIPO_SERVICO, criar_service_info, enderecos_ipv4_locais


def test_service_info_do_protocolo() -> None:
    info = criar_service_info(enderecos=["192.168.1.20"])
    assert info.type == "_ponte-voz._tcp.local." == TIPO_SERVICO
    assert info.name == f"{NOME_INSTANCIA}._ponte-voz._tcp.local." == "Ponte de voz._ponte-voz._tcp.local."
    assert info.server == "ponte.local."
    assert info.port == 8765
    assert info.properties == {b"versao": b"2", b"caminho": b"/ws"}
    assert info.parsed_addresses() == ["192.168.1.20"]


def test_service_info_configuravel() -> None:
    info = criar_service_info("casa", 9000, "/x", ["10.0.0.2"])
    assert (info.server, info.port, info.properties[b"caminho"]) == ("casa.local.", 9000, b"/x")


def _adaptador(nome: str, *ips: str) -> SimpleNamespace:
    return SimpleNamespace(
        name=nome, nice_name=nome,
        ips=[SimpleNamespace(ip=ip, is_IPv4=":" not in ip) for ip in ips],
    )


def test_enderecos_ignoram_virtuais_loopback_e_ipv6(monkeypatch: pytest.MonkeyPatch) -> None:
    adaptadores = [
        _adaptador("lo", "127.0.0.1"),
        _adaptador("enp3s0", "192.168.1.20"),
        _adaptador("docker0", "172.17.0.1"),
        _adaptador("br-1234", "172.18.0.1"),
        _adaptador("veth9", "169.254.3.3"),
        _adaptador("wlp2s0", "169.254.1.1", "192.168.1.21"),
    ]
    adaptadores[1].ips.append(SimpleNamespace(ip=("fe80::1", 0, 2), is_IPv4=False))
    monkeypatch.setattr(anuncio.ifaddr, "get_adapters", lambda: adaptadores)
    assert enderecos_ipv4_locais() == ["192.168.1.20", "192.168.1.21"]
    assert enderecos_ipv4_locais("0.0.0.0") == ["192.168.1.20", "192.168.1.21"]
    assert enderecos_ipv4_locais("192.168.1.99") == ["192.168.1.99"]
