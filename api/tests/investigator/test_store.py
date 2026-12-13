import pytest

from app.modules.investigator.store import IncidentStore


def test_save_get_list_newest_first(tmp_path):
    store = IncidentStore(tmp_path)
    store.save({"id": "aaaaaaaaaaaa", "status": "open", "started_at": "2026-11-25T10:00:00Z"})
    store.save({"id": "bbbbbbbbbbbb", "status": "closed", "started_at": "2026-11-25T11:00:00Z"})
    assert store.get("aaaaaaaaaaaa")["status"] == "open"
    assert [i["id"] for i in store.list()] == ["bbbbbbbbbbbb", "aaaaaaaaaaaa"]
    assert [i["id"] for i in store.list("open")] == ["aaaaaaaaaaaa"]
    assert not list((tmp_path / "incidents").glob("*.tmp"))


def test_bad_ids(tmp_path):
    store = IncidentStore(tmp_path)
    assert store.get("../../etc/passwd") is None
    assert store.get("ABCDEF123456") is None
    assert store.get("aaaaaaaaaaaa") is None
    assert store.list() == []
    with pytest.raises(ValueError):
        store.save({"id": "../x"})


def test_summaries_reread_only_changed_files(tmp_path, monkeypatch):
    from app.modules.investigator import store as store_mod

    store = IncidentStore(tmp_path)
    for n, sev in (("a", "major"), ("b", "critical")):
        store.save(
            {
                "id": n * 12,
                "status": "open",
                "severity": sev,
                "timeline": [{"x": 1}] * 50,
                "root_cause": {"device": n},
                "started_at": f"2026-12-13T0{ord(n) - 96}:00:00Z",
            }
        )
    reads = []
    real = store_mod.json.loads
    monkeypatch.setattr(store_mod.json, "loads", lambda s: reads.append(1) or real(s))

    first = store.summaries()
    assert [i["id"] for i in first] == ["b" * 12, "a" * 12]
    assert first[0] == {
        "id": "b" * 12,
        "status": "open",
        "severity": "critical",
        "title": None,
        "started_at": "2026-12-13T02:00:00Z",
        "updated_at": None,
        "devices": None,
        "root_cause": {"device": "b"},
    }
    assert "timeline" not in first[0]
    assert len(reads) == 2

    reads.clear()
    assert store.summaries() == first
    assert reads == []  # nothing changed: nothing re-read

    store.save({"id": "a" * 12, "status": "closed", "started_at": "2026-12-13T01:00:00Z"})
    assert [i["id"] for i in store.summaries("closed")] == ["a" * 12]
    assert len(reads) == 1  # only the changed file

    (tmp_path / "incidents" / ("b" * 12 + ".json")).unlink()
    assert [i["id"] for i in store.summaries()] == ["a" * 12]


def test_incident_reads_run_off_the_event_loop():
    import inspect

    from app.modules.investigator import router

    for endpoint in (
        router.list_incidents,
        router.get_incident,
        router.patch_incident,
        router.export_incident,
    ):
        assert not inspect.iscoroutinefunction(endpoint), endpoint.__name__
