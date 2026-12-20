"""Configuração da ponte.

Valores (motores, binários, modelos, vozes, URL e tempo limite do opencode,
servidor WebSocket) vêm de um ficheiro TOML lido com ``tomllib`` (RF-CFG-07).
Segredos, como a palavra-passe do ``opencode serve`` e o ``PONTE_TOKEN``, vêm
só de variáveis de ambiente ou de um ficheiro ``.env`` ignorado pelo git
(RF-CFG-08).
"""

from __future__ import annotations

import logging
import os
import re
import tomllib
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from . import protocolo
from .audio import BLOCOS_MINIMOS_POR_OMISSAO
from .rede import REDES_POR_OMISSAO, Rede, analisar_redes

Lingua = Literal["pt", "en"]
LINGUAS: tuple[Lingua, ...] = ("pt", "en")

PASTA_PONTE = Path(__file__).resolve().parent
CONFIG_POR_OMISSAO = PASTA_PONTE / "ponte.toml"

# Palavra-passe do `opencode serve` (RF-CFG-06, RF-CFG-08). A ponte lê
# OPENCODE_SERVER_PASSWORD e, se faltar, OPENCODE_PASSWORD. Nota: o opencode
# 2.6.4 (versão testada, docs/DECISOES.md 2026-12-19) lê pela ordem inversa,
# OPENCODE_PASSWORD e depois OPENCODE_SERVER_PASSWORD; como a ponte e o
# opencode têm ficheiros de ambiente separados, basta definir só
# OPENCODE_SERVER_PASSWORD nos dois para não haver ambiguidade.
VARS_PALAVRA_PASSE = ("OPENCODE_SERVER_PASSWORD", "OPENCODE_PASSWORD")
VAR_URL = "OPENCODE_URL"
# Token partilhado pelos dispositivos (RF-CFG-04, PROTOCOLO §4).
VAR_TOKEN = "PONTE_TOKEN"
RE_NOME_MDNS = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
# Limiar de energia por omissão (RMS de um bloco de 100 ms, amplitude s16),
# medido na placa: ruído em silêncio ~510-750, fala 1000-19000 (RF-PON-05,
# docs/DECISOES.md 2026-12-14).
ENERGIA_MINIMA_POR_OMISSAO = 1500.0
ENERGIA_MAXIMA = 32_767

# Agente do opencode por omissão: o `voz`, sem ferramentas (mcp/opencode,
# docs/DECISOES.md 2026-12-19; RF-CON-04, RF-CON-05).
AGENTE_POR_OMISSAO = "voz"
# Conversa por dispositivo (PROTOCOLO §9.1; RF-CON-02) e log de pedidos (RF-PON-11).
SESSAO_TEMPO_LIMITE_POR_OMISSAO = 300.0
PASTA_REGISTOS_POR_OMISSAO = "registos"
REGISTO_DIAS_POR_OMISSAO = 14

log = logging.getLogger(__name__)


class ErroConfig(Exception):
    """Configuração em falta ou inválida."""


@dataclass(frozen=True)
class ConfigSTT:
    """Opções comuns a todos os motores de STT (``[stt]``)."""

    # Filtro de silêncio (PROTOCOLO §8.3, regra 7): só chama o STT se pelo
    # menos ``blocos_minimos`` blocos de 100 ms (sem os primeiros e os últimos
    # 300 ms) tiverem RMS >= ``energia_minima``; senão ``erro nao_percebi``.
    # ``energia_minima`` = 0 desliga o filtro.
    energia_minima: float = ENERGIA_MINIMA_POR_OMISSAO
    blocos_minimos: int = BLOCOS_MINIMOS_POR_OMISSAO
    # Língua forçada na segunda transcrição quando o motor deteta uma língua
    # que não é pt nem en (PROTOCOLO §8.3, regra 8; RF-PON-03).
    lingua_alternativa: Lingua = "pt"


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
    tempo_limite: float = 60.0  # RF-ERR-04; o ficheiro é limitado a 60 s (PROTOCOLO §9.3)
    # None = agente por omissão do opencode (só para testes); o ficheiro dá sempre um agente.
    agente: str | None = AGENTE_POR_OMISSAO
    palavra_passe: str | None = field(default=None, repr=False)  # nunca mostrar


@dataclass(frozen=True)
class ConfigSessao:
    """Conversa por dispositivo (``[sessao]``, PROTOCOLO §9.1; RF-CON-02)."""

    tempo_limite: float = SESSAO_TEMPO_LIMITE_POR_OMISSAO


