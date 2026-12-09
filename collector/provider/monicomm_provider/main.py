"""Poll a provider every POLL_SECONDS; append its states to <INGEST_DIR>/<YYYY-MM-DD>/state.jsonl.

Each poll writes every host's state plus every service that is not OK, all with one `poll_id` and
the poll's record count (`poll_count`), in one append. Monicomm reads the newest complete poll, so a
host or a problem that is gone from Checkmk is gone from Monicomm one poll later. After each
poll one `monicomm.provider_health.v1` line says whether it worked (never with the secret).

Environment (see ../.env.example): PROVIDER_ID (Admin > Data sources > Providers), COLLECTOR_ID,
CHECKMK_URL, CHECKMK_SITE, CHECKMK_USER, CHECKMK_SECRET or CHECKMK_SECRET_FILE, CHECKMK_VERIFY_TLS,
CHECKMK_CA_FILE, POLL_SECONDS, INGEST_DIR, INGEST_KEEP_DAYS.
"""

import json
import logging
import os
import re
import shutil
import signal
import sys
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from monicomm_provider.adapter import LinkRecord, ProviderAdapter, StateRecord
from monicomm_provider.checkmk import Checkmk, CheckmkError

FILE = "state.jsonl"
DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
ID = re.compile(r"^[A-Za-z0-9._-]{1,63}$")
OUTPUT_ERROR_MAX = 500
log = logging.getLogger("monicomm_provider")


def _iso(t: float) -> str:
    return datetime.fromtimestamp(t, UTC).isoformat().replace("+00:00", "Z")


def records(
    states: list[StateRecord],
    *,
    collector_id: str,
    provider_id: str,
    provider_type: str,
    now: float,
    poll_id: str,
    links: list[LinkRecord] = (),
) -> list[dict[str, Any]]:
    """One poll's lines: states then links, all with the poll's id and total count."""
    count = len(states) + len(links)
    out = []
    for s in states:
        rec: dict[str, Any] = {
            "schema": "monicomm.state.v1",
            "kind": "state",
            "collector_id": collector_id,
            "provider_id": provider_id,
            "provider_type": provider_type,
            "poll_id": poll_id,
            "poll_count": count,
            "source_ip": s.address,
            "provider_host": s.host,
            "object": s.object,
            "state": s.state,
            "since": _iso(s.since) if s.since else None,
            "output": s.output,
            "observed_at": _iso(now),
        }
        if s.object == "host":
            rec["parents"] = list(s.parents)
        out.append(rec)
    for link in links:
        out.append(
            {
                "schema": "monicomm.link.v1",
                "kind": "link",
                "collector_id": collector_id,
                "provider_id": provider_id,
                "provider_type": provider_type,
                "poll_id": poll_id,
                "poll_count": count,
                "method": link.method,
                "source_ip": link.address,
                "provider_host": link.host,
                "local_port": link.local_port or None,
                "neighbor_name": link.neighbor_name or None,
                "neighbor_ip": link.neighbor_address or None,
                "neighbor_port": link.neighbor_port or None,
                "observed_at": _iso(now),
            }
        )
    return out


def append(ingest_dir: Path, lines: list[dict[str, Any]], now: float) -> Path:
    day = ingest_dir / datetime.fromtimestamp(now, UTC).strftime("%Y-%m-%d")
    day.mkdir(parents=True, exist_ok=True)
    path = day / FILE
    data = "".join(json.dumps(r, separators=(",", ":"), ensure_ascii=False) + "\n" for r in lines)
    # One O_APPEND write per poll, so a reader sees a poll whole or (rarely) its first part only;
    # it then uses the previous complete poll (poll_count says how many lines a poll has).
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
    try:
        os.write(fd, data.encode())
    finally:
        os.close(fd)
    return path


def prune(ingest_dir: Path, keep_days: int, now: float) -> None:
    """Remove this service's file from day folders older than keep_days (other files stay)."""
    oldest = (datetime.fromtimestamp(now, UTC) - timedelta(days=keep_days)).strftime("%Y-%m-%d")
    if not ingest_dir.is_dir():
        return
    for day in ingest_dir.iterdir():
        if day.is_dir() and DAY.match(day.name) and day.name < oldest:
            (day / FILE).unlink(missing_ok=True)
            if not any(day.iterdir()):
                shutil.rmtree(day, ignore_errors=True)


