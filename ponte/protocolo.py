"""Protocolo dispositivo <-> ponte, versão 2 (docs/PROTOCOLO.md).

Só lógica pura, sem rede (RF-PON-01): constantes, códigos de fecho, validação
das mensagens recebidas e construção das mensagens enviadas. O servidor
(``servidor.py``) limita-se a ligar isto ao WebSocket; o estado dos pedidos de
áudio (secção 8) fica em ``pedidos.py``.

O token nunca é incluído em mensagens de erro, ``repr`` nem exceções
(RF-CFG-04, RF-CFG-08).
"""

from __future__ import annotations

import hmac
import json
import re
from dataclasses import dataclass, field
from enum import IntEnum, StrEnum
from typing import Any

VERSAO_PROTOCOLO = 2
# A v2 mudou o significado dos binários; a ponte aceita só a 2 (secção 5).
VERSOES_SUPORTADAS = frozenset({2})
VERSAO_PONTE = "0.3.0"

PORTA_POR_OMISSAO = 8765
CAMINHO_POR_OMISSAO = "/ws"
MAX_FRAME_TEXTO = 4096  # bytes; acima disso a ponte fecha com 1009 (secção 2)
MAX_LIGACOES_POR_OMISSAO = 4
TEMPO_OLA = 5.0  # segundos para chegar o `ola` (secção 4)
TEMPO_INATIVO = 45.0  # segundos sem mensagens até fechar com 4006 (secção 6)
ECO_MIN_BYTES = 1
ECO_MAX_BYTES = 256
ID_MAX = 2**31 - 1
TOKEN_MIN_CARACTERES = 32
TOKEN_MAX_CARACTERES = 64  # o firmware guarda até 64 (secção 1)
RE_DISPOSITIVO = re.compile(r"[a-z0-9-]{1,32}")

# Pedidos de áudio (secção 8). Constantes do protocolo, não configuração.
PEDIDO_MIN = 1
PEDIDO_MAX = 2**31 - 1
AUDIO_FORMATO = "pcm_s16le"
AUDIO_TAXA = 16_000
AUDIO_CANAIS = 1
AUDIO_BYTES_AMOSTRA = 2
AUDIO_MIN_BYTES = 16_000  # 0,5 s (RF-DIS-05)
AUDIO_MAX_BYTES = 976_000  # 30,5 s (RF-DIS-04)
TEMPO_SEM_BLOCOS = 5.0  # s sem blocos nem audio_fim durante a gravação (RF-ERR-03)
TEMPO_STT_MAX = 120.0  # s entre audio_fim e a mensagem terminal (secção 8.3, regra 9)
TRANSCRICAO_MAX_BYTES = 1024
MOTIVOS_FIM = frozenset({"largado", "maximo"})
ESTADO_A_TRANSCREVER = "a_transcrever"


class Fecho(IntEnum):
    """Códigos de fecho do WebSocket (secção 7)."""

    NORMAL = 1000
    A_ENCERRAR = 1001
    DEMASIADO_GRANDE = 1009
    TOKEN_INVALIDO = 4001
    VERSAO_INCOMPATIVEL = 4002
    OLA_INVALIDO = 4003
    OLA_TEMPO_ESGOTADO = 4004
    SUBSTITUIDA = 4005
    INATIVIDADE = 4006


class Codigo(StrEnum):
    """Códigos da mensagem ``erro`` (secção 5)."""

    JSON_INVALIDO = "json_invalido"
    TIPO_DESCONHECIDO = "tipo_desconhecido"
    CAMPO_INVALIDO = "campo_invalido"
    BINARIO_NAO_SUPORTADO = "binario_nao_suportado"
    NAO_AUTENTICADO = "nao_autenticado"
    TOKEN_INVALIDO = "token_invalido"
    VERSAO_INCOMPATIVEL = "versao_incompativel"
    # De um pedido de áudio, sempre com o campo `pedido` (secção 8).
    OCUPADO = "ocupado"
    NAO_PERCEBI = "nao_percebi"
    AUDIO_CURTO = "audio_curto"
    AUDIO_LONGO = "audio_longo"
    AUDIO_INVALIDO = "audio_invalido"
    PEDIDO_INVALIDO = "pedido_invalido"
    TEMPO_ESGOTADO = "tempo_esgotado"
    STT_FALHOU = "stt_falhou"


