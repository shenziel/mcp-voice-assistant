"""Interface dos motores de STT (RF-PON-03, RF-PON-10)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, runtime_checkable


# Marcas que o whisper escreve quando não há fala, p. ex. "[BLANK_AUDIO]" ou "(música)".
_ANOTACAO = re.compile(r"\[[^\]]*\]|\([^)]*\)|\*[^*]*\*")


def limpar_texto(texto: str) -> str:
    """Junta espaços e devolve "" se o texto só tiver anotações de não-fala (RF-PON-05)."""
    texto = " ".join(texto.split())
    if not _ANOTACAO.sub("", texto).strip(" .,!?…-"):
        return ""
    return texto


class ErroSTT(Exception):
    """O motor de STT falhou (binário em falta, erro de execução, saída inválida)."""


@dataclass(frozen=True)
class Transcricao:
    """Texto transcrito e língua detetada pelo motor (RF-PON-03).

    ``lingua`` é o código que o motor devolveu, em minúsculas (p. ex. "pt",
    "en", "zh"; "" se não a detetou). Só "pt" e "en" são aceites: para as
    outras, quem chama transcreve de novo com a língua forçada a
    ``[stt].lingua_alternativa`` (PROTOCOLO §8.3, regra 8).
    """

    texto: str
    lingua: str


@runtime_checkable
class MotorSTT(Protocol):
    async def transcrever(self, wav: Path, lingua: str | None = None) -> Transcricao:
        """Transcreve um WAV 16 kHz/mono/16 bits.

        Com ``lingua`` = ``None`` deteta a língua; com um código (p. ex. "pt")
        transcreve nessa língua, sem deteção (PROTOCOLO §8.3, regra 8).
        """
        ...
