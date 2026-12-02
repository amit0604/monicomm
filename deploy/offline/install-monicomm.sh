#!/usr/bin/env bash
# Installs or upgrades Monicomm from an offline bundle, on the Monicomm VM inside the closed network.
#
#   cat monicomm-v1.2.0.tar.gz.part-* | tar -xzf -      (after: sha256sum -c monicomm-v1.2.0.sha256)
#   cd monicomm-v1.2.0 && sudo ./install-monicomm.sh /srv/monicomm
#
# Loads the images, copies the compose files to the install folder, keeps an existing .env, and starts
# the stack without building or pulling anything. Nothing here needs the internet.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
DEST="${1:-/srv/monicomm}"
# shellcheck disable=SC1091
. "$HERE/RELEASE"

echo "== loading images"
gunzip -c "$HERE/images/monicomm-images.tar.gz" | docker load

echo "== files to $DEST"
mkdir -p "$DEST"
cp "$HERE"/docker-compose*.yml "$HERE/.env.example" "$HERE/README.md" "$DEST/"
if [ ! -f "$DEST/.env" ]; then
  cp "$HERE/.env.example" "$DEST/.env"
  echo "   new $DEST/.env from .env.example: edit it (README, setup guide step 2), then run this again"
  exit 0
fi

# point the stack at the loaded images
set_env() { grep -q "^$1=" "$DEST/.env" && sed -i "s|^$1=.*|$1=$2|" "$DEST/.env" || echo "$1=$2" >> "$DEST/.env"; }
set_env MONICOMM_IMAGE_PREFIX "$image_prefix"
set_env MONICOMM_VERSION "$version"

echo "== starting Monicomm $version"
cd "$DEST"
docker compose up -d --no-build --pull never --wait
docker compose ps
echo "Local AI: load a model pack with ./load-model.sh monicomm-models-<name>.tar $DEST (README, setup guide step 1)"
