# Assistente de voz ESP32 + opencode

Assistente de voz para casa: uma M5StickS3 (ESP32-S3) grava a pergunta enquanto o botão está carregado e envia o áudio a uma ponte em Python no Linux. A ponte transcreve com o whisper.cpp, envia o texto ao `opencode serve`, converte a resposta em voz com o Piper e devolve-a à placa.

Os requisitos estão em `docs/REQUISITOS.md`. Cada alteração deve indicar os requisitos que cobre (por exemplo, RF-DIS-03).

## Estrutura do repositório

| Pasta | Conteúdo | Agente responsável |
| --- | --- | --- |
| `firmware/` | Código da M5StickS3 (PlatformIO ou ESP-IDF) | `firmware` |
| `ponte/` | Ponte de voz em Python (WebSocket, STT, TTS, opencode) | `ponte` |
| `mcp/` | Servidor MCP com as ferramentas do assistente e a configuração do opencode para a voz (agente `voz`) | `mcp` |
| `tests/` | Testes de integração entre componentes | `revisor` |
| `docs/` | Requisitos, protocolo e decisões | `arquiteto` |

## Agentes

| Agente | Quando usar | Pode editar |
| --- | --- | --- |
| `tutor` | Para aprender um conceito ou perceber um erro | Nada |
| `arquiteto` | Para planear uma fase, mudar o protocolo ou registar uma decisão | `docs/` |
| `firmware` | Para implementar código da placa | `firmware/` |
| `ponte` | Para implementar a ponte de voz | `ponte/` |
| `mcp` | Para implementar ferramentas MCP | `mcp/` |
| `revisor` | Para rever alterações e escrever testes | Pastas de testes |
| `orquestrador` | Para levar uma tarefa até ao fim de forma automática | Nada |

## Workflow automático

O `orquestrador` coordena os outros agentes: `arquiteto` define a tarefa → `firmware`, `ponte` ou `mcp` implementa → `revisor` revê e testa → correções, no máximo 3 ciclos → relatório final.

- No opencode, escolhe o agente `orquestrador` e descreve a tarefa.
- No Claude Code, usa o comando `/tarefa <descrição>`.

O workflow nunca faz commit, push nem grava na placa, e para para pedir aprovação antes de mudar `docs/PROTOCOLO.md`. Usa o `tutor` sempre que quiseres perceber o que foi feito.

## Decisões já tomadas

- Ativação por botão (carregar e falar).
- Português europeu e inglês, com deteção automática da língua.
- Sessão de conversa que expira após um período sem uso; reinício manual com o botão secundário.
- Ferramentas MCP de ação só correm com confirmação por botão; leituras não pedem confirmação.
- A placa encontra a ponte por mDNS (`ponte.local`) e, se falhar, usa o endereço guardado na NVS.
- STT e TTS locais (whisper.cpp e Piper), substituíveis por configuração.
- A ponte corre num contentor Docker (Compose, em `ponte/`, com `network_mode: host`), com whisper.cpp e Piper na imagem e modelos/vozes num volume. O `opencode serve` corre nativo no mesmo computador, a ouvir só em `127.0.0.1:4096` com palavra-passe, numa pasta própria fora do repositório, e a ponte acede-lhe por `OPENCODE_URL` (`http://127.0.0.1:4096`).
- O modelo de linguagem do agente `voz` corre localmente no Ollama, em Docker (`mcp/ollama/`, só em `127.0.0.1:11434`); trocar de modelo ou de fornecedor é só mudar `model` em `mcp/opencode/opencode.json`.
- Uso só na rede de casa; acesso remoto fica para uma versão posterior.

## Regras para todos os agentes

- `docs/PROTOCOLO.md` é o contrato entre `firmware/` e `ponte/`. Só o `arquiteto` o altera.
- Nenhum segredo (palavras-passe, tokens, endereços) no código ou no repositório: usa NVS, `secrets.h` ou `.env`, todos no `.gitignore`.
- Mantém as alterações pequenas e dentro da tua pasta.
- Responde em português europeu.
