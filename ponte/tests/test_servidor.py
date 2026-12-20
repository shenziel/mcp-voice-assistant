"""Servidor WebSocket em localhost (RF-PON-01, RF-CFG-04, RF-CFG-05, RF-CFG-08).

Cobre os critérios de aceitação da Fase 2 (docs/PROTOCOLO.md §2 a §7, agora
na versão 2), com tempos reduzidos por configuração. Os pedidos de áudio da
Fase 3 (§8) estão em ``test_servidor_audio.py``. Sem pytest-asyncio: cada teste corre o seu
cenário com ``asyncio.run``.
"""

from __future__ import annotations

import asyncio
import json
import logging
import secrets
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import replace
from typing import Any

import pytest
from websockets.asyncio.client import ClientConnection
from websockets.asyncio.client import connect as _connect
from websockets.exceptions import ConnectionClosed, InvalidStatus

from ponte.config import Config, ConfigServidor
from ponte.rede import analisar_redes
from ponte.servidor import ServidorPonte

TOKEN = secrets.token_hex(32)  # 64 caracteres, aleatórios: fragmentos não se repetem
ERRADO = secrets.token_hex(32)
ESPERA = 3.0  # limite de cada recv no cliente, para nenhum teste ficar pendurado

BASE = ConfigServidor(
    escuta="127.0.0.1", porta=0, tempo_ola=0.3, tempo_inativo=0.6, anunciar_mdns=False,
)


def correr(cenario: Callable[[], Awaitable[None]]) -> None:
    asyncio.run(asyncio.wait_for(cenario(), 15))


@asynccontextmanager
async def ponte(**alteracoes: Any) -> AsyncIterator[str]:
    srv = ServidorPonte(Config(stt="falso", servidor=replace(BASE, **alteracoes)), TOKEN)
    await srv.iniciar()
    try:
        yield f"ws://127.0.0.1:{srv.porta}"
    finally:
        await srv.parar()


# O logger do cliente fica em INFO: os testes de log medem só a ponte.
_log_cliente = logging.getLogger("teste.cliente")
_log_cliente.setLevel(logging.INFO)


def connect(url: str, **kw: Any) -> Any:
    return _connect(url, logger=_log_cliente, **kw)


def _ola(token: str | None = TOKEN, versao: Any = 3, dispositivo: str = "m5s3-a1b2c3") -> str:
    # Token primeiro: o websockets trunca os frames no log DEBUG, e um token no
    # fim do JSON esconderia uma fuga.
    m: dict[str, Any] = {} if token is None else {"token": token}
    m.update({"tipo": "ola", "versao": versao, "dispositivo": dispositivo, "firmware": "0.2.0"})
    return json.dumps(m)


def sem_fragmentos(segredo: str, texto: str, n: int = 12) -> bool:
    """Nenhum pedaço de ``n`` caracteres do segredo aparece no texto (apanha
    também tokens truncados, como os que o websockets escreve em DEBUG)."""
    return all(segredo[i:i + n] not in texto for i in range(len(segredo) - n + 1))


async def receber(ws: ClientConnection) -> dict[str, Any]:
    return json.loads(await asyncio.wait_for(ws.recv(), ESPERA))


async def fecho(ws: ClientConnection) -> int | None:
    """Espera o fecho iniciado pela ponte e devolve o código recebido."""
    with pytest.raises(ConnectionClosed) as e:
        while True:
            await asyncio.wait_for(ws.recv(), ESPERA)
    return e.value.rcvd.code if e.value.rcvd is not None else None


@asynccontextmanager
async def autenticado(url: str, dispositivo: str = "m5s3-a1b2c3") -> AsyncIterator[ClientConnection]:
    async with connect(f"{url}/ws", compression=None) as ws:
        await ws.send(_ola(dispositivo=dispositivo))
        assert (await receber(ws))["tipo"] == "bem_vindo"
        yield ws


# ------------------------------------------------------------- critério 1 ---

def test_ola_valido_recebe_bem_vindo() -> None:
    async def cenario() -> None:
        async with ponte() as url, connect(f"{url}/ws") as ws:
            await ws.send(_ola())
            r = await receber(ws)
            assert r["tipo"] == "bem_vindo" and r["versao"] == 3 and isinstance(r.get("ponte"), str)
    correr(cenario)


