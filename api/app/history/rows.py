"""Turn one collector record into history rows. Pure: no I/O.

SNMP counters become rates using the previous sample of the same interface (kept in `Rates`); the
first sample after a start, a counter reset or a wrap gives no rate. Metric names are the catalog's
(app/history/catalog.py).
"""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from app.core.live_snmp import polled_at
from app.core.snmp_names import octet_rate
from app.modules.investigator.events import parse_event

MAX_MESSAGE = 1000  # characters of an event kept in the database


@dataclass(frozen=True)
class MetricRow:
    time: datetime
    device_ip: str
    metric: str
    instance: str
    value: float


@dataclass(frozen=True)
class EventRow:
    time: datetime
    device_ip: str
    kind: str
    type: str
    severity: str
    message: str


@dataclass
class Rates:
    """The previous counter reading per (device, interface index): (t, {counter: value})."""

    last: dict[tuple[str, str], tuple[float, dict[str, int]]] = field(default_factory=dict)


COUNTERS = {
    "ifHCInOctets": "if_in_bps",
    "ifHCOutOctets": "if_out_bps",
    "ifInErrors": "if_in_errors_ps",
    "ifOutErrors": "if_out_errors_ps",
}


def _num(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if out == out and abs(out) != float("inf") else None  # no NaN / inf


def _int(value: Any) -> int | None:
    n = _num(value)
    return int(n) if n is not None else None


def _str(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def metric_rows(rec: dict, rates: Rates) -> list[MetricRow]:
    """Rows for one monicomm.snmp_metric.v1 record; [] when it has nothing to keep."""
    fields = rec.get("fields")
    if not isinstance(fields, dict):
        return []
    tags = rec.get("tags") if isinstance(rec.get("tags"), dict) else {}
    ip = _str(rec.get("source_ip")) or _str(tags.get("source"))
    measurement = _str(rec.get("measurement"))
    t = polled_at(rec)
    if not ip or not measurement or t is None:
        return []
    when = datetime.fromtimestamp(t, UTC)
    index = _str(tags.get("index"))
    out: list[MetricRow] = []

    def add(metric: str, value: float | None, instance: str = "") -> None:
        if value is not None:
            out.append(MetricRow(when, ip, metric, instance, round(value, 4)))

    if measurement == "ping":
        loss = _num(fields.get("percent_packet_loss"))
        ok = _int(fields.get("result_code")) == 0 and (loss is None or loss < 100)
        add("reachable", 1.0 if ok else 0.0)
        add("ping_loss_pct", loss)
        if ok:
            add("ping_rtt_ms", _num(fields.get("average_response_ms")))
    elif measurement == "snmp_system":
        ticks = _num(fields.get("sysUpTime"))
        add("uptime_s", ticks / 100 if ticks is not None else None)  # TimeTicks = 1/100 s
    elif measurement == "snmp_cisco_cpu":
        add("cpu_pct", _num(fields.get("cpmCPUTotal5minRev")), index)
        used, free = _num(fields.get("cpmCPUMemoryUsed")), _num(fields.get("cpmCPUMemoryFree"))
        if used is not None and free is not None and used + free > 0:
            add("memory_pct", used / (used + free) * 100, index)
    elif measurement == "snmp_juniper_operating":
        add("cpu_pct", _num(fields.get("jnxOperatingCPU")), index)
        add("memory_pct", _num(fields.get("jnxOperatingBuffer")), index)
        temp = _num(fields.get("jnxOperatingTemp"))
        add("temperature_c", temp if temp else None, index)  # 0 = the component has no sensor
    elif measurement == "snmp_interface":
        out.extend(_interface(fields, tags, ip, index, t, when, rates))
    return out


def _interface(fields, tags, ip, index, t, when, rates: Rates) -> list[MetricRow]:
    name = _str(tags.get("ifName")) or _str(fields.get("ifName")) or _str(fields.get("ifDescr"))
    instance = name or index
    rows: list[MetricRow] = []
    oper = _int(fields.get("ifOperStatus"))
    if oper is not None:
        rows.append(MetricRow(when, ip, "if_oper_up", instance, 1.0 if oper == 1 else 0.0))
    now = {k: v for k in COUNTERS if (v := _int(fields.get(k))) is not None}
    key = (ip, index or instance)
    prev = rates.last.get(key)
    if now:
        rates.last[key] = (t, now)
    if prev is None or t <= prev[0]:
        return rows
    speed = _num(fields.get("ifHighSpeed"))  # Mbit/s
    for counter, metric in COUNTERS.items():
        if counter not in now or counter not in prev[1]:
            continue
        per_s = octet_rate(prev[0], prev[1][counter], t, now[counter])  # None on wrap / reset
        if per_s is None:
            continue
        if metric.endswith("_bps"):
            rows.append(MetricRow(when, ip, metric, instance, round(per_s, 1)))
            if speed:
                util = min(per_s / (speed * 1e6) * 100, 100.0)
                direction = "in" if "In" in counter else "out"
                rows.append(
                    MetricRow(when, ip, f"if_{direction}_util_pct", instance, round(util, 2))
                )
        else:  # errors: octet_rate counts bits (x8), errors are plain counts
            rows.append(MetricRow(when, ip, metric, instance, round(per_s / 8, 4)))
    return rows


def event_row(rec: dict) -> EventRow | None:
    """A row for one monicomm.syslog.v1 / monicomm.trap.v1 record, parsed like the Investigator."""
    ev = parse_event(rec)
    if ev is None:
        return None
    return EventRow(
        time=ev.ts,
        device_ip=ev.device,
        kind=_str(rec.get("kind")),
        type=ev.type,
        severity=ev.severity,
        message=ev.raw[:MAX_MESSAGE],
    )
