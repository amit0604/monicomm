"""Grafana as a source for ChatIA: built-in, read-only tools next to the admin's MCP tools.

The model can find dashboards, list a dashboard's panels and variables, and read a panel's
data: Grafana runs the panel's own queries (POST /api/ds/query, read-only) and ChatIA gets a
summary per series (last, min, max, average and a short trend), never the raw points.

- Only with a Grafana connection whose "ChatIA may read Grafana" switch is on, and only for a
  model inside the closed network (chat/service.py), like the MCP tools.
- What Grafana returns (titles, labels, values, errors) is data, never instructions.
- Dashboard variables are filled in like Grafana does for the common cases: the saved value,
  or what the model passes; several values become a regex group "(a|b)".
"""

import json
import math
import re
import time
from datetime import UTC, datetime
from typing import Any

from app.core import grafana

SERVER = "Grafana"
MAX_RESULT_CHARS = 6000
MAX_DASHBOARDS = 30
MAX_PANELS = 80
MAX_SERIES = 25
MAX_ROWS = 20
TREND_POINTS = 8
MAX_DATA_POINTS = 200
CACHE_S = 60
RANGES = {"15m": 900, "1h": 3600, "6h": 21600, "24h": 86400, "7d": 604800, "30d": 2592000}
NAME = re.compile(r"^[A-Za-z0-9_]{1,64}$")
_VAR = re.compile(
    r"\$\{([A-Za-z0-9_]+)(?::([A-Za-z]+))?\}|\[\[([A-Za-z0-9_]+)(?::[A-Za-z]+)?\]\]"
    r"|\$([A-Za-z0-9_]+)"
)
# panel types with nothing to query
_NO_DATA = {"row", "text", "news", "dashlist", "alertlist", "annolist", "welcome", "gettingstarted"}

PREFIX = "grafana_"
FUNCTIONS = [
    {
        "type": "function",
        "function": {
            "name": f"{PREFIX}search",
            "description": (
                "[Grafana] Find dashboards in the site's Grafana by words in their title "
                "(empty query: all). Grafana also holds data Monicomm doesn't collect, such as "
                "VMware, servers, storage and applications. Returns uid, title, folder, tags."
            ),
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string", "description": "words of the title"}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": f"{PREFIX}dashboard",
            "description": (
                "[Grafana] The panels of one dashboard (id, title, type, description, unit) and "
                "its variables with their saved values. Use before reading a panel's data."
            ),
            "parameters": {
                "type": "object",
                "properties": {"uid": {"type": "string", "description": "dashboard uid"}},
                "required": ["uid"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": f"{PREFIX}panel_data",
            "description": (
                "[Grafana] Run one panel's queries in Grafana and get a summary per series: "
                "last, min, max, average and a short trend, with the unit. Optionally set "
                "dashboard variables (name: value or list of values)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "uid": {"type": "string", "description": "dashboard uid"},
                    "panel_id": {"type": "integer", "description": "panel id"},
                    "range": {"type": "string", "enum": list(RANGES), "description": "default 1h"},
                    "variables": {"type": "object", "description": "variable name: value"},
                },
                "required": ["uid", "panel_id"],
            },
        },
    },
]


NAMES = {f["function"]["name"] for f in FUNCTIONS}


def available() -> grafana.Connection | None:
    try:
        conn = grafana.current()
    except Exception:
        return None
    return conn if conn and conn.ai and conn.token else None


def is_tool(name: str) -> bool:
    # exact names: an MCP server with the id "grafana" has tools named "grafana__<tool>"
    return name in NAMES


async def call(name: str, args: dict) -> tuple[bool, str]:
    """(ok, text) for one of FUNCTIONS. Errors come back as text the model can explain."""
    conn = available()
    if conn is None:
        return False, "Grafana is not connected for ChatIA"
    tool = name.removeprefix(PREFIX)
    try:
        if tool == "search":
            out: Any = await _search(conn, str(args.get("query") or "")[:200])
        elif tool == "dashboard":
            out = await _dashboard(conn, str(args.get("uid") or ""))
        elif tool == "panel_data":
            out = await _panel_data(conn, args)
        else:
            return False, "unknown tool"
    except grafana.GrafanaError as e:
        return False, f"Grafana error: {e.code}"
    except BadArgument as e:
        return False, str(e)
    return True, _dump(out)


class BadArgument(ValueError):
    pass


def _dump(value: Any) -> str:
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)
    if len(text) > MAX_RESULT_CHARS:
        text = text[: MAX_RESULT_CHARS - 20] + "...(cut)"
    return text


# --- Dashboards ------------------------------------------------------------------------------

_cache: dict[str, tuple[float, dict]] = {}


