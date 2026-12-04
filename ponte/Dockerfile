# syntax=docker/dockerfile:1
# Ponte de voz em Docker (decisão de 2026-12-04 em docs/DECISOES.md).
# Contexto de build: ponte/. Modelos, vozes, ponte.toml e .env ficam FORA da
# imagem (montados pelo compose.yaml) — RF-PON-10, RF-CFG-07, RF-CFG-08.
#
# Alvos:
#   whisper  compila o whisper-cli (whisper.cpp numa tag fixada)
#   base     imagem de execução: Python + whisper-cli + Piper (versão fixada)
#   dev      base + pytest + ffmpeg (testes de integração)

ARG PYTHON_IMAGE=python:3.12.16-slim-bookworm

# ---------------------------------------------------------------- whisper ---
FROM ${PYTHON_IMAGE} AS whisper
ARG WHISPER_CPP_VERSION=v1.9.6
RUN apt-get update \
 && apt-get install -y --no-install-recommends build-essential cmake git ca-certificates \
 && rm -rf /var/lib/apt/lists/*
RUN git clone --depth 1 --branch "${WHISPER_CPP_VERSION}" \
        https://github.com/ggml-org/whisper.cpp.git /src/whisper.cpp
WORKDIR /src/whisper.cpp
# Estático e sem otimizações da CPU de build (GGML_NATIVE=OFF): a imagem
# corre em qualquer x86-64/arm64, não só na máquina que a compilou.
RUN cmake -B build -DCMAKE_BUILD_TYPE=Release \
        -DBUILD_SHARED_LIBS=OFF -DGGML_NATIVE=OFF \
        -DWHISPER_BUILD_TESTS=OFF -DWHISPER_BUILD_EXAMPLES=ON \
 && cmake --build build -j"$(nproc)" --target whisper-cli \
 && install -m 0755 build/bin/whisper-cli /usr/local/bin/whisper-cli \
 && whisper-cli --help >/dev/null

# ------------------------------------------------------------------- base ---
FROM ${PYTHON_IMAGE} AS base
ARG PIPER_TTS_VERSION=1.9.0
ARG ONNXRUNTIME_VERSION=1.32.0
ARG PATHVALIDATE_VERSION=3.3.1
ARG UID=1000
ARG GID=1000

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# libgomp1: o whisper-cli usa OpenMP.
RUN apt-get update \
 && apt-get install -y --no-install-recommends libgomp1 \
 && rm -rf /var/lib/apt/lists/*

COPY --from=whisper /usr/local/bin/whisper-cli /usr/local/bin/whisper-cli

# Piper num venv próprio, com as dependências diretas também fixadas.
RUN python3 -m venv /opt/piper \
 && /opt/piper/bin/pip install \
        "piper-tts==${PIPER_TTS_VERSION}" \
        "onnxruntime==${ONNXRUNTIME_VERSION}" \
        "pathvalidate==${PATHVALIDATE_VERSION}" \
 && ln -s /opt/piper/bin/piper /usr/local/bin/piper

RUN groupadd --gid "${GID}" ponte \
 && useradd --uid "${UID}" --gid "${GID}" --home-dir /tmp --no-create-home \
        --shell /usr/sbin/nologin ponte

WORKDIR /app
# Só a biblioteca padrão: requirements.txt não tem dependências de execução.
COPY --chown=root:root . /app/ponte
# Pontos de montagem (modelos e vozes :ro, trabalho rw).
RUN mkdir -p /app/ponte/modelos /app/ponte/vozes /trabalho \
 && chown "${UID}:${GID}" /trabalho

USER ${UID}:${GID}
ENV HOME=/tmp
CMD ["python3", "-m", "ponte", "--help"]

# -------------------------------------------------------------------- dev ---
FROM base AS dev
USER root
RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg \
 && rm -rf /var/lib/apt/lists/* \
 && pip install -r /app/ponte/requirements-dev.txt
ARG UID=1000
ARG GID=1000
USER ${UID}:${GID}
# Sistema de ficheiros só de leitura: sem cache do pytest.
ENV PYTEST_ADDOPTS="-p no:cacheprovider"
CMD ["python3", "-m", "pytest", "ponte/tests", "-rs"]
