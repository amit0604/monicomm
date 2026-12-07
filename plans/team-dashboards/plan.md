# Plan: team dashboards (custom dashboards that users build and share)

Status: phases 1, 2 and 3 **built** (2026-12-07). Written 2026-12-07.

## Overview

Users build their own dashboards from Monicomm's data and share them with their team. They pick panels (a line chart,
a big number, a gauge, a top-N bar, a table), point each one at a metric with filters, and arrange them on a grid. It
works the way Grafana does (github.com/grafana/grafana), which we use as a model for how it behaves. We don't copy its
code, names or look: panels use Monicomm's design system (PROJECT.md 6A) and the chart palette already chosen.

Decisions taken with the site owner (2026-12-07):

- **Placement:** a **Dashboards** tab in the Dashboard module, next to Overview, Devices and Events. The six-module
  side nav stays as it is.
- **Sharing:** a dashboard is shared with **AD groups** directly (the same group DNs as the LDAP settings), and/or with
  **teams** that an admin makes on the Admin page. Teams also cover local and SSO-only users.
- **History kept:** full detail for **30 days**, hourly averages for **1 year**. Both can be changed in settings.
- **Libraries:** **ECharts** (charts; already the PROPOSED chart library in PROJECT.md section 6) and
  **react-grid-layout** (drag and resize panels on the 12-column grid). Pinned, bundled, no CDN.

## Why there is a data step first

Today the Dashboard shows **now**: it reads the last few MB of today's collector files (`api/app/core/live_snmp.py`).
Nothing keeps history, so a "CPU over the last 24 h" panel has nothing to draw. The `db` service (PostgreSQL 16 +
TimescaleDB) is in the stack but unused. Phase 1 puts the collector data into it. This is also phase 0 of
`plans/knowledge-rag/plan.md` (events into Postgres), so that plan builds on the same tables.

```
 collectors (JSONL)                 api (ingest task)                  TimescaleDB                     web
 ─────────────────                  ─────────────────                  ───────────                     ───
 snmp_metric.jsonl ─┐   tail files, resume from saved offset,   ┌─► metric (raw, 30 d) ─► metric_1h (1 y) ─┐
 syslog.jsonl ──────┼─► compute rates (octets, errors), map ────┤                                         ├─► query API ─► panels
 trap.jsonl ────────┘   device identity (core/identity.py)      └─► event (30 d)  ───────────────────────┘   (catalog, no SQL
                                                                                                               from the browser)
```

## Phase 1: metric history and the query API

**Storage (TimescaleDB).** These are the first database tables. They use versioned SQL files
(`api/app/db/migrations/NNN_*.sql`) and a small runner at api start-up (no ORM). The driver is `psycopg` 3 with
`psycopg-pool`, pinned.

| Table | Holds | Kept |
|---|---|---|
| `metric` (hypertable) | `time, device_id, metric, instance, value`. Narrow, one row per value; `instance` is the interface or sensor, empty for whole-device values | 30 days, compressed after 1 day |
| `metric_1h` (continuous aggregate) | hourly `avg, min, max, last` per device, metric and instance | 1 year |
| `event` (hypertable) | syslog and traps: `time, device_id, source_ip, kind, severity, severity_group, message` | 30 days |
| `ingest_offset` | how far each collector file has been read, so a restart doesn't read files twice or skip lines | — |

**Ingest.** A background task in the api lifespan (like the Investigator listener; it moves to the `worker` later)
tails the collector files every few seconds. It turns SNMP counters into rates (bits/s, utilization %, errors/s) using
the previous sample, and writes in batches. Metrics in v1:

- **Device:** `cpu_pct`, `memory_pct`, `temperature_c`, `uptime_s`
- **Interfaces:** `if_in_bps`, `if_out_bps`, `if_in_util_pct`, `if_out_util_pct`, `if_in_errors_ps`, `if_out_errors_ps`,
  `if_oper_up` (1/0)
- **Ping:** `ping_rtt_ms`, `ping_loss_pct`, `reachable` (1/0)
- **Events:** `event` rows. Panels count them by severity, kind or device.

