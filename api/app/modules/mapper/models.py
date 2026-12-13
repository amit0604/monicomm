"""Mapper data shapes: devices are nodes, physical or logical links are edges between two ports."""

from datetime import datetime
from typing import Literal, Protocol

from pydantic import BaseModel

from app.modules.dashboard.models import DeviceStatus, DeviceType, Source

Medium = Literal["fiber", "copper", "wireless", "wan"]
LinkStatus = Literal["up", "degraded", "down", "unknown"]
# Who reported a link: Monicomm's own LLDP poll, or a provider. A provider's link shows only where
# no better source describes the same two devices (snmp, then checkmk_lldp / checkmk_cdp, then
# checkmk_parent: Checkmk's parent host, a link without ports).
# snmp_fdb: an endpoint found on a switch's access port through the ARP and MAC address tables
LinkOrigin = Literal["snmp", "snmp_fdb", "checkmk_lldp", "checkmk_cdp", "checkmk_parent"]
# Why a link has its status. None when the inventory shows both ports up and healthy.
# "reported": no SNMP port on either side, so the status is what the link's controller reports.
LinkReason = Literal[
    "device_offline",
    "port_down",
    "not_polled",
    "high_utilization",
    "errors",
    "no_port_data",
    "reported",
    "not_seen",  # remembered, but no table reports it now (a device shut down, a cable moved)
]
# How a link was learned: the neighbor protocol, or the MAC address table (with ARP)
LinkProtocol = Literal["lldp", "cdp", "mac_table", "checkmk_lldp", "checkmk_cdp", "checkmk_parent"]
MEDIUMS: tuple[Medium, ...] = ("fiber", "copper", "wireless", "wan")
LINK_STATUSES: tuple[LinkStatus, ...] = ("up", "degraded", "down", "unknown")


class LinkEnd(BaseModel):
    """One side of a link as a neighbor table reports it: the device's name and its port."""

    device: str
    port: str


class LinkRecord(BaseModel):
    """A row of the link list. Status is worked out from the inventory, not stored here."""

    a: LinkEnd
    b: LinkEnd
    medium: Medium
    speed_mbps: int | None = None
    # Links with no SNMP port on either side (radios, VPN tunnels): what their controller reports.
    reported_status: LinkStatus | None = None
    origin: LinkOrigin = "snmp"
    protocol: LinkProtocol = "lldp"
    learned_from: str | None = None  # the device whose table reported it (Checkmk: its host)
    arp_from: str | None = None  # mac_table: the device whose ARP table gave the endpoint's MAC


class LinkSource(Protocol):
    source: Source

    def links(self) -> list[LinkRecord]: ...


class Node(BaseModel):
    id: str
    name: str
    ip: str
    type: DeviceType
    status: DeviceStatus
    vendor: str | None
    model: str | None
    site: str | None


class Endpoint(BaseModel):
    device_id: str
    port: str


class Link(BaseModel):
    id: str
    a: Endpoint
    b: Endpoint
    medium: Medium
    speed_mbps: int | None
    status: LinkStatus
    reason: LinkReason | None
    origin: LinkOrigin = "snmp"
    protocol: LinkProtocol = "lldp"
    learned_from: str | None = None
    arp_from: str | None = None
    # Links are remembered (mapper.memory): one no table reports now stays, with when it was last
    # seen, until someone removes it. `key` names it for acknowledge / remove.
    key: str = ""
    seen: bool = True
    last_seen_at: datetime | None = None
    acknowledged: bool = False


class Topology(BaseModel):
    source: Source
    collected_at: datetime
    nodes: list[Node]
    links: list[Link]
    # Links whose devices are not in the inventory. They are left off the map, never guessed.
    unresolved_links: int
    # A link not seen for longer than this is flagged for someone to acknowledge or remove
    unseen_alert_hours: float = 24.0
