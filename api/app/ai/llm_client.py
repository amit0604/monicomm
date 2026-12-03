"""The single gateway to the local LLM (PROJECT.md section 3, AI design rule 1).

Every feature calls the model through this module. It only talks to hosts inside the
closed network: a public LLM endpoint is refused before any request is made.

DEV-ONLY EXCEPTION (PROJECT.md decision log): MONICOMM_LLM_PROVIDER=gemini sends prompts to
Google AI Studio for local development without a GPU. It only works when MONICOMM_ENV=dev, the
key comes from the local .env (never git), and the Docker api container can't reach it anyway
(internal network). Never enable it on the closed network.
"""

import httpx

from app.ai import llm_settings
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
    if settings.llm_provider != "ollama":
        raise LLMUnavailable(f"Unknown LLM provider {settings.llm_provider!r}")
    return (await _ollama(messages, settings))["content"]


async def list_models(base_url: str) -> list[str]:
    """The models an Ollama server has, for the Admin page to choose from."""
    url = f"{validate_llm_url(base_url).rstrip('/')}/api/tags"  # guard runs before any request
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.get(url)
            resp.raise_for_status()
            return sorted(str(m["name"]) for m in resp.json()["models"])
    except (httpx.HTTPError, KeyError, TypeError, ValueError) as e:
        raise LLMUnavailable(f"Listing models failed: {type(e).__name__}") from e


async def chat_with_tools(messages: list[dict], tools: list[dict]) -> dict:
    """One model turn that may ask for tools: {"content": str, "tool_calls": [...]}.

    Local model (Ollama) only: tools can carry live network data, which never goes to a cloud model.
    """
    settings = llm_settings.current()
    if settings.llm_provider != "ollama":
        raise LLMUnavailable("Tools need the local model")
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
        async with httpx.AsyncClient(timeout=settings.llm_timeout_s) as client:
            resp = await client.post(url, json=body)
            resp.raise_for_status()
            message = resp.json()["message"]
            if not isinstance(message.get("content", ""), str):
                raise TypeError("content")
            return message
    except (httpx.HTTPError, KeyError, TypeError, ValueError, AttributeError) as e:
        raise LLMUnavailable(f"LLM call failed: {e}") from e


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
        async with httpx.AsyncClient(timeout=settings.llm_timeout_s) as client:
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
