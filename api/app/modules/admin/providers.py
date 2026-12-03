"""Admin page API for providers: third-party systems the devices already report to (Checkmk first).
Signed-in admins only. Phase 1 of plans/third-party-providers/plan.md: syslog relay.

/api/v1/admin/providers                list (with health and unmatched hosts), add, change, remove
/api/v1/admin/providers/{id}/mappings  map a host the identity rule can't match to a device
/api/v1/collectors/relays              a syslog collector pulls its trusted relays, with its token

Monicomm never connects to a provider and keeps no provider credentials: the provider sends its
devices' syslog to a collector, which trusts the original device address in a message only from the
relay addresses listed here.
"""

import logging

from fastapi import APIRouter, Header, HTTPException
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field, ValidationError

from app.core import ingest_status, inventory
from app.core.identity import Resolver
from app.modules.admin.router import AdminDep
from app.modules.admin.sources import _changed, _find, _health, _load, _status

log = logging.getLogger(__name__)
MAX_UNMATCHED_SHOWN = 100

router = APIRouter(prefix="/api/v1/admin/providers", tags=["admin"])
relay_router = APIRouter(prefix="/api/v1/collectors", tags=["collectors"])


class ProviderIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    type: inventory.ProviderType = "checkmk"
    relays: list[str] = Field(default_factory=list, max_length=inventory.MAX_RELAYS)
    collector: str = Field(default="", max_length=63)
    notes: str = Field(default="", max_length=500)
    enabled: bool = True


class MappingsIn(BaseModel):
    mappings: list[inventory.HostMapping] = Field(max_length=inventory.MAX_MAPPINGS)


def _view(p: inventory.Provider, status: ingest_status.Status | None, resolver: Resolver) -> dict:
    seen = status.providers.get(p.id) if status else None
    hosts = status.relayed_hosts.get(p.id, {}) if status else {}
    unmatched = [
        {"ip": ip, "hostname": h.hostname, "last_seen": h.last.isoformat(), "events": h.events}
        for ip, h in sorted(hosts.items(), key=lambda kv: kv[1].last, reverse=True)
        if resolver.match(ip=ip, name=h.hostname, provider_id=p.id) is None
    ]
    return p.model_dump(mode="json") | {
        "last_seen": seen.last.isoformat() if seen else None,
        "events": seen.events if seen else 0,
        "health": _health(seen.last if seen else None),
        "hosts": len(hosts),
        "unmatched": unmatched[:MAX_UNMATCHED_SHOWN],
        "unmatched_total": len(unmatched),
    }


def _resolver() -> Resolver:
    return Resolver(_load(inventory.devices), _load(inventory.providers))


def _checked(body: ProviderIn, items: list[inventory.Provider], own_id: str | None) -> dict:
    """The fields, checked: a syslog collector that exists, relays no other provider has."""
    try:
        fields = inventory.Provider(**body.model_dump()).model_dump(
            include=set(ProviderIn.model_fields)
        )
    except ValidationError:
        raise HTTPException(422, "invalid_relay") from None
    if fields["collector"]:
        syslog = {c.id for c in _load(inventory.collectors) if c.kind == "syslog"}
        if fields["collector"] not in syslog:
            raise HTTPException(422, "unknown_collector")
    taken = {r for p in items if p.id != own_id for r in p.relays}
    if taken & set(fields["relays"]):
        raise HTTPException(409, "relay_in_use")  # one relay address belongs to one provider
    return fields


@router.get("")
def list_providers(_admin: AdminDep) -> dict:
    status = _status()
    resolver = _resolver()
    return {
        "providers": [_view(p, status, resolver) for p in _load(inventory.providers)],
        "ingest": status is not None,
    }


@router.post("", status_code=201)
def add_provider(body: ProviderIn, admin: AdminDep) -> dict:
    def add(items: list[inventory.Provider]) -> inventory.Provider:
        new = inventory.Provider(**_checked(body, items, None))
        items.append(new)
        return new

    new = _changed(inventory.providers, add)
    log.info("admin: %s added provider %s (%s)", admin.name, new.id, new.type)
    return _view(new, _status(), _resolver())


@router.put("/{provider_id}")
def update_provider(provider_id: str, body: ProviderIn, admin: AdminDep) -> dict:
    def update(items: list[inventory.Provider]) -> inventory.Provider:
        p = _find(items, provider_id)
        for k, v in _checked(body, items, p.id).items():
            setattr(p, k, v)
        return p

    p = _changed(inventory.providers, update)
    log.info("admin: %s changed provider %s", admin.name, provider_id)
    return _view(p, _status(), _resolver())


@router.put("/{provider_id}/mappings")
def set_mappings(provider_id: str, body: MappingsIn, admin: AdminDep) -> dict:
    known = {d.id for d in _load(inventory.devices)}
    if any(m.device_id not in known for m in body.mappings):
        raise HTTPException(422, "unknown_device")

    def update(items: list[inventory.Provider]) -> inventory.Provider:
        p = _find(items, provider_id)
        p.mappings = list({m.host.strip().lower(): m for m in body.mappings}.values())
        return p

    p = _changed(inventory.providers, update)
    log.info("admin: %s changed the host mappings of provider %s", admin.name, provider_id)
    return _view(p, _status(), _resolver())


@router.delete("/{provider_id}", status_code=204)
def delete_provider(provider_id: str, admin: AdminDep) -> None:
    _changed(inventory.providers, lambda items: items.remove(_find(items, provider_id)))
    log.info("admin: %s removed provider %s", admin.name, provider_id)


# A syslog collector pulls the relays it may trust: one `address=provider_id` per line.
# collector/syslog-server/relay-sync.sh writes them to TRUSTED_RELAYS in the collector's .env.


@relay_router.get("/relays", response_class=PlainTextResponse)
def relays(authorization: str = Header("")) -> str:
    scheme, _, token = authorization.partition(" ")
    collector = inventory.collector_for_token(token if scheme.lower() == "bearer" else "")
    if collector is None:
        raise HTTPException(401, "unauthenticated")
    lines = [
        f"{relay}={p.id}"
        for p in _load(inventory.providers)
        if p.enabled and p.collector == collector.id
        for relay in p.relays
    ]
    return "".join(line + "\n" for line in lines)
