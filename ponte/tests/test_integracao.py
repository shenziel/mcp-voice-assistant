"""Testes com motores e opencode reais (marcador ``integracao``).

São saltados, com a razão visível em ``pytest -rs``, quando falta
``whisper-cli``, ``piper``, ``ffmpeg``, os modelos/vozes ou o servidor em
``OPENCODE_URL`` (por omissão o ``[opencode].url``).
Usam ``ponte/ponte.toml`` se existir; senão ``ponte/ponte.toml.example``.

Os do opencode (versão testada: 2.6.4) usam o agente ``[opencode].agente``
(por omissão ``voz``) e criam sessões nesse servidor, que ficam no histórico
dele (a ponte nunca apaga sessões). Para não tocar num opencode de trabalho,
só correm com ``PONTE_TESTES_REAIS=1`` explícito; sem isso são saltados.
RF-CON-01, RF-ERR-04, RF-CFG-06.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import socket
import subprocess
import urllib.parse
from dataclasses import replace
from pathlib import Path

import pytest

from ponte.audio import validar_wav_entrada, wav_valido
from ponte.config import CONFIG_POR_OMISSAO, PASTA_PONTE, Config, carregar_config
from ponte.conversas import formatar_pergunta
from ponte.opencode_cliente import ClienteOpencode, ErroOpencode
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
    # Só com PONTE_TESTES_REAIS=1: o .env.example aponta para o opencode-voz real
    # (127.0.0.1:4096), e estes testes criam sessões no histórico dele.
    if os.environ.get("PONTE_TESTES_REAIS") != "1":
        pytest.skip("testes reais do opencode desligados (define PONTE_TESTES_REAIS=1 para os correr)")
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
    t = asyncio.run(MotorWhisperCpp(c.whispercpp).transcrever(wav))
    assert t.texto and t.lingua == lingua


def test_opencode_real_responde() -> None:
    c = _config()
    _exigir_opencode(c)
    r = asyncio.run(ClienteOpencode(c.opencode).perguntar("Responde apenas com a palavra: olá"))
    assert r.strip()


def test_opencode_real_usa_o_agente_configurado() -> None:
    """A sessão é criada com ``[opencode].agente`` e a resposta vem desse agente;
    a pergunta leva a indicação da língua (``[lingua: pt] ...``)."""
    c = _config()
    _exigir_opencode(c)
    assert c.opencode.agente  # nunca o agente por omissão do opencode (RF-CON-04)
    cli = ClienteOpencode(c.opencode)

    async def correr() -> tuple[str, set[object]]:
        prazo = asyncio.get_running_loop().time() + c.opencode.tempo_limite
        sid = await cli.criar_sessao("ponte de voz (teste do agente)", prazo=prazo)
        texto = await cli.enviar_mensagem(
            sid, formatar_pergunta("Responde apenas com a palavra: olá", "pt"), prazo=prazo, conhecidas=())
        mensagens = await cli._ler_mensagens(sid, prazo=prazo)
        agentes = {m.get("agent") for m in mensagens if m.get("type") == "assistant"}
        return texto, agentes

    texto, agentes = asyncio.run(correr())
    assert texto.strip()
    assert agentes == {c.opencode.agente}


def test_opencode_real_interromper() -> None:
    """``interromper`` para uma resposta longa: o ``wait`` volta pouco depois
    (RF-ERR-04, PROTOCOLO §9.3 regras 1 e 5). Numa sessão parada, não falha."""
    c = _config()
    _exigir_opencode(c)
    cli = ClienteOpencode(c.opencode)

    async def correr() -> float:
        ciclo = asyncio.get_running_loop()
        prazo = ciclo.time() + c.opencode.tempo_limite
        sid = await cli.criar_sessao("ponte de voz (teste de interromper)", prazo=prazo)
        # A rota existe (um 404 levantaria ErroOpencode) e aceita uma sessão parada.
        await cli._pedido("POST", f"/api/session/{sid}/interrupt", prazo=ciclo.time() + 5)
        pergunta = formatar_pergunta("Escreve os números de 1 a 2000 por extenso, um por linha.", "pt")
        await cli._pedido("POST", f"/api/session/{sid}/prompt", {"text": pergunta}, prazo=prazo)
        await asyncio.sleep(1.5)
        inicio = ciclo.time()
        await cli.interromper(sid)
        await cli._pedido("POST", f"/api/experimental/session/{sid}/wait", prazo=ciclo.time() + 15)
        return ciclo.time() - inicio

    try:
        assert asyncio.run(correr()) < 15
    except ErroOpencode as e:
        pytest.fail(f"o opencode falhou: {e}")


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


def test_opencode_real_saltado_sem_ponte_testes_reais(monkeypatch: pytest.MonkeyPatch) -> None:
    """Problema 7: sem PONTE_TESTES_REAIS=1 nem se tenta ligar ao opencode."""
    monkeypatch.delenv("PONTE_TESTES_REAIS", raising=False)
    tentativas: list[object] = []
    monkeypatch.setattr(socket, "create_connection", lambda *a, **k: tentativas.append(a))
    with pytest.raises(pytest.skip.Exception, match="PONTE_TESTES_REAIS"):
        _exigir_opencode(Config())
    assert tentativas == []
