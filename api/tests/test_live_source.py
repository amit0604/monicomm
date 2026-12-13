"""Live collector data (app.core.live_snmp) and how Dashboard, Mapper, Analyzer and chat use it."""

import json
import time

import pytest
from fastapi.testclient import TestClient

from app.ai import llm_client
from app.core import live_snmp
from app.core.config import get_settings
from app.main import app
from app.modules.analyzer import service as analyzer_service
from app.modules.analyzer.demo import DemoTopology
from app.modules.analyzer.live import CombinedTopology, LiveTopology
from app.modules.dashboard.demo import DemoSource
from app.modules.dashboard.live import CombinedSource, LiveSource
from app.modules.dashboard.service import without_live
from app.modules.mapper.live import links_from

client = TestClient(app)
NOW = 1_795_627_800.0  # seconds
CISCO = "10.100.102.161"
JUNOS = "10.100.102.162"


def rec(ip, name, measurement, fields, t=NOW, index=None, **tags):
    tags = {"source": ip, "sysName": name, **tags}
    if index is not None:
        tags["index"] = index
    return json.dumps(
        {
            "schema": "monicomm.snmp_metric.v1",
            "kind": "snmp_metric",
            "collector_id": "lab-snmp",
            "source_ip": ip,
            "measurement": measurement,
            "tags": tags,
            "fields": fields,
            "polled_at": int(t * 1000),
        }
    )


def iface(ip, name, index, if_name, octets_in, octets_out, t, speed=10, oper=1, alias=""):
    return rec(
        ip,
        name,
        "snmp_interface",
        {
            "ifAdminStatus": 1,
            "ifOperStatus": oper,
            "ifHighSpeed": speed,
            "ifHCInOctets": octets_in,
            "ifHCOutOctets": octets_out,
            "ifInErrors": 0,
            "ifOutErrors": 3,
            "ifAlias": alias,
        },
        t=t,
        index=index,
        ifName=if_name,
    )


def lab_lines():
    cisco_descr = (
        "Cisco IOS Software, C2960X Software (C2960X-UNIVERSALK9-M), Version 15.2(7)E8 [lab]"
    )
    junos_descr = "Juniper Networks, Inc. ex2300-24t Ethernet Switch, kernel JUNOS 21.4R3-S5"
    return [
        rec(CISCO, "lab-cisco1", "snmp_system", {"sysUpTime": 144003}, t=NOW - 30),
        rec(
            CISCO,
            "lab-cisco1",
            "snmp_identity",
            {"sysDescr": cisco_descr, "sysObjectID": ".1.3.6.1.4.1.9.1.1208", "sysLocation": "Lab"},
        ),
        rec(
            CISCO,
            "lab-cisco1",
            "snmp_cisco_cpu",
            {"cpmCPUTotal5minRev": 12, "cpmCPUMemoryUsed": 30, "cpmCPUMemoryFree": 70},
            index="1",
        ),
        # 10 Mbps port: 750_000 bytes in 60 s = 100 kbit/s = 1 % in; out counter wrapped
        iface(CISCO, "lab-cisco1", "3", "Gi0/1", 1_000_000, 900, NOW - 60),
        iface(CISCO, "lab-cisco1", "3", "Gi0/1", 1_750_000, 100, NOW),
        iface(CISCO, "lab-cisco1", "4", "Gi0/2", 0, 0, NOW, oper=2),
        # LLDP on port 3 sees the Juniper by name; the remote port is matched by its alias
        rec(
            CISCO,
            "lab-cisco1",
            "snmp_lldp_neighbor",
            {
                "lldpRemChassisId": "aa:bb",
                "lldpRemPortId": "uplink-to-cisco",
                "lldpRemPortDesc": "",
                "lldpRemSysName": "lab-junos1.lab.local",
            },
            index="0.3.1",
        ),
        # a stale neighbor from an hour ago, and one that is never polled
        rec(
            CISCO,
            "lab-cisco1",
            "snmp_lldp_neighbor",
            {"lldpRemSysName": "gone"},
            t=NOW - 3600,
            index="0.4.9",
        ),
        rec(
            CISCO,
            "lab-cisco1",
            "snmp_lldp_neighbor",
            {"lldpRemSysName": "phone-1", "lldpRemPortId": "eth0"},
            index="0.4.2",
        ),
        # Juniper: last system poll 10 minutes ago, so it is down
        rec(JUNOS, "lab-junos1", "snmp_system", {"sysUpTime": 500}, t=NOW - 600),
        rec(
            JUNOS,
            "lab-junos1",
            "snmp_identity",
            {"sysDescr": junos_descr, "sysObjectID": ".1.3.6.1.4.1.2636.1.1.1.2.132"},
            t=NOW - 600,
        ),
        rec(
            JUNOS,
            "lab-junos1",
            "snmp_juniper_operating",
            {"jnxOperatingCPU": 7, "jnxOperatingBuffer": 40, "jnxOperatingTemp": 0},
            t=NOW - 600,
            index="9.1.0.0",
            jnxOperatingDescr="Routing Engine",
        ),
        iface(JUNOS, "lab-junos1", "5", "ge-0/0/0", 0, 0, NOW - 600, alias="uplink-to-cisco"),
        # the same link seen from the Juniper side: must not appear twice
        rec(
            JUNOS,
            "lab-junos1",
            "snmp_lldp_neighbor",
            {"lldpRemPortId": "Gi0/1", "lldpRemSysName": "lab-cisco1"},
            t=NOW - 600,
            index="0.5.1",
        ),
        "not json",
        json.dumps({"measurement": "snmp_system", "fields": {}}),  # no device, no time
    ]


