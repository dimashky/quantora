"""Where a finished forecast goes. 3A keeps one in memory; 3C stores it."""

from __future__ import annotations

from typing import Protocol


class ForecastSink(Protocol):
    async def save(self, result: object) -> str: ...


class MemorySink:
    """Test sink. It keeps every result this process produced."""

    def __init__(self) -> None:
        self.saved: list[object] = []

    async def save(self, result: object) -> str:
        self.saved.append(result)
        run_id = getattr(result, "run_id", "")
        return str(run_id)
