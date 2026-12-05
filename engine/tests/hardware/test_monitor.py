import asyncio
from pathlib import Path

from quantora_engine.hardware.monitor import MetricsSample, SystemMonitor, default_sample_fn


def _sample(n: int = 0) -> MetricsSample:
    return MetricsSample(
        t=float(n), level=1, swap_used=0, compressed_bytes=0, wired_bytes=0,
        pageouts_total=n, cpu_pct=0.0, engine_footprint=None, app_footprint=None,
        top_processes=[], gpu_pct=None, disk_free=0, data_dir_bytes=None,
    )  # fmt: skip


async def test_monitor_publishes() -> None:
    count = 0

    def fake() -> MetricsSample:
        nonlocal count
        count += 1
        return _sample(count)

    mon = SystemMonitor(fake, period_s=0.01)
    got: list[MetricsSample] = []
    mon.subscribe(got.append)
    assert mon.latest is None
    mon.start(asyncio.get_running_loop())
    mon.start(asyncio.get_running_loop())  # idempotent
    await asyncio.sleep(0.2)
    mon.stop()
    mon.stop()
    assert len(got) >= 3
    assert mon.latest is got[-1]
    n = len(got)
    await asyncio.sleep(0.05)
    assert len(got) == n  # stopped


async def test_raising_subscriber_does_not_block_others() -> None:
    mon = SystemMonitor(lambda: _sample(1), period_s=0.01)
    good: list[MetricsSample] = []

    def bad(_s: MetricsSample) -> None:
        raise RuntimeError("boom")

    mon.subscribe(bad)
    mon.subscribe(good.append)
    mon.start(asyncio.get_running_loop())
    await asyncio.sleep(0.1)
    mon.stop()
    assert len(good) >= 3


async def test_failing_sample_fn_skips_tick() -> None:
    calls = 0

    def flaky() -> MetricsSample:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("probe died")
        return _sample(calls)

    mon = SystemMonitor(flaky, period_s=0.01)
    got: list[MetricsSample] = []
    mon.subscribe(got.append)
    mon.start(asyncio.get_running_loop())
    await asyncio.sleep(0.1)
    mon.stop()
    assert got and got[0].pageouts_total == 2


def test_disk_refresh_respects_60s(tmp_path: Path) -> None:
    now = [0.0]
    disk_calls = 0
    size_calls = 0

    def disk() -> int:
        nonlocal disk_calls
        disk_calls += 1
        return 1000 + disk_calls

    def size() -> int | None:
        nonlocal size_calls
        size_calls += 1
        return 5

    fn = default_sample_fn(
        None, tmp_path, clock=lambda: now[0], disk_free_fn=disk, dir_size_fn=size,
        top_processes_fn=lambda: [("p", 1)],
    )  # fmt: skip
    s1 = fn()
    now[0] = 59.0
    s2 = fn()
    assert (disk_calls, size_calls) == (1, 1)
    assert s2.disk_free == s1.disk_free == 1001
    now[0] = 60.0
    s3 = fn()
    assert (disk_calls, size_calls) == (2, 2)
    assert s3.disk_free == 1002


def test_default_sample_fn_real(tmp_path: Path) -> None:
    (tmp_path / "a.bin").write_bytes(b"x" * 100)
    s = default_sample_fn(None, tmp_path)()
    assert s.data_dir_bytes == 100
    assert s.disk_free > 0
    assert s.app_footprint is None
    assert s.engine_footprint is not None
    assert 0 < len(s.top_processes) <= 5
    assert s.compressed_bytes >= 0 and s.wired_bytes > 0
