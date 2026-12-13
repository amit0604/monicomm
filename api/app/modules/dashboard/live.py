"""Live Dashboard data from the collectors' SNMP files, and the dev-only demo + live mix."""

import re
from datetime import UTC, datetime

from app.core import inventory, live_snmp
from app.core.config import get_settings
from app.modules.dashboard.models import (
    Alert,
    DataSource,
    Device,
    DeviceDetails,
    DeviceStatus,
    DeviceType,
    Event,
    Interface,
    Metrics,
    ProviderProblem,
    Source,
)

VENDORS = {".1.3.6.1.4.1.9.": "Cisco", ".1.3.6.1.4.1.2636.": "Juniper"}
FIREWALL = re.compile(r"\b(srx\d*|asa\d*|firewall|firepower)\b", re.I)
SWITCH = re.compile(
    r"\b(switch|c2960\w*|c3[0-9]{3}\w*|c9[0-9]{3}\w*|ws-c\w*|ex[0-9]{4}\w*|qfx\w*|nexus)", re.I
)
ROUTER = re.compile(r"\b(router|isr\w*|asr\w*|csr\w*|mx[0-9]+\w*|c8[0-9]{3}\w*)", re.I)
VM = re.compile(
    r"(vmware virtual|virtual machine|\bkvm\b|\bqemu\b|hyper-v virtual|virtualbox)", re.I
)
SERVER = re.compile(
    r"(\bwindows\b|\blinux\b|\besxi\b|\bproliant\b|\bpoweredge\b|ubuntu|red hat)", re.I
)
# A role an admin set on the device (Admin > Devices) wins over a guess from SNMP.
ROLE_TYPES = {"router", "switch", "firewall", "server", "vm", "access_point"}


def device_id(ip: str) -> str:
    return f"live-{ip}"


def vendor(d: live_snmp.LiveDevice) -> str | None:
    for prefix, name in VENDORS.items():
        if (d.object_id or "").startswith(prefix):
            return name
    text = (d.descr or "").lower()
    if "cisco" in text:
        return "Cisco"
    if "juniper" in text or "junos" in text:
        return "Juniper"
    return None


def model(d: live_snmp.LiveDevice) -> str | None:
    if d.model:
        return d.model
    descr = d.descr or ""
    if m := re.search(r"Software, (\S+) Software", descr):  # Cisco IOS: "..., C2960X Software (..."
        return m.group(1)
    if m := re.search(r"Juniper Networks, Inc\. (\S+)", descr):
        return m.group(1).upper()
    return None


def os_version(d: live_snmp.LiveDevice) -> str | None:
    descr = d.descr or ""
    if m := re.search(r"JUNOS ([^\s,\[]+)", descr, re.I):
        return f"Junos {m.group(1)}"
    if m := re.search(r"Version ([^\s,\[]+)", descr):
        xe = "IOS-XE" if re.search(r"IOS[- ]XE", descr) else "IOS"
        return f"{xe} {m.group(1)}" if "cisco" in descr.lower() else m.group(1)
    return d.software


def device_type(d: live_snmp.LiveDevice, role: str | None = None) -> DeviceType:
    if role in ROLE_TYPES:
        return role  # type: ignore[return-value]
    text = f"{model(d) or ''} {d.descr or ''}"
    # network gear first (many run Linux), then a VM before a server (a VM's OS is a server's)
    for kind, pattern in (
        ("firewall", FIREWALL),
        ("switch", SWITCH),
        ("router", ROUTER),
        ("vm", VM),
        ("server", SERVER),
    ):
        if pattern.search(text):
            return kind  # type: ignore[return-value]
    return "unknown"


def status(d: live_snmp.LiveDevice) -> DeviceStatus:
    """SNMP answering = online, unless ping is slow (warning). With SNMP silent, a host that answers
    ping is online if it was never polled (ping-only) and a warning if SNMP stopped. Else offline.
    """
    slow = d.ping_ms is not None and d.ping_ms >= get_settings().ping_warn_ms
    if d.up or (d.reachable and not d.snmp_seen):
        return "warning" if slow else "online"
    return "warning" if d.reachable else "offline"


def roles() -> dict[str, str]:
    """IP -> the role an admin gave the device in Admin > Devices."""
    return {dev.ip: dev.role for dev in inventory.devices.load()}


