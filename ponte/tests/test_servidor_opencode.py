"""Servidor ligado ao opencode (Fase 4, P2), com opencode falso.

docs/PROTOCOLO.md v3 §8.3 (regras 6 e 11) e §9. Requisitos: RF-PON-06,
RF-PON-11, RF-CON-01 a RF-CON-03, RF-DIS-08, RF-ERR-04, RF-ERR-08, RF-CFG-06,
RF-CFG-08. Nunca fala com o opencode real (``conftest._sem_opencode_real``).
"""

from __future__ import annotations

import asyncio
import json
import logging
import socket
import stat
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from ponte.config import Config, ConfigOpencode
from ponte.conversas import Conversas
from ponte.opencode_cliente import ClienteOpencode, ErroOpencode, ErroTempoLimite
from ponte.pedidos import Pedidos
from ponte.registo_pedidos import CAMPOS, RegistoPedidos
from ponte.servidor import ServidorPonte, _Contexto, _NoOpencode
from ponte.stt.base import Transcricao
from ponte.tests.conftest import OpencodeFalso, ServidorFalso
from ponte.tests.test_servidor import TOKEN, connect, correr, receber
from ponte.tests.test_servidor_audio import (
    BASE, MotorGravador, audio, enviar_pedido, ligado, ponte, sem_mensagem,
)

PALAVRA_PASSE = "pp-opencode-secreta-123"


async def pedido_ate_transcricao(ws: Any, pedido: int) -> dict[str, Any]:
    await enviar_pedido(ws, pedido, audio(6))
    assert (await receber(ws))["tipo"] == "estado"
    r = await receber(ws)
    assert (r["tipo"], r["pedido"]) == ("transcricao", pedido)
    return r


async def pedido_completo(ws: Any, pedido: int) -> dict[str, Any]:
    await pedido_ate_transcricao(ws, pedido)
    r = await receber(ws)
    assert r["pedido"] == pedido
    return r


def config_opencode(tempo_limite: float = 60, url: str = "http://127.0.0.1:9", **kw: Any) -> Config:
    return Config(stt="falso", servidor=BASE,
                  opencode=ConfigOpencode(url=url, tempo_limite=tempo_limite, **kw))


# ------------------------------------------------- conversa (RF-CON-01..03) ---

def test_resposta_e_mesma_sessao_em_pedidos_seguidos(tmp_path: Path) -> None:
    oc = OpencodeFalso(respostas=["Primeira.", "Segunda.", "Terceira."])

    async def cenario() -> None:
        async with ponte(MotorGravador(), tmp_path / "tmp", opencode=oc) as srv, ligado(srv) as ws:
            for n, texto in ((1, "Primeira."), (2, "Segunda."), (3, "Terceira.")):
                assert await pedido_completo(ws, n) == {"tipo": "resposta", "pedido": n, "texto": texto}
            await sem_mensagem(ws)
    correr(cenario)
    assert oc.sessoes == ["ses_1"] and oc.titulos == ["ponte de voz m5s3-a1b2c3"]
    assert [s for s, _, _ in oc.perguntas] == ["ses_1"] * 3
    # língua detetada indicada ao agente (RF-PON-06)
    assert [t for _, t, _ in oc.perguntas] == ["[lingua: pt] Que horas são?"] * 3
    # sessão nova: conhecidas=(); reutilizada: None (o cliente lê as mensagens antes)
    assert [c for _, _, c in oc.perguntas] == [(), None, None]


def test_sessao_nova_depois_da_expiracao(tmp_path: Path) -> None:
    oc = OpencodeFalso()

    async def cenario() -> None:
        async with ponte(MotorGravador(), tmp_path / "tmp", opencode=oc,
                         conversas=Conversas(tempo_limite=0.4)) as srv, ligado(srv) as ws:
            await pedido_completo(ws, 1)
            await pedido_completo(ws, 2)  # logo a seguir: mesma sessão
            await asyncio.sleep(0.5)
            await pedido_completo(ws, 3)  # expirou: sessão nova, sem aviso
            await sem_mensagem(ws)
    correr(cenario)
    assert [s for s, _, _ in oc.perguntas] == ["ses_1", "ses_1", "ses_2"]


