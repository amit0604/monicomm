"""Grafana import: the converter, the Admin connection (GET-only client) and the import API.

The fixture `grafana_network.json` is a sample dashboard written for these tests."""

import asyncio
import json
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app import db
from app.core import auth, users
from app.core import grafana as client_mod
from app.core.config import get_settings
from app.main import app
from app.modules.dashboard.demo import DemoSource
from app.modules.dashboards import grafana, grafana_router, store
from app.modules.dashboards.models import Dashboard, Spec
from tests.dbtest import URL, needs_db, reset

FIXTURE = Path(__file__).with_name("grafana_network.json")
PASSWORD = "correct-horse-1"


def sample() -> dict:
    return json.loads(FIXTURE.read_text("utf-8"))


@pytest.fixture
def devices():
    return DemoSource().devices()


# --- Converter ------------------------------------------------------------------------------


def by_title(converted: grafana.Converted) -> dict:
    return {p.title: p for p in converted.dashboard.spec.panels}


def test_sample_dashboard_converts_native_embedded_and_skipped(devices):
    now = datetime(2026, 12, 14, tzinfo=UTC)
    c = grafana.convert(sample(), devices, now)
    d = c.dashboard
    assert d.title == "Core network (Grafana)" and d.description.startswith("Uplinks")
    assert d.spec.time == "6h" and d.spec.refresh_s == 60
    assert [v.name for v in d.spec.variables] == ["device"]  # "app" means nothing here
    src = d.spec.grafana
    assert src and src.uid == "core-net-01" and src.version == 7 and src.imported_at == now
    assert (src.native, src.embedded) == (8, 3) == (c.report.native, c.report.embedded)
    assert [(s.title, s.reason) for s in src.skipped] == [("Grafana news", "no_panel_id")]

    p = by_title(c)
    stat = p["Core switch reachable"]
    assert stat.type == "stat" and stat.queries[0].metric == "reachable"
    assert stat.queries[0].filters.device_ids == ["demo-1"]  # matched by IP
    assert stat.queries[0].agg == "last" and stat.queries[0].group_by == "none"

    traffic = p["Uplink traffic"]
    assert [q.metric for q in traffic.queries] == ["if_in_bps", "if_out_bps"]
    assert traffic.queries[0].filters.device_ids == ["$device"]
    assert traffic.queries[0].filters.instances == ["Te1/1/1"]
    assert traffic.queries[0].group_by == "instance" and traffic.options.area
    assert (traffic.x, traffic.w) == (3, 9)  # 24 Grafana columns -> 12

    cpu = p["Core CPU"]
    assert cpu.type == "gauge" and cpu.queries[0].metric == "cpu_pct"
    assert cpu.queries[0].filters.device_ids == ["demo-1"]  # matched by name
    assert (cpu.options.warn, cpu.options.crit, cpu.options.min, cpu.options.max) == (
        70,
        90,
        0,
        100,
    )

    assert p["Ping round trip"].queries[0].metric == "ping_rtt_ms"  # InfluxDB query builder
    assert p["Ping round trip"].queries[0].filters.device_ids == ["$device"]
    loss = p["Packet loss to the WAN router"]  # raw InfluxQL
    assert loss.queries[0].metric == "ping_loss_pct"
    assert loss.queries[0].filters.device_ids == ["demo-3"]

    errors = p["Interface errors on core 2"]  # inside a collapsed row
    assert errors.type == "table" and errors.queries[0].shape == "total"
    assert (
        errors.queries[0].metric == "if_in_errors_ps" and errors.queries[0].group_by == "instance"
    )
    assert p["Devices up"].type == "status"
    assert p["Devices up"].options.filters.device_ids == ["$device"]

    text = p["Notes"]
    assert text.type == "text" and "alert" not in text.options.text
    assert (
        text.options.text.splitlines()[0] == "On call" and "NOC & network team" in text.options.text
    )

    for title in ("Traffic by application", "Error budget", "Everything but the lab"):
        panel = p[title]
        assert panel.type == "grafana" and not panel.queries
        assert panel.options.grafana.uid == "core-net-01"
        assert panel.options.grafana.slug == "core-network-grafana"
    assert p["Traffic by application"].options.grafana.panel_id == 7
    Spec.model_validate(d.spec.model_dump(mode="json"))  # what is saved validates again


