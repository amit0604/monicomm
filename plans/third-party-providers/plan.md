# Plan: third-party providers (Checkmk and other syslog / SNMP / monitoring systems as data sources)

Status: **PROPOSED**, for team review. No code yet. Written 2026-12-03.

## Overview

Many sites already have a monitoring system the network devices report to: Checkmk, LibreNMS, Zabbix, a central
syslog server such as Graylog. On the user's site **all devices report to Checkmk today**, and changing every
device to also report to Monicomm is not practical.

This plan lets an admin add such a system in the Admin page as a **provider**, and Monicomm then uses its data
everywhere: the Dashboard, the Incident Investigator, the Mapper and the Analyzer, and Chat AI (live tools and the
knowledge store of `plans/knowledge-rag/plan.md`). A provider is not a new pipeline: it is an **adapter** that turns
the third party's data into the event records Monicomm already understands, so every module gets it without
knowing where it came from.

The hard rules stay as they are: nothing calls the internet (CLAUDE.md rule 1), the Monicomm api stays on its
internal network and holds no third-party or device credentials (decision 2026-11-30), and everything is read-only
toward devices and toward the provider (rule 3).

## The idea in one picture

```
 Third-party systems                     collector VMs                                   Monicomm
 ───────────────────                     ─────────────                                   ────────
 Checkmk  ── syslog / traps (relay) ──►  ┐
 Graylog / any syslog ── relay ───────►  ├─► provider adapter ─► normalized records ─► ingest (mTLS) ─► store
 Checkmk / LibreNMS / Zabbix ── REST ──► ┘   (one per type)      + provider + device id                   │
 devices ── direct syslog / SNMP ──────────► syslog-server, snmp-server (as today) ─►┘                    │
                                                                                                          ├─► Dashboard, Investigator,
                                                                                                          │   Mapper, Analyzer
                                                                                                          └─► Chat AI: live tools + RAG
```

## Goals and non-goals

Goals:
- An admin adds a provider in **Admin → Data sources → Providers**: type, address, which collector runs it, a
  read-only account, and sees its health.
- Devices that report only to Checkmk appear in Monicomm with their syslog, traps and states, with the **original
  device IP** kept (Monicomm matches everything to devices by it).
- Every module reads provider data through the same records and shows where an item came from ("from Checkmk").
- Chat AI answers from provider data through read-only tools (now) and the knowledge store (history), citing the
  provider as a source.
- New provider types are added by writing one adapter, not by changing the modules.

Non-goals:
- Replacing Monicomm's own SNMP poller. Monitoring systems keep summarized check results and graphs, not the raw
  MIB rows (interface counters, LLDP/CDP neighbors, ARP, BGP/OSPF tables) the Mapper and Analyzer are built on.
  Monicomm's poller keeps polling; a provider may add topology it has (for example Checkmk parent/child).
- Writing anything to a provider or a device: no acknowledging Checkmk problems, no downtimes, no config.
- Cloud or SaaS providers. Only systems inside the closed network.

## Where we are today (facts from the code, 2026-12-03)

- Collectors (`collector/syslog-server`, `collector/snmp-server`) are separate Docker deployments on the device
  network. They send three record types to Monicomm's ingest over Vector with mutual TLS: `monicomm.syslog.v1`,
  `monicomm.trap.v1`, `monicomm.snmp_metric.v1` (contract in `collector/README.md`). Every record has
  `collector_id` and `source_ip` = the device.
- Collectors are registered in the Admin page (`api/app/modules/admin/sources.py`: allow-list by `collector_id`,
  health, access token). The SNMP poller already pulls its device list from Monicomm with that token
  (`GET /api/v1/collector/targets`). The same pattern can carry provider settings.
- Records land as JSON lines in the ingest directory and are read by `investigator/listener.py` and
  `core/live_snmp.py`. Which data a module shows is one rule, `core/data_sources.py`. Phase 0 of the RAG plan moves
  events and metrics into Postgres.
