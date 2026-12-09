"""Model catalog, install, load, and unload."""

from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict

from quantora_engine.api.deps import Ctx
from quantora_engine.models.catalog import CATALOG
from quantora_engine.models.install import submit_model_install

router = APIRouter(tags=["models"])


class _ModelProblem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str
    message: str
    hint: str | None = None


class ModelStatusBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    name: str
    family: str
    variant: str
    licence: str
    revision: str
    state: str
    installed: bool
    environment_ready: bool
    missing: list[str]
    bytes: int
    outputs: Literal["sample_paths", "quantiles"]
    channels: list[str]
    uses_volume: bool
    max_context: int
    max_horizon: int
    backend: str | None = None
    backend_requested: str | None = None
    pending_runs: int
    last_used_at: int | None = None
    last_peak_mb: int | None = None
    last_load_ms: int | None = None
    idle_unload_s: int
    error: _ModelProblem | None = None
    install_task_id: str | None = None


class ModelPoolBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    slots: int
    resident: int
    used_mb: int
    budget_mb: int


class ModelsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    models: list[ModelStatusBody]
    pool: ModelPoolBody


class LoadBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    backend: Literal["auto", "cpu"] = "auto"


class UnloadBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    force: bool = False


@router.get("/models", response_model=ModelsResponse)
def list_models(ctx: Ctx) -> ModelsResponse:
    return ModelsResponse.model_validate(
        {
            "models": [ctx.models.status(model_id) for model_id in sorted(CATALOG)],
            "pool": ctx.models.pool(),
        }
    )


@router.post("/models/{model_id}/install", status_code=202)
async def install_model(model_id: str, ctx: Ctx) -> dict[str, object]:
    # On the event loop, like the other routes that call queue.submit.
    started = submit_model_install(ctx, model_id)
    return {"task_id": started.task_id, "reused": started.reused}


@router.post("/models/{model_id}/load", status_code=202)
async def load_model(model_id: str, body: LoadBody, ctx: Ctx) -> dict[str, object]:
    return await ctx.models.load(model_id, body.backend)


@router.post("/models/{model_id}/unload")
async def unload_model(model_id: str, body: UnloadBody, ctx: Ctx) -> dict[str, object]:
    return await ctx.models.unload(model_id, force=body.force)
