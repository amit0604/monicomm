"""Change impact analysis data shapes (plans/change-impact/plan.md, "Contracts").

Owned by the conductor: builders code against these, nobody changes them without updating the plan.
"""

from datetime import datetime
from typing import Literal, Protocol

from pydantic import BaseModel, Field, model_validator

Source = Literal["demo", "live"]
NodeType = Literal[
    "switch",
    "router",
    "firewall",
    "server",
    "access_point",
    "host",
    "vm",
    "container",
    "unknown",
]
Role = Literal["core", "distribution", "access", "edge", "other"]
ChangeKind = Literal[
    "interface_down",  # device + interface
    "device_down",  # device
    "site_down",  # site: every device there goes down (power or WAN outage)
    "link_degraded",  # link + capacity_pct: the link stays up with less capacity
    "link_remove",  # link: planning, the link is taken away for good
    "link_add",  # device + peer (+ interfaces, capacity_mbps): planning, a new link
]
MAX_CHANGES = 10  # one report can combine several changes (a maintenance window)
Risk = Literal["low", "medium", "high"]
ItemStatus = Literal["critical", "warning", "neutral"]  # neutral = unknown, never "ok"


class Node(BaseModel):
    id: str
    type: NodeType
    role: Role
    vendor: str | None = None
    site: str | None = None
    interfaces: list[str] = []
    endpoints: int = 0  # hosts seen behind this node (MAC table)
    services: list[str] = []  # e.g. ["dns"]


class End(BaseModel):
    device: str
    interface: str | None


class Link(BaseModel):
    id: str
    a: End
    b: End
    capacity_mbps: int | None
    util_pct: float | None  # None = not polled / unknown
    hourly_util_pct: list[float] | None = Field(default=None, min_length=24, max_length=24)


class Topology(BaseModel):
    source: Source
    as_of: datetime
    nodes: list[Node]
    links: list[Link]


class Change(BaseModel):
    kind: ChangeKind
    device: str = Field(default="", max_length=200)
    interface: str | None = Field(default=None, max_length=200)
    site: str | None = Field(default=None, max_length=200)
    link: str | None = Field(default=None, max_length=200)  # a link id from the topology
    capacity_pct: int | None = Field(default=None, ge=1, le=99)  # link_degraded: capacity left
    peer: str | None = Field(default=None, max_length=200)  # link_add: the other device
    peer_interface: str | None = Field(default=None, max_length=200)
    capacity_mbps: int | None = Field(default=None, ge=1, le=10_000_000)  # link_add

    @model_validator(mode="after")
    def _fields_needed(self) -> "Change":
        need = {
            "interface_down": ("device", "interface"),
            "device_down": ("device",),
            "site_down": ("site",),
            "link_degraded": ("link", "capacity_pct"),
            "link_remove": ("link",),
            "link_add": ("device", "peer"),
        }[self.kind]
        for name in need:
            if not getattr(self, name):
                raise ValueError(f"{self.kind} needs {name}")
        if self.kind == "link_add" and self.peer == self.device:
            raise ValueError("a link needs two different devices")
        return self


class Affected(BaseModel):
    kind: Literal["node", "endpoints", "service", "link"]
    id: str
    label: str
    detail: str
    status: ItemStatus


class LinkLoad(BaseModel):
    link: str
    label: str
    util_before: float | None
    util_after: float | None


class Reroute(BaseModel):
    link: str  # the link that goes away
    via: list[str]  # link ids of the alternate path, [] = no alternate path
    load_mbps: float | None
    after: list[LinkLoad]


class Spof(BaseModel):
    kind: Literal["node", "link"]
    id: str
    label: str


class Window(BaseModel):
    start_hour: int
    end_hour: int
    avg_util_pct: float


class Report(BaseModel):
    id: str
    created_at: datetime
    source: Source
    data_as_of: datetime
    change: Change  # the first change; all of them are in `changes`
    changes: list[Change] = []  # reports from before combined changes have only `change`
    title: str
    risk: Risk
    summary: str
    affected: list[Affected]
    reroutes: list[Reroute]
    new_spofs: list[Spof]
    resolved_spofs: list[Spof] = []  # single points of failure the change takes away
    maintenance_window: Window | None
    rollback: str
    warnings: list[str]
    unknowns: list[str]
    data_used: list[str]


class ReportSummary(BaseModel):
    id: str
    created_at: datetime
    title: str
    risk: Risk
    source: Source


class TopologySource(Protocol):
    def topology(self) -> Topology: ...


class UnknownTarget(ValueError):
    """The change names a device or interface that isn't in the topology."""
