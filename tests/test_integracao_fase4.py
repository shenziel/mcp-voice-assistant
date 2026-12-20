"""Integração dispositivo <-> ponte <-> opencode, Fase 4 (docs/PROTOCOLO.md v3, §9).

- O "dispositivo" é a ``MaquinaPedido`` real do firmware (com ``protocolo.cpp``
  e ``texto_ecra.cpp``) no simulador (``conftest.Sessao``), configurada com as
  páginas do ecrã real (``RESPOSTA_COLUNAS`` x ``RESPOSTA_LINHAS`` de
  ``firmware/src/mensagens.h``), como ``tarefa_ponte.cpp``.
- A ponte é o ``ServidorPonte`` real em 127.0.0.1, com um STT falso.
- O opencode é sempre falso: ``OpencodeFalso`` (em memória) ou
  ``OpencodeHttpFalso`` (HTTP local, para exercitar o ``ClienteOpencode`` real).
  O ``conftest`` faz falhar qualquer pedido à porta 4096 (o ``opencode-voz``
  real); o "opencode desligado" é ``http://127.0.0.1:9``.

Requisitos: RF-PON-06, RF-PON-11, RF-CON-01, RF-CON-02, RF-CON-03, RF-DIS-08,
RF-DIS-11, RF-ERR-03, RF-ERR-04, RF-ERR-08, RF-CFG-06, RF-CFG-08.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import stat
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from websockets.asyncio.client import connect

from conftest import RAIZ, Dispositivo, OpencodeFalso, OpencodeHttpFalso, Sessao
from ponte import protocolo
from ponte.config import Config, ConfigOpencode, ConfigRegisto, ConfigServidor, ConfigSessao
from ponte.conversas import Conversas
from ponte.pedidos import Pedidos
from ponte.protocolo import Codigo
from ponte.registo_pedidos import CAMPOS, nome_ficheiro
from ponte.servidor import ServidorPonte
from test_integracao_fase3 import AMOSTRAS_BLOCO, MotorTeste, Placa, bloco_pcm, esperar, sem_mensagem

TOKEN = "e" * 64
SENHA = "senha-de-teste-" + "9" * 24  # palavra-passe do opencode falso
MAC = "0011223344a1"  # -> m5s3-3344a1
OUTRO_MAC = "0011223344b2"
DISPOSITIVO = "m5s3-3344a1"
DESLIGADO = "http://127.0.0.1:9"  # nada a ouvir: "opencode desligado"
ESPERA = 3.0
BASE = ConfigServidor(escuta="127.0.0.1", porta=0, tempo_ola=1.0, tempo_inativo=20.0, anunciar_mdns=False)
MENSAGENS_H = RAIZ / "firmware" / "src" / "mensagens.h"


def _constante_h(nome: str) -> int:
    m = re.search(rf"\b{nome}\s*=\s*(\d+)", MENSAGENS_H.read_text(encoding="utf-8"))
    assert m, f"{nome} não encontrado em mensagens.h"
    return int(m.group(1))


COLUNAS = _constante_h("RESPOSTA_COLUNAS")
LINHAS = _constante_h("RESPOSTA_LINHAS")


def correr(cenario: Callable[[], Awaitable[None]], limite: float = 40) -> None:
    asyncio.run(asyncio.wait_for(cenario(), limite))


@asynccontextmanager
async def ponte(
    tmp_path: Path,
    *,
    opencode: Any = None,
    url: str = DESLIGADO,
    senha: str | None = SENHA,
    tempo_opencode: float = 60.0,
    motor: MotorTeste | None = None,
    conversas: Conversas | None = None,
) -> AsyncIterator[ServidorPonte]:
    """Ponte real. Sem ``opencode``, usa o ``ClienteOpencode`` real contra ``url``."""
    pasta_tmp = tmp_path / "tmp"
    pasta_tmp.mkdir(exist_ok=True)
    cfg = Config(
        stt="falso",
        servidor=BASE,
        opencode=ConfigOpencode(url=url, tempo_limite=tempo_opencode, palavra_passe=senha),
        sessao=ConfigSessao(tempo_limite=300.0),
        registo=ConfigRegisto(pasta=tmp_path / "registos", dias=14),
    )
    srv = ServidorPonte(cfg, TOKEN, stt=motor or MotorTeste(), opencode=opencode, pasta_tmp=pasta_tmp,
                        conversas=conversas)
    await srv.iniciar()
    try:
        yield srv
    finally:
        await srv.parar()


def nova_sessao(dispositivo: Dispositivo) -> Sessao:
    s = dispositivo.sessao()
    s(f"paginas {COLUNAS} {LINHAS}")  # como tarefa_ponte.cpp (configurarPaginas)
    return s


@asynccontextmanager
async def ligar(srv: ServidorPonte, dispositivo: Dispositivo, sessao: Sessao,
                mac: str = MAC) -> AsyncIterator[Placa]:
    async with connect(f"ws://127.0.0.1:{srv.porta}/ws", compression=None) as ws:
        await ws.send(dispositivo.ola(TOKEN, mac))
        assert dispositivo.ler(await asyncio.wait_for(ws.recv(), ESPERA))["tipo"] == "BemVindo"
        yield Placa(sessao, dispositivo, ws)


async def perguntar(placa: Placa, blocos: int = 8) -> dict[str, Any]:
    """Grava ``blocos`` x 100 ms, larga e espera ``estado`` e ``transcricao``."""
    await placa.gravar(blocos)
    await placa.largar()
    r = await placa.receber()
    assert (r["tipo"], r["pedido"]) == ("Estado", placa.pedido)
    r = await placa.receber()
    assert (r["tipo"], r["pedido"]) == ("Transcricao", placa.pedido), r
    assert placa.s.fase == "pensar" and placa.s.a_pensar and placa.s.ecra.startswith(("PT: ", "EN: "))
    return r


def registos(tmp_path: Path) -> list[dict[str, Any]]:
    f = tmp_path / "registos" / nome_ficheiro(datetime.now().astimezone().date())
    if not f.exists():
        return []
    return [json.loads(l) for l in f.read_text(encoding="utf-8").splitlines()]


def logs_da_ponte(caplog: pytest.LogCaptureFixture) -> str:
    return "\n".join(r.getMessage() for r in caplog.records if r.name.startswith("ponte"))


# ---------------------------------------------- pergunta -> resposta ---

def test_pergunta_transcricao_resposta_com_o_cliente_http(
    dispositivo: Dispositivo, tmp_path: Path, caplog: pytest.LogCaptureFixture,
) -> None:
    """RF-PON-06, RF-DIS-08: estado -> transcricao ("A pensar") -> resposta, pelo
    ClienteOpencode real: agente voz, Basic com a palavra-passe, língua na
    pergunta, UTF-8 sem escapes, e nenhum DELETE de sessões (§9.1)."""
    caplog.set_level(logging.INFO)
    oc = OpencodeHttpFalso(SENHA, respostas=["São dez e meia, não há chuva."])
    s = nova_sessao(dispositivo)

    async def cenario() -> None:
        async with ponte(tmp_path, url=oc.url) as srv, ligar(srv, dispositivo, s) as placa:
            await perguntar(placa)
            assert placa.s.ecra == "PT: Que horas sao?"
            frame = await asyncio.wait_for(placa.ws.recv(), ESPERA)
            assert isinstance(frame, str)
            assert "\\u" not in frame and "São" in frame  # §9.3, regra 3: UTF-8 sem escapes
            assert json.loads(frame) == {"tipo": "resposta", "pedido": 1, "texto": "São dez e meia, não há chuva."}
            placa.s(f"msg {frame}")
            assert (placa.s.ecra, placa.s.fase) == ("Sao dez e meia, nao ha chuva.", "livre")
            assert placa.s.resposta and not placa.s.a_pensar and placa.s.paginas == 1
            assert placa.s.linhas == ["Sao dez e meia, nao ha chuva."]

    try:
        correr(cenario)
    finally:
        oc.fechar()
        s.fechar()
    assert oc.agentes == ["voz"]  # [opencode].agente por omissão (RF-CON-04, RF-CON-05)
    assert oc.textos == [("ses_1", "[lingua: pt] Que horas são?")]
    assert not oc.metodos("DELETE") and not oc.interrompidas
    assert set(oc.autorizacoes) == {oc.autorizacoes[0]} and oc.autorizacoes[0].startswith("Basic ")
    log = logs_da_ponte(caplog)
    assert SENHA not in log and TOKEN not in log
    assert "Que horas" not in log and "dez e meia" not in log, "transcrição ou resposta no log geral"
    assert "pedido 1: resposta com" in log


def test_resposta_longa_cortada_e_paginada_na_placa(dispositivo: Dispositivo, tmp_path: Path) -> None:
    """§9.3 regra 3 e §9.4: > 2000 bytes no opencode -> cortada num limite de
    carácter com "...", frame < 4096; a placa pagina (29 x 7) e o toque curto
    percorre as páginas em círculo (RF-DIS-08)."""
    longa = "A ação é útil 🙂 " * 300  # ~5400 bytes, com multibyte de 2, 3 e 4 bytes
    oc = OpencodeFalso(respostas=[longa])
    s = nova_sessao(dispositivo)

    async def cenario() -> None:
        async with ponte(tmp_path, opencode=oc) as srv, ligar(srv, dispositivo, s) as placa:
            await perguntar(placa)
            frame = await asyncio.wait_for(placa.ws.recv(), ESPERA)
            assert isinstance(frame, str) and len(frame.encode()) <= protocolo.MAX_FRAME_TEXTO
            texto = json.loads(frame)["texto"]
            dados = texto.encode("utf-8")  # UTF-8 válido: nenhum carácter cortado a meio
            assert len(dados) <= protocolo.RESPOSTA_MAX_BYTES == 2000 and texto.endswith("...")
            assert longa.strip().startswith(texto[:-3].rstrip())
            assert len(dados) > 2000 - 8  # corte no limite, não muito antes

            r = dispositivo.ler(frame)
            assert (r["tipo"], r["pedido"]) == ("Resposta", 1) and r["texto"].encode() == dados
            placa.s(f"msg {frame}")
            ecra = placa.s.ecra
            assert ecra.isascii() and "acao e util" in ecra and placa.s.fase == "livre"
            n = placa.s.paginas
            assert n > 1 and placa.s.pagina == 0

            # Percorre todas as páginas com o toque curto e volta à primeira.
            paginas: list[list[str]] = []
            for k in range(n):
                assert placa.s.pagina == k
                assert 1 <= len(placa.s.linhas) <= LINHAS
                assert all(0 < len(l) <= COLUNAS for l in placa.s.linhas)
                paginas.append(list(placa.s.linhas))
                assert placa.s("curto") == []
            assert placa.s.pagina == 0 and placa.s.resposta
            # Nenhuma palavra perdida nem repetida entre páginas.
            assert " ".join(l for p in paginas for l in p).split() == ecra.split()
            assert all(len(p) == LINHAS for p in paginas[:-1])

    try:
        correr(cenario)
    finally:
        s.fechar()
    [linha] = registos(tmp_path)
    assert linha["resposta_bytes"] == len(longa.encode()) and linha["resposta"].endswith("...")


@pytest.mark.parametrize("texto", ['"' * 3000, "\\" * 3000, "a\n" * 1500, "\x01\x7f\u0085x" * 800,
                                   "€" * 1000, "\U0001F642" * 600, "\u2028\u2029" * 500])
def test_pior_caso_de_escapes_cabe_no_frame_e_a_placa_le(dispositivo: Dispositivo, texto: str) -> None:
    """A resposta cortada a 2000 bytes, mesmo só com caracteres que o JSON escapa,
    cabe num frame de 4096 bytes e a placa lê-a inteira (§9.3, regra 3)."""
    frame = protocolo.msg_resposta(2**31 - 1, texto)
    assert len(frame.encode()) <= protocolo.MAX_FRAME_TEXTO
    pronto = json.loads(frame)["texto"]
    assert 0 < len(pronto.encode()) <= protocolo.RESPOSTA_MAX_BYTES
    assert not any(c != "\n" and (ord(c) < 32 or 0x7F <= ord(c) <= 0x9F) for c in pronto)
    r = dispositivo.ler(frame)
    assert (r["tipo"], r["pedido"]) == ("Resposta", 2**31 - 1)
    assert r["texto"].encode() == pronto.encode()


def test_paginacao_do_firmware_nunca_perde_texto(dispositivo: Dispositivo) -> None:
    """``paginar`` real: palavras maiores do que a linha partidas à força; todas
    as páginas juntas dão o texto (sem espaços) e a página dá a volta."""
    texto = "x" * 70 + " " + " ".join(f"p{k}" for k in range(120)) + " " + "y" * 29
    _, n, _ = dispositivo.paginar(texto, COLUNAS, LINHAS, 0)
    todas: list[str] = []
    for k in range(n):
        p, total, linhas = dispositivo.paginar(texto, COLUNAS, LINHAS, k)
        assert (p, total) == (k, n) and all(len(l) <= COLUNAS for l in linhas)
        todas += linhas
    assert "".join(todas).replace(" ", "") == texto.replace(" ", "")
    assert dispositivo.paginar(texto, COLUNAS, LINHAS, n)[0] == 0  # circular
    assert dispositivo.paginar("", COLUNAS, LINHAS, 0)[:2] == (0, 1)


# ------------------------------------------------------- conversa ---

def test_conversa_mantida_entre_pedidos_religacao_e_4005(dispositivo: Dispositivo, tmp_path: Path) -> None:
    """RF-CON-01: a mesma sessão do opencode para o mesmo dispositivo, entre
    pedidos, depois de a ligação cair e depois de um fecho 4005; outro
    dispositivo tem outra conversa (§9.1)."""
    oc = OpencodeFalso(respostas=["Um.", "Dois.", "Tres.", "Quatro.", "Cinco."])
    s = nova_sessao(dispositivo)
    s2 = nova_sessao(dispositivo)

    async def cenario() -> None:
        async with ponte(tmp_path, opencode=oc) as srv:
            async with ligar(srv, dispositivo, s) as placa:
                await perguntar(placa)
                assert (await placa.receber())["texto"] == "Um."
                await perguntar(placa)
                assert (await placa.receber())["texto"] == "Dois."
                await placa.ws.close()
                await placa.comando("perdida")  # sem pedido ativo: não muda o ecrã
                assert placa.s.ecra == "Dois."
            # A placa religa (a mesma MaquinaPedido, o pedido continua a contar).
            async with ligar(srv, dispositivo, s) as placa:
                await perguntar(placa)
                assert (placa.pedido, (await placa.receber())["texto"]) == (3, "Tres.")
                # Nova ligação do mesmo dispositivo com a antiga aberta: 4005.
                async with ligar(srv, dispositivo, s2) as nova:
                    await perguntar(nova)
                    assert (await nova.receber())["texto"] == "Quatro."
            async with ligar(srv, dispositivo, s2, mac=OUTRO_MAC) as outra:
                await perguntar(outra)
                assert (await outra.receber())["texto"] == "Cinco."

    try:
        correr(cenario)
    finally:
        s.fechar()
        s2.fechar()
    assert oc.sessoes == ["ses_1", "ses_2"]
    assert [p[0] for p in oc.perguntas] == ["ses_1"] * 4 + ["ses_2"]
    # Sessão acabada de criar: conhecidas=(); reutilizada: None (o cliente lê antes).
    assert [p[2] for p in oc.perguntas] == [(), None, None, None, ()]
    assert oc.titulos == [f"ponte de voz {DISPOSITIVO}", "ponte de voz m5s3-3344b2"]
    assert not oc.interrompidas


def test_conversa_expira_depois_do_tempo_limite(dispositivo: Dispositivo, tmp_path: Path) -> None:
    """RF-CON-02: 300 s depois da mensagem terminal do último pedido, o pedido
    seguinte começa outra conversa, sem aviso à placa; antes disso, não."""
    agora = [1000.0]
    conversas = Conversas(tempo_limite=300.0, relogio=lambda: agora[0])
    oc = OpencodeFalso()
    s = nova_sessao(dispositivo)

    async def cenario() -> None:
        async with ponte(tmp_path, opencode=oc, conversas=conversas) as srv, ligar(srv, dispositivo, s) as placa:
            await perguntar(placa)
            assert (await placa.receber())["tipo"] == "Resposta"
            agora[0] += 299.9
            await perguntar(placa)
            assert (await placa.receber())["tipo"] == "Resposta"
            agora[0] += 300.0
            await perguntar(placa)
            assert (await placa.receber())["tipo"] == "Resposta"

    try:
        correr(cenario)
    finally:
        s.fechar()
    assert [p[0] for p in oc.perguntas] == ["ses_1", "ses_1", "ses_2"]


def test_conversa_reiniciar_pela_pressao_longa(dispositivo: Dispositivo, tmp_path: Path) -> None:
    """RF-DIS-11, RF-CON-03: pressão longa -> conversa_reiniciar(id) ->
    conversa_reiniciada(id) -> "Conversa nova"; o pedido seguinte usa outra
    sessão; nada é apagado nem interrompido no opencode (§9.1)."""
    oc = OpencodeHttpFalso(SENHA, respostas=["Primeira.", "Segunda."])
    s = nova_sessao(dispositivo)

    async def cenario() -> None:
        async with ponte(tmp_path, url=oc.url) as srv, ligar(srv, dispositivo, s) as placa:
            # Sem conversa ainda: responde na mesma.
            acoes = await placa.comando("longo 1")
            assert acoes == [("ENVIAR", dispositivo.reiniciar(1))] and placa.s.reinicio
            r = await placa.receber()
            assert (r["tipo"], r["id"]) == ("ConversaReiniciada", 1)
            assert (placa.s.ecra, placa.s.reinicio) == ("Conversa nova", False)

            await perguntar(placa)
            assert (await placa.receber())["texto"] == "Primeira."
            assert placa.s.resposta
            await placa.comando("longo 1")
            r = await placa.receber()
            assert (r["tipo"], r["id"]) == ("ConversaReiniciada", 2)
            assert placa.s.ecra == "Conversa nova" and not placa.s.resposta  # a resposta sai do ecrã

            await perguntar(placa)
            assert (await placa.receber())["texto"] == "Segunda."
            await sem_mensagem(placa.ws)

    try:
        correr(cenario)
    finally:
        oc.fechar()
        s.fechar()
    assert [sid for sid, _ in oc.textos] == ["ses_1", "ses_2"]
    assert oc.metodos("POST").count("/api/session") == 2
    assert not oc.metodos("DELETE") and not oc.metodos("PATCH") and not oc.interrompidas


def test_reinicio_na_placa_sem_ponte_e_sem_resposta(dispositivo: Dispositivo) -> None:
    """§9.4: sem ponte, a pressão longa não faz nada; sem conversa_reiniciada em
    5 s, "Erro: repete"; uma conversa_reiniciada com outro id ignora-se."""
    s = nova_sessao(dispositivo)
    try:
        ecra = s.ecra
        assert s("longo 0") == [] and s.ecra == ecra and not s.reinicio
        assert s("longo 1") == [("ENVIAR", dispositivo.reiniciar(1))]
        s(f"msg {protocolo.msg_conversa_reiniciada(9)}")
        assert s.reinicio
        assert s("avancar 4999") == [] and s.reinicio
        s("avancar 1")
        assert (s.ecra, s.reinicio) == ("Erro: repete", False)
        # Erro com o id do reinício (p. ex. ocupado): "Ocupado" 2 s, sem pedido.
        assert s("longo 1") == [("ENVIAR", dispositivo.reiniciar(2))]
        s(f"msg {protocolo.msg_erro(Codigo.OCUPADO, 'pedido ativo', 2)}")
        assert (s.ecra, s.reinicio, s.ocupado) == ("Ocupado", False, True)
        s("avancar 2000")
        assert s.ecra == "Erro: repete" and not s.ocupado
        # Ligação perdida com o reinício por responder.
        s("longo 1")
        s("perdida")
        assert (s.ecra, s.reinicio) == ("Erro: repete", False)
    finally:
        s.fechar()


# --------------------------------------------- falhas do opencode ---

def test_opencode_lento_da_tempo_esgotado_e_interrompe(dispositivo: Dispositivo, tmp_path: Path) -> None:
    """RF-ERR-04: sem resposta no prazo (aqui 1 s; no máximo 60 s), a ponte pede
    ao opencode que pare (POST interrupt) e responde opencode_tempo_esgotado;
    a placa mostra "Nao consegui responder". A conversa mantém-se."""
    oc = OpencodeHttpFalso(SENHA, respostas=["Tarde demais.", "Agora sim."], atraso=10.0)
    s = nova_sessao(dispositivo)
    tempos: list[float] = []

    async def cenario() -> None:
        async with ponte(tmp_path, url=oc.url, tempo_opencode=1.0) as srv, ligar(srv, dispositivo, s) as placa:
            await perguntar(placa)
            t0 = time.monotonic()
            r = await placa.receber(5.0)
            tempos.append(time.monotonic() - t0)
            assert (r["tipo"], r["codigo"], r["pedido"]) == ("Erro", "opencode_tempo_esgotado", 1)
            assert (placa.s.ecra, placa.s.fase) == ("Nao consegui responder", "livre")
            await esperar(lambda: oc.interrompidas == ["ses_1"])
            await sem_mensagem(placa.ws, 0.5)  # exatamente uma mensagem terminal
            oc.atraso = 0.0
            await perguntar(placa)
            r = await placa.receber()
            assert (r["tipo"], r["texto"]) == ("Resposta", "Agora sim.")

    try:
        correr(cenario)
    finally:
        oc.fechar()
        s.fechar()
    assert 0.9 <= tempos[0] <= 2.5
    assert [sid for sid, _ in oc.textos] == ["ses_1", "ses_1"]  # conversa mantida
    primeiro = registos(tmp_path)[0]
    assert primeiro["resultado"] == "opencode_tempo_esgotado" and primeiro["resposta"] is None
    assert 900 <= primeiro["opencode_ms"] <= 2500


def test_tempo_do_opencode_nunca_passa_de_60_s() -> None:
    """§9.3 regra 1: a ponte impõe o máximo de 60 s a [opencode].tempo_limite."""
    assert Pedidos(tempo_opencode=600.0).tempo_opencode == protocolo.TEMPO_OPENCODE_MAX == 60.0
    assert Pedidos(tempo_opencode=5.0).tempo_opencode == 5.0


@pytest.mark.parametrize("caso", ["desligado", "senha_errada", "sem_senha", "erro_do_modelo"])
def test_opencode_falhou(dispositivo: Dispositivo, tmp_path: Path, caplog: pytest.LogCaptureFixture,
                         caso: str) -> None:
    """§9.3 regra 2: opencode desligado, autenticação recusada (401) ou erro do
    modelo (p. ex. 429 do fornecedor) -> opencode_falhou com mensagem genérica,
    "Erro: opencode" na placa; a palavra-passe e o texto do fornecedor nunca
    aparecem no log nem na mensagem (RF-CFG-06, RF-CFG-08)."""
    caplog.set_level(logging.DEBUG, logger="ponte")
    oc = OpencodeHttpFalso(SENHA)
    detalhe = "conta-secreta-123 excedeu o limite gratuito"
    if caso == "erro_do_modelo":
        oc.erro_modelo = {"_tag": "RateLimitError", "message": detalhe, "status": 429}
    url = DESLIGADO if caso == "desligado" else oc.url
    senha = {"senha_errada": "outra-" + SENHA, "sem_senha": None}.get(caso, SENHA)
    s = nova_sessao(dispositivo)
    frames: list[str] = []

    async def cenario() -> None:
        async with ponte(tmp_path, url=url, senha=senha, tempo_opencode=5.0) as srv, \
                ligar(srv, dispositivo, s) as placa:
            await perguntar(placa)
            frame = await asyncio.wait_for(placa.ws.recv(), 6.0)
            assert isinstance(frame, str)
            frames.append(frame)
            placa.s(f"msg {frame}")
            r = json.loads(frame)
            assert (r["tipo"], r["codigo"], r["pedido"]) == ("erro", "opencode_falhou", 1)
            assert r["mensagem"] == "o opencode falhou"
            assert (placa.s.ecra, placa.s.fase) == ("Erro: opencode", "livre")
            await sem_mensagem(placa.ws, 0.3)

    try:
        correr(cenario)
    finally:
        oc.fechar()
        s.fechar()
    log = logs_da_ponte(caplog)
    for segredo in (SENHA, "outra-" + SENHA, TOKEN, detalhe):
        assert segredo not in log and segredo not in frames[0]
    assert "o opencode falhou (" in log
    if caso == "erro_do_modelo":
        assert "RateLimitError" in log  # só o nome do tipo de erro
    [linha] = registos(tmp_path)
    assert linha["resultado"] == "opencode_falhou" and linha["transcricao"] == "Que horas são?"


# ------------------------------------------- ligação, cancelar, ocupado ---

def test_queda_a_meio_da_resposta_interrompe_e_mantem_a_conversa(dispositivo: Dispositivo, tmp_path: Path) -> None:
    """§8.3 regra 11: a ligação cai à espera do opencode -> a ponte pede-lhe que
    pare, sem mensagem; a placa mostra "Repete o pedido"; depois de religar,
    a mesma conversa continua (RF-ERR-03, RF-CON-01)."""
    oc = OpencodeHttpFalso(SENHA, respostas=["Nunca chega.", "Depois da queda."], atraso=10.0)
    s = nova_sessao(dispositivo)

    async def cenario() -> None:
        async with ponte(tmp_path, url=oc.url, tempo_opencode=20.0) as srv:
            async with ligar(srv, dispositivo, s) as placa:
                await perguntar(placa)
                await esperar(lambda: len(oc.textos) == 1)
                await placa.ws.close()
                acoes = await placa.comando("perdida")
                assert acoes == []  # sem envios (a ligação já não existe)
                assert (placa.s.ecra, placa.s.fase) == ("Repete o pedido", "livre")
            await esperar(lambda: oc.interrompidas == ["ses_1"])
            await esperar(lambda: any(l["resultado"] == "ligacao_perdida" for l in registos(tmp_path)))
            oc.atraso = 0.0
            async with ligar(srv, dispositivo, s) as placa:
                await perguntar(placa)
                assert (await placa.receber())["texto"] == "Depois da queda."

    try:
        correr(cenario)
    finally:
        oc.fechar()
        s.fechar()
    assert oc.metodos("POST").count("/api/session") == 1
    assert not oc.metodos("DELETE")
    assert [l["resultado"] for l in registos(tmp_path)] == ["ligacao_perdida", "resposta"]


def test_70_s_sem_resposta_a_placa_cancela_e_a_ponte_interrompe(dispositivo: Dispositivo, tmp_path: Path) -> None:
    """§8.3 regra 10 e §9.3 regra 5: 70 s depois da transcricao a placa envia
    audio_cancelar e mostra "Erro: repete"; a ponte pede ao opencode que pare e
    não responde. (O tempo da placa é simulado; a ponte tem 60 s.)"""
    oc = OpencodeFalso(atraso=30.0)
    s = nova_sessao(dispositivo)

    async def cenario() -> None:
        async with ponte(tmp_path, opencode=oc) as srv, ligar(srv, dispositivo, s) as placa:
            await perguntar(placa)
            await esperar(lambda: oc.a_correr)
            assert await placa.comando("avancar 69999") == [] and placa.s.fase == "pensar"
            assert await placa.comando("avancar 1") == [("ENVIAR", dispositivo.cancelar(1))]
            assert (placa.s.ecra, placa.s.fase) == ("Erro: repete", "livre")
            await esperar(lambda: oc.interrompidas == ["ses_1"] and oc.canceladas == 1)
            await sem_mensagem(placa.ws, 0.5)
            # O pedido seguinte é aceite (a ponte ficou livre).
            oc.atraso = 0.0
            await perguntar(placa)
            assert (await placa.receber())["tipo"] == "Resposta"

    try:
        correr(cenario)
    finally:
        s.fechar()
    assert [l["resultado"] for l in registos(tmp_path)] == ["cancelado", "resposta"]


def test_ocupado_enquanto_espera_pela_resposta(dispositivo: Dispositivo, tmp_path: Path) -> None:
    """RF-ERR-08, §9.3 regra 4: com o pedido à espera do opencode, o principal e
    a pressão longa mostram "Ocupado" 2 s sem enviar nada; a ponte continua a
    responder a ping (§6) e mantém a defesa erro ocupado (pedido e reinício)."""
    oc = OpencodeFalso(respostas=["Pronto."], atraso=2.0)
    s = nova_sessao(dispositivo)

    async def cenario() -> None:
        async with ponte(tmp_path, opencode=oc) as srv, ligar(srv, dispositivo, s) as placa:
            await perguntar(placa)
            transcricao = placa.s.ecra
            n = len(placa.textos)
            assert await placa.comando("carregar 1") == []
            assert (placa.s.ecra, placa.s.ocupado, placa.s.fase) == ("Ocupado", True, "pensar")
            assert await placa.comando("largar") == []
            assert await placa.comando("longo 1") == [] and not placa.s.reinicio
            assert len(placa.textos) == n  # nada enviado
            await placa.comando("avancar 2000")
            assert (placa.s.ecra, placa.s.a_pensar, placa.s.ocupado) == (transcricao, True, False)

            # Keepalive durante a espera pelo opencode.
            await placa.ws.send(dispositivo.ping(5))
            r = dispositivo.ler(await asyncio.wait_for(placa.ws.recv(), 0.5))
            assert (r["tipo"], r["id"]) == ("Pong", 5)

            # Defesa da ponte (mensagens que o firmware não envia nesta fase).
            await placa.ws.send(dispositivo.reiniciar(77))
            r = await placa.receber()
            assert (r["tipo"], r["codigo"], r["id"], r["pedido"]) == ("Erro", "ocupado", 77, 0)
            await placa.ws.send(dispositivo.inicio(placa.pedido + 1))
            r = await placa.receber()
            assert (r["tipo"], r["codigo"], r["pedido"]) == ("Erro", "ocupado", placa.pedido + 1)
            assert placa.s.fase == "pensar" and placa.s.ecra == transcricao  # a placa ignorou os dois

            r = await placa.receber(5.0)
            assert (r["tipo"], r["pedido"], r["texto"]) == ("Resposta", 1, "Pronto.")
            # Livre outra vez: o principal grava.
            assert (await placa.comando("carregar 1"))[0][0] == "CAPTURA"

    try:
        correr(cenario)
    finally:
        s.fechar()
    assert oc.sessoes == ["ses_1"]  # o reinício recusado não mexeu na conversa


# ---------------------------------------------------- log de pedidos ---

def test_registo_de_pedidos_campos_permissoes_e_sem_segredos(
    dispositivo: Dispositivo, tmp_path: Path, caplog: pytest.LogCaptureFixture,
) -> None:
    """RF-PON-11 (docs/DECISOES.md 2026-12-19): JSON Lines por dia, pasta 0700 e
    ficheiro 0600, os campos combinados, sem áudio, token nem palavra-passe;
    retenção de 14 dias no arranque."""
    caplog.set_level(logging.INFO)
    pasta = tmp_path / "registos"
    pasta.mkdir(mode=0o755)
    hoje = datetime.now().astimezone().date()
    antigo = pasta / nome_ficheiro(hoje - timedelta(days=15))
    recente = pasta / nome_ficheiro(hoje - timedelta(days=14))
    outro = pasta / "notas.txt"
    for f in (antigo, recente, outro):
        f.write_text("{}\n", encoding="utf-8")
    oc = OpencodeHttpFalso(SENHA, respostas=["São dez e meia."])
    motor = MotorTeste(texto="Que horas são?")
    s = nova_sessao(dispositivo)

    async def cenario() -> None:
        async with ponte(tmp_path, url=oc.url, motor=motor) as srv, ligar(srv, dispositivo, s) as placa:
            assert not antigo.exists() and recente.exists() and outro.exists()  # retenção no arranque
            await perguntar(placa, blocos=8)
            assert (await placa.receber())["tipo"] == "Resposta"
            motor.texto = "[BLANK_AUDIO]"
            await placa.gravar(6)
            await placa.largar()
            await placa.receber()
            assert (await placa.receber())["codigo"] == "nao_percebi"

    try:
        correr(cenario)
    finally:
        oc.fechar()
        s.fechar()
    assert stat.S_IMODE(pasta.stat().st_mode) == 0o700
    ficheiro = pasta / nome_ficheiro(hoje)
    assert stat.S_IMODE(ficheiro.stat().st_mode) == 0o600
    bruto = ficheiro.read_text(encoding="utf-8")
    for segredo in (TOKEN, SENHA, bloco_pcm(1, 0)[:16].hex()):
        assert segredo not in bruto
    assert "\\u" not in bruto  # UTF-8 legível
    linhas = [json.loads(l) for l in bruto.splitlines()]
    assert [tuple(l) for l in linhas] == [CAMPOS, CAMPOS]
    um, dois = linhas
    assert datetime.fromisoformat(um["hora"]).tzinfo is not None
    assert (um["dispositivo"], um["pedido"], um["lingua"], um["transcricao"], um["resposta"], um["resultado"]) == (
        DISPOSITIVO, 1, "pt", "Que horas são?", "São dez e meia.", "resposta")
    assert um["gravacao_ms"] == 800 and um["resposta_bytes"] == len("São dez e meia.".encode())
    for campo in ("stt_ms", "opencode_ms", "total_ms"):
        assert isinstance(um[campo], int) and 0 <= um[campo] <= um["total_ms"]
    assert (dois["pedido"], dois["resultado"], dois["transcricao"], dois["resposta"], dois["opencode_ms"]) == (
        2, "nao_percebi", None, None, None)
    assert dois["gravacao_ms"] == 600
    # O log geral não leva a transcrição nem a resposta (só o de pedidos).
    log = logs_da_ponte(caplog)
    assert "Que horas" not in log and "dez e meia" not in log


def test_registo_nao_segue_ligacoes_simbolicas(dispositivo: Dispositivo, tmp_path: Path,
                                               caplog: pytest.LogCaptureFixture) -> None:
    """O_NOFOLLOW: se o ficheiro do dia for uma ligação simbólica, a ponte não
    escreve no alvo, regista a falha numa linha e o pedido termina na mesma."""
    caplog.set_level(logging.WARNING, logger="ponte")
    pasta = tmp_path / "registos"
    pasta.mkdir(mode=0o700)
    alvo = tmp_path / "alvo.txt"
    alvo.write_text("intacto\n", encoding="utf-8")
    alvo.chmod(0o644)
    os.symlink(alvo, pasta / nome_ficheiro(datetime.now().astimezone().date()))
    s = nova_sessao(dispositivo)

    async def cenario() -> None:
        async with ponte(tmp_path, opencode=OpencodeFalso()) as srv, ligar(srv, dispositivo, s) as placa:
            await perguntar(placa)
            assert (await placa.receber())["tipo"] == "Resposta"

    try:
        correr(cenario)
    finally:
        s.fechar()
    assert alvo.read_text(encoding="utf-8") == "intacto\n" and stat.S_IMODE(alvo.stat().st_mode) == 0o644
    assert "não consegui escrever o registo de pedidos" in logs_da_ponte(caplog)


# ------------------------------------------- coerência firmware <-> ponte ---

def test_constantes_da_versao_3_iguais_nos_dois_lados(dispositivo: Dispositivo) -> None:
    c = dispositivo.constantes()
    assert c["VERSAO_PROTOCOLO"] == protocolo.VERSAO_PROTOCOLO == 3
    assert protocolo.VERSOES_SUPORTADAS == frozenset({3})
    assert c["RESPOSTA_MAX_BYTES"] == protocolo.RESPOSTA_MAX_BYTES == 2000
    assert c["TEXTO_MAX_BYTES"] >= c["RESPOSTA_MAX_BYTES"]
    assert c["PEDIDO_TEXTO_ECRA"] >= c["RESPOSTA_MAX_BYTES"] + 1
    assert c["PEDIDO_TEXTO_ECRA"] >= 4 + c["TRANSCRICAO_MAX_BYTES"] + 1
    # Tempos (§8.3 regra 10, §9.3 regra 1, §9.4): a ponte desiste sempre primeiro.
    assert protocolo.TEMPO_OPENCODE_MAX == 60.0
    assert c["PEDIDO_LIMITE_RESPOSTA_MS"] == 70_000 > protocolo.TEMPO_OPENCODE_MAX * 1000
    assert c["PEDIDO_LIMITE_TERMINAL_MS"] == 130_000 > protocolo.TEMPO_STT_MAX * 1000
    assert c["PEDIDO_LIMITE_REINICIO_MS"] == 5000 and c["PEDIDO_OCUPADO_MS"] == 2000
    # Os 60 s do opencode cabem no keepalive: a placa continua a enviar ping.
    assert c["PONTE_PERIODO_PING_MS"] + c["PONTE_LIMITE_PONG_MS"] < protocolo.TEMPO_INATIVO * 1000
    # Ecrã: 29 x 7 caracteres de 8 x 16 px no ecrã de 240 x 135.
    assert (COLUNAS, LINHAS) == (29, 7)
    # O maior frame de resposta (2000 bytes que o JSON escapa, todos a dobrar) cabe.
    pior = protocolo.msg_resposta(protocolo.PEDIDO_MAX, '"' * 5000)
    assert len(pior.encode()) <= protocolo.MAX_FRAME_TEXTO


def test_codigos_v3_e_textos_do_ecra() -> None:
    """§5 e §9.4: códigos novos na ponte e no PROTOCOLO.md; o firmware mostra o
    texto da tabela para cada um (ver também test_integracao_fase3)."""
    assert {Codigo.OPENCODE_FALHOU, Codigo.OPENCODE_TEMPO_ESGOTADO} <= set(Codigo)
    texto = (RAIZ / "docs" / "PROTOCOLO.md").read_text(encoding="utf-8")
    assert "Versão do protocolo: **3**" in texto and "TXT `versao=3`" in texto
    fonte = (RAIZ / "firmware" / "lib" / "logica" / "src" / "maquina_pedido.cpp").read_text(encoding="utf-8")
    for codigo, ecra in (("opencode_tempo_esgotado", "Nao consegui responder"), ("opencode_falhou", "Erro: opencode")):
        assert f"`{codigo}` | {ecra}" in texto.replace("`" + ecra + "`", ecra)
        assert f'"{codigo}"' in fonte and f'"{ecra}"' in fonte
    anuncio = (RAIZ / "ponte" / "anuncio.py").read_text(encoding="utf-8")
    assert '"versao": str(protocolo.VERSAO_PROTOCOLO)' in anuncio  # TXT versao=3 (§1)


def test_mensagens_v3_do_firmware_sao_aceites_pela_ponte(dispositivo: Dispositivo) -> None:
    for id_ in (-1, 0, 1, 2**31 - 1):
        m = protocolo.ler_mensagem(dispositivo.reiniciar(id_))
        assert isinstance(m, protocolo.ConversaReiniciar) and m.id == (None if id_ < 0 else id_)
    r = dispositivo.ler(protocolo.msg_conversa_reiniciada(4))
    assert (r["tipo"], r["id"]) == ("ConversaReiniciada", 4)
    assert dispositivo.ler(protocolo.msg_conversa_reiniciada())["id"] == -1
    # Resposta vazia, sem pedido ou com texto > 2000 bytes: a placa recusa (Invalida).
    assert dispositivo.ler('{"tipo":"resposta","pedido":1,"texto":""}')["tipo"] == "Invalida"
    assert dispositivo.ler('{"tipo":"resposta","texto":"x"}')["tipo"] == "Invalida"
    assert dispositivo.ler(json.dumps({"tipo": "resposta", "pedido": 1, "texto": "x" * 2001}))["tipo"] == "Invalida"


def test_resposta_de_outro_pedido_e_ignorada_pela_placa(dispositivo: Dispositivo) -> None:
    """Só a resposta do pedido em curso conta; uma resposta atrasada não muda nada."""
    s = nova_sessao(dispositivo)
    try:
        s("carregar 1")
        for _ in range(5):
            s(f"bloco 1 {AMOSTRAS_BLOCO}")
        s("largar")
        s("terminada 1")
        s(f"msg {protocolo.msg_transcricao(1, 'Ola', 'pt')}")
        assert s.fase == "pensar"
        s(f"msg {protocolo.msg_resposta(2, 'Outra')}")
        assert (s.fase, s.ecra) == ("pensar", "PT: Ola")
        s(f"msg {protocolo.msg_resposta(1, 'Certa')}")
        assert (s.fase, s.ecra, s.resposta) == ("livre", "Certa", True)
        s(f"msg {protocolo.msg_resposta(1, 'Repetida')}")
        assert s.ecra == "Certa"
    finally:
        s.fechar()


def test_ficheiros_do_opencode_voz(tmp_path: Path) -> None:
    """M0 (RF-CON-04, RF-CON-05, RF-CFG-06): agente voz sem ferramentas (tudo
    deny, nada em ask), outros agentes desligados, sem MCP; serviço só em
    loopback, com palavra-passe e fora do repositório."""
    pasta = RAIZ / "mcp" / "opencode"
    cfg = json.loads((pasta / "opencode.json").read_text(encoding="utf-8"))
    voz = cfg["agents"]["voz"]
    assert cfg["default_agent"] == "voz" and "mcp" not in cfg and voz["mode"] == "primary"
    regras = voz["permissions"]
    assert regras[0] == {"action": "*", "resource": "*", "effect": "deny"}
    assert {r["effect"] for r in regras} == {"deny"}
    assert "ask" not in json.dumps(cfg) and "allow" not in json.dumps(cfg)
    for outro in ("build", "plan", "general", "explore"):
        assert cfg["agents"][outro] == {"disabled": True}
    servico = (pasta / "opencode-voz.service.example").read_text(encoding="utf-8")
    assert re.search(r"^ExecStart=.* serve --hostname 127\.0\.0\.1 --port 4096$", servico, flags=re.M)
    assert re.search(r"^EnvironmentFile=%h/\.config/", servico, flags=re.M)  # sem "-": obrigatório
    assert "PASSWORD=" not in servico.replace("OPENCODE_SERVER_PASSWORD=", "")
    assert re.search(r"^WorkingDirectory=%h/\.local/share/", servico, flags=re.M)
    assert "OPENCODE_DISABLE_PROJECT_CONFIG=1" in servico


# ------------------------------------------- concorrência (4005 lento) ---

def test_interrupcao_da_ligacao_antiga_nao_para_a_pergunta_da_nova(
    dispositivo: Dispositivo, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Problema 1 da volta 1 (corrigido com ``Conversa.dono``): a placa perde a
    rede à espera da resposta e religa; a ligação antiga fica meio aberta (não
    responde ao fecho 4005). Com o close_timeout reduzido a 1 s
    (10 s no websockets), a pergunta nova, feita na mesma conversa, tem de
    receber a sua resposta (RF-CON-01, RF-ERR-03)."""
    import functools

    from ponte import servidor as modulo_servidor

    monkeypatch.setattr(modulo_servidor, "serve", functools.partial(modulo_servidor.serve, close_timeout=1.0))
    oc = OpencodeHttpFalso(SENHA, respostas=["Antiga.", "Nova."], atraso=3.0)
    s = nova_sessao(dispositivo)
    s2 = nova_sessao(dispositivo)
    resultado: list[dict[str, Any]] = []

    async def cenario() -> None:
        async with ponte(tmp_path, url=oc.url, tempo_opencode=8.0) as srv:
            async with ligar(srv, dispositivo, s) as antiga:
                await perguntar(antiga)
                await esperar(lambda: len(oc.textos) == 1)
                antiga.ws.transport.pause_reading()  # meio aberta: não responde ao 4005
                async with ligar(srv, dispositivo, s2) as nova:
                    await perguntar(nova)
                    resultado.append(await nova.receber(10.0))
                antiga.ws.transport.resume_reading()

    try:
        correr(cenario)
    finally:
        oc.fechar()
        s.fechar()
        s2.fechar()
    assert [sid for sid, _ in oc.textos] == ["ses_1", "ses_1"]
    assert (resultado[0]["tipo"], resultado[0]["texto"]) == ("Resposta", "Nova."), (resultado, oc.interrompidas)
    assert oc.interrompidas == []  # a ligação antiga já não era a dona da sessão



