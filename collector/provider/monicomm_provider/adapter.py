"""What every provider adapter gives (plans/third-party-providers/plan.md §3).

Monicomm's pages read normalized records and never care which system wrote them. An adapter
turns one system's API into these records; a new system (LibreNMS, Zabbix) is one more class
with the same methods.
Adapters only read: the interface has no method that changes anything.
"""

from dataclasses import dataclass, field
from typing import Literal, Protocol

# Host states: up / down / unreachable. Service states: ok / warning / critical / unknown.
State = Literal["up", "down", "unreachable", "ok", "warning", "critical", "unknown"]
Supply = Literal["states", "links"]

OUTPUT_MAX = 1000  # characters of a check's text kept per record
MAX_STATES = 10_000  # host + service states per poll


@dataclass(frozen=True)
class Health:
    ok: bool
    version: str | None = None
    hosts: int | None = None
    error: str | None = None


@dataclass(frozen=True)
class StateRecord:
    host: str  # the provider's name for the host
    address: str  # the host's address in the provider: the device key Monicomm matches on
    object: str  # "host", or the service name ("Interface Gi1/0/2", "CPU load")
    state: State
    since: float | None  # Unix seconds the state started; None = unknown
    output: str = ""
    parents: tuple[str, ...] = field(default=())  # host records only: the provider's parent hosts


@dataclass(frozen=True)
class LinkRecord:
    """A link a provider knows about, from one host's side.

    method "lldp" / "cdp": a neighbor row from the provider's inventory, with ports.
    method "parent": the provider's parent host (Checkmk parents), no ports: a coarse link."""

    host: str
    address: str
    method: Literal["lldp", "cdp", "parent"]
    neighbor_name: str
    neighbor_address: str = ""
    local_port: str = ""
    neighbor_port: str = ""


class ProviderAdapter(Protocol):
    type: str
    supplies: frozenset[Supply]

    def check(self) -> Health: ...

    def states(self) -> list[StateRecord]: ...

    def links(self) -> list[LinkRecord]: ...
