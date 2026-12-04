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
                    if msgs and msgs[-1]["type"] == "user":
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
