"""FastAPI dependencies shared by the route modules."""

from typing import Annotated

from fastapi import Depends, Request

from quantora_engine.context import EngineContext


def get_ctx(request: Request) -> EngineContext:
    ctx: EngineContext = request.app.state.ctx
    return ctx


Ctx = Annotated[EngineContext, Depends(get_ctx)]
