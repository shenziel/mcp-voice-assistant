"""Conversas com o opencode, uma por dispositivo (docs/PROTOCOLO.md v3, §9.1).

Requisitos: RF-CON-01 (sessão do opencode reutilizada entre pedidos),
RF-CON-02 (expira ``[sessao].tempo_limite`` segundos, por omissão 300, depois
da mensagem terminal do último pedido que chegou ao opencode) e RF-CON-03
(reinício pelo botão secundário, ``conversa_reiniciar``).

Lógica pura, só em memória e com o relógio injetado:

- a chave é o ``dispositivo`` do ``ola``, não a ligação: a conversa sobrevive
  a religações e ao fecho 4005; reiniciar a ponte começa conversas novas;
- um pedido em curso nunca faz a conversa expirar;
- expirar ou reiniciar só **esquece** a conversa na ponte. A sessão nunca é
  apagada no opencode, que guarda o histórico no seu disco (decisão do
  utilizador, docs/DECISOES.md 2026-12-19). Por isso este módulo não tem
  nenhuma operação que fale com o opencode.

Uso previsto pelo servidor (P2)::

    c = conversas.abrir(dispositivo)          # antes de perguntar
    if c.sessao is None:
        c.sessao = await cliente.criar_sessao(...)  # conversa nova
    texto = await cliente.enviar_mensagem(c.sessao, formatar_pergunta(t, lingua))
    conversas.fechar(c)                       # na mensagem terminal do pedido

Também se define aqui o formato com que a ponte indica ao agente ``voz`` a
língua detetada (``formatar_pergunta``; RF-PON-03, RF-PON-06).
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field

from .config import LINGUAS, SESSAO_TEMPO_LIMITE_POR_OMISSAO, Lingua

Relogio = Callable[[], float]


def formatar_pergunta(texto: str, lingua: Lingua) -> str:
    """Texto enviado ao agente: ``"[lingua: pt] <pergunta>"``.

    Uma etiqueta fixa no início, na mesma linha, com o código da língua
    detetada pelo STT (``pt`` = português europeu, ``en`` = inglês). É o
    formato usado nos testes do agente (``mcp/opencode/verificar_voz.py``) e o
    prompt ``mcp/opencode/voz.md`` aceita qualquer indicação clara da língua.
    """
    if lingua not in LINGUAS:
        raise ValueError(f"língua inválida: {lingua!r}")
    return f"[lingua: {lingua}] {texto}"


@dataclass(eq=False)
class Conversa:
    """Conversa de um dispositivo. ``sessao`` é o id da sessão do opencode
    (``None`` até ser criada no primeiro pedido)."""

    dispositivo: str
    sessao: str | None = None
    em_curso: int = 0  # pedidos entre abrir() e fechar()
    # Dono da pergunta que está a correr na sessão (o servidor guarda aqui o
    # seu pedido). Só o dono pode pedir ao opencode que pare: uma ligação
    # antiga (4005) não interrompe a pergunta da ligação nova.
    dono: object | None = None
    ultimo_fim: float | None = None  # terminal do último pedido que chegou ao opencode
    pedidos: int = field(default=0)  # pedidos que chegaram ao opencode (para o log)


class Conversas:
    """Conversas em memória, por dispositivo (RF-CON-01 a RF-CON-03)."""

    def __init__(
        self,
        tempo_limite: float = SESSAO_TEMPO_LIMITE_POR_OMISSAO,
        relogio: Relogio = time.monotonic,
    ) -> None:
        if not tempo_limite > 0:
            raise ValueError(f"tempo_limite inválido: {tempo_limite!r}")
        self.tempo_limite = float(tempo_limite)
        self._relogio = relogio
        self._conversas: dict[str, Conversa] = {}

    def __len__(self) -> int:
        return len(self._conversas)

    def _expirou(self, c: Conversa, agora: float) -> bool:
        if c.em_curso > 0:
            return False  # um pedido em curso nunca a faz expirar
        if c.ultimo_fim is None:
            return True  # nenhum pedido chegou ao opencode: nada a guardar
        return agora - c.ultimo_fim >= self.tempo_limite

    def atual(self, dispositivo: str) -> Conversa | None:
        """A conversa ainda válida do dispositivo, sem a alterar (diagnóstico)."""
        c = self._conversas.get(dispositivo)
        if c is None or self._expirou(c, self._relogio()):
            return None
        return c

    def abrir(self, dispositivo: str) -> Conversa:
        """Conversa para um pedido que vai ao opencode.

        Se a anterior expirou, esquece-a e começa outra, sem aviso ao
        dispositivo (§9.1). Conta o pedido como em curso até ``fechar``.
        """
        c = self._conversas.get(dispositivo)
        if c is not None and self._expirou(c, self._relogio()):
            c = None
        if c is None:
            c = Conversa(dispositivo)
            self._conversas[dispositivo] = c
        c.em_curso += 1
        return c

    def fechar(self, c: Conversa, chegou: bool = True) -> None:
        """Mensagem terminal de um pedido aberto com ``abrir``.

        ``chegou`` = o pedido chegou ao opencode (a sessão existe e o prompt
        foi aceite); só esses contam para a expiração. Se a conversa já foi
        esquecida (reinício a meio), não é recuperada.
        """
        if c.em_curso > 0:
            c.em_curso -= 1
        if chegou and c.sessao is not None:
            c.ultimo_fim = self._relogio()
            c.pedidos += 1
        if self._conversas.get(c.dispositivo) is c and self._expirou(c, self._relogio()):
            del self._conversas[c.dispositivo]

    def esquecer(self, c: Conversa) -> bool:
        """Esquece ``c`` se ainda for a conversa atual do dispositivo (p. ex. a
        sessão deixou de existir no opencode: 404). Só na ponte."""
        if self._conversas.get(c.dispositivo) is c:
            del self._conversas[c.dispositivo]
            return True
        return False

    def reiniciar(self, dispositivo: str) -> bool:
        """Esquece a conversa do dispositivo (``conversa_reiniciar``; RF-CON-03).

        Só na ponte: a sessão fica no opencode. Devolve ``True`` se havia uma
        conversa. Um pedido ainda em curso nessa conversa (p. ex. numa ligação
        substituída) acaba nela, mas o pedido seguinte começa outra.
        """
        return self._conversas.pop(dispositivo, None) is not None

    def limpar(self) -> int:
        """Esquece as conversas expiradas (só para libertar memória). Devolve quantas."""
        agora = self._relogio()
        expiradas = [d for d, c in self._conversas.items() if self._expirou(c, agora)]
        for d in expiradas:
            del self._conversas[d]
        return len(expiradas)
