"""Utilitários de teste: servidor opencode falso (http.server) e WAVs de teste."""

from __future__ import annotations

import base64
import json
import threading
import time
import wave
from collections.abc import Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from ponte.config import Config, ConfigFalso, ConfigOpencode


@dataclass
class PedidoRegistado:
    metodo: str
    caminho: str
    corpo: Any
    cabecalhos: dict[str, str]


@dataclass
class EstadoFalso:
    resposta: str = "Resposta de teste."
    atraso_wait: float = 0.0
    palavra_passe: str | None = None
    # Quantas chamadas a /wait voltam antes de o agente ter respondido (corrida do wait).
    waits_prematuros: int = 0
    # Erro do modelo (p. ex. 429 do fornecedor): a mensagem do assistente
    # termina com finish "error", sem texto, e com este `error`.
    erro_modelo: dict[str, Any] | None = None
    pedidos: list[PedidoRegistado] = field(default_factory=list)
    sessoes: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    trinco: threading.Lock = field(default_factory=threading.Lock)


class _Handler(BaseHTTPRequestHandler):
    estado: EstadoFalso

    def log_message(self, *args: Any) -> None:  # silencia o http.server
        pass

    def _enviar(self, codigo: int, dados: Any = None) -> None:
        corpo = b"" if dados is None else json.dumps(dados).encode()
        self.send_response(codigo)
        if corpo:
            self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(corpo)))
        self.end_headers()
        if corpo:
            self.wfile.write(corpo)

    def _tratar(self, metodo: str) -> None:
        e = self.estado
        n = int(self.headers.get("Content-Length") or 0)
        bruto = self.rfile.read(n) if n else b""
        corpo = json.loads(bruto) if bruto else None
        with e.trinco:
            e.pedidos.append(PedidoRegistado(metodo, self.path, corpo, dict(self.headers.items())))

        if e.palavra_passe is not None:
            esperado = "Basic " + base64.b64encode(f"opencode:{e.palavra_passe}".encode()).decode()
            if self.headers.get("Authorization") != esperado:
                self._enviar(401, {"_tag": "UnauthorizedError", "message": "Authentication required"})
                return

        caminho = self.path.split("?")[0]
        partes = caminho.strip("/").split("/")

        if metodo == "POST" and caminho == "/api/session":
            sid = f"ses_falsa{len(e.sessoes) + 1}"
            e.sessoes[sid] = []
            self._enviar(200, {"data": {"id": sid, "title": (corpo or {}).get("title")}})
            return

        if metodo == "POST" and partes[:2] == ["api", "session"] and partes[-1] == "prompt":
            sid = partes[2]
            if sid not in e.sessoes:
                self._enviar(404, {"_tag": "SessionNotFoundError", "sessionID": sid, "message": "?"})
                return
            msg = {"id": f"msg_u{len(e.sessoes[sid])}", "type": "user", "text": corpo["text"], "time": {"created": 1}}
            e.sessoes[sid].append(msg)
            self._enviar(200, {"data": {"id": "inb_1"}})
            return

        if metodo == "POST" and partes[:3] == ["api", "experimental", "session"] and partes[-1] == "wait":
            sid = partes[3]
            time.sleep(e.atraso_wait)
            with e.trinco:
                if e.waits_prematuros > 0:
                    e.waits_prematuros -= 1
                else:
                    msgs = e.sessoes.get(sid, [])
                    if msgs and msgs[-1]["type"] == "user" and e.erro_modelo is not None:
                        msgs.append({
                            "id": "msg_a", "type": "assistant", "agent": "voz",
                            "time": {"created": 2, "completed": 3},
                            "content": [], "finish": "error", "error": e.erro_modelo,
                        })
                        msgs.append({"id": "msg_i", "type": "idle", "outcome": "failed", "time": {"created": 4}})
                    elif msgs and msgs[-1]["type"] == "user":
                        msgs.append({
                            "id": "msg_a", "type": "assistant", "agent": "build",
                            "model": {"id": "falso", "providerID": "falso"},
                            "time": {"created": 2, "completed": 3},
                            "content": [
                                {"type": "reasoning", "text": "a pensar"},
                                {"type": "text", "text": e.resposta},
                            ],
                            "finish": "stop",
                        })
                        msgs.append({"id": "msg_i", "type": "idle", "outcome": "succeeded", "time": {"created": 4}})
            self._enviar(204)
            return

        if metodo == "GET" and partes[:2] == ["api", "session"] and partes[-1] == "message":
            msgs = list(reversed(e.sessoes.get(partes[2], [])))  # order=desc
            self._enviar(200, {"data": msgs, "cursor": {"previous": None, "next": None}})
            return

        if metodo == "POST" and partes[-1] == "interrupt":
            self._enviar(204)
            return

        self._enviar(404, {"_tag": "RouteNotFound", "message": caminho})

    def do_GET(self) -> None:
        self._tratar("GET")

    def do_POST(self) -> None:
        self._tratar("POST")