def to_device(d: live_snmp.LiveDevice, role: str | None = None) -> Device:
    return Device(
        id=device_id(d.ip),
        name=d.name,
        ip=d.ip,
        vendor=vendor(d),
        model=model(d),
        type=device_type(d, role),
        status=status(d),
        os_version=os_version(d),
        serial=d.serial,
        site=d.location,
        last_poll_at=d.last_poll_at,
        reachable=d.reachable,
        ping_ms=d.ping_ms,
        ping_loss_pct=d.ping_loss_pct,
        last_ping_at=d.last_ping_at,
        down_since=d.down_since,
        sources=sources(d),
        provider_state=d.provider.state if d.provider else None,  # type: ignore[arg-type]
    )


def sources(d: live_snmp.LiveDevice) -> list:
    out = ["snmp"] if d.snmp_seen or d.last_ping_at else []
    if d.provider and d.provider.provider_type == "checkmk":
        out.append("checkmk")
    return out


def problems(d: live_snmp.LiveDevice) -> list[ProviderProblem]:
    if not d.provider or d.provider.provider_type != "checkmk":
        return []
    order = {"critical": 0, "warning": 1, "unknown": 2}
    return [
        ProviderProblem(
            source="checkmk", object=p.object, state=p.state, since=p.since, output=p.output
        )  # type: ignore[arg-type]
        for p in sorted(d.provider.problems, key=lambda p: (order.get(p.state, 3), p.object))
    ]


def to_interface(p: live_snmp.Port) -> Interface:
    return Interface(
        if_index=p.index,
        name=p.name,
        alias=p.alias,
        admin_status="up" if p.admin_up else "down",
        oper_status="up" if p.oper_up else "down",
        speed_mbps=p.speed_mbps,
        in_util_pct=p.in_util_pct,
        out_util_pct=p.out_util_pct,
        in_errors=p.in_errors,
        out_errors=p.out_errors,
    )


class LiveSource:
    source: Source = "live"

    def __init__(self, ingest_dir: str) -> None:
        self.ingest_dir = ingest_dir

    def live_devices(self) -> list[live_snmp.LiveDevice]:
        return live_snmp.snapshot(self.ingest_dir)

    def devices(self) -> list[Device]:
        role = roles()
        return [to_device(d, role.get(d.ip)) for d in self.live_devices()]

    def device(self, device_id_: str) -> DeviceDetails | None:
        for d in self.live_devices():
            if device_id(d.ip) == device_id_:
                return DeviceDetails(
                    **to_device(d, roles().get(d.ip)).model_dump(),
                    interfaces=[to_interface(p) for p in d.ports],
                    metrics=Metrics(
                        cpu_pct=d.cpu_pct,
                        memory_pct=d.memory_pct,
                        temperature_c=d.temperature_c,
                        uptime_seconds=d.uptime_seconds,
                    ),
                    provider_problems=problems(d),
                )
        return None

    def events(self) -> list[Event]:
        return []  # syslog and traps are the Investigator's for now

    def open_alerts(self) -> list[Alert]:
        devices = self.live_devices()
        provider = [
            Alert(
                id=f"live-alert-{d.ip}-{p.source}-{p.object}",
                severity="critical" if p.state == "critical" else "warning",
                code="provider_problem",
                device_id=device_id(d.ip),
                device_name=d.name,
                opened_at=p.since or (d.provider.observed_at if d.provider else datetime.now(UTC)),
                source=p.source,
                object=p.object,
                detail=p.output or None,
            )
            for d in devices
            if status(d) != "offline"  # a down host's services say nothing new
            for p in problems(d)
        ]
        return [
            Alert(
                id=f"live-alert-{d.ip}",
                severity="critical",
                code="device_unreachable",
                device_id=device_id(d.ip),
                device_name=d.name,
                opened_at=d.last_poll_at or datetime.now(UTC),
            )
            for d in devices
            if status(d) == "offline"
        ] + provider


class CombinedSource:
    """Dev demo mode with a collector attached: demo devices plus the real ones.

    Labelled "demo" so the UI keeps its DEMO banner while any fabricated data is on screen.
    Code that must not pass live data on (a cloud model) uses .demo instead.
    """

    source: Source = "demo"

    def __init__(self, demo: DataSource, live: DataSource) -> None:
        self.demo = demo
        self.live = live

    def devices(self) -> list[Device]:
        return self.demo.devices() + self.live.devices()

    def device(self, device_id_: str) -> DeviceDetails | None:
        return self.demo.device(device_id_) or self.live.device(device_id_)

    def events(self) -> list[Event]:
        return self.demo.events() + self.live.events()

    def open_alerts(self) -> list[Alert]:
        return self.demo.open_alerts() + self.live.open_alerts()
