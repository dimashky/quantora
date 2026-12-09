"""The call ledger (`llm_calls`): the single source of spend."""

import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, tzinfo
from typing import Literal

from quantora_engine.cost.prices import Usage
from quantora_engine.store.sqlite import AppDB

Status = Literal["ok", "refused", "failed", "cached"]
Period = Literal["day", "month"]


@dataclass(frozen=True)
class Spend:
    period: Period
    since_ms: int
    cost_micros: int
    calls: int
    tokens: int
    by_model: dict[str, int]  # model -> micro-dollars


def period_start_ms(period: Period, now_s: float, tz: tzinfo) -> int:
    now = datetime.fromtimestamp(now_s, tz)
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if period == "month":
        start = start.replace(day=1)
    return int(start.timestamp() * 1000)


class Ledger:
    def __init__(
        self,
        db: AppDB,
        tz_getter: Callable[[], tzinfo],
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._db = db
        self._tz = tz_getter
        self._clock = clock

    def record(
        self,
        *,
        backend: str,
        model: str,
        tier: str,
        purpose: str,
        status: Status,
        research_id: str | None = None,
        usage: Usage | None = None,
        cost_micros: int = 0,
        error_code: str | None = None,
    ) -> None:
        usage = usage or Usage()
        with self._db.tx() as conn:
            conn.execute(
                "INSERT INTO llm_calls (ts, backend, model, tier, purpose, research_id, "
                "input_tokens, cached_tokens, output_tokens, reasoning_tokens, cost_usd_micros, "
                "status, error_code) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    int(self._clock() * 1000),
                    backend,
                    model,
                    tier,
                    purpose,
                    research_id,
                    usage.input_tokens,
                    usage.cached_tokens,
                    usage.output_tokens,
                    usage.reasoning_tokens,
                    cost_micros,
                    status,
                    error_code,
                ),
            )

    def spend(self, period: Period) -> Spend:
        since = period_start_ms(period, self._clock(), self._tz())
        rows = self._db.execute(
            "SELECT model, COUNT(*) AS n, SUM(cost_usd_micros) AS cost, "
            "SUM(input_tokens + output_tokens) AS tokens FROM llm_calls "
            "WHERE ts >= ? AND status IN ('ok', 'cached') GROUP BY model",
            (since,),
        )
        by_model = {r["model"]: int(r["cost"] or 0) for r in rows}
        return Spend(
            period,
            since,
            sum(by_model.values()),
            sum(int(r["n"]) for r in rows),
            sum(int(r["tokens"] or 0) for r in rows),
            by_model,
        )

    def requests_today(self, backend: str) -> int:
        since = period_start_ms("day", self._clock(), self._tz())
        rows = self._db.execute(
            "SELECT COUNT(*) AS n FROM llm_calls WHERE ts >= ? AND backend = ? AND status = 'ok'",
            (since, backend),
        )
        return int(rows[0]["n"])

    def tokens_today(self, backend: str) -> int:
        since = period_start_ms("day", self._clock(), self._tz())
        rows = self._db.execute(
            "SELECT SUM(input_tokens + output_tokens) AS t FROM llm_calls "
            "WHERE ts >= ? AND backend = ? AND status = 'ok'",
            (since, backend),
        )
        return int(rows[0]["t"] or 0)

    def run_cost(self, research_id: str) -> int:
        rows = self._db.execute(
            "SELECT SUM(cost_usd_micros) AS c FROM llm_calls "
            "WHERE research_id = ? AND status IN ('ok', 'cached')",
            (research_id,),
        )
        return int(rows[0]["c"] or 0)

    def last_refusal(self) -> dict[str, object] | None:
        rows = self._db.execute(
            "SELECT ts, model, error_code FROM llm_calls WHERE status = 'refused' "
            "ORDER BY id DESC LIMIT 1"
        )
        return dict(rows[0]) if rows else None
