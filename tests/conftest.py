"""Testes de integração entre componentes (firmware <-> ponte).

Correr a partir da raiz do repositório, com o venv da ponte::

    PYTHONDONTWRITEBYTECODE=1 ponte/.venv/bin/python -m pytest tests -q -rs -p no:cacheprovider

O dispositivo simulado compila o código real do firmware
(``protocolo.cpp``, ``maquina_pedido.cpp`` e ``texto_ecra.cpp`` de
``firmware/lib/logica/src``) com o ArduinoJson do env ``native``;
os testes que dependem dele são saltados se faltar o ``g++`` ou o ArduinoJson
(corre antes ``pio test -e native`` em ``firmware/``).

Nenhum teste fala com o ``opencode serve`` real (serviço ``opencode-voz`` em
127.0.0.1:4096): ``_sem_opencode_real`` faz falhar qualquer pedido HTTP do
cliente da ponte para a porta 4096, e os testes usam ``OpencodeFalso`` (em
memória) ou ``OpencodeHttpFalso`` (servidor HTTP local com as 5 rotas da API
v2 que ``ponte/opencode_cliente.py`` usa).
"""

from __future__ import annotations

import asyncio
import base64
import json
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

RAIZ = Path(__file__).resolve().parent.parent
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

LOGICA = RAIZ / "firmware" / "lib" / "logica" / "src"
ARDUINOJSON = RAIZ / "firmware" / ".pio" / "libdeps" / "native" / "ArduinoJson" / "src"
FONTE_SIMULADO = Path(__file__).resolve().parent / "dispositivo_simulado.cpp"


class Dispositivo:
    """Interface Python para o binário ``dispositivo_simulado``."""

    def __init__(self, binario: Path) -> None:
        self._binario = binario

    def _correr(self, *args: str) -> str:
        r = subprocess.run([str(self._binario), *args], capture_output=True, text=True, timeout=10)
        if r.returncode != 0:
            raise RuntimeError(f"dispositivo_simulado {args[0]} falhou ({r.returncode})")
        return r.stdout

    def ola(self, token: str, mac: str = "0011223344a1", firmware: str = "0.4.0") -> str:
        return self._correr("ola", token, mac, firmware)

    def ping(self, id_: int = -1) -> str:
        return self._correr("ping", str(id_))

    def eco(self, texto: str, id_: int = -1) -> str:
        return self._correr("eco", str(id_), texto)

    def inicio(self, pedido: int) -> str:
        return self._correr("inicio", str(pedido))

    def fim(self, pedido: int, motivo: str = "largado") -> str:
        return self._correr("fim", str(pedido), motivo)

    def cancelar(self, pedido: int) -> str:
        return self._correr("cancelar", str(pedido))

    def reiniciar(self, id_: int = -1) -> str:
        return self._correr("reiniciar", str(id_))

    def paginar(self, texto: str, colunas: int, linhas: int, pagina: int) -> tuple[int, int, list[str]]:
        """``paginar`` real do firmware: (página, páginas, linhas da página)."""
        saida = self._correr("paginar", str(colunas), str(linhas), str(pagina), texto).splitlines()
        _, p, n = saida[0].split()
        return int(p), int(n), [l[len("LINHA "):] for l in saida[1:]]

    def ler(self, json_texto: str) -> dict[str, Any]:
        campos = self._correr("ler", json_texto).split("\t", 7)
        tipo, id_, versao, codigo, fecho, pedido, lingua, texto = campos
        return {
            "tipo": tipo, "id": int(id_), "versao": int(versao), "codigo": codigo,
            "fecho": int(fecho), "pedido": int(pedido), "lingua": lingua, "texto": texto,
        }

    def sessao(self) -> "Sessao":
        return Sessao(self._binario)

    def audio(self) -> "Sessao":
        """CapturaAudio real com o modelo do microfone (modo ``audio``)."""
        return Sessao(self._binario, "audio")

    def constantes(self) -> dict[str, int]:
        valores: dict[str, int] = {}
        for linha in self._correr("constantes").splitlines():
            nome, _, valor = linha.partition("=")
            valores[nome] = int(valor)
        return valores


