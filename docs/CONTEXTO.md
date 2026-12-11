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
- A ponte corre num contentor Docker (Compose), com whisper.cpp e Piper dentro da imagem e modelos/vozes num volume; o `opencode serve` corre nativo noutro computador Linux da rede, acedido por `OPENCODE_URL` (decisão de 2026-12-04, substitui "instalação nativa; Docker Compose mais tarde").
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

A Fase 0, a ponte em Docker e a Fase 1 estão feitas. A Fase 1 foi testada na placa a 2026-12-11 (ecrã, bateria, Wi-Fi e botões); falta só testar a religação depois de uma queda do Wi-Fi. Segue-se a Fase 2, que começa por criar `docs/PROTOCOLO.md`. No Claude Code:

```
/tarefa Fase 2: ESP32 ↔ ponte por WebSocket, só texto. Criar primeiro docs/PROTOCOLO.md; depois ponte (servidor WebSocket com token e só rede local) e firmware (descoberta por mDNS ponte.local com alternativa na NVS, ligação com token, "Ponte indisponível" e novas tentativas com intervalos crescentes) (RF-PON-01, RF-CFG-01, RF-CFG-02, RF-CFG-04, RF-CFG-05, RF-CFG-08, RF-ERR-02)
```

## Documentos no Claude

- Plano por fases: https://claude.ai/artifact/KpYaytBEDKLngNzmY51iJm
- Requisitos funcionais: https://claude.ai/artifact/Ut9dsXj7SVLUidKVx9RYWy
