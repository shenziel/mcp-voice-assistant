"""Configuração TOML e segredos fora do repositório (RF-CFG-07, RF-CFG-08)."""

from pathlib import Path

import pytest

from ponte.config import PASTA_PONTE, ErroConfig, carregar_config, ler_env


def _toml(tmp_path: Path, conteudo: str) -> Path:
    p = tmp_path / "ponte.toml"
    p.write_text(conteudo, encoding="utf-8")
    return p


@pytest.fixture(autouse=True)
def _sem_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for v in ("OPENCODE_SERVER_PASSWORD", "OPENCODE_PASSWORD", "OPENCODE_URL"):
        monkeypatch.delenv(v, raising=False)


def test_exemplo_carrega_com_valores_esperados(tmp_path: Path) -> None:
    # Cópia isolada: carregar_config lê o .env da pasta do ficheiro, e o
    # ponte/.env real pode ter a palavra-passe preenchida (RF-CFG-08).
    exemplo = tmp_path / "ponte.toml.example"
    exemplo.write_bytes((PASTA_PONTE / "ponte.toml.example").read_bytes())
    c = carregar_config(exemplo)
    assert (c.stt, c.tts) == ("whispercpp", "piper")
    assert c.opencode.tempo_limite == 60
    assert c.opencode.palavra_passe is None
    assert set(c.piper.vozes) == {"pt", "en"}
    assert c.whispercpp.modelo.is_absolute()


def test_caminhos_relativos_a_pasta_do_ficheiro(tmp_path: Path) -> None:
    c = carregar_config(_toml(tmp_path, '[whispercpp]\nmodelo = "m/x.bin"\n[piper.vozes]\npt = "v/pt.onnx"\n'))
    assert c.whispercpp.modelo == tmp_path / "m/x.bin"
    assert c.piper.vozes["pt"] == tmp_path / "v/pt.onnx"


def test_palavra_passe_do_env_ficheiro(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text('# comentário\nOPENCODE_SERVER_PASSWORD="segredo"\n')
    c = carregar_config(_toml(tmp_path, ""))
    assert c.opencode.palavra_passe == "segredo"
    assert "segredo" not in repr(c)


def test_variavel_de_ambiente_tem_prioridade(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / ".env").write_text("OPENCODE_SERVER_PASSWORD=do_ficheiro\n")
    monkeypatch.setenv("OPENCODE_SERVER_PASSWORD", "do_ambiente")
    monkeypatch.setenv("OPENCODE_URL", "http://outro:1234/")
    c = carregar_config(_toml(tmp_path, '[opencode]\nurl = "http://localhost:4096"\n'))
    assert c.opencode.palavra_passe == "do_ambiente"
    assert c.opencode.url == "http://outro:1234"


def test_ficheiro_em_falta(tmp_path: Path) -> None:
    with pytest.raises(ErroConfig, match="não encontrado"):
        carregar_config(tmp_path / "nao_existe.toml")


def test_toml_invalido(tmp_path: Path) -> None:
    with pytest.raises(ErroConfig, match="TOML inválido"):
        carregar_config(_toml(tmp_path, "isto não é toml ="))


def test_lingua_invalida(tmp_path: Path) -> None:
    with pytest.raises(ErroConfig, match="língua inválida"):
        carregar_config(_toml(tmp_path, '[piper.vozes]\nes = "v.onnx"\n'))


def test_tempo_limite_invalido(tmp_path: Path) -> None:
    with pytest.raises(ErroConfig):
        carregar_config(_toml(tmp_path, '[opencode]\ntempo_limite = "muito"\n'))


def test_ler_env_inexistente(tmp_path: Path) -> None:
    assert ler_env(tmp_path / ".env") == {}
