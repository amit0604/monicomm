"""Dashboard queries: a structured request checked against the catalog, turned into parameterized
SQL and run in a read-only transaction with a time limit. Ranges up to 2 days read the raw rows,
longer ones the hourly roll-up. At most MAX_SERIES series per query; the rest become "Other".
"""

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .catalog import METRICS, Agg, GroupBy, Metric

MAX_QUERIES = 10
MAX_SERIES = 8  # PROJECT.md 6A: no more than 8 series per chart
MAX_RANGE = timedelta(days=400)
RAW_UP_TO = timedelta(days=2)
TARGET_POINTS = 500
STEPS_S = (60, 120, 300, 600, 900, 1800, 3600, 7200, 10800, 21600, 43200, 86400)
TIMEOUT_MS = 5000
OTHER = "__other__"

Names = Annotated[list[Annotated[str, Field(max_length=200)]], Field(max_length=200)]
Severity = Literal["emerg", "alert", "crit", "err", "warning", "notice", "info", "debug"]


class Filters(BaseModel):
    model_config = ConfigDict(extra="forbid")
    device_ids: Names = []
    sites: Names = []
    vendors: Names = []
    types: Names = []
    instances: Names = []
    severities: list[Severity] = Field(default=[], max_length=8)
    kinds: list[Literal["syslog", "trap"]] = Field(default=[], max_length=2)
    event_types: Names = []


class Query(BaseModel):
    model_config = ConfigDict(extra="forbid")
    metric: str = Field(max_length=64)
    agg: Agg | None = None  # None = the metric's default
    filters: Filters = Filters()
    group_by: GroupBy = "device"
    shape: Literal["series", "total"] = "series"  # total = one value per group (bar, table)
    top_n: int = Field(default=10, ge=1, le=50)

    @model_validator(mode="after")
    def known(self) -> "Query":
        m = METRICS.get(self.metric)
        if m is None:
            raise ValueError(f"unknown metric {self.metric!r}")
        if self.agg is not None and self.agg not in m.aggs:
            raise ValueError(f"{self.metric} can't use {self.agg}")
        if self.group_by not in m.group_bys:
            raise ValueError(f"{self.metric} can't be grouped by {self.group_by}")
        return self


class QueryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    start: datetime = Field(alias="from")
    end: datetime = Field(alias="to")
    interval_s: int | None = Field(default=None, ge=60, le=86400)
    queries: list[Query] = Field(min_length=1, max_length=MAX_QUERIES)

    @model_validator(mode="after")
    def sane_range(self) -> "QueryRequest":
        for name in ("start", "end"):
            value = getattr(self, name)
            if value.tzinfo is None:
                setattr(self, name, value.replace(tzinfo=UTC))
        if self.end <= self.start:
            raise ValueError("'to' must be after 'from'")
        if self.end - self.start > MAX_RANGE:
            raise ValueError("the range is longer than 400 days")
        return self


class Point(BaseModel):
    t: datetime
    v: float | None


class Series(BaseModel):
    name: str
    group: str
    points: list[Point]


class Total(BaseModel):
    name: str
    group: str
    value: float | None


class Result(BaseModel):
    metric: str
    unit: str
    agg: Agg
    group_by: GroupBy
    interval_s: int
    resolution: Literal["raw", "hourly"]
    series: list[Series] = []
    totals: list[Total] = []


class QueryResponse(BaseModel):
    source: Literal["live", "demo"]
    start: datetime = Field(serialization_alias="from")
    end: datetime = Field(serialization_alias="to")
    results: list[Result]


@dataclass(frozen=True)
class Scope:
    """Which devices a query may read: None = all, else these IPs (possibly none)."""

    ips: frozenset[str] | None
    names: dict[str, str]  # ip -> device name, for series labels


def interval_for(span: timedelta, hourly: bool, asked: int | None) -> int:
    floor = 3600 if hourly else 60
    want = max(asked or 0, span.total_seconds() / TARGET_POINTS, floor)
    return next((s for s in STEPS_S if s >= want), STEPS_S[-1])


def _value_sql(agg: Agg, hourly: bool, event: bool) -> str:
    if event:
        return "count(*)::float8"
    if hourly:
        return {
            "avg": "sum(sum) / nullif(sum(count), 0)",
            "min": "min(min)",
            "max": "max(max)",
            "sum": "sum(sum)",
            "count": "sum(count)::float8",
            "last": "last(last, time)",
        }[agg]
    return {
        "avg": "avg(value)",
        "min": "min(value)",
        "max": "max(value)",
        "sum": "sum(value)",
        "count": "count(*)::float8",
        "last": "last(value, time)",
    }[agg]


GROUP_SQL: dict[str, str] = {
    "none": "''",
    "device": "device_ip",
    "instance": "device_ip || '|' || instance",
    "severity": "severity",
    "kind": "kind",
    "type": "type",
}