@pytest.fixture
def devices():
    return {d.name: d for d in live_snmp.build(lab_lines(), now=NOW)}


def test_parses_devices_status_and_metrics(devices):
    assert sorted(devices) == ["lab-cisco1", "lab-junos1"]
    cisco, junos = devices["lab-cisco1"], devices["lab-junos1"]
    assert cisco.up and not junos.up
    assert cisco.uptime_seconds == 1440
    assert (cisco.cpu_pct, cisco.memory_pct) == (12, 30.0)
    assert (junos.cpu_pct, junos.memory_pct, junos.temperature_c) == (7, 40, None)
    port = cisco.ports[0]
    assert (port.name, port.in_util_pct, port.out_util_pct) == ("Gi0/1", 1.0, None)
    assert cisco.ports[1].oper_up is False and cisco.ports[1].in_util_pct is None
    assert [n.sys_name for n in cisco.neighbors] == ["lab-junos1.lab.local", "phone-1"]


def test_dashboard_device_fields(devices):
    source = LiveSource("unused")
    source.live_devices = lambda: list(devices.values())
    by_name = {d.name: d for d in source.devices()}
    cisco, junos = by_name["lab-cisco1"], by_name["lab-junos1"]
    assert (cisco.vendor, cisco.model, cisco.type, cisco.os_version, cisco.status) == (
        "Cisco",
        "C2960X",
        "switch",
        "IOS 15.2(7)E8",
        "online",
    )
    assert (junos.vendor, junos.model, junos.os_version, junos.status) == (
        "Juniper",
        "EX2300-24T",
        "Junos 21.4R3-S5",
        "offline",
    )
    details = source.device(f"live-{CISCO}")
    assert details.metrics.cpu_pct == 12 and details.interfaces[1].oper_status == "down"
    assert source.device("live-nope") is None
    assert [a.device_name for a in source.open_alerts()] == ["lab-junos1"]
    assert source.events() == []


def test_lldp_links_are_matched_and_deduplicated(devices):
    links = links_from(list(devices.values()))
    pairs = [(x.a.device, x.a.port, x.b.device, x.b.port) for x in links]
    assert pairs == [
        ("lab-cisco1", "Gi0/1", "lab-junos1", "ge-0/0/0"),
        ("lab-cisco1", "Gi0/2", "phone-1", "eth0"),  # not polled: left for the Mapper to count
    ]
    assert links[0].speed_mbps == 10


