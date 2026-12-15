"""Pedidos de áudio pelo WebSocket com o whisper.cpp real (marcador ``integracao``).

Fase 3, docs/PROTOCOLO.md v2 §8. Requisitos: RF-PON-02, RF-PON-03, RF-PON-04,
RF-PON-05. O áudio das frases é sintetizado com o Piper e convertido pelo
ffmpeg para PCM 16 kHz mono 16 bits, e depois enviado em blocos de 3200 bytes,
como a placa faz. São saltados, com a razão em ``pytest -rs``, se faltar
``whisper-cli``, o modelo, o ``piper``, as vozes ou o ``ffmpeg`` (o teste do
silêncio só precisa do whisper).
"""

from __future__ import annotations

import asyncio
import json
import secrets
import wave
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from websockets.asyncio.client import connect

from ponte.config import Config
from ponte.servidor import ServidorPonte
from ponte.tests.test_integracao import _config, _exigir_ffmpeg, _exigir_piper, _exigir_whisper, _gravar_pergunta

pytestmark = pytest.mark.integracao

TOKEN = secrets.token_hex(32)
PALAVRA_CHAVE = {"pt": "portugal", "en": "france"}
BLOCO = 3200


def _pedido_real(c: Config, pcm: bytes, pasta_tmp: Path) -> list[dict[str, Any]]:
    """Envia ``pcm`` como um pedido e devolve as mensagens até à terminal."""
    c = replace(c, stt="whispercpp", servidor=replace(
        c.servidor, escuta="127.0.0.1", porta=0, anunciar_mdns=False, tempo_inativo=150))
    pasta_tmp.mkdir(exist_ok=True)

    async def cenario() -> list[dict[str, Any]]:
        srv = ServidorPonte(c, TOKEN, pasta_tmp=pasta_tmp)
        await srv.iniciar()
        try:
            async with connect(f"ws://127.0.0.1:{srv.porta}/ws", compression=None) as ws:
                await ws.send(json.dumps({"tipo": "ola", "versao": 2, "token": TOKEN, "dispositivo": "teste-real"}))
                assert json.loads(await ws.recv())["tipo"] == "bem_vindo"
                await ws.send(json.dumps({"tipo": "audio_inicio", "pedido": 1, "formato": "pcm_s16le",
                                          "taxa": 16000, "canais": 1}))
                for i in range(0, len(pcm), BLOCO):
                    await ws.send(pcm[i:i + BLOCO])
                await ws.send(json.dumps({"tipo": "audio_fim", "pedido": 1, "motivo": "largado"}))
                msgs = []
                while True:
                    m = json.loads(await asyncio.wait_for(ws.recv(), srv.tempo_stt + 10))
                    msgs.append(m)
                    if m["tipo"] in ("transcricao", "erro"):
                        return msgs
        finally:
            await srv.parar()

    msgs = asyncio.run(cenario())
    assert not any(pasta_tmp.iterdir()), "o WAV temporário não foi apagado"
    return msgs


def _pcm(wav: Path) -> bytes:
    with wave.open(str(wav), "rb") as w:
        assert (w.getframerate(), w.getnchannels(), w.getsampwidth()) == (16000, 1, 2)
        return w.readframes(w.getnframes())


@pytest.mark.parametrize("lingua", ["pt", "en"])
def test_frase_real_transcrita_com_a_lingua_certa(tmp_path: Path, lingua: str) -> None:
    c = _config()
    _exigir_whisper(c)
    _exigir_piper(c)
    _exigir_ffmpeg()
    pcm = _pcm(_gravar_pergunta(c, lingua, tmp_path))
    estado, final = _pedido_real(c, pcm, tmp_path / "tmp")
    assert estado == {"tipo": "estado", "pedido": 1, "estado": "a_transcrever"}
    assert final["tipo"] == "transcricao", final
    assert final["lingua"] == lingua
    assert PALAVRA_CHAVE[lingua] in final["texto"].lower()


def test_silencio_real_da_nao_percebi(tmp_path: Path) -> None:
    """RF-PON-05, §8.3.7. Com 2 s de zeros o ``small`` inventava "you"
    (docs/DECISOES.md, 2026-12-14); agora o filtro de energia responde
    ``nao_percebi`` antes de chamar o whisper."""
    c = _config()
    _exigir_whisper(c)
    estado, final = _pedido_real(c, b"\x00\x00" * 32_000, tmp_path / "tmp")  # 2 s
    assert estado["tipo"] == "estado"
    assert (final["tipo"], final.get("codigo")) == ("erro", "nao_percebi"), final