def poll_once(
    adapter: ProviderAdapter, ingest_dir: Path, collector_id: str, provider_id: str, now: float
) -> int:
    """One poll: states (or the error) into the ingest directory. Returns the number of states."""
    poll_id = uuid.uuid4().hex[:12]
    base = {"collector_id": collector_id, "provider_id": provider_id, "provider_type": adapter.type}
    try:
        states = adapter.states()
    except CheckmkError as e:
        log.warning("poll failed: %s", e)
        health = {"ok": False, "error": str(e)[:OUTPUT_ERROR_MAX], "states": 0}
        append(ingest_dir, [_health(base, health, poll_id, now)], now)
        return 0
    links = adapter.links()  # never raises: an unreadable inventory only drops its links
    lines = records(states, poll_id=poll_id, now=now, links=links, **base)
    hosts = sum(1 for s in states if s.object == "host")
    inventory_error = getattr(adapter, "inventory_error", None)
    health = {
        "ok": True,
        "error": None,
        "states": len(states),
        "hosts": hosts,
        "links": len(links),
        "inventory_error": inventory_error[:OUTPUT_ERROR_MAX] if inventory_error else None,
    }
    append(ingest_dir, [*lines, _health(base, health, poll_id, now)], now)
    log.info(
        "poll %s: %d hosts, %d problems, %d links", poll_id, hosts, len(states) - hosts, len(links)
    )
    return len(states)


def _health(base: dict, health: dict, poll_id: str, now: float) -> dict[str, Any]:
    return {
        "schema": "monicomm.provider_health.v1",
        "kind": "provider_health",
        **base,
        "poll_id": poll_id,
        **health,
        "observed_at": _iso(now),
    }


def _env(name: str, default: str | None = None) -> str:
    value = os.environ.get(name, default)
    if value is None or not value.strip():
        raise SystemExit(f"{name} is not set (see .env.example)")
    return value.strip()


def _secret() -> str:
    path = os.environ.get("CHECKMK_SECRET_FILE", "").strip()
    if path:
        return Path(path).read_text(encoding="utf-8").strip()
    return _env("CHECKMK_SECRET")


def adapter_from_env() -> ProviderAdapter:
    kind = os.environ.get("PROVIDER_TYPE", "checkmk").strip()
    if kind != "checkmk":
        raise SystemExit(f"PROVIDER_TYPE={kind} is not supported (checkmk)")
    return Checkmk(
        _env("CHECKMK_URL"),
        _env("CHECKMK_SITE"),
        _env("CHECKMK_USER"),
        _secret(),
        verify_tls=os.environ.get("CHECKMK_VERIFY_TLS", "true").strip().lower() != "false",
        ca_file=os.environ.get("CHECKMK_CA_FILE", "").strip() or None,
        inventory=os.environ.get("CHECKMK_INVENTORY", "true").strip().lower() != "false",
    )


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    provider_id = _env("PROVIDER_ID")
    collector_id = _env("COLLECTOR_ID", "moni-provider-01")
    for name, value in (("PROVIDER_ID", provider_id), ("COLLECTOR_ID", collector_id)):
        if not ID.match(value):
            raise SystemExit(f"{name} may only hold letters, digits, '.', '_' and '-'")
    interval = max(30, int(_env("POLL_SECONDS", "60")))
    keep = max(1, int(_env("INGEST_KEEP_DAYS", "14")))
    ingest = Path(_env("INGEST_DIR", "/ingest"))
    adapter = adapter_from_env()

    health = adapter.check()
    if health.ok:
        log.info("connected: %s %s, %s hosts", adapter.type, health.version or "?", health.hosts)
    else:
        log.warning("first check failed (will keep trying): %s", health.error)

    stop = False

    def _stop(*_: object) -> None:
        nonlocal stop
        stop = True

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    while not stop:
        started = time.time()
        poll_once(adapter, ingest, collector_id, provider_id, started)
        prune(ingest, keep, started)
        while not stop and time.time() - started < interval:
            time.sleep(1)


if __name__ == "__main__":
    sys.exit(main())
