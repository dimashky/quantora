"""Model sizing. Profiles and the manager read these numbers from here."""

import math

# The cap is the memory ruling, not the distribution gate.
# See engine/bench/results/phase3b/spike2_memory.json.
SAMPLE_BATCH: dict[str, int] = {"economy": 1, "balanced": 1, "performance": 1}
# provisional (R8), not measured in 3B
UNLOAD_GRACE_S = 2.0
# provisional (R8), not measured in 3B
HANDSHAKE_TIMEOUT_S = 60.0
# CPU context 512 horizon 120 warmup is 19.694 s
# (engine/bench/results/phase3b/spike3_contract.json key g_cost).
# MPS horizon 120 max acknowledgement is 2247 ms
# (engine/bench/results/phase3b/spike4b_cancel.json).
CANCEL_GRACE_S = 25.0
# The same CPU sample mean is 18.188 s
# (engine/bench/results/phase3b/spike3_contract.json key g_cost).
BATCH_DEADLINE_S = 30.0
RESIDENCY_SAFETY = 1.25
# Chronos-Bolt small reads 2048 bars (spike 5). Kronos stays at 512 on its own spec.
PLATFORM_MAX_CONTEXT = 2048
PLATFORM_MAX_HORIZON = 120
PLATFORM_MAX_SAMPLES = 100


def residency_mb(peak_mb: int) -> int:
    """MiB reserved for one resident worker. The only place the safety factor is applied."""
    return math.ceil(peak_mb * RESIDENCY_SAFETY)
