"""Cliente HTTP do ``opencode serve`` (API v2, confirmada no OpenAPI do opencode v2.3.0).

Rotas usadas (todas com autenticação HTTP Basic, utilizador ``opencode``,
quando há palavra-passe em ``OPENCODE_SERVER_PASSWORD``; RF-CFG-08):

- ``POST /api/session``                              cria sessão -> ``{"data": {"id": "ses_..."}}``
- ``POST /api/session/{id}/prompt``                  ``{"text": ...}``; só põe a mensagem na fila
- ``POST /api/experimental/session/{id}/wait``       bloqueia até a sessão ficar inativa (204)
- ``GET  /api/session/{id}/message?order=desc``      mensagens; a resposta é ``type == "assistant"``
  com ``content[*]`` do tipo ``{"type": "text", "text": ...}``, depois da mensagem
  ``type == "user"`` da pergunta atual (a que não existia antes do prompt)
- ``POST /api/session/{id}/interrupt``               pára a execução (usado quando se esgota o tempo)

Todo o pedido (criar sessão, enviar, esperar, ler) respeita o tempo limite
configurado (RF-ERR-04, 60 s por omissão). Usa só a biblioteca padrão
(``urllib`` em ``asyncio.to_thread``).
"""

from __future__ import annotations

import asyncio
import base64
import http.client
import json
import socket
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Collection
from typing import Any

from .config import ConfigOpencode

UTILIZADOR = "opencode"
_INTERVALO_SONDAGEM = 0.25
_FIM_DE_TURNO = {"stop", "length", "content-filter", "error"}
# Tempo mínimo dado ao pedido de interrupção quando o prazo já se esgotou.
_INTERRUPCAO_MIN = 0.5
_INTERRUPCAO_MAX = 2.0


class ErroOpencode(Exception):
    """Falha ao falar com o opencode (ligação recusada, HTTP de erro, resposta inválida)."""


class ErroTempoLimite(ErroOpencode):
    """O opencode não respondeu dentro do tempo limite (RF-ERR-04)."""


def _texto_de(mensagem: dict[str, Any]) -> str:
    partes = mensagem.get("content") or []
    return "".join(
        str(p.get("text", "")) for p in partes if isinstance(p, dict) and p.get("type") == "text"
    ).strip()


def _turno_atual(
    mensagens: list[dict[str, Any]], conhecidas: Collection[str] = ()
) -> list[dict[str, Any]] | None:
    """Mensagens (ordem cronológica) depois da pergunta atual.

    A pergunta atual é a última mensagem ``user`` cujo ``id`` não está em
    ``conhecidas`` (ids que já existiam antes de enviar o prompt). Devolve
    ``None`` se essa mensagem ainda não aparece na janela lida: como o
    ``POST /prompt`` só põe a mensagem na fila, o turno anterior (já terminado)
    não pode ser confundido com a resposta à pergunta nova.
    """
    for i in range(len(mensagens) - 1, -1, -1):
        m = mensagens[i]
        if m.get("type") == "user" and m.get("id") not in conhecidas:
            return mensagens[i + 1 :]
    return None


def turno_terminado(mensagens: list[dict[str, Any]], conhecidas: Collection[str] = ()) -> bool:
    """Indica se o agente já terminou de responder à pergunta atual."""
    depois = _turno_atual(mensagens, conhecidas)
    if depois is None:
        return False
    if any(m.get("type") == "idle" for m in depois):
        return True
    assistentes = [m for m in depois if m.get("type") == "assistant"]
    return bool(assistentes) and assistentes[-1].get("finish") in _FIM_DE_TURNO


def extrair_texto_resposta(
    mensagens: list[dict[str, Any]], conhecidas: Collection[str] = ()
) -> str:
    """Devolve o texto da última mensagem do assistente com texto, após a pergunta atual.

    ``mensagens`` está em ordem cronológica (mais antiga primeiro). Se a última
    mensagem do assistente terminou com ``finish: "error"`` e não tem texto, é
    uma falha (não se devolve o texto de uma mensagem intermédia).
    """
    depois = _turno_atual(mensagens, conhecidas)
    if depois is None:
        raise ErroOpencode("a pergunta enviada não aparece nas mensagens do opencode")
    assistentes = [m for m in depois if m.get("type") == "assistant"]
    if assistentes and assistentes[-1].get("finish") == "error" and not _texto_de(assistentes[-1]):
        detalhe = assistentes[-1].get("error") or "sem detalhe"
        raise ErroOpencode(f"o opencode terminou a resposta com erro: {detalhe}")
    for m in reversed(depois):
        if m.get("type") == "assistant":
            texto = _texto_de(m)
            if texto:
                return texto
    erros = [m.get("error") for m in depois if m.get("error")]
    if erros:
        raise ErroOpencode(f"o opencode devolveu um erro: {erros[-1]}")
    raise ErroOpencode("a resposta do opencode não tem texto")


