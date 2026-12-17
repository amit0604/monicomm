"""ChatIA's Grafana tools (app.ai.grafana_tools): find dashboards, list panels, read panel data.

A fake Grafana answers over httpx.MockTransport; nothing leaves the test."""

import asyncio
import json

import httpx
import pytest

from app.ai import grafana_tools as gt
from app.ai import llm_client
from app.core import grafana
from app.modules.chat import service as chat_service

DASHBOARD = {
    "uid": "vmw",
    "title": "VMware Overview",
    "templating": {
        "list": [
            {
                "name": "ds",
                "type": "datasource",
                "query": "prometheus",
                "current": {"value": "Prom"},
            },
            {"name": "vcenter", "type": "query", "current": {"value": "vc01"}},
            {
                "name": "host",
                "type": "query",
                "current": {"value": ["$__all"]},
                "options": [{"value": "$__all"}, {"value": "esx1"}, {"value": "esx2"}],
            },
        ]
    },
    "panels": [
        {
            "id": 1,
            "type": "stat",
            "title": "Powered on VMs",
            "datasource": {"type": "prometheus", "uid": "${ds}"},
            "fieldConfig": {"defaults": {"unit": "none"}},
            "targets": [
                {
                    "refId": "A",
                    "expr": 'count(vmware_vm_power_state{vcenter="$vcenter",host=~"$host"} == 1)',
                },
                {"refId": "B", "expr": "hidden", "hide": True},
            ],
        },
        {"id": 2, "type": "text", "title": "Notes"},
        {
            "id": 3,
            "type": "row",
            "title": "Hosts",
            "collapsed": True,
            "panels": [
                {
                    "id": 4,
                    "type": "timeseries",
                    "title": "Host CPU usage",
                    "datasource": None,
                    "targets": [{"refId": "A", "expr": "rate(x[$__rate_interval])"}],
                }
            ],
        },
        {"id": 5, "title": "Shared", "type": "stat", "libraryPanel": {"uid": "lib1"}},
    ],
}

FRAMES = {
    "results": {
        "A": {
            "frames": [
                {
                    "schema": {
                        "name": "A",
                        "fields": [
                            {"name": "Time", "type": "time"},
                            {
                                "name": "Value",
                                "type": "number",
                                "labels": {"host": "esx1"},
                                "config": {"unit": "percent"},
                            },
                        ],
                    },
                    "data": {
                        "values": [
                            [1_700_000_000_000 + i * 60_000 for i in range(30)],
                            [float(i) for i in range(29)] + [None],
                        ]
                    },
                }
            ]
        }
    }
}


class FakeGrafana:
    def __init__(self):
        self.posts: list[dict] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "POST":
            assert path == "/api/ds/query"
            body = json.loads(request.content)
            self.posts.append(body)
            return httpx.Response(200, json=FRAMES)
        if path == "/api/search":
            return httpx.Response(200, json=[{"uid": "vmw", "title": "VMware Overview"}])
        if path == "/api/dashboards/uid/vmw":
            return httpx.Response(200, json={"dashboard": DASHBOARD, "meta": {}})
        if path == "/api/frontend/settings":
            return httpx.Response(
                200,
                json={
                    "defaultDatasource": "Main",
                    "datasources": {
                        "Prom": {"uid": "p1", "type": "prometheus"},
                        "Main": {"uid": "m1", "type": "prometheus"},
                    },
                },
            )
        if path == "/api/library-elements/lib1":
            model = {
                "title": "Shared",
                "type": "stat",
                "datasource": {"uid": "p1", "type": "prometheus"},
                "targets": [{"refId": "A", "expr": "lib_expr"}],
            }
            return httpx.Response(200, json={"result": {"model": model}})
        return httpx.Response(404)


@pytest.fixture
def fake(monkeypatch):
    server = FakeGrafana()
    monkeypatch.setattr(grafana, "transport", httpx.MockTransport(server))
    conn = grafana.Connection(url="https://grafana.lab.local", token="")
    monkeypatch.setattr(gt, "available", lambda: conn)
    monkeypatch.setattr(grafana, "_token", lambda c: "tok")
    gt._cache.clear()
    monkeypatch.setattr(gt, "_sources", None)
    return server