@dataclass(frozen=True)
class ConfigRegisto:
    """Log de pedidos (``[registo]``, RF-PON-11): JSON Lines, um ficheiro por dia.

    ``pasta`` = ``None`` desliga o log; só acontece com a ``Config`` construída
    no código (testes). Lida do ficheiro, a pasta é sempre definida (omissão
    ``registos``, ao lado do ``ponte.toml``)."""

    pasta: Path | None = None
    dias: int = REGISTO_DIAS_POR_OMISSAO


@dataclass(frozen=True)
class ConfigFalso:
    texto: str = "Que horas são?"
    lingua: Lingua = "pt"


@dataclass(frozen=True)
class ConfigServidor:
    """Servidor WebSocket e anúncio mDNS (RF-PON-01, RF-CFG-01, RF-CFG-05)."""

    escuta: str = ""  # "" = todas as interfaces (IPv4 e IPv6)
    porta: int = protocolo.PORTA_POR_OMISSAO
    caminho: str = protocolo.CAMINHO_POR_OMISSAO
    redes_permitidas: tuple[Rede, ...] = REDES_POR_OMISSAO
    max_ligacoes: int = protocolo.MAX_LIGACOES_POR_OMISSAO  # só as autenticadas
    max_pendentes_por_ip: int = protocolo.MAX_PENDENTES_POR_IP_POR_OMISSAO
    tempo_ola: float = protocolo.TEMPO_OLA
    tempo_inativo: float = protocolo.TEMPO_INATIVO
    anunciar_mdns: bool = True
    nome_mdns: str = "ponte"  # anunciado como ponte.local.
    token: str | None = field(default=None, repr=False)  # nunca mostrar


@dataclass(frozen=True)
class Config:
    stt: str = "whispercpp"
    tts: str = "piper"
    stt_opcoes: ConfigSTT = field(default_factory=ConfigSTT)
    whispercpp: ConfigWhisperCpp = field(default_factory=ConfigWhisperCpp)
    piper: ConfigPiper = field(default_factory=ConfigPiper)
    opencode: ConfigOpencode = field(default_factory=ConfigOpencode)
    falso: ConfigFalso = field(default_factory=ConfigFalso)
    servidor: ConfigServidor = field(default_factory=ConfigServidor)
    sessao: ConfigSessao = field(default_factory=ConfigSessao)
    registo: ConfigRegisto = field(default_factory=ConfigRegisto)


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


def _stt(t: dict[str, Any]) -> ConfigSTT:
    v = t.get("energia_minima", ENERGIA_MINIMA_POR_OMISSAO)
    if not isinstance(v, (int, float)) or isinstance(v, bool) or not 0 <= v <= ENERGIA_MAXIMA:
        raise ErroConfig(
            f"[stt].energia_minima inválida: {v!r} (número de 0 a {ENERGIA_MAXIMA}; 0 desliga o filtro)"
        )
    b = t.get("blocos_minimos", BLOCOS_MINIMOS_POR_OMISSAO)
    if not isinstance(b, int) or isinstance(b, bool) or b < 1:
        raise ErroConfig(f"[stt].blocos_minimos inválido: {b!r} (inteiro >= 1)")
    lingua = _lingua(t.get("lingua_alternativa", "pt"), "[stt].lingua_alternativa")
    return ConfigSTT(energia_minima=float(v), blocos_minimos=b, lingua_alternativa=lingua)


def _numero_positivo(valor: Any, onde: str) -> float:
    if not isinstance(valor, (int, float)) or isinstance(valor, bool) or not valor > 0:
        raise ErroConfig(f"{onde} inválido: {valor!r} (número > 0)")
    return float(valor)


def _agente(valor: Any) -> str:
    """``[opencode].agente``: sem valor ou "" é o ``voz`` (RF-CON-04, RF-CON-05).

    Um ``ponte.toml`` antigo, copiado do exemplo, tem ``agente = ""``; não pode
    cair no agente por omissão do opencode, que tem ferramentas.
    """
    if valor is None:
        return AGENTE_POR_OMISSAO
    if not isinstance(valor, str):
        raise ErroConfig(f"[opencode].agente inválido: {valor!r} (texto)")
    valor = valor.strip()
    if not valor:
        return AGENTE_POR_OMISSAO
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", valor):
        raise ErroConfig(f"[opencode].agente inválido: {valor!r}")
    return valor


