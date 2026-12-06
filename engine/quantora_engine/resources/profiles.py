"""Resource profiles: fixed budgets for DuckDB, the engine and background work."""

from dataclasses import dataclass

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


PROFILES: dict[str, Profile] = {
    "economy": Profile("economy", 1024, 2, 2560, 50_000, 1, 5120, 512),
    "balanced": Profile("balanced", 2048, 4, 3072, 100_000, 2, 5632, 1024),
    "performance": Profile("performance", 3072, 6, 4096, 250_000, 3, 7680, 2048),
}


def suggest_profile(memsize_bytes: int) -> str:
    """Pick a profile name from installed RAM."""
    if memsize_bytes <= 16 * _GIB:
        return "economy"
    if memsize_bytes < 24 * _GIB:
        return "balanced"
    return "performance"