@pytest.mark.parametrize(
    ("text", "metric"),
    [
        ('rate(ifHCInOctets{instance="a"}[5m])*8', "if_in_bps"),
        ("rate(ifHCOutOctets[5m]) * 8 / (ifHighSpeed * 1e6) * 100", "if_out_util_pct"),
        ("SELECT mean(bytes_recv) FROM net", "if_in_bps"),
        ("rate(ifOutErrors[5m])", "if_out_errors_ps"),
        ("ifOperStatus", "if_oper_up"),
        ("probe_icmp_duration_seconds", "ping_rtt_ms"),
        ("icmppingloss[{HOST.HOST}]", "ping_loss_pct"),
        ('up{job="snmp"}', "reachable"),
        ("hrProcessorLoad", "cpu_pct"),
        ("ciscoMemoryPoolUsed", "memory_pct"),
        ("entSensorValue", "temperature_c"),
        ("sysUpTime", "uptime_s"),
        ("rate(ifHCInOctets[5m]) + rate(ifHCOutOctets[5m])", None),  # both ways at once
        ("ifHCOctets", None),  # no way given
        ("rate(ifInErrors[5m]) - rate(ifOutErrors[5m])", None),
        ("node_filesystem_avail_bytes", None),
        ("util_in", "if_in_util_pct"),
        # VMware / OS exporters: not Monicomm's devices, even when they say "cpu" or "memory"
        ("avg(vmware_vm_num_cpu)", None),
        ("avg(vmware_vm_memory_max)", None),
        ("vmware_host_cpu_usage / vmware_host_cpu_max * 100", None),
        ("avg(vmware_host_num_cpu)", None),
        ('100 - avg(rate(node_cpu_seconds_total{mode="idle"}[5m])) * 100', None),
        ("windows_cpu_time_total", None),
        ("SELECT mean(usage_user) FROM cpu", "cpu_pct"),
    ],
)
def test_guess_metric(text, metric):
    assert grafana.guess_metric(text) == metric


def test_unwrap_accepts_the_api_reply_and_refuses_other_files(devices):
    wrapped = {"dashboard": sample(), "meta": {"slug": "core-net", "orgId": 3}}
    c = grafana.convert(wrapped, devices)
    embed = next(p for p in c.dashboard.spec.panels if p.type == "grafana")
    assert (embed.options.grafana.slug, embed.options.grafana.org_id) == ("core-net", 3)
    for raw, code in (
        ({"kind": "monicomm-dashboard", "version": 1}, "monicomm_file"),
        ({"rows": [], "title": "old"}, "old_format"),
        ({"title": "x"}, "not_grafana"),
        ([1, 2], "not_grafana"),
    ):
        with pytest.raises(grafana.NotGrafana, match=code):
            grafana.convert(raw, devices)


def test_without_a_uid_panels_that_need_grafana_are_skipped(devices):
    raw = sample()
    del raw["uid"]
    c = grafana.convert(raw, devices)
    assert c.report.embedded == 0 and c.dashboard.spec.grafana.uid == ""
    assert {s.reason for s in c.report.skipped} == {"no_uid"}


