# Ollama: modelo local do agente `voz`

O opencode do assistente de voz (`mcp/opencode/`) usa um modelo de linguagem que corre neste PC, no Ollama, em Docker (decisão de 2026-12-20 em `docs/DECISOES.md`; RF-CON-01, RF-CFG-06). A ponte não fala com o Ollama: fala com o opencode, que fala com o Ollama.

```
placa → ponte (Docker, :8765) → opencode-voz (systemd, 127.0.0.1:4096) → Ollama (Docker, 127.0.0.1:11434)
```

## Instalação

Na raiz do repositório:

```sh
docker compose -f mcp/ollama/compose.yaml up -d
docker compose -f mcp/ollama/compose.yaml exec ollama ollama pull qwen2.5:3b   # ~1,9 GB, uma vez
systemctl --user restart opencode-voz.service
( set -a; . ~/.config/assistente-voz/opencode.env; set +a
  OPENCODE_URL=http://127.0.0.1:4096 python3 mcp/opencode/verificar_voz.py )
```

O contentor arranca sozinho com o Docker (`restart: unless-stopped`). Os modelos ficam no volume `assistente-voz-ollama`.

## Configuração (`compose.yaml`)

- **Só no loopback:** a porta é publicada em `127.0.0.1:11434`. O Ollama não tem autenticação, por isso não pode ficar acessível na rede de casa. Qualquer processo deste PC lhe pode chegar.
- **Modelo sempre carregado** (`OLLAMA_KEEP_ALIVE=-1`): ocupa cerca de 2,4 GB de RAM em permanência, mas evita ~35 s de espera na primeira pergunta depois de uma pausa. Depois de reiniciar o PC ou o contentor, a primeira pergunta volta a ser lenta (~10–35 s), porque é ela que carrega o modelo.
- **Um pedido e um modelo de cada vez**, contexto de 8192 tokens e limite de memória de 4 GB.
- **Versão fixa** (tag e digest). Para atualizar: mudar a linha `image`, `up -d` e voltar a correr o `verificar_voz.py`.
- Contentor `read_only`, sem capacidades e com `no-new-privileges`.

## Modelo

`qwen2.5:3b`, escolhido em 2026-12-20 depois de medir neste PC (i3-4160T, 4 threads, 7,7 GB, sem GPU):

- 2 a 9 s por resposta através do opencode; ~7 tokens/s a escrever.
- Respeita o prompt de voz: respostas curtas, recusa ações, diz que não tem dados em tempo real.
- Fraco em factos e com tendência para o português do Brasil (por exemplo, respondeu que uma aranha tem quatro patas).

Para trocar de modelo: `ollama pull <modelo>` no contentor, acrescentá-lo em `provider.ollama.models` e mudar `model` em `mcp/opencode/opencode.json`, reiniciar o `opencode-voz` e voltar a correr a verificação. Modelos de 7B (~5 GB) não cabem bem ao lado do whisper nesta máquina. Para usar um fornecedor na nuvem, basta mudar `model` no `opencode.json` (e fazer `opencode auth login`); a ponte e a placa não mudam.

## Verificação rápida

```sh
docker compose -f mcp/ollama/compose.yaml ps                # healthy
docker compose -f mcp/ollama/compose.yaml exec ollama ollama ps   # qwen2.5:3b, UNTIL Forever (depois da 1.ª pergunta)
ss -ltn | grep 11434                                        # só 127.0.0.1:11434
```
