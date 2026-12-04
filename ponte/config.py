"""Configuração da ponte.

Valores (motores, binários, modelos, vozes, URL e tempo limite do opencode)
vêm de um ficheiro TOML lido com ``tomllib`` (RF-CFG-07). Segredos, como a
palavra-passe do ``opencode serve``, vêm só de variáveis de ambiente ou de um
ficheiro ``.env`` ignorado pelo git (RF-CFG-08).
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

Lingua = Literal["pt", "en"]
LINGUAS: tuple[Lingua, ...] = ("pt", "en")

PASTA_PONTE = Path(__file__).resolve().parent
CONFIG_POR_OMISSAO = PASTA_PONTE / "ponte.toml"

# Variáveis de ambiente lidas pelo próprio `opencode serve` (confirmado no binário v2.3.0).
VARS_PALAVRA_PASSE = ("OPENCODE_SERVER_PASSWORD", "OPENCODE_PASSWORD")
VAR_URL = "OPENCODE_URL"


class ErroConfig(Exception):
    """Configuração em falta ou inválida."""


@dataclass(frozen=True)
class ConfigWhisperCpp:
    binario: str = "whisper-cli"
    modelo: Path = Path("modelos/ggml-small.bin")
    threads: int = 4
    tempo_limite: float = 120.0


@dataclass(frozen=True)
class ConfigPiper:
    binario: str = "piper"
    vozes: dict[str, Path] = field(default_factory=dict)
    tempo_limite: float = 60.0


@dataclass(frozen=True)
class ConfigOpencode:
    url: str = "http://localhost:4096"
    tempo_limite: float = 60.0  # RF-ERR-04
    agente: str | None = None
    palavra_passe: str | None = field(default=None, repr=False)  # nunca mostrar


@dataclass(frozen=True)
class ConfigFalso:
    texto: str = "Que horas são?"
    lingua: Lingua = "pt"


@dataclass(frozen=True)
class Config:
    stt: str = "whispercpp"
    tts: str = "piper"
    lingua_por_omissao: Lingua = "pt"
    whispercpp: ConfigWhisperCpp = field(default_factory=ConfigWhisperCpp)
    piper: ConfigPiper = field(default_factory=ConfigPiper)
    opencode: ConfigOpencode = field(default_factory=ConfigOpencode)
    falso: ConfigFalso = field(default_factory=ConfigFalso)


def ler_env(caminho: Path) -> dict[str, str]:
    """Lê um ficheiro ``.env`` simples (``CHAVE=valor``, comentários com ``#``)."""
    valores: dict[str, str] = {}
    if not caminho.is_file():
        return valores
    for linha in caminho.read_text(encoding="utf-8").splitlines():
        linha = linha.strip()
        if not linha or linha.startswith("#") or "=" not in linha:
            continue
        chave, _, valor = linha.partition("=")
        chave = chave.strip().removeprefix("export ").strip()
        valor = valor.strip()
        if len(valor) >= 2 and valor[0] == valor[-1] and valor[0] in "\"'":
            valor = valor[1:-1]
        valores[chave] = valor
    return valores


def _lingua(valor: Any, onde: str) -> Lingua:
    if valor not in LINGUAS:
        raise ErroConfig(f"{onde}: língua inválida {valor!r} (usa 'pt' ou 'en')")
    return valor  # type: ignore[return-value]


def _caminho(valor: Any, base: Path, onde: str) -> Path:
    if not isinstance(valor, str) or not valor:
        raise ErroConfig(f"{onde}: caminho inválido {valor!r}")
    p = Path(valor).expanduser()
    return p if p.is_absolute() else base / p


def _tabela(dados: dict[str, Any], nome: str) -> dict[str, Any]:
    t = dados.get(nome, {})
    if not isinstance(t, dict):
        raise ErroConfig(f"[{nome}] tem de ser uma tabela")
    return t


def config_de_dict(
    dados: dict[str, Any],
    base: Path,
    ambiente: dict[str, str] | None = None,
) -> Config:
    """Constrói a ``Config`` a partir de um dicionário TOML já lido.

    ``ambiente`` são as variáveis de ambiente (por omissão ``os.environ``),
    já combinadas com o ``.env``.
    """
    env = dict(os.environ) if ambiente is None else ambiente

    motores = _tabela(dados, "motores")
    geral = _tabela(dados, "geral")
    w = _tabela(dados, "whispercpp")
    p = _tabela(dados, "piper")
    o = _tabela(dados, "opencode")
    f = _tabela(dados, "falso")

    vozes_raw = p.get("vozes", {})
    if not isinstance(vozes_raw, dict):
        raise ErroConfig("[piper.vozes] tem de ser uma tabela")
    vozes = {
        _lingua(k, "[piper.vozes]"): _caminho(v, base, f"[piper.vozes].{k}")
        for k, v in vozes_raw.items()
    }

    palavra_passe = next((env[v] for v in VARS_PALAVRA_PASSE if env.get(v)), None)
    agente = o.get("agente") or None

    try:
        return Config(
            stt=str(motores.get("stt", "whispercpp")),
            tts=str(motores.get("tts", "piper")),
            lingua_por_omissao=_lingua(geral.get("lingua_por_omissao", "pt"), "[geral]"),
            whispercpp=ConfigWhisperCpp(
                binario=str(w.get("binario", "whisper-cli")),
                modelo=_caminho(w.get("modelo", "modelos/ggml-small.bin"), base, "[whispercpp].modelo"),
                threads=int(w.get("threads", 4)),
                tempo_limite=float(w.get("tempo_limite", 120)),
            ),
            piper=ConfigPiper(
                binario=str(p.get("binario", "piper")),
                vozes=vozes,
                tempo_limite=float(p.get("tempo_limite", 60)),
            ),
            opencode=ConfigOpencode(
                url=(env.get(VAR_URL) or str(o.get("url", "http://localhost:4096"))).rstrip("/"),
                tempo_limite=float(o.get("tempo_limite", 60)),
                agente=str(agente) if agente else None,
                palavra_passe=palavra_passe,
            ),
            falso=ConfigFalso(
                texto=str(f.get("texto", "Que horas são?")),
                lingua=_lingua(f.get("lingua", "pt"), "[falso]"),
            ),
        )
    except (TypeError, ValueError) as e:
        raise ErroConfig(f"valor inválido na configuração: {e}") from e


def carregar_config(caminho: Path | None = None) -> Config:
    """Lê ``ponte.toml`` e o ``.env`` da mesma pasta (RF-CFG-07, RF-CFG-08).

    As variáveis de ambiente já definidas têm prioridade sobre o ``.env``.
    """
    caminho = (caminho or CONFIG_POR_OMISSAO).resolve()
    if not caminho.is_file():
        raise ErroConfig(
            f"ficheiro de configuração não encontrado: {caminho} "
            "(copia ponte.toml.example para ponte.toml)"
        )
    try:
        with caminho.open("rb") as fh:
            dados = tomllib.load(fh)
    except tomllib.TOMLDecodeError as e:
        raise ErroConfig(f"{caminho}: TOML inválido: {e}") from e

    ambiente = {**ler_env(caminho.parent / ".env"), **os.environ}
    return config_de_dict(dados, caminho.parent, ambiente)
