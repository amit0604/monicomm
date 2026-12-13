"""Demo content for the README screenshots; runs inside the api container (scripts/e2e.sh).

Feeds invented syslog lines through the real incident correlator and saves the incidents, then writes an
invented packet capture to stdout.
"""

import random
import socket
import sys
from datetime import UTC, datetime, timedelta

import dpkt

from app.core.config import get_settings
from app.modules.investigator.correlate import Correlator
from app.modules.investigator.events import parse_event
from app.modules.investigator.store import IncidentStore

NOW = datetime.now(UTC)
DIST, CORE, EDGE = (
    ("10.20.0.11", "DEMO-dist-sw-01"),
    ("10.20.0.1", "DEMO-core-sw-01"),
    ("10.20.0.254", "DEMO-edge-rtr-02"),
)
SYSLOG = [  # (seconds ago, device, message)
    (1500, EDGE, "%ENVMON-2-TEMP: Temperature sensor 1 exceeded critical threshold"),
    (265, DIST, "%SYS-5-CONFIG_I: Configured from console by netadmin on vty0 (10.20.9.5)"),
    (240, DIST, "%LINK-3-UPDOWN: Interface GigabitEthernet1/0/24, changed state to down"),
    (
        236,
        DIST,
        "%OSPF-5-ADJCHG: Process 1, Nbr 10.20.0.1 on GigabitEthernet1/0/24 from FULL to DOWN, "
        "Neighbor Down: Interface down or detached",
    ),
    (231, CORE, "%BGP-5-ADJCHANGE: neighbor 10.20.0.11 Down BFD adjacency down"),
]
LINKS = [  # LLDP neighbors (device, port, ifIndex, neighbor, its port): how the correlator knows who connects
    (DIST, "GigabitEthernet1/0/24", 24, CORE, "GigabitEthernet1/0/1"),
    (CORE, "GigabitEthernet1/0/1", 1, DIST, "GigabitEthernet1/0/24"),
    (DIST, "GigabitEthernet1/0/23", 23, EDGE, "GigabitEthernet0/1"),
    (EDGE, "GigabitEthernet0/2", 2, CORE, "GigabitEthernet1/0/2"),
]


def incidents() -> None:
    settings = get_settings()
    store = IncidentStore(settings.investigator_data_dir)
    correlator = Correlator(window_s=settings.investigator_window_s)
    for (ip, name), port, index, (_, neighbor), far_port in LINKS:
        base = {"source_ip": ip, "polled_at": NOW.timestamp() * 1000}
        tags = {"source": ip, "sysName": name}
        correlator.topology.update(
            base
            | {
                "measurement": "snmp_interface",
                "tags": tags | {"index": str(index), "ifName": port},
                "fields": {"ifHighSpeed": 1000},
            }
        )
        correlator.topology.update(
            base
            | {
                "measurement": "snmp_lldp_neighbor",
                "tags": tags | {"index": f"0.{index}.1"},
                "fields": {"lldpRemSysName": neighbor, "lldpRemPortId": far_port},
            }
        )
    out = []
    for ago, (ip, name), message in SYSLOG:
        event = parse_event(
            {
                "kind": "syslog",
                "source_ip": ip,
                "received_at": (NOW - timedelta(seconds=ago)).isoformat(),
                "raw": message,
                "syslog": {"hostname": name, "message": message, "severity": "err"},
            }
        )
        out += correlator.feed(event)
    for incident in out + correlator.flush(NOW):
        store.save(incident)


def frame(src: str, dst: str, l4, proto: int) -> bytes:
    ip = dpkt.ip.IP(src=socket.inet_aton(src), dst=socket.inet_aton(dst), p=proto, data=l4)
    ip.len = len(ip)
    return bytes(dpkt.ethernet.Ethernet(type=dpkt.ethernet.ETH_TYPE_IP, data=ip))


def capture() -> None:
    rnd = random.Random(1)
    start = NOW.timestamp() - 600
    packets: list[tuple[float, bytes]] = []
    SYN, ACK, PSH, RST = 2, 16, 8, 4

    def tcp(ts, src, dst, sport, dport, flags, seq=0, ack=0, data=b""):
        seg = dpkt.tcp.TCP(sport=sport, dport=dport, flags=flags, seq=seq, ack=ack, data=data)
        packets.append((ts, frame(src, dst, seg, dpkt.ip.IP_PROTO_TCP)))

    clients = [f"10.20.30.{n}" for n in range(11, 19)]
    servers = [("10.20.1.10", 443), ("10.20.1.20", 80), ("10.20.1.30", 445), ("203.0.113.8", 443)]
    for client in clients:
        for server, port in rnd.sample(servers, 2):
            t, sport = start + rnd.uniform(0, 90), rnd.randrange(40000, 60000)
            slow = 0.35 if server == "10.20.1.20" else 0.004
            tcp(t, client, server, sport, port, SYN, 100)
            tcp(t + slow, server, client, port, sport, SYN | ACK, 500, 101)
            tcp(t + slow + 0.001, client, server, sport, port, ACK, 101, 501)
            seq = 501
            for i in range(rnd.randrange(6, 40)):
                data = bytes(rnd.randrange(200, 1200))
                tcp(t + 0.5 + i * 0.4, server, client, port, sport, PSH | ACK, seq, 101, data)
                seq += len(data)
            if rnd.random() < 0.3:
                tcp(t + 17, server, client, port, sport, RST, seq)
        query = dpkt.dns.DNS(
            id=1, qd=[dpkt.dns.DNS.Q(name="files.demo.internal", type=dpkt.dns.DNS_A)]
        )
        udp = dpkt.udp.UDP(sport=5353, dport=53, data=bytes(query))
        udp.ulen = len(udp)
        packets.append(
            (start + rnd.uniform(0, 90), frame(client, "10.20.1.53", udp, dpkt.ip.IP_PROTO_UDP))
        )
    for port in range(20, 80):  # one host tries many ports
        tcp(start + 40 + port * 0.05, "10.20.30.66", "10.20.1.30", 51000 + port, port, SYN, 1)

    writer = dpkt.pcap.Writer(sys.stdout.buffer)
    for ts, data in sorted(packets):
        writer.writepkt(data, ts=ts)
    sys.stdout.buffer.flush()


incidents()
capture()