**Query API (`/api/v1/dashboards`).** The browser never sends SQL. It sends a structured query. The api checks it
against a catalog and builds parameterized SQL on a **read-only** database connection.

- `GET /catalog`: the metrics with label, unit and instance kind, plus the filters and group-bys each one allows.
- `POST /query`: takes `{from, to, interval?, queries: [{metric, agg: avg|min|max|sum|count|last, filters: {device_ids,
  sites, vendors, types, instances, severities}, group_by: device|instance|site|vendor|severity|none, top_n?}]}`. It
  returns series `[{name, unit, points: [[t, v], ...]}]` or a table.
  - The bucket size comes from the range, about 500 points per series.
  - Ranges up to 2 days read `metric`; longer ones read `metric_1h`.
  - At most 8 series per panel; the rest are summed as "Other" (PROJECT.md chart rule).
  - Limits: a query time-out, the maximum range, and the number of queries per panel.
- Demo mode (`MONICOMM_DEMO_DATA`) answers with fabricated series labelled DEMO, so the UI works without collectors.
- **Device status grid** and **current values** come from the live data that already exists.

## Phase 2: dashboards (build, view, save)

> Built 2026-12-07, with two parts moved to phase 3: the starter templates, and following the top bar's time picker
> (that picker isn't wired to any module yet, so each dashboard has its own range picker).

**The Dashboards tab** lists dashboards you can open:
- your own
- those shared with you
- "everyone" dashboards

You can search, star and duplicate them, and start a new one from scratch or from a starter template: Network
overview, Device health, Interfaces, Events.

**A dashboard** has:
- a title and a description
- a default time range: it follows the top bar's global picker, and can pin its own
- auto-refresh: off, 30 s, 1 m or 5 m
- a 12-column grid of panels

In **edit mode**, panels are dragged and resized (react-grid-layout) and edited in a side drawer:
- the query builder: metric, filters, group by, aggregation
- a live preview
- the display options

Save keeps a version number. If someone else saved in the meantime, you get "changed by X, reload or save as a copy"
instead of a silent overwrite.

**Panel types (v1):**

| Panel | Shows |
|---|---|
| Time series | lines or areas over time, multiple series, threshold lines |
| Stat | one big number with a sparkline; thresholds give status color + icon + text (PROJECT.md: never color alone) |
| Gauge | one value against min, max and thresholds |
| Bar (top N) | e.g. the 10 busiest interfaces, or the devices with the most errors |
| Table | current or aggregated values, sortable; rows open the device |
| Device status grid | up / warning / down tiles from the live data |
| Event list | recent syslog and traps, filtered |
| Text | a short note (plain text, no HTML) |

**Panel menu ("⋯"):**
- view full screen
- edit
- duplicate
- remove
- export CSV
- save as PNG (ECharts' built-in export)
- open the device in the Dashboard

Clicking a series or row drills down to the device page.

**Storage:** the `dashboard` table:
- `id`
- `title`
- `owner`
- `spec` (JSON: layout, panels, queries, variables)
- `version`
- `created_at`
- `updated_at`

The spec has a `schema_version`, so old dashboards can be upgraded when panels change.

## Phase 3: sharing, teams and the rest

> 3a (sharing, teams, groups on the session) built 2026-12-07. Besides groups and teams, a dashboard can be shared with
> one person by user name. A group share matches the full DN / SSO path, or its short name (CN, last path part).
> 3b built 2026-12-07: variables (device, site, vendor, type; no interface variable yet: interface names differ per
> device), the four starter templates, export / import, kiosk with rotation, and the top bar's time picker. A link can
> pick variable values (`?device=<id>`).
> Added after 3b: archive per user (hides a dashboard from your own list; an Archived view brings it back) and a ⋯ More
> menu on the dashboard for export, kiosk, archive and delete.

**Who can do what:**

| | Viewer | Technician | Admin |
|---|---|---|---|
| Open dashboards shared with them, or "everyone" ones | ✓ | ✓ | ✓ (all) |
| Create and edit their own | — | ✓ | ✓ |
| Edit a dashboard shared with them "can edit" | — | ✓ | ✓ |
| Delete, change sharing | owner | owner | ✓ |
| Star or archive (own list only) | ✓ | ✓ | ✓ |
| Manage teams | — | — | ✓ |

**Sharing a dashboard:**
- **Private:** only you and admins.
- **AD groups:** one or more group DNs, each with *can view* or *can edit*.
- **Teams:** one or more admin-made teams, each with *can view* or *can edit*.
- **Everyone:** every signed-in user can view.

**Teams (Admin → Teams):**
- A team has a name, a description and members.
- Members can be local users, AD groups (DN) or SSO groups (the token's group names).
- A user is in a team if any of their identities matches.

**Group membership at sign in:** LDAP and SSO sign-ins already read the user's groups (`memberOf`, or the token's
groups claim, or the AD lookup from #32). The session keeps that list (`User.groups`), so sharing checks need no
directory call. Local users have no AD groups; they join dashboards through teams.

**Variables:** a dashboard can have device, site, vendor and interface drop-downs. Panels use them in filters
(`$device`), so one "Device health" dashboard works for any device.

**Moving dashboards between sites (air-gapped):** export a dashboard as a JSON file and import it on another site.
Device ids are matched by name or IP; panels whose device is missing are flagged.

**Kiosk mode:** full screen, dark theme, no navigation, optional rotation through a list of dashboards (PROJECT.md 6A,
for NOC wall screens).

**Login off (dev/demo):** everything is open and dashboards are saved with owner `local`.

## Not in v1

- free SQL or PromQL-style queries
- alerting rules from panels (the alerts bell stays on the Dashboard's own alerts)
- annotations
- AI anomaly markers and "explain this panel" (later, through the local LLM, read-only)
- public links
- per-panel permissions
- Grafana dashboard import

## Security and air gap

- **Read-only:** the query API only reads, on a read-only database role. Nothing writes to devices (CLAUDE.md
  rule 3).
- **No free SQL:** the query is built from the catalog, with parameters only.
- **Limits:** time-outs, a maximum range and series caps, so one panel can't overload the database.
- **Access check:** sharing is checked on every dashboard read, save, share, star, archive and delete. The query API is not tied
  to a dashboard: any signed-in user can query catalog metrics, the same device data the Dashboard module already shows.
- **Air gap:** no remote fonts, maps, tiles or scripts. ECharts and react-grid-layout are bundled from pinned versions.
- **Exports:** CSV and PNG exports happen in the browser.

## Testing

- **Ingest:** unit tests for parsing and rates, with JSONL fixtures and counter wrap and reset.
- **Database:** tests run against a real TimescaleDB container in CI (the stack's own image). They cover migrations,
  retention and the 1-hour aggregate, the catalog checks and refused queries.
- **API:** tests for sharing (viewer, technician, admin; AD group, team, everyone) and the version conflict on save.
- **Web:** component tests for the query builder, each panel type, edit mode and the share dialog. The e2e run gets
  one "build a dashboard, save, reopen" flow.

## Delivery

Each phase is its own PR, merged when CI is green:

1. **History store + query API.** The Dashboard can draw history from it straight away. RAG phase 0 comes for free.
2. **Dashboards tab, editor, panels, saving** (private and "everyone" sharing).
3. **AD-group and team sharing, Admin → Teams, variables, templates, export/import, kiosk.**

PROJECT.md gets a decision row and the Dashboard section (2.2) is updated in each PR. `docker-compose.yml` doesn't
change (the `db` service exists). New settings go in `.env.example`:
- `MONICOMM_METRICS_RAW_DAYS` (30)
- `MONICOMM_METRICS_HOURLY_DAYS` (365)
- `MONICOMM_EVENTS_DAYS` (30)
- `MONICOMM_INGEST_ENABLED`

## Open questions

1. Should viewers be able to make **private** dashboards for themselves (not shared)? The default above says no;
   only technicians and admins create.
2. Disk: about how many devices and interfaces at the site? This sets how big 30 days of raw metrics will be
   (estimate: ~100 devices x 50 interfaces at a 1-minute poll is ~1.5 billion values in 30 days, about 3-6 GB after
   Timescale compression; the hourly year is far smaller).
