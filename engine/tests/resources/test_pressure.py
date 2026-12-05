from quantora_engine.hardware.monitor import MetricsSample
from quantora_engine.resources.pressure import PressureMachine, PressureState

MB = 2**20
N, E, C = PressureState.NORMAL, PressureState.ELEVATED, PressureState.CRITICAL


class Feed:
    """Feeds samples 2 s apart with controllable swap, compressed and pageouts."""

    def __init__(self) -> None:
        self.m = PressureMachine()
        self.t = 1_000_000.0
        self.swap = 2000 * MB
        self.comp = 3000 * MB
        self.pages = 10_000

    def step(self, level: int = 2, swap: int = 0, comp: int = 0, pages: int = 0) -> PressureState:
        """Advance 2 s, adding the given deltas to the cumulative counters."""
        self.t += 2.0
        self.swap += swap
        self.comp += comp
        self.pages += pages
        return self.m.update(
            MetricsSample(
                t=self.t,
                level=level,
                swap_used=self.swap,
                compressed_bytes=self.comp,
                wired_bytes=0,
                pageouts_total=self.pages,
                cpu_pct=0.0,
                engine_footprint=None,
                app_footprint=None,
                top_processes=[],
                gpu_pct=None,
                disk_free=0,
                data_dir_bytes=None,
            )
        )


def test_level2_alone_stays_normal() -> None:
    f = Feed()
    assert all(f.step() is N for _ in range(50))


def test_elevated_after_3() -> None:
    f = Feed()
    assert f.step() is N  # baseline, delta 0
    assert f.step(swap=300 * MB) is N
    assert f.step() is N
    assert f.step() is E  # 3rd hot sample


def test_compressed_growth_elevates() -> None:
    f = Feed()
    f.step()
    states = [f.step(comp=600 * MB)] + [f.step() for _ in range(2)]
    assert states == [N, N, E]


def test_swap_decrease_is_never_hot() -> None:
    f = Feed()
    f.step()
    assert all(f.step(swap=-100 * MB) is N for _ in range(10))
    assert f.m.signals.swap_delta_60s < 0


def test_level1_large_swap_growth_stays_normal() -> None:
    f = Feed()
    f.step(level=1)
    assert all(f.step(level=1, swap=200 * MB) is N for _ in range(5))  # delta 1000 MB max


def test_level1_critical_swap_is_critical() -> None:
    f = Feed()
    f.step(level=1)
    assert f.step(level=1, swap=1100 * MB) is C


def test_critical_swap_immediate_at_level2() -> None:
    f = Feed()
    f.step()
    assert f.step(swap=1100 * MB) is C


def test_critical_level4() -> None:
    f = Feed()
    assert f.step(level=4) is N
    assert f.step(level=4) is C


def test_level4_streak_broken_resets() -> None:
    f = Feed()
    assert f.step(level=4) is N
    assert f.step(level=2) is N
    assert f.step(level=4) is N


def test_hysteresis_exit() -> None:
    f = Feed()
    f.step(level=4)
    assert f.step(level=4) is C
    assert [f.step() for _ in range(7)] == [C] * 7
    assert f.step() is N


def test_non_calm_resets_exit_counter() -> None:
    f = Feed()
    f.step(level=4)
    f.step(level=4)
    for _ in range(7):
        assert f.step() is C
    assert f.step(level=4) is C  # non-calm: counter resets
    assert [f.step() for _ in range(7)] == [C] * 7
    assert f.step() is N


def test_critical_exits_to_elevated_if_still_hot() -> None:
    f = Feed()
    f.step()
    f.step(level=4)
    assert f.step(level=4) is C
    # 600 pages/s: hot for ELEVATED, but not critical, so these samples are calm for CRITICAL.
    states = [f.step(pages=1200) for _ in range(8)]
    assert states == [C] * 7 + [E]


def test_pageout_burst_critical() -> None:
    f = Feed()
    f.step()
    states = [f.step(pages=5000) for _ in range(5)]
    assert states == [N, N, E, E, C]
    assert f.m.signals.pageout_rate == 2500.0


def test_elevated_exits_after_8_calm() -> None:
    f = Feed()
    f.step()
    for _ in range(3):
        f.step(pages=1200)  # 600 pages/s
    assert f.m.state is E
    assert [f.step() for _ in range(7)] == [E] * 7
    assert f.step() is N


def test_pageout_counter_reset_gives_no_spike() -> None:
    f = Feed()
    f.step()
    f.pages = 5  # counter went backwards (e.g. reboot)
    assert f.step() is N
    assert f.m.signals.pageout_rate == 0.0


def test_first_sample_has_zero_signals() -> None:
    f = Feed()
    f.step()
    s = f.m.signals
    assert (s.swap_delta_60s, s.compressed_delta_60s, s.pageout_rate, s.level) == (0, 0, 0.0, 2)


def test_zero_dt_gives_zero_rate() -> None:
    f = Feed()
    f.step()
    f.t -= 2.0  # same timestamp again
    f.step(pages=10_000)
    assert f.m.signals.pageout_rate == 0.0


def test_window_is_trimmed_to_60s() -> None:
    f = Feed()
    f.step()
    f.step(swap=300 * MB)
    for _ in range(31):  # 62 s later the jump has left the window
        f.step()
    assert f.m.signals.swap_delta_60s == 0
