"""Checkmk adapter: host and service states from Checkmk's REST API (`/<site>/check_mk/api/1.0`).

Read-only by construction: every request goes through `_get`, which only sends GET. Use an
automation user in a role without write permissions; its secret stays in this container's
environment and never reaches Monicomm.

Per poll, two requests (Livestatus-backed collections):
  GET /domain-types/host/collections/all     every host: name, address, state, parents
  GET /domain-types/service/collections/all  only services that are not OK (query state != 0)
so a site with 40 hosts and 2,000 services sends a few kilobytes, not every service every minute.
"""

import json
import ssl
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import Any

from monicomm_provider.adapter import MAX_STATES, OUTPUT_MAX, Health, State, StateRecord

API = "check_mk/api/1.0"
MAX_BYTES = 32 * 1024 * 1024  # a larger answer is refused, not parsed
HOST_STATE: dict[int, State] = {0: "up", 1: "down", 2: "unreachable"}
SERVICE_STATE: dict[int, State] = {0: "ok", 1: "warning", 2: "critical", 3: "unknown"}
HOST_COLUMNS = ("name", "address", "state", "last_state_change", "plugin_output", "parents")
SERVICE_COLUMNS = (
    "host_name",
    "host_address",
    "description",
    "state",
    "last_state_change",
    "plugin_output",
)
NOT_OK = json.dumps({"op": "!=", "left": "state", "right": "0"})

Opener = Callable[[urllib.request.Request, float, ssl.SSLContext | None], Any]


class CheckmkError(Exception):
    """Checkmk couldn't be read. The text never contains the secret."""


def _open(req: urllib.request.Request, timeout: float, context: ssl.SSLContext | None) -> Any:
    return urllib.request.urlopen(req, timeout=timeout, context=context)  # noqa: S310 (GET to the configured host)


class Checkmk:
    type = "checkmk"
    supplies = frozenset({"states"})

    def __init__(
        self,
        url: str,
        site: str,
        user: str,
        secret: str,
        *,
        verify_tls: bool = True,
        ca_file: str | None = None,
        timeout: float = 30.0,
        opener: Opener = _open,
    ) -> None:
        parsed = urllib.parse.urlsplit(url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            raise ValueError("CHECKMK_URL must look like https://checkmk-host")
        if not site or "/" in site:
            raise ValueError("CHECKMK_SITE must be the site name, e.g. mysite")
        self.base = f"{url.rstrip('/')}/{urllib.parse.quote(site)}/{API}"
        self._auth = f"Bearer {user} {secret}"
        self._secret = secret
        self._timeout = timeout
        self._opener = opener
        self._context: ssl.SSLContext | None = None
        if parsed.scheme == "https":
            self._context = ssl.create_default_context(cafile=ca_file)
            if not verify_tls:
                self._context.check_hostname = False
                self._context.verify_mode = ssl.CERT_NONE

    # --- reading ---------------------------------------------------------------------------------

    def _get(self, path: str, params: list[tuple[str, str]] | None = None) -> Any:
        query = f"?{urllib.parse.urlencode(params)}" if params else ""
        req = urllib.request.Request(  # noqa: S310
            f"{self.base}{path}{query}",
            method="GET",
            headers={"Authorization": self._auth, "Accept": "application/json"},
        )
        try:
            with self._opener(req, self._timeout, self._context) as resp:
                body = resp.read(MAX_BYTES + 1)
        except urllib.error.HTTPError as e:
            hint = {
                401: " (check CHECKMK_USER and the secret)",
                403: " (the user lacks read rights)",
            }
            raise CheckmkError(
                f"Checkmk answered HTTP {e.code} for {path}{hint.get(e.code, '')}"
            ) from None
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            reason = getattr(e, "reason", e)
            raise CheckmkError(f"can't reach Checkmk: {self._clean(str(reason))}") from None
        if len(body) > MAX_BYTES:
            raise CheckmkError(f"Checkmk's answer for {path} is larger than {MAX_BYTES} bytes")
        try:
            return json.loads(body)
        except ValueError:
            raise CheckmkError(f"Checkmk's answer for {path} is not JSON") from None

    def _clean(self, text: str) -> str:
        return text.replace(self._secret, "***") if self._secret else text

    def _rows(self, path: str, columns: tuple[str, ...], query: str | None = None) -> list[dict]:
        params = [("columns", c) for c in columns]
        if query:
            params.append(("query", query))
        data = self._get(path, params)
        rows = data.get("value") if isinstance(data, dict) else None
        if not isinstance(rows, list):
            raise CheckmkError(f"Checkmk's answer for {path} has no 'value' list")
        out = []
        for row in rows:
            fields = row.get("extensions", row) if isinstance(row, dict) else None
            if isinstance(fields, dict):
                out.append(fields)
        return out

    # --- adapter ---------------------------------------------------------------------------------

    def check(self) -> Health:
        try:
            info = self._get("/version")
            version = (
                (info.get("versions") or {}).get("checkmk") if isinstance(info, dict) else None
            )
            hosts = len(self._rows("/domain-types/host/collections/all", ("name",)))
        except CheckmkError as e:
            return Health(ok=False, error=str(e))
        return Health(ok=True, version=version, hosts=hosts)

    def states(self) -> list[StateRecord]:
        hosts = self._rows("/domain-types/host/collections/all", HOST_COLUMNS)
        services = self._rows("/domain-types/service/collections/all", SERVICE_COLUMNS, NOT_OK)
        address = {}
        out: list[StateRecord] = []
        for h in hosts:
            name = _text(h.get("name"))
            if not name:
                continue
            address[name] = _text(h.get("address"))
            parents = h.get("parents")
            out.append(
                StateRecord(
                    host=name,
                    address=address[name],
                    object="host",
                    state=HOST_STATE.get(_int(h.get("state")), "unknown"),
                    since=_since(h.get("last_state_change")),
                    output=_text(h.get("plugin_output"))[:OUTPUT_MAX],
                    parents=tuple(_text(p) for p in parents if _text(p))
                    if isinstance(parents, list)
                    else (),
                )
            )
        for s in services:
            host, desc = _text(s.get("host_name")), _text(s.get("description"))
            state = SERVICE_STATE.get(_int(s.get("state")), "unknown")
            if not host or not desc or state == "ok":
                continue
            out.append(
                StateRecord(
                    host=host,
                    address=_text(s.get("host_address")) or address.get(host, ""),
                    object=desc,
                    state=state,
                    since=_since(s.get("last_state_change")),
                    output=_text(s.get("plugin_output"))[:OUTPUT_MAX],
                )
            )
        return out[:MAX_STATES]


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return -1


def _since(value: Any) -> float | None:
    """Livestatus gives Unix seconds; 0 means "never changed" (unknown)."""
    try:
        t = float(value)
    except (TypeError, ValueError):
        return None
    return t if t > 0 else None
