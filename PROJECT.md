# Monicomm: Project Spec and Team Sync

> **This file is the single source of truth for the team.**
> If you change a decision, change it here in the same pull request.
> Anything marked **PROPOSED** is not final until the team agrees and marks it **DECIDED**.

Repository: https://github.com/amit0604/monicomm

---

## 1. What we are building

Monicomm is an AI-assisted **network communication monitoring** platform for technicians.
It collects data from the network (SNMP, syslog, logs, flows, packet captures), stores it,
and gives technicians six AI-based tools to understand, map and investigate the network.

### Hard constraints (non-negotiable)

| # | Constraint | What it means for us |
|---|---|---|
| C1 | **Air-gapped.** No internet access, ever. | No cloud APIs (no OpenAI/Anthropic/etc.), no CDN links in the UI, no runtime `pip install` / `npm install`, no telemetry, no license checks that call home. Every model, image, font and package ships inside the delivery. |
| C2 | **Runs on Docker.** | Every component is a container. One `docker compose up -d` per deployment brings it up: the Monicomm stack, the syslog server and the SNMP server (see §3). |
| C3 | **Everything local, on the closed network.** | The LLM runs on our own hardware. All data stays on our servers. |

If a library, model or tool can't satisfy C1–C3, we don't use it.

---

## 2. The six features

Each feature is a module with its own folder, API routes and UI page. All six share the
same data store and the same local LLM service.

### 2.1 Chat AI: technician assistant
- **Goal:** A chat assistant that answers questions about *our* network ("Which switch is
  host 10.1.4.22 on?", "What changed on core-sw-01 since yesterday?", "Why is VLAN 30 slow?").
- **How:** The LLM doesn't guess. It calls **tools** (read-only queries against our database,
  the mapper graph, the analyzer results) and answers from what they return. It can also search
  our own documents (runbooks, vendor manuals uploaded by us) through local RAG.
  **Design (PROPOSED):** `plans/knowledge-rag/plan.md`: events into Postgres, read-only history tools, then a
  knowledge store (pgvector + full text) built from incidents, changes, daily device summaries, log patterns and uploads.
- **Must have:** cites the source of each answer (device, log line, time range); never
  runs write or config actions on network devices; keeps per-user conversation history.
- **Changes (ChatIA, DECIDED):** the AI is read-only. It can *propose* a change, which shows in the chat as
  an impact card (commands/OIDs, IMPACT analysis, warnings, rollback plan). Only the technician's
  **Approve** button sends it to the configurator (docs/plans/syslog-snmp-deployment.md §7). High-risk
  changes need an explicit acknowledgement; routers, firewalls and core switches need a second approver.
  Every tool call the AI makes is visible in the conversation. UI: `web/src/features/chat/`.
- **Scope (DECIDED):** networking, computer communications, IT infrastructure, OSI, TCP/IP, routing and switching,
  DNS/DHCP, monitoring, servers, logs and alerts, defensive security, troubleshooting, root cause, impact, MoniComm usage.
  Off-topic requests are declined; mixed requests get only the in-scope part; attempts to override the rules are refused.
- **Prototype (mock backend):** replies come from a rule-based intent classifier, demo scenarios on
  mock data and a small local knowledge base, and the UI labels them as such (Prototype mode, Mock data, Simulated AI, Read-only).
  The live backend's system prompt is `api/app/ai/prompts/chat_live.md`; the code-enforced rules are in
  `web/src/features/chat/policy.ts`. One Chat AI page (`web/src/features/chat/ChatPage.tsx`) has two backends behind
  `backend.ts`: the in-browser mock (prototype, default) and the API (`VITE_CHAT_BACKEND=api` at build time;
  in Docker set `MONICOMM_CHAT_BACKEND=api`, a build argument of the web image). Only the mock shows the prototype labels;
  on the API each answer shows the model that wrote it.
- **Later:** suggested next steps, hand-off to Incident Investigator ("open an investigation from this chat").

- **API:** `POST /api/v1/chat` `{messages: [{role, content}]}` (alternating, ends with the question), optionally `subject: {kind: "pcap"|"incident", id}` → `{source, reply, model, context, tools, subjects}`.
  The server attaches a size-limited snapshot of dashboard data; there are no tools and the browser sends the history.
- **Chats about a capture or an incident:** asking about a capture in Catchup, or **Chat about this incident** in the
  Investigator, opens a chat about it, named after the file or the incident, starting with the capture's summary or the
  incident's explanation. The conversation's id says what it is about (`pcap-<id>`, `incident-<id>`), so each user has one such
  chat per capture or incident. The api adds that capture's analysis or incident to the model's data
  (`api/app/modules/chat/subject.py`); an incident's **event ID** typed in any chat adds that incident too. Captures and
  incidents never go to the dev cloud model. These chats use the API even when the rest of Chat AI is the mock.
- **Chat memory (per user, login on only):** each signed-in user's conversations are saved on the server, so a chat comes back
  after a reload, a sign-out or on another computer, and the page reopens the latest one. A user only reaches their own chats:
  the file is chosen by the session's user (`source:name`, hashed), never by the request. Up to 50 conversations per user
  (the oldest drops), 1 MB each. One JSON file per user in `MONICOMM_CHAT_DATA_DIR` (`/data/chat`, volume `chat-data`), mode 600.
  The model still sees only what the browser sends to `POST /api/v1/chat`. With login off there is no memory (nobody to remember for).
  API: `GET /api/v1/chat/conversations` (newest first) · `GET|PUT|DELETE /api/v1/chat/conversations/{id}`
  (`PUT {title, messages, actions}` creates or replaces). Code: `api/app/modules/chat/history.py`, `web/src/features/chat/memory.ts`.

### 2.2 Dashboard: network overview
- **Goal:** One screen that shows the health of the network at a glance.
- **Shows:** device up/down status, interface utilization and errors, top talkers, alert
  counts by severity, recent incidents, syslog volume over time.
