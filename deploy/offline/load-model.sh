#!/usr/bin/env bash
# Loads a model pack (made by pack-model.sh) into Monicomm's local AI, on the Monicomm VM. Needs no internet.
#
#   sudo ./load-model.sh monicomm-models-qwen2.5-7b.tar [/srv/monicomm]
#
# Checks the pack against the .sha256 next to it, adds its models to the llm service's model volume (models already
# there stay), starts llm and lists the models it has. Then point Monicomm at one: MONICOMM_LLM_MODEL in .env (and
# `docker compose up -d api`), or the Admin page. Needs the Ollama image, which the bundle carries when built with
# WITH_LLM=1 (CD release bundles do).
set -euo pipefail
export MSYS_NO_PATHCONV=1 # Git Bash on Windows: leave container paths alone

[ $# -ge 1 ] || {
  echo "usage: $0 PACK.tar [INSTALL_DIR]   e.g. $0 monicomm-models-qwen2.5-7b.tar /srv/monicomm" >&2
  exit 2
}
PACK="$(cd "$(dirname "$1")" && pwd)/$(basename "$1")"
DEST="${2:-/srv/monicomm}"
SUM="${PACK%.tar}.sha256"

if [ -f "$SUM" ]; then
  (cd "$(dirname "$PACK")" && sha256sum -c "$(basename "$SUM")")
else
  echo "warning: no $(basename "$SUM") next to the pack, so it isn't checked" >&2
fi

cd "$DEST"
if ! grep -Eq '^COMPOSE_PROFILES=.*\bllm\b' .env 2>/dev/null; then
  echo "note: add COMPOSE_PROFILES=llm to $DEST/.env so the llm service starts with the rest of the stack"
fi

echo "== adding the models to the llm volume"
docker compose --profile llm run --rm --no-deps -T --pull never --entrypoint tar llm -C /root/.ollama -xf - <"$PACK"

echo "== starting llm"
docker compose --profile llm up -d --no-build --pull never llm
for _ in $(seq 60); do
  docker compose --profile llm exec -T llm ollama list 2>/dev/null && exit 0
  sleep 1
done
echo "llm didn't answer within 60 s: docker compose --profile llm logs llm" >&2
exit 1
