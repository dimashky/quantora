"""The Asset-view assistant: sessions, chat turns and the drawings it made."""

import asyncio
from contextlib import suppress
from typing import Annotated, Any

from fastapi import APIRouter, Query, Request, Response
from pydantic import BaseModel, Field

from quantora_engine.api.deps import Ctx
from quantora_engine.assistant.analysis_store import AnalysisStore
from quantora_engine.assistant.schemas import (
    AnalysisDraft,
    AnalysisKey,
    AnalysisSnapshot,
    AssistantComparison,
    AssistantMode,
    ViewState,
)
from quantora_engine.assistant.task import _base_context, chat_turn, payload_preview
from quantora_engine.core.errors import EngineError, NotFound

router = APIRouter(tags=["assistant"])


class SessionIn(BaseModel):
    view: ViewState


class AssistantSessionOut(BaseModel):
    session_id: str
    awaiting_confirmation: bool
    payload_preview: list[dict[str, str]]


class ChatIn(BaseModel):
    analyze: bool = False
    mode: AssistantMode | None = None
    result_id: int | None = None
    question: str = Field(min_length=1, max_length=2000)
    view: ViewState


class ChatOut(BaseModel):
    analysis: AnalysisDraft | None = None
    comparison: AssistantComparison | None = None
    result_id: int | None = None
    reply: str
    evidence_ids: list[str]
    evidence: list[dict[str, Any]]
    actions: list[dict[str, Any]]
    rejected: list[dict[str, str]]
    llm_calls: int
    cost_usd_micros: int
    fell_back_from: str | None


class AssistantMessageOut(BaseModel):
    role: str
    content: str
    actions: list[dict[str, Any]]
    ts: int


class DrawingOut(BaseModel):
    id: str
    instrument_id: int
    tf: str
    shape: str
    points: list[dict[str, float]]
    label: str
    created_by: str
    session_id: str | None
    evidence_ids: list[str]
    ts: int
    color: str


@router.post("/assistant/sessions", status_code=201, response_model=AssistantSessionOut)
async def create_session(body: SessionIn, ctx: Ctx) -> AssistantSessionOut:
    need = ctx.settings_cache.llm_confirm_each_run
    sid = ctx.assistant.create_session("Chart chat", confirmed=not need)
    evidence: dict[str, Any] = {}
    base = await _base_context(ctx, body.view, evidence)
    return AssistantSessionOut(
        session_id=sid,
        awaiting_confirmation=need,
        payload_preview=payload_preview(base, "(your question)"),
    )


@router.post("/assistant/sessions/{session_id}/confirm", status_code=204)
async def confirm_session(session_id: str, ctx: Ctx) -> Response:
    if ctx.assistant.session(session_id) is None:
        raise NotFound("That assistant session doesn't exist.", code="assistant.not_found")
    ctx.assistant.confirm(session_id)
    return Response(status_code=204)


@router.post("/assistant/sessions/{session_id}/chat", response_model=ChatOut)
async def chat(session_id: str, body: ChatIn, request: Request, ctx: Ctx) -> ChatOut:
    turn = asyncio.create_task(
        chat_turn(
            ctx,
            session_id,
            body.question,
            body.view,
            analyze=body.analyze,
            mode=body.mode,
            result_id=body.result_id,
        )
    )
    try:
        while not turn.done():
            done, _ = await asyncio.wait({turn}, timeout=0.2)
            if not done and await request.is_disconnected():
                raise EngineError("assistant.cancelled", "Chart analysis was cancelled.")
        return ChatOut(**turn.result())
    finally:
        if not turn.done():
            turn.cancel()
            with suppress(asyncio.CancelledError):
                await turn


class ApplyAnalysisIn(BaseModel):
    draft_id: str


class UndoAnalysisIn(AnalysisKey):
    revision: int


@router.get("/assistant/analysis", response_model=AnalysisSnapshot | None)
def saved_analysis(key: Annotated[AnalysisKey, Query()], ctx: Ctx) -> AnalysisSnapshot | None:
    return AnalysisStore(ctx.app_db).state(key)[1]


@router.post("/assistant/analysis/apply", response_model=AnalysisSnapshot)
def apply_analysis(body: ApplyAnalysisIn, ctx: Ctx) -> AnalysisSnapshot:
    return AnalysisStore(ctx.app_db).apply(body.draft_id)


@router.post("/assistant/analysis/undo", response_model=AnalysisSnapshot | None)
def undo_analysis(body: UndoAnalysisIn, ctx: Ctx) -> AnalysisSnapshot | None:
    return AnalysisStore(ctx.app_db).undo(body, body.revision)


@router.get("/assistant/sessions/{session_id}/messages", response_model=list[AssistantMessageOut])
async def messages(session_id: str, ctx: Ctx) -> list[AssistantMessageOut]:
    if ctx.assistant.session(session_id) is None:
        raise NotFound("That assistant session doesn't exist.", code="assistant.not_found")
    return [AssistantMessageOut(**m) for m in ctx.assistant.messages(session_id)]


@router.post("/assistant/clear", status_code=204)
async def clear(ctx: Ctx) -> Response:
    ctx.assistant.clear()
    return Response(status_code=204)


@router.get("/drawings", response_model=list[DrawingOut])
async def get_drawings(instrument_id: int, ctx: Ctx, tf: str | None = None) -> list[DrawingOut]:
    return [DrawingOut(**d) for d in ctx.assistant.drawings(instrument_id, tf)]


@router.delete("/drawings/{drawing_id}", status_code=204)
async def delete_drawing(drawing_id: str, ctx: Ctx) -> Response:
    if not ctx.assistant.set_deleted(drawing_id, True):
        raise NotFound("That drawing doesn't exist.", code="assistant.not_found")
    return Response(status_code=204)


@router.post("/drawings/{drawing_id}/restore", status_code=204)
async def restore_drawing(drawing_id: str, ctx: Ctx) -> Response:
    if not ctx.assistant.set_deleted(drawing_id, False):
        raise NotFound("That drawing doesn't exist.", code="assistant.not_found")
    return Response(status_code=204)
