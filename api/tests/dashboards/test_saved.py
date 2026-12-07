import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app import db
from app.core import auth
from app.core.config import get_settings
from app.main import app
from app.modules.admin.router import require_admin
from app.modules.dashboards import router as dashboards
from app.modules.dashboards.models import Panel, Spec
from app.modules.dashboards.store import Actor, group_keys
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


def test_variables_are_declared_before_panels_use_them():
    uses_device = panel(queries=[{**CPU, "filters": {"device_ids": ["$device", "demo-2"]}}])
    spec = Spec.model_validate({"variables": [{"name": "device"}], "panels": [uses_device]})
    assert spec.variables[0].value == ""
    for bad in (
        {"panels": [uses_device]},  # not declared
        {"variables": [{"name": "site"}], "panels": [uses_device]},  # another variable
        {"variables": [{"name": "device"}, {"name": "device"}]},
        {"variables": [{"name": "interface"}]},
        {
            "variables": [{"name": "site"}],
            "panels": [panel(queries=[{**CPU, "filters": {"vendors": ["$site"]}}])],  # wrong field
        },
    ):
        with pytest.raises(ValidationError):
            Spec.model_validate(bad)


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

    def __init__(self, name, role, groups=()):
        self.actor = Actor(name, role, group_keys(groups))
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
    edit = {"title": "Changed", "version": shared["version"]}
    assert other.put(f"/{shared['id']}", json=edit).status_code == 403
    assert other.delete(f"/{shared['id']}").status_code == 403
    assert admin.put(f"/{shared['id']}", json=edit).status_code == 200

    assert viewer.put(f"/{shared['id']}/star").status_code == 204
    starred = {d["title"]: d["starred"] for d in viewer.get().json()["items"]}
    assert starred["Changed"] is True
    assert owner.get(f"/{shared['id']}").json()["starred"] is False
    assert viewer.delete(f"/{shared['id']}/star").status_code == 204
    assert viewer.get(f"/{shared['id']}").json()["starred"] is False

    # archive is per user: it hides the dashboard from the viewer's list only
    assert viewer.put(f"/{shared['id']}/archive").status_code == 204
    assert viewer.put(f"/{shared['id']}/archive").status_code == 204  # twice is fine
    archived = {d["title"]: d["archived"] for d in viewer.get().json()["items"]}
    assert archived["Changed"] is True
    assert viewer.get(f"/{shared['id']}").json()["archived"] is True
    assert owner.get(f"/{shared['id']}").json()["archived"] is False
    assert other.put(f"/{private['id']}/archive").status_code == 404  # can't see it
    assert viewer.delete(f"/{shared['id']}/archive").status_code == 204
    assert viewer.get(f"/{shared['id']}").json()["archived"] is False

    assert owner.delete(f"/{private['id']}").status_code == 204
    assert owner.get(f"/{private['id']}").status_code == 404
    assert owner.get("/not-a-uuid").status_code == 404


@needs_db
def test_login_off_acts_as_local_admin(database):
    client = TestClient(app)
    res = client.post(BASE, json={"title": "Dev"})
    assert res.status_code == 201 and res.json()["owner"] == "local"


def test_group_keys_match_full_names_and_short_names():
    keys = group_keys(["CN=NOC Team,OU=Groups,DC=corp,DC=example", "/it/Helpdesk", " ", "plain"])
    assert keys == {
        "cn=noc team,ou=groups,dc=corp,dc=example",
        "noc team",
        "/it/helpdesk",
        "helpdesk",
        "plain",
    }


def admin_teams(method, path="", **kw):
    app.dependency_overrides[require_admin] = lambda: auth.User(name="ada", role="admin")
    try:
        return getattr(TestClient(app), method)("/api/v1/admin/teams" + path, **kw)
    finally:
        app.dependency_overrides.pop(require_admin, None)


