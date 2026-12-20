# Ponte de voz (Fases 0, 2 e 3)

Núcleo da ponte: recebe um WAV, transcreve-o (whisper.cpp), envia o texto ao `opencode serve` e devolve a resposta falada em WAV (Piper). Na Fase 2 junta-se o servidor WebSocket (`docs/PROTOCOLO.md`) com `ola`, `eco` e `ping` e o anúncio mDNS de `ponte.local` (secção 6). Na Fase 3 o protocolo passa à **versão 2**: a placa envia o áudio da pergunta em frames binários e a ponte devolve a transcrição e a língua (secção 7). A ponte aceita só a versão 2.

Requisitos cobertos (parcialmente): RF-PON-01 a RF-PON-05 (pedidos de áudio e transcrição, Fase 3), RF-DIS-04 e RF-DIS-05 (limites de duração verificados na ponte), RF-ERR-03 (ligação perdida durante um pedido), RF-PON-03 (deteção pt/en), RF-PON-05 ("Não percebi" sem chamar o opencode), RF-PON-06 (resposta curta na língua detetada), RF-PON-07 (voz da mesma língua), RF-PON-10 (motores por configuração), RF-CFG-07 (ficheiro de configuração), RF-CFG-08 (segredos fora do repositório), RF-ERR-04 (tempo limite do opencode).

A CLI da Fase 0 só usa a biblioteca padrão do Python 3.12. O servidor da Fase 2 usa `websockets==17.4` e `zeroconf==0.154.1` (com `ifaddr==0.2.0`), fixados em `requirements.txt` e, com hashes, em `requirements.lock.txt` (imagem Docker). O pytest só é preciso para os testes.

## 1. Instalar os motores

- **whisper.cpp**: compila o projeto (`cmake -B build && cmake --build build -j`), põe `build/bin/whisper-cli` no `PATH` e descarrega um modelo multilíngue (por exemplo `ggml-small.bin`) para `ponte/modelos/`.
- **Piper**: instala o binário `piper` (versão C++ ou `pip install piper-tts` num venv) e descarrega as vozes `.onnx` + `.onnx.json` para `ponte/vozes/` (por exemplo `pt_PT-tugão-medium` e `en_GB-alba-medium`).
- **opencode**: `opencode serve --port 4096`, com a palavra-passe definida em `OPENCODE_SERVER_PASSWORD` (sem ela, o opencode gera uma palavra-passe aleatória a cada arranque). Versão testada: 2.6.4, que lê a palavra-passe de `OPENCODE_PASSWORD` e, se faltar, de `OPENCODE_SERVER_PASSWORD`. A ponte lê `OPENCODE_SERVER_PASSWORD` (e `OPENCODE_PASSWORD` só se faltar); define só `OPENCODE_SERVER_PASSWORD` dos dois lados para não haver dúvidas. A ponte usa o agente `[opencode].agente` (por omissão `voz`, sem ferramentas; ver `mcp/opencode`).

`modelos/`, `vozes/` e os `*.wav` estão no `ponte/.gitignore`.

## 2. Configurar

```bash
cp ponte/ponte.toml.example ponte/ponte.toml   # motores, caminhos, vozes, URL, tempo limite
cp ponte/.env.example ponte/.env               # OPENCODE_SERVER_PASSWORD e PONTE_TOKEN
```

`ponte.toml` e `.env` são ignorados pelo git. Para trocar de motor, basta mudar `[motores].stt` / `[motores].tts` (`whispercpp`, `piper` ou `falso`). `OPENCODE_URL` substitui o `[opencode].url`.

API do opencode usada (versão testada: opencode 2.6.4, validada a 2026-12-19; autenticação Basic com o utilizador `opencode`): `POST /api/session` (com `agent`), `POST /api/session/{id}/prompt`, `POST /api/experimental/session/{id}/wait`, `GET /api/session/{id}/message` e `POST /api/session/{id}/interrupt` (quando se esgota o tempo). Cada pergunta vai ao agente como `[lingua: pt] <transcrição>` ou `[lingua: en] <transcrição>` (`conversas.formatar_pergunta`).

