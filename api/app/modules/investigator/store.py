"""Incident storage: one JSON file per incident under <data_dir>/incidents/<id>.json."""

import json
import os
import re
import tempfile
import threading
from pathlib import Path

ID_RE = re.compile(r"^[0-9a-f]{12}$")

# Held around read-modify-write of an incident: the listener (a worker thread) and the API both
# write incidents.
write_lock = threading.Lock()
_user_edits = 0

# What the incident list shows. Kept per file with its mtime and size, so listing incidents
# re-reads only the files that changed: the list is polled by every open tab, and reading
# every full incident each time blocked the API.
SUMMARY_KEYS = ("id", "status", "severity", "title", "started_at", "updated_at", "devices")
_summaries: dict[Path, tuple[tuple[int, int], dict]] = {}
_summaries_lock = threading.Lock()


def user_edits() -> int:
    """Counts the API's edits (close, reopen, notes), so the listener reloads only after one."""
    return _user_edits


def edited_by_user() -> None:
    global _user_edits
    _user_edits += 1


def write_json(path: Path, data: object) -> None:
    """Atomic write: temp file in the same dir, then os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


class IncidentStore:
    def __init__(self, data_dir: str | Path):
        self.dir = Path(data_dir) / "incidents"

    def _path(self, incident_id: object) -> Path | None:
        if not isinstance(incident_id, str) or not ID_RE.match(incident_id):
            return None
        return self.dir / f"{incident_id}.json"

    def get(self, incident_id: str) -> dict | None:
        path = self._path(incident_id)
        if path is None or not path.is_file():
            return None
        return json.loads(path.read_text(encoding="utf-8"))

    def save(self, incident: dict, user: bool = True) -> None:
        """user=False for the listener's own writes, which it doesn't need to reload."""
        path = self._path(incident.get("id"))
        if path is None:
            raise ValueError("invalid incident id")
        write_json(path, incident)
        if user:
            edited_by_user()

    def list(self, status: str | None = None) -> list[dict]:
        """Full incidents, newest first. ponytail: reads every file, add an index past ~10k."""
        if not self.dir.is_dir():
            return []
        items = []
        for path in self.dir.glob("*.json"):
            if ID_RE.match(path.stem):
                items.append(json.loads(path.read_text(encoding="utf-8")))
        if status:
            items = [i for i in items if i.get("status") == status]
        return sorted(items, key=lambda i: i.get("started_at") or "", reverse=True)

    def summaries(self, status: str | None = None) -> "list[dict]":  # list: the method above
        """List rows (SUMMARY_KEYS + root_cause), newest first; reads only changed files."""
        if not self.dir.is_dir():
            return []
        items = []
        with _summaries_lock:
            seen = set()
            for path in self.dir.glob("*.json"):
                if not ID_RE.match(path.stem):
                    continue
                try:
                    st = path.stat()
                except FileNotFoundError:
                    continue
                stamp = (st.st_mtime_ns, st.st_size)
                cached = _summaries.get(path)
                if cached is None or cached[0] != stamp:
                    try:
                        inc = json.loads(path.read_text(encoding="utf-8"))
                    except FileNotFoundError:
                        continue
                    row = {k: inc.get(k) for k in SUMMARY_KEYS}
                    row["root_cause"] = inc.get("root_cause")
                    cached = (stamp, row)
                    _summaries[path] = cached
                seen.add(path)
                items.append(cached[1])
            for gone in [p for p in _summaries if p.parent == self.dir and p not in seen]:
                del _summaries[gone]
        if status:
            items = [i for i in items if i.get("status") == status]
        return sorted(items, key=lambda i: i.get("started_at") or "", reverse=True)