class ClienteOpencode:
    def __init__(self, cfg: ConfigOpencode) -> None:
        self.cfg = cfg
        self.url = cfg.url.rstrip("/")

    # ---------- HTTP de baixo nível ----------

    def _cabecalhos(self, com_corpo: bool) -> dict[str, str]:
        h = {"Accept": "application/json"}
        if com_corpo:
            h["Content-Type"] = "application/json"
        if self.cfg.palavra_passe:
            cred = base64.b64encode(f"{UTILIZADOR}:{self.cfg.palavra_passe}".encode()).decode()
            h["Authorization"] = f"Basic {cred}"
        return h

    def _pedido_bloqueante(
        self, metodo: str, caminho: str, corpo: dict[str, Any] | None, tempo: float
    ) -> Any:
        dados = None if corpo is None else json.dumps(corpo).encode("utf-8")
        if metodo == "POST" and dados is None:
            dados = b""
        req = urllib.request.Request(
            self.url + caminho, data=dados, method=metodo, headers=self._cabecalhos(corpo is not None)
        )
        try:
            with urllib.request.urlopen(req, timeout=tempo) as resp:
                bruto = resp.read()
        except urllib.error.HTTPError as e:
            try:
                detalhe = e.read().decode(errors="replace")[:300]
            except (http.client.HTTPException, OSError):
                # Corpo do erro cortado ou ligação perdida: o código HTTP basta (RF-ERR-04).
                detalhe = ""
            if e.code == 401:
                raise ErroOpencode(
                    "o opencode recusou a autenticação (401): confirma OPENCODE_SERVER_PASSWORD"
                ) from e
            raise ErroOpencode(f"{metodo} {caminho} -> HTTP {e.code}: {detalhe}") from e
        except urllib.error.URLError as e:
            if isinstance(e.reason, (TimeoutError, socket.timeout)):
                raise ErroTempoLimite(f"{metodo} {caminho} excedeu o tempo limite") from e
            raise ErroOpencode(f"não consegui ligar ao opencode em {self.url}: {e.reason}") from e
        except (TimeoutError, socket.timeout) as e:
            raise ErroTempoLimite(f"{metodo} {caminho} excedeu o tempo limite") from e
        except (http.client.HTTPException, OSError) as e:
            # Erros na leitura da resposta (RemoteDisconnected, ConnectionResetError,
            # IncompleteRead...) não são convertidos em URLError pelo urllib (RF-ERR-04).
            raise ErroOpencode(
                f"{metodo} {caminho}: a ligação ao opencode falhou: {e.__class__.__name__}: {e}"
            ) from e
        if not bruto:
            return None
        try:
            return json.loads(bruto)
        except ValueError as e:
            # JSONDecodeError e UnicodeDecodeError (bytes não UTF-8) são ValueError (RF-ERR-04).
            raise ErroOpencode(f"{metodo} {caminho}: resposta não é JSON") from e

    async def _pedido(
        self, metodo: str, caminho: str, corpo: dict[str, Any] | None = None, *, prazo: float
    ) -> Any:
        restante = prazo - asyncio.get_running_loop().time()
        if restante <= 0:
            raise ErroTempoLimite("tempo limite do opencode esgotado")
        return await asyncio.to_thread(self._pedido_bloqueante, metodo, caminho, corpo, restante)

    def _prazo(self) -> float:
        return asyncio.get_running_loop().time() + self.cfg.tempo_limite

    # ---------- operações ----------

    async def criar_sessao(self, titulo: str = "ponte de voz", *, prazo: float | None = None) -> str:
        corpo: dict[str, Any] = {"title": titulo}
        if self.cfg.agente:
            corpo["agent"] = self.cfg.agente
        r = await self._pedido("POST", "/api/session", corpo, prazo=prazo or self._prazo())
        try:
            return str(r["data"]["id"])
        except (KeyError, TypeError) as e:
            raise ErroOpencode(f"resposta inesperada ao criar sessão: {r!r}") from e

    async def _ler_mensagens(self, sid: str, *, prazo: float) -> list[dict[str, Any]]:
        """Últimas 50 mensagens da sessão, em ordem cronológica."""
        r = await self._pedido("GET", f"/api/session/{sid}/message?order=desc&limit=50", prazo=prazo)
        try:
            return list(reversed(r["data"]))
        except (KeyError, TypeError) as e:
            raise ErroOpencode(f"resposta inesperada ao ler mensagens: {r!r}") from e

    async def enviar_mensagem(
        self,
        sessao: str,
        texto: str,
        *,
        prazo: float | None = None,
        conhecidas: Collection[str] | None = None,
    ) -> str:
        """Envia ``texto`` para ``sessao``, espera que o agente termine e devolve o texto da resposta.

        ``conhecidas`` são os ids das mensagens que já existiam na sessão antes
        deste envio. Se for ``None`` (sessão possivelmente reutilizada), são lidos
        antes de enviar o prompt, para a resposta ficar presa à pergunta atual.
        Numa sessão acabada de criar, passa ``conhecidas=()``.
        """
        prazo = prazo or self._prazo()
        sid = urllib.parse.quote(sessao, safe="")
        if conhecidas is None:
            anteriores = await self._ler_mensagens(sid, prazo=prazo)
            conhecidas = {str(m["id"]) for m in anteriores if m.get("id") is not None}
        await self._pedido("POST", f"/api/session/{sid}/prompt", {"text": texto}, prazo=prazo)
        while True:
            await self._pedido("POST", f"/api/experimental/session/{sid}/wait", prazo=prazo)
            mensagens = await self._ler_mensagens(sid, prazo=prazo)
            if turno_terminado(mensagens, conhecidas):
                return extrair_texto_resposta(mensagens, conhecidas)
            # O wait pode voltar antes de o agente arrancar; volta a tentar até ao prazo.
            if prazo - asyncio.get_running_loop().time() <= _INTERVALO_SONDAGEM:
                raise ErroTempoLimite("o opencode não terminou a resposta dentro do tempo limite")
            await asyncio.sleep(_INTERVALO_SONDAGEM)

    async def interromper(self, sessao: str, *, prazo: float | None = None) -> None:
        """Pede ao opencode para parar a sessão (melhor esforço, ignora erros).

        Usa o tempo que resta até ``prazo`` (no máximo 2 s); se o prazo já se
        esgotou, dá-lhe só ``_INTERRUPCAO_MIN`` (0,5 s), que é o máximo que se
        acrescenta ao tempo limite configurado (RF-ERR-04).
        """
        sid = urllib.parse.quote(sessao, safe="")
        agora = asyncio.get_running_loop().time()
        restante = _INTERRUPCAO_MAX if prazo is None else prazo - agora
        prazo = agora + max(_INTERRUPCAO_MIN, min(_INTERRUPCAO_MAX, restante))
        try:
            await self._pedido("POST", f"/api/session/{sid}/interrupt", prazo=prazo)
        except ErroOpencode:
            pass

    async def perguntar(self, texto: str, titulo: str = "ponte de voz") -> str:
        """Cria uma sessão nova, envia ``texto`` e devolve a resposta, tudo dentro do tempo limite.

        Levanta ``ErroTempoLimite`` se o opencode não responder a tempo (RF-ERR-04).
        """
        prazo = self._prazo()
        sessao: str | None = None

        async def _fazer() -> str:
            nonlocal sessao
            sessao = await self.criar_sessao(titulo, prazo=prazo)
            return await self.enviar_mensagem(sessao, texto, prazo=prazo, conhecidas=())

        try:
            return await asyncio.wait_for(_fazer(), self.cfg.tempo_limite)
        except (TimeoutError, ErroTempoLimite) as e:
            if sessao is not None:
                await self.interromper(sessao, prazo=prazo)
            if isinstance(e, ErroTempoLimite):
                raise
            raise ErroTempoLimite(
                f"o opencode não respondeu em {self.cfg.tempo_limite:g} s"
            ) from e