class ErroMensagem(Exception):
    """Mensagem recebida inválida; a ligação mantém-se (depois do ``ola``)."""

    def __init__(self, codigo: Codigo, mensagem: str, id_: int | None = None) -> None:
        super().__init__(mensagem)
        self.codigo = codigo
        self.mensagem = mensagem
        self.id = id_


class ErroOla(Exception):
    """Primeira mensagem recusada: enviar ``erro`` e fechar com ``fecho``."""

    def __init__(self, codigo: Codigo, fecho: Fecho, mensagem: str) -> None:
        super().__init__(mensagem)
        self.codigo = codigo
        self.fecho = fecho
        self.mensagem = mensagem


# ------------------------------------------------------------- mensagens ---

@dataclass(frozen=True)
class Ola:
    versao: int
    dispositivo: str
    firmware: str | None = None
    token: str = field(default="", repr=False)  # nunca mostrar


@dataclass(frozen=True)
class Ping:
    id: int | None = None


@dataclass(frozen=True)
class Eco:
    texto: str
    id: int | None = None


@dataclass(frozen=True)
class AudioInicio:
    """``audio_inicio``. ``formato``, ``taxa`` e ``canais`` ficam como vieram:
    a verificação (``audio_invalido``, com o ``pedido``) é feita em ``pedidos.py``."""

    pedido: int
    formato: Any = None
    taxa: Any = None
    canais: Any = None
    id: int | None = None

    def formato_valido(self) -> bool:
        return (
            self.formato == AUDIO_FORMATO
            and _e_inteiro(self.taxa) and self.taxa == AUDIO_TAXA
            and _e_inteiro(self.canais) and self.canais == AUDIO_CANAIS
        )


@dataclass(frozen=True)
class AudioFim:
    pedido: int
    motivo: str | None = None  # "largado" ou "maximo"; só para o log
    id: int | None = None


@dataclass(frozen=True)
class AudioCancelar:
    pedido: int
    id: int | None = None


Mensagem = Ping | Eco | AudioInicio | AudioFim | AudioCancelar


# --------------------------------------------------------------- leitura ---

def descodificar(texto: str) -> dict[str, Any]:
    """JSON de um frame de texto. Tem de ser um objeto (``json_invalido``)."""
    try:
        dados = json.loads(texto)
    except (ValueError, RecursionError):
        raise ErroMensagem(Codigo.JSON_INVALIDO, "JSON inválido") from None
    if not isinstance(dados, dict):
        raise ErroMensagem(Codigo.JSON_INVALIDO, "o JSON tem de ser um objeto")
    return dados


def _e_inteiro(valor: Any) -> bool:
    return isinstance(valor, int) and not isinstance(valor, bool)


def extrair_id(msg: dict[str, Any]) -> int | None:
    """``id`` opcional, inteiro de 0 a 2^31-1 (secção 5)."""
    if "id" not in msg:
        return None
    valor = msg["id"]
    if not _e_inteiro(valor) or not 0 <= valor <= ID_MAX:
        raise ErroMensagem(Codigo.CAMPO_INVALIDO, "id inválido")
    return int(valor)


