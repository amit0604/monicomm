#!/bin/sh
# Keeps TRUSTED_RELAYS in this collector's .env in step with Monicomm's Admin page
# (Data sources > Providers): which relay addresses may name the device a message is from.
# Run from cron on the syslog server VM, as the user that runs docker compose:
#
#   */5 * * * * cd /opt/monicomm/collector/syslog-server && ./relay-sync.sh >> /var/log/monicomm-relay-sync.log 2>&1
#
# Needs in .env: MONICOMM_RELAYS_URL (and MONICOMM_RELAYS_CA for an internal CA).
# Needs secrets/relays.token: this collector's token from the Admin page (Data sources > Collectors), mode 600.
# When Monicomm can't be reached the current list stays. Vector is restarted only when the list changed.
set -eu
cd "$(dirname "$0")"

ENV_FILE=.env
TOKEN_FILE=secrets/relays.token

value() { sed -n "s/^$1=//p" "$ENV_FILE" | tail -n 1; }
URL="$(value MONICOMM_RELAYS_URL)"
CA="$(value MONICOMM_RELAYS_CA)"
[ -n "$URL" ] || { echo "relay-sync: MONICOMM_RELAYS_URL is empty in $ENV_FILE, nothing to do"; exit 0; }
[ -r "$TOKEN_FILE" ] || { echo "relay-sync: missing $TOKEN_FILE" >&2; exit 1; }

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
(umask 077 && printf 'Authorization: Bearer %s\n' "$(tr -d ' \r\n' < "$TOKEN_FILE")" > "$TMP/headers")
set -- -fsS --max-time 20 -H @"$TMP/headers" -o "$TMP/relays"
[ -n "$CA" ] && set -- "$@" --cacert "$CA"
if ! curl "$@" "$URL"; then
  echo "relay-sync: can't reach Monicomm, keeping the current list" >&2
  exit 1
fi

# One `address=provider_id` per line. Anything else means a wrong URL or a proxy page: keep the current list.
if grep -qvE '^[0-9A-Fa-f.:]{2,45}=[0-9a-z]{1,40}$' "$TMP/relays"; then
  echo "relay-sync: unexpected answer from $URL, keeping the current list" >&2
  exit 1
fi
NEW="$(paste -sd, "$TMP/relays")"
OLD="$(value TRUSTED_RELAYS)"
[ "$NEW" = "$OLD" ] && exit 0

if grep -q '^TRUSTED_RELAYS=' "$ENV_FILE"; then
  sed "s/^TRUSTED_RELAYS=.*/TRUSTED_RELAYS=$NEW/" "$ENV_FILE" > "$TMP/env"
else
  { cat "$ENV_FILE"; echo "TRUSTED_RELAYS=$NEW"; } > "$TMP/env"
fi
cat "$TMP/env" > "$ENV_FILE"  # keeps the file's owner and mode
echo "relay-sync: trusted relays now: ${NEW:-none}"
docker compose up -d