class Sessao:
    """MaquinaPedido real do firmware, a correr num subprocesso (modo ``sessao``).

    Cada comando devolve as ações pela ordem em que a tarefa da ponte as executa
    (``tarefa_ponte.cpp``), o texto do ecrã e a fase.
    """

    def __init__(self, binario: Path, modo: str = "sessao") -> None:
        self.t = 0
        self._proc = subprocess.Popen(
            [str(binario), modo], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1,
        )
        self.ecra = ""
        self.fase = "livre"
        # VISTA: página da resposta (0..paginas-1), flags do ecrã e do reinício.
        self.pagina = 0
        self.paginas = 1
        self.resposta = False
        self.a_pensar = False
        self.reinicio = False
        self.ocupado = False
        self.linhas: list[str] = []  # linhas da página visível (tarefa_ecra.cpp)

    def __call__(self, comando: str) -> list[tuple[str, str]]:
        assert self._proc.stdin is not None and self._proc.stdout is not None
        self._proc.stdin.write(comando.replace("\n", " ") + "\n")
        self._proc.stdin.flush()
        acoes: list[tuple[str, str]] = []
        self.linhas = []
        while True:
            linha = self._proc.stdout.readline()
            if not linha:
                raise RuntimeError("a sessão do dispositivo simulado terminou")
            linha = linha.rstrip("\n")
            if linha == "OK":
                return acoes
            tipo, _, resto = linha.partition(" ")
            if tipo == "ECRA":
                self.ecra = resto
            elif tipo == "FASE":
                self.fase = resto
            elif tipo == "VISTA":
                p, n, r, a, ri, o = (int(x) for x in resto.split())
                self.pagina, self.paginas = p, n
                self.resposta, self.a_pensar, self.reinicio, self.ocupado = bool(r), bool(a), bool(ri), bool(o)
            elif tipo == "LINHA":
                self.linhas.append(resto)
            elif tipo == "T":
                self.t = int(resto)
            else:
                acoes.append((tipo, resto))

    def fechar(self) -> None:
        if self._proc.stdin is not None:
            self._proc.stdin.close()
        try:
            self._proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self._proc.kill()
            self._proc.wait(timeout=5)


@pytest.fixture(scope="session")
def dispositivo(tmp_path_factory: pytest.TempPathFactory) -> Dispositivo:
    compilador = shutil.which("g++") or shutil.which("c++")
    if compilador is None:
        pytest.skip("g++ não encontrado: não é possível compilar o dispositivo simulado")
    if not (ARDUINOJSON / "ArduinoJson.h").is_file():
        pytest.skip("ArduinoJson do env native em falta (corre 'pio test -e native' em firmware/)")
    binario = tmp_path_factory.mktemp("dispositivo") / "dispositivo_simulado"
    r = subprocess.run(
        [compilador, "-std=c++17", "-Wall", "-Wextra", "-Werror=switch", "-O1",
         f"-I{LOGICA}", f"-I{ARDUINOJSON}",
         str(FONTE_SIMULADO), str(LOGICA / "protocolo.cpp"), str(LOGICA / "maquina_pedido.cpp"),
         str(LOGICA / "texto_ecra.cpp"), str(LOGICA / "captura_audio.cpp"), "-o", str(binario)],
        capture_output=True, text=True, timeout=180,
    )
    if r.returncode != 0:
        pytest.fail(f"o dispositivo simulado não compilou:\n{r.stderr}")
    return Dispositivo(binario)


# ------------------------------------------------------------------------
# Opencode: nunca o real (porta 4096), só falsos.

@pytest.fixture(autouse=True)
def _sem_opencode_real(monkeypatch: pytest.MonkeyPatch) -> Any:
    """Qualquer pedido do cliente da ponte para a porta 4096 é bloqueado e faz
    falhar o teste no fim (dentro da ponte, a exceção viraria `opencode_falhou`)."""
    import urllib.request

    from ponte import opencode_cliente

    original = urllib.request.urlopen
    tentativas: list[str] = []

    def urlopen(req: Any, *a: Any, **kw: Any) -> Any:
        url = req.full_url if isinstance(req, urllib.request.Request) else str(req)
        if ":4096" in url:
            tentativas.append(url)
            raise AssertionError(f"teste de integração tentou usar o opencode real: {url}")
        return original(req, *a, **kw)

    monkeypatch.setattr(opencode_cliente.urllib.request, "urlopen", urlopen)
    yield
    assert not tentativas, f"o teste tentou usar o opencode real (porta 4096): {tentativas}"


