"""Cliente HTTP do opencode 2.6.4 contra um servidor falso (RF-CON-01, RF-ERR-04, RF-CFG-06, RF-CFG-08)."""

import asyncio
import base64
import socket
import time

import pytest

from ponte.config import ConfigOpencode
from ponte.opencode_cliente import (
    ClienteOpencode,
    ErroOpencode,
    ErroTempoLimite,
    extrair_texto_resposta,
    turno_terminado,
)
from ponte.tests.conftest import ServidorFalso


def _cliente(url: str, **kw) -> ClienteOpencode:
    return ClienteOpencode(ConfigOpencode(url=url, **kw))


def test_perguntar_segue_as_rotas_confirmadas(opencode_falso: ServidorFalso) -> None:
    opencode_falso.estado.resposta = "São três horas."
    r = asyncio.run(_cliente(opencode_falso.url, agente="voz").perguntar("Que horas são?"))
    assert r == "São três horas."
    rotas = [(p.metodo, p.caminho.split("?")[0]) for p in opencode_falso.estado.pedidos]
    assert rotas == [
        ("POST", "/api/session"),
        ("POST", "/api/session/ses_falsa1/prompt"),
        ("POST", "/api/experimental/session/ses_falsa1/wait"),
        ("GET", "/api/session/ses_falsa1/message"),
    ]
    assert opencode_falso.estado.pedidos[0].corpo == {"title": "ponte de voz", "agent": "voz"}
    assert opencode_falso.estado.pedidos[1].corpo == {"text": "Que horas são?"}


def test_sem_palavra_passe_nao_envia_autorizacao(opencode_falso: ServidorFalso) -> None:
    asyncio.run(_cliente(opencode_falso.url).perguntar("olá"))
    assert all("Authorization" not in p.cabecalhos for p in opencode_falso.estado.pedidos)


def test_com_palavra_passe_usa_basic_auth(opencode_falso: ServidorFalso) -> None:
    opencode_falso.estado.palavra_passe = "pp"
    assert asyncio.run(_cliente(opencode_falso.url, palavra_passe="pp").perguntar("olá"))
    esperado = "Basic " + base64.b64encode(b"opencode:pp").decode()
    assert opencode_falso.estado.pedidos[0].cabecalhos["Authorization"] == esperado


def test_palavra_passe_errada(opencode_falso: ServidorFalso) -> None:
    opencode_falso.estado.palavra_passe = "certa"
    with pytest.raises(ErroOpencode, match="401"):
        asyncio.run(_cliente(opencode_falso.url, palavra_passe="errada").perguntar("olá"))


def test_tempo_limite_interrompe_a_sessao(opencode_falso: ServidorFalso) -> None:
    opencode_falso.estado.atraso_wait = 2.0
    inicio = time.monotonic()
    with pytest.raises(ErroTempoLimite):
        asyncio.run(_cliente(opencode_falso.url, tempo_limite=0.5).perguntar("olá"))
    assert time.monotonic() - inicio < 1.9
    assert opencode_falso.estado.pedidos[-1].caminho.endswith("/interrupt")


def test_wait_prematuro_volta_a_tentar(opencode_falso: ServidorFalso) -> None:
    opencode_falso.estado.waits_prematuros = 2
    assert asyncio.run(_cliente(opencode_falso.url).perguntar("olá")) == "Resposta de teste."
    waits = [p for p in opencode_falso.estado.pedidos if p.caminho.endswith("/wait")]
    assert len(waits) == 3


def test_servidor_inexistente() -> None:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        porta = s.getsockname()[1]
    with pytest.raises(ErroOpencode, match="não consegui ligar"):
        asyncio.run(_cliente(f"http://127.0.0.1:{porta}").perguntar("olá"))


def test_extrair_ultima_mensagem_com_texto_apos_ferramentas() -> None:
    msgs = [
        {"type": "user", "text": "antiga"},
        {"type": "assistant", "content": [{"type": "text", "text": "resposta antiga"}], "finish": "stop"},
        {"type": "user", "text": "nova"},
        {"type": "assistant", "content": [{"type": "text", "text": "Vou ver."}, {"type": "tool"}], "finish": "tool-calls"},
        {"type": "assistant", "content": [{"type": "reasoning", "text": "x"}, {"type": "text", "text": "Feito."}], "finish": "stop"},
        {"type": "idle", "outcome": "succeeded"},
    ]
    assert turno_terminado(msgs)
    assert extrair_texto_resposta(msgs) == "Feito."