def build_sql(
    q: Query, start: datetime, end: datetime, scope: Scope, interval_s: int, hourly: bool
) -> tuple[str, dict]:
    """The SQL and its parameters. Every value is a parameter; names come only from fixed maps."""
    m = METRICS[q.metric]
    event = m.table == "event"
    table = "event" if event else ("metric_1h" if hourly else "metric")
    agg = q.agg or m.default_agg
    where = ["time >= %(start)s", "time < %(end)s"]
    params: dict = {"start": start, "end": end, "interval": interval_s, "limit": q.top_n}
    if not event:
        where.append("metric = %(metric)s")
        params["metric"] = q.metric
    if scope.ips is not None:
        where.append("device_ip = ANY(%(ips)s)")
        params["ips"] = sorted(scope.ips)
    f = q.filters
    if f.instances and not event:
        where.append("instance = ANY(%(instances)s)")
        params["instances"] = f.instances
    if event:
        for col, values in (("severity", f.severities), ("kind", f.kinds), ("type", f.event_types)):
            if values:
                where.append(f"{col} = ANY(%({col})s)")
                params[col] = list(values)
    group = GROUP_SQL[q.group_by]
    value = _value_sql(agg, hourly, event)
    cond = " AND ".join(where)
    if q.shape == "total":
        sql = (
            f"SELECT {group} AS g, {value} AS v FROM {table} WHERE {cond}"  # noqa: S608 (fixed maps)
            " GROUP BY 1 ORDER BY 2 DESC NULLS LAST LIMIT %(limit)s"
        )
    else:
        sql = (
            "SELECT time_bucket(%(interval)s * interval '1 second', time) AS t,"  # noqa: S608
            f" {group} AS g, {value} AS v FROM {table} WHERE {cond} GROUP BY 1, 2 ORDER BY 1"
        )
    return sql, params


def label(group: str, group_by: GroupBy, metric: Metric, names: dict[str, str]) -> str:
    if group == OTHER:
        return "Other"
    if group_by == "none":
        return metric.label
    if group_by == "device":
        return names.get(group, group)
    if group_by == "instance":
        ip, _, instance = group.partition("|")
        return f"{names.get(ip, ip)} {instance}".strip()
    return group


def _combine(agg: Agg, values: list[float]) -> float | None:
    if not values:
        return None
    if agg in ("sum", "count"):
        return sum(values)
    if agg == "min":
        return min(values)
    if agg == "max":
        return max(values)
    return sum(values) / len(values)  # avg, last: the mean of the folded series


def fold(rows: Sequence[tuple[datetime, str, float | None]], agg: Agg) -> dict[str, list[Point]]:
    """Group rows into series; past MAX_SERIES, the smallest are merged into one 'Other' series."""
    by_group: dict[str, dict[datetime, float | None]] = {}
    for t, g, v in rows:
        by_group.setdefault(g, {})[t] = v
    if len(by_group) <= MAX_SERIES:
        keep, rest = list(by_group), []
    else:
        ranked = sorted(
            by_group, key=lambda g: -sum(abs(v) for v in by_group[g].values() if v is not None)
        )
        keep, rest = ranked[: MAX_SERIES - 1], ranked[MAX_SERIES - 1 :]
    out = {g: [Point(t=t, v=v) for t, v in sorted(by_group[g].items())] for g in sorted(keep)}
    if rest:
        times = sorted({t for g in rest for t in by_group[g]})
        out[OTHER] = [
            Point(
                t=t,
                v=_combine(agg, [v for g in rest if (v := by_group[g].get(t)) is not None]),
            )
            for t in times
        ]
    return out


def run(conn, req: QueryRequest, scope_for: Callable[[Query], Scope]) -> list[Result]:
    span = req.end - req.start
    hourly = span > RAW_UP_TO
    results = []
    with conn.transaction():
        conn.execute("SET TRANSACTION READ ONLY")
        conn.execute(f"SET LOCAL statement_timeout = {TIMEOUT_MS}")
        for q in req.queries:
            m = METRICS[q.metric]
            agg = q.agg or m.default_agg
            uses_hourly = hourly and m.table == "metric"
            step = interval_for(span, uses_hourly, req.interval_s)
            scope = scope_for(q)
            result = Result(
                metric=m.id,
                unit=m.unit,
                agg=agg,
                group_by=q.group_by,
                interval_s=step,
                resolution="hourly" if uses_hourly else "raw",
            )
            if scope.ips is not None and not scope.ips:
                results.append(result)  # the filters match no device
                continue
            sql, params = build_sql(q, req.start, req.end, scope, step, uses_hourly)
            rows = conn.execute(sql, params).fetchall()
            if q.shape == "total":
                result.totals = [
                    Total(name=label(g, q.group_by, m, scope.names), group=g, value=_num(v))
                    for g, v in rows
                ]
            else:
                series = fold([(t, g, _num(v)) for t, g, v in rows], agg)
                result.series = [
                    Series(name=label(g, q.group_by, m, scope.names), group=g, points=pts)
                    for g, pts in series.items()
                ]
            results.append(result)
    return results


def _num(value) -> float | None:
    if value is None:
        return None
    f = float(value)
    return None if math.isnan(f) or math.isinf(f) else round(f, 4)
