from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict

from quantora_engine.api.deps import Ctx
from quantora_engine.api.routes.system import ProfileStatus
from quantora_engine.core.settings import NetworkMode, ProfileName, Settings, SettingsPatch

router = APIRouter(tags=["settings"])


class ProfileChoice(BaseModel):
    model_config = ConfigDict(extra="forbid")

    profile: ProfileName | None  # null: use the profile suggested for this Mac


class NetworkModeChoice(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: NetworkMode


@router.get("/settings")
def get_settings(ctx: Ctx) -> Settings:
    return ctx.settings_cache


@router.put("/settings")
async def put_settings(patch: SettingsPatch, ctx: Ctx) -> Settings:
    if patch.network_mode is not None:
        ctx.set_network_mode(patch.network_mode)  # stores, audits, aborts, notifies
    rest = {k: v for k, v in patch.changes().items() if k != "network_mode"}
    ctx.update_settings(SettingsPatch.model_validate(rest))  # one atomic, audited write
    if "profile_override" in patch.model_fields_set:
        await ctx.apply_profile(patch.profile_override)  # already stored: this applies it
    return ctx.settings_cache


@router.put("/settings/profile")
async def put_profile(choice: ProfileChoice, ctx: Ctx) -> ProfileStatus:
    await ctx.apply_profile(choice.profile)
    return ProfileStatus.model_validate(ctx.profile_status())


@router.put("/settings/network-mode")
async def put_network_mode(choice: NetworkModeChoice, ctx: Ctx) -> Settings:
    return ctx.set_network_mode(choice.mode)
