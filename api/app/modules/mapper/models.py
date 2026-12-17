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
# Why a device has no link on the map (PROJECT.md 2.4): what to fix on it or in Monicomm.
UnlinkedReason = Literal[
    "not_polled",  # Monicomm doesn't poll it with SNMP (ping only, or from a provider only)
    "no_snmp_answer",  # polled, but SNMP doesn't answer
    "no_name",  # SNMP answers without a sysName
    "duplicate_name",  # another device has the same name
    "other_end_unknown",  # a link was found, but its other device isn't in the inventory
    "neighbors_unmatched",  # LLDP/CDP neighbors seen, none matched to a known device
    "no_neighbors",  # a switch with no LLDP/CDP neighbors (off, or not supported)
    "not_in_arp",  # no polled router or L3 switch has its IP in its ARP table
    "mac_not_learned",  # its MAC isn't in any polled switch's MAC table
    "busy_port",  # its MAC is on a port with many MACs (a hypervisor, an unmanaged switch)
    "uplink_only",  # its MAC is only seen on switch-to-switch ports
    "many_switches",  # its MAC is on access ports of more than one switch
    "no_data",  # nothing to tell (demo data)
]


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


class Explained(BaseModel):
    """Why a device (by IP) has no link, as the link source can tell."""

    reason: UnlinkedReason
    neighbors: list[str] = []
    switch: str | None = None
    port: str | None = None
    macs: int | None = None
    switches: list[str] = []


class LinkSource(Protocol):
    source: Source

    def links(self) -> list[LinkRecord]: ...

    # optional: explain(links) -> {device IP: Explained} for devices with no link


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


class Unlinked(BaseModel):
    device_id: str
    name: str
    ip: str
    reason: UnlinkedReason
    neighbors: list[str] = []  # neighbors_unmatched / other_end_unknown: as they were reported
    switch: str | None = None  # busy_port / uplink_only: where its MAC was seen
    port: str | None = None
    macs: int | None = None  # busy_port: MACs on that port
    switches: list[str] = []  # many_switches


class UnresolvedLink(BaseModel):
    """A link left off the map: one of its devices isn't in the inventory."""

    learned_from: str | None
    a: LinkEnd
    b: LinkEnd
    protocol: LinkProtocol


class Topology(BaseModel):
    source: Source
    collected_at: datetime
    nodes: list[Node]
    links: list[Link]
    # Links whose devices are not in the inventory. They are left off the map, never guessed.
    unresolved_links: int
    # A link not seen for longer than this is flagged for someone to acknowledge or remove
    unseen_alert_hours: float = 24.0
    # Devices with no link, each with why, and the links left off the map (at most 200 each)
    unlinked: list[Unlinked] = []
    unresolved: list[UnresolvedLink] = []