def test_turno_por_terminar() -> None:
    msgs = [
        {"type": "user", "text": "nova"},
        {"type": "assistant", "content": [{"type": "text", "text": "Vou ver."}], "finish": "tool-calls"},
    ]
    assert not turno_terminado(msgs)


def test_resposta_sem_texto_com_erro() -> None:
    msgs = [{"type": "user", "text": "x"}, {"type": "assistant", "content": [], "error": {"message": "sem modelo"}}]
    with pytest.raises(ErroOpencode, match="o modelo terminou a resposta com erro") as e:
        extrair_texto_resposta(msgs)
    assert "sem modelo" not in str(e.value)  # mensagem genérica (§9.3, regra 2)


def test_turno_sem_pergunta_atual_na_janela_nao_esta_terminado() -> None:
    """O turno anterior (já terminado) não conta como resposta à pergunta nova."""
    msgs = [
        {"id": "m1", "type": "user", "text": "antiga"},
        {"id": "m2", "type": "assistant", "content": [{"type": "text", "text": "x"}], "finish": "stop"},
        {"id": "m3", "type": "idle", "outcome": "succeeded"},
    ]
    assert not turno_terminado(msgs, {"m1", "m2", "m3"})
    with pytest.raises(ErroOpencode):
        extrair_texto_resposta(msgs, {"m1", "m2", "m3"})


def test_mesma_pergunta_repetida_em_sessao_reutilizada() -> None:
    """Com a mesma pergunta duas vezes, a âncora por id evita devolver a resposta antiga."""
    antigo = [
        {"id": "m2", "type": "assistant", "content": [{"type": "text", "text": "São 3h."}], "finish": "stop"},
        {"id": "m1", "type": "user", "text": "Que horas são?"},
    ]
    novo = [
        {"id": "m4", "type": "assistant", "content": [{"type": "text", "text": "São 4h."}], "finish": "stop"},
        {"id": "m3", "type": "user", "text": "Que horas são?"},
        *antigo,
    ]
    gets = iter([antigo, antigo, novo])
    cliente = _cliente("http://invalido", tempo_limite=5)

    async def _falso(metodo: str, caminho: str, corpo: object = None, *, prazo: float) -> object:
        if caminho.endswith("/message?order=desc&limit=50"):
            return {"data": next(gets)}
        return None

    cliente._pedido = _falso  # type: ignore[method-assign]
    assert asyncio.run(cliente.enviar_mensagem("ses_1", "Que horas são?")) == "São 4h."


def test_ultima_mensagem_com_finish_error_sem_texto_e_falha() -> None:
    msgs = [
        {"type": "user", "text": "x"},
        {"type": "assistant", "content": [{"type": "text", "text": "Vou ver."}], "finish": "tool-calls"},
        {"type": "assistant", "content": [], "finish": "error"},
    ]
    assert turno_terminado(msgs)
    with pytest.raises(ErroOpencode, match="erro"):
        extrair_texto_resposta(msgs)


def test_interromper_com_prazo_esgotado_nao_acrescenta_2s() -> None:
    """Servidor que aceita a ligação (backlog) mas nunca responde."""
    with socket.socket() as srv:
        srv.bind(("127.0.0.1", 0))
        srv.listen()
        cliente = _cliente(f"http://127.0.0.1:{srv.getsockname()[1]}")

        async def _correr() -> float:
            agora = asyncio.get_running_loop().time()
            await cliente.interromper("ses_1", prazo=agora)
            return asyncio.get_running_loop().time() - agora

        assert asyncio.run(_correr()) < 1.2


def test_agente_por_omissao_e_voz(opencode_falso: ServidorFalso) -> None:
    """RF-CON-04, RF-CON-05: sem configuração, a sessão é criada com o agente voz."""
    asyncio.run(ClienteOpencode(ConfigOpencode(url=opencode_falso.url)).perguntar("olá"))
    assert opencode_falso.estado.pedidos[0].corpo == {"title": "ponte de voz", "agent": "voz"}


def test_criar_sessao_com_o_agente_configurado(opencode_falso: ServidorFalso) -> None:
    sid = asyncio.run(_cliente(opencode_falso.url, agente="outro").criar_sessao())
    assert sid == "ses_falsa1"
    assert opencode_falso.estado.pedidos[0].corpo["agent"] == "outro"


SEGREDO_DO_FORNECEDOR = "Rate limit exceeded for key sk-or-v1-abc123 (free tier)"


