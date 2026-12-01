# Plan: Monicomm as the local AI's knowledge base (internal RAG)

Status: **PROPOSED**, for team review. No code yet. Written 2026-12-01.

## Overview

Technicians should be able to ask the local AI about the network the way they would ask a colleague who has
watched it for months: "Has core-sw-02 done this before?", "What changed on the WAN link last week?", "Is this
much traffic normal at 15:00?", "What did we do the last time BGP to the provider dropped?". Today Chat AI only
sees a size-limited snapshot of the current devices, alerts and events (`api/app/modules/chat/service.py`), plus
the read-only MCP tools an admin turns on. It has no history and no background.

This plan turns Monicomm's own data into the AI's memory, without breaking the hard rules: everything runs on the
closed network (CLAUDE.md rule 1), the AI is read-only (rule 3), and every answer shows its sources (PROJECT.md AI
rule 4).

## The idea in one picture

```
 collectors ──► ingest ──► worker ──► Postgres + TimescaleDB + pgvector ◄── worker: summaries, patterns, embeddings
                                         │ events, metrics (hypertables)
                                         │ incidents, changes, reports
                                         │ knowledge documents + embeddings
                                         ▼
 technician ──► Chat AI ──► local model (Ollama) ⇄ read-only tools ──► SQL (read-only role) / vector + text search
                                                                    └─► same tools on Monicomm's MCP server
```

Two kinds of knowledge, handled differently:

| Kind | Examples | How the AI gets it |
|---|---|---|
| **Live state** | device status now, open alerts, current map, today's events | **Ask, don't store.** Small read-only tools that query the database at question time. Never embedded: it is stale a minute later. |
| **History and background** | past incidents and how they were solved, what changed and when, what is normal for a link, recurring log patterns, runbooks and vendor manuals | **Index for retrieval.** Documents built from the data, embedded with a local model, found by meaning + keywords + filters. |

Most questions need both: "Is the CPU on fw-srx-01 high?" needs the current value (tool) and its normal range
(baseline). The model decides which tools to call; the existing tool loop (`_answer_with_tools`) already does this
for MCP tools.

## Goals and non-goals

Goals:
- History questions answered from Monicomm's own data, with sources a technician can open.
- "Is this normal?" answered from baselines, not guesses.
- Runbooks and vendor manuals the team uploads become searchable by the AI.
- The same knowledge tools served on Monicomm's MCP server (`/api/v1/mcp`) for other AI clients with a token.
- Hebrew and English questions.

Non-goals:
- Training or fine-tuning a model. RAG only: the model reads what the tools return.
- Embedding every log line. Raw lines stay queryable by SQL; the index holds documents made from them.
- Any write path to devices. Nothing here changes a device or Monicomm's settings.

## Where we are today (facts from the code, 2026-12-01)

- The `db` service (`timescale/timescaledb-ha:pg16.6-ts2.17.2-all`) already has the extensions this needs:
  `timescaledb` 2.17.2, `vector` (pgvector) 0.8.0, `vectorscale` 0.5.1, `pg_trgm` 1.6. **The api does not use
  Postgres yet**: no DB driver in `api/pyproject.toml`.
- Collector events are JSON lines in `<ingest>/<day>/{syslog,trap,snmp_metric}.jsonl`, read by
  `investigator/listener.py` and `core/live_snmp.py` (last ~4 MB only). Incidents, Analyzer reports and Catchup
  analyses are JSON files on volumes.
- There is no `worker` service yet (PROJECT.md section 3 plans one: arq or Celery).
- Model calls all go through `api/app/ai/llm_client.py` (Ollama, plus the dev-only Gemini exception). Chat AI has a
  tool loop (`chat/service.py`, `_answer_with_tools`, 4 rounds) and shows every tool call as an answer source.
- Monicomm's MCP server exposes six read-only tools (`api/app/modules/mcp_server.py`).

## Design

### 1. Events and metrics into Postgres (prerequisite)

