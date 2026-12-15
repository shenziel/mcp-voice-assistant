"""Protocolo v2 sem rede (RF-PON-01, RF-CFG-04; docs/PROTOCOLO.md §4, §5, §7, §8)."""

from __future__ import annotations

import json

import pytest

from ponte import protocolo as p
from ponte.protocolo import AudioCancelar, AudioFim, AudioInicio, Codigo, Eco, ErroMensagem, ErroOla, Fecho, Ping

TOKEN = "a" * 64


def _ola(**extra: object) -> dict[str, object]:
    return {"tipo": "ola", "versao": 2, "token": TOKEN, "dispositivo": "m5s3-a1b2c3", **extra}


def test_constantes_do_contrato() -> None:
    assert p.VERSAO_PROTOCOLO == 2
    assert p.VERSOES_SUPORTADAS == {2}
    assert p.MAX_FRAME_TEXTO == 4096
    assert (p.PORTA_POR_OMISSAO, p.CAMINHO_POR_OMISSAO) == (8765, "/ws")
    assert [int(f) for f in Fecho] == [1000, 1001, 1009, 4001, 4002, 4003, 4004, 4005, 4006]
    assert {c.value for c in Codigo} == {
        "json_invalido", "tipo_desconhecido", "campo_invalido", "binario_nao_suportado",
        "nao_autenticado", "token_invalido", "versao_incompativel",
        "ocupado", "nao_percebi", "audio_curto", "audio_longo", "audio_invalido",
        "pedido_invalido", "tempo_esgotado", "stt_falhou",
    }


def test_ola_valido() -> None:
    ola = p.validar_ola(_ola(firmware="0.2.0", extra="ignorado"), TOKEN)
    assert (ola.versao, ola.dispositivo, ola.firmware) == (2, "m5s3-a1b2c3", "0.2.0")
    assert TOKEN not in repr(ola)


@pytest.mark.parametrize(
    ("msg", "codigo", "fecho"),
    [
        (_ola(token="b" * 64), Codigo.TOKEN_INVALIDO, Fecho.TOKEN_INVALIDO),
        ({k: v for k, v in _ola().items() if k != "token"}, Codigo.TOKEN_INVALIDO, Fecho.TOKEN_INVALIDO),
        (_ola(token=""), Codigo.TOKEN_INVALIDO, Fecho.TOKEN_INVALIDO),
        (_ola(token=123), Codigo.TOKEN_INVALIDO, Fecho.TOKEN_INVALIDO),
        (_ola(token="é" * 64), Codigo.TOKEN_INVALIDO, Fecho.TOKEN_INVALIDO),
        (_ola(versao=1), Codigo.VERSAO_INCOMPATIVEL, Fecho.VERSAO_INCOMPATIVEL),
        (_ola(versao=3), Codigo.VERSAO_INCOMPATIVEL, Fecho.VERSAO_INCOMPATIVEL),
        (_ola(versao="2"), Codigo.CAMPO_INVALIDO, Fecho.OLA_INVALIDO),
        (_ola(versao=2.0), Codigo.CAMPO_INVALIDO, Fecho.OLA_INVALIDO),
        (_ola(versao=True), Codigo.CAMPO_INVALIDO, Fecho.OLA_INVALIDO),
        (_ola(dispositivo="M5S3"), Codigo.CAMPO_INVALIDO, Fecho.OLA_INVALIDO),
        (_ola(dispositivo="a" * 33), Codigo.CAMPO_INVALIDO, Fecho.OLA_INVALIDO),
        (_ola(dispositivo="m5s3\n"), Codigo.CAMPO_INVALIDO, Fecho.OLA_INVALIDO),
        (_ola(firmware=3), Codigo.CAMPO_INVALIDO, Fecho.OLA_INVALIDO),
        ({"tipo": "ping"}, Codigo.NAO_AUTENTICADO, Fecho.OLA_INVALIDO),
        ({"versao": 2}, Codigo.NAO_AUTENTICADO, Fecho.OLA_INVALIDO),
    ],
)
def test_ola_invalido(msg: dict[str, object], codigo: Codigo, fecho: Fecho) -> None:
    with pytest.raises(ErroOla) as e:
        p.validar_ola(msg, TOKEN)
    assert (e.value.codigo, e.value.fecho) == (codigo, fecho)
    assert TOKEN not in str(e.value)


def test_token_errado_antes_da_versao() -> None:
    with pytest.raises(ErroOla) as e:
        p.validar_ola(_ola(token="x" * 64, versao=1), TOKEN)
    assert e.value.fecho == Fecho.TOKEN_INVALIDO


@pytest.mark.parametrize(
    ("frame", "codigo"),
    [(b"\x00", Codigo.BINARIO_NAO_SUPORTADO), ("{nao json", Codigo.JSON_INVALIDO), ("[1]", Codigo.JSON_INVALIDO)],
)
def test_primeiro_frame_invalido_fecha_4003(frame: str | bytes, codigo: Codigo) -> None:
    with pytest.raises(ErroOla) as e:
        p.ola_de_frame(frame, TOKEN)
    assert (e.value.codigo, e.value.fecho) == (codigo, Fecho.OLA_INVALIDO)


