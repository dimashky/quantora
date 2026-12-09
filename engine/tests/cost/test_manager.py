import threading
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

from quantora_engine.core.errors import EngineError
from quantora_engine.core.settings import Budget, LlmPrices, ModelPrice, Settings
from quantora_engine.cost.ledger import Ledger
from quantora_engine.cost.manager import BudgetExceeded, CostManager, Estimate
from quantora_engine.cost.prices import PriceMissing, Usage, cost_micros
from quantora_engine.store.sqlite import DEFAULT_MIGRATIONS, AppDB

PRICE = ModelPrice(input=1.0, cached_input=0.1, output=4.0)  # micro-dollars per token


class Clock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now.timestamp()


class Env:
    def __init__(self, tmp: Path, **budget: float) -> None:
        self.db = AppDB.open(tmp / "app.db", DEFAULT_MIGRATIONS)
        self.settings = Settings(
            llm_prices=LlmPrices(as_of="2026-12-09", models={"m": PRICE}),
            budget=Budget(
                **{"month_usd": 100, "day_usd": 100, "run_usd": 100, "call_usd": 100, **budget}
            ),
        )
        self.tz = UTC
        self.clock = Clock(datetime(2026, 12, 15, 12, tzinfo=UTC))
        self.ledger = Ledger(self.db, lambda: self.tz, self.clock)
        self.events = 0
        self.mgr = CostManager(self.ledger, lambda: self.settings, self._bump)

    def _bump(self) -> None:
        self.events += 1

    def reserve(self, micros: int, backend: str = "api_key", research_id: str | None = None):  # type: ignore[no-untyped-def]
        return self.mgr.reserve(
            backend=backend,
            model="m",
            tier="light",
            purpose="intent",
            estimate=Estimate(10, 10, micros),
            research_id=research_id,
        )


@pytest.fixture
def env(tmp_path: Path) -> Env:
    return Env(tmp_path)


def test_cost_arithmetic() -> None:
    usage = Usage(input_tokens=1000, cached_tokens=400, output_tokens=200)
    assert cost_micros(PRICE, usage) == round(600 * 1.0 + 400 * 0.1 + 200 * 4.0)
    assert cost_micros(PRICE, Usage(input_tokens=5, cached_tokens=9)) == round(5 * 0.1)


def test_missing_price_refused(env: Env) -> None:
    with pytest.raises(PriceMissing) as err:
        env.mgr.estimate("api_key", "unknown", 100, 10)
    assert err.value.code == "cost.price_missing"


def test_settle_records_actual_cost_and_event(env: Env) -> None:
    with env.reserve(500) as res:
        assert env.mgr.settle(res, Usage(input_tokens=100, output_tokens=10)) == 140
    spend = env.mgr.spend("day")
    assert spend.cost_micros == 140 and spend.calls == 1 and spend.by_model == {"m": 140}
    assert env.events == 1


def test_call_cap_boundary(tmp_path: Path) -> None:
    e = Env(tmp_path, call_usd=0.000500)  # 500 micro-dollars
    with e.reserve(500):  # exactly at the cap passes
        pass
    with pytest.raises(BudgetExceeded):
        with e.reserve(501):
            pass
    refused = e.db.execute("SELECT error_code FROM llm_calls WHERE status = 'refused'")
    assert [r["error_code"] for r in refused] == ["cost.budget_exceeded"]


def test_day_cap_counts_spent_plus_in_flight(tmp_path: Path) -> None:
    e = Env(tmp_path, day_usd=0.001)  # 1000 micros
    with e.reserve(600) as a:
        with pytest.raises(BudgetExceeded):  # a is still held
            with e.reserve(401):
                pass
        with e.reserve(400):
            pass
        e.mgr.settle(a, Usage(input_tokens=600))
    with pytest.raises(BudgetExceeded):
        with e.reserve(401):
            pass


def test_run_cap(tmp_path: Path) -> None:
    e = Env(tmp_path, run_usd=0.001)
    with e.reserve(700, research_id="r1") as a:
        e.mgr.settle(a, Usage(input_tokens=700))
    with pytest.raises(BudgetExceeded):
        with e.reserve(301, research_id="r1"):
            pass
    with e.reserve(301, research_id="r2"):  # another run has its own cap
        pass


def test_failure_releases_hold_and_logs(env: Env) -> None:
    class Boom(EngineError):
        pass

    with pytest.raises(Boom):
        with env.reserve(500):
            raise Boom("llm.auth_failed", "no")
    assert env.mgr.spend("day").cost_micros == 0
    rows = env.db.execute("SELECT status, error_code FROM llm_calls")
    assert [(r["status"], r["error_code"]) for r in rows] == [("failed", "llm.auth_failed")]
    assert env.mgr._held == {}  # noqa: SLF001


def test_month_rollover_uses_display_zone(env: Env) -> None:
    env.tz = timezone(timedelta(hours=-5))
    env.clock.now = datetime(2026, 12, 1, 3, 0, tzinfo=UTC)  # still Nov 30 at UTC-5
    with env.reserve(10) as res:
        env.mgr.settle(res, Usage(input_tokens=100))
    env.clock.now = datetime(2026, 12, 1, 6, 0, tzinfo=UTC)  # Dec 1 at UTC-5
    assert env.mgr.spend("month").calls == 0
    env.tz = UTC  # in UTC both calls are December
    env.clock.now = datetime(2026, 12, 1, 6, 0, tzinfo=UTC)
    assert env.mgr.spend("month").calls == 1


def test_concurrent_reservations_cannot_overspend(tmp_path: Path) -> None:
    e = Env(tmp_path, day_usd=0.001)
    granted: list[int] = []
    gate = threading.Barrier(8)
    held = threading.Event()

    def worker() -> None:
        gate.wait()
        try:
            with e.reserve(300):
                granted.append(1)
                held.wait(2)
        except BudgetExceeded:
            pass

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    while len(granted) < 3 and any(t.is_alive() for t in threads):
        threading.Event().wait(0.01)
    threading.Event().wait(0.2)
    held.set()
    for t in threads:
        t.join()
    assert len(granted) == 3  # 3 x 300 = 900 <= 1000 < 4 x 300


def test_cached_hit_costs_nothing(env: Env) -> None:
    env.mgr.record_cached(
        backend="api_key", model="m", tier="light", purpose="intent", research_id=None
    )
    spend = env.mgr.spend("day")
    assert spend.cost_micros == 0 and spend.calls == 1


def test_chatgpt_request_and_token_caps(tmp_path: Path) -> None:
    e = Env(tmp_path)
    e.settings = e.settings.model_copy(
        update={"budget": Budget(chatgpt_day_requests=2, chatgpt_day_tokens=100)}
    )
    for _ in range(2):
        with e.reserve(0, backend="chatgpt") as res:
            assert e.mgr.settle(res, Usage(input_tokens=10, output_tokens=10)) == 0
    with pytest.raises(BudgetExceeded) as err:
        with e.reserve(0, backend="chatgpt"):
            pass
    assert "request" in err.value.message
    e.settings = e.settings.model_copy(
        update={"budget": Budget(chatgpt_day_requests=10, chatgpt_day_tokens=50)}
    )
    with pytest.raises(BudgetExceeded) as err2:  # 40 used + estimate of 20 tokens > 50
        with e.reserve(0, backend="chatgpt"):
            pass
    assert "token" in err2.value.message
