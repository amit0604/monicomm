"""Team dashboards API, mounted at /api/v1/dashboards (plans/team-dashboards/plan.md).

Phase 1: the catalog of what a panel can show and the read-only history query. Device filters
(ids, sites, vendors, types) are resolved to device IPs through the Dashboard's data source.
Phase 2: saved dashboards (list, open, create, save with a version check, delete, star).
Phase 3: sharing with people, AD / SSO groups and teams; the admin's teams (/api/v1/admin/teams).
"""

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Path, Request, Response
from psycopg_pool import PoolTimeout

from app import db
from app.core import auth
from app.core.config import get_settings
from app.history import demo
from app.history import query as hq
from app.history.catalog import METRICS
from app.modules.admin.router import AdminDep
from app.modules.dashboard import service
from app.modules.dashboard.models import Device

from . import store
from .models import (
    Dashboard,
    DashboardIn,
    DashboardList,
    DashboardUpdate,
    SharesIn,
    Team,
    TeamIn,
    TeamName,
)

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/dashboards", tags=["dashboards"])


@router.get("/catalog")
def catalog() -> dict:
    return {
        "metrics": [
            {
                "id": m.id,
                "label": m.label,
                "unit": m.unit,
                "instance": m.instance,
                "default_agg": m.default_agg,
                "aggs": list(m.aggs),
                "group_bys": list(m.group_bys),
                "events": m.table == "event",
            }
            for m in METRICS.values()
        ],
        "max_queries": hq.MAX_QUERIES,
        "max_series": hq.MAX_SERIES,
        "raw_days": get_settings().metrics_raw_days,
        "hourly_days": get_settings().metrics_hourly_days,
    }


def _devices() -> list[Device]:
    try:
        return service.get_source().devices()
    except service.NoDataSource:
        return []


def _demo_only() -> bool:
    s = get_settings()
    return s.demo_data and s.env == "dev" and not s.investigator_ingest_dir


def scope_resolver(devices: list[Device]):
    names = {d.ip: d.name or d.ip for d in devices}
    by_id = {d.id: d.ip for d in devices}

    def scope_for(q: hq.Query) -> hq.Scope:
        f = q.filters
        if not (f.device_ids or f.sites or f.vendors or f.types):
            return hq.Scope(ips=None, names=names)
        ips: set[str] | None = None
        if f.device_ids:
            ips = {by_id.get(i) or i.removeprefix("live-") for i in f.device_ids}
        for values, attr in ((f.sites, "site"), (f.vendors, "vendor"), (f.types, "type")):
            if values:
                wanted = {v.lower() for v in values}
                match = {d.ip for d in devices if (getattr(d, attr) or "").lower() in wanted}
                ips = match if ips is None else ips & match
        return hq.Scope(ips=frozenset(ips or ()), names=names)

    return scope_for


@router.post("/query", response_model_by_alias=True)
def run_query(req: hq.QueryRequest) -> hq.QueryResponse:
    scope_for = scope_resolver(_devices())
    if _demo_only():
        results = demo.results(req, scope_for)
        return hq.QueryResponse(source="demo", start=req.start, end=req.end, results=results)
    try:
        with db.pool().connection() as conn:
            results = hq.run(conn, req, scope_for)
    except psycopg.errors.QueryCanceled:
        raise HTTPException(504, "query_timeout") from None
    except DB_ERRORS:
        raise HTTPException(503, "history_unavailable") from None
    return hq.QueryResponse(source="live", start=req.start, end=req.end, results=results)


# --- Saved dashboards ---

DB_ERRORS = (db.Unavailable, PoolTimeout, psycopg.OperationalError, psycopg.errors.UndefinedTable)
DashboardId = Annotated[str, Path(max_length=36)]


def actor(request: Request) -> store.Actor:
    if not auth.check_settings(get_settings()):
        return store.Actor("local", "admin")  # login off: everything is open (dev / demo)
    user = auth.session_user(request)
    if user is None:
        raise HTTPException(401, "unauthenticated")
    return store.Actor(user.name, user.role, store.group_keys(user.groups))


ActorDep = Annotated[store.Actor, Depends(actor)]