@dataclass
class ServidorFalso:
    url: str
    estado: EstadoFalso


@pytest.fixture
def opencode_falso() -> Iterator[ServidorFalso]:
    estado = EstadoFalso()
    handler = type("Handler", (_Handler,), {"estado": estado})
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    srv.daemon_threads = True
    t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
    t.start()
    try:
        yield ServidorFalso(f"http://127.0.0.1:{srv.server_address[1]}", estado)
    finally:
        srv.shutdown()
        srv.server_close()


def escrever_wav(caminho: Path, taxa: int = 16_000, canais: int = 1, largura: int = 2, segundos: float = 0.1) -> Path:
    n = int(taxa * segundos)
    with wave.open(str(caminho), "wb") as w:
        w.setnchannels(canais)
        w.setsampwidth(largura)
        w.setframerate(taxa)
        w.writeframes(b"\x00" * n * canais * largura)
    return caminho


@pytest.fixture
def wav_entrada(tmp_path: Path) -> Path:
    return escrever_wav(tmp_path / "entrada.wav")


def config_falsa(url: str, texto: str = "Que horas são?", lingua: str = "pt", tempo_limite: float = 5.0) -> Config:
    return Config(
        stt="falso",
        tts="falso",
        opencode=ConfigOpencode(url=url, tempo_limite=tempo_limite),
        falso=ConfigFalso(texto=texto, lingua=lingua),  # type: ignore[arg-type]
    )


# ------------------------------------------------------------------------
# Proteção: fora dos testes `integracao`, nenhum teste fala com um opencode
# real na porta 4096 (o serviço opencode-voz corre em 127.0.0.1:4096).

@pytest.fixture(autouse=True)
def _sem_opencode_real(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    if request.node.get_closest_marker("integracao") is not None:
        return
    import urllib.request

    from ponte import opencode_cliente

    original = urllib.request.urlopen

    def urlopen(req: Any, *a: Any, **kw: Any) -> Any:
        url = req.full_url if isinstance(req, urllib.request.Request) else str(req)
        if ":4096" in url:
            raise AssertionError(f"teste sem marcador integracao tentou usar o opencode real: {url}")
        return original(req, *a, **kw)

    monkeypatch.setattr(opencode_cliente.urllib.request, "urlopen", urlopen)


@dataclass
class OpencodeFalso:
    """Opencode em memória para os testes do servidor (interface ``Opencode``).

    ``respostas`` são devolvidas por ordem (a última repete-se); ``atraso``
    simula um modelo lento; ``erro`` é levantado em ``enviar_mensagem``;
    ``erro_criar`` em ``criar_sessao``. Regista sessões, perguntas e interrupções.
    """

    respostas: list[str] = field(default_factory=lambda: ["Resposta de teste."])
    atraso: float = 0.0
    atraso_criar: float = 0.0
    erro: Exception | None = None
    erro_criar: Exception | None = None
    sessoes: list[str] = field(default_factory=list)
    titulos: list[str] = field(default_factory=list)
    perguntas: list[tuple[str, str, Any]] = field(default_factory=list)  # (sessao, texto, conhecidas)
    interrompidas: list[str] = field(default_factory=list)
    canceladas: int = 0
    a_responder: Any = None  # asyncio.Event, criado no ciclo do teste

    async def criar_sessao(self, titulo: str = "ponte de voz", *, prazo: float | None = None) -> str:
        import asyncio
        if self.atraso_criar:
            await asyncio.sleep(self.atraso_criar)
        if self.erro_criar is not None:
            raise self.erro_criar
        sid = f"ses_{len(self.sessoes) + 1}"
        self.sessoes.append(sid)
        self.titulos.append(titulo)
        return sid

    async def enviar_mensagem(self, sessao: str, texto: str, *, prazo: float | None = None,
                              conhecidas: Any = None) -> str:
        import asyncio
        self.perguntas.append((sessao, texto, conhecidas))
        if self.a_responder is not None:
            self.a_responder.set()
        try:
            await asyncio.sleep(self.atraso)
        except asyncio.CancelledError:
            self.canceladas += 1
            raise
        if self.erro is not None:
            raise self.erro
        i = min(len(self.perguntas), len(self.respostas)) - 1
        return self.respostas[i]

    async def interromper(self, sessao: str, *, prazo: float | None = None) -> None:
        self.interrompidas.append(sessao)
