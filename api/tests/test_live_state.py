"""Checkmk states from the provider poller (app.core.live_state) on the Dashboard."""

import json
from datetime import UTC, datetime

from app.core import live_snmp, live_state

from .test_live_source import lab_lines
from .test_sources_mcp import client, ingest  # noqa: F401  (the fixture)

NOW = 1_795_627_800.0
PROVIDERS = "/api/v1/admin/providers"


def _iso(t: float) -> str:
    return datetime.fromtimestamp(t, UTC).isoformat().replace("+00:00", "Z")


def state(host, ip, obj="host", st="up", *, poll="p1", count=1, provider="cmk1", t=NOW, **extra):
    return {
        "schema": "monicomm.state.v1",
        "kind": "state",
        "collector_id": "moni-provider-01",
        "provider_id": provider,
        "provider_type": "checkmk",
        "poll_id": poll,
        "poll_count": count,
        "source_ip": ip,
        "provider_host": host,
        "object": obj,
        "state": st,
        "since": _iso(t - 600),
        "output": f"{obj} is {st}",
        "observed_at": _iso(t),
        **extra,
    }


def poll(poll_id: str, *recs: tuple, t: float = NOW, provider: str = "cmk1") -> list[str]:
    return [
        json.dumps(state(*r, poll=poll_id, count=len(recs), t=t, provider=provider)) for r in recs
    ]


def test_the_newest_complete_poll_is_the_current_picture():
    lines = [
        *poll("p1", ("sw1", "10.0.0.1"), ("sw1", "10.0.0.1", "CPU load", "warning"), t=NOW - 60),
        *poll("p2", ("sw1", "10.0.0.1"), ("sw2", "10.0.0.2", "host", "down"), t=NOW),
        # p3 is cut short (2 of 3 lines written): ignored, p2 stays current
        *poll("p3", ("sw1", "10.0.0.1", "host", "down"), ("sw2", "10.0.0.2"), ("x", "10.0.0.9"))[
            :2
        ],
        "not json",
    ]
    hosts = live_state.build(lines, frozenset({"cmk1"}), now=NOW)
    assert set(hosts) == {"10.0.0.1", "10.0.0.2"}
    assert hosts["10.0.0.1"].state == "up" and hosts["10.0.0.1"].problems == []  # CPU cleared
    assert hosts["10.0.0.2"].state == "down" and hosts["10.0.0.2"].host == "sw2"


def test_problems_belong_to_their_host_and_ok_or_odd_states_are_dropped():
    lines = poll(
        "p1",
        ("sw1", "10.0.0.1", "host", "up"),
        ("sw1", "10.0.0.1", "Interface Gi1/0/2", "critical"),
        ("sw1", "10.0.0.1", "Uptime", "unknown"),
        ("sw1", "10.0.0.1", "Memory", "ok"),
        ("ghost", "10.0.0.7", "CPU load", "critical"),  # no host record: nowhere to attach it
        ("nameless", "", "host", "up"),  # no address: can't be matched to a device
    )
    (h,) = live_state.build(lines, frozenset({"cmk1"}), now=NOW).values()
    assert [(p.object, p.state) for p in h.problems] == [
        ("Interface Gi1/0/2", "critical"),
        ("Uptime", "unknown"),
    ]


def test_only_enabled_registered_providers_that_still_poll_count():
    lines = [
        *poll("a", ("sw1", "10.0.0.1"), provider="cmk1"),
        *poll("b", ("sw2", "10.0.0.2"), provider="other"),
        *poll("c", ("sw3", "10.0.0.3"), provider="old", t=NOW - live_state.STALE_S - 1),
    ]
    hosts = live_state.build(lines, frozenset({"cmk1", "old"}), now=NOW)
    assert set(hosts) == {"10.0.0.1"}


def test_checkmk_hosts_join_snmp_devices_by_ip_or_stand_alone():
    snmp = live_snmp.build(lab_lines(), now=NOW)
    cisco = next(d for d in snmp if d.name == "lab-cisco1")
    hosts = live_state.build(
        poll(
            "p",
            ("cisco-in-checkmk", cisco.ip, "host", "down"),
            ("ap-12", "10.0.3.12", "host", "down"),
            ("srv-1", "10.0.3.20", "host", "up"),
        ),
        frozenset({"cmk1"}),
        now=NOW,
    )
    merged = {d.ip: d for d in live_snmp.with_providers(snmp, hosts)}
    # SNMP's own view stays; Checkmk's is kept next to it, not merged into it
    assert merged[cisco.ip].up == cisco.up and merged[cisco.ip].provider.state == "down"
    assert merged[cisco.ip].name == "lab-cisco1"
    ap = merged["10.0.3.12"]
    assert ap.name == "ap-12" and ap.reachable is False and ap.down_since is not None
    assert merged["10.0.3.20"].reachable is True and merged["10.0.3.20"].snmp_seen is False


def test_the_dashboard_shows_checkmk_devices_problems_and_alerts(client, tmp_path):  # noqa: F811
    pid = client.post(PROVIDERS, json={"name": "Checkmk"}).json()["id"]
    now = datetime.now(UTC).timestamp()
    recs = [
        ("core-sw-01", "10.0.1.2", "host", "up"),
        ("core-sw-01", "10.0.1.2", "Interface Gi1/0/2", "critical"),
        ("core-sw-01", "10.0.1.2", "CPU load", "warning"),
        ("acc-sw-07", "10.0.2.7", "host", "down"),
        ("acc-sw-07", "10.0.2.7", "Uptime", "unknown"),
    ]
    ingest(
        tmp_path, "state.jsonl", *(json.loads(x) for x in poll("p1", *recs, t=now, provider=pid))
    )

    devices = {d["ip"]: d for d in client.get("/api/v1/dashboard/devices").json()["items"]}
    core, acc = devices["10.0.1.2"], devices["10.0.2.7"]
    assert core["name"] == "core-sw-01" and core["status"] == "online"
    assert core["sources"] == ["checkmk"] and core["provider_state"] == "up"
    assert acc["status"] == "offline" and acc["down_since"]

    detail = client.get(f"/api/v1/dashboard/devices/{core['id']}").json()["device"]
    assert [(p["object"], p["state"]) for p in detail["provider_problems"]] == [
        ("Interface Gi1/0/2", "critical"),
        ("CPU load", "warning"),
    ]

    alerts = [
        a
        for a in client.get("/api/v1/dashboard/summary").json()["open_alerts"]
        if a["device_id"] in (core["id"], acc["id"])
    ]
    assert {(a["code"], a["object"], a["severity"]) for a in alerts} == {
        ("provider_problem", "Interface Gi1/0/2", "critical"),
        ("provider_problem", "CPU load", "warning"),
        ("device_unreachable", None, "critical"),  # acc-sw-07; its Uptime problem adds nothing
    }

    # Turning the provider off in Admin removes its devices
    client.put(f"{PROVIDERS}/{pid}", json={"name": "Checkmk", "enabled": False})
    live_snmp.clear_cache()
    ips = {d["ip"] for d in client.get("/api/v1/dashboard/devices").json()["items"]}
    assert "10.0.1.2" not in ips