## 3. Testes

```bash
cd ponte
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt   # inclui websockets e zeroconf
source .venv/bin/activate
python3 -m pytest -q -rs
```

Os testes usam motores falsos e um servidor opencode falso. Os do servidor WebSocket (`test_servidor.py` e, para os pedidos de áudio, `test_servidor_audio.py`) ligam-se só a `127.0.0.1`, numa porta livre, com tempos reduzidos; os do mDNS (`test_anuncio.py`) não usam a rede. Os testes marcados `integracao` são saltados, com a razão indicada, quando faltam `whisper-cli`, `piper`, `ffmpeg`, os modelos ou vozes, ou o servidor em `OPENCODE_URL`. Para correr só esses: `python3 -m pytest -m integracao -rs`.

**Testes reais do opencode.** Só correm com `PONTE_TESTES_REAIS=1` explícito (por exemplo `PONTE_TESTES_REAIS=1 python3 -m pytest -m integracao -rs`), porque o `.env.example` aponta o `OPENCODE_URL` para o `opencode-voz` real (`127.0.0.1:4096`): cada teste cria sessões que ficam no histórico do opencode (a ponte nunca as apaga) e gasta pedidos ao fornecedor do modelo. Sem a variável, são saltados. Fora dos testes `integracao`, uma proteção no `conftest.py` faz falhar qualquer teste que tente chegar à porta 4096.

## 4. CLI

A partir da raiz do repositório:

```bash
ffmpeg -i pergunta.m4a -ar 16000 -ac 1 -c:a pcm_s16le exemplo_pt.wav   # entrada: 16 kHz, mono, 16 bits
python3 -m ponte exemplo_pt.wav saida.wav [--config ponte/ponte.toml]
```

A CLI mostra a transcrição, a língua e a resposta, e grava `saida.wav`. Códigos de saída: 0 = ok ou "Não percebi"; 1 = o opencode falhou ou esgotou o tempo (o WAV traz a mensagem de falha); 2 = erro de configuração, de áudio ou de motor.

## 5. Docker

A ponte inteira (Python, `whisper-cli` e `piper`) corre num contentor (decisão de 2026-12-04 em `docs/DECISOES.md`). Todos os ficheiros estão em `ponte/`: `Dockerfile`, `compose.yaml`, `.dockerignore` e `scripts/descarregar_modelos.sh`. O código da ponte é o mesmo; só muda onde os binários estão instalados.

Versões fixadas: whisper.cpp `v1.9.6` (o build verifica o commit `96ec4d98…`; compilado estático, `GGML_NATIVE=OFF`, `whisper-cli --version` mostra `1.9.6`), imagem `python:3.12.16-slim-bookworm` fixada por digest, e todos os pacotes Python (incluindo os transitivos) com versão exata e hash: `requirements-piper.lock.txt` (venv `/opt/piper`: `piper-tts==1.9.0`, `onnxruntime==1.32.0`, …), `requirements.lock.txt` (Python do sistema: `websockets==17.4`, `zeroconf==0.154.1`, `ifaddr==0.2.0`) e `requirements-dev.lock.txt` (pytest do alvo `dev`). O `.venv` do host continua a usar `requirements-dev.txt`.

Modelos, vozes, `ponte.toml` e `.env` **não** entram na imagem: são montados pelo `compose.yaml` (modelos, vozes e `ponte.toml` só de leitura). Para trocar de voz ou modelo, basta editar `ponte/ponte.toml`, sem rebuild (RF-PON-10, RF-CFG-07). Os segredos chegam só por `env_file` (RF-CFG-08). O contentor corre com um utilizador sem privilégios, sistema de ficheiros só de leitura e `/tmp` em memória. A imagem `base` só leva o código de execução (sem `tests/`, `scripts/` nem `README.md`) e, por omissão, corre o servidor WebSocket (secção 6).