def _url_opencode(valor: str, origem: str) -> str:
    """URL do ``opencode serve`` (RF-CFG-06, RF-CFG-08): http(s), com servidor e
    sem credenciais. A palavra-passe vai só em OPENCODE_SERVER_PASSWORD; por
    isso um URL com ``utilizador:senha@`` é recusado, e a mensagem de erro
    nunca mostra o URL."""
    url = valor.strip().rstrip("/")
    try:
        partes = urllib.parse.urlsplit(url)
        _ = partes.port  # porta inválida -> ValueError
    except ValueError:
        raise ErroConfig(f"{origem}: URL do opencode inválido") from None
    if partes.username is not None or partes.password is not None or "@" in partes.netloc:
        raise ErroConfig(
            f"{origem}: o URL do opencode não pode ter credenciais (usa OPENCODE_SERVER_PASSWORD no .env)"
        )
    if partes.scheme not in ("http", "https") or not partes.hostname:
        raise ErroConfig(f"{origem}: URL do opencode inválido (esperado http://servidor:porta)")
    return url


def _tempo_opencode(valor: Any) -> float:
    t = _numero_positivo(valor, "[opencode].tempo_limite")
    if t > protocolo.TEMPO_OPENCODE_MAX:
        log.warning(
            "[opencode].tempo_limite = %g s passa do máximo do protocolo; a usar %g s (PROTOCOLO §9.3)",
            t, protocolo.TEMPO_OPENCODE_MAX,
        )
        return protocolo.TEMPO_OPENCODE_MAX
    return t


def _sessao(t: dict[str, Any]) -> ConfigSessao:
    return ConfigSessao(tempo_limite=_numero_positivo(
        t.get("tempo_limite", SESSAO_TEMPO_LIMITE_POR_OMISSAO), "[sessao].tempo_limite"))


def _registo(t: dict[str, Any], base: Path) -> ConfigRegisto:
    pasta = _caminho(t.get("pasta", PASTA_REGISTOS_POR_OMISSAO), base, "[registo].pasta")
    dias = t.get("dias", REGISTO_DIAS_POR_OMISSAO)
    if not isinstance(dias, int) or isinstance(dias, bool) or dias < 1:
        raise ErroConfig(f"[registo].dias inválido: {dias!r} (inteiro >= 1)")
    return ConfigRegisto(pasta=pasta, dias=dias)


def _servidor(s: dict[str, Any], env: dict[str, str]) -> ConfigServidor:
    escuta = s.get("escuta", "")
    if not isinstance(escuta, str):
        raise ErroConfig("[servidor].escuta tem de ser texto ('' = todas as interfaces)")

    porta = s.get("porta", protocolo.PORTA_POR_OMISSAO)
    if not isinstance(porta, int) or isinstance(porta, bool) or not 1 <= porta <= 65535:
        raise ErroConfig(f"[servidor].porta inválida: {porta!r}")

    caminho = s.get("caminho", protocolo.CAMINHO_POR_OMISSAO)
    if not isinstance(caminho, str) or not caminho.startswith("/"):
        raise ErroConfig(f"[servidor].caminho inválido: {caminho!r} (tem de começar por '/')")

    if "redes_permitidas" in s:
        valores = s["redes_permitidas"]
        if not isinstance(valores, list) or not valores:
            raise ErroConfig("[servidor].redes_permitidas tem de ser uma lista não vazia")
        try:
            redes = analisar_redes(valores)
        except ValueError as e:
            raise ErroConfig(f"[servidor].redes_permitidas: {e}") from None
    else:
        redes = REDES_POR_OMISSAO

    max_ligacoes = s.get("max_ligacoes", protocolo.MAX_LIGACOES_POR_OMISSAO)
    if not isinstance(max_ligacoes, int) or isinstance(max_ligacoes, bool) or max_ligacoes < 1:
        raise ErroConfig(f"[servidor].max_ligacoes inválido: {max_ligacoes!r}")

    max_pendentes = s.get("max_pendentes_por_ip", protocolo.MAX_PENDENTES_POR_IP_POR_OMISSAO)
    if not isinstance(max_pendentes, int) or isinstance(max_pendentes, bool) or max_pendentes < 1:
        raise ErroConfig(f"[servidor].max_pendentes_por_ip inválido: {max_pendentes!r}")

    tempos: dict[str, float] = {}
    for nome, omissao in (("tempo_ola", protocolo.TEMPO_OLA), ("tempo_inativo", protocolo.TEMPO_INATIVO)):
        v = s.get(nome, omissao)
        if not isinstance(v, (int, float)) or isinstance(v, bool) or v <= 0:
            raise ErroConfig(f"[servidor].{nome} inválido: {v!r}")
        tempos[nome] = float(v)

    anunciar = s.get("anunciar_mdns", True)
    if not isinstance(anunciar, bool):
        raise ErroConfig("[servidor].anunciar_mdns tem de ser true ou false")

    nome_mdns = s.get("nome_mdns", "ponte")
    if isinstance(nome_mdns, str):
        nome_mdns = nome_mdns.lower().removesuffix(".").removesuffix(".local")
    if not isinstance(nome_mdns, str) or not RE_NOME_MDNS.fullmatch(nome_mdns):
        raise ErroConfig(f"[servidor].nome_mdns inválido: {s.get('nome_mdns')!r} (p. ex. 'ponte')")

    return ConfigServidor(
        escuta=escuta.strip(),
        porta=porta,
        caminho=caminho,
        redes_permitidas=redes,
        max_ligacoes=max_ligacoes,
        max_pendentes_por_ip=max_pendentes,
        tempo_ola=tempos["tempo_ola"],
        tempo_inativo=tempos["tempo_inativo"],
        anunciar_mdns=anunciar,
        nome_mdns=nome_mdns,
        token=env.get(VAR_TOKEN) or None,
    )


