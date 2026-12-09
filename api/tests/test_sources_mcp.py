"""Admin data sources (collectors, devices, built-in syslog / SNMP) and MCP (client and server)."""

import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from mcp import Client
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from app.ai import llm_client, mcp_tools
from app.core import auth, ingest_status, inventory, live_snmp, users
from app.core.config import get_settings
from app.main import app
from app.modules import mcp_server

PASSWORD = "correct-horse-1"


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setitem(users.SCRYPT, "n", 16)
    for key, value in {
        "ENV": "dev",
        "DEMO_DATA": "true",
        "AUTH_PROVIDER": "local",
        "USERS_FILE": str(tmp_path / "users.json"),
        "CONFIG_DIR": str(tmp_path / "config"),
        "INVESTIGATOR_INGEST_DIR": str(tmp_path / "ingest"),
        "INVESTIGATOR_DATA_DIR": str(tmp_path / "investigator"),
        "SECRET_KEY": Fernet.generate_key().decode(),
        "LLM_PROVIDER": "ollama",
    }.items():
        monkeypatch.setenv(f"MONICOMM_{key}", value)
    get_settings.cache_clear()
    auth._sessions.clear()
    ingest_status._cache.clear()
    live_snmp.clear_cache()
    users.add(get_settings(), users.NewUser(name="admin", role="admin", password=PASSWORD))
    with TestClient(app) as c:
        c.post("/api/v1/auth/session", json={"name": "admin", "password": PASSWORD})
        yield c
    auth._sessions.clear()
    get_settings.cache_clear()


def ingest(tmp_path: Path, file: str, *events: dict) -> None:
    day = tmp_path / "ingest" / datetime.now(UTC).strftime("%Y-%m-%d")
    day.mkdir(parents=True, exist_ok=True)
    with (day / file).open("a", encoding="utf-8") as f:
        f.writelines(json.dumps(e) + "\n" for e in events)
    ingest_status._cache.clear()
    live_snmp.clear_cache()


# Collectors


def test_collectors_are_registered_with_a_token_shown_once(client):
    url = "/api/v1/admin/collectors"
    res = client.post(url, json={"id": "moni-snmp-01", "name": "SNMP 1", "kind": "snmp"})
    assert res.status_code == 201
    token = res.json()["token"]
    assert token and "token_hash" not in res.json()["collector"]
    listed = client.get(url).json()
    assert listed["collectors"][0]["has_token"] and token not in json.dumps(listed)
    assert (
        client.post(url, json={"id": "moni-snmp-01", "name": "x", "kind": "snmp"}).status_code
        == 409
    )
    new = client.post(f"{url}/moni-snmp-01/token").json()["token"]
    assert new != token and inventory.collector_for_token(token) is None
    assert inventory.collector_for_token(new).id == "moni-snmp-01"


def test_the_snmp_collector_pulls_only_its_devices(client):
    token = client.post(
        "/api/v1/admin/collectors", json={"id": "moni-snmp-01", "name": "S", "kind": "snmp"}
    ).json()["token"]
    devices = "/api/v1/admin/devices"
    mine = {"name": "core-sw-01", "ip": "10.0.0.1", "vendor": "cisco", "role": "switch"}
    client.post(devices, json=mine | {"poller": "moni-snmp-01", "credential_profile": "ro"})
    client.post(devices, json=mine | {"name": "other", "ip": "10.0.0.2", "poller": ""})
    client.cookies.clear()  # the collector has no session, only its token
    targets = "/api/v1/collectors/targets"
    assert client.get(targets).status_code == 401
    assert client.get(targets, headers={"Authorization": "Bearer nope"}).status_code == 401
    csv = client.get(targets, headers={"Authorization": f"Bearer {token}"}).text
    assert csv == "name,ip,vendor,role,credential_profile\ncore-sw-01,10.0.0.1,cisco,switch,ro\n"


