"""The OpenAI-compatible provider (vLLM and the like): client, tools, Admin page."""

import asyncio
import json
from pathlib import Path

import httpx
import pytest
from cryptography.fernet import Fernet

from app.ai import llm_client, llm_settings
from app.core.config import get_settings
from app.modules.chat import service as chat_service

from .admin.test_admin import URL, anonymous, client, model_replies  # noqa: F401  (fixtures)

KEY = "vllm-key-123"


@pytest.fixture
def openai(monkeypatch):
    for key, value in {
        "LLM_PROVIDER": "openai",
        "LLM_BASE_URL": "http://vllm.lab.internal:8000",
        "LLM_MODEL": "Qwen/Qwen2.5-7B-Instruct",
        "LLM_API_KEY": KEY,
    }.items():
        monkeypatch.setenv(f"MONICOMM_{key}", value)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def serve(monkeypatch, *replies: dict):
    """A fake OpenAI-compatible server: answers in turn, records each request."""
    seen: list[httpx.Request] = []
    queue = list(replies)

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=queue.pop(0))

    real = httpx.AsyncClient
    monkeypatch.setattr(
        llm_client.httpx,
        "AsyncClient",
        lambda *a, **k: real(*a, transport=httpx.MockTransport(handler), **k),
    )
    return seen


def completion(content: str = "", tool_calls: list | None = None) -> dict:
    message: dict = {"role": "assistant", "content": content}
    if tool_calls:
        message["tool_calls"] = tool_calls
    return {"choices": [{"index": 0, "message": message, "finish_reason": "stop"}]}


def test_chat_posts_to_v1_chat_completions_with_the_key(openai, monkeypatch):
    seen = serve(monkeypatch, completion("hi"))
    assert asyncio.run(llm_client.chat([{"role": "user", "content": "x"}])) == "hi"
    req = seen[0]
    assert str(req.url) == "http://vllm.lab.internal:8000/v1/chat/completions"
    assert req.headers["Authorization"] == f"Bearer {KEY}"
    body = json.loads(req.content)
    assert body["model"] == "Qwen/Qwen2.5-7B-Instruct" and body["temperature"] == 0
    assert body["stream"] is False and "tools" not in body


@pytest.mark.parametrize(
    "base", ["http://vllm:8000", "http://vllm:8000/", "http://vllm:8000/v1", "http://vllm:8000/v1/"]
)
def test_the_v1_suffix_is_optional(base):
    assert llm_client.openai_base(base) == "http://vllm:8000/v1"


def test_a_public_address_is_refused_before_any_request(openai, monkeypatch):
    monkeypatch.setenv("MONICOMM_LLM_BASE_URL", "https://api.openai.com")  # airgap: allow
    get_settings.cache_clear()
    seen = serve(monkeypatch)
    with pytest.raises(llm_client.ExternalEndpointError):
        asyncio.run(llm_client.chat([{"role": "user", "content": "x"}]))
    assert seen == []


def test_no_key_no_auth_header(openai, monkeypatch):
    monkeypatch.setenv("MONICOMM_LLM_API_KEY", "")
    get_settings.cache_clear()
    seen = serve(monkeypatch, completion("ok"))
    asyncio.run(llm_client.chat([{"role": "user", "content": "x"}]))
    assert "Authorization" not in seen[0].headers


@pytest.mark.parametrize("reply", [{"choices": []}, {"error": "x"}, {"choices": [{"message": 1}]}])
def test_odd_replies_are_unavailable_and_never_hold_the_key(openai, monkeypatch, reply):
    serve(monkeypatch, reply)
    with pytest.raises(llm_client.LLMUnavailable) as e:
        asyncio.run(llm_client.chat([{"role": "user", "content": "x"}]))
    assert KEY not in str(e.value)


def test_tools_round_trip_in_openai_form(openai, monkeypatch):
    """The model asks for a tool, gets its result tied by id, then answers."""
    call = {
        "id": "chatcmpl-tool-1",
        "type": "function",
        "function": {"name": "netbox__get_device", "arguments": '{"name": "core-sw-01"}'},
    }
    seen = serve(monkeypatch, completion("", [call]), completion("core-sw-01 is in rack 4"))
    tools = [{"type": "function", "function": {"name": "netbox__get_device", "parameters": {}}}]
    messages = [{"role": "user", "content": "where is core-sw-01?"}]
    turn = asyncio.run(llm_client.chat_with_tools(messages, tools))
    assert turn["tool_calls"][0]["id"] == "chatcmpl-tool-1"
    assert turn["tool_calls"][0]["function"]["arguments"] == '{"name": "core-sw-01"}'
    # what the chat service appends next (Ollama shape), sent back in OpenAI's
    messages += [
        {"role": "assistant", "content": "", "tool_calls": turn["tool_calls"]},
        {"role": "tool", "tool_name": "netbox__get_device", "content": "rack 4"},
    ]
    final = asyncio.run(llm_client.chat_with_tools(messages, tools))
    assert final == {"content": "core-sw-01 is in rack 4", "tool_calls": []}
    sent = json.loads(seen[1].content)
    assert sent["tools"] == tools
    assistant, tool = sent["messages"][1], sent["messages"][2]
    assert assistant["tool_calls"][0] == call  # arguments as JSON text, id kept
    assert tool == {"role": "tool", "tool_call_id": "chatcmpl-tool-1", "content": "rack 4"}


