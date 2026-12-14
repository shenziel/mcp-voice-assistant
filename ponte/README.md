# Ponte de voz (Fases 0 e 2)

Núcleo da ponte: recebe um WAV, transcreve-o (whisper.cpp), envia o texto ao `opencode serve` e devolve a resposta falada em WAV (Piper). Na Fase 2 junta-se o servidor WebSocket do protocolo v1 (`docs/PROTOCOLO.md`), por agora só com texto (`ola`, `eco`, `ping`), e o anúncio mDNS de `ponte.local` (secção 6).

Requisitos cobertos (parcialmente): RF-PON-03 (deteção pt/en), RF-PON-05 ("Não percebi" sem chamar o opencode), RF-PON-06 (resposta curta na língua detetada), RF-PON-07 (voz da mesma língua), RF-PON-10 (motores por configuração), RF-CFG-07 (ficheiro de configuração), RF-CFG-08 (segredos fora do repositório), RF-ERR-04 (tempo limite do opencode).

A CLI da Fase 0 só usa a biblioteca padrão do Python 3.12. O servidor da Fase 2 usa `websockets==17.4` e `zeroconf==0.154.1` (com `ifaddr==0.2.0`), fixados em `requirements.txt` e, com hashes, em `requirements.lock.txt` (imagem Docker). O pytest só é preciso para os testes.

## 1. Instalar os motores

- **whisper.cpp**: compila o projeto (`cmake -B build && cmake --build build -j`), põe `build/bin/whisper-cli` no `PATH` e descarrega um modelo multilíngue (por exemplo `ggml-small.bin`) para `ponte/modelos/`.
- **Piper**: instala o binário `piper` (versão C++ ou `pip install piper-tts` num venv) e descarrega as vozes `.onnx` + `.onnx.json` para `ponte/vozes/` (por exemplo `pt_PT-tugão-medium` e `en_GB-alba-medium`).
- **opencode**: `opencode serve --port 4096`, com a palavra-passe definida em `OPENCODE_SERVER_PASSWORD` (sem ela, o opencode gera uma palavra-passe aleatória a cada arranque).

`modelos/`, `vozes/` e os `*.wav` estão no `ponte/.gitignore`.

## 2. Configurar

```bash
cp ponte/ponte.toml.example ponte/ponte.toml   # motores, caminhos, vozes, URL, tempo limite
cp ponte/.env.example ponte/.env               # OPENCODE_SERVER_PASSWORD e PONTE_TOKEN
```

`ponte.toml` e `.env` são ignorados pelo git. Para trocar de motor, basta mudar `[motores].stt` / `[motores].tts` (`whispercpp`, `piper` ou `falso`). `OPENCODE_URL` substitui o `[opencode].url`.

API do opencode usada (confirmada no OpenAPI do opencode v2.3.0, autenticação Basic com o utilizador `opencode`): `POST /api/session`, `POST /api/session/{id}/prompt`, `POST /api/experimental/session/{id}/wait`, `GET /api/session/{id}/message` e `POST /api/session/{id}/interrupt` (quando se esgota o tempo).

## 3. Testes

```bash
cd ponte
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt   # inclui websockets e zeroconf
source .venv/bin/activate
python3 -m pytest -q -rs
```

Os testes usam motores falsos e um servidor opencode falso. Os do servidor WebSocket (`test_servidor.py`) ligam-se só a `127.0.0.1`, numa porta livre, com tempos reduzidos; os do mDNS (`test_anuncio.py`) não usam a rede. Os testes marcados `integracao` são saltados, com a razão indicada, quando faltam `whisper-cli`, `piper`, `ffmpeg`, os modelos ou vozes, ou o servidor em `OPENCODE_URL`. Para correr só esses: `python3 -m pytest -m integracao -rs`.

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
ponte/scripts/descarregar_modelos.sh           # ~0,6 GB; verifica SHA-256; cria ponte/trabalho/
```

O script é idempotente (não volta a descarregar o que já tem o checksum certo) e falha se algum SHA-256 não bater. O `compose.yaml` recusa arrancar se faltar `ponte.toml`, `modelos/`, `vozes/` ou `trabalho/` (em vez de o Docker criar pastas vazias com dono root). O `.env` é opcional para o compose, mas sem ele a ponte não tem palavra-passe nem o endereço do opencode.

### 5.2. Build

```bash
docker compose -f ponte/compose.yaml build
```

O utilizador do contentor tem UID/GID 1000 por omissão. Se o teu for outro (`id -u`), usa `PONTE_UID=$(id -u) PONTE_GID=$(id -g) docker compose -f ponte/compose.yaml build`, para os ficheiros em `ponte/trabalho/` ficarem com o teu dono.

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

Requisitos: RF-PON-01 (protocolo dispositivo ↔ ponte), RF-CFG-01 (descoberta por mDNS), RF-CFG-04 (token), RF-CFG-05 (só rede local), RF-CFG-08 (segredos fora do repositório). O contrato é `docs/PROTOCOLO.md` (versão 1).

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
avahi-browse -rt _ponte-voz._tcp             # "Ponte de voz", porta 8765, txt = ["caminho=/ws" "versao=1"]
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
        await ws.send(json.dumps({"tipo": "ola", "versao": 1, "token": os.environ["PONTE_TOKEN"], "dispositivo": "teste-pc"}))
        print(await ws.recv())
        await ws.send('{"tipo":"eco","texto":"ola","id":1}')
        print(await ws.recv())
asyncio.run(main())
PY
```

(Corre com `PONTE_TOKEN` no ambiente, por exemplo `set -a; . ponte/.env; set +a`.)
