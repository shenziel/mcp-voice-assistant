"""Motor de TTS com o Piper (binário ``piper``) por subprocesso.

Escolhe a voz conforme a língua detetada (RF-PON-07). O texto vai pelo stdin;
``-m`` (modelo/voz) e ``-f`` (ficheiro de saída) existem tanto no Piper C++
como no ``piper`` do pacote Python.
"""

from __future__ import annotations

import asyncio
import shutil
from pathlib import Path

from ..audio import wav_valido
from ..config import ConfigPiper, Lingua
from ..processos import terminar_processo
from .base import ErroTTS


class MotorPiper:
    def __init__(self, cfg: ConfigPiper) -> None:
        self.cfg = cfg

    def voz(self, lingua: Lingua) -> Path:
        try:
            return self.cfg.vozes[lingua]
        except KeyError as e:
            raise ErroTTS(f"nenhuma voz configurada para a língua {lingua!r} em [piper.vozes]") from e

    def comando(self, lingua: Lingua, destino: Path) -> list[str]:
        return [self.cfg.binario, "-m", str(self.voz(lingua)), "-f", str(destino)]

    async def sintetizar(self, texto: str, lingua: Lingua, destino: Path) -> None:
        if shutil.which(self.cfg.binario) is None:
            raise ErroTTS(f"binário do Piper não encontrado: {self.cfg.binario}")
        voz = self.voz(lingua)
        if not voz.is_file():
            raise ErroTTS(f"voz do Piper não encontrada: {voz}")
        # Sem WAV antigo: se o Piper falhar sem escrever, wav_valido() deteta-o.
        try:
            destino.unlink(missing_ok=True)
        except OSError as e:
            raise ErroTTS(f"não consegui apagar o ficheiro de destino {destino}: {e}") from e
        try:
            proc = await asyncio.create_subprocess_exec(
                *self.comando(lingua, destino),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except OSError as e:
            raise ErroTTS(f"não consegui executar {self.cfg.binario}: {e}") from e
        try:
            _, err = await asyncio.wait_for(
                proc.communicate(" ".join(texto.split()).encode("utf-8")), self.cfg.tempo_limite
            )
        except TimeoutError as e:
            raise ErroTTS(f"piper excedeu {self.cfg.tempo_limite} s") from e
        finally:
            # Tempo esgotado ou cancelamento: não deixar o processo órfão.
            await terminar_processo(proc)
        if proc.returncode != 0:
            raise ErroTTS(
                f"piper terminou com código {proc.returncode}: "
                f"{err.decode(errors='replace').strip()[-500:]}"
            )
        if not wav_valido(destino):
            raise ErroTTS(f"piper não produziu um WAV válido em {destino}")
