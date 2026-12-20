"""Limites de ligações antes do upgrade (Fase 4, P5; docs/PROTOCOLO.md v3 §2).

``max_ligacoes`` conta só as ligações autenticadas; ``max_pendentes_por_ip``
conta as ainda sem ``bem_vindo`` vindas do mesmo IP. Acima de qualquer deles:
HTTP 503. Requisitos: RF-CFG-04, RF-CFG-05, RF-ERR-02.

O segundo IP é 127.0.0.2 (todo o 127.0.0.0/8 é loopback em Linux), usado como
endereço de origem de uma ligação para 127.0.0.1.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from typing import Any

import pytest
from websockets.exceptions import InvalidStatus

from ponte.tests.test_servidor import TOKEN, _ola, autenticado, connect, correr, ponte, receber


async def estado_http(url: str, **kw: Any) -> int:
    with pytest.raises(InvalidStatus) as e:
        async with connect(url, **kw):
            pass
    return e.value.response.status_code


@asynccontextmanager
async def pendente(url: str, origem: str = "127.0.0.1") -> AsyncIterator[Any]:
    """Ligação aceite (upgrade feito) mas ainda sem ``ola``."""
    async with connect(f"{url}/ws", compression=None, local_addr=(origem, 0)) as ws:
        yield ws


async def esperar_lugar(url: str, **kw: Any) -> None:
    """O lugar é libertado quando a ligação TCP fecha (pode demorar uns ms)."""
    for _ in range(50):
        try:
            async with connect(f"{url}/ws", **kw):
                return
        except InvalidStatus:
            await asyncio.sleep(0.02)
    pytest.fail("o lugar não foi libertado")


def test_terceira_pendente_do_mesmo_ip_da_503_e_outro_ip_liga() -> None:
    async def cenario() -> None:
        async with ponte(max_pendentes_por_ip=2, tempo_ola=3, tempo_inativo=5) as url:
            async with pendente(url), pendente(url):
                assert await estado_http(f"{url}/ws") == 503
                # outro IP (p. ex. a placa) continua a conseguir ligar e autenticar
                async with pendente(url, "127.0.0.2") as ws:
                    await ws.send(_ola())
                    assert (await receber(ws))["tipo"] == "bem_vindo"
            await esperar_lugar(url)
    correr(cenario)


def test_quatro_autenticadas_a_quinta_da_503() -> None:
    async def cenario() -> None:
        async with ponte(max_ligacoes=4, tempo_inativo=5) as url:
            async with AsyncExitStack() as pilha:
                for i in range(4):
                    await pilha.enter_async_context(autenticado(url, f"disp-{i}"))
                assert await estado_http(f"{url}/ws") == 503
            await esperar_lugar(url)
    correr(cenario)


def test_pendentes_nao_contam_para_max_ligacoes() -> None:
    async def cenario() -> None:
        async with ponte(max_ligacoes=1, max_pendentes_por_ip=2, tempo_ola=3, tempo_inativo=5) as url:
            async with pendente(url), pendente(url, "127.0.0.2"):
                async with autenticado(url):  # pendentes de dois IPs não ocupam o único lugar
                    assert await estado_http(f"{url}/ws") == 503
    correr(cenario)


def test_pendente_que_se_autentica_deixa_de_contar() -> None:
    async def cenario() -> None:
        async with ponte(max_pendentes_por_ip=2, tempo_ola=3, tempo_inativo=5) as url:
            async with pendente(url) as a, pendente(url):
                assert await estado_http(f"{url}/ws") == 503
                await a.send(_ola())
                assert (await receber(a))["tipo"] == "bem_vindo"
                # `a` passou a autenticada: há outra vez lugar para uma pendente
                async with pendente(url) as c:
                    await c.send(json.dumps({"tipo": "ping"}))  # não é ola: 4003
                    assert (await receber(c))["codigo"] == "nao_autenticado"
    correr(cenario)


def test_recusa_fica_no_log(caplog: pytest.LogCaptureFixture) -> None:
    import logging
    caplog.set_level(logging.WARNING)

    async def cenario() -> None:
        async with ponte(max_pendentes_por_ip=1, tempo_ola=3, tempo_inativo=5) as url:
            async with pendente(url):
                assert await estado_http(f"{url}/ws") == 503
    correr(cenario)
    assert "503, 1 ligações sem autenticação deste IP" in caplog.text
    assert TOKEN not in caplog.text
