"""Grafana dashboard JSON -> a Monicomm dashboard (PROJECT.md 2.2, "Grafana import").

Each Grafana panel becomes one of:
- native: its queries name a metric Monicomm keeps itself (port load, ping, reachability, CPU ...),
  so it becomes a normal panel that reads Monicomm's own history;
- embedded: a `grafana` panel that shows the original panel from the site's Grafana through its
  panel embed (/d-solo/<uid>/<slug>?panelId=<id>), when the browser can reach that Grafana;
- skipped: listed in `spec.grafana.skipped` with a reason code.

Recognising a query is a best guess from its text (PromQL, InfluxQL, SQL, Zabbix item names ...);
nothing here talks to Grafana or runs the query. A panel is native only when every one of its
visible queries is understood, so a native panel never shows less than the original.
"""

import html
import math
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from pydantic import ValidationError

from app.history import query as hq
from app.modules.dashboard.models import Device

from .models import (
    COLUMNS,
    MAX_PANEL_QUERIES,
    MAX_PANELS,
    DashboardIn,
    GrafanaPanel,
    GrafanaSource,
    Options,
    Panel,
    Skipped,
    Spec,
    Variable,
)

MAX_SOURCE_PANELS = 500  # panels looked at, rows included; the rest are ignored
GRAFANA_COLUMNS = 24
ROW_SCALE = 38 / 52  # a Grafana grid row (30 px + 8 margin) in Monicomm rows (40 px + 12 margin)


class NotGrafana(ValueError):
    """The JSON isn't a Grafana dashboard Monicomm can read. str() is a reason code."""


@dataclass
class Report:
    native: int = 0
    embedded: int = 0
    skipped: list[Skipped] = field(default_factory=list)
    missing_devices: list[str] = field(default_factory=list)


@dataclass
class Converted:
    dashboard: DashboardIn
    report: Report


# --- What a query is about ------------------------------------------------------------------

_IN = r"(?:\bin\b|in_|_in\b|in(?=[A-Z])|In(?=[A-Z])|\brx|_rx|recv|receiv|ingress|input)"
_OUT = r"(?:\bout\b|out_|_out\b|out(?=[A-Z])|Out(?=[A-Z])|\btx|_tx|sent|transmit|egress|output)"
_OCTETS = r"(?:if(?:hc)?(?:in|out)octets|octets|bytes_(?:recv|sent)|_bits|bits_|\bbps\b|traffic)"
_SPEED = r"(?:ifhighspeed|ifspeed|speed|bandwidth)"


def _dir(text: str) -> str | None:
    """'in' or 'out' when the query says which way (and only one way)."""
    has_in = re.search(_IN, text) is not None
    has_out = re.search(_OUT, text) is not None
    if has_in == has_out:
        return None
    return "in" if has_in else "out"


# Exporters about things Monicomm doesn't collect (VMs, hypervisors, OS hosts, apps). Their
# names often hold words like "cpu" or "memory", but Monicomm's data would be a different thing.
_FOREIGN = re.compile(
    r"(?<![a-z0-9])(?:vmware|vsphere|vcenter|esxi?|hyperv|proxmox|pve|libvirt|ovirt|node|windows"
    r"|wmi|kube|kubelet|container|docker|process|go|jvm|mysql|pg|postgres|redis|nginx|apache"
    r"|haproxy|elasticsearch|rabbitmq|kafka|mongodb|mssql|oracledb|vm|host|datastore)_[a-z]"
)
# Counts and sizes, not how busy something is: "number of CPUs" is not CPU usage.
_COUNT = re.compile(
    r"num_?(?:cpu|core)|(?:cpu|core)s?_?count|vcpu|cpu_?cores|_total_?mem(?:ory)?\b"
)


