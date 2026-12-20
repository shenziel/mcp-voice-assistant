"""Pedidos de áudio pelo WebSocket, com motores de STT falsos (Fase 3).

docs/PROTOCOLO.md v2, secções 2, 5, 6 e 8. Requisitos: RF-PON-01 a RF-PON-05,
RF-PON-10, RF-DIS-04, RF-DIS-05 (verificação na ponte), RF-ERR-03.

Os números nos títulos são os critérios de aceitação da Fase 3. Cada teste
arranca a ponte em 127.0.0.1 numa porta livre, com tempos reduzidos e o WAV
temporário numa pasta do ``tmp_path`` (para verificar que nada fica para trás).
"""

from __future__ import annotations

import asyncio
import array
import json
import logging
import math
import os
import random
import re
import stat
import sys
import wave
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import pytest
from websockets.asyncio.client import ClientConnection

from ponte import servidor as modulo_servidor
from ponte.config import Config, ConfigServidor, ConfigSTT, ConfigWhisperCpp, carregar_config
from ponte.servidor import ServidorPonte
from ponte.stt.base import ErroSTT, MotorSTT, Transcricao
from ponte.stt.falso import MotorSTTFalso
from ponte.stt.whispercpp import MotorWhisperCpp
from ponte.tests.conftest import OpencodeFalso
from ponte.tests.test_servidor import TOKEN, connect, correr, fecho, receber

BASE = ConfigServidor(escuta="127.0.0.1", porta=0, tempo_ola=1.0, tempo_inativo=5.0, anunciar_mdns=False)
BLOCO = 3200  # 100 ms


def _ola(versao: int = 3) -> str:
    return json.dumps({"token": TOKEN, "tipo": "ola", "versao": versao, "dispositivo": "m5s3-a1b2c3"})


def inicio(pedido: int, **extra: Any) -> str:
    return json.dumps({"tipo": "audio_inicio", "pedido": pedido, "formato": "pcm_s16le",
                       "taxa": 16000, "canais": 1, **extra})


def fim(pedido: int, motivo: str = "largado") -> str:
    return json.dumps({"tipo": "audio_fim", "pedido": pedido, "motivo": motivo})


