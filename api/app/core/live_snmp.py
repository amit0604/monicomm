"""Live device state from the collectors' SNMP files (read-only).

Reads the tail of <ingest_dir>/<YYYY-MM-DD>/snmp_metric.jsonl (today's, plus yesterday's when
today's is still short), keeps the newest record per (device, measurement, index) and the one
before it for interfaces, so utilization = delta(HC octets) * 8 / dt / speed. Results are cached
for a few seconds. A missing or empty directory is simply no live devices.

Reachability comes from the collector's ICMP ping rows (measurement `ping`, Telegraf's ping input):
the newest one gives latency, loss and whether the device answers; the failures since its last
answer give "down since".
"""

import json
import re
import time
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from app.core import inventory
from app.core.snmp_names import ifkey, octet_rate

FILE = "snmp_metric.jsonl"
READ_BUDGET = 4 * 1024 * 1024  # bytes read per refresh across today's and yesterday's file
# Rows polled every 5 minutes or slower. On a large network a few minutes of port rows fill
# READ_BUDGET and push these out, so they are looked for further back, and less often.
SLOW = (
    b"snmp_lldp_neighbor",
    b"snmp_lldp_local_port",
    b"snmp_lldp_mgmt",
    b"snmp_ip_addr",
    b"snmp_cdp_neighbor",
    b"snmp_identity",
    b"snmp_entity",
    b"snmp_arp",
    b"snmp_bridge_port",
    b"snmp_qfdb",
    b"snmp_fdb",
)
SLOW_BUDGET = 64 * 1024 * 1024  # bytes scanned for SLOW rows
SLOW_CACHE_S = 60.0
UP_WITHIN_S = 180  # a device is up if its last snmp_system poll is younger than this
LLDP_STALE_S = 120  # neighbors older than the device's newest LLDP poll by more are gone
# ARP (every 5 min) and MAC table rows (every 15 min): older than the newest poll of their table by
# more than this, the entry aged out on the device
TABLE_STALE_S = 600
CACHE_S = 10.0
DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")

if TYPE_CHECKING:
    from app.core.live_state import HostState

Record = dict[str, Any]
_clock = time.time  # wall clock, replaceable in tests


@dataclass
class Port:
    index: str
    name: str
    alias: str | None
    admin_up: bool
    oper_up: bool
    speed_mbps: int | None
    in_errors: int | None
    out_errors: int | None
    in_util_pct: float | None
    out_util_pct: float | None


@dataclass
class Neighbor:
    local_port: str  # the port's ifIndex; for LLDP without its port table, the LLDP port number
    chassis_id: str
    port_id: str
    port_desc: str
    sys_name: str
    # Who reported it: "snmp" (Monicomm's poller, LLDP), "snmp_cdp" (its CDP), or a provider:
    # "checkmk_lldp", "checkmk_cdp", "checkmk_parent" (Checkmk's parent host: a link without ports)
    origin: str = "snmp"
    # False: local_port is an LLDP port number, which need not be the ifIndex (Cisco)
    port_known: bool = True
    addresses: list[str] = field(default_factory=list)  # IPv4 management addresses it announces


@dataclass
class LiveDevice:
    ip: str
    name: str | None
    up: bool
    last_poll_at: datetime | None
    uptime_seconds: int | None = None
    descr: str | None = None
    object_id: str | None = None
    location: str | None = None
    model: str | None = None  # from ENTITY-MIB when the device has it
    serial: str | None = None
    software: str | None = None
    cpu_pct: float | None = None
    memory_pct: float | None = None
    temperature_c: float | None = None
    ports: list[Port] = field(default_factory=list)
    neighbors: list[Neighbor] = field(default_factory=list)
    snmp_seen: bool = False  # any snmp_system row at all (a ping-only host has none)
    reachable: bool | None = None  # newest ping answered; None = not pinged, or too long ago
    ping_ms: float | None = None  # average round trip of the newest ping
    ping_loss_pct: float | None = None
    last_ping_at: datetime | None = None
    down_since: datetime | None = None  # first failed ping since the last answered one
    provider: "HostState | None" = None  # what a monitoring system (Checkmk) says, see live_state
    arp: dict[str, str] = field(default_factory=dict)  # IPv4 -> MAC (aa:bb:cc:dd:ee:ff), ARP table
    fdb: list[tuple[str, str]] = field(default_factory=list)  # (MAC, ifIndex) learned on a port
    own_macs: set[str] = field(default_factory=set)  # its LLDP chassis and bridge MACs
    own_ips: set[str] = field(default_factory=set)  # every IPv4 address it has (ipAddrTable)


