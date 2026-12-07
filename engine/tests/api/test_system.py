import json
from dataclasses import replace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from quantora_engine.context import EngineContext
from quantora_engine.core.errors import UnsupportedHardware
from quantora_engine.core.paths import DataPaths
from quantora_engine.core.secrets import SecretStore
from quantora_engine.hardware.detector import HardwareInfo
from quantora_engine.hardware.monitor import MetricsSample
from quantora_engine.resources import pressure
from quantora_engine.resources.profiles import PROFILES, Profile


def test_hardware(client: TestClient, auth: dict[str, str], fake_hardware: HardwareInfo) -> None:
    r = client.get("/system/hardware", headers=auth)
    assert r.status_code == 200
    body = r.json()
    assert body["chip"] == fake_hardware.chip
    assert body["memsize_bytes"] == fake_hardware.memsize_bytes
    assert body["suggested_profile"] == "economy"
    assert client.get("/system/hardware").status_code == 401


def _status_with_metrics(client: TestClient, auth: dict[str, str]) -> dict[str, Any]:
    import asyncio

    assert client.portal is not None
    for _ in range(300):
        body: dict[str, Any] = client.get("/system/status", headers=auth).json()
        if body["metrics"] is not None:
            return body
        client.portal.call(asyncio.sleep, 0.01)
    raise AssertionError("the monitor never produced a sample")


def test_status_shape(client: TestClient, auth: dict[str, str], fake_sample: MetricsSample) -> None:
    body = _status_with_metrics(client, auth)
    assert set(body) == {"metrics", "pressure", "resources", "profile"}
    assert body["metrics"]["cpu_pct"] == fake_sample.cpu_pct
    assert body["metrics"]["t"] == int(fake_sample.t * 1000)  # epoch ms
    assert body["metrics"]["top_processes"] == [["Safari", 900 * 2**20]]
    assert body["pressure"] == {
        "state": "normal",
        "swap_delta_60s": 0,
        "compressed_delta_60s": 0,
        "pageout_rate": 0.0,
        "level": 1,
    } | {"thresholds": body["pressure"]["thresholds"]}
    assert body["resources"]["used_mb"] == 0
    assert body["resources"]["budget_mb"] == 2560
    assert body["resources"]["active"] == []
    assert body["profile"] == {"override": False, **_wire(PROFILES["economy"])}
    assert client.get("/system/status").status_code == 401


def test_status_exposes_pressure_thresholds_equal_to_pressure_constants(
    client: TestClient, auth: dict[str, str], fake_sample: MetricsSample
) -> None:
    body = _status_with_metrics(client, auth)
    assert body["pressure"]["thresholds"] == {
        "swap_elevated": pressure.ELEVATED_SWAP_DELTA,
        "swap_critical": pressure.CRITICAL_SWAP_DELTA,
        "compressed_elevated": pressure.ELEVATED_COMPRESSED_DELTA,
        "pageout_elevated": pressure.ELEVATED_PAGEOUT_RATE,
        "pageout_critical": pressure.CRITICAL_PAGEOUT_RATE,
    }


def _wire(profile: Profile) -> dict[str, Any]:
    """The profile as `/system/status` shows it. Cache and model fields stay off that route."""
    hidden = {
        "analysis_cache_mb",
        "model_budget_mb",
        "model_slots",
        "model_idle_unload_s",
        "default_samples",
        "sample_batch",
    }
    return {k: v for k, v in vars(profile).items() if k not in hidden}


def _audit(ctx: EngineContext) -> list[tuple[str, str, dict[str, Any]]]:
    rows = ctx.app_db.execute("SELECT kind, action, detail FROM audit_log ORDER BY id")
    return [(r["kind"], r["action"], json.loads(r["detail"])) for r in rows]


def test_put_profile(client: TestClient, ctx: EngineContext, auth: dict[str, str]) -> None:
    limits: list[tuple[int, int]] = []
    original = ctx.market_db.apply_limits

    def spy(memory_mb: int, threads: int) -> None:
        limits.append((memory_mb, threads))
        original(memory_mb, threads)

    ctx.market_db.apply_limits = spy  # type: ignore[method-assign]

    r = client.put("/settings/profile", json={"profile": "performance"}, headers=auth)
    assert r.status_code == 200
    assert r.json() == {"override": True, **_wire(PROFILES["performance"])}
    assert ctx.rm.profile.name == "performance"
    assert limits == [(3072, 6)]
    assert ctx.settings_cache.profile_override == "performance"
    assert _audit(ctx) == [("settings", "update", {"changes": {"profile_override": "performance"}})]
    assert client.get("/system/status", headers=auth).json()["profile"]["name"] == "performance"

    r = client.put("/settings/profile", json={"profile": None}, headers=auth)
    assert r.json() == {"override": False, **_wire(PROFILES["economy"])}  # suggested again
    assert ctx.rm.profile.name == "economy"
    assert limits[-1] == (1024, 2)

    r = client.put("/settings/profile", json={"profile": "turbo"}, headers=auth)
    assert r.status_code == 422
    assert client.put("/settings/profile", json={"profile": "economy"}).status_code == 401


def test_put_settings_profile_override_applies_profile(
    client: TestClient, ctx: EngineContext, auth: dict[str, str]
) -> None:
    body = {"theme": "daylight", "profile_override": "balanced"}
    assert client.put("/settings", json=body, headers=auth).status_code == 200
    assert ctx.rm.profile.name == "balanced"
    assert _audit(ctx) == [("settings", "update", {"changes": body})]  # one atomic change


def test_intel_mac_is_refused(paths: DataPaths, fake_hardware: HardwareInfo) -> None:
    intel = replace(fake_hardware, arm64=False, chip="Intel Core i7")
    with pytest.raises(UnsupportedHardware):
        EngineContext.create(paths, SecretStore(), hardware=intel)
    assert not paths.app_db.exists()  # refused before any database was opened