@dataclass
class OpencodeFalso:
    """Opencode em memória (interface ``ponte.opencode_cliente.Opencode``).

    ``respostas`` por ordem (a última repete-se); ``atraso`` simula um modelo
    lento; ``erro`` é levantado em ``enviar_mensagem``. Regista sessões,
    perguntas (sessão, texto, conhecidas) e interrupções. Não tem nenhuma
    operação para apagar sessões, como o protocolo ``Opencode``."""

    respostas: list[str] = field(default_factory=lambda: ["Sao dez e meia."])
    atraso: float = 0.0
    erro: Exception | None = None
    sessoes: list[str] = field(default_factory=list)
    titulos: list[str] = field(default_factory=list)
    perguntas: list[tuple[str, str, Any]] = field(default_factory=list)
    interrompidas: list[str] = field(default_factory=list)
    canceladas: int = 0
    a_correr: bool = False

    async def criar_sessao(self, titulo: str = "ponte de voz", *, prazo: float | None = None) -> str:
        sid = f"ses_{len(self.sessoes) + 1}"
        self.sessoes.append(sid)
        self.titulos.append(titulo)
        return sid

    async def enviar_mensagem(self, sessao: str, texto: str, *, prazo: float | None = None,
                              conhecidas: Any = None) -> str:
        self.perguntas.append((sessao, texto, conhecidas))
        self.a_correr = True
        try:
            await asyncio.sleep(self.atraso)
        except asyncio.CancelledError:
            self.canceladas += 1
            raise
        finally:
            self.a_correr = False
        if self.erro is not None:
            raise self.erro
        return self.respostas[min(len(self.perguntas), len(self.respostas)) - 1]

    async def interromper(self, sessao: str, *, prazo: float | None = None) -> None:
        self.interrompidas.append(sessao)