- Chat AI gets a bounded snapshot plus read-only MCP tools; the RAG plan adds built-in read-only tools and a
  knowledge store.
- Nothing in the code mentions Checkmk or any other monitoring system yet.

## Design

### 1. Two kinds of provider adapter

| Kind | What it does | Examples | Where it runs |
|---|---|---|---|
| **Relay** (push) | The provider forwards the syslog lines and SNMP traps it receives; the collector takes them in and keeps the **original sender** as `source_ip` | Checkmk, Graylog, rsyslog / syslog-ng relays, any trap forwarder | the existing `syslog-server` and `snmp-server` collectors, in relay mode |
| **Poller** (pull) | The collector reads the provider's API on a schedule (read-only account) and turns hosts, services and problems into records | Checkmk REST API, LibreNMS API, Zabbix API | a new `provider` service on a collector VM, one container, one adapter per type |

Both run on collector VMs, never in the Monicomm api. The api only receives records over the existing mTLS ingest.

### 2. Relay mode: keeping the real device IP

A relay re-sends what devices sent, so the network peer the collector sees is the relay, not the device. If
nothing is done, every event looks like it came from the Checkmk server.

- **Trusted relays:** each collector gets a list of relay addresses (from the Admin page, see section 5). Only for
  a peer on that list does the collector read the original sender from the message; anything else is treated as a
  device, so a device can't claim to be another one.
- **Syslog:** the relay adds the original sender IP. With rsyslog: RFC 5424 structured data
  `[origin ip="%fromhost-ip%"]` (the standard `origin` SD-ID), sent over TCP. The Vector pipeline takes
  `origin.ip` as `source_ip` for trusted peers and records `relayed_by`.
- **Traps:** net-snmp `snmptrapd` forwarding adds the `snmpTrapAddress.0` varbind (`.1.3.6.1.6.3.18.1.3.0`) with the
  original agent address. The trap shipper takes it as `source_ip` for trusted peers.
- **Checkmk specifics:** Checkmk's Event Console can listen on 514/162 itself (`omd config`: `MKEVENTD_SYSLOG`,
  `MKEVENTD_SNMPTRAP`). For syslog, rsyslog goes in front on the Checkmk host: it feeds the Event Console through
  its event pipe (as Checkmk documents) and sends a copy to Monicomm, so Checkmk works exactly as before. For traps
  a front `snmptrapd` would change the sender Checkmk sees, so the first version may relay **syslog only** and take
  Checkmk's view of trap-based problems through the poller (section 3) until we find a clean trap relay on that
  host. To be tested on the user's Checkmk version (open question 1).
- **Duplicates:** if a device reports both directly and through a relay, the same line arrives twice. The ingest
  drops a relayed record that matches a direct one (same device, same raw line, within 5 seconds).
- The raw archive on the syslog server keeps the relay line as received, plus the resolved `source_ip`.

### 3. Poller adapters

A small Python service (`collector/provider/`), its own `docker-compose.yml` and `.env.example`, pinned deps. Each
adapter implements one interface:

```python
class ProviderAdapter(Protocol):
    type: str                                   # "checkmk", "librenms", ...
    supplies: set[Supply]                       # what it can give, shown in the Admin page

    def check(self) -> Health: ...              # can we log in, version, how many hosts
    def hosts(self) -> list[ProviderHost]: ...  # name, addresses, labels/groups, parents
    def states(self, since) -> list[StateRecord]: ...   # host and service states, problems
```

- **Checkmk first** (REST API, `/check_mk/api/1.0`, an automation user with read-only rights):
  host config (name, IP, labels, parents), host and service states, open problems with their start time and output.
  Polled every 60 s; problems as state changes, not full copies every time.
- Records go out as a new contract version, **`monicomm.state.v1`** (`kind: state`), over the same mTLS ingest:

