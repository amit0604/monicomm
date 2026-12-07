"""Team dashboards API, mounted at /api/v1/dashboards (plans/team-dashboards/plan.md).

Phase 1: the catalog of what a panel can show and the read-only history query. Device filters
(ids, sites, vendors, types) are resolved to device IPs through the Dashboard's data source.
"""

import logging

import psycopg
from fastapi import APIRouter, HTTPException
from psycopg_pool import PoolTimeout

from app import db
from app.core.config import get_settings
from app.history import demo
from app.history import query as hq
from app.history.catalog import METRICS
from app.modules.dashboard import service
from app.modules.dashboard.models import Device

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
    except (db.Unavailable, PoolTimeout, psycopg.OperationalError, psycopg.errors.UndefinedTable):
        raise HTTPException(503, "history_unavailable") from None
    return hq.QueryResponse(source="live", start=req.start, end=req.end, results=results)
