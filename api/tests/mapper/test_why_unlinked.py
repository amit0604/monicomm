"""Mapper: matching neighbors by chassis MAC, and why each device has no link."""

from app.core.live_snmp import LiveDevice, Neighbor, Port
from app.modules.dashboard.models import Device
from app.modules.mapper import live, service
from app.modules.mapper.models import LinkEnd, LinkRecord


def port(index: str, name: str) -> Port:
    return Port(index, name, None, True, True, 1000, 0, 0, None, None)


def dev(ip: str, name: str | None, **kw) -> LiveDevice:
    return LiveDevice(ip=ip, name=name, up=kw.pop("up", True), last_poll_at=None, **kw)


def lldp(local: str, chassis: str = "", sys_name: str = "", port_id: str = "") -> Neighbor:
    return Neighbor(local, chassis, port_id, "", sys_name)


CORE_MAC = "00:aa:bb:cc:dd:01"


def test_an_lldp_neighbor_without_a_name_is_matched_by_its_chassis_mac_through_arp():
    core = dev("10.0.0.1", "core", ports=[port("1", "Te1/1")], arp={"10.0.0.1": CORE_MAC})
    access = dev(
        "10.0.0.2",
        "access-1",
        ports=[port("49", "Gi1/0/49")],
        # LLDP reports the chassis MAC in another format and no system name
        neighbors=[lldp("49", chassis="00-AA-BB-CC-DD-01", port_id="Te1/1")],
    )
    links = live.links_from([core, access])
    assert [(x.a.device, x.a.port, x.b.device, x.b.port) for x in links] == [
        ("access-1", "Gi1/0/49", "core", "Te1/1")
    ]


def test_a_mac_many_ips_answer_for_matches_none_and_shared_names_match_neither():
    fw_mac = "00:00:5e:00:01:01"  # a firewall answering ARP for both devices
    a = dev("10.0.0.1", "sw", arp={"10.0.0.1": fw_mac, "10.0.0.3": fw_mac})
    b = dev("10.0.0.3", "SW.lab.local")
    index = live.Index([a, b])
    assert index.find(lldp("1", chassis=fw_mac)) is None
    assert index.find(lldp("1", sys_name="sw")) is None  # "sw" is both of them
    assert index.duplicates == {"sw"}
    assert index.find(lldp("1", chassis="10.0.0.3")) is b  # an address still matches


def reasons(devices, links=None, ips=None):
    links = links if links is not None else live.links_from(devices)
    ips = ips or {d.ip for d in devices}
    return {
        ip: e.model_dump(exclude_defaults=True)
        for ip, e in live.explain(devices, links, ips).items()
    }


def fdb_switch(ip, name, fdb, neighbors=(), ports=4):
    return dev(
        ip,
        name,
        ports=[port(str(n), f"Gi1/0/{n}") for n in range(1, ports + 1)],
        fdb=list(fdb),
        neighbors=list(neighbors),
    )


def test_each_reason_names_the_first_thing_that_stopped_a_link():
    srv_mac, esx_mac, up_mac, two_mac = (f"00:50:56:00:00:0{n}" for n in range(1, 5))
    busy = [(f"00:50:56:aa:00:{n:02x}", "3") for n in range(6)]
    sw1 = fdb_switch(
        "10.0.0.1",
        "sw-1",
        [(esx_mac, "3"), *busy, (up_mac, "1"), (two_mac, "2")],
        neighbors=[lldp("1", sys_name="mystery-sw", chassis="00:99:99:99:99:99")],
    )
    sw2 = fdb_switch("10.0.0.2", "sw-2", [(two_mac, "2")])
    rtr = dev(
        "10.0.0.254",
        "rtr",
        arp={"10.0.1.2": esx_mac, "10.0.1.3": up_mac, "10.0.1.4": two_mac, "10.0.1.5": srv_mac},
    )
    devices = [
        sw1,
        sw2,
        rtr,
        dev("10.0.0.9", "down", up=False),
        dev("10.0.0.8", None),
        dev("10.0.1.1", "no-arp"),
        dev("10.0.1.2", "esx"),
        dev("10.0.1.3", "behind-uplink"),
        dev("10.0.1.4", "two-switches"),
        dev("10.0.1.5", "unlearned"),
    ]
    found = reasons(devices, ips={d.ip for d in devices} | {"10.9.9.9"})
    assert found["10.9.9.9"] == {"reason": "not_polled"}
    assert found["10.0.0.9"] == {"reason": "no_snmp_answer"}
    assert found["10.0.0.8"] == {"reason": "no_name"}
    assert found["10.0.0.1"] == {
        "reason": "neighbors_unmatched",
        "neighbors": ["mystery-sw (00:99:99:99:99:99)"],
    }
    assert found["10.0.0.2"] == {"reason": "no_neighbors"}
    assert found["10.0.1.1"] == {"reason": "not_in_arp"}
    assert found["10.0.1.2"] == {
        "reason": "busy_port",
        "switch": "sw-1",
        "port": "Gi1/0/3",
        "macs": 7,
    }
    assert found["10.0.1.3"] == {"reason": "uplink_only", "switch": "sw-1", "port": "Gi1/0/1"}
    assert found["10.0.1.4"] == {"reason": "many_switches", "switches": ["sw-1", "sw-2"]}
    assert found["10.0.1.5"] == {"reason": "mac_not_learned"}


