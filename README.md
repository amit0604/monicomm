# Monicomm

AI-assisted network communication monitoring for air-gapped networks.
Read **[PROJECT.md](PROJECT.md)** first: scope, architecture, UI rules and how we work.
For diagrams of how the app is built and which parts talk to each other, open
**[docs/architecture.html](docs/architecture.html)** in a browser.

![Dashboard](docs/screenshots/dashboard.png)

## Screenshots

| | |
|---|---|
| **Mapper**: devices with a type icon, links colored by medium, status as line style + text ![Mapper](docs/screenshots/mapper.png) | **Incident Investigator**: incidents from abnormal collector events ![Incident Investigator](docs/screenshots/investigator.png) |
| **Analyzer**: "what if" impact of one or several changes (device, interface or site down, degraded link, links added or removed) ![Analyzer](docs/screenshots/analyzer.png) | **Chat AI**: questions about the network, with sources ![Chat AI](docs/screenshots/chat-ai.png) |
| **Dashboard > Dashboards**: team dashboards from templates or imported from Grafana, shared and kiosk-ready ![Team dashboards](docs/screenshots/dashboards.png) | **Catchup**: packet capture investigation; ask the local AI about a capture ![Catchup](docs/screenshots/catchup.png) |
| **Admin > Data sources**: collectors, devices to poll (edited right at their row, or imported from CSV) and providers such as Checkmk ![Admin data sources](docs/screenshots/admin-data-sources.png) | **Admin > MCP**: tools for Chat AI and Monicomm's own MCP server ![Admin MCP](docs/screenshots/admin-mcp.png) |
| **Admin > Access and AI**: the local model (Ollama, or an OpenAI-compatible server such as vLLM), users, LDAP and SSO ![Admin access](docs/screenshots/admin-access.png) | **Dark theme** ![Dashboard, dark theme](docs/screenshots/dashboard-dark.png) |
| **Login** ![Login](docs/screenshots/login.png) | |

The screenshots use demo data (every device name starts with `DEMO-`). To take them again:
`E2E_SCRIPT=screenshots.mjs E2E_OUT=docs/screenshots bash scripts/e2e.sh` (Docker, Node and Chrome or Edge).

## Quick start (demo data, one machine)

Needs Docker. Everything stays on your machine.

```powershell
copy .env.example .env
```

In `.env` set `MONICOMM_ENV=dev` and `MONICOMM_DEMO_DATA=true`, then:

```powershell
docker compose up -d --build
```

Open http://localhost:8080. The Dashboard, Mapper and Analyzer show fabricated demo data, labelled DEMO.
Login is off, so the Admin page is hidden; turn it on with step 4 of the setup guide.

## Setup guide (closed network)

Monicomm is three Docker deployments: this stack, a syslog collector VM and an SNMP collector VM.
Only the collectors talk to network devices; Monicomm is firewalled off from them.
Nothing needs the internet at runtime.

### 1. Prepare

- A Linux VM for Monicomm with Docker Engine and Compose, on the closed network.
- The two collector VMs, set up with [docs/runbooks/collector-servers-setup.md](docs/runbooks/collector-servers-setup.md).
- Images: take a release bundle (CI and CD below), or save them on a connected machine with
  `deploy/portainer/save-images.sh` and carry them in for `docker load` or your internal registry ("Portainer" below,
  PROJECT.md section 5).