def cdp(ip, name, index, device_id, port, address="", t=NOW):
    fields = {
        "cdpCacheDeviceId": device_id,
        "cdpCacheDevicePort": port,
        "cdpCacheAddress": address,
    }
    return rec(ip, name, "snmp_cdp_neighbor", fields, t=t, index=index)


def test_cdp_neighbors_make_links():
    a, b, c = "10.0.0.1", "10.0.0.2", "10.0.0.3"
    lines = [
        iface(a, "sw-a", "10101", "Gi1/0/1", 0, 0, NOW),
        iface(b, "sw-b", "10102", "Gi1/0/2", 0, 0, NOW),
        rec(c, "nexus", "snmp_system", {"sysUpTime": 1}),
        cdp(a, "sw-a", "10101.1", "sw-b.corp.local", "GigabitEthernet1/0/2"),
        cdp(b, "sw-b", "10102.4", "sw-a.corp.local", "GigabitEthernet1/0/1"),  # same link
        cdp(b, "sw-b", "10103.1", "nexus(FOX123)", "Ethernet1/1"),
        cdp(a, "sw-a", "10104.1", "another-name", "Ethernet1/2", address=c),  # known by address
        cdp(a, "sw-a", "10105.1", "left", "Gi0/1", t=NOW - 3600),  # gone
        cdp(a, "sw-a", "10106.1", "", ""),
    ]
    links = links_from(live_snmp.build(lines, now=NOW))
    assert [(x.a.device, x.a.port, x.b.device, x.b.port) for x in links] == [
        ("sw-a", "Gi1/0/1", "sw-b", "Gi1/0/2"),
        ("sw-a", "10104", "nexus", "Ethernet1/2"),
        ("sw-b", "10103", "nexus", "Ethernet1/1"),
    ]
    assert {x.origin for x in links} == {"snmp"}


def test_lldp_wins_over_cdp_for_the_same_devices():
    a, b = "10.0.0.1", "10.0.0.2"
    lldp = {"lldpRemSysName": "sw-b", "lldpRemPortId": "Gi1/0/2"}
    lines = [
        rec(a, "sw-a", "snmp_lldp_neighbor", lldp, index="0.1.1"),
        rec(b, "sw-b", "snmp_system", {"sysUpTime": 1}),
        cdp(a, "sw-a", "10101.1", "sw-b", "GigabitEthernet1/0/2"),
    ]
    links = links_from(live_snmp.build(lines, now=NOW))
    assert [(x.a.port, x.b.port) for x in links] == [("1", "Gi1/0/2")]


def _cisco_pair(extra=()):
    """LLDP port number 1 is Gi1/0/1 (ifIndex 9) on these switches; ifIndex 1 is Gi0/0, down."""
    a, b = "10.0.0.1", "10.0.0.2"
    lines = list(extra)
    for ip, name in ((a, "sw-a"), (b, "sw-b")):
        lines += [
            rec(ip, name, "snmp_system", {"sysUpTime": 1}),
            iface(ip, name, "1", "Gi0/0", 0, 0, NOW, oper=2),
            iface(ip, name, "9", "Gi1/0/1", 0, 0, NOW),
            iface(ip, name, "16", "Gi1/0/8", 0, 0, NOW),
        ]
    lines += [
        rec(a, "sw-a", "snmp_lldp_neighbor", LLDP_B, index="0.1.1"),
        rec(
            b,
            "sw-b",
            "snmp_lldp_neighbor",
            {"lldpRemSysName": "sw-a", "lldpRemPortId": "Gi1/0/1"},
            index="0.8.1",
        ),
    ]
    return links_from(live_snmp.build(lines, now=NOW))


LLDP_B = {"lldpRemSysName": "sw-b", "lldpRemPortId": "Gi1/0/8"}


def test_one_cable_is_one_link_with_the_ports_each_end_names():
    """It was two links, one of them on the wrong port (Gi0/0) and so wrongly down."""
    assert [(x.a.port, x.b.port) for x in _cisco_pair()] == [("Gi1/0/1", "Gi1/0/8")]


