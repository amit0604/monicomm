"""Providers (plans/third-party-providers/plan.md phase 1): registry, relay list, identity rule."""

import pytest

from app.core import inventory
from app.core.identity import Resolver
from app.core.snmp_names import short_name

from .test_sources_mcp import client, ingest  # noqa: F401  (the fixture)

URL = "/api/v1/admin/providers"


def _dev(name: str, ip: str, id_: str | None = None) -> inventory.Device:
    return inventory.Device(id=id_ or name, name=name, ip=ip)


def _map(host: str, device_id: str) -> inventory.HostMapping:
    return inventory.HostMapping(host=host, device_id=device_id)


# The identity rule


def test_short_name_strips_the_domain_but_not_an_ip():
    assert short_name(" Core-SW-01.site.example. ") == "core-sw-01"
    assert short_name("10.0.1.2") == "10.0.1.2"
    assert short_name("FE80::1") == "fe80::1"


def test_a_record_matches_by_ip_then_name_then_mapping():
    a, b = _dev("core-sw-01", "10.0.1.2"), _dev("edge-fw", "10.0.9.9")
    mapped = _dev("old-router", "10.0.5.5")
    p = inventory.Provider(id="cmk", name="Checkmk", mappings=[_map("rtr-legacy", "old-router")])
    r = Resolver([a, b, mapped], [p])
    # The IP wins over a name that points elsewhere.
    m = r.match(ip="10.0.1.2", name="edge-fw")
    assert (m.device.id, m.by) == ("core-sw-01", "ip")
    m = r.match(ip="192.0.2.1", name="EDGE-FW.site")
    assert (m.device.id, m.by) == ("edge-fw", "name")
    m = r.match(ip="192.0.2.7", name="rtr-legacy.site", provider_id="cmk")
    assert (m.device.id, m.by) == ("old-router", "mapping")
    # A mapping belongs to its own provider only.
    assert r.match(ip="192.0.2.7", name="rtr-legacy", provider_id="other") is None
    assert r.match(ip="192.0.2.8", name="nobody", provider_id="cmk") is None
    assert r.match(ip="not-an-ip") is None


def test_a_name_two_devices_share_matches_neither():
    r = Resolver([_dev("sw", "10.0.0.1", "a"), _dev("SW.other", "10.0.0.2", "b")])
    assert r.match(name="sw") is None
    assert r.match(ip="10.0.0.2").device.id == "b"


def test_a_mapping_can_name_the_host_by_address():
    p = inventory.Provider(id="cmk", name="C", mappings=[_map("192.0.2.50", "d")])
    r = Resolver([_dev("d", "10.0.0.3")], [p])
    assert r.match(ip="192.0.2.50", provider_id="cmk").by == "mapping"


def test_a_mapping_to_a_removed_device_is_ignored():
    p = inventory.Provider(id="cmk", name="C", mappings=[_map("x", "gone")])
    assert Resolver([], [p]).match(name="x", provider_id="cmk") is None


# The registry


def _syslog_collector(client, cid: str = "moni-syslog-01") -> str:  # noqa: F811
    res = client.post(
        "/api/v1/admin/collectors", json={"id": cid, "name": "Syslog", "kind": "syslog"}
    )
    return res.json()["token"]


def test_providers_are_added_changed_and_removed(client):  # noqa: F811
    _syslog_collector(client)
    body = {"name": "Checkmk", "relays": ["10.9.0.5"], "collector": "moni-syslog-01"}
    res = client.post(URL, json=body)
    assert res.status_code == 201
    p = res.json()
    assert p["type"] == "checkmk" and p["health"] == "never" and p["unmatched"] == []
    res = client.put(f"{URL}/{p['id']}", json=body | {"name": "Checkmk prod", "enabled": False})
    assert res.json()["name"] == "Checkmk prod" and res.json()["enabled"] is False
    assert [x["name"] for x in client.get(URL).json()["providers"]] == ["Checkmk prod"]
    # The collector it relays through can't be removed from under it.
    assert client.delete("/api/v1/admin/collectors/moni-syslog-01").status_code == 409
    assert client.delete(f"{URL}/{p['id']}").status_code == 204
    assert client.get(URL).json()["providers"] == []
    assert client.delete(f"{URL}/{p['id']}").status_code == 404


@pytest.mark.parametrize(
    ("change", "detail"),
    [
        ({"relays": ["not-an-ip"]}, "invalid_relay"),
        ({"relays": ["10.9.0.5", "10.9.0.5"]}, "invalid_relay"),
        ({"relays": ["10.9.0.0/24"]}, "invalid_relay"),
        ({"collector": "nope"}, "unknown_collector"),
        ({"collector": "moni-snmp-01"}, "unknown_collector"),
    ],
)
def test_a_provider_is_checked(client, change, detail):  # noqa: F811
    _syslog_collector(client)
    client.post(
        "/api/v1/admin/collectors", json={"id": "moni-snmp-01", "name": "S", "kind": "snmp"}
    )
    res = client.post(URL, json={"name": "C"} | change)
    assert (res.status_code, res.json()["detail"]) == (422, detail)


