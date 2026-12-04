"""Motor de STT com o whisper.cpp (binário ``whisper-cli``) por subprocesso.

Corre ``whisper-cli -l auto -oj`` para detetar a língua automaticamente
(RF-PON-03) e lê o JSON produzido. Línguas que não sejam pt/en são mapeadas
para a língua por omissão da configuração.
"""

from __future__ import annotations

import asyncio
import json
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any

from ..config import LINGUAS, ConfigWhisperCpp, Lingua
from ..processos import terminar_processo
from .base import ErroSTT, Transcricao

# Marcas que o whisper escreve quando não há fala, p. ex. "[BLANK_AUDIO]" ou "(música)".
_ANOTACAO = re.compile(r"\[[^\]]*\]|\([^)]*\)|\*[^*]*\*")


def limpar_texto(texto: str) -> str:
    """Junta espaços e devolve "" se o texto só tiver anotações de não-fala."""
    texto = " ".join(texto.split())
    if not _ANOTACAO.sub("", texto).strip(" .,!?…-"):
        return ""
    return texto


def interpretar_json(dados: dict[str, Any], lingua_por_omissao: Lingua) -> Transcricao:
    """Extrai texto e língua do JSON do ``whisper-cli -oj``."""
    try:
        segmentos = dados["transcription"]
        texto = "".join(str(s.get("text", "")) for s in segmentos)
    except (KeyError, TypeError, AttributeError) as e:
        raise ErroSTT(f"JSON do whisper-cli sem 'transcription': {e}") from e
    detetada = str(dados.get("result", {}).get("language", "")).lower()
    lingua: Lingua = detetada if detetada in LINGUAS else lingua_por_omissao  # type: ignore[assignment]
    return Transcricao(limpar_texto(texto), lingua)


class MotorWhisperCpp:
    def __init__(self, cfg: ConfigWhisperCpp, lingua_por_omissao: Lingua = "pt") -> None:
        self.cfg = cfg
        self.lingua_por_omissao: Lingua = lingua_por_omissao

    def comando(self, wav: Path, prefixo_saida: Path) -> list[str]:
        return [
            self.cfg.binario,
            "-m", str(self.cfg.modelo),
            "-f", str(wav),
            "-l", "auto",
            "-t", str(self.cfg.threads),
            "-nt",
            "-np",
            "-oj",
            "-of", str(prefixo_saida),
        ]

    async def transcrever(self, wav: Path) -> Transcricao:
        if shutil.which(self.cfg.binario) is None:
            raise ErroSTT(f"binário do whisper.cpp não encontrado: {self.cfg.binario}")
        if not self.cfg.modelo.is_file():
            raise ErroSTT(f"modelo do whisper.cpp não encontrado: {self.cfg.modelo}")
        with tempfile.TemporaryDirectory(prefix="ponte-stt-") as tmp:
            prefixo = Path(tmp) / "saida"
            try:
                proc = await asyncio.create_subprocess_exec(
                    *self.comando(wav, prefixo),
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
        return interpretar_json(dados, self.lingua_por_omissao)
