"""Client-side rate limiting for provider calls: a token bucket and Binance weight tracking."""

import asyncio
import time
from collections.abc import Awaitable, Callable, Mapping

Sleep = Callable[[float], Awaitable[None]]

WEIGHT_HEADER = "X-MBX-USED-WEIGHT-1M"


class TokenBucket:
    """Allows `rate_per_min` requests a minute, with bursts up to that same number."""

    def __init__(
        self,
        rate_per_min: int,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Sleep = asyncio.sleep,
    ) -> None:
        if rate_per_min < 1:
            raise ValueError("rate_per_min must be at least 1")
        self._capacity = float(rate_per_min)
        self._per_second = rate_per_min / 60.0
        self._clock = clock
        self._sleep = sleep
        self._tokens = self._capacity
        self._stamp = clock()
        self._lock = asyncio.Lock()  # waiters are served in order

    @property
    def limit(self) -> int:
        return int(self._capacity)

    @property
    def used(self) -> int:
        """Requests spent from the bucket right now (read-only view)."""
        # Pure: what the bucket would hold now, without writing back.
        tokens = min(
            self._capacity, self._tokens + (self._clock() - self._stamp) * self._per_second
        )
        return round(self._capacity - tokens)

    def _refill(self) -> None:
        now = self._clock()
        self._tokens = min(self._capacity, self._tokens + (now - self._stamp) * self._per_second)
        self._stamp = now

    async def acquire(self, n: int = 1) -> None:
        if n < 1 or n > self._capacity:
            raise ValueError(f"cannot acquire {n} tokens from a bucket of {self._capacity:g}")
        async with self._lock:
            while True:
                self._refill()
                if self._tokens >= n:
                    self._tokens -= n
                    return
                await self._sleep((n - self._tokens) / self._per_second)


class WeightTracker:
    """Tracks Binance's request weight for the current minute and stays under a ceiling."""

    def __init__(
        self,
        limit_per_min: int,
        ceiling: float = 0.8,
        *,
        now: Callable[[], float] = time.time,
        sleep: Sleep = asyncio.sleep,
    ) -> None:
        self._limit = limit_per_min
        self._ceiling = ceiling
        self._now = now
        self._sleep = sleep
        self._minute = int(now() // 60)
        self._used = 0
        self._lock = asyncio.Lock()

    @property
    def limit(self) -> int:
        return self._limit

    @property
    def used(self) -> int:
        if int(self._now() // 60) != self._minute:
            return 0  # a new minute has begun; the next acquire/observe resets the count
        return self._used

    def _roll(self) -> None:
        minute = int(self._now() // 60)
        if minute != self._minute:
            self._minute = minute
            self._used = 0

    def observe(self, headers: Mapping[str, str]) -> None:
        """Adopt the server's own count from a response, which beats our estimate."""
        raw = {k.upper(): v for k, v in headers.items()}.get(WEIGHT_HEADER)
        if raw is None:
            return
        try:
            value = int(raw)
        except ValueError:
            return
        self._roll()
        self._used = value

    async def acquire(self, weight: int) -> None:
        """Reserve `weight`; once that would pass the ceiling, wait for the next minute."""
        async with self._lock:
            self._roll()
            if self._used > 0 and self._used + weight > self._ceiling * self._limit:
                await self._sleep(60.0 - (self._now() % 60.0) + 0.05)  # just past the boundary
                self._roll()
            self._used += weight
