"""Validação do WAV de entrada (16 kHz, mono, 16 bits)."""

from pathlib import Path

import pytest

from ponte.audio import ErroAudio, escrever_silencio, validar_wav_entrada, wav_valido
from ponte.tests.conftest import escrever_wav


def test_wav_valido(tmp_path: Path) -> None:
    assert validar_wav_entrada(escrever_wav(tmp_path / "a.wav", segundos=0.5)) == pytest.approx(0.5)


@pytest.mark.parametrize(
    ("kwargs", "mensagem"),
    [
        ({"taxa": 44_100}, "44100 Hz"),
        ({"canais": 2}, "mono"),
        ({"largura": 1}, "8 bits"),
    ],
)
def test_formato_errado(tmp_path: Path, kwargs: dict, mensagem: str) -> None:
    with pytest.raises(ErroAudio, match=mensagem):
        validar_wav_entrada(escrever_wav(tmp_path / "a.wav", **kwargs))


def test_nao_e_wav(tmp_path: Path) -> None:
    p = tmp_path / "a.wav"
    p.write_bytes(b"isto nao e um wav")
    with pytest.raises(ErroAudio, match="não é um WAV"):
        validar_wav_entrada(p)


def test_ficheiro_em_falta(tmp_path: Path) -> None:
    with pytest.raises(ErroAudio, match="não encontrado"):
        validar_wav_entrada(tmp_path / "x.wav")


def test_escrever_silencio(tmp_path: Path) -> None:
    p = tmp_path / "s.wav"
    escrever_silencio(p)
    assert wav_valido(p)
    assert not wav_valido(tmp_path / "nada.wav")
