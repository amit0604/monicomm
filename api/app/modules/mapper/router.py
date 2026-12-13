"""Mapper REST API, mounted at /api/v1/mapper. Read-only toward devices: the only writes are to
the Mapper's own link memory (acknowledge or remove a link no table reports any more)."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app.core import auth
from app.core.config import get_settings
from app.modules.dashboard.router import SourceDep
from app.modules.mapper import memory, service
from app.modules.mapper.models import LinkSource, Topology


def links_or_503() -> LinkSource:
    try:
        return service.get_link_source()
    except service.NoLinkSource:
        raise HTTPException(503, "no_data_source") from None


router = APIRouter(prefix="/api/v1/mapper", tags=["mapper"])
LinksDep = Annotated[LinkSource, Depends(links_or_503)]


@router.get("/topology")
def topology(inventory: SourceDep, links: LinksDep) -> Topology:
    return service.topology(inventory, links, get_settings().link_util_warn)


def editor(request: Request) -> None:
    """Technicians and admins; viewers only look."""
    if not auth.check_settings(get_settings()):
        return  # login off (dev / demo)
    user = auth.session_user(request)
    if user is None:
        raise HTTPException(401, "unauthenticated")
    if user.role == "viewer":
        raise HTTPException(403, "viewers can't change the map")


class LinkKey(BaseModel):
    key: str = Field(min_length=1, max_length=600)


@router.post("/links/acknowledge", status_code=204, dependencies=[Depends(editor)])
def acknowledge(body: LinkKey) -> None:
    """Keep a link no table reports now, and stop flagging it (until it's seen and lost again)."""
    try:
        memory.acknowledge(body.key)
    except memory.NotFound:
        raise HTTPException(404, "link_not_found") from None


@router.post("/links/remove", status_code=204, dependencies=[Depends(editor)])
def remove(body: LinkKey, links: LinksDep) -> None:
    """Forget a link no table reports now. One still reported can't be removed."""
    seen = {memory.key_of(r) for r in links.links()}
    try:
        memory.forget(body.key, seen)
    except memory.StillSeen:
        raise HTTPException(409, "link_still_seen") from None
    except memory.NotFound:
        raise HTTPException(404, "link_not_found") from None