@dataclass(frozen=True)
class Ping:
    t: float
    ok: bool
    ms: float | None
    loss: float | None


def _ping(rec: Record, t: float) -> Ping:
    f = rec["fields"]
    loss = _float(f.get("percent_packet_loss"))
    ok = _int(f.get("result_code")) == 0 and (loss is None or loss < 100)
    return Ping(t=t, ok=ok, ms=_float(f.get("average_response_ms")) if ok else None, loss=loss)


def _reachability(dev: LiveDevice, pings: list[Ping], now: float) -> None:
    last = max(pings, key=lambda p: p.t)
    dev.last_ping_at = datetime.fromtimestamp(last.t, UTC)
    dev.ping_loss_pct = last.loss
    if now - last.t >= UP_WITHIN_S:
        return  # the collector stopped pinging it: unknown, not down
    dev.reachable = last.ok
    dev.ping_ms = last.ms
    if not last.ok:
        last_ok = max((p.t for p in pings if p.ok), default=float("-inf"))
        first_fail = min(p.t for p in pings if not p.ok and p.t > last_ok)
        dev.down_since = datetime.fromtimestamp(first_fail, UTC)


def polled_at(rec: Record) -> float | None:
    """Unix seconds. polled_at is Unix ms; tolerate seconds, ISO strings and the timestamp field."""
    for value in (rec.get("polled_at"), rec.get("timestamp")):
        if isinstance(value, bool):
            continue
        if isinstance(value, int | float):
            return value / 1000 if value > 1e11 else float(value)
        if isinstance(value, str) and value:
            try:
                return float(value) / 1000 if value.isdigit() else _iso(value)
            except ValueError:
                continue
    return None


def _iso(value: str) -> float:
    text = value.replace("Z", "+00:00")
    # Python's fromisoformat takes at most 6 fractional digits; collectors send 9
    text = re.sub(r"(\.\d{6})\d+", r"\1", text)
    ts = datetime.fromisoformat(text)
    return (ts if ts.tzinfo else ts.replace(tzinfo=UTC)).timestamp()


