"""Motor Piper com um binário falso; voz conforme a língua (RF-PON-07)."""

import asyncio
import stat
import sys
from pathlib import Path

import pytest

from ponte.audio import wav_valido
from ponte.config import ConfigPiper
from ponte.tts.base import ErroTTS, MotorTTS
from ponte.tts.piper import MotorPiper


def _piper_falso(tmp_path: Path, escreve: bool = True) -> Path:
    """Script que imita o piper: lê o texto do stdin e escreve um WAV em -f; regista os argumentos."""
    script = tmp_path / "piper-falso"
    script.write_text(
        f"#!{sys.executable}\n"
        "import sys, wave, json\n"
        "a = sys.argv\n"
        "texto = sys.stdin.read()\n"
        f"open({str(tmp_path / 'registo.json')!r}, 'w').write(json.dumps({{'args': a[1:], 'texto': texto}}))\n"
        f"if {escreve}:\n"
        "    w = wave.open(a[a.index('-f') + 1], 'wb'); w.setnchannels(1); w.setsampwidth(2)\n"
        "    w.setframerate(22050); w.writeframes(b'\\0\\0' * 100); w.close()\n"
    )
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return script


def _cfg(tmp_path: Path, binario: Path) -> ConfigPiper:
    vozes = {}
    for l in ("pt", "en"):
        v = tmp_path / f"{l}.onnx"
        v.write_bytes(b"x")
        vozes[l] = v
    return ConfigPiper(binario=str(binario), vozes=vozes)


@pytest.mark.parametrize("lingua", ["pt", "en"])
def test_voz_conforme_lingua(tmp_path: Path, lingua: str) -> None:
    import json

    m = MotorPiper(_cfg(tmp_path, _piper_falso(tmp_path)))
    assert isinstance(m, MotorTTS)
    destino = tmp_path / "saida.wav"
    asyncio.run(m.sintetizar("Olá\nmundo", lingua, destino))  # type: ignore[arg-type]
    assert wav_valido(destino)
    reg = json.loads((tmp_path / "registo.json").read_text())
    assert reg["args"][reg["args"].index("-m") + 1] == str(tmp_path / f"{lingua}.onnx")
    assert reg["texto"] == "Olá mundo"


def test_sem_wav_produzido(tmp_path: Path) -> None:
    m = MotorPiper(_cfg(tmp_path, _piper_falso(tmp_path, escreve=False)))
    with pytest.raises(ErroTTS, match="WAV válido"):
        asyncio.run(m.sintetizar("Olá", "pt", tmp_path / "s.wav"))


def test_voz_nao_configurada(tmp_path: Path) -> None:
    m = MotorPiper(ConfigPiper(binario=str(_piper_falso(tmp_path)), vozes={}))
    with pytest.raises(ErroTTS, match="nenhuma voz"):
        asyncio.run(m.sintetizar("Olá", "en", tmp_path / "s.wav"))


def test_binario_em_falta(tmp_path: Path) -> None:
    m = MotorPiper(ConfigPiper(binario="piper-que-nao-existe"))
    with pytest.raises(ErroTTS, match="não encontrado"):
        asyncio.run(m.sintetizar("Olá", "pt", tmp_path / "s.wav"))


def test_wav_antigo_nao_passa_por_resposta_nova(tmp_path: Path) -> None:
    """Se o Piper não escrever nada, o WAV de uma síntese anterior não pode ser aceite."""
    from ponte.tests.conftest import escrever_wav

    destino = escrever_wav(tmp_path / "s.wav")
    m = MotorPiper(_cfg(tmp_path, _piper_falso(tmp_path, escreve=False)))
    with pytest.raises(ErroTTS, match="WAV válido"):
        asyncio.run(m.sintetizar("Olá", "pt", destino))
    assert not destino.exists()


def test_binario_que_nao_arranca_da_erro_tts(tmp_path: Path) -> None:
    script = tmp_path / "piper-partido"
    script.write_text("#!/caminho/que/nao/existe\n")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    m = MotorPiper(_cfg(tmp_path, script))
    with pytest.raises(ErroTTS, match="não consegui executar"):
        asyncio.run(m.sintetizar("Olá", "pt", tmp_path / "s.wav"))


def test_cancelamento_mata_o_processo(tmp_path: Path) -> None:
    import os

    pid_f = tmp_path / "pid"
    script = tmp_path / "piper-lento"
    script.write_text(
        f"#!{sys.executable}\n"
        "import os, time\n"
        f"open({str(pid_f)!r}, 'w').write(str(os.getpid()))\n"
        "time.sleep(30)\n"
    )
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    m = MotorPiper(_cfg(tmp_path, script))

    async def _correr() -> None:
        t = asyncio.create_task(m.sintetizar("Olá", "pt", tmp_path / "s.wav"))
        for _ in range(200):
            if pid_f.exists() and pid_f.read_text():
                break
            await asyncio.sleep(0.02)
        t.cancel()
        with pytest.raises(asyncio.CancelledError):
            await t

    asyncio.run(_correr())
    with pytest.raises(ProcessLookupError):
        os.kill(int(pid_f.read_text()), 0)