def test_too_many_panels_and_unknown_devices_are_reported(devices):
    raw = {
        "uid": "big",
        "title": "Big",
        "panels": [
            {"id": i, "type": "text", "options": {"content": f"#{i}"}, "gridPos": {"w": 4}}
            for i in range(45)
        ]
        + [
            {
                "id": 99,
                "type": "timeseries",
                "targets": [{"expr": 'probe_success{instance="10.20.30.40"}'}],
            }
        ],
    }
    c = grafana.convert(raw, devices)
    assert len(c.dashboard.spec.panels) == 40
    assert [s.reason for s in c.report.skipped] == ["too_many"] * 6
    assert c.dashboard.spec.time == "24h" and c.dashboard.spec.refresh_s == 0


def test_unknown_device_name_falls_back_to_the_embed_and_ip_is_kept(devices):
    raw = {
        "uid": "u",
        "title": "t",
        "panels": [
            {"id": 1, "type": "stat", "targets": [{"expr": 'probe_success{host="nowhere"}'}]},
            {"id": 2, "type": "stat", "targets": [{"expr": 'probe_success{host="10.1.2.3:9116"}'}]},
            {"id": 3, "type": "stat", "targets": [{"expr": 'probe_success{host=~"a.*"}'}]},
            {"id": 4, "type": "stat", "targets": [{"expr": 'probe_success{host=~"$other"}'}]},
            {
                "id": 5,
                "type": "timeseries",
                "targets": [
                    {"expr": 'probe_success{instance=~"^(192\\\\.0\\\\.2\\\\.1|DEMO-core-sw-02)$"}'}
                ],
            },
        ],
    }
    c = grafana.convert(raw, devices)
    types = [p.type for p in c.dashboard.spec.panels]
    assert types == ["grafana", "stat", "grafana", "grafana", "timeseries"]
    assert c.dashboard.spec.panels[1].queries[0].filters.device_ids == ["10.1.2.3"]
    assert c.dashboard.spec.panels[4].queries[0].filters.device_ids == ["demo-1", "demo-2"]
    assert c.report.missing_devices == ["10.1.2.3:9116"]


@pytest.mark.parametrize(
    ("time", "refresh", "want"),
    [("now-5m", "10s", ("15m", 30)), ("now-2d", "5m", ("24h", 300)), ("now-90d", "1h", ("30d", 0))],
)
def test_time_and_refresh(devices, time, refresh, want):
    raw = {"uid": "u", "title": "t", "panels": [], "time": {"from": time}, "refresh": refresh}
    spec = grafana.convert(raw, devices).dashboard.spec
    assert (spec.time, spec.refresh_s) == want


def test_a_grafana_panel_must_name_its_grafana_panel():
    base = {"id": "a", "x": 0, "y": 0, "w": 4, "h": 4}
    with pytest.raises(ValidationError):
        Spec.model_validate({"panels": [{**base, "type": "grafana"}]})
    with pytest.raises(ValidationError):
        Spec.model_validate(
            {
                "panels": [
                    {**base, "type": "text", "options": {"grafana": {"uid": "x", "panel_id": 1}}}
                ]
            }
        )
    with pytest.raises(ValidationError):  # a uid goes into a URL path
        Spec.model_validate(
            {
                "panels": [
                    {
                        **base,
                        "type": "grafana",
                        "options": {"grafana": {"uid": "../x", "panel_id": 1}},
                    }
                ]
            }
        )


def run(coro):
    return asyncio.run(coro)


# --- Admin connection and the GET-only client -----------------------------------------------

seen: list[httpx.Request] = []
EMBEDDING = {"allowed": True}  # grafana.ini allow_embedding


