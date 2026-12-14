"""Testes de integração entre componentes (firmware <-> ponte).

Correr a partir da raiz do repositório, com o venv da ponte::

    PYTHONDONTWRITEBYTECODE=1 ponte/.venv/bin/python -m pytest tests -q -rs -p no:cacheprovider

O dispositivo simulado compila o código real do firmware
(``firmware/lib/logica/src/protocolo.cpp``) com o ArduinoJson do env ``native``;
os testes que dependem dele são saltados se faltar o ``g++`` ou o ArduinoJson
(corre antes ``pio test -e native`` em ``firmware/``).
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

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

    def ola(self, token: str, mac: str = "0011223344a1", firmware: str = "0.2.0") -> str:
        return self._correr("ola", token, mac, firmware)

    def ping(self, id_: int = -1) -> str:
        return self._correr("ping", str(id_))

    def eco(self, texto: str, id_: int = -1) -> str:
        return self._correr("eco", str(id_), texto)

    def ler(self, json_texto: str) -> dict[str, object]:
        tipo, id_, versao, codigo, fecho, texto = self._correr("ler", json_texto).split("\t", 5)
        return {
            "tipo": tipo, "id": int(id_), "versao": int(versao),
            "codigo": codigo, "fecho": int(fecho), "texto": texto,
        }

    def constantes(self) -> dict[str, int]:
        valores: dict[str, int] = {}
        for linha in self._correr("constantes").splitlines():
            nome, _, valor = linha.partition("=")
            valores[nome] = int(valor)
        return valores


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
         str(FONTE_SIMULADO), str(LOGICA / "protocolo.cpp"), "-o", str(binario)],
        capture_output=True, text=True, timeout=180,
    )
    if r.returncode != 0:
        pytest.fail(f"o dispositivo simulado não compilou:\n{r.stderr}")
    return Dispositivo(binario)
