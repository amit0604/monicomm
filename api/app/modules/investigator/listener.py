"""Tail the dev-ingest JSONL tree and feed the correlator.

Reads <ingest_dir>/<YYYY-MM-DD>/{syslog,trap,snmp_metric}.jsonl by byte offset; offsets are kept in
<data_dir>/offsets.json so a restart does not re-feed lines. Never logs event contents.
"""

import asyncio
import json
import logging
from datetime import UTC, datetime
from pathlib import Path

from app.core import inventory

from .events import parse_event
from .store import IncidentStore, user_edits, write_json, write_lock

log = logging.getLogger(__name__)

FILES = ("snmp_metric.jsonl", "syslog.jsonl", "trap.jsonl")  # topology first
USER_FIELDS = (
    "notes",
    "resolution",
    "analysis",
)  # owned by the technician (PATCH), not the correlator
MAX_READ = 8 * 1024 * 1024  # bytes per file per poll, so a big backlog can't block the API


class Listener:
    def __init__(
        self, ingest_dir, data_dir, correlator, store: IncidentStore, poll_s=5.0, backfill=False
    ):
        self.ingest_dir = Path(ingest_dir)
        self.offsets_path = Path(data_dir) / "offsets.json"
        self.correlator = correlator
        self.store = store
        self.poll_s = poll_s
        self.backfill = backfill  # False: on the very first start, skip what is already on disk
        self.offsets: dict[str, int] = {}
        self.edits_seen = -1  # user_edits() when the store was last reloaded

    def start(self) -> None:
        if self.offsets_path.is_file():
            self.offsets = json.loads(self.offsets_path.read_text(encoding="utf-8"))
        elif not self.backfill:
            # first start: tail from now instead of replaying weeks of history as new incidents
            self.offsets = {self._key(p): p.stat().st_size for p in self._files()}
        self.correlator.load([i for i in self.store.list() if i.get("status") != "closed"])

    def _key(self, path: Path) -> str:
        return path.relative_to(self.ingest_dir).as_posix()

    def _files(self) -> list[Path]:
        if not self.ingest_dir.is_dir():
            return []
        # ponytail: stats every date dir each poll; prune old days if the tree gets large
        days = sorted(p for p in self.ingest_dir.iterdir() if p.is_dir())
        return [day / name for day in days for name in FILES if (day / name).is_file()]

    def _read_new(self, path: Path, offsets: dict[str, int]) -> list[str]:
        key = self._key(path)
        start = offsets.get(key, 0)
        if path.stat().st_size <= start:
            return []
        with path.open("rb") as f:
            f.seek(start)
            data = f.read(MAX_READ)
        end = data.rfind(b"\n") + 1  # leave a partial last line for the next poll
        if end == 0:
            return []
        offsets[key] = start + end
        return data[:end].decode("utf-8", errors="replace").splitlines()

    def poll_once(self) -> None:
        # offsets move only after every event is fed and saved, so a failed poll is retried
        offsets = dict(self.offsets)
        events = []
        allowed = inventory.allowed_collectors()  # registered collectors only (Admin page)
        for path in self._files():
            for line in self._read_new(path, offsets):
                obj = _json(line)
                if obj is None or not inventory.accepts(obj, allowed):
                    continue
                if path.name == "snmp_metric.jsonl":
                    self.correlator.topology.update(obj)
                elif ev := parse_event(obj):
                    events.append(ev)
        if events and self.edits_seen != user_edits():
            # pick up closes/reopens/edits made through the API since the last reload
            self.edits_seen = user_edits()
            self.correlator.load(self.store.list())
        # Each changed incident is written once per poll, in its latest state: a burst of events
        # on one incident used to rewrite its file once per event.
        changed: dict[str, dict] = {}
        for ev in sorted(events, key=lambda e: e.ts):
            changed |= {i["id"]: i for i in self.correlator.feed(ev)}
        # release held LINEPROTO downs on a quiet network (received_at is close to wall clock)
        changed |= {i["id"]: i for i in self.correlator.flush(datetime.now(UTC))}
        for incident in changed.values():
            self._save(incident)
        if offsets != self.offsets:
            write_json(self.offsets_path, offsets)
            self.offsets = offsets

    def _save(self, incident: dict) -> None:
        """The store owns what the technician wrote; a closed incident is never touched."""
        with write_lock:  # the API edits incidents from another thread
            old = self.store.get(incident.get("id"))
            if old:
                if old.get("status") == "closed":
                    return
                incident = dict(incident)
                for key in USER_FIELDS:
                    incident[key] = old.get(key)
            self.store.save(incident, user=False)

    async def run(self) -> None:
        # In a worker thread: catching up on a big backlog must not keep the API from starting or
        # answering. Store writes are shared with the API under write_lock.
        await asyncio.to_thread(self.start)
        while True:
            try:
                await asyncio.to_thread(self.poll_once)
            except Exception as exc:  # keep listening; log the error type only, never event data
                log.error("investigator poll failed: %s", type(exc).__name__)
            await asyncio.sleep(self.poll_s)


def _json(line: str) -> dict | None:
    try:
        obj = json.loads(line)
    except (ValueError, RecursionError):
        return None
    return obj if isinstance(obj, dict) else None
