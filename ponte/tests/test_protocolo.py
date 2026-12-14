"""Protocolo v1 sem rede (RF-PON-01, RF-CFG-04; docs/PROTOCOLO.md §4, §5, §7)."""

from __future__ import annotations

import json

import pytest

from ponte import protocolo as p
from ponte.protocolo import Codigo, ErroOla, Fecho

TOKEN = "a" * 64


def _ola(**extra: object) -> dict[str, object]:
    return {"tipo": "ola", "versao": 1, "token": TOKEN, "dispositivo": "m5s3-a1b2c3", **extra}


def test_constantes_do_contrato() -> None:
    assert p.VERSAO_PROTOCOLO == 1
    assert p.MAX_FRAME_TEXTO == 4096
    assert (p.PORTA_POR_OMISSAO, p.CAMINHO_POR_OMISSAO) == (8765, "/ws")
    assert [int(f) for f in Fecho] == [1000, 1001, 1009, 4001, 4002, 4003, 4004, 4005, 4006]
    assert {c.value for c in Codigo} == {
        "json_invalido", "tipo_desconhecido", "campo_invalido", "binario_nao_suportado",
        "nao_autenticado", "token_invalido", "versao_incompativel",
    }


def test_ola_valido() -> None:
    ola = p.validar_ola(_ola(firmware="0.2.0", extra="ignorado"), TOKEN)
    assert (ola.versao, ola.dispositivo, ola.firmware) == (1, "m5s3-a1b2c3", "0.2.0")
    assert TOKEN not in repr(ola)


@pytest.mark.parametrize(
    ("msg", "codigo", "fecho"),
    [
        (_ola(token="b" * 64), Codigo.TOKEN_INVALIDO, Fecho.TOKEN_INVALIDO),
        ({k: v for k, v in _ola().items() if k != "token"}, Codigo.TOKEN_INVALIDO, Fecho.TOKEN_INVALIDO),
        (_ola(token=""), Codigo.TOKEN_INVALIDO, Fecho.TOKEN_INVALIDO),
        (_ola(token=123), Codigo.TOKEN_INVALIDO, Fecho.TOKEN_INVALIDO),
        (_ola(token="é" * 64), Codigo.TOKEN_INVALIDO, Fecho.TOKEN_INVALIDO),
        (_ola(versao=2), Codigo.VERSAO_INCOMPATIVEL, Fecho.VERSAO_INCOMPATIVEL),
        (_ola(versao="1"), Codigo.CAMPO_INVALIDO, Fecho.OLA_INVALIDO),
        (_ola(versao=True), Codigo.CAMPO_INVALIDO, Fecho.OLA_INVALIDO),
        (_ola(dispositivo="M5S3"), Codigo.CAMPO_INVALIDO, Fecho.OLA_INVALIDO),
        (_ola(dispositivo="a" * 33), Codigo.CAMPO_INVALIDO, Fecho.OLA_INVALIDO),
        (_ola(dispositivo="m5s3\n"), Codigo.CAMPO_INVALIDO, Fecho.OLA_INVALIDO),
        (_ola(firmware=3), Codigo.CAMPO_INVALIDO, Fecho.OLA_INVALIDO),
        ({"tipo": "ping"}, Codigo.NAO_AUTENTICADO, Fecho.OLA_INVALIDO),
        ({"versao": 1}, Codigo.NAO_AUTENTICADO, Fecho.OLA_INVALIDO),
    ],
)
def test_ola_invalido(msg: dict[str, object], codigo: Codigo, fecho: Fecho) -> None:
    with pytest.raises(ErroOla) as e:
        p.validar_ola(msg, TOKEN)
    assert (e.value.codigo, e.value.fecho) == (codigo, fecho)
    assert TOKEN not in str(e.value)


def test_token_errado_antes_da_versao() -> None:
    with pytest.raises(ErroOla) as e:
        p.validar_ola(_ola(token="x" * 64, versao=2), TOKEN)
    assert e.value.fecho == Fecho.TOKEN_INVALIDO


@pytest.mark.parametrize(
    ("frame", "codigo"),
    [(b"\x00", Codigo.BINARIO_NAO_SUPORTADO), ("{nao json", Codigo.JSON_INVALIDO), ("[1]", Codigo.JSON_INVALIDO)],
)
def test_primeiro_frame_invalido_fecha_4003(frame: str | bytes, codigo: Codigo) -> None:
    with pytest.raises(ErroOla) as e:
        p.ola_de_frame(frame, TOKEN)
    assert (e.value.codigo, e.value.fecho) == (codigo, Fecho.OLA_INVALIDO)