@pytest.mark.parametrize("erro", [
    {"name": "APIError", "data": {"statusCode": 429, "message": SEGREDO_DO_FORNECEDOR}},
    {"_tag": "ProviderError", "message": SEGREDO_DO_FORNECEDOR},
    {"message": SEGREDO_DO_FORNECEDOR},
    {"name": "nome com espaços " + SEGREDO_DO_FORNECEDOR},
])
def test_erro_do_modelo_429_da_erro_generico(opencode_falso: ServidorFalso, erro: dict) -> None:
    """finish "error" sem texto (p. ex. limite gratuito, 429): ErroOpencode genérico,
    sem o texto do fornecedor nem a palavra-passe (§9.3, regra 2; RF-CFG-08)."""
    opencode_falso.estado.erro_modelo = erro
    opencode_falso.estado.palavra_passe = "pp-secreta"
    with pytest.raises(ErroOpencode) as e:
        asyncio.run(_cliente(opencode_falso.url, palavra_passe="pp-secreta").perguntar("olá"))
    assert not isinstance(e.value, ErroTempoLimite)
    msg = str(e.value)
    assert msg.startswith("o modelo terminou a resposta com erro")
    assert "sk-or" not in msg and "Rate limit" not in msg and "pp-secreta" not in msg
    assert len(msg) < 100


def test_erro_do_modelo_mostra_so_o_nome_do_tipo() -> None:
    msgs = [{"type": "user", "id": "u"},
            {"type": "assistant", "content": [], "finish": "error",
             "error": {"name": "APIError", "data": {"message": SEGREDO_DO_FORNECEDOR}}}]
    with pytest.raises(ErroOpencode, match=r"^o modelo terminou a resposta com erro \(APIError\)$"):
        extrair_texto_resposta(msgs)


def test_401_nao_mostra_a_palavra_passe(opencode_falso: ServidorFalso) -> None:
    opencode_falso.estado.palavra_passe = "certa"
    with pytest.raises(ErroOpencode) as e:
        asyncio.run(_cliente(opencode_falso.url, palavra_passe="errada-secreta").perguntar("olá"))
    assert "401" in str(e.value) and "errada-secreta" not in str(e.value)


# ----------------------------------------- volta de correções 1 (revisão R1) ---

def test_404_numa_sessao_da_erro_sessao_inexistente(opencode_falso: ServidorFalso) -> None:
    from ponte.opencode_cliente import ErroSessaoInexistente
    with pytest.raises(ErroSessaoInexistente) as e:
        asyncio.run(_cliente(opencode_falso.url).enviar_mensagem("ses_que_nao_existe", "olá", conhecidas=()))
    msg = str(e.value)
    assert "404" in msg and "SessionNotFoundError" in msg
    assert "ses_que_nao_existe" in msg  # a rota, sim; o corpo, não
    assert '"sessionID"' not in msg and "message" not in msg


def test_404_numa_rota_que_nao_e_de_sessao_nao_e_sessao_inexistente(opencode_falso: ServidorFalso) -> None:
    from ponte.opencode_cliente import ErroSessaoInexistente
    cliente = _cliente(opencode_falso.url)

    async def correr() -> None:
        await cliente._pedido("GET", "/api/xpto", prazo=asyncio.get_running_loop().time() + 2)

    with pytest.raises(ErroOpencode) as e:
        asyncio.run(correr())
    assert not isinstance(e.value, ErroSessaoInexistente)
    assert str(e.value) == "GET /api/xpto -> HTTP 404 (RouteNotFound)"  # sem o corpo


def test_corpo_do_erro_http_nunca_vai_para_a_mensagem() -> None:
    """Problema 5: só o código HTTP e o `_tag` validado."""
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a: object) -> None:
            pass

        def do_POST(self) -> None:
            corpo = b'{"_tag":"tag com espacos","message":"segredo do fornecedor sk-123"}'
            self.send_response(500)
            self.send_header("Content-Length", str(len(corpo)))
            self.end_headers()
            self.wfile.write(corpo)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        with pytest.raises(ErroOpencode) as e:
            asyncio.run(_cliente(f"http://127.0.0.1:{srv.server_address[1]}").criar_sessao())
    finally:
        srv.shutdown()
        srv.server_close()
    assert str(e.value) == "POST /api/session -> HTTP 500"


# ----------------------------------------- volta de correções 2 (revisão R2) ---

import contextlib
import json
import logging
import threading
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


@contextlib.contextmanager
def _servidor_fixo(responder: Callable[[str, str], tuple[int, object]]) -> Iterator[str]:
    """Servidor HTTP mínimo: ``responder(metodo, caminho)`` dá (código, corpo JSON)."""

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a: object) -> None:
            pass

        def _responder(self) -> None:
            n = int(self.headers.get("Content-Length") or 0)
            if n:
                self.rfile.read(n)
            codigo, corpo = responder(self.command, self.path.split("?", 1)[0])
            dados = json.dumps(corpo).encode()
            self.send_response(codigo)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(dados)))
            self.end_headers()
            self.wfile.write(dados)

        do_GET = do_POST = _responder

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{srv.server_address[1]}"
    finally:
        srv.shutdown()
        srv.server_close()


