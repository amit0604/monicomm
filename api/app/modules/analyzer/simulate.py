"""Change impact simulation: pure, no I/O (plans/change-impact/plan.md, Phase 1 and 2).

Applies one or more changes to a copy of the topology (links or nodes taken away, links added or
left with less capacity), then answers: who loses the path to core, where does the removed links'
traffic go and how full does that make the links it moves onto, which single points of failure
appear or go away, how risky is it, when is the quietest hour, and how to roll back.
"""

import secrets
from dataclasses import dataclass, field
from datetime import UTC, datetime

from app.core import graph
from app.core.snmp_names import ifkey
from app.modules.analyzer.models import (
    Affected,
    Change,
    End,
    Link,
    LinkLoad,
    Node,
    Report,
    Reroute,
    Spof,
    Topology,
    UnknownTarget,
    Window,
)


def _end(e: End) -> str:
    return f"{e.device} {e.interface}" if e.interface else e.device


def _label(link: Link) -> str:
    return f"{_end(link.a)} ↔ {_end(link.b)}"


def _graph(nodes: set[str], links: list[Link]) -> graph.Adjacency:
    return graph.adjacency(nodes, ((x.a.device, x.b.device, x.id) for x in links))


def _hops(nodes: set[str], links: list[Link], cores: set[str]) -> dict[str, int]:
    """Hop distance to the nearest core node, for every node that has a path to core."""
    return graph.hops(_graph(nodes, links), cores)


def _reach(nodes: set[str], links: list[Link], cores: set[str]) -> set[str]:
    return set(_hops(nodes, links, cores))


def _n(count: int, word: str) -> str:
    return f"{count} {word}{'s' * (count != 1)}"


def _path(nodes: set[str], links: list[Link], src: str, dst: set[str]) -> list[str]:
    """Link ids of the shortest path (by hops) from src to the nearest node in dst."""
    found = graph.shortest_path(_graph(nodes, links), src, dst)
    return [link_id for _, _, link_id in found[1]] if found else []


def _without(links: list[Link], link_id: str) -> list[Link]:
    return [x for x in links if x.id != link_id]


def _new_spofs(before, after, cores: set[str], labels: dict[str, Link]) -> list[Spof]:
    # ponytail: brute force, O(V*(V+E)). Tarjan bridges/articulation points is the upgrade
    # when topologies get large.
    (b_nodes, b_links), (a_nodes, a_links) = before, after
    base = _reach(a_nodes, a_links, cores)
    out = []
    for node in sorted(a_nodes):
        lost = base - {node} - _reach(a_nodes - {node}, a_links, cores)
        cut_before = b_nodes - {node} - _reach(b_nodes - {node}, b_links, cores)
        if lost - cut_before:
            out.append(Spof(kind="node", id=node, label=node))
    for link in a_links:
        lost = base - _reach(a_nodes, _without(a_links, link.id), cores)
        cut_before = b_nodes - _reach(b_nodes, _without(b_links, link.id), cores)
        if lost - cut_before:
            out.append(Spof(kind="link", id=link.id, label=_label(labels[link.id])))
    return out


def _resolved_spofs(before, after, cores: set[str], labels: dict[str, Link]) -> list[Spof]:
    """Nodes and links that were a single point of failure and, after the change, no longer cut
    off what they used to (that part of the network now has another way to core)."""
    (b_nodes, b_links), (a_nodes, a_links) = before, after
    b_reach, a_reach = _reach(b_nodes, b_links, cores), _reach(a_nodes, a_links, cores)

    def gone_for_good(lost_before: set[str], lost_after: set[str]) -> bool:
        # what it used to cut is still reachable after the change, and it no longer cuts any of it
        return bool(lost_before) and lost_before <= a_reach and not lost_before & lost_after

    out = []
    for node in sorted(b_nodes & a_nodes):
        lost_b = b_reach - {node} - _reach(b_nodes - {node}, b_links, cores)
        lost_a = a_reach - {node} - _reach(a_nodes - {node}, a_links, cores)
        if gone_for_good(lost_b, lost_a):
            out.append(Spof(kind="node", id=node, label=node))
    kept = {x.id for x in a_links}
    for link in b_links:
        if link.id not in kept:
            continue
        lost_b = b_reach - _reach(b_nodes, _without(b_links, link.id), cores)
        lost_a = a_reach - _reach(a_nodes, _without(a_links, link.id), cores)
        if gone_for_good(lost_b, lost_a):
            out.append(Spof(kind="link", id=link.id, label=_label(labels[link.id])))
    return out