def test_ollama_style_calls_without_ids_get_matching_ids():
    out = llm_client._to_openai(
        [
            {"role": "user", "content": "q"},
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {"function": {"name": "a", "arguments": {"x": 1}}},
                    {"function": {"name": "b", "arguments": {}}},
                ],
            },
            {"role": "tool", "tool_name": "a", "content": "1"},
            {"role": "tool", "tool_name": "b", "content": "2"},
        ]
    )
    ids = [c["id"] for c in out[1]["tool_calls"]]
    assert len(set(ids)) == 2
    assert [m["tool_call_id"] for m in out[2:]] == ids
    assert out[1]["tool_calls"][0]["function"]["arguments"] == '{"x": 1}'


def test_the_chat_service_offers_tools_to_an_openai_server(openai, monkeypatch):
    monkeypatch.setattr(chat_service.mcp_tools, "enabled_tools", lambda: [])
    seen = serve(monkeypatch, completion("fine"))
    reply, used = asyncio.run(
        chat_service._answer_with_tools([{"role": "user", "content": "q"}], "openai")
    )
    assert (reply, used) == ("fine", []) and len(seen) == 1
    assert llm_client.is_local(llm_settings.current())


def test_lists_the_models_of_an_openai_server(openai, monkeypatch):
    seen = serve(monkeypatch, {"object": "list", "data": [{"id": "b-model"}, {"id": "a-model"}]})
    models = asyncio.run(llm_client.list_models("http://vllm:8000", "openai", KEY))
    assert models == ["a-model", "b-model"]
    assert str(seen[0].url) == "http://vllm:8000/v1/models"
    assert seen[0].headers["Authorization"] == f"Bearer {KEY}"


# --- Admin page -------------------------------------------------------------------------------

VLLM = {
    "provider": "openai",
    "base_url": "http://vllm.lab.internal:8000/v1",
    "model": "Qwen/Qwen2.5-7B-Instruct",
    "gemini_model": "gemini-3.5-flash-lite",
}


@pytest.fixture
def prod(client, monkeypatch):  # noqa: F811
    monkeypatch.setenv("MONICOMM_ENV", "prod")
    monkeypatch.setenv("MONICOMM_SECRET_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("MONICOMM_LLM_API_KEY", "")
    get_settings.cache_clear()
    return client


def test_prod_admin_sets_an_openai_server_with_an_encrypted_key(prod, tmp_path):
    res = prod.put(URL, json=VLLM | {"llm_key": KEY})
    assert res.status_code == 200
    view = res.json()
    assert view["provider"] == "openai" and view["llm_key_source"] == "saved"
    assert KEY not in json.dumps(view)
    assert KEY not in Path(tmp_path / "llm.json").read_text()  # sealed, not plain
    now = llm_settings.current()
    assert (now.llm_provider, now.llm_api_key) == ("openai", KEY)
    # saving again without a key keeps it; clear_llm_key forgets it
    prod.put(URL, json=VLLM)
    assert llm_settings.current().llm_api_key == KEY
    assert prod.put(URL, json=VLLM | {"clear_llm_key": True}).json()["llm_key_source"] == "none"
    assert llm_settings.current().llm_api_key == ""


def test_a_server_key_needs_the_secret_key(prod, monkeypatch, tmp_path):
    monkeypatch.setenv("MONICOMM_SECRET_KEY", "")
    get_settings.cache_clear()
    res = prod.put(URL, json=VLLM | {"llm_key": KEY})
    assert (res.status_code, res.json()["detail"]) == (400, "secret_key_missing")
    assert not (tmp_path / "llm.json").exists()


def test_prod_connection_test_and_model_list_for_an_openai_server(prod, monkeypatch):
    seen = model_replies(monkeypatch, httpx.Response(200, json=completion("ok")))
    assert prod.post(f"{URL}/test", json=VLLM | {"llm_key": KEY}).json() == {
        "ok": True,
        "error": None,
    }
    assert str(seen[0].url) == "http://vllm.lab.internal:8000/v1/chat/completions"
    assert seen[0].headers["Authorization"] == f"Bearer {KEY}"
    assert prod.get(URL).json()["saved"] is False  # a test saves nothing

    seen = model_replies(monkeypatch, httpx.Response(200, json={"data": [{"id": "m1"}]}))
    res = prod.post(
        f"{URL}/models", json={"base_url": VLLM["base_url"], "provider": "openai", "llm_key": KEY}
    )
    assert res.json() == {"models": ["m1"], "error": None}
    assert str(seen[0].url) == "http://vllm.lab.internal:8000/v1/models"


def test_a_rejected_key_is_explained(prod, monkeypatch):
    model_replies(monkeypatch, httpx.Response(401, json={"error": "bad key"}))
    res = prod.post(f"{URL}/test", json=VLLM | {"llm_key": "wrong"})
    assert res.json() == {"ok": False, "error": "key_rejected"}