Notas:

- O `env_file` com `required: false` exige Docker Compose ≥ 2.24 (`docker compose version`); versões anteriores rejeitam o `compose.yaml`.
- O `ponte.toml` é montado como ficheiro único (bind mount de ficheiro). Editores que gravam um ficheiro novo e o renomeiam por cima do original (vim, `sed -i`, muitos IDE) mudam o inode, e um contentor **já a correr** continua a ver a versão antiga até ser reiniciado. Na CLI (`run --rm`) isto não se nota; na Fase 2, com a ponte sempre a correr, reinicia o contentor depois de editar.
- As variáveis do `.env` (incluindo `OPENCODE_SERVER_PASSWORD`) ficam visíveis em `docker inspect` e em `/proc/<pid>/environ` para quem tiver acesso ao Docker do host (pertencer ao grupo `docker` equivale a ser root).

### 5.1. Preparar (uma vez)

A partir da raiz do repositório:

```bash
cp ponte/.env.example ponte/.env               # OPENCODE_SERVER_PASSWORD e OPENCODE_URL=http://<ip-do-servidor>:4096
cp ponte/ponte.toml.example ponte/ponte.toml   # os caminhos modelos/... e vozes/... servem tal como estão
ponte/scripts/descarregar_modelos.sh           # ~0,6 GB; verifica SHA-256; cria ponte/trabalho/ e ponte/registos/ (0700)
```

O script é idempotente (não volta a descarregar o que já tem o checksum certo) e falha se algum SHA-256 não bater. O `compose.yaml` recusa arrancar se faltar `ponte.toml`, `modelos/`, `vozes/`, `trabalho/` ou `registos/` (em vez de o Docker criar pastas vazias com dono root). O `.env` é opcional para o compose, mas sem ele a ponte não tem palavra-passe nem o endereço do opencode.

### 5.2. Build

```bash
docker compose -f ponte/compose.yaml build
```

O utilizador do contentor tem UID/GID 1000 por omissão. Se o teu for outro (`id -u`), usa `PONTE_UID=$(id -u) PONTE_GID=$(id -g) docker compose -f ponte/compose.yaml build`, para os ficheiros em `ponte/trabalho/` ficarem com o teu dono.

**Extensões da CPU do whisper.cpp.** O build arg `WHISPER_CPU` escolhe como o `whisper-cli` é compilado: `avx2` (omissão; AVX, AVX2, FMA, F16C e BMI2, para qualquer x86-64 com AVX2, ou seja Intel Haswell/2013, AMD Excavator/2015 ou mais recentes), `generico` (só SSE, para CPUs sem AVX2, cerca de 6 vezes mais lento) ou `nativo` (`-march=native` da máquina do build). Exemplo: `WHISPER_CPU=generico docker compose -f ponte/compose.yaml build`. Confirma a CPU com `grep -o -w -E 'avx2|fma|f16c' /proc/cpuinfo | sort -u`. Numa CPU sem AVX2, a imagem `avx2` faz o `whisper-cli` morrer com SIGILL, e a ponte responde `stt_falhou`. A variante fica na etiqueta `ponte.whisper_cpu` da imagem (`docker inspect`).

**Log de pedidos (RF-PON-11).** O serviço `ponte` escreve em `ponte/registos/` (montada rw; o resto do contentor é só de leitura) um ficheiro JSON Lines por dia, `pedidos-AAAA-MM-DD.jsonl`, com hora, dispositivo, pedido, língua, transcrição, texto da resposta, resultado (`resposta`, o código do erro, `cancelado` ou `ligacao_perdida`) e durações em ms (gravação, STT, opencode, total). Nunca guarda áudio, token nem palavra-passe. **Atenção à privacidade:** fica lá o que foi dito em casa e o que o assistente respondeu; por isso a pasta é 0700, os ficheiros 0600 e os que têm mais de 14 dias são apagados (`[registo].dias`). Consultar: `jq . ponte/registos/pedidos-$(date +%F).jsonl`. As sessões do opencode nunca são apagadas pela ponte e ficam no histórico do próprio opencode (`~/.local/share/opencode`).

