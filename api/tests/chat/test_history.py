"""Chat memory: each signed-in user's saved conversations."""

import os

import pytest
from fastapi.testclient import TestClient

from app.core import auth, users
from app.core.config import get_settings
from app.main import app
from app.modules.chat import history

PASSWORD = "correct-horse-1"
URL = "/api/v1/chat/conversations"


def chat(title="Why is Gi1/0/5 down?", n=2):
    messages = [
        {"id": f"m{i}", "role": "user" if i % 2 == 0 else "assistant", "parts": [{"type": "text"}]}
        for i in range(n)
    ]
    return {"title": title, "messages": messages, "actions": {}}


@pytest.fixture
def data(tmp_path):
    return tmp_path / "chat"


@pytest.fixture
def setup(monkeypatch, tmp_path, data):
    monkeypatch.setitem(users.SCRYPT, "n", 16)  # fast hashes
    for key, value in {
        "AUTH_PROVIDER": "local",
        "USERS_FILE": str(tmp_path / "users.json"),
        "CHAT_DATA_DIR": str(data),
    }.items():
        monkeypatch.setenv(f"MONICOMM_{key}", value)
    get_settings.cache_clear()
    auth._sessions.clear()
    for name in ("dana", "omer"):
        users.add(get_settings(), users.NewUser(name=name, role="viewer", password=PASSWORD))
    yield
    auth._sessions.clear()
    get_settings.cache_clear()


def signed_in(name):
    client = TestClient(app)
    res = client.post("/api/v1/auth/session", json={"name": name, "password": PASSWORD})
    assert res.status_code == 200
    return client


@pytest.fixture
def dana(setup):
    return signed_in("dana")


@pytest.fixture
def omer(setup):
    return signed_in("omer")


def test_a_saved_chat_comes_back(dana):
    assert dana.get(URL).json() == []
    res = dana.put(f"{URL}/c1", json=chat())
    assert res.status_code == 200
    assert res.json()["id"] == "c1" and res.json()["title"] == "Why is Gi1/0/5 down?"
    [summary] = dana.get(URL).json()
    assert summary["id"] == "c1"
    full = dana.get(f"{URL}/c1").json()
    assert full["messages"] == chat()["messages"] and full["actions"] == {}


def test_each_user_has_their_own_memory(dana, omer):
    dana.put(f"{URL}/c1", json=chat("Dana's question"))
    assert omer.get(URL).json() == []
    assert omer.get(f"{URL}/c1").status_code == 404
    assert omer.delete(f"{URL}/c1").status_code == 404
    omer.put(f"{URL}/c1", json=chat("Omer's question"))  # the same id, another user
    assert dana.get(f"{URL}/c1").json()["title"] == "Dana's question"
    assert omer.get(f"{URL}/c1").json()["title"] == "Omer's question"


def test_memory_outlives_the_session(dana):
    dana.put(f"{URL}/c1", json=chat())
    dana.delete("/api/v1/auth/session")
    assert dana.get(URL).status_code == 401
    again = signed_in("dana")
    assert [c["id"] for c in again.get(URL).json()] == ["c1"]


def test_newest_first_and_a_save_moves_a_chat_up(dana):
    for cid in ("a", "b", "c"):
        dana.put(f"{URL}/{cid}", json=chat(cid))
    assert [c["id"] for c in dana.get(URL).json()] == ["c", "b", "a"]
    dana.put(f"{URL}/a", json=chat("a, continued", n=4))
    listed = dana.get(URL).json()
    assert [c["id"] for c in listed] == ["a", "c", "b"]
    assert listed[0]["title"] == "a, continued"
    assert len(dana.get(f"{URL}/a").json()["messages"]) == 4


def test_keeps_the_newest_conversations_only(dana, monkeypatch):
    monkeypatch.setattr(history, "MAX_CONVERSATIONS", 3)
    for i in range(5):
        dana.put(f"{URL}/c{i}", json=chat(str(i)))
    assert [c["id"] for c in dana.get(URL).json()] == ["c4", "c3", "c2"]


def test_delete(dana):
    dana.put(f"{URL}/c1", json=chat())
    assert dana.delete(f"{URL}/c1").status_code == 204
    assert dana.get(URL).json() == []
    assert dana.delete(f"{URL}/c1").status_code == 404


@pytest.mark.parametrize(
    "body",
    [
        {"title": "", "messages": [{}]},
        {"title": "x", "messages": []},
        {"title": "x" * 121, "messages": [{}]},
        {"title": "x", "messages": "not a list"},
    ],
)
def test_refuses_a_bad_conversation(dana, body):
    assert dana.put(f"{URL}/c1", json=body).status_code == 400


def test_refuses_a_bad_id(dana):
    assert dana.put(f"{URL}/..%2Fusers", json=chat()).status_code in (404, 422)
    assert dana.put(f"{URL}/{'x' * 65}", json=chat()).status_code == 422
    assert dana.get(f"{URL}/a.b").status_code == 422


def test_refuses_a_conversation_that_is_too_large(dana, monkeypatch):
    monkeypatch.setattr(history, "MAX_CONVERSATION_BYTES", 2_000)
    big = chat()
    big["messages"][0]["parts"] = [{"type": "text", "text": "x" * 3_000}]
    assert dana.put(f"{URL}/c1", json=big).status_code == 413
    assert dana.get(URL).json() == []


def test_needs_json(dana):
    res = dana.put(f"{URL}/c1", content=b"{}", headers={"content-type": "text/plain"})
    assert res.status_code == 415


def test_files_are_private_and_named_by_the_user_not_the_request(dana, data):
    dana.put(f"{URL}/c1", json=chat())
    [file] = data.iterdir()
    assert "dana" not in file.name and file.suffix == ".json"
    if os.name != "nt":  # Windows has no POSIX modes
        assert file.stat().st_mode & 0o777 == 0o600


def test_a_damaged_file_is_left_alone(dana, data):
    dana.put(f"{URL}/c1", json=chat())
    [file] = data.iterdir()
    file.write_text("{not json", "utf-8")
    assert dana.get(URL).status_code == 500
    assert dana.put(f"{URL}/c2", json=chat()).status_code == 500
    assert file.read_text("utf-8") == "{not json"


def test_off_without_login(monkeypatch, tmp_path):
    monkeypatch.setenv("MONICOMM_AUTH_PROVIDER", "none")
    monkeypatch.setenv("MONICOMM_CHAT_DATA_DIR", str(tmp_path))
    get_settings.cache_clear()
    try:
        client = TestClient(app)
        assert client.get(URL).status_code == 404
        assert client.get(URL).json() == {"detail": "login_off"}
        assert client.put(f"{URL}/c1", json=chat()).status_code == 404
    finally:
        get_settings.cache_clear()


def test_needs_a_session(setup):
    client = TestClient(app)
    assert client.get(URL).status_code == 401
    assert client.put(f"{URL}/c1", json=chat()).status_code == 401
