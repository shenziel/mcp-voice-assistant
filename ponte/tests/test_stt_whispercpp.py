"""Motor whisper.cpp com um binário falso (RF-PON-03)."""

import asyncio
import json
import stat
import sys
from pathlib import Path

import pytest

from ponte.config import ConfigWhisperCpp
from ponte.stt.base import ErroSTT, MotorSTT
from ponte.stt.whispercpp import MotorWhisperCpp, interpretar_json, limpar_texto


def _json(texto: str, lingua: str) -> dict:
    return {"result": {"language": lingua}, "transcription": [{"text": t} for t in texto.split("|")]}


def test_interpretar_pt() -> None:
    t = interpretar_json(_json(" Que horas| são?", "pt"))
    assert (t.texto, t.lingua) == ("Que horas são?", "pt")


def test_interpretar_en() -> None:
    assert interpretar_json(_json(" What time is it?", "EN")).lingua == "en"


def test_lingua_fora_de_pt_en_devolvida_tal_como_detetada() -> None:
    """RF-PON-03: o motor não decide; a ponte faz a segunda passagem (§8.3.8)."""
    assert interpretar_json(_json(" Hola", "es")).lingua == "es"
    assert interpretar_json(_json(" 你好", "zh")).lingua == "zh"


@pytest.mark.parametrize("dados", [{"transcription": []}, {"result": None, "transcription": []}])
def test_lingua_em_falta_fica_vazia(dados: dict) -> None:
    assert interpretar_json(dados).lingua == ""


@pytest.mark.parametrize("texto", ["", "   ", "[BLANK_AUDIO]", " (música) ", "[Música] ...", "*risos*"])
def test_sem_fala_fica_vazio(texto: str) -> None:
    assert limpar_texto(texto) == ""


def test_json_invalido() -> None:
    with pytest.raises(ErroSTT):
        interpretar_json({"result": {}})


def test_comando_usa_deteccao_automatica_e_json(tmp_path: Path) -> None:
    m = MotorWhisperCpp(ConfigWhisperCpp(modelo=tmp_path / "m.bin"))
    cmd = m.comando(tmp_path / "a.wav", tmp_path / "out")
    assert cmd[0] == "whisper-cli"
    assert ["-l", "auto"] == cmd[cmd.index("-l") : cmd.index("-l") + 2]
    assert "-oj" in cmd
    assert isinstance(m, MotorSTT)


@pytest.mark.parametrize("lingua", ["pt", "en"])
def test_comando_com_lingua_forcada(tmp_path: Path, lingua: str) -> None:
    """§8.3.8: a segunda passagem troca ``-l auto`` por ``-l <lingua>``."""
    cmd = MotorWhisperCpp(ConfigWhisperCpp(modelo=tmp_path / "m.bin")).comando(
        tmp_path / "a.wav", tmp_path / "out", lingua)
    assert cmd[cmd.index("-l") : cmd.index("-l") + 2] == ["-l", lingua]
    assert "auto" not in cmd


@pytest.mark.parametrize("lingua", ["", "PT", "pt; rm", "-h", "portugues"])
def test_lingua_forcada_invalida_da_erro_stt(tmp_path: Path, lingua: str) -> None:
    m = MotorWhisperCpp(ConfigWhisperCpp(modelo=tmp_path / "m.bin"))
    with pytest.raises(ErroSTT, match="língua inválida"):
        m.comando(tmp_path / "a.wav", tmp_path / "out", lingua)
    with pytest.raises(ErroSTT, match="língua inválida"):
        asyncio.run(m.transcrever(tmp_path / "a.wav", lingua))


def _binario_falso(tmp_path: Path, saida: dict | None, codigo: int = 0) -> Path:
    """Script que imita o whisper-cli: escreve <-of>.json."""
    script = tmp_path / "whisper-cli-falso"
    script.write_text(
        f"#!{sys.executable}\n"
        "import json, sys\n"
        "a = sys.argv\n"
        "of = a[a.index('-of') + 1]\n"
        f"saida = {json.dumps(saida)!r}\n"
        "if saida != 'null':\n"
        "    open(of + '.json', 'w').write(saida)\n"
        "sys.stderr.write('erro falso')\n"
        f"sys.exit({codigo})\n"
    )
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return script