### 5.3. CLI

O contentor só vê a pasta `ponte/trabalho/` (montada em `/trabalho`):

```bash
cp exemplo_pt.wav ponte/trabalho/entrada.wav   # 16 kHz, mono, 16 bits
docker compose -f ponte/compose.yaml run --rm ponte python3 -m ponte /trabalho/entrada.wav /trabalho/saida.wav
```

A resposta fica em `ponte/trabalho/saida.wav`. Os códigos de saída são os da secção 4.

### 5.4. Testes

```bash
docker compose -f ponte/compose.yaml run --rm testes python3 -m pytest ponte/tests -rs
```

A imagem `testes` (alvo `dev`) junta o pytest e o ffmpeg, em camadas anteriores ao código: mudar código só refaz as últimas camadas. O serviço `testes` monta `ponte/tests/` só de leitura por cima dos testes da imagem, por isso mudar **testes** não exige rebuild; mudar o **código** da ponte exige (`docker compose -f ponte/compose.yaml build testes`). Com os modelos e as vozes montados, os testes de integração do whisper.cpp e do Piper correm; o do opencode é saltado se o servidor em `OPENCODE_URL` não responder.

### 5.5. Ligação ao opencode (RF-CFG-06)

O `opencode serve` não corre em Docker: fica noutro computador Linux da rede de casa. Nesse computador:

```bash
export OPENCODE_SERVER_PASSWORD='…'            # a mesma que está no ponte/.env
opencode serve --hostname 0.0.0.0 --port 4096
```

Com `--hostname 0.0.0.0` o opencode fica acessível a toda a rede, por isso a firewall dessa máquina só deve aceitar a porta 4096 vinda do computador da ponte (troca `192.168.1.20` pelo IP dele):

```bash
sudo ufw default deny incoming
sudo ufw allow OpenSSH                         # só se acederes a essa máquina por SSH
sudo ufw allow from 192.168.1.20 to any port 4096 proto tcp
sudo ufw enable
sudo ufw status numbered
```

No `ponte/.env`, `OPENCODE_URL=http://<ip-do-servidor>:4096`. Se o opencode não responder, a CLI termina com a mensagem de falha e código 1 depois de `[opencode].tempo_limite` segundos (RF-ERR-04).

## 6. Servidor WebSocket e mDNS (Fase 2)

Requisitos: RF-PON-01 (protocolo dispositivo ↔ ponte), RF-CFG-01 (descoberta por mDNS), RF-CFG-04 (token), RF-CFG-05 (só rede local), RF-CFG-08 (segredos fora do repositório). O contrato é `docs/PROTOCOLO.md` (versão 2; a ponte recusa a versão 1 com 4002).

### 6.1. Token

```bash
openssl rand -hex 32          # 64 caracteres hexadecimais
```

Põe o valor em `ponte/.env` (`PONTE_TOKEN=…`) e o mesmo valor em `PONTE_TOKEN` no `firmware/include/secrets.h`. Ambos os ficheiros são ignorados pelo git (`git check-ignore ponte/.env` confirma). O servidor recusa arrancar (código de saída 2) se `PONTE_TOKEN` faltar ou tiver menos de 32 caracteres. O token nunca é escrito no log: o logger interno do `websockets` fica preso em INFO, porque em DEBUG escreveria o conteúdo dos frames.

### 6.2. Configuração

Tabela `[servidor]` do `ponte.toml` (ver `ponte.toml.example`): `escuta` (`""` = todas as interfaces), `porta` (8765), `caminho` (`/ws`), `redes_permitidas`, `max_ligacoes` (4), `tempo_ola` (5 s), `tempo_inativo` (45 s), `anunciar_mdns` e `nome_mdns` (`ponte` → `ponte.local`).

