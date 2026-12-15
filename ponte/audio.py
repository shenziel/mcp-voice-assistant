"""Validação e escrita de ficheiros WAV e análise de energia do PCM
(RF-PON-02, RF-DIS-03, RF-PON-05)."""

from __future__ import annotations

import array
import math
import sys
import wave
from dataclasses import dataclass
from pathlib import Path

TAXA_ENTRADA = 16_000
CANAIS_ENTRADA = 1
BYTES_AMOSTRA_ENTRADA = 2


class ErroAudio(Exception):
    """Ficheiro de áudio ausente, ilegível ou num formato não suportado."""


def validar_wav_entrada(caminho: Path) -> float:
    """Confirma que ``caminho`` é WAV PCM 16 kHz, mono, 16 bits; devolve a duração em segundos."""
    if not caminho.is_file():
        raise ErroAudio(f"ficheiro de áudio não encontrado: {caminho}")
    try:
        with wave.open(str(caminho), "rb") as w:
            taxa, canais, largura, n = w.getframerate(), w.getnchannels(), w.getsampwidth(), w.getnframes()
    except (wave.Error, EOFError) as e:
        raise ErroAudio(f"{caminho} não é um WAV PCM válido: {e}") from e
    erros = []
    if taxa != TAXA_ENTRADA:
        erros.append(f"taxa {taxa} Hz (esperado {TAXA_ENTRADA} Hz)")
    if canais != CANAIS_ENTRADA:
        erros.append(f"{canais} canais (esperado mono)")
    if largura != BYTES_AMOSTRA_ENTRADA:
        erros.append(f"{largura * 8} bits (esperado 16 bits)")
    if erros:
        raise ErroAudio(
            f"formato de áudio não suportado em {caminho}: {', '.join(erros)}. "
            "Converte com: ffmpeg -i entrada -ar 16000 -ac 1 -c:a pcm_s16le saida.wav"
        )
    return n / taxa


def wav_valido(caminho: Path) -> bool:
    """Indica se ``caminho`` é um WAV legível com pelo menos uma amostra."""
    try:
        with wave.open(str(caminho), "rb") as w:
            return w.getnframes() > 0
    except (OSError, wave.Error, EOFError):
        return False