def test_transcrever_por_subprocesso(tmp_path: Path) -> None:
    modelo = tmp_path / "m.bin"
    modelo.write_bytes(b"x")
    cfg = ConfigWhisperCpp(binario=str(_binario_falso(tmp_path, _json(" Olá", "pt"))), modelo=modelo)
    t = asyncio.run(MotorWhisperCpp(cfg).transcrever(tmp_path / "a.wav"))
    assert (t.texto, t.lingua) == ("Olá", "pt")


def test_transcrever_com_lingua_forcada_por_subprocesso(tmp_path: Path) -> None:
    """O binário recebe ``-l pt`` (o JSON falso só é escrito nesse caso)."""
    modelo = tmp_path / "m.bin"
    modelo.write_bytes(b"x")
    script = tmp_path / "whisper-l"
    script.write_text(
        f"#!{sys.executable}\n"
        "import json, sys\n"
        "a = sys.argv\n"
        "assert a[a.index('-l') + 1] == 'pt', a\n"
        "open(a[a.index('-of') + 1] + '.json', 'w').write(json.dumps(\n"
        "    {'result': {'language': 'pt'}, 'transcription': [{'text': ' Olá.'}]}))\n"
    )
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    t = asyncio.run(MotorWhisperCpp(ConfigWhisperCpp(binario=str(script), modelo=modelo))
                    .transcrever(tmp_path / "a.wav", lingua="pt"))
    assert (t.texto, t.lingua) == ("Olá.", "pt")


def test_codigo_de_saida_diferente_de_zero(tmp_path: Path) -> None:
    modelo = tmp_path / "m.bin"
    modelo.write_bytes(b"x")
    cfg = ConfigWhisperCpp(binario=str(_binario_falso(tmp_path, None, codigo=3)), modelo=modelo)
    with pytest.raises(ErroSTT, match="código 3"):
        asyncio.run(MotorWhisperCpp(cfg).transcrever(tmp_path / "a.wav"))


def test_binario_em_falta(tmp_path: Path) -> None:
    cfg = ConfigWhisperCpp(binario="whisper-cli-que-nao-existe", modelo=tmp_path / "m.bin")
    with pytest.raises(ErroSTT, match="não encontrado"):
        asyncio.run(MotorWhisperCpp(cfg).transcrever(tmp_path / "a.wav"))


def test_modelo_em_falta(tmp_path: Path) -> None:
    cfg = ConfigWhisperCpp(binario=str(_binario_falso(tmp_path, None)), modelo=tmp_path / "nada.bin")
    with pytest.raises(ErroSTT, match="modelo"):
        asyncio.run(MotorWhisperCpp(cfg).transcrever(tmp_path / "a.wav"))


def test_binario_que_nao_arranca_da_erro_stt(tmp_path: Path) -> None:
    modelo = tmp_path / "m.bin"
    modelo.write_bytes(b"x")
    script = tmp_path / "whisper-partido"
    script.write_text("#!/caminho/que/nao/existe\n")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    cfg = ConfigWhisperCpp(binario=str(script), modelo=modelo)
    with pytest.raises(ErroSTT, match="não consegui executar"):
        asyncio.run(MotorWhisperCpp(cfg).transcrever(tmp_path / "a.wav"))


def test_cancelamento_mata_o_processo(tmp_path: Path) -> None:
    import os

    modelo = tmp_path / "m.bin"
    modelo.write_bytes(b"x")
    pid_f = tmp_path / "pid"
    script = tmp_path / "whisper-lento"
    script.write_text(
        f"#!{sys.executable}\n"
        "import os, time\n"
        f"open({str(pid_f)!r}, 'w').write(str(os.getpid()))\n"
        "time.sleep(30)\n"
    )
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    m = MotorWhisperCpp(ConfigWhisperCpp(binario=str(script), modelo=modelo))

    async def _correr() -> None:
        t = asyncio.create_task(m.transcrever(tmp_path / "a.wav"))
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