`redes_permitidas` deve ser a sub-rede de casa (o exemplo usa `192.168.1.0/24`, `127.0.0.0/8` e `::1/128`; confirma a tua com `ip -4 addr`). Sem a chave, a omissão são todas as redes privadas mais localhost. Origens fora da lista recebem HTTP 403 antes do upgrade, e a recusa fica no log com o IP e a hora.

### 6.3. Arrancar

Sem Docker, a partir da raiz do repositório:

```bash
ponte/.venv/bin/python -m ponte.servidor [--config ponte/ponte.toml]
```

Em Docker (o serviço `ponte` usa `network_mode: host`, por isso não há `ports`; a porta 8765 abre diretamente no anfitrião):

```bash
docker compose -f ponte/compose.yaml build ponte
docker compose -f ponte/compose.yaml up -d ponte
docker compose -f ponte/compose.yaml logs -f ponte
docker compose -f ponte/compose.yaml down          # parar (fecha as ligações com 1001)
```

A CLI da Fase 0 continua disponível: `python3 -m ponte entrada.wav saida.wav` (e, em Docker, `docker compose -f ponte/compose.yaml run --rm ponte python3 -m ponte …`).

Se o anfitrião tiver firewall (`ufw`), abre a porta 8765/tcp e o mDNS (5353/udp) só para a rede de casa, por exemplo `sudo ufw allow from 192.168.1.0/24 to any port 8765 proto tcp` e `sudo ufw allow from 192.168.1.0/24 to any port 5353 proto udp`.

### 6.4. Verificar

Noutro computador da rede (ou no próprio), com o `avahi-utils` instalado:

```bash
avahi-resolve -n ponte.local                 # deve mostrar o IP da ponte
avahi-browse -rt _ponte-voz._tcp             # "Ponte de voz", porta 8765, txt = ["caminho=/ws" "versao=2"]
```

O anúncio usa só os IPv4 das interfaces físicas (ignora `docker0`, `br-*`, `veth*`, …). Se nenhum for encontrado, ou o mDNS falhar, a ponte arranca na mesma e regista o problema no log: a placa usa então o `host` da NVS (RF-CFG-02). Para desligar o anúncio: `anunciar_mdns = false`.

Os IPv4 anunciados são lidos só no arranque da ponte. Faz uma reserva DHCP no router para o computador da ponte, para o IP não mudar (e para o `host` guardado na NVS continuar certo, RF-CFG-02). Se o IP mudar mesmo assim, reinicia a ponte (`docker compose restart ponte`, ou volta a correr `python3 -m ponte.servidor`) para o mDNS anunciar o endereço novo.

Teste rápido do WebSocket a partir da máquina da ponte (com o venv):

```bash
ponte/.venv/bin/python - <<'PY'
import asyncio, json, os
from websockets.asyncio.client import connect
async def main():
    async with connect("ws://127.0.0.1:8765/ws") as ws:
        await ws.send(json.dumps({"tipo": "ola", "versao": 2, "token": os.environ["PONTE_TOKEN"], "dispositivo": "teste-pc"}))
        print(await ws.recv())
        await ws.send('{"tipo":"eco","texto":"ola","id":1}')
        print(await ws.recv())
asyncio.run(main())
PY
```

(Corre com `PONTE_TOKEN` no ambiente, por exemplo `set -a; . ponte/.env; set +a`.)

## 7. Pedidos de áudio e transcrição (Fase 3)

Requisitos: RF-PON-01 a RF-PON-05, RF-PON-10, RF-DIS-04 e RF-DIS-05 (verificação na ponte), RF-ERR-03. O contrato é a secção 8 de `docs/PROTOCOLO.md`.

### 7.1. Como funciona

