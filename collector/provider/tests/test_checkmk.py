"""Checkmk adapter and poll loop against recorded REST answers (no live Checkmk in CI)."""

import io
import json
import urllib.error
import urllib.parse
from pathlib import Path

import pytest

from monicomm_provider import main
from monicomm_provider.checkmk import Checkmk, CheckmkError

FIXTURES = Path(__file__).parent / "fixtures"
SECRET = "s3cr3t-automation"


class FakeCheckmk:
    """Answers like Checkmk and records every request it gets."""

    def __init__(self, status: int = 200, body: bytes | None = None) -> None:
        self.requests: list = []
        self.status = status
        self.body = body

    def __call__(self, req, timeout, context):
        self.requests.append(req)
        if self.status != 200:
            raise urllib.error.HTTPError(req.full_url, self.status, "no", {}, None)
        if self.body is not None:
            return io.BytesIO(self.body)
        path = urllib.parse.urlsplit(req.full_url).path
        name = {
            "/version": "version.json",
            "/domain-types/host/collections/all": "hosts.json",
            "/domain-types/service/collections/all": "services.json",
        }[path.split("/check_mk/api/1.0", 1)[1]]
        return io.BytesIO((FIXTURES / name).read_bytes())


def adapter(fake: FakeCheckmk) -> Checkmk:
    return Checkmk("https://192.168.108.50", "Pituah", "monicomm-ro", SECRET, opener=fake)


def test_states_maps_hosts_and_problem_services():
    fake = FakeCheckmk()
    states = adapter(fake).states()
    hosts = {s.host: s for s in states if s.object == "host"}
    assert set(hosts) == {"core-sw-01", "acc-sw-07", "ap-12"}  # a host without a name is skipped
    assert hosts["core-sw-01"].state == "up" and hosts["core-sw-01"].address == "10.0.1.2"
    assert hosts["acc-sw-07"].state == "down" and hosts["acc-sw-07"].parents == ("core-sw-01",)
    assert hosts["acc-sw-07"].since == 1765270000
    assert hosts["ap-12"].state == "unreachable" and hosts["ap-12"].since is None
    problems = {(s.host, s.object): s for s in states if s.object != "host"}
    assert set(problems) == {
        ("core-sw-01", "CPU load"),
        ("core-sw-01", "Interface Gi1/0/2"),
        ("acc-sw-07", "Uptime"),
    }  # an OK service that slipped through the query is dropped
    assert problems[("core-sw-01", "Interface Gi1/0/2")].state == "critical"
    assert problems[("acc-sw-07", "Uptime")].state == "unknown"
    assert problems[("acc-sw-07", "Uptime")].address == "10.0.2.7"  # taken from the host


def test_only_get_requests_with_the_automation_user():
    fake = FakeCheckmk()
    a = adapter(fake)
    a.check()
    a.states()
    assert fake.requests and all(r.get_method() == "GET" for r in fake.requests)
    assert all(
        r.full_url.startswith("https://192.168.108.50/Pituah/check_mk/api/1.0/")
        for r in fake.requests
    )
    assert fake.requests[0].get_header("Authorization") == f"Bearer monicomm-ro {SECRET}"
    service = next(r for r in fake.requests if "/service/" in r.full_url)
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(service.full_url).query)
    assert json.loads(query["query"][0]) == {"op": "!=", "left": "state", "right": "0"}
    assert "description" in query["columns"]


def test_check_reports_version_and_host_count():
    health = adapter(FakeCheckmk()).check()
    assert health.ok and health.version == "2.5.0p3" and health.hosts == 4


@pytest.mark.parametrize(
    ("status", "hint"), [(401, "CHECKMK_USER"), (403, "read rights"), (500, "500")]
)
def test_http_errors_are_clear_and_never_hold_the_secret(status, hint):
    health = adapter(FakeCheckmk(status=status)).check()
    assert not health.ok and hint in health.error and SECRET not in health.error


def test_unreachable_checkmk_hides_the_secret():
    def refuse(req, timeout, context):
        raise urllib.error.URLError(f"refused while sending Bearer monicomm-ro {SECRET}")

    with pytest.raises(CheckmkError) as e:
        Checkmk("https://cmk", "s", "monicomm-ro", SECRET, opener=refuse).states()
    assert SECRET not in str(e.value) and "can't reach Checkmk" in str(e.value)


@pytest.mark.parametrize("body", [b"<html>login</html>", b'{"nothing": 1}'])
def test_odd_answers_are_errors(body):
    with pytest.raises(CheckmkError):
        adapter(FakeCheckmk(body=body)).states()


@pytest.mark.parametrize(
    ("url", "site"), [("ftp://cmk", "s"), ("https://", "s"), ("https://cmk", "a/b")]
)
def test_bad_settings_are_refused(url, site):
    with pytest.raises(ValueError):
        Checkmk(url, site, "u", "p")


def test_poll_appends_one_complete_poll_and_health(tmp_path):
    now = 1765272600.0  # 2025-12-09 09:30 UTC
    n = main.poll_once(adapter(FakeCheckmk()), tmp_path, "moni-provider-01", "cmk1", now)
    lines = [
        json.loads(x) for x in (tmp_path / "2025-12-09" / "state.jsonl").read_text().splitlines()
    ]
    states, health = lines[:-1], lines[-1]
    assert n == len(states) == 6
    assert {r["poll_id"] for r in lines} == {health["poll_id"]}
    assert all(r["schema"] == "monicomm.state.v1" and r["poll_count"] == 6 for r in states)
    down = next(r for r in states if r["provider_host"] == "acc-sw-07" and r["object"] == "host")
    assert down == {
        "schema": "monicomm.state.v1",
        "kind": "state",
        "collector_id": "moni-provider-01",
        "provider_id": "cmk1",
        "provider_type": "checkmk",
        "poll_id": health["poll_id"],
        "poll_count": 6,
        "source_ip": "10.0.2.7",
        "provider_host": "acc-sw-07",
        "object": "host",
        "state": "down",
        "since": "2025-12-09T08:46:40Z",
        "output": "CRIT - 10.0.2.7: rta nan, lost 100%",
        "observed_at": "2025-12-09T09:30:00Z",
        "parents": ["core-sw-01"],
    }
    assert "parents" not in next(r for r in states if r["object"] == "CPU load")
    assert health["kind"] == "provider_health" and health["ok"] and health["hosts"] == 3


def test_failed_poll_writes_only_health(tmp_path):
    main.poll_once(adapter(FakeCheckmk(status=401)), tmp_path, "c", "cmk1", 1765272600.0)
    (line,) = (tmp_path / "2025-12-09" / "state.jsonl").read_text().splitlines()
    rec = json.loads(line)
    assert rec["kind"] == "provider_health" and not rec["ok"] and "401" in rec["error"]
    assert SECRET not in line


def test_prune_removes_only_old_state_files(tmp_path):
    for day in ("2025-11-01", "2025-12-08"):
        (tmp_path / day).mkdir()
        (tmp_path / day / "state.jsonl").write_text("{}\n")
    (tmp_path / "2025-11-02").mkdir()
    (tmp_path / "2025-11-02" / "syslog.jsonl").write_text("{}\n")
    (tmp_path / "2025-11-02" / "state.jsonl").write_text("{}\n")
    main.prune(tmp_path, 14, 1765272600.0)
    assert not (tmp_path / "2025-11-01").exists()
    assert (tmp_path / "2025-11-02" / "syslog.jsonl").exists()
    assert not (tmp_path / "2025-11-02" / "state.jsonl").exists()
    assert (tmp_path / "2025-12-08" / "state.jsonl").exists()
