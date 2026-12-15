"""Testes de integração entre componentes (firmware <-> ponte).

Correr a partir da raiz do repositório, com o venv da ponte::

    PYTHONDONTWRITEBYTECODE=1 ponte/.venv/bin/python -m pytest tests -q -rs -p no:cacheprovider

O dispositivo simulado compila o código real do firmware
(``protocolo.cpp``, ``maquina_pedido.cpp`` e ``texto_ecra.cpp`` de
``firmware/lib/logica/src``) com o ArduinoJson do env ``native``;
os testes que dependem dele são saltados se faltar o ``g++`` ou o ArduinoJson
(corre antes ``pio test -e native`` em ``firmware/``).
"""

from __future__ import annotations

import shutil
import subprocess
import sys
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

    def ola(self, token: str, mac: str = "0011223344a1", firmware: str = "0.3.0") -> str:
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

    def __call__(self, comando: str) -> list[tuple[str, str]]:
        assert self._proc.stdin is not None and self._proc.stdout is not None
        self._proc.stdin.write(comando.replace("\n", " ") + "\n")
        self._proc.stdin.flush()
        acoes: list[tuple[str, str]] = []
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
        [compilador, "-std=c++17", "-Wall", "-Wextra", "-O1",
         f"-I{LOGICA}", f"-I{ARDUINOJSON}",
         str(FONTE_SIMULADO), str(LOGICA / "protocolo.cpp"), str(LOGICA / "maquina_pedido.cpp"),
         str(LOGICA / "texto_ecra.cpp"), str(LOGICA / "captura_audio.cpp"), "-o", str(binario)],
        capture_output=True, text=True, timeout=180,
    )
    if r.returncode != 0:
        pytest.fail(f"o dispositivo simulado não compilou:\n{r.stderr}")
    return Dispositivo(binario)
