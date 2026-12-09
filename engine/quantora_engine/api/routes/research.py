"""Research questions, their runs and stored reports."""

from typing import Any

from fastapi import APIRouter, Query, Response
from pydantic import BaseModel, Field

from quantora_engine.api.deps import Ctx
from quantora_engine.core.errors import NotFound
from quantora_engine.research.task import live_runs, submit_research

router = APIRouter(tags=["research"])


class ResearchIn(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    session_id: str | None = None


class ResearchStarted(BaseModel):
    task_id: str
    run_id: str
    session_id: str


class SessionOut(BaseModel):
    id: str
    title: str
    created: int
    updated: int


class MessageOut(BaseModel):
    role: str
    content: str
    run_id: str | None
    ts: int


class SessionDetail(BaseModel):
    session: SessionOut
    messages: list[MessageOut]


class RunOut(BaseModel):
    run: dict[str, Any]
    evidence: list[dict[str, Any]]
    report: dict[str, Any] | None
    rendered_md: str | None
    validator: dict[str, Any] | None
    task_id: str | None  # the live task, while the run is active


class Cleared(BaseModel):
    removed: int


@router.post("/research", status_code=202)
async def post_research(body: ResearchIn, ctx: Ctx) -> ResearchStarted:
    if body.session_id is not None and not any(
        s["id"] == body.session_id for s in ctx.research.sessions()
    ):
        raise NotFound("That research session doesn't exist.", code="research.not_found")
    return ResearchStarted(**submit_research(ctx, body.question, body.session_id))


@router.get("/research/sessions")
async def get_sessions(
    ctx: Ctx, q: str | None = Query(default=None, max_length=200)
) -> list[SessionOut]:
    return [SessionOut(**s) for s in ctx.research.sessions(q)]


@router.get("/research/sessions/{session_id}")
async def get_session(session_id: str, ctx: Ctx) -> SessionDetail:
    found = [s for s in ctx.research.sessions() if s["id"] == session_id]
    if not found:
        raise NotFound("That research session doesn't exist.", code="research.not_found")
    return SessionDetail(
        session=SessionOut(**found[0]),
        messages=[MessageOut(**m) for m in ctx.research.messages(session_id)],
    )


def _task_id(ctx: Any, run_id: str) -> str | None:
    return live_runs(ctx).get(run_id)


@router.get("/research/runs/{run_id}")
async def get_run(run_id: str, ctx: Ctx) -> RunOut:
    run = ctx.research.run(run_id)
    if run is None:
        raise NotFound("That research run doesn't exist.", code="research.not_found")
    rep = ctx.research.report(run_id)
    return RunOut(
        run=run,
        evidence=ctx.research.evidence(run_id),
        report=rep["report"] if rep else None,
        rendered_md=rep["rendered_md"] if rep else None,
        validator=rep["validator"] if rep else None,
        task_id=_task_id(ctx, run_id),
    )


@router.post("/research/runs/{run_id}/confirm", status_code=204)
async def post_confirm(run_id: str, ctx: Ctx) -> Response:
    task_id = _task_id(ctx, run_id)
    if task_id is None:
        raise NotFound("That run isn't waiting for confirmation.", code="research.not_found")
    ctx.queue.confirm(task_id)
    return Response(status_code=204)


@router.post("/research/clear")
async def post_clear(ctx: Ctx) -> Cleared:
    return Cleared(removed=ctx.research.clear())