def test_a_collector_with_devices_cant_be_removed(client):
    client.post("/api/v1/admin/collectors", json={"id": "s1", "name": "S", "kind": "snmp"})
    client.post("/api/v1/admin/devices", json={"name": "d", "ip": "10.0.0.9", "poller": "s1"})
    assert client.delete("/api/v1/admin/collectors/s1").json()["detail"] == "in_use"


def test_once_a_collector_is_registered_others_are_ignored(client, tmp_path):
    row = {
        "measurement": "snmp_system",
        "tags": {"source": "10.0.0.1", "sysName": "r1", "index": "0"},
    }
    row |= {"fields": {"sysUpTime": 100}, "source_ip": "10.0.0.1", "polled_at": 1}
    lines = [json.dumps(row | {"collector_id": cid}) for cid in ("known", "rogue")]
    assert {d.name for d in live_snmp.build(lines, now=1)} == {"r1"}
    assert live_snmp.build([lines[1]], now=1, allowed=frozenset({"known"})) == []
    assert inventory.allowed_collectors() is None  # nothing registered: everything counts
    client.post("/api/v1/admin/collectors", json={"id": "known", "name": "K", "kind": "snmp"})
    assert inventory.allowed_collectors() == {"known"}


def test_collector_health_and_unregistered_senders(client, tmp_path):
    client.post(
        "/api/v1/admin/collectors", json={"id": "moni-syslog-01", "name": "S", "kind": "syslog"}
    )
    now = "2099-01-01T00:00:00Z"
    ingest(
        tmp_path,
        "syslog.jsonl",
        {"collector_id": "moni-syslog-01", "source_ip": "10.0.0.1", "received_at": now, "raw": "x"},
        {"collector_id": "stranger", "source_ip": "10.0.0.2", "received_at": now, "raw": "y"},
    )
    body = client.get("/api/v1/admin/collectors").json()
    assert body["collectors"][0]["health"] == "ok" and body["collectors"][0]["events"] == 1
    assert [u["id"] for u in body["unknown"]] == ["stranger"]
    assert body["filtering"] is True


# Devices


@pytest.mark.parametrize(
    ("body", "detail"),
    [
        ({"name": "a,b", "ip": "10.0.0.1"}, None),  # a comma would break the collector's CSV
        ({"name": "a", "ip": "not-an-ip"}, "invalid_ip"),
        ({"name": "a", "ip": "10.0.0.1", "poller": "nobody"}, "unknown_poller"),
        ({"name": "a", "ip": "10.0.0.1", "credential_profile": "ro;rm"}, None),
    ],
)
def test_bad_devices_are_refused(client, body, detail):
    res = client.post("/api/v1/admin/devices", json=body)
    assert res.status_code == 422
    if detail:
        assert res.json()["detail"] == detail


def test_admin_only(client):
    client.cookies.clear()
    for url in ("/api/v1/admin/collectors", "/api/v1/admin/devices", "/api/v1/admin/mcp/servers"):
        assert client.get(url).status_code == 401


# MCP: servers the Chat AI may use

tool_server = MCPServer(name="lab")


@tool_server.tool(annotations=ToolAnnotations(readOnlyHint=True))
def device_owner(ip: str) -> str:
    """Who owns a device."""
    return f"{ip} belongs to the NOC"


@tool_server.tool()
def reboot(ip: str) -> str:
    """Reboots a device (not read-only)."""
    return "rebooted"


@pytest.fixture
def lab(client, monkeypatch):
    monkeypatch.setattr(mcp_tools, "connect", lambda url, token: Client(tool_server))
    client.post(
        "/api/v1/admin/mcp/servers",
        json={"id": "lab", "name": "Lab", "url": "http://mcp.lab.internal/mcp"},
    )
    return client


