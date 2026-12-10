#!/usr/bin/env bash
# End-to-end test: starts the whole stack with demo data and login on, makes a test admin, and drives
# every page in a headless browser (e2e/run.mjs). Used by CI; developers can run it too (Docker,
# Node and Chrome or Edge). Own project, networks, env file and port: it never touches a stack that
# is already running here, and its cleanup removes only its own volumes.
# E2E_SCRIPT=screenshots.mjs E2E_OUT=docs/screenshots takes the README's screenshots instead.
set -euo pipefail
cd "$(dirname "$0")/.."

export COMPOSE_PROJECT_NAME="${COMPOSE_PROJECT_NAME:-monicomm-e2e}"
export MONICOMM_NETWORK_PREFIX="$COMPOSE_PROJECT_NAME"
# its own ingest volume: the default name is shared, and the cleanup (down -v) would delete it
export MONICOMM_INGEST_VOLUME="$COMPOSE_PROJECT_NAME-ingest"
export MONICOMM_VERSION="${MONICOMM_VERSION:-e2e}"
export MONICOMM_HTTP_PORT="${MONICOMM_E2E_PORT:-18081}"
export MONICOMM_ENV_FILE=.env.e2e      # git-ignored (.env.*)
OUT="$PWD/${E2E_OUT:-e2e/out}"   # screenshots
WORK="$(mktemp -d)"

py() { command -v python3 >/dev/null && python3 "$@" || python "$@"; }
SECRET_KEY="$(py -c 'import base64, os; print(base64.urlsafe_b64encode(os.urandom(32)).decode())')"
py -c 'import secrets; print(secrets.token_urlsafe(18))' > "$WORK/password"

# demo data, login on, a fresh secret key; everything else from .env.example
{
  grep -v -E '^(MONICOMM_ENV|MONICOMM_DEMO_DATA|MONICOMM_AUTH_PROVIDER|MONICOMM_SECRET_KEY)=' .env.example
  echo "MONICOMM_ENV=dev"
  echo "MONICOMM_DEMO_DATA=true"
  echo "MONICOMM_AUTH_PROVIDER=local"
  echo "MONICOMM_SECRET_KEY=$SECRET_KEY"
} > "$MONICOMM_ENV_FILE"

cleanup() {
  docker compose --env-file "$MONICOMM_ENV_FILE" down -v --remove-orphans >/dev/null 2>&1 || true
  rm -rf "$WORK" "$MONICOMM_ENV_FILE"
}
trap cleanup EXIT

echo "==> Building and starting the stack ($COMPOSE_PROJECT_NAME, port $MONICOMM_HTTP_PORT)"
docker compose --env-file "$MONICOMM_ENV_FILE" up -d --build --wait --wait-timeout 300

echo "==> Making the test admin"
docker compose --env-file "$MONICOMM_ENV_FILE" exec -T api python -c "
import sys
from app.core import users
from app.core.config import get_settings
users.add(get_settings(), users.NewUser(name='e2e-admin', role='admin', password=sys.stdin.read().strip()))
" < "$WORK/password"

if [ "${E2E_SCRIPT:-}" = screenshots.mjs ]; then
  echo "==> Adding demo incidents and a demo capture"
  docker compose --env-file "$MONICOMM_ENV_FILE" exec -T api python - < e2e/seed.py > "$WORK/demo.pcap"
  export DEMO_PCAP="$WORK/demo.pcap"
fi

echo "==> Driving the app in a headless browser"
( cd e2e && npm ci --no-audit --no-fund --silent )
BASE="http://localhost:$MONICOMM_HTTP_PORT" E2E_USER=e2e-admin PASSWORD_FILE="$WORK/password" \
  OUT="$(cd "$(dirname "$OUT")" 2>/dev/null && pwd || echo "$PWD/e2e")/$(basename "$OUT")" \
  node "e2e/${E2E_SCRIPT:-run.mjs}"
