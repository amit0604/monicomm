"""A small JSON-file list store for admin-managed records (one api process writes it).

Files live in MONICOMM_CONFIG_DIR (the config-data volume), mode 600, written atomically.
Readers always see the last complete file.
"""

import json
import os
import threading
from collections.abc import Callable
from pathlib import Path

from pydantic import BaseModel, ValidationError

from app.core.config import get_settings


class StoreDamaged(RuntimeError):
    """The file exists but can't be read: nothing overwrites it until someone fixes it."""


class Store[T: BaseModel]:
    def __init__(self, filename: str, model: type[T]) -> None:
        self.filename = filename
        self.model = model
        self._lock = threading.Lock()

    @property
    def path(self) -> Path:
        return Path(get_settings().config_dir) / self.filename

    def load(self) -> list[T]:
        try:
            raw = json.loads(self.path.read_text("utf-8"))
        except FileNotFoundError:
            return []
        except (OSError, ValueError):
            raise StoreDamaged(self.filename) from None
        try:
            return [self.model.model_validate(item) for item in raw]
        except (TypeError, ValidationError):
            raise StoreDamaged(self.filename) from None

    def _save(self, items: list[T]) -> None:
        path = self.path
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump([i.model_dump(mode="json") for i in items], f)
        os.replace(tmp, path)

    def change[R](self, fn: Callable[[list[T]], R]) -> R:
        """Load, let `fn` change the list in place, save. Returns what `fn` returns."""
        with self._lock:
            items = self.load()
            result = fn(items)
            self._save(items)
            return result