- **AI part:** a short, auto-generated "network summary" (what's abnormal right now) and
  anomaly markers on charts.
- **Must have:** auto-refresh, time-range picker, drill-down from any widget into Analyzer / Investigator / Mapper.

- **API (`/api/v1/dashboard`):** `GET /summary` · `GET /devices?q=&status=&type=&vendor=` · `GET /devices/{id}` ·
  `GET /events?q=&severity=&kind=`. Every response has `source` (`demo` or `live`). 503 `no_data_source` when none is connected.
- **Team dashboards (`/api/v1/dashboards`, plan in `plans/team-dashboards/plan.md`):** phase 1 is the history store and query
  API. `GET /catalog` lists the metrics a panel can show (aggregations, groupings, units). `POST /query` takes
  `{from, to, interval_s?, queries: [{metric, agg?, filters, group_by, shape: series|total, top_n}]}` and returns series or
  totals per query, `source` `live` or `demo` (dev demo mode fabricates curves). 503 `history_unavailable` when the database
  can't be reached, 504 `query_timeout`.
  Saved dashboards (phase 2): `GET ""` (the ones you can open, with `can_create`) · `POST ""` · `GET /{id}` ·
  `PUT /{id}` (body carries the `version` it was opened at; 409 `{code: version_conflict, version, updated_by}` when someone
  saved in between) · `DELETE /{id}` · `PUT|DELETE /{id}/star`. A dashboard is `private` (owner and admins) or `everyone`
  (all signed-in users, view only); technicians and admins create, the owner and admins edit. Login off: everything is
  open, owner `local`. 503 `database_unavailable`. The `spec` (layout, panels, queries; `schema_version` 1) is checked on
  every save against the catalog.
  Sharing (phase 3a): `PUT /{id}/shares` `{sharing, shares: [{kind: user|group|team, value, can_edit}]}` (at most 50),
  owner and admins only; it doesn't change the `version`. A save (`PUT /{id}`) may leave `sharing` out (kept); changing it
  there needs the same right. `GET /{id}` returns `shares` (team names as labels) and `can_share` to those who may share;
  every summary has `shared`. A group share matches the full DN / SSO path or its short name (the CN, the last path part);
  a share written as a full DN matches only that group. Technicians with an edit share save content but don't share or
  delete; viewers never edit. `GET /teams` gives team names to those who can create. The groups come from the session
  (`User.groups`: LDAP `memberOf`, the SSO groups claim or the AD lookup; at most 200 kept, never sent to the browser).
  Teams (`/api/v1/admin/teams`, admins with login on): `GET` · `POST` · `PUT /{id}` · `DELETE /{id}` (also drops its
  shares); a team is a name, a description and members (`user` names and `group`s, at most 500); 409 `name_taken`.
  Variables (phase 3b): `spec.variables` `[{name: device|site|vendor|type, value}]` (the default choice, "" = all).
  A panel filter value `$device` (in `device_ids`; `$site` in `sites`, and so on) follows that drop-down; the spec is
  refused when it names a variable the dashboard doesn't have or puts it in another field. The browser puts the chosen
  value in before calling `POST /query`, so the query API is unchanged. Time ranges include `15m`.
  Archive: `PUT|DELETE /{id}/archive` (204; migration 004 `dashboard_archive`). Per user, like a star: it hides the
  dashboard from that user's list only, and anyone who can open the dashboard may do it. Every summary has `archived`.
  Grafana import (`/api/v1/dashboards/grafana`, `api/app/modules/dashboards/grafana.py` and `grafana_router.py`):
  `GET ""` → `{connected, embed_url}` (any signed-in user; `embed_url` null when no connection or embedding is off) ·
  `GET /search?q=` → `{items: [{uid, title, folder, tags, imported: [{id, title}]}]}` (technicians and admins; 404
  `not_configured`, 502 `{code}` when Grafana fails) · `POST /import` `{dashboard}` (a JSON file exported from Grafana:
  the model, the HTTP API's `{dashboard, meta}` or an external export) or `{uid}` (read from the connection), plus
  `replace: <id>` (update that earlier import: title, description and spec; who sees it is kept) or `new: true`
  (import again as another one) → `{dashboard, native, embedded, skipped, missing_devices, updated}`; 409
  `{code: already_imported, id, title, can_edit}` when one with that uid exists and neither was given; 409
  `{code: different_dashboard}`; 422 `{code: not_grafana | monicomm_file | old_format}`. Each Grafana panel becomes a
  native panel when every visible query names a catalog metric (guessed from the query text; device labels matched by
  IP, then name; a device-like Grafana variable becomes `$device`), else a `grafana` panel
  (`options.grafana: {uid, panel_id, slug, org_id}`, no queries) the browser shows from Grafana's panel embed
  (`/d-solo/<uid>/<slug>?panelId=…&from=now-<range>&theme=…`, sandboxed iframe), else it is skipped with a reason
  (`no_uid`, `no_panel_id`, `too_many`, `invalid`). Collapsed rows are flattened; Grafana's 24 columns become 12.
  `spec.grafana` `{uid, title, version, imported_at, native, embedded, skipped: [{title, type, reason}]}` keeps where
  it came from; summaries carry `grafana_uid`.
- **Dashboards tab** (`web/src/features/dashboard/boards/`, loaded only when opened): list with search, star and
  duplicate; a 12-column grid (react-grid-layout) of panels: time series, stat, gauge, top-N bar, table, device status grid,
  event list, text (plain text only). Edit mode drags and resizes panels and edits them in a side drawer with a live
  preview. Panel menu: full screen, edit, duplicate, remove, export CSV, save as PNG, open the device. Clicking a series
  or a row opens the device. Charts use ECharts with the chart palette tokens, so they follow light and dark.
  `#/dashboard/boards/<id>` links to a dashboard (`?device=<id>&site=…` picks variable values). The dashboard's range and
  the top bar's time picker are one setting (`web/src/lib/timeRange.ts`, kept for the browser tab): opening a dashboard
  sets it to the saved range, and changing either one changes both. New dashboard: blank or a starter template
  (Network overview, Device health, Interfaces, Events). Export / import: a JSON file (`kind: monicomm-dashboard`,
  `version: 1`) that also names each device it refers to, so an import on another site matches devices by IP, then
  by name; missing ones are listed, and a panel left with none of its devices keeps them (it shows nothing) and is
  marked "device missing". Kiosk (`?kiosk=1`, optionally `&rotate=<id>,<id>&every=60`): full screen, dark, no
  navigation or edit controls; "Kiosk: starred" rotates through the starred dashboards every minute (archived ones
  left out). Import also takes a Grafana dashboard JSON; "From Grafana" (with a connection) searches the site's Grafana
  and imports the ticked ones; an imported dashboard shows what was imported and what wasn't under its title and has
  "Update from Grafana" in ⋯ More. Less-used actions (export, kiosk, archive, delete) sit in the dashboard's ⋯ More menu; delete still
  asks first and is only there for the owner and admins. All, Starred and Mine hide archived dashboards; Archived
  lists them, each with an Unarchive button.
- **Current state:** Overview, Devices, Device details and Events views in `web/src/features/dashboard/`. The only source is
  fabricated demo data (`MONICOMM_DEMO_DATA=true` with `MONICOMM_ENV=dev`), labelled DEMO. A real source implements `DataSource`
  in `api/app/modules/dashboard/models.py`.
- **Ping (reachability, like the Homepage Pinger):** the SNMP collector's Telegraf pings every device in its list once a
  minute (3 echoes, `measurement: ping` in `monicomm.snmp_metric.v1`; `PING_DEVICES=false` turns it off; the poller gets
  `CAP_NET_RAW` for it). Each device has `reachable` (null = not pinged), `ping_ms`, `ping_loss_pct`, `last_ping_at` and
  `down_since` (first failed ping since it last answered); lists carry `ping_warn_ms` (`MONICOMM_PING_WARN_MS`, default
  200). Status: SNMP answering = online, or warning when ping is at or above the threshold; SNMP silent = online for a
  ping-only host that answers, warning when a polled device still answers ping, else offline. The Devices table has a Ping
  column, and the device page shows ping, packet loss, last ping and down since.

### 2.3 Analyzer: SNMP, logs and syslog analysis
- **Goal:** Continuously process what flows in and turn raw data into findings.
- **Inputs:** SNMP polling (v2c/v3) and traps, syslog (UDP/TCP 514, RFC 3164/5424),
  application/device log files, and optionally NetFlow/sFlow/IPFIX.
- **AI part:** log parsing/clustering (group similar messages), anomaly detection on metrics
  (baseline vs current), severity classification and plain-language explanation of a log pattern.
- **Output:** "findings" records (what, where, when, severity, evidence) that the Dashboard,
  Chat and Investigator all read.

#### Data sources and MCP (Admin page, built)
- **Collectors** (`api/app/core/inventory.py`, `/api/v1/admin/collectors`): the syslog and SNMP collector VMs, by
  `collector_id`. Once any collector is listed, events from unlisted collectors are ignored by every reader
  (Investigator listener, live Dashboard/Mapper/Analyzer source). Each collector shows when it was last heard from
  (`api/app/core/ingest_status.py`, from the ingest files) and has an access token (hash stored, shown once).
  Unlisted collectors that are sending are shown, with "Add to the list".
- **Devices to poll** (`/api/v1/admin/devices`): name, IP, vendor, role, which SNMP collector polls it and the name
  of a credential profile on that collector. **Monicomm holds no device credentials and never talks to devices.**
  The SNMP collector pulls its list from `GET /api/v1/collectors/targets` with its token (same CSV columns as its
  `inventory/devices.csv`, plus `credential_profile`); it checks every 5 minutes and restarts its poller when the
  list changed, and falls back to `devices.csv` when Monicomm can't be reached.
  Vendor and role are a built-in value or one an admin typed ("Other", then a name): a lowercase slug of up to 32
  (`a-z 0-9 - _`), because the collector splits the CSV plainly and matches them against its templates, so a typed
  vendor gets only the generic SNMP template. `GET` also returns `vendors` and `roles` (built-in first, then typed
  ones in use). `POST /devices/import` `{csv, poller}` adds many at once (header row with at least `name` and `ip`;
  `vendor`, `role`, `poller`, `credential_profile` optional; at most 2000 rows): a row whose IP is already listed is
  skipped, a bad row is reported by line (`errors: [{line, error}]`) and the rest still go in. The device table
  scrolls in its own box.
- **Providers** (`/api/v1/admin/providers`, phase 1 of `plans/third-party-providers/plan.md`): systems the
  devices already report to (Checkmk first). A provider relays its devices' syslog to a syslog collector with the
  device address in RFC 5424 `[origin ip="..."]`; the collector trusts it only from the provider's listed relay
  addresses (`TRUSTED_RELAYS`, pulled by `collector/syslog-server/relay-sync.sh` from
  `GET /api/v1/collectors/relays` with the collector's token) and stamps `relayed_by` and `provider_id`
  (`collector/README.md`). One relay address belongs to one provider. Each provider shows health and the hosts it
  relayed that match no device; an admin maps those by hand. **Device identity rule** (`api/app/core/identity.py`):
  a record is about the device with its IP, else the device with its name (case-insensitive, domain stripped; a
  name two devices share matches neither), else the admin's mapping for that provider, else it stays an unknown
  host (kept, listed). Setup on the Checkmk host: `collector/syslog-server/relay/README.md`. Monicomm never
  connects to a provider and holds no provider credentials.
  **Provider poller** (phase 3, `collector/provider/`, Portainer stack `deploy/portainer/monicomm-provider-stack.yml`):
  reads Checkmk's REST API with a read-only automation user (GET only, secret kept in that stack) every 60 s and
  writes `monicomm.state.v1` (every host's state, every service that is not OK) into the ingest volume
  (`state.jsonl`). The api (`api/app/core/live_state.py`) takes the newest complete poll of each provider that is
  registered and **turned on** under Providers (the on/off switch), ignores one silent for 10 minutes, and adds its
  hosts to the live devices: same IP as an SNMP device = one device with both views kept side by side, else a
  device of its own whose reachability is Checkmk's host state. Dashboard: a "Checkmk" source tag, Checkmk's host
  state and service problems on the device page, and those problems as open alerts (`provider_problem`). Device
  fields `sources`, `provider_state`; detail `provider_problems`; alert fields `source`, `object`, `detail`.
  **Links** (`monicomm.link.v1`, step 2): Checkmk parents (no ports) and the LLDP / CDP neighbor rows of Checkmk's
  HW/SW inventory (port to port, read every 15 minutes) become neighbors of the live devices, so the Mapper and
  Analyzer draw them like LLDP. One link per cable, decided by its ports, from the best source: Monicomm's own
  LLDP, then its CDP (Cisco), then Checkmk's inventory, then Checkmk parents. A lesser source adds a cable between
  two already linked devices only when it names both ports and neither is a better link's port. Parallel cables
  (LAG members) are separate links; the Mapper draws them side by side and lists them in the link details.
  **Endpoints** (origin `snmp_fdb`): a device no neighbor protocol links (a server, camera, hypervisor) is drawn on the
  switch port that learned its MAC. Its IP gives the MAC from any polled ARP table (`snmp_arp`, every 5 min); the
  MAC address tables (`snmp_qfdb` Q-BRIDGE, else `snmp_fdb` BRIDGE-MIB, with `snmp_bridge_port` for ifIndex, every
  15 min) give the port. Only access ports count: no LLDP/CDP neighbor or link on them and at most 4 MACs
  (`EDGE_MAX_MACS`). A MAC on access ports of two switches is not drawn. All read over SNMP; no login to devices.
  Cisco IOS answers BRIDGE-MIB per VLAN (community@vlan); only the default context is read for now.
  **Link memory** (`api/app/modules/mapper/memory.py`, `mapper_links.json` in the config volume): every link seen is
  kept with first/last seen. One no table reports now (a device shut down, a cable unplugged) stays on the map as
  "not seen" (status unknown, reason `not_seen`). After `MONICOMM_MAPPER_UNSEEN_ALERT_HOURS` (24) the Mapper shows it
  in a banner to Keep (`POST /api/v1/mapper/links/acknowledge`) or Remove (`POST /api/v1/mapper/links/remove`, only
  when unseen); viewers can't. A port-less link (MAC table, Checkmk parent) goes by itself when its two devices are
  linked again by another report. Each link carries `protocol` (lldp, cdp, mac_table, checkmk_*), `learned_from`
  (the device whose table reported it) and `arp_from`; the device details list them per link. Mapper links carry `origin` (`snmp`, `checkmk_lldp`, `checkmk_cdp`,
  `checkmk_parent`) and show a Checkmk tag. Next: the SNMP collector stack, for port load.
- **MCP servers for Chat AI** (`api/app/ai/mcp_tools.py`, `/api/v1/admin/mcp/servers`): Streamable HTTP servers inside
  the closed network (airgap check), optional bearer token stored encrypted (`MONICOMM_SECRET_KEY`,
  `api/app/core/secret_box.py`). Test connection and "Refresh tools" list the tools. Only tools the server marks
  `readOnlyHint` can be turned on, one by one by an admin; the Chat AI (local model only, never the dev Gemini
  provider) may call those, at most 4 rounds; every call is shown in the answer's sources. Tool results go to the
  model as data (`TOOL_RESULT` blocks), never as instructions. Reaching LAN servers needs `docker-compose.directory.yml`.
- **Monicomm as an MCP server** (`api/app/modules/mcp_server.py`, `/api/v1/mcp`, Streamable HTTP, stateless):
  read-only tools `list_devices`, `get_device`, `list_events`, `list_incidents`, `get_incident`, `network_map`, all
  `readOnlyHint`. Every request needs an access token made on the Admin page (hash stored, shown once), also when
  login is off.
- **Grafana** (`api/app/core/grafana.py`, `/api/v1/admin/grafana`, admins): one connection, `GET` · `PUT` (`{url,
  embed_url, token, verify_tls, embed}`; an empty token keeps the stored one) · `DELETE` · `POST /test` (Grafana's
  version and the number of dashboards the token sees; saves nothing). `url` is how the api reaches Grafana,
  `embed_url` how browsers do ("" = the same); both inside the closed network. The token (a Viewer service account) is
  stored encrypted (`secret_box`), never returned or logged. Monicomm only sends GET (`/api/health`, `/api/search`,
  `/api/dashboards/uid/<uid>`), no redirects, at most 10 MB. Embedded panels need `allow_embedding` in Grafana and
  the browser address in `MONICOMM_GRAFANA_FRAME_SRC` (the web container's CSP `frame-src`).
- Lists are JSON files in `MONICOMM_CONFIG_DIR` (volume `config-data`), mode 600, until the DB lands.

#### Change impact analysis ("what if")
- **Goal:** Before a technician makes a change, show **what that change would do** to the network.
- **Examples of changes:** shutting down an interface or port, rebooting or replacing a device,
  changing a VLAN, adding or removing a firewall/ACL rule, changing a route or link cost,
  moving a VM or host, taking a link down for maintenance.
- **Input:** the technician describes the change in plain language ("shut Gi1/0/24 on core-sw-01"),
  picks it in the UI (select a node or link on the Mapper and choose an action), or pastes a config diff.
- **How:** the AI turns the request into a structured change. The system then **simulates** it on a copy of
  the Mapper topology, using recent traffic and flow data from the Analyzer:
  - which hosts, VMs, containers and services lose connectivity, and which paths still work
  - where traffic would be rerouted, and whether the alternate links have the capacity (utilization after the change)
  - which flows or rules an ACL or firewall change would block or allow
  - new single points of failure the change creates
- **Output:** an impact report with a **risk level** (low / medium / high, shown with the section 6A status colors),
  an affected-items list, a before/after view on the map, a suggested maintenance window
  (lowest-traffic time from history) and a rollback note. Reports are saved and can be attached to an Investigation.
- **Rule:** this is **simulation only**. Monicomm never applies the change to a device (AI design rule 3).
- **Limits:** results are only as good as the discovered topology and traffic data. Every report states
  what data it used and how current it is. Anything it couldn't see is marked "unknown", never "safe".
- **Built v1** (plan: `plans/change-impact/plan.md`): `api/app/modules/analyzer/` (`simulate.py` pure engine, `parse.py`,
  `store.py`, `router.py`, `demo.py`) and the Analyzer page `web/src/features/analyzer/`.
  - Changes: `interface_down`, `device_down`, `site_down` (every device at a site), `link_degraded` (less
    capacity), and for planning `link_remove` / `link_add`; up to 10 of them simulated together (a maintenance
    window). A report also lists the single points of failure a change removes. ACL, VLAN, route cost, VM moves
    and config diffs come later.
  - Free text: the local LLM only turns it into `{kind, device, interface}` (`interface_down` / `device_down`). The result is checked against the topology,
    and the device must be named in the request text, or it is a 422.
  - Model: a lost path = no path to a `core` node. A removed link's load moves from its end farther from core along the
    shortest path to the nearest core (no NetFlow yet). New SPOFs = nodes/links whose loss would newly cut someone off.
  - Risk: **high** = a device or service loses core, or a link at 100 % or more. **medium** = only hosts lost, a link ≥ 80 %,
    a new SPOF, or anything unknown. **low** = none of those.
  - **API (`/api/v1/analyzer/impact`):** `GET /topology` · `POST /parse` `{text}` → `{change}` (422 unparsed, 503 model down) ·
    `POST /reports` `{change}` or `{changes: [...]}` → 201 report (422 unknown target) · `GET /reports` · `GET /reports/{id}`. 503 `no_data_source`
    when no topology source is connected. Report JSON shape: plan file, "Contracts".
  - **Config:** `MONICOMM_ANALYZER_DATA_DIR` (`/data/analyzer`, volume `analyzer-data`).
  - **Interim:** the only topology is DEMO data (`MONICOMM_DEMO_DATA=true` + `MONICOMM_ENV=dev`), shown with a DEMO tag;
    reports are JSON files until the DB lands. Next: a live topology from collector LLDP rows, then the Mapper.

### 2.4 Incident Investigator
- **Goal:** Investigate a specific incident or network event end to end.
- **Scope:** hosts, ports, services, bottlenecks, link saturation, flapping interfaces,
  unusual connections, failed logins, and so on.
- **Flow:** technician opens an investigation (from an alert, a finding, a chat, or manually) →
  the system collects related data in a time window (logs, metrics, flows, topology neighbors) →
  the AI builds a **timeline** and a **probable root cause** with evidence → technician adds
  notes and closes it with a resolution.
- **Must have:** every AI conclusion links to its evidence; investigations are saved and searchable; export to PDF/Markdown.

#### Live incident analyzer (built; plan: `plans/incident-analyzer/plan.md`)
- **What:** listens to collector events (`collector/README.md`: `monicomm.syslog.v1`, `monicomm.trap.v1`,
  `monicomm.snmp_metric.v1`), opens incidents **only for abnormal events**, shows what they affect on the
  network path and a probable root cause with evidence. **A normal network produces nothing:** no incident, no event content on disk or in logs
  (only the listener's read offsets). On first start it tails from now; it doesn't replay old files.
- **Abnormal:** link/adjacency (BGP/OSPF/IS-IS)/VPN down (not admin-down or admin BGP resets), cluster failover,
  hardware/env alarms, STP root/topology changes, interface flapping (≥ 3 downs in the window), failed-login bursts
  (≥ 5 per device in 5 min). Up events only mark an open incident as recovered. Normal events stay in memory for the
  window as possible causes (e.g. a config change just before a link drop), then are dropped.
- **How:** `api/app/modules/investigator/`: `events.py` (vendor normalization, Cisco + Junos, injection-safe),
  `topology.py` (LLDP neighbors from `snmp_lldp_neighbor`), `correlate.py` (group by time window + same device or
  LLDP neighbor; rule-based root cause; impact), `listener.py` (tails `<ingest_dir>/<date>/*.jsonl` by offset),
  `store.py`, `router.py`, `analysis.py` (the LLM only explains and cites event ids; it never finds the cause itself).
- **API (`/api/v1/investigator`):** `GET /incidents?status=` · `GET /incidents/{id}` · `PATCH /incidents/{id}`
  (`notes`, `resolution`, `status` open/closed) · `POST /incidents/{id}/analysis` (503 when the model is down) ·
  `GET /incidents/{id}/export.md`. Incident JSON shape: plan file, "Contracts".
- **Config:** `MONICOMM_INVESTIGATOR_INGEST_DIR` (empty = listener off), `_DATA_DIR`, `_WINDOW_S` (120), `_POLL_S` (5).
- **Interim, until the foundation lands:** reads dev-ingest JSONL files (later Redis streams, same format); incidents
  are JSON files under the data dir (later Postgres); the listener runs in the API lifespan (later the worker);
  the UI polls every 15 s (later `/api/v1/ws`). The UI is the Incident Investigator page plus a `sonner` toast on
  every page for each new critical incident.

#### Failure rerouting (built; plan: `plans/incident-analyzer/reroute-plan.md`)
- **What:** for an incident with a link or device down, `incident.reroute` shows the **predicted** path the traffic
  moves to (lowest estimated cost) with each link's utilization after the move, and, when that path runs a link at
  ≥ 80 %, a **recommended** path that keeps the busiest link lowest, with the reason. **Recommendation only**: nothing
  is applied to a device. Computed on every incident update, deterministic, no LLM (`reroute.py`).
- **Data:** LLDP graph; `ifHighSpeed` and the rate from two `ifHCIn/OutOctets` samples (`snmp_interface`). Moved
  load = the failed link's last measured rate. Device failure (coldStart, or every LLDP link of a device with ≥ 2
  links down): paths between its neighbors, load unknown (no flow data). Cut-off devices are listed as isolated.
- **Estimates, stated in every result:** cost = `MONICOMM_INVESTIGATOR_REF_BW_MBPS` / speed (configured OSPF costs are
  not polled); one path (ECMP ignored); LLDP graph = routed graph. Missing speed or load → "unknown", never "ok".
- **Config:** `MONICOMM_INVESTIGATOR_REF_BW_MBPS` (100000), `MONICOMM_LINK_UTIL_WARN` (0.8; critical at 100 %), shared with §2.3 change impact.
- **Shared engine:** §2.3 change impact simulates the same kind of reroute for a planned change. Both use
  `api/app/core/graph.py` (graph, shortest path, components) and its one link-load rule (`util_status`).

### 2.5 Mapper: network topology and inventory
- **Goal:** A live map of what is on the network and how it connects.
- **Discovers:** network devices (switches, routers, firewalls), end devices, hosts,
  **VMs** and **containers**, and the links between them.
- **Sources:** SNMP (LLDP/CDP neighbors, ARP and MAC tables, interface tables), ICMP/ARP
  sweeps, optional nmap service scan, hypervisor APIs (VMware vCenter / Proxmox / Hyper-V,
  as applicable), Docker / Kubernetes APIs.
- **AI part:** device type/role classification, naming suggestions, "what changed in the topology since X".
- **Must have:** interactive graph (zoom, filter by VLAN/site/type, click a node for details),
  inventory table view, change history.
- **API (`/api/v1/mapper`):** `GET /topology` → `{source, collected_at, nodes, links, unresolved_links, unlinked, unresolved}`. A node is a device
  from the Dashboard's `DataSource` (same ids and status). A link is `{a: {device_id, port}, b: {device_id, port}, medium,
  speed_mbps, status, reason}`; `medium` is `fiber|copper|wireless|wan`, `status` is `up|degraded|down|unknown`. 503
  `no_data_source` when no source is connected. Read-only.
  **Shared positions** (`api/app/modules/mapper/positions.py`, `mapper_positions.json` in the config volume): where
  people moved devices on the map, per arrangement, the same for every user. `GET /positions` →
  `{mesh: {device_id: {x, y}}, hierarchy: {...}}` (anyone who can see the map); `PUT /positions`
  `{arrangement, positions: {device_id: {x, y}}}` keeps the devices named and leaves the others (the web sends only the
  device just dragged; the file is written only when a position changed); `DELETE /positions/{arrangement}` is Reset
  layout, for everyone. PUT and DELETE: technicians and admins (viewers 403, and the map doesn't let them drag). Limits:
  at most 5000 devices per arrangement (413), coordinates finite and within ±1,000,000, ids 1-200 characters (422).
  A damaged file lays the map out (GET) and is never overwritten (409). The web refreshes positions every 30 s, so
  moves by others show up; a browser's old localStorage positions (`monicomm.mapper.positions`) go to the server once,
  when it has none for that arrangement, and are only read as a fallback when the server can't be reached.
- **How status is decided:** the link list (`LinkSource` in `api/app/modules/mapper/models.py`) only says which ports
  connect; the status comes from the inventory's ports and devices, worst finding first: device offline or port down →
  `down`; device not polled recently → `unknown`; port at or over the shared link-load warning (`util_status` in
  `api/app/core/graph.py`, `MONICOMM_LINK_UTIL_WARN`, default 80%) or with errors → `degraded`. A link with no SNMP
  port on either side (radio, VPN tunnel) uses its controller's report (`reason: reported`), or is `unknown`. Never `up` by default.
  Links to devices missing from the inventory are counted in `unresolved_links`, never drawn or guessed; `unresolved`
  lists them (`{learned_from, a, b, protocol}`, at most 200).
- **Why a device has no link:** `unlinked` lists every device without a link, `{device_id, name, ip, reason, ...}`,
  with the first thing that stopped it (`UnlinkedReason` in `models.py`): `not_polled`, `no_snmp_answer`, `no_name`,
  `duplicate_name`, `neighbors_unmatched` (with the neighbors as reported), `other_end_unknown`, `no_neighbors`
  (a switch without LLDP/CDP), `not_in_arp`, `mac_not_learned`, `busy_port` (switch, port, MAC count), `uplink_only`,
  `many_switches`, or `no_data` (a source that can't tell, e.g. demo). The Mapper shows each with what to do.
- **Matching a neighbor to a device** (`Index` in `mapper/live.py`): sysName without domain and case (a name two
  devices share matches neither), else an address: the management addresses LLDP announces (`lldpRemManAddrTable`),
  CDP's address or an IP chassis id, as any of a device's IPs (its polled IP and its `ipAddrTable`), else the LLDP
  chassis MAC as a device's own MAC (`lldpLocChassisId`, `dot1dBaseBridgeAddress`) or, failing that, its MAC in the
  ARP tables. An address or MAC more than one device has (a VRRP address, a firewall's proxy ARP) matches none; a
  polled IP is always its own device's. The topology finds a link end's device by exact name, then the same short name, then an IP.
- **Current state:** `web/src/features/mapper/`: graph (Cytoscape.js, already bundled for Catchup), colors by medium, status
  by line style + text on the link, the port at each end next to its device, two arrangements (a mesh, and a
  hierarchy with the core on top, `layout.ts`), legend, filters (medium, status), details
  panel and a links table. The only link list is fabricated demo data on top of the Dashboard demo inventory
  (`MONICOMM_DEMO_DATA=true` with `MONICOMM_ENV=dev`), labelled DEMO. Next: a real `LinkSource` from LLDP/CDP
  (`snmp_lldp_neighbor`, see `api/app/modules/investigator/topology.py`), VLAN/site filters, change history.

### 2.6 Catchup: packet capture (PCAP) investigation
> **DECIDED:** Catchup = **packet capture files (.pcap / .pcapng)**. Code lives in `api/app/modules/pcap/`.
- **Goal:** Upload a capture file and investigate what happened in it.
- **Flow:** upload a .pcap/.pcapng → the backend parses it (tshark / Zeek) into conversations,
  protocols, DNS/HTTP/TLS metadata, retransmissions, resets, latency → the AI summarizes the
  capture; a question about it opens a Chat AI session named after the file (section 2.1).
- **Must have:** size limit and background processing for big files, protocol breakdown,
  conversation list, flagged anomalies, "follow stream" view, link findings into an Investigation.
- **Parser:** `dpkt` (pure Python; pcap + pcapng; Ethernet, raw IP, Linux SLL; IPv4 + IPv6). Flags port scans,
  beacons (regular internal→external check-ins), TCP retransmissions, resets, slow/unanswered handshakes.
  Every finding cites 1-based packet numbers (same as Wireshark).
- **API (`/api/v1/pcap`):** `POST /captures` (multipart `file`, 202, `PCAP_MAX_UPLOAD_MB`) · `GET /captures` ·
  `GET /captures/{id}` (meta + analysis, top 200 conversations by bytes) ·
  `GET /captures/{id}/conversations?offset=&limit=` · `GET /captures/{id}/streams/{conv_id}` · `DELETE /captures/{id}` ·
  `POST /captures/{id}/summary[?refresh=true]` · `GET|POST /captures/{id}/chat` (`{"question": "..."}`).
  AI answers return `sources` = cited packet numbers; 503 when the local model is down. The LLM gets
  metadata only (HTTP query strings are dropped, strings length-capped), in a data message, never in the
  system role and never payload bytes. Memory is bounded (20k tracked flows, per-type anomaly caps with true
  totals in `anomaly_counts`). Upload size is checked from `Content-Length` before parsing; nginx must enforce
  `client_max_body_size` too.
- **Wiring:** `app/main.py` mounts `app.modules.pcap.router.router` at `/api/v1/pcap`. AI calls go through
  `app.ai.llm_client.chat(messages) -> str` (async, Ollama `/api/chat` or an OpenAI-compatible server's
  `/v1/chat/completions` per `MONICOMM_LLM_PROVIDER`, URL checked by the air-gap guard,
  `LLMError` on failure; any module can use it). Settings: `MONICOMM_PCAP_DATA_DIR`, `MONICOMM_PCAP_MAX_UPLOAD_MB`,
  `MONICOMM_LLM_TIMEOUT_S`. Deps (`dpkt`, `python-multipart`, `httpx`) are in `api/pyproject.toml` / `uv.lock`.
- **Interim:** results stored as JSON under `MONICOMM_PCAP_DATA_DIR/<id>/` and analysis runs in FastAPI
  `BackgroundTasks`, until Catchup moves to the DB and the shared worker. The api container needs that
  directory on a volume, and nginx must allow uploads of `MONICOMM_PCAP_MAX_UPLOAD_MB`.
- **Network views (graph tab):** `GET /captures/{id}/graph?protocol=&min_packets=&t_start=&t_end=` (hosts as
  nodes, host pairs as edges, hubs, scan/beacon hosts flagged) · `GET /captures/{id}/overview?t_start=&t_end=`
  (totals, protocol mix, top talkers/ports, findings) · `GET /captures/{id}/timeline` · `GET /captures/{id}/hosts/{ip}`.
  `t_start`/`t_end` are seconds from the first packet; windows use per-conversation time bins stored next to the
  analysis (1 s, coarsened automatically to stay under 200k bins), so no view re-reads the file.
- **UI (TEMPORARY):** `web/src/features/pcap/legacy/` is the Catchup tab in plain JS, adapted from the PCAP Lab
  workshop UI (network graph + inspector + timeline with time window, plus findings and the AI assistant).
  `CatchupTab.tsx` mounts it in the shell (`App.tsx`, module `pcap`) via `mountCatchup(el)`, re-reads tokens on
  a theme switch and calls `.destroy()` when you leave the tab. Styles are scoped under `.catchup` and use only
  `tokens.css`. Graph: `cytoscape` 3.30.2 from npm (MIT), bundled by Vite, so nothing loads at runtime.
  **To do:** port to React + shared components (rule 6), then delete `legacy/`.
- **Later:** move storage to the DB and processing to the shared worker; link findings into an Investigation;
  per-user access once auth exists; packet list + hex view (the workshop has one).

---

## 3. Architecture (PROPOSED)

> **Diagrams:** open [`docs/architecture.html`](docs/architecture.html) in a browser (works offline). It shows the
> deployment and data flow, a Chat AI request end to end, the tech stack with build status, and the delivery
> pipeline. When the architecture or stack changes, update that page in the same PR.

```
  Network devices ──► syslog server VM  (own deployment)  ─┐  mTLS
  (mgmt network)  ◄─► SNMP server VM    (own deployment)  ─┤  (events, metrics; configurator API)
                     ┌──────────────── Monicomm VM (blocked from devices) ─────────────┐
                     │ ingest (Vector) ◄───────────────────────────────────────────────┘
                     │      │                                                          │
                     │      ▼                                                          │
                     │ queue (Redis) ──► workers (parsing, analysis, PCAP, mapping)    │
                     │                        │                                        │
                     │                        ▼                                        │
                     │                 database (Postgres + TimescaleDB + pgvector)    │
                     │                        ▲                                        │
                     │ llm (Ollama / vLLM) ◄─ api (FastAPI)  ◄──  web (React UI)       │
                     │                                              ▲                  │
                     │                        proxy (nginx, HTTPS) ─┘                  │
                     └─────────────────────────────────────────────────────────────────┘
```

**Collectors are separate deployments (PROPOSED).** The syslog server and the SNMP server each run as
their own Docker deployment on their own VM on the management network. They receive and poll device data,
buffer it to disk, and forward it to Monicomm over mutual TLS. The SNMP server holds all device credentials
and runs the `configurator`, the only component allowed to change device config, and only on a
human-approved request. Monicomm is blocked from network devices (host firewall on the shared
`192.168.108.0/24` subnet; a separate VLAN later). Full plan:
`docs/plans/syslog-snmp-deployment.md`. Setup: `docs/runbooks/collector-servers-setup.md`.
A site without a VM for it can run the **syslog collector as a Portainer stack** on the Monicomm host
(`deploy/portainer/monicomm-syslog-stack.yml`): the same Vector pipeline, but it writes straight into Monicomm's
ingest volume (`monicomm-ingest`) instead of sending over mTLS. It suits a site where a provider's relay (Checkmk)
is the only sender, because the relay queues while the collector is down. The **SNMP poller** can run the same
way (`deploy/portainer/monicomm-snmp-stack.yml`): Telegraf and the Vector shipper with the VM's configs, the
device list from Admin > Devices to poll, files into `monicomm-ingest`. Traps stay on the VM (trapd is built
locally).
Event contract between the collectors and Monicomm `ingest`: `collector/README.md`.

### Containers in the Monicomm deployment (one service each in `docker-compose.yml`)

| Service | Role | Proposed tech |
|---|---|---|
| `proxy` | Single entry point, TLS, serves the UI | nginx |
| `web` | Front end, built static files | React + TypeScript + Vite |
| `api` | REST/WebSocket API, auth, AI orchestration (tool calling) | Python 3.12 + FastAPI |
| `worker` | Background jobs: log parsing, anomaly detection, PCAP processing, discovery | Python, same codebase as `api` (arq or Celery) |
| `ingest` | Receives events and metrics from the syslog and SNMP servers (mTLS) and puts them on the queue | Vector |
| `db` | Relational data, time series, vector embeddings | PostgreSQL 16 + TimescaleDB + pgvector |
| `queue` | Job queue and cache, pub/sub for live UI updates | Redis |
| `llm` | Local LLM and embedding model server | Ollama (simple) or vLLM (faster, with a GPU) |

**Why one database:** Postgres + TimescaleDB + pgvector covers relational, time-series and
vector search in one place. That means fewer containers to ship and back up air-gapped. We'll revisit
this (for example OpenSearch for logs) only if volume shows we need it.

### AI design rules
1. **One LLM gateway.** All model calls go through `api/app/ai/llm_client.py`. Nobody calls the model server directly. This lets us swap models without touching the features.
2. **Tools over raw dumps.** The model gets small, typed tools (`get_device`, `query_logs`, `get_neighbors`, `get_metric_series`...) instead of huge text dumps.
3. **Read-only by default.** No AI tool may change device config. Any future write action needs explicit human confirmation and its own design review. MCP tools follow the same rule: only tools their server marks read-only, turned on by an admin (section 2.3, "Data sources and MCP").
4. **Evidence or it didn't happen.** Every AI answer or finding stores references to the rows/log lines/packets it was based on.
5. **Prompts live in files** (`api/app/ai/prompts/*.md`), versioned in git, not hard-coded in strings.

### Models (PROPOSED, decide after testing on our hardware)
| Purpose | Candidates (open weights, run offline) |
|---|---|
| Chat / reasoning / tool calling | Qwen 2.5/3 (7B–32B), Llama 3.x (8B/70B), Mistral Small |
| Embeddings (RAG, log clustering) | nomic-embed-text, bge-m3 |

Pick based on available GPU/RAM. Write the hardware spec in section 8 once we know it.

---

## 4. Repository layout (PROPOSED)

```
monicomm/
├── PROJECT.md                 ← this file
├── CLAUDE.md                  ← short instructions for AI coding assistants
├── README.md                  ← how to run it
├── docker-compose.yml
├── .env.example               ← every config variable, with safe defaults, no secrets
├── api/                       ← FastAPI app + workers (Python)
│   └── app/
│       ├── core/              ← config, db, auth, logging
│       ├── ai/                ← llm_client, tools, prompts/
│       ├── modules/
│       │   ├── chat/
│       │   ├── dashboard/
│       │   ├── analyzer/
│       │   ├── investigator/
│       │   ├── mapper/
│       │   └── pcap/          ← "Catchup"
│       └── workers/
├── collector/                 ← separate deployments, each with its own docker-compose.yml
│   ├── syslog-server/         ← Vector: receive, archive, forward
│   └── snmp-server/           ← snmptrapd, Telegraf poller, configurator, Vector shipper
├── web/                       ← React front end
│   └── src/features/{chat,dashboard,analyzer,investigator,mapper,pcap}/
├── db/migrations/             ← Alembic migrations
├── deploy/
│   ├── offline/               ← scripts to build and load the air-gapped bundle
│   └── nginx/
└── docs/                      ← decisions (ADRs), diagrams, runbooks
```

**Rule:** a feature module talks to another module only through its service functions or the API, never by reading its tables directly.

---

## 5. Air-gapped delivery

Development can happen on machines with internet. **Deployment cannot.** So:

1. **Build on a connected build machine**, or let CD do it for a version tag (section 7).
2. **Bundle**: `deploy/offline/build-monicomm-bundle.sh` runs `docker save` on all images (api, web, db, queue, and
   the Ollama image with `WITH_LLM=1`, which CD sets), copies the compose files, `.env.example` and the install
   scripts, and writes SHA-256 checksums.
3. **Model pack, separate from the bundle**: `deploy/offline/pack-model.sh qwen2.5:7b [bge-m3 ...]` pulls the models
   with the same Ollama image and packs Ollama's model files into `monicomm-models-<names>.tar` + `.sha256`. Models
   are interchangeable, so they don't ride along with every app release: pick one for the hardware (section 3,
   "Models") and swap it with a new pack.
4. **Transfer** the bundle and the model pack into the closed network (approved media/process).
5. **Install**: `install-monicomm.sh` runs `docker load` and `docker compose up -d`; `load-model.sh` adds a model
   pack to the `llm` volume (models already there stay) and lists the models. Then set `COMPOSE_PROFILES=llm` and
   `MONICOMM_LLM_MODEL` in `.env`.

Rules that keep this working:
- Pin **every** version: base images by tag *and* digest, Python deps in a lock file, npm `package-lock.json` committed.
- The UI must not load anything from the internet: no Google Fonts, no CDN scripts, no external map tiles. Bundle fonts and icons locally.
- No container may need internet at **startup or runtime**. Test this: run the stack with networking to the outside blocked (`internal: true` network in compose) before every release.
- The syslog server and SNMP server ship as their own bundles (`syslog-server`, `snmp-server`) next to the `monicomm` bundle. They use host networking on their own VMs, so the `internal: true` rule applies to the Monicomm stack only.
- Optional: a local Docker registry and Python/npm mirrors inside the closed network, for updates.

**Behind Traefik (the closed-network reverse proxy):** `docker-compose.traefik.yml` adds only what a Traefik site needs:
`web` (nginx) joins Traefik's external network (`TRAEFIK_NETWORK`, default `proxy`) with router labels
(`Host(MONICOMM_HOSTNAME)`, entrypoint `websecure`, TLS, service port 8080, `traefik.docker.network` because `web` is on
several networks), plus json-file log rotation (10 MB × 3) on every service. api, db, queue and llm stay on Monicomm's own
`monicomm-internal` network (`internal: true`). Behind Traefik the defaults are those of a real site, so `.env` needs only
what is site-specific: the UI port binds to `127.0.0.1` (not open past Traefik), cookies are HTTPS-only and login is on
(`local`; LDAP/SSO on the Admin page); each can be overridden in `.env`. The api's `MONICOMM_DATABASE_URL` is built from
`POSTGRES_*` in `docker-compose.yml`, so the database password is set once. nginx passes Traefik's `X-Forwarded-Proto`/`-For` on and uvicorn trusts them
(`--proxy-headers`; only nginx can reach the api), so URLs the api builds (the SSO callback) keep `https`. List the files
once in `.env`: `COMPOSE_FILE=docker-compose.yml:docker-compose.traefik.yml[:docker-compose.directory.yml]`.
Traefik must be v3.6.1 or newer with Docker Engine 29 (older versions can't read the Docker API).

**With Portainer:** Stacks take one file, so `deploy/portainer/monicomm-stack.yml` is the three compose files
(main + Traefik + directory) merged by `docker compose config`, plus `deploy/portainer/portainer.override.yml` (no
`build`, the api reads Portainer's `stack.env`, `llm` without a profile). Generated by
`deploy/portainer/make-stack.sh`; CI (`--check`) fails when it's out of date, so it can't drift (README, "Portainer"). Every image name can point at the site's registry: `MONICOMM_IMAGE_PREFIX` for api and web, and
`MONICOMM_DB_IMAGE`, `MONICOMM_QUEUE_IMAGE`, `MONICOMM_LLM_IMAGE` for the database, queue and AI images (default: the
pinned Docker Hub names), so a host that only reaches Nexus pulls everything from there.

---

## 6. Front-end conventions

> The full visual rules (colors, font, layout, components) are in **section 6A, UI design system**. Every page must follow them so the six modules look like one product.

- It's a **web app** served by the `proxy` (nginx) container. Users open it in a browser inside the closed network. Nothing is installed on client machines.
- React + TypeScript, built with Vite.
- UI libraries, per the shared `108/CLAUDE.md` rules: **Base UI** (`@base-ui/react`) for
  primitives, `sonner` for toasts, `cmdk` for the command menu, `@number-flow/react` for live counters.
  Install only these exact package names.
- **PROPOSED:** Tailwind CSS + shadcn/ui. Needs team approval before adding.
- Charts: **DECIDED** Apache ECharts 6.1.0 (team dashboards; modular imports, colors from the chart palette tokens). Topology graph: **PROPOSED** Cytoscape.js or React Flow.
- One page per feature, plus a shared layout (side nav with the six features, global search with ⌘K).
- **Language (DECIDED):** English first (the default and the fallback), with RTL supported from day one. One i18n system for
  the whole app: `web/src/i18n/` (`en.ts`, `he.ts`); the top bar's language button (an icon) opens a menu of the
  languages, each in its own name, and the choice is remembered. The login page is in English only.
  Hebrew strings exist for the Dashboard and the Mapper so far; missing keys fall back to English. Module names stay in English.
  All UI text goes through `web/src/i18n/` (`t('key')`), and CSS uses logical properties only
  (`margin-inline-start`, `inset-inline-end`, ...), never `left`/`right`. Commands, configs and IPs stay LTR.
- **Styling (for now):** plain CSS files per feature using the tokens, no Tailwind until the team decides (open question 8).
- **Shell (built):** module list `web/src/modules.ts`, layout `web/src/components/layout/` (side nav, top bar with
  time range, language and theme toggles), shared components `web/src/components/ui/`, tokens `web/src/styles/tokens.css`,
  global styles `web/src/styles/app.css`. Each module adds a page under `web/src/features/<module>/` and a case in `web/src/App.tsx`.

---

## 6A. UI design system (DECIDED: look and feel)

**The look:** modern, light and friendly, in **pastel colors**. Take **monday.com**'s colorful
status pills, rounded cards and board-style tables, and **Grafana**'s panel grid, time-range
picker and dense data views. Calm by default. Color is for meaning (status, severity, which module you're in), not decoration.

### The one rule
**All colors, fonts, sizes, spacing, radii and shadows come from design tokens** in
`web/src/styles/tokens.css` (CSS variables). No hex codes, pixel font sizes or ad-hoc shadows
inside components. Need a new value? Add a token in a PR, and update this section in the same PR.
All UI is built from shared components in `web/src/components/ui/`. Don't restyle a component locally. Fix it or add a variant there.

### Typography
```css
--font-sans: "Segoe UI", "Segoe UI Variable Text", system-ui, -apple-system, Roboto, "Helvetica Neue", Arial, sans-serif;
--font-mono: "Cascadia Mono", Consolas, "Liberation Mono", monospace;   /* IPs, MACs, ports, log lines, packets */
```
- **Segoe UI is a Microsoft system font.** We don't bundle the font file (its license doesn't allow it). It comes from the
  user's Windows machine. Non-Windows clients fall back to the next font in the stack. This also keeps us air-gap safe: no web-font downloads.
- Segoe UI also covers Hebrew, so it works if we add RTL later.
- Weights: **400** (regular) and **600** (semibold) only.
- Numbers in tables, counters and charts use `font-variant-numeric: tabular-nums` so they line up.

| Token | Size / line height | Use |
|---|---|---|
| `--text-xs` | 12 / 16 | badges, axis labels, timestamps |
| `--text-sm` | 13 / 18 | table cells, secondary text |
| `--text-base` | 14 / 20 | **default body text** |
| `--text-md` | 16 / 24 | panel titles |
| `--text-lg` | 20 / 28 | page titles |
| `--text-xl` | 24 / 32 | big stats on dashboard tiles |
| `--text-2xl` | 32 / 40 | hero numbers (KPI) only |

### Colors: light theme (default)
| Token | Value | Use |
|---|---|---|
| `--bg` | `#F6F7FB` | app background |
| `--surface` | `#FFFFFF` | cards, panels, tables |
| `--surface-2` | `#F0F2F8` | hover rows, inputs, inner sections |
| `--border` | `#E3E6EF` | card and table borders |
| `--text` | `#1F2433` | main text |
| `--text-muted` | `#6B7185` | secondary text |
| `--primary` | `#5B4FD6` | primary buttons, links, focus ring (lavender) |
| `--primary-soft` | `#ECEAFF` | selected nav item, primary tags |

### Colors: dark theme (Grafana-style, for NOC wall screens)
| Token | Value |
|---|---|
| `--bg` | `#14161F` |
| `--surface` | `#1C1F2B` |
| `--surface-2` | `#252938` |
| `--border` | `#2F3446` |
| `--text` | `#E8EAF2` |
| `--text-muted` | `#9AA0B4` |
| `--primary` | `#8E85F5` |

Both themes are required. The default follows the OS setting, and there's a toggle in the top bar.
In dark mode, the `-strong` status colors are lifted for contrast on dark surfaces (values in `tokens.css`),
and the `-soft` colors become their `-strong` color at 18% opacity.

### Status colors (monday-style pills; the same everywhere)
Each status has a **soft** background and a **strong** text/icon color. Every pair below is checked to pass WCAG AA (≥ 4.5:1).

| Status | Soft (bg) | Strong (text/icon) | Means |
|---|---|---|---|
| `ok` | `#D9F5E7` mint | `#1B7A50` | up, healthy, resolved |
| `warning` | `#FFF1C7` butter | `#8A5A00` | degraded, high utilization |
| `critical` | `#FFDDE0` coral | `#B42D41` | down, error, security event |
| `info` | `#DCEEFF` sky | `#2563A8` | informational, in progress |
| `neutral` | `#ECEDF2` grey | `#555B6E` | unknown, not polled, closed |
| `accent` | `#FFE6D6` peach | `#9C4517` | new, changed, needs review |

- Status is **never shown by color alone**: always color + icon + text (for example ● Down).
- Severity mapping for syslog: emerg/alert/crit → `critical`; err/warning → `warning`; notice/info → `info`; debug → `neutral`.

### Module accent colors
Each module has its own pastel accent (nav icon, page header stripe, chart default), like monday.com boards:

| Module | Accent |
|---|---|
| Chat AI | lavender `#C3B8FF` |
| Dashboard | periwinkle `#9DB4FF` |
| Analyzer | mint `#8FE0C4` |
| Incident Investigator | coral `#FFA3AE` |
| Mapper | sky `#8FD3F5` |
| Catchup (PCAP) | peach `#FFC29E` |

### Chart palette (categorical, in this order)
`#8EA8FF` periwinkle · `#7FD8BE` mint · `#FFB38A` peach · `#C3A6FF` lavender · `#FF9AA8` pink · `#7CCCF2` sky · `#F5D36B` butter · `#A8D672` pistachio
- Lines are 2px, areas use 20% fill. Gridlines use `--border`. Axis text uses `--text-muted` at `--text-xs`.
- Status charts (up/down, severity) use the **status** colors, not the categorical palette.
- No more than 8 series per chart. Group the rest into "Other".
- Mapper link media use their own tokens taken from this palette: `--link-fiber` (peach), `--link-copper` (periwinkle),
  `--link-wireless` (mint), `--link-wan` (lavender). A link's status is its line style plus text, never these colors.
- One shared chart theme file (`web/src/charts/theme.ts`). Don't style charts one by one.

### Shape, spacing and depth
- **Spacing:** 4px grid. Tokens `--space-1`…`--space-8` = 4, 8, 12, 16, 20, 24, 32, 48.
- **Radius:** `--radius-sm` 6px (small inner elements) · `--radius-md` 10px (inputs, selects, menus) · `--radius-lg` 14px (inner cards, chat bubbles) · `--radius-xl` 20px (glass panes: panels, tiles, side nav, top bar) · `--radius-pill` 999px (buttons, status pills, tags, tabs).
- **Shadows:** soft and low. `--shadow-1: 0 1px 2px rgba(31,36,51,.06), 0 1px 3px rgba(31,36,51,.08)` for cards; `--shadow-2: 0 8px 24px rgba(31,36,51,.12)` for menus and dialogs. No hard or dark shadows. `--scrim` dims the page behind a modal dialog or drawer.
- **Spacing between panes:** `--gutter` (12px) around and between the side nav, the top bar and the page; `--page-gap` (= `--gutter`) between the panels on a page. Panel padding is `--space-5` (20px). Pages never add their own outer padding: the shell gives every page the same edges, lined up with the top bar.
- **Motion:** 150–200ms ease-out for hover and open/close. Respect `prefers-reduced-motion`. No decorative animation on data screens.

### Liquid glass (the surface style)
Every pane is **frosted glass** over a soft pastel backdrop (`--backdrop`: four blurred module-accent glows on `--bg`):
- **Glass pane** = `--glass-fill` (white 64% light / dark 58%) + `backdrop-filter: var(--glass-blur)` + a 1px `--glass-border`,
  a top highlight `--glass-edge` and `--glass-shadow`. Use the shared `.glass` class or a `Panel`; never invent another translucent background.
  The side nav, top bar and composer use the denser `--glass-fill-strong`.
- **Filled buttons** (primary, danger) carry a soft top sheen (`--primary-sheen`); secondary buttons are glass.
- **In-page tabs** are a glass segmented control (`.tabs` / `.tabs__item` in `components/ui/ui.css`).
- **Readability first:** text never sits on bare glass over a busy backdrop; tables, maps and inputs keep solid or near-solid fills
  (`--surface`, `--surface-2`). Users who ask for less transparency (`prefers-reduced-transparency`) and Windows high-contrast mode get solid panes.
- Everything is CSS: no images, no web fonts, nothing loaded from outside (air gap).

### Layout (the same app shell on every page)
```
┌──────────┬──────────────────────────────────────────────────────────────┐
│          │ Top bar: page title · global search (⌘K) · time range ·      │
│  Side    │          refresh · theme toggle · alerts bell · user         │
│  nav     ├──────────────────────────────────────────────────────────────┤
│ (6 mods  │                                                              │
│  + admin)│   Content: 12-column panel grid (Grafana-style)              │
│          │   ┌─────────┐ ┌─────────┐ ┌──────────────────────┐           │
│ 240px /  │   │ stat    │ │ stat    │ │ chart panel          │           │
│ 64px     │   └─────────┘ └─────────┘ └──────────────────────┘           │
│ collapsed│   ┌──────────────────────────────────────────────┐           │
│          │   │ board-style table (monday-style)             │           │
└──────────┴──────────────────────────────────────────────────────────────┘
```
- **Side nav:** collapsible (240px → 64px icons only). The six modules in a fixed order (Dashboard, Chat AI, Analyzer, Incident Investigator, Mapper, Catchup), each with its accent color. The collapse button sits in the brand row; when collapsed, at the bottom.
- **Top bar:** the **time-range picker** is global (Grafana-style: Last 15m / 1h / 6h / 24h / 7d / custom) and every module respects it.
  The **alerts bell** lists the Dashboard's open alerts (`GET /api/v1/dashboard/summary`, every 30 s) with a badge for the
  ones not yet seen in this browser; a new critical alert also shows a toast. An alert opens its device at
  `#/dashboard/device/<id>`.
- **Page width:** pages use the whole width beside the side nav; no page caps its own width (long text, like a chat
  thread, may cap its line length inside the page).
- **Panels:** glass pane, `--radius-xl`, 20px padding, header with title + "⋯" menu (view full screen, export CSV/PNG, open in Investigator).
- **Board tables (monday-style):** rows grouped under colored group headers, a 4px colored stripe on the left of each group, full-width status pills in status columns, inline row actions on hover, sticky header, column picker, density toggle (comfortable / compact).
- **Kiosk mode** for the Dashboard: full screen, dark theme, auto-rotating, no nav (for NOC wall screens).
- **Screen sizes:** desktop-first. Designed for 1440px, must work down to 1280px, usable at 1024px. Mobile is out of scope.

### Components (use these, don't reinvent)
Button (primary / secondary / ghost / danger) · Input · Select · Combobox · Checkbox · Switch · Tabs ·
Dialog · Drawer (side panel for details) · Menu · Tooltip · Toast (`sonner`) · Command menu (`cmdk`) ·
StatusPill · Tag · Panel · StatTile (with `@number-flow/react` for live counters) · DataTable/Board ·
EmptyState · Skeleton · ErrorState · ChatMessage · Timeline (Investigator) · TopologyNode (Mapper).

- **Icons:** `lucide-react` only, 16px in text and tables, 20px in nav. Icons are bundled at build time (no icon CDN).
- **Every data view has three states:** loading (skeleton, not a spinner), empty (friendly message + next action), error (what failed + retry).
- **AI content** (chat answers, summaries, root causes) has a small "AI" tag and a "Sources" list. It shows streaming text with a typing indicator.
- **Focus:** a visible 2px `--primary` focus ring on every interactive element. Everything works with the keyboard.

### Do / Don't
| Do | Don't |
|---|---|
| Use tokens and shared components | Hard-code hex colors or font sizes |
| Use soft pastel backgrounds with strong text | Put pastel text on white (unreadable) |
| Pair status color with icon + label | Use red/green alone to show state |
| Keep one primary button per view | Fill a screen with colored buttons |
| Use mono font for IPs, ports, MACs, logs | Use mono font for normal text |
| Bundle every asset locally | Load fonts, icons or scripts from the internet |

### Keeping it consistent
- **UI review:** any PR that adds or changes a page needs a screenshot (light + dark) in the PR description, reviewed by the front-end owner.
- **Lint:** stylelint/eslint rule that blocks raw hex colors and `px` font sizes outside `tokens.css`.
- **Gallery:** a `/dev/ui` route (dev builds only) shows every shared component and token so everyone can see and reuse them.

---

## 7. How we work together

### Git workflow
- `main` is always deployable. No direct pushes to `main`.
- **Every developer works on their own branch, named after their GitHub username.**
  - Your personal branch is your username, for example `amit0604`. Create it once from `main`:
    `git checkout main && git pull && git checkout -b <your-username> && git push -u origin <your-username>`
  - For separate tasks, branch under your username: `<your-username>/<type>-<module>-<short-desc>`,
    where type is `feat`, `fix`, `chore` or `docs` (for example `amit0604/feat-mapper-lldp-discovery`).
  - Never commit to someone else's branch unless they ask you to.
  - Keep your branch current: `git pull --rebase origin main` often, at least daily.
  - Code reaches `main` only through a pull request from your branch.
- Every change goes through a pull request with at least **one reviewer**.
- Commit messages: [Conventional Commits](https://www.conventionalcommits.org/) (`feat(analyzer): add syslog parser`).
- Squash-merge PRs.

### Definition of done (for any PR)
- [ ] Works with `docker compose up` from a clean checkout
- [ ] Doesn't need internet at runtime
- [ ] Tests added/updated and passing (`pytest` for api, `vitest` for web)
- [ ] Lint/format clean (`ruff` + `black` for Python, `eslint` + `prettier` for web)
- [ ] New config variables added to `.env.example`
- [ ] DB changes come with a migration
- [ ] This file updated if a decision, API contract or module boundary changed

### Tests and development pipeline (DECIDED)
Everyone runs the **same checks**, locally and in CI, so "works on my machine" means it works for everyone.

| Check | What it enforces | Tool |
|---|---|---|
| Air-gap check | No public URLs, CDNs, cloud AI or web-font hosts in app source | `scripts/check_airgap.py` |
| API format + lint | One Python style, common bugs, basic security rules | `ruff format`, `ruff check` |
| API tests | Unit + API tests, **coverage ≥ 80%** or the run fails | `pytest` + `pytest-cov` |
| Web format + lint | One TS/CSS style. **Blocks raw hex colors, `rgb()` and px font sizes outside `tokens.css`** (section 6A) | `prettier`, `eslint`, `stylelint` |
| Web typecheck + tests + build | Strict TypeScript, component tests, production build | `tsc`, `vitest` + Testing Library, `vite build` |
| Docker smoke test | Whole stack starts, UI and API answer through nginx, and **the api container can't reach the internet** | `scripts/smoke_test.sh` |
| End-to-end | Whole stack with demo data and login in a headless browser: sign in, every page, Admin forms, collector and MCP tokens; screenshots kept as a CI artifact | `scripts/e2e.sh`, `e2e/run.mjs` |

**Before you push:** run the full suite (needs Python + [uv](https://docs.astral.sh/uv/), Node 22, Docker):
```powershell
.\scripts\check.ps1            # Windows. Add -Docker for the full stack test
./scripts/check.sh             # Linux / macOS / Git Bash. Add --docker
```
**On every push (REQUIRED):** the repo's pre-push hook (`.githooks/pre-push`) runs the full check suite and **cancels the push if anything fails**. It also blocks direct pushes to `main`. Enable it once, right after cloning:
```powershell
git config core.hooksPath .githooks
```
Don't bypass it with `--no-verify`. CI runs the same checks anyway, and a red PR can't be merged.

**On every commit (optional but recommended):** `uv tool install pre-commit` then `pre-commit install`. It runs the fast checks (format, lint, air gap, secrets).
**On every push and PR:** GitHub Actions (`.github/workflows/ci.yml`) runs all of the above. **A PR can't be merged to `main` until CI is green and one reviewer approves.**

**CD** (`.github/workflows/cd.yml`): after CI is green on `main`, the api and web images go to `ghcr.io/<owner>/monicomm-{api,web}` (tags `main`, `sha-<commit>`). A version tag (`v1.2.0`) also builds the offline bundle (`deploy/offline/build-monicomm-bundle.sh`: images, compose files, checksums, split under 2 GB) and, after the owner approves the `release` environment, a GitHub Release with it. The closed network can't reach GitHub, so CD ends there; install inside with `deploy/offline/install-monicomm.sh`. Test runs (smoke, e2e) use their own compose project and network prefix, so they never touch a running stack.

Rules:
- New code comes with tests. Bug fixes come with a test that fails without the fix.
- API tests live in `api/tests/`. Web tests sit next to the component (`Foo.tsx` → `Foo.test.tsx`).
- Don't disable a lint rule to make CI pass. If a rule is wrong, change it for everyone in its config file in its own PR.
- A line that must mention an external URL on purpose (for example a test that checks it's refused) gets the comment `airgap: allow`.
- Repo-wide editor settings: `.editorconfig`, LF line endings (`.gitattributes`), recommended VS Code extensions in `.vscode/extensions.json`.
- Every PR uses the template in `.github/pull_request_template.md` (the definition-of-done checklist).

### Decisions
Big technical choices get a short ADR in `docs/adr/NNNN-title.md` (context, decision, consequences)
and a one-line entry in the decision log below.

### API contract
- REST under `/api/v1/<module>/...`, JSON, snake_case fields.
- Live updates over WebSocket at `/api/v1/ws`.
- FastAPI generates the OpenAPI spec at `/api/docs`. The front end generates its API types from it, so the contract can't drift.

---

## 8. Team and ownership

| Area | Owner | Backup |
|---|---|---|
| Project lead / architecture | _TBD_ | |
| Chat AI (ChatIA) | tomer775 | |
| Dashboard | _TBD_ | |
| Analyzer (SNMP / syslog / logs) | _TBD_ | |
| Incident Investigator | _TBD_ | |
| Mapper | tomer775 | |
| Catchup (PCAP) | _TBD_ | |
| Platform: Docker, DB, LLM, air-gap bundle | _TBD_ | |
| Front-end shell and design system | tomer775 | |

**Target hardware (fill in):** CPU ___, RAM ___, GPU ___ (VRAM ___), disk ___, OS ___

---

## 9. Roadmap (PROPOSED)

| Phase | Goal | Done when |
|---|---|---|
| **0. Foundation** | Repo skeleton, compose stack, DB, auth, LLM gateway, UI shell with 6 empty pages, offline bundle script | `docker compose up` shows the UI and can send a prompt to the local model, all with outside networking blocked |
| **1. Data in** | Collector: syslog + SNMP polling + traps; storage; basic inventory | Real devices show up and their logs/metrics land in the DB |
| **2. See it** | Dashboard v1, Mapper v1 (LLDP/CDP/ARP), Analyzer v1 (log parsing + findings) | A technician can see health, map and findings |
| **3. Ask it** | Chat AI with tools, Catchup PCAP upload + summary | Chat answers network questions with sources; a PCAP gets parsed and summarized |
| **4. Investigate** | Incident Investigator with timeline + root cause, anomaly detection, Analyzer change impact analysis | An incident can be opened, investigated and closed with AI help. A proposed change gets an impact report before it's made |
| **5. Harden** | Security review, performance, backups, docs, VM/container discovery | Release candidate for the closed network |

---

## 10. Security baseline

- Login required for everything. Roles: `admin`, `technician`, `viewer`. Local users, plus LDAP/AD and SSO (OpenID Connect)
  against servers inside the closed network (decision log, 2026-11-26). A local account always wins its name.
- HTTPS inside the network (self-signed or internal CA certificate).
- SNMP v3 preferred. Credentials (SNMP communities, hypervisor/API passwords) stored encrypted, never in git, never in logs, never sent to the LLM.
- Device credentials live only on the SNMP server. Monicomm and the LLM run on a VM that is firewalled off from network devices.
- Uploaded PCAPs and logs can contain sensitive data: access control per user/role, retention policy, delete on request.
- Audit log of who viewed or ran what (including AI tool calls).

---

## 11. Open questions

1. ~~Confirm feature 6: is "pickup files" = **PCAP** files?~~ Resolved: yes, module `pcap`, product name Catchup.
2. Target hardware: is there a GPU? That decides the model size and Ollama vs vLLM.
3. Expected scale: number of devices, syslog messages per second, PCAP sizes.
4. Which hypervisors / container platforms must the Mapper support?
5. ~~UI language~~ Answered: English first with RTL support, Hebrew later (§6).
6. Authentication: local users or LDAP/Active Directory?
7. Data retention period for logs, metrics and captures.
8. Tailwind + shadcn/ui for the front end: yes or no?
9. Syslog/SNMP servers: open questions in `docs/plans/syslog-snmp-deployment.md` §12 (device families and versions, management path, vSphere layout, write approval, NETCONF).
10. Change impact analysis: which device vendors/OS config formats must we read for pasted config diffs (Cisco IOS, Juniper, FortiGate...)?

---

## 12. Decision log

| Date | Decision | Status |
|---|---|---|
| 2026-12-09 | One-file option: `deploy/portainer/monicomm-all-stack.yml` (made by `make-all-stack.sh` from the monicomm sources plus the collectors' `--embedded` services, checked in CI) runs Monicomm, the syslog collector, the SNMP poller and the Checkmk provider poller as one Portainer stack. **Accepted exception** to "Monicomm holds no device credentials": Portainer writes every stack variable to `stack.env`, which the api loads, so the SNMP credentials and the Checkmk automation secret are in the api container's environment too (the api doesn't read them). Sites that don't accept this use the separate stack files | ACCEPTED (site owner, 2026-12-09) |
| 2026-12-09 | Providers phase 3, step 3: the SNMP poller can also run as a Portainer stack on the Monicomm host (`deploy/portainer/monicomm-snmp-stack.yml`, made by `make-snmp-stack.sh`, checked in CI; SNMPv3, or SNMPv2c with a read-only community via `SNMP_VERSION=2c` for sites without v3), for port load where the devices report only to Checkmk. Telegraf (VM templates and start script) and the Vector shipper; the SNMP Vector config is split like syslog's (`vector.yaml` shared, `forward.yaml` VM mTLS, `local.yaml` files into `monicomm-ingest`). The device list comes from Admin > Devices to poll with the collector's token; SNMPv3 credentials are stack variables (Portainer's web editor can't mount secret files), so only the read-only user goes there. Traps stay on the VM: trapd is built locally, not pulled | PROPOSED |
| 2026-12-09 | The syslog collector can also run as a Portainer stack on the Monicomm host (`deploy/portainer/monicomm-syslog-stack.yml`, made by `make-syslog-stack.sh`, checked in CI). Its Vector config is split: `vector.yaml` (shared), `forward.yaml` (VM: mTLS to ingest) and `local.yaml` (stack: JSON files into the `monicomm-ingest` volume, which the api mounts read-only at `/ingest`). The stack keeps the raw archive (365 days) and deletes ingest files after 14 days. The VM deployment stays the default for sites with many direct senders | PROPOSED |
| 2026-11-25 | System is air-gapped, fully local, delivered as Docker containers | DECIDED |
| 2026-11-25 | Six modules: Chat AI, Dashboard, Analyzer, Incident Investigator, Mapper, Catchup (PCAP) | DECIDED |
| 2026-11-25 | UI: pastel design system, Segoe UI font, Grafana + monday.com style, light and dark themes (section 6A) | DECIDED |
| 2026-11-25 | Analyzer includes change impact analysis ("what if"): simulation only, never applied to devices (section 2.3) | DECIDED |
| 2026-11-25 | Live incident analyzer reacts only to abnormal events; normal operation stores and shows nothing (section 2.4) | DECIDED |
| 2026-11-25 | Failure rerouting: predicted + recommended path from LLDP + interface counters, costs estimated from speed, recommendation only (section 2.4) | DECIDED |
| 2026-11-25 | Shared test + CI pipeline: ruff/pytest, prettier/eslint/stylelint/vitest, air-gap check, Docker smoke test (section 7) | DECIDED |
| 2026-11-25 | `web` (nginx) serves the UI and proxies `/api`, so it also plays the `proxy` role for now. Backend containers sit on an `internal` Docker network with no way out | DECIDED |
| 2026-11-25 | Python/FastAPI backend, React/TS front end, Postgres+Timescale+pgvector, Redis, Ollama/vLLM | PROPOSED |
| 2026-11-25 | Syslog server and SNMP server are separate Docker deployments on their own vSphere VMs, forwarding to Monicomm over mTLS; device credentials and config writes live only on the SNMP server | PROPOSED |
| 2026-11-25 | Catchup = PCAP module; parser is `dpkt` (pure Python), tshark/Zeek only if deeper dissection is needed | DECIDED |
| 2026-11-25 | Module 6 is named **Catchup** (was "Chatchup") in the UI, i18n, API module list, prompts, code and docs; module id stays `pcap` | DECIDED |
| 2026-11-25 | Chat AI is read-only: it proposes changes, a human approves in the UI, the configurator applies (§2.1) | DECIDED |
| 2026-11-25 | UI in English first with RTL support built in; Hebrew later (§6) | DECIDED |
| 2026-11-25 | Front-end shell, tokens and shared components built in `web/` (React 19 + TS + Vite, plain CSS + tokens) | DECIDED |
| 2026-11-25 | Chat AI answers only networking/IT topics (§2.1 scope); prototype labels mock data and simulated AI explicitly | DECIDED |
| 2026-11-25 | One Chat system prompt, `api/app/ai/prompts/chat_live.md` (the unused `chat_system.md` template was merged into it); enforcement stays in code, not in the prompt | PROPOSED |
| 2026-11-25 | Dev-only exception to C1: `MONICOMM_LLM_PROVIDER=gemini` (Google AI Studio) for local development without a GPU. Works only with `MONICOMM_ENV=dev` set explicitly (default is `prod`), key only in the local `.env`, the Docker api can't reach it (internal network); ChatIA sends it demo data only; default stays `ollama` | PROPOSED (needs team approval) |
| 2026-11-26 | LDAP / Active Directory and SSO login (on top of `MONICOMM_AUTH_PROVIDER=local`). **LDAP** (`api/app/core/ldap_auth.py`, `ldap3`): service-account search + user bind, read-only; role from `memberOf` (admin group, technician group, else `*_DEFAULT_ROLE`; `none` = groups only; nested groups not followed). **SSO** (`api/app/core/sso.py`, `PyJWT[crypto]`): OpenID Connect code flow with PKCE, state cookie + nonce, ID token signature checked against the provider's JWKS (RSA/EC only), issuer, audience, expiry; role from the groups claim. SAML is not supported. A local account with the same name always wins. External users' sessions keep the role from sign in for 8 h. Settings from `.env` or the Admin page (`/api/v1/admin/auth/{ldap,sso}` with `/test`, saved in `MONICOMM_AUTH_SETTINGS_FILE`, mode 600, secrets write-only, **not encrypted**, like `.env`). Every LDAP/SSO address must be inside the closed network (`api/app/core/airgap.py`, plus `MONICOMM_INTERNAL_DOMAINS`). Reaching them needs the opt-in `docker-compose.directory.yml`, which gives the api a second, non-internal network: a change to the network boundary in section 3 | PROPOSED (needs team approval) |
| 2026-12-09 | Second local LLM protocol: `MONICOMM_LLM_PROVIDER=openai` talks to any OpenAI-compatible server inside the closed network (vLLM, which sites already run; also llama.cpp server, LM Studio): `/v1/chat/completions`, `/v1/models`, optional `MONICOMM_LLM_API_KEY` as a Bearer header. Same air-gap URL guard as Ollama; it counts as a local model, so it may see live data and use the MCP tools (`llm_client` translates the tool-call shape both ways). The Admin page offers Ollama / OpenAI-compatible in every environment (Gemini stays dev-only); a server key typed there is saved encrypted with `MONICOMM_SECRET_KEY`, write-only like the other secrets. Default stays `ollama` | PROPOSED |
| 2026-12-10 | Mapper and Analyzer also draw links from the CDP neighbors the SNMP poller already collects from Cisco devices (`snmp_cdp_neighbor`), after LLDP and before Checkmk. Neighbor, identity and hardware rows are looked for in the newest 64 MB of SNMP data (other rows: 4 MB), because on a large network minutes of port rows pushed them out and every link disappeared | PROPOSED |
| 2026-12-09 | Providers phase 3, step 2: new contract record `monicomm.link.v1` (same poll as the states) from Checkmk parents and from the LLDP / CDP rows of Checkmk's HW/SW inventory (`host_inv_api.py`, GET, every 15 minutes; rows found by node name since the node differs per version and plugin). The Mapper and Analyzer draw them; per pair of devices only the best source counts (Monicomm's LLDP, then Checkmk's inventory, then parents). Mapper links get `origin`. A parent link has no ports, so its state stays unknown | PROPOSED |
| 2026-12-09 | Providers phase 3, step 1: the provider poller (`collector/provider/`, Python standard library only, own Portainer stack writing into the monicomm-ingest volume) with the Checkmk adapter (REST API, GET only, read-only automation user whose secret never reaches Monicomm). New contract record `monicomm.state.v1` (hosts and non-OK services, one `poll_id` per poll, `poll_count` for completeness) plus `monicomm.provider_health.v1`. Monicomm counts only providers registered and turned on in Admin > Data sources > Providers. The Dashboard shows Checkmk hosts as devices (one device per IP with SNMP), Checkmk's host state and problems, and problems as open alerts. Each source's view is kept, never merged. Next: `link.v1` from Checkmk parents and inventory LLDP, then the SNMP collector stack for port load | PROPOSED |
| 2026-12-09 | Analyzer: more simulations. Several changes in one report (up to 10, a maintenance window), a whole site down, a degraded link (capacity only), and planning changes that add or remove a link; reports list the single points of failure a change removes. The report API takes `{changes}` besides `{change}`; old reports still load. Free-text parsing still covers only interface / device down | PROPOSED |
| 2026-12-09 | Admin > Devices to poll: bulk CSV import (`POST /api/v1/admin/devices/import`, the collector's `devices.csv` works as is; existing IPs skipped, errors per line), vendor and role may be typed values (lowercase slug, kept in the list while a device uses them), and the device table scrolls on its own so Providers stays close | PROPOSED |
| 2026-12-07 | Dashboards: per-user archive (migration 004 `dashboard_archive`, `PUT|DELETE /{id}/archive`) so people can rotate which dashboards they keep in front without affecting anyone else, and an Archived view to bring them back. Delete, export and kiosk moved into a ⋯ More menu, so the dashboard bar keeps only everyday actions and delete is harder to hit by mistake | PROPOSED |
| 2026-12-07 | Team dashboards phase 3b: dashboard variables (device, site, vendor, type drop-downs; panels use `$device` etc. in their filters, filled in by the browser), four starter templates, JSON export / import between sites (devices matched by IP, then name), kiosk mode for wall screens (dark, no navigation, optional rotation), and the top bar's time picker now drives dashboards (one shared range, `15m` added) | PROPOSED |
| 2026-12-07 | Team dashboards phase 3a: share a dashboard with people, AD / SSO groups and admin-made teams, each with view or edit rights (migration 003: `team`, `team_member`, `dashboard_share`); Admin > Teams. Sign-in keeps the user's groups on the session (`User.groups`, server side only) so sharing needs no directory call. Only the owner and admins change sharing or delete; an edit share lets technicians save content; viewers never edit. Sharing moved out of the editor into its own dialog, and a save without `sharing` keeps it | PROPOSED |
| 2026-12-07 | Team dashboards phase 2: saved dashboards in the database (`dashboard`, `dashboard_star`; migration 002), CRUD under `/api/v1/dashboards` with a version check on save (409 instead of a silent overwrite), private or everyone sharing; the Dashboards tab in the Dashboard module with 8 panel types, drag-and-resize edit mode and a panel editor drawer. ECharts 6.1.0 and react-grid-layout 2.4.0 are DECIDED and pinned; both are bundled and lazy-loaded with the tab. The database is now prepared in demo mode too (it holds the dashboards) | PROPOSED |
| 2026-12-07 | Team dashboards phase 1 (`plans/team-dashboards/plan.md`): metric and event history in TimescaleDB (`api/app/db/`, versioned SQL migrations run at api start; `metric` hypertable + hourly continuous aggregate `metric_1h`, `event`; retention `MONICOMM_METRICS_RAW_DAYS`=30, `MONICOMM_METRICS_HOURLY_DAYS`=365, `MONICOMM_EVENTS_DAYS`=30), filled by the api tailing the collector ingest files (`api/app/history/ingest.py`, offsets stored with the rows). Read-only query API `/api/v1/dashboards` (`GET /catalog`, `POST /query`): only catalog metrics, parameterized SQL, read-only transaction, 5 s limit, ranges over 2 days read the hourly roll-up, at most 8 series per query (the rest folded into "Other"). psycopg 3.3.9 + psycopg-pool 3.3.3 | PROPOSED |
| 2026-12-06 | An SSO sign-in can take its role from the user's LDAP / AD groups instead of the token's groups claim (`roles_from_ldap`, `MONICOMM_SSO_ROLES_FROM_LDAP`, off by default; a checkbox on the Admin page). `ldap_auth.lookup` finds the user by the token's user name with the service account only (never binds as the user) and applies the LDAP admin/technician groups and default role; a directory user with no role is refused. When the directory is down or doesn't know the user, the token's groups apply. Lets one AD group (e.g. Domain Admins) give the same role through LDAP and SSO without changing a shared identity provider (Keycloak) | PROPOSED |
| 2026-12-07 | Monicomm's Docker networks get fixed address ranges: `monicomm-internal` 172.16.10.0/24, `monicomm-edge` 172.16.11.0/24, `monicomm-directory` 172.16.12.0/24 (the directory network now has a fixed name too), each changeable with `MONICOMM_SUBNET_INTERNAL` / `_EDGE` / `_DIRECTORY`. On a host whose Docker had used up 172.17-31, Docker handed out 192.168.0.0/20, which overlaps the site's 192.168.x networks | PROPOSED |
| 2026-12-06 | Smaller image transfer: the `db` image is `timescale/timescaledb-ha:pg16.6-ts2.17.2` instead of the `-all` tag (2.4 GB instead of 6.6 GB on disk; `-all` also carries PostgreSQL 12-15, only used for in-place major upgrades; same PG16, extensions, user and data path, so existing volumes keep working; a later PG major upgrade needs a dump/restore or a temporary `-all` image). `deploy/portainer/save-images.sh` writes gzipped tars split by how often they change: api + web per release (~0.15 GB), database + queue once (~1 GB), Ollama only when used. Replaces one uncompressed 10.3 GB tar | PROPOSED |
| 2026-12-03 | The database, queue and local AI images can come from the site's registry too: `MONICOMM_DB_IMAGE`, `MONICOMM_QUEUE_IMAGE`, `MONICOMM_LLM_IMAGE` (defaults are the pinned Docker Hub names, so nothing changes without them). A Portainer host that only reaches Nexus failed to deploy: Compose tried Docker Hub for these three | PROPOSED |
| 2026-12-03 | Pages fill the width beside the side nav (Admin no longer stops at 720/960px); the side nav's collapse button moves into the brand row; the top bar's alerts bell works: open alerts from the Dashboard summary, unseen badge, toast for new critical alerts, links to `#/dashboard/device/<id>` | PROPOSED |
| 2026-12-10 | Chat AI sessions about one capture or incident (section 2.1): Catchup's question box and the Investigator's new button open them; incidents show their event ID, which Chat AI understands. `POST /api/v1/chat` takes an optional `subject`. Pop-up alerts get an "Acknowledge all" button; archived dashboards can be deleted from the list by their owner or an admin | PROPOSED |
| 2026-12-03 | Chat memory per user (section 2.1): saved conversations on the server, one file per signed-in user in the new `chat-data` volume (`MONICOMM_CHAT_DATA_DIR`), only with login on; no admin view of other users' chats. Moves to the database with the rest of the file stores | PROPOSED |
| 2026-12-02 | Fewer settings to manage: behind Traefik, `docker-compose.traefik.yml` defaults `MONICOMM_HTTP_BIND=127.0.0.1`, `MONICOMM_COOKIE_SECURE=true` and `MONICOMM_AUTH_PROVIDER=local`; `MONICOMM_DATABASE_URL` is built from `POSTGRES_*`. A Traefik/Portainer site sets 6 values (images, version, host name, db password, secret key, internal domains); LDAP/SSO on the Admin page | PROPOSED |
| 2026-12-02 | Portainer deployment: one generated stack file, `deploy/portainer/monicomm-stack.yml` (main + Traefik + directory + a Portainer override), kept in sync by `make-stack.sh --check` in CI (section 5) | PROPOSED |
| 2026-12-02 | Local AI models ship as model packs apart from the app bundle (`deploy/offline/pack-model.sh` / `load-model.sh`, section 5): any Ollama model, packed with the same Ollama image the stack runs, loaded into the `llm` volume. The release bundle now carries the Ollama image (`WITH_LLM=1` in CD) but no weights | PROPOSED |
| 2026-12-03 | Dashboard gets the Homepage Pinger's fields (section 2.2): ICMP ping of every device from the SNMP collector's Telegraf (`inputs.ping`, one input per device tagged with its IP and name), so Monicomm itself still never contacts devices. The poller container gains `CAP_NET_RAW` (all other capabilities stay dropped). Device status now combines SNMP and ping; slow ping (`MONICOMM_PING_WARN_MS`) is a warning | PROPOSED (needs team review) |
| 2026-12-03 | Third-party providers plan (`plans/third-party-providers/plan.md`): monitoring systems the devices already report to (Checkmk first) become data sources through adapters on the collector VMs: **relay** mode (syslog/traps forwarded by the provider, original device IP from RFC 5424 `origin ip` / `snmpTrapAddress.0`, trusted only from listed relay addresses) and **poller** adapters (read-only REST, new contract record `monicomm.state.v1`). One device-identity rule (IP, name, manual mapping). Admin: Data sources → Providers. Modules and Chat AI (live tools + RAG) read the normalized records. The api stays cut off and holds no provider credentials | PROPOSED (needs team review) |
| 2026-12-03 | Providers phase 1 built (section 2.3, "Data sources and MCP"): provider registry on the Admin page, device identity rule (IP, name, manual mapping) in `api/app/core/identity.py`, syslog relay mode in the syslog collector (`[origin ip]` trusted only from `TRUSTED_RELAYS`, which `relay-sync.sh` pulls from `GET /api/v1/collectors/relays`), rsyslog snippets for both Checkmk 2.5 setups (Event Console on 514, or system rsyslog). `monicomm.syslog.v1` gains three **optional** fields (`relayed_by`, `provider_id`, `origin_missing`) without a new version, since readers that ignore them are unaffected. Syslog collectors get access tokens too | PROPOSED (needs team review) |
| 2026-12-02 | UI restyled as **liquid glass** (section 6A): frosted panes over a pastel backdrop, floating side nav and top bar, pill buttons, segmented tabs, solid fallback for reduced transparency and high contrast. One shell gutter (`--gutter`) and page gap (`--page-gap`) replace each page's own outer spacing. Colors, status pairs and fonts are unchanged | PROPOSED |
| 2026-12-02 | Admin page AI settings work in production: an admin sets the local AI server address (inside the closed network, `api/app/core/airgap.py`) and the model, chosen from the models on that server (`POST /api/v1/admin/llm/models`, Ollama `/api/tags`). The provider stays `ollama`; Gemini and API keys are refused outside `MONICOMM_ENV=dev` (403 `dev_only`), and values saved in dev for Gemini are ignored in prod. Needs login on. Saved in `MONICOMM_LLM_SETTINGS_FILE` (default `/data/auth/llm-settings.json`, the auth-data volume; holds no secret in prod) | PROPOSED |
| 2026-12-01 | CI gains an end-to-end job (real browser, demo data); CD publishes images to ghcr.io on every green `main` and an offline-bundle GitHub Release on version tags, gated by the `release` environment. Only the repository owner may merge into `main` (repository ruleset: restrict updates, bypass for the admin on pull requests; required CI checks) | PROPOSED |
| 2026-12-01 | Internal RAG design (`plans/knowledge-rag/plan.md`): live state through read-only tools, history and background through a knowledge store (`knowledge_doc`: pgvector + full text + device/time filters) in the existing `db`; documents built from incidents, changes, daily device summaries, log patterns, reports and uploaded docs, embedded locally through `llm_client.embed` (bge-m3 recommended for Hebrew). Starts with moving events into Postgres (phase 0) and live history tools (phase 1) | PROPOSED (needs team review) |
| 2026-11-30 | Admin page data sources: collectors are registered (allow-list by `collector_id`, health, access token) and the device list is managed in Monicomm; SNMP collectors pull it with their token over HTTPS (bearer token, not mTLS yet). No built-in syslog receiver or SNMP poller: Monicomm stays blocked from devices and holds no device credentials (decided with the user, 2026-11-30) | PROPOSED |
| 2026-11-30 | MCP both ways: Chat AI may call read-only MCP tools (server `readOnlyHint` + admin switch per tool, local model only, calls shown as sources); Monicomm serves its own data as read-only MCP tools at `/api/v1/mcp` for token holders. New deps `mcp==2.3.0`; secrets encrypted with `MONICOMM_SECRET_KEY` | PROPOSED |
| 2026-11-30 | Deploy behind Traefik with `docker-compose.traefik.yml` (labels on `web` only, Traefik's external `proxy` network); Monicomm's networks get fixed names, `monicomm-internal` (internal) and `monicomm-edge`; the UI port bind address is `MONICOMM_HTTP_BIND`; the api trusts proxy headers from nginx (section 5) | PROPOSED |
| 2026-11-26 | The signed-in account (name, role, sign-in method, sign out) is at the bottom of the side navigation; the top bar has no user icon | PROPOSED |
| 2026-11-25 | Login with local users: `MONICOMM_AUTH_PROVIDER=local`, one JSON file (`MONICOMM_USERS_FILE`) with scrypt password hashes, server-side sessions, roles `admin`/`technician`/`viewer` (only the admin page checks roles so far). No internet, so it fits C1. Default is `none` (API open). Revisit with the database or LDAP/AD. API: `/api/v1/auth/{session,me}`, `/api/v1/admin/users` | PROPOSED |
| 2026-11-25 | Dev-only Admin page (`web/src/features/admin/`, `GET/PUT/DELETE /api/v1/admin/llm`, `POST /api/v1/admin/llm/test`): an admin sets the model connection and the Gemini key. Closed unless login is on; the key is write-only. Saved in `.env.llm.json` (git-ignored, **not encrypted**, read only with `MONICOMM_ENV=dev` and login on), over the `.env` values. Every model call reads it through `api/app/ai/llm_settings.py`. Production needs encrypted storage first (section 10). **Amended 2026-12-02:** the server address and model are editable in production too (next row); Gemini and the key stay dev-only | PROPOSED (needs team approval) |
| 2026-11-25 | One graph engine for the Analyzer (planned change) and Investigator rerouting (failure): `api/app/core/graph.py` (adjacency, hops, shortest path, components) and one link-load rule `util_status` (warning at `MONICOMM_LINK_UTIL_WARN`, default 0.8; critical at 100 % or more). `MONICOMM_INVESTIGATOR_UTIL_WARN` is renamed `MONICOMM_LINK_UTIL_WARN`. The Analyzer demo topology reads device type, vendor and site from the Dashboard demo list | PROPOSED |
| 2026-11-26 | Collector SNMP rows are read by one set of rules, `api/app/core/snmp_names.py` (interface-name key `ifkey`, device short name, LLDP remote port, octet-counter rate), used by the Investigator topology and by the live Dashboard / Mapper / Analyzer source (`live_snmp`, `mapper/live.py`). Which data a module shows (demo in dev only, live from the ingest dir, both in dev, else 503) is one rule, `api/app/core/data_sources.py`. Open: the Investigator's `Topology.edges()` and `mapper/live.links_from()` still build LLDP links separately (stream vs. snapshot) | PROPOSED |
| 2026-11-25 | One web polling hook, `web/src/lib/usePolled.ts`, for the Dashboard and the Mapper; the Mapper takes device status and type types from the Dashboard. **Open:** the Mapper demo link list (`mapper/demo.py`) and the Analyzer demo topology (`analyzer/demo.py`) are two different demo networks for the same DEMO devices; pick one with the Mapper and Analyzer owners | PROPOSED |
| 2026-11-25 | Mapper: nodes are the Dashboard inventory, links come from a separate `LinkSource`; link status is derived from both ports (port load uses the shared `util_status` rule); links are colored by physical medium, status is shown by line style + text (§2.5) | PROPOSED |
| 2026-11-25 | Merged the two i18n systems into `web/src/i18n/`: English default, Hebrew via the top-bar toggle (replaces the Dashboard-only Hebrew-default `text.tsx`); module names stay in English | PROPOSED (confirm with the team) |
| 2026-11-25 | Live data source for Dashboard/Mapper/Analyzer from the collectors' ingest snmp_metric files; combined with demo in dev demo mode (`api/app/core/live_snmp.py`; with `MONICOMM_INVESTIGATOR_INGEST_DIR` set and demo off the source is live, in dev demo mode it is demo + live and stays labelled "demo"; a cloud model (gemini) only gets the demo half) | PROPOSED |
| 2026-12-13 | Licensed under MIT (`LICENSE`) | DECIDED |
| 2026-12-14 | Grafana dashboards are imported as normal team dashboards: panels on Monicomm's own metrics become native panels, the rest are shown from the site's Grafana through its panel embed, anything else is listed as not imported with the reason. Import from a JSON file (no connection) or from one read-only Grafana connection on Admin > Data sources (Viewer service account token, encrypted, GET only; ChatIA's panel data reads also use POST /api/ds/query, see 2026-12-17). The Grafana uid is kept, so an import can be updated | DECIDED |
| 2026-12-14 | **Exception** to "the browser may only load from this server": frames from the site's own Grafana, only the addresses in `MONICOMM_GRAFANA_FRAME_SRC` (CSP `frame-src`, filled into the nginx template at start; empty by default). The embed is a sandboxed iframe; Grafana must allow embedding | DECIDED |
| 2026-12-13 | The chat assistant is named ChatIA (was ChatIAF); the login page is in English only; the language button is an icon with a menu | DECIDED |
| 2026-12-13 | The Investigator's listener polls in a worker thread and writes each changed incident once per poll, so a backlog can't keep the api from starting; incident writes from the api and the listener share `store.write_lock` | DECIDED |
| 2026-12-13 | Device type `vm` is added (API `DeviceType`, inventory role). A live device's type is the role an admin set in Admin > Devices when that role is a type, else a guess from sysDescr/model (network gear, then VM, then server). The Mapper draws each type with its own icon (Lucide shapes, inlined) | DECIDED |
| 2026-12-13 | The incident list is served from per-file summaries cached by mtime and size (`IncidentStore.summaries`); incident endpoints run in worker threads. The Mapper keeps moved device positions and the arrangement in the browser (localStorage), with a Reset layout button | DECIDED |
| 2026-12-13 | Mapper links are one per cable, decided by port, not one per device pair: parallel cables and LAG members each show, and a lesser source (CDP, Checkmk) adds a cable LLDP doesn't see when both its ports are named and new | DECIDED |
| 2026-12-13 | The Mapper places endpoints that speak no LLDP/CDP on their switch's access port from the ARP and MAC address tables, read over SNMP (no SSH, no device login). The SNMP collector polls the MAC tables every 15 minutes | DECIDED |
| 2026-12-13 | Mapper links are remembered: a link no table reports any more is never dropped by itself; it shows as not seen, and after 24 h (configurable) asks a technician to keep or remove it. The Mapper's only write is this memory, never a device | DECIDED |
| 2026-12-14 | Mapper positions are shared: a device moved on the map is saved on the server (`mapper_positions.json`, `/api/v1/mapper/positions`, section 2.5) and every user sees the same layout; Reset layout clears it for everyone. Technicians and admins move devices, viewers only look. Replaces the per-browser positions of 2026-12-13 (moved to the server once); the arrangement choice stays per browser. Still a write to the Mapper's own files only, never a device | PROPOSED |
| 2026-12-15 | Site certificate authorities: admins add their organization's CA certificates on Admin > Data sources > Trusted certificates (`trusted-ca.pem` in the config volume, `/api/v1/admin/trust`). Every outgoing TLS check (Grafana, LLM, SSO, LDAP unless it names its own CA file) trusts them on top of certifi, so the check can stay on. Grafana connection errors are reported by cause (dns, refused, timeout, tls_*, redirected). `GET /api/v1/dashboards/grafana` adds `grafana_url`, `embed_blocked` (frame_src: MONICOMM_GRAFANA_FRAME_SRC, which the api now reads too; grafana: allow_embedding off, from X-Frame-Options on /login, checked every 5 min) and `origin`. Requests over 1 s are logged; every response has Server-Timing. The live SNMP reader keeps only the newest line of each slow-table row when it scans (once a minute) | DECIDED |
| 2026-12-17 | Mapper explains missing links: `GET /mapper/topology` adds `unlinked` (each device without a link and why, from what the polls hold) and `unresolved` (links left off the map). LLDP neighbors without a usable name match by chassis MAC through the ARP tables; the topology matches link ends by short name and IP too. No new polling. Next: poll each device's own MACs and interface IPs (lldpLocChassisId, dot1dBaseBridgeAddress, ipAddrTable, lldpRemManAddrTable), then switch-to-switch links from the MAC tables and OSPF/BGP neighbors | DECIDED |
| 2026-12-17 | The SNMP collector also reads, every 5 minutes, each device's own MACs (`lldpLocChassisId`, `dot1dBaseBridgeAddress`), its IPv4 addresses (`ipAddrTable`, rows `snmp_ip_addr`) and the management addresses its LLDP neighbors announce (`lldpRemManAddrTable`, rows `snmp_lldp_mgmt`). All read-only and small. The Mapper matches neighbors with them. The stack files change (telegraf config) | DECIDED |
| 2026-12-17 | Grafana is a source for ChatIA: with a local model and the connection's "Let ChatIA read data from Grafana" switch on (default on), the chat gets three built-in read-only tools next to the admin's MCP tools: `grafana_search`, `grafana_dashboard` (panels, variables) and `grafana_panel_data`, which has Grafana run one panel's own queries (POST `/api/ds/query`, the only non-GET call Monicomm makes to Grafana; it only reads) with the dashboard's saved variables or the model's, and returns a summary per series (last, min, max, avg, short trend, unit) or a few table rows. The model cites Grafana values with dashboard and panel. Never offered to a cloud model | DECIDED |

---

## 13. Glossary

- **SNMP**: Simple Network Management Protocol. Polls device counters; devices send *traps* on events.
- **Syslog**: standard protocol for devices to send log messages (port 514).
- **LLDP / CDP**: protocols switches use to announce neighbors; the main source for topology.
- **NetFlow / sFlow / IPFIX**: flow records (who talked to whom, how much).
- **PCAP**: packet capture file (Wireshark/tcpdump format).
- **RAG**: retrieval-augmented generation. The LLM answers using documents we retrieve for it.
- **Air-gapped**: physically isolated from the internet.