def test_conversa_reiniciar_comeca_sessao_nova(tmp_path: Path) -> None:
    oc = OpencodeFalso()

    async def cenario() -> None:
        async with ponte(MotorGravador(), tmp_path / "tmp", opencode=oc) as srv, ligado(srv) as ws:
            await pedido_completo(ws, 1)
            await ws.send('{"tipo":"conversa_reiniciar","id":5}')
            assert await receber(ws) == {"tipo": "conversa_reiniciada", "id": 5}
            await pedido_completo(ws, 2)
    correr(cenario)
    assert [s for s, _, _ in oc.perguntas] == ["ses_1", "ses_2"]
    assert oc.interrompidas == []  # reiniciar nunca mexe na sessão do opencode


def test_religar_com_o_mesmo_dispositivo_mantem_a_sessao(tmp_path: Path) -> None:
    oc = OpencodeFalso()

    async def cenario() -> None:
        async with ponte(MotorGravador(), tmp_path / "tmp", opencode=oc) as srv:
            async with ligado(srv) as ws:
                await pedido_completo(ws, 1)
            async with ligado(srv) as ws:
                await pedido_completo(ws, 1)
    correr(cenario)
    assert oc.sessoes == ["ses_1"]
    assert [s for s, _, _ in oc.perguntas] == ["ses_1", "ses_1"]


def test_trinco_impede_duas_sessoes_do_mesmo_dispositivo() -> None:
    """Duas perguntas do mesmo dispositivo ao mesmo tempo (p. ex. durante uma
    substituição 4005) criam uma só sessão."""
    oc = OpencodeFalso(atraso_criar=0.2)

    class Ligacao:
        def __init__(self) -> None:
            self.enviados: list[dict[str, Any]] = []

        async def send(self, texto: str) -> None:
            self.enviados.append(json.loads(texto))

    def contexto() -> _Contexto:
        ped = Pedidos(dispositivo="m5s3-a1b2c3")
        ped.inicio(__import__("ponte.protocolo", fromlist=["AudioInicio"]).AudioInicio(
            pedido=1, formato="pcm_s16le", taxa=16000, canais=1))
        for _ in range(6):
            ped.bloco(b"\x01\x00" * 1600)
        ped.fim(__import__("ponte.protocolo", fromlist=["AudioFim"]).AudioFim(1))
        ped.concluir(1, Transcricao("olá", "pt"))
        ola = __import__("ponte.protocolo", fromlist=["Ola"]).Ola(versao=3, dispositivo="m5s3-a1b2c3")
        return _Contexto(Ligacao(), ola, ped)  # type: ignore[arg-type]

    async def cenario() -> None:
        srv = ServidorPonte(Config(stt="falso", servidor=BASE), TOKEN, opencode=oc)
        a, b = contexto(), contexto()
        from ponte.pedidos import Perguntar
        p = Perguntar(1, "olá", "pt")
        await asyncio.gather(srv._perguntar(a, p, _NoOpencode()), srv._perguntar(b, p, _NoOpencode()))
        assert a.ligacao.enviados[0]["tipo"] == "resposta"  # type: ignore[attr-defined]
        assert b.ligacao.enviados[0]["tipo"] == "resposta"  # type: ignore[attr-defined]
    correr(cenario)
    assert oc.sessoes == ["ses_1"]


# --------------------------------------------------- tempo e falhas (§9.3) ---

def test_opencode_lento_da_tempo_esgotado_e_interrompe(tmp_path: Path) -> None:
    """RF-ERR-04: erro opencode_tempo_esgotado dentro do prazo + 1 s, com interrupt."""
    oc = OpencodeFalso(atraso=10)

    async def cenario() -> float:
        async with ponte(MotorGravador(), tmp_path / "tmp", opencode=oc,
                         config=config_opencode(tempo_limite=0.6)) as srv, ligado(srv) as ws:
            await pedido_ate_transcricao(ws, 1)
            inicio = time.monotonic()
            r = await receber(ws)
            decorrido = time.monotonic() - inicio
            assert r == {"tipo": "erro", "codigo": "opencode_tempo_esgotado",
                         "mensagem": "o opencode não respondeu a tempo", "pedido": 1}
            await sem_mensagem(ws)
            # o pedido terminou: a ligação aceita outro (que também esgota)
            await ws.send('{"tipo":"ping","id":1}')
            assert await receber(ws) == {"tipo": "pong", "id": 1}
            return decorrido

    decorrido = asyncio.run(asyncio.wait_for(cenario(), 15))
    assert decorrido <= 0.6 + 1.0
    assert oc.interrompidas == ["ses_1"] and oc.canceladas == 1