def test_the_lldp_port_table_names_the_local_port():
    own = [
        rec(
            "10.0.0.1",
            "sw-a",
            "snmp_lldp_local_port",
            {"lldpLocPortId": "Gi1/0/1", "lldpLocPortDesc": "GigabitEthernet1/0/1"},
            index="1",
        ),
        rec("10.0.0.1", "sw-a", "snmp_lldp_local_port", {"lldpLocPortId": "16"}, index="3"),
        # two neighbors toward sw-b, so the other end can't settle it
        rec("10.0.0.1", "sw-a", "snmp_lldp_neighbor", LLDP_B, index="0.3.1"),
    ]
    ports = {x.a.port for x in _cisco_pair(own) if x.a.device == "sw-a"}
    assert ports == {"Gi1/0/1", "Gi1/0/8"}


def test_quotes_around_the_site_are_dropped():
    lines = [rec("10.0.0.1", "sw-a", "snmp_identity", {"sysLocation": '"Lab"'})]
    assert live_snmp.build(lines, now=NOW)[0].location == "Lab"


def test_devices_named_by_ip_are_not_mixed_up():
    """Checkmk hosts are often named by IP: a link must reach that device, not another 192.*."""
    names = ("192.168.108.5", "192.168.199.182", "192.168.199.254")
    lines = [rec(n, n, "snmp_system", {"sysUpTime": 1}) for n in names]
    lldp = {"lldpRemSysName": "192.168.199.182", "lldpRemPortId": "Gi1/0/2"}
    lines.append(rec(names[0], names[0], "snmp_lldp_neighbor", lldp, index="0.1.1"))
    links = links_from(live_snmp.build(lines, now=NOW))
    assert [(x.a.device, x.b.device) for x in links] == [(names[0], "192.168.199.182")]


def test_neighbors_survive_a_flood_of_port_rows(ingest, monkeypatch):
    """A few minutes of port rows on a large network are more than READ_BUDGET."""
    lldp = {"lldpRemSysName": "sw-b", "lldpRemPortId": "Gi1/0/2"}
    lines = [rec("10.0.0.1", "sw-a", "snmp_lldp_neighbor", lldp, index="0.1.1", t=NOW - 240)]
    lines += [
        iface(ip, name, str(i), f"Gi1/0/{i}", 0, 0, NOW)
        for ip, name in (("10.0.0.1", "sw-a"), ("10.0.0.2", "sw-b"))
        for i in range(50)
    ]
    write(ingest, "2026-11-26", lines)
    monkeypatch.setattr(live_snmp, "READ_BUDGET", 32_768)
    monkeypatch.setattr(live_snmp.inventory, "allowed_collectors", lambda: None)
    assert len(live_snmp.read_lines(ingest)) < 101 and "snmp_lldp" not in "".join(
        live_snmp.read_lines(ingest)
    )
    live_snmp.clear_cache()
    links = links_from(live_snmp.snapshot(ingest))
    assert ("sw-a", "sw-b") in {(x.a.device, x.b.device) for x in links}


def test_analyzer_topology_from_live(tmp_path, devices):
    live_snmp._cache[str(tmp_path)] = (time.monotonic(), list(devices.values()))
    try:
        topo = LiveTopology(str(tmp_path)).topology()
    finally:
        live_snmp.clear_cache()
    assert topo.source == "live"
    assert [n.id for n in topo.nodes] == ["lab-cisco1", "lab-junos1"]
    assert len(topo.links) == 1 and topo.links[0].util_pct == 1.0


def test_polled_at_formats():
    assert live_snmp.polled_at({"polled_at": 1_795_627_800_000}) == 1_795_627_800
    assert live_snmp.polled_at({"polled_at": 1_795_627_800}) == 1_795_627_800
    assert live_snmp.polled_at({"polled_at": "1795627800000"}) == 1_795_627_800
    iso = live_snmp.polled_at({"polled_at": "bad", "timestamp": "2026-11-25T17:30:00.123456789Z"})
    assert iso == pytest.approx(1_795_627_800.123, abs=0.01)
    assert live_snmp.polled_at({"polled_at": True}) is None


