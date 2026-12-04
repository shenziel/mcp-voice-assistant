"""Fábrica de motores e troca por configuração (RF-PON-10)."""

from pathlib import Path

import pytest

from ponte.config import Config, carregar_config
from ponte.motores import ErroMotorDesconhecido, criar_stt, criar_tts
from ponte.stt.falso import MotorSTTFalso
from ponte.stt.whispercpp import MotorWhisperCpp
from ponte.tts.falso import MotorTTSFalso
from ponte.tts.piper import MotorPiper


def test_nomes_conhecidos() -> None:
    assert isinstance(criar_stt(Config(stt="whispercpp")), MotorWhisperCpp)
    assert isinstance(criar_stt(Config(stt="falso")), MotorSTTFalso)
    assert isinstance(criar_tts(Config(tts="piper")), MotorPiper)
    assert isinstance(criar_tts(Config(tts="falso")), MotorTTSFalso)


def test_stt_desconhecido_da_erro_claro() -> None:
    with pytest.raises(ErroMotorDesconhecido, match=r"STT desconhecido: 'vosk'.*falso, whispercpp"):
        criar_stt(Config(stt="vosk"))


def test_tts_desconhecido_da_erro_claro() -> None:
    with pytest.raises(ErroMotorDesconhecido, match=r"TTS desconhecido: 'coqui'.*falso, piper"):
        criar_tts(Config(tts="coqui"))


def test_trocar_motor_no_toml_sem_alterar_codigo(tmp_path: Path) -> None:
    toml = tmp_path / "ponte.toml"
    toml.write_text('[motores]\nstt = "whispercpp"\ntts = "piper"\n')
    c = carregar_config(toml)
    assert isinstance(criar_stt(c), MotorWhisperCpp)
    assert isinstance(criar_tts(c), MotorPiper)

    toml.write_text('[motores]\nstt = "falso"\ntts = "falso"\n[falso]\ntexto = "Hello"\nlingua = "en"\n')
    c = carregar_config(toml)
    stt = criar_stt(c)
    assert isinstance(stt, MotorSTTFalso) and stt.lingua == "en"
    assert isinstance(criar_tts(c), MotorTTSFalso)
