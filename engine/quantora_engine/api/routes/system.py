from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel

from quantora_engine import __version__
from quantora_engine.api.deps import Ctx
from quantora_engine.hardware.monitor import metrics_payload
from quantora_engine.resources import pressure as pressure_rules
from quantora_engine.resources.profiles import suggest_profile

router = APIRouter(tags=["system"])


class Health(BaseModel):
    status: Literal["ok"]
    version: str


class Hardware(BaseModel):
    arm64: bool
    chip: str
    memsize_bytes: int
    p_cores: int
    e_cores: int
    gpu_cores: int | None
    macos: str
    disk_free_bytes: int
    suggested_profile: str


class Metrics(BaseModel):
    t: int  # epoch milliseconds (UTC)
    level: int
    swap_used: int
    compressed_bytes: int
    wired_bytes: int
    pageouts_total: int
    cpu_pct: float
    engine_footprint: int | None
    app_footprint: int | None
    top_processes: list[tuple[str, int]]
    gpu_pct: float | None
    disk_free: int
    data_dir_bytes: int | None


class PressureThresholds(BaseModel):
    """Where the pressure machine steps in: swap and compressed in bytes, pageouts in pages/s."""

    swap_elevated: int
    swap_critical: int
    compressed_elevated: int
    pageout_elevated: float
    pageout_critical: float


class Pressure(BaseModel):
    state: Literal["normal", "elevated", "critical"]
    # Signals from the latest sample; null until the monitor has sampled once.
    swap_delta_60s: int | None
    compressed_delta_60s: int | None
    pageout_rate: float | None
    level: int | None
    thresholds: PressureThresholds


class ActiveLease(BaseModel):
    id: str
    memory_mb: int
    kind: str
    priority: str
    held: bool


class Resources(BaseModel):
    used_mb: int
    budget_mb: int
    profile: str
    state: str
    active: list[ActiveLease]
    waiting: int


class ProfileStatus(BaseModel):
    name: str
    override: bool  # true when the user chose it; false when suggested for this Mac
    duckdb_memory_mb: int
    duckdb_threads: int
    engine_budget_mb: int
    batch_rows: int
    bg_concurrency: int
    headroom_mb: int


class SystemStatus(BaseModel):
    metrics: Metrics | None
    pressure: Pressure
    resources: Resources
    profile: ProfileStatus


_THRESHOLDS = PressureThresholds(
    swap_elevated=pressure_rules.ELEVATED_SWAP_DELTA,
    swap_critical=pressure_rules.CRITICAL_SWAP_DELTA,
    compressed_elevated=pressure_rules.ELEVATED_COMPRESSED_DELTA,
    pageout_elevated=pressure_rules.ELEVATED_PAGEOUT_RATE,
    pageout_critical=pressure_rules.CRITICAL_PAGEOUT_RATE,
)


@router.get("/health")
def health() -> Health:
    return Health(status="ok", version=__version__)


@router.get("/system/hardware")
def hardware(ctx: Ctx) -> Hardware:
    hw = ctx.hardware
    return Hardware(**vars(hw), suggested_profile=suggest_profile(hw.memsize_bytes))


@router.get("/system/status")
async def status(ctx: Ctx) -> SystemStatus:
    latest = ctx.monitor.latest
    return SystemStatus(
        metrics=None if latest is None else Metrics.model_validate(metrics_payload(latest)),
        pressure=Pressure.model_validate(
            {**ctx.pressure_status(), "thresholds": _THRESHOLDS.model_dump()}
        ),
        resources=Resources.model_validate(ctx.rm.snapshot()),
        profile=ProfileStatus.model_validate(ctx.profile_status()),
    )
