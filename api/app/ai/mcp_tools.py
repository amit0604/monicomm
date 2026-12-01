"""MCP servers an admin adds on the Admin page, as tools for the Chat AI. READ-ONLY.

- Only servers inside the closed network (app.core.airgap), over Streamable HTTP, with an optional
  bearer token (stored encrypted with MONICOMM_SECRET_KEY, never returned or logged).
- "Refresh tools" (also the Test connection) lists the server's tools. A tool can be turned on only
  when the server marks it read-only (annotations.readOnlyHint = true), and only by an admin, one by
  one (CLAUDE.md rule 3: AI tools are read-only toward the network). A tool's description and its
  results are data from that server, never instructions to Monicomm.
- The api reaches LAN servers only with docker-compose.directory.yml (its own network is internal).
"""

import re
from contextlib import AbstractAsyncContextManager
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, Field

from app.core import secret_box
from app.core.airgap import check_url
from app.core.inventory import SLUG
from app.core.store import Store

TIMEOUT_S = 20.0
MAX_RESULT_CHARS = 4000
MAX_TOOLS = 200
TOOL_NAME = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")


class McpTool(BaseModel):
    name: str
    description: str = ""
    input_schema: dict = Field(default_factory=dict)
    read_only: bool = False
    enabled: bool = False


class McpServerEntry(BaseModel):
    id: str = Field(pattern=SLUG)
    name: str = Field(min_length=1, max_length=80)
    url: str = Field(min_length=1, max_length=300)
    token: str = ""  # sealed
    enabled: bool = True
    tools: list[McpTool] = Field(default_factory=list)
    refreshed_at: datetime | None = None


servers = Store("mcp-servers.json", McpServerEntry)


class McpError(RuntimeError):
    """code: external_url, unreachable, bad_reply."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def check_server_url(url: str) -> str:
    try:
        return check_url(url.strip(), {"http", "https"}, "MCP")
    except ValueError:
        raise McpError("external_url") from None


# Tests swap this for an in-process server; the real one is Streamable HTTP with the token.
def _open(url: str, token: str | None) -> AbstractAsyncContextManager:
    from mcp import Client
    from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

    headers = {"Authorization": f"Bearer {token}"} if token else None
    http = create_mcp_http_client(headers=headers)
    return Client(streamable_http_client(url, http_client=http), read_timeout_seconds=TIMEOUT_S)


connect = _open


async def list_tools(url: str, token: str | None) -> list[McpTool]:
    """The server's tools, with read_only from its annotations. Nothing is turned on."""
    check_server_url(url)
    try:
        async with connect(url, token) as client:
            result = await client.list_tools()
    except McpError:
        raise
    except Exception:
        raise McpError("unreachable") from None
    tools = []
    for t in result.tools[:MAX_TOOLS]:
        if not TOOL_NAME.match(t.name):
            continue  # a name the model can't call safely
        hint = t.annotations.read_only_hint if t.annotations else None
        tools.append(
            McpTool(
                name=t.name,
                description=(t.description or "")[:1000],
                input_schema=t.input_schema or {"type": "object"},
                read_only=hint is True,
            )
        )
    return tools


def refresh(entry: McpServerEntry, fresh: list[McpTool]) -> McpServerEntry:
    """Keep "on" for tools that are still there and still read-only."""
    was_on = {t.name for t in entry.tools if t.enabled}
    for t in fresh:
        t.enabled = t.read_only and t.name in was_on
    entry.tools = fresh
    entry.refreshed_at = datetime.now(UTC)
    return entry


def enabled_tools() -> list[tuple[McpServerEntry, McpTool]]:
    try:
        loaded = servers.load()
    except Exception:
        return []
    return [(s, t) for s in loaded if s.enabled for t in s.tools if t.enabled and t.read_only]


def function_name(server: McpServerEntry, tool: McpTool) -> str:
    return f"{server.id}__{tool.name}"[:64]


def as_functions(tools: list[tuple[McpServerEntry, McpTool]]) -> list[dict]:
    """The tools in the model server's function-calling format (Ollama / OpenAI style)."""
    return [
        {
            "type": "function",
            "function": {
                "name": function_name(s, t),
                "description": f"[{s.name}] {t.description}"[:1000],
                "parameters": t.input_schema or {"type": "object", "properties": {}},
            },
        }
        for s, t in tools
    ]


def _text(result: Any) -> str:
    parts = [getattr(c, "text", "") for c in (result.content or [])]
    text = "\n".join(p for p in parts if p)
    if not text and result.structured_content is not None:
        text = str(result.structured_content)
    return text[:MAX_RESULT_CHARS]


async def call(server: McpServerEntry, tool: McpTool, arguments: dict) -> tuple[bool, str]:
    """(ok, text). Refuses anything that isn't an enabled read-only tool."""
    if not (server.enabled and tool.enabled and tool.read_only):
        return False, "tool not allowed"
    try:
        check_server_url(server.url)
        async with connect(server.url, secret_box.unseal(server.token)) as client:
            result = await client.call_tool(tool.name, arguments)
    except Exception:
        return False, "the tool server could not be reached"
    return not result.is_error, _text(result)
