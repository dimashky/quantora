"""Symbol lists fill themselves: going online, starting online, or saving an Alpaca key
queues a fetch for each usable provider whose list is still empty."""

import asyncio
import threading
from collections.abc import AsyncIterator

import pytest

from quantora_engine.context import EngineContext
from quantora_engine.core.settings import SettingsPatch
from quantora_engine.data import sync
from quantora_engine.data.symbols import SymbolRef
from quantora_engine.tasks.queue import TaskRecord

_DONE = {"completed", "failed", "cancelled", "interrupted"}


def _ref(provider: str, symbol: str) -> SymbolRef:
    return SymbolRef(provider=provider, provider_symbol=symbol, symbol=symbol, asset_class="crypto")


@pytest.fixture
async def auto(ctx: EngineContext) -> AsyncIterator[EngineContext]:
    """The engine as `main` runs it: automatic symbol lists on, providers faked."""
    ctx.auto_symbol_lists = True
    ctx._loop = asyncio.get_running_loop()  # as start() records it

    async def binance_symbols() -> list[SymbolRef]:
        return [_ref("binance", "BTCUSDT"), _ref("binance", "ETHUSDT")]

    async def alpaca_symbols() -> list[SymbolRef]:
        return [_ref("alpaca", "SPY")]

    ctx.providers["binance"].list_symbols = binance_symbols  # type: ignore[method-assign]
    ctx.providers["alpaca"].list_symbols = alpaca_symbols  # type: ignore[method-assign]
    yield ctx
    await ctx.queue.shutdown(timeout_s=1)
    await ctx.gateway.aclose()
    ctx.bus.close()


async def settled(ctx: EngineContext) -> list[TaskRecord]:
    """Let the background check run, then wait for every refresh it queued to finish."""
    await ctx.background_idle()
    async with asyncio.timeout(10):
        while any(r.state not in _DONE for r in ctx.queue.list()):
            await asyncio.sleep(0.01)
    return [r for r in ctx.queue.list() if r.type == sync.REFRESH_TASK]


def _key(ctx: EngineContext) -> None:
    ctx.secrets.set("alpaca.key_id", "id")
    ctx.secrets.set("alpaca.secret_key", "secret")


async def test_going_online_fetches_lists_of_usable_providers(auto: EngineContext) -> None:
    auto.set_network_mode("sync")
    refreshes = await settled(auto)
    # Alpaca has no key, so only Binance is fetched.
    assert [(r.params["provider"], r.state, r.priority) for r in refreshes] == [
        ("binance", "completed", "maintenance")
    ]
    assert [h.provider_symbol for h in auto.symbols.search("usdt")] == ["BTCUSDT", "ETHUSDT"]


async def test_a_provider_with_a_list_is_not_fetched_again(auto: EngineContext) -> None:
    auto.symbols.replace("binance", [_ref("binance", "BTCUSDT")])
    auto.set_network_mode("sync")
    assert await settled(auto) == []


async def test_offline_fetches_nothing(auto: EngineContext) -> None:
    auto.fill_symbol_lists_soon()
    assert await settled(auto) == []


async def test_off_by_default(ctx: EngineContext) -> None:
    assert ctx.auto_symbol_lists is False
    ctx.set_network_mode("sync")
    assert await settled(ctx) == []
    ctx.set_network_mode("offline")


async def test_saving_an_alpaca_key_fetches_its_list(auto: EngineContext) -> None:
    auto.symbols.replace("binance", [_ref("binance", "BTCUSDT")])
    auto.set_network_mode("sync")
    await settled(auto)
    _key(auto)
    # The control channel reports secrets from its own thread.
    t = threading.Thread(
        target=auto.record_secret_change, args=("alpaca.secret_key",), kwargs={"removed": False}
    )
    t.start()
    t.join()
    await asyncio.sleep(0.05)  # the hop onto the event loop
    refreshes = await settled(auto)
    assert [(r.params["provider"], r.state) for r in refreshes] == [("alpaca", "completed")]
    assert auto.symbols.get("alpaca", "SPY") is not None


async def test_removing_a_key_fetches_nothing(auto: EngineContext) -> None:
    auto.symbols.replace("binance", [_ref("binance", "BTCUSDT")])
    auto.set_network_mode("sync")
    await settled(auto)
    auto.record_secret_change("alpaca.secret_key", removed=True)
    await asyncio.sleep(0.05)
    assert await settled(auto) == []


async def test_starting_online_fetches_missing_lists(auto: EngineContext) -> None:
    _key(auto)
    auto.update_settings(SettingsPatch(network_mode="sync"))  # persisted, as at a relaunch
    await auto.start()
    try:
        refreshes = await settled(auto)
        assert sorted(r.params["provider"] for r in refreshes) == ["alpaca", "binance"]
    finally:
        auto.monitor.stop()  # the one thing start() adds; the fixture closes the rest
