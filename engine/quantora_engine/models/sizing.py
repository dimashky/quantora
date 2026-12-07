"""Provisional model sizing. Spike 2 replaces sample_batch; see ruling R8.

These numbers are the only copy. Profiles and the manager read them from here.
"""

SAMPLE_BATCH: dict[str, int] = {"economy": 5, "balanced": 10, "performance": 25}
UNLOAD_GRACE_S = 2.0
HANDSHAKE_TIMEOUT_S = 60.0
CANCEL_GRACE_S = 5.0
BATCH_DEADLINE_S = 30.0
RESIDENCY_SAFETY = 1.25
PLATFORM_MAX_CONTEXT = 512
PLATFORM_MAX_HORIZON = 120
PLATFORM_MAX_SAMPLES = 100