def audio(n_blocos: int = 10) -> list[bytes]:
    """Blocos distintos (para confirmar a ordem no WAV)."""
    return [bytes([i % 256, (i * 7) % 256]) * (BLOCO // 2) for i in range(n_blocos)]


# ------------------------------------------------------- motores falsos ---

@dataclass
class Chamada:
    caminho: Path
    taxa: int
    canais: int
    largura: int
    pcm: bytes


@dataclass
class MotorGravador:
    """Lê o WAV no momento da chamada e devolve ``resultado`` (ou levanta ``erro``).

    Com a língua forçada (segunda passagem, §8.3.8) devolve ``segunda`` e
    espera ``atraso_segunda``, se estiverem definidos.
    """

    resultado: Transcricao = field(default_factory=lambda: Transcricao("Que horas são?", "pt"))
    erro: Exception | None = None
    atraso: float = 0.0
    segunda: Transcricao | None = None
    atraso_segunda: float | None = None
    chamadas: list[Chamada] = field(default_factory=list)
    linguas: list[str | None] = field(default_factory=list)  # língua forçada em cada chamada
    cancelado: asyncio.Event | None = None
    a_correr: asyncio.Event | None = None

    async def transcrever(self, wav: Path, lingua: str | None = None) -> Transcricao:
        self.linguas.append(lingua)
        forcada = lingua is not None
        with wave.open(str(wav), "rb") as w:
            self.chamadas.append(Chamada(wav, w.getframerate(), w.getnchannels(), w.getsampwidth(),
                                         w.readframes(w.getnframes())))
        if self.a_correr is None:
            self.a_correr = asyncio.Event()
        self.a_correr.set()
        atraso = self.atraso_segunda if forcada and self.atraso_segunda is not None else self.atraso
        try:
            await asyncio.sleep(atraso)
        except asyncio.CancelledError:
            if self.cancelado is None:
                self.cancelado = asyncio.Event()
            self.cancelado.set()
            raise
        if self.erro is not None:
            raise self.erro
        if forcada and self.segunda is not None:
            return self.segunda
        return self.resultado


@asynccontextmanager
async def ponte(
    stt: MotorSTT, pasta_tmp: Path, *, config: Config | None = None, **kw: Any,
) -> AsyncIterator[ServidorPonte]:
    pasta_tmp.mkdir(exist_ok=True)
    srv_cfg = replace(BASE, **{k: kw.pop(k) for k in list(kw) if hasattr(BASE, k)})
    cfg = config if config is not None else Config(stt="falso", servidor=srv_cfg)
    kw.setdefault("opencode", OpencodeFalso())  # nunca o opencode real
    srv = ServidorPonte(cfg, TOKEN, stt=stt, pasta_tmp=pasta_tmp, **kw)
    await srv.iniciar()
    try:
        yield srv
    finally:
        await srv.parar()


@asynccontextmanager
async def ligado(srv: ServidorPonte) -> AsyncIterator[ClientConnection]:
    async with connect(f"ws://127.0.0.1:{srv.porta}/ws", compression=None) as ws:
        await ws.send(_ola())
        r = await receber(ws)
        assert r == {"tipo": "bem_vindo", "versao": 3, "ponte": r["ponte"]}
        yield ws


async def enviar_pedido(ws: ClientConnection, pedido: int, blocos: list[bytes]) -> None:
    await ws.send(inicio(pedido))
    for b in blocos:
        await ws.send(b)
    await ws.send(fim(pedido))


async def sem_mensagem(ws: ClientConnection, segundos: float = 0.3) -> None:
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(ws.recv(), segundos)


async def esperar(condicao: Any, segundos: float = 3.0) -> None:
    for _ in range(int(segundos / 0.02)):
        if condicao():
            return
        await asyncio.sleep(0.02)
    pytest.fail("condição não ficou verdadeira a tempo")


def vazia(pasta: Path) -> bool:
    return not any(pasta.iterdir())


# ------------------------------------------------------------ critério 1 ---

@pytest.mark.parametrize(("versao", "esperado"), [(1, 4002), (2, 4002), (3, None)])
def test_1_versao(tmp_path: Path, versao: int, esperado: int | None) -> None:
    async def cenario() -> None:
        async with ponte(MotorGravador(), tmp_path / "tmp") as srv:
            async with connect(f"ws://127.0.0.1:{srv.porta}/ws") as ws:
                await ws.send(_ola(versao))
                r = await receber(ws)
                if esperado is None:
                    assert (r["tipo"], r["versao"]) == ("bem_vindo", 3)
                else:
                    assert r["codigo"] == "versao_incompativel"
                    assert await fecho(ws) == esperado
    correr(cenario)


def test_mdns_anuncia_versao_3() -> None:
    from ponte.anuncio import criar_service_info
    assert criar_service_info(enderecos=["192.168.1.2"]).properties[b"versao"] == b"3"


# ------------------------------------------------------------ critério 2 ---

def test_2_pedido_normal(tmp_path: Path) -> None:
    stt = MotorGravador(resultado=Transcricao("What time is it?", "en"))
    blocos = audio(10)

    async def cenario() -> None:
        async with ponte(stt, tmp_path / "tmp") as srv, ligado(srv) as ws:
            await enviar_pedido(ws, 12, blocos)
            assert await receber(ws) == {"tipo": "estado", "pedido": 12, "estado": "a_transcrever"}
            assert await receber(ws) == {"tipo": "transcricao", "pedido": 12, "texto": "What time is it?", "lingua": "en"}
            await esperar(lambda: vazia(tmp_path / "tmp"))
    correr(cenario)
    [c] = stt.chamadas
    assert (c.taxa, c.canais, c.largura) == (16000, 1, 2)
    assert c.pcm == b"".join(blocos) and len(c.pcm) == 32_000
    assert c.caminho.parent == tmp_path / "tmp" and c.caminho.suffix == ".wav"
    assert not c.caminho.exists()


def test_wav_temporario_por_omissao_em_tmp() -> None:
    """§8.3.14: o WAV vai para /tmp (tmpfs no contentor), nunca para disco permanente."""
    assert modulo_servidor.PASTA_TMP == Path("/tmp")


def test_varios_pedidos_seguidos_na_mesma_ligacao(tmp_path: Path) -> None:
    """v3: cada pedido termina com `resposta` (§8.3.6, §9.2)."""
    stt = MotorGravador()

    async def cenario() -> None:
        async with ponte(stt, tmp_path / "tmp") as srv, ligado(srv) as ws:
            for pedido in (1, 2, 3):
                await enviar_pedido(ws, pedido, audio(6))
                assert (await receber(ws))["tipo"] == "estado"
                assert (await receber(ws))["tipo"] == "transcricao"
                r = await asyncio.wait_for(receber(ws), 2)
                assert (r["tipo"], r["pedido"]) == ("resposta", pedido)
    correr(cenario)
    assert len(stt.chamadas) == 3


def test_v3_pedido_fica_ativo_depois_da_transcricao(tmp_path: Path) -> None:
    """v3 (§8.3.3, §9.3.4-5): depois da `transcricao` o pedido continua ativo
    (outro `audio_inicio` dá `ocupado`); `audio_cancelar` liberta-o sem resposta
    e pede ao opencode que pare."""
    stt = MotorGravador()
    oc = OpencodeFalso(atraso=5)

    async def cenario() -> None:
        async with ponte(stt, tmp_path / "tmp", opencode=oc) as srv, ligado(srv) as ws:
            for pedido in (1, 2, 3):
                await enviar_pedido(ws, pedido, audio(6))
                assert (await receber(ws))["tipo"] == "estado"
                assert (await receber(ws))["tipo"] == "transcricao"
                await ws.send(inicio(100 + pedido))
                r = await receber(ws)
                assert (r["codigo"], r["pedido"]) == ("ocupado", 100 + pedido)
                await ws.send(json.dumps({"tipo": "audio_cancelar", "pedido": pedido}))
                await sem_mensagem(ws)
    correr(cenario)
    assert len(stt.chamadas) == 3
    assert oc.interrompidas == ["ses_1"] * 3 and oc.canceladas == 3


def test_v3_conversa_reiniciar(tmp_path: Path) -> None:
    """§9.1: sem pedido ativo -> `conversa_reiniciada`; com pedido ativo ->
    `erro ocupado` com o `id` e sem `pedido`; a ligação mantém-se."""
    async def cenario() -> None:
        async with ponte(MotorGravador(), tmp_path / "tmp", opencode=OpencodeFalso(atraso=5)) as srv, \
                ligado(srv) as ws:
            await ws.send('{"tipo":"conversa_reiniciar","id":5}')
            assert await receber(ws) == {"tipo": "conversa_reiniciada", "id": 5}
            await enviar_pedido(ws, 1, audio(6))
            assert (await receber(ws))["tipo"] == "estado"
            assert (await receber(ws))["tipo"] == "transcricao"
            await ws.send('{"tipo":"conversa_reiniciar","id":6}')
            assert await receber(ws) == {"tipo": "erro", "codigo": "ocupado", "mensagem": "pedido ativo", "id": 6}
            await ws.send('{"tipo":"ping","id":7}')
            assert await receber(ws) == {"tipo": "pong", "id": 7}
    correr(cenario)


# ------------------------------------------------------------ critério 3 ---

@pytest.mark.parametrize("texto", ["", "[BLANK_AUDIO]", "  [BLANK_AUDIO]  (silêncio) "])
def test_3_sem_fala_da_nao_percebi(tmp_path: Path, texto: str) -> None:
    async def cenario() -> None:
        async with ponte(MotorGravador(resultado=Transcricao(texto, "pt")), tmp_path / "tmp") as srv, ligado(srv) as ws:
            await enviar_pedido(ws, 1, audio(6))
            assert (await receber(ws))["tipo"] == "estado"
            r = await receber(ws)
            assert (r["tipo"], r["codigo"], r["pedido"]) == ("erro", "nao_percebi", 1)
    correr(cenario)


# ------------------------------------- filtro de energia e língua (§8.3.7-8) ---

def _pcm(amostras: list[int]) -> bytes:
    a = array.array("h", amostras)
    if sys.byteorder == "big":
        a.byteswap()
    return a.tobytes()


def _blocos(pcm: bytes) -> list[bytes]:
    return [pcm[i:i + BLOCO] for i in range(0, len(pcm), BLOCO)]


def silencio(segundos: float = 1.0) -> bytes:
    return b"\x00\x00" * int(16000 * segundos)


def ruido(amplitude: int, segundos: float = 1.0, semente: int = 1) -> bytes:
    r = random.Random(semente)
    return _pcm([r.randint(-amplitude, amplitude) for _ in range(int(16000 * segundos))])


def seno(amplitude: int, segundos: float = 1.0, freq: float = 440.0) -> bytes:
    return _pcm([round(amplitude * math.sin(2 * math.pi * freq * i / 16000)) for i in range(int(16000 * segundos))])


def clique_e_silencio() -> bytes:
    """300 ms saturados (clique do botão) e depois 700 ms de zeros."""
    return _pcm([32752 if i % 2 else -32752 for i in range(4800)]) + silencio(0.7)


def por_blocos(*rms: int, semente: int = 1) -> bytes:
    """Um bloco de 100 ms de ruído uniforme com RMS ~``r`` por valor."""
    r = random.Random(semente)
    amostras: list[int] = []
    for v in rms:
        a = min(32767, round(v * math.sqrt(3)))
        amostras += [r.randint(-a, a) for _ in range(1600)]
    return _pcm(amostras)


# Medições na placa (docs/DECISOES.md, 2026-12-14): ruído em silêncio 510-750
# por bloco, cliques do botão ~3200-3900 no primeiro e no último bloco.
SILENCIO_REAL = por_blocos(3900, *[510, 750, 600, 680] * 7, 3200)            # 3 s
PALAVRA_CURTA = por_blocos(3500, *[600] * 12, *[3000] * 4, *[600] * 12, 3500)  # 0,4 s de fala
DOIS_BLOCOS = por_blocos(3500, *[600] * 12, 3000, 3000, *[600] * 14, 3500)


async def terminal_unica(ws: ClientConnection, pedido: int) -> dict[str, Any]:
    """estado a_transcrever, uma mensagem terminal e mais nada (§8.3.6).

    v3: depois de uma ``transcricao`` vem a ``resposta`` terminal (§9.2); a
    função devolve a ``transcricao``, para os testes do STT verem o texto."""
    assert await receber(ws) == {"tipo": "estado", "pedido": pedido, "estado": "a_transcrever"}
    r = await receber(ws)
    if r["tipo"] == "transcricao":
        t = await receber(ws)
        assert (t["tipo"], t["pedido"]) == ("resposta", pedido)
    await sem_mensagem(ws)
    return r


NAO_PERCEBI_SEM_FALA = {"tipo": "erro", "codigo": "nao_percebi", "mensagem": "sem fala reconhecida"}
RE_DIAGNOSTICO = re.compile(
    r"pedido (\d+): energia decisao=(filtrado_energia|enviado_stt) limiar=\S+ blocos_minimos=\d+ "
    r"blocos_acima=(\d+)/(\d+) rms_total=\d+ rms_util=\d+ "
    r"pico=\d+ pico_util=\d+ saturadas=\d+\.\d\d% saturadas_util=\d+\.\d\d% amostras=\d+ "
    r"rms_100ms=\[(\d+(?:,\d+)*)\]$"
)


def _diagnosticos(caplog: pytest.LogCaptureFixture) -> list[re.Match[str]]:
    linhas = [r.getMessage() for r in caplog.records if " energia " in r.getMessage()]
    assert all(r.levelno == logging.INFO for r in caplog.records if " energia " in r.getMessage())
    return [m for m in (RE_DIAGNOSTICO.search(linha) for linha in linhas) if m]


@pytest.mark.parametrize("pcm", [silencio(), ruido(60), clique_e_silencio(), SILENCIO_REAL, DOIS_BLOCOS],
                         ids=["zeros", "ruido_abaixo_do_limiar", "clique_nos_primeiros_300ms",
                              "silencio_real_com_cliques", "so_dois_blocos_acima"])
def test_sem_fala_da_nao_percebi_sem_chamar_o_stt(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, pcm: bytes,
) -> None:
    """RF-PON-05, §8.3.7: menos de 3 blocos (sem as pontas) com RMS >= 1500, sem STT."""
    caplog.set_level(logging.INFO, logger="ponte.servidor")
    stt = MotorGravador(resultado=Transcricao("you", "en"))

    async def cenario() -> None:
        async with ponte(stt, tmp_path / "tmp") as srv, ligado(srv) as ws:
            await enviar_pedido(ws, 1, _blocos(pcm))
            assert await terminal_unica(ws, 1) == {**NAO_PERCEBI_SEM_FALA, "pedido": 1}
            # A ligação continua utilizável: o pedido seguinte é aceite.
            await enviar_pedido(ws, 2, _blocos(PALAVRA_CURTA))
            assert (await terminal_unica(ws, 2))["tipo"] == "transcricao"
    correr(cenario)
    assert len(stt.chamadas) == 1  # só o pedido 2
    diag = _diagnosticos(caplog)
    assert [(m[1], m[2]) for m in diag] == [("1", "filtrado_energia"), ("2", "enviado_stt")]
    n_blocos = len(pcm) // BLOCO
    assert int(diag[0][3]) < 3 and diag[0][4] == str(n_blocos - 6)
    assert len(diag[0][5].split(",")) == n_blocos
    assert (diag[1][3], diag[1][4]) == ("4", "24")
    assert list(tmp_path.joinpath("tmp").iterdir()) == []  # nenhum WAV escrito para o pedido 1


def test_palavra_curta_num_pedido_longo_chama_o_stt(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """0,4 s de fala (~3000) em 3 s de ruído 600 com cliques: o STT recebe o áudio todo."""
    caplog.set_level(logging.INFO, logger="ponte.servidor")
    stt = MotorGravador()

    async def cenario() -> None:
        async with ponte(stt, tmp_path / "tmp") as srv, ligado(srv) as ws:
            await enviar_pedido(ws, 1, _blocos(PALAVRA_CURTA))
            assert (await terminal_unica(ws, 1))["tipo"] == "transcricao"
    correr(cenario)
    assert [c.pcm for c in stt.chamadas] == [PALAVRA_CURTA]
    (m,) = _diagnosticos(caplog)
    assert "limiar=1500 blocos_minimos=3 blocos_acima=4/24 " in m[0]


@pytest.mark.parametrize(("pcm", "esperado"), [
    (por_blocos(3500, 600, 3000, 600, 3500), "transcricao"),   # cliques + 1 bloco = 3
    (por_blocos(3500, 600, 600, 600, 3500), "nao_percebi"),    # só os cliques = 2
], ids=["cliques_e_um_bloco", "so_cliques"])
def test_pedido_curto_de_meio_segundo_conta_todos_os_blocos(tmp_path: Path, pcm: bytes, esperado: str) -> None:
    """0,5 s: sem as pontas não sobram 3 blocos, por isso contam todos (§8.3.7)."""

    async def cenario() -> None:
        async with ponte(MotorGravador(), tmp_path / "tmp") as srv, ligado(srv) as ws:
            await enviar_pedido(ws, 1, _blocos(pcm))
            r = await terminal_unica(ws, 1)
            assert r.get("codigo", r["tipo"]) == esperado
    correr(cenario)


def test_cliques_aparecem_no_diagnostico(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="ponte.servidor")
    pcm = clique_e_silencio() + _pcm([32752 if i % 2 else -32752 for i in range(4800)])

    async def cenario() -> None:
        async with ponte(MotorGravador(), tmp_path / "tmp") as srv, ligado(srv) as ws:
            await enviar_pedido(ws, 1, _blocos(pcm))
            await terminal_unica(ws, 1)
    correr(cenario)
    (m,) = _diagnosticos(caplog)
    blocos = [int(v) for v in m[5].split(",")]
    assert blocos[:3] == blocos[-3:] == [32752] * 3 and blocos[3:-3] == [0] * 7
    assert "blocos_acima=0/7 " in m[0]
    assert "pico=32752 pico_util=0 saturadas=46.15% saturadas_util=0.00%" in m[0]


def test_limiar_configuravel(tmp_path: Path) -> None:
    """RF-CFG-07: [stt].energia_minima = 0 desliga o filtro; um limiar alto filtra fala;
    [stt].blocos_minimos muda o número de blocos precisos."""
    stt = MotorGravador()

    async def cenario(limiar: float, minimos: int, pcm: bytes, esperado: str) -> None:
        opcoes = ConfigSTT(energia_minima=limiar, blocos_minimos=minimos)
        cfg = Config(stt="falso", servidor=BASE, stt_opcoes=opcoes)
        async with ponte(stt, tmp_path / "tmp", config=cfg) as srv, ligado(srv) as ws:
            await enviar_pedido(ws, 1, _blocos(pcm))
            r = await terminal_unica(ws, 1)
            assert r.get("codigo", r["tipo"]) == esperado
    correr(lambda: cenario(0, 3, silencio(), "transcricao"))
    correr(lambda: cenario(0, 100, silencio(0.5), "transcricao"))
    correr(lambda: cenario(5000, 3, seno(3000), "nao_percebi"))
    correr(lambda: cenario(1500, 2, DOIS_BLOCOS, "transcricao"))
    correr(lambda: cenario(1500, 5, PALAVRA_CURTA, "nao_percebi"))
    assert len(stt.chamadas) == 3


@pytest.mark.parametrize("lingua", ["tr", "zh", "ru"])
def test_lingua_fora_de_pt_en_faz_segunda_passagem_em_pt(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, lingua: str,
) -> None:
    """RF-PON-03, §8.3.8: "olá" detetado como tr -> segunda passagem forçada
    em pt sobre o mesmo WAV -> transcricao com lingua=pt (uma só mensagem terminal)."""
    caplog.set_level(logging.DEBUG)
    texto = {"tr": "Ola gizli", "ru": "Это не должно появиться", "zh": "这不应该出现"}[lingua]
    stt = MotorGravador(resultado=Transcricao(texto, lingua), segunda=Transcricao("Olá.", "pt"))
    pcm = seno(3000)

    async def cenario() -> None:
        async with ponte(stt, tmp_path / "tmp") as srv, ligado(srv) as ws:
            await enviar_pedido(ws, 1, _blocos(pcm))
            assert await terminal_unica(ws, 1) == {
                "tipo": "transcricao", "pedido": 1, "texto": "Olá.", "lingua": "pt"}
            await esperar(lambda: vazia(tmp_path / "tmp"))
    correr(cenario)
    assert stt.linguas == [None, "pt"]
    assert stt.chamadas[0].caminho == stt.chamadas[1].caminho  # o mesmo WAV
    assert stt.chamadas[0].pcm == stt.chamadas[1].pcm == pcm
    assert f"pedido 1: língua {lingua} fora de pt/en; segunda passagem em pt" in caplog.text
    # O log nunca tem o texto transcrito nem bytes de áudio.
    assert texto not in caplog.text and texto[:4] not in caplog.text and "Olá." not in caplog.text
    assert "b'" not in caplog.text and "\\x" not in caplog.text
    assert pcm[:64].hex() not in caplog.text


def test_lingua_alternativa_configuravel(tmp_path: Path) -> None:
    """[stt].lingua_alternativa = "en": a segunda passagem é forçada em en."""
    stt = MotorGravador(resultado=Transcricao("Hallo", "de"), segunda=Transcricao("Hello", "en"))
    cfg = Config(stt="falso", servidor=BASE, stt_opcoes=ConfigSTT(lingua_alternativa="en"))

    async def cenario() -> None:
        async with ponte(stt, tmp_path / "tmp", config=cfg) as srv, ligado(srv) as ws:
            await enviar_pedido(ws, 1, _blocos(seno(3000)))
            r = await terminal_unica(ws, 1)
            assert (r["tipo"], r["lingua"], r["texto"]) == ("transcricao", "en", "Hello")
    correr(cenario)
    assert stt.linguas == [None, "en"]


@pytest.mark.parametrize(("segunda", "mensagem"), [
    (Transcricao("[BLANK_AUDIO]", "pt"), "sem fala reconhecida"),
    (Transcricao("", ""), "sem fala reconhecida"),
    (Transcricao("Ola", "tr"), "língua não suportada"),  # o motor não respeitou a língua forçada
])
def test_segunda_passagem_vazia_ou_noutra_lingua_da_nao_percebi(
    tmp_path: Path, segunda: Transcricao, mensagem: str,
) -> None:
    stt = MotorGravador(resultado=Transcricao("Ola", "tr"), segunda=segunda)

    async def cenario() -> None:
        async with ponte(stt, tmp_path / "tmp") as srv, ligado(srv) as ws:
            await enviar_pedido(ws, 1, _blocos(seno(3000)))
            assert await terminal_unica(ws, 1) == {
                "tipo": "erro", "codigo": "nao_percebi", "mensagem": mensagem, "pedido": 1}
            await esperar(lambda: vazia(tmp_path / "tmp"))
    correr(cenario)
    assert stt.linguas == [None, "pt"]  # nunca uma terceira passagem


@pytest.mark.parametrize("lingua", ["pt", "en"])
def test_lingua_pt_ou_en_so_uma_passagem(tmp_path: Path, lingua: str) -> None:
    stt = MotorGravador(resultado=Transcricao("Olá", lingua))

    async def cenario() -> None:
        async with ponte(stt, tmp_path / "tmp") as srv, ligado(srv) as ws:
            await enviar_pedido(ws, 1, _blocos(seno(3000)))
            assert (await terminal_unica(ws, 1))["lingua"] == lingua
    correr(cenario)
    assert stt.linguas == [None]


def test_primeira_passagem_vazia_em_tr_nao_repete(tmp_path: Path) -> None:
    """Regra 7 antes da regra 8: texto vazio dá nao_percebi sem segunda passagem."""
    stt = MotorGravador(resultado=Transcricao("[BLANK_AUDIO]", "tr"))

    async def cenario() -> None:
        async with ponte(stt, tmp_path / "tmp") as srv, ligado(srv) as ws:
            await enviar_pedido(ws, 1, _blocos(seno(3000)))
            assert (await terminal_unica(ws, 1))["codigo"] == "nao_percebi"
    correr(cenario)
    assert stt.linguas == [None]


def test_tempo_partilhado_pelas_duas_passagens(tmp_path: Path) -> None:
    """§8.3.8/9: a segunda passagem só tem o tempo que sobra; ao esgotar,
    stt_falhou (§8.3.9) no limite total, não no limite + duração da primeira."""
    stt = MotorGravador(resultado=Transcricao("Ola", "tr"), atraso=0.6, atraso_segunda=30)

    async def cenario() -> None:
        async with ponte(stt, tmp_path / "tmp", tempo_stt=1.0) as srv, ligado(srv) as ws:
            await enviar_pedido(ws, 1, _blocos(seno(3000)))
            assert (await receber(ws))["tipo"] == "estado"
            t0 = asyncio.get_running_loop().time()
            r = await receber(ws)
            decorrido = asyncio.get_running_loop().time() - t0
            assert (r["tipo"], r["codigo"], r["pedido"]) == ("erro", "stt_falhou", 1)
            assert 0.8 <= decorrido < 1.4, decorrido  # ~1,0 s, não 1,6 s
            await sem_mensagem(ws)
            assert stt.cancelado is not None and stt.cancelado.is_set()
            await esperar(lambda: vazia(tmp_path / "tmp"))
    correr(cenario)
    assert stt.linguas == [None, "pt"]


def test_tempo_esgotado_na_primeira_passagem_nao_repete(tmp_path: Path) -> None:
    stt = MotorGravador(resultado=Transcricao("Ola", "tr"), atraso=30)

    async def cenario() -> None:
        async with ponte(stt, tmp_path / "tmp", tempo_stt=0.3) as srv, ligado(srv) as ws:
            await enviar_pedido(ws, 1, _blocos(seno(3000)))
            assert (await terminal_unica(ws, 1))["codigo"] == "stt_falhou"
    correr(cenario)
    assert stt.linguas == [None]


def test_fechar_durante_a_segunda_passagem_cancela_e_apaga_o_wav(tmp_path: Path) -> None:
    """RF-ERR-03, §8.3.11: a ligação cai durante a segunda passagem."""
    stt = MotorGravador(resultado=Transcricao("Ola", "tr"), atraso_segunda=30)

    async def cenario() -> None:
        async with ponte(stt, tmp_path / "tmp") as srv:
            async with ligado(srv) as ws:
                await enviar_pedido(ws, 1, _blocos(seno(3000)))
                assert (await receber(ws))["tipo"] == "estado"
                await esperar(lambda: stt.linguas == [None, "pt"])
                assert not vazia(tmp_path / "tmp")  # o WAV continua lá entre as passagens
            await esperar(lambda: stt.cancelado is not None and stt.cancelado.is_set())
            await esperar(lambda: vazia(tmp_path / "tmp"))
            await _nova_ligacao_funciona(srv)
    correr(cenario)


def test_log_de_transcricao_aceite_sem_texto_nem_audio(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    pcm = seno(3000)

    async def cenario() -> None:
        async with ponte(MotorGravador(resultado=Transcricao("Segredo da sala", "pt")), tmp_path / "tmp") as srv, \
                ligado(srv) as ws:
            await enviar_pedido(ws, 1, _blocos(pcm))
            assert (await terminal_unica(ws, 1))["texto"] == "Segredo da sala"
    correr(cenario)
    assert len(_diagnosticos(caplog)) == 1
    assert "Segredo" not in caplog.text
    assert "b'" not in caplog.text and pcm[:64].hex() not in caplog.text


# ------------------------------------------------------------ critério 4 ---

def test_4_audio_curto(tmp_path: Path) -> None:
    stt = MotorGravador()

    async def cenario() -> None:
        async with ponte(stt, tmp_path / "tmp") as srv, ligado(srv) as ws:
            await ws.send(inicio(1))
            for _ in range(4):
                await ws.send(b"\x00" * 3200)
            await ws.send(b"\x00" * 3198)  # 15 998 bytes, o maior par abaixo de 16 000
            await ws.send(fim(1))
            r = await receber(ws)
            assert (r["codigo"], r["pedido"]) == ("audio_curto", 1)
            # 16 000 bytes já é aceite (com sinal, para passar o filtro de energia).
            await enviar_pedido(ws, 2, [b"\x00\x10" * 1600] * 5)
            assert (await receber(ws))["tipo"] == "estado"
            assert (await receber(ws))["tipo"] == "transcricao"
    correr(cenario)
    assert len(stt.chamadas) == 1


def test_4_audio_de_15999_bytes(tmp_path: Path) -> None:
    """15 999 bytes não chegam a 0,5 s: como o último bloco é ímpar, o pedido
    termina já com audio_invalido (regra 8.3.5) — nunca com transcrição."""
    async def cenario() -> None:
        async with ponte(MotorGravador(), tmp_path / "tmp") as srv, ligado(srv) as ws:
            await ws.send(inicio(1))
            for _ in range(4):
                await ws.send(b"\x00" * 3200)
            await ws.send(b"\x00" * 3199)
            r = await receber(ws)
            assert (r["codigo"], r["pedido"]) == ("audio_invalido", 1)
    correr(cenario)


def test_4_audio_longo_e_binarios_seguintes_ignorados(tmp_path: Path) -> None:
    stt = MotorGravador()

    async def cenario() -> None:
        async with ponte(stt, tmp_path / "tmp") as srv, ligado(srv) as ws:
            await ws.send(inicio(1))
            for _ in range(305):  # 976 000 bytes
                await ws.send(b"\x00" * BLOCO)
            await ws.send(b"\x00\x00")  # 976 002
            r = await receber(ws)
            assert (r["codigo"], r["pedido"]) == ("audio_longo", 1)
            for _ in range(3):
                await ws.send(b"\x00" * BLOCO)
            await ws.send(fim(1, "maximo"))  # também ignorado
            await sem_mensagem(ws)
            await ws.send('{"tipo":"ping","id":1}')
            assert await receber(ws) == {"tipo": "pong", "id": 1}
    correr(cenario)
    assert stt.chamadas == []


# ------------------------------------------------------------ critério 5 ---

def test_5_ocupado(tmp_path: Path) -> None:
    stt = MotorGravador(atraso=0.3)
    blocos = audio(6)

    async def cenario() -> None:
        async with ponte(stt, tmp_path / "tmp") as srv, ligado(srv) as ws:
            await ws.send(inicio(1))
            await ws.send(blocos[0])
            await ws.send(inicio(2))  # durante a gravação
            r = await receber(ws)
            assert (r["codigo"], r["pedido"]) == ("ocupado", 2)
            for b in blocos[1:]:
                await ws.send(b)
            await ws.send(fim(1))
            assert (await receber(ws))["tipo"] == "estado"
            await ws.send(inicio(3))  # durante a transcrição
            r = await receber(ws)
            assert (r["codigo"], r["pedido"]) == ("ocupado", 3)
            r = await receber(ws)
            assert (r["tipo"], r["pedido"]) == ("transcricao", 1)
    correr(cenario)
    assert [c.pcm for c in stt.chamadas] == [b"".join(blocos)]


# ------------------------------------------------------------ critério 6 ---

def test_6_pedido_invalido(tmp_path: Path) -> None:
    async def cenario() -> None:
        async with ponte(MotorGravador(), tmp_path / "tmp") as srv, ligado(srv) as ws:
            await ws.send(inicio(1))
            await ws.send(audio(1)[0])
            await ws.send(fim(2))
            r = await receber(ws)
            assert (r["codigo"], r["pedido"]) == ("pedido_invalido", 2)
            await ws.send('{"tipo":"audio_cancelar","pedido":3}')
            r = await receber(ws)
            assert (r["codigo"], r["pedido"]) == ("pedido_invalido", 3)
            for b in audio(5):  # o pedido 1 continua
                await ws.send(b)
            await ws.send(fim(1))
            assert (await receber(ws))["tipo"] == "estado"
            assert (await receber(ws))["tipo"] == "transcricao"
    correr(cenario)


def test_6_bloco_impar_e_taxa_8000(tmp_path: Path) -> None:
    async def cenario() -> None:
        async with ponte(MotorGravador(), tmp_path / "tmp") as srv, ligado(srv) as ws:
            await ws.send(inicio(1, taxa=8000))
            r = await receber(ws)
            assert (r["codigo"], r["pedido"]) == ("audio_invalido", 1)
            await ws.send(inicio(2))
            await ws.send(b"\x00" * 3201)
            r = await receber(ws)
            assert (r["codigo"], r["pedido"]) == ("audio_invalido", 2)
            await ws.send(fim(2))  # já não está ativo
            assert (await receber(ws))["codigo"] == "pedido_invalido"
    correr(cenario)


def test_campos_do_pedido_invalidos_dao_campo_invalido(tmp_path: Path) -> None:
    async def cenario() -> None:
        async with ponte(MotorGravador(), tmp_path / "tmp") as srv, ligado(srv) as ws:
            await ws.send('{"tipo":"audio_inicio","pedido":0,"formato":"pcm_s16le","taxa":16000,"canais":1,"id":5}')
            assert await receber(ws) == {"tipo": "erro", "codigo": "campo_invalido",
                                         "mensagem": "pedido em falta ou inválido", "id": 5}
    correr(cenario)


# ------------------------------------------------------------ critério 7 ---

def test_7_binario_fora_de_pedido(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="ponte.servidor")

    async def cenario() -> None:
        async with ponte(MotorGravador(), tmp_path / "tmp") as srv, ligado(srv) as ws:
            for _ in range(5):
                await ws.send(b"\x00" * 64)
            await sem_mensagem(ws)
            await ws.send('{"tipo":"ping","id":7}')
            assert await receber(ws) == {"tipo": "pong", "id": 7}
    correr(cenario)
    linhas = [r for r in caplog.records if "fora de um pedido" in r.getMessage()]
    assert len(linhas) == 1  # uma vez por sequência


# ------------------------------------------------------------ critério 8 ---

def test_8_tempo_esgotado_sem_blocos(tmp_path: Path) -> None:
    async def cenario() -> None:
        async with ponte(MotorGravador(), tmp_path / "tmp", tempo_sem_blocos=0.3) as srv, ligado(srv) as ws:
            await ws.send(inicio(1))
            await ws.send(audio(1)[0])
            r = json.loads(await asyncio.wait_for(ws.recv(), 2))
            assert (r["codigo"], r["pedido"]) == ("tempo_esgotado", 1)
            await ws.send('{"tipo":"ping"}')  # a ligação mantém-se
            assert await receber(ws) == {"tipo": "pong"}
    correr(cenario)


def test_8_ping_nao_adia_o_tempo_sem_blocos(tmp_path: Path) -> None:
    async def cenario() -> None:
        async with ponte(MotorGravador(), tmp_path / "tmp", tempo_sem_blocos=0.4) as srv, ligado(srv) as ws:
            await ws.send(inicio(1))
            recebidas = []
            for _ in range(4):
                await asyncio.sleep(0.15)
                await ws.send('{"tipo":"ping"}')
            for _ in range(5):
                recebidas.append(await receber(ws))
            codigos = [r.get("codigo") for r in recebidas]
            assert "tempo_esgotado" in codigos
    correr(cenario)


def test_8_stt_falhou(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="ponte.servidor")

    async def cenario() -> None:
        stt = MotorGravador(erro=ErroSTT("modelo do whisper.cpp não encontrado: /x/m.bin"))
        async with ponte(stt, tmp_path / "tmp") as srv, ligado(srv) as ws:
            await enviar_pedido(ws, 4, audio(6))
            assert (await receber(ws))["tipo"] == "estado"
            r = await receber(ws)
            assert (r["codigo"], r["pedido"]) == ("stt_falhou", 4)
            assert "/x/m.bin" not in json.dumps(r)
            await esperar(lambda: vazia(tmp_path / "tmp"))
    correr(cenario)
    assert "STT falhou" in caplog.text


def test_8_stt_excede_o_tempo_da_stt_falhou(tmp_path: Path) -> None:
    stt = MotorGravador(atraso=30)

    async def cenario() -> None:
        async with ponte(stt, tmp_path / "tmp", tempo_stt=0.3) as srv, ligado(srv) as ws:
            await enviar_pedido(ws, 1, audio(6))
            assert (await receber(ws))["tipo"] == "estado"
            r = await receber(ws)
            assert (r["codigo"], r["pedido"]) == ("stt_falhou", 1)
            assert stt.cancelado is not None and stt.cancelado.is_set()
            await esperar(lambda: vazia(tmp_path / "tmp"))
    correr(cenario)


def test_8_erro_inesperado_no_motor_da_stt_falhou(tmp_path: Path) -> None:
    async def cenario() -> None:
        async with ponte(MotorGravador(erro=RuntimeError("x")), tmp_path / "tmp") as srv, ligado(srv) as ws:
            await enviar_pedido(ws, 1, audio(6))
            await receber(ws)
            assert (await receber(ws))["codigo"] == "stt_falhou"
    correr(cenario)


@pytest.mark.parametrize(("tempo_limite", "esperado"), [(300.0, 120.0), (120.0, 120.0), (10.0, 10.0)])
def test_tempo_do_stt_e_no_maximo_120_s(tempo_limite: float, esperado: float) -> None:
    cfg = Config(stt="falso", whispercpp=ConfigWhisperCpp(tempo_limite=tempo_limite), servidor=BASE)
    assert ServidorPonte(cfg, TOKEN).tempo_stt == esperado


# ------------------------------------------------------------ critério 9 ---

def test_9_ping_durante_o_stt(tmp_path: Path) -> None:
    stt = MotorGravador(atraso=0.8)

    async def cenario() -> None:
        async with ponte(stt, tmp_path / "tmp") as srv, ligado(srv) as ws:
            await enviar_pedido(ws, 1, audio(6))
            assert (await receber(ws))["tipo"] == "estado"
            await esperar(lambda: stt.a_correr is not None and stt.a_correr.is_set())
            await ws.send('{"tipo":"ping","id":3}')
            assert await receber(ws) == {"tipo": "pong", "id": 3}
            await ws.send('{"tipo":"eco","texto":"ainda aqui"}')
            assert (await receber(ws))["texto"] == "ainda aqui"
            assert (await receber(ws))["tipo"] == "transcricao"
    correr(cenario)


def test_blocos_contam_como_atividade_para_4006(tmp_path: Path) -> None:
    """§6: os blocos de áudio adiam o fecho por inatividade."""
    async def cenario() -> None:
        async with ponte(MotorGravador(), tmp_path / "tmp", tempo_inativo=0.5) as srv, ligado(srv) as ws:
            await ws.send(inicio(1))
            for b in audio(8):  # 8 x 0,15 s = 1,2 s > 0,5 s
                await asyncio.sleep(0.15)
                await ws.send(b)
            await ws.send(fim(1))
            assert (await receber(ws))["tipo"] == "estado"
            assert (await receber(ws))["tipo"] == "transcricao"
    correr(cenario)


# ----------------------------------------------------------- critério 10 ---

async def _nova_ligacao_funciona(srv: ServidorPonte) -> None:
    async with ligado(srv) as ws:
        await ws.send('{"tipo":"ping","id":1}')
        assert await receber(ws) == {"tipo": "pong", "id": 1}


def test_10_fechar_durante_a_gravacao(tmp_path: Path) -> None:
    stt = MotorGravador()

    async def cenario() -> None:
        async with ponte(stt, tmp_path / "tmp") as srv:
            async with ligado(srv) as ws:
                await ws.send(inicio(1))
                for b in audio(5):
                    await ws.send(b)
            await asyncio.sleep(0.2)
            await _nova_ligacao_funciona(srv)
    correr(cenario)
    assert stt.chamadas == [] and vazia(tmp_path / "tmp")


def test_10_fechar_durante_o_stt(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="ponte.servidor")
    stt = MotorGravador(atraso=30)

    async def cenario() -> None:
        async with ponte(stt, tmp_path / "tmp") as srv:
            async with ligado(srv) as ws:
                await enviar_pedido(ws, 1, audio(6))
                assert (await receber(ws))["tipo"] == "estado"
                await esperar(lambda: stt.a_correr is not None and stt.a_correr.is_set())
                assert not vazia(tmp_path / "tmp")  # o WAV existe enquanto o STT corre
            await esperar(lambda: stt.cancelado is not None and stt.cancelado.is_set())
            await esperar(lambda: vazia(tmp_path / "tmp"))
            await _nova_ligacao_funciona(srv)
    correr(cenario)
    texto = caplog.text
    assert "descartado" in texto
    assert "transcrição com" not in texto and "STT falhou" not in texto  # nada enviado


def test_10_substituicao_4005_durante_o_stt_cancela(tmp_path: Path) -> None:
    stt = MotorGravador(atraso=30)

    async def cenario() -> None:
        async with ponte(stt, tmp_path / "tmp") as srv:
            async with ligado(srv) as primeira:
                await enviar_pedido(primeira, 1, audio(6))
                assert (await receber(primeira))["tipo"] == "estado"
                await esperar(lambda: stt.a_correr is not None and stt.a_correr.is_set())
                async with ligado(srv) as segunda:
                    assert await fecho(primeira) == 4005
                    await esperar(lambda: stt.cancelado is not None and stt.cancelado.is_set())
                    await esperar(lambda: vazia(tmp_path / "tmp"))
                    await segunda.send('{"tipo":"ping"}')
                    assert await receber(segunda) == {"tipo": "pong"}
    correr(cenario)


def test_audio_cancelar_durante_o_stt_nao_responde(tmp_path: Path) -> None:
    stt = MotorGravador(atraso=30)

    async def cenario() -> None:
        async with ponte(stt, tmp_path / "tmp") as srv, ligado(srv) as ws:
            await enviar_pedido(ws, 1, audio(6))
            assert (await receber(ws))["tipo"] == "estado"
            await esperar(lambda: stt.a_correr is not None and stt.a_correr.is_set())
            await ws.send('{"tipo":"audio_cancelar","pedido":1}')
            await esperar(lambda: stt.cancelado is not None and stt.cancelado.is_set())
            await esperar(lambda: vazia(tmp_path / "tmp"))
            await sem_mensagem(ws)
            stt.atraso = 0
            await enviar_pedido(ws, 2, audio(6))  # já não está ocupado
            assert (await receber(ws))["tipo"] == "estado"
            assert (await receber(ws))["pedido"] == 2
    correr(cenario)


def _whisper_lento(pasta: Path) -> tuple[Path, Path]:
    pid = pasta / "pid"
    script = pasta / "whisper-lento"
    script.write_text(
        f"#!{sys.executable}\n"
        "import os, time\n"
        f"open({str(pid)!r}, 'w').write(str(os.getpid()))\n"
        "time.sleep(60)\n"
    )
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return script, pid


def test_10_fechar_mata_o_whisper_cli(tmp_path: Path) -> None:
    """RF-ERR-03, §8.3.11: o processo do STT é morto quando a ligação fecha."""
    script, pid_f = _whisper_lento(tmp_path)
    modelo = tmp_path / "m.bin"
    modelo.write_bytes(b"x")
    stt = MotorWhisperCpp(ConfigWhisperCpp(binario=str(script), modelo=modelo))

    async def cenario() -> None:
        async with ponte(stt, tmp_path / "tmp") as srv:
            async with ligado(srv) as ws:
                await enviar_pedido(ws, 1, audio(6))
                assert (await receber(ws))["tipo"] == "estado"
                await esperar(lambda: pid_f.exists() and pid_f.read_text() != "")
            await esperar(lambda: vazia(tmp_path / "tmp"))
            await _nova_ligacao_funciona(srv)
    correr(cenario)
    with pytest.raises(ProcessLookupError):
        os.kill(int(pid_f.read_text()), 0)


def _whisper_tr_depois_lento(pasta: Path) -> tuple[Path, Path, Path]:
    """whisper-cli falso: com ``-l auto`` deteta "tr" e termina; com outra
    língua grava o PID e os argumentos e fica 60 s parado."""
    pid = pasta / "pid"
    args = pasta / "args"
    script = pasta / "whisper-tr"
    script.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys, time\n"
        "a = sys.argv[1:]\n"
        "lingua = a[a.index('-l') + 1]\n"
        "if lingua == 'auto':\n"
        "    saida = a[a.index('-of') + 1] + '.json'\n"
        "    open(saida, 'w').write(json.dumps({'result': {'language': 'tr'},\n"
        "                                       'transcription': [{'text': ' Ola'}]}))\n"
        "    sys.exit(0)\n"
        f"open({str(args)!r}, 'w').write(json.dumps(a))\n"
        f"open({str(pid)!r}, 'w').write(str(os.getpid()))\n"
        "time.sleep(60)\n"
    )
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return script, pid, args


def test_fechar_durante_a_segunda_passagem_mata_o_whisper_cli(tmp_path: Path) -> None:
    """RF-ERR-03, §8.3.8 e §8.3.11: a segunda passagem corre com ``-l pt`` sobre
    o mesmo WAV, e o processo é morto e o WAV apagado quando a ligação cai."""
    script, pid_f, args_f = _whisper_tr_depois_lento(tmp_path)
    modelo = tmp_path / "m.bin"
    modelo.write_bytes(b"x")
    stt = MotorWhisperCpp(ConfigWhisperCpp(binario=str(script), modelo=modelo))
    wavs: list[str] = []

    async def cenario() -> None:
        async with ponte(stt, tmp_path / "tmp") as srv:
            async with ligado(srv) as ws:
                await enviar_pedido(ws, 1, _blocos(seno(3000)))
                assert (await receber(ws))["tipo"] == "estado"
                await esperar(lambda: pid_f.exists() and pid_f.read_text() != "")
                wavs.extend(str(f) for f in (tmp_path / "tmp").iterdir())
            await esperar(lambda: vazia(tmp_path / "tmp"))
            await _nova_ligacao_funciona(srv)
    correr(cenario)
    a = json.loads(args_f.read_text())
    assert a[a.index("-l") + 1] == "pt" and "auto" not in a
    assert wavs == [a[a.index("-f") + 1]]  # o mesmo WAV da primeira passagem
    with pytest.raises(ProcessLookupError):
        os.kill(int(pid_f.read_text()), 0)


# ----------------------------------------------------------- critério 11 ---

def test_11_motor_escolhido_na_configuracao(tmp_path: Path) -> None:
    """RF-PON-10: trocar [motores].stt muda o motor sem tocar no código."""
    toml = tmp_path / "ponte.toml"
    toml.write_text('[motores]\nstt = "whispercpp"\n[servidor]\nanunciar_mdns = false\n')
    assert isinstance(ServidorPonte(carregar_config(toml), TOKEN).stt, MotorWhisperCpp)
    toml.write_text('[motores]\nstt = "falso"\n[falso]\ntexto = "Hello there"\nlingua = "en"\n')
    srv = ServidorPonte(carregar_config(toml), TOKEN)
    assert isinstance(srv.stt, MotorSTTFalso)


def test_11_motor_falso_pela_configuracao_de_ponta_a_ponta(tmp_path: Path) -> None:
    toml = tmp_path / "ponte.toml"
    toml.write_text(
        '[motores]\nstt = "falso"\n[falso]\ntexto = "Hello there"\nlingua = "en"\n'
        '[servidor]\nescuta = "127.0.0.1"\nanunciar_mdns = false\n'
    )
    cfg = carregar_config(toml)
    cfg = replace(cfg, servidor=replace(cfg.servidor, porta=0))  # porta livre só no teste
    (tmp_path / "tmp").mkdir()

    async def cenario() -> None:
        srv = ServidorPonte(cfg, TOKEN, pasta_tmp=tmp_path / "tmp", opencode=OpencodeFalso())
        await srv.iniciar()
        try:
            async with ligado(srv) as ws:
                await enviar_pedido(ws, 1, audio(6))
                assert (await receber(ws))["tipo"] == "estado"
                assert await receber(ws) == {"tipo": "transcricao", "pedido": 1, "texto": "Hello there", "lingua": "en"}
        finally:
            await srv.parar()
    correr(cenario)
    assert vazia(tmp_path / "tmp")


def test_motor_desconhecido_impede_o_arranque(tmp_path: Path, capsys: pytest.CaptureFixture[str],
                                              monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PONTE_TOKEN", TOKEN)
    toml = tmp_path / "ponte.toml"
    toml.write_text('[motores]\nstt = "vosk"\n')
    assert modulo_servidor.main(["--config", str(toml)]) == 2
    assert "STT desconhecido" in capsys.readouterr().err


# ------------------------------------------------- correções da revisão ---

def test_inicio_com_o_numero_do_pedido_ativo_da_pedido_invalido(tmp_path: Path) -> None:
    """§8.3.6: nunca duas mensagens terminais para o mesmo `pedido`."""
    blocos = audio(6)

    async def cenario() -> None:
        async with ponte(MotorGravador(), tmp_path / "tmp") as srv, ligado(srv) as ws:
            await ws.send(inicio(4))
            await ws.send(blocos[0])
            await ws.send(inicio(4))
            r = await receber(ws)
            assert (r["codigo"], r["pedido"]) == ("pedido_invalido", 4)
            for b in blocos[1:]:
                await ws.send(b)
            await ws.send(fim(4))
            assert (await receber(ws))["tipo"] == "estado"
            r = await receber(ws)
            assert (r["tipo"], r["pedido"]) == ("transcricao", 4)
    correr(cenario)


def test_transcricao_com_surrogate_isolado_e_enviada(tmp_path: Path) -> None:
    """Um motor que devolva texto com surrogate isolado não impede a mensagem terminal."""
    stt = MotorGravador(resultado=Transcricao("ol\ud800á", "pt"))

    async def cenario() -> None:
        async with ponte(stt, tmp_path / "tmp") as srv, ligado(srv) as ws:
            await enviar_pedido(ws, 1, audio(6))
            assert (await receber(ws))["tipo"] == "estado"
            r = await receber(ws)
            assert (r["tipo"], r["pedido"], r["texto"]) == ("transcricao", 1, "ol?á")
    correr(cenario)


def test_erro_ao_enviar_o_resultado_da_stt_falhou_sem_texto_no_log(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    segredo = "texto-transcrito-que-nao-vai-para-o-log"

    def rebenta(self: Any, pedido: int, t: Transcricao) -> Any:
        raise UnicodeEncodeError("utf-8", t.texto, 0, 1, "surrogates not allowed")

    monkeypatch.setattr("ponte.pedidos.Pedidos.concluir", rebenta)

    async def cenario() -> None:
        stt = MotorGravador(resultado=Transcricao(segredo, "pt"))
        async with ponte(stt, tmp_path / "tmp") as srv, ligado(srv) as ws:
            await enviar_pedido(ws, 3, audio(6))
            assert (await receber(ws))["tipo"] == "estado"
            r = await receber(ws)
            assert (r["codigo"], r["pedido"]) == ("stt_falhou", 3)
            await sem_mensagem(ws)  # só uma mensagem terminal
            await ws.send(inicio(4))  # o pedido 3 foi libertado
            await ws.send('{"tipo":"ping"}')
            assert await receber(ws) == {"tipo": "pong"}
    correr(cenario)
    assert "UnicodeEncodeError" in caplog.text and segredo not in caplog.text


def _escrita_lenta(monkeypatch: pytest.MonkeyPatch, segundos: float) -> list[Path]:
    import time

    from ponte.audio import escrever_wav_pcm

    escritos: list[Path] = []

    def lenta(pcm: bytes, destino: Path) -> None:
        time.sleep(segundos)
        escrever_wav_pcm(pcm, destino)
        escritos.append(destino)

    monkeypatch.setattr("ponte.servidor.escrever_wav_pcm", lenta)
    return escritos


def test_escrita_do_wav_nao_bloqueia_o_ciclo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _escrita_lenta(monkeypatch, 0.6)

    async def cenario() -> None:
        async with ponte(MotorGravador(), tmp_path / "tmp") as srv, ligado(srv) as ws:
            await enviar_pedido(ws, 1, audio(6))
            assert (await receber(ws))["tipo"] == "estado"
            await ws.send('{"tipo":"ping","id":1}')
            r = json.loads(await asyncio.wait_for(ws.recv(), 0.3))  # antes de a escrita acabar
            assert r == {"tipo": "pong", "id": 1}
            assert (await receber(ws))["tipo"] == "transcricao"
    correr(cenario)


def test_fechar_durante_a_escrita_do_wav_apaga_o_ficheiro(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    escritos = _escrita_lenta(monkeypatch, 0.4)
    stt = MotorGravador()

    async def cenario() -> None:
        async with ponte(stt, tmp_path / "tmp") as srv:
            async with ligado(srv) as ws:
                await enviar_pedido(ws, 1, audio(6))
                assert (await receber(ws))["tipo"] == "estado"
            await esperar(lambda: len(escritos) == 1)  # a escrita acabou depois do cancelamento
            await esperar(lambda: vazia(tmp_path / "tmp"))
            await _nova_ligacao_funciona(srv)
    correr(cenario)
    assert stt.chamadas == []
