"""Conversas por dispositivo, sem rede (docs/PROTOCOLO.md v3 §9.1).

Requisitos: RF-CON-01, RF-CON-02, RF-CON-03. Relógio injetado.
"""

from __future__ import annotations

import inspect

import pytest

from ponte import conversas as modulo
from ponte.conversas import Conversas, formatar_pergunta


class Relogio:
    def __init__(self) -> None:
        self.t = 5000.0

    def __call__(self) -> float:
        return self.t


@pytest.fixture
def relogio() -> Relogio:
    return Relogio()


@pytest.fixture
def conv(relogio: Relogio) -> Conversas:
    return Conversas(tempo_limite=300, relogio=relogio)


def pedido_completo(conv: Conversas, dispositivo: str = "m5s3-a1b2c3", sessao: str = "ses_1") -> str:
    """Um pedido que chega ao opencode; devolve a sessão usada."""
    c = conv.abrir(dispositivo)
    if c.sessao is None:
        c.sessao = sessao
    usada = c.sessao
    conv.fechar(c)
    return usada


def test_reutiliza_a_sessao_entre_pedidos(conv: Conversas, relogio: Relogio) -> None:
    """RF-CON-01."""
    assert pedido_completo(conv, sessao="ses_1") == "ses_1"
    relogio.t += 100
    assert pedido_completo(conv, sessao="ses_2") == "ses_1"


def test_expira_aos_300s_e_nao_aos_299s(conv: Conversas, relogio: Relogio) -> None:
    """RF-CON-02: conta desde a mensagem terminal do último pedido."""
    pedido_completo(conv, sessao="ses_1")
    relogio.t += 299
    assert conv.atual("m5s3-a1b2c3") is not None
    assert pedido_completo(conv, sessao="ses_2") == "ses_1"  # ainda válida aos 299 s
    relogio.t += 300
    assert conv.atual("m5s3-a1b2c3") is None
    assert pedido_completo(conv, sessao="ses_3") == "ses_3"  # nova, sem aviso


def test_tempo_conta_a_partir_da_mensagem_terminal(conv: Conversas, relogio: Relogio) -> None:
    c = conv.abrir("d")
    c.sessao = "ses_1"
    relogio.t += 50  # o opencode demorou 50 s
    conv.fechar(c)
    relogio.t += 299
    assert conv.atual("d") is not None
    relogio.t += 1
    assert conv.atual("d") is None


def test_pedido_em_curso_nunca_expira(conv: Conversas, relogio: Relogio) -> None:
    pedido_completo(conv, "d", "ses_1")
    relogio.t += 200
    c = conv.abrir("d")
    assert c.sessao == "ses_1"
    relogio.t += 10_000  # muito para lá do limite, ainda em curso
    assert conv.atual("d") is c
    assert conv.limpar() == 0
    conv.fechar(c)
    relogio.t += 299
    assert conv.abrir("d").sessao == "ses_1"


def test_uma_por_dispositivo(conv: Conversas) -> None:
    assert pedido_completo(conv, "a", "ses_a") == "ses_a"
    assert pedido_completo(conv, "b", "ses_b") == "ses_b"
    assert pedido_completo(conv, "a", "x") == "ses_a"
    assert len(conv) == 2


def test_reiniciar_esquece_so_localmente(conv: Conversas) -> None:
    """RF-CON-03: o pedido seguinte começa uma conversa nova."""
    pedido_completo(conv, "d", "ses_1")
    assert conv.reiniciar("d") is True
    assert conv.atual("d") is None
    assert pedido_completo(conv, "d", "ses_2") == "ses_2"
    assert conv.reiniciar("outro") is False  # sem conversa: sem erro


def test_reiniciar_com_pedido_em_curso_noutra_ligacao(conv: Conversas) -> None:
    """Pedido de uma ligação substituída (4005) acaba na conversa esquecida."""
    pedido_completo(conv, "d", "ses_1")
    antiga = conv.abrir("d")
    conv.reiniciar("d")
    conv.fechar(antiga)  # não ressuscita a conversa esquecida
    assert conv.atual("d") is None
    assert pedido_completo(conv, "d", "ses_2") == "ses_2"


def test_pedido_que_nao_chegou_ao_opencode(conv: Conversas, relogio: Relogio) -> None:
    """Criar a sessão falhou: nada a guardar."""
    c = conv.abrir("d")
    conv.fechar(c, chegou=False)
    assert conv.atual("d") is None and len(conv) == 0
    # numa conversa existente, um pedido falhado não adia a expiração
    pedido_completo(conv, "d", "ses_1")
    relogio.t += 200
    c = conv.abrir("d")
    conv.fechar(c, chegou=False)
    relogio.t += 100
    assert conv.atual("d") is None


def test_limpar_esquece_as_expiradas(conv: Conversas, relogio: Relogio) -> None:
    pedido_completo(conv, "a")
    relogio.t += 200
    pedido_completo(conv, "b")
    relogio.t += 100
    assert conv.limpar() == 1
    assert conv.atual("a") is None and conv.atual("b") is not None


def test_tempo_limite_configuravel(relogio: Relogio) -> None:
    conv = Conversas(tempo_limite=10, relogio=relogio)
    pedido_completo(conv, "d")
    relogio.t += 10
    assert conv.atual("d") is None
    with pytest.raises(ValueError):
        Conversas(tempo_limite=0)


def test_nunca_apaga_a_sessao_no_opencode() -> None:
    """Decisão do utilizador (DECISOES 2026-12-19): o módulo não fala com o opencode."""
    codigo = inspect.getsource(modulo)
    assert "opencode_cliente" not in codigo and "DELETE" not in codigo


@pytest.mark.parametrize("lingua", ["pt", "en"])
def test_formato_da_lingua_para_o_agente(lingua: str) -> None:
    assert formatar_pergunta("Que horas são?", lingua) == f"[lingua: {lingua}] Que horas são?"  # type: ignore[arg-type]


def test_formato_da_lingua_recusa_outras() -> None:
    with pytest.raises(ValueError):
        formatar_pergunta("x", "tr")  # type: ignore[arg-type]
