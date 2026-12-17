"""The site's Grafana: one connection an admin sets up, read-only (CLAUDE.md rule 3).

Everything is a GET, except Grafana's query endpoint (POST /api/ds/query), which only runs
the read queries of a panel for ChatIA (app.ai.grafana_tools). Nothing else is ever sent.

`url` is how the api container reaches Grafana's HTTP API; `embed_url` is how users' browsers
reach it for panel embeds (/d-solo/...), when that differs. Both must be inside the closed
network. The token is a Grafana service account token with the Viewer role, stored encrypted
(`secret_box`) and never returned or logged.
"""

import json
import re
import socket
import ssl
import time
from typing import Any
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, Field

from app.core import secret_box, trust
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
    ai: bool = True  # ChatIA may read dashboards and panel data (local model only)

    @property
    def browser_url(self) -> str:
        return (self.embed_url or self.url).rstrip("/")


connection = Store("grafana.json", Connection)  # at most one entry


class GrafanaError(RuntimeError):
    """code: external_url, unauthorized, not_found, too_big, bad_reply, not_configured, or why it
    couldn't be reached: dns, refused, timeout, tls_untrusted, tls_name, tls_not_https, tls,
    redirected (location: where to), unreachable (anything else)."""

    def __init__(self, code: str, location: str = ""):
        super().__init__(code)
        self.code = code
        self.location = location


def _chain(e: BaseException):
    seen: set[int] = set()
    cur: BaseException | None = e
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        yield cur
        cur = cur.__cause__ or cur.__context__


def reason(e: httpx.HTTPError) -> str:
    """Why a connection failed, in words an admin can act on."""
    if isinstance(e, httpx.TimeoutException):
        return "timeout"
    for c in _chain(e):
        if isinstance(c, ssl.SSLCertVerificationError):
            return "tls_name" if "mismatch" in str(c).lower() else "tls_untrusted"
        if isinstance(c, socket.gaierror):
            return "dns"
        if isinstance(c, ConnectionRefusedError):
            return "refused"
    text = " ".join(str(c) for c in _chain(e)).lower()
    if "certificate verify failed" in text:
        return "tls_untrusted"
    if "wrong version number" in text or "record layer failure" in text:
        return "tls_not_https"  # https to a port that speaks plain http
    if "name or service not known" in text or "getaddrinfo" in text or "nodename nor" in text:
        return "dns"
    if "connection refused" in text:
        return "refused"
    if "ssl" in text or "tls" in text:
        return "tls"
    return "unreachable"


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


async def _request(
    conn: Connection,
    token: str | None,
    path: str,
    params: dict | None = None,
    query: dict | None = None,
) -> Any:
    """GET `path`; with `query`, POST it to /api/ds/query (the only POST, and it only reads)."""
    base = check(conn.url)
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    method = "GET"
    if query is not None:
        if path != QUERY_PATH:
            raise GrafanaError("not_found")
        method = "POST"
    client = httpx.AsyncClient(
        timeout=TIMEOUT_S,
        verify=trust.verify(conn.verify_tls),
        follow_redirects=False,
        transport=transport,
    )
    try:
        async with (
            client,
            client.stream(method, base + path, params=params, headers=headers, json=query) as r,
        ):
            if r.is_redirect:
                raise GrafanaError("redirected", r.headers.get("location", "")[:300])
            if r.status_code in (401, 403):
                raise GrafanaError("unauthorized")
            if r.status_code == 404:
                raise GrafanaError("not_found")
            # /api/ds/query answers 400 / 500 with the query's error in the body
            if r.status_code != 200 and not (query is not None and r.status_code in (400, 500)):
                raise GrafanaError("bad_reply")
            body = b""
            async for chunk in r.aiter_bytes():
                body += chunk
                if len(body) > MAX_BYTES:
                    raise GrafanaError("too_big")
    except GrafanaError:
        raise
    except httpx.HTTPError as e:
        raise GrafanaError(reason(e)) from None
    try:
        return json.loads(body)
    except ValueError:
        raise GrafanaError("bad_reply") from None


