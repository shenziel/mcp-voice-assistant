#!/usr/bin/env bash
# Descarrega o modelo do whisper.cpp e as vozes do Piper para ponte/modelos e
# ponte/vozes, com SHA-256 fixados (decisão de 2026-12-04, RF-PON-10).
#
# - Idempotente: ficheiros já presentes e com o checksum certo não são
#   descarregados de novo.
# - Falha (código 1) se um checksum não bater; o ficheiro errado não fica no
#   destino (descarrega para um .parcial e só renomeia depois de verificar).
# - Cria também ponte/trabalho/ (pasta partilhada com o contentor) e
#   ponte/registos/ (log de pedidos, RF-PON-11, com 0700), para não ser o
#   Docker a criá-las com dono root.
#
# Fontes (Hugging Face, em commits fixos; SHA-256 = oid LFS publicado pelo
# Hugging Face para os .onnx/.bin; para os .onnx.json, que não são LFS,
# SHA-256 calculado do ficheiro nesse commit, confirmado pelo oid git):
#   ggerganov/whisper.cpp   @ 5359861c739e955e79d9a303bcbc70fb988958b1
#   rhasspy/piper-voices    @ 0e65c26a78e9a841beb05f417d0240aca74d38cb
#
# Uso: ponte/scripts/descarregar_modelos.sh   (de qualquer pasta)

set -euo pipefail

for cmd in curl sha256sum; do
  if ! command -v "${cmd}" >/dev/null 2>&1; then
    echo "ERRO: falta o comando '${cmd}' (instala-o, p. ex. 'sudo apt install curl coreutils')." >&2
    exit 1
  fi
done

# Ficheiro .parcial em curso: apagado se o script for interrompido (INT/TERM)
# ou terminar com erro, para não ficarem downloads a meio.
parcial=""
limpar() { if [[ -n "${parcial}" ]]; then rm -f "${parcial}"; fi; parcial=""; }
trap 'limpar' EXIT
trap 'limpar; trap - INT; kill -INT $$' INT
trap 'limpar; trap - TERM; kill -TERM $$' TERM

PONTE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

WHISPER_REV="5359861c739e955e79d9a303bcbc70fb988958b1"
VOZES_REV="0e65c26a78e9a841beb05f417d0240aca74d38cb"
HF_WHISPER="https://huggingface.co/ggerganov/whisper.cpp/resolve/${WHISPER_REV}"
HF_VOZES="https://huggingface.co/rhasspy/piper-voices/resolve/${VOZES_REV}"

# destino (relativo a ponte/) | URL | SHA-256
FICHEIROS=(
  "modelos/ggml-small.bin|${HF_WHISPER}/ggml-small.bin|1be3a9b2063867b937e64e2ec7483364a79917e157fa98c5d94b5c1fffea987b"
  # base (148 MB): alternativa mais rápida ao small, para comparar (P4, docs/DECISOES.md 2026-12-19).
  "modelos/ggml-base.bin|${HF_WHISPER}/ggml-base.bin|60ed5bc3dd14eea856493d334349b405782ddcaf0028d4b5df4088345fba2efe"
  "vozes/pt_PT-tugão-medium.onnx|${HF_VOZES}/pt/pt_PT/tug%C3%A3o/medium/pt_PT-tug%C3%A3o-medium.onnx|f90d87efaa88ba0d24018f7e74a0ea3feeddeb407bf46332322a3824e9451219"
  "vozes/pt_PT-tugão-medium.onnx.json|${HF_VOZES}/pt/pt_PT/tug%C3%A3o/medium/pt_PT-tug%C3%A3o-medium.onnx.json|511b014b3baeeb7dabc0c96b35ebdc1a039e9436f6912ec94cd85e6a7a6a533e"
  "vozes/en_GB-alba-medium.onnx|${HF_VOZES}/en/en_GB/alba/medium/en_GB-alba-medium.onnx|1f9da809b6da1ef4190bb5dd6cce4f4af803274539e9cf9e0693085150bac3d7"
  "vozes/en_GB-alba-medium.onnx.json|${HF_VOZES}/en/en_GB/alba/medium/en_GB-alba-medium.onnx.json|ed4b1f015a8aae5eb26d4bdeed7b712c660f5698a0dd954aa6df9c8be60b900b"
)

sha256() { sha256sum "$1" | cut -d' ' -f1; }

mkdir -p "${PONTE}/modelos" "${PONTE}/vozes" "${PONTE}/trabalho"
# Log de pedidos: só o dono lê (guarda o que foi dito em casa).
mkdir -p -m 0700 "${PONTE}/registos"
chmod 0700 "${PONTE}/registos"

falhas=0
for linha in "${FICHEIROS[@]}"; do
  IFS='|' read -r rel url esperado <<<"${linha}"
  destino="${PONTE}/${rel}"

  if [[ -f "${destino}" ]]; then
    if [[ "$(sha256 "${destino}")" == "${esperado}" ]]; then
      echo "ok (já existe): ${rel}"
      continue
    fi
    echo "ERRO: ${rel} existe mas o SHA-256 não bate (apaga-o para voltar a descarregar)." >&2
    falhas=1
    continue
  fi

  echo "a descarregar: ${rel}"
  parcial="${destino}.parcial"
  if ! curl -fL --retry 3 --retry-all-errors --proto '=https' --tlsv1.2 -o "${parcial}" "${url}"; then
    rm -f "${parcial}"
    echo "ERRO: download falhou: ${url}" >&2
    falhas=1
    continue
  fi
  obtido="$(sha256 "${parcial}")"
  if [[ "${obtido}" != "${esperado}" ]]; then
    rm -f "${parcial}"
    echo "ERRO: SHA-256 de ${rel} não bate (esperado ${esperado}, obtido ${obtido})." >&2
    falhas=1
    continue
  fi
  mv "${parcial}" "${destino}"
  parcial=""
  echo "ok: ${rel}"
done

exit "${falhas}"