def write(root, day, lines):
    folder = root / day
    folder.mkdir(parents=True)
    (folder / live_snmp.FILE).write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_reads_only_the_tail_and_yesterday_when_today_is_short(tmp_path, monkeypatch):
    assert live_snmp.read_lines(tmp_path / "missing") == []
    assert live_snmp.read_lines(tmp_path) == []
    write(tmp_path, "2026-11-24", ["old-1", "old-2", "old-3"])
    write(tmp_path, "2026-11-25", ["new-1", "new-2"])
    (tmp_path / "not-a-day").mkdir()
    assert live_snmp.read_lines(tmp_path) == ["old-1", "old-2", "old-3", "new-1", "new-2"]
    monkeypatch.setattr(live_snmp, "READ_BUDGET", 18)  # today's 12 bytes + 6 of yesterday's
    assert live_snmp.read_lines(tmp_path) == ["new-1", "new-2"]  # cut line dropped


@pytest.fixture
def ingest(tmp_path, monkeypatch):
    monkeypatch.setenv("MONICOMM_ENV", "dev")
    monkeypatch.setenv("MONICOMM_DEMO_DATA", "true")
    monkeypatch.setenv("MONICOMM_LLM_PROVIDER", "ollama")
    monkeypatch.setenv("MONICOMM_INVESTIGATOR_INGEST_DIR", str(tmp_path))
    monkeypatch.setattr(live_snmp, "_clock", lambda: NOW)
    write(tmp_path, "2026-11-25", lab_lines())
    get_settings.cache_clear()
    live_snmp.clear_cache()
    yield tmp_path
    get_settings.cache_clear()
    live_snmp.clear_cache()


def names(path):
    res = client.get(path)
    assert res.status_code == 200
    return res.json()


def test_demo_mode_combines_demo_and_live(ingest):
    body = names("/api/v1/dashboard/devices")
    found = {d["name"] for d in body["items"]}
    assert body["source"] == "demo"
    assert {"lab-cisco1", "lab-junos1", "DEMO-core-sw-01"} <= found
    assert names(f"/api/v1/dashboard/devices/live-{CISCO}")["device"]["name"] == "lab-cisco1"
    topo = names("/api/v1/mapper/topology")
    assert {n["name"] for n in topo["nodes"]} >= {"lab-cisco1", "DEMO-core-sw-01"}
    assert any(link["id"].startswith(f"live-{CISCO}:Gi0/1") for link in topo["links"])
    analyzer = names("/api/v1/analyzer/impact/topology")
    assert {"lab-cisco1", "DEMO-core-sw-01"} <= {n["id"] for n in analyzer["nodes"]}


def test_live_only_outside_demo_mode(ingest, monkeypatch):
    monkeypatch.setenv("MONICOMM_ENV", "prod")
    get_settings.cache_clear()
    body = names("/api/v1/dashboard/devices")
    assert body["source"] == "live" and body["total"] == 2
    assert names("/api/v1/mapper/topology")["source"] == "live"
    assert names("/api/v1/analyzer/impact/topology")["source"] == "live"


def test_empty_ingest_dir_is_no_devices_not_an_error(tmp_path, monkeypatch):
    monkeypatch.setenv("MONICOMM_ENV", "prod")
    monkeypatch.setenv("MONICOMM_INVESTIGATOR_INGEST_DIR", str(tmp_path / "nothing-yet"))
    get_settings.cache_clear()
    live_snmp.clear_cache()
    try:
        assert names("/api/v1/dashboard/summary")["devices"]["total"] == 0
        assert names("/api/v1/mapper/topology")["nodes"] == []
    finally:
        get_settings.cache_clear()
        live_snmp.clear_cache()


def test_cloud_model_never_sees_live_devices(ingest, monkeypatch):
    seen = []

    async def fake(messages):
        seen.append(messages)
        return "ok"

    monkeypatch.setattr(llm_client, "chat", fake)
    monkeypatch.setenv("MONICOMM_LLM_PROVIDER", "gemini")
    get_settings.cache_clear()
    res = client.post("/api/v1/chat", json={"messages": [{"role": "user", "content": "status?"}]})
    assert res.status_code == 200
    sent = seen[0][-1]["content"]
    assert "DEMO-core-sw-01" in sent and "lab-cisco1" not in sent