def _rollback(dev: str, ifname: str | None, vendor: str | None) -> str:
    if ifname is None:
        return (
            f"Power {dev} back on / roll back the replacement and confirm all links come back up."
        )
    if vendor == "Cisco":
        how = f"Cisco: interface {ifname}, then no shutdown"
    elif vendor == "Juniper":
        how = f"Juniper: delete interfaces {ifname} disable, then commit"
    else:
        how = "bring the port administratively up"
    return f"Re-enable {ifname} on {dev} ({how}) and confirm the link comes back up."


def _spof_text(spofs: list[Spof]) -> str:
    """'4 new single points of failure (DEMO-core-sw-02, 1 more device and 2 links)'."""
    if not spofs:
        return "no new single points of failure"
    nodes = [s.id for s in spofs if s.kind == "node"]
    parts = nodes[:1]  # one name keeps the sentence short; the full list is in new_spofs
    if len(nodes) > 1:
        parts.append(_n(len(nodes) - 1, "more device"))
    n_links = len(spofs) - len(nodes)
    if n_links:
        parts.append(_n(n_links, "link"))
    names = parts[0] if len(parts) == 1 else f"{', '.join(parts[:-1])} and {parts[-1]}"
    plural = "s" * (len(spofs) > 1)
    return f"{len(spofs)} new single point{plural} of failure ({names})"


@dataclass
class _Applied:
    """What the changes do to the topology, in the order they were given."""

    down: list[Node] = field(default_factory=list)
    removed: dict[str, Link] = field(default_factory=dict)
    added: list[Link] = field(default_factory=list)
    factor: dict[str, float] = field(default_factory=dict)  # link id -> capacity left (0..1)
    titles: list[str] = field(default_factory=list)
    rollbacks: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    unknowns: list[str] = field(default_factory=list)


def _node(nodes: dict[str, Node], device: str) -> Node:
    node = nodes.get(device)
    if node is None:
        raise UnknownTarget(f"unknown device: {device}")
    return node


def _iface(node: Node, name: str | None) -> str | None:
    """The node's own name for an interface ("Gi1/0/2" finds "GigabitEthernet1/0/2")."""
    if not name:
        return None
    key = ifkey(name)
    found = next((i for i in node.interfaces if ifkey(i) == key), None)
    if found is None:
        raise UnknownTarget(f"unknown interface on {node.id}: {name}")
    return found


def _take_down(topo: Topology, out: _Applied, node: Node) -> None:
    if node not in out.down:
        out.down.append(node)
    for x in topo.links:
        if node.id in (x.a.device, x.b.device):
            out.removed.setdefault(x.id, x)
    if node.role == "core":
        out.warnings.append(f"{node.id} is a core device.")