def guess_metric(text: str) -> str | None:
    """The Monicomm metric a query's text is about, or None."""
    low = text.lower()
    if _FOREIGN.search(low) or _COUNT.search(low):
        return None
    if re.search(r"packet_?loss|percent_packet_loss|ping.{0,40}loss|loss_pct|icmppingloss", low):
        return "ping_loss_pct"
    if re.search(
        r"average_response_ms|probe_icmp_duration|ping.{0,40}(?:rtt|avg|response|latency)"
        r"|rtt_ms|round.?trip|icmppingsec",
        low,
    ):
        return "ping_rtt_ms"
    if re.search(r"probe_success|result_code|reachab|host_?up\b|icmpping\b|^\s*up\s*(?:\{|$)", low):
        return "reachable"
    if re.search(r"ifoperstatus|oper_?status|link_?status|if_up\b", low):
        return "if_oper_up"
    if re.search(r"if(?:in|out)errors|(?:in|out)_?errors|errors_(?:in|out)", low):
        way = _dir(text)
        return f"if_{way}_errors_ps" if way else None
    if re.search(_OCTETS, low):
        way = _dir(text)
        if way is None:
            return None
        util = re.search(_SPEED, low) or re.search(r"util", low)
        return f"if_{way}_util_pct" if util else f"if_{way}_bps"
    if re.search(r"util(?:i[sz]ation)?_?(?:in|out)|(?:in|out)_?util", low):
        way = _dir(text)
        return f"if_{way}_util_pct" if way else None
    if re.search(r"temperature|temp_c\b|entsensorvalue|\btemp\b", low):
        return "temperature_c"
    if re.search(r"cpu|hrprocessorload|cpmcputotal|processor", low):
        return "cpu_pct"
    if re.search(r"memory|\bmem_|mem_used|hrstorageused|ciscomemorypool", low):
        return "memory_pct"
    if re.search(r"uptime|sysuptime", low):
        return "uptime_s"
    return None


_QUERY_FIELDS = ("expr", "query", "rawSql", "measurement", "target", "metric", "metricName", "sql")
_JSON_FIELDS = ("select", "groupBy", "group", "item", "host", "application", "filters")


def _tag(tag: Any) -> str:
    """An InfluxDB query-builder tag {key, operator, value} as `key op "value"`."""
    if not isinstance(tag, dict) or not isinstance(tag.get("key"), str):
        return _flatten(tag)
    value = str(tag.get("value", ""))
    if len(value) > 1 and value.startswith("/") and value.endswith("/"):
        value = value[1:-1]
    return f'{tag["key"]}{tag.get("operator") or "="}"{value}"'


def target_text(target: dict) -> str:
    parts = [str(target[k]) for k in _QUERY_FIELDS if isinstance(target.get(k), str | int)]
    for key in _JSON_FIELDS:
        value = target.get(key)
        if value:
            parts.append(_flatten(value))
    if isinstance(target.get("tags"), list):
        parts += [_tag(t) for t in target["tags"]]
    return " ".join(parts)


def _flatten(value: Any) -> str:
    if isinstance(value, dict):
        return " ".join(f"{k}={_flatten(v)}" for k, v in value.items())
    if isinstance(value, list):
        return " ".join(_flatten(v) for v in value)
    return str(value)


# label = "value" (PromQL), "host" = 'x' (InfluxQL), host =~ /a|b/, host="$host"
_DEVICE_LABELS = (
    r"instance|host|hostname|device|agent_host|source|ip|url|node|sysname|switch|router"
)
_IF_LABELS = r"ifname|ifdescr|ifalias|interface|port"
_MATCHER = re.compile(
    r"[\"'`]?\b(?P<label>[A-Za-z_][A-Za-z0-9_.]*)[\"'`]?\s*(?P<op>=~|==|=|!=|!~|<>)\s*"
    r"(?P<q>[\"'/])(?P<value>(?:\\.|(?!(?P=q)).)*)(?P=q)"
)
_VAR = re.compile(r"\$\{([A-Za-z0-9_]+)(?::[a-z]+)?\}|\[\[([A-Za-z0-9_]+)\]\]|\$([A-Za-z0-9_]+)")
_BUILTIN = re.compile(r"^(?:__.*|timeFilter|interval|range|timeFrom|timeTo)$")


def _vars(text: str) -> set[str]:
    return {next(g for g in m.groups() if g) for m in _VAR.finditer(text)} - {""}


def _literals(value: str, op: str) -> list[str] | None:
    """The plain names a matcher value lists, or None when it is a real pattern."""
    if op in ("=~",):
        value = value.removeprefix("^").removesuffix("$")
        if value.startswith("(") and value.endswith(")"):
            value = value[1:-1]
        names = [re.sub(r"\\+\.", ".", v) for v in value.split("|")]  # 10\\.0 or 10\.0
        if any(re.search(r"[*+?\[\]()\\{}]", n) for n in names):
            return None
        return [n for n in names if n]
    return [value]


