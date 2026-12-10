"""Authenticated stream for the visible chart's provisional candle and last price."""

import asyncio
import time
from dataclasses import asdict
from typing import Literal

from fastapi import APIRouter, WebSocket
from pydantic import BaseModel, Field, ValidationError
from starlette.websockets import WebSocketDisconnect

from quantora_engine.api.routes.bars import Timeframe
from quantora_engine.api.security import WS_PROTOCOL
from quantora_engine.context import EngineContext
from quantora_engine.core.errors import EngineError, ProviderError
from quantora_engine.data.live_iex import Sessions, equity_window, stream_iex
from quantora_engine.data.providers.alpaca import AlpacaProvider
from quantora_engine.data.providers.base import LiveUpdate
from quantora_engine.data.providers.binance import BinanceProvider
from quantora_engine.data.symbols import SymbolRef
from quantora_engine.net.gateway import BlockedByNetworkMode

router = APIRouter()
Feed = Literal["binance", "alpaca_iex"]
Status = Literal["connecting", "live", "market_closed", "reconnecting", "unavailable"]


class Selection(BaseModel):
    instrument_id: int = Field(gt=0)
    tf: Timeframe
    source: str
    sessions: Sessions


def _selection(ctx: EngineContext, sel: Selection) -> tuple[Feed, SymbolRef] | None:
    inst = ctx.instruments.get(sel.instrument_id)
    source = sel.source
    feed: Feed
    if inst.provider == "binance" and inst.asset_class == "crypto" and source == "binance":
        feed = "binance"
    elif (
        inst.provider == "alpaca"
        and inst.asset_class in ("equity", "etf")
        and source == ("derived:alpaca-30m" if sel.tf in ("1h", "4h") else "alpaca")
    ):
        feed = "alpaca_iex"
    else:
        return None
    if not any(c.source == source and c.timeframe == sel.tf for c in ctx.coverage.get(inst.id)):
        return None
    ref = SymbolRef.model_validate(inst.model_dump(include=set(SymbolRef.model_fields)))
    return feed, ref


async def _stream(
    ws: WebSocket, ctx: EngineContext, sel: Selection, feed: Feed, ref: SymbolRef
) -> None:
    retry = 1

    async def send(
        status: Status, update: LiveUpdate | None = None, reason: str | None = None
    ) -> None:
        await ws.send_json({
            "status": status, "feed": feed, "reason": reason,
            "observed_at": time.time_ns() // 1_000_000,
            **asdict(update or LiveUpdate()),
        })  # fmt: skip

    async def emit(update: LiveUpdate) -> None:
        nonlocal retry
        retry = 1
        await send("live", update)

    await send("connecting")
    last_closed: int | None = None
    while ctx.settings_cache.network_mode != "offline":
        failure: str | None = None
        try:
            if feed == "binance":
                binance = ctx.providers.get("binance")
                if not isinstance(binance, BinanceProvider):
                    await send("unavailable")
                    return
                update = await binance.live_candle(ref, sel.tf)
                # Ignore a stale replica response around rollover.
                if (
                    update.closed_ts is None
                    or last_closed is None
                    or update.closed_ts >= last_closed
                ):
                    last_closed = update.closed_ts if update.closed_ts is not None else last_closed
                    await emit(update)
                await ctx.gateway.sleep(2)
            else:
                alpaca = ctx.providers.get("alpaca")
                if not isinstance(alpaca, AlpacaProvider):
                    await send("unavailable")
                    return
                now = time.time_ns() // 1_000_000
                window = await asyncio.to_thread(equity_window, now, sel.tf, sel.sessions)
                if window is None:
                    await send("market_closed")
                    await ctx.gateway.sleep(5)
                    continue
                async with ctx.iex_live_lock:
                    # A prior chart may have been closing while this one was waiting.
                    now = time.time_ns() // 1_000_000
                    window = await asyncio.to_thread(equity_window, now, sel.tf, sel.sessions)
                    if window is not None:
                        await stream_iex(alpaca, ref, sel.tf, sel.sessions, window, emit)
        except BlockedByNetworkMode:
            return
        except ProviderError as exc:
            failure = exc.code
        except (TimeoutError, ValueError, TypeError, KeyError, OverflowError):
            failure = "provider.bad_response"
        if failure is None:
            continue
        if failure in (
            "provider.missing_credentials",
            "provider.invalid_credentials",
            "provider.iex_rejected",
        ):
            await send("unavailable", reason=failure)
            return
        await send("reconnecting", reason=failure)
        try:
            wait = 60 if failure in ("provider.banned", "provider.rate_limited") else retry
            await ctx.gateway.sleep(wait)
        except BlockedByNetworkMode:
            return
        retry = min(30, retry * 2)


async def _disconnected(ws: WebSocket) -> None:
    while (await ws.receive())["type"] != "websocket.disconnect":
        pass


@router.websocket("/live-candle")
async def live_candle(ws: WebSocket) -> None:
    await ws.accept(subprotocol=WS_PROTOCOL)
    ctx: EngineContext = ws.app.state.ctx
    try:
        sel = Selection.model_validate(dict(ws.query_params))
        value = await asyncio.to_thread(_selection, ctx, sel)
    except (ValidationError, EngineError):
        value = None
    if value is None:
        await ws.close(code=1008)
        return
    if ctx.settings_cache.network_mode == "offline":
        await ws.close(code=1000)
        return
    feed, ref = value
    producer = asyncio.create_task(_stream(ws, ctx, sel, feed, ref))
    receiver = asyncio.create_task(_disconnected(ws))
    try:
        done, _ = await asyncio.wait((producer, receiver), return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            task.result()
        if receiver not in done:
            await ws.close(code=1000)
    except WebSocketDisconnect:
        pass
    finally:
        for task in (producer, receiver):
            if not task.done():
                task.cancel()
        await asyncio.gather(producer, receiver, return_exceptions=True)
