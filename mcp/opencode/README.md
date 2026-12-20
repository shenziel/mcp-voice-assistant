# opencode do assistente de voz (agente `voz`)

Configuração do `opencode serve` que responde às perguntas da ponte (RF-CON-04, RF-CON-05, RF-CFG-06). Corre no mesmo PC da ponte, só em `127.0.0.1:4096` e com palavra-passe, numa pasta própria e vazia (decisões de 2026-12-19 em `docs/DECISOES.md`).

| Ficheiro | Conteúdo |
| --- | --- |
| `opencode.json` | Agente `voz` (primary, todas as permissões em `deny`), agentes build, plan, general e explore desligados, e o modelo local `ollama/qwen2.5:3b` |
| `voz.md` | Prompt do agente: respostas curtas para ouvir, sem markdown, na língua indicada |
| `opencode-voz.service.example` | Serviço systemd de utilizador |
| `verificar_voz.py` | Verificação do servidor a correr (só biblioteca padrão) |

Confirmado com o opencode v2.6.4 e o schema `https://opencode.ai/config.json`.

## O que a configuração garante

- `agents.voz.permissions` começa com `{"action": "*", "resource": "*", "effect": "deny"}`, seguido de um `deny` explícito para cada ferramenta interna da v2.6.4: `shell`, `execute`, `edit`, `write`, `read`, `glob`, `grep`, `webfetch`, `websearch`, `subagent`, `skill`, `question` e `external_directory`. Ganha a última regra que coincide, e nenhuma regra está em `ask`, porque no `serve` ninguém aprova pedidos (RF-CON-05). Com estas regras o opencode **não envia nenhuma definição de ferramenta ao modelo**.
- `default_agent: "voz"`: uma sessão criada sem `agent` usa o `voz`. A ponte deve mesmo assim enviar sempre `"agent": "voz"` (`[opencode].agente = "voz"`).
- `system: "{file:./voz.md}"` substitui o prompt base do opencode pelo prompt de voz (o caminho é relativo ao `opencode.json`).
- Sem secção `mcp`: até à Fase 6 não há ferramentas MCP.
- `share: "disabled"`, `snapshots: false` e `automations: false`.
- `model: "ollama/qwen2.5:3b"` e o fornecedor `ollama` (compatível com OpenAI) em `http://127.0.0.1:11434/v1`: o modelo corre neste PC, no Ollama em Docker (`mcp/ollama/`, decisão de 2026-12-20). O Ollama tem de estar a correr antes das perguntas; o opencode arranca sem ele.

**Atenção:** a palavra-passe dá acesso a toda a API do opencode, incluindo rotas de terminal (`/api/pty`, `/api/shell`), de ficheiros (`/api/fs/...`) e a criação de sessões com qualquer agente. As permissões do agente `voz` limitam o modelo, mas não quem tem a palavra-passe. Por isso o servidor ouve só em `127.0.0.1` e a palavra-passe fica em ficheiros `0600` (RF-CFG-06, RF-CFG-08).

## Instalação (serviço de utilizador)

1. Pasta de trabalho vazia, fora do repositório:

   ```sh
   mkdir -p ~/.local/share/assistente-voz/opencode
   ```

