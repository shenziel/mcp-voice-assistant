"""Cliente HTTP do opencode contra um servidor falso (RF-ERR-04, RF-CFG-08)."""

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
    with pytest.raises(ErroOpencode, match="sem modelo"):
        extrair_texto_resposta(msgs)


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
