"""Admin page API for data sources: collectors and devices to poll. Signed-in admins only.

/api/v1/admin/collectors   the syslog / SNMP collector VMs (with health from the ingest files)
/api/v1/admin/devices      the devices the SNMP collectors poll
/api/v1/collectors/targets the SNMP collector pulls its device list here, with its own token

Collector tokens are never returned (shown once). Monicomm holds no device credentials.
"""

import csv
import io
import logging
from datetime import UTC, datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Header, HTTPException
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from app.core import ingest_status, inventory
from app.core.config import get_settings
from app.core.store import StoreDamaged
from app.modules.admin.router import AdminDep

log = logging.getLogger(__name__)
Health = Literal["ok", "warning", "critical", "never"]


def _health(last: datetime | None) -> Health:
    if last is None:
        return "never"
    age = datetime.now(UTC) - last
    if age < timedelta(minutes=5):
        return "ok"
    return "warning" if age < timedelta(hours=1) else "critical"


def _status() -> ingest_status.Status | None:
    ingest = get_settings().investigator_ingest_dir
    return ingest_status.snapshot(ingest) if ingest else None


def _changed(store, fn):
    try:
        return store.change(fn)
    except StoreDamaged:
        raise HTTPException(500, "damaged") from None
    except OSError as e:
        log.error("admin: can't save %s: %s", store.filename, type(e).__name__)
        raise HTTPException(500, "save_failed") from None


def _load(store):
    try:
        return store.load()
    except StoreDamaged:
        raise HTTPException(500, "damaged") from None


# Collectors


class CollectorIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    kind: Literal["syslog", "snmp"]
    address: str = Field(default="", max_length=200)
    notes: str = Field(default="", max_length=500)
    enabled: bool = True


class CollectorNew(CollectorIn):
    id: str = Field(pattern=inventory.SLUG)


def _collector_view(c: inventory.Collector, status: ingest_status.Status | None) -> dict:
    seen = status.collectors.get(c.id) if status else None
    return c.model_dump(mode="json", exclude={"token_hash"}) | {
        "has_token": bool(c.token_hash),
        "last_seen": seen.last.isoformat() if seen else None,
        "events": seen.events if seen else 0,
        "health": _health(seen.last if seen else None),
    }


router = APIRouter(prefix="/api/v1/admin", tags=["admin"])


@router.get("/collectors")
def list_collectors(_admin: AdminDep) -> dict:
    status = _status()
    registered = _load(inventory.collectors)
    known = {c.id for c in registered}
    unknown = sorted(
        (
            {"id": cid, "last_seen": s.last.isoformat(), "events": s.events}
            for cid, s in (status.collectors.items() if status else [])
            if cid not in known
        ),
        key=lambda u: u["id"],
    )
    return {
        "collectors": [_collector_view(c, status) for c in registered],
        "unknown": unknown,  # sending, but not registered: ignored once any collector is listed
        "ingest": status is not None,
        "filtering": bool(registered),
    }


@router.post("/collectors", status_code=201)
def add_collector(body: CollectorNew, admin: AdminDep) -> dict:
    token, token_hash = inventory.new_token()

    def add(items: list[inventory.Collector]) -> inventory.Collector:
        if any(c.id == body.id for c in items):
            raise HTTPException(409, "exists")
        new = inventory.Collector(**body.model_dump(), token_hash=token_hash)
        items.append(new)
        return new

    new = _changed(inventory.collectors, add)
    log.info("admin: %s added collector %s", admin.name, new.id)
    return {"collector": _collector_view(new, _status()), "token": token}


def _find(items, item_id: str):
    hit = next((i for i in items if i.id == item_id), None)
    if hit is None:
        raise HTTPException(404, "not_found")
    return hit


@router.put("/collectors/{collector_id}")
def update_collector(collector_id: str, body: CollectorIn, admin: AdminDep) -> dict:
    def update(items):
        c = _find(items, collector_id)
        for k, v in body.model_dump().items():
            setattr(c, k, v)
        return c

    c = _changed(inventory.collectors, update)
    log.info("admin: %s changed collector %s", admin.name, collector_id)
    return _collector_view(c, _status())


@router.post("/collectors/{collector_id}/token")
def new_collector_token(collector_id: str, admin: AdminDep) -> dict:
    token, token_hash = inventory.new_token()

    def rotate(items):
        _find(items, collector_id).token_hash = token_hash

    _changed(inventory.collectors, rotate)
    log.info("admin: %s made a new token for collector %s", admin.name, collector_id)
    return {"token": token}