def call(name: str, args: dict) -> tuple[bool, dict | str]:
    ok, text = asyncio.run(gt.call(name, args))
    try:
        return ok, json.loads(text)
    except ValueError:
        return ok, text


def test_search_and_dashboard_list_panels_and_variables(fake):
    ok, found = call("grafana_search", {"query": "vmware"})
    assert ok and found["dashboards"][0]["uid"] == "vmw"
    ok, board = call("grafana_dashboard", {"uid": "vmw"})
    assert ok and board["title"] == "VMware Overview"
    assert [p["id"] for p in board["panels"]] == [1, 2, 3, 4, 5]  # collapsed row's panel too
    assert {v["name"] for v in board["variables"]} == {"ds", "vcenter", "host"}


def test_panel_data_fills_variables_and_data_source_and_summarizes(fake):
    ok, data = call("grafana_panel_data", {"uid": "vmw", "panel_id": 1, "range": "6h"})
    assert ok, data
    sent = fake.posts[-1]
    assert (sent["from"], sent["to"]) == ("now-6h", "now")
    assert len(sent["queries"]) == 1  # the hidden query isn't run
    q = sent["queries"][0]
    assert q["datasource"] == {"uid": "p1", "type": "prometheus"}  # ${ds} = "Prom" by name
    assert q["expr"] == 'count(vmware_vm_power_state{vcenter="vc01",host=~"(esx1|esx2)"} == 1)'
    s = data["series"][0]
    assert s["name"] == 'Value{host="esx1"}' and s["unit"] == "percent"
    assert (s["last"], s["min"], s["max"], s["points"]) == (28.0, 0.0, 28.0, 29)
    assert s["avg"] == 14.0 and len(s["trend"]) <= gt.TREND_POINTS
    assert s["last_at"].endswith("Z")
    assert data["dashboard"] == "VMware Overview" and data["panel"] == "Powered on VMs"


def test_the_model_can_set_a_variable(fake):
    ok, _ = call(
        "grafana_panel_data", {"uid": "vmw", "panel_id": 1, "variables": {"host": ["esx2"]}}
    )
    assert ok and 'host=~"esx2"' in fake.posts[-1]["queries"][0]["expr"]


def test_default_data_source_builtins_and_library_panels(fake):
    ok, _ = call("grafana_panel_data", {"uid": "vmw", "panel_id": 4, "range": "24h"})
    q = fake.posts[-1]["queries"][0]
    assert ok and q["datasource"]["uid"] == "m1"  # no data source: Grafana's default
    assert q["expr"] == "rate(x[1728s])"  # 24 h / 200 points = 432 s step, 4 x for rate
    ok, _ = call("grafana_panel_data", {"uid": "vmw", "panel_id": 5})
    assert ok and fake.posts[-1]["queries"][0]["expr"] == "lib_expr"


@pytest.mark.parametrize(
    ("args", "message"),
    [
        ({"uid": "../x", "panel_id": 1}, "unknown dashboard uid"),
        ({"uid": "vmw", "panel_id": "1"}, "panel_id must be a number"),
        ({"uid": "vmw", "panel_id": 99}, "no panel 99"),
        ({"uid": "vmw", "panel_id": 2}, "no data to read"),
        ({"uid": "vmw", "panel_id": 1, "range": "1y"}, "range must be one of"),
    ],
)
def test_bad_arguments_are_explained_to_the_model(fake, args, message):
    ok, text = call("grafana_panel_data", args)
    assert not ok and message in text
    assert not fake.posts


def test_grafana_errors_and_no_connection(fake, monkeypatch):
    ok, text = call("grafana_dashboard", {"uid": "nope"})
    assert (ok, text) == (False, "Grafana error: not_found")
    monkeypatch.setattr(gt, "available", lambda: None)
    assert call("grafana_search", {}) == (False, "Grafana is not connected for ChatIA")


