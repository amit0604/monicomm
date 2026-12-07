import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app import db
from app.core.config import get_settings
from app.main import app
from app.modules.dashboards import router as dashboards
from app.modules.dashboards.models import Panel, Spec
from app.modules.dashboards.store import Actor
from tests.dbtest import URL, needs_db, reset

BASE = "/api/v1/dashboards"
CPU = {"metric": "cpu_pct", "group_by": "device"}


def panel(**kw):
    return {
        "id": "p1",
        "type": "timeseries",
        "x": 0,
        "y": 0,
        "w": 6,
        "h": 4,
        "queries": [CPU],
        **kw,
    }


def test_spec_accepts_every_panel_type():
    spec = Spec.model_validate(
        {
            "panels": [
                panel(id="a"),
                panel(id="b", type="stat", queries=[{"metric": "cpu_pct", "group_by": "none"}]),
                panel(id="c", type="gauge"),
                panel(id="d", type="bar", queries=[{**CPU, "shape": "total"}]),
                panel(id="e", type="table", queries=[{**CPU, "shape": "total"}]),
                panel(id="f", type="status", queries=[], options={"filters": {"sites": ["HQ"]}}),
                panel(id="g", type="events", queries=[], options={"limit": 5}),
                panel(id="h", type="text", queries=[], options={"text": "<b>plain</b>"}),
            ]
        }
    )
    assert len(spec.panels) == 8 and spec.schema_version == 1


@pytest.mark.parametrize(
    "bad",
    [
        panel(x=8, w=6),  # past the grid
        panel(queries=[]),  # a chart needs a query
        panel(type="text"),  # a text panel takes none
        panel(type="html"),
        panel(id="bad id"),
        panel(queries=[{"metric": "nope"}]),
        panel(options={"script": "x"}),
        panel(options={"text": "x" * 5000}),
    ],
)
def test_spec_rejects_bad_panels(bad):
    with pytest.raises(ValidationError):
        Panel.model_validate(bad)


def test_spec_rejects_duplicate_ids_and_unknown_versions():
    with pytest.raises(ValidationError):
        Spec.model_validate({"panels": [panel(), panel()]})
    with pytest.raises(ValidationError):
        Spec.model_validate({"schema_version": 2})


def test_no_database_is_503(monkeypatch):
    monkeypatch.setenv("MONICOMM_DATABASE_URL", "")
    get_settings.cache_clear()
    try:
        res = TestClient(app).get(BASE)
        assert res.status_code == 503 and res.json()["detail"] == "database_unavailable"
    finally:
        get_settings.cache_clear()


# --- Against the database ---


@pytest.fixture(scope="module")
def database():
    if not URL:
        pytest.skip("MONICOMM_TEST_DATABASE_URL not set")
    reset()
    mp = pytest.MonkeyPatch()
    mp.setenv("MONICOMM_DATABASE_URL", URL)
    get_settings.cache_clear()
    db.close()
    with db.pool().connection() as conn:
        db.migrate(conn)
    yield
    db.close()
    mp.undo()
    get_settings.cache_clear()


class As:
    """A client acting as one user (login itself is tested in tests/test_auth.py)."""

    def __init__(self, name, role):
        self.actor = Actor(name, role)
        self.client = TestClient(app)

    def __getattr__(self, method):
        def call(path="", **kw):
            app.dependency_overrides[dashboards.actor] = lambda: self.actor
            try:
                return getattr(self.client, method)(BASE + path, **kw)
            finally:
                app.dependency_overrides.pop(dashboards.actor, None)

        return call


@needs_db
def test_create_open_save_and_conflict(database):
    tech = As("tina", "technician")
    res = tech.post(json={"title": "Core", "spec": {"panels": [panel()]}})
    assert res.status_code == 201, res.text
    board = res.json()
    assert board["owner"] == "tina" and board["version"] == 1 and board["can_edit"]
    path = f"/{board['id']}"
    spec = board["spec"]
    spec["panels"][0]["w"] = 12
    res = tech.put(path, json={"title": "Core 2", "spec": spec, "version": 1})
    assert res.status_code == 200 and res.json()["version"] == 2
    assert res.json()["spec"]["panels"][0]["w"] == 12
    stale = tech.put(path, json={"title": "Old", "spec": spec, "version": 1})
    assert stale.status_code == 409
    assert stale.json()["detail"] == {
        "code": "version_conflict",
        "version": 2,
        "updated_by": "tina",
    }
    assert tech.get(path).json()["title"] == "Core 2"


@needs_db
def test_private_shared_and_roles(database):
    owner, other, viewer, admin = (
        As("olga", "technician"),
        As("tom", "technician"),
        As("vic", "viewer"),
        As("ada", "admin"),
    )
    private = owner.post(json={"title": "Mine"}).json()
    shared = owner.post(json={"title": "Team", "sharing": "everyone"}).json()

    titles = lambda who: {d["title"] for d in who.get().json()["items"]}  # noqa: E731
    assert {"Mine", "Team"} <= titles(owner)
    assert "Mine" not in titles(other) and "Team" in titles(other)
    assert "Mine" in titles(admin)
    assert other.get(f"/{private['id']}").status_code == 404
    assert viewer.get(f"/{shared['id']}").json()["can_edit"] is False

    assert viewer.get().json()["can_create"] is False
    assert viewer.post(json={"title": "No"}).status_code == 403
    edit = {"title": "Changed", "sharing": "everyone", "version": shared["version"]}
    assert other.put(f"/{shared['id']}", json=edit).status_code == 403
    assert other.delete(f"/{shared['id']}").status_code == 403
    assert admin.put(f"/{shared['id']}", json=edit).status_code == 200

    assert viewer.put(f"/{shared['id']}/star").status_code == 204
    starred = {d["title"]: d["starred"] for d in viewer.get().json()["items"]}
    assert starred["Changed"] is True
    assert owner.get(f"/{shared['id']}").json()["starred"] is False
    assert viewer.delete(f"/{shared['id']}/star").status_code == 204
    assert viewer.get(f"/{shared['id']}").json()["starred"] is False

    assert owner.delete(f"/{private['id']}").status_code == 204
    assert owner.get(f"/{private['id']}").status_code == 404
    assert owner.get("/not-a-uuid").status_code == 404


@needs_db
def test_login_off_acts_as_local_admin(database):
    client = TestClient(app)
    res = client.post(BASE, json={"title": "Dev"})
    assert res.status_code == 201 and res.json()["owner"] == "local"
