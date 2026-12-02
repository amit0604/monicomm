#!/usr/bin/env bash
# Packs local AI models for the closed network. Run on a CONNECTED machine with Docker.
# Models ship apart from the app bundle: any Ollama model works, so pick one that fits the hardware and swap it
# later without a new Monicomm release (PROJECT.md section 5).
#
#   deploy/offline/pack-model.sh qwen2.5:7b              the Chat AI model (.env.example default)
#   deploy/offline/pack-model.sh qwen2.5:7b bge-m3       several models in one pack
#
# Output in deploy/offline/dist/models/:
#   monicomm-models-<names>.tar      Ollama's model files (manifests and blobs) for these models only
#   monicomm-models-<names>.sha256   checksum
# Carry both into the closed network, then run load-model.sh on the Monicomm VM.
#
# Ollama downloads the models here, in a throwaway container and volume, with the same Ollama image Monicomm runs
# (docker-compose.yml), so the files match the version that will read them.
set -euo pipefail
export MSYS_NO_PATHCONV=1 # Git Bash on Windows: leave container paths alone

[ $# -ge 1 ] || {
  echo "usage: $0 MODEL [MODEL...]   e.g. $0 qwen2.5:7b bge-m3" >&2
  exit 2
}

ROOT="$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
# shellcheck source=deploy/offline/lib.sh
. "$ROOT/deploy/offline/lib.sh"
OLLAMA_IMAGE="$(image_of "$ROOT/docker-compose.yml" llm)"
OUT="$ROOT/deploy/offline/dist/models"
# qwen2.5:7b bge-m3  ->  monicomm-models-qwen2.5-7b_bge-m3
NAME="monicomm-models-$(printf '%s\n' "$@" | tr ':/' '--' | paste -sd_ -)"
WORK="monicomm-model-pack-$$"

cleanup() {
  docker rm -f "$WORK" >/dev/null 2>&1 || true
  docker volume rm "$WORK" >/dev/null 2>&1 || true
}
trap cleanup EXIT

echo "== Ollama ($OLLAMA_IMAGE)"
docker pull -q "$OLLAMA_IMAGE"
docker volume create "$WORK" >/dev/null
docker run -d --name "$WORK" -v "$WORK:/root/.ollama" "$OLLAMA_IMAGE" >/dev/null
for _ in $(seq 60); do
  docker exec "$WORK" ollama list >/dev/null 2>&1 && break
  sleep 1
done

for model in "$@"; do
  echo "== pulling $model"
  # a dropped download resumes where it stopped
  for try in 1 2 3 4 5; do
    docker exec "$WORK" ollama pull "$model" && break
    [ "$try" = 5 ] && exit 1
    echo "   retrying ($try)"
    sleep 5
  done
done
docker exec "$WORK" ollama list

echo "== packing"
mkdir -p "$OUT"
rm -f "$OUT/$NAME".*
docker exec "$WORK" tar -C /root/.ollama -cf - models >"$OUT/$NAME.tar"
(cd "$OUT" && sha256sum "$NAME.tar" >"$NAME.sha256")
ls -lh "$OUT/$NAME".*