def test_demo_only_views():
    combined = CombinedSource(DemoSource(), LiveSource("unused"))
    assert without_live(combined) is combined.demo
    assert without_live(LiveSource("unused")) is None
    demo = DemoSource()
    assert without_live(demo) is demo


def test_analyzer_model_view(monkeypatch):
    monkeypatch.setenv("MONICOMM_LLM_PROVIDER", "gemini")
    get_settings.cache_clear()
    try:
        combined = CombinedTopology(DemoTopology(), LiveTopology("unused"))
        assert analyzer_service.for_model(combined) is combined.demo
        demo = DemoTopology()
        assert analyzer_service.for_model(demo) is demo
        with pytest.raises(analyzer_service.ExternalModelRefused):
            analyzer_service.for_model(LiveTopology("unused"))
        monkeypatch.setenv("MONICOMM_LLM_PROVIDER", "ollama")
        get_settings.cache_clear()
        live = LiveTopology("unused")
        assert analyzer_service.for_model(live) is live
    finally:
        get_settings.cache_clear()


# ICMP reachability (Telegraf ping rows from the SNMP collector)


def ping(ip, name, t, ms=None, loss=0.0, code=0):
    fields = {"result_code": code, "percent_packet_loss": loss, "packets_transmitted": 3}
    if ms is not None:
        fields["average_response_ms"] = ms
    return rec(ip, name, "ping", fields, t=t)


def system(ip, name, t):
    return rec(ip, name, "snmp_system", {"sysUpTime": 100}, t=t)


def test_ping_gives_latency_and_down_since():
    lines = [
        system(CISCO, "sw1", NOW - 30),
        ping(CISCO, "sw1", NOW - 120, ms=3.0),
        ping(CISCO, "sw1", NOW - 60, ms=4.5),
        # A ping-only host that stopped answering two checks ago, after answering before.
        ping("10.0.0.9", "printer", NOW - 300, ms=1.0),
        ping("10.0.0.9", "printer", NOW - 180, ms=1.0),
        ping("10.0.0.9", "printer", NOW - 120, loss=100.0, code=0),
        ping("10.0.0.9", "printer", NOW - 60, loss=100.0, code=1),
    ]
    by_ip = {d.ip: d for d in live_snmp.build(lines, now=NOW)}
    sw = by_ip[CISCO]
    assert (sw.reachable, sw.ping_ms, sw.ping_loss_pct, sw.down_since) == (True, 4.5, 0.0, None)
    printer = by_ip["10.0.0.9"]
    assert printer.name == "printer" and not printer.snmp_seen
    assert printer.reachable is False and printer.ping_ms is None
    assert printer.down_since.timestamp() == NOW - 120
    assert printer.last_ping_at.timestamp() == NOW - 60


def test_a_ping_too_old_is_unknown_not_down():
    (d,) = live_snmp.build([ping(CISCO, "sw1", NOW - 600, loss=100.0)], now=NOW)
    assert d.reachable is None and d.down_since is None and d.last_ping_at is not None


@pytest.mark.parametrize(
    ("lines", "status"),
    [
        ([system(CISCO, "sw1", NOW), ping(CISCO, "sw1", NOW, ms=2.0)], "online"),
        ([system(CISCO, "sw1", NOW), ping(CISCO, "sw1", NOW, ms=450.0)], "warning"),  # slow
        ([ping(CISCO, "sw1", NOW, ms=2.0)], "online"),  # ping-only host
        (
            [system(CISCO, "sw1", NOW - 900), ping(CISCO, "sw1", NOW, ms=2.0)],
            "warning",
        ),  # SNMP gone
        ([system(CISCO, "sw1", NOW - 900), ping(CISCO, "sw1", NOW, loss=100.0)], "offline"),
        ([system(CISCO, "sw1", NOW - 900)], "offline"),  # no ping at all: as before
    ],
)
def test_dashboard_status_from_snmp_and_ping(lines, status, monkeypatch):
    from app.modules.dashboard import live as dashboard_live

    monkeypatch.setattr(live_snmp, "_clock", lambda: NOW)
    (d,) = live_snmp.build(lines, now=NOW)
    assert dashboard_live.status(d) == status
    assert dashboard_live.to_device(d).status == status


