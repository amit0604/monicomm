# Provider relay: syslog through Checkmk

Some devices send syslog only to Checkmk, and Monicomm can't reach them directly. In that case the Checkmk host
relays them: its rsyslog sends a copy of every device message to the Monicomm syslog collector, with the
device's address in RFC 5424 structured data, `[origin ip="10.0.1.2"]`. The collector believes `[origin]`
only from the relay addresses listed for a provider on Monicomm's Admin page (Data sources > Providers). From
any other sender it is ignored, so a device can't pose as another device. Plan: `plans/third-party-providers/plan.md`.

```
devices ─ UDP/TCP 514 ─► Checkmk host ─┬─► Checkmk (unchanged)
                          (rsyslog)    └─ TCP 514, [origin ip] ─► Monicomm syslog collector ─► Monicomm
```

Monicomm never connects to Checkmk and keeps no Checkmk credentials. Written for Checkmk 2.5 (Community, OMD).

## 1. Find out how Checkmk receives syslog now

On the Checkmk host, as root (`SITE` is your site name; `omd sites` lists them):

```sh
omd config SITE show MKEVENTD_SYSLOG        # on = the Event Console listens on UDP 514 itself
omd config SITE show MKEVENTD_SYSLOG_TCP    # on = ... and on TCP 514
ss -lunp | grep ':514 '                     # who has UDP 514: mkeventd, or rsyslogd
ss -ltnp | grep ':514 '                     # who has TCP 514
```

- **Setup A**: `MKEVENTD_SYSLOG` is `on` and `ss` shows `mkeventd` on 514. The Event Console receives the
  devices' syslog itself.
- **Setup B**: `MKEVENTD_SYSLOG` is `off` and `ss` shows `rsyslogd` on 514. The system rsyslog receives it
  (and writes files, or feeds the Event Console).
- Nothing on 514: Checkmk doesn't receive syslog from devices, so there is nothing to relay. Point the devices
  at the Monicomm collector directly.

## 2. Open the firewall

Allow **Checkmk host → Monicomm syslog collector, TCP 514**. Check it from the Checkmk host:

```sh
nc -vz COLLECTOR_IP 514
```

## 3. Register the provider in Monicomm

Admin > Data sources:

1. Collectors: the syslog collector must be registered. Give it a token (Token button) for step 5.
2. Providers > Add provider: type Checkmk, relay address = the Checkmk host's address **as the collector sees
   it** (its source address toward the collector, after any NAT), collector = that syslog collector.

## 4. Configure rsyslog on the Checkmk host

**Setup B** (rsyslog already has 514): copy [`monicomm-relay.conf`](monicomm-relay.conf) to
`/etc/rsyslog.d/60-monicomm-relay.conf` and replace `COLLECTOR_IP`.

**Setup A** (the Event Console has 514): rsyslog takes over 514 and hands every message to the Event
Console through its event pipe, so Checkmk keeps seeing everything.

```sh
omd stop SITE
omd config SITE set MKEVENTD_SYSLOG off
omd config SITE set MKEVENTD_SYSLOG_TCP off
omd start SITE
```

Then copy [`monicomm-relay-ec.conf`](monicomm-relay-ec.conf) to `/etc/rsyslog.d/60-monicomm-relay.conf` and
replace `SITE` and `COLLECTOR_IP`. If the main `/etc/rsyslog.conf` already loads `imudp`/`imtcp` or listens on
514, remove those lines there (rsyslog refuses to load a module twice). Check the event pipe path exists:
`ls -l /omd/sites/SITE/tmp/run/mkeventd/events`.

rsyslog runs as the `syslog` user, which can't write to the site's pipe by default (`Could not open output pipe
... Permission denied` in `journalctl -u rsyslog`). On Ubuntu both the group and AppArmor have to allow it:

```sh
usermod -aG SITE syslog
cat >> /etc/apparmor.d/local/usr.sbin.rsyslogd <<'AA'
/omd/sites/SITE/tmp/run/mkeventd/events rw,
/opt/omd/sites/SITE/tmp/run/mkeventd/events rw,
AA
apparmor_parser -r /etc/apparmor.d/usr.sbin.rsyslogd
```

The Event Console drops messages that match no rule: add a rule pack with a rule (state "set by syslog",
syslog priority emerg to warning) and activate the changes.

Both setups:

```sh
rsyslogd -N1                    # config check
systemctl restart rsyslog
logger -n 127.0.0.1 -P 514 -d "monicomm relay test"   # then look for it in Checkmk and in Monicomm
```

Setup A changes how the Event Console receives syslog. Do it in a maintenance window and check that events
still arrive in the Event Console afterwards. To undo, remove the file, restart rsyslog, and set
`MKEVENTD_SYSLOG` back to `on`.

## 5. Keep the collector's trusted list in step

With the Portainer stack (`deploy/portainer/monicomm-syslog-stack.yml`), set `TRUSTED_RELAYS=<relay-ip>=<provider
id>` in the stack's variables and update the stack instead. On a VM:

On the syslog collector VM, in `collector/syslog-server/`:

```sh
echo 'TOKEN-FROM-STEP-3' > secrets/relays.token && chmod 600 secrets/relays.token
# .env: MONICOMM_RELAYS_URL=https://<monicomm>/api/v1/collectors/relays (and MONICOMM_RELAYS_CA if needed)
./relay-sync.sh             # writes TRUSTED_RELAYS to .env and restarts Vector when it changed
```

and add it to cron (`*/5 * * * *`, see the top of `relay-sync.sh`). Without Monicomm access, set
`TRUSTED_RELAYS=CHECKMK_IP=PROVIDER_ID` in `.env` by hand (the provider ID is on the Admin page) and run
`docker compose up -d`.

## What Monicomm gets

Each relayed message arrives with `source_ip` = the device (from `[origin ip]`), `relayed_by` = the relay's
address, and `provider_id`. A message from a relay without a usable `[origin ip]` keeps the relay's own address
and gets `origin_missing: true`. The raw archive files relayed lines under the device's address, as
`<time> <device> via <relay> <line>`.

Monicomm matches each device by IP, then by name (the hostname in the message, domain stripped), then by a
mapping an admin adds. Hosts that match nothing are listed under the provider on the Admin page, where they can
be mapped to a device.

Note: the relay rewrites each message as RFC 5424 and replaces any structured data the device sent with
`[origin]`. The message text itself is unchanged.