- A placa envia `audio_inicio`, o áudio em frames binários (PCM s16le, 16 kHz, mono, blocos de 3200 bytes = 100 ms) e `audio_fim`. A ponte responde `estado` (`a_transcrever`) e depois exatamente uma mensagem terminal: `transcricao` (texto e `lingua` `pt`/`en`) ou `erro` com o `pedido` (`nao_percebi`, `audio_curto`, `audio_longo`, `audio_invalido`, `ocupado`, `tempo_esgotado`, `stt_falhou`).
- Limites fixos do protocolo (não são configuração): mínimo 0,5 s (16 000 bytes), máximo 30,5 s (976 000 bytes), 5 s sem blocos durante a gravação e 120 s para o STT.
- A lógica dos pedidos está em `pedidos.py` (pura, testada sem rede). O servidor corre o STT numa tarefa à parte, por isso continua a responder a `ping` enquanto transcreve.
- O motor de STT vem de `[motores].stt` (`whispercpp` ou `falso`, RF-PON-10). O tempo limite do STT é `min([whispercpp].tempo_limite, 120)` segundos.
- **Filtro de silêncio (RF-PON-05, `docs/PROTOCOLO.md` §8.3 regra 7):** antes do STT, a ponte divide o PCM em blocos de 100 ms (1600 amostras) e calcula o RMS de cada um (amplitude s16, 0 a 32 767). Ignora os 3 primeiros e os 3 últimos blocos (300 ms em cada ponta, onde ficam os cliques do botão ao carregar e ao largar). Só chama o STT se pelo menos `[stt].blocos_minimos` blocos (omissão `3`, ou seja 0,3 s de fala) tiverem RMS ≥ `[stt].energia_minima` (omissão `1500`); caso contrário, responde `erro nao_percebi` sem chamar o motor de STT (nem escrever o WAV). `energia_minima = 0` desliga o filtro. `blocos_minimos` tem de ser um inteiro ≥ 1.
  - Pedidos curtos: se, sem as pontas, sobrarem menos de `blocos_minimos` blocos, contam todos os blocos (p. ex. um pedido de 0,5 s tem 5 blocos e contam os 5, incluindo os cliques).
  - Bloco parcial: se o áudio não tiver um número inteiro de blocos, o último bloco (com menos de 100 ms) aparece em `rms_100ms`, mas nunca conta para o filtro. Está sempre dentro dos últimos 300 ms, e um RMS com menos amostras não é comparável. Na prática, as pontas ignoradas no fim são esse bloco parcial mais os 3 últimos blocos completos.
  - Valores medidos na placa (`docs/DECISOES.md`, 2026-12-14): ruído em silêncio ~510–750 por bloco, fala 1000–19000, cliques ~3200–3900 no primeiro e no último bloco.
  - A conta usa só a biblioteca padrão (`array` e `math.sumprod`) e corre noutra thread (cerca de 0,1 s no pior caso para 30 s).
- **Língua (RF-PON-03, §8.3 regra 8):** vem do motor de STT (`whisper-cli -l auto`). Se não for `pt` nem `en` (p. ex. `tr`, `zh` ou nenhuma), a ponte transcreve de novo o mesmo WAV com a língua forçada a `[stt].lingua_alternativa` (omissão `"pt"`; só aceita `"pt"` ou `"en"`, outro valor impede o arranque) — no whisper.cpp, `-l pt` em vez de `-l auto` — e responde `transcricao` com `lingua` igual a esse valor. Motivo: palavras curtas como "olá" não chegam para a deteção de língua do whisper (foram detetadas como turco na placa).
  - Se a segunda transcrição ficar vazia depois de limpa (regra 7), a resposta é `erro nao_percebi` (`sem fala reconhecida`); se o motor devolver uma língua diferente da forçada, também `erro nao_percebi` (`língua não suportada`). Nunca há terceira passagem.
  - Uma primeira transcrição vazia dá `nao_percebi` logo, sem segunda passagem, qualquer que seja a língua.
  - As duas passagens partilham o mesmo tempo limite (`min([whispercpp].tempo_limite, 120)` s, contado desde o início da primeira): a segunda só recebe o tempo que sobra e, se esgotar, a resposta é `erro stt_falhou` (§8.3 regra 9). Continua a haver exatamente uma mensagem terminal.
  - O WAV é o mesmo nas duas passagens e só é apagado no fim. Se a ligação cair (ou chegar `audio_cancelar`) durante a segunda passagem, o `whisper-cli` dessa passagem é morto e o WAV apagado.
  - No log fica uma linha INFO, sem o texto: `pedido 7: língua tr fora de pt/en; segunda passagem em pt`.
  - A antiga chave `[geral].lingua_por_omissao` deixou de existir; se ainda estiver no `ponte.toml`, é ignorada com um aviso no arranque e podes apagá-la.
  - A CLI (secção 4) segue a mesma regra: faz a segunda passagem e, se ficar vazia, responde "Não percebi" sem chamar o opencode.