# --------------------------------------------- volta 2: correções da ponte ---

def test_sessao_apagada_no_opencode_e_esquecida(dispositivo: Dispositivo, tmp_path: Path,
                                                caplog: pytest.LogCaptureFixture) -> None:
    """Problema 3 da volta 1: um 404 numa rota da sessão dá opencode_falhou e
    esquece a conversa; o pedido seguinte cria outra sessão e é respondido."""
    caplog.set_level(logging.INFO, logger="ponte")
    oc = OpencodeHttpFalso(SENHA, respostas=["Um.", "Dois."])
    s = nova_sessao(dispositivo)

    async def cenario() -> None:
        async with ponte(tmp_path, url=oc.url) as srv, ligar(srv, dispositivo, s) as placa:
            await perguntar(placa)
            assert (await placa.receber())["texto"] == "Um."
            oc.apagar_sessao("ses_1")
            await perguntar(placa)
            r = await placa.receber()
            assert (r["tipo"], r["codigo"]) == ("Erro", "opencode_falhou")
            assert placa.s.ecra == "Erro: opencode"
            await perguntar(placa)
            r = await placa.receber()
            assert (r["tipo"], r["texto"]) == ("Resposta", "Dois.")

    try:
        correr(cenario)
    finally:
        oc.fechar()
        s.fechar()
    assert oc.metodos("POST").count("/api/session") == 2
    assert [sid for sid, _ in oc.textos] == ["ses_1", "ses_2"]
    assert not oc.metodos("DELETE")
    assert "a sessão da conversa já não existe no opencode" in logs_da_ponte(caplog)


