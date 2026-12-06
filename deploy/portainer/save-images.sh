#!/usr/bin/env bash
# Saves the images for a registry-based (Portainer + Nexus) site as compressed tars, split by how often
# they change, so each trip into the closed network carries only what's new. Run on a CONNECTED machine
# with Docker. Output in deploy/offline/dist/, each with a .sha256 beside it:
#   monicomm-app-images-<version>.tar.gz   api + web, about 0.15 GB: carry this for every release
#   monicomm-base-images.tar.gz            database + queue, about 1 GB: only when their pins change
#   monicomm-llm-image.tar.gz              Ollama, about 1.3 GB: only when you run the local LLM
# Inside: docker load -i <file>, then tag and push to the registry (README, "Portainer").
#
#   MONICOMM_VERSION=v1.1.1 bash deploy/portainer/save-images.sh             app + base
#   MONICOMM_VERSION=v1.1.1 bash deploy/portainer/save-images.sh app         app only
#   bash deploy/portainer/save-images.sh base llm                            base + Ollama
#
#   MONICOMM_IMAGE_PREFIX  where api and web come from (default ghcr.io/amit0604/monicomm)
set -euo pipefail

ROOT="$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
DIST="$ROOT/deploy/offline/dist"
PREFIX="${MONICOMM_IMAGE_PREFIX:-ghcr.io/amit0604/monicomm}"
# shellcheck source=deploy/offline/lib.sh
. "$ROOT/deploy/offline/lib.sh"

PARTS=("$@")
[ ${#PARTS[@]} -gt 0 ] || PARTS=(app base)

# save <file name> <image>...: save gzipped, checksum
save() {
  local name="$1"
  shift
  # a local image (built or tagged here) is used as it is; only a missing one is pulled
  for image in "$@"; do
    docker image inspect "$image" >/dev/null 2>&1 || docker pull -q "$image" >/dev/null
  done
  echo "== $name: $*"
  docker save "$@" | gzip > "$DIST/$name"
  (cd "$DIST" && sha256sum "$name" > "$name.sha256")
}

mkdir -p "$DIST"
for part in "${PARTS[@]}"; do
  case "$part" in
    app)
      VERSION="${MONICOMM_VERSION:?set MONICOMM_VERSION, e.g. v1.1.1}"
      save "monicomm-app-images-$VERSION.tar.gz" "$PREFIX-api:$VERSION" "$PREFIX-web:$VERSION"
      ;;
    base)
      save monicomm-base-images.tar.gz \
        "$(image_of "$ROOT/docker-compose.yml" db)" "$(image_of "$ROOT/docker-compose.yml" queue)"
      ;;
    llm) save monicomm-llm-image.tar.gz "$(image_of "$ROOT/docker-compose.yml" llm)" ;;
    *)
      echo "unknown part: $part (app, base or llm)" >&2
      exit 2
      ;;
  esac
done

ls -l "$DIST"/monicomm-*images*.tar.gz
