"""Motor de STT falso: devolve sempre o texto e a língua configurados (testes, RF-PON-10)."""

from __future__ import annotations

from pathlib import Path

from ..config import Lingua
from .base import Transcricao


class MotorSTTFalso:
    def __init__(self, texto: str, lingua: Lingua) -> None:
        self.texto = texto
        self.lingua: Lingua = lingua
        self.chamadas: list[Path] = []

    async def transcrever(self, wav: Path) -> Transcricao:
        self.chamadas.append(wav)
        return Transcricao(self.texto, self.lingua)
