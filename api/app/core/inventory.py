"""Collectors, devices and providers an admin manages (Admin > Data sources, PROJECT.md 2.3).

Monicomm stays blocked from network devices: only the collectors talk to them.
- Collectors: the syslog / SNMP collector VMs that send events to Monicomm. Once any collector is
  registered, events from an unregistered `collector_id` are ignored. Each collector has an access
  token (stored as a hash, shown once) to pull its device list.
- Devices: what the SNMP collectors poll. Monicomm keeps only a credential profile name; the
  credentials themselves live only on the SNMP server.
- Providers: third-party systems the devices already report to (Checkmk, a central syslog server).
  Phase 1 (plans/third-party-providers/plan.md): a provider relays syslog to a syslog collector,
  which takes the original device address from a message only from the provider's listed relays.
  Monicomm keeps no provider credentials.
"""

import hashlib
import hmac
import ipaddress
import secrets
import uuid
from datetime import UTC, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, Field, StringConstraints, field_validator

from app.core.store import Store

SLUG = r"^[a-z0-9][a-z0-9-]{0,62}$"

# Vendor and role: the built-in values below, or one an admin typed (stored lowercase). The SNMP
# collector splits its device list plainly and matches these against its templates, so a value is
# a short slug: no spaces, commas, quotes or "|".
VENDORS = ("cisco", "juniper", "other")
ROLES = ("switch", "router", "firewall", "server", "vm", "access_point", "other")
LABEL = r"^[a-z0-9][a-z0-9_-]{0,31}$"


def _lower(value: object) -> object:
    return value.strip().lower() if isinstance(value, str) else value


Label = Annotated[str, BeforeValidator(_lower), StringConstraints(pattern=LABEL)]
Vendor = Label
Role = Label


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


ProviderType = Literal["checkmk", "syslog_relay"]
MAX_RELAYS = 20
MAX_MAPPINGS = 500


class HostMapping(BaseModel):
    """A provider host the identity rule can't match on its own, mapped by an admin to a device."""

    host: str = Field(min_length=1, max_length=253)  # the provider's name or address for the host
    device_id: str = Field(min_length=1, max_length=40)


class Provider(BaseModel):
    id: str = Field(default_factory=lambda: uuid.uuid4().hex[:12])
    name: str = Field(min_length=1, max_length=80)
    type: ProviderType = "checkmk"
    relays: list[str] = Field(
        default_factory=list, max_length=MAX_RELAYS
    )  # trusted relay addresses
    collector: str = Field(default="", max_length=63)  # the syslog collector it relays to
    notes: str = Field(default="", max_length=500)
    enabled: bool = True
    mappings: list[HostMapping] = Field(default_factory=list, max_length=MAX_MAPPINGS)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    @field_validator("relays")
    @classmethod
    def valid_relays(cls, value: list[str]) -> list[str]:
        out = [str(ipaddress.ip_address(v.strip())) for v in value]
        if len(set(out)) != len(out):
            raise ValueError("duplicate relay address")
        return out


collectors = Store("collectors.json", Collector)
devices = Store("devices.json", Device)
providers = Store("providers.json", Provider)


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


def choices(devices: list[Device]) -> tuple[list[str], list[str]]:
    """The vendor and role lists to offer: the built-in ones, then any typed value a device uses."""

    def merge(built_in: tuple[str, ...], used: set[str]) -> list[str]:
        return [*built_in, *sorted(used - set(built_in))]

    return (
        merge(VENDORS, {d.vendor for d in devices}),
        merge(ROLES, {d.role for d in devices}),
    )