def grafana_server(request: httpx.Request) -> httpx.Response:
    seen.append(request)
    assert request.method == "GET"  # Monicomm only reads Grafana
    path = request.url.path
    authed = request.headers.get("authorization") == "Bearer glsa_good"
    if path == "/api/health":
        return httpx.Response(200, json={"database": "ok", "version": "11.3.0"})
    if path == "/login":
        deny = {} if EMBEDDING["allowed"] else {"X-Frame-Options": "deny"}
        return httpx.Response(200, content=b"<html>", headers=deny)
    if not authed:
        return httpx.Response(401, json={"message": "Unauthorized"})
    if path == "/api/search":
        return httpx.Response(
            200,
            json=[
                {
                    "uid": "core-net-01",
                    "title": "Core network",
                    "folderTitle": "NOC",
                    "tags": ["net"],
                },
                {"uid": "bad uid!", "title": "skipped"},
            ],
        )
    if path == "/api/dashboards/uid/core-net-01":
        return httpx.Response(200, json={"dashboard": sample(), "meta": {"slug": "core-network"}})
    if path == "/api/dashboards/uid/huge":
        return httpx.Response(200, content=b"[" + b"0," * (6 * 1024 * 1024) + b"0]")
    if path == "/api/dashboards/uid/broken":
        return httpx.Response(200, content=b"<html>")
    return httpx.Response(404)


@pytest.fixture
def api(monkeypatch, tmp_path):
    monkeypatch.setitem(users.SCRYPT, "n", 16)
    for key, value in {
        "ENV": "dev",
        "GRAFANA_FRAME_SRC": "https://grafana.noc.local",
        "DEMO_DATA": "true",
        "AUTH_PROVIDER": "local",
        "USERS_FILE": str(tmp_path / "users.json"),
        "CONFIG_DIR": str(tmp_path / "config"),
        "SECRET_KEY": Fernet.generate_key().decode(),
    }.items():
        monkeypatch.setenv(f"MONICOMM_{key}", value)
    get_settings.cache_clear()
    auth._sessions.clear()
    seen.clear()
    EMBEDDING["allowed"] = True
    client_mod._embed_seen.clear()
    monkeypatch.setattr(client_mod, "transport", httpx.MockTransport(grafana_server))
    users.add(get_settings(), users.NewUser(name="admin", role="admin", password=PASSWORD))
    users.add(get_settings(), users.NewUser(name="tech", role="technician", password=PASSWORD))
    users.add(get_settings(), users.NewUser(name="view", role="viewer", password=PASSWORD))
    with TestClient(app) as c:
        c.post("/api/v1/auth/session", json={"name": "admin", "password": PASSWORD})
        yield c
    auth._sessions.clear()
    get_settings.cache_clear()


def login(c: TestClient, name: str) -> None:
    c.post("/api/v1/auth/session", json={"name": name, "password": PASSWORD})


ADMIN = "/api/v1/admin/grafana"
CONN = {
    "url": "http://grafana:3000/",
    "embed_url": "https://grafana.noc.local",
    "token": "glsa_good",
}


def test_admin_saves_the_connection_and_never_returns_the_token(api, tmp_path):
    assert api.get(ADMIN).json()["configured"] is False
    saved = api.put(ADMIN, json=CONN).json()
    assert saved["url"] == "http://grafana:3000" and saved["has_token"]
    assert "glsa_good" not in json.dumps(api.get(ADMIN).json())
    assert "glsa_good" not in (tmp_path / "config" / "grafana.json").read_text()  # sealed
    # an empty token keeps the stored one
    kept = api.put(ADMIN, json={**CONN, "token": "", "embed": False}).json()
    assert kept["has_token"] and kept["embed"] is False
    off = api.get("/api/v1/dashboards/grafana").json()
    assert off == {"connected": True, "embed_url": None, "grafana_url": None}
    api.put(ADMIN, json={**CONN, "token": ""})
    status = api.get("/api/v1/dashboards/grafana").json()
    assert status == {
        "connected": True,
        "embed_url": "https://grafana.noc.local",
        "grafana_url": "https://grafana.noc.local",
        "embed_blocked": None,
        "origin": "https://grafana.noc.local",
    }
    assert api.delete(ADMIN).status_code == 204
    assert api.get(ADMIN).json()["configured"] is False