- O áudio fica em memória e, só durante o STT, num WAV temporário em `/tmp` (no contentor, um `tmpfs` em RAM, ~1 MB por pedido no máximo). O WAV é apagado logo a seguir. Se a ligação cair, a ponte cancela o STT (mata o `whisper-cli`), descarta o áudio e apaga o WAV. Nunca vai áudio para disco permanente.
- O log regista o pedido, o número de bytes, a duração e a língua, mas nunca o áudio nem o texto transcrito.
- **Linha de diagnóstico** (nível INFO, uma por pedido que chega ao fim da gravação, só números):

  ```text
  dispositivo=m5s3-a1b2c3 pedido 7: energia decisao=filtrado_energia limiar=1500 blocos_minimos=3 blocos_acima=0/5 rms_total=1593 rms_util=641 pico=6407 pico_util=1263 saturadas=0.00% saturadas_util=0.00% amostras=17600 rms_100ms=[3674,595,691,644,519,612,724,689,562,595,3297]
  dispositivo=m5s3-a1b2c3 pedido 8: energia decisao=enviado_stt limiar=1500 blocos_minimos=3 blocos_acima=4/6 rms_total=2705 rms_util=3178 pico=8826 pico_util=8826 saturadas=0.00% saturadas_util=0.00% amostras=19200 rms_100ms=[3897,616,539,2935,4131,5123,2784,696,654,597,578,3266]
  ```

  - `decisao`: `filtrado_energia` (respondeu `nao_percebi` sem STT) ou `enviado_stt`;
  - `limiar` e `blocos_minimos`: os valores de `[stt]` em uso;
  - `blocos_acima=N/M`: N blocos com RMS ≥ `limiar` entre os M blocos considerados (sem as pontas, ou todos nos pedidos curtos); o STT é chamado se N ≥ `blocos_minimos`;
  - `rms_total`, `pico` e `saturadas`: o áudio todo;
  - `rms_util`, `pico_util` e `saturadas_util`: só os M blocos considerados (sem as duas pontas). São informativos: a decisão usa só `blocos_acima`;
  - `saturadas` e `saturadas_util`: percentagem de amostras com |v| ≥ 32 000;
  - `rms_100ms`: RMS de cada bloco de 100 ms, pela ordem (até 300 valores para 30 s; o último pode ser parcial).

  Para afinar: compara os valores de `rms_100ms` nos blocos de silêncio e de fala, e põe `energia_minima` entre os dois, mais perto do silêncio. Se o filtro deixar passar ruído, sobe `blocos_minimos`; se cortar palavras curtas, desce-o. Se a saturação só aparece no primeiro e no último bloco, são os cliques do botão; se aparece ao longo de `rms_100ms` também quando falas, o ganho do microfone está alto.

### 7.2. Preparar o teste real

O servidor usa o whisper.cpp real com o `ponte.toml` do exemplo. Antes do primeiro teste com a placa, descarrega o modelo (e as vozes), a partir da raiz do repositório:

```bash
ponte/scripts/descarregar_modelos.sh                 # ggml-small.bin em ponte/modelos/ (verifica SHA-256)
docker compose -f ponte/compose.yaml build           # a imagem tem de incluir o código da Fase 3
docker compose -f ponte/compose.yaml up -d ponte     # recria o contentor com a imagem nova
docker compose -f ponte/compose.yaml logs -f ponte   # deve mostrar "motor de STT: whispercpp"
```

