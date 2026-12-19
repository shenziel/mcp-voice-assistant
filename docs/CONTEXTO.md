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

A Fase 0, a ponte em Docker e as Fases 1, 2 e 3 estão feitas e testadas na placa.

**Fase 2** (RF-PON-01, RF-CFG-01, RF-CFG-02, RF-CFG-04, RF-CFG-05, RF-CFG-08, RF-ERR-02), testada a 2026-12-14 com a ponte em Docker: ligação com token e eco, `ponte.local` por mDNS, ligação mantida pelos pings, religação em 27 s depois de parar a ponte, recusa 4001 com token errado (nova tentativa 30 s depois, token fora do log) e religação depois de desligar o router (RF-ERR-01). Fica por testar a ligação pelo endereço da NVS sem mDNS (RF-CFG-02). Questão em aberto: o limite de 4 ligações da ponte conta ligações sem token (ver `docs/DECISOES.md`).

**Fase 3: áudio e voz para texto** (RF-DIS-01, RF-DIS-02, RF-DIS-03, RF-DIS-04, RF-DIS-05, RF-DIS-07, RF-PON-02, RF-PON-03, RF-PON-04, RF-PON-05, RF-PON-10, RF-ERR-03), com o protocolo **versão 2** (`docs/PROTOCOLO.md`, secção 8). Testada na placa a 2026-12-14 e 2026-12-15, com a ponte em Docker, whisper.cpp `small`, filtro de blocos com fala e segunda passagem em `pt` (ver `docs/DECISOES.md`):

- frases em pt e en, e sussurro: transcrição e língua certas (RF-DIS-01, RF-DIS-03, RF-DIS-07, RF-PON-03, RF-PON-04);
- 30 s seguidos: a placa parou sozinha aos 30,0 s (motivo `maximo`) e a transcrição saiu coerente (RF-DIS-04);
- silêncio: filtrado sem chamar o STT (0 de 33 e 1 de 46 blocos acima de 1500; ruído de fundo 300–750 por bloco), ecrã "Nao percebi" (RF-PON-05);
- toque curto: nada no ecrã (RF-DIS-05);
- ligação perdida a meio: com a placa reiniciada durante a gravação, a ponte descartou o pedido (`tempo_esgotado`, 4005) e a placa religou; com a ponte parada durante "A transcrever", o pedido foi descartado sem áudio guardado, o ecrã mostrou "Repete o pedido" e depois "Ponte indisponivel", e a placa religou 22 s depois de a ponte arrancar (RF-ERR-03);
- o ganho do microfone não precisa de mudar.

Limitação aceite: uma palavra solta ("olá") pode sair com a língua errada; as frases funcionam (ver `docs/DECISOES.md`, 2026-12-15). Questões em aberto que passam para a Fase 4: o STT demora 15–25 s por pedido, e o limite de 4 ligações da ponte conta ligações sem token.

**Agora:** fazer o commit da Fase 3 (é o utilizador que o faz; o workflow nunca faz commit).

**Depois: Fase 4, ligar ao opencode serve** (RF-PON-06, RF-PON-11, RF-CON-01, RF-CON-02, RF-CON-03, RF-CON-04, RF-CON-05, RF-DIS-08, RF-DIS-11, RF-CFG-06, RF-CFG-07, RF-ERR-04, RF-ERR-08). O utilizador decidiu que o log de pedidos da ponte (RF-PON-11) entra nesta fase. A resposta é só texto no ecrã; a voz fica para a Fase 5. A lentidão do STT é candidata a tratar nesta fase, porque soma ao tempo de resposta do opencode (modelo `base` ou opções de compilação do whisper.cpp; ver `docs/DECISOES.md`).

Comando sugerido no Claude Code:

```
/tarefa Fase 4: ligar a ponte ao opencode serve (RF-PON-06, RF-PON-11, RF-CON-01 a RF-CON-05, RF-DIS-08, RF-DIS-11, RF-CFG-06, RF-CFG-07, RF-ERR-04, RF-ERR-08). Primeiro o arquiteto propõe a versão 3 do protocolo (texto da resposta, reinício de conversa, "Ocupado", erro do opencode) e para para aprovação. Depois: sessão do opencode por dispositivo com expiração e reinício pela pressão longa do botão secundário; agente de voz dedicado sem shell nem edição de ficheiros; resposta curta na língua detetada; log de cada pedido (hora, língua, transcrição, duração de cada passo) num ficheiro; resposta no ecrã com scroll pelo botão secundário. Avaliar a lentidão do STT (whisper `base` ou compilação otimizada).
```

Ordem prevista das subtarefas:

1. Agente `arquiteto`: protocolo v3 em `docs/PROTOCOLO.md` e decisões (tempo de expiração da sessão, tempo limite do opencode, formato e rotação do log, agente de voz do opencode), com aprovação do utilizador.
2. Agente `ponte`: lógica pura (protocolo v3, sessões com expiração, log de pedidos) com testes.
3. Agente `ponte`: cliente do `opencode serve` (`OPENCODE_URL`, palavra-passe pelo `.env`), tempo limite e "Ocupado"; testes com servidor opencode falso.
4. Agente `ponte` (opcional): medir e reduzir o tempo do STT.
   - Agente `ponte`: atualizar o anúncio mDNS de `ponte.local` quando o IP da interface muda (ou reanunciar periodicamente), sem reinício e sem encher o log com tracebacks do `zeroconf` (RF-CFG-02, RF-ERR-01; ver `docs/DECISOES.md`, 2026-12-16). O computador da ponte está agora em 192.168.1.103, ainda sem reserva DHCP no router.
5. Agente `firmware`: lógica pura (protocolo v3, scroll do texto, reinício de conversa) com testes `native`.
6. Agente `firmware`: ecrã da resposta, scroll e pressão longa no botão secundário.
7. Agente `revisor`: revisão e teste de integração com o opencode falso.

Fica por configurar fora do repositório: a firewall no computador do opencode, que só deve aceitar a porta 4096 vinda do computador da ponte (RF-CFG-06).

## Documentos no Claude

- Plano por fases: https://claude.ai/artifact/KpYaytBEDKLngNzmY51iJm
- Requisitos funcionais: https://claude.ai/artifact/Ut9dsXj7SVLUidKVx9RYWy
