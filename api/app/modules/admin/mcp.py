"""Admin page API for MCP. Signed-in admins only.

/api/v1/admin/mcp/servers  MCP servers the Chat AI may use (read-only tools an admin turns on)
/api/v1/admin/mcp/test     Test connection: list a server's tools without saving anything
/api/v1/admin/mcp/tokens   access tokens for Monicomm's own MCP server (/api/v1/mcp)

Server tokens are write-only (stored encrypted); an access token is shown once.
"""

import logging

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, SecretStr

from app.ai import mcp_tools
from app.core import inventory, secret_box
from app.modules import mcp_server
from app.modules.admin.router import AdminDep
from app.modules.admin.sources import _changed, _find, _load

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/admin/mcp", tags=["admin"])


class ServerIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    url: str = Field(min_length=1, max_length=300)
    token: SecretStr | None = None  # None or empty = keep the stored one
    enabled: bool = True


class ServerNew(ServerIn):
    id: str = Field(pattern=inventory.SLUG)


class TestIn(BaseModel):
    url: str = Field(min_length=1, max_length=300)
    token: SecretStr | None = None
    id: str = ""  # a saved server: use its stored token when none is typed


def _view(s: mcp_tools.McpServerEntry) -> dict:
    return s.model_dump(mode="json", exclude={"token"}) | {"has_token": bool(s.token)}


def _url(url: str) -> str:
    try:
        return mcp_tools.check_server_url(url)
    except mcp_tools.McpError as e:
        raise HTTPException(400, e.code) from None


def _seal(token: SecretStr | None, old: str) -> str:
    if token is None or not token.get_secret_value():
        return old
    value = token.get_secret_value()
    if len(value) > 2000 or not all("!" <= c <= "~" for c in value):
        raise HTTPException(422, "invalid")
    try:
        return secret_box.seal(value)
    except secret_box.SecretKeyMissing:
        raise HTTPException(400, "secret_key_missing") from None


@router.get("/servers")
def list_servers(request: Request, _admin: AdminDep) -> dict:
    return {
        "servers": [_view(s) for s in _load(mcp_tools.servers)],
        "secret_key": secret_box.available(),
        # what clients of Monicomm's own MCP server connect to
        "endpoint": str(request.base_url).rstrip("/") + mcp_server.PATH,
    }


@router.post("/servers", status_code=201)
def add_server(body: ServerNew, admin: AdminDep) -> dict:
    url = _url(body.url)

    def add(items):
        if any(s.id == body.id for s in items):
            raise HTTPException(409, "exists")
        new = mcp_tools.McpServerEntry(
            id=body.id, name=body.name, url=url, enabled=body.enabled, token=_seal(body.token, "")
        )
        items.append(new)
        return new

    new = _changed(mcp_tools.servers, add)
    log.info("admin: %s added MCP server %s", admin.name, new.id)
    return _view(new)


@router.put("/servers/{server_id}")
def update_server(server_id: str, body: ServerIn, admin: AdminDep) -> dict:
    url = _url(body.url)

    def update(items):
        s = _find(items, server_id)
        if url != s.url:  # another server: its tools must be listed and turned on again
            s.tools = []
            s.refreshed_at = None
        s.name, s.url, s.enabled, s.token = body.name, url, body.enabled, _seal(body.token, s.token)
        return s

    s = _changed(mcp_tools.servers, update)
    log.info("admin: %s changed MCP server %s", admin.name, server_id)
    return _view(s)


@router.delete("/servers/{server_id}", status_code=204)
def delete_server(server_id: str, admin: AdminDep) -> None:
    _changed(mcp_tools.servers, lambda items: items.remove(_find(items, server_id)))
    log.info("admin: %s removed MCP server %s", admin.name, server_id)


@router.post("/test")
async def test(body: TestIn, _admin: AdminDep) -> dict:
    """Test connection: list the tools. Saves nothing."""
    url = _url(body.url)
    token = body.token.get_secret_value() if body.token else ""
    if not token and body.id:
        saved = next((s for s in _load(mcp_tools.servers) if s.id == body.id), None)
        token = secret_box.unseal(saved.token) if saved else ""
    try:
        tools = await mcp_tools.list_tools(url, token or None)
    except mcp_tools.McpError as e:
        return {"ok": False, "error": e.code}
    return {
        "ok": True,
        "tools": len(tools),
        "read_only": sum(t.read_only for t in tools),
    }


@router.post("/servers/{server_id}/refresh")
async def refresh(server_id: str, admin: AdminDep) -> dict:
    """List the saved server's tools again; tools that stayed read-only keep their switch."""
    saved = _find(_load(mcp_tools.servers), server_id)
    try:
        fresh = await mcp_tools.list_tools(saved.url, secret_box.unseal(saved.token))
    except mcp_tools.McpError as e:
        return {"ok": False, "error": e.code, "server": _view(saved)}
    s = _changed(mcp_tools.servers, lambda items: mcp_tools.refresh(_find(items, server_id), fresh))
    log.info("admin: %s refreshed the tools of MCP server %s", admin.name, server_id)
    return {"ok": True, "server": _view(s)}


class ToolSwitch(BaseModel):
    enabled: bool


@router.put("/servers/{server_id}/tools/{tool_name}")
def switch_tool(server_id: str, tool_name: str, body: ToolSwitch, admin: AdminDep) -> dict:
    def switch(items):
        s = _find(items, server_id)
        tool = next((t for t in s.tools if t.name == tool_name), None)
        if tool is None:
            raise HTTPException(404, "not_found")
        if body.enabled and not tool.read_only:  # CLAUDE.md rule 3
            raise HTTPException(409, "not_read_only")
        tool.enabled = body.enabled
        return s

    s = _changed(mcp_tools.servers, switch)
    log.info(
        "admin: %s turned %s MCP tool %s/%s",
        admin.name,
        "on" if body.enabled else "off",
        server_id,
        tool_name,
    )
    return _view(s)


# Access tokens for Monicomm's own MCP server


class TokenNew(BaseModel):
    name: str = Field(min_length=1, max_length=80)


@router.get("/tokens")
def list_tokens(_admin: AdminDep) -> list[dict]:
    return [t.model_dump(mode="json", exclude={"token_hash"}) for t in _load(mcp_server.tokens)]


@router.post("/tokens", status_code=201)
def add_token(body: TokenNew, admin: AdminDep) -> dict:
    entry, token = mcp_server.new_token(body.name)
    _changed(mcp_server.tokens, lambda items: items.append(entry))
    log.info("admin: %s made MCP access token %s", admin.name, entry.name)
    return entry.model_dump(mode="json", exclude={"token_hash"}) | {"token": token}


@router.delete("/tokens/{token_id}", status_code=204)
def delete_token(token_id: str, admin: AdminDep) -> None:
    _changed(mcp_server.tokens, lambda items: items.remove(_find(items, token_id)))
    log.info("admin: %s revoked MCP access token %s", admin.name, token_id)
