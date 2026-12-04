"""Validação e escrita de ficheiros WAV."""

from __future__ import annotations

import wave
from pathlib import Path

TAXA_ENTRADA = 16_000
CANAIS_ENTRADA = 1
BYTES_AMOSTRA_ENTRADA = 2


class ErroAudio(Exception):
    """Ficheiro de áudio ausente, ilegível ou num formato não suportado."""


def validar_wav_entrada(caminho: Path) -> float:
    """Confirma que ``caminho`` é WAV PCM 16 kHz, mono, 16 bits; devolve a duração em segundos."""
    if not caminho.is_file():
        raise ErroAudio(f"ficheiro de áudio não encontrado: {caminho}")
    try:
        with wave.open(str(caminho), "rb") as w:
            taxa, canais, largura, n = w.getframerate(), w.getnchannels(), w.getsampwidth(), w.getnframes()
    except (wave.Error, EOFError) as e:
        raise ErroAudio(f"{caminho} não é um WAV PCM válido: {e}") from e
    erros = []
    if taxa != TAXA_ENTRADA:
        erros.append(f"taxa {taxa} Hz (esperado {TAXA_ENTRADA} Hz)")
    if canais != CANAIS_ENTRADA:
        erros.append(f"{canais} canais (esperado mono)")
    if largura != BYTES_AMOSTRA_ENTRADA:
        erros.append(f"{largura * 8} bits (esperado 16 bits)")
    if erros:
        raise ErroAudio(
            f"formato de áudio não suportado em {caminho}: {', '.join(erros)}. "
            "Converte com: ffmpeg -i entrada -ar 16000 -ac 1 -c:a pcm_s16le saida.wav"
        )
    return n / taxa


def wav_valido(caminho: Path) -> bool:
    """Indica se ``caminho`` é um WAV legível com pelo menos uma amostra."""
    try:
        with wave.open(str(caminho), "rb") as w:
            return w.getnframes() > 0
    except (OSError, wave.Error, EOFError):
        return False


def escrever_silencio(destino: Path, segundos: float = 0.2, taxa: int = TAXA_ENTRADA) -> None:
    """Escreve um WAV mono 16 bits em silêncio (usado pelo motor TTS falso e nos testes)."""
    n = max(1, int(segundos * taxa))
    with wave.open(str(destino), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(taxa)
        w.writeframes(b"\x00\x00" * n)