# ------------------------------------------------------------- critério 2 ---

@pytest.mark.parametrize("token", [ERRADO, None, "", "curto"])
def test_token_errado_ou_em_falta_fecha_4001(token: str | None, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)

    async def cenario() -> None:
        async with ponte() as url, connect(f"{url}/ws") as ws:
            await ws.send(_ola(token=token))
            assert await receber(ws) == {"tipo": "erro", "codigo": "token_invalido", "mensagem": "token em falta ou inválido"}
            assert await fecho(ws) == 4001
    correr(cenario)
    assert sem_fragmentos(TOKEN, caplog.text) and sem_fragmentos(ERRADO, caplog.text)
    assert "4001" in caplog.text  # a recusa ficou registada


def test_token_valido_nunca_aparece_no_log(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)

    async def cenario() -> None:
        async with ponte() as url, autenticado(url) as ws:
            await ws.send('{"tipo":"eco","texto":"ola"}')
            await receber(ws)
    correr(cenario)
    assert "ligação autenticada" in caplog.text
    assert sem_fragmentos(TOKEN, caplog.text)


# ------------------------------------------------------------- critério 3 ---

@pytest.mark.parametrize("versao", [1, 2, 4])
def test_versao_nao_suportada_fecha_4002(versao: int) -> None:
    """Fase 4: a ponte aceita só a versão 3; a 2 é recusada com 4002 (PROTOCOLO §5)."""
    async def cenario() -> None:
        async with ponte() as url, connect(f"{url}/ws") as ws:
            await ws.send(_ola(versao=versao))
            assert (await receber(ws))["codigo"] == "versao_incompativel"
            assert await fecho(ws) == 4002
    correr(cenario)


@pytest.mark.parametrize(
    ("primeira", "codigo"),
    [('{"tipo":"ping"}', "nao_autenticado"), ("{xx", "json_invalido"), (b"\x00\x01", "binario_nao_suportado")],
)
def test_primeira_mensagem_nao_ola_fecha_4003(primeira: str | bytes, codigo: str) -> None:
    async def cenario() -> None:
        async with ponte() as url, connect(f"{url}/ws") as ws:
            await ws.send(primeira)
            assert (await receber(ws))["codigo"] == codigo
            assert await fecho(ws) == 4003
    correr(cenario)


def test_silencio_fecha_4004() -> None:
    async def cenario() -> None:
        async with ponte() as url, connect(f"{url}/ws") as ws:
            assert (await receber(ws))["codigo"] == "nao_autenticado"
            assert await fecho(ws) == 4004
    correr(cenario)


# ------------------------------------------------------------- critério 4 ---

def test_eco_ping_e_texto_longo() -> None:
    async def cenario() -> None:
        async with ponte() as url, autenticado(url) as ws:
            await ws.send('{"tipo":"eco","texto":"teste 1","id":1}')
            assert await receber(ws) == {"tipo": "eco", "texto": "teste 1", "id": 1}
            await ws.send('{"tipo":"ping","id":42}')
            assert await receber(ws) == {"tipo": "pong", "id": 42}
            await ws.send(json.dumps({"tipo": "eco", "texto": "x" * 257, "id": 2}))
            r = await receber(ws)
            assert (r["tipo"], r["codigo"], r["id"]) == ("erro", "campo_invalido", 2)
            await ws.send('{"tipo":"xpto","id":3}')
            assert (await receber(ws))["codigo"] == "tipo_desconhecido"
            await ws.send('{"tipo":"ping"}')  # a ligação mantém-se
            assert await receber(ws) == {"tipo": "pong"}
    correr(cenario)


# ------------------------------------------------------------- critério 5 ---

def test_binario_e_json_invalido_mantem_ligacao() -> None:
    """v2: um binário fora de pedido é descartado sem resposta (PROTOCOLO §2)."""
    async def cenario() -> None:
        async with ponte() as url, autenticado(url) as ws:
            await ws.send(b"\x00" * 64)
            await ws.send("isto não é json")
            assert (await receber(ws))["codigo"] == "json_invalido"
            await ws.send('{"tipo":"eco","texto":"ainda aqui"}')
            assert (await receber(ws))["texto"] == "ainda aqui"
    correr(cenario)


