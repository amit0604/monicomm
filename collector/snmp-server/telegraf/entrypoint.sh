#!/bin/sh
# Generates Telegraf SNMP input configs from inventory/devices.csv and the templates,
# then starts Telegraf. Credentials come from the snmp_ro secret as environment variables
# that Telegraf substitutes (${SNMP_USER} etc.), so they never land in a config file.
set -eu

# The Portainer stack has no files: it writes the config to TELEGRAF_DIR and passes the credentials
# as environment variables instead of the snmp_ro secret file.
SECRET_FILE="${SECRET_FILE:-/run/secrets/snmp_ro}"
TELEGRAF_DIR="${TELEGRAF_DIR:-/etc/telegraf}"
INVENTORY="${INVENTORY:-/etc/monicomm/inventory/devices.csv}"
TEMPLATES="$TELEGRAF_DIR/templates"
OUT=/tmp/telegraf.d
V3_BLOCK=/tmp/snmp_v3_block

if [ -r "$SECRET_FILE" ]; then
  set -a
  # shellcheck disable=SC1090
  . "$SECRET_FILE"
  set +a
elif [ -z "${SNMP_USER:-}${SNMP_COMMUNITY:-}" ]; then
  echo "poller: missing secret $SECRET_FILE (or SNMP_USER / SNMP_COMMUNITY in the environment)" >&2
  exit 1
fi

# The CA that signed Monicomm's HTTPS certificate, given as PEM text (Portainer stack).
if [ -n "${MONICOMM_TARGETS_CA_PEM:-}" ]; then
  printf '%s
' "$MONICOMM_TARGETS_CA_PEM" > /tmp/monicomm-ca.pem
  MONICOMM_TARGETS_CA=/tmp/monicomm-ca.pem
  unset MONICOMM_TARGETS_CA_PEM
fi

# Optional: the device list from Monicomm's Admin page (Data sources > Devices to poll).
# MONICOMM_TARGETS_URL in .env, MONICOMM_TARGETS_TOKEN (this collector's token from the Admin page)
# in the snmp_ro secret. Without them, or when Monicomm can't be reached, inventory/devices.csv is used.
PULLED=/tmp/devices.from-monicomm.csv
HEADERS=/tmp/monicomm-auth
TOKEN="${MONICOMM_TARGETS_TOKEN:-}"
unset MONICOMM_TARGETS_TOKEN  # Telegraf doesn't need it
pull() {
  [ -n "${MONICOMM_TARGETS_URL:-}" ] && [ -n "$TOKEN" ] || return 1
  (umask 077 && printf 'Authorization: Bearer %s\n' "$TOKEN" > "$HEADERS")  # not on the command line
  if [ -n "${MONICOMM_TARGETS_CA:-}" ]; then set -- "$1" --cacert "$MONICOMM_TARGETS_CA"; fi
  out="$1"
  shift
  curl -fsS --max-time 20 "$@" -H @"$HEADERS" "$MONICOMM_TARGETS_URL" -o "$out.tmp" \
    && head -n 1 "$out.tmp" | grep -q '^name,ip,vendor,role' \
    && mv "$out.tmp" "$out"
}
if pull "$PULLED"; then
  INVENTORY="$PULLED"
  echo "poller: device list from Monicomm ($(($(wc -l < "$PULLED") - 1)) device(s))"
elif [ -n "${MONICOMM_TARGETS_URL:-}" ]; then
  echo "poller: can't get the device list from Monicomm, using $INVENTORY" >&2
fi
if [ ! -r "$INVENTORY" ]; then
  echo "poller: missing $INVENTORY (copy inventory/devices.example.csv and edit)" >&2
  exit 1
fi
# SNMPv3 (default) or, where the devices only have a read-only community, SNMP_VERSION=2c.
if [ "${SNMP_VERSION:-3}" = 2c ]; then
  : "${SNMP_COMMUNITY:?set SNMP_COMMUNITY for SNMP_VERSION=2c}"
  echo "poller: SNMPv2c (read-only community)"
  cat > "$V3_BLOCK" <<'EOF'
  version = 2
  community = "${SNMP_COMMUNITY}"
  timeout = "5s"
  retries = 2
  max_repetitions = 20
  agent_host_tag = "source"
EOF
else
: "${SNMP_USER:?set SNMP_USER in the snmp_ro secret}"
: "${SNMP_AUTH_PASS:?set SNMP_AUTH_PASS in the snmp_ro secret}"
: "${SNMP_PRIV_PASS:?set SNMP_PRIV_PASS in the snmp_ro secret}"
export SNMP_AUTH_PROTOCOL="${SNMP_AUTH_PROTOCOL:-SHA}"
export SNMP_PRIV_PROTOCOL="${SNMP_PRIV_PROTOCOL:-AES}"