def test_only_read_only_tools_can_be_turned_on(lab):
    assert lab.post(
        "/api/v1/admin/mcp/test", json={"url": "http://mcp.lab.internal/mcp"}
    ).json() == {
        "ok": True,
        "tools": 2,
        "read_only": 1,
    }
    server = lab.post("/api/v1/admin/mcp/servers/lab/refresh").json()["server"]
    tools = {t["name"]: t for t in server["tools"]}
    assert tools["device_owner"]["read_only"] and not tools["reboot"]["read_only"]
    url = "/api/v1/admin/mcp/servers/lab/tools"
    assert lab.put(f"{url}/reboot", json={"enabled": True}).json()["detail"] == "not_read_only"
    assert lab.put(f"{url}/device_owner", json={"enabled": True}).status_code == 200
    on = lab.post("/api/v1/admin/mcp/servers/lab/refresh").json()["server"]["tools"]
    assert [t["name"] for t in on if t["enabled"]] == ["device_owner"]  # kept after a refresh


def test_mcp_servers_must_be_inside_the_closed_network(lab):
    res = lab.post(
        "/api/v1/admin/mcp/servers", json={"id": "x", "name": "X", "url": "https://mcp.example.com"}
    )
    assert res.json()["detail"] == "external_url"


def test_a_not_enabled_tool_is_never_called(lab):
    lab.post("/api/v1/admin/mcp/servers/lab/refresh")
    server = mcp_tools.servers.load()[0]
    reboot_tool = next(t for t in server.tools if t.name == "reboot")
    reboot_tool.enabled = True  # even if the file said so: not read-only, not called
    assert asyncio.run(mcp_tools.call(server, reboot_tool, {"ip": "10.0.0.1"})) == (
        False,
        "tool not allowed",
    )


