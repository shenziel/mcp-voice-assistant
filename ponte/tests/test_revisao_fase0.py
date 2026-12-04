"""Testes da revisão da Fase 0 (falhas corrigidas no ciclo 1).

RF-ERR-04 (resposta falada em vez de exceção) e extração da resposta da pergunta atual.
"""

from __future__ import annotations

import asyncio
import socket
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from ponte.config import ConfigOpencode
from ponte.opencode_cliente import ClienteOpencode, ErroOpencode
from ponte.pipeline import Pipeline
from ponte.tests.conftest import config_falsa


@pytest.fixture
def servidor_que_fecha() -> Iterator[str]:
    """Aceita a ligação, lê o pedido e fecha sem responder (opencode reiniciado a meio)."""
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen()
    srv.settimeout(0.1)
    parar = threading.Event()

    def _ciclo() -> None:
        while not parar.is_set():
            try:
                c, _ = srv.accept()
            except (TimeoutError, OSError):
                continue
            with c:
                c.settimeout(1)
                try:
                    c.recv(65536)
                except OSError:
                    pass

    t = threading.Thread(target=_ciclo, daemon=True)
    t.start()
    try:
        yield f"http://127.0.0.1:{srv.getsockname()[1]}"
    finally:
        parar.set()
        t.join(1)
        srv.close()


def test_ligacao_fechada_sem_resposta_da_erro_opencode(servidor_que_fecha: str) -> None:
    cliente = ClienteOpencode(ConfigOpencode(url=servidor_que_fecha, tempo_limite=3))
    with pytest.raises(ErroOpencode):
        asyncio.run(cliente.perguntar("olá"))


def test_pipeline_ligacao_fechada_devolve_mensagem_falada(
    servidor_que_fecha: str, wav_entrada: Path, tmp_path: Path
) -> None:
    p = Pipeline.de_config(config_falsa(servidor_que_fecha, "olá", tempo_limite=3))
    r = asyncio.run(p.processar(wav_entrada, tmp_path / "s.wav"))
    assert r.estado == "falha_opencode"


def test_sessao_reutilizada_nao_devolve_resposta_anterior() -> None:
    """O prompt só entra na fila; se o GET chegar antes de a nova mensagem do utilizador
    aparecer, o turno anterior (já terminado) não pode ser tomado como resposta."""
    turno_anterior_desc = [
        {"id": "msg_3", "type": "idle", "outcome": "succeeded"},
        {"id": "msg_2", "type": "assistant", "content": [{"type": "text", "text": "resposta antiga"}], "finish": "stop"},
        {"id": "msg_1", "type": "user", "text": "pergunta antiga"},
    ]
    turno_novo_desc = [
        {"id": "msg_6", "type": "idle", "outcome": "succeeded"},
        {"id": "msg_5", "type": "assistant", "content": [{"type": "text", "text": "resposta nova"}], "finish": "stop"},
        {"id": "msg_4", "type": "user", "text": "pergunta nova"},
        *turno_anterior_desc,
    ]
    gets = iter([turno_anterior_desc, turno_novo_desc, turno_novo_desc])

    cliente = ClienteOpencode(ConfigOpencode(url="http://invalido", tempo_limite=5))

    async def _pedido_falso(metodo: str, caminho: str, corpo: Any = None, *, prazo: float) -> Any:
        if caminho.endswith("/prompt"):
            return {"data": {"id": "inb_1"}}
        if caminho.endswith("/wait"):
            return None
        return {"data": next(gets)}

    cliente._pedido = _pedido_falso  # type: ignore[method-assign]
    assert asyncio.run(cliente.enviar_mensagem("ses_1", "pergunta nova")) == "resposta nova"


# ---------- Revisão do ciclo 1 ----------


def _servidor_resposta_fixa(
    bruto: bytes,
) -> tuple[socket.socket, threading.Thread, threading.Event, str]:
    """Servidor que responde sempre com ``bruto`` (bytes HTTP crus) e fecha a ligação."""
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen()
    srv.settimeout(0.1)
    parar = threading.Event()

    def _ciclo() -> None:
        while not parar.is_set():
            try:
                c, _ = srv.accept()
            except (TimeoutError, OSError):
                continue
            with c:
                c.settimeout(1)
                try:
                    c.recv(65536)
                    c.sendall(bruto)
                except OSError:
                    pass

    t = threading.Thread(target=_ciclo, daemon=True)
    t.start()
    return srv, t, parar, f"http://127.0.0.1:{srv.getsockname()[1]}"


@pytest.fixture
def servidor_bruto(request: pytest.FixtureRequest) -> Iterator[str]:
    srv, t, parar, url = _servidor_resposta_fixa(request.param)
    try:
        yield url
    finally:
        parar.set()
        t.join(1)
        srv.close()


@pytest.mark.parametrize(
    "servidor_bruto",
    [
        # IncompleteRead: corpo mais curto do que o Content-Length (RF-ERR-04).
        b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 100\r\n\r\n{\"data\"",
        # HTTP de erro cujo corpo também é cortado a meio: e.read() falha dentro do except.
        b"HTTP/1.1 500 Internal Server Error\r\nContent-Length: 100\r\n\r\nerro",
        # Corpo que não é UTF-8 válido: json.loads levanta UnicodeDecodeError, não JSONDecodeError.
        b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 3\r\n\r\n\"\xff\"",
    ],
    ids=["incomplete_read", "http_erro_corpo_cortado", "corpo_nao_utf8"],
    indirect=True,
)
def test_respostas_estragadas_viram_erro_opencode(servidor_bruto: str) -> None:
    cliente = ClienteOpencode(ConfigOpencode(url=servidor_bruto, tempo_limite=3))
    with pytest.raises(ErroOpencode):
        asyncio.run(cliente.criar_sessao())


def test_perguntar_com_servidor_mudo_respeita_tempo_limite() -> None:
    """Servidor que aceita (backlog) e nunca responde: tempo total <= limite + 0,5 s (+ folga)."""
    import time

    from ponte.opencode_cliente import ErroTempoLimite

    with socket.socket() as srv:
        srv.bind(("127.0.0.1", 0))
        srv.listen()
        cliente = ClienteOpencode(
            ConfigOpencode(url=f"http://127.0.0.1:{srv.getsockname()[1]}", tempo_limite=1)
        )
        t0 = time.monotonic()
        with pytest.raises(ErroTempoLimite):
            asyncio.run(cliente.perguntar("olá"))
        assert time.monotonic() - t0 < 1.8


def test_turno_atual_ignora_turnos_antigos_mesmo_com_varias_perguntas() -> None:
    """Várias perguntas antigas conhecidas; só a nova (id desconhecido) ancora o turno."""
    from ponte.opencode_cliente import extrair_texto_resposta, turno_terminado

    msgs = [
        {"id": "u1", "type": "user"},
        {"id": "a1", "type": "assistant", "content": [{"type": "text", "text": "r1"}], "finish": "stop"},
        {"id": "u2", "type": "user"},
        {"id": "a2", "type": "assistant", "content": [{"type": "text", "text": "r2"}], "finish": "stop"},
        {"id": "u3", "type": "user"},
        {"id": "a3", "type": "assistant", "content": [{"type": "text", "text": "Vou ver."}], "finish": "tool-calls"},
    ]
    conhecidas = {"u1", "a1", "u2", "a2"}
    assert not turno_terminado(msgs, conhecidas)
    msgs.append({"id": "a4", "type": "assistant", "content": [{"type": "text", "text": "r3"}], "finish": "stop"})
    assert turno_terminado(msgs, conhecidas)
    assert extrair_texto_resposta(msgs, conhecidas) == "r3"
