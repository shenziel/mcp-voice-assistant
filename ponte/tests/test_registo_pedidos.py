"""Log de pedidos em JSON Lines (RF-PON-11, RF-CFG-08; docs/DECISOES.md 2026-12-19)."""

from __future__ import annotations

import asyncio
import json
import os
import stat
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from ponte.registo_pedidos import CAMPOS, RegistoPedido, RegistoPedidos, formatar_linha, nome_ficheiro

FUSO = timezone(timedelta(hours=0))
TOKEN = "f" * 64
PALAVRA_PASSE = "pp-muito-secreta"


class Relogio:
    def __init__(self) -> None:
        self.agora = datetime(2026, 12, 19, 10, 30, 15, 123456, tzinfo=FUSO)

    def __call__(self) -> datetime:
        return self.agora


def completo() -> RegistoPedido:
    return RegistoPedido(
        dispositivo="m5s3-a1b2c3", pedido=12, resultado="resposta", lingua="pt",
        transcricao="Que horas são?", resposta='Ele disse "olá"\nadeus', resposta_bytes=24,
        gravacao=2.5, stt=4.2345, opencode=3.0, total=9.9,
    )


@pytest.fixture
def relogio() -> Relogio:
    return Relogio()


@pytest.fixture
def reg(tmp_path: Path, relogio: Relogio) -> RegistoPedidos:
    return RegistoPedidos(tmp_path / "registos", dias=14, agora=relogio)


def test_linha_com_todos_os_campos() -> None:
    linha = formatar_linha(completo(), datetime(2026, 12, 19, 10, 30, 15, 123456, tzinfo=FUSO))
    assert linha.endswith("\n") and linha.count("\n") == 1  # uma linha por pedido
    d = json.loads(linha)
    assert tuple(d) == CAMPOS
    assert d == {
        "hora": "2026-12-19T10:30:15.123+00:00",
        "dispositivo": "m5s3-a1b2c3", "pedido": 12, "lingua": "pt",
        "transcricao": "Que horas são?", "resposta": 'Ele disse "olá"\nadeus', "resultado": "resposta",
        "gravacao_ms": 2500, "stt_ms": 4234, "opencode_ms": 3000, "total_ms": 9900,
        "resposta_bytes": 24,
    }
    assert "são" in linha  # UTF-8 sem escapes


def test_linha_de_erro_sem_resposta() -> None:
    r = RegistoPedido(dispositivo="d", pedido=1, resultado="nao_percebi", gravacao=1.0, total=1.2)
    d = json.loads(formatar_linha(r, datetime(2026, 1, 1, tzinfo=FUSO)))
    assert tuple(d) == CAMPOS
    assert (d["resposta"], d["transcricao"], d["lingua"], d["stt_ms"], d["resposta_bytes"]) == (None,) * 5


def test_hora_sem_fuso_e_recusada() -> None:
    with pytest.raises(ValueError):
        formatar_linha(completo(), datetime(2026, 12, 19))


def test_sem_segredos_nem_audio(reg: RegistoPedidos, monkeypatch: pytest.MonkeyPatch) -> None:
    """RF-CFG-08: o registo só tem os campos do pedido; nada vem do ambiente."""
    monkeypatch.setenv("PONTE_TOKEN", TOKEN)
    monkeypatch.setenv("OPENCODE_SERVER_PASSWORD", PALAVRA_PASSE)
    caminho = reg.escrever(completo())
    conteudo = caminho.read_text(encoding="utf-8")
    assert TOKEN not in conteudo and PALAVRA_PASSE not in conteudo
    campos = set(RegistoPedido.__dataclass_fields__)
    assert not campos & {"token", "palavra_passe", "audio", "pcm", "wav"}


def test_um_ficheiro_por_dia_com_permissoes(reg: RegistoPedidos, relogio: Relogio) -> None:
    a = reg.escrever(completo())
    b = reg.escrever(completo())
    relogio.agora += timedelta(days=1)
    c = reg.escrever(completo())
    assert a == b and a.name == "pedidos-2026-12-19.jsonl" and c.name == "pedidos-2026-12-20.jsonl"
    assert len(a.read_text(encoding="utf-8").splitlines()) == 2
    assert stat.S_IMODE(reg.pasta.stat().st_mode) == 0o700
    for f in (a, c):
        assert stat.S_IMODE(f.stat().st_mode) == 0o600


