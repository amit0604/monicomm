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
import logging
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import Any

from monicomm_provider.adapter import (
    MAX_STATES,
    OUTPUT_MAX,
    Health,
    LinkRecord,
    State,
    StateRecord,
)

API = "check_mk/api/1.0"
INVENTORY = "check_mk/host_inv_api.py"  # HW/SW inventory trees (the web API; GET, read-only)
INVENTORY_EVERY_S = 900  # inventory changes slowly (Checkmk refreshes it every few hours)
INVENTORY_BATCH = 20  # hosts per inventory request
MAX_LINKS = 20_000
log = logging.getLogger("monicomm_provider")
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
    supplies = frozenset({"states", "links"})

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
        inventory: bool = True,
        opener: Opener = _open,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        parsed = urllib.parse.urlsplit(url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            raise ValueError("CHECKMK_URL must look like https://checkmk-host")
        if not site or "/" in site:
            raise ValueError("CHECKMK_SITE must be the site name, e.g. mysite")
        self.site_url = f"{url.rstrip('/')}/{urllib.parse.quote(site)}"
        self.base = f"{self.site_url}/{API}"
        self._inventory = inventory
        self._clock = clock
        self._hosts: dict[str, tuple[str, tuple[str, ...]]] = {}  # name -> (address, parents)
        self._neighbors: list[LinkRecord] = []  # from the last good inventory read
        self._inventory_at: float | None = None
        self.inventory_error: str | None = None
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

    def _get(
        self, path: str, params: list[tuple[str, str]] | None = None, base: str | None = None
    ) -> Any:
        query = f"?{urllib.parse.urlencode(params)}" if params else ""
        req = urllib.request.Request(  # noqa: S310
            f"{base or self.base}{path}{query}",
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
        self._hosts = {}
        services = self._rows("/domain-types/service/collections/all", SERVICE_COLUMNS, NOT_OK)
        address = {}
        out: list[StateRecord] = []
        for h in hosts:
            name = _text(h.get("name"))
            if not name:
                continue
            address[name] = _text(h.get("address"))
            parents = h.get("parents")
            self._hosts[name] = (
                address[name],
                tuple(_text(p) for p in parents if _text(p)) if isinstance(parents, list) else (),
            )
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

    def links(self) -> list[LinkRecord]:
        out = [
            LinkRecord(
                host=name,
                address=addr,
                method="parent",
                neighbor_name=parent,
                neighbor_address=self._hosts.get(parent, ("", ()))[0],
            )
            for name, (addr, parents) in sorted(self._hosts.items())
            for parent in parents
        ]
        if self._inventory:
            now = self._clock()
            if self._inventory_at is None or now - self._inventory_at >= INVENTORY_EVERY_S:
                try:
                    self._neighbors = self._read_inventory()
                    self.inventory_error = None
                except CheckmkError as e:
                    self.inventory_error = str(e)
                    log.warning("inventory not read (links from parents only): %s", e)
                self._inventory_at = now
            out.extend(self._neighbors)
        return out[:MAX_LINKS]

    def _read_inventory(self) -> list[LinkRecord]:
        out: list[LinkRecord] = []
        names = sorted(self._hosts)
        for i in range(0, len(names), INVENTORY_BATCH):
            batch = names[i : i + INVENTORY_BATCH]
            params = [("output_format", "json"), ("request", json.dumps({"hosts": batch}))]
            data = self._get("", params, base=f"{self.site_url}/{INVENTORY}")
            if not isinstance(data, dict) or data.get("result_code", 0) != 0:
                detail = data.get("result") if isinstance(data, dict) else None
                raise CheckmkError(f"Checkmk's inventory answer is an error: {str(detail)[:200]}")
            trees = data.get("result")
            if not isinstance(trees, dict):
                raise CheckmkError("Checkmk's inventory answer has no 'result'")
            for host, tree in sorted(trees.items()):
                addr = self._hosts.get(host, ("", ()))[0]
                for method, row in neighbor_rows(tree):
                    name = _pick(row, NEIGHBOR_NAME)
                    nb_addr = _pick(row, NEIGHBOR_ADDRESS)
                    if not name and not nb_addr:
                        continue
                    out.append(
                        LinkRecord(
                            host=host,
                            address=addr,
                            method=method,  # type: ignore[arg-type]
                            neighbor_name=name[:253],
                            neighbor_address=nb_addr[:64],
                            local_port=_pick(row, LOCAL_PORT)[:120],
                            neighbor_port=_pick(row, NEIGHBOR_PORT)[:120],
                        )
                    )
        return out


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


# --- inventory neighbor rows ---------------------------------------------------------------------
# Checkmk.links() uses the host list the last states() call read; the inventory is read at most
# every INVENTORY_EVERY_S. An inventory that can't be read never fails a poll: parents still go out,
# and `inventory_error` says why (it goes into the provider_health line).

LOCAL_PORT = ("local_port", "local_interface", "local_port_num", "port_local", "interface")
NEIGHBOR_NAME = (
    "neighbour_name",
    "neighbor_name",
    "system_name",
    "sys_name",
    "remote_system_name",
    "device_id",
    "neighbour_id",
    "neighbor_id",
)
NEIGHBOR_PORT = (
    "neighbour_port",
    "neighbor_port",
    "port_id",
    "remote_port",
    "neighbour_port_id",
    "port_description",
)
NEIGHBOR_ADDRESS = ("neighbour_address", "neighbor_address", "management_address", "address")


def _pick(row: dict, keys: tuple[str, ...]) -> str:
    for k in keys:
        if (v := _text(row.get(k))) or isinstance(row.get(k), int):
            return v or str(row[k])
    return ""


def neighbor_rows(tree: Any, path: tuple[str, ...] = ()) -> list[tuple[str, dict]]:
    """(method, row) for every table row under an inventory node whose path names LLDP or CDP.

    Works on both inventory shapes: the structured tree ({"Attributes", "Table": {"Rows"},
    "Nodes"}) and the older nested dicts and lists. The exact node (networking > lldp_cache >
    neighbours, or a vendor plugin's) differs per Checkmk version and plugin: found by name.
    """
    out: list[tuple[str, dict]] = []
    method = next((m for m in ("lldp", "cdp") for p in path if m in p.lower()), None)
    if isinstance(tree, list):
        for item in tree:
            if isinstance(item, dict) and method and not ({"Nodes", "Table"} & item.keys()):
                out.append((method, item))
            elif isinstance(item, dict | list):
                out.extend(neighbor_rows(item, path))
        return out
    if not isinstance(tree, dict):
        return out
    table = tree.get("Table")
    if isinstance(table, dict) and isinstance(table.get("Rows"), list):
        if method:
            out.extend((method, r) for r in table["Rows"] if isinstance(r, dict))
        nodes = tree.get("Nodes")
        if isinstance(nodes, dict):
            for name, node in nodes.items():
                out.extend(neighbor_rows(node, (*path, str(name))))
        return out
    for name, node in tree.items():
        if name in ("Attributes", "Pairs"):
            continue
        if name == "Nodes" and isinstance(node, dict):
            for child, sub in node.items():
                out.extend(neighbor_rows(sub, (*path, str(child))))
        elif isinstance(node, dict | list):
            out.extend(neighbor_rows(node, (*path, str(name))))
    return out