def test_erro_http_do_opencode_nao_leva_o_corpo_para_o_log(dispositivo: Dispositivo, tmp_path: Path,
                                                            caplog: pytest.LogCaptureFixture) -> None:
    """Problema 5 da volta 1: num erro HTTP só vão para o log o método, a rota,
    o código e o `_tag` validado; nunca o texto do corpo (RF-CFG-08)."""
    caplog.set_level(logging.DEBUG, logger="ponte")
    segredo = "conta-privada-xyz pergunta anterior: onde estão as chaves"
    oc = OpencodeHttpFalso(SENHA)
    oc.erro_http = (500, {"_tag": "ProviderError", "message": segredo, "data": {"texto": segredo}})
    s = nova_sessao(dispositivo)

    async def cenario() -> None:
        async with ponte(tmp_path, url=oc.url) as srv, ligar(srv, dispositivo, s) as placa:
            await perguntar(placa)
            frame = await asyncio.wait_for(placa.ws.recv(), ESPERA)
            assert isinstance(frame, str) and segredo not in frame
            assert json.loads(frame)["codigo"] == "opencode_falhou"

    try:
        correr(cenario)
    finally:
        oc.fechar()
        s.fechar()
    log = logs_da_ponte(caplog)
    assert segredo not in log and "conta-privada" not in log
    assert re.search(r"POST /api/session/ses_1/prompt -> HTTP 500 \(ProviderError\)", log)


