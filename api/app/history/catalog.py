"""What a dashboard panel can ask for. The query API accepts only these metrics, aggregations and
groupings: the browser never sends SQL."""

from dataclasses import dataclass
from typing import Literal

Agg = Literal["avg", "min", "max", "sum", "count", "last"]
GroupBy = Literal["none", "device", "instance", "severity", "kind", "type"]
Unit = Literal["percent", "ms", "bps", "per_s", "celsius", "seconds", "bool", "count"]
InstanceKind = Literal["none", "interface", "component"]

DEVICE_GROUPS: tuple[GroupBy, ...] = ("none", "device")
EVENT_GROUPS: tuple[GroupBy, ...] = ("none", "device", "severity", "kind", "type")
METRIC_AGGS: tuple[Agg, ...] = ("avg", "min", "max", "sum", "count", "last")


@dataclass(frozen=True)
class Metric:
    id: str
    label: str
    unit: Unit
    instance: InstanceKind = "none"
    default_agg: Agg = "avg"
    table: Literal["metric", "event"] = "metric"

    @property
    def group_bys(self) -> tuple[GroupBy, ...]:
        if self.table == "event":
            return EVENT_GROUPS
        return (*DEVICE_GROUPS, "instance") if self.instance != "none" else DEVICE_GROUPS

    @property
    def aggs(self) -> tuple[Agg, ...]:
        return ("count",) if self.table == "event" else METRIC_AGGS


METRICS: dict[str, Metric] = {
    m.id: m
    for m in (
        Metric("cpu_pct", "CPU", "percent", "component", "max"),
        Metric("memory_pct", "Memory", "percent", "component", "max"),
        Metric("temperature_c", "Temperature", "celsius", "component", "max"),
        Metric("uptime_s", "Uptime", "seconds", default_agg="last"),
        Metric("if_in_bps", "Traffic in", "bps", "interface"),
        Metric("if_out_bps", "Traffic out", "bps", "interface"),
        Metric("if_in_util_pct", "Utilization in", "percent", "interface", "max"),
        Metric("if_out_util_pct", "Utilization out", "percent", "interface", "max"),
        Metric("if_in_errors_ps", "Errors in", "per_s", "interface", "sum"),
        Metric("if_out_errors_ps", "Errors out", "per_s", "interface", "sum"),
        Metric("if_oper_up", "Interface up", "bool", "interface", "min"),
        Metric("ping_rtt_ms", "Ping round trip", "ms"),
        Metric("ping_loss_pct", "Packet loss", "percent", default_agg="max"),
        Metric("reachable", "Reachable", "bool", default_agg="min"),
        Metric("events", "Events (syslog and traps)", "count", default_agg="count", table="event"),
    )
}