def test_admin_refuses_addresses_outside_the_closed_network(api):
    outside = "https://grafana.example.com"  # airgap: allow
    assert api.put(ADMIN, json={**CONN, "url": outside}).status_code == 400
    assert api.put(ADMIN, json={**CONN, "embed_url": outside}).status_code == 400
    assert api.put(ADMIN, json={**CONN, "url": "ftp://grafana"}).status_code == 400


def test_test_connection_uses_get_only_and_reports_errors(api):
    ok = api.post(f"{ADMIN}/test", json=CONN).json()
    assert ok == {
        "ok": True,
        "version": "11.3.0",
        "dashboards": 2,
        "embedding": None,
        "origin": "https://grafana.noc.local",
    }
    assert {r.method for r in seen} == {"GET"}
    bad = api.post(f"{ADMIN}/test", json={**CONN, "token": "glsa_wrong"}).json()
    assert bad == {"ok": False, "error": "unauthorized"}
    api.put(ADMIN, json=CONN)  # saved: the stored token is used when none is typed
    assert api.post(f"{ADMIN}/test", json={**CONN, "token": ""}).json()["ok"] is True


def test_admin_only(api):
    login(api, "tech")
    assert api.get(ADMIN).status_code == 403
    assert api.put(ADMIN, json=CONN).status_code == 403


def test_client_errors(monkeypatch, grafana_transport):
    conn = client_mod.Connection(url="http://grafana:3000")
    with pytest.raises(client_mod.GrafanaError, match="too_big"):
        run(client_mod._get(conn, "glsa_good", "/api/dashboards/uid/huge"))
    with pytest.raises(client_mod.GrafanaError, match="bad_reply"):
        run(client_mod._get(conn, "glsa_good", "/api/dashboards/uid/broken"))
    with pytest.raises(client_mod.GrafanaError, match="not_found"):
        run(client_mod.dashboard(conn, "../../api/admin"))
    with pytest.raises(client_mod.GrafanaError, match="not_found"):
        run(client_mod._get(conn, "glsa_good", "/nothing"))

    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(client_mod, "transport", httpx.MockTransport(down))
    with pytest.raises(client_mod.GrafanaError, match="unreachable"):
        run(client_mod.test(conn, None))

    def teapot(request: httpx.Request) -> httpx.Response:
        return httpx.Response(418)

    monkeypatch.setattr(client_mod, "transport", httpx.MockTransport(teapot))
    with pytest.raises(client_mod.GrafanaError, match="bad_reply"):
        run(client_mod.search(conn, ""))


@pytest.fixture
def grafana_transport(monkeypatch):
    monkeypatch.setattr(client_mod, "transport", httpx.MockTransport(grafana_server))


# --- Import API (the database is faked here; tests/dashboards/test_saved.py covers the store) --


class FakeStore:
    """Just enough of store.py for the import endpoint."""

    def __init__(self):
        self.boards: dict[str, Dashboard] = {}

    def install(self, monkeypatch):
        @contextmanager
        def connection():
            yield None

        monkeypatch.setattr(grafana_router, "connection", connection)
        monkeypatch.setattr(store, "list_for", lambda _db, _me: list(self.boards.values()))
        monkeypatch.setattr(store, "get", lambda _db, _me, i: self.boards[i])
        monkeypatch.setattr(store, "create", self.create)
        monkeypatch.setattr(store, "update", self.update)

    def _make(self, id_, me, body, version) -> Dashboard:
        board = Dashboard(
            id=id_,
            title=body.title,
            description=body.description,
            owner=me.name,
            sharing="private",
            version=version,
            updated_at=datetime.now(UTC),
            updated_by=me.name,
            starred=False,
            can_edit=True,
            spec=body.spec,
            grafana_uid=(body.spec.grafana.uid or None) if body.spec.grafana else None,
        )
        self.boards[id_] = board
        return board

    def create(self, _db, me, body):
        return self._make(f"00000000-0000-0000-0000-00000000000{len(self.boards) + 1}", me, body, 1)

    def update(self, _db, me, id_, body):
        assert body.version == self.boards[id_].version and body.sharing is None
        return self._make(id_, me, body, body.version + 1)