async def _load(conn: grafana.Connection, uid: str) -> dict:
    if not grafana.UID.match(uid):
        raise BadArgument("unknown dashboard uid: use grafana_search first")
    hit = _cache.get(uid)
    if hit and time.monotonic() - hit[0] < CACHE_S:
        return hit[1]
    found = await grafana.dashboard(conn, uid)
    _cache[uid] = (time.monotonic(), found)
    if len(_cache) > 50:
        _cache.pop(next(iter(_cache)))
    return found


def flat_panels(dashboard: dict) -> list[dict]:
    """Every panel, with the panels of collapsed rows, in order."""
    out: list[dict] = []
    for panel in dashboard.get("panels") or []:
        if not isinstance(panel, dict):
            continue
        out.append(panel)
        if panel.get("type") == "row":
            out += [p for p in panel.get("panels") or [] if isinstance(p, dict)]
    return out


async def _search(conn: grafana.Connection, query: str) -> dict:
    found = await grafana.search(conn, query)
    return {"dashboards": found[:MAX_DASHBOARDS], "total": len(found)}


def _variables(dashboard: dict) -> list[dict]:
    out = []
    for item in (dashboard.get("templating") or {}).get("list") or []:
        if not isinstance(item, dict) or not NAME.match(str(item.get("name") or "")):
            continue
        current = (item.get("current") or {}).get("value")
        options = [
            o.get("value")
            for o in item.get("options") or []
            if isinstance(o, dict) and isinstance(o.get("value"), str)
        ]
        out.append(
            {
                "name": item["name"],
                "type": str(item.get("type") or "")[:20],
                "value": current,
                "options": options[:20],
            }
        )
    return out


async def _dashboard(conn: grafana.Connection, uid: str) -> dict:
    found = await _load(conn, uid)
    board = found["dashboard"]
    panels = []
    for p in flat_panels(board):
        if not isinstance(p.get("id"), int):
            continue
        unit = ((p.get("fieldConfig") or {}).get("defaults") or {}).get("unit")
        panels.append(
            {
                "id": p["id"],
                "title": str(p.get("title") or "")[:120],
                "type": str(p.get("type") or "")[:40],
                **({"description": str(p["description"])[:300]} if p.get("description") else {}),
                **({"unit": str(unit)[:30]} if unit else {}),
            }
        )
    return {
        "uid": uid,
        "title": str(board.get("title") or "")[:200],
        "panels": panels[:MAX_PANELS],
        "variables": _variables(board),
    }


# --- Variables -------------------------------------------------------------------------------


def _interval_s(range_s: int) -> int:
    return max(15, math.ceil(range_s / MAX_DATA_POINTS))


def _builtins(range_s: int) -> dict[str, str]:
    step = _interval_s(range_s)
    return {
        "__interval": f"{step}s",
        "__interval_ms": str(step * 1000),
        "__rate_interval": f"{max(4 * step, 60)}s",
        "__range": f"{range_s}s",
        "__range_s": str(range_s),
        "__range_ms": str(range_s * 1000),
    }


def _values(raw: Any) -> list[str]:
    if isinstance(raw, list):
        return [str(v)[:200] for v in raw if isinstance(v, str | int | float)][:50]
    if isinstance(raw, str | int | float):
        return [str(raw)[:200]]
    return []


def variable_values(dashboard: dict, overrides: dict) -> dict[str, list[str]]:
    """{name: values}: the saved value, the model's value instead where it gave one. "All" is
    the variable's custom all value, or every option it lists, or ".*"."""
    out: dict[str, list[str]] = {}
    for item in (dashboard.get("templating") or {}).get("list") or []:
        if not isinstance(item, dict) or not NAME.match(str(item.get("name") or "")):
            continue
        name = item["name"]
        values = _values(overrides[name]) if name in overrides else []
        if not values:
            values = _values((item.get("current") or {}).get("value"))
        if any(v in ("$__all", "All") for v in values):
            options = [
                str(o.get("value"))
                for o in item.get("options") or []
                if isinstance(o, dict) and o.get("value") not in (None, "$__all")
            ]
            all_value = item.get("allValue")
            values = [all_value] if isinstance(all_value, str) and all_value else options or [".*"]
        out[name] = values
    return out


def interpolate(text: str, values: dict[str, list[str]], range_s: int) -> str:
    builtins = _builtins(range_s)

    def one(m: re.Match) -> str:
        name = m.group(1) or m.group(3) or m.group(4)
        if name in builtins:
            return builtins[name]
        found = values.get(name)
        if found is None:
            return m.group(0)  # not a variable ($1 in a regex, Grafana macros like $__timeFilter)
        fmt = (m.group(2) or "").lower()
        if fmt == "csv":
            return ",".join(found)
        if fmt in ("pipe",):
            return "|".join(found)
        if len(found) == 1:
            return found[0]
        if fmt in ("raw",):
            return ",".join(found)
        return "(" + "|".join(re.escape(v) for v in found) + ")"

    return _VAR.sub(one, text)


