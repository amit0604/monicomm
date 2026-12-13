"""Remembered links: a link stays on the map after its tables stop reporting it.

A device that is shut down drops out of the ARP, MAC and LLDP tables, and that doesn't mean its link
is gone. Every link seen is kept in mapper_links.json (the config-data volume) with when it was
first and last seen. One no table reports now is drawn as "not seen" until someone removes it;
after MONICOMM_MAPPER_UNSEEN_ALERT_HOURS the Mapper asks to acknowledge (keep) or remove it.
"""

import logging
from datetime import UTC, datetime, timedelta

from pydantic import BaseModel

from app.core.snmp_names import ifkey
from app.core.store import Store, StoreDamaged
from app.modules.mapper.models import LinkRecord

log = logging.getLogger(__name__)

# last_seen is written at most this often for a link that is still seen, so a Mapper open in a few
# browsers doesn't rewrite the file on every refresh
WRITE_EVERY = timedelta(minutes=5)


class Remembered(BaseModel):
    key: str
    record: LinkRecord
    first_seen: datetime
    last_seen: datetime
    acknowledged_at: datetime | None = None


store = Store("mapper_links.json", Remembered)


def key_of(record: LinkRecord) -> str:
    """The same cable whichever end reported it, and in short or long port names."""
    ends = sorted(
        f"{end.device.lower()}:{ifkey(end.port) or end.port}" for end in (record.a, record.b)
    )
    return "|".join(ends)


class Seen(BaseModel):
    record: LinkRecord
    key: str
    seen: bool
    last_seen: datetime
    acknowledged: bool


def remember(records: list[LinkRecord], now: datetime | None = None) -> list[Seen]:
    """The links seen now, plus remembered ones that aren't. Updates the memory file."""
    now = now or datetime.now(UTC)
    current = {key_of(r): r for r in records}
    as_seen = [
        Seen(record=r, key=k, seen=True, last_seen=now, acknowledged=False)
        for k, r in current.items()
    ]
    try:
        kept = store.load()
    except StoreDamaged:  # never lose the map over the memory file: show what's seen now
        return as_seen
    by_key = {m.key: m for m in kept}
    pairs_now = {frozenset((r.a.device.lower(), r.b.device.lower())) for r in records}

    def moved(m: Remembered) -> bool:
        """An unseen link without ports on one side (MAC table, Checkmk parent) whose two devices
        are linked now: LLDP names that link now, or the endpoint moved port. The old one goes.
        A cable with both ports named stays: an unplugged LAG member should show."""
        portless = m.record.protocol in ("mac_table", "checkmk_parent")
        pair = frozenset((m.record.a.device.lower(), m.record.b.device.lower()))
        return portless and pair in pairs_now

    dirty = any(k not in by_key for k in current) or any(
        now - by_key[k].last_seen >= WRITE_EVERY or by_key[k].acknowledged_at
        for k in current
        if k in by_key
    )
    dirty = dirty or any(m.key not in current and moved(m) for m in kept)
    if dirty:

        def update(items: list[Remembered]) -> list[Remembered]:
            mine = {m.key: m for m in items}
            for k, r in current.items():
                m = mine.get(k)
                if m is None:
                    mine[k] = Remembered(key=k, record=r, first_seen=now, last_seen=now)
                else:  # seen again: the latest details, and a later loss is flagged anew
                    m.record, m.last_seen, m.acknowledged_at = r, now, None
            items[:] = [m for m in mine.values() if m.key in current or not moved(m)]
            return items

        try:
            kept = store.change(update)
        except OSError:  # config volume not writable: show what's seen now and what was kept
            log.warning("mapper: can't write the link memory file")
    out = list(as_seen)
    out += [
        Seen(
            record=m.record,
            key=m.key,
            seen=False,
            last_seen=m.last_seen,
            acknowledged=m.acknowledged_at is not None,
        )
        for m in kept
        if m.key not in current
    ]
    return out


class NotFound(LookupError):
    pass


class StillSeen(ValueError):
    pass


def acknowledge(key: str, now: datetime | None = None) -> None:
    """Keep an unseen link without being asked again (until it is seen and lost again)."""

    def update(items: list[Remembered]) -> None:
        m = next((m for m in items if m.key == key), None)
        if m is None:
            raise NotFound(key)
        m.acknowledged_at = now or datetime.now(UTC)

    store.change(update)


def forget(key: str, seen_keys: set[str]) -> None:
    """Remove an unseen link. A link still reported can't be removed: it would come right back."""
    if key in seen_keys:
        raise StillSeen(key)

    def update(items: list[Remembered]) -> None:
        before = len(items)
        items[:] = [m for m in items if m.key != key]
        if len(items) == before:
            raise NotFound(key)

    store.change(update)
