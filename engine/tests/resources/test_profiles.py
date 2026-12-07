from quantora_engine.resources.profiles import PROFILES, Profile, suggest_profile

GIB = 2**30


def test_suggest() -> None:
    assert suggest_profile(16 * GIB) == "economy"
    assert suggest_profile(18 * GIB) == "balanced"
    assert suggest_profile(24 * GIB) == "performance"
    assert suggest_profile(8 * GIB) == "economy"
    assert suggest_profile(64 * GIB) == "performance"


def test_profiles_table() -> None:
    assert set(PROFILES) == {"economy", "balanced", "performance"}
    assert PROFILES["economy"] == Profile(
        "economy",
        1024,
        2,
        2560,
        50_000,
        1,
        5120,
        model_budget_mb=3072,
        model_slots=1,
        model_idle_unload_s=0,
        default_samples=10,
        sample_batch=5,
    )
    assert PROFILES["balanced"] == Profile(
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
        sample_batch=10,
    )
    assert PROFILES["performance"] == Profile(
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
        sample_batch=25,
    )


def test_analysis_cache_caps() -> None:
    caps = {n: p.analysis_cache_mb for n, p in PROFILES.items()}
    assert caps == {"economy": 512, "balanced": 1024, "performance": 2048}
