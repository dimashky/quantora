"""Resource profiles: fixed budgets for DuckDB, the engine and background work."""

from dataclasses import dataclass

from quantora_engine.models.sizing import SAMPLE_BATCH

_GIB = 2**30


@dataclass(frozen=True)
class Profile:
    name: str
    duckdb_memory_mb: int
    duckdb_threads: int
    engine_budget_mb: int
    batch_rows: int
    bg_concurrency: int
    headroom_mb: int
    # Logical cap (stored bytes) of the analysis cache; the file on disk is ~45% larger.
    analysis_cache_mb: int = 512
    # Model pool. Defaults match Economy so older positional constructions stay valid.
    model_budget_mb: int = 3072
    model_slots: int = 1
    model_idle_unload_s: int = 0
    default_samples: int = 10
    sample_batch: int = SAMPLE_BATCH["economy"]


PROFILES: dict[str, Profile] = {
    "economy": Profile(
        "economy",
        1024,
        2,
        2560,
        50_000,
        1,
        5120,
        512,
        model_budget_mb=3072,
        model_slots=1,
        model_idle_unload_s=0,
        default_samples=10,
        sample_batch=SAMPLE_BATCH["economy"],
    ),
    "balanced": Profile(
        "balanced",
        2048,
        4,
        3072,
        100_000,
        2,
        5632,
        1024,
        model_budget_mb=4096,
        model_slots=2,
        model_idle_unload_s=120,
        default_samples=20,
        sample_batch=SAMPLE_BATCH["balanced"],
    ),
    "performance": Profile(
        "performance",
        3072,
        6,
        4096,
        250_000,
        3,
        7680,
        2048,
        model_budget_mb=6144,
        model_slots=3,
        model_idle_unload_s=600,
        default_samples=50,
        sample_batch=SAMPLE_BATCH["performance"],
    ),
}


def suggest_profile(memsize_bytes: int) -> str:
    """Pick a profile name from installed RAM."""
    if memsize_bytes <= 16 * _GIB:
        return "economy"
    if memsize_bytes < 24 * _GIB:
        return "balanced"
    return "performance"