Sem o modelo, a ponte arranca na mesma, mas cada pedido termina com `erro stt_falhou` (o motivo fica no log). Para testar a placa sem whisper, põe `stt = "falso"` em `[motores]`: todos os pedidos devolvem o texto e a língua de `[falso]`. Com `ponte.toml` montado como ficheiro único, reinicia o contentor depois de o editar (secção 5).

### 7.3. Testar sem a placa

Envia um WAV (16 kHz, mono, 16 bits; converte com o `ffmpeg` da secção 4) como a placa faria, com o venv e o `PONTE_TOKEN` no ambiente (`set -a; . ponte/.env; set +a`):

```bash
ponte/.venv/bin/python - exemplo_pt.wav <<'FIM'
import asyncio, json, os, sys, wave
from websockets.asyncio.client import connect
async def main(caminho):
    with wave.open(caminho, "rb") as w:
        pcm = w.readframes(w.getnframes())
    async with connect("ws://127.0.0.1:8765/ws", compression=None) as ws:
        await ws.send(json.dumps({"tipo": "ola", "versao": 2, "token": os.environ["PONTE_TOKEN"], "dispositivo": "teste-pc"}))
        print(await ws.recv())
        await ws.send(json.dumps({"tipo": "audio_inicio", "pedido": 1, "formato": "pcm_s16le", "taxa": 16000, "canais": 1}))
        for i in range(0, len(pcm), 3200):
            await ws.send(pcm[i:i + 3200])
        await ws.send(json.dumps({"tipo": "audio_fim", "pedido": 1, "motivo": "largado"}))
        print(await ws.recv())   # {"tipo":"estado","pedido":1,"estado":"a_transcrever"}
        print(await ws.recv())   # {"tipo":"transcricao",...} ou {"tipo":"erro",...}
asyncio.run(main(sys.argv[1]))
FIM
```

### 7.4. Testes automáticos

- `tests/test_pedidos.py`: máquina de estados dos pedidos, com relógio falso (limites, `ocupado`, `pedido_invalido`, `audio_invalido`, `tempo_esgotado`, cancelamento, uma mensagem terminal por pedido).
- `tests/test_servidor_audio.py`: os mesmos casos pelo WebSocket, com motores de STT falsos e tempos reduzidos, incluindo `ping` durante o STT, fecho da ligação a meio (tarefa cancelada, `whisper-cli` morto, nenhum ficheiro temporário) e a troca de motor pela configuração.
- `tests/test_servidor_audio_real.py` (marcador `integracao`): frase em português e em inglês sintetizada com o Piper (língua e palavra-chave certas) e 2 s de silêncio (`nao_percebi`). São saltados se faltar `whisper-cli`, o modelo, o `piper`, as vozes ou o `ffmpeg`. Em Docker, com os modelos descarregados: `docker compose -f ponte/compose.yaml run --rm testes python3 -m pytest ponte/tests -m integracao -rs`.

- `tests/test_audio.py` e `tests/test_pedidos.py`: RMS por bloco, pico e saturação (cliques nas duas pontas, blocos considerados, bloco parcial, pedido curto, desempenho com 30 s) e a decisão do filtro de silêncio (silêncio real com cliques, palavra curta de 0,4 s, 2 blocos acima, pedido de 0,5 s, limiar 0) e da língua.

Risco conhecido (`docs/DECISOES.md`, 2026-12-14): com pouco áudio ou só ruído, o modelo `small` inventa frases curtas ("you" com 2 s de zeros; caracteres não latinos com o silêncio real da placa). O filtro de energia trata o silêncio e a regra da língua trata o texto não latino; ruído acima do limiar pode ainda passar. Se o limiar não chegar, a alternativa registada é o VAD do whisper.cpp.