@dataclass
class Scope:
    """What a query is filtered on: devices (ids or "$device"), interfaces, and what can't be."""

    device_ids: list[str] = field(default_factory=list)
    instances: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    ok: bool = True


class Devices:
    def __init__(self, devices: list[Device]):
        self.by_ip = {d.ip: d.id for d in devices if d.ip}
        self.by_name: dict[str, str | None] = {}
        for d in devices:
            for name in {d.name or "", d.name.split(".")[0] if d.name else ""} - {""}:
                key = name.lower()
                # a name two devices share matches neither (api/app/core/identity.py)
                self.by_name[key] = None if key in self.by_name else d.id
        self.ids = {d.id for d in devices}

    def find(self, name: str) -> str | None:
        host = name.strip()
        host = re.sub(r":\d+$", "", host)  # instance="10.0.0.1:9116"
        if host in self.by_ip:
            return self.by_ip[host]
        if host in self.ids:
            return host
        low = host.lower()
        return self.by_name.get(low) or self.by_name.get(low.split(".")[0])


def query_scope(text: str, var_map: dict[str, str], devices: Devices) -> Scope:
    scope = Scope()
    for m in _MATCHER.finditer(text):
        label, op, value = m["label"].lower(), m["op"], m["value"]
        is_device = re.fullmatch(_DEVICE_LABELS, label) is not None
        is_if = re.fullmatch(_IF_LABELS, label) is not None
        if not (is_device or is_if):
            continue
        if op in ("!=", "!~", "<>"):
            scope.ok = False  # "everything but" has no Monicomm filter
            continue
        used = _vars(value)
        if used:
            mapped = {var_map.get(v) for v in used}
            if is_device and len(used) == 1 and mapped == {"device"}:
                scope.device_ids = ["$device"]
            else:
                scope.ok = False
            continue
        names = _literals(value, op)
        if names is None:
            scope.ok = False
            continue
        if is_if:
            scope.instances += names
            continue
        for name in names:
            found = devices.find(name)
            if found:
                scope.device_ids.append(found)
            elif re.fullmatch(r"\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?", name):
                scope.device_ids.append(re.sub(r":\d+$", "", name))  # not polled yet
                scope.missing.append(name)
            else:
                scope.missing.append(name)
                scope.ok = False
    # any other dashboard variable left in the query can't be followed
    for name in _vars(text):
        if not _BUILTIN.match(name) and var_map.get(name) != "device":
            scope.ok = False
    if "$device" in scope.device_ids and len(scope.device_ids) > 1:
        scope.ok = False
    return scope


# --- Panels ---------------------------------------------------------------------------------

_TYPES = {
    "timeseries": "timeseries",
    "graph": "timeseries",
    "trend": "timeseries",
    "stat": "stat",
    "singlestat": "stat",
    "gauge": "gauge",
    "bargauge": "bar",
    "barchart": "bar",
    "table": "table",
    "table-old": "table",
    "state-timeline": "status",
    "status-history": "status",
}
_REDUCERS = {
    "lastNotNull": "last",
    "last": "last",
    "mean": "avg",
    "max": "max",
    "min": "min",
    "sum": "sum",
    "count": "count",
}
_GROUP_IF = re.compile(r"ifname|ifdescr|ifalias|ifindex|interface|\bport\b", re.I)


def _thresholds(panel: dict, metric: str) -> dict:
    """warn / crit / min / max from the panel's field config, when its unit matches ours."""
    defaults = (panel.get("fieldConfig") or {}).get("defaults") or {}
    unit = str(defaults.get("unit") or "")
    scale = {"percentunit": 100.0}.get(unit, 1.0)
    ours = {"percent", "percentunit", "ms", "short", "none", "", "celsius", "s"}
    if unit not in ours or (metric.startswith("if_") and metric.endswith("_bps")):
        return {}
    out: dict = {}
    steps = (defaults.get("thresholds") or {}).get("steps") or []
    values = [s.get("value") for s in steps if isinstance(s, dict)]
    base = str((steps[0] or {}).get("color", "")) if steps and isinstance(steps[0], dict) else ""
    nums = [float(v) * scale for v in values if isinstance(v, int | float)]
    if nums and "green" in base.lower():
        out["warn"] = nums[0]
        if len(nums) > 1:
            out["crit"] = nums[-1]
    for key in ("min", "max"):
        if isinstance(defaults.get(key), int | float):
            out[key] = float(defaults[key]) * scale
    return out