def test_duplicate_names_and_links_to_unknown_devices_are_explained():
    a, b = dev("10.0.0.1", "Switch"), dev("10.0.0.2", "switch")
    c = dev("10.0.0.3", "edge")
    link = LinkRecord(
        a=LinkEnd(device="edge", port="1"), b=LinkEnd(device="ap-7", port="?"), medium="copper"
    )
    found = reasons([a, b, c], links=[link])
    assert found["10.0.0.1"] == found["10.0.0.2"] == {"reason": "duplicate_name"}
    assert found["10.0.0.3"] == {"reason": "other_end_unknown", "neighbors": ["ap-7"]}


def inventory_device(id_, name, ip) -> Device:
    return Device(
        id=id_,
        name=name,
        ip=ip,
        vendor=None,
        model=None,
        type="switch",
        status="online",
        os_version=None,
        serial=None,
        site=None,
        last_poll_at=None,
    )


class Inventory:
    source = "live"

    def __init__(self, devices):
        self._devices = devices

    def devices(self):
        return self._devices

    def device(self, _id):
        return None


class Links:
    source = "live"

    def __init__(self, records, live_devices):
        self.records, self.live_devices = records, live_devices

    def links(self):
        return self.records

    def explain(self, links, ips):
        return live.explain(self.live_devices, links, ips)


def test_topology_matches_names_loosely_and_lists_what_is_left_out():
    inv = Inventory(
        [
            inventory_device("1", "core.lab.local", "10.0.0.1"),
            inventory_device("2", "access-1", "10.0.0.2"),
            inventory_device("3", "lonely", "10.0.0.3"),
        ]
    )
    records = [
        # LLDP named the core "CORE" and the other end by its IP
        LinkRecord(
            a=LinkEnd(device="CORE", port="1"),
            b=LinkEnd(device="10.0.0.2", port="2"),
            medium="copper",
        ),
        LinkRecord(
            a=LinkEnd(device="access-1", port="3"),
            b=LinkEnd(device="phone-12", port="?"),
            medium="copper",
            protocol="cdp",
            learned_from="access-1",
        ),
    ]
    live_devices = [dev("10.0.0.3", "lonely", fdb=[("00:00:00:00:00:01", "1")])]
    topo = service.topology(inv, Links(records, live_devices), 0.8)
    assert len(topo.links) == 1 and {topo.links[0].a.device_id, topo.links[0].b.device_id} == {
        "1",
        "2",
    }
    assert topo.unresolved_links == 1
    left = topo.unresolved[0]
    assert (left.b.device, left.protocol, left.learned_from) == ("phone-12", "cdp", "access-1")
    assert [(u.name, u.reason) for u in topo.unlinked] == [("lonely", "no_neighbors")]


def test_a_source_that_cant_explain_says_no_data():
    inv = Inventory([inventory_device("1", "a", "10.0.0.1")])

    class Plain:
        source = "demo"

        def links(self):
            return []

    topo = service.topology(inv, Plain(), 0.8)
    assert [(u.name, u.reason) for u in topo.unlinked] == [("a", "no_data")]
