"""Integração dispositivo <-> ponte, Fase 3: pedidos de áudio (docs/PROTOCOLO.md v3, §8).

O "dispositivo" é a ``MaquinaPedido`` real do firmware (com ``protocolo.cpp`` e
``texto_ecra.cpp``), compilada para o computador e conduzida em modo ``sessao``
(conftest.py). As ações que ela pede são executadas como em ``tarefa_ponte.cpp``:
``ENVIAR`` vai como frame de texto, ``BLOCO i n`` envia as primeiras ``n`` amostras
do bloco ``i`` (PCM sintético de 100 ms, 3200 bytes). A ponte é o servidor real em
127.0.0.1, porta livre, com um motor de STT falso injetado que lê o WAV e um
opencode falso em memória (``conftest.OpencodeFalso``; nunca o real).

Na versão 3 a ``transcricao`` deixou de ser terminal: o pedido fica em
``pensar`` até à ``resposta`` (§8.3, regras 3 e 6). A Fase 4 propriamente dita
está em ``test_integracao_fase4.py``.

Requisitos: RF-DIS-01 a RF-DIS-05, RF-DIS-07, RF-PON-02 a RF-PON-05, RF-PON-10,
RF-ERR-03.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import struct
import wave
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from websockets.asyncio.client import ClientConnection, connect

from conftest import RAIZ, Dispositivo, OpencodeFalso, Sessao
from ponte import protocolo
from ponte.config import Config, ConfigServidor
from ponte.pedidos import normalizar_transcricao
from ponte.protocolo import Codigo
from ponte.servidor import ServidorPonte
from ponte.stt.base import Transcricao

TOKEN = "f" * 64
MAC = "0011223344a1"
ESPERA = 3.0
AMOSTRAS_BLOCO = 1600  # firmware/src/mensagens.h (verificado abaixo)
BASE = ConfigServidor(escuta="127.0.0.1", porta=0, tempo_ola=1.0, tempo_inativo=5.0, anunciar_mdns=False)


def correr(cenario: Callable[[], Awaitable[None]]) -> None:
    asyncio.run(asyncio.wait_for(cenario(), 30))


# ------------------------------------------------------------ STT falso ---

@dataclass
class MotorTeste:
    """Lê o WAV no momento da chamada; pode demorar e regista o cancelamento."""

    texto: str = "Que horas são?"
    lingua: str = "pt"
    atraso: float = 0.0
    pcm: list[bytes] = field(default_factory=list)
    formatos: list[tuple[int, int, int]] = field(default_factory=list)
    cancelado: bool = False
    a_correr: bool = False

    async def transcrever(self, wav: Path) -> Transcricao:
        with wave.open(str(wav), "rb") as w:
            self.formatos.append((w.getframerate(), w.getnchannels(), w.getsampwidth()))
            self.pcm.append(w.readframes(w.getnframes()))
        self.a_correr = True
        try:
            await asyncio.sleep(self.atraso)
        except asyncio.CancelledError:
            self.cancelado = True
            raise
        return Transcricao(self.texto, self.lingua)  # type: ignore[arg-type]


@asynccontextmanager
async def ponte(motor: MotorTeste, pasta: Path, **kw: Any) -> AsyncIterator[ServidorPonte]:
    pasta.mkdir(exist_ok=True)
    kw.setdefault("opencode", OpencodeFalso())
    srv = ServidorPonte(Config(stt="falso", servidor=BASE), TOKEN, stt=motor, pasta_tmp=pasta, **kw)
    await srv.iniciar()
    try:
        yield srv
    finally:
        await srv.parar()


# ------------------------------------------------------ placa simulada ---

def bloco_pcm(captura: int, indice: int) -> bytes:
    """100 ms de PCM s16le distinto por bloco (para confirmar ordem e integridade)."""
    base = (captura * 1000 + indice * 37) % 30000
    return struct.pack(f"<{AMOSTRAS_BLOCO}h", *((base + k) % 32768 - 16384 for k in range(AMOSTRAS_BLOCO)))


class Placa:
    """Executa as ações da MaquinaPedido como a tarefa da ponte do firmware."""

    def __init__(self, sessao: Sessao, dispositivo: Dispositivo, ws: ClientConnection) -> None:
        self.s = sessao
        self.d = dispositivo
        self.ws = ws
        self.captura = 0
        self.blocos: dict[int, bytes] = {}
        self.enviados = bytearray()  # o PCM que a ponte deve receber, por ordem
        self.textos: list[dict[str, Any]] = []
        self.a_capturar = False

    async def executar(self, acoes: list[tuple[str, str]]) -> None:
        for tipo, resto in acoes:
            if tipo == "CAPTURA":
                self.captura = int(resto)
                self.blocos.clear()
                self.enviados = bytearray()
                self.a_capturar = True
            elif tipo == "PARAR":
                self.a_capturar = False
            elif tipo == "ENVIAR":
                self.textos.append(json.loads(resto))
                await self.ws.send(resto)
            elif tipo == "BLOCO":
                indice, amostras = (int(x) for x in resto.split())
                dados = self.blocos[indice][: amostras * 2]
                self.enviados += dados
                await self.ws.send(dados)
            else:
                pytest.fail(f"ação desconhecida {tipo}")

    async def comando(self, cmd: str) -> list[tuple[str, str]]:
        acoes = self.s(cmd)
        await self.executar(acoes)
        return acoes

    async def gravar(self, n_blocos: int) -> None:
        """Carrega no botão e entrega ``n_blocos`` blocos de 100 ms da captura."""
        await self.comando("carregar 1")
        assert self.a_capturar
        for i in range(n_blocos):
            if not self.a_capturar:
                break  # p. ex. 30 s: a máquina parou a captura
            self.blocos[i] = bloco_pcm(self.captura, i)
            await self.comando(f"bloco {self.captura} {AMOSTRAS_BLOCO}")

    async def largar(self) -> None:
        """Larga o botão; a tarefa de áudio responde com o marcador de fim."""
        acoes = await self.comando("largar")
        if ("PARAR", str(self.captura)) in acoes:
            await self.comando(f"terminada {self.captura}")

    async def receber(self, segundos: float = ESPERA) -> dict[str, Any]:
        frame = await asyncio.wait_for(self.ws.recv(), segundos)
        assert isinstance(frame, str)
        acoes = self.s(f"msg {frame}")
        await self.executar(acoes)
        return self.d.ler(frame)

    @property
    def pedido(self) -> int:
        inicios = [t for t in self.textos if t["tipo"] == "audio_inicio"]
        return inicios[-1]["pedido"] if inicios else 0


@asynccontextmanager
async def placa_ligada(srv: ServidorPonte, dispositivo: Dispositivo) -> AsyncIterator[Placa]:
    sessao = dispositivo.sessao()
    try:
        async with connect(f"ws://127.0.0.1:{srv.porta}/ws", compression=None) as ws:
            await ws.send(dispositivo.ola(TOKEN, MAC))
            assert dispositivo.ler(await asyncio.wait_for(ws.recv(), ESPERA))["tipo"] == "BemVindo"
            yield Placa(sessao, dispositivo, ws)
    finally:
        sessao.fechar()


async def sem_mensagem(ws: ClientConnection, segundos: float = 0.3) -> None:
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(ws.recv(), segundos)


async def esperar(condicao: Callable[[], bool], segundos: float = 3.0) -> None:
    for _ in range(int(segundos / 0.02)):
        if condicao():
            return
        await asyncio.sleep(0.02)
    pytest.fail("condição não ficou verdadeira a tempo")


def vazia(pasta: Path) -> bool:
    return not any(pasta.iterdir())


# ------------------------------------------------------------ cenários ---

def test_pedido_normal_de_ponta_a_ponta(dispositivo: Dispositivo, tmp_path: Path,
                                        caplog: pytest.LogCaptureFixture) -> None:
    """estado -> transcricao; a ponte recebe exatamente o PCM enviado, pela ordem
    (RF-PON-02, RF-DIS-03); o ecrã mostra "PT: ..." transliterado (RF-DIS-07)."""
    caplog.set_level(logging.DEBUG)
    motor = MotorTeste()
    pasta = tmp_path / "tmp"

    async def cenario() -> None:
        async with ponte(motor, pasta) as srv, placa_ligada(srv, dispositivo) as placa:
            await placa.gravar(12)  # 1,2 s
            assert [t["tipo"] for t in placa.textos] == ["audio_inicio"]
            assert placa.textos[0] == {"tipo": "audio_inicio", "pedido": 1, "formato": "pcm_s16le",
                                       "taxa": 16000, "canais": 1}
            await placa.largar()
            assert placa.textos[-1] == {"tipo": "audio_fim", "pedido": 1, "motivo": "largado"}
            r = await placa.receber()
            assert (r["tipo"], r["pedido"]) == ("Estado", 1)
            assert placa.s.ecra == "A transcrever"
            r = await placa.receber()
            assert (r["tipo"], r["pedido"], r["lingua"], r["texto"]) == ("Transcricao", 1, "pt", "Que horas são?")
            # v3: não é terminal; "A pensar" por baixo até à resposta (§9.4).
            assert placa.s.ecra == "PT: Que horas sao?" and placa.s.fase == "pensar" and placa.s.a_pensar
            r = await placa.receber()
            assert (r["tipo"], r["pedido"]) == ("Resposta", 1) and placa.s.fase == "livre"
            assert motor.pcm == [bytes(placa.enviados)] and len(placa.enviados) == 12 * 3200
            assert motor.formatos == [(16000, 1, 2)]
            await esperar(lambda: vazia(pasta))  # regra 14: WAV apagado

            # Segundo pedido na mesma ligação: pedido 2.
            await placa.gravar(6)
            await placa.largar()
            assert (await placa.receber())["tipo"] == "Estado"
            assert (await placa.receber())["pedido"] == 2
            assert (await placa.receber())["tipo"] == "Resposta"

    correr(cenario)
    # Só os registos da ponte (o cliente de teste regista os frames em DEBUG).
    da_ponte = "\n".join(r.getMessage() for r in caplog.records if r.name.startswith("ponte"))
    assert "pedido 1: transcrição com" in da_ponte
    assert "Que horas" not in da_ponte, "texto transcrito no log da ponte"
    amostra = bloco_pcm(1, 0)[:8]
    assert amostra.hex() not in da_ponte.replace(" ", "") and repr(amostra) not in da_ponte


@pytest.mark.parametrize("texto", ["", "[BLANK_AUDIO]", "  (música)  "])
def test_sem_fala_nao_percebi(dispositivo: Dispositivo, tmp_path: Path, texto: str) -> None:
    async def cenario() -> None:
        async with ponte(MotorTeste(texto=texto), tmp_path / "tmp") as srv, placa_ligada(srv, dispositivo) as placa:
            await placa.gravar(8)
            await placa.largar()
            await placa.receber()
            r = await placa.receber()
            assert (r["tipo"], r["codigo"], r["pedido"]) == ("Erro", "nao_percebi", 1)
            assert placa.s.ecra == "Nao percebi" and placa.s.fase == "livre"

    correr(cenario)


def test_ocupado_de_outro_pedido_nao_afeta_o_pedido_em_curso(dispositivo: Dispositivo, tmp_path: Path) -> None:
    """Um audio_inicio a mais (que o firmware nunca envia) recebe ocupado com o
    seu número; a máquina da placa ignora-o e o pedido ativo continua (regra 3)."""

    async def cenario() -> None:
        async with ponte(MotorTeste(), tmp_path / "tmp") as srv, placa_ligada(srv, dispositivo) as placa:
            await placa.gravar(6)
            await placa.ws.send(dispositivo.inicio(placa.pedido + 1))
            r = await placa.receber()
            assert (r["tipo"], r["codigo"], r["pedido"]) == ("Erro", "ocupado", 2)
            assert placa.s.fase == "gravar"
            await placa.largar()
            assert (await placa.receber())["tipo"] == "Estado"
            assert (await placa.receber())["tipo"] == "Transcricao"

    correr(cenario)


def test_audio_inicio_repetido_do_pedido_ativo_da_pedido_invalido(dispositivo: Dispositivo, tmp_path: Path) -> None:
    """Volta 2, problema 4: a ponte responde pedido_invalido e o ativo continua.
    (A placa nunca repete o audio_inicio; se o recebesse, a sua máquina trataria
    esse pedido_invalido como terminal; ver o relatório.)"""

    async def cenario() -> None:
        async with ponte(MotorTeste(), tmp_path / "tmp") as srv, placa_ligada(srv, dispositivo) as placa:
            await placa.gravar(6)
            await placa.ws.send(dispositivo.inicio(placa.pedido))
            r = dispositivo.ler(await asyncio.wait_for(placa.ws.recv(), ESPERA))
            assert (r["tipo"], r["codigo"], r["pedido"]) == ("Erro", "pedido_invalido", 1)
            await placa.largar()
            assert (await placa.receber())["tipo"] == "Estado"
            assert (await placa.receber())["tipo"] == "Transcricao"

    correr(cenario)


def test_carregar_menos_de_meio_segundo_nao_envia_nada(dispositivo: Dispositivo, tmp_path: Path) -> None:
    """Regra 1: com 0,4 s a placa não envia nada e volta ao ecrã anterior."""
    motor = MotorTeste()

    async def cenario() -> None:
        async with ponte(motor, tmp_path / "tmp") as srv, placa_ligada(srv, dispositivo) as placa:
            await placa.gravar(8)
            await placa.largar()
            await placa.receber()
            await placa.receber()
            assert (await placa.receber())["tipo"] == "Resposta"  # v3: só agora fica livre
            anterior = placa.s.ecra
            n = len(placa.textos)
            await placa.gravar(4)
            assert placa.s.ecra.startswith("A ouvir")
            await placa.largar()
            assert len(placa.textos) == n and placa.s.fase == "livre" and placa.s.ecra == anterior
            await sem_mensagem(placa.ws)
            assert len(motor.pcm) == 1

    correr(cenario)


def test_audio_curto_na_ponte_e_curto_demais_na_placa(dispositivo: Dispositivo, tmp_path: Path) -> None:
    """A ponte recusa < 16 000 bytes (que o firmware nunca envia: o pré-buffer de
    8000 amostras dá exatamente 16 000). O código chega à placa como "Curto demais"."""

    async def cenario() -> None:
        async with ponte(MotorTeste(), tmp_path / "tmp") as srv, placa_ligada(srv, dispositivo) as placa:
            await placa.ws.send(dispositivo.inicio(7))
            for k in range(4):  # 3 x 3200 + 6398 bytes = 15 998 bytes, em frames <= 4096
                await placa.ws.send(b"\x00\x01" * (1600 if k < 3 else 1599))
            await placa.ws.send(b"\x00\x01" * 1600)
            await placa.ws.send(dispositivo.fim(7, "largado"))
            r = dispositivo.ler(await asyncio.wait_for(placa.ws.recv(), ESPERA))
            assert (r["tipo"], r["codigo"], r["pedido"]) == ("Erro", "audio_curto", 7)

            # O mínimo do firmware (5 blocos) é aceite.
            placa.s("ultimo 7")
            await placa.gravar(5)
            assert len(placa.enviados) == protocolo.AUDIO_MIN_BYTES
            await placa.largar()
            assert (await placa.receber())["tipo"] == "Estado"
            assert (await placa.receber())["pedido"] == 8

    correr(cenario)


def test_maximo_de_30_s(dispositivo: Dispositivo, tmp_path: Path) -> None:
    """RF-DIS-04: aos 480 000 amostras a placa envia audio_fim "maximo"; a ponte
    aceita os 960 000 bytes e transcreve. Largar depois não envia nada."""
    motor = MotorTeste()

    async def cenario() -> None:
        async with ponte(motor, tmp_path / "tmp") as srv, placa_ligada(srv, dispositivo) as placa:
            await placa.gravar(305)
            assert placa.textos[-1] == {"tipo": "audio_fim", "pedido": 1, "motivo": "maximo"}
            assert len(placa.enviados) == 960_000
            n = len(placa.textos)
            await placa.largar()
            assert len(placa.textos) == n
            assert (await placa.receber())["tipo"] == "Estado"
            assert (await placa.receber())["tipo"] == "Transcricao"
            assert motor.pcm == [bytes(placa.enviados)]

    correr(cenario)


def test_ligacao_perdida_a_gravar(dispositivo: Dispositivo, tmp_path: Path) -> None:
    """RF-ERR-03: a ponte descarta o áudio sem STT; a placa para e mostra "Repete o pedido"."""
    motor = MotorTeste()
    pasta = tmp_path / "tmp"

    async def cenario() -> None:
        async with ponte(motor, pasta) as srv:
            async with placa_ligada(srv, dispositivo) as placa:
                await placa.gravar(10)
                await placa.ws.close()
                acoes = await placa.comando("perdida")
                assert acoes == [("PARAR", str(placa.captura))]  # sem envios
                assert placa.s.ecra == "Repete o pedido" and placa.s.fase == "livre"
            await asyncio.sleep(0.2)
            assert motor.pcm == [] and vazia(pasta)

    correr(cenario)


def test_ligacao_perdida_durante_o_stt_cancela(dispositivo: Dispositivo, tmp_path: Path) -> None:
    motor = MotorTeste(atraso=10.0)
    pasta = tmp_path / "tmp"

    async def cenario() -> None:
        async with ponte(motor, pasta) as srv:
            async with placa_ligada(srv, dispositivo) as placa:
                await placa.gravar(8)
                await placa.largar()
                assert (await placa.receber())["tipo"] == "Estado"
                await esperar(lambda: motor.a_correr)
                await placa.ws.close()
                await placa.comando("perdida")
                assert placa.s.ecra == "Repete o pedido"
            await esperar(lambda: motor.cancelado)
            await esperar(lambda: vazia(pasta))

    correr(cenario)


def test_fila_cheia_envia_cancelar_e_a_ponte_fica_livre(dispositivo: Dispositivo, tmp_path: Path) -> None:
    """Regra 12: audio_cancelar sem resposta; o pedido seguinte é aceite (não `ocupado`)."""
    motor = MotorTeste()

    async def cenario() -> None:
        async with ponte(motor, tmp_path / "tmp") as srv, placa_ligada(srv, dispositivo) as placa:
            await placa.gravar(8)
            await placa.comando(f"fila_cheia {placa.captura}")
            assert placa.textos[-1] == {"tipo": "audio_cancelar", "pedido": 1}
            assert placa.s.ecra == "Repete o pedido"
            await sem_mensagem(placa.ws)
            await placa.gravar(6)
            await placa.largar()
            assert (await placa.receber())["tipo"] == "Estado"
            r = await placa.receber()
            assert (r["tipo"], r["pedido"]) == ("Transcricao", 2)
            assert len(motor.pcm) == 1

    correr(cenario)


def test_tempo_esgotado_sem_blocos_chega_a_placa(dispositivo: Dispositivo, tmp_path: Path) -> None:
    async def cenario() -> None:
        async with ponte(MotorTeste(), tmp_path / "tmp", tempo_sem_blocos=0.3) as srv, \
                placa_ligada(srv, dispositivo) as placa:
            await placa.gravar(6)  # a placa "encrava": sem blocos nem audio_fim
            r = await placa.receber()
            assert (r["tipo"], r["codigo"], r["pedido"]) == ("Erro", "tempo_esgotado", 1)
            assert placa.s.ecra == "Erro: repete" and placa.s.fase == "livre"
            # A captura que ainda corria é parada pela placa.
            assert not placa.a_capturar

    correr(cenario)


def test_audio_fim_atrasado_da_pedido_invalido_que_a_placa_ignora(dispositivo: Dispositivo, tmp_path: Path) -> None:
    async def cenario() -> None:
        async with ponte(MotorTeste(), tmp_path / "tmp") as srv, placa_ligada(srv, dispositivo) as placa:
            await placa.gravar(6)
            await placa.largar()
            await placa.receber()
            await placa.receber()
            assert (await placa.receber())["tipo"] == "Resposta"
            ecra = placa.s.ecra
            await placa.ws.send(dispositivo.fim(1, "largado"))
            r = await placa.receber()
            assert (r["tipo"], r["codigo"], r["pedido"]) == ("Erro", "pedido_invalido", 1)
            assert placa.s.ecra == ecra and placa.s.fase == "livre"

    correr(cenario)


def test_transcricao_longa_cortada_a_1024_bytes_e_lida_pela_placa(dispositivo: Dispositivo, tmp_path: Path) -> None:
    texto = "Olá, ação número " + "é" * 2000

    async def cenario() -> None:
        async with ponte(MotorTeste(texto=texto, lingua="en"), tmp_path / "tmp") as srv, \
                placa_ligada(srv, dispositivo) as placa:
            await placa.gravar(6)
            await placa.largar()
            await placa.receber()
            r = await placa.receber()
            assert r["tipo"] == "Transcricao" and r["lingua"] == "en"
            assert 0 < len(r["texto"].encode()) <= 1024
            assert placa.s.ecra.startswith("EN: Ola, acao numero e")
            assert placa.s.ecra.isascii()

    correr(cenario)


def test_transcricao_com_surrogate_isolado_tem_mensagem_terminal(dispositivo: Dispositivo, tmp_path: Path) -> None:
    async def cenario() -> None:
        async with ponte(MotorTeste(texto="ola \ud800"), tmp_path / "tmp") as srv, \
                placa_ligada(srv, dispositivo) as placa:
            await placa.gravar(6)
            await placa.largar()
            await placa.receber()
            r = await placa.receber()
            assert (r["tipo"], r["texto"]) == ("Transcricao", "ola ?")  # surrogate -> "?"
            assert placa.s.fase == "pensar"
            assert (await placa.receber())["tipo"] == "Resposta" and placa.s.fase == "livre"

    correr(cenario)


def test_textos_do_ecra_para_cada_codigo_de_pedido(dispositivo: Dispositivo) -> None:
    """§8.4: o texto que a placa mostra para cada erro terminal que a ponte envia."""
    esperado = {
        Codigo.NAO_PERCEBI: "Nao percebi", Codigo.OCUPADO: "Ocupado", Codigo.AUDIO_CURTO: "Curto demais",
        Codigo.AUDIO_LONGO: "Erro: repete", Codigo.AUDIO_INVALIDO: "Erro: repete",
        Codigo.TEMPO_ESGOTADO: "Erro: repete", Codigo.STT_FALHOU: "Erro: repete",
        # v3 (§9.4): também terminais antes da transcricao (a placa aceita-os em qualquer fase).
        Codigo.OPENCODE_TEMPO_ESGOTADO: "Nao consegui responder", Codigo.OPENCODE_FALHOU: "Erro: opencode",
    }
    for codigo, texto in esperado.items():
        s = dispositivo.sessao()
        try:
            s("carregar 1")
            for _ in range(5):
                s(f"bloco 1 {AMOSTRAS_BLOCO}")
            s("largar")
            s("terminada 1")
            assert s.fase == "esperar"
            s(f"msg {protocolo.msg_erro(codigo, 'x', pedido=1)}")
            assert (s.ecra, s.fase) == (texto, "livre"), codigo
        finally:
            s.fechar()


def test_tempo_limite_local_de_130_s(dispositivo: Dispositivo) -> None:
    """Regra 10 de §8.3 (v3): sem transcricao 130 s depois de audio_fim, a placa
    envia audio_cancelar, descarta o pedido e mostra "Erro: repete"."""
    s = dispositivo.sessao()
    try:
        s("carregar 1")
        for _ in range(5):
            s(f"bloco 1 {AMOSTRAS_BLOCO}")
        s("largar")
        s("terminada 1")
        assert s("avancar 129999") == [] and s.fase == "esperar"
        assert s("avancar 1") == [("ENVIAR", dispositivo.cancelar(1))]
        assert (s.ecra, s.fase) == ("Erro: repete", "livre")
    finally:
        s.fechar()


# ------------------------------------------- coerência firmware <-> ponte ---

def test_constantes_de_audio_iguais_nos_dois_lados(dispositivo: Dispositivo) -> None:
    c = dispositivo.constantes()
    assert c["VERSAO_PROTOCOLO"] == protocolo.VERSAO_PROTOCOLO == 3
    assert protocolo.VERSOES_SUPORTADAS == frozenset({3})
    assert c["AUDIO_TAXA"] == protocolo.AUDIO_TAXA == 16_000
    assert c["AUDIO_CANAIS"] == protocolo.AUDIO_CANAIS == 1
    assert c["AUDIO_BYTES_AMOSTRA"] == protocolo.AUDIO_BYTES_AMOSTRA == 2
    bps = c["AUDIO_TAXA"] * c["AUDIO_BYTES_AMOSTRA"]
    # 0,5 s: 8000 amostras <-> 16 000 bytes (regra 1).
    assert c["PEDIDO_PRE_BUFFER_AMOSTRAS"] == 8000
    assert c["PEDIDO_PRE_BUFFER_AMOSTRAS"] * 2 == protocolo.AUDIO_MIN_BYTES == 16_000
    # 30 s no firmware (960 000 bytes) cabe nos 30,5 s da ponte (976 000 bytes).
    assert c["PEDIDO_MAX_AMOSTRAS"] == 480_000
    assert c["PEDIDO_MAX_AMOSTRAS"] * 2 + bps // 2 == protocolo.AUDIO_MAX_BYTES == 976_000
    assert c["TRANSCRICAO_MAX_BYTES"] == protocolo.TRANSCRICAO_MAX_BYTES == 1024
    assert c["PEDIDO_MAXIMO"] == protocolo.PEDIDO_MAX == 2**31 - 1
    # Tempos: 5 s sem blocos e 120 s de STT na ponte; 130 s na placa.
    assert protocolo.TEMPO_SEM_BLOCOS == 5.0 and protocolo.TEMPO_STT_MAX == 120.0
    assert c["PEDIDO_LIMITE_TERMINAL_MS"] == 130_000 > protocolo.TEMPO_STT_MAX * 1000
    # O keepalive da placa (15 s) continua dentro da inatividade da ponte (45 s).
    assert c["PONTE_PERIODO_PING_MS"] + c["PONTE_LIMITE_PONG_MS"] < protocolo.TEMPO_INATIVO * 1000


def test_bloco_do_firmware_cabe_no_frame_e_no_pre_buffer(dispositivo: Dispositivo) -> None:
    c = dispositivo.constantes()
    mensagens = (RAIZ / "firmware" / "src" / "mensagens.h").read_text(encoding="utf-8")
    m = re.search(r"AMOSTRAS_BLOCO\s*=\s*logica::AUDIO_TAXA\s*/\s*(\d+)", mensagens)
    assert m and c["AUDIO_TAXA"] // int(m.group(1)) == AMOSTRAS_BLOCO
    bytes_bloco = AMOSTRAS_BLOCO * 2
    assert bytes_bloco == 3200 and bytes_bloco % 2 == 0
    assert 2 <= bytes_bloco <= protocolo.MAX_FRAME_TEXTO == 4096  # §8.1: frames de 2 a 4096 bytes
    # O pré-buffer guarda até PEDIDO_PENDENTES_MAX blocos: chega para 0,5 s.
    assert c["PEDIDO_PENDENTES_MAX"] * AMOSTRAS_BLOCO >= c["PEDIDO_PRE_BUFFER_AMOSTRAS"]
    fila = re.search(r"BLOCOS_FILA_AUDIO\s*=\s*(\d+)", mensagens)
    assert fila and int(fila.group(1)) * AMOSTRAS_BLOCO == 2 * c["AUDIO_TAXA"]  # 2 s (regra 12)


def test_mensagens_de_audio_do_firmware_sao_aceites_pela_ponte(dispositivo: Dispositivo) -> None:
    for pedido in (1, 2**31 - 1):
        m = protocolo.ler_mensagem(dispositivo.inicio(pedido))
        assert isinstance(m, protocolo.AudioInicio) and m.pedido == pedido and m.formato_valido()
        f = protocolo.ler_mensagem(dispositivo.fim(pedido, "maximo"))
        assert isinstance(f, protocolo.AudioFim) and f.motivo == "maximo"
        assert protocolo.ler_mensagem(dispositivo.fim(pedido, "-")).motivo is None
        assert isinstance(protocolo.ler_mensagem(dispositivo.cancelar(pedido)), protocolo.AudioCancelar)
    # Pedidos fora de gama: o firmware não os constrói.
    assert dispositivo.inicio(0) == "" and dispositivo.inicio(-1) == ""


def test_mensagens_de_pedido_da_ponte_sao_lidas_pela_placa(dispositivo: Dispositivo) -> None:
    r = dispositivo.ler(protocolo.msg_estado(5))
    assert (r["tipo"], r["pedido"]) == ("Estado", 5)
    texto = normalizar_transcricao("x" * 5000)
    r = dispositivo.ler(protocolo.msg_transcricao(5, texto, "pt"))
    assert (r["tipo"], r["pedido"], r["lingua"]) == ("Transcricao", 5, "pt") and len(r["texto"]) == 1024
    for codigo in Codigo:
        r = dispositivo.ler(protocolo.msg_erro(codigo, "m", 3, 9))
        assert (r["tipo"], r["codigo"], r["id"], r["pedido"]) == ("Erro", str(codigo), 3, 9)
    r = dispositivo.ler(protocolo.msg_resposta(5, "São dez e meia."))
    assert (r["tipo"], r["pedido"], r["texto"]) == ("Resposta", 5, "São dez e meia.")


# ------------------------------------- captura de áudio (tarefa_audio.cpp) ---
# CapturaAudio real + réplica da tarefa de áudio + modelo do microfone
# (dispositivo_simulado.cpp, modo "audio"). Cada amostra é o seu instante, por
# isso os testes veem perdas, repetições e a ordem dos blocos e do fim.

def _correr_audio(dispositivo: Dispositivo, comandos: list[str]) -> tuple[list[tuple[str, int, int]], dict[int, int]]:
    """Devolve os eventos (tipo, captura|inicio, inicio|n) e o instante de cada ``parar``."""
    s = dispositivo.audio()
    eventos: list[tuple[str, int, int]] = []
    paragens: dict[int, int] = {}
    try:
        for cmd in comandos:
            if cmd.startswith("parar "):
                paragens[int(cmd.split()[1])] = s.t
            for tipo, resto in s(cmd):
                campos = [int(x) for x in resto.split()]
                eventos.append((tipo, campos[0], campos[1] if len(campos) > 1 else 0))
    finally:
        s.fechar()
    return eventos, paragens


def _verificar_invariantes(eventos: list[tuple[str, int, int]]) -> dict[int, list[int]]:
    blocos: dict[int, list[int]] = {}
    fins: list[int] = []
    inicios: list[int] = []
    for tipo, a, b in eventos:
        if tipo == "BLOCO":
            assert a not in fins, f"bloco da captura {a} depois do seu fim"
            blocos.setdefault(a, []).append(b)
            inicios.append(b)
        elif tipo == "FIM":
            assert a not in fins, f"dois fins da captura {a}"
            fins.append(a)
    assert len(inicios) == len(set(inicios)), "a mesma amostra em dois blocos"
    assert inicios == sorted(inicios), "blocos fora de ordem"
    for c, lista in blocos.items():
        assert all(y - x == AMOSTRAS_BLOCO for x, y in zip(lista, lista[1:])), f"lacuna na captura {c}"
    return blocos


def test_captura_o_ultimo_bloco_inclui_o_instante_de_largar(dispositivo: Dispositivo) -> None:
    """Problema 1 da volta anterior: o fim da fala já não se perde."""
    eventos, paragens = _correr_audio(
        dispositivo, ["iniciar 1", *["tick"] * 5, "meio", "parar 1", "tick", "tick", "tick"])
    blocos = _verificar_invariantes(eventos)
    assert blocos[1][0] == 0 and len(blocos[1]) == 6
    assert blocos[1][-1] <= paragens[1] < blocos[1][-1] + AMOSTRAS_BLOCO
    assert [e for e in eventos if e[0] in ("BLOCO", "FIM")][-1] == ("FIM", 1, 0)


def test_capturas_seguidas_sem_perdas_nem_repeticoes(dispositivo: Dispositivo) -> None:
    """Carregar logo depois de largar (só possível depois de um terminar() na
    máquina do pedido): o fim de 1 sai inteiro e 2 começa onde 1 acabou."""
    eventos, paragens = _correr_audio(dispositivo, [
        "iniciar 1", "tick", "tick", "tick", "meio", "parar 1", "iniciar 2",
        *["tick"] * 4, "parar 2", "tick", "tick", "tick",
    ])
    blocos = _verificar_invariantes(eventos)
    assert blocos[1][-1] <= paragens[1] < blocos[1][-1] + AMOSTRAS_BLOCO
    assert blocos[2][0] == blocos[1][-1] + AMOSTRAS_BLOCO  # contínuo entre capturas
    ordem = [(t, a) for t, a, _ in eventos if t in ("BLOCO", "FIM")]
    assert ordem.index(("FIM", 1)) < ordem.index(("BLOCO", 2))
    assert ("FIM", 2) in ordem and not [e for e in eventos if e[0] == "PERDIDO" and e[1] < blocos[2][-1]]


def test_paragens_rapidas_com_duas_capturas_a_terminar(dispositivo: Dispositivo) -> None:
    eventos, _ = _correr_audio(dispositivo, [
        "iniciar 1", "tick", "tick", "parar 1", "iniciar 2", "parar 2", "iniciar 3",
        *["tick"] * 6, "parar 3", "tick", "tick", "tick",
    ])
    blocos = _verificar_invariantes(eventos)
    fins = [a for t, a, _ in eventos if t == "FIM"]
    assert fins == [1, 2, 3]
    todos = sorted(x for lista in blocos.values() for x in lista)
    assert all(y - x == AMOSTRAS_BLOCO for x, y in zip(todos, todos[1:])), "áudio perdido entre capturas"


def test_fila_cheia_no_ultimo_bloco_cancela_sem_fim(dispositivo: Dispositivo) -> None:
    eventos, _ = _correr_audio(dispositivo, ["iniciar 1", "tick", "tick", "meio", "parar 1", "cheia 1", "tick"])
    _verificar_invariantes(eventos)
    assert ("AVISO", 1, 0) in eventos and ("FIM", 1, 0) not in eventos


def test_fila_cheia_a_meio_para_de_enviar_blocos(dispositivo: Dispositivo) -> None:
    eventos, _ = _correr_audio(dispositivo, [
        "iniciar 1", "tick", "tick", "cheia 1", "tick", "cheia 0", "tick", "tick", "parar 1", "tick"])
    _verificar_invariantes(eventos)
    i = eventos.index(("AVISO", 1, 0))
    assert not [e for e in eventos[i:] if e[0] == "BLOCO"], "bloco enviado depois da falha (áudio com buraco)"


def test_microfone_recusa_o_pedido(dispositivo: Dispositivo) -> None:
    eventos, _ = _correr_audio(dispositivo, ["recusa 1", "iniciar 1", "tick", "recusa 0", "iniciar 2",
                                             "tick", "tick", "parar 2", "tick"])
    blocos = _verificar_invariantes(eventos)
    assert ("AVISO", 1, 0) in eventos and 1 not in blocos
    assert len(blocos[2]) == 3 and ("FIM", 2, 0) in eventos  # os buffers não ficaram presos


@pytest.mark.parametrize("semente", range(40))
def test_sequencias_aleatorias_de_capturas(dispositivo: Dispositivo, semente: int) -> None:
    """Sequências como as da máquina do pedido no caso normal: só carrega de novo
    depois de receber o fim da captura anterior (capturaTerminada). Tempos
    aleatórios. Nunca há perdas a meio, repetições, blocos depois do fim nem fim
    em falta; o último bloco contém o instante de largar; o primeiro começa no
    máximo 100 ms antes de carregar e nunca depois."""
    import random

    rnd = random.Random(semente)
    s = dispositivo.audio()
    eventos: list[tuple[str, int, int]] = []
    carregou: dict[int, int] = {}
    largou: dict[int, int] = {}

    def cmd(c: str) -> None:
        for tipo, resto in s(c):
            campos = [int(x) for x in resto.split()]
            eventos.append((tipo, campos[0], campos[1] if len(campos) > 1 else 0))

    try:
        for c in range(1, 7):
            for _ in range(rnd.randint(0, 3)):
                cmd(rnd.choice(["tick", "meio"]))
            carregou[c] = s.t
            cmd(f"iniciar {c}")
            for _ in range(rnd.randint(0, 12)):
                cmd(rnd.choice(["tick", "meio"]))
            largou[c] = s.t
            cmd(f"parar {c}")
            for _ in range(10):
                if ("FIM", c, 0) in eventos:
                    break
                cmd(rnd.choice(["tick", "meio"]))
            assert ("FIM", c, 0) in eventos, f"a captura {c} não terminou"
    finally:
        s.fechar()
    blocos = _verificar_invariantes(eventos)
    assert not [e for e in eventos if e[0] == "AVISO"]
    for c, lista in blocos.items():
        assert lista[-1] <= largou[c] < lista[-1] + AMOSTRAS_BLOCO, f"cauda da captura {c}"
        assert carregou[c] - AMOSTRAS_BLOCO <= lista[0] <= carregou[c], f"início da captura {c}"
