"""ChatIAF REST API: POST /api/v1/chat, and each user's saved conversations (chat memory)."""

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Request, Response
from fastapi.concurrency import run_in_threadpool
from pydantic import ValidationError

from app.ai.llm_client import ExternalEndpointError, LLMUnavailable
from app.core.auth import User, check_settings, session_user
from app.core.config import get_settings
from app.modules.chat import history, service
from app.modules.dashboard.router import SourceDep

MAX_BODY_BYTES = 512 * 1024
log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/chat", tags=["chat"])

# The body is read by hand because FastAPI would load all of it before any size check.
BODY_SCHEMA = {
    "requestBody": {
        "required": True,
        "content": {"application/json": {"schema": service.ChatRequest.model_json_schema()}},
    }
}


async def _json_body(request: Request, limit: int) -> bytes:
    # A JSON content type forces a CORS preflight, so other sites cannot post here.
    if request.headers.get("content-type", "").split(";")[0].strip() != "application/json":
        raise HTTPException(415, "json_required")
    raw = bytearray()
    async for chunk in request.stream():
        raw += chunk
        if len(raw) > limit:
            raise HTTPException(413, "too_large")
    return bytes(raw)


@router.post("", openapi_extra=BODY_SCHEMA)
async def chat(request: Request, source: SourceDep) -> service.ChatReply:
    raw = await _json_body(request, MAX_BODY_BYTES)
    try:
        body = service.ChatRequest.model_validate_json(raw)
        return await service.answer(source, body.messages, body.subject)
    except (ValidationError, service.InvalidConversation):
        raise HTTPException(400, "invalid_messages") from None
    except (service.ExternalModelRefused, ExternalEndpointError):
        log.error("chat: the configured model may not be used here")
        raise HTTPException(503, "not_allowed") from None
    except LLMUnavailable as e:
        log.warning("chat: %s", e)
        raise HTTPException(503, "llm_unavailable") from None


# --- Chat memory: only with login on, and only the signed-in user's own conversations ---


def require_user(request: Request) -> User:
    if not check_settings(get_settings()):
        raise HTTPException(404, "login_off")  # no users, so nobody to remember a chat for
    user = session_user(request)
    if user is None:
        raise HTTPException(401, "unauthenticated")
    return user


UserDep = Annotated[User, Depends(require_user)]
ConversationId = Annotated[str, Path(pattern=history.ID_PATTERN)]
SAVE_SCHEMA = {
    "requestBody": {
        "required": True,
        "content": {"application/json": {"schema": history.Saved.model_json_schema()}},
    }
}


async def _history[R](fn, *args) -> R:
    try:
        return await run_in_threadpool(fn, *args)
    except history.HistoryDamaged:
        log.error("chat memory: a user's history file can't be read; it is left as it is")
        raise HTTPException(500, "history_damaged") from None


@router.get("/conversations")
async def list_conversations(user: UserDep) -> list[history.Summary]:
    return await _history(history.summaries, user)


@router.get("/conversations/{conversation_id}")
async def get_conversation(user: UserDep, conversation_id: ConversationId) -> history.Conversation:
    found = await _history(history.get, user, conversation_id)
    if found is None:
        raise HTTPException(404, "not_found")
    return found


@router.put("/conversations/{conversation_id}", openapi_extra=SAVE_SCHEMA)
async def save_conversation(
    request: Request, user: UserDep, conversation_id: ConversationId
) -> history.Summary:
    raw = await _json_body(request, history.MAX_CONVERSATION_BYTES + 64 * 1024)
    try:
        body = history.Saved.model_validate_json(raw)
        return await _history(history.save, user, conversation_id, body)
    except ValidationError:
        raise HTTPException(400, "invalid_conversation") from None
    except history.TooLarge:
        raise HTTPException(413, "too_large") from None


@router.delete("/conversations/{conversation_id}", status_code=204)
async def delete_conversation(user: UserDep, conversation_id: ConversationId) -> Response:
    if not await _history(history.delete, user, conversation_id):
        raise HTTPException(404, "not_found")
    return Response(status_code=204)