def _resp(frame: str | bytes) -> dict[str, object]:
    texto = p.responder(frame)
    assert len(texto.encode()) <= p.MAX_FRAME_TEXTO
    return json.loads(texto)


def test_eco_e_ping() -> None:
    assert _resp('{"tipo":"eco","texto":"teste 1","id":1}') == {"tipo": "eco", "texto": "teste 1", "id": 1}
    assert _resp('{"tipo":"eco","texto":"olá"}') == {"tipo": "eco", "texto": "olá"}
    assert _resp('{"tipo":"ping","id":7}') == {"tipo": "pong", "id": 7}
    assert _resp('{"tipo":"ping"}') == {"tipo": "pong"}


def test_eco_limites_em_bytes() -> None:
    assert _resp(json.dumps({"tipo": "eco", "texto": "a" * 256}))["tipo"] == "eco"
    # 128 x "é" = 256 bytes em UTF-8; 129 = 258.
    assert _resp(json.dumps({"tipo": "eco", "texto": "é" * 128}))["tipo"] == "eco"
    for texto in ("a" * 257, "é" * 129, ""):
        r = _resp(json.dumps({"tipo": "eco", "texto": texto, "id": 3}))
        assert r == {"tipo": "erro", "codigo": "campo_invalido", "mensagem": r["mensagem"], "id": 3}


@pytest.mark.parametrize(
    ("frame", "codigo", "id_"),
    [
        (b"\x01\x02", "binario_nao_suportado", None),
        ("nao é json", "json_invalido", None),
        ('"texto"', "json_invalido", None),
        ('{"tipo":"xpto","id":5}', "tipo_desconhecido", 5),
        ('{"sem":"tipo"}', "campo_invalido", None),
        ('{"tipo":"ping","id":-1}', "campo_invalido", None),
        ('{"tipo":"ping","id":2147483648}', "campo_invalido", None),
        ('{"tipo":"ping","id":"1"}', "campo_invalido", None),
        ('{"tipo":"eco","id":4}', "campo_invalido", 4),
        ('{"tipo":"ola","versao":1}', "campo_invalido", None),
    ],
)
def test_erros_mantem_ligacao(frame: str | bytes, codigo: str, id_: int | None) -> None:
    r = _resp(frame)
    assert r["tipo"] == "erro" and r["codigo"] == codigo
    assert r.get("id") == id_


def test_id_maximo_aceite() -> None:
    assert _resp('{"tipo":"ping","id":2147483647}') == {"tipo": "pong", "id": 2147483647}


def test_bem_vindo() -> None:
    assert json.loads(p.msg_bem_vindo()) == {"tipo": "bem_vindo", "versao": 1, "ponte": p.VERSAO_PONTE}


def test_token_valido_tempo_constante() -> None:
    assert p.token_valido(TOKEN, TOKEN)
    assert not p.token_valido(TOKEN[:-1], TOKEN)
    assert not p.token_valido("ç" * 64, TOKEN)  # não-ASCII não levanta exceção


# ----------------------------------------- revisão da Fase 2: surrogates ---

def test_token_com_surrogate_isolado_e_invalido_sem_excecao() -> None:
    # "\ud800" é JSON válido mas não é codificável em UTF-8 (RF-CFG-04).
    assert not p.token_valido("\ud800", TOKEN)
    assert not p.token_valido("\ud800" * 64, TOKEN)


def test_ola_com_token_surrogate_da_token_invalido_4001() -> None:
    with pytest.raises(ErroOla) as e:
        p.ola_de_frame('{"tipo":"ola","versao":1,"token":"\\ud800","dispositivo":"m5s3-a1b2c3"}', TOKEN)
    assert (e.value.codigo, e.value.fecho) == (Codigo.TOKEN_INVALIDO, Fecho.TOKEN_INVALIDO)


@pytest.mark.parametrize("texto", ["\\ud800", "ok \\udfff", "\\udc80\\ud800"])
def test_eco_com_surrogate_isolado_da_campo_invalido(texto: str) -> None:
    r = _resp('{"tipo":"eco","texto":"%s","id":3}' % texto)
    assert (r["tipo"], r["codigo"], r["id"]) == ("erro", "campo_invalido", 3)


def test_eco_com_par_de_surrogates_valido_e_aceite() -> None:
    # Um par válido em JSON é um único carácter (emoji de 4 bytes em UTF-8).
    assert _resp('{"tipo":"eco","texto":"\\ud83d\\ude00"}') == {"tipo": "eco", "texto": "\U0001F600"}


def test_token_max_caracteres_do_contrato() -> None:
    assert p.TOKEN_MAX_CARACTERES == 64
