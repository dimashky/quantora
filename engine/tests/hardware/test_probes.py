from pathlib import Path

from quantora_engine.hardware import probes
from quantora_engine.hardware.probes import (
    parse_gpu_util,
    parse_swapusage,
    parse_vm_stat,
    read_gpu_util,
    read_pressure_level,
    read_swapusage,
    read_vm_stat,
)

FIXTURE = Path(__file__).parent.parent / "fixtures" / "vm_stat.txt"


def test_parse_vm_stat() -> None:
    vm = parse_vm_stat(FIXTURE.read_text())
    assert vm.page_size == 16384
    assert vm.pageouts == 3900
    assert vm.swapins == 40972
    assert vm.swapouts == 102300


def test_parse_vm_stat_wired_and_compressed() -> None:
    vm = parse_vm_stat(FIXTURE.read_text())
    assert vm.pages_wired == 194733
    assert vm.pages_compressed == 332366


def test_parse_swapusage() -> None:
    text = "total = 2048.00M  used = 806.31M  free = 1241.69M  (encrypted)"
    assert parse_swapusage(text) == int(806.31 * 2**20)
    assert parse_swapusage("total = 4.00G  used = 1.50G  free = 2.50G") == int(1.5 * 2**30)
    assert parse_swapusage("garbage") == 0


def test_parse_gpu_util() -> None:
    line = '"PerformanceStatistics" = {"Device Utilization %"=37,"Renderer Utilization %"=12}'
    assert parse_gpu_util(line) == 37.0
    assert parse_gpu_util("nothing here") is None


def test_probes_fall_back_when_subprocess_fails(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    def boom(*_a: object, **_k: object) -> None:
        raise OSError("no such binary")

    monkeypatch.setattr(probes.subprocess, "run", boom)
    probes._last_logged.clear()
    assert read_pressure_level() == 1
    assert read_gpu_util() is None
    assert read_swapusage() == 0
    assert read_vm_stat().pageouts == 0


def test_failure_logging_is_rate_limited(monkeypatch, caplog) -> None:  # type: ignore[no-untyped-def]
    def boom(*_a: object, **_k: object) -> None:
        raise OSError("x")

    now = [1000.0]
    monkeypatch.setattr(probes.subprocess, "run", boom)
    monkeypatch.setattr(probes, "_clock", lambda: now[0])
    probes._last_logged.clear()
    with caplog.at_level("WARNING"):
        read_gpu_util()
        read_gpu_util()
        assert len(caplog.records) == 1
        now[0] += 61
        read_gpu_util()
        assert len(caplog.records) == 2


def test_live_probes_return_sane_values() -> None:
    assert read_pressure_level() in (1, 2, 4)
    assert read_vm_stat().page_size > 0
