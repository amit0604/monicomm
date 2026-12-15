"""Grafana import for team dashboards, mounted at /api/v1/dashboards/grafana (PROJECT.md 2.2).

GET  ""        what the browser needs to embed Grafana panels: {connected, embed_url}
GET  /search   the connected Grafana's dashboards (technicians and admins), each with the
               Monicomm dashboards already imported from it
POST /import   {dashboard} (a JSON file exported from Grafana) or {uid} (from the connection),
               optionally {replace: <id>} to update an earlier import or {new: true} to import it
               again as another dashboard. 409 {code: already_imported, id, title} otherwise.

Mounted before the dashboards router, so "grafana" is never read as a dashboard id.
"""

import logging
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from app.core import grafana as client
from app.core.config import get_settings
from app.core.store import StoreDamaged

from . import grafana, store
from .models import Dashboard, DashboardUpdate, Skipped
from .router import ActorDep, _devices, connection

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/dashboards/grafana", tags=["dashboards"])


def _connection() -> client.Connection | None:
    try:
        return client.current()
    except StoreDamaged:
        return None


@router.get("")
async def status(_me: ActorDep) -> dict:
    """embed_blocked says why panels from Grafana won't show (then embed_url is null), so the
    page explains it instead of the browser's "refused to connect"."""
    conn = await run_in_threadpool(_connection)
    if conn is None or not conn.embed:
        return {"connected": conn is not None, "embed_url": None, "grafana_url": None}
    blocked = await client.embedding(conn, get_settings().grafana_frame_src)
    return {
        "connected": True,
        "embed_url": None if blocked else conn.browser_url,
        "grafana_url": conn.browser_url,
        "embed_blocked": blocked,
        "origin": client.origin(conn.browser_url),
    }


def _creator(me: store.Actor) -> None:
    if not me.can_create:
        raise HTTPException(403, "viewers can't import dashboards")


def _grafana_error(e: client.GrafanaError) -> HTTPException:
    return HTTPException(502, {"code": e.code} | ({"location": e.location} if e.location else {}))


@router.get("/search")
async def search(me: ActorDep, q: Annotated[str, Query(max_length=200)] = "") -> dict:
    _creator(me)
    conn = _connection()
    if conn is None:
        raise HTTPException(404, "not_configured")
    try:
        found = await client.search(conn, q.strip())
    except client.GrafanaError as e:
        raise _grafana_error(e) from None

    def imported() -> dict[str, list[dict]]:
        with connection() as db:
            by_uid: dict[str, list[dict]] = {}
            for s in store.list_for(db, me):
                if s.grafana_uid:
                    by_uid.setdefault(s.grafana_uid, []).append({"id": s.id, "title": s.title})
            return by_uid

    by_uid = await run_in_threadpool(imported)
    return {"items": [i | {"imported": by_uid.get(i["uid"], [])} for i in found]}


class ImportIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dashboard: dict[str, Any] | None = None  # a Grafana JSON file
    # from the connection; Grafana uids are letters, digits, - and _ (never a path)
    uid: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,64}$")
    replace: str | None = Field(default=None, max_length=36)  # update this earlier import
    new: bool = False  # import again as another dashboard


class ImportResult(BaseModel):
    dashboard: Dashboard
    native: int
    embedded: int
    skipped: list[Skipped]
    missing_devices: list[str]
    updated: bool


@router.post("/import")
async def import_dashboard(body: ImportIn, me: ActorDep) -> ImportResult:
    _creator(me)
    if (body.dashboard is None) == (body.uid is None):
        raise HTTPException(422, "send either a dashboard or a uid")
    raw: Any = body.dashboard
    if body.uid is not None:
        conn = _connection()
        if conn is None:
            raise HTTPException(404, "not_configured")
        try:
            raw = await client.dashboard(conn, body.uid)
        except client.GrafanaError as e:
            raise _grafana_error(e) from None

    def run() -> ImportResult:
        try:
            converted = grafana.convert(raw, _devices())
        except grafana.NotGrafana as e:
            raise HTTPException(422, {"code": str(e)}) from None
        new = converted.dashboard
        uid = new.spec.grafana.uid if new.spec.grafana else ""
        with connection() as db:
            if body.replace:
                old = store.get(db, me, body.replace)
                if old.grafana_uid and uid and old.grafana_uid != uid:
                    raise HTTPException(409, {"code": "different_dashboard"})
                update = DashboardUpdate(
                    title=new.title,
                    description=new.description,
                    spec=new.spec,
                    version=old.version,
                    sharing=None,
                )
                saved = store.update(db, me, body.replace, update)
            else:
                if uid and not body.new:
                    earlier = [s for s in store.list_for(db, me) if s.grafana_uid == uid]
                    if earlier:
                        first = next((s for s in earlier if s.can_edit), earlier[0])
                        raise HTTPException(
                            409,
                            {
                                "code": "already_imported",
                                "id": first.id,
                                "title": first.title,
                                "can_edit": first.can_edit,
                            },
                        )
                saved = store.create(db, me, new)
        report = converted.report
        log.info(
            "dashboards: %s imported Grafana dashboard %s (%d native, %d embedded, %d skipped)",
            me.name,
            uid or "(no uid)",
            report.native,
            report.embedded,
            len(report.skipped),
        )
        return ImportResult(
            dashboard=saved,
            native=report.native,
            embedded=report.embedded,
            skipped=report.skipped,
            missing_devices=report.missing_devices,
            updated=bool(body.replace),
        )

    return await run_in_threadpool(run)