def _layout(panel: dict, fallback_y: int) -> tuple[int, int, int, int]:
    pos = panel.get("gridPos") or {}

    def num(key: str, default: int) -> int:
        value = pos.get(key)
        return int(value) if isinstance(value, int | float) and value >= 0 else default

    gx, gy, gw, gh = num("x", 0), num("y", -1), num("w", 12), num("h", 8)
    x = min(gx * COLUMNS // GRAFANA_COLUMNS, COLUMNS - 1)
    w = max(1, min(round(gw * COLUMNS / GRAFANA_COLUMNS), COLUMNS - x))
    y = fallback_y if gy < 0 else min(round(gy * ROW_SCALE), 1000)
    h = max(2, min(round(gh * ROW_SCALE), 40))
    return x, y, w, h


def _plain(content: str, mode: str) -> str:
    if mode == "html":
        content = re.sub(r"<(script|style)\b.*?</\1>", "", content, flags=re.I | re.S)
        content = re.sub(r"<br\s*/?>|</(?:p|h\d|div|li|tr)>", "\n", content, flags=re.I)
        content = html.unescape(re.sub(r"<[^>]+>", "", content))
    return content.strip()[:4000]


@dataclass
class Ctx:
    uid: str
    slug: str
    org_id: int
    var_map: dict[str, str]
    devices: Devices
    report: Report
    used_ids: set[str] = field(default_factory=set)


def _panel_id(panel: dict, ctx: Ctx) -> str:
    raw = panel.get("id")
    base = f"g{raw}" if isinstance(raw, int) else "g"
    pid, n = base, 1
    while pid in ctx.used_ids or pid == "g":
        n += 1
        pid = f"{base}_{n}"
    ctx.used_ids.add(pid)
    return pid


def _native(panel: dict, kind: str, ctx: Ctx) -> tuple[str, list[hq.Query], Options] | None:
    """The Monicomm panel type, queries and options, or None when not every query maps."""
    targets = [t for t in panel.get("targets") or [] if isinstance(t, dict) and not t.get("hide")]
    if not targets or len(targets) > MAX_PANEL_QUERIES:
        return None
    if kind in ("stat", "gauge") and len(targets) > 1:
        return None  # Monicomm's stat and gauge show one value
    reduce = ((panel.get("options") or {}).get("reduceOptions") or {}).get("calcs") or []
    queries: list[hq.Query] = []
    missing: list[str] = []
    for target in targets:
        ds = target.get("datasource")
        if isinstance(ds, dict) and ds.get("type") == "__expr__":
            return None  # a Grafana expression (math on other queries)
        text = target_text(target)
        metric = guess_metric(text)
        if metric is None:
            return None
        scope = query_scope(text, ctx.var_map, ctx.devices)
        if not scope.ok:
            return None
        missing += scope.missing
        instance_metric = metric.startswith("if_")
        group = "device"
        if kind in ("stat", "gauge"):
            group = "none"
        elif instance_metric and (_GROUP_IF.search(text) or scope.instances):
            group = "instance"
        agg = None
        if kind in ("stat", "gauge") and reduce and isinstance(reduce[0], str):
            agg = _REDUCERS.get(reduce[0])
        try:
            queries.append(
                hq.Query(
                    metric=metric,
                    agg=agg,
                    group_by=group,
                    shape="total" if kind in ("bar", "table") else "series",
                    filters=hq.Filters(
                        device_ids=scope.device_ids,
                        instances=scope.instances if instance_metric else [],
                    ),
                )
            )
        except ValidationError:
            return None
    if kind == "status":
        # a state timeline of reachability = the device status grid; anything else isn't
        if [q.metric for q in queries] != ["reachable"]:
            return None
        ctx.report.missing_devices += missing
        return "status", [], Options(filters=queries[0].filters)
    custom = (((panel.get("fieldConfig") or {}).get("defaults")) or {}).get("custom") or {}
    stacking = (custom.get("stacking") or {}).get("mode") if isinstance(custom, dict) else None
    opts = Options(
        **_thresholds(panel, queries[0].metric),
        area=bool(isinstance(custom, dict) and (custom.get("fillOpacity") or 0) > 0),
        stack=stacking in ("normal", "percent"),
    )
    ctx.report.missing_devices += missing
    return kind, queries, opts


def _convert_panel(panel: dict, ctx: Ctx, fallback_y: int) -> Panel | None:
    gtype = str(panel.get("type") or "")
    title = str(panel.get("title") or "")[:120]
    x, y, w, h = _layout(panel, fallback_y)

    def make(type_: str, queries: list[hq.Query], options: Options) -> Panel:
        return Panel(
            id=_panel_id(panel, ctx),
            type=type_,
            title=title,
            x=x,
            y=y,
            w=w,
            h=h,
            queries=queries,
            options=options,
        )

    def skip(reason: str) -> None:
        ctx.report.skipped.append(Skipped(title=title, type=gtype[:40], reason=reason))

    if gtype == "text":
        opts = panel.get("options") or {}
        content = str(opts.get("content", panel.get("content", "")) or "")
        mode = str(opts.get("mode", panel.get("mode", "markdown")))
        try:
            made = make("text", [], Options(text=_plain(content, mode)))
        except ValidationError:
            skip("invalid")
            return None
        ctx.report.native += 1
        return made

    kind = _TYPES.get(gtype)
    if kind and not panel.get("libraryPanel"):
        native = _native(panel, kind, ctx)
        if native:
            try:
                made = make(*native)
            except ValidationError:
                made = None
            if made:
                ctx.report.native += 1
                return made

    # shown from Grafana itself
    raw_id = panel.get("id")
    if not ctx.uid:
        skip("no_uid")
        return None
    if not isinstance(raw_id, int) or raw_id < 0:
        skip("no_panel_id")
        return None
    try:
        ref = GrafanaPanel(uid=ctx.uid, panel_id=raw_id, slug=ctx.slug, org_id=ctx.org_id)
        made = make("grafana", [], Options(grafana=ref))
    except ValidationError:
        skip("invalid")
        return None
    ctx.report.embedded += 1
    return made


def _flat_panels(dashboard: dict) -> list[dict]:
    """Every panel, with the panels of collapsed rows in place of the row."""
    out: list[dict] = []
    for panel in dashboard.get("panels") or []:
        if not isinstance(panel, dict):
            continue
        if panel.get("type") == "row":
            out += [p for p in panel.get("panels") or [] if isinstance(p, dict)]
        else:
            out.append(panel)
        if len(out) >= MAX_SOURCE_PANELS:
            break
    return out[:MAX_SOURCE_PANELS]


# --- Dashboard level ------------------------------------------------------------------------

_RANGES = (("15m", 900), ("1h", 3600), ("6h", 21600), ("24h", 86400), ("7d", 604800))
_RANGES_ALL = (*_RANGES, ("30d", 2592000))
_UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800, "M": 2592000, "y": 31536000}


