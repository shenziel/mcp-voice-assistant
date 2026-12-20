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
    assert c.stt_opcoes.lingua_alternativa == "pt"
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


# ------------------------------------------------ [stt] (RF-PON-05) ---

def test_stt_por_omissao(tmp_path: Path) -> None:
    o = carregar_config(_toml(tmp_path, "")).stt_opcoes
    assert (o.energia_minima, o.blocos_minimos, o.lingua_alternativa) == (1500, 3, "pt")


@pytest.mark.parametrize("valor", ["pt", "en"])
def test_lingua_alternativa_valida(tmp_path: Path, valor: str) -> None:
    """RF-PON-03, §8.3.8."""
    c = carregar_config(_toml(tmp_path, f'[stt]\nlingua_alternativa = "{valor}"\n'))
    assert c.stt_opcoes.lingua_alternativa == valor


@pytest.mark.parametrize("valor", ['"tr"', '"PT"', '""', '"auto"', "1", "true", '["pt"]', "{ a = 1 }"])
def test_lingua_alternativa_invalida(tmp_path: Path, valor: str) -> None:
    with pytest.raises(ErroConfig, match=r"\[stt\]\.lingua_alternativa"):
        carregar_config(_toml(tmp_path, f"[stt]\nlingua_alternativa = {valor}\n"))


@pytest.mark.parametrize("valor", ["0", "250", "12.5", "32767"])
def test_energia_minima_valida(tmp_path: Path, valor: str) -> None:
    c = carregar_config(_toml(tmp_path, f"[stt]\nenergia_minima = {valor}\n"))
    assert c.stt_opcoes.energia_minima == float(valor)


@pytest.mark.parametrize("valor", ["-1", "40000", '"alta"', "true", "nan"])
def test_energia_minima_invalida(tmp_path: Path, valor: str) -> None:
    with pytest.raises(ErroConfig, match=r"\[stt\]\.energia_minima"):
        carregar_config(_toml(tmp_path, f"[stt]\nenergia_minima = {valor}\n"))


@pytest.mark.parametrize("valor", ["1", "3", "50"])
def test_blocos_minimos_valido(tmp_path: Path, valor: str) -> None:
    c = carregar_config(_toml(tmp_path, f"[stt]\nblocos_minimos = {valor}\n"))
    assert c.stt_opcoes.blocos_minimos == int(valor)


@pytest.mark.parametrize("valor", ["0", "-1", "true", "false", '"3"', "3.0", "2.5"])
def test_blocos_minimos_invalido(tmp_path: Path, valor: str) -> None:
    with pytest.raises(ErroConfig, match=r"\[stt\]\.blocos_minimos"):
        carregar_config(_toml(tmp_path, f"[stt]\nblocos_minimos = {valor}\n"))


def test_stt_tem_de_ser_tabela(tmp_path: Path) -> None:
    with pytest.raises(ErroConfig, match=r"\[stt\]"):
        carregar_config(_toml(tmp_path, 'stt = "x"\n'))


def test_lingua_por_omissao_obsoleta_e_ignorada_com_aviso(
    tmp_path: Path, caplog: pytest.LogCaptureFixture,
) -> None:
    """RF-PON-03: a chave antiga não parte configurações existentes."""
    c = carregar_config(_toml(tmp_path, '[geral]\nlingua_por_omissao = "pt"\n'))
    assert not hasattr(c, "lingua_por_omissao")
    assert "lingua_por_omissao" in caplog.text


# ------------------------------------------------------------ Fase 4 ---
# [opencode].agente, [sessao] e [registo] (RF-CON-01, RF-CON-02, RF-CON-04,
# RF-CON-05, RF-PON-11, RF-ERR-04, RF-CFG-07).


def test_exemplo_da_fase_4(tmp_path: Path) -> None:
    exemplo = tmp_path / "ponte.toml.example"
    exemplo.write_bytes((PASTA_PONTE / "ponte.toml.example").read_bytes())
    c = carregar_config(exemplo)
    assert c.opencode.agente == "voz"
    assert c.opencode.url == "http://127.0.0.1:4096"
    assert c.sessao.tempo_limite == 300
    assert (c.registo.pasta, c.registo.dias) == (tmp_path / "registos", 14)


