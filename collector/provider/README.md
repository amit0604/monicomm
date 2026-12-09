# collector/provider: provider poller (Checkmk first)

Reads a monitoring system the devices already report to and writes what it says into Monicomm's ingest
directory as normalized records (`monicomm.state.v1`, contract in `../README.md`). Monicomm's pages read those
records and never care which system wrote them; a new system (LibreNMS, Zabbix) is one more adapter class with the
same methods (`monicomm_provider/adapter.py`). Plan: `plans/third-party-providers/plan.md` (phase 3).

```
Checkmk REST API ──GET only──► provider (this) ──► <ingest>/<day>/state.jsonl ──► Monicomm api
 (automation user, read-only)    every 60 s         (monicomm-ingest volume)        Dashboard: devices, states,
                                                                                    Checkmk problems as alerts
```

- **Read-only.** Every request is a GET (a test checks it). Give it an automation user in a role without write
  permissions. Nothing here talks to devices.
- **The secret stays here.** `CHECKMK_SECRET` (or `CHECKMK_SECRET_FILE`) lives in this stack's environment; it is
  never written to the ingest files or logs, and Monicomm never sees it.
- **On / off in Monicomm.** Records count only while the provider named by `PROVIDER_ID` is registered and turned
  on in Admin > Data sources > Providers.
- **What it sends per poll** (two requests): every host (name, address, up/down/unreachable, since when, parents)
  and every service that is **not OK** (warning, critical, unknown), with the check's text (at most 1,000
  characters). A problem that clears in Checkmk is gone from Monicomm one poll later. After each poll, one
  `monicomm.provider_health.v1` line says whether it worked.
- **Links** (`monicomm.link.v1`): each host's Checkmk parents (a link without ports), and the LLDP / CDP neighbor
  rows in Checkmk's HW/SW inventory (port to port). The inventory is read every 15 minutes through
  `/<site>/check_mk/host_inv_api.py` (GET, 20 hosts per request); its rows are found by node name (any node whose
  path says `lldp` or `cdp`, such as `networking > lldp_cache > neighbours`), since the exact node differs per
  Checkmk version and inventory plugin. If the inventory can't be read, parents still go out and the health line's
  `inventory_error` says why. `CHECKMK_INVENTORY=false` turns it off. In Monicomm, the Mapper and Analyzer draw
  these links; Monicomm's own LLDP poll wins when both describe the same two devices, and the inventory wins over
  parents.
- **Device identity.** A Checkmk host and an SNMP-polled device with the same IP are one device on the Dashboard;
  each source's view is kept next to the other's, never merged. A host Monicomm doesn't poll appears as a device of
  its own, with Checkmk's host state as its reachability.
- Python standard library only: nothing to install, nothing fetched at run time.

## Run

Portainer (same Docker host as the monicomm stack): `deploy/portainer/monicomm-provider-stack.yml`, after building
the image and pushing it to your registry:

```bash
docker build -t monicomm-provider:0.1.0 collector/provider
docker tag monicomm-provider:0.1.0 nexus.example.internal:5000/monicomm-provider:0.1.0
docker push nexus.example.internal:5000/monicomm-provider:0.1.0
```

Plain Compose: `cp .env.example .env`, fill it in, `docker compose up -d --build`. Logs show
`connected: checkmk 2.5.0p3, 40 hosts` and one line per poll.

## Checkmk side

1. Setup > Users > Add user: an automation user (e.g. `monicomm-ro`) with an automation secret, in a role that can
   only read (copy "Guest user", or a role without "Write access to all hosts and folders").
2. The user must see the hosts it should report: contact groups, or the role's "See all host and services" read
   permission.
3. For port-to-port links: the HW/SW inventory must run on the switches (the "Do hardware/software inventory"
   rule, plus SNMP LLDP/CDP inventory) and the user must be allowed to see it.
4. Test from the Docker host: `curl -H "Authorization: Bearer monicomm-ro <secret>"
   https://<checkmk>/<site>/check_mk/api/1.0/version`.

## Develop

```bash
cd collector/provider
uv run --project ../../api python -m pytest      # recorded Checkmk answers in tests/fixtures, no live Checkmk
```
