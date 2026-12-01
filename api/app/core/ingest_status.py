"""When each collector and each device was last heard from, from the ingest files (read-only).

Reads the tail of today's and yesterday's syslog / trap / snmp_metric files, the same files the
Investigator and the live sources read. Counts every collector_id, registered or not, so the Admin
page can show unregistered collectors that are sending.
"""

import json
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from app.core import live_snmp

FILES = ("syslog.jsonl", "trap.jsonl", "snmp_metric.jsonl")
CACHE_S = 15.0


@dataclass
class Seen:
    last: datetime
    events: int = 0
    kinds: set[str] = field(default_factory=set)


@dataclass
class Status:
    collectors: dict[str, Seen]
    devices: dict[str, Seen]  # by source IP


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
    return status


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
