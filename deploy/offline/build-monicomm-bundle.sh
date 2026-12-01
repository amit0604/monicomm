#!/usr/bin/env bash
# Builds the air-gapped bundle for the Monicomm VM. Run on a CONNECTED machine (Linux + Docker),
# or let CD run it for a version tag. Output in deploy/offline/dist/:
#   monicomm-<version>.tar.gz.part-*   the bundle, split below GitHub's 2 GB asset limit
#   monicomm-<version>.sha256          checksums of every part
# Carry them into the closed network on approved media, then run install-monicomm.sh (inside).
#
#   MONICOMM_IMAGE_PREFIX  where the api and web images come from, e.g. ghcr.io/amit0604/monicomm
#                          (empty = build them here)
#   MONICOMM_VERSION       image tag and bundle name, e.g. v1.2.0
#   WITH_LLM=1             also carry the Ollama image (models are added separately: PROJECT.md §5)
set -euo pipefail

ROOT="$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
VERSION="${MONICOMM_VERSION:?set MONICOMM_VERSION, e.g. v1.2.0}"
PREFIX="${MONICOMM_IMAGE_PREFIX:-}"
DIST="$ROOT/deploy/offline/dist"
NAME="monicomm-$VERSION"
STAGE="$DIST/$NAME"

# the image of a top-level service (two-space indent), not a depends_on entry of the same name
image_of() { awk -v svc="$1" '$0 == "  " svc ":" {found=1} found && $1 == "image:" {print $2; exit}' "$ROOT/docker-compose.yml"; }
DB_IMAGE="$(image_of db)"
QUEUE_IMAGE="$(image_of queue)"
LLM_IMAGE="$(image_of llm)"

rm -rf "$STAGE" "$DIST/$NAME".*
mkdir -p "$STAGE/images"

echo "== Monicomm images ($VERSION)"
if [ -n "$PREFIX" ]; then
  API="$PREFIX-api:$VERSION"
  WEB="$PREFIX-web:$VERSION"
  docker pull "$API"
  docker pull "$WEB"
else
  PREFIX=monicomm
  API="monicomm-api:$VERSION"
  WEB="monicomm-web:$VERSION"
  docker build -t "$API" "$ROOT/api"
  docker build -t "$WEB" --build-arg VITE_CHAT_BACKEND=api "$ROOT/web"
fi

echo "== third-party images (pinned in docker-compose.yml)"
IMAGES=("$API" "$WEB" "$DB_IMAGE" "$QUEUE_IMAGE")
if [ "${WITH_LLM:-0}" = 1 ]; then IMAGES+=("$LLM_IMAGE"); fi
for image in "${IMAGES[@]:2}"; do docker pull "$image"; done
docker save "${IMAGES[@]}" | gzip > "$STAGE/images/monicomm-images.tar.gz"
printf '%s\n' "${IMAGES[@]}" > "$STAGE/images/IMAGES"

echo "== deployment files (no .env, no secrets)"
cp "$ROOT"/docker-compose*.yml "$ROOT/.env.example" "$ROOT/README.md" "$STAGE/"
cp "$ROOT/deploy/offline/install-monicomm.sh" "$STAGE/"
cat > "$STAGE/RELEASE" <<EOF
version=$VERSION
image_prefix=$PREFIX
commit=$(git -C "$ROOT" rev-parse HEAD)
built=$(date -u +%Y-%m-%dT%H:%M:%SZ)
EOF

echo "== pack, split and checksum"
tar -C "$DIST" -czf - "$NAME" | split -b 1900m -d - "$DIST/$NAME.tar.gz.part-"
rm -rf "$STAGE"
( cd "$DIST" && sha256sum "$NAME".tar.gz.part-* > "$NAME.sha256" )
ls -lh "$DIST"/"$NAME".*