def _int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _float(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _str(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _util(new: Record, old: Record | None, key: str, speed: int | None) -> float | None:
    if old is None or not speed:
        return None
    a, b = _int(old["fields"].get(key)), _int(new["fields"].get(key))
    if a is None or b is None:
        return None
    bps = octet_rate(old["_t"], a, new["_t"], b)  # None on a counter reset or wrap
    return None if bps is None else round(min(bps / (speed * 1e6) * 100, 100.0), 1)


def _port(new: Record, old: Record | None) -> Port:
    f, tags = new["fields"], new["tags"]
    index = _str(tags.get("index"))
    speed = _int(f.get("ifHighSpeed")) or None
    return Port(
        index=index,
        name=_str(tags.get("ifName")) or _str(f.get("ifName")) or _str(f.get("ifDescr")) or index,
        alias=_str(f.get("ifAlias")) or _str(tags.get("ifAlias")) or None,
        admin_up=_int(f.get("ifAdminStatus")) == 1,
        oper_up=_int(f.get("ifOperStatus")) == 1,
        speed_mbps=speed,
        in_errors=_int(f.get("ifInErrors")),
        out_errors=_int(f.get("ifOutErrors")),
        in_util_pct=_util(new, old, "ifHCInOctets", speed),
        out_util_pct=_util(new, old, "ifHCOutOctets", speed),
    )


def _max(values: Iterable[float | None]) -> float | None:
    seen = [v for v in values if v is not None]
    return max(seen) if seen else None


def _metrics(dev: LiveDevice, recs: dict[str, list[Record]]) -> None:
    cisco = recs.get("snmp_cisco_cpu", [])
    dev.cpu_pct = _max(_float(r["fields"].get("cpmCPUTotal5minRev")) for r in cisco)
    mem = []
    for r in cisco:
        used, free = (
            _float(r["fields"].get("cpmCPUMemoryUsed")),
            _float(r["fields"].get("cpmCPUMemoryFree")),
        )
        if used is not None and free is not None and used + free > 0:
            mem.append(round(used / (used + free) * 100, 1))
    dev.memory_pct = _max(mem)
    juniper = recs.get("snmp_juniper_operating", [])
    if juniper:
        dev.cpu_pct = _max(
            [dev.cpu_pct, *(_float(r["fields"].get("jnxOperatingCPU")) for r in juniper)]
        )
        buffers = (_float(r["fields"].get("jnxOperatingBuffer")) for r in juniper)
        dev.memory_pct = _max([dev.memory_pct, *buffers])
        temps = (_float(r["fields"].get("jnxOperatingTemp")) for r in juniper)
        dev.temperature_c = _max(t for t in temps if t)  # 0 = component has no sensor


def _entity(dev: LiveDevice, recs: list[Record]) -> None:
    def has_model(r: Record) -> bool:
        return bool(_str(r["fields"].get("entPhysicalModelName")))

    chassis = [r for r in recs if _int(r["fields"].get("entPhysicalClass")) == 3]
    best = next((r for r in chassis + recs if has_model(r)), None)
    if best is not None:
        f = best["fields"]
        dev.model = _str(f.get("entPhysicalModelName")) or None
        dev.serial = _str(f.get("entPhysicalSerialNum")) or None
        dev.software = _str(f.get("entPhysicalSoftwareRev")) or None


def _lldp_ports(recs: list[Record], ports: list[Port]) -> dict[str, str]:
    """LLDP port number -> ifIndex, from the device's own LLDP port table (lldpLocPortTable)."""
    by_name = {k: p.index for p in ports for k in (ifkey(p.alias), ifkey(p.name)) if k}
    indexes = {p.index for p in ports}
    out = {}
    for r in recs:
        names = (_str(r["fields"].get("lldpLocPortId")), _str(r["fields"].get("lldpLocPortDesc")))
        found = next((by_name[k] for n in names if (k := ifkey(n)) in by_name), None)
        # Junos gives the ifIndex itself as the port id
        found = found or (names[0] if names[0] in indexes else None)
        if found:
            out[_str(r["tags"].get("index"))] = found
    return out


def _lldp_addresses(recs: list[Record]) -> dict[tuple[str, str], list[str]]:
    """(LLDP port number, remote index) -> IPv4 management addresses, from lldpRemManAddrTable.
    The index is timeMark.localPortNum.remIndex.addrSubtype.addrLen.address."""
    out: dict[tuple[str, str], list[str]] = {}
    for r in _fresh(recs):
        parts = _str(r["tags"].get("index")).split(".")
        if len(parts) != 9 or parts[3] != "1" or parts[4] != "4":
            continue  # IPv4 only
        found = _ipv4(parts[5:9])
        if found:
            out.setdefault((parts[1], parts[2]), []).append(found)
    return out


def _ipv4(octets: list[str]) -> str | None:
    values = [_int(o) for o in octets]
    if len(values) != 4 or any(v is None or not 0 <= v <= 255 for v in values):
        return None
    found = ".".join(str(v) for v in values)
    return None if found.startswith(("0.", "127.")) or found == "255.255.255.255" else found


def _own_ips(recs: list[Record]) -> set[str]:
    """ipAddrTable rows; the index is the address."""
    out = set()
    for r in _fresh(recs):
        found = _ipv4(_str(r["tags"].get("index")).split("."))
        if found:
            out.add(found)
    return out


def _neighbors(
    recs: list[Record],
    lldp_ports: dict[str, str],
    addresses: dict[tuple[str, str], list[str]] | None = None,
) -> list[Neighbor]:
    if not recs:
        return []
    newest = max(r["_t"] for r in recs)
    out = []
    for r in recs:
        if r["_t"] < newest - LLDP_STALE_S:
            continue
        parts = _str(r["tags"].get("index")).split(".")
        f = r["fields"]
        num = parts[1] if len(parts) >= 3 else parts[0]
        rem = parts[2] if len(parts) >= 3 else ""
        out.append(
            Neighbor(
                local_port=lldp_ports.get(num, num),
                port_known=num in lldp_ports,
                chassis_id=_str(f.get("lldpRemChassisId")),
                port_id=_str(f.get("lldpRemPortId")),
                port_desc=_str(f.get("lldpRemPortDesc")),
                sys_name=_str(f.get("lldpRemSysName")),
                addresses=(addresses or {}).get((num, rem), []),
            )
        )
    return out


def _cdp_neighbors(recs: list[Record]) -> list[Neighbor]:
    """cdpCacheTable rows; the index is ifIndex.deviceIndex, so the local port is the ifIndex."""
    newest = max((r["_t"] for r in recs), default=0.0)
    out = []
    for r in recs:
        f = r["fields"]
        # NX-OS sends "name(serial)" as the device id
        name = _str(f.get("cdpCacheDeviceId")).split("(")[0].strip()
        address = _str(f.get("cdpCacheAddress"))
        if r["_t"] < newest - LLDP_STALE_S or not (name or address):
            continue
        out.append(
            Neighbor(
                local_port=_str(r["tags"].get("index")).split(".")[0],
                chassis_id=address,
                port_id=_str(f.get("cdpCacheDevicePort")),
                port_desc="",
                sys_name=name,
                origin="snmp_cdp",
            )
        )
    return out


def _fresh(recs: list[Record]) -> list[Record]:
    newest = max((r["_t"] for r in recs), default=0.0)
    return [r for r in recs if r["_t"] >= newest - TABLE_STALE_S]


HEX = re.compile(r"^[0-9a-f]{12}$")


def mac(value: Any) -> str | None:
    """'00:50:56:AB:CD:EF', '0050.56ab.cdef' or '00-50-56-ab-cd-ef' -> '00:50:56:ab:cd:ef'."""
    raw = re.sub(r"[^0-9a-f]", "", _str(value).lower())
    if not HEX.match(raw) or raw == "0" * 12:
        return None
    return ":".join(raw[i : i + 2] for i in range(0, 12, 2))


def _mac_from_index(parts: list[str]) -> str | None:
    """The last six parts of a table index are the MAC's octets, in decimal."""
    octets = [_int(p) for p in parts[-6:]]
    if len(octets) != 6 or any(o is None or not 0 <= o <= 255 for o in octets):
        return None
    return mac("".join(f"{o:02x}" for o in octets))  # type: ignore[str-format]


def _arp(recs: list[Record]) -> dict[str, str]:
    """ipNetToMediaTable rows; type 2 = invalid. Index = ifIndex.a.b.c.d."""
    out = {}
    for r in _fresh(recs):
        f = r["fields"]
        if _int(f.get("ipNetToMediaType")) == 2:
            continue
        ip = _str(f.get("ipNetToMediaNetAddress")) or ".".join(
            _str(r["tags"].get("index")).split(".")[1:]
        )
        found = mac(f.get("ipNetToMediaPhysAddress"))
        if ip and found:
            out[ip] = found
    return out


def _fdb(recs: dict[str, list[Record]]) -> list[tuple[str, str]]:
    """Learned MACs per port, from Q-BRIDGE or else BRIDGE-MIB; bridge ports mapped to ifIndex."""
    bridge = {}
    for r in recs.get("snmp_bridge_port", []):
        if_index = _int(r["fields"].get("dot1dBasePortIfIndex"))
        if if_index is not None:
            bridge[_str(r["tags"].get("index"))] = str(if_index)
    out: set[tuple[str, str]] = set()
    for table, port_f, status_f in (
        ("snmp_qfdb", "dot1qTpFdbPort", "dot1qTpFdbStatus"),
        ("snmp_fdb", "dot1dTpFdbPort", "dot1dTpFdbStatus"),
    ):
        for r in _fresh(recs.get(table, [])):
            f = r["fields"]
            if _int(f.get(status_f)) != 3:  # learned; not self, mgmt or other
                continue
            found = _mac_from_index(_str(r["tags"].get("index")).split("."))
            if_index = bridge.get(str(_int(f.get(port_f))))
            if found and if_index:
                out.add((found, if_index))
        if out:
            break  # Q-BRIDGE has every VLAN; BRIDGE-MIB only when it's all there is
    return sorted(out)


def build(
    lines: Iterable[str], now: float | None = None, allowed: frozenset[str] | None = None
) -> list[LiveDevice]:
    """Turn snmp_metric lines into one LiveDevice per source IP. Bad lines are skipped, and so are
    lines from collectors that aren't registered (`allowed`, see app.core.inventory)."""
    now = _clock() if now is None else now
    latest: dict[tuple[str, str, str], Record] = {}
    previous: dict[tuple[str, str, str], Record] = {}  # snmp_interface only
    pings: dict[str, list[Ping]] = {}  # every ping row in the window, for "down since"
    for line in lines:
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if not isinstance(rec, dict) or not isinstance(rec.get("fields"), dict):
            continue
        if allowed is not None and rec.get("collector_id") not in allowed:
            continue
        tags = rec.get("tags") if isinstance(rec.get("tags"), dict) else {}
        rec["tags"] = tags
        ip = _str(rec.get("source_ip")) or _str(tags.get("source"))
        measurement = _str(rec.get("measurement"))
        t = polled_at(rec)
        if not ip or not measurement or t is None:
            continue
        rec["_t"] = t
        if measurement == "ping":
            pings.setdefault(ip, []).append(_ping(rec, t))
        key = (ip, measurement, _str(tags.get("index")))
        old = latest.get(key)
        if old is None or t >= old["_t"]:
            latest[key] = rec
            if old is not None and t > old["_t"] and measurement == "snmp_interface":
                previous[key] = old
        elif measurement == "snmp_interface" and t > previous.get(key, {"_t": -1})["_t"]:
            previous[key] = rec

    by_ip: dict[str, dict[str, list[Record]]] = {}
    for (ip, measurement, _), rec in latest.items():
        by_ip.setdefault(ip, {}).setdefault(measurement, []).append(rec)

    devices = []
    for ip, recs in sorted(by_ip.items()):
        system = max(recs.get("snmp_system", []), key=lambda r: r["_t"], default=None)
        newest = max((r for rs in recs.values() for r in rs), key=lambda r: r["_t"])
        named = system or newest
        name = _str(named["tags"].get("sysName")) or next(
            (
                _str(r["tags"].get("sysName"))
                for rs in recs.values()
                for r in rs
                if r["tags"].get("sysName")
            ),
            "",
        )
        dev = LiveDevice(
            ip=ip,
            name=name or None,
            up=system is not None and now - system["_t"] < UP_WITHIN_S,
            last_poll_at=datetime.fromtimestamp((system or newest)["_t"], UTC),
            snmp_seen=system is not None,
        )
        if ip in pings:
            _reachability(dev, pings[ip], now)
        if system is not None:
            ticks = _int(system["fields"].get("sysUpTime"))
            dev.uptime_seconds = ticks // 100 if ticks is not None else None  # TimeTicks = 1/100 s
        identity = recs.get("snmp_identity")
        if identity:
            f = max(identity, key=lambda r: r["_t"])["fields"]
            dev.descr = _str(f.get("sysDescr")) or None
            dev.object_id = _str(f.get("sysObjectID")) or None
            dev.location = _str(f.get("sysLocation")).strip('" ') or None
            for key in ("lldpLocChassisId", "dot1dBaseBridgeAddress"):
                found = mac(f.get(key))
                if found:
                    dev.own_macs.add(found)
        _entity(dev, recs.get("snmp_entity", []))
        _metrics(dev, recs)
        ports = [
            _port(r, previous.get((ip, "snmp_interface", _str(r["tags"].get("index")))))
            for r in recs.get("snmp_interface", [])
        ]
        dev.ports = sorted(
            ports, key=lambda p: (_int(p.index) is None, _int(p.index) or 0, p.index)
        )
        dev.neighbors = _neighbors(
            recs.get("snmp_lldp_neighbor", []),
            _lldp_ports(recs.get("snmp_lldp_local_port", []), dev.ports),
            _lldp_addresses(recs.get("snmp_lldp_mgmt", [])),
        )
        dev.own_ips = _own_ips(recs.get("snmp_ip_addr", []))
        dev.neighbors += _cdp_neighbors(recs.get("snmp_cdp_neighbor", []))
        dev.arp = _arp(recs.get("snmp_arp", []))
        dev.fdb = _fdb(recs)
        devices.append(dev)
    return devices


def _tail(path: Path, budget: int) -> list[str]:
    if budget <= 0 or not path.is_file():
        return []
    size = path.stat().st_size
    start = max(0, size - budget)
    with path.open("rb") as f:
        f.seek(start)
        data = f.read()
    lines = data.decode("utf-8", errors="replace").splitlines()
    return lines[1:] if start > 0 else lines  # the first line was cut by the seek


def read_lines(ingest_dir: str | Path, file: str = FILE) -> list[str]:
    """The newest lines of <ingest>/<day>/<file>, today and yesterday, at most READ_BUDGET bytes."""
    root = Path(ingest_dir)
    if not root.is_dir():
        return []
    days = sorted(p for p in root.iterdir() if p.is_dir() and DAY.match(p.name))[-2:]
    if not days:
        return []
    today = days[-1] / file
    today_size = today.stat().st_size if today.is_file() else 0
    older = _tail(days[0] / file, READ_BUDGET - today_size) if len(days) == 2 else []
    return older + _tail(today, READ_BUDGET)


_slow_cache: dict[str, tuple[float, list[str]]] = {}


def slow_lines(ingest_dir: str | Path) -> list[str]:
    """The SLOW rows in the newest SLOW_BUDGET bytes of today's and yesterday's SNMP files."""
    key = str(ingest_dir)
    hit = _slow_cache.get(key)
    if hit is not None and time.monotonic() - hit[0] < SLOW_CACHE_S:
        return hit[1]
    root, out, budget = Path(ingest_dir), [], SLOW_BUDGET
    days = [p for p in root.iterdir() if p.is_dir() and DAY.match(p.name)] if root.is_dir() else []
    for day in sorted(days, reverse=True)[:2]:
        path = day / FILE
        if budget <= 0 or not path.is_file():
            continue
        size = path.stat().st_size
        with path.open("rb") as f:
            f.seek(max(0, size - budget))  # a line cut by the seek isn't JSON: build() skips it
            out += [
                line.decode("utf-8", errors="replace") for line in f if any(m in line for m in SLOW)
            ]
        budget -= size
    out = _newest_per_row(out)
    _slow_cache[key] = (time.monotonic(), out)
    return out


def _newest_per_row(lines: list[str]) -> list[str]:
    """Only the newest line of each table row (collector, device, table, index): build() keeps
    only those, and the window holds many polls of every ARP and MAC table. Parsing the window
    once a minute here, not every refresh, keeps the api responsive on big sites."""
    newest: dict[tuple[str, str, str, str], tuple[float, str]] = {}
    for line in lines:
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if not isinstance(rec, dict):
            continue
        tags = rec.get("tags") if isinstance(rec.get("tags"), dict) else {}
        t = polled_at(rec)
        if t is None:
            continue
        row = (
            _str(rec.get("collector_id")),
            _str(rec.get("source_ip")) or _str(tags.get("source")),
            _str(rec.get("measurement")),
            _str(tags.get("index")),
        )
        if (old := newest.get(row)) is None or t >= old[0]:
            newest[row] = (t, line)
    return [line for _, line in newest.values()]


_cache: dict[str, tuple[float, list[LiveDevice]]] = {}


def snapshot(ingest_dir: str | Path) -> list[LiveDevice]:
    """Current live devices, re-read at most every CACHE_S seconds. Never raises on bad data."""
    key = str(ingest_dir)
    hit = _cache.get(key)
    if hit is not None and time.monotonic() - hit[0] < CACHE_S:
        return hit[1]
    try:
        devices = build(slow_lines(key) + read_lines(key), allowed=inventory.allowed_collectors())
    except OSError:
        devices = []
    from app.core import live_state  # imports this module

    devices = with_providers(devices, live_state.snapshot(key))
    _cache[key] = (time.monotonic(), devices)
    return devices


def with_providers(devices: list[LiveDevice], hosts: "dict[str, HostState]") -> list[LiveDevice]:
    """Add monitoring-system hosts: on a device SNMP already knows (same IP) as extra facts, else as
    a device of its own whose reachability is the provider's host state. Never merged silently: the
    SNMP view stays as it is and the provider's view is kept next to it."""
    by_ip = {d.ip: d for d in devices}
    out = list(devices)
    for ip, h in sorted(hosts.items()):
        if (d := by_ip.get(ip)) is None:
            up = h.state == "up"
            d = LiveDevice(
                ip=ip,
                name=h.host,
                up=False,
                last_poll_at=h.observed_at,
                reachable=up,
                down_since=None if up else h.since,
            )
            out.append(d)
        d.provider = h
        d.neighbors = d.neighbors + [_provider_neighbor(d, h.provider_type, x) for x in h.links]
    return out


def _provider_neighbor(d: LiveDevice, provider_type: str, link: Any) -> Neighbor:
    """A provider's link as a neighbor of `d`, so the Mapper and Analyzer read it like LLDP. A local
    port name the device's own ports know becomes that port's index (its full name and load)."""
    local = link.local_port or "?"
    key = ifkey(local)
    for p in d.ports:
        if key and key in (ifkey(p.name), ifkey(p.alias)):
            local = p.index
            break
    return Neighbor(
        local_port=local,
        chassis_id=link.neighbor_ip,
        port_id=link.neighbor_port,
        port_desc="",
        sys_name=link.neighbor_name,
        origin=f"{provider_type}_{link.method}",
    )


def clear_cache() -> None:
    _cache.clear()
    _slow_cache.clear()
    from app.core import live_state

    live_state.clear_cache()