def test_one_relay_address_belongs_to_one_provider(client):  # noqa: F811
    client.post(URL, json={"name": "A", "relays": ["10.9.0.5"]})
    res = client.post(URL, json={"name": "B", "relays": ["2001:db8::1", "10.9.0.5"]})
    assert (res.status_code, res.json()["detail"]) == (409, "relay_in_use")
    b = client.post(URL, json={"name": "B", "relays": ["2001:DB8:0::1"]}).json()
    assert b["relays"] == ["2001:db8::1"]  # stored normalized
    res = client.post(URL, json={"name": "C", "relays": ["2001:db8:0:0::1"]})
    assert res.status_code == 409  # the same address written another way
    # Saving a provider with its own relays isn't a clash.
    res = client.put(f"{URL}/{b['id']}", json={"name": "B2", "relays": ["2001:db8::1"]})
    assert res.status_code == 200


def test_only_admins_see_or_change_providers(client):  # noqa: F811
    client.cookies.clear()
    assert client.get(URL).status_code == 401
    assert client.post(URL, json={"name": "x"}).status_code == 401


# The relay list a syslog collector pulls


def test_a_syslog_collector_pulls_only_its_enabled_relays(client):  # noqa: F811
    token = _syslog_collector(client)
    _syslog_collector(client, "moni-syslog-02")
    mine = {"collector": "moni-syslog-01"}
    a = client.post(URL, json=mine | {"name": "A", "relays": ["10.9.0.5", "10.9.0.6"]}).json()
    client.post(URL, json=mine | {"name": "Off", "relays": ["10.9.0.7"], "enabled": False})
    client.post(URL, json={"name": "O", "relays": ["10.9.0.8"], "collector": "moni-syslog-02"})
    client.cookies.clear()  # the collector has no session, only its token
    relays = "/api/v1/collectors/relays"
    assert client.get(relays).status_code == 401
    assert client.get(relays, headers={"Authorization": "Bearer nope"}).status_code == 401
    text = client.get(relays, headers={"Authorization": f"Bearer {token}"}).text
    assert text == f"10.9.0.5={a['id']}\n10.9.0.6={a['id']}\n"


# Health, and the hosts the identity rule couldn't match


def test_a_provider_shows_its_health_and_unmatched_hosts(client, tmp_path):  # noqa: F811
    client.post("/api/v1/admin/devices", json={"name": "core-sw-01", "ip": "10.0.1.2"})
    dev = client.post("/api/v1/admin/devices", json={"name": "old-router", "ip": "10.0.5.5"})
    dev_id = dev.json()["id"]
    p = client.post(URL, json={"name": "Checkmk", "relays": ["10.9.0.5"]}).json()

    def rec(ip: str, host: str) -> dict:
        return {
            "schema": "syslog.v1",
            "collector_id": "moni-syslog-01",
            "source_ip": ip,
            "received_at": "2026-12-03T09:00:00Z",
            "relayed_by": "10.9.0.5",
            "provider_id": p["id"],
            "syslog": {"hostname": host, "message": "x"},
        }

    ingest(
        tmp_path,
        "syslog.jsonl",
        rec("10.0.1.2", "whatever"),  # matched by IP
        rec("192.0.2.1", "CORE-SW-01.lab"),  # matched by name
        rec("192.0.2.2", "rtr-legacy"),  # unmatched until mapped
        rec("192.0.2.2", "rtr-legacy"),
        {"schema": "syslog.v1", "source_ip": "10.0.1.2", "received_at": "2026-12-03T09:00:00Z"},
    )
    view = client.get(URL).json()["providers"][0]
    assert view["events"] == 4 and view["hosts"] == 3 and view["last_seen"]
    unmatched = [(u["ip"], u["hostname"], u["events"]) for u in view["unmatched"]]
    assert unmatched == [("192.0.2.2", "rtr-legacy", 2)]

    mappings = f"{URL}/{p['id']}/mappings"
    bad = client.put(mappings, json={"mappings": [{"host": "rtr-legacy", "device_id": "nope"}]})
    assert (bad.status_code, bad.json()["detail"]) == (422, "unknown_device")
    res = client.put(mappings, json={"mappings": [{"host": "rtr-legacy", "device_id": dev_id}]})
    assert res.json()["unmatched"] == [] and res.json()["unmatched_total"] == 0
    assert res.json()["mappings"] == [{"host": "rtr-legacy", "device_id": dev_id}]