class OpencodeHttpFalso:
    """``opencode serve`` falso por HTTP, com as rotas da API v2 (2.6.4) que
    ``ponte/opencode_cliente.py`` usa, para testar o cliente HTTP real.

    - autenticação Basic ``opencode:<senha>`` em todas as rotas (401 sem ela);
    - ``POST /api/session`` regista o ``agent``;
    - ``POST .../prompt`` junta a mensagem ``user``; a resposta ``assistant``
      só aparece ``atraso`` segundos depois (``finish: "stop"``), ou com
      ``finish: "error"`` e sem texto se ``erro_modelo`` estiver definido;
    - ``POST .../wait`` devolve 204 logo; ``POST .../interrupt`` regista;
    - outro método ou rota (p. ex. ``DELETE``) fica em ``pedidos`` e dá 404.
    """

    def __init__(self, senha: str, respostas: list[str] | None = None, atraso: float = 0.0) -> None:
        self.senha = senha
        self.respostas = respostas or ["Sao dez e meia."]
        self.atraso = atraso
        self.erro_modelo: dict[str, Any] | None = None
        # (código, corpo) devolvido no POST .../prompt, p. ex. (500, {...}).
        self.erro_http: tuple[int, Any] | None = None
        self.pedidos: list[tuple[str, str]] = []  # (método, caminho sem query)
        self.agentes: list[Any] = []
        self.textos: list[tuple[str, str]] = []  # (sessão, texto do prompt)
        self.interrompidas: list[str] = []
        self.autorizacoes: list[str | None] = []
        self._mensagens: dict[str, list[dict[str, Any]]] = {}
        self._pendentes: list[tuple[float, str, dict[str, Any]]] = []
        self._n = 0  # mensagens
        self._n_sessoes = 0
        self._trinco = threading.Lock()
        falso = self

        class Tratador(BaseHTTPRequestHandler):
            def log_message(self, *a: Any) -> None:  # sem ruído no stderr
                pass

            def _responder(self, codigo: int, corpo: Any = None) -> None:
                dados = b"" if corpo is None else json.dumps(corpo).encode()
                self.send_response(codigo)
                if dados:
                    self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(dados)))
                self.end_headers()
                if dados:
                    self.wfile.write(dados)

            def _tratar(self, metodo: str) -> None:
                caminho = self.path.split("?", 1)[0]
                n = int(self.headers.get("Content-Length") or 0)
                bruto = self.rfile.read(n) if n else b""
                auth = self.headers.get("Authorization")
                with falso._trinco:
                    falso.pedidos.append((metodo, caminho))
                    falso.autorizacoes.append(auth)
                esperado = "Basic " + base64.b64encode(f"opencode:{falso.senha}".encode()).decode()
                if auth != esperado:
                    self._responder(401, {"error": "unauthorized"})
                    return
                corpo = json.loads(bruto) if bruto else None
                self._responder(*falso._rota(metodo, caminho, corpo))

            def do_GET(self) -> None:
                self._tratar("GET")

            def do_POST(self) -> None:
                self._tratar("POST")

            def do_DELETE(self) -> None:
                self._tratar("DELETE")

            def do_PATCH(self) -> None:
                self._tratar("PATCH")

        self._http = ThreadingHTTPServer(("127.0.0.1", 0), Tratador)
        self._http.daemon_threads = True
        self.url = f"http://127.0.0.1:{self._http.server_address[1]}"
        self._fio = threading.Thread(target=self._http.serve_forever, daemon=True)
        self._fio.start()

    def fechar(self) -> None:
        self._http.shutdown()
        self._http.server_close()

    def apagar_sessao(self, sid: str) -> None:
        """Simula uma sessão apagada no opencode: as rotas dela passam a dar 404."""
        with self._trinco:
            self._mensagens.pop(sid, None)

    def metodos(self, metodo: str) -> list[str]:
        return [c for m, c in self.pedidos if m == metodo]

    def _publicar(self) -> None:
        agora = time.monotonic()
        prontas = [p for p in self._pendentes if p[0] <= agora]
        self._pendentes = [p for p in self._pendentes if p[0] > agora]
        for _, sid, msg in prontas:
            self._mensagens[sid].append(msg)

    def _rota(self, metodo: str, caminho: str, corpo: Any) -> tuple[int, Any]:
        partes = caminho.strip("/").split("/")
        with self._trinco:
            self._publicar()
            if metodo == "POST" and partes == ["api", "session"]:
                self._n_sessoes += 1
                sid = f"ses_{self._n_sessoes}"
                self._mensagens[sid] = []
                self.agentes.append((corpo or {}).get("agent"))
                return 200, {"data": {"id": sid}}
            if len(partes) >= 4 and partes[:2] == ["api", "session"] and partes[2] in self._mensagens:
                sid = partes[2]
                if metodo == "POST" and partes[3:] == ["prompt"] and self.erro_http is not None:
                    return self.erro_http
                if metodo == "POST" and partes[3:] == ["prompt"]:
                    texto = (corpo or {}).get("text", "")
                    self.textos.append((sid, texto))
                    self._n += 1
                    self._mensagens[sid].append({"id": f"msg_u{self._n}", "type": "user",
                                                 "content": [{"type": "text", "text": texto}]})
                    i = min(len(self.textos), len(self.respostas)) - 1
                    if self.erro_modelo is not None:
                        resp = {"id": f"msg_a{self._n}", "type": "assistant", "finish": "error",
                                "error": self.erro_modelo, "content": []}
                    else:
                        resp = {"id": f"msg_a{self._n}", "type": "assistant", "finish": "stop",
                                "content": [{"type": "text", "text": self.respostas[i]}]}
                    self._pendentes.append((time.monotonic() + self.atraso, sid, resp))
                    self._publicar()
                    return 200, {"data": {"ok": True}}
                if metodo == "GET" and partes[3:] == ["message"]:
                    return 200, {"data": list(reversed(self._mensagens[sid]))}
                if metodo == "POST" and partes[3:] == ["interrupt"]:
                    self.interrompidas.append(sid)
                    self._pendentes = [p for p in self._pendentes if p[1] != sid]
                    return 200, {"data": True}
            if (metodo == "POST" and len(partes) == 5 and partes[:3] == ["api", "experimental", "session"]
                    and partes[4] == "wait"):
                return (204, None) if partes[3] in self._mensagens else (404, {"_tag": "NotFoundError"})
        return 404, {"error": "not found"}