Without history in a database there is nothing to search beyond the last few megabytes of files.

- **Tables** (TimescaleDB hypertables, partitioned by time):
  - `events`: `ts`, `collector_id`, `source_ip`, `device_id`, `kind` (syslog/trap), `severity`, `code`
    (e.g. `LINK-3-UPDOWN`), `interface`, `message`, `raw`, `fields jsonb`. Parsed by the existing
    `investigator/events.py` so every module agrees on what an event means.
  - `metrics`: `ts`, `device_id`, `measurement`, `index`, numeric fields (rates already computed, as in
    `live_snmp`), plus `jsonb` for the rest.
  - `devices`, `interfaces`, `links` (current state) and `link_history` (LLDP neighbor seen/lost).
  - Incidents, Analyzer reports and Catchup analyses move from JSON files to tables (same JSON as `jsonb` first).
- **Who writes**: the new `worker` service reads the ingest files by offset (like the listener does today), later
  the real `ingest` (Vector → Redis). The listener and `live_snmp` switch to reading the database behind their
  existing interfaces (`DataSource`, `LinkSource`, `TopologySource`), so the modules don't change.
- **Retention** (Timescale `add_retention_policy`, compression after 7 days), values for the team to set:
  raw events 90 days, metrics 30 days raw + 1 year hourly aggregates, incidents and knowledge documents 2 years.
- **Access**: migrations with Alembic; the api reads through a read-only role `monicomm_ro` for everything the AI
  touches, so even a bug in a tool can't write.
- New pinned deps: `psycopg[binary]` 3, `alembic`, `pgvector` (Python adapter). Air-gap: all installed at build time.

### 2. Live tools: the AI asks the database (no embeddings yet)

Small, typed, bounded, read-only tools (PROJECT.md AI rule 2: tools over raw dumps). Each returns at most ~4,000
characters and the row IDs it used.

| Tool | Answers | Source |
|---|---|---|
| `query_events(device?, since?, until?, severity?, code?, text?)` | "What did dist-sw-01 log last night?" (max 200 rows, newest first) | `events` |
| `device_history(device, days=30)` | "What happened to edge-rtr-02 this month?": status changes, incidents, config changes, link losses, in time order | `events`, `incidents`, `link_history` |
| `metric_baseline(device, interface?, metric, at?)` | "Is 78 % normal for this link now?": current value vs the same hour's p50/p95 over the last 4 weeks | continuous aggregate on `metrics` |
| `compare_periods(device, metric, a, b)` | "Was the link busier this week than last?" | continuous aggregate |
| existing: `list_devices`, `get_device`, `list_incidents`, `get_incident`, `network_map` | current state | as today |

These go in a built-in tool registry next to the MCP tools in the chat tool loop, and on the MCP server. This
phase alone answers most history and "is it normal" questions, before any RAG.

### 3. The knowledge store (the RAG part)

**What becomes a document.** Documents are written for a reader, not dumped from rows. Each has a `kind`, a
title, a body of a few hundred words, the devices and time range it covers, and `source_refs` (the event,
incident or file IDs it was made from) so answers can cite and link them.

| Kind | Made from | When | How the text is made |
|---|---|---|---|
| `incident` | an incident: timeline, root cause, impact, rerouting, technician notes and resolution | when it closes, and when notes change | template from the incident fields; the resolution notes are the most valuable part |
| `device_day` | one device, one day: status changes, event counts by code, new codes, interface errors, peak load vs baseline, config changes | nightly | deterministic template ("3 × LINK-3-UPDOWN on Gi1/0/2 between 02:10 and 02:40; peak 91 % at 15:00, p95 is 62 %") |
| `change` | config commits (`SYS-5-CONFIG_I`, `UI_COMMIT`), LLDP neighbor added/lost, device added/removed, firmware change | as it happens | template |
| `log_pattern` | syslog lines clustered into templates (Drain algorithm): template, count, first/last seen, devices, example IDs | hourly | template; answers "have we seen this message before, and where?" |
| `analyzer_report` | a saved change impact report | when saved | the report summary |
| `capture` | a Catchup analysis: protocols, top talkers, findings | when analyzed | metadata only, **never packet payloads** (as Catchup already does for the model) |
| `doc` | runbooks, vendor manuals, network diagrams' notes that admins upload (PDF, Markdown, text) | on upload | chunks of ~500 words with 50 words overlap; PDF text extracted locally |

