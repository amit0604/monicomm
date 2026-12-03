"""Which Monicomm device a record is about: one rule for direct and provider records
(plans/third-party-providers/plan.md §4).

The same switch is `core-sw-01` in Monicomm, `core-sw-01.site` in Checkmk and `10.0.1.2` in syslog.
A record matches a device:
  1. by IP (the device's address),
  2. else by name (case-insensitive, domain stripped; a name two devices share matches neither),
  3. else by an admin's manual mapping for that provider (Admin > Data sources > Providers),
  4. else it stays an unknown device: kept and listed for an admin, never dropped.
"""

import ipaddress
from dataclasses import dataclass
from typing import Literal

from app.core.inventory import Device, Provider

MatchedBy = Literal["ip", "name", "mapping"]


def short_name(name: str) -> str:
    """`Core-SW-01.site.example ` -> `core-sw-01`. An IP address stays whole."""
    name = name.strip().lower().rstrip(".")
    try:
        return str(ipaddress.ip_address(name))
    except ValueError:
        return name.split(".", 1)[0]


def _ip(value: str | None) -> str | None:
    try:
        return str(ipaddress.ip_address((value or "").strip()))
    except ValueError:
        return None


@dataclass(frozen=True)
class Match:
    device: Device
    by: MatchedBy


class Resolver:
    """Built once from the devices and the providers' mappings; `match` is then a few lookups."""

    def __init__(self, devices: list[Device], providers: list[Provider] = ()) -> None:
        by_id = {d.id: d for d in devices}
        self._by_ip = {d.ip: d for d in devices}
        names: dict[str, Device | None] = {}
        for d in devices:
            key = short_name(d.name)
            names[key] = None if key in names else d  # shared names are ambiguous: no match
        self._by_name = {k: d for k, d in names.items() if d is not None}
        self._mapped = {
            (p.id, short_name(m.host)): by_id[m.device_id]
            for p in providers
            for m in p.mappings
            if m.device_id in by_id
        }

    def match(
        self, ip: str | None = None, name: str | None = None, provider_id: str | None = None
    ) -> Match | None:
        if (addr := _ip(ip)) and (d := self._by_ip.get(addr)):
            return Match(d, "ip")
        if name and (d := self._by_name.get(short_name(name))):
            return Match(d, "name")
        if provider_id:
            for host in (addr, name):
                if host and (d := self._mapped.get((provider_id, short_name(host)))):
                    return Match(d, "mapping")
        return None
