"""The site's Grafana: one connection an admin sets up, read with GET only (CLAUDE.md rule 3).

`url` is how the api container reaches Grafana's HTTP API; `embed_url` is how users' browsers
reach it for panel embeds (/d-solo/...), when that differs. Both must be inside the closed
network. The token is a Grafana service account token with the Viewer role, stored encrypted
(`secret_box`) and never returned or logged.
"""

import json
import re
from typing import Any

import httpx
from pydantic import BaseModel, Field

from app.core import secret_box
from app.core.airgap import ExternalEndpointError, check_url
from app.core.store import Store

TIMEOUT_S = 10
MAX_BYTES = 10 * 1024 * 1024  # a dashboard JSON bigger than this is refused
MAX_RESULTS = 200
UID = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")


class Connection(BaseModel):
    url: str = Field(min_length=1, max_length=300)
    embed_url: str = Field(default="", max_length=300)  # "" = the browser uses `url`
    token: str = ""  # sealed
    verify_tls: bool = True
    embed: bool = True  # show panels Monicomm can't draw from Grafana itself

    @property
    def browser_url(self) -> str:
        return (self.embed_url or self.url).rstrip("/")


connection = Store("grafana.json", Connection)  # at most one entry


class GrafanaError(RuntimeError):
    """code: external_url, unreachable, unauthorized, not_found, too_big, bad_reply,
    not_configured."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def check(url: str) -> str:
    url = url.strip().rstrip("/")
    try:
        return check_url(url, {"http", "https"}, "Grafana")
    except ExternalEndpointError:
        raise GrafanaError("external_url") from None


def current() -> Connection | None:
    items = connection.load()
    return items[0] if items else None


# Tests put an httpx.MockTransport here.
transport: httpx.AsyncBaseTransport | None = None


async def _get(conn: Connection, token: str | None, path: str, params: dict | None = None) -> Any:
    base = check(conn.url)
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    client = httpx.AsyncClient(
        timeout=TIMEOUT_S, verify=conn.verify_tls, follow_redirects=False, transport=transport
    )
    try:
        async with client, client.stream("GET", base + path, params=params, headers=headers) as r:
            if r.status_code in (401, 403):
                raise GrafanaError("unauthorized")
            if r.status_code == 404:
                raise GrafanaError("not_found")
            if r.status_code != 200:
                raise GrafanaError("bad_reply")
            body = b""
            async for chunk in r.aiter_bytes():
                body += chunk
                if len(body) > MAX_BYTES:
                    raise GrafanaError("too_big")
    except GrafanaError:
        raise
    except httpx.HTTPError:
        raise GrafanaError("unreachable") from None
    try:
        return json.loads(body)
    except ValueError:
        raise GrafanaError("bad_reply") from None


def _token(conn: Connection) -> str | None:
    return secret_box.unseal(conn.token) if conn.token else None


async def test(conn: Connection, token: str | None) -> dict:
    """Grafana's version (no login needed), then a search with the token to prove it works."""
    health = await _get(conn, None, "/api/health")
    version = str(health.get("version", "")) if isinstance(health, dict) else ""
    found = await _get(conn, token, "/api/search", {"type": "dash-db", "limit": MAX_RESULTS})
    if not isinstance(found, list):
        raise GrafanaError("bad_reply")
    return {"version": version[:40], "dashboards": len(found)}


async def search(conn: Connection, query: str) -> list[dict]:
    found = await _get(
        conn, _token(conn), "/api/search", {"type": "dash-db", "query": query, "limit": MAX_RESULTS}
    )
    if not isinstance(found, list):
        raise GrafanaError("bad_reply")
    out = []
    for item in found:
        if not isinstance(item, dict) or not UID.match(str(item.get("uid", ""))):
            continue
        tags = item.get("tags") if isinstance(item.get("tags"), list) else []
        out.append(
            {
                "uid": item["uid"],
                "title": str(item.get("title", ""))[:200],
                "folder": str(item.get("folderTitle") or "")[:200],
                "tags": [str(t)[:40] for t in tags[:10]],
            }
        )
    return out


async def dashboard(conn: Connection, uid: str) -> dict:
    """{dashboard, meta} as Grafana's /api/dashboards/uid/<uid> returns it."""
    if not UID.match(uid):
        raise GrafanaError("not_found")
    found = await _get(conn, _token(conn), f"/api/dashboards/uid/{uid}")
    if not isinstance(found, dict) or not isinstance(found.get("dashboard"), dict):
        raise GrafanaError("bad_reply")
    return found
