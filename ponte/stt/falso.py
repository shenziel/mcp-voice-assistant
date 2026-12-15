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
        self.linguas_forcadas: list[str | None] = []  # uma por chamada

    async def transcrever(self, wav: Path, lingua: str | None = None) -> Transcricao:
        """Devolve o texto configurado; com ``lingua`` forçada, devolve essa língua."""
        self.chamadas.append(wav)
        self.linguas_forcadas.append(lingua)
        return Transcricao(self.texto, lingua if lingua is not None else self.lingua)
