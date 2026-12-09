"""Hard spending caps. Nothing is sent without a reservation, and a reservation is refused
when it would pass a cap. Actual cost comes from the provider's usage after the call."""

import itertools
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from quantora_engine.core.errors import EngineError
from quantora_engine.core.settings import Settings
from quantora_engine.cost.ledger import Ledger, Period, Spend
from quantora_engine.cost.prices import (
    Usage,
    cost_micros,
    estimate_input_tokens,
    price_for,
    usd_to_micros,
)


class BudgetExceeded(EngineError):
    status = 409

    def __init__(self, cap: str, detail: str) -> None:
        super().__init__(
            "cost.budget_exceeded",
            f"This would pass your {cap} limit ({detail}), so Quantora did not send it.",
            "Raise the limit in Settings, under AI, or wait for it to reset.",
        )


@dataclass(frozen=True)
class Estimate:
    input_tokens: int
    output_tokens: int
    micros: int  # 0 on a subscription backend

    @property
    def tokens(self) -> int:
        return self.input_tokens + self.output_tokens


@dataclass
class Reservation:
    id: int
    backend: str
    model: str
    tier: str
    purpose: str
    research_id: str | None
    estimate: Estimate
    settled: bool = False
    cost_micros: int = 0


def _usd(micros: int) -> str:
    return f"${micros / 1_000_000:.4f}"


class CostManager:
    def __init__(
        self,
        ledger: Ledger,
        settings_getter: Callable[[], Settings],
        on_change: Callable[[], None] | None = None,
    ) -> None:
        self.ledger = ledger
        self._settings = settings_getter
        self._on_change = on_change
        self._lock = threading.Lock()
        self._ids = itertools.count(1)
        self._held: dict[int, Reservation] = {}

    # -- estimate ----------------------------------------------------------

    def estimate(self, backend: str, model: str, chars: int, max_output_tokens: int) -> Estimate:
        """Local estimate: the input at the uncached price, the output at its full cap."""
        tokens = estimate_input_tokens(chars)
        if backend != "api_key":
            return Estimate(tokens, max_output_tokens, 0)
        price = price_for(self._settings().llm_prices, model)
        micros = cost_micros(price, Usage(input_tokens=tokens, output_tokens=max_output_tokens))
        return Estimate(tokens, max_output_tokens, micros)

    # -- reserve / settle --------------------------------------------------

    @contextmanager
    def reserve(
        self,
        *,
        backend: str,
        model: str,
        tier: str,
        purpose: str,
        estimate: Estimate,
        research_id: str | None = None,
    ) -> Iterator[Reservation]:
        """Hold the estimate or refuse. Leaving the block without `settle` releases the hold
        and records a failed call."""
        res = Reservation(next(self._ids), backend, model, tier, purpose, research_id, estimate)
        with self._lock:
            try:
                self._check(res)
            except EngineError as exc:
                self.ledger.record(
                    backend=backend,
                    model=model,
                    tier=tier,
                    purpose=purpose,
                    status="refused",
                    research_id=research_id,
                    error_code=exc.code,
                )
                raise
            self._held[res.id] = res
        try:
            yield res
        except BaseException as exc:
            code = exc.code if isinstance(exc, EngineError) else type(exc).__name__
            self._release(res)
            self.ledger.record(
                backend=backend,
                model=model,
                tier=tier,
                purpose=purpose,
                status="failed",
                research_id=research_id,
                error_code=code,
            )
            raise
        else:
            if not res.settled:
                self._release(res)

    def settle(self, res: Reservation, usage: Usage) -> int:
        """Record the real usage and drop the hold. Returns the actual cost in micro-dollars."""
        micros = 0
        if res.backend == "api_key":
            micros = cost_micros(price_for(self._settings().llm_prices, res.model), usage)
        with self._lock:
            self.ledger.record(
                backend=res.backend,
                model=res.model,
                tier=res.tier,
                purpose=res.purpose,
                status="ok",
                research_id=res.research_id,
                usage=usage,
                cost_micros=micros,
            )
            self._held.pop(res.id, None)
        res.settled = True
        res.cost_micros = micros
        self._changed()
        return micros

    def record_cached(
        self, *, backend: str, model: str, tier: str, purpose: str, research_id: str | None
    ) -> None:
        self.ledger.record(
            backend=backend,
            model=model,
            tier=tier,
            purpose=purpose,
            status="cached",
            research_id=research_id,
        )
        self._changed()

    def spend(self, period: Period) -> Spend:
        return self.ledger.spend(period)

    # -- internals ---------------------------------------------------------

    def _release(self, res: Reservation) -> None:
        with self._lock:
            self._held.pop(res.id, None)

    def _changed(self) -> None:
        if self._on_change is not None:
            self._on_change()

    def _check(self, res: Reservation) -> None:
        """Caller holds the lock. Landing exactly on a cap is allowed; one micro over is not."""
        budget = self._settings().budget
        est = res.estimate
        held = list(self._held.values())
        if res.backend != "api_key":
            requests = self.ledger.requests_today(res.backend) + sum(
                1 for h in held if h.backend == res.backend
            )
            if requests + 1 > budget.chatgpt_day_requests:
                raise BudgetExceeded("daily request", f"{budget.chatgpt_day_requests} requests")
            tokens = self.ledger.tokens_today(res.backend) + sum(
                h.estimate.tokens for h in held if h.backend == res.backend
            )
            if tokens + est.tokens > budget.chatgpt_day_tokens:
                raise BudgetExceeded("daily token", f"{budget.chatgpt_day_tokens:,} tokens")
            return
        in_flight = sum(h.estimate.micros for h in held if h.backend == "api_key")
        if est.micros > usd_to_micros(budget.call_usd):
            raise BudgetExceeded(
                "per-call",
                f"about {_usd(est.micros)} against {_usd(usd_to_micros(budget.call_usd))}",
            )
        if res.research_id is not None:
            run = self.ledger.run_cost(res.research_id) + sum(
                h.estimate.micros for h in held if h.research_id == res.research_id
            )
            if run + est.micros > usd_to_micros(budget.run_usd):
                raise BudgetExceeded(
                    "per-research",
                    f"{_usd(run + est.micros)} against {_usd(usd_to_micros(budget.run_usd))}",
                )
        periods: tuple[tuple[Period, float], ...] = (
            ("day", budget.day_usd),
            ("month", budget.month_usd),
        )
        for period, cap in periods:
            spent = self.ledger.spend(period).cost_micros
            if spent + in_flight + est.micros > usd_to_micros(cap):
                raise BudgetExceeded(
                    period,
                    f"{_usd(spent + in_flight + est.micros)} against {_usd(usd_to_micros(cap))}",
                )