@needs_db
def test_sharing_with_people_groups_and_teams(database):
    owner = As("olga", "technician")
    noc = As("nadav", "technician", ["CN=NOC,OU=Groups,DC=corp,DC=example"])
    helper = As("hila", "technician", ["/it/helpdesk"])
    member = As("moshe", "technician")
    viewer = As("vera", "viewer", ["CN=NOC,OU=Groups,DC=corp,DC=example"])
    stranger = As("sam", "technician", ["CN=Sales,OU=Groups,DC=corp,DC=example"])
    board = owner.post(json={"title": "Core links"}).json()
    path = f"/{board['id']}"
    assert board["can_share"] is True and board["shares"] == []

    team = admin_teams(
        "post",
        json={
            "name": "Night shift",
            "members": [{"kind": "user", "value": "Moshe"}, {"kind": "group", "value": "helpdesk"}],
        },
    )
    assert team.status_code == 201, team.text
    team_id = team.json()["id"]
    assert team.json()["members"] == [
        {"kind": "group", "value": "helpdesk"},
        {"kind": "user", "value": "moshe"},
    ]

    shares = [
        {"kind": "group", "value": "NOC", "can_edit": True},
        {"kind": "team", "value": team_id.upper()},
        {"kind": "user", "value": "Sam"},
    ]
    res = owner.put(path + "/shares", json={"sharing": "private", "shares": shares})
    assert res.status_code == 200, res.text
    assert res.json()["version"] == board["version"]  # who sees it isn't a content change
    assert {(s["kind"], s["label"], s["can_edit"]) for s in res.json()["shares"]} == {
        ("group", "noc", True),
        ("team", "Night shift", False),
        ("user", "sam", False),
    }

    def sees(who):
        return board["id"] in {d["id"] for d in who.get().json()["items"]}

    assert all(sees(w) for w in (noc, helper, member, viewer, stranger))
    assert [d["shared"] for d in viewer.get().json()["items"] if d["id"] == board["id"]] == [True]
    assert noc.get(path).json()["can_edit"] is True
    assert noc.get(path).json()["can_share"] is False and noc.get(path).json()["shares"] == []
    assert member.get(path).json()["can_edit"] is False
    assert viewer.get(path).json()["can_edit"] is False  # viewers never edit, whatever the share

    # an editor saves content, but can't change who sees it, share it, or delete it
    save = {"title": "Core links v2", "version": board["version"]}
    assert noc.put(path, json=save).status_code == 200
    assert noc.put(path, json=save | {"version": 2, "sharing": "everyone"}).status_code == 403
    assert noc.put(path + "/shares", json={"sharing": "everyone"}).status_code == 403
    assert noc.delete(path).status_code == 403
    assert member.put(path, json=save | {"version": 2}).status_code == 403

    # leaving a team, or removing it, takes the access away
    admin_teams("put", f"/{team_id}", json={"name": "Night shift", "members": []})
    assert not sees(member) and not sees(helper)
    assert admin_teams("delete", f"/{team_id}").status_code == 204
    assert [s["kind"] for s in owner.get(path).json()["shares"]] == ["group", "user"]

    # a full DN or path matches only that exact group
    owner.put(
        path + "/shares",
        json={"sharing": "private", "shares": [{"kind": "group", "value": "CN=NOC,OU=Other"}]},
    )
    assert not sees(noc) and not sees(stranger)
    bad = {"sharing": "private", "shares": [{"kind": "team", "value": "nope"}]}
    assert owner.put(path + "/shares", json=bad).status_code == 422
    missing = {"kind": "team", "value": "00000000-0000-0000-0000-000000000000"}
    assert owner.put(path + "/shares", json=bad | {"shares": [missing]}).status_code == 422


@needs_db
def test_teams_are_admin_only_with_unique_names(database):
    assert TestClient(app).get("/api/v1/admin/teams").status_code == 403  # login off
    first = admin_teams("post", json={"name": "NOC"})
    assert first.status_code == 201
    assert admin_teams("post", json={"name": " noc "}).status_code == 409
    second = admin_teams("post", json={"name": "Field"}).json()
    renamed = admin_teams("put", f"/{second['id']}", json={"name": "NOC"})
    assert renamed.status_code == 409
    assert (
        admin_teams("put", "/00000000-0000-0000-0000-000000000000", json={"name": "x"}).status_code
        == 404
    )
    assert admin_teams("delete", "/not-a-uuid").status_code == 404
    assert [t["name"] for t in admin_teams("get").json()] == ["Field", "NOC"]

    names = As("tina", "technician").get("/teams")
    assert names.status_code == 200 and [t["name"] for t in names.json()] == ["Field", "NOC"]
    assert As("vic", "viewer").get("/teams").status_code == 403
    for t in admin_teams("get").json():
        admin_teams("delete", f"/{t['id']}")
