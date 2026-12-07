"""Model catalog, install, load, and unload. There is no public forecast route."""

from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict

from quantora_engine.api.deps import Ctx
from quantora_engine.models.catalog import CATALOG
from quantora_engine.models.install import submit_model_install

router = APIRouter(tags=["models"])


class LoadBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    backend: Literal["auto", "cpu"] = "auto"


class UnloadBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    force: bool = False


@router.get("/models")
def list_models(ctx: Ctx) -> dict[str, object]:
    models = [ctx.models.status(model_id) for model_id in sorted(CATALOG)]
    return {"models": models, "pool": ctx.models.pool()}


@router.post("/models/{model_id}/install", status_code=202)
def install_model(model_id: str, ctx: Ctx) -> dict[str, object]:
    started = submit_model_install(ctx, model_id)
    return {"task_id": started.task_id, "reused": started.reused}


@router.post("/models/{model_id}/load", status_code=202)
async def load_model(model_id: str, body: LoadBody, ctx: Ctx) -> dict[str, object]:
    return await ctx.models.load(model_id, body.backend)


@router.post("/models/{model_id}/unload")
async def unload_model(model_id: str, body: UnloadBody, ctx: Ctx) -> dict[str, object]:
    return await ctx.models.unload(model_id, force=body.force)
