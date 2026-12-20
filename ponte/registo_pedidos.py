"""Log de pedidos da ponte (RF-PON-11; docs/DECISOES.md 2026-12-19).

JSON Lines, um ficheiro por dia (data local) em ``[registo].pasta``:
``pedidos-AAAA-MM-DD.jsonl``. Cada linha é um objeto com, sempre, estes campos:

======================  =====================================================
``hora``                ISO 8601 com fuso, ao milissegundo (fim do pedido)
``dispositivo``         o ``dispositivo`` do ``ola``
``pedido``              número do pedido
``lingua``              ``"pt"``, ``"en"`` ou ``null`` (sem transcrição)
``transcricao``         texto transcrito ou ``null``
``resposta``            texto enviado ao dispositivo (já normalizado e cortado) ou ``null``
``resultado``           ``"resposta"``, o ``codigo`` do ``erro`` terminal
                        (``nao_percebi``, ``opencode_falhou``...), ``"cancelado"``
                        (``audio_cancelar``) ou ``"ligacao_perdida"``
``gravacao_ms``         duração do áudio recebido, ou ``null``
``stt_ms``              tempo do STT (as duas passagens), ou ``null``
``opencode_ms``         tempo do opencode, ou ``null``
``total_ms``            de ``audio_inicio`` à mensagem terminal, ou ``null``
``resposta_bytes``      bytes UTF-8 do texto devolvido pelo opencode, antes
                        do corte a 2000 (``null`` sem resposta)
======================  =====================================================

Nunca regista áudio, token nem palavra-passe: o registo só tem os campos
acima, e nenhum deles vem da configuração (RF-CFG-08). **Privacidade:** guarda o
que foi dito em casa e o que o assistente respondeu, por isso a pasta é 0700, os
ficheiros 0600 e os ficheiros com mais de ``[registo].dias`` dias (14) são
apagados no arranque (``limpar``) e, depois, uma vez por dia, na primeira
escrita de cada dia.

Só a formatação e a escrita em ficheiro; o servidor liga-o na P2. O relógio
(``agora``, um ``datetime`` com fuso) é injetado para os testes.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import stat
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from .config import REGISTO_DIAS_POR_OMISSAO

Agora = Callable[[], datetime]

PREFIXO = "pedidos-"
SUFIXO = ".jsonl"
_RE_FICHEIRO = re.compile(r"pedidos-(\d{4})-(\d{2})-(\d{2})\.jsonl")
MODO_PASTA = 0o700
MODO_FICHEIRO = 0o600
CAMPOS = (
    "hora", "dispositivo", "pedido", "lingua", "transcricao", "resposta", "resultado",
    "gravacao_ms", "stt_ms", "opencode_ms", "total_ms", "resposta_bytes",
)

log = logging.getLogger(__name__)


def _agora_local() -> datetime:
    return datetime.now().astimezone()


def _texto(valor: str | None) -> str | None:
    """Texto seguro para UTF-8 (surrogates isolados passam a "?")."""
    if valor is None:
        return None
    return valor.encode("utf-8", "replace").decode("utf-8")


def _ms(segundos: float | None) -> int | None:
    if segundos is None:
        return None
    return max(0, round(segundos * 1000))


@dataclass(frozen=True)
class RegistoPedido:
    """Um pedido terminado. Durações em segundos (``None`` se o passo não correu)."""

    dispositivo: str
    pedido: int
    resultado: str
    lingua: str | None = None
    transcricao: str | None = None
    resposta: str | None = None
    resposta_bytes: int | None = None
    gravacao: float | None = None
    stt: float | None = None
    opencode: float | None = None
    total: float | None = None

    def para_dict(self, hora: datetime) -> dict[str, Any]:
        if hora.tzinfo is None:
            raise ValueError("a hora do registo tem de ter fuso")
        return {
            "hora": hora.isoformat(timespec="milliseconds"),
            "dispositivo": _texto(self.dispositivo),
            "pedido": self.pedido,
            "lingua": _texto(self.lingua),
            "transcricao": _texto(self.transcricao),
            "resposta": _texto(self.resposta),
            "resultado": _texto(self.resultado),
            "gravacao_ms": _ms(self.gravacao),
            "stt_ms": _ms(self.stt),
            "opencode_ms": _ms(self.opencode),
            "total_ms": _ms(self.total),
            "resposta_bytes": self.resposta_bytes,
        }


def formatar_linha(registo: RegistoPedido, hora: datetime) -> str:
    """Uma linha JSON (UTF-8 sem escapes ``\\uXXXX``), com ``\\n`` no fim.

    As quebras de linha dentro dos textos ficam escapadas pelo JSON, por isso
    cada pedido ocupa sempre uma só linha.
    """
    return json.dumps(registo.para_dict(hora), ensure_ascii=False, separators=(",", ":")) + "\n"


def nome_ficheiro(dia: date) -> str:
    return f"{PREFIXO}{dia.isoformat()}{SUFIXO}"


def _dia_do_ficheiro(nome: str) -> date | None:
    m = _RE_FICHEIRO.fullmatch(nome)
    if m is None:
        return None
    try:
        return date(int(m[1]), int(m[2]), int(m[3]))
    except ValueError:
        return None


class RegistoPedidos:
    """Escreve o log de pedidos em ``pasta`` (RF-PON-11)."""

    def __init__(self, pasta: Path, dias: int = REGISTO_DIAS_POR_OMISSAO, agora: Agora = _agora_local) -> None:
        if dias < 1:
            raise ValueError(f"dias inválido: {dias!r}")
        self.pasta = Path(pasta)
        self.dias = dias
        self._agora = agora
        self._limpo_em: date | None = None

    # ---------------------------------------------------------- pasta ---

    def _preparar_pasta(self) -> None:
        """Cria a pasta com 0700 e, se já existir, repõe 0700 (pode ser um volume)."""
        self.pasta.mkdir(mode=MODO_PASTA, parents=True, exist_ok=True)
        if stat.S_IMODE(self.pasta.stat().st_mode) != MODO_PASTA:
            os.chmod(self.pasta, MODO_PASTA)

    # -------------------------------------------------------- retenção ---

    def limpar(self) -> list[Path]:
        """Apaga os ficheiros com mais de ``dias`` dias, pela data do nome.

        Com ``dias`` = 14 e hoje a 2026-12-19, fica o de 2026-12-05 e sai o de
        2026-12-04. Ficheiros com outros nomes não são tocados. Devolve os
        apagados.
        """
        hoje = self._agora().date()
        limite = hoje - timedelta(days=self.dias)
        apagados: list[Path] = []
        self._limpo_em = hoje
        if not self.pasta.is_dir():
            return apagados
        for f in self.pasta.iterdir():
            dia = _dia_do_ficheiro(f.name)
            if dia is None or dia >= limite or not f.is_file() or f.is_symlink():
                continue
            try:
                f.unlink()
                apagados.append(f)
            except OSError as e:
                log.warning("não consegui apagar o registo antigo %s (%s)", f.name, type(e).__name__)
        if apagados:
            log.info("registo de pedidos: %d ficheiro(s) com mais de %d dias apagado(s)", len(apagados), self.dias)
        return apagados

    def limpar_se_mudou_o_dia(self) -> list[Path]:
        """``limpar`` se ainda não correu hoje (tarefa diária do servidor)."""
        if self._limpo_em == self._agora().date():
            return []
        return self.limpar()

    # --------------------------------------------------------- escrita ---

    def escrever(self, registo: RegistoPedido) -> Path:
        """Acrescenta uma linha ao ficheiro do dia (cria-o com 0600). Devolve o ficheiro."""
        hora = self._agora()
        if self._limpo_em != hora.date():
            self.limpar()  # uma vez por dia
        self._preparar_pasta()
        caminho = self.pasta / nome_ficheiro(hora.date())
        linha = formatar_linha(registo, hora).encode("utf-8")
        fd = os.open(
            caminho, os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), MODO_FICHEIRO,
        )
        try:
            if stat.S_IMODE(os.fstat(fd).st_mode) != MODO_FICHEIRO:
                os.fchmod(fd, MODO_FICHEIRO)
            os.write(fd, linha)
        finally:
            os.close(fd)
        return caminho

    async def registar(self, registo: RegistoPedido) -> None:
        """Como ``escrever``, numa thread; uma falha fica numa linha do log e não para a ponte."""
        try:
            await asyncio.to_thread(self.escrever, registo)
        except OSError as e:
            log.warning("não consegui escrever o registo de pedidos (%s)", type(e).__name__)
