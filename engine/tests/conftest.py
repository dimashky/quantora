"""Shared fixtures."""

import logging
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from quantora_engine import context
from quantora_engine.api.app import create_app
from quantora_engine.context import EngineContext
from quantora_engine.core.logging import _HANDLER_NAME, configure_logging
from quantora_engine.core.paths import DataPaths
from quantora_engine.core.secrets import SecretStore
from quantora_engine.hardware.detector import HardwareInfo
from quantora_engine.hardware.monitor import MetricsSample
from quantora_engine.resources.manager import ResourceManager

FAKE_HARDWARE = HardwareInfo(
    arm64=True,
    chip="Apple M2",
    memsize_bytes=16 * 2**30,
    p_cores=4,
    e_cores=4,
    gpu_cores=10,
    macos="15.1",
    disk_free_bytes=200 * 2**30,
)

FAKE_SAMPLE = MetricsSample(
    t=1_700_000_000.0, level=1, swap_used=0, compressed_bytes=2**30, wired_bytes=2**31,
    pageouts_total=0, cpu_pct=12.5, engine_footprint=300 * 2**20, app_footprint=None,
    top_processes=[("Safari", 900 * 2**20)], gpu_pct=None, disk_free=200 * 2**30,
    data_dir_bytes=4096,
)  # fmt: skip


@pytest.fixture
def fake_hardware() -> HardwareInfo:
    return FAKE_HARDWARE


@pytest.fixture
def fake_sample() -> MetricsSample:
    return FAKE_SAMPLE


@pytest.fixture(autouse=True)
def _fake_machine(monkeypatch: pytest.MonkeyPatch) -> None:
    """EngineContext never probes the real Mac in tests: fixed hardware, a fake sampler."""

    def detect(**_: object) -> HardwareInfo:
        return FAKE_HARDWARE

    def sample_fn(*_: object, **__: object) -> Callable[[], MetricsSample]:
        return lambda: FAKE_SAMPLE

    monkeypatch.setattr(context, "detect_hardware", detect)
    monkeypatch.setattr(context, "default_sample_fn", sample_fn)


@pytest.fixture(autouse=True)
def _no_resource_leaks(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Every ResourceManager built during a test must end with nothing leased."""
    created: list[ResourceManager] = []
    original = ResourceManager.__init__

    def tracking_init(self: ResourceManager, *args: object, **kwargs: object) -> None:
        original(self, *args, **kwargs)  # type: ignore[arg-type]
        created.append(self)

    monkeypatch.setattr(ResourceManager, "__init__", tracking_init)
    yield
    for rm in created:
        snap = rm.snapshot()
        assert snap["used_mb"] == 0, f"leaked memory: {snap}"
        assert snap["model_used_mb"] == 0, f"leaked model memory: {snap}"
        assert snap["active"] == [], f"leaked leases: {snap}"


PORT = 48123
TOKEN = "test-token-0123456789abcdef0123456789abcdef"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def token() -> str:
    return TOKEN


@pytest.fixture
def auth() -> dict[str, str]:
    return dict(AUTH)


@pytest.fixture
def paths(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> DataPaths:
    monkeypatch.setenv("QUANTORA_DATA_DIR", str(tmp_path))
    p = DataPaths.from_env()
    p.ensure()
    return p


@pytest.fixture
def ctx(paths: DataPaths) -> Iterator[EngineContext]:
    c = EngineContext.create(paths, SecretStore())
    yield c
    c.close()


@pytest.fixture
def client(ctx: EngineContext) -> Iterator[TestClient]:
    app = create_app(ctx, TOKEN, lambda: PORT)
    with TestClient(app, base_url=f"http://127.0.0.1:{PORT}") as c:
        yield c


@pytest.fixture
def engine_log(
    paths: DataPaths,
) -> Iterator[Callable[[Callable[[], list[str]]], Callable[[], str]]]:
    """`engine_log(secrets)` sets up the engine's file log as `main` does (redacting what
    `secrets()` returns) and gives back a reader of everything logged so far."""
    root = logging.getLogger()
    level = root.level

    def setup(secrets: Callable[[], list[str]]) -> Callable[[], str]:
        configure_logging(paths, secrets=secrets)

        def read() -> str:
            for h in root.handlers:
                h.flush()
            return "".join(p.read_text() for p in paths.logs.glob("*.log*"))

        return read

    yield setup
    for h in list(root.handlers):
        if h.get_name() == _HANDLER_NAME:
            root.removeHandler(h)
            h.close()
    root.setLevel(level)
