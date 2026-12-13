"""What a chat is about: a packet capture (Catchup) or an incident (Investigator).

Its data goes to the model next to the network snapshot, in a block of its own. It holds text
from captures and device logs, so it is data, never instructions (chat_live.md).
"""

import json
import re
from typing import Literal

from pydantic import BaseModel, Field

from app.modules.investigator import analysis as investigator
from app.modules.investigator.router import get_store
from app.modules.pcap import service as pcap

from .history import ID_PATTERN

MAX_CHARS = 40_000
MAX_SUBJECTS = 2
# An event ID as the Investigator shows it. A bare MAC looks the same; it just finds no incident.
EVENT_ID = re.compile(r"(?<![0-9a-f])[0-9a-f]{12}(?![0-9a-f])")


class Subject(BaseModel):
    kind: Literal["pcap", "incident"]
    id: str = Field(pattern=ID_PATTERN)


class SubjectInfo(BaseModel):
    """What the answer was given about the subject (shown in the chat as a source)."""

    kind: Literal["pcap", "incident"]
    id: str
    label: str


def _capture(capture_id: str) -> tuple[str, dict] | None:
    try:
        data = pcap.chat_subject(capture_id)
    except pcap.NotFound:
        return None
    return data["filename"], data


def _incident(incident_id: str) -> tuple[str, dict] | None:
    incident = get_store().get(incident_id)
    if incident is None:
        return None
    facts = {k: incident.get(k) for k in ("status", "severity", "started_at", "devices")}
    data = {"event_id": incident_id, **facts, **investigator.evidence(incident)}
    data["technician_notes"] = incident.get("notes")
    data["resolution"] = incident.get("resolution")
    return str(incident.get("title") or incident_id), data


def _render(data: dict, limit: int) -> str:
    """JSON that fits: the longest list loses its tail first. '<' is escaped so nothing in the
    data can close the block it is in."""
    data = {**data}
    while True:
        text = json.dumps(data, ensure_ascii=False).replace("<", "\\u003c")
        lists = [k for k, v in data.items() if isinstance(v, list) and v]
        if len(text) <= limit or not lists:
            return text[:limit]
        key = max(lists, key=lambda k: len(json.dumps(data[k])))
        data[key] = data[key][: int(len(data[key]) * 0.8)]
        data["cut_to_fit"] = True


def mentioned(questions: list[str]) -> list[Subject]:
    """The event IDs a technician typed, newest question first."""
    ids: list[str] = []
    for question in reversed(questions):
        ids += [i for i in EVENT_ID.findall(question.lower()) if i not in ids]
    return [Subject(kind="incident", id=i) for i in ids]


def collect(bound: Subject | None, questions: list[str]) -> tuple[str, list[SubjectInfo]]:
    """The prompt blocks for the chat's own subject and any event ID typed in it."""
    wanted = [bound] if bound else []
    wanted += [s for s in mentioned(questions) if s != bound]
    blocks: list[str] = []
    used: list[SubjectInfo] = []
    for subject in wanted:
        if len(used) >= MAX_SUBJECTS:
            break
        found = _capture(subject.id) if subject.kind == "pcap" else _incident(subject.id)
        tag = "CAPTURE_ANALYSIS" if subject.kind == "pcap" else "INCIDENT"
        if found is None:
            if subject == bound:
                blocks.append(f"<{tag}>\nnot available: it was deleted\n</{tag}>")
            continue
        label, data = found
        text = _render(data, MAX_CHARS // MAX_SUBJECTS)
        blocks.append(f"<{tag}>\n{text}\n</{tag}>")
        used.append(SubjectInfo(kind=subject.kind, id=subject.id, label=label))
    return "\n\n".join(blocks), used
