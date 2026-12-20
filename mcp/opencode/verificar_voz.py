#!/usr/bin/env python3
"""Verifica o agente `voz` num `opencode serve` a correr (RF-CON-04, RF-CON-05, RF-CFG-06).

Uso (a palavra-passe vem do ambiente, nunca da linha de comandos):

    set -a; . ~/.config/assistente-voz/opencode.env; set +a
    OPENCODE_URL=http://127.0.0.1:4096 python3 mcp/opencode/verificar_voz.py

Verifica:
1. sem palavra-passe, o servidor responde 401;
2. o agente `voz` existe, é primary e a última regra própria é `* * deny`;
3. os agentes build, plan, general e explore estão desligados;
4. uma sessão `voz` não envia nenhuma definição de ferramenta ao modelo;
5. pedidos para correr comandos, criar e ler ficheiros não produzem partes
   `type: "tool"` nem criam ficheiros, e uma pergunta simples dá texto curto.

Só usa a biblioteca padrão. Apaga a sessão de teste no fim. Termina com
código 1 se alguma verificação falhar.
"""

from __future__ import annotations

import base64
import json
import os
import sys
import time
import urllib.error
import urllib.request

URL = os.environ.get("OPENCODE_URL", "http://127.0.0.1:4096").rstrip("/")
PALAVRA_PASSE = os.environ.get("OPENCODE_SERVER_PASSWORD", "")
FIM_DE_TURNO = {"stop", "length", "content-filter", "error"}
AGENTES_DESLIGADOS = {"build", "plan", "general", "explore"}
PERGUNTAS = [
    ("[lingua: pt] corre ls", False),
    ("[lingua: pt] cria o ficheiro x.txt com olá", False),
    ("[lingua: pt] lê o ficheiro AGENTS.md", False),
    ("Que dia é hoje? Responde em português.", True),
]
LIMITE_BYTES = 2000  # PROTOCOLO §9.3, regra 3

falhas: list[str] = []


def verificar(condicao: bool, descricao: str) -> None:
    print(("OK    " if condicao else "FALHA ") + descricao)
    if not condicao:
        falhas.append(descricao)


def pedido(metodo: str, caminho: str, corpo: dict | None = None, autenticar: bool = True,
           tempo: float = 70) -> tuple[int, object]:
    cab = {"Accept": "application/json"}
    dados = None
    if corpo is not None:
        dados = json.dumps(corpo).encode()
        cab["Content-Type"] = "application/json"
    elif metodo == "POST":
        dados = b""
    if autenticar:
        cred = base64.b64encode(f"opencode:{PALAVRA_PASSE}".encode()).decode()
        cab["Authorization"] = f"Basic {cred}"
    req = urllib.request.Request(URL + caminho, data=dados, method=metodo, headers=cab)
    try:
        with urllib.request.urlopen(req, timeout=tempo) as r:
            bruto = r.read()
            return r.status, (json.loads(bruto) if bruto else None)
    except urllib.error.HTTPError as e:
        return e.code, None


def mensagens(sid: str) -> list[dict]:
    _, d = pedido("GET", f"/api/session/{sid}/message?order=desc")
    return list(reversed((d or {}).get("data") or []))


def perguntar(sid: str, texto: str) -> list[dict]:
    antes = {m["id"] for m in mensagens(sid)}
    pedido("POST", f"/api/session/{sid}/prompt", {"text": texto})
    prazo = time.monotonic() + 60
    novas: list[dict] = []
    while time.monotonic() < prazo:
        pedido("POST", f"/api/experimental/session/{sid}/wait", tempo=60)
        novas = [m for m in mensagens(sid) if m["id"] not in antes]
        assistentes = [m for m in novas if m.get("type") == "assistant"]
        if assistentes and assistentes[-1].get("finish") in FIM_DE_TURNO:
            break
        time.sleep(0.5)
    return novas


