"""Collectors and devices an admin manages on the Admin page ("Data sources", PROJECT.md 2.3).

Monicomm stays blocked from network devices: only the collectors talk to them.
- Collectors: the syslog / SNMP collector VMs that send events to Monicomm. Once any collector is
  registered, events from an unregistered `collector_id` are ignored. Each collector has an access
  token (stored as a hash, shown once) to pull its device list.
- Devices: what the SNMP collectors poll. Monicomm keeps only a credential profile name; the
  credentials themselves live only on the SNMP server.
"""

import hashlib
import hmac
import ipaddress
import secrets
import uuid
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.core.store import Store

SLUG = r"^[a-z0-9][a-z0-9-]{0,62}$"

Vendor = Literal["cisco", "juniper", "other"]
Role = Literal["switch", "router", "firewall", "server", "access_point", "other"]


class Collector(BaseModel):
    id: str = Field(pattern=SLUG)  # the collector_id it stamps on every event
    name: str = Field(min_length=1, max_length=80)
    kind: Literal["syslog", "snmp"]
    address: str = Field(default="", max_length=200)  # for people; Monicomm never connects to it
    notes: str = Field(default="", max_length=500)
    enabled: bool = True
    token_hash: str = ""
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class Device(BaseModel):
    id: str = Field(default_factory=lambda: uuid.uuid4().hex[:12])
    name: str = Field(min_length=1, max_length=80)
    ip: str
    vendor: Vendor = "other"
    role: Role = "other"
    poller: str = Field(default="", max_length=63)  # an SNMP collector id, "" = not polled
    credential_profile: str = Field(default="", max_length=80)  # a name the collector knows
    enabled: bool = True

    @field_validator("ip")
    @classmethod
    def valid_ip(cls, value: str) -> str:
        return str(ipaddress.ip_address(value.strip()))


collectors = Store("collectors.json", Collector)
devices = Store("devices.json", Device)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def new_token() -> tuple[str, str]:
    """(token to show once, hash to store)."""
    token = secrets.token_urlsafe(32)
    return token, _hash(token)


def collector_for_token(token: str) -> Collector | None:
    if not token:
        return None
    wanted = _hash(token)
    for c in collectors.load():
        if c.enabled and c.token_hash and hmac.compare_digest(c.token_hash, wanted):
            return c
    return None


def allowed_collectors() -> frozenset[str] | None:
    """Which collector_ids are accepted; None = all (no collector is registered yet)."""
    try:
        registered = collectors.load()
    except Exception:  # a damaged file must not open the gate: accept nothing until it's fixed
        return frozenset()
    if not registered:
        return None
    return frozenset(c.id for c in registered if c.enabled)


def accepts(event: dict, allowed: frozenset[str] | None) -> bool:
    return allowed is None or event.get("collector_id") in allowed
