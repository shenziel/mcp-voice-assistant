"""Testes com motores e opencode reais (marcador ``integracao``).

São saltados, com a razão visível em ``pytest -rs``, quando falta
``whisper-cli``, ``piper``, ``ffmpeg``, os modelos/vozes ou o servidor em
``OPENCODE_URL`` (por omissão ``http://localhost:4096``).
Usam ``ponte/ponte.toml`` se existir; senão ``ponte/ponte.toml.example``.
"""

from __future__ import annotations

import asyncio
import shutil
import socket
import subprocess
import urllib.parse
from dataclasses import replace
from pathlib import Path

import pytest

from ponte.audio import validar_wav_entrada, wav_valido
from ponte.config import CONFIG_POR_OMISSAO, PASTA_PONTE, Config, carregar_config
from ponte.opencode_cliente import ClienteOpencode
from ponte.pipeline import Pipeline
from ponte.stt.whispercpp import MotorWhisperCpp
from ponte.tts.piper import MotorPiper

pytestmark = pytest.mark.integracao

FRASES = {"pt": "Olá, qual é a capital de Portugal?", "en": "Hello, what is the capital of France?"}


def _config() -> Config:
    caminho = CONFIG_POR_OMISSAO if CONFIG_POR_OMISSAO.is_file() else PASTA_PONTE / "ponte.toml.example"
    # carregar_config já aplica OPENCODE_URL (ambiente ou .env).
    return carregar_config(caminho)


def _exigir_whisper(c: Config) -> None:
    if shutil.which(c.whispercpp.binario) is None:
        pytest.skip(f"whisper-cli não encontrado ({c.whispercpp.binario!r} não está no PATH)")
    if not c.whispercpp.modelo.is_file():
        pytest.skip(f"modelo do whisper.cpp em falta: {c.whispercpp.modelo}")


def _exigir_piper(c: Config) -> None:
    if shutil.which(c.piper.binario) is None:
        pytest.skip(f"piper não encontrado ({c.piper.binario!r} não está no PATH)")
    for l in ("pt", "en"):
        v = c.piper.vozes.get(l)
        if v is None or not v.is_file():
            pytest.skip(f"voz do Piper para {l!r} em falta: {v}")


def _exigir_ffmpeg() -> None:
    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg não encontrado no PATH")


def _exigir_opencode(c: Config) -> None:
    u = urllib.parse.urlsplit(c.opencode.url)
    try:
        with socket.create_connection((u.hostname or "localhost", u.port or 80), timeout=1):
            pass
    except OSError:
        pytest.skip(f"servidor opencode indisponível em {c.opencode.url} (define OPENCODE_URL)")


def _gravar_pergunta(c: Config, lingua: str, pasta: Path) -> Path:
    """Sintetiza a pergunta com o Piper e converte-a para 16 kHz/mono/16 bits com o ffmpeg."""
    bruto = pasta / f"bruto_{lingua}.wav"
    asyncio.run(MotorPiper(c.piper).sintetizar(FRASES[lingua], lingua, bruto))  # type: ignore[arg-type]
    final = pasta / f"pergunta_{lingua}.wav"
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-i", str(bruto), "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", str(final)],
        check=True,
    )
    validar_wav_entrada(final)
    return final


@pytest.mark.parametrize("lingua", ["pt", "en"])
def test_piper_real(tmp_path: Path, lingua: str) -> None:
    c = _config()
    _exigir_piper(c)
    destino = tmp_path / "s.wav"
    asyncio.run(MotorPiper(c.piper).sintetizar(FRASES[lingua], lingua, destino))  # type: ignore[arg-type]
    assert wav_valido(destino)


@pytest.mark.parametrize("lingua", ["pt", "en"])
def test_whisper_real_deteta_lingua(tmp_path: Path, lingua: str) -> None:
    c = _config()
    _exigir_whisper(c)
    _exigir_piper(c)
    _exigir_ffmpeg()
    wav = _gravar_pergunta(c, lingua, tmp_path)
    t = asyncio.run(MotorWhisperCpp(c.whispercpp, c.lingua_por_omissao).transcrever(wav))
    assert t.texto and t.lingua == lingua


def test_opencode_real_responde() -> None:
    c = _config()
    _exigir_opencode(c)
    r = asyncio.run(ClienteOpencode(c.opencode).perguntar("Responde apenas com a palavra: olá"))
    assert r.strip()


@pytest.mark.parametrize("lingua", ["pt", "en"])
def test_pipeline_real(tmp_path: Path, lingua: str) -> None:
    c = _config()
    _exigir_whisper(c)
    _exigir_piper(c)
    _exigir_ffmpeg()
    _exigir_opencode(c)
    c = replace(c, stt="whispercpp", tts="piper")
    entrada = _gravar_pergunta(c, lingua, tmp_path)
    r = asyncio.run(Pipeline.de_config(c).processar(entrada, tmp_path / "saida.wav"))
    assert r.estado == "ok" and r.lingua == lingua and r.resposta
    assert wav_valido(r.wav_saida)