def exigir_token(config: Config | ConfigServidor) -> str:
    """Devolve o ``PONTE_TOKEN`` ou levanta ``ErroConfig`` (RF-CFG-04, PROTOCOLO §4).

    Só o servidor o exige; a CLI da Fase 0 funciona sem ele. A mensagem de
    erro nunca inclui o token.
    """
    cs = config.servidor if isinstance(config, Config) else config
    token = cs.token
    if not token:
        raise ErroConfig(
            f"{VAR_TOKEN} em falta: define-o em ponte/.env (gera um com: openssl rand -hex 32)"
        )
    if len(token) < protocolo.TOKEN_MIN_CARACTERES:
        raise ErroConfig(
            f"{VAR_TOKEN} demasiado curto: tem {len(token)} caracteres, mínimo "
            f"{protocolo.TOKEN_MIN_CARACTERES} (gera um com: openssl rand -hex 32)"
        )
    if len(token) > protocolo.TOKEN_MAX_CARACTERES:
        raise ErroConfig(
            f"{VAR_TOKEN} demasiado longo: tem {len(token)} caracteres, máximo "
            f"{protocolo.TOKEN_MAX_CARACTERES}, o que o firmware guarda (gera um com: openssl rand -hex 32)"
        )
    return token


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
    if "lingua_por_omissao" in geral:
        # Removida a 2026-12-14: língua fora de pt/en é transcrita de novo em
        # `[stt].lingua_alternativa` (PROTOCOLO §8.3, regra 8). Aceite e
        # ignorada, para não partir configurações antigas.
        log.warning("[geral].lingua_por_omissao já não é usada e é ignorada; podes apagá-la do ponte.toml")
    stt_opcoes = _stt(_tabela(dados, "stt"))
    w = _tabela(dados, "whispercpp")
    p = _tabela(dados, "piper")
    o = _tabela(dados, "opencode")
    f = _tabela(dados, "falso")
    srv = _servidor(_tabela(dados, "servidor"), env)

    vozes_raw = p.get("vozes", {})
    if not isinstance(vozes_raw, dict):
        raise ErroConfig("[piper.vozes] tem de ser uma tabela")
    vozes = {
        _lingua(k, "[piper.vozes]"): _caminho(v, base, f"[piper.vozes].{k}")
        for k, v in vozes_raw.items()
    }

    palavra_passe = next((env[v] for v in VARS_PALAVRA_PASSE if env.get(v)), None)
    agente = _agente(o.get("agente"))
    tempo_opencode = _tempo_opencode(o.get("tempo_limite", 60))
    if env.get(VAR_URL):
        url_opencode = _url_opencode(env[VAR_URL], VAR_URL)
    else:
        url_opencode = _url_opencode(str(o.get("url", "http://localhost:4096")), "[opencode].url")
    sessao = _sessao(_tabela(dados, "sessao"))
    registo = _registo(_tabela(dados, "registo"), base)

    try:
        return Config(
            stt=str(motores.get("stt", "whispercpp")),
            tts=str(motores.get("tts", "piper")),
            stt_opcoes=stt_opcoes,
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
                url=url_opencode,
                tempo_limite=tempo_opencode,
                agente=agente,
                palavra_passe=palavra_passe,
            ),
            falso=ConfigFalso(
                texto=str(f.get("texto", "Que horas são?")),
                lingua=_lingua(f.get("lingua", "pt"), "[falso]"),
            ),
            servidor=srv,
            sessao=sessao,
            registo=registo,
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