def test_chat_ai_uses_an_enabled_tool(lab, monkeypatch):
    lab.post("/api/v1/admin/mcp/servers/lab/refresh")
    lab.put("/api/v1/admin/mcp/servers/lab/tools/device_owner", json={"enabled": True})
    turns = iter(
        [
            {
                "content": "",
                "tool_calls": [
                    {"function": {"name": "lab__device_owner", "arguments": {"ip": "10.0.0.1"}}}
                ],
            },
            {"content": "10.0.0.1 belongs to the NOC (tool device_owner).", "tool_calls": []},
        ]
    )
    seen = []

    async def fake_turn(messages, tools):
        seen.append([m["role"] for m in messages])
        assert [t["function"]["name"] for t in tools] == ["lab__device_owner"]
        return next(turns)

    monkeypatch.setattr(llm_client, "chat_with_tools", fake_turn)
    res = lab.post(
        "/api/v1/chat", json={"messages": [{"role": "user", "content": "who owns 10.0.0.1?"}]}
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert "NOC" in body["reply"]
    assert body["tools"] == [{"server": "Lab", "tool": "device_owner", "ok": True}]
    assert seen[1][-1] == "tool"


# MCP: Monicomm's own server


def test_monicomm_mcp_needs_a_token(client):
    client.cookies.clear()
    init = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
    assert client.post("/api/v1/mcp/", json=init).status_code == 401
    assert (
        client.post("/api/v1/mcp/", json=init, headers={"Authorization": "Bearer x"}).status_code
        == 401
    )


def test_access_tokens_are_shown_once(client):
    made = client.post("/api/v1/admin/mcp/tokens", json={"name": "copilot"}).json()
    assert made["token"].startswith("mcm_") and mcp_server.valid(made["token"])
    assert "token" not in client.get("/api/v1/admin/mcp/tokens").json()[0]
    assert client.delete(f"/api/v1/admin/mcp/tokens/{made['id']}").status_code == 204
    assert not mcp_server.valid(made["token"])


def test_monicomm_mcp_tools_are_read_only_and_return_data(client):
    async def run():
        async with Client(mcp_server.server) as c:
            tools = (await c.list_tools()).tools
            devices = await c.call_tool("list_devices", {"status": "offline"})
            return tools, devices

    tools, devices = asyncio.run(run())
    assert {t.name for t in tools} == {
        "list_devices",
        "get_device",
        "list_events",
        "list_incidents",
        "get_incident",
        "network_map",
    }
    assert all(t.annotations and t.annotations.read_only_hint for t in tools)
    assert not devices.is_error and json.loads(devices.content[0].text)["source"] == "demo"


def test_devices_and_collectors_can_be_changed_and_removed(client):
    client.post("/api/v1/admin/collectors", json={"id": "s1", "name": "S", "kind": "snmp"})
    changed = client.put(
        "/api/v1/admin/collectors/s1", json={"name": "SNMP VM", "kind": "snmp", "enabled": False}
    ).json()
    assert (changed["name"], changed["enabled"], changed["health"]) == ("SNMP VM", False, "never")
    devices = "/api/v1/admin/devices"
    first = client.post(devices, json={"name": "a", "ip": "10.0.0.1", "poller": "s1"}).json()
    client.post(devices, json={"name": "b", "ip": "10.0.0.2"})
    clash = client.put(f"{devices}/{first['id']}", json={"name": "a", "ip": "10.0.0.2"})
    assert clash.json()["detail"] == "exists"
    moved = client.put(f"{devices}/{first['id']}", json={"name": "a2", "ip": "10.0.0.3"}).json()
    assert (moved["name"], moved["ip"], moved["poller"]) == ("a2", "10.0.0.3", "")
    assert client.delete(f"{devices}/{first['id']}").status_code == 204
    assert [d["name"] for d in client.get(devices).json()["devices"]] == ["b"]
    assert client.delete("/api/v1/admin/collectors/s1").status_code == 204
    assert client.delete("/api/v1/admin/collectors/s1").json()["detail"] == "not_found"


def test_mcp_server_tokens_are_stored_encrypted(lab, monkeypatch):
    url = "/api/v1/admin/mcp/servers"
    saved = lab.put(
        f"{url}/lab", json={"name": "Lab", "url": "http://mcp.lab.internal/mcp", "token": "t0ken-1"}
    ).json()
    assert saved["has_token"] and "token" not in saved
    stored = Path(get_settings().config_dir, "mcp-servers.json").read_text("utf-8")
    assert "t0ken-1" not in stored
    from app.core import secret_box

    assert secret_box.unseal(mcp_tools.servers.load()[0].token) == "t0ken-1"
    seen = []
    monkeypatch.setattr(
        mcp_tools, "connect", lambda u, token: seen.append(token) or Client(tool_server)
    )
    lab.post("/api/v1/admin/mcp/test", json={"url": "http://mcp.lab.internal/mcp", "id": "lab"})
    assert seen == ["t0ken-1"]  # the saved token is used when none is typed
    moved = lab.put(f"{url}/lab", json={"name": "Lab", "url": "http://other.lab.internal/mcp"})
    assert moved.json()["tools"] == []  # another server: its tools must be turned on again
    monkeypatch.setenv("MONICOMM_SECRET_KEY", "")
    get_settings.cache_clear()
    no_key = lab.post(url, json={"id": "x", "name": "X", "url": "http://x.internal", "token": "t"})
    assert no_key.json()["detail"] == "secret_key_missing"
    assert lab.delete(f"{url}/lab").status_code == 204


def test_an_unreachable_mcp_server_is_reported(lab, monkeypatch):
    def down(url, token):
        raise ConnectionError("no route")

    monkeypatch.setattr(mcp_tools, "connect", down)
    test = lab.post("/api/v1/admin/mcp/test", json={"url": "http://mcp.lab.internal/mcp"})
    assert test.json() == {"ok": False, "error": "unreachable"}
    assert lab.post("/api/v1/admin/mcp/servers/lab/refresh").json()["error"] == "unreachable"


def test_monicomm_mcp_answers_over_http_with_a_token(client):
    token = client.post("/api/v1/admin/mcp/tokens", json={"name": "lab"}).json()["token"]
    client.cookies.clear()  # no session: the token alone gets in
    res = client.post(
        "/api/v1/mcp/",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": "2025-06-18",
        },
    )
    assert res.status_code == 200, res.text
    names = {t["name"] for t in res.json()["result"]["tools"]}
    assert "list_devices" in names


