"""Monicomm API entry point."""

import asyncio
import contextlib
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app import db
from app.core import auth, timing
from app.core.config import get_settings
from app.history import startup as history_startup
from app.modules import mcp_server
from app.modules.admin.auth_methods import router as admin_auth_router
from app.modules.admin.grafana import router as admin_grafana_router
from app.modules.admin.mcp import router as admin_mcp_router
from app.modules.admin.providers import relay_router
from app.modules.admin.providers import router as admin_providers_router
from app.modules.admin.router import router as admin_router
from app.modules.admin.sources import collector_router
from app.modules.admin.sources import router as admin_sources_router
from app.modules.admin.trust import router as admin_trust_router
from app.modules.admin.users import router as admin_users_router
from app.modules.analyzer.router import router as analyzer_router
from app.modules.chat.router import router as chat_router
from app.modules.dashboard.router import router as dashboard_router
from app.modules.dashboards.grafana_router import router as dashboards_grafana_router
from app.modules.dashboards.router import admin_router as admin_teams_router
from app.modules.dashboards.router import router as dashboards_router
from app.modules.investigator.router import router as investigator_router
from app.modules.mapper.router import router as mapper_router
from app.modules.pcap.router import router as pcap_router

MODULES = [
    {"id": "dashboard", "name": "Dashboard"},
    {"id": "chat", "name": "Chat AI"},
    {"id": "analyzer", "name": "Analyzer"},
    {"id": "investigator", "name": "Incident Investigator"},
    {"id": "mapper", "name": "Mapper"},
    {"id": "pcap", "name": "Catchup"},
]


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings = get_settings()
    auth.check_settings(settings)  # refuse to start with an unsafe login setup
    task = None
    if settings.investigator_ingest_dir:
        # imported here so the app still starts if the correlator is being changed
        from app.modules.investigator.correlate import Correlator
        from app.modules.investigator.listener import Listener
        from app.modules.investigator.store import IncidentStore

        listener = Listener(
            settings.investigator_ingest_dir,
            settings.investigator_data_dir,
            Correlator(
                window_s=settings.investigator_window_s,
                ref_bw_mbps=settings.investigator_ref_bw_mbps,
                util_warn=settings.link_util_warn,
            ),
            IncidentStore(settings.investigator_data_dir),
            settings.investigator_poll_s,
        )
        task = asyncio.create_task(listener.run())
    history = None
    if history_startup.enabled(settings):
        history = asyncio.create_task(history_startup.run(settings))
    async with mcp_server.endpoint.running():  # Monicomm's own MCP server, /api/v1/mcp
        yield
    for running in (task, history):
        if running:
            running.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await running
    db.close()


app = FastAPI(
    title="Monicomm API",
    version="0.1.0",
    docs_url="/api/docs",
    openapi_url="/api/openapi.json",
    lifespan=lifespan,
)
auth.install(app)
timing.install(app)
app.include_router(investigator_router)
app.include_router(pcap_router, prefix="/api/v1/pcap")
app.include_router(dashboard_router)
app.include_router(dashboards_grafana_router)  # before /{dashboard_id}
app.include_router(dashboards_router)
app.include_router(chat_router)
app.include_router(analyzer_router)
app.include_router(admin_router)
app.include_router(admin_users_router)
app.include_router(admin_auth_router)
app.include_router(admin_sources_router)
app.include_router(collector_router)
app.include_router(admin_providers_router)
app.include_router(relay_router)
app.include_router(admin_mcp_router)
app.include_router(admin_grafana_router)
app.include_router(admin_trust_router)
app.include_router(admin_teams_router)
app.include_router(mapper_router)
app.mount(mcp_server.PATH, mcp_server.endpoint)


@app.get("/api/v1/health")
def health() -> dict[str, str]:
    return {"status": "ok", "env": get_settings().env}


@app.get("/api/v1/modules")
def modules() -> list[dict[str, str]]:
    return MODULES
