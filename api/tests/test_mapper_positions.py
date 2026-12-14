"""Shared positions: a device moved on the map is where every user sees it."""

import pytest
from fastapi.testclient import TestClient

from app.core import auth
from app.main import app
from app.modules.mapper import positions
from app.modules.mapper.positions import Point

URL = "/api/v1/mapper/positions"


@pytest.fixture
def client():
    return TestClient(app)


def as_role(monkeypatch, role):
    monkeypatch.setattr(auth, "check_settings", lambda _s: True)
    monkeypatch.setattr(auth, "session_user", lambda _r: auth.User(name="u", role=role))


def test_moved_devices_are_kept_per_arrangement_and_only_changes_are_written(monkeypatch):
    assert positions.save("mesh", {"r1": Point(x=10, y=20)}) == 1
    assert positions.save("hierarchy", {"r1": Point(x=1, y=2)}) == 1
    writes = []
    real = positions.store._save
    monkeypatch.setattr(positions.store, "_save", lambda items: (writes.append(1), real(items)))
    assert positions.save("mesh", {"r1": Point(x=10, y=20)}) == 0  # unchanged: not written
    assert writes == []
    assert positions.save("mesh", {"r1": Point(x=10, y=20), "r2": Point(x=5, y=5)}) == 1
    assert writes == [1]
    saved = positions.load()
    assert saved["mesh"] == {"r1": Point(x=10, y=20), "r2": Point(x=5, y=5)}
    assert saved["hierarchy"] == {"r1": Point(x=1, y=2)}


def test_reset_forgets_one_arrangement():
    positions.save("mesh", {"r1": Point(x=1, y=1)})
    positions.save("hierarchy", {"r1": Point(x=2, y=2)})
    positions.clear("mesh")
    positions.clear("mesh")  # nothing left: fine
    assert positions.load() == {"mesh": {}, "hierarchy": {"r1": Point(x=2, y=2)}}


def test_the_number_of_devices_is_capped(monkeypatch):
    monkeypatch.setattr(positions, "MAX_DEVICES", 2)
    positions.save("mesh", {"a": Point(x=0, y=0), "b": Point(x=0, y=0)})
    positions.save("mesh", {"a": Point(x=1, y=0)})  # moving a kept one is fine
    with pytest.raises(positions.TooMany):
        positions.save("mesh", {"c": Point(x=0, y=0)})


def test_api_shares_positions(client):
    assert client.get(URL).json() == {"mesh": {}, "hierarchy": {}}
    body = {"arrangement": "mesh", "positions": {"DEMO-core-sw-01": {"x": 12.345, "y": -4}}}
    assert client.put(URL, json=body).status_code == 204
    assert client.get(URL).json()["mesh"] == {"DEMO-core-sw-01": {"x": 12.3, "y": -4.0}}
    assert client.delete(f"{URL}/mesh").status_code == 204
    assert client.get(URL).json()["mesh"] == {}


@pytest.mark.parametrize(
    "body",
    [
        {"arrangement": "circle", "positions": {}},
        {"arrangement": "mesh", "positions": {"a": {"x": 1e9, "y": 0}}},
        {"arrangement": "mesh", "positions": {"a": {"x": "nan", "y": 0}}},
        {"arrangement": "mesh", "positions": {"a": {"x": 1}}},
        {"arrangement": "mesh", "positions": {"": {"x": 1, "y": 1}}},
        {"arrangement": "mesh", "positions": {"a" * 201: {"x": 1, "y": 1}}},
    ],
)
def test_api_rejects_bad_positions(client, body):
    assert client.put(URL, json=body).status_code == 422
    assert client.get(URL).json()["mesh"] == {}


def test_api_too_many(client, monkeypatch):
    monkeypatch.setattr(positions, "MAX_DEVICES", 1)
    body = {"arrangement": "mesh", "positions": {"a": {"x": 1, "y": 1}, "b": {"x": 1, "y": 1}}}
    assert client.put(URL, json=body).status_code == 413


def test_viewers_read_but_cant_move_or_reset(client, monkeypatch):
    positions.save("mesh", {"r1": Point(x=1, y=1)})
    as_role(monkeypatch, "viewer")
    assert client.get(URL).json()["mesh"] == {"r1": {"x": 1.0, "y": 1.0}}
    body = {"arrangement": "mesh", "positions": {"r1": {"x": 9, "y": 9}}}
    assert client.put(URL, json=body).status_code == 403
    assert client.delete(f"{URL}/mesh").status_code == 403
    as_role(monkeypatch, "technician")
    assert client.put(URL, json=body).status_code == 204


def test_a_damaged_file_lays_the_map_out_and_is_not_overwritten(client):
    positions.store.path.parent.mkdir(parents=True, exist_ok=True)
    positions.store.path.write_text("{broken", "utf-8")
    assert client.get(URL).json() == {"mesh": {}, "hierarchy": {}}
    body = {"arrangement": "mesh", "positions": {"r1": {"x": 9, "y": 9}}}
    assert client.put(URL, json=body).status_code == 409
    assert client.delete(f"{URL}/mesh").status_code == 409
    assert positions.store.path.read_text("utf-8") == "{broken"