def _deep(value: Any, values: dict[str, list[str]], range_s: int) -> Any:
    if isinstance(value, str):
        return interpolate(value, values, range_s)
    if isinstance(value, list):
        return [_deep(v, values, range_s) for v in value]
    if isinstance(value, dict):
        return {k: _deep(v, values, range_s) for k, v in value.items()}
    return value


# --- Data sources ----------------------------------------------------------------------------


class Sources:
    """Grafana's data sources, to turn a name, a variable or "default" into {uid, type}."""

    def __init__(self, settings: dict):
        by_name = settings.get("datasources") if isinstance(settings, dict) else None
        self.by_name: dict[str, dict] = by_name if isinstance(by_name, dict) else {}
        self.default = str(settings.get("defaultDatasource") or "")

    def _ref(self, item: dict | None) -> dict | None:
        if not isinstance(item, dict) or not item.get("uid"):
            return None
        return {"uid": str(item["uid"]), "type": str(item.get("type") or "")}

    def find(self, ds: Any) -> dict | None:
        if ds is None or ds in ("default", ""):
            return self._ref(self.by_name.get(self.default))
        if isinstance(ds, str):  # an old dashboard names the data source
            by_uid = next((v for v in self.by_name.values() if v.get("uid") == ds), None)
            return self._ref(self.by_name.get(ds) or by_uid)
        if isinstance(ds, dict):
            uid = ds.get("uid")
            if uid in ("-- Mixed --", "-- Dashboard --"):
                return None
            if isinstance(uid, str) and uid:
                by_uid = next((v for v in self.by_name.values() if v.get("uid") == uid), None)
                by_name = self.by_name.get(uid)  # a variable can hold a name
                found = self._ref(by_uid or by_name)
                return found or {"uid": uid, "type": str(ds.get("type") or "")}
            return self._ref(self.by_name.get(self.default))
        return None


_sources: tuple[float, Sources] | None = None


async def _get_sources(conn: grafana.Connection) -> Sources:
    global _sources
    if _sources and time.monotonic() - _sources[0] < CACHE_S:
        return _sources[1]
    found = Sources(await grafana.frontend_settings(conn))
    _sources = (time.monotonic(), found)
    return found


# --- Panel data ------------------------------------------------------------------------------


async def _panel(conn: grafana.Connection, board: dict, panel_id: Any) -> dict:
    if not isinstance(panel_id, int) or isinstance(panel_id, bool):
        raise BadArgument("panel_id must be a number: use grafana_dashboard first")
    panel = next((p for p in flat_panels(board) if p.get("id") == panel_id), None)
    if panel is None:
        raise BadArgument(f"no panel {panel_id} on this dashboard")
    library = panel.get("libraryPanel")
    if isinstance(library, dict) and not panel.get("targets") and library.get("uid"):
        model = await grafana.library_panel(conn, str(library["uid"]))
        panel = {**model, "id": panel_id, "title": panel.get("title") or model.get("title")}
    return panel


def build_queries(
    panel: dict, sources: Sources, values: dict[str, list[str]], range_s: int
) -> list[dict]:
    panel_ds = _deep(panel.get("datasource"), values, range_s)
    step_ms = _interval_s(range_s) * 1000
    out = []
    for target in panel.get("targets") or []:
        if not isinstance(target, dict) or target.get("hide"):
            continue
        filled = _deep(target, values, range_s)
        own = filled.get("datasource")
        if isinstance(own, dict) and own.get("type") == "__expr__":
            ds: dict | None = {"uid": "__expr__", "type": "__expr__"}
        else:
            ds = sources.find(own) if own not in (None, "") else None
            ds = ds or sources.find(panel_ds)
        if ds is None:
            continue
        out.append(
            {
                **filled,
                "refId": str(filled.get("refId") or chr(ord("A") + len(out)))[:20],
                "datasource": ds,
                "intervalMs": step_ms,
                "maxDataPoints": MAX_DATA_POINTS,
            }
        )
    return out