async def _get(conn: Connection, token: str | None, path: str, params: dict | None = None) -> Any:
    return await _request(conn, token, path, params)


QUERY_PATH = "/api/ds/query"


async def run_queries(conn: Connection, body: dict) -> dict:
    """Grafana runs a panel's queries ({queries, from, to}) and returns its data frames."""
    found = await _request(conn, _token(conn), QUERY_PATH, query=body)
    if not isinstance(found, dict):
        raise GrafanaError("bad_reply")
    return found


async def frontend_settings(conn: Connection) -> dict:
    """Data sources by name (uid, type) and the default one; any signed-in user may read it."""
    found = await _get(conn, _token(conn), "/api/frontend/settings")
    if not isinstance(found, dict):
        raise GrafanaError("bad_reply")
    return found


async def library_panel(conn: Connection, uid: str) -> dict:
    """A library panel's model (its targets live there, not in the dashboard)."""
    if not UID.match(uid):
        raise GrafanaError("not_found")
    found = await _get(conn, _token(conn), f"/api/library-elements/{uid}")
    model = ((found or {}).get("result") or {}).get("model") if isinstance(found, dict) else None
    if not isinstance(model, dict):
        raise GrafanaError("bad_reply")
    return model


def _token(conn: Connection) -> str | None:
    return secret_box.unseal(conn.token) if conn.token else None


def origin(url: str) -> str:
    """scheme://host[:port] of an address, the default port left out (as browsers compare them)."""
    u = urlsplit(url.strip())
    port = u.port
    default = {"http": 80, "https": 443}.get(u.scheme)
    host = (u.hostname or "").lower()
    return f"{u.scheme}://{host}" + (f":{port}" if port and port != default else "")


def frame_allowed(url: str, frame_src: str) -> bool:
    """Does MONICOMM_GRAFANA_FRAME_SRC (the web container's CSP frame-src) allow this address?"""
    want = origin(url)
    host = urlsplit(want).netloc
    for source in frame_src.split():
        source = source.rstrip("/").lower()
        if source == "*" or source == host or ("://" in source and origin(source) == want):
            return True
    return False


EMBED_CHECK_S = 300
_embed_seen: dict[str, tuple[float, bool]] = {}


async def grafana_allows_frames(conn: Connection) -> bool | None:
    """Whether Grafana lets other pages show it (allow_embedding): it sends X-Frame-Options or a
    CSP frame-ancestors otherwise. None when Grafana can't be asked. Remembered for 5 minutes."""
    now = time.monotonic()
    seen = _embed_seen.get(conn.url)
    if seen and now - seen[0] < EMBED_CHECK_S:
        return seen[1]
    client = httpx.AsyncClient(
        timeout=TIMEOUT_S,
        verify=trust.verify(conn.verify_tls),
        follow_redirects=False,
        transport=transport,
    )
    try:
        async with client:
            r = await client.get(check(conn.url) + "/login")
    except (httpx.HTTPError, GrafanaError):
        return None
    xfo = r.headers.get("x-frame-options", "").strip().lower()
    csp = r.headers.get("content-security-policy", "").lower()
    ancestors = next((d for d in csp.split(";") if d.strip().startswith("frame-ancestors")), "")
    allowed = xfo not in ("deny", "sameorigin") and not any(
        v in ancestors for v in ("'none'", "'self'")
    )
    _embed_seen[conn.url] = (now, allowed)
    return allowed


async def embedding(conn: Connection, frame_src: str) -> str | None:
    """Why the browser won't show Grafana's panels: "frame_src" (Monicomm's CSP), "grafana"
    (allow_embedding off), or None (they should show)."""
    if not frame_allowed(conn.browser_url, frame_src):
        return "frame_src"
    return "grafana" if await grafana_allows_frames(conn) is False else None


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
