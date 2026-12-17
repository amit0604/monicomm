"""Mapper: joins the link list with the device inventory into one topology.

Devices and their ports come from the Dashboard's data source (its public methods only), so the
map shows the same status as the Dashboard. A link's status is worked out from both of its ports.
"""

from datetime import UTC, datetime

from app.core import data_sources
from app.core.config import get_settings
from app.core.graph import util_status
from app.core.snmp_names import short_name
from app.modules.dashboard.models import DataSource, Device, Interface
from app.modules.mapper import memory
from app.modules.mapper.demo import DemoLinks
from app.modules.mapper.live import CombinedLinks, LiveLinks
from app.modules.mapper.models import (
    Endpoint,
    Link,
    LinkEnd,
    LinkReason,
    LinkRecord,
    LinkSource,
    LinkStatus,
    Node,
    Topology,
    Unlinked,
    UnresolvedLink,
)

MAX_LISTED = 200


class NoLinkSource(RuntimeError):
    """No link source is configured."""


def get_link_source() -> LinkSource:
    """Demo, live or both: the shared rule in app.core.data_sources."""
    source = data_sources.choose(DemoLinks, LiveLinks, CombinedLinks)
    if source is None:
        raise NoLinkSource
    return source


def _hot(port: Interface, util_warn: float) -> bool:
    """The shared link-load rule (app.core.graph.util_status); the inventory reports percent."""
    return any(
        u is not None and util_status(u / 100, util_warn) in ("warning", "critical")
        for u in (port.in_util_pct, port.out_util_pct)
    )


def link_status(
    devices: tuple[Device, Device],
    ports: tuple[Interface | None, Interface | None],
    reported: LinkStatus | None,
    util_warn: float,
) -> tuple[LinkStatus, LinkReason | None]:
    """Worst finding wins. Anything the inventory can't see is "unknown", never "up"."""
    seen = [p for p in ports if p is not None]
    if any(d.status == "offline" for d in devices):
        return "down", "device_offline"
    if any(p.oper_status == "down" for p in seen):
        return "down", "port_down"
    if any(d.status == "suspected_offline" for d in devices):
        return "unknown", "not_polled"
    if not seen:
        return (reported, "reported") if reported else ("unknown", "no_port_data")
    if any(_hot(p, util_warn) for p in seen):
        return "degraded", "high_utilization"
    if any((p.in_errors or 0) + (p.out_errors or 0) > 0 for p in seen):
        return "degraded", "errors"
    return "up", None


def _node(d: Device) -> Node:
    return Node(
        id=d.id,
        name=d.name or d.ip,
        ip=d.ip,
        type=d.type,
        status=d.status,
        vendor=d.vendor,
        model=d.model,
        site=d.site,
    )


class _Find:
    """A link end's device in the inventory: its exact name, else the same name without domain or
    case (as live.py matches neighbors), else an IP used as its name. Names two devices share
    match neither."""

    def __init__(self, devices: list[Device]) -> None:
        self.exact = {d.name: d for d in devices if d.name}
        short: dict[str, list[Device]] = {}
        for d in devices:
            if d.name:
                short.setdefault(short_name(d.name), []).append(d)
        self.short = {k: found[0] for k, found in short.items() if len(found) == 1}
        self.by_ip = {d.ip: d for d in devices}

    def __call__(self, name: str) -> Device | None:
        return self.exact.get(name) or self.short.get(short_name(name)) or self.by_ip.get(name)


def topology(inventory: DataSource, link_source: LinkSource, util_warn: float) -> Topology:
    devices = inventory.devices()
    find = _Find(devices)
    ports: dict[str, dict[str, Interface]] = {}

    def port_of(device: Device, name: str) -> Interface | None:
        if device.id not in ports:
            details = inventory.device(device.id)
            ports[device.id] = {i.name: i for i in details.interfaces} if details else {}
        return ports[device.id].get(name)

    links: list[Link] = []
    unresolved: list[UnresolvedLink] = []
    current = link_source.links()
    for seen in memory.remember(current):
        record = seen.record
        a, b = find(record.a.device), find(record.b.device)
        if a is None or b is None:
            if seen.seen:  # a remembered one is listed once it's seen again
                unresolved.append(
                    UnresolvedLink(
                        learned_from=record.learned_from,
                        a=record.a,
                        b=record.b,
                        protocol=record.protocol,
                    )
                )
            continue
        if seen.seen:
            status, reason = link_status(
                (a, b),
                (port_of(a, record.a.port), port_of(b, record.b.port)),
                record.reported_status,
                util_warn,
            )
        else:
            status, reason = "unknown", "not_seen"
        link = _link(record, a, b, status, reason)
        link.key, link.seen, link.acknowledged = seen.key, seen.seen, seen.acknowledged
        link.last_seen_at = seen.last_seen
        links.append(link)

    return Topology(
        source="demo" if "demo" in (inventory.source, link_source.source) else "live",
        collected_at=datetime.now(UTC),
        nodes=[_node(d) for d in devices],
        links=links,
        unresolved_links=len(unresolved),
        unseen_alert_hours=get_settings().mapper_unseen_alert_hours,
        unlinked=_unlinked(devices, links, current, link_source)[:MAX_LISTED],
        unresolved=unresolved[:MAX_LISTED],
    )


def _unlinked(
    devices: list[Device], links: list[Link], records: list[LinkRecord], source: LinkSource
) -> list[Unlinked]:
    """Every device with no link on the map, with why (from the link source, when it can tell)."""
    on_map = {end.device_id for link in links for end in (link.a, link.b)}
    alone = [d for d in devices if d.id not in on_map]
    explain = getattr(source, "explain", None)
    why = explain(records, {d.ip for d in alone}) if explain and alone else {}
    out = []
    for d in sorted(alone, key=lambda d: (d.name or d.ip).lower()):
        found = why.get(d.ip)
        reason = found.model_dump() if found else {"reason": "no_data"}
        out.append(Unlinked(device_id=d.id, name=d.name or d.ip, ip=d.ip, **reason))
    return out


def _endpoint(device: Device, end: LinkEnd) -> Endpoint:
    return Endpoint(device_id=device.id, port=end.port)


def _link(
    record: LinkRecord, a: Device, b: Device, status: LinkStatus, reason: LinkReason | None
) -> Link:
    return Link(
        id=f"{a.id}:{record.a.port}|{b.id}:{record.b.port}",
        a=_endpoint(a, record.a),
        b=_endpoint(b, record.b),
        medium=record.medium,
        speed_mbps=record.speed_mbps,
        status=status,
        reason=reason,
        origin=record.origin,
        protocol=record.protocol,
        learned_from=record.learned_from,
        arp_from=record.arp_from,
    )
