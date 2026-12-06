# Monicomm

AI-assisted network communication monitoring for air-gapped networks.
Read **[PROJECT.md](PROJECT.md)** first: scope, architecture, UI rules and how we work.
For diagrams of how the app is built and which parts talk to each other, open
**[docs/architecture.html](docs/architecture.html)** in a browser.

![Dashboard](docs/screenshots/dashboard.png)

## Screenshots

| | |
|---|---|
| **Mapper**: devices and links, colored by medium, status as line style + text ![Mapper](docs/screenshots/mapper.png) | **Incident Investigator**: incidents from abnormal collector events ![Incident Investigator](docs/screenshots/investigator.png) |
| **Analyzer**: "what if" change impact simulation ![Analyzer](docs/screenshots/analyzer.png) | **Chat AI**: questions about the network, with sources ![Chat AI](docs/screenshots/chat-ai.png) |
| **Catchup**: packet capture investigation ![Catchup](docs/screenshots/catchup.png) | **Dark theme** ![Dashboard, dark theme](docs/screenshots/dashboard-dark.png) |
| **Admin > Data sources**: collectors and the devices they poll ![Admin data sources](docs/screenshots/admin-data-sources.png) | **Admin > MCP**: tools for Chat AI and Monicomm's own MCP server ![Admin MCP](docs/screenshots/admin-mcp.png) |
| **Admin > Access and AI**: model, users, LDAP and SSO ![Admin access](docs/screenshots/admin-access.png) | **Login** (Hebrew) ![Login](docs/screenshots/login.png) |

The screenshots use demo data (every device name starts with `DEMO-`).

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
- Images: build them on a connected build machine (`docker compose build`), carry them in with `docker save` /
  `docker load` or push them to your internal registry (PROJECT.md section 5).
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
| `docker-compose.directory.yml` | When the api must reach the LAN: LDAP / Active Directory, the SSO identity provider or MCP servers |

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
- **SSO (OpenID Connect)**: issuer, client ID and secret; register the callback address the panel shows at your
  identity provider (AD FS, Keycloak). SAML isn't supported. The role comes from the token's groups claim, or,
  with **Take roles from LDAP / AD groups** (`MONICOMM_SSO_ROLES_FROM_LDAP=true`), from the user's AD groups
  through the LDAP settings above: the same admin and technician groups for both sign-ins, with nothing to set up
  in the identity provider. The user is found by the token's user name (`preferred_username`; `user@domain` is cut
  at the `@`); when the directory can't answer or doesn't know the user, the token's groups apply.
- **Chat AI connection**: the local model (`MONICOMM_LLM_MODEL`, default `qwen2.5:7b`); **Test connection** asks it
  one question.

### 6. Connect the collectors

On **Admin > Data sources**:

1. **Add a collector** for each VM, with the same ID as its `COLLECTOR_ID`. Once one is listed, data from unlisted
   collectors is ignored. Copy the token shown for the SNMP collector: it's shown only once.
2. **Add the devices to poll** and pick the SNMP collector and its credential profile name. The credentials stay on
   the collector.
3. On the SNMP collector VM, set `MONICOMM_TARGETS_URL=https://<monicomm>/api/v1/collectors/targets` in `.env` and
   `MONICOMM_TARGETS_TOKEN=<token>` in `secrets/snmp_ro.env`, then `docker compose up -d poller`. It picks up
   changes within 5 minutes; `inventory/devices.csv` stays the fallback.

Each collector and device shows when data last arrived.

### 7. MCP (optional)

On **Admin > MCP**:

- **MCP servers for Chat AI**: add a server inside the closed network, **Test connection**, **Refresh tools**, then
  turn on the tools Chat AI may use. Only tools the server marks read-only can be turned on.
- **Monicomm as an MCP server**: make a token for each AI client. They connect to the endpoint the panel shows
  (`/api/v1/mcp`) and get read-only tools for devices, events, incidents and the network map.

## Modules

| Module | Status | Code |
|---|---|---|
| Dashboard | Built: demo or live data from the SNMP collector | `api/app/modules/dashboard/`, `web/src/features/dashboard/` |
| Chat AI (ChatIAF) | Built: in-browser demo, or the local model with MCP tools (`MONICOMM_CHAT_BACKEND=api`) | `api/app/modules/chat/`, `web/src/features/chat/` |
| Analyzer | Built: change impact ("what if") simulation, demo or live topology | `api/app/modules/analyzer/`, `web/src/features/analyzer/` |
| Incident Investigator | Built: live incident analyzer, with predicted and recommended rerouting | `api/app/modules/investigator/`, `web/src/features/investigator/` |
| Mapper | Built: demo or live LLDP links | `api/app/modules/mapper/`, `web/src/features/mapper/` |
| Catchup (PCAP) | Built | `api/app/modules/pcap/`, `web/src/features/pcap/` |
| Login and Admin (platform) | Built: local users, LDAP/AD, SSO; data sources; MCP | `api/app/core/`, `api/app/modules/admin/`, `web/src/features/{auth,admin}/` |

The collectors (syslog and SNMP servers) are separate deployments in `collector/`, each with its own README.
UI text lives in `web/src/i18n/` (English by default; the top bar switches to Hebrew).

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

1. Images: either `docker load -i monicomm-images-v1.1.1.tar` on the host (or the `.tar.gz` from the bundle), or
   pull every image from your registry (step 3). Traefik's network must already exist. Leave **Re-pull image** off
   when the images were loaded by hand: Compose then uses them and never goes to Docker Hub.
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
   for i in timescale/timescaledb-ha:pg16.6-ts2.17.2-all redis:7.4.2-alpine ollama/ollama:0.5.7; do
     docker tag "$i" "$R/$i" && docker push "$R/$i"
   done
   ```

   and add them to the variables:

   ```
   MONICOMM_DB_IMAGE=nexus.example.internal:5000/timescale/timescaledb-ha:pg16.6-ts2.17.2-all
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

Don't edit the stack file: change the compose files and run `bash deploy/portainer/make-stack.sh`. CI fails if
they differ.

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
