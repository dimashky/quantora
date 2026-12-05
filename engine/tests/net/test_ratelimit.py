import asyncio

import pytest

from quantora_engine.net.ratelimit import TokenBucket, WeightTracker


class FakeTime:
    def __init__(self, start: float = 1000.0) -> None:
        self.now = start
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    async def sleep(self, s: float) -> None:
        self.sleeps.append(s)
        self.now += s


async def test_bucket_allows_a_burst_then_paces() -> None:
    t = FakeTime()
    bucket = TokenBucket(60, clock=t, sleep=t.sleep)  # 1 per second
    for _ in range(60):
        await bucket.acquire()
    assert t.sleeps == []
    await bucket.acquire()
    assert t.sleeps == [pytest.approx(1.0)]


async def test_bucket_refills_over_time() -> None:
    t = FakeTime()
    bucket = TokenBucket(60, clock=t, sleep=t.sleep)
    await bucket.acquire(60)
    t.now += 30
    await bucket.acquire(30)
    assert t.sleeps == []


async def test_bucket_rejects_impossible_requests() -> None:
    with pytest.raises(ValueError):
        await TokenBucket(10).acquire(11)
    with pytest.raises(ValueError):
        TokenBucket(0)


async def test_bucket_serves_concurrent_callers() -> None:
    bucket = TokenBucket(6000)
    await asyncio.gather(*(bucket.acquire() for _ in range(20)))


async def test_weight_tracker_waits_for_next_minute_past_ceiling() -> None:
    t = FakeTime(start=120.0 + 10.0)  # 10 s into a minute
    w = WeightTracker(1000, 0.8, now=t, sleep=t.sleep)
    await w.acquire(700)
    assert t.sleeps == []
    await w.acquire(50)  # 750 <= 800
    assert t.sleeps == []
    await w.acquire(100)  # would be 850 > 800
    assert t.sleeps and t.sleeps[0] == pytest.approx(50.05)
    assert w.used == 100  # a fresh minute


async def test_weight_tracker_observes_server_count() -> None:
    t = FakeTime(start=130.0)
    w = WeightTracker(1000, 0.8, now=t, sleep=t.sleep)
    w.observe({"x-mbx-used-weight-1m": "790"})
    assert w.used == 790
    w.observe({"other": "1"})
    w.observe({"X-MBX-USED-WEIGHT-1M": "junk"})
    assert w.used == 790
    await w.acquire(20)
    assert len(t.sleeps) == 1