def extrair_pedido(msg: dict[str, Any], id_: int | None) -> int:
    """``pedido`` obrigatório, inteiro de 1 a 2^31-1 (secção 5).

    Sem um ``pedido`` válido não há a quem responder com o código do pedido,
    por isso a falha é ``campo_invalido`` (erro da ligação).
    """
    valor = msg.get("pedido")
    if not _e_inteiro(valor) or not PEDIDO_MIN <= valor <= PEDIDO_MAX:
        raise ErroMensagem(Codigo.CAMPO_INVALIDO, "pedido em falta ou inválido", id_)
    return int(valor)


def token_valido(recebido: str, esperado: str) -> bool:
    """Comparação em tempo constante (RF-CFG-04).

    ``surrogatepass``: um surrogate isolado (``"\\ud800"`` é JSON válido) não
    pode lançar ``UnicodeEncodeError``; dá bytes que nunca coincidem com um
    token UTF-8 válido, logo ``False``.
    """
    return hmac.compare_digest(
        recebido.encode("utf-8", "surrogatepass"), esperado.encode("utf-8", "surrogatepass")
    )


def validar_ola(msg: dict[str, Any], token_esperado: str) -> Ola:
    """Valida a primeira mensagem (secção 4). Levanta ``ErroOla``.

    Ordem: tipo, token, versão, restantes campos. O token é verificado antes
    da versão para não dar informação a quem não o tem.
    """
    if msg.get("tipo") != "ola":
        raise ErroOla(Codigo.NAO_AUTENTICADO, Fecho.OLA_INVALIDO, "a primeira mensagem não é ola")

    token = msg.get("token")
    if not isinstance(token, str) or not token or not token_valido(token, token_esperado):
        raise ErroOla(Codigo.TOKEN_INVALIDO, Fecho.TOKEN_INVALIDO, "token em falta ou inválido")

    versao = msg.get("versao")
    if not _e_inteiro(versao):
        raise ErroOla(Codigo.CAMPO_INVALIDO, Fecho.OLA_INVALIDO, "versao inválida")
    if versao not in VERSOES_SUPORTADAS:
        raise ErroOla(
            Codigo.VERSAO_INCOMPATIVEL, Fecho.VERSAO_INCOMPATIVEL,
            f"versão {versao} não suportada (suportadas: {sorted(VERSOES_SUPORTADAS)})",
        )

    dispositivo = msg.get("dispositivo")
    if not isinstance(dispositivo, str) or not RE_DISPOSITIVO.fullmatch(dispositivo):
        raise ErroOla(Codigo.CAMPO_INVALIDO, Fecho.OLA_INVALIDO, "dispositivo inválido")

    firmware = msg.get("firmware")
    if firmware is not None and not isinstance(firmware, str):
        raise ErroOla(Codigo.CAMPO_INVALIDO, Fecho.OLA_INVALIDO, "firmware inválido")

    return Ola(versao=int(versao), dispositivo=dispositivo, firmware=firmware, token=token)


def ola_de_frame(frame: str | bytes, token_esperado: str) -> Ola:
    """Valida o primeiro frame recebido. Qualquer falha é ``ErroOla``."""
    if isinstance(frame, bytes):
        raise ErroOla(Codigo.BINARIO_NAO_SUPORTADO, Fecho.OLA_INVALIDO, "a primeira mensagem é binária")
    try:
        msg = descodificar(frame)
    except ErroMensagem as e:
        raise ErroOla(e.codigo, Fecho.OLA_INVALIDO, e.mensagem) from None
    return validar_ola(msg, token_esperado)


