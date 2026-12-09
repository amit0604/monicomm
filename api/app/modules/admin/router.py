"""Admin page API: /api/v1/admin/llm, the Chat AI model connection. Signed-in admins only.

Every environment: the local model server (Ollama, or an OpenAI-compatible server such as vLLM), its
address, model and, for an OpenAI-compatible server, an optional API key (saved encrypted), and the
models that server has. Dev only: the Gemini provider and its API key. Keys are write-only: no reply
ever contains one.
"""

import logging
from typing import Annotated, Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, SecretStr, field_validator

from app.ai import llm_client, llm_settings
from app.core import auth, secret_box
from app.core.config import Settings, get_settings

log = logging.getLogger(__name__)
MODEL_NAME = r"^[A-Za-z0-9][A-Za-z0-9._:/-]*$"  # ollama: "qwen2.5:7b", "library/name"
GEMINI_NAME = r"^[A-Za-z0-9][A-Za-z0-9._-]*$"  # goes into a URL path


def require_admin(request: Request) -> auth.User:
    """Closed when login is off: without login anyone could change the key."""
    if not auth.check_settings(get_settings()):
        raise HTTPException(403, "login_off")
    user = auth.session_user(request)
    if user is None:
        raise HTTPException(401, "unauthenticated")
    if user.role != "admin":
        raise HTTPException(403, "admin_only")
    return user


AdminDep = Annotated[auth.User, Depends(require_admin)]