def _resp(frame: str) -> dict[str, object]:
    """Resposta a um ping/eco ou ao erro de conteúdo, como o servidor a constrói."""
    try:
        m = p.ler_mensagem(frame)
    except ErroMensagem as e:
        texto = p.msg_erro(e.codigo, e.mensagem, e.id)
    else:
        if isinstance(m, Ping):
            texto = p.msg_pong(m.id)
        else:
            assert isinstance(m, Eco)
            texto = p.msg_eco(m.texto, m.id)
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
        ("nao é json", "json_invalido", None),
        ('"texto"', "json_invalido", None),
        ('{"tipo":"xpto","id":5}', "tipo_desconhecido", 5),
        ('{"sem":"tipo"}', "campo_invalido", None),
        ('{"tipo":"ping","id":-1}', "campo_invalido", None),
        ('{"tipo":"ping","id":2147483648}', "campo_invalido", None),
        ('{"tipo":"ping","id":"1"}', "campo_invalido", None),
        ('{"tipo":"eco","id":4}', "campo_invalido", 4),
        ('{"tipo":"ola","versao":2}', "campo_invalido", None),
    ],
)
def test_erros_mantem_ligacao(frame: str, codigo: str, id_: int | None) -> None:
    r = _resp(frame)
    assert r["tipo"] == "erro" and r["codigo"] == codigo
    assert r.get("id") == id_


def test_id_maximo_aceite() -> None:
    assert _resp('{"tipo":"ping","id":2147483647}') == {"tipo": "pong", "id": 2147483647}


def test_bem_vindo() -> None:
    assert json.loads(p.msg_bem_vindo()) == {"tipo": "bem_vindo", "versao": 2, "ponte": p.VERSAO_PONTE}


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
        p.ola_de_frame('{"tipo":"ola","versao":2,"token":"\\ud800","dispositivo":"m5s3-a1b2c3"}', TOKEN)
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


# ---------------------------------------- Fase 3: pedidos de áudio (§5, §8) ---

def test_constantes_de_audio() -> None:
    assert (p.AUDIO_FORMATO, p.AUDIO_TAXA, p.AUDIO_CANAIS) == ("pcm_s16le", 16000, 1)
    assert (p.AUDIO_MIN_BYTES, p.AUDIO_MAX_BYTES) == (16_000, 976_000)
    assert (p.TEMPO_SEM_BLOCOS, p.TEMPO_STT_MAX, p.TRANSCRICAO_MAX_BYTES) == (5.0, 120.0, 1024)
    assert (p.PEDIDO_MIN, p.PEDIDO_MAX) == (1, 2**31 - 1)


def test_audio_inicio_valido() -> None:
    m = p.ler_mensagem('{"tipo":"audio_inicio","pedido":12,"formato":"pcm_s16le","taxa":16000,"canais":1}')
    assert isinstance(m, AudioInicio) and m.pedido == 12 and m.formato_valido()


@pytest.mark.parametrize(
    "extra",
    [{"formato": "opus"}, {"taxa": 8000}, {"taxa": 16000.0}, {"taxa": "16000"}, {"canais": 2},
     {"canais": True}, {"formato": None}],
)
def test_audio_inicio_formato_invalido_fica_para_os_pedidos(extra: dict[str, object]) -> None:
    dados = {"tipo": "audio_inicio", "pedido": 3, "formato": "pcm_s16le", "taxa": 16000, "canais": 1, **extra}
    dados = {k: v for k, v in dados.items() if v is not None}
    m = p.ler_mensagem(json.dumps(dados))
    assert isinstance(m, AudioInicio) and m.pedido == 3 and not m.formato_valido()


def test_audio_fim_e_cancelar() -> None:
    m = p.ler_mensagem('{"tipo":"audio_fim","pedido":5,"motivo":"maximo"}')
    assert m == AudioFim(pedido=5, motivo="maximo")
    assert p.ler_mensagem('{"tipo":"audio_fim","pedido":5}') == AudioFim(pedido=5)
    # motivo desconhecido: só serve para o log, é ignorado
    assert p.ler_mensagem('{"tipo":"audio_fim","pedido":5,"motivo":"x"}') == AudioFim(pedido=5)
    assert p.ler_mensagem('{"tipo":"audio_cancelar","pedido":2147483647,"id":1}') == AudioCancelar(2147483647, 1)


@pytest.mark.parametrize("tipo", ["audio_inicio", "audio_fim", "audio_cancelar"])
@pytest.mark.parametrize("pedido", [None, 0, -1, 2**31, "1", 1.0, True])
def test_pedido_invalido_da_campo_invalido(tipo: str, pedido: object) -> None:
    dados: dict[str, object] = {"tipo": tipo, "formato": "pcm_s16le", "taxa": 16000, "canais": 1, "id": 9}
    if pedido is not None:
        dados["pedido"] = pedido
    with pytest.raises(ErroMensagem) as e:
        p.ler_mensagem(json.dumps(dados))
    assert (e.value.codigo, e.value.id) == (Codigo.CAMPO_INVALIDO, 9)


def test_mensagens_de_pedido() -> None:
    assert json.loads(p.msg_estado(12)) == {"tipo": "estado", "pedido": 12, "estado": "a_transcrever"}
    assert json.loads(p.msg_transcricao(12, "Que horas são?", "pt")) == {
        "tipo": "transcricao", "pedido": 12, "texto": "Que horas são?", "lingua": "pt"}
    assert json.loads(p.msg_erro(Codigo.NAO_PERCEBI, pedido=12)) == {"tipo": "erro", "codigo": "nao_percebi", "pedido": 12}
    assert json.loads(p.msg_erro(Codigo.OCUPADO, "x", 4, 13)) == {
        "tipo": "erro", "codigo": "ocupado", "mensagem": "x", "pedido": 13, "id": 4}
    # "Que horas são?" sem escapes: ensure_ascii=False
    assert "são" in p.msg_transcricao(1, "são", "pt")