@router.delete("/collectors/{collector_id}", status_code=204)
def delete_collector(collector_id: str, admin: AdminDep) -> None:
    def remove(items):
        items.remove(_find(items, collector_id))
        for d in _load(inventory.devices):  # a device still polled by it would be orphaned
            if d.poller == collector_id:
                raise HTTPException(409, "in_use")
        for p in _load(inventory.providers):  # nor a provider relaying through it
            if p.collector == collector_id:
                raise HTTPException(409, "in_use")

    _changed(inventory.collectors, remove)
    log.info("admin: %s removed collector %s", admin.name, collector_id)


# Devices


class DeviceIn(BaseModel):
    # no commas or quotes: the collector reads the list with a plain CSV split
    name: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9][A-Za-z0-9._ -]*$")
    ip: str = Field(min_length=2, max_length=45)
    vendor: inventory.Vendor = "other"
    role: inventory.Role = "other"
    poller: str = Field(default="", max_length=63)  # an SNMP collector id, "" = not polled
    credential_profile: str = Field(default="", max_length=80, pattern=r"^[A-Za-z0-9._-]*$")
    enabled: bool = True


def _device_view(d: inventory.Device, status: ingest_status.Status | None) -> dict:
    seen = status.devices.get(d.ip) if status else None
    return d.model_dump(mode="json") | {
        "last_seen": seen.last.isoformat() if seen else None,
        "seen": sorted(seen.kinds) if seen else [],
        "health": _health(seen.last if seen else None),
    }


def _check_poller(poller: str) -> None:
    if not poller:
        return
    snmp_collectors = {c.id for c in _load(inventory.collectors) if c.kind == "snmp"}
    if poller not in snmp_collectors:
        raise HTTPException(422, "unknown_poller")


@router.get("/devices")
def list_devices(_admin: AdminDep) -> dict:
    status = _status()
    return {"devices": [_device_view(d, status) for d in _load(inventory.devices)]}


@router.post("/devices", status_code=201)
def add_device(body: DeviceIn, admin: AdminDep) -> dict:
    _check_poller(body.poller)

    def add(items):
        new = inventory.Device(**body.model_dump())
        if any(d.ip == new.ip for d in items):
            raise HTTPException(409, "exists")
        items.append(new)
        return new

    try:
        new = _changed(inventory.devices, add)
    except ValueError:
        raise HTTPException(422, "invalid_ip") from None
    log.info("admin: %s added device %s", admin.name, new.ip)
    return _device_view(new, _status())


@router.put("/devices/{device_id}")
def update_device(device_id: str, body: DeviceIn, admin: AdminDep) -> dict:
    _check_poller(body.poller)

    def update(items):
        d = _find(items, device_id)
        changed = inventory.Device(id=d.id, **body.model_dump())
        if any(o.ip == changed.ip and o.id != d.id for o in items):
            raise HTTPException(409, "exists")
        items[items.index(d)] = changed
        return changed

    try:
        d = _changed(inventory.devices, update)
    except ValueError:
        raise HTTPException(422, "invalid_ip") from None
    log.info("admin: %s changed device %s", admin.name, d.ip)
    return _device_view(d, _status())


@router.delete("/devices/{device_id}", status_code=204)
def delete_device(device_id: str, admin: AdminDep) -> None:
    _changed(inventory.devices, lambda items: items.remove(_find(items, device_id)))
    log.info("admin: %s removed device %s", admin.name, device_id)


# The SNMP collector pulls its device list (same columns as its inventory/devices.csv)

collector_router = APIRouter(prefix="/api/v1/collectors", tags=["collectors"])


@collector_router.get("/targets", response_class=PlainTextResponse)
def targets(authorization: str = Header("")) -> str:
    scheme, _, token = authorization.partition(" ")
    collector = inventory.collector_for_token(token if scheme.lower() == "bearer" else "")
    if collector is None:
        raise HTTPException(401, "unauthenticated")
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(["name", "ip", "vendor", "role", "credential_profile"])
    for d in _load(inventory.devices):
        if d.enabled and d.poller == collector.id:
            writer.writerow([d.name, d.ip, d.vendor, d.role, d.credential_profile])
    return out.getvalue()
