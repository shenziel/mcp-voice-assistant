"""Interface dos motores de TTS (RF-PON-07, RF-PON-10)."""

from __future__ import annotations

from pathlib import Path
from typing import Protocol, runtime_checkable

from ..config import Lingua


class ErroTTS(Exception):
    """O motor de TTS falhou (binário ou voz em falta, erro de execução)."""


@runtime_checkable
class MotorTTS(Protocol):
    async def sintetizar(self, texto: str, lingua: Lingua, destino: Path) -> None:
        """Escreve em ``destino`` um WAV com ``texto`` falado com uma voz de ``lingua``."""
        ...