class LLMForm(BaseModel):
    provider: Literal["ollama", "openai", "gemini"]
    base_url: str = Field(min_length=1, max_length=300)
    model: str = Field(max_length=100, pattern=MODEL_NAME)
    gemini_model: str = Field(max_length=100, pattern=GEMINI_NAME)
    api_key: SecretStr | None = None  # Gemini's key. None = keep the current key
    llm_key: SecretStr | None = None  # the OpenAI-compatible server's key. None = keep it
    clear_llm_key: bool = False  # forget the saved server key (a server without --api-key)

    @field_validator("api_key", "llm_key")
    @classmethod
    def printable(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None:
            key = value.get_secret_value()
            if not 0 < len(key) <= 500 or not all("!" <= c <= "~" for c in key):
                raise ValueError("invalid key")
        return value


class LLMView(BaseModel):
    provider: str
    base_url: str
    model: str
    gemini_model: str
    key_source: Literal["none", "env", "saved"]
    saved: bool  # False = everything comes from .env
    dev: bool  # Gemini and its key can be chosen
    llm_key_source: Literal["none", "env", "saved"] = "none"  # the OpenAI-compatible server's key
    secret_key: bool = True  # MONICOMM_SECRET_KEY is set, so a server key can be saved


class ModelsForm(BaseModel):
    base_url: str = Field(min_length=1, max_length=300)
    provider: Literal["ollama", "openai"] = "ollama"
    llm_key: SecretStr | None = None  # None = the saved or .env key


class ModelList(BaseModel):
    models: list[str]
    error: Literal["unavailable"] | None = None


class CheckResult(BaseModel):
    ok: bool
    error: (
        Literal["key_missing", "key_rejected", "model_not_found", "rate_limited", "unavailable"]
        | None
    ) = None


def _view() -> LLMView:
    saved = llm_settings.load(get_settings())
    now = llm_settings.current()
    key_source: Literal["none", "env", "saved"] = "env" if now.gemini_api_key else "none"
    if saved and saved.gemini_api_key:
        key_source = "saved"
    llm_key_source: Literal["none", "env", "saved"] = "none"
    if saved and saved.llm_api_key and secret_box.unseal(saved.llm_api_key):
        llm_key_source = "saved"
    elif get_settings().llm_api_key:
        llm_key_source = "env"
    return LLMView(
        provider=now.llm_provider,
        base_url=now.llm_base_url,
        model=now.llm_model,
        gemini_model=now.gemini_model,
        key_source=key_source,
        saved=saved is not None,
        dev=llm_settings.dev(get_settings()),
        llm_key_source=llm_key_source,
        secret_key=secret_box.available(),
    )


def _checked_url(url: str) -> str:
    try:
        return llm_client.validate_llm_url(url.strip()).rstrip("/")
    except ValueError:  # ExternalEndpointError, or a URL that can't be parsed
        raise HTTPException(400, "external_url") from None


def _from_form(form: LLMForm) -> tuple[Settings, llm_settings.SavedLLM]:
    settings = get_settings()
    if not llm_settings.dev(settings) and (form.provider == "gemini" or form.api_key):
        raise HTTPException(403, "dev_only")  # a cloud model and its key: developer machines only
    base_url = _checked_url(form.base_url)
    before = llm_settings.load(settings)
    key = form.api_key.get_secret_value() if form.api_key else ""
    server_key = form.llm_key.get_secret_value() if form.llm_key else ""
    if server_key:
        try:
            sealed = secret_box.seal(server_key)
        except secret_box.SecretKeyMissing:
            raise HTTPException(400, "secret_key_missing") from None
    else:
        sealed = "" if form.clear_llm_key else (before.llm_api_key if before else "")
    saved = llm_settings.SavedLLM(
        llm_provider=form.provider,
        llm_base_url=base_url,
        llm_model=form.model,
        gemini_model=form.gemini_model,
        gemini_api_key=key or (before.gemini_api_key if before else ""),
        llm_api_key=sealed,
    )
    return settings, saved


def _explain(error: llm_client.LLMUnavailable) -> CheckResult:
    cause = error.__cause__
    status = cause.response.status_code if isinstance(cause, httpx.HTTPStatusError) else 0
    if status in (400, 401, 403):  # Gemini answers 400 to an invalid key
        return CheckResult(ok=False, error="key_rejected")
    if status == 404:
        return CheckResult(ok=False, error="model_not_found")
    if status == 429:
        return CheckResult(ok=False, error="rate_limited")
    return CheckResult(ok=False, error="unavailable")


router = APIRouter(prefix="/api/v1/admin/llm", tags=["admin"])


@router.get("")
def read(_admin: AdminDep) -> LLMView:
    return _view()


@router.put("")
def write(form: LLMForm, admin: AdminDep) -> LLMView:
    settings, saved = _from_form(form)
    if form.provider == "gemini" and not llm_settings.merge(settings, saved).gemini_api_key:
        raise HTTPException(400, "key_missing")
    try:
        llm_settings.save(settings, saved)
    except OSError as e:
        log.error("admin: can't save the model connection: %s", type(e).__name__)
        raise HTTPException(500, "save_failed") from None
    log.info("admin: %s set the model connection to %s", admin.name, form.provider)
    return _view()


@router.delete("")
def reset(admin: AdminDep) -> LLMView:
    llm_settings.reset(get_settings())
    log.info("admin: %s reset the model connection to .env", admin.name)
    return _view()


@router.post("/test")
async def check(form: LLMForm, _admin: AdminDep) -> CheckResult:
    """Send one fixed message to the model with these values, without saving them."""
    settings, saved = _from_form(form)
    merged = llm_settings.merge(settings, saved)
    if form.provider == "gemini" and not merged.gemini_api_key:
        return CheckResult(ok=False, error="key_missing")
    try:
        await llm_client.chat([{"role": "user", "content": "Reply with: ok"}], merged)
    except llm_client.LLMUnavailable as e:
        return _explain(e)
    return CheckResult(ok=True)


@router.post("/models")
async def models(form: ModelsForm, _admin: AdminDep) -> ModelList:
    """The models the server at this address has (Ollama: loaded with load-model.sh)."""
    base_url = _checked_url(form.base_url)
    key = form.llm_key.get_secret_value() if form.llm_key else llm_settings.current().llm_api_key
    try:
        return ModelList(models=await llm_client.list_models(base_url, form.provider, key))
    except llm_client.LLMUnavailable:
        return ModelList(models=[], error="unavailable")