def validar_mensagem(msg: dict[str, Any]) -> Mensagem:
    """Mensagem depois da autenticação. Levanta ``ErroMensagem``."""
    tipo = msg.get("tipo")
    if not isinstance(tipo, str):
        raise ErroMensagem(Codigo.CAMPO_INVALIDO, "tipo em falta ou inválido")
    id_ = extrair_id(msg)

    if tipo == "ping":
        return Ping(id=id_)
    if tipo == "eco":
        texto = msg.get("texto")
        if not isinstance(texto, str):
            raise ErroMensagem(Codigo.CAMPO_INVALIDO, "texto inválido", id_)
        try:
            n = len(texto.encode("utf-8"))
        except UnicodeEncodeError:  # surrogate isolado: não é texto UTF-8 (secção 2)
            raise ErroMensagem(Codigo.CAMPO_INVALIDO, "texto com caracteres inválidos", id_) from None
        if not ECO_MIN_BYTES <= n <= ECO_MAX_BYTES:
            raise ErroMensagem(
                Codigo.CAMPO_INVALIDO, f"texto com {n} bytes (de {ECO_MIN_BYTES} a {ECO_MAX_BYTES})", id_
            )
        return Eco(texto=texto, id=id_)
    if tipo == "audio_inicio":
        return AudioInicio(
            pedido=extrair_pedido(msg, id_),
            formato=msg.get("formato"), taxa=msg.get("taxa"), canais=msg.get("canais"), id=id_,
        )
    if tipo == "audio_fim":
        motivo = msg.get("motivo")
        # `motivo` é opcional e só serve para o log: um valor desconhecido é ignorado.
        return AudioFim(
            pedido=extrair_pedido(msg, id_),
            motivo=motivo if isinstance(motivo, str) and motivo in MOTIVOS_FIM else None, id=id_,
        )
    if tipo == "audio_cancelar":
        return AudioCancelar(pedido=extrair_pedido(msg, id_), id=id_)
    if tipo == "ola":
        raise ErroMensagem(Codigo.CAMPO_INVALIDO, "ola repetido numa ligação já autenticada", id_)
    raise ErroMensagem(Codigo.TIPO_DESCONHECIDO, "tipo desconhecido", id_)


# ------------------------------------------------------------- construção ---

def _json(dados: dict[str, Any]) -> str:
    return json.dumps(dados, ensure_ascii=False, separators=(",", ":"))


def _com_id(dados: dict[str, Any], id_: int | None) -> dict[str, Any]:
    if id_ is not None:
        dados["id"] = id_
    return dados


def msg_bem_vindo(versao: int = VERSAO_PROTOCOLO, ponte: str | None = VERSAO_PONTE) -> str:
    dados: dict[str, Any] = {"tipo": "bem_vindo", "versao": versao}
    if ponte is not None:
        dados["ponte"] = ponte
    return _json(dados)


def msg_pong(id_: int | None = None) -> str:
    return _json(_com_id({"tipo": "pong"}, id_))


def msg_eco(texto: str, id_: int | None = None) -> str:
    return _json(_com_id({"tipo": "eco", "texto": texto}, id_))


def msg_erro(
    codigo: Codigo, mensagem: str | None = None, id_: int | None = None, pedido: int | None = None,
) -> str:
    dados: dict[str, Any] = {"tipo": "erro", "codigo": str(codigo)}
    if mensagem:
        dados["mensagem"] = mensagem
    if pedido is not None:
        dados["pedido"] = pedido
    return _json(_com_id(dados, id_))


def msg_estado(pedido: int, estado: str = ESTADO_A_TRANSCREVER) -> str:
    return _json({"tipo": "estado", "pedido": pedido, "estado": estado})


def msg_transcricao(pedido: int, texto: str, lingua: str) -> str:
    """``texto`` já tem de vir limpo e com 1 a 1024 bytes (``pedidos.py``)."""
    return _json({"tipo": "transcricao", "pedido": pedido, "texto": texto, "lingua": lingua})


def ler_mensagem(frame: str) -> Mensagem:
    """Frame de texto numa ligação já autenticada. Levanta ``ErroMensagem``.

    Erros de conteúdo dão ``erro`` e a ligação mantém-se (secções 2 e 5). O
    limite de 4096 bytes é aplicado antes, pelo WebSocket. Os frames binários
    não passam por aqui: são áudio de um pedido (secção 8, ``pedidos.py``).
    """
    return validar_mensagem(descodificar(frame))