def test_device_list_carries_the_ping_warn_threshold(monkeypatch):
    monkeypatch.setenv("MONICOMM_PING_WARN_MS", "150")
    get_settings.cache_clear()
    try:
        from app.modules.dashboard import service

        assert service.list_devices(DemoSource()).ping_warn_ms == 150
        slow = [d for d in DemoSource().devices() if d.ping_ms and d.ping_ms >= 200]
        down = [d for d in DemoSource().devices() if d.reachable is False]
        assert slow and all(d.status == "warning" for d in slow)
        assert down and all(d.down_since and d.down_since <= d.last_ping_at for d in down)
    finally:
        get_settings.cache_clear()


def test_device_type_prefers_the_admin_role_then_guesses_vm_and_server():
    from app.core.live_snmp import LiveDevice
    from app.modules.dashboard import live as dashboard_live

    def dev(descr):
        return LiveDevice(ip="10.0.0.9", name="x", up=True, last_poll_at=None, descr=descr)

    vm = dev("Linux web01 5.15 VMware Virtual Platform")
    assert dashboard_live.device_type(vm) == "vm"
    windows = dev("Hardware: Intel64 - Software: Windows Version 10.0")
    assert dashboard_live.device_type(windows) == "server"
    assert dashboard_live.device_type(dev("Cisco IOS Software, C9300 Switch")) == "switch"
    assert dashboard_live.device_type(dev(None)) == "unknown"
    # what an admin set in Admin > Devices wins; a role that isn't a type ("other") doesn't
    assert dashboard_live.device_type(vm, "firewall") == "firewall"
    assert dashboard_live.device_type(vm, "other") == "vm"


def test_parallel_cables_are_each_a_link_and_a_lesser_source_adds_only_new_ones():
    a, b = "10.0.0.1", "10.0.0.2"
    lines = []
    for ip, name in ((a, "sw-a"), (b, "sw-b")):
        lines.append(rec(ip, name, "snmp_system", {"sysUpTime": 1}))
        for n in (1, 2, 3, 4):
            lines.append(iface(ip, name, str(n), f"Gi1/0/{n}", 0, 0, NOW))

    def lldp(local, remote):
        fields = {"lldpRemSysName": "sw-b", "lldpRemPortId": f"Gi1/0/{remote}"}
        return rec(a, "sw-a", "snmp_lldp_neighbor", fields, index=f"0.{local}.1")

    lines += [
        lldp(1, 1),  # a LAG of two cables, both seen by LLDP
        lldp(2, 2),
        # CDP sees the first cable again, in long names: the same cable, LLDP's stands
        cdp(a, "sw-a", "1.1", "sw-b", "GigabitEthernet1/0/1"),
        # and a third cable LLDP doesn't see (LLDP off on that port): its own link
        cdp(a, "sw-a", "3.1", "sw-b", "GigabitEthernet1/0/3"),
    ]
    links = links_from(live_snmp.build(lines, now=NOW))
    assert [(x.a.port, x.b.port) for x in links] == [
        ("Gi1/0/1", "Gi1/0/1"),
        ("Gi1/0/2", "Gi1/0/2"),
        ("Gi1/0/3", "Gi1/0/3"),
    ]


def test_a_lesser_link_without_port_names_never_adds_a_cable():
    a, b = "10.0.0.1", "10.0.0.2"
    lldp = {"lldpRemSysName": "sw-b", "lldpRemPortId": "Gi1/0/2"}
    lines = [
        rec(a, "sw-a", "snmp_lldp_neighbor", lldp, index="0.1.1"),  # local port: only a number
        rec(b, "sw-b", "snmp_system", {"sysUpTime": 1}),
        iface(a, "sw-a", "10105", "Gi1/0/5", 0, 0, NOW),
        cdp(a, "sw-a", "10105.1", "sw-b", "GigabitEthernet1/0/9"),
    ]
    links = links_from(live_snmp.build(lines, now=NOW))
    assert [(x.a.port, x.b.port) for x in links] == [("1", "Gi1/0/2")]