def escrever_silencio(destino: Path, segundos: float = 0.2, taxa: int = TAXA_ENTRADA) -> None:
    """Escreve um WAV mono 16 bits em silêncio (usado pelo motor TTS falso e nos testes)."""
    n = max(1, int(segundos * taxa))
    with wave.open(str(destino), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(taxa)
        w.writeframes(b"\x00\x00" * n)


def escrever_wav_pcm(
    pcm: bytes, destino: Path, taxa: int = TAXA_ENTRADA, canais: int = CANAIS_ENTRADA,
) -> None:
    """Escreve ``pcm`` (s16le, sem cabeçalho) num WAV de 16 bits (RF-PON-02).

    Os bytes ficam no WAV tal como chegaram, pela mesma ordem. ``pcm`` tem de
    ter um número inteiro de amostras (múltiplo de 2 x canais bytes).
    """
    if len(pcm) % (BYTES_AMOSTRA_ENTRADA * canais):
        raise ErroAudio(f"{len(pcm)} bytes não são um número inteiro de amostras de 16 bits")
    with wave.open(str(destino), "wb") as w:
        w.setnchannels(canais)
        w.setsampwidth(BYTES_AMOSTRA_ENTRADA)
        w.setframerate(taxa)
        w.writeframes(pcm)


# ------------------------------------------------- energia (RF-PON-05) ---

# Blocos de 100 ms (PROTOCOLO §8.3, regra 7).
AMOSTRAS_BLOCO = 1_600
# Blocos ignorados em cada ponta: os primeiros e os últimos 300 ms (cliques do
# botão ao carregar e ao largar).
BLOCOS_PONTA = 3
# Mínimo de blocos com fala por omissão (``[stt].blocos_minimos``).
BLOCOS_MINIMOS_POR_OMISSAO = 3
# |v| a partir do qual uma amostra conta como saturada.
LIMIAR_SATURACAO = 32_000


@dataclass(frozen=True)
class Energia:
    """Medidas de energia de um pedido, só números (nunca o áudio).

    ``rms_blocos`` tem o RMS de cada bloco de 100 ms, incluindo um último
    bloco parcial (só para diagnóstico). O filtro usa apenas os blocos
    completos ``rms_blocos[inicio:fim]`` (os "considerados"): sem os 3
    primeiros e os 3 últimos blocos completos, ou todos os blocos completos se
    assim sobrarem menos do que ``blocos_minimos``. O bloco parcial final
    nunca conta: está sempre dentro dos últimos 300 ms e o seu RMS, com
    menos amostras, não é comparável. ``rms_util``, ``pico_util`` e
    ``saturadas_util_pct`` são medidos nas amostras dos blocos considerados.
    As percentagens de saturação estão entre 0 e 100.
    """

    amostras: int
    rms_total: int
    rms_util: int
    pico: int
    pico_util: int
    saturadas_pct: float
    saturadas_util_pct: float
    rms_blocos: tuple[int, ...]
    inicio: int = 0
    fim: int = 0

    @property
    def considerados(self) -> tuple[int, ...]:
        """RMS dos blocos que contam para o filtro."""
        return self.rms_blocos[self.inicio:self.fim]

    def blocos_acima(self, limiar: float) -> int:
        """Número de blocos considerados com RMS ≥ ``limiar``."""
        return sum(1 for v in self.considerados if v >= limiar)

    def resumo(self) -> str:
        """Linha compacta para o log: só números."""
        blocos = ",".join(str(v) for v in self.rms_blocos)
        return (
            f"rms_total={self.rms_total} rms_util={self.rms_util} "
            f"pico={self.pico} pico_util={self.pico_util} "
            f"saturadas={self.saturadas_pct:.2f}% saturadas_util={self.saturadas_util_pct:.2f}% "
            f"amostras={self.amostras} rms_100ms=[{blocos}]"
        )


def _rms(soma_quadrados: int, n: int) -> int:
    return round(math.sqrt(soma_quadrados / n)) if n else 0


def _saturadas(a: array.array[int]) -> int:
    n = 0
    if max(a) >= LIMIAR_SATURACAO:
        n += sum(map(LIMIAR_SATURACAO.__le__, a))
    if min(a) <= -LIMIAR_SATURACAO:
        n += sum(map((-LIMIAR_SATURACAO).__ge__, a))
    return n


def blocos_considerados(completos: int, blocos_minimos: int, ponta: int = BLOCOS_PONTA) -> tuple[int, int]:
    """Intervalo ``[inicio, fim)`` dos blocos completos que contam para o filtro.

    Sem as ``ponta`` primeiros e últimos; se assim sobrarem menos do que
    ``blocos_minimos``, todos (PROTOCOLO §8.3, regra 7).
    """
    if completos - 2 * ponta >= blocos_minimos:
        return ponta, completos - ponta
    return 0, completos


def analisar_energia(
    pcm: bytes,
    blocos_minimos: int = BLOCOS_MINIMOS_POR_OMISSAO,
    bloco: int = AMOSTRAS_BLOCO,
    ponta: int = BLOCOS_PONTA,
) -> Energia:
    """Mede a energia de ``pcm`` (s16le, mono, sem cabeçalho) (RF-PON-05).

    Função pura, só com a biblioteca padrão: ~0,1 s no pior caso para 30 s
    de áudio (960 000 bytes), por isso o servidor chama-a com
    ``asyncio.to_thread``. ``pcm`` tem de ter um número par de bytes.
    """
    if len(pcm) % BYTES_AMOSTRA_ENTRADA:
        raise ErroAudio(f"{len(pcm)} bytes não são um número inteiro de amostras de 16 bits")
    a = array.array("h")
    a.frombytes(pcm)
    if sys.byteorder == "big":
        a.byteswap()
    n = len(a)
    if n == 0:
        return Energia(0, 0, 0, 0, 0, 0.0, 0.0, ())

    blocos: list[int] = []
    somas: list[int] = []
    saturadas: list[int] = []
    for i in range(0, n, bloco):
        b = a[i:i + bloco]
        s = math.sumprod(b, b)
        somas.append(s)
        blocos.append(_rms(s, len(b)))
        saturadas.append(_saturadas(b))

    inicio, fim = blocos_considerados(n // bloco, blocos_minimos, ponta)
    total = sum(somas)
    sat_total = sum(saturadas)
    pico = max(max(a), -min(a))
    if fim > inicio:
        util = a[inicio * bloco:fim * bloco]
        soma_util = sum(somas[inicio:fim])
        n_util = len(util)
        pico_util = max(max(util), -min(util))
        sat_util = sum(saturadas[inicio:fim])
    else:  # nem um bloco completo
        soma_util, n_util, pico_util, sat_util = 0, 0, 0, 0
    return Energia(
        amostras=n,
        rms_total=_rms(total, n),
        rms_util=_rms(soma_util, n_util),
        pico=pico,
        pico_util=pico_util,
        saturadas_pct=100.0 * sat_total / n,
        saturadas_util_pct=100.0 * sat_util / n_util if n_util else 0.0,
        rms_blocos=tuple(blocos),
        inicio=inicio,
        fim=fim,
    )
