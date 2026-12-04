"""Utilitários para subprocessos dos motores (STT/TTS)."""

from __future__ import annotations

import asyncio
import contextlib


async def terminar_processo(proc: asyncio.subprocess.Process) -> None:
    """Mata ``proc`` se ainda estiver a correr e espera que termine.

    Usado em ``finally`` para que um tempo limite ou um cancelamento da tarefa
    não deixem o processo órfão.
    """
    if proc.returncode is not None:
        return
    with contextlib.suppress(ProcessLookupError):
        proc.kill()
    with contextlib.suppress(ProcessLookupError, ChildProcessError):
        await proc.wait()
