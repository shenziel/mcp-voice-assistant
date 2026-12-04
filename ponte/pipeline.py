"""Pipeline da Fase 0: WAV -> STT -> opencode -> TTS -> WAV.

- Valida o WAV de entrada (16 kHz, mono, 16 bits).
- Transcrição vazia: responde "Não percebi" sem chamar o opencode (RF-PON-05).
- Pede ao opencode que responda na língua detetada, de forma curta e adequada
  para ouvir (RF-PON-03, RF-PON-06).
- Sintetiza a resposta com uma voz da mesma língua (RF-PON-07).
- Se o opencode não responder no tempo limite, a resposta falada diz que não
  conseguiu responder, na língua detetada (RF-ERR-04).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

from .audio import validar_wav_entrada
from .config import Config, Lingua
from .motores import criar_stt, criar_tts
from .opencode_cliente import ClienteOpencode, ErroOpencode, ErroTempoLimite
from .stt.base import MotorSTT
from .tts.base import MotorTTS

Estado = Literal["ok", "vazio", "tempo_limite", "falha_opencode"]

NAO_PERCEBI = "Não percebi."

MENSAGEM_TEMPO_LIMITE: dict[Lingua, str] = {
    "pt": "Desculpa, não consegui responder a tempo.",
    "en": "Sorry, I couldn't get an answer in time.",
}

MENSAGEM_FALHA: dict[Lingua, str] = {
    "pt": "Desculpa, não consegui responder.",
    "en": "Sorry, I couldn't answer that.",
}

INSTRUCOES: dict[Lingua, str] = {
    "pt": (
        "Responde em português europeu (pt-PT), de forma curta (no máximo duas ou três frases) "
        "e adequada para ser ouvida: sem markdown, listas, tabelas, emojis nem blocos de código."
    ),
    "en": (
        "Answer in English, briefly (two or three sentences at most) and in a way that works "
        "when read aloud: no markdown, lists, tables, emojis or code blocks."
    ),
}

ROTULO_PERGUNTA: dict[Lingua, str] = {"pt": "Pergunta", "en": "Question"}


def construir_prompt(texto: str, lingua: Lingua) -> str:
    """Prompt enviado ao opencode com a instrução de língua e estilo (RF-PON-06)."""
    return f"{INSTRUCOES[lingua]}\n\n{ROTULO_PERGUNTA[lingua]}: {texto}"


class Perguntador(Protocol):
    async def perguntar(self, texto: str, titulo: str = ...) -> str: ...


@dataclass(frozen=True)
class Resultado:
    transcricao: str
    lingua: Lingua
    resposta: str
    estado: Estado
    wav_saida: Path
    erro: str | None = None


class Pipeline:
    def __init__(self, stt: MotorSTT, tts: MotorTTS, opencode: Perguntador) -> None:
        self.stt = stt
        self.tts = tts
        self.opencode = opencode

    @classmethod
    def de_config(cls, config: Config) -> Pipeline:
        """Cria os motores indicados na configuração (RF-PON-10)."""
        return cls(criar_stt(config), criar_tts(config), ClienteOpencode(config.opencode))

    async def processar(self, wav_entrada: Path, wav_saida: Path) -> Resultado:
        validar_wav_entrada(wav_entrada)
        t = await self.stt.transcrever(wav_entrada)
        texto = t.texto.strip()

        if not texto:  # RF-PON-05
            await self.tts.sintetizar(NAO_PERCEBI, "pt", wav_saida)
            return Resultado("", t.lingua, NAO_PERCEBI, "vazio", wav_saida)

        estado: Estado = "ok"
        erro: str | None = None
        try:
            resposta = await self.opencode.perguntar(construir_prompt(texto, t.lingua))
        except ErroTempoLimite as e:  # RF-ERR-04
            resposta, estado, erro = MENSAGEM_TEMPO_LIMITE[t.lingua], "tempo_limite", str(e)
        except ErroOpencode as e:
            resposta, estado, erro = MENSAGEM_FALHA[t.lingua], "falha_opencode", str(e)

        await self.tts.sintetizar(resposta, t.lingua, wav_saida)  # RF-PON-07
        return Resultado(texto, t.lingua, resposta, estado, wav_saida, erro)


async def processar(
    wav_entrada: Path, wav_saida: Path, config: Config
) -> Resultado:
    """Atalho: cria a pipeline a partir da configuração e processa um WAV."""
    return await Pipeline.de_config(config).processar(wav_entrada, wav_saida)