def test_tempo_do_opencode_e_no_maximo_60s(tmp_path: Path) -> None:
    srv = ServidorPonte(config_opencode(tempo_limite=600), TOKEN, opencode=OpencodeFalso())
    assert srv._config_completa.opencode.tempo_limite == 600  # Config do código não é limitada
    assert Pedidos(tempo_opencode=600).tempo_opencode == 60  # mas o pedido sim


def test_ping_respondido_durante_a_espera_pelo_opencode(tmp_path: Path) -> None:
    oc = OpencodeFalso(atraso=0.8)

    async def cenario() -> None:
        async with ponte(MotorGravador(), tmp_path / "tmp", opencode=oc) as srv, ligado(srv) as ws:
            await pedido_ate_transcricao(ws, 1)
            for i in range(3):
                await ws.send(json.dumps({"tipo": "ping", "id": i}))
                assert await asyncio.wait_for(receber(ws), 0.5) == {"tipo": "pong", "id": i}
            assert (await receber(ws))["tipo"] == "resposta"
    correr(cenario)


def test_opencode_desligado_da_opencode_falhou(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """Cliente HTTP real contra uma porta fechada (§9.3, regra 2)."""
    caplog.set_level(logging.INFO)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        porta = s.getsockname()[1]
    cfg = config_opencode(url=f"http://127.0.0.1:{porta}", palavra_passe=PALAVRA_PASSE)

    async def cenario() -> None:
        async with ponte(MotorGravador(), tmp_path / "tmp", config=cfg,
                         opencode=ClienteOpencode(cfg.opencode)) as srv, ligado(srv) as ws:
            await pedido_ate_transcricao(ws, 1)
            assert await receber(ws) == {"tipo": "erro", "codigo": "opencode_falhou",
                                         "mensagem": "o opencode falhou", "pedido": 1}
            await pedido_ate_transcricao(ws, 2)  # a ligação continua utilizável
            assert (await receber(ws))["codigo"] == "opencode_falhou"
    correr(cenario)
    assert "não consegui ligar ao opencode" in caplog.text
    assert PALAVRA_PASSE not in caplog.text


@pytest.mark.parametrize("erro", [
    ErroOpencode("o opencode recusou a autenticação (401): confirma OPENCODE_SERVER_PASSWORD"),
    ErroOpencode("o modelo terminou a resposta com erro (APIError)"),
])
def test_erros_do_opencode_dao_opencode_falhou(tmp_path: Path, erro: Exception) -> None:
    async def cenario() -> None:
        async with ponte(MotorGravador(), tmp_path / "tmp", opencode=OpencodeFalso(erro=erro)) as srv, \
                ligado(srv) as ws:
            await pedido_ate_transcricao(ws, 1)
            assert (await receber(ws))["codigo"] == "opencode_falhou"
    correr(cenario)


def test_erro_ao_criar_a_sessao_nao_guarda_conversa(tmp_path: Path) -> None:
    oc = OpencodeFalso(erro_criar=ErroOpencode("HTTP 500"))

    async def cenario() -> None:
        async with ponte(MotorGravador(), tmp_path / "tmp", opencode=oc) as srv, ligado(srv) as ws:
            await pedido_ate_transcricao(ws, 1)
            assert (await receber(ws))["codigo"] == "opencode_falhou"
            assert srv.conversas.atual("m5s3-a1b2c3") is None
            oc.erro_criar = None
            assert (await pedido_completo(ws, 2))["tipo"] == "resposta"
    correr(cenario)
    assert oc.sessoes == ["ses_1"]


def test_tempo_limite_do_cliente_tambem_da_tempo_esgotado(tmp_path: Path) -> None:
    oc = OpencodeFalso(erro=ErroTempoLimite("o opencode não terminou a resposta dentro do tempo limite"))

    async def cenario() -> None:
        async with ponte(MotorGravador(), tmp_path / "tmp", opencode=oc) as srv, ligado(srv) as ws:
            await pedido_ate_transcricao(ws, 1)
            assert (await receber(ws))["codigo"] == "opencode_tempo_esgotado"
            await sem_mensagem(ws)
    correr(cenario)
    assert oc.interrompidas == ["ses_1"]


def test_resposta_longa_cortada_num_frame_valido(tmp_path: Path) -> None:
    oc = OpencodeFalso(respostas=['Disse "olá"\n' * 500])

    async def cenario() -> None:
        async with ponte(MotorGravador(), tmp_path / "tmp", opencode=oc) as srv, ligado(srv) as ws:
            await pedido_ate_transcricao(ws, 1)
            frame = await ws.recv()
            assert len(frame.encode()) < 4096
            r = json.loads(frame)
            assert r["tipo"] == "resposta" and r["texto"].endswith("...")
    correr(cenario)


# ---------------------------------------------- interrupções (§8.3.11, §9.3.5) ---

def test_queda_a_meio_interrompe_o_opencode(tmp_path: Path) -> None:
    oc = OpencodeFalso(atraso=10)

    async def cenario() -> None:
        oc.a_responder = asyncio.Event()
        async with ponte(MotorGravador(), tmp_path / "tmp", opencode=oc) as srv:
            async with ligado(srv) as ws:
                await pedido_ate_transcricao(ws, 1)
                await asyncio.wait_for(oc.a_responder.wait(), 2)
            for _ in range(100):
                if oc.interrompidas:
                    break
                await asyncio.sleep(0.02)
            # a conversa mantém-se depois da queda
            assert srv.conversas.atual("m5s3-a1b2c3") is not None
    correr(cenario)
    assert oc.interrompidas == ["ses_1"] and oc.canceladas == 1


def test_audio_cancelar_depois_da_transcricao_interrompe_sem_resposta(tmp_path: Path) -> None:
    oc = OpencodeFalso(atraso=10)

    async def cenario() -> None:
        oc.a_responder = asyncio.Event()
        async with ponte(MotorGravador(), tmp_path / "tmp", opencode=oc) as srv, ligado(srv) as ws:
            await pedido_ate_transcricao(ws, 1)
            await asyncio.wait_for(oc.a_responder.wait(), 2)
            await ws.send('{"tipo":"audio_cancelar","pedido":1}')
            await sem_mensagem(ws)
            oc.atraso = 0
            assert (await pedido_completo(ws, 2))["tipo"] == "resposta"
    correr(cenario)
    assert oc.interrompidas == ["ses_1"]


# --------------------------------------------- log de pedidos (RF-PON-11) ---

def test_log_de_pedidos_0600_sem_segredos(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENCODE_SERVER_PASSWORD", PALAVRA_PASSE)
    pasta = tmp_path / "registos"
    oc = OpencodeFalso(respostas=["São três horas.", "x"], atraso=0)
    cfg = config_opencode(palavra_passe=PALAVRA_PASSE)

    async def cenario() -> None:
        async with ponte(MotorGravador(), tmp_path / "tmp", opencode=oc, config=cfg,
                         registo=RegistoPedidos(pasta)) as srv:
            async with ligado(srv) as ws:
                await pedido_completo(ws, 1)  # resposta
                oc.atraso = 10
                await pedido_ate_transcricao(ws, 2)
                await ws.send('{"tipo":"audio_cancelar","pedido":2}')  # cancelado
                await sem_mensagem(ws)
                await pedido_ate_transcricao(ws, 3)  # ligacao_perdida
            await asyncio.sleep(0.3)
    correr(cenario)
    [ficheiro] = list(pasta.iterdir())
    assert ficheiro.name.startswith("pedidos-") and ficheiro.suffix == ".jsonl"
    assert stat.S_IMODE(pasta.stat().st_mode) == 0o700
    assert stat.S_IMODE(ficheiro.stat().st_mode) == 0o600
    conteudo = ficheiro.read_text(encoding="utf-8")
    assert TOKEN not in conteudo and PALAVRA_PASSE not in conteudo
    linhas = [json.loads(linha) for linha in conteudo.splitlines()]
    assert [tuple(d) for d in linhas] == [CAMPOS] * 3
    assert [(d["pedido"], d["resultado"]) for d in linhas] == [
        (1, "resposta"), (2, "cancelado"), (3, "ligacao_perdida")]
    primeiro = linhas[0]
    assert (primeiro["dispositivo"], primeiro["lingua"], primeiro["transcricao"], primeiro["resposta"]) == (
        "m5s3-a1b2c3", "pt", "Que horas são?", "São três horas.")
    assert primeiro["gravacao_ms"] == 600 and primeiro["resposta_bytes"] == len("São três horas.".encode())
    assert all(isinstance(primeiro[k], int) for k in ("stt_ms", "opencode_ms", "total_ms"))


def test_log_de_pedidos_desligado_sem_pasta(tmp_path: Path) -> None:
    srv = ServidorPonte(replace(Config(stt="falso", servidor=BASE)), TOKEN, opencode=OpencodeFalso())
    assert srv._registo is None


# -------------------------------------- de ponta a ponta com HTTP (opencode falso) ---

def test_cliente_http_real_com_agente_e_sessao_reutilizada(tmp_path: Path, opencode_falso: ServidorFalso) -> None:
    """A sessão é criada com o agente configurado (voz), uma vez, e reutilizada; nunca DELETE."""
    opencode_falso.estado.palavra_passe = PALAVRA_PASSE
    cfg = config_opencode(url=opencode_falso.url, palavra_passe=PALAVRA_PASSE)

    async def cenario() -> None:
        async with ponte(MotorGravador(), tmp_path / "tmp", config=cfg,
                         opencode=ClienteOpencode(cfg.opencode)) as srv, ligado(srv) as ws:
            for n in (1, 2):
                assert await pedido_completo(ws, n) == {"tipo": "resposta", "pedido": n, "texto": "Resposta de teste."}
    correr(cenario)
    pedidos = opencode_falso.estado.pedidos
    criar = [p for p in pedidos if p.metodo == "POST" and p.caminho == "/api/session"]
    assert len(criar) == 1 and criar[0].corpo == {"title": "ponte de voz m5s3-a1b2c3", "agent": "voz"}
    prompts = [p.corpo["text"] for p in pedidos if p.caminho.endswith("/prompt")]
    assert prompts == ["[lingua: pt] Que horas são?"] * 2
    assert all(p.metodo in ("GET", "POST") for p in pedidos)  # nunca DELETE


def test_registo_de_log_no_arranque_aplica_a_retencao(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    pasta = tmp_path / "registos"
    pasta.mkdir()
    antigo = pasta / "pedidos-2000-01-01.jsonl"
    antigo.write_text("{}\n")

    async def cenario() -> None:
        async with ponte(MotorGravador(), tmp_path / "tmp", registo=RegistoPedidos(pasta)):
            pass
    correr(cenario)
    assert not antigo.exists()


# ----------------------------------------- volta de correções 1 (revisão R1) ---

def test_interrupcao_de_quem_ja_nao_e_dono_da_sessao_e_ignorada() -> None:
    """Problema 1: a ligação antiga (4005) que fecha tarde não para a pergunta
    que a ligação nova já fez na mesma sessão (RF-CON-01, RF-ERR-03)."""
    from ponte.conversas import Conversa
    from ponte.pedidos import InterromperOpencode
    from ponte.protocolo import Ola

    oc = OpencodeFalso()

    async def cenario() -> None:
        srv = ServidorPonte(Config(stt="falso", servidor=BASE), TOKEN, opencode=oc)
        conversa = Conversa("m5s3-a1b2c3", sessao="ses_1")
        antigo, novo = _NoOpencode(sessao="ses_1", conversa=conversa), _NoOpencode(sessao="ses_1", conversa=conversa)
        conversa.dono = novo
        ola = Ola(versao=3, dispositivo="m5s3-a1b2c3")
        ctx_antigo = _Contexto(None, ola, Pedidos(), opencode={1: antigo})  # type: ignore[arg-type]
        srv._interromper(ctx_antigo, InterromperOpencode(1, "ligacao_perdida"))
        await asyncio.sleep(0.05)
        assert oc.interrompidas == []
        ctx_novo = _Contexto(None, ola, Pedidos(), opencode={1: novo})  # type: ignore[arg-type]
        srv._interromper(ctx_novo, InterromperOpencode(1, "tempo_esgotado"))
        await asyncio.sleep(0.05)
        assert oc.interrompidas == ["ses_1"]
    correr(cenario)


def test_dono_libertado_no_fim_da_pergunta(tmp_path: Path) -> None:
    oc = OpencodeFalso()

    async def cenario() -> None:
        async with ponte(MotorGravador(), tmp_path / "tmp", opencode=oc) as srv, ligado(srv) as ws:
            await pedido_completo(ws, 1)
            c = srv.conversas.atual("m5s3-a1b2c3")
            assert c is not None and c.dono is None
    correr(cenario)


def test_sessao_inexistente_404_esquece_a_conversa(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """Problema 3: com 404 na sessão, o pedido dá opencode_falhou e o seguinte
    cria uma sessão nova (em vez de falhar para sempre)."""
    from ponte.opencode_cliente import ErroSessaoInexistente
    caplog.set_level(logging.INFO)
    oc = OpencodeFalso()

    async def cenario() -> None:
        async with ponte(MotorGravador(), tmp_path / "tmp", opencode=oc) as srv, ligado(srv) as ws:
            await pedido_completo(ws, 1)  # ses_1
            oc.erro = ErroSessaoInexistente("POST /api/session/ses_1/prompt -> HTTP 404 (SessionNotFoundError)")
            await pedido_ate_transcricao(ws, 2)
            assert (await receber(ws))["codigo"] == "opencode_falhou"
            assert srv.conversas.atual("m5s3-a1b2c3") is None
            assert "m5s3-a1b2c3" not in srv._trincos  # problema 6
            oc.erro = None
            assert (await pedido_completo(ws, 3))["tipo"] == "resposta"
    correr(cenario)
    assert [s for s, _, _ in oc.perguntas] == ["ses_1", "ses_1", "ses_2"]
    assert "conversa esquecida" in caplog.text


def test_sessao_inexistente_com_o_cliente_http_real(tmp_path: Path, opencode_falso: ServidorFalso) -> None:
    """O servidor HTTP falso responde 404 SessionNotFoundError a uma sessão
    que não conhece (p. ex. o histórico do opencode foi apagado)."""
    cfg = config_opencode(url=opencode_falso.url)

    async def cenario() -> None:
        async with ponte(MotorGravador(), tmp_path / "tmp", config=cfg,
                         opencode=ClienteOpencode(cfg.opencode)) as srv, ligado(srv) as ws:
            await pedido_completo(ws, 1)
            opencode_falso.estado.sessoes.clear()  # o opencode "esqueceu" a sessão
            await pedido_ate_transcricao(ws, 2)
            assert (await receber(ws))["codigo"] == "opencode_falhou"
            assert (await pedido_completo(ws, 3))["tipo"] == "resposta"
    correr(cenario)
    criar = [p for p in opencode_falso.estado.pedidos if p.metodo == "POST" and p.caminho == "/api/session"]
    assert len(criar) == 2


def test_trincos_limpos_quando_a_conversa_e_esquecida(tmp_path: Path) -> None:
    """Problema 6: o trinco fica enquanto há conversa e sai com o reinício."""
    async def cenario() -> None:
        async with ponte(MotorGravador(), tmp_path / "tmp", opencode=OpencodeFalso()) as srv, ligado(srv) as ws:
            await pedido_completo(ws, 1)
            assert "m5s3-a1b2c3" in srv._trincos
            await ws.send('{"tipo":"conversa_reiniciar"}')
            assert (await receber(ws))["tipo"] == "conversa_reiniciada"
            assert srv._trincos == {}
    correr(cenario)


def test_trincos_limpos_quando_a_conversa_expira(tmp_path: Path) -> None:
    async def cenario() -> None:
        async with ponte(MotorGravador(), tmp_path / "tmp", opencode=OpencodeFalso(),
                         conversas=Conversas(tempo_limite=0.1)) as srv, ligado(srv) as ws:
            await pedido_completo(ws, 1)
            await asyncio.sleep(0.15)
            srv._limpar_trincos()  # o que a manutenção faz de hora a hora
            assert srv._trincos == {}
    correr(cenario)


def test_aviso_no_arranque_sem_palavra_passe(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """Problema 4 (RF-CFG-06)."""
    caplog.set_level(logging.WARNING)

    async def cenario() -> None:
        async with ponte(MotorGravador(), tmp_path / "tmp"):
            pass
    correr(cenario)
    assert "sem palavra-passe" in caplog.text
    caplog.clear()

    async def com_senha() -> None:
        async with ponte(MotorGravador(), tmp_path / "tmp", config=config_opencode(palavra_passe=PALAVRA_PASSE)):
            pass
    correr(com_senha)
    assert "sem palavra-passe" not in caplog.text and PALAVRA_PASSE not in caplog.text
