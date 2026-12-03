"""Chat memory: each signed-in user's saved conversations, so a chat survives a reload, a sign-out
and another browser. One JSON file per user in MONICOMM_CHAT_DATA_DIR (the chat-data volume),
mode 600, written atomically. A user only ever reaches their own file: the file name comes from
the session's user, never from the request.

The conversation is stored as the browser shows it (messages and proposed actions). The server
doesn't read it: it's the user's own record, and the model still gets only what the browser sends
to POST /api/v1/chat.
"""

import hashlib
import json
import os
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from app.core.auth import User
from app.core.config import get_settings

ID_PATTERN = r"^[A-Za-z0-9_-]{1,64}$"
MAX_CONVERSATIONS = 50  # per user; saving one more drops the oldest
MAX_MESSAGES = 500
MAX_ACTIONS = 200
MAX_CONVERSATION_BYTES = 1_000_000
MAX_TITLE_CHARS = 120

_lock = threading.Lock()


class TooLarge(ValueError):
    """The conversation is over MAX_CONVERSATION_BYTES."""


class HistoryDamaged(RuntimeError):
    """The user's file exists but can't be read: nothing overwrites it until someone fixes it."""


class Summary(BaseModel):
    id: str = Field(pattern=ID_PATTERN)
    title: str = Field(max_length=MAX_TITLE_CHARS)
    updated_at: datetime


class Saved(BaseModel):
    """What the browser sends: the conversation as it shows it."""

    title: str = Field(min_length=1, max_length=MAX_TITLE_CHARS)
    messages: list[dict[str, Any]] = Field(min_length=1, max_length=MAX_MESSAGES)
    actions: dict[str, dict[str, Any]] = Field(default_factory=dict, max_length=MAX_ACTIONS)


class Conversation(Summary, Saved):
    pass


class _File(BaseModel):
    user: str
    conversations: list[Conversation] = []


def owner(user: User) -> str:
    """The stable key of a user: the same name from another sign-in method is another person."""
    return f"{user.source}:{user.name}"


def _path(user: User) -> Path:
    digest = hashlib.sha256(owner(user).encode()).hexdigest()[:32]
    return Path(get_settings().chat_data_dir) / f"{digest}.json"


def _load(user: User) -> _File:
    path = _path(user)
    try:
        raw = json.loads(path.read_text("utf-8"))
    except FileNotFoundError:
        return _File(user=owner(user))
    except (OSError, ValueError):
        raise HistoryDamaged(path.name) from None
    try:
        data = _File.model_validate(raw)
    except ValidationError:
        raise HistoryDamaged(path.name) from None
    if data.user != owner(user):  # a hash collision, or a file copied by hand
        raise HistoryDamaged(path.name)
    return data


def _save(user: User, data: _File) -> None:
    path = _path(user)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(data.model_dump_json())
    os.replace(tmp, path)  # a reader never sees half a file


def summaries(user: User) -> list[Summary]:
    """Newest first."""
    with _lock:
        items = _load(user).conversations
    return [Summary(id=c.id, title=c.title, updated_at=c.updated_at) for c in items]


def get(user: User, conversation_id: str) -> Conversation | None:
    with _lock:
        return next((c for c in _load(user).conversations if c.id == conversation_id), None)


def save(user: User, conversation_id: str, body: Saved) -> Summary:
    """Creates or replaces one conversation and moves it to the top."""
    item = Conversation(id=conversation_id, updated_at=datetime.now(UTC), **body.model_dump())
    if len(item.model_dump_json()) > MAX_CONVERSATION_BYTES:
        raise TooLarge(conversation_id)
    with _lock:
        data = _load(user)
        rest = [c for c in data.conversations if c.id != conversation_id]
        data.conversations = [item, *rest][:MAX_CONVERSATIONS]
        _save(user, data)
    return Summary(id=item.id, title=item.title, updated_at=item.updated_at)


def delete(user: User, conversation_id: str) -> bool:
    with _lock:
        data = _load(user)
        kept = [c for c in data.conversations if c.id != conversation_id]
        if len(kept) == len(data.conversations):
            return False
        data.conversations = kept
        _save(user, data)
        return True