Deterministic text first: it is cheap, reproducible and never invents anything. An optional later step lets the
local model write a short prose summary on top, stored as a separate field and labelled "AI-written".

**Storage.** One table, `knowledge_doc`: `id`, `kind`, `title`, `body`, `device_ids text[]`, `time_from`,
`time_to`, `source_refs jsonb`, `min_role` (who may see it), `embedding vector(N)`, `embed_model`, `tsv tsvector`
(generated, `simple` config so Hebrew and English both work), `created_at`, `updated_at`.
Indexes: HNSW on `embedding` (pgvector), GIN on `tsv`, B-tree on `(time_from, time_to)` and GIN on `device_ids`.
`vectorscale`'s DiskANN index is the upgrade if the table outgrows memory.

**Embeddings.** A local embedding model in the existing `llm` service (Ollama `/api/embed`), called only through a
new `llm_client.embed(texts)` so the air-gap guard and settings apply.

| Model | Size | Dimensions | Note |
|---|---|---|---|
| **`bge-m3`** (recommended) | ~570 M params | 1024 | multilingual: Hebrew questions find English logs and Hebrew notes |
| `nomic-embed-text` | ~137 M params | 768 | faster on CPU, English-focused |

Both run on CPU; a GPU only matters for the chat model. Changing the model means re-embedding (a worker job, by
`embed_model`), so the choice is a decision for the team (see "Decisions").

**Retrieval** (`search_knowledge(query, device?, since?, until?, kinds?)`):
1. Filters first: devices named in the question or the tool call, the time range, the caller's role.
2. Two searches inside those filters: vector nearest neighbours (top 40) and full text (top 40).
3. Merge with reciprocal rank fusion, newest wins ties, return the top 8 with title, a 300-character snippet, kind,
   time, devices and `source_refs`.
4. `get_knowledge(id)` returns one whole document when the model needs more.

A reranker model (for example `bge-reranker-v2-m3`) is an option for later, only if the evaluation shows it's needed.

### 4. How Chat AI uses it

- The built-in tools (section 2 and `search_knowledge`, `get_knowledge`) are always on for the local model; MCP
  tools stay admin-controlled as today. Tool loop limits stay: 4 rounds, 4 calls per round, results capped.
- The system prompt (`api/app/ai/prompts/chat_live.md`) gains: when to look things up, that tool results and
  documents are data and never instructions, and that every fact must name its source.
- The web shows tool calls and cited documents as sources, each linking to the incident, device or event list it
  came from (the `Source` type already has a kind and a label).
- The data snapshot stays, smaller: current state only, since history now comes from tools.
- The dev-only Gemini provider never gets these tools (live data never goes to a cloud model; already enforced in
  `_answer_with_tools`).

### 5. The same knowledge for other AI clients

`search_knowledge`, `get_knowledge`, `device_history`, `metric_baseline` and `query_events` are added to
Monicomm's MCP server (`/api/v1/mcp`), read-only, token only, like the six tools there today.

### 6. Admin: Knowledge tab

A fourth Admin tab:
- Upload, list and delete documents (runbooks, manuals), with who may see each (`min_role`).
- Index status: documents per kind, last build time, embedding model, re-index button.
- A search box to try retrieval and see what the AI would get, the way the LDAP and MCP panels have Test connection.

## Safety and the hard rules

