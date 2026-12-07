"""Tail the collector files into the history tables.

Reads <ingest_dir>/<YYYY-MM-DD>/{snmp_metric,syslog,trap}.jsonl by byte offset, like the
Investigator's listener. Rows and the new offsets are written in one transaction, so a crash or a
restart never stores a line twice or skips one. Only registered collectors count (Admin page).
Never logs record contents.
"""

import asyncio
import json
import logging
from pathlib import Path

from app.core import inventory

from .rows import EventRow, MetricRow, Rates, event_row, metric_rows

log = logging.getLogger(__name__)

FILES = ("snmp_metric.jsonl", "syslog.jsonl", "trap.jsonl")
MAX_READ = 8 * 1024 * 1024  # bytes per file per poll, so a backlog is caught up in steps


class Ingester:
    def __init__(self, ingest_dir: str | Path, pool, poll_s: float = 10.0, backfill: bool = False):
        self.ingest_dir = Path(ingest_dir)
        self.pool = pool
        self.poll_s = poll_s
        self.backfill = backfill  # False: on the very first start, begin at the end of each file
        self.offsets: dict[str, int] = {}
        self.rates = Rates()

    def _key(self, path: Path) -> str:
        return path.relative_to(self.ingest_dir).as_posix()

    def _files(self) -> list[Path]:
        if not self.ingest_dir.is_dir():
            return []
        days = sorted(p for p in self.ingest_dir.iterdir() if p.is_dir())
        return [day / name for day in days for name in FILES if (day / name).is_file()]

    def start(self) -> None:
        with self.pool.connection() as conn:
            rows = conn.execute("SELECT file, position FROM ingest_offset").fetchall()
            self.offsets = {file: int(pos) for file, pos in rows}
            if not self.offsets and not self.backfill:
                self.offsets = {self._key(p): p.stat().st_size for p in self._files()}
                self._save_offsets(conn, self.offsets)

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

    def collect(self) -> tuple[list[MetricRow], list[EventRow], dict[str, int]]:
        """New rows since the last poll and the offsets after them (nothing is written)."""
        offsets = dict(self.offsets)
        metrics: list[MetricRow] = []
        events: list[EventRow] = []
        allowed = inventory.allowed_collectors()
        for path in self._files():
            for line in self._read_new(path, offsets):
                rec = _json(line)
                if rec is None or not inventory.accepts(rec, allowed):
                    continue
                if path.name == "snmp_metric.jsonl":
                    metrics.extend(metric_rows(rec, self.rates))
                elif row := event_row(rec):
                    events.append(row)
        return metrics, events, offsets

    def poll_once(self) -> int:
        metrics, events, offsets = self.collect()
        if offsets == self.offsets:
            return 0
        with self.pool.connection() as conn, conn.transaction():
            write(conn, metrics, events)
            self._save_offsets(conn, {k: v for k, v in offsets.items() if v != self.offsets.get(k)})
        self.offsets = offsets
        return len(metrics) + len(events)

    @staticmethod
    def _save_offsets(conn, offsets: dict[str, int]) -> None:
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO ingest_offset (file, position) VALUES (%s, %s)"
                " ON CONFLICT (file) DO UPDATE SET position = EXCLUDED.position",
                list(offsets.items()),
            )

    async def run(self) -> None:
        while True:
            try:
                await asyncio.to_thread(self.start)
                break
            except Exception as exc:  # the db may still be starting: try again
                log.warning("history ingest can't start yet: %s", type(exc).__name__)
                await asyncio.sleep(self.poll_s)
        while True:
            try:
                await asyncio.to_thread(self.poll_once)
            except Exception as exc:  # keep going; log the error type only, never record data
                log.error("history ingest poll failed: %s", type(exc).__name__)
            await asyncio.sleep(self.poll_s)


def write(conn, metrics: list[MetricRow], events: list[EventRow]) -> None:
    with conn.cursor() as cur:
        if metrics:
            with cur.copy(
                "COPY metric (time, device_ip, metric, instance, value) FROM STDIN"
            ) as cp:
                for m in metrics:
                    cp.write_row((m.time, m.device_ip, m.metric, m.instance, m.value))
        if events:
            with cur.copy(
                "COPY event (time, device_ip, kind, type, severity, message) FROM STDIN"
            ) as cp:
                for e in events:
                    cp.write_row((e.time, e.device_ip, e.kind, e.type, e.severity, e.message))


def _json(line: str) -> dict | None:
    try:
        obj = json.loads(line)
    except (ValueError, RecursionError):
        return None
    return obj if isinstance(obj, dict) else None
