"""CLI ``python3 -m ponte`` com motores falsos."""

from pathlib import Path

import pytest

from ponte.__main__ import main
from ponte.tests.conftest import ServidorFalso, escrever_wav


def _toml(tmp_path: Path, url: str) -> Path:
    p = tmp_path / "ponte.toml"
    p.write_text(
        f'[motores]\nstt = "falso"\ntts = "falso"\n[opencode]\nurl = "{url}"\ntempo_limite = 5\n'
        '[falso]\ntexto = "Olá"\nlingua = "pt"\n'
    )
    return p


def test_cli_mostra_transcricao_lingua_e_resposta(
    opencode_falso: ServidorFalso, wav_entrada: Path, tmp_path: Path,
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("OPENCODE_URL", raising=False)
    opencode_falso.estado.resposta = "Olá! Em que posso ajudar?"
    codigo = main([str(wav_entrada), str(tmp_path / "s.wav"), "--config", str(_toml(tmp_path, opencode_falso.url))])
    out = capsys.readouterr().out
    assert codigo == 0
    assert "Transcrição: Olá" in out and "Língua:      pt" in out and "Em que posso ajudar?" in out


def test_cli_wav_invalido(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    entrada = escrever_wav(tmp_path / "e.wav", taxa=8000)
    codigo = main([str(entrada), str(tmp_path / "s.wav"), "--config", str(_toml(tmp_path, "http://localhost:1"))])
    assert codigo == 2
    assert "formato de áudio não suportado" in capsys.readouterr().err


def test_cli_sem_config(tmp_path: Path, wav_entrada: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main([str(wav_entrada), str(tmp_path / "s.wav"), "--config", str(tmp_path / "x.toml")]) == 2
    assert "não encontrado" in capsys.readouterr().err
