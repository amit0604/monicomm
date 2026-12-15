"""Endpoints on their access port, from the ARP and MAC address tables (read over SNMP)."""

from app.core import live_snmp
from app.modules.mapper.live import links_from
from tests.test_live_source import NOW, iface, ping, rec

SW, RTR, SRV, ESX, CAM = "10.0.0.1", "10.0.0.254", "10.0.1.10", "10.0.1.20", "10.0.1.30"
MAC_SRV = "00:50:56:01:02:03"
MAC_ESX = "00:50:56:0a:0b:0c"


def dec(found: str) -> str:
    return ".".join(str(int(o, 16)) for o in found.split(":"))


def qfdb(ip, name, mac, bridge_port, status=3, vlan=10, t=NOW):
    fields = {"dot1qTpFdbPort": bridge_port, "dot1qTpFdbStatus": status}
    return rec(ip, name, "snmp_qfdb", fields, t=t, index=f"{vlan}.{dec(mac)}")


def switch(extra=()):
    lines = [rec(SW, "sw-a", "snmp_system", {"sysUpTime": 1})]
    for n in (1, 2, 3, 4):
        lines += [
            iface(SW, "sw-a", str(n), f"Gi1/0/{n}", 0, 0, NOW, speed=1000),
            rec(SW, "sw-a", "snmp_bridge_port", {"dot1dBasePortIfIndex": n}, index=str(n)),
        ]
    lines += [
        # uplink to the router: LLDP neighbor on port 1, many MACs behind it
        rec(
            SW,
            "sw-a",
            "snmp_lldp_neighbor",
            {"lldpRemSysName": "rtr", "lldpRemPortId": "ge-0/0/0"},
            index="0.1.1",
        ),
        rec(RTR, "rtr", "snmp_system", {"sysUpTime": 1}),
        *[qfdb(SW, "sw-a", f"00:11:22:33:44:{n:02x}", 1) for n in range(10)],
        qfdb(SW, "sw-a", MAC_SRV, 1, vlan=20),  # the server's MAC on the uplink too, another VLAN
        qfdb(SW, "sw-a", MAC_SRV, 2),  # ...and on its own access port
        # a hypervisor: six MACs on port 3, can't tell which device is which
        qfdb(SW, "sw-a", MAC_ESX, 3),
        *[qfdb(SW, "sw-a", f"00:50:56:aa:00:{n:02x}", 3) for n in range(5)],
        qfdb(SW, "sw-a", "00:0c:29:00:00:01", 4, status=4),  # "self": not a learned MAC
        # the router's ARP table names the endpoints' MACs
        rec(
            RTR,
            "rtr",
            "snmp_arp",
            {
                "ipNetToMediaPhysAddress": MAC_SRV.upper(),
                "ipNetToMediaNetAddress": SRV,
                "ipNetToMediaType": 3,
            },
            index=f"5.{SRV}",
        ),
        rec(
            RTR,
            "rtr",
            "snmp_arp",
            {
                "ipNetToMediaPhysAddress": MAC_ESX,
                "ipNetToMediaNetAddress": ESX,
                "ipNetToMediaType": 3,
            },
            index=f"5.{ESX}",
        ),
        # ping-only endpoints, named by the inventory
        ping(SRV, "srv-01", NOW),
        ping(ESX, "esx-01", NOW),
        ping(CAM, "cam-01", NOW),  # no ARP entry: not placed
    ]
    return live_snmp.build([*lines, *extra], now=NOW)


def test_mac_formats():
    assert live_snmp.mac("00:50:56:AB:CD:EF") == "00:50:56:ab:cd:ef"
    assert live_snmp.mac("0050.56ab.cdef") == "00:50:56:ab:cd:ef"
    assert live_snmp.mac("00-50-56-ab-cd-ef") == "00:50:56:ab:cd:ef"
    assert live_snmp.mac("") is None
    assert live_snmp.mac("00:00:00:00:00:00") is None


def test_arp_and_mac_tables_are_read_into_the_devices():
    devices = {d.name: d for d in switch()}
    assert devices["rtr"].arp == {SRV: MAC_SRV, ESX: MAC_ESX}
    sw = devices["sw-a"]
    assert (MAC_SRV, "2") in sw.fdb and (MAC_SRV, "1") in sw.fdb
    assert not any(if_index == "4" for _, if_index in sw.fdb)  # status "self" left out


