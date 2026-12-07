import pytest
from fastapi.testclient import TestClient

from app import db
from app.core.config import get_settings
from app.history import startup
from app.main import app
from app.modules.dashboards import router as dashboards

client = TestClient(app)
BASE = "/api/v1/dashboards"
RANGE = {"from": "2026-12-01T00:00:00Z", "to": "2026-12-01T06:00:00Z"}


@pytest.fixture(autouse=True)
def demo(monkeypatch):
    monkeypatch.setenv("MONICOMM_ENV", "dev")
    monkeypatch.setenv("MONICOMM_DEMO_DATA", "true")
    monkeypatch.setenv("MONICOMM_INVESTIGATOR_INGEST_DIR", "")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def query(*queries, status=200, **extra):
    res = client.post(f"{BASE}/query", json={**RANGE, **extra, "queries": list(queries)})
    assert res.status_code == status, res.text
    return res.json()


def test_catalog_lists_metrics():
    body = client.get(f"{BASE}/catalog").json()
    ids = {m["id"] for m in body["metrics"]}
    assert {"cpu_pct", "if_in_bps", "events"} <= ids
    assert body["max_series"] == 8 and body["raw_days"] == 30 and body["hourly_days"] == 365


def test_demo_series_are_marked_and_aliased():
    body = query({"metric": "cpu_pct"})
    assert body["source"] == "demo"
    assert body["from"].startswith("2026-12-01T00:00")
    result = body["results"][0]
    assert result["resolution"] == "raw" and result["agg"] == "max"
    assert 0 < len(result["series"]) <= 8
    assert all(len(s["points"]) > 0 for s in result["series"])


def test_demo_is_deterministic_and_hourly_for_long_ranges():
    a = query({"metric": "if_in_bps", "group_by": "instance"}, **{"to": "2026-12-08T00:00:00Z"})
    b = query({"metric": "if_in_bps", "group_by": "instance"}, **{"to": "2026-12-08T00:00:00Z"})
    assert a == b
    assert a["results"][0]["resolution"] == "hourly"


def test_demo_totals_and_event_groups():
    body = query(
        {"metric": "events", "group_by": "severity", "shape": "total", "top_n": 2},
        {"metric": "cpu_pct", "group_by": "none"},
    )
    totals = body["results"][0]["totals"]
    assert len(totals) == 2 and totals[0]["value"] >= totals[1]["value"]
    assert body["results"][1]["series"][0]["name"] == "CPU"


def test_filters_narrow_the_devices():
    devices = dashboards._devices()
    site = devices[0].site
    body = query({"metric": "cpu_pct", "filters": {"sites": [site]}})
    names = {s["name"] for s in body["results"][0]["series"]}
    assert names - {"Other"} <= {d.name or d.ip for d in devices if d.site == site}
    body = query({"metric": "cpu_pct", "filters": {"device_ids": ["live-192.0.2.9"]}})
    assert [s["group"] for s in body["results"][0]["series"]] == ["192.0.2.9"]


def test_many_devices_fold_into_other():
    body = query({"metric": "cpu_pct"})
    series = body["results"][0]["series"]
    if len(dashboards._devices()) > 8:
        assert series[-1]["name"] == "Other"


def test_bad_query_is_422():
    query({"metric": "cpu_pct", "agg": "median"}, status=422)


def test_no_database_is_503(monkeypatch):
    monkeypatch.setenv("MONICOMM_DEMO_DATA", "false")
    monkeypatch.setenv("MONICOMM_DATABASE_URL", "")
    get_settings.cache_clear()
    assert query({"metric": "cpu_pct"}, status=503)["detail"] == "history_unavailable"
    with pytest.raises(db.Unavailable):
        db.pool()
    assert not startup.enabled(get_settings())


def test_history_starts_only_with_a_database_outside_demo(monkeypatch):
    assert not startup.enabled(get_settings())  # demo
    monkeypatch.setenv("MONICOMM_DEMO_DATA", "false")
    get_settings.cache_clear()
    assert startup.enabled(get_settings())