def test_only_the_query_endpoint_is_ever_posted_to():
    conn = grafana.Connection(url="https://grafana.lab.local")
    with pytest.raises(grafana.GrafanaError, match="not_found"):
        asyncio.run(grafana._request(conn, None, "/api/dashboards/db", query={"x": 1}))


def test_available_needs_the_switch_and_a_token(monkeypatch):
    conn = grafana.Connection(url="https://g.lab.local", token="sealed", ai=False)
    monkeypatch.setattr(grafana, "current", lambda: conn)
    assert gt.available() is None
    conn.ai = True
    assert gt.available() is conn
    conn.token = ""
    assert gt.available() is None


def test_interpolate_formats_and_leaves_other_dollars_alone():
    values = {"a": ["x"], "m": ["p.q", "r"]}
    assert gt.interpolate("$a ${a} [[a]]", values, 3600) == "x x x"
    assert gt.interpolate("${m:csv} ${m:pipe} $m", values, 3600) == r"p.q,r p.q|r (p\.q|r)"
    assert gt.interpolate("$__timeFilter(t) $1 $unknown", values, 3600) == (
        "$__timeFilter(t) $1 $unknown"
    )
    assert gt.interpolate("$__interval $__range", {}, 3600) == "18s 3600s"


def test_summarize_tables_errors_and_empty():
    table = {
        "results": {
            "A": {
                "frames": [
                    {
                        "schema": {
                            "name": "datastores",
                            "fields": [{"name": "name", "type": "string"}, {"name": "free"}],
                        },
                        "data": {"values": [["ds1", "ds2"], [10, 20]]},
                    }
                ]
            },
            "B": {"error": "parse error"},
        }
    }
    out = gt.summarize(table)
    assert out["tables"][0]["rows"] == [{"name": "ds1", "free": 10}, {"name": "ds2", "free": 20}]
    assert out["errors"] == ["B: parse error"]
    assert gt.summarize({"results": {}}) == {"series": [], "note": "no data for this time range"}


def test_chat_offers_grafana_tools_and_reports_their_use(fake, monkeypatch):
    monkeypatch.setattr(chat_service.mcp_tools, "enabled_tools", lambda: [])
    turns = iter(
        [
            {
                "content": "",
                "tool_calls": [
                    {
                        "id": "c1",
                        "function": {
                            "name": "grafana_panel_data",
                            "arguments": json.dumps({"uid": "vmw", "panel_id": 1}),
                        },
                    }
                ],
            },
            {"content": "Grafana, VMware Overview / Powered on VMs: 28.", "tool_calls": []},
        ]
    )
    seen: list[list[dict]] = []

    async def fake_turn(messages, tools):
        seen.append(list(messages))
        assert {t["function"]["name"] for t in tools} == gt.NAMES
        return next(turns)

    monkeypatch.setattr(llm_client, "chat_with_tools", fake_turn)
    reply, used = asyncio.run(
        chat_service._answer_with_tools([{"role": "user", "content": "how many VMs?"}], "ollama")
    )
    assert reply.startswith("Grafana, VMware Overview")
    assert [u.model_dump() for u in used] == [
        {"server": "Grafana", "tool": "panel_data", "ok": True}
    ]
    tool_msg = seen[1][-1]
    assert tool_msg["role"] == "tool" and tool_msg["tool_call_id"] == "c1"
    assert tool_msg["content"].startswith("<TOOL_RESULT>") and '"last":28.0' in tool_msg["content"]


def test_a_cloud_model_never_gets_grafana_tools(fake, monkeypatch):
    async def plain(messages):
        return "demo answer"

    async def never(messages, tools):
        raise AssertionError("no tools for a cloud model")

    monkeypatch.setattr(llm_client, "chat", plain)
    monkeypatch.setattr(llm_client, "chat_with_tools", never)
    reply, used = asyncio.run(
        chat_service._answer_with_tools([{"role": "user", "content": "q"}], "gemini")
    )
    assert (reply, used) == ("demo answer", [])
