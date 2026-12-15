"""Pedidos de áudio de uma ligação (docs/PROTOCOLO.md v2, secção 8).

Lógica pura, sem rede nem ficheiros, com o relógio injetado: recebe as
mensagens do dispositivo já validadas por ``protocolo.py`` e os blocos
binários, e devolve a lista de **ações** que o servidor executa (enviar uma
mensagem, transcrever, transcrever de novo com a língua forçada, cancelar o
STT, escrever no log).

Requisitos: RF-PON-02 (juntar os blocos), RF-PON-03 (língua pt/en; outra
leva a uma segunda transcrição em ``[stt].lingua_alternativa``), RF-PON-04 (transcrição devolvida), RF-PON-05 (sem fala:
menos de blocos_minimos blocos com energia ou transcrição vazia dão ``nao_percebi``),
RF-DIS-04 e RF-DIS-05 (limites de duração verificados na ponte), RF-ERR-03
(tempo sem blocos e ligação perdida).

Fases de um pedido::

    LIVRE --audio_inicio--> A_GRAVAR --audio_fim--> A_TRANSCREVER --concluir/falhou--> LIVRE
                                                    A_TRANSCREVER --concluir (língua fora de pt/en)
                                                        --> A_TRANSCREVER (RepetirSTT, 2.ª passagem)
                                                    A_TRANSCREVER --filtrar_energia (sem fala)--> LIVRE
                              |  erro (curto, longo, inválido, tempo) ou cancelar -> LIVRE
                              A_TRANSCREVER --audio_cancelar ou fechar--> LIVRE (CancelarSTT)

Cada ``audio_inicio`` (aceite ou recusado) produz exatamente uma mensagem
terminal com o mesmo ``pedido``, exceto se for cancelado (regra 8.3.6).
"""

from __future__ import annotations

import re
import time
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum

from . import protocolo
from .audio import BLOCOS_MINIMOS_POR_OMISSAO, Energia
from .config import ENERGIA_MINIMA_POR_OMISSAO, LINGUAS, Lingua
from .protocolo import AudioCancelar, AudioFim, AudioInicio, Codigo
from .stt.base import Transcricao, limpar_texto

Relogio = Callable[[], float]


class Fase(Enum):
    LIVRE = "livre"
    A_GRAVAR = "a_gravar"
    A_TRANSCREVER = "a_transcrever"


# ---------------------------------------------------------------- ações ---

@dataclass(frozen=True)
class Enviar:
    """Enviar este frame de texto ao dispositivo."""

    texto: str


@dataclass(frozen=True)
class Transcrever:
    """Correr o STT sobre ``pcm`` (s16le, 16 kHz, mono) e depois chamar
    ``concluir`` ou ``falhou`` com o mesmo ``pedido``."""

    pedido: int
    pcm: bytes

    def __repr__(self) -> str:  # nunca o áudio no log
        return f"Transcrever(pedido={self.pedido}, {len(self.pcm)} bytes)"


@dataclass(frozen=True)
class RepetirSTT:
    """Transcrever de novo o mesmo áudio com a língua forçada a ``lingua`` e
    chamar ``concluir(pedido, t, forcada=lingua)`` ou ``falhou``, dentro do
    mesmo tempo limite da primeira passagem (PROTOCOLO §8.3, regra 8)."""

    pedido: int
    lingua: Lingua


@dataclass(frozen=True)
class CancelarSTT:
    """Cancelar o STT em curso deste pedido (e matar o processo)."""

    pedido: int


@dataclass(frozen=True)
class Registar:
    """Linha para o log (nunca com áudio nem texto transcrito)."""

    mensagem: str


Acao = Enviar | Transcrever | RepetirSTT | CancelarSTT | Registar


def _segundos(n_bytes: int) -> float:
    return n_bytes / (protocolo.AUDIO_TAXA * protocolo.AUDIO_BYTES_AMOSTRA * protocolo.AUDIO_CANAIS)


def _codigo_lingua(lingua: str) -> str:
    """Código de língua seguro para o log (vem do motor de STT)."""
    return re.sub(r"[^a-z-]", "?", str(lingua).lower())[:8] or "?"


def normalizar_transcricao(texto: str) -> str:
    """Texto pronto para ``transcricao``: sem anotações de não-fala nem
    caracteres de controlo, espaços juntos e no máximo 1024 bytes UTF-8,
    cortado numa fronteira de carácter. "" se não sobrar fala (RF-PON-05)."""
    # Surrogates isolados (texto que não é UTF-8 válido) passam a "?": o
    # envio pelo WebSocket nunca pode falhar por causa do texto.
    valido = texto.encode("utf-8", "replace").decode("utf-8")
    sem_controlo = "".join(" " if unicodedata.category(c) == "Cc" else c for c in valido)
    limpo = limpar_texto(sem_controlo)
    dados = limpo.encode("utf-8")
    if len(dados) > protocolo.TRANSCRICAO_MAX_BYTES:
        limpo = dados[: protocolo.TRANSCRICAO_MAX_BYTES].decode("utf-8", "ignore").rstrip()
    return limpo


