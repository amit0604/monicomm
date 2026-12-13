"""Links are remembered: a device that is shut down keeps its link, shown as not seen."""

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.modules.mapper import memory
from app.modules.mapper.models import LinkEnd, LinkRecord

T0 = datetime(2026, 12, 13, 8, 0, tzinfo=UTC)


def link(a="sw-a", ap="Gi1/0/2", b="srv-01", bp="?", protocol="mac_table"):
    return LinkRecord(
        a=LinkEnd(device=a, port=ap),
        b=LinkEnd(device=b, port=bp),
        medium="copper",
        origin="snmp_fdb" if protocol == "mac_table" else "snmp",
        protocol=protocol,
        learned_from=a,
    )


def by_key(seen):
    return {s.key: s for s in seen}


def test_the_same_cable_has_one_key_from_either_end_and_in_any_port_name():
    one = link("sw-a", "GigabitEthernet1/0/1", "sw-b", "Gi1/0/2", "lldp")
    other = link("SW-B", "Gi1/0/2", "sw-a", "Gi1/0/1", "lldp")
    assert memory.key_of(one) == memory.key_of(other)


def test_a_link_no_table_reports_stays_with_when_it_was_last_seen():
    srv = link()
    memory.remember([srv], now=T0)
    later = T0 + timedelta(hours=30)
    (kept,) = memory.remember([], now=later)
    assert (kept.seen, kept.last_seen, kept.acknowledged) == (False, T0, False)
    assert kept.record.learned_from == "sw-a"


def test_last_seen_is_written_at_most_every_few_minutes():
    memory.remember([link()], now=T0)
    memory.remember([link()], now=T0 + timedelta(minutes=1))
    assert memory.store.load()[0].last_seen == T0
    memory.remember([link()], now=T0 + timedelta(minutes=6))
    assert memory.store.load()[0].last_seen == T0 + timedelta(minutes=6)


def test_acknowledged_until_seen_and_lost_again():
    key = memory.key_of(link())
    memory.remember([link()], now=T0)
    memory.acknowledge(key, now=T0 + timedelta(days=2))
    (kept,) = memory.remember([], now=T0 + timedelta(days=2))
    assert kept.acknowledged
    memory.remember([link()], now=T0 + timedelta(days=3))  # back
    (lost,) = memory.remember([], now=T0 + timedelta(days=4))
    assert not lost.acknowledged


def test_removed_only_when_unseen():
    key = memory.key_of(link())
    memory.remember([link()], now=T0)
    with pytest.raises(memory.StillSeen):
        memory.forget(key, {key})
    memory.forget(key, set())
    assert memory.remember([], now=T0) == []
    with pytest.raises(memory.NotFound):
        memory.forget(key, set())


def test_a_portless_link_goes_when_its_devices_are_linked_again_a_cable_stays():
    lag = [
        link("sw-a", "Gi1/0/1", "sw-b", "Gi1/0/1", "lldp"),
        link("sw-a", "Gi1/0/2", "sw-b", "Gi1/0/2", "lldp"),
    ]
    memory.remember([link(), *lag], now=T0)
    # srv-01 is now named by LLDP on another port; one LAG member is unplugged
    srv_lldp = link("sw-a", "Gi1/0/7", "srv-01", "eth0", "lldp")
    seen = by_key(memory.remember([srv_lldp, lag[0]], now=T0 + timedelta(hours=1)))
    assert memory.key_of(link()) not in seen  # the MAC table link moved
    assert seen[memory.key_of(lag[1])].seen is False  # the unplugged cable shows


def test_api_flags_acknowledges_and_removes(monkeypatch):
    monkeypatch.setenv("MONICOMM_ENV", "dev")
    monkeypatch.setenv("MONICOMM_DEMO_DATA", "true")
    from app.core.config import get_settings

    get_settings.cache_clear()
    client = TestClient(app)
    first = client.get("/api/v1/mapper/topology").json()
    assert first["unseen_alert_hours"] == 24
    one = first["links"][0]
    assert (one["seen"], one["protocol"], one["learned_from"]) == (True, "lldp", "DEMO-core-sw-01")
    # a remembered link the demo doesn't report: not seen
    memory.remember([link("DEMO-core-sw-01", "Gi1/0/9", "DEMO-srv-dns-01", "?")], now=T0)
    links = client.get("/api/v1/mapper/topology").json()["links"]
    gone = next(x for x in links if not x["seen"])
    assert (gone["status"], gone["reason"]) == ("unknown", "not_seen")
    assert (
        client.post("/api/v1/mapper/links/acknowledge", json={"key": gone["key"]}).status_code
        == 204
    )
    links = client.get("/api/v1/mapper/topology").json()["links"]
    assert next(x for x in links if x["key"] == gone["key"])["acknowledged"]
    assert client.post("/api/v1/mapper/links/remove", json={"key": one["key"]}).status_code == 409
    assert client.post("/api/v1/mapper/links/remove", json={"key": gone["key"]}).status_code == 204
    links = client.get("/api/v1/mapper/topology").json()["links"]
    assert all(x["seen"] for x in links)
    assert client.post("/api/v1/mapper/links/remove", json={"key": "nope"}).status_code == 404
