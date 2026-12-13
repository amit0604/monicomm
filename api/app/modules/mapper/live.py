"""Live link list from the collectors' LLDP and CDP neighbors, and the dev-only demo + live mix."""

from app.core import live_snmp
from app.core.snmp_names import ifkey, remote_port, short_name
from app.modules.dashboard.models import Source
from app.modules.mapper.models import LinkEnd, LinkProtocol, LinkRecord, LinkSource

PROTOCOL: dict[str, LinkProtocol] = {
    "snmp": "lldp",
    "snmp_cdp": "cdp",
    "checkmk_lldp": "checkmk_lldp",
    "checkmk_cdp": "checkmk_cdp",
    "checkmk_parent": "checkmk_parent",
}


def _remote_port(remote: live_snmp.LiveDevice | None, n: live_snmp.Neighbor) -> str:
    """The remote device's ifName for the neighbor's port, else what LLDP says.

    Same rules as the Investigator (app.core.snmp_names): a MAC or bare number is no name, and
    "Gi1/0/1" matches "GigabitEthernet1/0/1"."""
    named = remote_port(n.port_id, n.port_desc)
    if remote is not None and named:
        key = ifkey(named)
        for p in remote.ports:
            if named == p.index or key in (ifkey(p.name), ifkey(p.alias)):
                return p.name
    return named or "?"


def _port_seen_from(
    d: live_snmp.LiveDevice, remote: live_snmp.LiveDevice, by_name: dict, by_ip: dict
) -> str | None:
    """`d`'s port toward `remote` as the remote end names it, when each sees the other exactly once
    (with more links between them, which is which can't be told)."""

    def toward(a: live_snmp.LiveDevice, b: live_snmp.LiveDevice) -> list[live_snmp.Neighbor]:
        return [n for n in a.neighbors if n.origin == "snmp" and _device(n, by_name, by_ip) is b]

    there, back = toward(d, remote), toward(remote, d)
    return _remote_port(d, back[0]) if len(there) == len(back) == 1 else None


def _device(n: live_snmp.Neighbor, by_name: dict, by_ip: dict) -> live_snmp.LiveDevice | None:
    found = by_name.get(short_name(n.sys_name)) if n.sys_name else None
    return found or by_ip.get(n.chassis_id)


# Best source first: Monicomm's own LLDP, then its CDP, then Checkmk's inventory, then Checkmk's
# parents. Each cable is decided by its ports, not by the device pair: a lesser source's link
# between two devices a better source already links stays only when it names both its ports and
# neither is a port of a better link (a second cable that LLDP doesn't see, say). Parallel cables,
# LAG members included, are each their own link.
RANK = {"snmp": 0, "snmp_cdp": 1, "checkmk_lldp": 2, "checkmk_cdp": 2, "checkmk_parent": 3}


def _port_key(port: str) -> str | None:
    """None for a port no one could name ("?") or only a bare number (an LLDP port number)."""
    if not port or port == "?" or port.isdigit():
        return None
    return ifkey(port)


class _Pair:
    """What better sources already link between two devices."""

    def __init__(self) -> None:
        self.ports: set[tuple[str, str]] = set()  # (device, port key) of those links
        self.all_named = True  # every one of them names both ports

    def add(self, a: LinkEnd, b: LinkEnd) -> None:
        for end in (a, b):
            key = _port_key(end.port)
            if key is None:
                self.all_named = False
            else:
                self.ports.add((end.device, key))

    def another_cable(self, a: LinkEnd, b: LinkEnd) -> bool:
        ends = [(end.device, _port_key(end.port)) for end in (a, b)]
        if not self.all_named or any(key is None for _, key in ends):
            return False  # which cable is which can't be told: the better source's stands
        return not any(end in self.ports for end in ends)


