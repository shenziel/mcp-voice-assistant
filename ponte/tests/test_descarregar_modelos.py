"""Testes do scripts/descarregar_modelos.sh (RF-PON-10; revisão M7 da "dockerização").

Corre uma cópia do script numa pasta temporária, com um `curl` falso no PATH e
com os SHA-256 trocados pelos do conteúdo que o `curl` falso escreve. Verifica:
- interrupção (INT/TERM) a meio de um download apaga o `.parcial`, mantém os
  ficheiros finais já verificados e termina pelo sinal (re-sinalização);
- checksum errado: código 1, sem `.parcial` nem ficheiro no destino;
- falta de `curl`: erro claro e código 1.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import signal
import subprocess
import time
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "descarregar_modelos.sh"

pytestmark = [
    pytest.mark.skipif(not SCRIPT.is_file(), reason="scripts/ não existe (imagem base/dev não o inclui)"),
    pytest.mark.skipif(shutil.which("bash") is None or shutil.which("sha256sum") is None,
                       reason="precisa de bash e sha256sum"),
]

CONTEUDO = b"conteudo-de-teste\n"
SHA_OK = hashlib.sha256(CONTEUDO).hexdigest()

# curl falso: escreve CONTEUDO no ficheiro de -o; se o URL contiver "lento",
# escreve parte, cria um marcador e fica à espera (para se poder interromper).
CURL_FALSO = """#!/usr/bin/env bash
out=""; url=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    -o) out="$2"; shift 2;;
    --retry|--proto) shift 2;;
    -*) shift;;
    *) url="$1"; shift;;
  esac
done
if [[ "$url" == *lento* ]]; then
  printf 'meio' > "$out"
  : > "${MARCADOR}"
  sleep 30
fi
printf 'conteudo-de-teste\\n' > "$out"
"""


def _preparar(tmp_path: Path, segundo_url: str, segundo_sha: str) -> tuple[Path, dict[str, str]]:
    raiz = tmp_path / "ponte"
    (raiz / "scripts").mkdir(parents=True)
    texto = SCRIPT.read_text(encoding="utf-8")
    inicio = texto.index("FICHEIROS=(")
    fim = texto.index(")\n", inicio) + 2
    novo = (
        "FICHEIROS=(\n"
        f'  "modelos/a.bin|https://exemplo.invalid/rapido|{SHA_OK}"\n'
        f'  "vozes/b.onnx|https://exemplo.invalid/{segundo_url}|{segundo_sha}"\n'
        ")\n"
    )
    script = raiz / "scripts" / "descarregar_modelos.sh"
    script.write_text(texto[:inicio] + novo + texto[fim:], encoding="utf-8")
    script.chmod(0o755)

    binarios = tmp_path / "bin"
    binarios.mkdir()
    curl = binarios / "curl"
    curl.write_text(CURL_FALSO, encoding="utf-8")
    curl.chmod(0o755)

    env = dict(os.environ)
    env["PATH"] = f"{binarios}:{env.get('PATH', '')}"
    env["MARCADOR"] = str(tmp_path / "marcador")
    return raiz, env


@pytest.mark.parametrize("sinal", [signal.SIGINT, signal.SIGTERM])
def test_interrupcao_apaga_parcial_e_mantem_finais(tmp_path: Path, sinal: signal.Signals) -> None:
    raiz, env = _preparar(tmp_path, "lento", SHA_OK)
    marcador = Path(env["MARCADOR"])
    # Sessão própria: o sinal vai para o grupo (bash + curl falso), como o Ctrl-C.
    proc = subprocess.Popen(["bash", str(raiz / "scripts" / "descarregar_modelos.sh")], env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
    try:
        limite = time.monotonic() + 10
        while not marcador.exists():
            assert proc.poll() is None, proc.communicate()
            assert time.monotonic() < limite, "o curl falso não arrancou"
            time.sleep(0.05)
        assert (raiz / "vozes" / "b.onnx.parcial").exists()
        os.killpg(proc.pid, sinal)
        proc.wait(timeout=10)
    finally:
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()

    # Re-sinalização: o processo termina pelo próprio sinal (não por exit 0/1).
    assert proc.returncode == -sinal
    assert not (raiz / "vozes" / "b.onnx.parcial").exists()
    assert not (raiz / "vozes" / "b.onnx").exists()
    final = raiz / "modelos" / "a.bin"
    assert final.read_bytes() == CONTEUDO


def test_checksum_errado_falha_sem_deixar_ficheiros(tmp_path: Path) -> None:
    raiz, env = _preparar(tmp_path, "rapido2", "0" * 64)
    r = subprocess.run(["bash", str(raiz / "scripts" / "descarregar_modelos.sh")], env=env,
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 1
    assert "não bate" in r.stderr
    assert (raiz / "modelos" / "a.bin").read_bytes() == CONTEUDO
    assert not (raiz / "vozes" / "b.onnx").exists()
    assert not (raiz / "vozes" / "b.onnx.parcial").exists()
    # Segunda execução: idempotente para o ficheiro válido.
    r2 = subprocess.run(["bash", str(raiz / "scripts" / "descarregar_modelos.sh")], env=env,
                        capture_output=True, text=True, timeout=30)
    assert "ok (já existe): modelos/a.bin" in r2.stdout


def test_sem_curl_da_erro_claro(tmp_path: Path) -> None:
    raiz, env = _preparar(tmp_path, "rapido2", SHA_OK)
    # PATH só com um bash e sha256sum (sem curl).
    so = tmp_path / "so"
    so.mkdir()
    for nome in ("bash", "sha256sum", "dirname", "cut", "mkdir"):
        caminho = shutil.which(nome)
        assert caminho
        (so / nome).symlink_to(caminho)
    env["PATH"] = str(so)
    r = subprocess.run([str(so / "bash"), str(raiz / "scripts" / "descarregar_modelos.sh")], env=env,
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 1
    assert "falta o comando 'curl'" in r.stderr
    assert not (raiz / "modelos").exists()