class Pedidos:
    """Estado dos pedidos de áudio de uma ligação: no máximo um ativo."""

    def __init__(
        self,
        relogio: Relogio = time.monotonic,
        energia_minima: float = ENERGIA_MINIMA_POR_OMISSAO,
        blocos_minimos: int = BLOCOS_MINIMOS_POR_OMISSAO,
        tempo_sem_blocos: float = protocolo.TEMPO_SEM_BLOCOS,
        lingua_alternativa: Lingua = "pt",
    ) -> None:
        if lingua_alternativa not in LINGUAS:
            raise ValueError(f"lingua_alternativa inválida: {lingua_alternativa!r}")
        self._relogio = relogio
        self._lingua_alternativa: Lingua = lingua_alternativa
        self._energia_minima = energia_minima
        self.blocos_minimos = blocos_minimos
        self._tempo_sem_blocos = tempo_sem_blocos
        self.fase = Fase.LIVRE
        self.ativo: int | None = None
        self._audio = bytearray()
        self._ultimo = 0.0  # instante do audio_inicio ou do último bloco
        self._ignorar_fim: int | None = None  # pedido descartado por audio_longo (regra 8.3.2)
        self._avisou_binario = False  # log de binários fora de pedido, uma vez por sequência

    # ------------------------------------------------------- auxiliares ---

    def _livre(self) -> None:
        self.fase = Fase.LIVRE
        self.ativo = None
        self._audio = bytearray()  # liberta a memória do áudio

    def _terminar_com_erro(self, codigo: Codigo, mensagem: str, id_: int | None = None) -> list[Acao]:
        """Mensagem terminal de erro para o pedido ativo e volta a LIVRE."""
        pedido = self.ativo
        assert pedido is not None
        n = len(self._audio)
        self._livre()
        self._avisou_binario = False
        return [
            Registar(f"pedido {pedido} descartado ({codigo}): {mensagem}; {n} bytes recebidos"),
            Enviar(protocolo.msg_erro(codigo, mensagem, id_, pedido)),
        ]

    @property
    def em_gravacao(self) -> bool:
        return self.fase is Fase.A_GRAVAR

    @property
    def bytes_recebidos(self) -> int:
        return len(self._audio)

    # --------------------------------------------------------- mensagens ---

    def inicio(self, m: AudioInicio) -> list[Acao]:
        """``audio_inicio`` (regras 8.3.3 e 8.3.5)."""
        if self.fase is not Fase.LIVRE and m.pedido == self.ativo:
            # Mesmo número do ativo: `ocupado` seria uma segunda mensagem
            # terminal para esse `pedido` (regra 8.3.6). O ativo não é afetado.
            return [
                Registar(f"audio_inicio repetido do pedido ativo {m.pedido} recusado"),
                Enviar(protocolo.msg_erro(
                    Codigo.PEDIDO_INVALIDO, f"o pedido {m.pedido} já está ativo", m.id, m.pedido)),
            ]
        if self.fase is not Fase.LIVRE:
            # O ativo continua; o novo termina já com `ocupado`.
            return [
                Registar(f"pedido {m.pedido} recusado (ocupado com o pedido {self.ativo})"),
                Enviar(protocolo.msg_erro(Codigo.OCUPADO, "outro pedido ativo", m.id, m.pedido)),
            ]
        if not m.formato_valido():
            return [
                Registar(f"pedido {m.pedido} recusado (audio_invalido): formato, taxa ou canais"),
                Enviar(protocolo.msg_erro(
                    Codigo.AUDIO_INVALIDO,
                    f"esperado {protocolo.AUDIO_FORMATO}, {protocolo.AUDIO_TAXA} Hz, "
                    f"{protocolo.AUDIO_CANAIS} canal",
                    m.id, m.pedido,
                )),
            ]
        self.fase = Fase.A_GRAVAR
        self.ativo = m.pedido
        self._audio = bytearray()
        self._ultimo = self._relogio()
        self._ignorar_fim = None
        self._avisou_binario = False
        return [Registar(f"pedido {m.pedido}: a gravar")]

    def bloco(self, dados: bytes) -> list[Acao]:
        """Frame binário depois da autenticação (secção 2 e regras 8.1, 8.3.2, 8.3.5)."""
        if self.fase is not Fase.A_GRAVAR:
            # Fora de um pedido em gravação: descartado sem resposta.
            if self._avisou_binario:
                return []
            self._avisou_binario = True
            return [Registar(f"binário de {len(dados)} bytes fora de um pedido em gravação descartado "
                             "(os seguintes desta sequência também, sem novo registo)")]
        self._ultimo = self._relogio()
        if not dados or len(dados) % protocolo.AUDIO_BYTES_AMOSTRA:
            return self._terminar_com_erro(
                Codigo.AUDIO_INVALIDO, f"bloco com {len(dados)} bytes (tem de ser par e não vazio)"
            )
        if len(self._audio) + len(dados) > protocolo.AUDIO_MAX_BYTES:
            pedido = self.ativo
            acoes = self._terminar_com_erro(
                Codigo.AUDIO_LONGO, f"mais de {protocolo.AUDIO_MAX_BYTES} bytes (30,5 s)"
            )
            # Os binários seguintes e o audio_fim deste pedido são ignorados.
            self._ignorar_fim = pedido
            self._avisou_binario = True
            return acoes
        self._audio += dados
        return []

    def fim(self, m: AudioFim) -> list[Acao]:
        """``audio_fim`` (regras 8.3.1, 8.3.2 e 8.3.4)."""
        if self.fase is not Fase.A_GRAVAR or m.pedido != self.ativo:
            if self.fase is Fase.LIVRE and m.pedido == self._ignorar_fim:
                self._ignorar_fim = None
                return [Registar(f"audio_fim do pedido {m.pedido} ignorado (já descartado por audio_longo)")]
            return self._pedido_invalido(m.pedido, m.id, "audio_fim")
        n = len(self._audio)
        motivo = f", motivo={m.motivo}" if m.motivo else ""
        if n < protocolo.AUDIO_MIN_BYTES:
            return self._terminar_com_erro(
                Codigo.AUDIO_CURTO, f"{n} bytes, mínimo {protocolo.AUDIO_MIN_BYTES} (0,5 s)", m.id
            )
        pcm = bytes(self._audio)
        self._audio = bytearray()
        self.fase = Fase.A_TRANSCREVER
        self._avisou_binario = False
        return [
            Registar(f"pedido {m.pedido}: fim da gravação ({n} bytes, {_segundos(n):.1f} s{motivo}); a transcrever"),
            Enviar(protocolo.msg_estado(m.pedido)),
            Transcrever(m.pedido, pcm),
        ]

    def cancelar(self, m: AudioCancelar) -> list[Acao]:
        """``audio_cancelar``: descarta o pedido sem resposta (regras 8.3.4 e 8.3.6)."""
        if self.fase is Fase.LIVRE or m.pedido != self.ativo:
            return self._pedido_invalido(m.pedido, m.id, "audio_cancelar")
        acoes: list[Acao] = [Registar(f"pedido {m.pedido} cancelado pelo dispositivo ({self.fase.value})")]
        if self.fase is Fase.A_TRANSCREVER:
            acoes.append(CancelarSTT(m.pedido))
        self._livre()
        self._avisou_binario = False
        return acoes

    def _pedido_invalido(self, pedido: int, id_: int | None, tipo: str) -> list[Acao]:
        return [
            Registar(f"{tipo} do pedido {pedido} recusado (pedido ativo: {self.ativo})"),
            Enviar(protocolo.msg_erro(Codigo.PEDIDO_INVALIDO, f"o pedido {pedido} não está ativo", id_, pedido)),
        ]

    # ------------------------------------------------------------ tempos ---

    def prazo(self) -> float | None:
        """Instante (no relógio injetado) em que a gravação esgota o tempo, ou ``None``."""
        if self.fase is not Fase.A_GRAVAR:
            return None
        return self._ultimo + self._tempo_sem_blocos

    def verificar_tempo(self) -> list[Acao]:
        """5 s sem blocos nem ``audio_fim`` durante a gravação: ``tempo_esgotado`` (regra 8.3.9)."""
        limite = self.prazo()
        if limite is None or self._relogio() < limite:
            return []
        return self._terminar_com_erro(
            Codigo.TEMPO_ESGOTADO, f"{self._tempo_sem_blocos:g} s sem blocos de áudio"
        )

    # --------------------------------------------------- resultado do STT ---

    def _a_transcrever(self, pedido: int) -> bool:
        return self.fase is Fase.A_TRANSCREVER and self.ativo == pedido

    def filtrar_energia(self, pedido: int, energia: Energia) -> tuple[bool, list[Acao]]:
        """Filtro de silêncio antes do STT (RF-PON-05, PROTOCOLO §8.3, regra 7).

        Devolve ``(chamar_stt, ações)``. As ações têm sempre a linha de
        diagnóstico (só números). ``energia`` tem de ter sido calculada com
        ``analisar_energia(pcm, self.blocos_minimos)``. Se menos de
        ``blocos_minimos`` blocos considerados (sem as pontas de 300 ms) tiverem
        RMS >= ``energia_minima``, o pedido termina com ``erro nao_percebi`` e
        o STT não é chamado. ``energia_minima`` = 0 desliga o filtro. Se o
        pedido já não estiver ativo (cancelado), não faz nada.
        """
        if not self._a_transcrever(pedido):
            return False, []
        acima = energia.blocos_acima(self._energia_minima)
        sem_fala = self._energia_minima > 0 and acima < self.blocos_minimos
        decisao = "filtrado_energia" if sem_fala else "enviado_stt"
        diagnostico = Registar(
            f"pedido {pedido}: energia decisao={decisao} limiar={self._energia_minima:g} "
            f"blocos_minimos={self.blocos_minimos} blocos_acima={acima}/{len(energia.considerados)} "
            f"{energia.resumo()}"
        )
        if not sem_fala:
            return True, [diagnostico]
        self._livre()
        return False, [
            diagnostico,
            Enviar(protocolo.msg_erro(Codigo.NAO_PERCEBI, "sem fala reconhecida", pedido=pedido)),
        ]

    def concluir(self, pedido: int, t: Transcricao, forcada: Lingua | None = None) -> list[Acao]:
        """Resultado do STT. Ignorado se o pedido já não estiver ativo (cancelado).

        ``forcada`` é a língua imposta ao motor na segunda passagem (``None``
        na primeira). Regras 8.3.7 e 8.3.8:

        - texto vazio depois de limpo: ``nao_percebi`` (sem segunda passagem);
        - 1.ª passagem com língua fora de pt/en: ``RepetirSTT`` com
          ``lingua_alternativa``; o pedido continua ativo;
        - 2.ª passagem: ``transcricao`` com ``lingua`` = ``forcada``, ou
          ``nao_percebi`` se o motor devolver outra língua.
        """
        if not self._a_transcrever(pedido):
            return []
        texto = normalizar_transcricao(t.texto)
        if not texto:  # RF-PON-05
            self._livre()
            passagem = " na segunda passagem" if forcada is not None else ""
            return [
                Registar(f"pedido {pedido}: transcrição vazia{passagem} (nao_percebi)"),
                Enviar(protocolo.msg_erro(Codigo.NAO_PERCEBI, "sem fala reconhecida", pedido=pedido)),
            ]
        detetada = str(t.lingua).strip().lower()
        if forcada is not None:
            if detetada and detetada != forcada:  # o motor não respeitou a língua forçada
                self._livre()
                return [
                    Registar(f"pedido {pedido}: segunda passagem devolveu a língua "
                             f"{_codigo_lingua(detetada)} em vez de {forcada} (nao_percebi)"),
                    Enviar(protocolo.msg_erro(Codigo.NAO_PERCEBI, "língua não suportada", pedido=pedido)),
                ]
            detetada = forcada
        elif detetada not in LINGUAS:  # RF-PON-03, regra 8.3.8
            alternativa = self._lingua_alternativa
            return [
                Registar(f"pedido {pedido}: língua {_codigo_lingua(detetada)} fora de pt/en; "
                         f"segunda passagem em {alternativa}"),
                RepetirSTT(pedido, alternativa),
            ]
        self._livre()
        lingua: Lingua = detetada  # type: ignore[assignment]
        return [
            Registar(f"pedido {pedido}: transcrição com {len(texto.encode())} bytes, lingua={lingua}"),
            Enviar(protocolo.msg_transcricao(pedido, texto, lingua)),
        ]

    def falhou(self, pedido: int, motivo: str) -> list[Acao]:
        """O STT falhou ou excedeu o tempo: ``stt_falhou``. Ignorado se cancelado."""
        if not self._a_transcrever(pedido):
            return []
        self._livre()
        return [
            Registar(f"pedido {pedido}: STT falhou ({motivo})"),
            Enviar(protocolo.msg_erro(Codigo.STT_FALHOU, "a transcrição falhou", pedido=pedido)),
        ]

    # ----------------------------------------------------------- ligação ---

    def fechar(self) -> list[Acao]:
        """Ligação fechada: descarta o áudio e cancela o STT, sem mensagens (RF-ERR-03)."""
        if self.fase is Fase.LIVRE:
            return []
        pedido = self.ativo
        assert pedido is not None
        acoes: list[Acao] = [Registar(f"ligação fechada com o pedido {pedido} ativo ({self.fase.value}); descartado")]
        if self.fase is Fase.A_TRANSCREVER:
            acoes.append(CancelarSTT(pedido))
        self._livre()
        return acoes
