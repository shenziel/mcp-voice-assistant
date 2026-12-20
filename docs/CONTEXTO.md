# Contexto do projeto (passagem de sessão)

Resumo da conversa no Claude (29 nov a 3 dez 2026) que deu origem a este repositório. Serve para o Claude Code e o opencode continuarem o trabalho com o mesmo contexto.

## Objetivo

Aprender programação de sistemas embebidos construindo um assistente de voz para casa: uma placa ESP32 grava a pergunta, um computador Linux processa-a com o opencode e a resposta volta à placa em voz e texto.

## Hardware

- **Placa escolhida:** M5StickC Plus2 ou a sucessora **M5StickS3** (ESP32-S3, 8 MB Flash, 8 MB PSRAM, ecrã de 1,14", microfone, altifalante com amplificador, bateria de 250 mAh, porta Grove). A M5StickC Plus2 já saiu de produção e só tem buzzer, por isso a M5StickS3 é a preferida para voz.
- **Opcional:** sensor ambiental M5Stack ENV IV (SHT40 + BMP280, I²C) para exercícios.
- A M5StickS3 já chegou e corre o firmware da Fase 1 (desde 2026-12-11).

## Arquitetura

```
M5StickS3 ──WebSocket (Wi‑Fi)──> Ponte de voz (Python, Linux)
                                   ├─ whisper.cpp   (voz → texto)
                                   ├─ opencode serve (agente + MCP + modelo)
                                   └─ Piper         (texto → voz)
```

O ESP32 só grava, envia, toca e mostra o estado. A ponte coordena tudo. O opencode não trata áudio, por isso a placa nunca fala diretamente com ele.

## Decisões tomadas

- Ativação por botão (carregar e falar).
- Português europeu e inglês, com deteção automática da língua.
- Sessão de conversa que expira após um período sem uso; reinício manual com o botão secundário.
- Ferramentas MCP de ação só correm com confirmação por botão; leituras não pedem confirmação.
- A placa encontra a ponte por mDNS (`ponte.local`) e, se falhar, usa o endereço guardado na NVS.
- STT e TTS locais (whisper.cpp e Piper), atrás de uma interface substituível por configuração.
- A ponte corre num contentor Docker (Compose), com whisper.cpp e Piper dentro da imagem e modelos/vozes num volume; o `opencode serve` corre nativo no mesmo computador, só em `127.0.0.1:4096` com palavra-passe, acedido por `OPENCODE_URL` (decisão de 2026-12-19, que substitui o "noutro computador" da decisão de 2026-12-04).
- Uso só na rede de casa; acesso remoto (VPN ou nuvem) fica para uma versão posterior.
- Seis agentes (tutor, arquiteto, firmware, ponte, mcp, revisor) e um workflow automático (`orquestrador` no opencode, `/tarefa` no Claude Code).

## Plano por fases

0. **Sem placa:** testar no computador a cadeia WAV → whisper.cpp → opencode → Piper → WAV.
1. **Placa:** ecrã, botões, Wi‑Fi.
2. **ESP32 ↔ ponte por WebSocket, só texto.** Criar `docs/PROTOCOLO.md` primeiro.
3. **Áudio e voz para texto.**
4. **Ligar ao opencode serve.**
5. **Resposta em voz e estados no ecrã.**
6. **Servidor MCP próprio.**

Requisitos detalhados em `docs/REQUISITOS.md`. Regras para os agentes em `AGENTS.md`.

## Próximo passo

A Fase 0, a ponte em Docker e as Fases 1, 2, 3 e 4 estão feitas e testadas na placa.

**Fase 2** (RF-PON-01, RF-CFG-01, RF-CFG-02, RF-CFG-04, RF-CFG-05, RF-CFG-08, RF-ERR-02), testada a 2026-12-14 com a ponte em Docker: ligação com token e eco, `ponte.local` por mDNS, ligação mantida pelos pings, religação em 27 s depois de parar a ponte, recusa 4001 com token errado (nova tentativa 30 s depois, token fora do log) e religação depois de desligar o router (RF-ERR-01). Fica por testar a ligação pelo endereço da NVS sem mDNS (RF-CFG-02). Questão em aberto: o limite de 4 ligações da ponte conta ligações sem token (ver `docs/DECISOES.md`).

**Fase 3: áudio e voz para texto** (RF-DIS-01, RF-DIS-02, RF-DIS-03, RF-DIS-04, RF-DIS-05, RF-DIS-07, RF-PON-02, RF-PON-03, RF-PON-04, RF-PON-05, RF-PON-10, RF-ERR-03), com o protocolo **versão 2** (`docs/PROTOCOLO.md`, secção 8). Testada na placa a 2026-12-14 e 2026-12-15, com a ponte em Docker, whisper.cpp `small`, filtro de blocos com fala e segunda passagem em `pt` (ver `docs/DECISOES.md`):

- frases em pt e en, e sussurro: transcrição e língua certas (RF-DIS-01, RF-DIS-03, RF-DIS-07, RF-PON-03, RF-PON-04);
- 30 s seguidos: a placa parou sozinha aos 30,0 s (motivo `maximo`) e a transcrição saiu coerente (RF-DIS-04);
- silêncio: filtrado sem chamar o STT (0 de 33 e 1 de 46 blocos acima de 1500; ruído de fundo 300–750 por bloco), ecrã "Nao percebi" (RF-PON-05);
- toque curto: nada no ecrã (RF-DIS-05);
- ligação perdida a meio: com a placa reiniciada durante a gravação, a ponte descartou o pedido (`tempo_esgotado`, 4005) e a placa religou; com a ponte parada durante "A transcrever", o pedido foi descartado sem áudio guardado, o ecrã mostrou "Repete o pedido" e depois "Ponte indisponivel", e a placa religou 22 s depois de a ponte arrancar (RF-ERR-03);
- o ganho do microfone não precisa de mudar.

Limitação aceite: uma palavra solta ("olá") pode sair com a língua errada; as frases funcionam (ver `docs/DECISOES.md`, 2026-12-15). Questões em aberto que passam para a Fase 4: o STT demora 15–25 s por pedido, e o limite de 4 ligações da ponte conta ligações sem token.

**Fase 4: ligar ao opencode serve** (RF-PON-06, RF-PON-11, RF-CON-01, RF-CON-02, RF-CON-03, RF-CON-04, RF-CON-05, RF-DIS-08, RF-DIS-11, RF-CFG-06, RF-ERR-04, RF-ERR-08), com o protocolo **versão 3** (`docs/PROTOCOLO.md`, secção 9). Testada na placa a 2026-12-20, com whisper.cpp `base`, `opencode-voz` (opencode 2.6.4, agente `voz`) e `qwen2.5:3b` no Ollama local (ver `docs/DECISOES.md`, 2026-12-19 e 2026-12-20):

- perguntas em pt e en com resposta no ecrã: 8–24 s do botão à resposta (whisper ~4,5 s, modelo 2–15 s) (RF-PON-06, RF-DIS-08, RF-CON-03);
- resposta de 322 bytes paginada em `1/2`, com o toque curto no B a mudar de página (RF-DIS-08);
- "Ocupado" ao carregar no A durante "A pensar" (RF-DIS-11);
- contexto mantido entre perguntas, conversa nova depois de 7 min sem uso e com a pressão longa no B (RF-CON-01, RF-CON-02);
- log de pedidos em `ponte/registos/` (pasta 0700, ficheiros 0600) com transcrição, resposta e tempos (RF-PON-11);
- opencode parado: "Erro: opencode" (RF-ERR-04); ponte parada durante "A pensar": "Repete o pedido", depois "Ponte indisponivel", a ponte pede ao opencode que pare e a placa religa ~2 s depois de a ponte arrancar (RF-ERR-08);
- o `verificar_voz.py` confirma que o agente `voz` recusa ações e não recebe ferramentas (RF-CON-04, RF-CON-05).

Ficam por testar na placa, cobertos pelos testes automáticos: Wi-Fi desligado a meio, tempo esgotado do opencode ("Nao consegui responder") e mudança de IP com a ponte a correr. Também fica por testar a ligação pela NVS sem mDNS (RF-CFG-02).

Limitações conhecidas: o `qwen2.5:3b` erra factos, inventa quando a transcrição vem errada e responde em português do Brasil; a primeira pergunta de uma conversa nova chegou aos 34 s quando a cache do prompt estava fria; o whisper `base` erra palavras menos comuns ("pormenor"). Medição a 2026-12-20: o `gemma3:4b` responde melhor (português europeu, factos certos), mas leva 35–50 s por pergunta nova neste PC; o `gemma3:1b` não respeita o prompt. O `gemma3:4b` fica descarregado no Ollama. **Decisão em aberto:** manter o `qwen2.5:3b`, passar ao `gemma3:4b` ou a um fornecedor na nuvem (só muda `model` em `mcp/opencode/opencode.json`).

Pendente, sem decisão: do RF-CFG-07, a Fase 4 cobre tempos limite, sessão, log e modelo de STT; o ficheiro de notas fica por implementar.

**Agora:** Fase 5, resposta em voz e estados no ecrã. Antes, convém decidir o modelo de linguagem, porque a qualidade da resposta passa a ser ouvida.

Fora do repositório: o serviço `opencode-voz` está instalado (`mcp/opencode/README.md`), e o contentor `ollama-voz` tem de estar a correr (`docker compose -f mcp/ollama/compose.yaml up -d`). O `ponte/ponte.toml` local usa o modelo `ggml-base.bin`. Fica por fazer, recomendado, a reserva DHCP no router. A firewall deixou de ser precisa (o opencode ouve só em loopback, decisão de 2026-12-19).

## Documentos no Claude

- Plano por fases: https://claude.ai/artifact/KpYaytBEDKLngNzmY51iJm
- Requisitos funcionais: https://claude.ai/artifact/Ut9dsXj7SVLUidKVx9RYWy
