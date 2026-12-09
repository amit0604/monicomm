"""The model connection: .env values, plus what an admin saved on the Admin page.

Saved in MONICOMM_LLM_SETTINGS_FILE (mode 600), used only while login is on (an admin made them).
In every environment an admin can set the local model's server (Ollama or an OpenAI-compatible
server such as vLLM), address and name, and for an OpenAI-compatible server its API key, which is
saved encrypted with MONICOMM_SECRET_KEY (app.core.secret_box).
DEV-ONLY (PROJECT.md decision log): the Gemini provider and its API key, which is saved in the same
file, not encrypted, like .env. Outside dev those saved values are ignored.
"""

import os
from pathlib import Path

from pydantic import BaseModel

from app.core import secret_box
from app.core.config import Settings, get_settings

LOCAL = ("ollama", "openai")  # servers inside the closed network: allowed everywhere, may use tools


class SavedLLM(BaseModel):
    """Field names match Settings."""

    llm_provider: str
    llm_base_url: str
    llm_model: str
    gemini_model: str
    gemini_api_key: str = ""  # empty = the one from .env
    llm_api_key: str = ""  # openai: sealed with secret_box; empty = the one from .env


def enabled(settings: Settings) -> bool:
    return settings.auth_provider != "none"


def dev(settings: Settings) -> bool:
    """Gemini and its key are allowed: a developer machine only."""
    return settings.env == "dev"


def load(settings: Settings) -> SavedLLM | None:
    if not enabled(settings):
        return None
    try:
        return SavedLLM.model_validate_json(Path(settings.llm_settings_file).read_text("utf-8"))
    except (OSError, ValueError):
        return None  # missing or damaged: .env applies


def save(settings: Settings, saved: SavedLLM) -> None:
    path = Path(settings.llm_settings_file)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(saved.model_dump_json())
    os.replace(tmp, path)  # a reader never sees half a file


def reset(settings: Settings) -> None:
    Path(settings.llm_settings_file).unlink(missing_ok=True)


def merge(settings: Settings, saved: SavedLLM) -> Settings:
    key = secret_box.unseal(saved.llm_api_key) if saved.llm_api_key else None
    if not dev(settings):
        # outside dev only a local server applies, whatever a dev session saved
        provider = saved.llm_provider if saved.llm_provider in LOCAL else "ollama"
        update = {"llm_provider": provider, "llm_base_url": saved.llm_base_url}
        update["llm_model"] = saved.llm_model
        if key:
            update["llm_api_key"] = key
        return settings.model_copy(update=update)
    update = saved.model_dump()
    if not saved.gemini_api_key:
        del update["gemini_api_key"]
    if key:
        update["llm_api_key"] = key
    else:
        del update["llm_api_key"]
    return settings.model_copy(update=update)


def current() -> Settings:
    """The settings every model call uses."""
    settings = get_settings()
    saved = load(settings)
    return merge(settings, saved) if saved else settings