def test_frame_acima_de_4096_bytes_fecha_1009() -> None:
    async def cenario() -> None:
        async with ponte() as url, autenticado(url) as ws:
            await ws.send(json.dumps({"tipo": "eco", "texto": "y" * 4096}))
            assert await fecho(ws) == 1009
    correr(cenario)


def test_frame_de_4096_bytes_e_aceite() -> None:
    async def cenario() -> None:
        async with ponte() as url, autenticado(url) as ws:
            base = '{"tipo":"ping","x":""}'
            frame = base[:-2] + "z" * (4096 - len(base)) + '"}'
            assert len(frame.encode()) == 4096
            await ws.send(frame)
            assert await receber(ws) == {"tipo": "pong"}
    correr(cenario)


# ------------------------------------------------------------- critério 6 ---

def test_inatividade_fecha_4006() -> None:
    async def cenario() -> None:
        async with ponte() as url, autenticado(url) as ws:
            assert await fecho(ws) == 4006
    correr(cenario)


def test_mensagens_adiam_a_inatividade() -> None:
    async def cenario() -> None:
        async with ponte(tempo_inativo=0.5) as url, autenticado(url) as ws:
            for _ in range(4):  # 4 x 0,3 s > 0,5 s
                await asyncio.sleep(0.3)
                await ws.send('{"tipo":"ping"}')
                assert (await receber(ws))["tipo"] == "pong"
    correr(cenario)


def test_mesmo_dispositivo_substitui_ligacao_anterior_4005() -> None:
    async def cenario() -> None:
        async with ponte(tempo_inativo=5) as url, autenticado(url) as primeira:
            async with autenticado(url) as segunda:
                assert await fecho(primeira) == 4005
                await segunda.send('{"tipo":"eco","texto":"nova"}')
                assert (await receber(segunda))["texto"] == "nova"
    correr(cenario)


def test_dispositivos_diferentes_coexistem() -> None:
    async def cenario() -> None:
        async with ponte(tempo_inativo=5) as url, autenticado(url, "m5s3-aaaaaa") as a:
            async with autenticado(url, "m5s3-bbbbbb") as b:
                for ws in (a, b):
                    await ws.send('{"tipo":"ping","id":1}')
                    assert await receber(ws) == {"tipo": "pong", "id": 1}
    correr(cenario)


# ------------------------------------------------------------- critério 7 ---

async def _estado_http(url: str) -> int:
    with pytest.raises(InvalidStatus) as e:
        async with connect(url):
            pass
    return e.value.response.status_code


def test_fora_de_redes_permitidas_da_403(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)

    async def cenario() -> None:
        async with ponte(redes_permitidas=analisar_redes(["192.168.1.0/24", "::1/128"])) as url:
            assert await _estado_http(f"{url}/ws") == 403
    correr(cenario)
    assert "403" in caplog.text and "127.0.0.1" in caplog.text


def test_x_forwarded_for_e_ignorado() -> None:
    async def cenario() -> None:
        async with ponte(redes_permitidas=analisar_redes(["192.168.1.0/24"])) as url:
            with pytest.raises(InvalidStatus) as e:
                async with connect(f"{url}/ws", additional_headers={"X-Forwarded-For": "192.168.1.5"}):
                    pass
            assert e.value.response.status_code == 403
    correr(cenario)


@pytest.mark.parametrize("caminho", ["/", "/outro", "/ws/", "/WS"])
def test_caminho_errado_da_404(caminho: str) -> None:
    async def cenario() -> None:
        async with ponte() as url:
            assert await _estado_http(f"{url}{caminho}") == 404
    correr(cenario)


def test_limite_de_ligacoes_da_503() -> None:
    async def cenario() -> None:
        async with ponte(max_ligacoes=1, tempo_inativo=5) as url:
            async with autenticado(url):
                assert await _estado_http(f"{url}/ws") == 503
            # Depois de a primeira fechar, volta a haver lugar.
            for _ in range(50):
                try:
                    async with autenticado(url):
                        return
                except InvalidStatus:
                    await asyncio.sleep(0.02)
            pytest.fail("o lugar da ligação fechada não foi libertado")
    correr(cenario)


