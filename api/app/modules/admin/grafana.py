"""Admin page API for the site's Grafana (Data sources > Grafana). Signed-in admins only.

GET    /api/v1/admin/grafana       the connection (no token: `has_token` only)
PUT    /api/v1/admin/grafana       save it (an empty token keeps the stored one)
DELETE /api/v1/admin/grafana       forget it, token included
POST   /api/v1/admin/grafana/test  Test connection: Grafana's version and the dashboards the token
                                   sees. Saves nothing.

Monicomm only reads Grafana (GET), with a Viewer service account token.
"""

import logging

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field, SecretStr

from app.core import grafana, secret_box
from app.core.config import get_settings
from app.modules.admin.mcp import _seal
from app.modules.admin.router import AdminDep
from app.modules.admin.sources import _changed, _load

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/admin/grafana", tags=["admin"])


class ConnectionIn(BaseModel):
    url: str = Field(min_length=1, max_length=300)
    embed_url: str = Field(default="", max_length=300)
    token: SecretStr | None = None  # None or empty = keep the stored one
    verify_tls: bool = True
    embed: bool = True
    ai: bool = True  # ChatIA may read Grafana data


class TestIn(ConnectionIn):
    pass


def _view(c: grafana.Connection | None) -> dict:
    if c is None:
        return {"configured": False, "secret_key": secret_box.available()}
    return c.model_dump(mode="json", exclude={"token"}) | {
        "configured": True,
        "has_token": bool(c.token),
        "secret_key": secret_box.available(),
    }


def _urls(body: ConnectionIn) -> tuple[str, str]:
    try:
        url = grafana.check(body.url)
        embed = grafana.check(body.embed_url) if body.embed_url.strip() else ""
    except grafana.GrafanaError as e:
        raise HTTPException(400, e.code) from None
    return url, embed


@router.get("")
def read(_admin: AdminDep) -> dict:
    items = _load(grafana.connection)
    return _view(items[0] if items else None)


@router.put("")
def save(body: ConnectionIn, admin: AdminDep) -> dict:
    url, embed = _urls(body)

    def put(items: list[grafana.Connection]) -> grafana.Connection:
        old = items[0] if items else None
        token = _seal(body.token, old.token if old else "")
        new = grafana.Connection(
            url=url,
            embed_url=embed,
            token=token,
            verify_tls=body.verify_tls,
            embed=body.embed,
            ai=body.ai,
        )
        items[:] = [new]
        return new

    saved = _changed(grafana.connection, put)
    log.info("admin: %s saved the Grafana connection", admin.name)
    return _view(saved)


@router.delete("", status_code=204)
def forget(admin: AdminDep) -> Response:
    _changed(grafana.connection, lambda items: items.clear())
    log.info("admin: %s removed the Grafana connection", admin.name)
    return Response(status_code=204)


@router.post("/test")
async def test(body: TestIn, _admin: AdminDep) -> dict:
    url, embed = _urls(body)
    token = body.token.get_secret_value() if body.token else ""
    if not token:
        saved = _load(grafana.connection)
        token = (secret_box.unseal(saved[0].token) if saved else None) or ""
    conn = grafana.Connection(url=url, embed_url=embed, verify_tls=body.verify_tls)
    try:
        found = await grafana.test(conn, token or None)
        if body.embed:
            found["embedding"] = await grafana.embedding(conn, get_settings().grafana_frame_src)
            found["origin"] = grafana.origin(conn.browser_url)
    except grafana.GrafanaError as e:
        return {"ok": False, "error": e.code} | ({"location": e.location} if e.location else {})
    return {"ok": True, **found}