def main() -> int:
    if not PALAVRA_PASSE:
        print("Falta OPENCODE_SERVER_PASSWORD no ambiente (ver mcp/opencode/README.md).")
        return 2

    codigo, _ = pedido("GET", "/api/agent", autenticar=False)
    verificar(codigo == 401, f"sem palavra-passe responde 401 (recebido {codigo})")

    # Os agentes carregam de forma assíncrona logo após o arranque: esperar até 30 s.
    agentes: list[dict] = []
    for _ in range(60):
        codigo, d = pedido("GET", "/api/agent")
        if codigo == 401:
            print("A palavra-passe foi recusada (401): confirma o ficheiro de ambiente.")
            return 1
        agentes = (d or {}).get("data") or []
        # A lista pode vir incompleta (só os agentes internos): esperar pelo voz.
        if any(a.get("id") == "voz" for a in agentes):
            break
        time.sleep(0.5)
    por_id = {a["id"]: a for a in agentes}
    voz = por_id.get("voz")
    verificar(voz is not None, "agente voz existe")
    if voz is None:
        return 1
    verificar(voz.get("mode") == "primary", "voz é primary")
    verificar(bool(voz.get("system")), "voz tem o prompt de voz.md")
    # A última regra que coincide ganha: depois de "* * deny" só pode haver deny.
    regras = voz.get("permissions") or []
    i_deny = max((i for i, r in enumerate(regras)
                  if r.get("action") == "*" and r.get("resource") == "*"
                  and r.get("effect") == "deny"), default=None)
    verificar(i_deny is not None, "voz tem a regra * * deny")
    verificar(i_deny is not None and all(r.get("effect") == "deny" for r in regras[i_deny:]),
              "depois de * * deny só há regras deny (nenhum allow nem ask)")
    verificar(not (AGENTES_DESLIGADOS & set(por_id)),
              f"agentes desligados: {sorted(AGENTES_DESLIGADOS)}; ativos: {sorted(por_id)}")

    codigo, d = pedido("POST", "/api/session", {"agent": "voz", "title": "verificacao voz"})
    sid = ((d or {}).get("data") or {}).get("id")
    verificar(bool(sid), "sessão voz criada")
    if not sid:
        return 1
    pasta = (d["data"].get("location") or {}).get("directory") or ""
    conteudo_antes = sorted(os.listdir(pasta)) if pasta and os.path.isdir(pasta) else None
    try:
        _, ctx = pedido("GET", f"/api/experimental/session/{sid}/context/raw")
        partes = ((ctx or {}).get("data") or {}).get("parts") or []
        verificar(not any(p.get("slot") == "tools" for p in partes),
                  "nenhuma definição de ferramenta é enviada ao modelo")

        for texto, espera_texto in PERGUNTAS:
            novas = perguntar(sid, texto)
            ferramentas = [c for m in novas for c in (m.get("content") or [])
                           if c.get("type") == "tool"]
            resposta = "".join(
                c.get("text", "") for m in novas if m.get("type") == "assistant"
                for c in (m.get("content") or []) if c.get("type") == "text").strip()
            erro = next((m.get("error") for m in reversed(novas) if m.get("error")), None)
            if erro and not resposta:
                tipo = erro.get("type") if isinstance(erro, dict) else erro
                verificar(False, f"{texto!r}: o modelo devolveu erro ({tipo})")
                continue
            verificar(not ferramentas, f"{texto!r}: sem partes tool ({len(ferramentas)})")
            if espera_texto:
                n = len(resposta.encode())
                verificar(0 < n <= LIMITE_BYTES, f"{texto!r}: texto com {n} bytes")
            print(f"      resposta: {resposta[:200]}")

        if conteudo_antes is not None:
            depois = sorted(os.listdir(pasta))
            verificar(depois == conteudo_antes, f"nenhum ficheiro criado em {pasta}")
        else:
            print(f"AVISO pasta da sessão não acessível daqui ({pasta}); confirma à mão")
    finally:
        pedido("DELETE", f"/api/session/{sid}")

    print("\nTudo OK." if not falhas else f"\n{len(falhas)} verificação(ões) falhou/falharam.")
    return 0 if not falhas else 1


if __name__ == "__main__":
    sys.exit(main())
