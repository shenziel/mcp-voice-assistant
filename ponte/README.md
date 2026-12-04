# Ponte de voz (Fase 0)

Núcleo da ponte: recebe um WAV, transcreve-o (whisper.cpp), envia o texto ao `opencode serve` e devolve a resposta falada em WAV (Piper). Ainda sem WebSocket nem placa.

Requisitos cobertos (parcialmente): RF-PON-03 (deteção pt/en), RF-PON-05 ("Não percebi" sem chamar o opencode), RF-PON-06 (resposta curta na língua detetada), RF-PON-07 (voz da mesma língua), RF-PON-10 (motores por configuração), RF-CFG-07 (ficheiro de configuração), RF-CFG-08 (segredos fora do repositório), RF-ERR-04 (tempo limite do opencode).

Só usa a biblioteca padrão do Python 3.12. O pytest só é preciso para os testes.

## 1. Instalar os motores

- **whisper.cpp**: compila o projeto (`cmake -B build && cmake --build build -j`), põe `build/bin/whisper-cli` no `PATH` e descarrega um modelo multilíngue (por exemplo `ggml-small.bin`) para `ponte/modelos/`.
- **Piper**: instala o binário `piper` (versão C++ ou `pip install piper-tts` num venv) e descarrega as vozes `.onnx` + `.onnx.json` para `ponte/vozes/` (por exemplo `pt_PT-tugão-medium` e `en_GB-alba-medium`).
- **opencode**: `opencode serve --port 4096`, com a palavra-passe definida em `OPENCODE_SERVER_PASSWORD` (sem ela, o opencode gera uma palavra-passe aleatória a cada arranque).

`modelos/`, `vozes/` e os `*.wav` estão no `ponte/.gitignore`.

## 2. Configurar

```bash
cp ponte/ponte.toml.example ponte/ponte.toml   # motores, caminhos, vozes, URL, tempo limite
cp ponte/.env.example ponte/.env               # OPENCODE_SERVER_PASSWORD
```

`ponte.toml` e `.env` são ignorados pelo git. Para trocar de motor, basta mudar `[motores].stt` / `[motores].tts` (`whispercpp`, `piper` ou `falso`). `OPENCODE_URL` substitui o `[opencode].url`.

API do opencode usada (confirmada no OpenAPI do opencode v2.3.0, autenticação Basic com o utilizador `opencode`): `POST /api/session`, `POST /api/session/{id}/prompt`, `POST /api/experimental/session/{id}/wait`, `GET /api/session/{id}/message` e `POST /api/session/{id}/interrupt` (quando se esgota o tempo).

## 3. Testes

```bash
cd ponte
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
source .venv/bin/activate
python3 -m pytest -q -rs
```

Os testes usam motores falsos e um servidor opencode falso. Os testes marcados `integracao` são saltados, com a razão indicada, quando faltam `whisper-cli`, `piper`, `ffmpeg`, os modelos ou vozes, ou o servidor em `OPENCODE_URL`. Para correr só esses: `python3 -m pytest -m integracao -rs`.

## 4. CLI

A partir da raiz do repositório:

```bash
ffmpeg -i pergunta.m4a -ar 16000 -ac 1 -c:a pcm_s16le exemplo_pt.wav   # entrada: 16 kHz, mono, 16 bits
python3 -m ponte exemplo_pt.wav saida.wav [--config ponte/ponte.toml]
```

A CLI mostra a transcrição, a língua e a resposta, e grava `saida.wav`. Códigos de saída: 0 = ok ou "Não percebi"; 1 = o opencode falhou ou esgotou o tempo (o WAV traz a mensagem de falha); 2 = erro de configuração, de áudio ou de motor.