def test_monicomm_mcp_tools_cover_every_page(client):
    async def run():
        async with Client(mcp_server.server) as c:
            first = json.loads((await c.call_tool("list_devices", {})).content[0].text)["items"][0]
            out = {}
            for name, args in [
                ("get_device", {"device_id": first["id"]}),
                ("list_events", {"severity": "critical"}),
                ("list_incidents", {}),
                ("get_incident", {"incident_id": "nope"}),
                ("network_map", {}),
            ]:
                out[name] = json.loads((await c.call_tool(name, args)).content[0].text)
            return out

    out = asyncio.run(run())
    assert out["get_device"]["device"]["id"]
    assert out["list_events"]["source"] == "demo"
    assert out["list_incidents"] == {"items": [], "total": 0}
    assert out["get_incident"] == {"error": "not_found"}
    assert out["network_map"]["links"]


def test_devices_take_a_typed_vendor_and_role_which_then_stay_listed(client):
    devices = "/api/v1/admin/devices"
    body = {"name": "fw-1", "ip": "10.0.0.7", "vendor": " Fortinet ", "role": "waf"}
    made = client.post(devices, json=body).json()
    assert (made["vendor"], made["role"]) == ("fortinet", "waf")
    listed = client.get(devices).json()
    assert listed["vendors"] == ["cisco", "juniper", "other", "fortinet"]
    assert listed["roles"][-1] == "waf" and listed["roles"][0] == "switch"
    for bad in ("palo alto", "a,b", 'q"x', "a|b", "x" * 33):  # the collector splits its CSV plainly
        res = client.post(devices, json=body | {"ip": "10.0.0.8", "vendor": bad})
        assert res.status_code == 422


def test_devices_are_imported_from_csv_with_per_row_results(client):
    client.post("/api/v1/admin/collectors", json={"id": "s1", "name": "S", "kind": "snmp"})
    client.post("/api/v1/admin/devices", json={"name": "old", "ip": "10.0.0.1"})
    text = "\n".join(
        [
            "Name,IP,Vendor,Role,credential_profile",
            "# copied from the collector's inventory/devices.csv",
            "old-again,10.0.0.1,cisco,switch,ro",  # already listed: skipped
            "core-2,10.0.0.2,Cisco,router,ro",
            "",
            "dup,10.0.0.2,cisco,router,",  # same IP as the row above: skipped
            "bad-ip,10.0.0.300,cisco,switch,",
            "bad name!,10.0.0.4,cisco,switch,",
            "fw-1,10.0.0.5,fortinet,firewall",  # a typed vendor is fine
        ]
    )
    res = client.post("/api/v1/admin/devices/import", json={"csv": text, "poller": "s1"}).json()
    assert res["added"] == 2
    assert res["skipped"] == [{"line": 3, "ip": "10.0.0.1"}, {"line": 6, "ip": "10.0.0.2"}]
    assert res["errors"] == [
        {"line": 7, "error": "invalid_ip"},
        {"line": 8, "error": "invalid_name"},
    ]
    listed = {d["ip"]: d for d in client.get("/api/v1/admin/devices").json()["devices"]}
    assert listed["10.0.0.2"]["poller"] == "s1" and listed["10.0.0.2"]["vendor"] == "cisco"
    assert listed["10.0.0.5"]["vendor"] == "fortinet"

    imp = "/api/v1/admin/devices/import"
    assert client.post(imp, json={"csv": "host,addr\nx,1"}).json()["detail"] == "missing_columns"
    rows = "name,ip\n" + "".join(f"d{i},10.1.{i // 250}.{i % 250 + 1}\n" for i in range(2001))
    assert client.post(imp, json={"csv": rows}).json()["detail"] == "too_many_rows"
    bad = {"csv": "name,ip\na,10.0.0.9", "poller": "nobody"}
    assert client.post(imp, json=bad).json()["detail"] == "unknown_poller"
    row_poller = client.post(imp, json={"csv": "name,ip,poller\na,10.0.0.9,nobody"}).json()
    assert row_poller["errors"] == [{"line": 2, "error": "unknown_poller"}]
