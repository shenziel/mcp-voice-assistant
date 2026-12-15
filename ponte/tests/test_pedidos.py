"""Máquina de estados dos pedidos de áudio, sem rede (docs/PROTOCOLO.md v2 §8).

Requisitos: RF-PON-02, RF-PON-03, RF-PON-04, RF-PON-05, RF-DIS-04, RF-DIS-05,
RF-ERR-03. Relógio injetado: nenhum teste espera tempo real.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from ponte import protocolo as p
from ponte.pedidos import (
    Acao, CancelarSTT, Enviar, Fase, Pedidos, Registar, RepetirSTT, Transcrever, normalizar_transcricao,
)
from ponte.protocolo import AudioCancelar, AudioFim, AudioInicio
from ponte.stt.base import Transcricao

BLOCO = b"\x01\x00" * 1600  # 100 ms = 3200 bytes


class Relogio:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


def inicio(pedido: int = 1, **extra: Any) -> AudioInicio:
    campos: dict[str, Any] = {"formato": "pcm_s16le", "taxa": 16000, "canais": 1, **extra}
    return AudioInicio(pedido=pedido, **campos)


def enviados(acoes: list[Acao]) -> list[dict[str, Any]]:
    return [json.loads(a.texto) for a in acoes if isinstance(a, Enviar)]


def gravar(ped: Pedidos, pedido: int = 1, n_blocos: int = 10) -> bytes:
    assert enviados(ped.inicio(inicio(pedido))) == []
    audio = b""
    for i in range(n_blocos):
        bloco = bytes([i]) * 3200
        assert ped.bloco(bloco) == []
        audio += bloco
    return audio


@pytest.fixture
def relogio() -> Relogio:
    return Relogio()


@pytest.fixture
def ped(relogio: Relogio) -> Pedidos:
    return Pedidos(relogio=relogio)


def test_sequencia_normal(ped: Pedidos) -> None:
    audio = gravar(ped)
    acoes = ped.fim(AudioFim(1, "largado"))
    assert enviados(acoes) == [{"tipo": "estado", "pedido": 1, "estado": "a_transcrever"}]
    stt = [a for a in acoes if isinstance(a, Transcrever)]
    assert len(stt) == 1 and stt[0].pedido == 1 and stt[0].pcm == audio
    assert ped.fase is Fase.A_TRANSCREVER and ped.bytes_recebidos == 0
    assert "bytes" in repr(stt[0]) and len(repr(stt[0])) < 80  # nunca o áudio no log

    acoes = ped.concluir(1, Transcricao(" Que horas  são? ", "pt"))
    assert enviados(acoes) == [{"tipo": "transcricao", "pedido": 1, "texto": "Que horas são?", "lingua": "pt"}]
    assert ped.fase is Fase.LIVRE and ped.ativo is None


@pytest.mark.parametrize("texto", ["", "   ", "[BLANK_AUDIO]", " (música) ", "\x00\x01"])
def test_sem_fala_da_nao_percebi(ped: Pedidos, texto: str) -> None:
    """RF-PON-05."""
    gravar(ped)
    ped.fim(AudioFim(1))
    assert enviados(ped.concluir(1, Transcricao(texto, "pt"))) == [
        {"tipo": "erro", "codigo": "nao_percebi", "mensagem": "sem fala reconhecida", "pedido": 1}]


@pytest.mark.parametrize(("detetada", "esperada"), [("pt", "pt"), ("en", "en"), ("EN", "en"), (" pt ", "pt")])
def test_lingua_pt_ou_en_aceite(ped: Pedidos, detetada: str, esperada: str) -> None:
    """RF-PON-03, §8.3.8."""
    gravar(ped)
    ped.fim(AudioFim(1))
    r = enviados(ped.concluir(1, Transcricao("Olá", detetada)))
    assert r == [{"tipo": "transcricao", "pedido": 1, "texto": "Olá", "lingua": esperada}]


@pytest.mark.parametrize("detetada", ["tr", "zh", "ru", "es", "", "ZH", "x\n[falso]"])
def test_lingua_fora_de_pt_en_pede_segunda_passagem(ped: Pedidos, detetada: str) -> None:
    """RF-PON-03, §8.3.8: língua fora de pt/en -> RepetirSTT em pt, sem mensagem
    nem o texto no log; o pedido continua ativo."""
    gravar(ped)
    ped.fim(AudioFim(1))
    acoes = ped.concluir(1, Transcricao("我不知道", detetada))
    assert enviados(acoes) == []
    assert [a for a in acoes if isinstance(a, RepetirSTT)] == [RepetirSTT(1, "pt")]
    assert ped.fase is Fase.A_TRANSCREVER and ped.ativo == 1
    registos = " ".join(a.mensagem for a in acoes if isinstance(a, Registar))
    assert "fora de pt/en; segunda passagem em pt" in registos
    assert "我" not in registos and "\n" not in registos


def test_segunda_passagem_responde_com_a_lingua_forcada(ped: Pedidos) -> None:
    """§8.3.8: "olá" detetado como tr -> 2.ª passagem em pt -> transcricao lingua=pt."""
    gravar(ped)
    ped.fim(AudioFim(1))
    ped.concluir(1, Transcricao("Ola.", "tr"))
    for devolvida in ("pt", ""):  # o motor pode devolver a língua forçada ou nenhuma
        if devolvida == "":
            gravar(ped, 2)
            ped.fim(AudioFim(2))
            ped.concluir(2, Transcricao("Ola.", "tr"))
        n = 1 if devolvida == "pt" else 2
        r = enviados(ped.concluir(n, Transcricao(" Olá. ", devolvida), forcada="pt"))
        assert r == [{"tipo": "transcricao", "pedido": n, "texto": "Olá.", "lingua": "pt"}]
        assert ped.fase is Fase.LIVRE


@pytest.mark.parametrize("texto", ["", "[BLANK_AUDIO]", " (música) "])
def test_segunda_passagem_vazia_da_nao_percebi(ped: Pedidos, texto: str) -> None:
    """§8.3.8 + regra 7: segunda transcrição vazia depois de limpa."""
    gravar(ped)
    ped.fim(AudioFim(1))
    ped.concluir(1, Transcricao("Ola.", "tr"))
    acoes = ped.concluir(1, Transcricao(texto, "pt"), forcada="pt")
    assert enviados(acoes) == [
        {"tipo": "erro", "codigo": "nao_percebi", "mensagem": "sem fala reconhecida", "pedido": 1}]
    assert not any(isinstance(a, RepetirSTT) for a in acoes)
    assert ped.fase is Fase.LIVRE


def test_segunda_passagem_com_outra_lingua_da_nao_percebi(ped: Pedidos) -> None:
    """Se o motor devolver uma língua diferente da forçada: nao_percebi, sem terceira passagem."""
    gravar(ped)
    ped.fim(AudioFim(1))
    ped.concluir(1, Transcricao("Ola.", "tr"))
    acoes = ped.concluir(1, Transcricao("Ola.", "tr"), forcada="pt")
    assert enviados(acoes) == [
        {"tipo": "erro", "codigo": "nao_percebi", "mensagem": "língua não suportada", "pedido": 1}]
    assert not any(isinstance(a, RepetirSTT) for a in acoes)
    assert ped.fase is Fase.LIVRE


def test_primeira_passagem_vazia_nao_repete(ped: Pedidos) -> None:
    """Regra 7: texto vazio dá nao_percebi logo, mesmo com língua fora de pt/en."""
    gravar(ped)
    ped.fim(AudioFim(1))
    acoes = ped.concluir(1, Transcricao("[BLANK_AUDIO]", "tr"))
    assert [x["codigo"] for x in enviados(acoes)] == ["nao_percebi"]
    assert not any(isinstance(a, RepetirSTT) for a in acoes)


def test_lingua_alternativa_en(relogio: Relogio) -> None:
    ped = Pedidos(relogio=relogio, lingua_alternativa="en")
    gravar(ped)
    ped.fim(AudioFim(1))
    assert RepetirSTT(1, "en") in ped.concluir(1, Transcricao("x", "de"))
    r = enviados(ped.concluir(1, Transcricao("Hi", "en"), forcada="en"))
    assert r == [{"tipo": "transcricao", "pedido": 1, "texto": "Hi", "lingua": "en"}]


def test_lingua_alternativa_invalida(relogio: Relogio) -> None:
    with pytest.raises(ValueError):
        Pedidos(relogio=relogio, lingua_alternativa="tr")  # type: ignore[arg-type]


@pytest.mark.parametrize("acao", ["cancelar", "fechar"])
def test_cancelar_durante_a_segunda_passagem(ped: Pedidos, acao: str) -> None:
    """RF-ERR-03: o pedido continua em A_TRANSCREVER, por isso o cancelamento mata o STT;
    o resultado tardio é ignorado (nenhuma mensagem terminal)."""
    gravar(ped)
    ped.fim(AudioFim(1))
    ped.concluir(1, Transcricao("Ola.", "tr"))
    acoes = ped.cancelar(AudioCancelar(1)) if acao == "cancelar" else ped.fechar()
    assert CancelarSTT(1) in acoes and enviados(acoes) == []
    assert ped.concluir(1, Transcricao("Olá", "pt"), forcada="pt") == []
    assert ped.falhou(1, "x") == []


def test_falha_na_segunda_passagem_da_stt_falhou(ped: Pedidos) -> None:
    gravar(ped)
    ped.fim(AudioFim(1))
    ped.concluir(1, Transcricao("Ola.", "tr"))
    assert [x["codigo"] for x in enviados(ped.falhou(1, "excedeu 120 s"))] == ["stt_falhou"]


def test_transcricao_limitada_a_1024_bytes() -> None:
    texto = normalizar_transcricao("é" * 600)  # 1200 bytes
    assert len(texto.encode()) <= 1024 and texto == "é" * 512
    assert normalizar_transcricao("a\nb\x07c") == "a b c"


# ------------------------------------------------------------- limites ---

def test_limite_minimo(ped: Pedidos) -> None:
    """RF-DIS-05: menos de 16 000 bytes -> audio_curto; 16 000 aceite."""
    ped.inicio(inicio(1))
    ped.bloco(b"\x00" * 3200 * 4 + b"\x00" * 3198)  # não importa o tamanho do frame aqui
    assert ped.bytes_recebidos == 15_998
    r = enviados(ped.fim(AudioFim(1)))
    assert [(x["codigo"], x["pedido"]) for x in r] == [("audio_curto", 1)]
    assert ped.fase is Fase.LIVRE

    ped.inicio(inicio(2))
    ped.bloco(b"\x00" * 16_000)
    assert enviados(ped.fim(AudioFim(2)))[0]["tipo"] == "estado"


def test_limite_minimo_com_15999_bytes_impar_da_audio_invalido(ped: Pedidos) -> None:
    ped.inicio(inicio(1))
    assert enviados(ped.bloco(b"\x00" * 15_999))[0]["codigo"] == "audio_invalido"


def test_limite_maximo(ped: Pedidos) -> None:
    """RF-DIS-04: até 976 000 bytes aceite; acima, audio_longo e o resto ignorado."""
    ped.inicio(inicio(1))
    for _ in range(305):
        assert ped.bloco(BLOCO) == []
    assert ped.bytes_recebidos == 976_000
    acoes = ped.bloco(b"\x00\x00")
    assert [(x["codigo"], x["pedido"]) for x in enviados(acoes)] == [("audio_longo", 1)]
    assert ped.fase is Fase.LIVRE and ped.bytes_recebidos == 0
    # Binários seguintes e o audio_fim deste pedido: ignorados, sem resposta.
    assert enviados(ped.bloco(BLOCO)) == [] and enviados(ped.bloco(BLOCO)) == []
    assert enviados(ped.fim(AudioFim(1, "maximo"))) == []
    # O próximo pedido funciona.
    gravar(ped, 2)
    assert enviados(ped.fim(AudioFim(2)))[0]["tipo"] == "estado"


def test_exatamente_976000_bytes_e_aceite(ped: Pedidos) -> None:
    ped.inicio(inicio(1))
    for _ in range(305):
        ped.bloco(BLOCO)
    acoes = ped.fim(AudioFim(1, "maximo"))
    assert [a.pcm for a in acoes if isinstance(a, Transcrever)][0] == BLOCO * 305


# ------------------------------------------------------------- ocupado ---

def test_ocupado_durante_gravacao_e_transcricao(ped: Pedidos) -> None:
    audio = gravar(ped, 7)
    r = enviados(ped.inicio(inicio(8, id=3)))
    assert r == [{"tipo": "erro", "codigo": "ocupado", "mensagem": "outro pedido ativo", "pedido": 8, "id": 3}]
    assert ped.ativo == 7 and ped.bytes_recebidos == len(audio)  # o ativo continua
    ped.bloco(BLOCO)
    acoes = ped.fim(AudioFim(7))
    assert [a.pcm for a in acoes if isinstance(a, Transcrever)] == [audio + BLOCO]
    assert enviados(ped.inicio(inicio(9)))[0]["codigo"] == "ocupado"
    assert enviados(ped.concluir(7, Transcricao("ok", "pt")))[0]["tipo"] == "transcricao"
    assert enviados(ped.inicio(inicio(10))) == []


# ------------------------------------------------------ pedido_invalido ---

def test_fim_ou_cancelar_com_pedido_errado(ped: Pedidos) -> None:
    gravar(ped, 4)
    for acoes in (ped.fim(AudioFim(5)), ped.cancelar(AudioCancelar(6))):
        r = enviados(acoes)
        assert len(r) == 1 and r[0]["codigo"] == "pedido_invalido" and r[0]["pedido"] in (5, 6)
    assert ped.ativo == 4 and ped.fase is Fase.A_GRAVAR  # sem efeito


def test_fim_sem_pedido_ativo(ped: Pedidos) -> None:
    assert enviados(ped.fim(AudioFim(1)))[0]["codigo"] == "pedido_invalido"
    assert enviados(ped.cancelar(AudioCancelar(1)))[0]["codigo"] == "pedido_invalido"


def test_fim_repetido_durante_transcricao(ped: Pedidos) -> None:
    gravar(ped)
    ped.fim(AudioFim(1))
    assert enviados(ped.fim(AudioFim(1)))[0]["codigo"] == "pedido_invalido"
    assert ped.fase is Fase.A_TRANSCREVER


# ------------------------------------------------------- audio_invalido ---

@pytest.mark.parametrize("extra", [{"taxa": 8000}, {"canais": 2}, {"formato": "opus"}, {"taxa": None}])
def test_inicio_com_formato_errado(ped: Pedidos, extra: dict[str, Any]) -> None:
    r = enviados(ped.inicio(inicio(3, **extra)))
    assert [(x["codigo"], x["pedido"]) for x in r] == [("audio_invalido", 3)]
    assert ped.fase is Fase.LIVRE  # o pedido não começa


@pytest.mark.parametrize("bloco", [b"\x00", b"\x00" * 3201, b""])
def test_bloco_impar_ou_vazio_descarta(ped: Pedidos, bloco: bytes) -> None:
    gravar(ped, 2, 3)
    r = enviados(ped.bloco(bloco))
    assert [(x["codigo"], x["pedido"]) for x in r] == [("audio_invalido", 2)]
    assert ped.fase is Fase.LIVRE and ped.bytes_recebidos == 0


# ------------------------------------------------------ fora de pedido ---

def test_binario_fora_de_pedido_descartado_com_um_registo(ped: Pedidos) -> None:
    primeira = ped.bloco(BLOCO)
    assert enviados(primeira) == [] and len([a for a in primeira if isinstance(a, Registar)]) == 1
    assert ped.bloco(BLOCO) == [] and ped.bloco(BLOCO) == []  # mesma sequência: sem novo registo
    gravar(ped)
    ped.fim(AudioFim(1))
    # Durante a transcrição também não é um pedido em gravação.
    assert enviados(ped.bloco(BLOCO)) == [] and ped.fase is Fase.A_TRANSCREVER
    assert ped.bloco(BLOCO) == []


# ------------------------------------------------------------- tempos ---

def test_tempo_esgotado_sem_blocos(ped: Pedidos, relogio: Relogio) -> None:
    """RF-ERR-03, §8.3.9: 5 s sem blocos nem audio_fim."""
    ped.inicio(inicio(1))
    assert ped.prazo() == 1005.0
    relogio.t += 3
    ped.bloco(BLOCO)  # adia o prazo
    assert ped.prazo() == 1008.0
    relogio.t += 4.9
    assert ped.verificar_tempo() == []
    relogio.t += 0.1
    r = enviados(ped.verificar_tempo())
    assert [(x["codigo"], x["pedido"]) for x in r] == [("tempo_esgotado", 1)]
    assert ped.fase is Fase.LIVRE and ped.prazo() is None


def test_sem_prazo_fora_da_gravacao(ped: Pedidos, relogio: Relogio) -> None:
    assert ped.prazo() is None
    gravar(ped)
    ped.fim(AudioFim(1))
    relogio.t += 1000
    assert ped.prazo() is None and ped.verificar_tempo() == []


def test_tempo_sem_blocos_configuravel(relogio: Relogio) -> None:
    ped = Pedidos(relogio=relogio, tempo_sem_blocos=0.2)
    ped.inicio(inicio(1))
    relogio.t += 0.2
    assert enviados(ped.verificar_tempo())[0]["codigo"] == "tempo_esgotado"


# -------------------------------------------------- falha e cancelamento ---

def test_stt_falhou(ped: Pedidos) -> None:
    gravar(ped)
    ped.fim(AudioFim(1))
    r = enviados(ped.falhou(1, "binário em falta"))
    assert r == [{"tipo": "erro", "codigo": "stt_falhou", "mensagem": "a transcrição falhou", "pedido": 1}]
    assert "binário" not in json.dumps(r)  # pormenores só no log


def test_cancelar_durante_gravacao_sem_resposta(ped: Pedidos) -> None:
    gravar(ped, 3)
    acoes = ped.cancelar(AudioCancelar(3))
    assert enviados(acoes) == [] and not any(isinstance(a, CancelarSTT) for a in acoes)
    assert ped.fase is Fase.LIVRE


def test_cancelar_durante_transcricao_cancela_stt(ped: Pedidos) -> None:
    gravar(ped, 3)
    ped.fim(AudioFim(3))
    acoes = ped.cancelar(AudioCancelar(3))
    assert enviados(acoes) == [] and CancelarSTT(3) in acoes
    # Um resultado que chegue depois é ignorado.
    assert ped.concluir(3, Transcricao("tarde", "pt")) == [] and ped.falhou(3, "x") == []


def test_resultado_de_pedido_antigo_nao_afeta_o_novo(ped: Pedidos) -> None:
    gravar(ped, 1)
    ped.fim(AudioFim(1))
    ped.cancelar(AudioCancelar(1))
    gravar(ped, 2)
    assert ped.concluir(1, Transcricao("velho", "pt")) == []
    assert ped.ativo == 2 and ped.fase is Fase.A_GRAVAR


@pytest.mark.parametrize("transcrever", [False, True])
def test_fechar_descarta_sem_mensagens(ped: Pedidos, transcrever: bool) -> None:
    """RF-ERR-03, §8.3.11."""
    gravar(ped, 5)
    if transcrever:
        ped.fim(AudioFim(5))
    acoes = ped.fechar()
    assert enviados(acoes) == []
    assert (CancelarSTT(5) in acoes) is transcrever
    assert ped.fase is Fase.LIVRE and ped.bytes_recebidos == 0
    assert ped.fechar() == []


def test_um_terminal_por_inicio(ped: Pedidos, relogio: Relogio) -> None:
    """§8.3.6: cada audio_inicio tem exatamente uma mensagem terminal com o seu pedido."""
    terminais: dict[int, int] = {}

    def contar(acoes: list[Acao]) -> None:
        for m in enviados(acoes):
            if m["tipo"] == "transcricao" or (m["tipo"] == "erro" and m["codigo"] != "pedido_invalido"):
                terminais[m["pedido"]] = terminais.get(m["pedido"], 0) + 1

    contar(ped.inicio(inicio(1)))
    contar(ped.bloco(BLOCO * 5))
    contar(ped.inicio(inicio(2)))  # ocupado
    contar(ped.fim(AudioFim(1)))
    contar(ped.concluir(1, Transcricao("olá", "pt")))
    contar(ped.inicio(inicio(3, taxa=8000)))  # audio_invalido
    contar(ped.inicio(inicio(4)))
    contar(ped.fim(AudioFim(4)))  # audio_curto
    contar(ped.inicio(inicio(5)))
    relogio.t += 10
    contar(ped.verificar_tempo())  # tempo_esgotado
    contar(ped.inicio(inicio(6)))
    contar(ped.bloco(BLOCO * 5))
    contar(ped.fim(AudioFim(6)))
    contar(ped.falhou(6, "x"))  # stt_falhou
    assert terminais == {1: 1, 2: 1, 3: 1, 4: 1, 5: 1, 6: 1}
    assert p.AUDIO_MIN_BYTES == 16_000


def test_inicio_com_o_numero_do_ativo_da_pedido_invalido(ped: Pedidos) -> None:
    """§8.3.6: `ocupado` seria uma segunda mensagem terminal para o mesmo pedido."""
    audio = gravar(ped, 7)
    r = enviados(ped.inicio(inicio(7, id=2)))
    assert [(x["codigo"], x["pedido"], x["id"]) for x in r] == [("pedido_invalido", 7, 2)]
    assert ped.ativo == 7 and ped.bytes_recebidos == len(audio) and ped.fase is Fase.A_GRAVAR
    ped.fim(AudioFim(7))
    assert enviados(ped.inicio(inicio(7)))[0]["codigo"] == "pedido_invalido"  # também a transcrever
    assert ped.fase is Fase.A_TRANSCREVER


@pytest.mark.parametrize("texto", ["ol\ud800á", "\udfff", "a\udc80" * 600])
def test_normalizar_transcricao_com_surrogate_isolado(texto: str) -> None:
    r = normalizar_transcricao(texto)
    r.encode("utf-8")  # não levanta
    assert len(r.encode()) <= 1024
    assert p.msg_transcricao(1, r, "pt").encode("utf-8")


# -------------------------------------- filtro de energia (RF-PON-05, §8.3.7) ---

import array  # noqa: E402
import sys  # noqa: E402

from ponte.audio import AMOSTRAS_BLOCO, Energia, analisar_energia  # noqa: E402


def _pcm_blocos(*rms: int) -> bytes:
    """Um bloco de 100 ms de onda quadrada ±r (RMS = r) por valor."""
    a = array.array("h", [v for r in rms for v in [r, -r] * (AMOSTRAS_BLOCO // 2)])
    if sys.byteorder == "big":
        a.byteswap()
    return a.tobytes()


def _energia(*rms: int, blocos_minimos: int = 3) -> Energia:
    return analisar_energia(_pcm_blocos(*rms), blocos_minimos)


def _filtrar(e: Energia, relogio: Relogio, energia_minima: float = 1500,
             blocos_minimos: int = 3) -> tuple[Pedidos, bool, list[Acao]]:
    ped = Pedidos(relogio=relogio, energia_minima=energia_minima, blocos_minimos=blocos_minimos)
    gravar(ped)
    ped.fim(AudioFim(1))
    chamar, acoes = ped.filtrar_energia(1, e)
    return ped, chamar, acoes


def _diag(acoes: list[Acao]) -> str:
    (reg,) = [a for a in acoes if isinstance(a, Registar)]
    return reg.mensagem


def test_omissoes_do_filtro() -> None:
    ped = Pedidos()
    assert ped.blocos_minimos == 3 and ped._energia_minima == 1500


def test_silencio_real_com_cliques_da_nao_percebi(relogio: Relogio) -> None:
    """Medido na placa: ruído 510-750 por bloco, cliques ~3200-3900 no
    primeiro e no último bloco. 3 s, sem fala: sem STT."""
    e = _energia(3900, *[510, 750, 600, 680] * 7, 3200)
    ped, chamar, acoes = _filtrar(e, relogio)
    assert not chamar
    assert enviados(acoes) == [
        {"tipo": "erro", "codigo": "nao_percebi", "mensagem": "sem fala reconhecida", "pedido": 1}]
    assert ped.fase is Fase.LIVRE and ped.ativo is None
    assert _diag(acoes).startswith(
        "pedido 1: energia decisao=filtrado_energia limiar=1500 blocos_minimos=3 blocos_acima=0/24 rms_total=")
    # O resultado de um STT tardio já não produz outra mensagem terminal.
    assert ped.concluir(1, Transcricao("you", "en")) == []


def test_palavra_curta_num_pedido_longo_segue_para_o_stt(relogio: Relogio) -> None:
    """0,4 s de fala (~3000) a meio de 3 s de ruído 600: o RMS médio seria
    baixo, mas há 4 blocos acima do limiar."""
    e = _energia(3500, *[600] * 12, *[3000] * 4, *[600] * 12, 3500)
    ped, chamar, acoes = _filtrar(e, relogio)
    assert chamar and enviados(acoes) == []
    assert e.rms_util < 1500
    assert "decisao=enviado_stt limiar=1500 blocos_minimos=3 blocos_acima=4/24 " in _diag(acoes)
    assert ped.fase is Fase.A_TRANSCREVER
    assert enviados(ped.concluir(1, Transcricao("Olá", "pt")))[0]["tipo"] == "transcricao"


def test_dois_blocos_acima_nao_chegam(relogio: Relogio) -> None:
    e = _energia(3500, *[600] * 12, 3000, 3000, *[600] * 14, 3500)
    _, chamar, acoes = _filtrar(e, relogio)
    assert not chamar and "blocos_acima=2/24 " in _diag(acoes)


def test_tres_blocos_no_limiar_chegam(relogio: Relogio) -> None:
    e = _energia(*[600] * 5, 1500, 1500, 1500, *[600] * 5)
    _, chamar, acoes = _filtrar(e, relogio)
    assert chamar and "blocos_acima=3/7 " in _diag(acoes)


def test_cliques_nas_pontas_nao_contam(relogio: Relogio) -> None:
    """3 blocos fortes, mas todos nas pontas de 300 ms."""
    e = _energia(3900, 3900, 600, *[600] * 10, 600, 3200, 3200)
    _, chamar, _ = _filtrar(e, relogio)
    assert not chamar


@pytest.mark.parametrize(("blocos", "esperado"), [
    ((3500, 600, 3000, 600, 3500), True),    # cliques + 1 bloco de fala = 3
    ((3500, 600, 600, 600, 3500), False),    # só os cliques = 2
    ((600, 3000, 3000, 3000, 600), True),
])
def test_pedido_curto_de_meio_segundo_usa_todos_os_blocos(
    relogio: Relogio, blocos: tuple[int, ...], esperado: bool,
) -> None:
    _, chamar, acoes = _filtrar(_energia(*blocos), relogio)
    assert chamar is esperado and "/5 " in _diag(acoes)


def test_blocos_minimos_configuravel(relogio: Relogio) -> None:
    rms = (600, 600, 600, 600, 3000, 600, 600, 600, 600)
    assert _filtrar(_energia(*rms, blocos_minimos=1), relogio, blocos_minimos=1)[1]
    assert not _filtrar(_energia(*rms), relogio)[1]


@pytest.mark.parametrize("pcm", [b"\x00\x00" * 8000, b"\x00\x00" * 1000, b""], ids=["zeros", "parcial", "vazio"])
def test_limiar_zero_nunca_filtra(relogio: Relogio, pcm: bytes) -> None:
    _, chamar, acoes = _filtrar(analisar_energia(pcm), relogio, energia_minima=0, blocos_minimos=50)
    assert chamar and "decisao=enviado_stt limiar=0 " in _diag(acoes)


def test_filtro_de_pedido_cancelado_nao_faz_nada(ped: Pedidos) -> None:
    gravar(ped)
    ped.fim(AudioFim(1))
    ped.cancelar(AudioCancelar(1))
    assert ped.filtrar_energia(1, _energia(*[0] * 10)) == (False, [])


def test_diagnostico_sem_audio_nem_texto(ped: Pedidos) -> None:
    audio = gravar(ped)
    ped.fim(AudioFim(1))
    _, acoes = ped.filtrar_energia(1, analisar_energia(audio))
    texto = " ".join(a.mensagem for a in acoes if isinstance(a, Registar))
    assert "b'" not in texto and "\\x" not in texto and audio[:32].hex() not in texto