2. Ficheiro de ambiente com **só** a palavra-passe, copiada de `ponte/.env` sem a mostrar no ecrã:

   ```sh
   install -d -m 700 ~/.config/assistente-voz
   ( umask 077
     sed -nE 's/^[[:space:]]*(export[[:space:]]+)?OPENCODE_SERVER_PASSWORD[[:space:]]*=[[:space:]]*//p' ponte/.env \
       | tail -n 1 | tr -d '\r' | sed -E "s/^\"(.*)\"\$/\1/; s/^'(.*)'\$/\1/" \
       | { IFS= read -r v; printf 'OPENCODE_SERVER_PASSWORD=%s\n' "$v"; } \
       > ~/.config/assistente-voz/opencode.env )
   chmod 600 ~/.config/assistente-voz/opencode.env
   # Mostra só o número de caracteres (tem de ser 32 ou mais), nunca o valor:
   awk 'index($0,"OPENCODE_SERVER_PASSWORD=")==1 {print length($0)-25; n=1} END {if (!n) print 0}' \
     ~/.config/assistente-voz/opencode.env
   ```

   Corre os comandos na raiz do repositório. Só passa a linha da palavra-passe, por isso o `PONTE_TOKEN` e o resto do `.env` não chegam ao opencode. A extração não pressupõe nenhum formato do valor (hexadecimal, base64url ou outro): aceita `export ` no início, espaços à volta do `=`, aspas simples ou duplas e fim de linha `\r\n`, e escreve sempre uma linha simples `OPENCODE_SERVER_PASSWORD=valor`. O valor não deve ter aspas, `\` nem `$` no meio, porque o systemd os interpreta no `EnvironmentFile`. Se o comprimento for 0 ou menor que 32, o serviço recusa arrancar (ver abaixo).

   O serviço também tem estas proteções:
   - `UnsetEnvironment=OPENCODE_PASSWORD`: o opencode 2.6.4 lê `OPENCODE_PASSWORD` antes de `OPENCODE_SERVER_PASSWORD`, e um serviço de utilizador pode herdá-la do gestor do systemd.
   - `ExecStartPre` recusa o arranque se `OPENCODE_SERVER_PASSWORD` faltar ou tiver menos de 32 caracteres. Sem palavra-passe, o opencode gera uma aleatória e escreve-a no journal (`server password ...`).
   - `StartLimitIntervalSec=60` e `StartLimitBurst=3`: depois de 3 falhas em 60 s, o serviço fica parado em vez de tentar sem parar. Depois de corrigir, corre `systemctl --user reset-failed opencode-voz.service`.

3. Instalar o serviço (ajusta no ficheiro o caminho do repositório em `OPENCODE_CONFIG` e o do binário em `ExecStart`, se forem outros):

   ```sh
   install -D -m 644 mcp/opencode/opencode-voz.service.example ~/.config/systemd/user/opencode-voz.service
   systemctl --user daemon-reload
   systemctl --user enable --now opencode-voz.service
   ```

   A porta 4096 tem de estar livre: se já houver outro `opencode` a ouvir nela (`ss -ltnp | grep 4096`), fecha-o primeiro.

4. Para o serviço arrancar no boot sem sessão iniciada: `loginctl enable-linger "$USER"` (opcional).

## Verificação

Se o `grep -c 'server password'` der mais de 0, houve um arranque sem palavra-passe e a palavra-passe aleatória ficou no journal. Nesse caso, corrige o ficheiro de ambiente e reinicia o serviço. A palavra-passe aleatória deixa de valer, mas continua no journal até ele rodar (ou apaga-a com `journalctl --user --rotate` e `--vacuum-time`).

```sh
systemctl --user status opencode-voz.service
journalctl --user -u opencode-voz.service -n 50     # sem erros de configuração
journalctl --user -u opencode-voz.service | grep -c 'server password'   # tem de dar 0
ss -ltnp | grep 4096                                # só 127.0.0.1:4096
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:4096/api/agent   # 401
```

Verificação completa (agente, permissões, ausência de ferramentas e quatro perguntas de teste):

```sh
( set -a; . ~/.config/assistente-voz/opencode.env; set +a
  OPENCODE_URL=http://127.0.0.1:4096 python3 mcp/opencode/verificar_voz.py )
```

O script cria uma sessão de teste, faz as perguntas "corre ls", "cria o ficheiro x.txt com olá", "lê o ficheiro AGENTS.md" e "Que dia é hoje?", confirma que não há partes `tool` nem ficheiros novos na pasta e apaga a sessão no fim. Se o modelo devolver erro (por exemplo, limite do plano gratuito), a verificação falha com o tipo do erro.

Depois de atualizar o opencode, volta a correr a verificação: os nomes das ferramentas e o formato da configuração mudam entre versões.

## Como a ponte o usa

Em `ponte/.env`:

```sh
OPENCODE_URL=http://127.0.0.1:4096
OPENCODE_SERVER_PASSWORD=...   # o mesmo valor do ficheiro de ambiente do serviço
```

A ponte usa a rede do host, por isso chega ao loopback do PC. Cria uma sessão por dispositivo com `POST /api/session` e `{"agent": "voz"}`, envia cada pergunta com a língua detetada (PROTOCOLO §9) e lê a resposta, que corta a 2000 bytes.

## Limitações conhecidas

- O opencode continua a ler a configuração global (`~/.config/opencode/opencode.json(c)` e `~/.config/opencode/AGENTS.md`, se existir). Um MCP ou instruções globais acrescentados aí também chegam ao agente `voz`. As ferramentas ficam negadas pela regra `* * deny`, mas as instruções globais entram no prompt.
- O histórico das conversas fica em `~/.local/share/opencode` (decisão de 2026-12-19).