@contextmanager
def connection() -> Iterator:
    try:
        with db.pool().connection() as conn:
            yield conn
    except store.NotFound:
        raise HTTPException(404, "not_found") from None
    except store.Forbidden as exc:
        raise HTTPException(403, str(exc)) from None
    except store.Invalid as exc:
        raise HTTPException(422, str(exc)) from None
    except store.NameTaken:
        raise HTTPException(409, "name_taken") from None
    except store.Conflict as exc:
        raise HTTPException(
            409, {"code": "version_conflict", "version": exc.version, "updated_by": exc.updated_by}
        ) from None
    except DB_ERRORS:
        raise HTTPException(503, "database_unavailable") from None


@router.get("")
def list_dashboards(me: ActorDep) -> DashboardList:
    with connection() as conn:
        return DashboardList(can_create=me.can_create, items=store.list_for(conn, me))


@router.post("", status_code=201)
def create_dashboard(body: DashboardIn, me: ActorDep) -> Dashboard:
    with connection() as conn:
        return store.create(conn, me, body)


@router.get("/teams")
def list_team_names(me: ActorDep) -> list[TeamName]:
    """Team names, for the share dialog. Who is in a team is for admins only."""
    if not me.can_create:
        raise HTTPException(403, "viewers can't share dashboards")
    with connection() as conn:
        return store.team_names(conn)


@router.get("/{dashboard_id}")
def get_dashboard(dashboard_id: DashboardId, me: ActorDep) -> Dashboard:
    with connection() as conn:
        return store.get(conn, me, dashboard_id)


@router.put("/{dashboard_id}")
def save_dashboard(dashboard_id: DashboardId, body: DashboardUpdate, me: ActorDep) -> Dashboard:
    with connection() as conn:
        return store.update(conn, me, dashboard_id, body)


@router.delete("/{dashboard_id}", status_code=204)
def delete_dashboard(dashboard_id: DashboardId, me: ActorDep) -> Response:
    with connection() as conn:
        store.delete(conn, me, dashboard_id)
    return Response(status_code=204)


@router.put("/{dashboard_id}/star", status_code=204)
def star_dashboard(dashboard_id: DashboardId, me: ActorDep) -> Response:
    with connection() as conn:
        store.star(conn, me, dashboard_id, True)
    return Response(status_code=204)


@router.delete("/{dashboard_id}/star", status_code=204)
def unstar_dashboard(dashboard_id: DashboardId, me: ActorDep) -> Response:
    with connection() as conn:
        store.star(conn, me, dashboard_id, False)
    return Response(status_code=204)


@router.put("/{dashboard_id}/archive", status_code=204)
def archive_dashboard(dashboard_id: DashboardId, me: ActorDep) -> Response:
    """Hide the dashboard from your own list. Per user: nobody else's list changes."""
    with connection() as conn:
        store.archive(conn, me, dashboard_id, True)
    return Response(status_code=204)


@router.delete("/{dashboard_id}/archive", status_code=204)
def unarchive_dashboard(dashboard_id: DashboardId, me: ActorDep) -> Response:
    with connection() as conn:
        store.archive(conn, me, dashboard_id, False)
    return Response(status_code=204)


@router.put("/{dashboard_id}/shares")
def share_dashboard(dashboard_id: DashboardId, body: SharesIn, me: ActorDep) -> Dashboard:
    with connection() as conn:
        return store.set_shares(conn, me, dashboard_id, body)


# --- Teams: admins only, and only with login on (a team means nothing without it) ---

admin_router = APIRouter(prefix="/api/v1/admin/teams", tags=["admin"])
TeamId = Annotated[str, Path(max_length=36)]


@admin_router.get("")
def list_teams(_: AdminDep) -> list[Team]:
    with connection() as conn:
        return store.teams(conn)


@admin_router.post("", status_code=201)
def create_team(body: TeamIn, _: AdminDep) -> Team:
    with connection() as conn:
        return store.create_team(conn, body)


@admin_router.put("/{team_id}")
def save_team(team_id: TeamId, body: TeamIn, _: AdminDep) -> Team:
    with connection() as conn:
        return store.update_team(conn, team_id, body)


@admin_router.delete("/{team_id}", status_code=204)
def delete_team(team_id: TeamId, _: AdminDep) -> Response:
    with connection() as conn:
        store.delete_team(conn, team_id)
    return Response(status_code=204)
