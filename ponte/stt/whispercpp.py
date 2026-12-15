"""Motor de STT com o whisper.cpp (binário ``whisper-cli``) por subprocesso.

Corre ``whisper-cli -l auto -oj`` para detetar a língua automaticamente
(RF-PON-03) e lê o JSON produzido. A língua é devolvida tal como o motor a
deteta (p. ex. "zh"); quem chama decide o que fazer com línguas que não sejam
pt/en (PROTOCOLO §8.3, regra 8). Com uma língua forçada (segunda passagem da
regra 8), troca ``-l auto`` por ``-l <língua>``.
"""

from __future__ import annotations

import asyncio
import json
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any

from ..config import ConfigWhisperCpp
from ..processos import terminar_processo
from .base import ErroSTT, Transcricao, limpar_texto

__all__ = ["MotorWhisperCpp", "interpretar_json", "limpar_texto"]

# Código de língua aceite pelo whisper-cli em "-l" (p. ex. "pt", "en", "yue").
_RE_LINGUA = re.compile(r"[a-z]{2,3}")


def interpretar_json(dados: dict[str, Any]) -> Transcricao:
    """Extrai texto e língua detetada (em minúsculas, "" se faltar) do JSON do ``whisper-cli -oj``."""
    try:
        segmentos = dados["transcription"]
        texto = "".join(str(s.get("text", "")) for s in segmentos)
    except (KeyError, TypeError, AttributeError) as e:
        raise ErroSTT(f"JSON do whisper-cli sem 'transcription': {e}") from e
    resultado = dados.get("result")
    detetada = str(resultado.get("language", "")) if isinstance(resultado, dict) else ""
    return Transcricao(limpar_texto(texto), detetada.strip().lower())


def _validar_lingua(lingua: str | None) -> None:
    if lingua is not None and not (isinstance(lingua, str) and _RE_LINGUA.fullmatch(lingua)):
        raise ErroSTT(f"língua inválida para o whisper-cli: {lingua!r}")


class MotorWhisperCpp:
    def __init__(self, cfg: ConfigWhisperCpp) -> None:
        self.cfg = cfg

    def comando(self, wav: Path, prefixo_saida: Path, lingua: str | None = None) -> list[str]:
        """Linha de comando do ``whisper-cli``: ``-l auto`` ou ``-l <lingua>`` se forçada."""
        _validar_lingua(lingua)
        return [
            self.cfg.binario,
            "-m", str(self.cfg.modelo),
            "-f", str(wav),
            "-l", lingua if lingua is not None else "auto",
            "-t", str(self.cfg.threads),
            "-nt",
            "-np",
            "-oj",
            "-of", str(prefixo_saida),
        ]

    async def transcrever(self, wav: Path, lingua: str | None = None) -> Transcricao:
        _validar_lingua(lingua)
        if shutil.which(self.cfg.binario) is None:
            raise ErroSTT(f"binário do whisper.cpp não encontrado: {self.cfg.binario}")
        if not self.cfg.modelo.is_file():
            raise ErroSTT(f"modelo do whisper.cpp não encontrado: {self.cfg.modelo}")
        with tempfile.TemporaryDirectory(prefix="ponte-stt-") as tmp:
            prefixo = Path(tmp) / "saida"
            try:
                proc = await asyncio.create_subprocess_exec(
                    *self.comando(wav, prefixo, lingua),
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
            except OSError as e:
                raise ErroSTT(f"não consegui executar {self.cfg.binario}: {e}") from e
            try:
                _, err = await asyncio.wait_for(proc.communicate(), self.cfg.tempo_limite)
            except TimeoutError as e:
                raise ErroSTT(f"whisper-cli excedeu {self.cfg.tempo_limite} s") from e
            finally:
                # Tempo esgotado ou cancelamento: não deixar o processo órfão.
                await terminar_processo(proc)
            if proc.returncode != 0:
                raise ErroSTT(
                    f"whisper-cli terminou com código {proc.returncode}: "
                    f"{err.decode(errors='replace').strip()[-500:]}"
                )
            ficheiro = prefixo.with_suffix(".json")
            try:
                dados = json.loads(ficheiro.read_bytes().decode("utf-8", errors="replace"))
            except (OSError, json.JSONDecodeError) as e:
                raise ErroSTT(f"não consegui ler a saída JSON do whisper-cli: {e}") from e
        return interpretar_json(dados)
