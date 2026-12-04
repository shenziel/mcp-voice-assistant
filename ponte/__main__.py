"""CLI da Fase 0: ``python3 -m ponte entrada.wav saida.wav [--config ponte/ponte.toml]``.

Corre a partir da raiz do repositório. Mostra a transcrição, a língua
detetada e a resposta, e escreve a resposta falada em ``saida.wav``.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

from .audio import ErroAudio
from .config import CONFIG_POR_OMISSAO, ErroConfig, carregar_config
from .motores import ErroMotorDesconhecido
from .pipeline import processar
from .stt.base import ErroSTT
from .tts.base import ErroTTS


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python3 -m ponte", description=__doc__.splitlines()[0])
    ap.add_argument("entrada", type=Path, help="WAV 16 kHz, mono, 16 bits")
    ap.add_argument("saida", type=Path, help="WAV com a resposta falada")
    ap.add_argument("--config", type=Path, default=CONFIG_POR_OMISSAO, help="ficheiro ponte.toml")
    a = ap.parse_args(argv)

    try:
        config = carregar_config(a.config)
        r = asyncio.run(processar(a.entrada, a.saida, config))
    except (ErroConfig, ErroAudio, ErroMotorDesconhecido, ErroSTT, ErroTTS) as e:
        print(f"erro: {e}", file=sys.stderr)
        return 2

    print(f"Transcrição: {r.transcricao or '(vazia)'}")
    print(f"Língua:      {r.lingua}")
    print(f"Resposta:    {r.resposta}")
    if r.erro:
        print(f"Aviso ({r.estado}): {r.erro}", file=sys.stderr)
    print(f"Áudio:       {r.wav_saida}")
    return 0 if r.estado in ("ok", "vazio") else 1


if __name__ == "__main__":
    sys.exit(main())
