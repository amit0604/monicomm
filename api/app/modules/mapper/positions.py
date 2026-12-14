"""Shared device positions: where people moved devices on the map, the same for every user.

Kept in mapper_positions.json (the config-data volume), one record per arrangement and device.
Only devices someone moved are kept; the others go where the layout puts them. A save writes the
file only when a position changed, so a Mapper open in a few browsers doesn't rewrite it.
"""

import math
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.core.store import Store

Arrangement = Literal["mesh", "hierarchy"]
ARRANGEMENTS: tuple[Arrangement, ...] = ("mesh", "hierarchy")

# A map far bigger than any site's: stops a broken or hostile client from growing the file.
MAX_DEVICES = 5000
# Map coordinates are pixels at zoom 1; nobody drags a device a million pixels away.
MAX_COORD = 1_000_000.0
# The device ids are the Dashboard's, short.
MAX_ID = 200


class Point(BaseModel):
    x: float
    y: float

    @field_validator("x", "y")
    @classmethod
    def _on_the_map(cls, v: float) -> float:
        if not math.isfinite(v) or abs(v) > MAX_COORD:
            raise ValueError("position out of range")
        return round(v, 1)


class Placed(BaseModel):
    arrangement: Arrangement
    device_id: str = Field(min_length=1, max_length=MAX_ID)
    x: float
    y: float


store = Store("mapper_positions.json", Placed)


class TooMany(ValueError):
    pass


def load() -> dict[str, dict[str, Point]]:
    """Every arrangement, each device id → where it was put. An empty map for each by default."""
    out: dict[str, dict[str, Point]] = {a: {} for a in ARRANGEMENTS}
    for p in store.load():
        out[p.arrangement][p.device_id] = Point(x=p.x, y=p.y)
    return out


def save(arrangement: Arrangement, moved: dict[str, Point]) -> int:
    """Keep where these devices were put. Returns how many changed (0: the file isn't written)."""
    current = load()[arrangement]
    changed = {
        d: p for d, p in moved.items() if (q := current.get(d)) is None or (q.x, q.y) != (p.x, p.y)
    }
    if not changed:
        return 0
    if len(current.keys() | changed.keys()) > MAX_DEVICES:
        raise TooMany(arrangement)

    def update(items: list[Placed]) -> None:
        mine = {(p.arrangement, p.device_id): p for p in items}
        if len({d for a, d in mine if a == arrangement} | changed.keys()) > MAX_DEVICES:
            raise TooMany(arrangement)
        for d, p in changed.items():
            mine[(arrangement, d)] = Placed(arrangement=arrangement, device_id=d, x=p.x, y=p.y)
        items[:] = list(mine.values())

    store.change(update)
    return len(changed)


def clear(arrangement: Arrangement) -> None:
    """Forget every moved device of one arrangement: the map is laid out again for everyone."""
    if not load()[arrangement]:
        return

    def update(items: list[Placed]) -> None:
        items[:] = [p for p in items if p.arrangement != arrangement]

    store.change(update)