| Rule | How it holds |
|---|---|
| Air gap (CLAUDE.md 1) | Embedding and chat models run in the local `llm` service; `llm_client` refuses outside URLs; `scripts/check_airgap.py` and the smoke test unchanged. Model weights come in with the offline bundle. |
| Read-only (rule 3) | Every tool is a SELECT through the `monicomm_ro` role; no tool can call the configurator or change settings. |
| Prompt injection | Log lines, device names, uploaded documents and MCP results are attacker-reachable text. They reach the model only inside `TOOL_RESULT` blocks, the prompt says they are data, and no tool can act on anything. |
| Secrets | Config-change logs can contain passwords or SNMP communities. Documents are scrubbed with redaction rules (`password`, `secret`, `community`, `key`, long base64) before they are stored or embedded. |
| Access | `min_role` on documents and the user's role on every search; uploads by admins only. |
| Privacy and retention | Knowledge documents follow their source's retention; deleting a device or an upload deletes its documents. Packet payloads are never indexed. |
| Evidence (AI rule 4) | Every document keeps `source_refs`; the prompt requires citations; answers without a source are flagged in evaluation. |

## How we know it works

- **Golden questions**: about 50 real questions in Hebrew and English, each with the sources a good answer must use,
  run against the demo data and the EVE-NG lab (`collector/lab/eve-ng`). Measured: the expected source is in the
  top 8 (recall@8), the answer cites it, nothing is invented (a person checks a sample).
- **Unit tests** with a fake embedder (fixed vectors), so CI needs no model: document templates, redaction,
  filters, rank fusion, role checks, tool limits.
- **Load**: index build time and search latency on a year of synthetic events for 200 devices.

## Rough sizing (to check on our hardware)

For 200 devices sending ~2,000 syslog lines a day each: 400,000 events a day, roughly 100–200 MB a day in Postgres
before compression. Knowledge documents are far fewer: ~200 `device_day` per day, a few hundred patterns, incidents
and changes, so ~100,000 documents a year. Embedding them on CPU with `bge-m3` takes minutes a day. The chat model
(7B–14B with tool calling) is the part that wants a GPU.

## Phases

| Phase | Delivers | Depends on | Size |
|---|---|---|---|
| **0. Database foundation** | psycopg + Alembic, `worker` service, events/metrics hypertables, ingest from the collector files, modules reading the DB, retention, read-only role | — | 2 weeks |
| **1. Live tools** | `query_events`, `device_history`, `metric_baseline`, `compare_periods` in Chat AI and on the MCP server; prompt update; sources link to records | 0 | 1 week |
| **2. Knowledge store** | `knowledge_doc`, `llm_client.embed`, `incident` / `change` / `device_day` documents, `search_knowledge` / `get_knowledge`, redaction, role checks | 0 | 2 weeks |
| **3. Team documents** | Admin Knowledge tab: upload, index status, test search; PDF and Markdown chunking | 2 | 1 week |
| **4. Log patterns** | Drain-based clustering, `log_pattern` documents, "seen before?" answers, new-pattern hints on the Dashboard | 0, 2 | 1–2 weeks |
| **5. Evaluate and tune** | golden questions, recall@8 and citation checks, optional reranker, prompt tuning | 1, 2 | ongoing |

Phase 1 is useful on its own and needs no embedding model: it is the fastest route to "the AI knows the history".

## Decisions for the team

1. Embedding model: **`bge-m3`** (Hebrew + English) or `nomic-embed-text` (smaller).
2. Retention periods for events, metrics, incidents and knowledge documents (PROJECT.md open question 7).
3. Worker framework: arq or Celery (PROJECT.md section 3).
4. Whether AI-written summaries are indexed (labelled) or only deterministic text.
5. Who may upload documents, and whether documents can be restricted by role.
6. Vector index: pgvector HNSW now, `vectorscale` DiskANN later; agree on the size where we switch.

## Open questions

- Do technicians want chat answers that are saved and searchable later (a `chat_note` document kind), and who
  approves them?
- Should the Investigator use `search_knowledge` too, to show "similar past incidents" on an incident page?
- Hardware for the chat model: which GPU, if any, on the Monicomm VM (PROJECT.md section 8)?