def test_an_endpoint_goes_on_its_access_port_not_the_uplink_or_a_busy_port():
    links = links_from(switch())
    endpoint = [
        (x.a.device, x.a.port, x.b.device, x.b.port, x.origin)
        for x in links
        if x.origin == "snmp_fdb"
    ]
    assert endpoint == [("sw-a", "Gi1/0/2", "srv-01", "?", "snmp_fdb")]
    assert links[-1].speed_mbps == 1000


def test_a_mac_on_access_ports_of_two_switches_is_not_placed():
    other = "10.0.0.2"
    extra = [
        rec(other, "sw-b", "snmp_system", {"sysUpTime": 1}),
        iface(other, "sw-b", "7", "Gi1/0/7", 0, 0, NOW),
        rec(other, "sw-b", "snmp_bridge_port", {"dot1dBasePortIfIndex": 7}, index="7"),
        qfdb(other, "sw-b", MAC_SRV, 7),
    ]
    assert not [x for x in links_from(switch(extra)) if x.origin == "snmp_fdb"]


def test_a_device_a_neighbor_protocol_links_is_left_alone():
    extra = [
        rec(
            SW,
            "sw-a",
            "snmp_lldp_neighbor",
            {"lldpRemSysName": "srv-01", "lldpRemPortId": "eth0"},
            index="0.2.1",
        )
    ]
    links = links_from(switch(extra))
    assert [(x.a.port, x.b.device, x.origin) for x in links if x.b.device == "srv-01"] == [
        ("Gi1/0/2", "srv-01", "snmp")
    ]


def test_bridge_mib_when_there_is_no_q_bridge():
    lines = [
        rec(SW, "sw-a", "snmp_system", {"sysUpTime": 1}),
        iface(SW, "sw-a", "10102", "Gi1/0/2", 0, 0, NOW),
        rec(SW, "sw-a", "snmp_bridge_port", {"dot1dBasePortIfIndex": 10102}, index="2"),
        rec(
            SW, "sw-a", "snmp_fdb", {"dot1dTpFdbPort": 2, "dot1dTpFdbStatus": 3}, index=dec(MAC_SRV)
        ),
        rec(
            SW,
            "sw-a",
            "snmp_arp",
            {
                "ipNetToMediaPhysAddress": MAC_SRV,
                "ipNetToMediaNetAddress": SRV,
                "ipNetToMediaType": 3,
            },
            index=f"1.{SRV}",
        ),
        ping(SRV, "srv-01", NOW),
    ]
    links = links_from(live_snmp.build(lines, now=NOW))
    assert [(x.a.port, x.b.device) for x in links] == [("Gi1/0/2", "srv-01")]


def test_aged_out_entries_are_dropped():
    old = NOW - 3600
    lines = [
        rec(SW, "sw-a", "snmp_system", {"sysUpTime": 1}),
        iface(SW, "sw-a", "2", "Gi1/0/2", 0, 0, NOW),
        rec(SW, "sw-a", "snmp_bridge_port", {"dot1dBasePortIfIndex": 2}, index="2"),
        qfdb(SW, "sw-a", MAC_SRV, 2, t=old),  # gone from the table since
        qfdb(SW, "sw-a", MAC_ESX, 2),
    ]
    (sw,) = live_snmp.build(lines, now=NOW)
    assert sw.fdb == [(MAC_ESX, "2")]


def test_the_slow_tables_keep_only_the_newest_line_of_each_row():
    import json as _json

    from app.core import live_snmp

    def row(t, index, ip="10.0.0.1", m="snmp_arp"):
        return _json.dumps(
            {
                "collector_id": "c1",
                "source_ip": ip,
                "measurement": m,
                "polled_at": t,
                "tags": {"index": index},
                "fields": {},
            }
        )

    lines = [row(1000, "1"), row(2000, "1"), row(1500, "2"), "not json", row(900, "1", "10.0.0.2")]
    kept = sorted(live_snmp._newest_per_row(lines))
    assert kept == sorted([row(2000, "1"), row(1500, "2"), row(900, "1", "10.0.0.2")])