def test_parar_fecha_com_1001() -> None:
    async def cenario() -> None:
        srv = ServidorPonte(Config(stt="falso", servidor=replace(BASE, tempo_inativo=5)), TOKEN)
        await srv.iniciar()
        async with autenticado(f"ws://127.0.0.1:{srv.porta}") as ws:
            await srv.parar()
            assert await fecho(ws) == 1001
    correr(cenario)


# ------------------------------------------------- revisão da Fase 2 ---

def test_eco_com_surrogate_isolado_da_campo_invalido_sem_fechar() -> None:
    """PROTOCOLO §2 e §5: erro de conteúdo dá `erro` e a ligação mantém-se."""
    async def cenario() -> None:
        async with ponte() as url, autenticado(url) as ws:
            await ws.send('{"tipo":"eco","texto":"\\ud800","id":3}')
            r = await receber(ws)
            assert (r["tipo"], r["codigo"], r["id"]) == ("erro", "campo_invalido", 3)
            await ws.send('{"tipo":"ping","id":4}')
            assert await receber(ws) == {"tipo": "pong", "id": 4}
    correr(cenario)


def test_ola_com_token_surrogate_fecha_4001() -> None:
    """RF-CFG-04, PROTOCOLO §7: token inválido dá `erro token_invalido` e 4001."""
    async def cenario() -> None:
        async with ponte() as url, connect(f"{url}/ws") as ws:
            await ws.send('{"tipo":"ola","versao":3,"token":"\\ud800","dispositivo":"m5s3-a1b2c3"}')
            assert (await receber(ws))["codigo"] == "token_invalido"
            assert await fecho(ws) == 4001
    correr(cenario)


def test_firmware_no_log_nao_injeta_linhas(caplog: pytest.LogCaptureFixture) -> None:
    """O campo `firmware` vai para o log com %r e truncado a 32 caracteres."""
    caplog.set_level(logging.INFO, logger="ponte.servidor")
    firmware = "0.2.0\nERROR ponte.servidor: falso\r" + "x" * 100

    async def cenario() -> None:
        async with ponte() as url, connect(f"{url}/ws") as ws:
            await ws.send(json.dumps({"token": TOKEN, "tipo": "ola", "versao": 3,
                                      "dispositivo": "m5s3-a1b2c3", "firmware": firmware}))
            assert (await receber(ws))["tipo"] == "bem_vindo"
    correr(cenario)
    linhas = [r.getMessage() for r in caplog.records if "ligação autenticada" in r.getMessage()]
    assert len(linhas) == 1
    msg = linhas[0]
    assert "\n" not in msg and "\r" not in msg
    assert repr(firmware[:32]) in msg and "x" * 33 not in msg


def test_erro_inesperado_fecha_1011_sem_conteudo_no_log(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Rede de segurança de `_tratar`: regista só o tipo da exceção e fecha com 1011."""
    caplog.set_level(logging.DEBUG)
    segredo = "conteudo-do-frame-que-nao-pode-ir-para-o-log"

    def rebenta(frame: str | bytes) -> str:
        raise RuntimeError(f"{frame!r} {TOKEN}")

    monkeypatch.setattr("ponte.servidor.protocolo.ler_mensagem", rebenta)

    async def cenario() -> None:
        async with ponte() as url, autenticado(url) as ws:
            await ws.send(json.dumps({"tipo": "eco", "texto": segredo}))
            assert await fecho(ws) == 1011
    correr(cenario)
    assert "erro interno" in caplog.text and "RuntimeError" in caplog.text
    assert segredo not in caplog.text
    assert sem_fragmentos(TOKEN, caplog.text)


@pytest.mark.parametrize("token", ["a" * 31, "a" * 65])
def test_servidor_recusa_token_fora_de_32_a_64(token: str) -> None:
    from ponte.config import ErroConfig
    with pytest.raises(ErroConfig):
        ServidorPonte(BASE, token)