@pytest.mark.parametrize("url", ["http://opencode:segredo-xyz@127.0.0.1:9", "http://:segredo-xyz@127.0.0.1:9",
                                 "file:///segredo-xyz", "ftp://127.0.0.1/segredo-xyz", "http://[segredo-xyz"])
def test_url_do_opencode_com_credenciais_e_recusado_sem_o_mostrar(tmp_path: Path, url: str) -> None:
    """Problema 5 da volta 1: o CLI da ponte recusa o URL (código 2) e a
    mensagem nunca mostra o URL nem a parte secreta (RF-CFG-06, RF-CFG-08)."""
    import subprocess
    import sys

    (tmp_path / "ponte.toml").write_text(
        '[servidor]\nanunciar_mdns = false\n[motores]\nstt = "falso"\ntts = "falso"\n', encoding="utf-8")
    env = {**os.environ, "PONTE_TOKEN": TOKEN, "OPENCODE_URL": url, "PYTHONDONTWRITEBYTECODE": "1"}
    r = subprocess.run([sys.executable, "-m", "ponte.servidor", "--config", str(tmp_path / "ponte.toml")],
                       cwd=RAIZ, env=env, capture_output=True, text=True, timeout=20)
    assert r.returncode == 2, r.stderr
    assert "segredo-xyz" not in r.stderr + r.stdout and "URL do opencode" in r.stderr


