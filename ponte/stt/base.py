"""Interface dos motores de STT (RF-PON-03, RF-PON-10)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, runtime_checkable

from ..config import Lingua


class ErroSTT(Exception):
    """O motor de STT falhou (binário em falta, erro de execução, saída inválida)."""


@dataclass(frozen=True)
class Transcricao:
    """Texto transcrito e língua detetada ("pt" ou "en", RF-PON-03)."""

    texto: str
    lingua: Lingua


@runtime_checkable
class MotorSTT(Protocol):
    async def transcrever(self, wav: Path) -> Transcricao:
        """Transcreve um WAV 16 kHz/mono/16 bits e deteta a língua."""
        ...