| Field | Type | Notes |
|---|---|---|
| `collector_id`, `provider_id`, `provider_type` | string | which collector ran which provider |
| `source_ip` | string | the host's address in the provider; the device key Monicomm matches on |
| `provider_host` | string | the provider's name for the host |
| `object` | string | `host` or `service`, and the service name (`Interface Gi1/0/2`, `CPU load`) |
| `state` | string | `ok` / `warning` / `critical` / `unknown` / `down` / `unreachable`, mapped to Monicomm statuses |
| `since` | timestamp | when the state started |
| `output` | string | the check's text, at most 1,000 characters |
| `observed_at` | timestamp | when the adapter read it |

- Provider passwords and API secrets live on the collector VM (`secrets/`, like the SNMPv3 credentials), never in
  Monicomm. The Admin page stores only the address, type and options.
- Topology: if a provider has parent/child relations (Checkmk parents), they go out as `monicomm.state.v1` host
  records with `parents`, and the Mapper may show them as "reported by Checkmk" links, apart from LLDP links.

### 4. Device identity

The same switch is `DEMO-core-sw-01` in Monicomm, `core-sw-01.site` in Checkmk, `10.0.1.2` in syslog and
`core-sw-01` as SNMP `sysName`. All provider records carry a **device id** set at ingest:

1. match by IP (any of the device's known addresses),
2. else by name (case-insensitive, domain stripped),
3. else a **manual mapping** an admin sets in Admin → Providers → "Unmatched hosts",
4. else the record is kept as "unknown device" and listed there, never dropped.

The same rule is used for direct and relayed records, so everything about a device lines up.

### 5. Admin: Data sources → Providers

A new section next to Collectors and Devices to poll:

- **Add a provider:** type (Checkmk, generic syslog relay, generic trap relay; later LibreNMS, Zabbix), a name, its
  address(es), which collector runs it, and options (poll interval, which host groups or labels to include).
- **Supplies:** what this provider gives (syslog, traps, states, topology), from the adapter.
- **Health:** last record received per kind, records per hour, last error, the adapter's `check()` result.
- **Unmatched hosts:** hosts the identity rule couldn't match, with a picker to map them to a device.
- Collectors fetch their provider list the way the SNMP poller fetches its targets today (token,
  `GET /api/v1/collector/providers`), so a change in the Admin page reaches the collector within 5 minutes.
- Admin only; every change is logged.

### 6. How the modules use it

Modules read normalized records (after RAG phase 0: the database), so they don't change per provider.

| Data | Dashboard | Investigator | Mapper | Analyzer |
|---|---|---|---|---|
| syslog (direct or relayed) | events list | incident evidence and correlation | — | — |
| traps (direct or relayed) | events list | incident evidence | link down/up marks | — |
| provider states | device status, open alerts | incidents start from provider problems too | node status | current state before a change |
| SNMP metrics (Monicomm poller) | as today | as today | LLDP links, load | as today |
| provider topology | — | blast radius when LLDP is missing | "reported by Checkmk" links | paths when LLDP is missing |

- Every item shows its origin with a small source tag ("Checkmk", "direct"). Status still follows PROJECT.md 6A:
  color + icon + text.
- When Monicomm's own status and the provider's disagree (Checkmk says down, SNMP still answers), both are shown,
  never silently merged. The Investigator flags the disagreement.

### 7. How Chat AI uses it

This uses the RAG plan, with providers as one more input:

- **Live tools** (RAG phase 1) get a `provider` filter and one more tool, `provider_problems(device?, provider?)`:
  "What does Checkmk say is wrong with edge-rtr-02?".
- **Knowledge store** (RAG phase 3): `device_day`, `incident` and `log_pattern` documents include provider events
  and states, and each document's `source_refs` names the provider, so answers cite "Checkmk, 03/12 02:10".
- The model never gets provider credentials or the provider's address; it only sees records already in Monicomm.

## Safety and the hard rules

- **Air gap:** adapters talk only to systems inside the closed network; no cloud providers. `scripts/check_airgap.py`
  covers `collector/provider/` too.
- **Read-only:** provider accounts must be read-only (Checkmk: an automation user in a role without write
  permissions). The adapter interface has no write methods; a test checks it only sends GET requests.
- **No credentials in Monicomm:** secrets stay on the collector VM. The Admin page shows "set on the collector".
- **Spoofing:** only trusted relay addresses may set another `source_ip`; everything else is the peer address.
- **Size limits:** state output capped at 1,000 characters, at most 10,000 host/service states per poll, and the
  ingest's existing rate limits apply.

## How we know it works

- Collector e2e test (`collector/test/e2e.sh`) gets a relay case: an rsyslog container relays lines from a fake
  device; Monicomm records show the fake device's IP and `relayed_by`, and a line from an untrusted peer that
  claims an origin keeps the peer's IP.
- Same for traps with a forwarding `snmptrapd`.
- Checkmk adapter tests against recorded REST answers (no live Checkmk in CI), for each supported Checkmk version.
- Identity rule unit tests: IP, name, manual mapping, unknown.
- On the user's lab: devices that report only to Checkmk appear on the Dashboard with events and states, and Chat AI
  answers "what does Checkmk say about X" with a Checkmk source.

## Phases

| Phase | What | Depends on |
|---|---|---|
| 0 | Events and metrics into Postgres (RAG plan phase 0) | — |
| 1 (**built** 2026-12-03, on files) | Provider registry in the Admin page, `provider` fields in the contract, identity rule, relay mode for **syslog** in the syslog collector, rsyslog snippet for the Checkmk host | 0 for storing; relay mode can ship first on files |
| 2 | Relay mode for traps; de-duplication | 1 |
| 3 | `collector/provider/` service and the Checkmk poller adapter (`monicomm.state.v1`); Dashboard and Investigator use states. **Step 1 built 2026-12-09** (poller, adapter, state.v1, Dashboard). **Step 2 built 2026-12-09:** `link.v1` from Checkmk parents and from the LLDP neighbors in Checkmk's HW/SW inventory (the site's switches have them, confirmed 2026-12-09), so the Mapper and Analyzer get port-to-port links without Monicomm's own SNMP poller. **Step 3 built 2026-12-09:** the SNMP poller as a Portainer stack (`deploy/portainer/monicomm-snmp-stack.yml`), for port load (and exact LLDP where Checkmk's inventory lacks it); traps stay on the VM | 1 |
| 4 | Chat AI: `provider` filter and `provider_problems` tool; provider data in knowledge documents | RAG phases 1 and 3 |
| 5 | More adapters (LibreNMS, Zabbix, Graylog) as sites need them; provider topology in the Mapper and Analyzer | 3 |

Phase 1 alone already gets the user's devices' syslog into Monicomm through Checkmk.

## Decisions for the team

1. Adapters run on collector VMs, not in the api (keeps the api cut off and credential-free). **Recommended.**
2. A new contract record `monicomm.state.v1` for provider states, instead of squeezing them into syslog records.
3. Relay identity through RFC 5424 `origin ip` (syslog) and `snmpTrapAddress.0` (traps), trusted by peer address.
4. Show disagreements between sources instead of merging them.
5. Checkmk is the first poller adapter.

## Open questions

1. The user's Checkmk version and edition, and how it receives syslog and traps (Event Console listeners or the
   system's rsyslog / snmptrapd). Decides the trap relay in section 2.
2. Can the Checkmk host reach the Monicomm collectors (TCP 514, UDP 162, TCP 6000 for a collector on the same VM)?
3. Do the devices' SNMP access lists allow only Checkmk? Monicomm's poller needs to be added there for metrics and
   LLDP.
4. Retention for provider states (suggest the same as events: 90 days).
5. Should provider problems be able to open Investigator incidents on their own, or only add evidence to incidents
   Monicomm opens?
