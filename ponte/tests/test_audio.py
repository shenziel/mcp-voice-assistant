"""Validação do WAV de entrada (16 kHz, mono, 16 bits) e análise de energia (RF-PON-05)."""

from pathlib import Path

import pytest

import wave

from ponte.audio import ErroAudio, escrever_silencio, escrever_wav_pcm, validar_wav_entrada, wav_valido
from ponte.tests.conftest import escrever_wav


def test_wav_valido(tmp_path: Path) -> None:
    assert validar_wav_entrada(escrever_wav(tmp_path / "a.wav", segundos=0.5)) == pytest.approx(0.5)


@pytest.mark.parametrize(
    ("kwargs", "mensagem"),
    [
        ({"taxa": 44_100}, "44100 Hz"),
        ({"canais": 2}, "mono"),
        ({"largura": 1}, "8 bits"),
    ],
)
def test_formato_errado(tmp_path: Path, kwargs: dict, mensagem: str) -> None:
    with pytest.raises(ErroAudio, match=mensagem):
        validar_wav_entrada(escrever_wav(tmp_path / "a.wav", **kwargs))


def test_nao_e_wav(tmp_path: Path) -> None:
    p = tmp_path / "a.wav"
    p.write_bytes(b"isto nao e um wav")
    with pytest.raises(ErroAudio, match="não é um WAV"):
        validar_wav_entrada(p)


def test_ficheiro_em_falta(tmp_path: Path) -> None:
    with pytest.raises(ErroAudio, match="não encontrado"):
        validar_wav_entrada(tmp_path / "x.wav")


def test_escrever_silencio(tmp_path: Path) -> None:
    p = tmp_path / "s.wav"
    escrever_silencio(p)
    assert wav_valido(p)
    assert not wav_valido(tmp_path / "nada.wav")


def test_escrever_wav_pcm_guarda_os_bytes_tal_como_vieram(tmp_path: Path) -> None:
    """RF-PON-02, RF-DIS-03: WAV 16 kHz, mono, 16 bits, com exatamente os bytes recebidos."""
    pcm = bytes(range(256)) * 125  # 32 000 bytes = 1 s
    p = tmp_path / "p.wav"
    escrever_wav_pcm(pcm, p)
    assert validar_wav_entrada(p) == pytest.approx(1.0)
    with wave.open(str(p), "rb") as w:
        assert (w.getframerate(), w.getnchannels(), w.getsampwidth()) == (16_000, 1, 2)
        assert w.readframes(w.getnframes()) == pcm


def test_escrever_wav_pcm_recusa_amostra_incompleta(tmp_path: Path) -> None:
    with pytest.raises(ErroAudio, match="amostras"):
        escrever_wav_pcm(b"\x00" * 3, tmp_path / "p.wav")


# ------------------------------------------- energia (RF-PON-05, §8.3.7) ---

import array  # noqa: E402
import math  # noqa: E402
import sys  # noqa: E402
import time  # noqa: E402

from ponte.audio import AMOSTRAS_BLOCO, Energia, analisar_energia, blocos_considerados  # noqa: E402


def _pcm(amostras: list[int]) -> bytes:
    a = array.array("h", amostras)
    if sys.byteorder == "big":
        a.byteswap()
    return a.tobytes()


