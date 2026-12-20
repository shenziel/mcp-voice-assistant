"""Anúncio mDNS sem rede (RF-CFG-01, docs/PROTOCOLO.md v3 §1: TXT versao=3)."""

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
    assert info.properties == {b"versao": b"3", b"caminho": b"/ws"}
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


# ------------------------------------------------ mudança de IP (P3) ---
# PROTOCOLO §1; RF-CFG-01, RF-CFG-02, RF-ERR-01. Sem rede: endereços e
# zeroconf falsos.

import asyncio  # noqa: E402
import errno  # noqa: E402
import logging  # noqa: E402

from ponte.anuncio import Anunciante, SemTraceback  # noqa: E402
from ponte.config import ConfigServidor  # noqa: E402


class ZeroconfFalso:
    def __init__(self, enderecos: list[str], registo: list[tuple[str, list[str]]], falhar: Exception | None) -> None:
        self.enderecos = enderecos
        self.registo = registo
        self.falhar = falhar

    async def async_register_service(self, info: object, allow_name_change: bool = False) -> None:
        if self.falhar is not None:
            raise self.falhar
        self.registo.append(("registar", self.enderecos))

    async def async_unregister_service(self, info: object) -> None:
        self.registo.append(("retirar", self.enderecos))

    async def async_close(self) -> None:
        self.registo.append(("fechar", self.enderecos))


class Rede:
    def __init__(self, *ips: str) -> None:
        self.ips = list(ips)
        self.registo: list[tuple[str, list[str]]] = []
        self.falhar: Exception | None = None
        self.leituras = 0

    def ler(self, escuta: str) -> list[str]:
        self.leituras += 1
        return list(self.ips)

    def fabrica(self, enderecos: list[str]) -> ZeroconfFalso:
        return ZeroconfFalso(enderecos, self.registo, self.falhar)

    def anunciante(self, intervalo: float = 30.0) -> Anunciante:
        return Anunciante(ConfigServidor(), enderecos=self.ler, fabrica_zc=self.fabrica, intervalo=intervalo)


def _linhas(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.name == "ponte.anuncio"]


def test_reanuncia_quando_o_ip_muda(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    rede = Rede("192.0.2.10")
    a = rede.anunciante()

    async def cenario() -> None:
        assert await a.verificar()
        assert a.anunciados == ["192.0.2.10"]
        assert await a.verificar()  # sem mudança: nada
        assert rede.registo == [("registar", ["192.0.2.10"])]
        rede.ips = ["192.0.2.20"]
        caplog.clear()
        assert await a.verificar()
        assert a.anunciados == ["192.0.2.20"]
        await a.parar()

    asyncio.run(cenario())
    assert rede.registo == [
        ("registar", ["192.0.2.10"]),
        ("retirar", ["192.0.2.10"]), ("fechar", ["192.0.2.10"]),
        ("registar", ["192.0.2.20"]),
        ("retirar", ["192.0.2.20"]), ("fechar", ["192.0.2.20"]),
    ]
    mudancas = [r.getMessage() for r in _linhas(caplog) if "mudaram" in r.getMessage()]
    assert mudancas == ["mDNS: os endereços IPv4 mudaram de 192.0.2.10 para 192.0.2.20; a anunciar de novo"]


def test_vigia_a_cada_intervalo() -> None:
    rede = Rede("10.0.0.2")
    a = rede.anunciante(intervalo=0.05)

    async def cenario() -> None:
        await a.iniciar()
        rede.ips = ["10.0.0.3"]
        for _ in range(100):
            if a.anunciados == ["10.0.0.3"]:
                break
            await asyncio.sleep(0.02)
        assert a.anunciados == ["10.0.0.3"]
        await a.parar()
        n = rede.leituras
        await asyncio.sleep(0.15)
        assert rede.leituras == n  # parou de vigiar

    asyncio.run(cenario())


def test_falha_numa_so_linha_sem_traceback(caplog: pytest.LogCaptureFixture) -> None:
    """O incidente: OSError Errno 101 do zeroconf depois de o IP mudar."""
    caplog.set_level(logging.DEBUG)
    rede = Rede("192.0.2.10")
    rede.falhar = OSError(errno.ENETUNREACH, "Network is unreachable")
    a = rede.anunciante()

    async def cenario() -> None:
        assert not await a.verificar()
        for _ in range(5):  # tentativas seguintes com os mesmos endereços: em silêncio
            assert not await a.verificar()
        rede.falhar = None
        assert await a.verificar()  # recupera sem reinício

    asyncio.run(cenario())
    linhas = _linhas(caplog)
    erros = [r for r in linhas if r.levelno >= logging.ERROR]
    assert len(erros) == 1
    assert "Errno 101" in erros[0].getMessage() and "\n" not in erros[0].getMessage()
    assert all(r.exc_info is None for r in linhas)
    assert "Traceback" not in caplog.text
    assert any("anunciado" in r.getMessage() for r in linhas)


def test_nova_falha_depois_de_mudar_o_ip_tem_nova_linha(caplog: pytest.LogCaptureFixture) -> None:
    rede = Rede("192.0.2.10")
    rede.falhar = OSError(errno.ENETUNREACH, "Network is unreachable")
    a = rede.anunciante()

    async def cenario() -> None:
        await a.verificar()
        await a.verificar()
        rede.ips = ["192.0.2.11"]
        await a.verificar()
        await a.verificar()

    asyncio.run(cenario())
    assert len([r for r in _linhas(caplog) if r.levelno >= logging.ERROR]) == 2


def test_sem_ipv4_retira_o_anuncio(caplog: pytest.LogCaptureFixture) -> None:
    rede = Rede("192.0.2.10")
    a = rede.anunciante()

    async def cenario() -> None:
        assert await a.verificar()
        rede.ips = []
        assert not await a.verificar()
        assert not await a.verificar()
        assert a.anunciados == []
        rede.ips = ["192.0.2.10"]
        assert await a.verificar()

    asyncio.run(cenario())
    assert len([r for r in _linhas(caplog) if "nenhum IPv4" in r.getMessage()]) == 1
    assert [x for x, _ in rede.registo] == ["registar", "retirar", "fechar", "registar"]


def test_erro_ao_ler_os_enderecos_uma_so_linha(caplog: pytest.LogCaptureFixture) -> None:
    rede = Rede("10.0.0.2")

    def falha(escuta: str) -> list[str]:
        raise OSError("ifaddr falhou")

    a = Anunciante(ConfigServidor(), enderecos=falha, fabrica_zc=rede.fabrica)

    async def cenario() -> None:
        for _ in range(3):
            assert not await a.verificar()

    asyncio.run(cenario())
    assert len([r for r in _linhas(caplog) if "não consegui ler" in r.getMessage()]) == 1


def test_filtro_tira_o_traceback_do_zeroconf() -> None:
    try:
        raise OSError(errno.ENETUNREACH, "Network is unreachable")
    except OSError:
        import sys
        registo = logging.LogRecord("zeroconf", logging.WARNING, __file__, 1,
                                    "Error with socket 7 (('192.0.2.10', 5353))): %s", None, sys.exc_info())
    registo.args = (registo.exc_info[1],)  # type: ignore[index]
    assert SemTraceback().filter(registo)
    assert registo.exc_info is None and "Errno 101" in registo.getMessage()
    Anunciante(ConfigServidor())  # instala o filtro no logger "zeroconf"
    assert any(isinstance(f, SemTraceback) for f in logging.getLogger("zeroconf").filters)