def _seconds(text: str) -> int | None:
    m = re.fullmatch(r"\s*(\d+)\s*([smhdwMy])\s*", text or "")
    return int(m[1]) * _UNITS[m[2]] if m else None


def _time(dashboard: dict) -> str:
    raw = str(((dashboard.get("time") or {}).get("from")) or "")
    m = re.fullmatch(r"now-(\d+[smhdwMy])(?:/[a-zA-Z])?", raw)
    secs = _seconds(m[1]) if m else None
    if not secs:
        return "24h"
    return min(_RANGES_ALL, key=lambda r: abs(math.log(r[1] / secs)))[0]


def _refresh(dashboard: dict) -> int:
    secs = _seconds(str(dashboard.get("refresh") or ""))
    if not secs:
        return 0
    if secs <= 45:
        return 30
    if secs <= 180:
        return 60
    return 300 if secs <= 900 else 0


_VAR_KINDS = (
    ("device", r"instance|host|hostname|device|node|target|agent_host|ip|switch|router|sysname"),
    ("site", r"site|location|dc|datacenter|building|campus"),
    ("vendor", r"vendor|manufacturer"),
    ("type", r"type|role|device_type"),
)


def _variables(dashboard: dict, devices: Devices) -> tuple[dict[str, str], list[Variable]]:
    """Grafana variables that mean the same as a Monicomm one: {grafana name: monicomm name}."""
    var_map: dict[str, str] = {}
    out: list[Variable] = []
    for item in (dashboard.get("templating") or {}).get("list") or []:
        if not isinstance(item, dict) or item.get("type") not in ("query", "custom", "textbox"):
            continue
        name = str(item.get("name") or "")
        for ours, pattern in _VAR_KINDS:
            if re.fullmatch(rf"(?:{pattern})s?", name, re.I) and ours not in var_map.values():
                var_map[name] = ours
                current = (item.get("current") or {}).get("value")
                value = current[0] if isinstance(current, list) and current else current
                value = "" if not isinstance(value, str) or value in ("$__all", "All") else value
                if ours == "device" and value:
                    value = devices.find(value) or ""
                out.append(Variable(name=ours, value=value[:200]))  # type: ignore[arg-type]
                break
    return var_map, out


