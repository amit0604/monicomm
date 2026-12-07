"""Fabricated history for demo mode (MONICOMM_DEMO_DATA with MONICOMM_ENV=dev and no collectors), so
the panels can be built and shown without a network. Deterministic: the same query gives the same
curves. Labelled DEMO by the API's `source`."""

import hashlib
import math
from datetime import UTC, datetime

from .catalog import METRICS
from .query import (
    MAX_SERIES,
    OTHER,
    RAW_UP_TO,
    Point,
    QueryRequest,
    Result,
    Scope,
    Series,
    Total,
    interval_for,
    label,
)

BASE: dict[str, tuple[float, float]] = {  # metric -> (level, swing)
    "cpu_pct": (35, 20),
    "memory_pct": (55, 10),
    "temperature_c": (42, 6),
    "uptime_s": (3_000_000, 0),
    "if_in_bps": (300e6, 200e6),
    "if_out_bps": (250e6, 150e6),
    "if_in_util_pct": (30, 20),
    "if_out_util_pct": (25, 15),
    "if_in_errors_ps": (0.2, 0.2),
    "if_out_errors_ps": (0.1, 0.1),
    "if_oper_up": (1, 0),
    "ping_rtt_ms": (8, 5),
    "ping_loss_pct": (0.5, 0.5),
    "reachable": (1, 0),
    "events": (6, 5),
}
EVENT_GROUPS = {
    "severity": ["err", "warning", "notice", "info"],
    "kind": ["syslog", "trap"],
    "type": ["link", "config_change", "login_failed", "bgp", "other"],
}


def _seed(*parts: str) -> float:
    digest = hashlib.blake2b("|".join(parts).encode(), digest_size=4).digest()
    return int.from_bytes(digest) / 2**32


def _value(metric: str, group: str, ts: float) -> float:
    level, swing = BASE[metric]
    phase = _seed(metric, group) * 2 * math.pi
    day = math.sin(ts / 86400 * 2 * math.pi + phase)
    wobble = math.sin(ts / 2700 + phase * 3) * 0.3
    value = level + swing * (0.7 * day + wobble)
    if metric.endswith("_pct"):
        value = min(max(value, 0), 100)
    if metric in ("if_oper_up", "reachable"):
        return 1.0
    if metric == "events":
        return float(max(round(value), 0))
    return round(max(value, 0), 3)


def results(req: QueryRequest, scope_for) -> list[Result]:
    span = req.end - req.start
    out = []
    for q in req.queries:
        m = METRICS[q.metric]
        agg = q.agg or m.default_agg
        hourly = span > RAW_UP_TO and m.table == "metric"
        step = interval_for(span, hourly, req.interval_s)
        scope: Scope = scope_for(q)
        ips = sorted(scope.ips) if scope.ips is not None else sorted(scope.names)
        if q.group_by == "none":
            groups = [""]
        elif q.group_by == "device":
            groups = ips
        elif q.group_by == "instance":
            groups = [f"{ip}|{port}" for ip in ips[:4] for port in ("Gi0/1", "Gi0/2")]
        else:
            groups = EVENT_GROUPS[q.group_by]
        result = Result(
            metric=m.id,
            unit=m.unit,
            agg=agg,
            group_by=q.group_by,
            interval_s=step,
            resolution="hourly" if hourly else "raw",
        )
        start = math.ceil(req.start.timestamp() / step) * step
        times = range(int(start), int(req.end.timestamp()), step)
        if q.shape == "total":
            totals = [
                Total(
                    name=label(g, q.group_by, m, scope.names),
                    group=g,
                    value=round(
                        sum(_value(m.id, g, t) for t in times[:: max(len(times) // 50, 1)]), 2
                    )
                    if agg in ("sum", "count")
                    else _value(m.id, g, req.end.timestamp()),
                )
                for g in groups
            ]
            result.totals = sorted(totals, key=lambda r: -(r.value or 0))[: q.top_n]
        else:
            shown = groups[: MAX_SERIES - 1] if len(groups) > MAX_SERIES else groups
            result.series = [
                Series(
                    name=label(g, q.group_by, m, scope.names),
                    group=g,
                    points=[
                        Point(t=datetime.fromtimestamp(t, UTC), v=_value(m.id, g, t)) for t in times
                    ],
                )
                for g in shown
            ]
            if len(groups) > MAX_SERIES:
                result.series.append(
                    Series(
                        name="Other",
                        group=OTHER,
                        points=[
                            Point(t=datetime.fromtimestamp(t, UTC), v=_value(m.id, OTHER, t))
                            for t in times
                        ],
                    )
                )
        out.append(result)
    return out
