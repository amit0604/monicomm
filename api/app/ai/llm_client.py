"""The single gateway to the local LLM (PROJECT.md section 3, AI design rule 1).

Every feature calls the model through this module. It only talks to hosts inside the
closed network: a public LLM endpoint is refused before any request is made.

Two kinds of local server: "ollama" (Ollama's /api/chat) and "openai" (any OpenAI-compatible
server, such as vLLM, llama.cpp's server or LM Studio: /v1/chat/completions, /v1/models). Callers
see one shape: Ollama's (tool call arguments as objects); this module translates for "openai".

DEV-ONLY EXCEPTION (PROJECT.md decision log): MONICOMM_LLM_PROVIDER=gemini sends prompts to
Google AI Studio for local development without a GPU. It only works when MONICOMM_ENV=dev, the
key comes from the local .env (never git), and the Docker api container can't reach it anyway
(internal network). Never enable it on the closed network.
"""

import json

import httpx

from app.ai import llm_settings
from app.core import trust
from app.core.airgap import ExternalEndpointError, check_url
from app.core.config import Settings

__all__ = [
    "ExternalEndpointError",
    "LLMUnavailable",
    "chat",
    "chat_with_tools",
    "list_models",
    "model_name",
    "validate_llm_url",
]


class LLMUnavailable(RuntimeError):
    """Raised when the model server can't be reached or returns an error."""


def validate_llm_url(url: str) -> str:
    return check_url(url, {"http", "https"}, "LLM")


def llm_base_url(settings: Settings | None = None) -> str:
    return validate_llm_url((settings or llm_settings.current()).llm_base_url)


# dev-only, see module docstring
GEMINI_HOST = "https://generativelanguage.googleapis.com"  # airgap: allow
GEMINI_URL = GEMINI_HOST + "/v1beta/models/{model}:generateContent"


def is_local(settings: Settings) -> bool:
    """A model server inside the closed network: may see live data and use tools."""
    return settings.llm_provider in llm_settings.LOCAL


def model_name(settings: Settings | None = None) -> str:
    """The model that `chat()` uses right now, for "answered by" labels."""
    settings = settings or llm_settings.current()
    return settings.gemini_model if settings.llm_provider == "gemini" else settings.llm_model


async def chat(messages: list[dict], settings: Settings | None = None) -> str:
    """Send a chat to the configured model and return the reply text.

    `settings` is only for the Admin page, to test a connection before saving it.
    """
    settings = settings or llm_settings.current()
    if settings.llm_provider == "gemini":
        return await _gemini_chat(messages, settings)
    if settings.llm_provider == "openai":
        return (await _openai(messages, settings))["content"]
    if settings.llm_provider != "ollama":
        raise LLMUnavailable(f"Unknown LLM provider {settings.llm_provider!r}")
    return (await _ollama(messages, settings))["content"]


def openai_base(base_url: str) -> str:
    """`http://vllm:8000` and `http://vllm:8000/v1` both mean the server's /v1 API."""
    base = validate_llm_url(base_url).rstrip("/")  # guard runs before any request
    return base if base.endswith("/v1") else f"{base}/v1"


