"""Integração dispositivo <-> ponte, Fase 2 (docs/PROTOCOLO.md v3, secções 1 a 7).

O "dispositivo" é o código real do firmware (``protocolo.cpp``) compilado para o
computador (fixture ``dispositivo`` em conftest.py): gera as mensagens que a placa
envia e interpreta as respostas como a placa. A ponte é o servidor real, arrancado
no próprio teste em 127.0.0.1 numa porta livre, em processo e como subprocesso
(``python3 -m ponte.servidor``).

Requisitos: RF-PON-01, RF-CFG-01, RF-CFG-04, RF-CFG-05, RF-CFG-08, RF-ERR-02.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import secrets
import signal
import socket
import subprocess
import sys
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed

from conftest import RAIZ, Dispositivo, OpencodeFalso
from ponte import protocolo
from ponte.config import ConfigServidor, ErroConfig, exigir_token
from ponte.protocolo import Codigo, Fecho
from ponte import servidor as modulo_servidor
from ponte.servidor import ServidorPonte

TOKEN = secrets.token_hex(32)  # como `openssl rand -hex 32`
ERRADO = secrets.token_hex(32)
MAC = "0011223344a1"  # -> m5s3-3344a1
ESPERA = 3.0

BASE = ConfigServidor(escuta="127.0.0.1", porta=0, tempo_ola=0.5, tempo_inativo=2.0, anunciar_mdns=False)

FIRMWARE = RAIZ / "firmware"
TAREFA_PONTE = FIRMWARE / "src" / "tarefa_ponte.cpp"
CONFIG_PONTE_H = FIRMWARE / "src" / "config_ponte.h"
PROTOCOLO_MD = RAIZ / "docs" / "PROTOCOLO.md"
COMPOSE = RAIZ / "ponte" / "compose.yaml"
DOCKERFILE = RAIZ / "ponte" / "Dockerfile"


def correr(cenario: Callable[[], Awaitable[None]]) -> None:
    asyncio.run(asyncio.wait_for(cenario(), 20))


@asynccontextmanager
async def ponte(**alteracoes: Any) -> AsyncIterator[str]:
    srv = ServidorPonte(replace(BASE, **alteracoes), TOKEN, opencode=OpencodeFalso())
    await srv.iniciar()
    try:
        yield f"ws://127.0.0.1:{srv.porta}/ws"
    finally:
        await srv.parar()


async def receber(ws: ClientConnection) -> str:
    frame = await asyncio.wait_for(ws.recv(), ESPERA)
    assert isinstance(frame, str), "a ponte só envia frames de texto nesta fase"
    return frame


async def codigo_de_fecho(ws: ClientConnection) -> int | None:
    with pytest.raises(ConnectionClosed) as e:
        while True:
            await asyncio.wait_for(ws.recv(), ESPERA)
    return e.value.rcvd.code if e.value.rcvd is not None else None


def sem_fragmentos(segredo: str, texto: str, n: int = 12) -> bool:
    return all(segredo[i:i + n] not in texto for i in range(len(segredo) - n + 1))


# ------------------------------------------------ ida e volta com a ponte ---

def test_sessao_completa_como_a_placa(dispositivo: Dispositivo) -> None:
    """ola -> bem_vindo, eco automático "ola", eco numerado, ping/pong (PROTOCOLO §4-§6)."""

    async def cenario() -> None:
        async with ponte() as url, connect(url, compression=None) as ws:
            await ws.send(dispositivo.ola(TOKEN, MAC))
            bv = dispositivo.ler(await receber(ws))
            assert bv["tipo"] == "BemVindo" and bv["versao"] == protocolo.VERSAO_PROTOCOLO

            # Eco automático logo após bem_vindo: sem id.
            await ws.send(dispositivo.eco("ola"))
            r = dispositivo.ler(await receber(ws))
            assert (r["tipo"], r["texto"], r["id"]) == ("Eco", "ola", -1)

            # Toque curto: "teste N" com id N.
            for n in (1, 2, 2**31 - 1):
                await ws.send(dispositivo.eco(f"teste {n}", n))
                r = dispositivo.ler(await receber(ws))
                assert (r["tipo"], r["texto"], r["id"]) == ("Eco", f"teste {n}", n)

            # Keepalive: o firmware numera os pings a partir de 1 e volta a 0.
            for id_ in (1, 0, -1):
                await ws.send(dispositivo.ping(id_))
                r = dispositivo.ler(await receber(ws))
                assert (r["tipo"], r["id"]) == ("Pong", id_)

    correr(cenario)


def test_eco_de_256_bytes_vai_e_volta_e_257_e_recusado(dispositivo: Dispositivo) -> None:
    """O limite de 256 bytes do eco é o mesmo nos dois lados (PROTOCOLO §5)."""
    assert dispositivo.eco("a" * 257) == "", "o firmware não deve construir um eco de 257 bytes"

    async def cenario() -> None:
        async with ponte() as url, connect(url, compression=None) as ws:
            await ws.send(dispositivo.ola(TOKEN, MAC))
            await receber(ws)
            texto = "a" * 256
            await ws.send(dispositivo.eco(texto, 9))
            r = dispositivo.ler(await receber(ws))
            assert (r["tipo"], r["texto"], r["id"]) == ("Eco", texto, 9)

            # Um eco de 257 bytes (que o firmware nunca envia) dá campo_invalido.
            await ws.send(json.dumps({"tipo": "eco", "texto": "a" * 257, "id": 10}))
            r = dispositivo.ler(await receber(ws))
            assert (r["tipo"], r["codigo"], r["id"]) == ("Erro", "campo_invalido", 10)

            # A ligação mantém-se.
            await ws.send(dispositivo.ping(11))
            assert dispositivo.ler(await receber(ws))["tipo"] == "Pong"

    correr(cenario)


@pytest.mark.parametrize("token", [ERRADO, "", TOKEN[:-1]])
def test_token_errado_o_firmware_deduz_4001(dispositivo: Dispositivo, token: str) -> None:
    """O `erro` que precede o fecho leva o firmware ao mesmo código que a ponte usa
    (desvio aceite: a biblioteca links2004 não entrega o código de fecho)."""

    async def cenario() -> None:
        async with ponte() as url, connect(url, compression=None) as ws:
            await ws.send(dispositivo.ola(token, MAC))
            r = dispositivo.ler(await receber(ws))
            assert (r["tipo"], r["codigo"]) == ("Erro", "token_invalido")
            assert r["fecho"] == Fecho.TOKEN_INVALIDO
            assert await codigo_de_fecho(ws) == r["fecho"]

    correr(cenario)


@pytest.mark.parametrize("versao", [1, 2, 4])
def test_versao_nao_suportada_o_firmware_deduz_4002(dispositivo: Dispositivo, versao: int) -> None:
    """A v3 aceita só a 3: uma placa v2 (ou futura) vê logo 4002 (PROTOCOLO §5)."""
    ola = json.loads(dispositivo.ola(TOKEN, MAC))
    assert ola["versao"] == 3
    ola["versao"] = versao

    async def cenario() -> None:
        async with ponte() as url, connect(url, compression=None) as ws:
            await ws.send(json.dumps(ola))
            r = dispositivo.ler(await receber(ws))
            assert (r["tipo"], r["codigo"], r["fecho"]) == ("Erro", "versao_incompativel", 4002)
            assert await codigo_de_fecho(ws) == 4002

    correr(cenario)


@pytest.mark.parametrize("primeira", ["ping", "eco"])
def test_primeira_mensagem_nao_ola_e_indisponivel_para_o_firmware(dispositivo: Dispositivo, primeira: str) -> None:
    """4003: o firmware não confunde com 4001/4002 (espera crescente, PROTOCOLO §7)."""
    frame = dispositivo.ping(1) if primeira == "ping" else dispositivo.eco("ola")

    async def cenario() -> None:
        async with ponte() as url, connect(url, compression=None) as ws:
            await ws.send(frame)
            r = dispositivo.ler(await receber(ws))
            assert r["tipo"] == "Erro" and r["fecho"] == 0
            assert await codigo_de_fecho(ws) == Fecho.OLA_INVALIDO

    correr(cenario)


def test_ligacao_nova_da_mesma_placa_fecha_a_anterior_4005(dispositivo: Dispositivo) -> None:
    async def cenario() -> None:
        async with ponte() as url:
            async with connect(url, compression=None) as antiga:
                await antiga.send(dispositivo.ola(TOKEN, MAC))
                await receber(antiga)
                async with connect(url, compression=None) as nova:
                    await nova.send(dispositivo.ola(TOKEN, MAC))
                    assert dispositivo.ler(await receber(nova))["tipo"] == "BemVindo"
                    assert await codigo_de_fecho(antiga) == Fecho.SUBSTITUIDA
                    await nova.send(dispositivo.ping(1))
                    assert dispositivo.ler(await receber(nova))["tipo"] == "Pong"

    correr(cenario)


def test_todos_os_erros_da_ponte_sao_lidos_pelo_firmware(dispositivo: Dispositivo) -> None:
    for codigo in Codigo:
        r = dispositivo.ler(protocolo.msg_erro(codigo, "mensagem para o log", 7))
        assert (r["tipo"], r["codigo"], r["id"]) == ("Erro", str(codigo), 7)
    for frame, tipo in (
        (protocolo.msg_bem_vindo(), "BemVindo"),
        (protocolo.msg_pong(), "Pong"),
        (protocolo.msg_eco("ola"), "Eco"),
    ):
        assert dispositivo.ler(frame)["tipo"] == tipo


# ------------------------- surrogates isolados (corrigido na volta 2) ---

def test_eco_com_surrogate_isolado_da_campo_invalido_sem_fechar(dispositivo: Dispositivo) -> None:
    async def cenario() -> None:
        async with ponte() as url, connect(url, compression=None) as ws:
            await ws.send(dispositivo.ola(TOKEN, MAC))
            await receber(ws)
            await ws.send('{"tipo":"eco","texto":"\\ud800","id":3}')  # JSON válido, UTF-8 válido
            r = dispositivo.ler(await receber(ws))
            assert (r["tipo"], r["codigo"], r["id"]) == ("Erro", "campo_invalido", 3)
            await ws.send(dispositivo.ping(4))
            assert dispositivo.ler(await receber(ws))["tipo"] == "Pong"

    correr(cenario)


def test_ola_com_token_surrogate_da_4001(dispositivo: Dispositivo) -> None:
    async def cenario() -> None:
        async with ponte() as url, connect(url, compression=None) as ws:
            await ws.send('{"tipo":"ola","versao":3,"token":"\\ud800","dispositivo":"m5s3-3344a1"}')
            r = dispositivo.ler(await receber(ws))
            assert (r["tipo"], r["fecho"]) == ("Erro", 4001)
            assert await codigo_de_fecho(ws) == 4001

    correr(cenario)


# ----------------------------------- servidor real como subprocesso (CLI) ---

def _porta_livre() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def test_servidor_cli_de_ponta_a_ponta(dispositivo: Dispositivo, tmp_path: Path) -> None:
    """`python3 -m ponte.servidor` com ponte.toml e PONTE_TOKEN do ambiente:
    sessão normal, token errado, fecho 1001 ao receber SIGTERM e token nunca no log."""
    porta = _porta_livre()
    (tmp_path / "ponte.toml").write_text(
        "[servidor]\n"
        f'escuta = "127.0.0.1"\nporta = {porta}\n'
        'redes_permitidas = ["127.0.0.0/8"]\nanunciar_mdns = false\n'
        '[motores]\nstt = "falso"\ntts = "falso"\n',
        encoding="utf-8",
    )
    env = {**os.environ, "PONTE_TOKEN": TOKEN, "PYTHONDONTWRITEBYTECODE": "1"}
    proc = subprocess.Popen(
        [sys.executable, "-m", "ponte.servidor", "--config", str(tmp_path / "ponte.toml")],
        cwd=RAIZ, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    url = f"ws://127.0.0.1:{porta}/ws"
    try:
        limite = time.monotonic() + 10
        while True:
            try:
                socket.create_connection(("127.0.0.1", porta), timeout=0.2).close()
                break
            except OSError:
                assert proc.poll() is None, "o servidor terminou no arranque"
                assert time.monotonic() < limite, "o servidor não abriu a porta"
                time.sleep(0.05)

        async def cenario() -> None:
            async with connect(url, compression=None) as errado:
                await errado.send(dispositivo.ola(ERRADO, MAC))
                assert dispositivo.ler(await receber(errado))["fecho"] == 4001
                assert await codigo_de_fecho(errado) == 4001

            async with connect(url, compression=None) as ws:
                await ws.send(dispositivo.ola(TOKEN, MAC))
                assert dispositivo.ler(await receber(ws))["tipo"] == "BemVindo"
                await ws.send(dispositivo.eco("teste 1", 1))
                assert dispositivo.ler(await receber(ws))["texto"] == "teste 1"
                proc.send_signal(signal.SIGTERM)
                assert await codigo_de_fecho(ws) == Fecho.A_ENCERRAR

        correr(cenario)
        saida, _ = proc.communicate(timeout=10)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.communicate(timeout=5)

    assert proc.returncode == 0, saida
    assert "ligação autenticada: dispositivo=m5s3-3344a1" in saida
    assert "autenticação recusada (4001" in saida
    assert sem_fragmentos(TOKEN, saida) and sem_fragmentos(ERRADO, saida), "token no log"


def test_servidor_cli_recusa_token_curto(tmp_path: Path) -> None:
    (tmp_path / "ponte.toml").write_text("[servidor]\nanunciar_mdns = false\n", encoding="utf-8")
    env = {**os.environ, "PONTE_TOKEN": "x" * 31, "PYTHONDONTWRITEBYTECODE": "1"}
    r = subprocess.run(
        [sys.executable, "-m", "ponte.servidor", "--config", str(tmp_path / "ponte.toml")],
        cwd=RAIZ, env=env, capture_output=True, text=True, timeout=20,
    )
    assert r.returncode == 2 and "PONTE_TOKEN demasiado curto" in r.stderr


# ------------------------------------------- coerência firmware <-> ponte ---

def _constante_cpp(caminho: Path, nome: str) -> str:
    m = re.search(rf"\b{nome}\b(?:\[\])?\s*=\s*([^;]+);", caminho.read_text(encoding="utf-8"))
    assert m, f"{nome} não encontrado em {caminho.name}"
    return m.group(1).strip().strip('"')


def test_constantes_iguais_nos_dois_lados(dispositivo: Dispositivo) -> None:
    c = dispositivo.constantes()
    assert c["VERSAO_PROTOCOLO"] == protocolo.VERSAO_PROTOCOLO
    assert c["VERSAO_PROTOCOLO"] in protocolo.VERSOES_SUPORTADAS
    assert c["ECO_MAX_BYTES"] == protocolo.ECO_MAX_BYTES == 256
    assert c["TOKEN_MIN_CARACTERES"] == protocolo.TOKEN_MIN_CARACTERES == 32
    assert c["TOKEN_MAX_CARACTERES"] == 64
    assert c["FECHO_NORMAL"] == Fecho.NORMAL
    assert c["FECHO_TOKEN_INVALIDO"] == Fecho.TOKEN_INVALIDO == 4001
    assert c["FECHO_VERSAO_INCOMPATIVEL"] == Fecho.VERSAO_INCOMPATIVEL == 4002
    assert c["TAMANHO_ENDERECO"] == 64  # host até 63 caracteres (PROTOCOLO §1)

    # Caminho, nome mDNS e porta.
    assert _constante_cpp(TAREFA_PONTE, "CAMINHO") == protocolo.CAMINHO_POR_OMISSAO == ConfigServidor().caminho
    assert _constante_cpp(TAREFA_PONTE, "NOME_MDNS") == ConfigServidor().nome_mdns == "ponte"
    assert int(_constante_cpp(CONFIG_PONTE_H, "PORTA_PONTE_POR_OMISSAO")) == protocolo.PORTA_POR_OMISSAO == 8765

    # O maior frame que o firmware envia cabe no limite da ponte.
    assert int(_constante_cpp(TAREFA_PONTE, "TAMANHO_ENVIO")) <= protocolo.MAX_FRAME_TEXTO == 4096


def test_tempos_do_keepalive_e_da_tentativa_sao_coerentes(dispositivo: Dispositivo) -> None:
    """PROTOCOLO §6: ping 15 s + pong 10 s < inatividade 45 s; tentativa 10 s > ola 5 s."""
    c = dispositivo.constantes()
    assert c["PONTE_PERIODO_PING_MS"] == 15000 and c["PONTE_LIMITE_PONG_MS"] == 10000
    assert c["PONTE_PERIODO_PING_MS"] + c["PONTE_LIMITE_PONG_MS"] < protocolo.TEMPO_INATIVO * 1000 == 45000
    assert c["PONTE_LIMITE_TENTATIVA_MS"] == 10000 > protocolo.TEMPO_OLA * 1000
    assert (c["PONTE_ESPERA_INICIAL_MS"], c["PONTE_ESPERA_MAXIMA_MS"]) == (1000, 30000)


def test_uma_so_ligacao_tcp_por_tentativa(dispositivo: Dispositivo) -> None:
    """RF-ERR-02 (problema 2 da revisão): o intervalo de religação da biblioteca é
    maior do que a tentativa, e o connect bloqueante cabe dentro dela. A subclasse
    ClientePonte usa membros protegidos da links2004 2.7.3: a versão tem de estar fixada."""
    c = dispositivo.constantes()
    assert c["PONTE_RELIGACAO_BIBLIOTECA_MS"] > c["PONTE_LIMITE_TENTATIVA_MS"]
    ini = (FIRMWARE / "platformio.ini").read_text(encoding="utf-8")
    m = re.search(r"-DWEBSOCKETS_TCP_TIMEOUT=(\d+)", ini)
    assert m and int(m.group(1)) < c["PONTE_LIMITE_TENTATIVA_MS"]
    assert re.search(r"^\s*links2004/WebSockets@2\.7\.3\s*$", ini, flags=re.M)
    fonte = TAREFA_PONTE.read_text(encoding="utf-8")
    assert "setReconnectInterval(logica::PONTE_RELIGACAO_BIBLIOTECA_MS)" in fonte


@pytest.mark.parametrize("mac", ["000000000000", "ffffffffffff", "a1b2c3d4e5f6", "0011223344a1"])
def test_dispositivo_do_firmware_cumpre_a_regex_da_ponte(dispositivo: Dispositivo, mac: str) -> None:
    nome = json.loads(dispositivo.ola(TOKEN, mac))["dispositivo"]
    assert nome == f"m5s3-{mac[6:]}"
    assert protocolo.RE_DISPOSITIVO.fullmatch(nome)
    assert len(nome) + 1 == dispositivo.constantes()["TAMANHO_DISPOSITIVO"]


def test_ola_do_firmware_tem_os_campos_do_protocolo(dispositivo: Dispositivo) -> None:
    versao_firmware = _constante_cpp(TAREFA_PONTE, "VERSAO_FIRMWARE")
    assert versao_firmware == "0.4.0" == protocolo.VERSAO_PONTE  # Fase 4 nos dois lados
    ola = dispositivo.ola(TOKEN, MAC, firmware=versao_firmware)
    assert ola == (
        f'{{"tipo":"ola","versao":3,"token":"{TOKEN}","dispositivo":"m5s3-3344a1","firmware":"0.4.0"}}'
    )
    assert protocolo.validar_ola(json.loads(ola), TOKEN).dispositivo == "m5s3-3344a1"


def test_token_de_openssl_serve_aos_dois_lados(dispositivo: Dispositivo) -> None:
    c = dispositivo.constantes()
    token = secrets.token_hex(32)
    assert c["TOKEN_MIN_CARACTERES"] <= len(token) <= c["TOKEN_MAX_CARACTERES"]
    assert exigir_token(ConfigServidor(token=token)) == token
    with pytest.raises(ErroConfig):
        exigir_token(ConfigServidor(token="x" * (c["TOKEN_MIN_CARACTERES"] - 1)))
    # Acima do máximo do firmware a placa nunca autenticaria: a ponte recusa.
    assert protocolo.TOKEN_MAX_CARACTERES == c["TOKEN_MAX_CARACTERES"]
    with pytest.raises(ErroConfig):
        exigir_token(ConfigServidor(token="x" * (c["TOKEN_MAX_CARACTERES"] + 1)))
    with pytest.raises(ErroConfig):
        ServidorPonte(BASE, "x" * (c["TOKEN_MAX_CARACTERES"] + 1))


def test_protocolo_md_lista_os_mesmos_codigos() -> None:
    texto = PROTOCOLO_MD.read_text(encoding="utf-8")
    seccao7 = texto.split("## 7.", 1)[1].split("## 8.", 1)[0]
    codigos_md = {int(c) for c in re.findall(r"^\| (\d{4}) \|", seccao7, flags=re.M)}
    # 1011 (erro interno) está na §7 mas fica fora do enum Fecho, de propósito.
    assert codigos_md == {int(f) for f in Fecho} | {modulo_servidor._FECHO_ERRO_INTERNO}
    seccao5 = texto.split("## 5.", 1)[1].split("## 6.", 1)[0]
    bloco = seccao5.split("Códigos de `erro`", 1)[1].split("Exemplos", 1)[0]
    # Só as listas ("- da ligação: ...", "- de um pedido, ..."); a nota v3 sobre
    # `ocupado` em resposta a `conversa_reiniciar` não é uma lista de códigos.
    listas = "\n".join(l for l in bloco.splitlines() if l.startswith("- "))
    assert set(re.findall(r"`([a-z_]+)`", listas)) - {"pedido"} == {str(c) for c in Codigo}


# -------------------------------------------------- Compose e Dockerfile ---

def _bloco_servico(texto: str, nome: str) -> str:
    m = re.search(rf"^  {nome}:\n((?:    .*\n|\s*\n)+)", texto, flags=re.M)
    assert m, f"serviço {nome} não encontrado"
    return m.group(1)


def test_compose_host_mantem_o_endurecimento() -> None:
    texto = COMPOSE.read_text(encoding="utf-8")
    comum = texto.split("x-ponte-comum: &comum", 1)[1].split("\nservices:", 1)[0]
    assert re.search(r"^  read_only: true$", comum, flags=re.M)
    assert re.search(r"^  cap_drop:\n    - ALL$", comum, flags=re.M)
    assert re.search(r"^    - no-new-privileges:true$", comum, flags=re.M)

    ponte_svc = _bloco_servico(texto, "ponte")
    assert "<<: *comum" in ponte_svc
    assert re.search(r"^    network_mode: host$", ponte_svc, flags=re.M)
    for proibido in ("privileged", "cap_add", "ports:", "security_opt", "read_only", "user:", "tmpfs"):
        assert not re.search(rf"^    {proibido}", ponte_svc, flags=re.M), f"o serviço ponte redefine {proibido}"
    assert "PONTE_TOKEN" not in texto.replace("(com PONTE_TOKEN)", "")  # só via env_file

    # Não-root: UID/GID por omissão 1000 e USER na imagem base.
    assert re.search(r"UID: \$\{PONTE_UID:-1000\}", texto)
    docker = DOCKERFILE.read_text(encoding="utf-8")
    base = docker.split("FROM runtime AS base", 1)[1].split("\nFROM ", 1)[0]
    assert re.search(r"^USER \$\{UID\}:\$\{GID\}$", base, flags=re.M)
    assert re.search(r"^ARG UID=1000$", base, flags=re.M)


# ---------------------------------------------------------- sem segredos ---

def test_sem_segredos_nos_ficheiros_do_repositorio() -> None:
    """RF-CFG-08: secrets.h e .env ignorados; os exemplos não têm valores reais."""
    ignorados = subprocess.run(
        ["git", "check-ignore", "firmware/include/secrets.h", "ponte/.env", "ponte/ponte.toml"],
        cwd=RAIZ, capture_output=True, text=True,
    ).stdout.split()
    assert set(ignorados) == {"firmware/include/secrets.h", "ponte/.env", "ponte/ponte.toml"}

    exemplo_h = (FIRMWARE / "include" / "secrets.example.h").read_text(encoding="utf-8")
    token_ex = re.search(r'#define PONTE_TOKEN "([^"]*)"', exemplo_h)
    assert token_ex and not re.fullmatch(r"[0-9a-fA-F]{32,64}", token_ex.group(1))

    env_ex = (RAIZ / "ponte" / ".env.example").read_text(encoding="utf-8")
    assert re.search(r"^PONTE_TOKEN=$", env_ex, flags=re.M)

    # Nenhum ficheiro versionado ou por versionar (não ignorado) define um token.
    ficheiros = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard"],
        cwd=RAIZ, capture_output=True, text=True, check=True,
    ).stdout.split()
    padrao = re.compile(r"PONTE_TOKEN\s*=\s*['\"]?[0-9a-fA-F]{32,}|#define\s+PONTE_TOKEN\s+\"[0-9a-fA-F]{32,}")
    for nome in ficheiros:
        caminho = RAIZ / nome
        if not caminho.is_file() or caminho.stat().st_size > 1_000_000:
            continue
        try:
            conteudo = caminho.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        assert not padrao.search(conteudo), f"possível token em {nome}"