TEXTO_DA_CONVERSA = "a minha consulta médica é na terça"


@pytest.mark.parametrize("corpo", [
    {"data": {"texto": TEXTO_DA_CONVERSA}},
    {"data": TEXTO_DA_CONVERSA},
    {"erro": TEXTO_DA_CONVERSA, TEXTO_DA_CONVERSA: 1},
    [TEXTO_DA_CONVERSA],
    TEXTO_DA_CONVERSA,
])
def test_resposta_inesperada_nao_poe_o_conteudo_na_mensagem(
    corpo: object, caplog: pytest.LogCaptureFixture
) -> None:
    """Problema 1 (R2): só o tipo e as chaves validadas (RF-PON-11, RF-CFG-08)."""
    caplog.set_level(logging.DEBUG)

    def responder(metodo: str, caminho: str) -> tuple[int, object]:
        return 200, corpo

    with _servidor_fixo(responder) as url:
        c = _cliente(url)
        with pytest.raises(ErroOpencode, match="resposta inesperada ao criar sessão") as e1:
            asyncio.run(c.criar_sessao())

        async def ler() -> None:
            await c._ler_mensagens("ses_1", prazo=asyncio.get_running_loop().time() + 2)

        with pytest.raises(ErroOpencode, match="resposta inesperada ao ler mensagens") as e2:
            asyncio.run(ler())
    for msg in (str(e1.value), str(e2.value), caplog.text):
        assert "consulta" not in msg and "terça" not in msg
    if isinstance(corpo, dict):
        assert "dict com as chaves" in str(e1.value)


def test_resposta_inesperada_mostra_as_chaves_validas() -> None:
    with _servidor_fixo(lambda m, c: (200, {"dados": 1, "id": 2})) as url:
        with pytest.raises(ErroOpencode) as e:
            asyncio.run(_cliente(url).criar_sessao())
    assert str(e.value) == "resposta inesperada ao criar sessão: dict com as chaves ['dados', 'id']"


@pytest.mark.parametrize(("metodo", "caminho", "inexistente"), [
    ("POST", "/api/session/ses_1/prompt", True),
    ("GET", "/api/session/ses_1/message?order=desc&limit=50", True),
    ("POST", "/api/experimental/session/ses_1/wait", False),
    ("POST", "/api/session/ses_1/interrupt", False),
    ("GET", "/api/session/ses_1/prompt", False),
])
def test_so_o_404_de_prompt_e_message_e_sessao_inexistente(metodo: str, caminho: str, inexistente: bool) -> None:
    """Problema 2 (R2): um 404 no /wait (rota experimental) é um erro normal,
    senão cada pedido esqueceria a conversa e criaria uma sessão nova."""
    from ponte.opencode_cliente import ErroSessaoInexistente

    def responder(m: str, c: str) -> tuple[int, object]:
        return 404, {"_tag": "SessionNotFoundError" if "experimental" not in c else "RouteNotFound"}

    with _servidor_fixo(responder) as url:
        c = _cliente(url)

        async def pedir() -> None:
            await c._pedido(metodo, caminho, {} if metodo == "POST" else None,
                            prazo=asyncio.get_running_loop().time() + 2)

        with pytest.raises(ErroOpencode) as e:
            asyncio.run(pedir())
    assert isinstance(e.value, ErroSessaoInexistente) is inexistente
    assert "HTTP 404" in str(e.value)


def test_404_no_wait_ao_enviar_mensagem_nao_e_sessao_inexistente() -> None:
    """O fluxo completo: prompt aceite, /wait com 404 -> ErroOpencode normal."""
    from ponte.opencode_cliente import ErroSessaoInexistente

    def responder(m: str, c: str) -> tuple[int, object]:
        if c.endswith("/wait"):
            return 404, {"_tag": "RouteNotFound"}
        if c.endswith("/message"):
            return 200, {"data": []}
        return 200, {"data": {"id": "msg_1"}}

    with _servidor_fixo(responder) as url:
        with pytest.raises(ErroOpencode) as e:
            asyncio.run(_cliente(url).enviar_mensagem("ses_1", "olá", conhecidas=()))
    assert not isinstance(e.value, ErroSessaoInexistente)
    assert "/wait" in str(e.value)