def _apply(topo: Topology, changes: list[Change]) -> _Applied:
    nodes = {n.id: n for n in topo.nodes}
    by_id = {x.id: x for x in topo.links}
    out = _Applied()

    def link_of(change: Change) -> Link:
        link = by_id.get(change.link or "")
        if link is None:
            raise UnknownTarget(f"unknown link: {change.link}")
        return link

    for change in changes:
        if change.kind == "interface_down":
            node = _node(nodes, change.device)
            ifname = _iface(node, change.interface)
            key = ifkey(ifname)
            hit = [
                x
                for x in topo.links
                if any(e.device == node.id and ifkey(e.interface) == key for e in (x.a, x.b))
            ]
            if not hit:
                out.unknowns.append(
                    f"No neighbor link known on {change.device} {ifname}; "
                    "what is behind it is unknown."
                )
            for x in hit:
                out.removed.setdefault(x.id, x)
            if node.role == "core":
                out.warnings.append(f"{node.id} is a core device.")
            out.titles.append(f"Shut {ifname} on {change.device}")
            out.rollbacks.append(_rollback(change.device, ifname, node.vendor))
        elif change.kind == "device_down":
            node = _node(nodes, change.device)
            _take_down(topo, out, node)
            out.titles.append(f"Take {change.device} down (reboot / replace)")
            out.rollbacks.append(_rollback(change.device, None, node.vendor))
        elif change.kind == "site_down":
            wanted = (change.site or "").strip().lower()
            members = [n for n in topo.nodes if (n.site or "").strip().lower() == wanted]
            if not members:
                raise UnknownTarget(f"unknown site: {change.site}")
            site = members[0].site
            for node in members:
                _take_down(topo, out, node)
            out.titles.append(f"Site down: {site} ({_n(len(members), 'device')})")
            out.rollbacks.append(
                f"Restore power / the WAN at {site} and confirm its "
                f"{_n(len(members), 'device')} and their links come back up."
            )
        elif change.kind == "link_degraded":
            link = link_of(change)
            pct = change.capacity_pct or 100
            out.factor[link.id] = min(out.factor.get(link.id, 1.0), pct / 100)
            out.titles.append(f"{_label(link)} at {pct}% capacity")
            out.rollbacks.append(
                f"Bring {_label(link)} back to full capacity (check optics, errors and "
                "speed / duplex) and confirm its utilization drops."
            )
        elif change.kind == "link_remove":
            link = link_of(change)
            out.removed.setdefault(link.id, link)
            out.titles.append(f"Remove the link {_label(link)}")
            out.rollbacks.append(f"Reconnect {_label(link)} and confirm the link comes back up.")
        else:  # link_add
            a, b = _node(nodes, change.device), _node(nodes, change.peer or "")
            new = Link(
                id=f"new-{len(out.added) + 1}",
                a=End(device=a.id, interface=_iface(a, change.interface)),
                b=End(device=b.id, interface=_iface(b, change.peer_interface)),
                capacity_mbps=change.capacity_mbps,
                util_pct=0.0 if change.capacity_mbps else None,
            )
            out.added.append(new)
            if not change.capacity_mbps:
                out.unknowns.append(
                    f"capacity of the new link {_label(new)} not given: "
                    "load moved onto it can't be sized"
                )
            out.titles.append(f"Add a link {_label(new)}")
            out.rollbacks.append(
                f"Planning only: if the new link {_label(new)} causes trouble, shut it again."
            )
    return out


def _title(titles: list[str]) -> str:
    if len(titles) <= 2:
        return " + ".join(titles)
    return f"{titles[0]} + {_n(len(titles) - 1, 'more change')}"


