"""Monicomm as an MCP server: read-only tools over its own data, at /api/v1/mcp (Streamable HTTP).

For AI clients on the closed network. Every request needs a bearer token an admin created on the
Admin page (stored as a hash, shown once); this holds even when login is off. All tools are
read-only (annotations.readOnlyHint) and return the same data the web pages show. Nothing here
can reach or change a network device.
"""

import hashlib
import hmac
import secrets
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime

from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field
from starlette.responses import JSONResponse

from app.core import data_sources
from app.core.config import get_settings
from app.core.store import Store

PATH = "/api/v1/mcp"
MAX_ITEMS = 200


class AccessToken(BaseModel):
    id: str = Field(default_factory=lambda: uuid.uuid4().hex[:12])
    name: str = Field(min_length=1, max_length=80)
    token_hash: str
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


tokens = Store("mcp-tokens.json", AccessToken)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def new_token(name: str) -> tuple[AccessToken, str]:
    token = "mcm_" + secrets.token_urlsafe(32)
    return AccessToken(name=name, token_hash=_hash(token)), token


def valid(token: str) -> bool:
    if not token:
        return False
    wanted = _hash(token)
    try:
        stored = tokens.load()
    except Exception:
        return False
    return any(hmac.compare_digest(t.token_hash, wanted) for t in stored)


READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False)
server = MCPServer(
    name="Monicomm",
    instructions=(
        "Read-only access to Monicomm, a network monitoring platform on a closed network: "
        "devices, events, incidents and the network map. Data marked source=demo is "
        "demonstration data, not a real network. Nothing here can change a device."
    ),
)


def _dashboard():
    from app.modules.dashboard import service

    try:
        return service, service.get_source()
    except service.NoDataSource:
        return service, None


NO_SOURCE = {"error": "no_data_source", "detail": "No data source is connected to Monicomm."}


@server.tool(annotations=READ_ONLY)
def list_devices(query: str = "", status: str = "") -> dict:
    """Network devices with their status. `query` matches name, IP, vendor or model;
    `status` is online, warning, critical, suspected_offline, offline or disconnected."""
    service, source = _dashboard()
    if source is None:
        return NO_SOURCE
    result = service.list_devices(source, q=query, status=status).model_dump(mode="json")
    result["items"] = result["items"][:MAX_ITEMS]
    return result


@server.tool(annotations=READ_ONLY)
def get_device(device_id: str) -> dict:
    """One device with its interfaces, metrics, alerts and recent events (id from list_devices)."""
    service, source = _dashboard()
    if source is None:
        return NO_SOURCE
    view = service.device_view(source, device_id)
    return view.model_dump(mode="json") if view else {"error": "not_found"}


@server.tool(annotations=READ_ONLY)
def list_events(query: str = "", severity: str = "") -> dict:
    """Recent syslog and trap events, newest first. `severity`: critical, warning, info, neutral."""
    service, source = _dashboard()
    if source is None:
        return NO_SOURCE
    result = service.list_events(source, q=query, severity=severity).model_dump(mode="json")
    result["items"] = result["items"][:MAX_ITEMS]
    return result


def _incidents():
    from app.modules.investigator.store import IncidentStore

    return IncidentStore(get_settings().investigator_data_dir)


@server.tool(annotations=READ_ONLY)
def list_incidents(status: str = "") -> dict:
    """Incidents found by the Incident Investigator. `status`: open, recovered or closed."""
    items = _incidents().list(status or None)
    return {"items": items[:MAX_ITEMS], "total": len(items)}


@server.tool(annotations=READ_ONLY)
def get_incident(incident_id: str) -> dict:
    """One incident: timeline, probable root cause, impact and rerouting."""
    incident = _incidents().get(incident_id)
    return incident if incident else {"error": "not_found"}


@server.tool(annotations=READ_ONLY)
def network_map() -> dict:
    """Devices and the links between them, with each link's medium and status (the Mapper)."""
    from app.modules.mapper import service as mapper

    _, source = _dashboard()
    links = data_sources.choose(*_link_factories())
    if source is None or links is None:
        return NO_SOURCE
    return mapper.topology(source, links, get_settings().link_util_warn).model_dump(mode="json")


def _link_factories():
    from app.modules.mapper.demo import DemoLinks
    from app.modules.mapper.live import CombinedLinks, LiveLinks

    return DemoLinks, LiveLinks, CombinedLinks


class Endpoint:
    """The MCP endpoint behind a bearer-token check. Stateless: no server-side MCP sessions.

    The SDK's session manager runs once per app start, so `running()` (in the api lifespan)
    builds a fresh one each time."""

    def __init__(self) -> None:
        self.inner = None

    @asynccontextmanager
    async def running(self):
        self.inner = server.streamable_http_app(
            streamable_http_path="/",
            stateless_http=True,
            json_response=True,
            # Host checks happen at nginx/Traefik; the token is the gate here.
            transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
        )
        try:
            async with server.session_manager.run():
                yield
        finally:
            self.inner = None

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            headers = dict(scope.get("headers") or [])
            scheme, _, token = headers.get(b"authorization", b"").decode().partition(" ")
            if scheme.lower() != "bearer" or not valid(token):
                await JSONResponse({"detail": "unauthenticated"}, status_code=401)(
                    scope, receive, send
                )
                return
        if self.inner is None:
            await JSONResponse({"detail": "starting"}, status_code=503)(scope, receive, send)
            return
        await self.inner(scope, receive, send)


endpoint = Endpoint()