IMPORT = "/api/v1/dashboards/grafana/import"


def test_import_a_file_then_again_updates_or_adds(api, monkeypatch):
    fake = FakeStore()
    fake.install(monkeypatch)
    login(api, "tech")
    res = api.post(IMPORT, json={"dashboard": sample()})
    assert res.status_code == 200, res.text
    body = res.json()
    assert (body["native"], body["embedded"], body["updated"]) == (8, 3, False)
    assert body["skipped"][0]["reason"] == "no_panel_id"
    first = body["dashboard"]["id"]
    assert body["dashboard"]["grafana_uid"] == "core-net-01"

    again = api.post(IMPORT, json={"dashboard": sample()})
    assert again.status_code == 409
    assert again.json()["detail"] == {
        "code": "already_imported",
        "id": first,
        "title": "Core network (Grafana)",
        "can_edit": True,
    }
    updated = api.post(IMPORT, json={"dashboard": sample(), "replace": first}).json()
    assert updated["updated"] and updated["dashboard"]["version"] == 2
    added = api.post(IMPORT, json={"dashboard": sample(), "new": True}).json()
    assert added["dashboard"]["id"] != first and len(fake.boards) == 2

    other = {**sample(), "uid": "another"}
    assert api.post(IMPORT, json={"dashboard": other, "replace": first}).status_code == 409


def test_import_refuses_bad_input_and_viewers(api, monkeypatch):
    FakeStore().install(monkeypatch)
    login(api, "tech")
    assert api.post(IMPORT, json={}).status_code == 422
    assert api.post(IMPORT, json={"dashboard": {"a": 1}, "uid": "x"}).status_code == 422
    res = api.post(IMPORT, json={"dashboard": {"kind": "monicomm-dashboard"}})
    assert res.status_code == 422 and res.json()["detail"] == {"code": "monicomm_file"}
    assert api.post(IMPORT, json={"uid": "core-net-01"}).status_code == 404  # no connection
    assert api.get("/api/v1/dashboards/grafana/search").status_code == 404
    login(api, "view")
    assert api.post(IMPORT, json={"dashboard": sample()}).status_code == 403
    assert api.get("/api/v1/dashboards/grafana/search").status_code == 403
    gone = api.get("/api/v1/dashboards/grafana").json()
    assert gone == {"connected": False, "embed_url": None, "grafana_url": None}


def test_search_and_import_from_the_connection(api, monkeypatch):
    fake = FakeStore()
    fake.install(monkeypatch)
    api.put(ADMIN, json=CONN)
    login(api, "tech")
    found = api.get("/api/v1/dashboards/grafana/search", params={"q": "core"}).json()["items"]
    assert found == [
        {
            "uid": "core-net-01",
            "title": "Core network",
            "folder": "NOC",
            "tags": ["net"],
            "imported": [],
        }
    ]
    assert seen[-1].url.params["query"] == "core"
    res = api.post(IMPORT, json={"uid": "core-net-01"})
    assert res.status_code == 200, res.text
    board = res.json()["dashboard"]
    embed = next(p for p in board["spec"]["panels"] if p["type"] == "grafana")
    assert embed["options"]["grafana"]["slug"] == "core-network"
    again = api.get("/api/v1/dashboards/grafana/search").json()["items"][0]
    assert again["imported"] == [{"id": board["id"], "title": board["title"]}]
    missing = api.post(IMPORT, json={"uid": "nope"})
    assert missing.status_code == 502 and missing.json()["detail"] == {"code": "not_found"}