def links_from(devices: list[live_snmp.LiveDevice]) -> list[LinkRecord]:
    by_name = {short_name(d.name): d for d in devices if d.name}
    by_ip = {d.ip: d for d in devices}
    seen: set[frozenset[tuple[str, str]]] = set()
    linked: dict[frozenset[str], _Pair] = {}  # device pair -> what better sources link
    links = []
    for rank in sorted(set(RANK.values())):
        new_pairs: dict[frozenset[str], _Pair] = {}
        for d in devices:
            if not d.name:
                continue
            ports = {p.index: p for p in d.ports}
            for n in d.neighbors:
                if RANK.get(n.origin, 0) != rank:
                    continue
                local = ports.get(n.local_port)
                remote = _device(n, by_name, by_ip)
                if remote is not None and not n.port_known:
                    seen_as = _port_seen_from(d, remote, by_name, by_ip)
                    local = next((p for p in d.ports if p.name == seen_as), local)
                a = LinkEnd(device=d.name, port=local.name if local else n.local_port)
                b_name = remote.name if remote and remote.name else n.sys_name or n.chassis_id
                b = LinkEnd(device=b_name, port=_remote_port(remote, n))
                key = frozenset({(a.device, a.port), (b.device, b.port)})
                pair = frozenset({a.device, b.device})
                if key in seen:  # the other side of the same link
                    continue
                if pair in linked and not linked[pair].another_cable(a, b):
                    continue  # a better source has this cable
                seen.add(key)
                new_pairs.setdefault(pair, _Pair()).add(a, b)
                # LLDP doesn't say copper or fiber; copper is a placeholder until the ifType mapping
                links.append(
                    LinkRecord(
                        a=a,
                        b=b,
                        medium="copper",
                        speed_mbps=local.speed_mbps if local else None,
                        origin=n.origin if n.origin.startswith("checkmk_") else "snmp",  # type: ignore[arg-type]
                        protocol=PROTOCOL.get(n.origin, "lldp"),
                        learned_from=d.name,
                    )
                )
        for pair, found in new_pairs.items():  # within one rank, parallel links all stay
            known = linked.setdefault(pair, _Pair())
            known.ports |= found.ports
            known.all_named &= found.all_named
    return links + endpoint_links(devices, links)


# A port with more MACs than this behind it leads to more than one device (an uplink, a hypervisor,
# an unmanaged switch): which endpoint is on it can't be told.
EDGE_MAX_MACS = 4


def endpoint_links(
    devices: list[live_snmp.LiveDevice], links: list[LinkRecord]
) -> list[LinkRecord]:
    """Devices no neighbor protocol links (servers, cameras, VMs' hosts...), on the access port of
    the switch that learned their MAC: their IP -> MAC from any ARP table, then the MAC tables.

    A port is an access port when no LLDP/CDP neighbor and no link is on it, and few MACs are
    learned there. When the MAC is on access ports of more than one switch, nothing is drawn."""
    arp: dict[str, tuple[str, str | None]] = {}  # IP -> (MAC, the device whose ARP table has it)
    for d in devices:
        for ip, found in d.arp.items():
            arp.setdefault(ip, (found, d.name))
    linked_names = {end.device for link in links for end in (link.a, link.b)}
    linked_ports = {(end.device, ifkey(end.port)) for link in links for end in (link.a, link.b)}
    # MAC -> [(switch, its port, MACs on that port)] for access ports only
    seen_on: dict[str, list[tuple[live_snmp.LiveDevice, live_snmp.Port, int]]] = {}
    for sw in devices:
        if not sw.fdb or not sw.name:
            continue
        ports = {p.index: p for p in sw.ports}
        per_port: dict[str, list[str]] = {}
        for found, if_index in sw.fdb:
            per_port.setdefault(if_index, []).append(found)
        uplinks = {n.local_port for n in sw.neighbors}
        for if_index, macs in per_port.items():
            port = ports.get(if_index)
            if port is None or if_index in uplinks or len(macs) > EDGE_MAX_MACS:
                continue
            if (sw.name, ifkey(port.name)) in linked_ports:
                continue
            for found in macs:
                seen_on.setdefault(found, []).append((sw, port, len(macs)))
    out = []
    for d in devices:
        if not d.name or d.name in linked_names or d.fdb:
            continue  # linked already, or a switch itself
        found_mac, arp_from = arp.get(d.ip, ("", None))
        where = seen_on.get(found_mac, [])
        where = [w for w in where if w[0] is not d]
        if len({w[0].ip for w in where}) != 1:
            continue  # not found, or on more than one switch
        sw, port, _ = min(where, key=lambda w: w[2])
        out.append(
            LinkRecord(
                a=LinkEnd(device=sw.name or sw.ip, port=port.name),
                b=LinkEnd(device=d.name, port="?"),  # the endpoint's NIC isn't known
                medium="copper",
                speed_mbps=port.speed_mbps,
                origin="snmp_fdb",
                protocol="mac_table",
                learned_from=sw.name,
                arp_from=arp_from,
            )
        )
    return out


class LiveLinks:
    source: Source = "live"

    def __init__(self, ingest_dir: str) -> None:
        self.ingest_dir = ingest_dir

    def links(self) -> list[LinkRecord]:
        return links_from(live_snmp.snapshot(self.ingest_dir))


class CombinedLinks:
    """Demo links plus live ones; labelled "demo" like the combined inventory."""

    source: Source = "demo"

    def __init__(self, demo: LinkSource, live: LinkSource) -> None:
        self.demo = demo
        self.live = live

    def links(self) -> list[LinkRecord]:
        return self.demo.links() + self.live.links()