def test_aviso_no_arranque_sem_palavra_passe(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """Problema 4 da volta 1 (RF-CFG-06)."""
    caplog.set_level(logging.WARNING, logger="ponte")

    async def cenario() -> None:
        async with ponte(tmp_path, opencode=OpencodeFalso(), senha=None):
            pass
        async with ponte(tmp_path, opencode=OpencodeFalso()):
            pass

    correr(cenario)
    avisos = [r.getMessage() for r in caplog.records if "sem palavra-passe" in r.getMessage()]
    assert len(avisos) == 1 and "OPENCODE_SERVER_PASSWORD" in avisos[0]


def test_trincos_libertados_sem_conversa(dispositivo: Dispositivo, tmp_path: Path) -> None:
    """Problema 6 da volta 1: o trinco do dispositivo existe enquanto houver
    conversa e desaparece com o reinício (sem crescer por dispositivo)."""
    s = nova_sessao(dispositivo)
    vistos: list[set[str]] = []

    async def cenario() -> None:
        async with ponte(tmp_path, opencode=OpencodeFalso()) as srv, ligar(srv, dispositivo, s) as placa:
            await perguntar(placa)
            assert (await placa.receber())["tipo"] == "Resposta"
            vistos.append(set(srv._trincos))
            await placa.comando("longo 1")
            assert (await placa.receber())["tipo"] == "ConversaReiniciada"
            vistos.append(set(srv._trincos))

    try:
        correr(cenario)
    finally:
        s.fechar()
    assert vistos == [{DISPOSITIVO}, set()]


# -------------------------------------------- volta 2: serviço systemd ---

SERVICO = RAIZ / "mcp" / "opencode" / "opencode-voz.service.example"
README_MCP = RAIZ / "mcp" / "opencode" / "README.md"


def _linha_servico(chave: str) -> str:
    m = re.search(rf"^{chave}=(.*)$", SERVICO.read_text(encoding="utf-8"), flags=re.M)
    assert m, chave
    return m.group(1)


@pytest.mark.parametrize("valor,ok", [(None, False), ("", False), ("x" * 31, False), ("x" * 32, True),
                                      ("a b$c'd" + "y" * 30, True)])
def test_servico_recusa_arrancar_sem_palavra_passe(valor: str | None, ok: bool) -> None:
    """Problema 2 da volta 1: o ExecStartPre (com o "$$" do systemd desfeito)
    falha sem palavra-passe ou com menos de 32 caracteres, sem a mostrar."""
    import subprocess

    comando = _linha_servico("ExecStartPre").replace("$$", "$")
    assert comando.startswith("/bin/sh -c '") and comando.endswith("'")
    env = {"PATH": "/usr/bin:/bin"}
    if valor is not None:
        env["OPENCODE_SERVER_PASSWORD"] = valor
    r = subprocess.run(["/bin/sh", "-c", comando[len("/bin/sh -c '"):-1]], env=env,
                       capture_output=True, text=True, timeout=5)
    assert (r.returncode == 0) is ok
    if valor:
        assert valor not in r.stdout + r.stderr
    texto = SERVICO.read_text(encoding="utf-8")
    assert re.search(r"^UnsetEnvironment=OPENCODE_PASSWORD$", texto, flags=re.M)
    assert re.search(r"^StartLimitBurst=\d+$", texto, flags=re.M)
    assert texto.index("[Unit]") < texto.index("StartLimitIntervalSec") < texto.index("[Service]")


@pytest.mark.parametrize("linha,esperado", [
    ("OPENCODE_SERVER_PASSWORD=abc123", "abc123"),
    ('export OPENCODE_SERVER_PASSWORD = "a-b_c=d"\r', "a-b_c=d"),
    ("OPENCODE_SERVER_PASSWORD='Zm9v+/bar=='", "Zm9v+/bar=="),
    ("OPENCODE_SERVER_PASSWORD=", ""),
])
def test_readme_copia_so_a_palavra_passe(tmp_path: Path, linha: str, esperado: str) -> None:
    """O comando do README (passo 2) copia só a palavra-passe, com o mesmo valor
    que a ponte lê do .env (``ponte.config.ler_env``), e nunca o PONTE_TOKEN."""
    import subprocess

    from ponte.config import ler_env

    texto = README_MCP.read_text(encoding="utf-8")
    m = re.search(r"\( umask 077\n(.*?)opencode\.env \)", texto, flags=re.S)
    assert m, "comando de extração não encontrado no README"
    env_ponte = tmp_path / "ponte.env"
    env_ponte.write_text(f"# comentario\nPONTE_TOKEN={TOKEN}\n{linha}\nOUTRA=1\n", encoding="utf-8", newline="")
    destino = tmp_path / "opencode.env"
    comando = ("( umask 077\n" + m.group(1) + "opencode.env )").replace("ponte/.env", str(env_ponte)).replace(
        "~/.config/assistente-voz/opencode.env", str(destino))
    r = subprocess.run(["bash", "-c", comando], capture_output=True, text=True, timeout=5)
    assert r.returncode == 0, r.stderr
    conteudo = destino.read_text(encoding="utf-8")
    assert conteudo == f"OPENCODE_SERVER_PASSWORD={esperado}\n"
    assert TOKEN not in conteudo and stat.S_IMODE(destino.stat().st_mode) == 0o600
    assert ler_env(env_ponte).get("OPENCODE_SERVER_PASSWORD", "") == esperado
