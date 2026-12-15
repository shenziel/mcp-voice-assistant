# syntax=docker/dockerfile:1
# Ponte de voz em Docker (decisão de 2026-12-04 em docs/DECISOES.md).
# Contexto de build: ponte/. Modelos, vozes, ponte.toml e .env ficam FORA da
# imagem (montados pelo compose.yaml) — RF-PON-10, RF-CFG-07, RF-CFG-08.
#
# Alvos:
#   whisper   compila o whisper-cli (whisper.cpp num commit verificado)
#   runtime   Python + whisper-cli + Piper + utilizador sem privilégios (sem código)
#   base      runtime + código de execução da ponte (imagem de execução;
#             por omissão corre o servidor WebSocket, python3 -m ponte.servidor)
#   dev-deps  runtime + ffmpeg + pytest (camadas que não mudam com o código)
#   dev       dev-deps + código + testes (testes de integração)

# Imagem base fixada por digest (índice multi-arquitetura): a tag é mutável.
ARG PYTHON_IMAGE=python:3.12.16-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64

# ---------------------------------------------------------------- whisper ---
FROM ${PYTHON_IMAGE} AS whisper
ARG WHISPER_CPP_VERSION=v1.9.6
# Commit de v1.9.6^{} (a tag é anotada e mutável; o commit não).
ARG WHISPER_CPP_COMMIT=96ec4d9823e9d0211944172da35f9f29134af990
RUN apt-get update \
 && apt-get install -y --no-install-recommends build-essential cmake git ca-certificates \
 && rm -rf /var/lib/apt/lists/*
RUN git clone --depth 1 --branch "${WHISPER_CPP_VERSION}" \
        https://github.com/ggml-org/whisper.cpp.git /src/whisper.cpp \
 && test "$(git -C /src/whisper.cpp rev-parse HEAD)" = "${WHISPER_CPP_COMMIT}"
WORKDIR /src/whisper.cpp
# Estático e sem otimizações da CPU de build (GGML_NATIVE=OFF): a imagem
# corre em qualquer x86-64/arm64, não só na máquina que a compilou.
# WHISPER_BUILD_IS_DEV=OFF: o CMakeLists.txt marca por omissão todas as
# compilações como "-dev" (mesmo numa tag); aqui é uma versão publicada.
RUN cmake -B build -DCMAKE_BUILD_TYPE=Release \
        -DBUILD_SHARED_LIBS=OFF -DGGML_NATIVE=OFF -DWHISPER_BUILD_IS_DEV=OFF \
        -DWHISPER_BUILD_TESTS=OFF -DWHISPER_BUILD_EXAMPLES=ON \
 && cmake --build build -j"$(nproc)" --target whisper-cli \
 && install -m 0755 build/bin/whisper-cli /usr/local/bin/whisper-cli \
 && whisper-cli --help >/dev/null \
 && whisper-cli --version | grep -qx "whisper.cpp version: ${WHISPER_CPP_VERSION#v}"

# ---------------------------------------------------------------- runtime ---
FROM ${PYTHON_IMAGE} AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# libgomp1: o whisper-cli usa OpenMP.
RUN apt-get update \
 && apt-get install -y --no-install-recommends libgomp1 \
 && rm -rf /var/lib/apt/lists/*

COPY --from=whisper /usr/local/bin/whisper-cli /usr/local/bin/whisper-cli

# Piper num venv próprio; todas as dependências (também as transitivas)
# fixadas com hashes em requirements-piper.lock.txt.
COPY requirements-piper.lock.txt /tmp/requirements-piper.lock.txt
RUN python3 -m venv /opt/piper \
 && /opt/piper/bin/pip install --require-hashes --only-binary :all: \
        -r /tmp/requirements-piper.lock.txt \
 && rm /tmp/requirements-piper.lock.txt \
 && ln -s /opt/piper/bin/piper /usr/local/bin/piper

# Dependências da ponte (Fase 2: websockets e zeroconf), no Python do sistema,
# fixadas com hashes em requirements.lock.txt (RF-PON-01, RF-CFG-01).
COPY requirements.lock.txt /tmp/requirements.lock.txt
RUN pip install --require-hashes --only-binary :all: -r /tmp/requirements.lock.txt \
 && rm /tmp/requirements.lock.txt \
 && python3 -c "import websockets, zeroconf"

# UID/GID declarados só aqui: mudá-los não invalida as camadas anteriores.
ARG UID=1000
ARG GID=1000
# Utilizador sem privilégios. Se o GID/UID já existir na imagem, reutiliza-o
# (groupadd/useradd falhariam). Recusa correr como root.
RUN if [ "${UID}" -eq 0 ] || [ "${GID}" -eq 0 ]; then \
        echo "ERRO: UID/GID 0 (root) não permitido para o utilizador do contentor." >&2; exit 1; fi \
 && { getent group "${GID}" >/dev/null || groupadd --gid "${GID}" ponte; } \
 && { getent passwd "${UID}" >/dev/null \
      || useradd --uid "${UID}" --gid "${GID}" --home-dir /tmp --no-create-home \
             --shell /usr/sbin/nologin ponte; }

WORKDIR /app
# Pontos de montagem (modelos e vozes :ro, trabalho rw).
RUN mkdir -p /app/ponte/modelos /app/ponte/vozes /trabalho \
 && chown "${UID}:${GID}" /trabalho
ENV HOME=/tmp

# ------------------------------------------------------------------- base ---
FROM runtime AS base
ARG UID=1000
ARG GID=1000
# Só o código de execução (as dependências já estão no runtime). Sem tests/,
# scripts/, README.md nem configuração local.
COPY --chown=root:root __init__.py __main__.py audio.py config.py motores.py \
     opencode_cliente.py pipeline.py processos.py \
     protocolo.py pedidos.py rede.py servidor.py anuncio.py ponte.toml.example /app/ponte/
COPY --chown=root:root stt /app/ponte/stt
COPY --chown=root:root tts /app/ponte/tts
USER ${UID}:${GID}
# Servidor WebSocket (docs/PROTOCOLO.md v2); com network_mode: host no compose.
EXPOSE 8765
CMD ["python3", "-m", "ponte.servidor"]

# --------------------------------------------------------------- dev-deps ---
# Antes do código: mudar código ou testes não reinstala o ffmpeg nem o pytest.
FROM runtime AS dev-deps
COPY requirements-dev.lock.txt /tmp/requirements-dev.lock.txt
RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg \
 && rm -rf /var/lib/apt/lists/* \
 && pip install --require-hashes --only-binary :all: -r /tmp/requirements-dev.lock.txt \
 && rm /tmp/requirements-dev.lock.txt

# -------------------------------------------------------------------- dev ---
FROM dev-deps AS dev
ARG UID=1000
ARG GID=1000
COPY --from=base /app/ponte /app/ponte
COPY --chown=root:root pytest.ini /app/ponte/
COPY --chown=root:root tests /app/ponte/tests
USER ${UID}:${GID}
# Sistema de ficheiros só de leitura: sem cache do pytest.
ENV PYTEST_ADDOPTS="-p no:cacheprovider"
CMD ["python3", "-m", "pytest", "ponte/tests", "-rs"]
