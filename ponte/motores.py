"""Fábrica de motores STT/TTS pelo nome na configuração (RF-PON-10).

Trocar ``[motores].stt`` ou ``[motores].tts`` no ``ponte.toml`` muda o motor
sem alterar código.
"""

from __future__ import annotations

from collections.abc import Callable

from .config import Config
from .stt.base import MotorSTT
from .stt.falso import MotorSTTFalso
from .stt.whispercpp import MotorWhisperCpp
from .tts.base import MotorTTS
from .tts.falso import MotorTTSFalso
from .tts.piper import MotorPiper


class ErroMotorDesconhecido(ValueError):
    """Nome de motor que não existe na fábrica."""


FABRICAS_STT: dict[str, Callable[[Config], MotorSTT]] = {
    "whispercpp": lambda c: MotorWhisperCpp(c.whispercpp, c.lingua_por_omissao),
    "falso": lambda c: MotorSTTFalso(c.falso.texto, c.falso.lingua),
}

FABRICAS_TTS: dict[str, Callable[[Config], MotorTTS]] = {
    "piper": lambda c: MotorPiper(c.piper),
    "falso": lambda c: MotorTTSFalso(),
}


def criar_stt(config: Config) -> MotorSTT:
    try:
        fabrica = FABRICAS_STT[config.stt]
    except KeyError:
        raise ErroMotorDesconhecido(
            f"motor de STT desconhecido: {config.stt!r} "
            f"(disponíveis: {', '.join(sorted(FABRICAS_STT))})"
        ) from None
    return fabrica(config)


def criar_tts(config: Config) -> MotorTTS:
    try:
        fabrica = FABRICAS_TTS[config.tts]
    except KeyError:
        raise ErroMotorDesconhecido(
            f"motor de TTS desconhecido: {config.tts!r} "
            f"(disponíveis: {', '.join(sorted(FABRICAS_TTS))})"
        ) from None
    return fabrica(config)