def _auth(api_key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {api_key}"} if api_key else {}


async def list_models(base_url: str, provider: str = "ollama", api_key: str = "") -> list[str]:
    """The models a local server has, for the Admin page to choose from."""
    if provider == "openai":
        url, headers = f"{openai_base(base_url)}/models", _auth(api_key)
    else:
        url, headers = f"{validate_llm_url(base_url).rstrip('/')}/api/tags", {}
    try:
        async with httpx.AsyncClient(timeout=10, verify=trust.verify()) as client:
            resp = await client.get(url, headers=headers)
            resp.raise_for_status()
            data = resp.json()
            if provider == "openai":
                return sorted(str(m["id"]) for m in data["data"])
            return sorted(str(m["name"]) for m in data["models"])
    except (httpx.HTTPError, KeyError, TypeError, ValueError) as e:
        raise LLMUnavailable(f"Listing models failed: {type(e).__name__}") from e


async def chat_with_tools(messages: list[dict], tools: list[dict]) -> dict:
    """One model turn that may ask for tools: {"content": str, "tool_calls": [...]}.

    Local model only (Ollama or OpenAI-compatible): tools can carry live network data, which never
    goes to a cloud model.
    """
    settings = llm_settings.current()
    if not is_local(settings):
        raise LLMUnavailable("Tools need the local model")
    if settings.llm_provider == "openai":
        message = await _openai(messages, settings, tools)
    else:
        message = await _ollama(messages, settings, tools)
    calls = message.get("tool_calls") if isinstance(message.get("tool_calls"), list) else []
    return {"content": str(message.get("content") or ""), "tool_calls": calls}


async def _ollama(
    messages: list[dict], settings: Settings, tools: list[dict] | None = None
) -> dict:
    url = f"{llm_base_url(settings)}/api/chat"  # guard runs before any request
    body = {
        "model": settings.llm_model,
        "messages": messages,
        "stream": False,
        "options": {"temperature": 0},
    }
    if tools:
        body["tools"] = tools
    try:
        async with httpx.AsyncClient(
            timeout=settings.llm_timeout_s, verify=trust.verify()
        ) as client:
            resp = await client.post(url, json=body)
            resp.raise_for_status()
            message = resp.json()["message"]
            if not isinstance(message.get("content", ""), str):
                raise TypeError("content")
            return message
    except (httpx.HTTPError, KeyError, TypeError, ValueError, AttributeError) as e:
        raise LLMUnavailable(f"LLM call failed: {e}") from e


def _to_openai(messages: list[dict]) -> list[dict]:
    """Ollama-shaped history -> OpenAI's: tool call arguments as JSON text, tool results tied to
    their call by id (OpenAI needs `tool_call_id`; Ollama names the tool instead)."""
    out: list[dict] = []
    pending: list[str] = []  # ids of the last assistant turn's calls, matched in order
    for m in messages:
        if m.get("role") == "assistant" and m.get("tool_calls"):
            calls = []
            for i, call in enumerate(m["tool_calls"]):
                fn = call.get("function") or {}
                args = fn.get("arguments", {})
                calls.append(
                    {
                        "id": str(call.get("id") or f"call_{len(out)}_{i}"),
                        "type": "function",
                        "function": {
                            "name": str(fn.get("name", "")),
                            "arguments": args if isinstance(args, str) else json.dumps(args),
                        },
                    }
                )
            pending = [c["id"] for c in calls]
            out.append(
                {"role": "assistant", "content": m.get("content") or "", "tool_calls": calls}
            )
        elif m.get("role") == "tool":
            call_id = m.get("tool_call_id") or (pending.pop(0) if pending else "call_unknown")
            out.append({"role": "tool", "tool_call_id": str(call_id), "content": m["content"]})
        else:
            out.append({"role": m["role"], "content": m["content"]})
    return out


def _from_openai(message: dict) -> dict:
    """OpenAI's reply message -> the shape callers use (the call id kept)."""
    content = message.get("content") or ""
    if not isinstance(content, str):
        raise TypeError("content")
    calls = []
    for call in message.get("tool_calls") or []:
        fn = call.get("function") or {}
        args = fn.get("arguments", {})
        if isinstance(args, str) and not args.strip():
            args = {}  # JSON text stays text: the caller parses it and refuses what isn't JSON
        calls.append(
            {"id": call.get("id"), "function": {"name": fn.get("name"), "arguments": args}}
        )
    return {"content": content, "tool_calls": calls}


async def _openai(
    messages: list[dict], settings: Settings, tools: list[dict] | None = None
) -> dict:
    url = f"{openai_base(settings.llm_base_url)}/chat/completions"  # guard runs before any request
    body: dict = {
        "model": settings.llm_model,
        "messages": _to_openai(messages),
        "stream": False,
        "temperature": 0,
    }
    if tools:
        body["tools"] = tools  # Ollama and OpenAI take the same {"type": "function", ...} list
    try:
        async with httpx.AsyncClient(
            timeout=settings.llm_timeout_s, verify=trust.verify()
        ) as client:
            resp = await client.post(url, json=body, headers=_auth(settings.llm_api_key))
            resp.raise_for_status()
            return _from_openai(resp.json()["choices"][0]["message"])
    except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError, AttributeError) as e:
        # never echo the request: it carries the key header
        raise LLMUnavailable(f"LLM call failed: {type(e).__name__}") from e


async def _gemini_chat(messages: list[dict], settings: Settings) -> str:
    if settings.env != "dev":
        raise ExternalEndpointError("The gemini provider is dev-only. Monicomm is air-gapped.")
    if not settings.gemini_api_key:
        raise LLMUnavailable("MONICOMM_GEMINI_API_KEY is not set")
    system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
    body = {
        "contents": [
            {
                "role": "model" if m["role"] == "assistant" else "user",
                "parts": [{"text": m["content"]}],
            }
            for m in messages
            if m["role"] != "system"
        ],
        "generationConfig": {"temperature": 0},
    }
    if system:
        body["systemInstruction"] = {"parts": [{"text": system}]}
    try:
        async with httpx.AsyncClient(
            timeout=settings.llm_timeout_s, verify=trust.verify()
        ) as client:
            resp = await client.post(
                GEMINI_URL.format(model=settings.gemini_model),
                json=body,
                headers={"x-goog-api-key": settings.gemini_api_key},  # header, never in the URL
            )
            resp.raise_for_status()
            return resp.json()["candidates"][0]["content"]["parts"][0]["text"]
    except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError) as e:
        # don't echo the request (it carries the key header); status + type is enough
        raise LLMUnavailable(f"Gemini call failed: {type(e).__name__}") from e