- The local AI model: it ships apart from the app, as a model pack, so you can pick any Ollama model that fits your
  hardware and swap it later without a new Monicomm release. On a connected machine:

  ```bash
  deploy/offline/pack-model.sh qwen2.5:7b      # the .env.example default; add bge-m3 later for the RAG plan
  ```

  Carry `deploy/offline/dist/models/monicomm-models-qwen2.5-7b.tar` and its `.sha256` in, then on the Monicomm VM:
  `sudo ./load-model.sh monicomm-models-qwen2.5-7b.tar /srv/monicomm`. Set `COMPOSE_PROFILES=llm` and
  `MONICOMM_LLM_MODEL` (the model's name, as `load-model.sh` lists it) in `.env`. To switch models, load another
  pack and change `MONICOMM_LLM_MODEL`.

### 2. Configure

```bash
cp .env.example .env
```

Edit `.env`. Every setting is explained in `.env.example`; these are the ones to set first:

| Setting | Set it to |
|---|---|
| `MONICOMM_ENV` | `prod` (never `dev` on a real site: it unlocks demo data and dev-only options) |
| `POSTGRES_PASSWORD` | a long random password |
| `MONICOMM_SECRET_KEY` | a Fernet key: `python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`. It encrypts stored MCP tokens; keep a copy outside the server |
| `MONICOMM_INVESTIGATOR_INGEST_DIR` | `/ingest`, and mount the collectors' ingest folder there (see the comment in `docker-compose.yml`) |
| `MONICOMM_CHAT_BACKEND` | `api` so Chat AI uses the local model (`mock` = the in-browser demo) |
| `MONICOMM_LLM_PROVIDER`, `MONICOMM_LLM_BASE_URL`, `MONICOMM_LLM_MODEL` | the local model: `ollama` (`http://llm:11434`), or `openai` for an OpenAI-compatible server such as vLLM (`http://<server>:8000/v1`, plus `MONICOMM_LLM_API_KEY` if it needs one). An admin can also set it on **Admin > Access and AI** |
| `MONICOMM_INTERNAL_DOMAINS` | your internal DNS domains, e.g. `corp.example`, so LDAP, SSO and MCP servers under them count as inside the closed network |

### 3. Start

```bash
docker compose --profile llm up -d --build
```

Add override files with `-f`, or list them once in `.env` as
`COMPOSE_FILE=docker-compose.yml:docker-compose.traefik.yml:docker-compose.directory.yml`:

| File | When |
|---|---|
| `docker-compose.traefik.yml` | Behind Traefik. Set `MONICOMM_HOSTNAME`; the rest defaults to a real site (UI port on `127.0.0.1`, HTTPS-only cookies, login on with local users). Only `web` joins Traefik's `proxy` network; everything else stays on `monicomm-internal` |
| `docker-compose.directory.yml` | When the api must reach the LAN: LDAP / Active Directory, the SSO identity provider, MCP servers or the site's Grafana |

Check: `curl http://localhost:8080/api/v1/health` answers `{"status":"ok",...}` and `docker compose ps` shows every
service healthy.

### 4. Turn on login and make the first admin

In `.env` set `MONICOMM_AUTH_PROVIDER=local`, run `docker compose up -d`, then:

```bash
docker compose exec api python -m app.create_user admin
```

Sign in. The account shows at the bottom of the side menu. This local admin always works, also when the directory
is down.

### 5. Connect users (optional)

On **Admin > Access and AI**:

- **LDAP / Active Directory**: server address, base DN, service account, user filter, and the groups that make
  someone an admin or a technician. Use **Test connection** (it can also look up a user and show their role).
  Groups are full DNs (`CN=Domain Admins,CN=Users,DC=corp,DC=example`) and only direct members count (nested
  groups are not followed). The service account only searches; it never writes to the directory.
- **SSO (OpenID Connect)**: issuer (for Keycloak `https://<keycloak>/realms/<realm>`), client ID and secret, and the
  groups claim with plain group names (Keycloak: a Group Membership mapper, Full group path off, added to the ID
  token). At the identity provider, register exactly `https://<monicomm>/api/v1/auth/sso/callback`; behind a proxy
  also put that address in **Redirect URL**, so it doesn't depend on the forwarded host and scheme. SAML isn't
  supported. With **Take roles from LDAP / AD groups** (`MONICOMM_SSO_ROLES_FROM_LDAP=true`) the role comes from
  the user's AD groups through the LDAP settings above instead: the same admin and technician groups for both
  sign-ins, with nothing to set up in the identity provider. The user is found by the token's user name
  (`preferred_username`; `user@domain` is cut at the `@`); when the directory can't answer or doesn't know the user,
  the token's groups apply.
- **Internal CA**: Monicomm always checks the LDAPS and SSO certificates (there is no "insecure" switch). Put the
  CA's PEM on the auth volume, e.g. in the api container's console `cat > /data/auth/internal-ca.pem` (paste, then
  Ctrl+D), and set **CA file** to that path. A missing CA shows up as "could not be reached".
- **Chat AI connection**: the local AI server's address (inside the closed network) and the model, picked from the
  models on that server. **Test connection** asks it one question.

### 6. Connect the collectors

On **Admin > Data sources**:

1. **Add a collector** for each VM, with the same ID as its `COLLECTOR_ID`. Once one is listed, data from unlisted
   collectors is ignored. Copy the token shown for the SNMP collector: it's shown only once.
2. **Add the devices to poll** and pick the SNMP collector and its credential profile name. The credentials stay on
   the collector.
   Many devices at once: **Import from CSV** takes the collector's `devices.csv` as it is. The pencil on a row opens
   its edit form right there.
3. On the SNMP collector VM, set `MONICOMM_TARGETS_URL=https://<monicomm>/api/v1/collectors/targets` in `.env` and
   `MONICOMM_TARGETS_TOKEN=<token>` in `secrets/snmp_ro.env`, then `docker compose up -d poller`. It picks up
   changes within 5 minutes; `inventory/devices.csv` stays the fallback. Without a VM, the SNMP poller can run as a
   Portainer stack next to Monicomm (see [Portainer](#portainer)).

Each collector and device shows when data last arrived.

The api also keeps a **metric history** for team dashboards in the database (30 days of raw samples, a year of
hourly roll-ups, 30 days of syslog and traps; `MONICOMM_METRICS_*_DAYS` and `MONICOMM_EVENTS_DAYS` change that). It
starts with the data that arrives after the first start; `MONICOMM_INGEST_BACKFILL=true` loads what the ingest files
already hold. Users build their own dashboards from it on **Dashboard > Dashboards**; the database also keeps those
dashboards, so back up the `db-data` volume.

**Providers** (same page): a monitoring system the devices already report to, such as Checkmk, can relay their
syslog through the syslog collector, which keeps the original device address. Add the provider and its relay
addresses here; the collector setup is in [collector/README.md](collector/README.md) (`syslog-server/relay/`).
Monicomm can also read Checkmk itself (REST API, read-only): host states and problems for the Dashboard, and links
for the Mapper and Analyzer.

**Mapper data**: the SNMP collector reads LLDP and CDP neighbors with the addresses they announce, each device's own MACs and
IP addresses, the ARP table (every 5 minutes) and the MAC address
table (every 15 minutes), all read-only, with no login to the devices. A device's role on **Data sources** (switch,
router, firewall, server, vm, access point) sets its icon on the map. A link that stops being reported stays on the
map as "not seen"; after `MONICOMM_MAPPER_UNSEEN_ALERT_HOURS` (24) the Mapper asks a technician to **Keep** or
**Remove** it. The remembered links are in `mapper_links.json` in the config volume. Where technicians move devices on the
map is saved on the server (`mapper_positions.json`), so everyone sees the same layout; **Reset layout** clears it for
everyone, and viewers can't move devices. Devices with no link are listed above the map under **not connected**, each
with why (for example "a switch with no LLDP neighbors", "its MAC is on a port with 12 MACs") and what to do, with the
links that point to devices missing from the inventory. That poller runs as its own small stack (`collector/provider/README.md`, and
[Portainer](#portainer)); the provider's on/off switch here decides whether its data counts.

### 7. MCP (optional)

On **Admin > MCP**:

- **MCP servers for Chat AI**: add a server inside the closed network, **Test connection**, **Refresh tools**, then
  turn on the tools Chat AI may use. Only tools the server marks read-only can be turned on.
- **Monicomm as an MCP server**: make a token for each AI client. They connect to the endpoint the panel shows
  (`/api/v1/mcp`) and get read-only tools for devices, events, incidents and the network map.

### 8. Grafana (optional)

Technicians can bring the site's existing Grafana dashboards into Monicomm. Each imported dashboard becomes a normal
team dashboard (share it, star it, show it in kiosk mode). Its panels are handled one by one:

- **Drawn by Monicomm**: a panel whose queries are about a metric Monicomm keeps itself (SNMP port load and errors,
  interface up, ping round trip, packet loss, reachability, CPU, memory, temperature, uptime) becomes a native panel.
  The query is recognized from its text (PromQL, InfluxQL, SQL, Zabbix item names). Device labels such as
  `instance`, `host` or `url` are matched to Monicomm's devices by IP, then by name, and a Grafana `$instance`/`$host`
  variable becomes the dashboard's Device drop-down. Text panels are kept as plain text.
- **Shown from Grafana**: any other panel is shown from Grafana itself, through Grafana's panel embed (`/d-solo/...`).
- **Not imported**: a panel Monicomm can't show (no panel id, a file without a dashboard uid, more than 40 panels)
  is listed under the dashboard's title with the reason.

Two ways to import, both on **Dashboard > Dashboards**:

- **Import** a JSON file exported from Grafana (Share > Export > Save to file). No connection needed.
- **From Grafana**, once an admin connected Grafana on **Admin > Data sources > Grafana**: search, tick dashboards,
  import. An imported dashboard remembers its Grafana uid: importing it again asks to update the earlier one (who sees
  it stays the same), and its **⋯ More** menu has **Update from Grafana**.

- **Ask ChatIA about Grafana data**: with the local AI model, ChatIA can find Grafana dashboards, list their panels
  and read a panel's values (Grafana runs the panel's own queries; ChatIA gets last, min, max, average and a short
  trend per series). It uses this for things Monicomm doesn't collect itself, such as VMware, servers and storage,
  and names the dashboard and panel each value came from. An admin can turn it off with **Let ChatIA read data from
  Grafana** on the Grafana connection.

To connect Grafana (admins):

1. In Grafana, make a service account with the **Viewer** role and a token for it. Monicomm only reads (GET
   `/api/search` and `/api/dashboards/uid/<uid>`, and for ChatIA Grafana's query endpoint `POST /api/ds/query`,
   which runs a panel's read queries); it never changes Grafana.
2. On **Admin > Data sources > Grafana** enter Grafana's address as the api container reaches it, and the token
   (stored encrypted with `MONICOMM_SECRET_KEY`, never shown again). **Test connection** shows Grafana's version and
   how many dashboards the token sees. The address must be inside the closed network, and the api reaches the LAN
   only with `docker-compose.directory.yml`.
3. For panels shown from Grafana, users' browsers must reach Grafana too. If they use another address (for example
   Grafana's HTTPS name behind Traefik), enter it as **Grafana address for users' browsers**. Then:
   - in `grafana.ini`, `[security] allow_embedding = true`. Users must be able to see the dashboard in Grafana: signed
     in to Grafana in the same browser (with HTTPS, `cookie_samesite = none` and `cookie_secure = true`), or Grafana's
     anonymous Viewer access for that organization;
   - in Monicomm's `.env` (or the Portainer stack variables), `MONICOMM_GRAFANA_FRAME_SRC` = that address
     (`https://grafana.corp.example`), so the web container's Content-Security-Policy lets the browser show it.
     Restart the `web` container after changing it.

   Without these the panel says which one is missing and links to the panel in Grafana; **Test connection** says it
   too. Turning off **Show panels Monicomm can't draw from Grafana** hides them on purpose.

**Trusted certificates** (Admin > Data sources): servers signed by your organization's own certificate authority
(Grafana, the AI server, SSO, LDAP) fail the certificate check until you add that CA's certificate here (PEM, or a
.crt / .cer file). It is stored in the config volume and trusted on top of the usual ones, so the check can stay on.
**Test connection** on Grafana says why a connection failed: name not found, port closed, timeout, untrusted or
wrong-name certificate, http on an https address, or a redirect (with where to).

**Slow pages**: the api logs every request over 1 second (`docker logs <api container> | grep "slow request"`), and
every response has a `Server-Timing` header (browser DevTools > Network > Timing).

## Modules

| Module | Status | Code |
|---|---|---|
| Dashboard | Built: demo or live data from the SNMP collector (port load, ping) and from providers such as Checkmk (host states and their problems); the top bar's bell shows open alerts | `api/app/modules/dashboard/`, `web/src/features/dashboard/` |
| Chat AI (ChatIA) | Built: in-browser demo, or the local model (Ollama, or an OpenAI-compatible server such as vLLM) with MCP tools (`MONICOMM_CHAT_BACKEND=api`); with login on, each user's conversations are saved; chats about one packet capture or incident, opened from Catchup or the Investigator | `api/app/modules/chat/`, `web/src/features/chat/` |
| Analyzer | Built: change impact ("what if") simulation of one change or a plan of up to 10 (interface, device or whole site down, a degraded link, links added or removed), with the single points of failure a change adds or removes; demo or live topology | `api/app/modules/analyzer/`, `web/src/features/analyzer/` |
| Incident Investigator | Built: live incident analyzer, with predicted and recommended rerouting | `api/app/modules/investigator/`, `web/src/features/investigator/` |
| Mapper | Built: demo or live links, one per cable (parallel cables and LAG members apart), from Monicomm's own LLDP and CDP poll, from the switches' MAC address and ARP tables (servers, cameras and other devices without LLDP, on their access port), or from Checkmk (LLDP / CDP in its inventory, then parents). Each link shows how it was learned and from which device. Links are remembered: one no table reports any more (a device shut down) stays as "not seen", and after 24 h asks to be kept or removed. A type icon per device (router, switch, firewall, server, VM, access point); devices you move stay where you put them | `api/app/modules/mapper/`, `web/src/features/mapper/` |
| Catchup (PCAP) | Built: upload a capture, see its hosts, conversations and timeline; ask the local AI for a summary or about the capture | `api/app/modules/pcap/`, `web/src/features/pcap/` |
| Team dashboards | Built: metric history in TimescaleDB, a read-only query API, and the Dashboard > Dashboards tab where users build dashboards (from scratch or a starter template, with device / site / vendor / type drop-downs), share them with everyone, people, AD / SSO groups or teams (Admin > Teams), move them between sites as JSON files, show them on wall screens in kiosk mode, archive the ones they don't need right now (`plans/team-dashboards/plan.md`), and import Grafana dashboards (from a JSON file or a read-only Grafana connection: panels on Monicomm's own metrics become native, the rest are embedded from Grafana) | `api/app/history/`, `api/app/db/`, `api/app/modules/dashboards/`, `web/src/features/dashboard/boards/` |
| Login and Admin (platform) | Built: local users, LDAP/AD (roles from AD groups), SSO; data sources (collectors, devices to poll with CSV import, providers, Grafana); MCP; AI connection (Ollama or OpenAI-compatible) | `api/app/core/`, `api/app/modules/admin/`, `web/src/features/{auth,admin}/` |

The collectors (syslog and SNMP servers) are separate deployments in `collector/`, each with its own README.
UI text lives in `web/src/i18n/` (English by default; the top bar's language menu switches to Hebrew). The login page is always in English.

## Develop

| Part | Folder | Dev server | Tests |
|---|---|---|---|
| API (Python, FastAPI) | `api/` | `uv run uvicorn app.main:app --reload` | `uv run pytest` |
| Web (React, TypeScript) | `web/` | `npm run dev` (proxies `/api` to port 8000) | `npm test` |

First-time setup: install [uv](https://docs.astral.sh/uv/), Node 22 and Docker. Clone the repo **outside OneDrive**
(for example `C:\Users\<you>\108\Monicomm`): OneDrive locks files and breaks git and `uv`. If `uv sync` fails with
a hardlink error, run `setx UV_LINK_MODE copy` once and open a new terminal. Then:

```powershell
git config core.hooksPath .githooks
```
```powershell
cd api; uv sync; cd ..\web; npm ci; cd ..
```
The first command turns on the required pre-push hook: every `git push` runs the tests and is cancelled if they fail.

To see the Dashboard and the Mapper without a network, set `MONICOMM_ENV=dev` and `MONICOMM_DEMO_DATA=true` in `.env`
and run the API with `uv run --env-file ../.env uvicorn app.main:app --reload`. The data is fabricated and labelled DEMO.

## Portainer

Portainer's Stacks > Web editor takes a single compose file, so
[deploy/portainer/monicomm-stack.yml](deploy/portainer/monicomm-stack.yml) is the whole stack in one file:
`docker-compose.yml` + Traefik + directory (LDAP/SSO), merged by Compose. It has no `build` (load the images first),
and the `llm` service starts with the stack.

1. Images: either `docker load -i` the image files on the host, or pull every image from your registry (step 3).
   Traefik's network must already exist. Leave **Re-pull image** off when the images were loaded by hand: Compose
   then uses them and never goes to Docker Hub. Make the image files on a connected machine with
   `MONICOMM_VERSION=v1.1.1 bash deploy/portainer/save-images.sh` (gzipped, `docker load` reads them as they are):

   | File | Holds | Carry it |
   |---|---|---|
   | `monicomm-app-images-<version>.tar.gz` (~0.15 GB) | api, web | every release |
   | `monicomm-base-images.tar.gz` (~1 GB) | database, queue | first install, and when their pins change |
   | `monicomm-llm-image.tar.gz` (~1.3 GB, `save-images.sh llm`) | Ollama | only if you run the local LLM |
2. Stacks > Add stack, name it `monicomm`, Web editor: paste `monicomm-stack.yml`.
3. Environment variables: only what is specific to your site. Everything else has a default for a site behind
   Traefik (login on, HTTPS-only cookies, UI port on 127.0.0.1), and LDAP/SSO are set on the Admin page with
   **Test connection**:

   ```
   MONICOMM_IMAGE_PREFIX=ghcr.io/amit0604/monicomm   # or your registry, e.g. nexus.example.internal:5000/monicomm
   MONICOMM_VERSION=v1.1.1
   MONICOMM_HOSTNAME=monicomm.example.internal
   POSTGRES_PASSWORD=<a long random password>
   MONICOMM_SECRET_KEY=<Fernet key, see .env.example>
   MONICOMM_INTERNAL_DOMAINS=example.internal       # LDAP/SSO servers under it count as inside the network
   ```

   **All images from your registry** (Nexus and the like, when the host can't reach Docker Hub): push the database,
   queue and AI images there once, from a machine that has them (`docker load` the tar) and can reach the registry:

   ```bash
   R=nexus.example.internal:5000
   for i in timescale/timescaledb-ha:pg16.6-ts2.17.2 redis:7.4.2-alpine ollama/ollama:0.5.7; do
     docker tag "$i" "$R/$i" && docker push "$R/$i"
   done
   ```

   and add them to the variables:

   ```
   MONICOMM_DB_IMAGE=nexus.example.internal:5000/timescale/timescaledb-ha:pg16.6-ts2.17.2
   MONICOMM_QUEUE_IMAGE=nexus.example.internal:5000/redis:7.4.2-alpine
   MONICOMM_LLM_IMAGE=nexus.example.internal:5000/ollama/ollama:0.5.7
   ```

   Portainer saves them as `stack.env`, which the api reads; any other setting from `.env.example` can be added
   the same way. Create the first admin from the api container's console: `python -m app.create_user admin`.
4. Deploy. Then load a model pack into the stack's model volume and restart `llm`:

   ```bash
   docker run --rm -i -v monicomm_llm-models:/root/.ollama --entrypoint tar ollama/ollama:0.5.7      -C /root/.ollama -xf - < monicomm-models-qwen2.5-7b.tar
   ```

   (`monicomm_` is the stack name; with images from your registry, use your `MONICOMM_LLM_IMAGE` instead of
   `ollama/ollama:0.5.7`.) Set `MONICOMM_LLM_MODEL` to the model's name.

**Syslog collector as a stack (optional).** Without a VM for the syslog server, run it next to Monicomm:
Stacks > Add stack, name it `monicomm-syslog`, Web editor: paste
[deploy/portainer/monicomm-syslog-stack.yml](deploy/portainer/monicomm-syslog-stack.yml). Deploy the `monicomm` stack
first: this one writes into its `monicomm-ingest` volume.

1. Push the collector image to your registry once, like the database image:
   `timberio/vector:0.61.0-debian` (`docker pull` it on a connected machine, then `docker save` or tag and push),
   and set `MONICOMM_SYSLOG_IMAGE=<registry>/timberio/vector:0.61.0-debian` in the stack's variables.
2. Optional variables: `SYSLOG_PORT` (default 514, on the host), `TRUSTED_RELAYS` (a provider relay, e.g. the Checkmk
   host: `192.168.108.50=<provider id>`, from Admin > Data sources > Providers), `ARCHIVE_KEEP_DAYS` (365),
   `INGEST_KEEP_DAYS` (14).
3. In the `monicomm` stack's variables set `MONICOMM_INVESTIGATOR_INGEST_DIR=/ingest` and update the stack.
4. Point the senders at the Docker host's address, port 514 (for Checkmk: `target=` in
   `/etc/rsyslog.d/60-monicomm-relay.conf`, see `collector/syslog-server/relay/README.md`).

Check: `docker logs monicomm-syslog-vector-1` shows `Listening ... 0.0.0.0:514`, and Admin > Data sources
shows syslog arriving. Change the pipeline in `collector/syslog-server/vector/`, then run
`bash deploy/portainer/make-syslog-stack.sh` (CI checks it).

**SNMP poller as a stack (optional).** For port load (interfaces, their traffic and errors), LLDP neighbors, CPU and
memory, and ping, without a VM for the SNMP server: Stacks > Add stack, name it `monicomm-snmp`, Web editor: paste
[deploy/portainer/monicomm-snmp-stack.yml](deploy/portainer/monicomm-snmp-stack.yml). Like the syslog stack, it writes
into the `monicomm` stack's `monicomm-ingest` volume.

1. Push its two images to your registry once: `telegraf:1.40.2` and `timberio/vector:0.61.0-debian` (the syslog
   stack's), and set `MONICOMM_TELEGRAF_IMAGE` and `MONICOMM_SNMP_SHIPPER_IMAGE` to them.
2. In Admin > Data sources > Collectors, add an SNMP collector (its id, e.g. `moni-snmp-01`, is the stack's
   `COLLECTOR_ID`) and copy its token. In Devices to poll, set "Polled by" to it on each device.
3. Stack variables: `SNMP_USER`, `SNMP_AUTH_PASS`, `SNMP_PRIV_PASS` (the devices' read-only SNMPv3 user;
   `SNMP_AUTH_PROTOCOL` SHA and `SNMP_PRIV_PROTOCOL` AES by default), `MONICOMM_TARGETS_TOKEN` (the token),
   `COLLECTOR_ID`. If the `monicomm` stack's web port isn't 8080 on 127.0.0.1, set
   `MONICOMM_TARGETS_URL=http://<address>:<port>/api/v1/collectors/targets`. Optional: `PING_DEVICES` (true),
   `INGEST_KEEP_DAYS` (14). Portainer shows stack variables to its admins: use the read-only SNMP user only.
   Devices with only SNMPv2c: `SNMP_VERSION=2c` and a read-only `SNMP_COMMUNITY` instead of the v3 variables.
4. As for syslog, the `monicomm` stack needs `MONICOMM_INVESTIGATOR_INGEST_DIR=/ingest`.

The devices must allow SNMP (UDP 161) and ping from the Docker host. Check: `docker logs monicomm-snmp-poller-1`
shows `poller: device list from Monicomm (N device(s))`, and Admin > Data sources shows the devices' health.
The poller checks the list every 5 minutes and restarts itself when it changed. Traps still need the SNMP server
VM (`collector/snmp-server`). Change the poller in `collector/snmp-server/telegraf/` or `vector/`, then run
`bash deploy/portainer/make-snmp-stack.sh` (CI checks it).

**Everything in one stack (optional).** [deploy/portainer/monicomm-all-stack.yml](deploy/portainer/monicomm-all-stack.yml)
is the `monicomm` stack plus both collectors and the Checkmk provider poller (services `syslog`, `syslog-retention`,
`snmp-poller`, `snmp-shipper`, `snmp-retention`, `provider`), sharing the api's `ingest-data` volume. Use it instead of the three files, with the same variables
(collector IDs: `SYSLOG_COLLECTOR_ID`, `SNMP_COLLECTOR_ID`, `PROVIDER_COLLECTOR_ID`; the provider image is built from
`collector/provider`). Until `PROVIDER_ID` and the `CHECKMK_*` variables are set, the `provider` container stops with a
message saying what is missing. Trade-off: Portainer gives the api every stack variable
(`stack.env`), so the SNMP credentials and the Checkmk secret are also in the api container's environment. Made by
`bash deploy/portainer/make-all-stack.sh` (CI checks it).

**Network address ranges.** Monicomm's three networks have fixed ranges: `monicomm-internal` 172.16.10.0/24,
`monicomm-edge` 172.16.11.0/24 and `monicomm-directory` 172.16.12.0/24. Without them, a host whose Docker has used up
172.17-31 hands out 192.168.x.x, which can clash with the site's network. If a range is taken on your host or
network, set `MONICOMM_SUBNET_INTERNAL`, `MONICOMM_SUBNET_EDGE` or `MONICOMM_SUBNET_DIRECTORY` in the stack's
variables. Docker can't change the range of an existing network: to move a running stack, stop it, remove its old
networks (`docker network rm monicomm-internal monicomm-edge <stack>_directory`), then deploy again. Volumes and
data are not affected.

Don't edit the stack file: change the compose files and run `bash deploy/portainer/make-stack.sh`. CI fails if
they differ.

**Checkmk as a data source** (optional, a second stack on the same host): when the devices are already monitored by
Checkmk, [deploy/portainer/monicomm-provider-stack.yml](deploy/portainer/monicomm-provider-stack.yml) reads its REST
API (GET only, a read-only automation user) and the Dashboard shows those hosts, their state and Checkmk's problems.
Register the provider in Admin > Data sources > Providers first and give its id as `PROVIDER_ID`; the image is built
from `collector/provider` and pushed to your registry (`collector/provider/README.md`).

## CI and CD

- **CI** (`.github/workflows/ci.yml`, every push and PR): air-gap check, API and web lint + tests, the Docker smoke
  test, and an end-to-end run of the whole app in a headless browser (`scripts/e2e.sh`; its screenshots are in the
  run's artifacts). Run it locally with `bash scripts/e2e.sh` (Docker, Node, Chrome or Edge).
- **CD** (`.github/workflows/cd.yml`): after a green CI on `main`, the images go to
  `ghcr.io/amit0604/monicomm-api` and `-web`. Tag a version to release:

  ```bash
  git tag v1.0.0 && git push origin v1.0.0
  ```

  CD builds the offline bundle and, once the owner approves, publishes it as a GitHub Release. Inside the closed
  network: `sha256sum -c monicomm-v1.0.0.sha256`, `cat monicomm-v1.0.0.tar.gz.part-* | tar -xzf -`, then
  `sudo ./monicomm-v1.0.0/install-monicomm.sh /srv/monicomm`. The bundle carries the Ollama image but no model:
  load a model pack with `load-model.sh` (setup guide, step 1).
- Only the repository owner can merge into `main`; everyone else opens pull requests.

## Before you push

```powershell
.\scripts\check.ps1
```
This runs the same checks as CI. Details in PROJECT.md section 7.

## Branches

Work on your own branch named after your GitHub username (for example `amit0604` or
`amit0604/feat-mapper-lldp`) and open a pull request to `main`.

## License

MIT. See [LICENSE](LICENSE).
