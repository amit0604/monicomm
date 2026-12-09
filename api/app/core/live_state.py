"""Host and service states from monitoring systems (Checkmk) via the provider poller (read-only).

The poller (collector/provider/) appends `monicomm.state.v1` records to <ingest>/<day>/state.jsonl:
every host plus every service that is not OK, one `poll_id` per poll and `poll_count` records in it.
Here the newest complete poll of each provider is the current picture, so a problem that cleared
in Checkmk is gone one poll later. Contract: collector/README.md; plan: plans/third-party-providers.

Only records of a provider registered and turned on in Admin > Data sources > Providers count:
that switch is how an admin turns a source on or off. A provider that stopped polling for
STALE_S is ignored (its states are no longer current).
"""

import json
import time
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.core import inventory, live_snmp
from app.core.snmp_names import short_name

FILE = "state.jsonl"
STALE_S = 600
SCHEMAS = ("monicomm.state.v1", "monicomm.link.v1")
LINK_METHODS = ("lldp", "cdp", "parent")
CACHE_S = 10.0
HOST_STATES = {"up", "down", "unreachable"}
SERVICE_STATES = {"warning", "critical", "unknown"}

_clock = time.time


@dataclass(frozen=True)
class Problem:
    object: str  # the service, e.g. "Interface Gi1/0/2"
    state: str  # warning / critical / unknown
    since: datetime | None
    output: str


@dataclass(frozen=True)
class ProviderLink:
    """A link the provider reports from this host's side (monicomm.link.v1).

    lldp / cdp: a neighbor row from the provider's inventory, with ports when it has them.
    parent: the provider's parent host, no ports (a coarse link)."""

    method: str
    local_port: str
    neighbor_name: str
    neighbor_ip: str  # the neighbor's address, or the provider's address for that host name
    neighbor_port: str


@dataclass
class HostState:
    provider_id: str
    provider_type: str
    host: str  # the provider's name for the host
    ip: str
    state: str  # up / down / unreachable
    since: datetime | None
    output: str
    observed_at: datetime
    parents: list[str] = field(default_factory=list)
    problems: list[Problem] = field(default_factory=list)
    links: list[ProviderLink] = field(default_factory=list)


def _ts(value: Any) -> datetime | None:
    t = live_snmp.polled_at({"timestamp": value}) if value else None
    return datetime.fromtimestamp(t, UTC) if t is not None else None


def _str(value: Any, limit: int = 1000) -> str:
    return value.strip()[:limit] if isinstance(value, str) else ""


def enabled_providers() -> frozenset[str]:
    try:
        return frozenset(p.id for p in inventory.providers.load() if p.enabled)
    except Exception:  # a damaged file must not open the gate
        return frozenset()


def build(
    lines: Iterable[str], allowed: frozenset[str], now: float | None = None
) -> dict[str, HostState]:
    """Host states by IP from the newest complete poll of each allowed provider."""
    now = _clock() if now is None else now
    polls: dict[str, dict[str, list[dict]]] = {}  # provider -> poll_id -> records, in file order
    for line in lines:
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if not isinstance(rec, dict) or rec.get("schema") not in SCHEMAS:
            continue
        provider = rec.get("provider_id")
        if provider not in allowed or not isinstance(rec.get("poll_id"), str):
            continue
        polls.setdefault(provider, {}).setdefault(rec["poll_id"], []).append(rec)

    hosts: dict[str, HostState] = {}
    for provider, by_poll in sorted(polls.items()):
        complete = [
            recs for recs in by_poll.values() if len(recs) == _count(recs[0]) and _count(recs[0])
        ]
        if not complete:
            continue
        newest = complete[-1]  # dicts keep file order: the last complete poll written
        observed = _ts(newest[0].get("observed_at"))
        if observed is None or now - observed.timestamp() > STALE_S:
            continue
        names: dict[str, HostState] = {}
        for r in newest:
            if (
                r.get("schema") == "monicomm.state.v1"
                and r.get("object") == "host"
                and r.get("state") in HOST_STATES
            ):
                ip, host = _str(r.get("source_ip"), 64), _str(r.get("provider_host"), 253)
                if not ip or not host or ip in hosts:
                    continue  # a host without an address can't be matched (yet)
                parents = r.get("parents") if isinstance(r.get("parents"), list) else []
                names[host] = hosts[ip] = HostState(
                    provider_id=provider,
                    provider_type=_str(r.get("provider_type"), 40) or "checkmk",
                    host=host,
                    ip=ip,
                    state=r["state"],
                    since=_ts(r.get("since")),
                    output=_str(r.get("output")),
                    observed_at=observed,
                    parents=[_str(p, 253) for p in parents if _str(p, 253)],
                )
        by_short = {short_name(n): h.ip for n, h in names.items()}
        for r in newest:
            h = names.get(_str(r.get("provider_host"), 253))
            if h and r.get("schema") == "monicomm.link.v1" and r.get("method") in LINK_METHODS:
                name = _str(r.get("neighbor_name"), 253)
                ip = _str(r.get("neighbor_ip"), 64) or by_short.get(short_name(name), "")
                if name or ip:
                    h.links.append(
                        ProviderLink(
                            method=r["method"],
                            local_port=_str(r.get("local_port"), 120),
                            neighbor_name=name,
                            neighbor_ip=ip,
                            neighbor_port=_str(r.get("neighbor_port"), 120),
                        )
                    )
                continue
            if (
                h
                and r.get("schema") == "monicomm.state.v1"
                and r.get("object") != "host"
                and r.get("state") in SERVICE_STATES
            ):
                h.problems.append(
                    Problem(
                        object=_str(r.get("object"), 200),
                        state=r["state"],
                        since=_ts(r.get("since")),
                        output=_str(r.get("output")),
                    )
                )
    return hosts


def _count(rec: dict) -> int:
    n = rec.get("poll_count")
    return n if isinstance(n, int) and not isinstance(n, bool) and n > 0 else 0


_cache: dict[str, tuple[float, dict[str, HostState]]] = {}


def snapshot(ingest_dir: str | Path) -> dict[str, HostState]:
    """Current provider host states by IP, re-read at most every CACHE_S seconds. Never raises."""
    key = str(ingest_dir)
    hit = _cache.get(key)
    if hit is not None and time.monotonic() - hit[0] < CACHE_S:
        return hit[1]
    allowed = enabled_providers()
    try:
        hosts = build(live_snmp.read_lines(key, FILE), allowed) if allowed else {}
    except OSError:
        hosts = {}
    _cache[key] = (time.monotonic(), hosts)
    return hosts


def clear_cache() -> None:
    _cache.clear()
