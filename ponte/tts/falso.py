"""Motor de TTS falso: escreve um WAV em silêncio e regista o pedido (testes, RF-PON-10)."""

from __future__ import annotations

from pathlib import Path

from ..audio import escrever_silencio
from ..config import Lingua


class MotorTTSFalso:
    def __init__(self) -> None:
        self.pedidos: list[tuple[str, Lingua, Path]] = []

    async def sintetizar(self, texto: str, lingua: Lingua, destino: Path) -> None:
        self.pedidos.append((texto, lingua, destino))
        escrever_silencio(destino)
