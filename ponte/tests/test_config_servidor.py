"""Configuração do servidor e PONTE_TOKEN (RF-CFG-04, RF-CFG-05, RF-CFG-08)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from ponte import servidor
from ponte.config import PASTA_PONTE, ErroConfig, carregar_config, exigir_token
from ponte.rede import REDES_POR_OMISSAO

TOKEN = "0123456789abcdef" * 4


@pytest.fixture(autouse=True)
def _sem_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for v in ("OPENCODE_SERVER_PASSWORD", "OPENCODE_PASSWORD", "OPENCODE_URL", "PONTE_TOKEN"):
        monkeypatch.delenv(v, raising=False)


def _toml(tmp_path: Path, conteudo: str = "") -> Path:
    p = tmp_path / "ponte.toml"
    p.write_text(conteudo, encoding="utf-8")
    return p


def test_omissoes_do_servidor(tmp_path: Path) -> None:
    s = carregar_config(_toml(tmp_path)).servidor
    assert (s.porta, s.caminho, s.max_ligacoes, s.tempo_ola, s.tempo_inativo) == (8765, "/ws", 4, 5.0, 45.0)
    assert s.redes_permitidas == REDES_POR_OMISSAO
    assert s.anunciar_mdns and s.nome_mdns == "ponte"
    assert s.token is None


def test_exemplo_tem_rede_de_casa(tmp_path: Path) -> None:
    exemplo = tmp_path / "ponte.toml.example"
    shutil.copy(PASTA_PONTE / "ponte.toml.example", exemplo)
    s = carregar_config(exemplo).servidor
    assert [str(r) for r in s.redes_permitidas] == ["192.168.1.0/24", "127.0.0.0/8", "::1/128"]
    assert (s.porta, s.caminho, s.escuta) == (8765, "/ws", "")


def test_env_example_tem_ponte_token_vazio() -> None:
    exemplo = PASTA_PONTE / ".env.example"
    if not exemplo.is_file():
        pytest.skip(".env.example não existe (imagem base/dev não o inclui)")
    linhas = exemplo.read_text(encoding="utf-8").splitlines()
    assert "PONTE_TOKEN=" in linhas


def test_token_do_env_nao_aparece_no_repr(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text(f"PONTE_TOKEN={TOKEN}\n")
    c = carregar_config(_toml(tmp_path))
    assert exigir_token(c) == TOKEN
    assert TOKEN not in repr(c)


@pytest.mark.parametrize("conteudo_env", ["", "PONTE_TOKEN=\n", "PONTE_TOKEN=" + "x" * 31 + "\n"])
def test_token_em_falta_ou_curto_da_erro_config(tmp_path: Path, conteudo_env: str) -> None:
    (tmp_path / ".env").write_text(conteudo_env)
    c = carregar_config(_toml(tmp_path))
    with pytest.raises(ErroConfig, match="PONTE_TOKEN") as e:
        exigir_token(c)
    assert "x" * 31 not in str(e.value)


def test_token_com_mais_de_64_caracteres_da_erro_config(tmp_path: Path) -> None:
    """PROTOCOLO §1: o token tem de 32 a 64 caracteres; o firmware só guarda 64."""
    longo = "y" * 65
    (tmp_path / ".env").write_text(f"PONTE_TOKEN={longo}\n")
    with pytest.raises(ErroConfig, match="demasiado longo") as e:
        exigir_token(carregar_config(_toml(tmp_path)))
    assert longo not in str(e.value)


def test_token_com_64_caracteres_e_aceite(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text("PONTE_TOKEN=" + "z" * 64 + "\n")
    assert exigir_token(carregar_config(_toml(tmp_path))) == "z" * 64


def test_servidor_recusa_arrancar_sem_token(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert servidor.main(["--config", str(_toml(tmp_path))]) == 2
    assert "PONTE_TOKEN em falta" in capsys.readouterr().err


def test_servidor_recusa_arrancar_com_token_curto(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch,
) -> None:
    curto = "segredo-curto-1234"
    monkeypatch.setenv("PONTE_TOKEN", curto)
    assert servidor.main(["--config", str(_toml(tmp_path))]) == 2
    err = capsys.readouterr().err
    assert "demasiado curto" in err and curto not in err


def test_cli_fase0_nao_exige_token(tmp_path: Path) -> None:
    # carregar_config não valida o token: só o servidor o exige.
    assert carregar_config(_toml(tmp_path)).servidor.token is None


@pytest.mark.parametrize(
    "conteudo",
    [
        "[servidor]\nporta = 0\n",
        "[servidor]\nporta = \"8765\"\n",
        "[servidor]\ncaminho = \"ws\"\n",
        "[servidor]\nredes_permitidas = []\n",
        "[servidor]\nredes_permitidas = [\"192.168.1.5/24\"]\n",
        "[servidor]\nredes_permitidas = \"192.168.1.0/24\"\n",
        "[servidor]\nmax_ligacoes = 0\n",
        "[servidor]\nmax_pendentes_por_ip = 0\n",
        "[servidor]\nmax_pendentes_por_ip = true\n",
        "[servidor]\ntempo_ola = 0\n",
        "[servidor]\ntempo_inativo = -1\n",
        "[servidor]\nanunciar_mdns = \"sim\"\n",
        "[servidor]\nnome_mdns = \"ponte de voz\"\n",
        "servidor = 1\n",
    ],
)
def test_servidor_invalido(tmp_path: Path, conteudo: str) -> None:
    with pytest.raises(ErroConfig):
        carregar_config(_toml(tmp_path, conteudo))


def test_nome_mdns_normalizado(tmp_path: Path) -> None:
    s = carregar_config(_toml(tmp_path, '[servidor]\nnome_mdns = "Ponte.local."\n')).servidor
    assert s.nome_mdns == "ponte"


def test_env_ignorado_pelo_git() -> None:
    """RF-CFG-08: ``git check-ignore ponte/.env`` confirma (salta fora do repositório)."""
    git = shutil.which("git")
    raiz = PASTA_PONTE.parent
    if git is None or not (raiz / ".git").exists():
        pytest.skip("sem git ou fora do repositório (p. ex. na imagem Docker)")
    r = subprocess.run([git, "-C", str(raiz), "check-ignore", "-q", "ponte/.env"], check=False)
    assert r.returncode == 0


def test_max_pendentes_por_ip(tmp_path: Path) -> None:
    """PROTOCOLO §2 (P5): omissão 2; configurável."""
    assert carregar_config(_toml(tmp_path)).servidor.max_pendentes_por_ip == 2
    assert carregar_config(_toml(tmp_path, "[servidor]\nmax_pendentes_por_ip = 5\n")).servidor.max_pendentes_por_ip == 5
    exemplo = tmp_path / "ponte.toml.example"
    exemplo.write_bytes((PASTA_PONTE / "ponte.toml.example").read_bytes())
    c = carregar_config(exemplo)
    assert (c.servidor.max_ligacoes, c.servidor.max_pendentes_por_ip) == (4, 2)