def _bloco(valor: int) -> list[int]:
    """100 ms de onda quadrada ±valor (RMS = valor)."""
    return [valor, -valor] * (AMOSTRAS_BLOCO // 2)


def _por_blocos(*rms: int) -> bytes:
    return _pcm([v for r in rms for v in _bloco(r)])


def test_energia_de_zeros() -> None:
    e = analisar_energia(b"\x00\x00" * 16000)
    assert (e.rms_total, e.rms_util, e.pico, e.pico_util) == (0, 0, 0, 0)
    assert (e.saturadas_pct, e.saturadas_util_pct) == (0.0, 0.0)
    assert e.rms_blocos == (0,) * 10 and e.amostras == 16000
    assert e.considerados == (0,) * 4 and e.blocos_acima(1) == 0


def test_energia_de_onda_quadrada() -> None:
    e = analisar_energia(_pcm([1000, -1000] * 8000))
    assert (e.rms_total, e.rms_util, e.pico) == (1000, 1000, 1000)
    assert e.rms_blocos == (1000,) * 10


def test_le_little_endian() -> None:
    # 0x0100 = 256 em s16le (não 1).
    assert analisar_energia(b"\x00\x01" * 1600).pico == 256


def test_extremos_negativos() -> None:
    e = analisar_energia(_pcm([-32768] * 1600))
    assert e.pico == 32768 and e.rms_total == 32768 and e.saturadas_pct == 100.0


def test_cliques_nas_duas_pontas_ficam_fora_dos_campos_util() -> None:
    """§8.3.7: os primeiros e os últimos 300 ms não contam (cliques do botão)."""
    clique = _bloco(32752) * 3
    e = analisar_energia(_pcm(clique + _bloco(10) * 6 + clique))
    assert e.rms_util == 10 and e.pico_util == 10 and e.saturadas_util_pct == 0.0
    assert e.rms_total > 10_000 and e.pico == 32752
    assert e.saturadas_pct == pytest.approx(50.0)
    assert (e.inicio, e.fim) == (3, 9) and e.considerados == (10,) * 6


def test_saturacao_limiar_32000() -> None:
    e = analisar_energia(_pcm([31999, 32000, -31999, -32000]))
    assert e.saturadas_pct == 50.0


@pytest.mark.parametrize(("completos", "minimos", "esperado"), [
    (30, 3, (3, 27)),
    (9, 3, (3, 6)),   # sobram exatamente 3: chegam
    (8, 3, (0, 8)),   # sobram 2 < 3: usa todos
    (5, 3, (0, 5)),   # 0,5 s
    (7, 1, (3, 4)),
    (6, 1, (0, 6)),
    (0, 3, (0, 0)),
])
def test_blocos_considerados(completos: int, minimos: int, esperado: tuple[int, int]) -> None:
    assert blocos_considerados(completos, minimos) == esperado


def test_pedido_curto_usa_todos_os_blocos() -> None:
    """0,5 s (5 blocos): sem as pontas não sobra nada, por isso contam todos."""
    e = analisar_energia(_por_blocos(3500, 600, 600, 600, 3500))
    assert e.considerados == (3500, 600, 600, 600, 3500)
    assert e.rms_util == e.rms_total and e.pico_util == e.pico == 3500
    assert e.blocos_acima(1500) == 2


def test_blocos_minimos_maior_alarga_o_fallback() -> None:
    pcm = _por_blocos(*[600] * 10)
    assert len(analisar_energia(pcm, blocos_minimos=4).considerados) == 4
    assert len(analisar_energia(pcm, blocos_minimos=5).considerados) == 10


def test_bloco_final_parcial_nao_conta_no_filtro() -> None:
    """O bloco parcial aparece em rms_100ms, mas não é considerado: está
    sempre dentro dos últimos 300 ms (os 3 últimos blocos completos)."""
    e = analisar_energia(_pcm(_bloco(600) * 9 + _bloco(5000) + [9000, -9000] * 400))
    assert e.rms_blocos == (600,) * 9 + (5000, 9000)
    assert (e.inicio, e.fim) == (3, 7) and e.considerados == (600,) * 4
    # Também fora dos campos _util.
    assert e.pico_util == 600 and e.rms_util == 600


def test_bloco_parcial_nao_conta_nem_no_pedido_curto() -> None:
    e = analisar_energia(_pcm(_bloco(600) * 5 + [9000, -9000] * 400))
    assert e.considerados == (600,) * 5 and e.pico_util == 600


def test_menos_de_um_bloco() -> None:
    e = analisar_energia(_pcm([0] * 800 + [300] * 400))
    assert e.rms_blocos == (173,) and e.considerados == ()
    assert (e.rms_util, e.pico_util, e.saturadas_util_pct) == (0, 0, 0.0)


def test_vazio_e_impar() -> None:
    assert analisar_energia(b"").considerados == ()
    with pytest.raises(ErroAudio):
        analisar_energia(b"\x00")


def test_blocos_acima_inclui_o_limiar() -> None:
    e = Energia(16000, 0, 0, 0, 0, 0.0, 0.0, (1499, 1500, 1501, 0), 0, 4)
    assert e.blocos_acima(1500) == 2 and e.blocos_acima(0) == 4


def test_resumo_so_numeros() -> None:
    e = analisar_energia(_pcm([1000, -1000] * 8000))
    assert e.resumo() == (
        "rms_total=1000 rms_util=1000 pico=1000 pico_util=1000 saturadas=0.00% saturadas_util=0.00% "
        "amostras=16000 rms_100ms=[1000,1000,1000,1000,1000,1000,1000,1000,1000,1000]"
    )


def test_30_segundos_e_rapido() -> None:
    """960 000 bytes com sinal forte em todos os blocos (pior caso da saturação)."""
    pcm = _pcm([round(32767 * math.sin(i / 3)) for i in range(480_000)])
    t = time.perf_counter()
    e = analisar_energia(pcm)
    assert time.perf_counter() - t < 1.0
    assert len(e.rms_blocos) == 300 and e.saturadas_pct > 0
