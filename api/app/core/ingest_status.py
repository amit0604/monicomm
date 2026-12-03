"""When each collector and each device was last heard from, from the ingest files (read-only).

Reads the tail of today's and yesterday's syslog / trap / snmp_metric files, the same files the
Investigator and the live sources read. Counts every collector_id, registered or not, so the Admin
page can show unregistered collectors that are sending. Records a provider relayed (`provider_id`)
are also counted per provider and per host, so the Admin page can show a provider's health and the
hosts the identity rule couldn't match.
"""

import json
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from app.core import live_snmp

FILES = ("syslog.jsonl", "trap.jsonl", "snmp_metric.jsonl")
CACHE_S = 15.0
MAX_HOSTS_PER_PROVIDER = 1000


@dataclass
class Seen:
    last: datetime
    events: int = 0
    kinds: set[str] = field(default_factory=set)


@dataclass
class RelayedHost(Seen):
    hostname: str = ""  # the host name in the last relayed message, for the identity rule


@dataclass
class Status:
    collectors: dict[str, Seen]
    devices: dict[str, Seen]  # by source IP
    providers: dict[str, Seen] = field(default_factory=dict)  # records a provider relayed
    relayed_hosts: dict[str, dict[str, RelayedHost]] = field(default_factory=dict)  # provider -> IP


_cache: dict[str, tuple[float, Status]] = {}


def _time(rec: dict) -> float | None:
    t = live_snmp.polled_at(rec)
    if t is None and isinstance(rec.get("received_at"), str):
        try:
            t = live_snmp._iso(rec["received_at"])
        except ValueError:
            return None
    return t


def _note(seen: dict[str, Seen], key: str, t: float, kind: str) -> None:
    when = datetime.fromtimestamp(t, UTC)
    entry = seen.get(key)
    if entry is None:
        seen[key] = entry = Seen(last=when)
    entry.last = max(entry.last, when)
    entry.events += 1
    entry.kinds.add(kind)


def build(files: dict[str, list[str]]) -> Status:
    """`files`: file name -> its lines. Bad lines are skipped."""
    status = Status(collectors={}, devices={})
    for name, lines in files.items():
        kind = name.removesuffix(".jsonl")
        for line in lines:
            try:
                rec = json.loads(line)
            except (ValueError, RecursionError):
                continue
            if not isinstance(rec, dict) or (t := _time(rec)) is None:
                continue
            if isinstance(cid := rec.get("collector_id"), str) and cid:
                _note(status.collectors, cid, t, kind)
            if isinstance(ip := rec.get("source_ip"), str) and ip:
                _note(status.devices, ip, t, kind)
            if isinstance(pid := rec.get("provider_id"), str) and pid:
                _note(status.providers, pid, t, kind)
                if isinstance(ip, str) and ip:
                    _note_host(status.relayed_hosts.setdefault(pid, {}), ip, t, kind, rec)
    return status


def _note_host(hosts: dict[str, RelayedHost], ip: str, t: float, kind: str, rec: dict) -> None:
    if ip not in hosts and len(hosts) >= MAX_HOSTS_PER_PROVIDER:
        return
    when = datetime.fromtimestamp(t, UTC)
    entry = hosts.get(ip)
    if entry is None:
        hosts[ip] = entry = RelayedHost(last=when)
    entry.events += 1
    entry.kinds.add(kind)
    if when >= entry.last:
        entry.last = when
        syslog = rec.get("syslog")
        name = syslog.get("hostname") if isinstance(syslog, dict) else None
        if isinstance(name, str) and name.strip():
            entry.hostname = name.strip()[:253]


def snapshot(ingest_dir: str | Path) -> Status:
    key = str(ingest_dir)
    hit = _cache.get(key)
    if hit is not None and time.monotonic() - hit[0] < CACHE_S:
        return hit[1]
    try:
        status = build({f: live_snmp.read_lines(key, f) for f in FILES})
    except OSError:
        status = Status(collectors={}, devices={})
    _cache[key] = (time.monotonic(), status)
    return status