@needs_db
def test_import_is_stored_as_a_normal_dashboard(api, monkeypatch):
    """With the real database: the import is a dashboard like any other, found by its uid."""
    reset()
    monkeypatch.setenv("MONICOMM_DATABASE_URL", URL)
    get_settings.cache_clear()
    db.close()
    try:
        with db.pool().connection() as conn:
            db.migrate(conn)
        login(api, "tech")
        created = api.post(IMPORT, json={"dashboard": sample()}).json()["dashboard"]
        listed = api.get("/api/v1/dashboards").json()["items"]
        assert [i["grafana_uid"] for i in listed] == ["core-net-01"]
        opened = api.get(f"/api/v1/dashboards/{created['id']}").json()
        assert opened["spec"]["grafana"]["native"] == 8 and opened["grafana_uid"] == "core-net-01"
        assert api.post(IMPORT, json={"dashboard": sample()}).status_code == 409
        replaced = api.post(IMPORT, json={"dashboard": sample(), "replace": created["id"]})
        assert replaced.json()["dashboard"]["version"] == 2
    finally:
        db.close()


def test_import_refuses_a_uid_that_is_a_path(api, monkeypatch):
    FakeStore().install(monkeypatch)
    login(api, "tech")
    for uid in ("../../api/admin/users", "a/b", "x?y=1", ""):
        assert api.post(IMPORT, json={"uid": uid}).status_code == 422


def test_status_says_why_panels_from_grafana_are_blocked(api, monkeypatch):
    api.put(ADMIN, json=CONN)
    monkeypatch.setenv("MONICOMM_GRAFANA_FRAME_SRC", "")
    get_settings.cache_clear()
    status = api.get("/api/v1/dashboards/grafana").json()
    assert (status["embed_url"], status["embed_blocked"]) == (None, "frame_src")
    assert status["grafana_url"] == "https://grafana.noc.local"
    monkeypatch.setenv("MONICOMM_GRAFANA_FRAME_SRC", "grafana.noc.local")  # a host source works too
    get_settings.cache_clear()
    EMBEDDING["allowed"] = False  # allow_embedding off: Grafana sends X-Frame-Options: deny
    status = api.get("/api/v1/dashboards/grafana").json()
    assert (status["embed_url"], status["embed_blocked"]) == (None, "grafana")
    tested = api.post(f"{ADMIN}/test", json=CONN).json()
    assert tested["embedding"] == "grafana"


def test_frame_src_matches_like_a_browser():
    allowed = client_mod.frame_allowed
    assert allowed("https://g.noc.local/", "https://g.noc.local")
    assert allowed("https://g.noc.local:443", "https://g.noc.local")
    assert allowed("https://g.noc.local", "http://x https://g.noc.local/")
    assert not allowed("https://g.noc.local:3000", "https://g.noc.local")
    assert not allowed("http://g.noc.local", "https://g.noc.local")
    assert not allowed("https://g.noc.local", "")


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (httpx.ConnectTimeout("timed out"), "timeout"),
        (
            httpx.ConnectError("[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed"),
            "tls_untrusted",
        ),
        (httpx.ConnectError("[SSL: WRONG_VERSION_NUMBER] wrong version number"), "tls_not_https"),
        (httpx.ConnectError("[Errno -2] Name or service not known"), "dns"),
        (httpx.ConnectError("[Errno 111] Connection refused"), "refused"),
        (httpx.ConnectError("something else"), "unreachable"),
    ],
)
def test_connection_errors_say_why(error, code):
    assert client_mod.reason(error) == code


def test_a_redirect_says_where_to(api, monkeypatch):
    def moved(request: httpx.Request) -> httpx.Response:
        return httpx.Response(308, headers={"location": "https://grafana.noc.local/api/health"})

    monkeypatch.setattr(client_mod, "transport", httpx.MockTransport(moved))
    tested = api.post(f"{ADMIN}/test", json={**CONN, "url": "http://grafana.noc.local"}).json()
    assert tested == {
        "ok": False,
        "error": "redirected",
        "location": "https://grafana.noc.local/api/health",
    }
