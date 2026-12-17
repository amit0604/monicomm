"""Mapper: each device's own MACs and IPs, and the addresses LLDP neighbors announce."""

from app.core import live_snmp
from app.modules.mapper import live
from tests.test_live_source import NOW, rec

SW1, SW2 = "10.0.0.1", "10.0.0.2"


def system(ip, name, **identity):
    return [
        rec(ip, name, "snmp_system", {"sysUpTime": 1}),
        rec(ip, name, "snmp_identity", {"sysDescr": "x", **identity}),
    ]


def test_the_reader_keeps_own_macs_own_ips_and_announced_addresses():
    lines = [
        *system(
            SW1, "sw-1", lldpLocChassisId="00-11-22-33-44-55", dot1dBaseBridgeAddress="001122334400"
        ),
        rec(SW1, "sw-1", "snmp_ip_addr", {"ipAdEntIfIndex": 5}, index="10.0.0.1"),
        rec(SW1, "sw-1", "snmp_ip_addr", {"ipAdEntIfIndex": 9}, index="172.16.0.1"),
        rec(SW1, "sw-1", "snmp_ip_addr", {"ipAdEntIfIndex": 1}, index="127.0.0.1"),  # loopback: no
        rec(SW1, "sw-1", "snmp_lldp_neighbor", {"lldpRemPortId": "Gi0/1"}, index="0.3.7"),
        # IPv4 management address for the neighbor on LLDP port 3, remote index 7
        rec(
            SW1,
            "sw-1",
            "snmp_lldp_mgmt",
            {"lldpRemManAddrIfSubtype": 2},
            index="0.3.7.1.4.172.16.9.2",
        ),
        # an IPv6 one (subtype 2, length 16) is left out
        rec(
            SW1,
            "sw-1",
            "snmp_lldp_mgmt",
            {"lldpRemManAddrIfSubtype": 2},
            index="0.3.7.2.16." + ".".join(["0"] * 15) + ".1",
        ),
    ]
    (sw,) = live_snmp.build(lines, now=NOW)
    assert sw.own_macs == {"00:11:22:33:44:55", "00:11:22:33:44:00"}
    assert sw.own_ips == {"10.0.0.1", "172.16.0.1"}
    assert sw.neighbors[0].addresses == ["172.16.9.2"]


def dev(ip, name, **kw):
    return live_snmp.LiveDevice(ip=ip, name=name, up=True, last_poll_at=None, **kw)


def lldp(local, chassis="", sys_name="", port_id="", addresses=()):
    return live_snmp.Neighbor(local, chassis, port_id, "", sys_name, addresses=list(addresses))


def test_neighbors_match_by_announced_address_own_ip_and_own_mac():
    sw2 = dev(SW2, "sw-2", own_ips={SW2, "172.16.9.2"}, own_macs={"00:aa:00:00:00:02"})
    index = live.Index([dev(SW1, "sw-1"), sw2])
    assert index.find(lldp("1", addresses=["172.16.9.2"])) is sw2  # announced, an interface IP
    assert index.find(lldp("1", chassis="172.16.9.2")) is sw2  # CDP address = an interface IP
    assert index.find(lldp("1", chassis="00aa.0000.0002")) is sw2  # its own chassis MAC
    assert index.find(lldp("1", chassis="00:aa:00:00:00:99")) is None


def test_an_address_two_devices_have_matches_neither_but_a_polled_ip_stays_its_own():
    vip = "10.0.0.100"  # a VRRP address both routers list
    a = dev(SW1, "r-a", own_ips={SW1, vip, SW2})  # r-a also lists r-b's polled IP
    b = dev(SW2, "r-b", own_ips={SW2, vip})
    index = live.Index([a, b])
    assert index.find(lldp("1", addresses=[vip])) is None
    assert index.find(lldp("1", addresses=[SW2])) is b


def test_an_lldp_link_is_drawn_from_the_announced_address_alone():
    sw1 = dev(
        SW1,
        "sw-1",
        ports=[live_snmp.Port("3", "Gi1/0/3", None, True, True, 1000, 0, 0, None, None)],
    )
    sw1.neighbors = [
        lldp("3", chassis="local-chassis-name", port_id="Gi0/1", addresses=["172.16.9.2"])
    ]
    sw2 = dev(SW2, "sw-2", own_ips={SW2, "172.16.9.2"})
    links = live.links_from([sw1, sw2])
    assert [(x.a.device, x.a.port, x.b.device) for x in links] == [("sw-1", "Gi1/0/3", "sw-2")]
