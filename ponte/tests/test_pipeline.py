"""Caminho completo com motores falsos e opencode falso.

RF-PON-03, RF-PON-05, RF-PON-06, RF-PON-07, RF-PON-10, RF-ERR-04.
"""

import asyncio
from pathlib import Path

import pytest

from ponte.audio import ErroAudio, wav_valido
from ponte.config import Config
from ponte.motores import ErroMotorDesconhecido
from ponte.pipeline import (
    INSTRUCOES,
    MENSAGEM_TEMPO_LIMITE,
    NAO_PERCEBI,
    Pipeline,
    construir_prompt,
)
from ponte.tests.conftest import ServidorFalso, config_falsa, escrever_wav
from ponte.tts.falso import MotorTTSFalso


def _correr(cfg: Config, entrada: Path, saida: Path) -> tuple:
    p = Pipeline.de_config(cfg)
    r = asyncio.run(p.processar(entrada, saida))
    assert isinstance(p.tts, MotorTTSFalso)
    return r, p.tts


def test_caminho_completo_pt(opencode_falso: ServidorFalso, wav_entrada: Path, tmp_path: Path) -> None:
    opencode_falso.estado.resposta = "São três da tarde."
    saida = tmp_path / "saida.wav"
    r, tts = _correr(config_falsa(opencode_falso.url, "Que horas são?", "pt"), wav_entrada, saida)
    assert (r.transcricao, r.lingua, r.resposta, r.estado) == ("Que horas são?", "pt", "São três da tarde.", "ok")
    assert tts.pedidos == [("São três da tarde.", "pt", saida)]
    assert wav_valido(saida)
    prompt = next(p.corpo["text"] for p in opencode_falso.estado.pedidos if p.caminho.endswith("/prompt"))
    assert "português europeu" in prompt and prompt.endswith("Pergunta: Que horas são?")


def test_caminho_completo_en(opencode_falso: ServidorFalso, wav_entrada: Path, tmp_path: Path) -> None:
    opencode_falso.estado.resposta = "It is three o'clock."
    saida = tmp_path / "saida.wav"
    r, tts = _correr(config_falsa(opencode_falso.url, "What time is it?", "en"), wav_entrada, saida)
    assert (r.lingua, r.resposta, r.estado) == ("en", "It is three o'clock.", "ok")
    assert tts.pedidos[0][1] == "en"
    prompt = next(p.corpo["text"] for p in opencode_falso.estado.pedidos if p.caminho.endswith("/prompt"))
    assert "Answer in English" in prompt and prompt.endswith("Question: What time is it?")


@pytest.mark.parametrize("texto", ["", "   "])
def test_transcricao_vazia_nao_chama_opencode(
    opencode_falso: ServidorFalso, wav_entrada: Path, tmp_path: Path, texto: str
) -> None:
    saida = tmp_path / "saida.wav"
    r, tts = _correr(config_falsa(opencode_falso.url, texto), wav_entrada, saida)
    assert (r.estado, r.resposta) == ("vazio", NAO_PERCEBI)
    assert opencode_falso.estado.pedidos == []
    assert tts.pedidos[0][0] == NAO_PERCEBI
    assert wav_valido(saida)


@pytest.mark.parametrize("lingua", ["pt", "en"])
def test_tempo_limite_devolve_wav_com_mensagem_de_falha(
    opencode_falso: ServidorFalso, wav_entrada: Path, tmp_path: Path, lingua: str
) -> None:
    opencode_falso.estado.atraso_wait = 2.0
    saida = tmp_path / "saida.wav"
    r, tts = _correr(config_falsa(opencode_falso.url, "pergunta", lingua, tempo_limite=0.4), wav_entrada, saida)
    assert r.estado == "tempo_limite"
    assert r.resposta == MENSAGEM_TEMPO_LIMITE[lingua]  # type: ignore[index]
    assert tts.pedidos == [(MENSAGEM_TEMPO_LIMITE[lingua], lingua, saida)]  # type: ignore[index]
    assert wav_valido(saida)


def test_opencode_em_baixo_devolve_mensagem_falada(wav_entrada: Path, tmp_path: Path) -> None:
    r, tts = _correr(config_falsa("http://127.0.0.1:9", "olá"), wav_entrada, tmp_path / "s.wav")
    assert r.estado == "falha_opencode" and r.erro
    assert len(tts.pedidos) == 1


@pytest.mark.parametrize("kwargs", [{"taxa": 44_100}, {"canais": 2}, {"largura": 1}])
def test_wav_de_entrada_invalido(opencode_falso: ServidorFalso, tmp_path: Path, kwargs: dict) -> None:
    entrada = escrever_wav(tmp_path / "e.wav", **kwargs)
    p = Pipeline.de_config(config_falsa(opencode_falso.url))
    with pytest.raises(ErroAudio, match="formato de áudio não suportado"):
        asyncio.run(p.processar(entrada, tmp_path / "s.wav"))
    assert opencode_falso.estado.pedidos == []


def test_motor_desconhecido(tmp_path: Path) -> None:
    with pytest.raises(ErroMotorDesconhecido, match="desconhecido"):
        Pipeline.de_config(Config(stt="nao-existe"))


@pytest.mark.parametrize("lingua", ["pt", "en"])
def test_prompt_pede_resposta_curta_na_lingua(lingua: str) -> None:
    p = construir_prompt("x", lingua)  # type: ignore[arg-type]
    assert p.startswith(INSTRUCOES[lingua])  # type: ignore[index]