def simulate(topo: Topology, change: Change | list[Change], util_warn: float = 0.8) -> Report:
    """`util_warn` = MONICOMM_LINK_UTIL_WARN (0.8 = 80 %); 100 % or more is critical.

    Several changes are applied together, as in one maintenance window."""
    changes = change if isinstance(change, list) else [change]
    if not changes:
        raise ValueError("no change to simulate")
    nodes = {n.id: n for n in topo.nodes}
    by_id = {link.id: link for link in topo.links}
    applied = _apply(topo, changes)
    unknowns, warnings = applied.unknowns, applied.warnings

    down_ids = {n.id for n in applied.down}
    gone = set(applied.removed)
    b_nodes, b_links = set(nodes), list(topo.links)
    a_nodes = set(nodes) - down_ids
    # After the change: removed links gone, degraded ones with less capacity (the same traffic
    # fills more of it), new links added between devices that are still up.
    after_links: list[Link] = []
    for x in topo.links:
        if x.id in gone:
            continue
        f = applied.factor.get(x.id)
        if f is not None:
            x = x.model_copy(
                update={
                    "capacity_mbps": None if x.capacity_mbps is None else x.capacity_mbps * f,
                    "util_pct": None if x.util_pct is None else x.util_pct / f,
                }
            )
        after_links.append(x)
    after_links += [x for x in applied.added if x.a.device in a_nodes and x.b.device in a_nodes]
    a_links = after_links
    after_by_id = {x.id: x for x in a_links}
    labels = {**by_id, **{x.id: x for x in applied.added}}

    # Reachability to core, before vs after (only losses caused by this change count).
    cores = {n.id for n in topo.nodes if n.role == "core"}
    if not cores:
        unknowns.append("no core device known: reachability can't be judged")
    elif not cores & a_nodes:
        warnings.append("No core device remains: everything is unreachable.")
    hops_before = _hops(b_nodes, b_links, cores)
    reach_before = set(hops_before)
    reach_after = _reach(a_nodes, a_links, cores)
    affected: list[Affected] = []
    for n in applied.down + [nodes[x] for x in sorted((reach_before & a_nodes) - reach_after)]:
        if n.id in down_ids:
            detail, status = "taken down by this change", "warning"
        else:
            detail, status = "loses connectivity to core", "critical"
        affected.append(Affected(kind="node", id=n.id, label=n.id, detail=detail, status=status))
        if n.endpoints:
            label = f"{n.endpoints} hosts behind {n.id}"
            detail = "lose connectivity to core"
            affected.append(
                Affected(kind="endpoints", id=n.id, label=label, detail=detail, status="critical")
            )
        for svc in n.services:
            affected.append(
                Affected(
                    kind="service",
                    id=f"{svc}@{n.id}",
                    label=f"{svc} on {n.id}",
                    detail="service unreachable",
                    status="critical",
                )
            )

    # Reroute: a removed link's load moves from its end farther from core (before the change;
    # tie -> b; an end that is down doesn't send anything) along the shortest remaining path to
    # the nearest core.
    # ponytail: traffic assumed to head to core; real flow destinations need NetFlow
    extra: dict[str, float] = {}  # known load added per link
    partly_unknown: set[str] = set()  # links that also got load we can't size
    final: dict[str, LinkLoad] = {}
    rerouted: set[str] = set()
    reroutes: list[Reroute] = []
    far = float("inf")

    def before_util(lid: str) -> float | None:
        return by_id[lid].util_pct if lid in by_id else after_by_id[lid].util_pct

    for link in applied.removed.values():
        a_down, b_down = link.a.device in down_ids, link.b.device in down_ids
        if a_down and b_down:
            continue
        if a_down or b_down:
            src = link.b.device if a_down else link.a.device
        else:
            a_hops, b_hops = (hops_before.get(e.device, far) for e in (link.a, link.b))
            src = link.a.device if a_hops > b_hops else link.b.device
        if src not in reach_after or src in cores:
            continue
        via = _path(a_nodes, a_links, src, cores)
        load = None
        if link.util_pct is None or not link.capacity_mbps:
            unknowns.append(f"utilization of {link.id} ({_label(link)}) not polled")
        else:
            load = round(link.util_pct / 100 * link.capacity_mbps, 1)
        after = []
        for lid in via:
            alt = after_by_id[lid]
            util_after = None
            if alt.util_pct is None or not alt.capacity_mbps:
                unknowns.append(f"utilization of {lid} ({_label(alt)}) not polled")
                partly_unknown.add(lid)
            else:
                if load is None:
                    partly_unknown.add(lid)
                else:
                    extra[lid] = extra.get(lid, 0.0) + load
                util_after = round(alt.util_pct + extra.get(lid, 0.0) / alt.capacity_mbps * 100, 1)
            final[lid] = LinkLoad(
                link=lid, label=_label(alt), util_before=before_util(lid), util_after=util_after
            )
            rerouted.add(lid)
            after.append(final[lid])
        reroutes.append(Reroute(link=link.id, via=via, load_mbps=load, after=after))

    # A degraded link carries the same traffic on less capacity, even if nothing reroutes onto it.
    for lid in applied.factor:
        if lid in gone or lid in final:
            continue
        alt = after_by_id[lid]
        if alt.util_pct is None:
            unknowns.append(f"utilization of {lid} ({_label(alt)}) not polled")
            partly_unknown.add(lid)
        final[lid] = LinkLoad(
            link=lid,
            label=_label(alt),
            util_before=by_id[lid].util_pct,
            util_after=None if alt.util_pct is None else round(alt.util_pct, 1),
        )

    over_warn = over_100 = 0
    for la in final.values():  # known load only grows, so the last value per link is the total
        unsure = la.link in partly_unknown
        why = "after reroute" if la.link in rerouted else "after the change"
        if la.link in applied.factor:
            why += f" at {round(applied.factor[la.link] * 100)}% capacity"
        status = graph.util_status(
            None if la.util_after is None else la.util_after / 100, util_warn
        )
        if status in ("warning", "critical"):
            detail = f"{la.util_before}% → {la.util_after}% {why}"
            detail += " plus load of unknown size" if unsure and la.link in rerouted else ""
            over_warn += 1
            over_100 += status == "critical"
        elif unsure:
            status, detail = "neutral", f"utilization {why} unknown"
        else:
            continue
        affected.append(
            Affected(kind="link", id=la.link, label=la.label, detail=detail, status=status)
        )
    for lid in sorted(partly_unknown & rerouted):
        unknowns.append(f"load moved onto {lid} is partly unknown")

    before, after_state = (b_nodes, b_links), (a_nodes, a_links)
    new_spofs = _new_spofs(before, after_state, cores, labels)
    resolved = _resolved_spofs(before, after_state, cores, labels) if cores else []

    # Quietest hour over every existing link this change touches (new links have no history).
    touched = [by_id[x] for x in dict.fromkeys([*gone, *final]) if x in by_id]
    window_links = [x for x in touched if x.hourly_util_pct]
    unknowns += [f"no traffic history for {x.id}" for x in touched if not x.hourly_util_pct]
    window = None
    if window_links:
        means = [
            sum(x.hourly_util_pct[h] for x in window_links) / len(window_links) for h in range(24)
        ]
        h = means.index(min(means))
        window = Window(start_hour=h, end_hour=(h + 1) % 24, avg_util_pct=round(means[h], 1))
    elif touched or any(c.kind != "link_add" for c in changes):  # adding only touches nothing
        unknowns.append("no hourly utilization history for the affected links")

    def has(kind: str) -> bool:
        return any(a.kind == kind and a.status == "critical" for a in affected)

    if has("node") or has("service") or over_100:
        risk = "high"
    elif has("endpoints") or over_warn or new_spofs or unknowns:
        risk = "medium"
    else:
        risk = "low"

    n_lost = sum(a.kind == "node" and a.status == "critical" for a in affected)
    hosts = sum(nodes[a.id].endpoints for a in affected if a.kind == "endpoints")
    summary = (
        f"{_n(n_lost, 'device')} and {_n(hosts, 'host')} cut off from core; "
        f"{_n(len(reroutes), 'link')} rerouted ({over_warn} at {util_warn * 100:g}% or more); "
        f"{_spof_text(new_spofs)}"
    )
    if resolved:
        summary += f"; removes {_n(len(resolved), 'single point')} of failure"
    now = datetime.now(UTC)
    return Report(
        id=f"imp-{now:%Y%m%d}-{secrets.token_hex(3)}",
        created_at=now,
        source=topo.source,
        data_as_of=topo.as_of,
        change=changes[0],
        changes=changes,
        title=_title(applied.titles),
        risk=risk,
        summary=summary + ".",
        affected=affected,
        reroutes=reroutes,
        new_spofs=new_spofs,
        resolved_spofs=resolved,
        maintenance_window=window,
        rollback="\n".join(dict.fromkeys(applied.rollbacks)),
        warnings=list(dict.fromkeys(warnings)),
        unknowns=list(dict.fromkeys(unknowns)),
        data_used=[
            f"{topo.source} topology as of {topo.as_of.isoformat()}",
            f"{len(topo.nodes)} nodes, {len(topo.links)} links",
        ],
    )