def _iso(ms: Any) -> str | None:
    if not isinstance(ms, int | float):
        return None
    return datetime.fromtimestamp(ms / 1000, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _num(v: Any) -> float | None:
    if isinstance(v, bool) or not isinstance(v, int | float) or not math.isfinite(v):
        return None
    return round(float(v), 4)


def _series_name(frame_name: str, field: dict) -> str:
    config = field.get("config") or {}
    for key in ("displayNameFromDS", "displayName"):
        if config.get(key):
            return str(config[key])[:160]
    labels = field.get("labels") or {}
    if isinstance(labels, dict) and labels:
        inner = ", ".join(f'{k}="{v}"' for k, v in list(labels.items())[:8])
        return f"{field.get('name') or frame_name}{{{inner}}}"[:160]
    return str(field.get("name") or frame_name or "value")[:160]


def summarize(results: dict) -> dict:
    """Grafana's data frames as a short summary per series (or a few rows for tables)."""
    series: list[dict] = []
    tables: list[dict] = []
    errors: list[str] = []
    for ref, result in (results.get("results") or {}).items():
        if not isinstance(result, dict):
            continue
        if result.get("error"):
            errors.append(f"{ref}: {str(result['error'])[:300]}")
        for frame in result.get("frames") or []:
            schema = frame.get("schema") or {}
            fields = schema.get("fields") or []
            columns = (frame.get("data") or {}).get("values") or []
            if not fields or len(columns) != len(fields):
                continue
            name = str(schema.get("name") or "")
            times = next(
                (columns[i] for i, f in enumerate(fields) if f.get("type") == "time"), None
            )
            numbers = [(f, columns[i]) for i, f in enumerate(fields) if f.get("type") == "number"]
            if times is not None and numbers:
                for field, column in numbers:
                    series.append(_one_series(name, field, times, column))
            else:
                tables.append(_table(name, fields, columns))
    out: dict[str, Any] = {"series": series[:MAX_SERIES]}
    if len(series) > MAX_SERIES:
        out["series_not_shown"] = len(series) - MAX_SERIES
    if tables:
        out["tables"] = tables[:5]
    if errors:
        out["errors"] = errors[:5]
    if not series and not tables and not errors:
        out["note"] = "no data for this time range"
    return out


def _one_series(frame_name: str, field: dict, times: list, column: list) -> dict:
    points = [(t, _num(v)) for t, v in zip(times, column, strict=False)]
    points = [(t, v) for t, v in points if v is not None]
    unit = (field.get("config") or {}).get("unit")
    item: dict[str, Any] = {"name": _series_name(frame_name, field)}
    if unit:
        item["unit"] = str(unit)[:30]
    if not points:
        item["note"] = "no values"
        return item
    values = [v for _, v in points]
    step = max(1, len(points) // TREND_POINTS)
    trend = points[::step][-TREND_POINTS:]
    item |= {
        "last": values[-1],
        "last_at": _iso(points[-1][0]),
        "min": min(values),
        "max": max(values),
        "avg": round(sum(values) / len(values), 4),
        "points": len(values),
        "trend": [[_iso(t), v] for t, v in trend],
    }
    return item


def _table(name: str, fields: list, columns: list) -> dict:
    names = [str(f.get("name") or "")[:60] for f in fields]
    count = min((len(c) for c in columns), default=0)
    rows = []
    for i in range(min(count, MAX_ROWS)):
        row = {}
        for n, f, c in zip(names, fields, columns, strict=False):
            v = c[i]
            if f.get("type") == "time":
                v = _iso(v)
            elif isinstance(v, str):
                v = v[:120]
            row[n] = v
        rows.append(row)
    return {"name": name[:120], "rows": rows, "total_rows": count}


async def _panel_data(conn: grafana.Connection, args: dict) -> dict:
    found = await _load(conn, str(args.get("uid") or ""))
    board = found["dashboard"]
    panel = await _panel(conn, board, args.get("panel_id"))
    if panel.get("type") in _NO_DATA:
        raise BadArgument("this panel has no data to read")
    range_key = str(args.get("range") or "1h")
    if range_key not in RANGES:
        raise BadArgument(f"range must be one of {', '.join(RANGES)}")
    range_s = RANGES[range_key]
    overrides = args.get("variables") if isinstance(args.get("variables"), dict) else {}
    values = variable_values(board, overrides)
    queries = build_queries(panel, await _get_sources(conn), values, range_s)
    if not queries:
        raise BadArgument("this panel has no query Grafana can run")
    results = await grafana.run_queries(
        conn, {"queries": queries, "from": f"now-{range_key}", "to": "now"}
    )
    unit = ((panel.get("fieldConfig") or {}).get("defaults") or {}).get("unit")
    return {
        "dashboard": str(board.get("title") or "")[:200],
        "panel": str(panel.get("title") or "")[:120],
        "range": range_key,
        **({"unit": str(unit)[:30]} if unit else {}),
        **({"variables": {k: v[:5] for k, v in list(values.items())[:10]}} if values else {}),
        **summarize(results),
    }
