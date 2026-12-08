"""Model sizing. Profiles and the manager read these numbers from here."""

# The cap is the memory ruling, not the distribution gate.
# See engine/bench/results/phase3b/spike2_memory.json.
SAMPLE_BATCH: dict[str, int] = {"economy": 1, "balanced": 1, "performance": 1}
UNLOAD_GRACE_S = 2.0
HANDSHAKE_TIMEOUT_S = 60.0
CANCEL_GRACE_S = 5.0
BATCH_DEADLINE_S = 30.0
RESIDENCY_SAFETY = 1.25
PLATFORM_MAX_CONTEXT = 512
PLATFORM_MAX_HORIZON = 120
PLATFORM_MAX_SAMPLES = 100