def test_permissoes_repostas_numa_pasta_existente(tmp_path: Path, relogio: Relogio) -> None:
    pasta = tmp_path / "registos"
    pasta.mkdir(mode=0o755)
    os.chmod(pasta, 0o755)
    f = pasta / nome_ficheiro(date(2026, 12, 19))
    f.write_text("")
    os.chmod(f, 0o644)
    RegistoPedidos(pasta, agora=relogio).escrever(completo())
    assert stat.S_IMODE(pasta.stat().st_mode) == 0o700
    assert stat.S_IMODE(f.stat().st_mode) == 0o600


def test_nao_segue_ligacoes_simbolicas(tmp_path: Path, relogio: Relogio) -> None:
    pasta = tmp_path / "registos"
    pasta.mkdir()
    alvo = tmp_path / "outro.txt"
    alvo.write_text("")
    (pasta / nome_ficheiro(date(2026, 12, 19))).symlink_to(alvo)
    with pytest.raises(OSError):
        RegistoPedidos(pasta, agora=relogio).escrever(completo())
    assert alvo.read_text() == ""


def test_retencao_de_14_dias(reg: RegistoPedidos) -> None:
    reg.pasta.mkdir(parents=True)
    hoje = date(2026, 12, 19)
    for d in range(0, 20):
        (reg.pasta / nome_ficheiro(hoje - timedelta(days=d))).write_text("{}\n")
    (reg.pasta / "notas.txt").write_text("fica")
    (reg.pasta / "pedidos-2026-02-30.jsonl").write_text("data inválida: fica")
    apagados = reg.limpar()
    restantes = sorted(f.name for f in reg.pasta.iterdir())
    assert len(apagados) == 5  # 15 a 19 dias
    assert nome_ficheiro(date(2026, 12, 5)) in restantes  # 14 dias: fica
    assert nome_ficheiro(date(2026, 12, 4)) not in restantes  # 15 dias: sai
    assert nome_ficheiro(hoje) in restantes
    assert {"notas.txt", "pedidos-2026-02-30.jsonl"} <= set(restantes)


def test_limpa_uma_vez_por_dia_ao_escrever(reg: RegistoPedidos, relogio: Relogio) -> None:
    reg.pasta.mkdir(parents=True)
    antigo = reg.pasta / nome_ficheiro(date(2026, 12, 4))
    antigo.write_text("{}\n")
    reg.escrever(completo())
    assert not antigo.exists()
    # no mesmo dia não volta a limpar
    antigo.write_text("{}\n")
    relogio.agora += timedelta(hours=1)
    reg.escrever(completo())
    assert antigo.exists()
    # no dia seguinte limpa outra vez (e o de 2026-12-05 passa a ter 15 dias)
    (reg.pasta / nome_ficheiro(date(2026, 12, 5))).write_text("{}\n")
    relogio.agora += timedelta(days=1)
    reg.escrever(completo())
    assert not antigo.exists()
    assert not (reg.pasta / nome_ficheiro(date(2026, 12, 5))).exists()


def test_limpar_sem_pasta(reg: RegistoPedidos) -> None:
    assert reg.limpar() == []


def test_texto_com_surrogate_isolado(reg: RegistoPedidos) -> None:
    r = RegistoPedido(dispositivo="d", pedido=1, resultado="resposta", resposta="ol\ud800á")
    caminho = reg.escrever(r)
    assert json.loads(caminho.read_text(encoding="utf-8"))["resposta"] == "ol?á"


def test_registar_assincrono_nao_falha(tmp_path: Path, relogio: Relogio, caplog: pytest.LogCaptureFixture) -> None:
    ficheiro = tmp_path / "ficheiro"
    ficheiro.write_text("")
    reg = RegistoPedidos(ficheiro / "registos", agora=relogio)  # pasta impossível
    asyncio.run(reg.registar(completo()))
    assert "não consegui escrever o registo" in caplog.text
    assert "Que horas" not in caplog.text
    ok = RegistoPedidos(tmp_path / "r", agora=relogio)
    asyncio.run(ok.registar(completo()))
    assert (tmp_path / "r" / "pedidos-2026-12-19.jsonl").is_file()