def unwrap(raw: Any) -> tuple[dict, dict]:
    """The dashboard model and Grafana's meta, from any of: the model itself, the HTTP API's
    {dashboard, meta}, or an "export for sharing externally" file."""
    if not isinstance(raw, dict):
        raise NotGrafana("not_grafana")
    if isinstance(raw.get("dashboard"), dict):
        return raw["dashboard"], raw.get("meta") if isinstance(raw.get("meta"), dict) else {}
    if raw.get("kind") == "monicomm-dashboard":
        raise NotGrafana("monicomm_file")
    if "rows" in raw and "panels" not in raw:
        raise NotGrafana("old_format")  # schema before Grafana 5: open and save it in a newer one
    if not isinstance(raw.get("panels"), list):
        raise NotGrafana("not_grafana")
    return raw, {}


def _slug(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:120]


def convert(raw: Any, devices: list[Device], now: datetime | None = None) -> Converted:
    dashboard, meta = unwrap(raw)
    title = str(dashboard.get("title") or "Grafana dashboard").strip()[:120] or "Grafana dashboard"
    uid = str(dashboard.get("uid") or "")
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", uid):
        uid = ""
    slug = str(meta.get("slug") or "") or _slug(title)
    org = meta.get("orgId") if isinstance(meta.get("orgId"), int) else 1
    found = Devices(devices)
    var_map, variables = _variables(dashboard, found)
    report = Report()
    ctx = Ctx(uid, _slug(slug), max(1, org), var_map, found, report)

    panels: list[Panel] = []
    bottom = 0
    for source in _flat_panels(dashboard):
        if len(panels) >= MAX_PANELS:
            title_ = str(source.get("title") or "")[:120]
            report.skipped.append(
                Skipped(title=title_, type=str(source.get("type") or "")[:40], reason="too_many")
            )
            continue
        panel = _convert_panel(source, ctx, bottom)
        if panel:
            panels.append(panel)
            bottom = max(bottom, panel.y + panel.h)

    # only keep variables some panel uses
    used = {
        value[1:]
        for p in panels
        for f in [q.filters for q in p.queries] + [p.options.filters]
        for value in f.device_ids
        if value.startswith("$")
    }
    version = dashboard.get("version")
    source = GrafanaSource(
        uid=uid,
        title=str(dashboard.get("title") or "")[:200],
        version=version if isinstance(version, int) else None,
        imported_at=now or datetime.now(UTC),
        native=report.native,
        embedded=report.embedded,
        skipped=report.skipped[:200],
    )
    report.missing_devices = sorted(set(report.missing_devices))[:50]
    spec = Spec(
        time=_time(dashboard),  # type: ignore[arg-type]
        refresh_s=_refresh(dashboard),  # type: ignore[arg-type]
        variables=[v for v in variables if v.name in used],
        panels=panels,
        grafana=source,
    )
    description = str(dashboard.get("description") or "")[:500]
    return Converted(DashboardIn(title=title, description=description, spec=spec), report)