@pytest.mark.parametrize("conteudo", ["", "[opencode]\n", '[opencode]\nagente = ""\n', '[opencode]\nagente = "  "\n'])
def test_agente_por_omissao_e_voz(tmp_path: Path, conteudo: str) -> None:
    """Um ponte.toml antigo com agente = "" não pode cair no agente com ferramentas."""
    assert carregar_config(_toml(tmp_path, conteudo)).opencode.agente == "voz"


def test_agente_configuravel(tmp_path: Path) -> None:
    assert carregar_config(_toml(tmp_path, '[opencode]\nagente = "outro"\n')).opencode.agente == "outro"


@pytest.mark.parametrize("valor", ["1", '"a b"', '"x/y"', "true"])
def test_agente_invalido(tmp_path: Path, valor: str) -> None:
    with pytest.raises(ErroConfig, match="agente"):
        carregar_config(_toml(tmp_path, f"[opencode]\nagente = {valor}\n"))


@pytest.mark.parametrize(("valor", "efetivo"), [(10, 10), (60, 60), (61, 60), (300, 60)])
def test_tempo_do_opencode_no_maximo_60s(tmp_path: Path, valor: int, efetivo: float) -> None:
    assert carregar_config(_toml(tmp_path, f"[opencode]\ntempo_limite = {valor}\n")).opencode.tempo_limite == efetivo


@pytest.mark.parametrize("valor", ["0", "-1", "true"])
def test_tempo_do_opencode_invalido(tmp_path: Path, valor: str) -> None:
    with pytest.raises(ErroConfig, match="tempo_limite"):
        carregar_config(_toml(tmp_path, f"[opencode]\ntempo_limite = {valor}\n"))


def test_sessao_e_registo_configuraveis(tmp_path: Path) -> None:
    c = carregar_config(_toml(tmp_path, '[sessao]\ntempo_limite = 120\n[registo]\npasta = "/var/x"\ndias = 3\n'))
    assert c.sessao.tempo_limite == 120
    assert (c.registo.pasta, c.registo.dias) == (Path("/var/x"), 3)


@pytest.mark.parametrize("conteudo", [
    "[sessao]\ntempo_limite = 0\n", '[sessao]\ntempo_limite = "x"\n',
    "[registo]\ndias = 0\n", "[registo]\ndias = 1.5\n", '[registo]\npasta = ""\n',
])
def test_sessao_e_registo_invalidos(tmp_path: Path, conteudo: str) -> None:
    with pytest.raises(ErroConfig):
        carregar_config(_toml(tmp_path, conteudo))


# ---------------------------------- URL do opencode (correções R1, problema 5) ---

@pytest.mark.parametrize("url", [
    "http://opencode:pp-secreta@127.0.0.1:4096", "http://utilizador@127.0.0.1:4096",
    "http://:pp-secreta@localhost:4096",
])
def test_url_do_opencode_com_credenciais_e_recusado(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, url: str) -> None:
    monkeypatch.setenv("OPENCODE_URL", url)
    with pytest.raises(ErroConfig, match="credenciais") as e:
        carregar_config(_toml(tmp_path, ""))
    assert "pp-secreta" not in str(e.value) and "utilizador" not in str(e.value)
    monkeypatch.delenv("OPENCODE_URL")
    with pytest.raises(ErroConfig, match=r"\[opencode\]\.url"):
        carregar_config(_toml(tmp_path, f'[opencode]\nurl = "{url}"\n'))


@pytest.mark.parametrize("url", ["ftp://127.0.0.1:4096", "127.0.0.1:4096", "http://", "http://h:99999"])
def test_url_do_opencode_invalido(tmp_path: Path, url: str) -> None:
    with pytest.raises(ErroConfig, match="URL do opencode inválido"):
        carregar_config(_toml(tmp_path, f'[opencode]\nurl = "{url}"\n'))


def test_url_do_opencode_valido(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENCODE_URL", " http://127.0.0.1:4096/ ")
    assert carregar_config(_toml(tmp_path, "")).opencode.url == "http://127.0.0.1:4096"