cat > "$V3_BLOCK" <<'EOF'
  version = 3
  sec_level = "authPriv"
  sec_name = "${SNMP_USER}"
  auth_protocol = "${SNMP_AUTH_PROTOCOL}"
  auth_password = "${SNMP_AUTH_PASS}"
  priv_protocol = "${SNMP_PRIV_PROTOCOL}"
  priv_password = "${SNMP_PRIV_PASS}"
  timeout = "5s"
  retries = 2
  max_repetitions = 20
  agent_host_tag = "source"
EOF
fi

mkdir -p "$OUT"
rm -f "$OUT"/*.conf

total=0
for tmpl in "$TEMPLATES"/*.conf.tmpl; do
  match=$(sed -n 's/^# moni-match:[[:space:]]*//p' "$tmpl" | head -n 1)
  vendor=$(printf '%s\n' "$match" | sed -n 's/.*vendor=\([^[:space:]]*\).*/\1/p')
  role=$(printf '%s\n' "$match" | sed -n 's/.*role=\([^[:space:]]*\).*/\1/p')
  vendor="${vendor:-*}"
  role="${role:-*}"

  # CSV columns: name,ip,vendor,role. "#" lines and the header are skipped.
  agents=$(awk -F, -v v="$vendor" -v r="$role" '
    NR == 1 || /^[[:space:]]*#/ || NF < 4 { next }
    {
      gsub(/[[:space:]\r]/, "")
      if ((v == "*" || index("|" v "|", "|" $3 "|")) && (r == "*" || index("|" r "|", "|" $4 "|"))) {
        printf "%s\"udp://%s:161\"", (n++ ? ", " : ""), $2
      }
    }' "$INVENTORY")

  name=$(basename "$tmpl" .tmpl)
  if [ -z "$agents" ]; then
    echo "poller: $name: no matching devices, skipped"
    continue
  fi
  count=$(printf '%s' "$agents" | tr ',' '\n' | grep -c udp)
  total=$((total + count))

  awk -v agents="[$agents]" -v block="$V3_BLOCK" '
    $1 == "@SNMP_V3@" { while ((getline line < block) > 0) print line; close(block); next }
    { gsub(/@AGENTS@/, agents); print }
  ' "$tmpl" > "$OUT/$name"
  echo "poller: $name: $count device(s)"
done

if [ "$total" -eq 0 ]; then
  echo "poller: no devices in $INVENTORY" >&2
  exit 1
fi

# ICMP reachability for the Dashboard: every device, every 60 s, 3 echoes. One input per device so
# each row carries the device's IP (source) and name (sysName), like the SNMP rows. PING_DEVICES=false
# turns it off. Needs CAP_NET_RAW (docker-compose.yml).
if [ "${PING_DEVICES:-true}" != "false" ]; then
  awk -F, '
    NR == 1 || /^[[:space:]]*#/ || NF < 4 { next }
    {
      gsub(/[[:space:]\r"\\]/, "", $2)
      name = $1
      gsub(/["\\\r]/, "", name)
      if ($2 == "") next
      printf "[[inputs.ping]]\n  urls = [\"%s\"]\n  method = \"native\"\n  count = 3\n", $2
      printf "  ping_interval = 1.0\n  deadline = 10\n  interval = \"60s\"\n"
      printf "  [inputs.ping.tags]\n    source = \"%s\"\n    sysName = \"%s\"\n\n", $2, name
      n++
    }
    END { printf "poller: ping: %d device(s)\n", n > "/dev/stderr" }
  ' "$INVENTORY" > "$OUT/90-ping.conf"
fi

if [ "$INVENTORY" != "$PULLED" ]; then
  exec telegraf --config "$TELEGRAF_DIR/telegraf.conf" --config-directory "$OUT"
fi

# Pulled from Monicomm: check every 5 minutes. When the list changed, stop; the restart policy
# starts the poller again with the new list. Polling never stops because Monicomm is away.
telegraf --config "$TELEGRAF_DIR/telegraf.conf" --config-directory "$OUT" &
TELEGRAF=$!
trap 'kill -TERM "$TELEGRAF" 2>/dev/null' TERM INT
while kill -0 "$TELEGRAF" 2>/dev/null; do
  sleep 300 &
  wait $! || true
  if pull "$PULLED.new" && ! cmp -s "$PULLED.new" "$PULLED"; then
    echo "poller: the device list changed in Monicomm, restarting"
    kill -TERM "$TELEGRAF"
    wait "$TELEGRAF" || true
    exit 0
  fi
done
wait "$TELEGRAF"
