"""Provider status and the connection test for Data -> Providers."""

import time
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel

from quantora_engine.api.deps import Ctx
from quantora_engine.context import EngineContext
from quantora_engine.core.errors import EngineError, NotFound
from quantora_engine.data.providers.alpaca import AlpacaProvider
from quantora_engine.data.providers.binance import BinanceProvider

router = APIRouter(tags=["providers"])

ProviderImpl = AlpacaProvider | BinanceProvider


class CapabilitiesOut(BaseModel):
    timeframes: list[str]
    asset_classes: list[str]
    earliest: str  # YYYY-MM-DD
    volume_scope: Literal["consolidated", "single_venue"]
    has_turnover: bool
    delay_ms: int


class SymbolsOut(BaseModel):
    count: int
    fetched_at_ms: int | None


class LastError(BaseModel):
    code: str
    message: str
    at_ms: int | None  # null only for errors recorded before the time was kept


class Rate(BaseModel):
    kind: Literal["token_bucket", "weight"]
    used: int
    limit: int


class ProviderStatus(BaseModel):
    id: Literal["alpaca", "binance"]
    needs_key: bool
    key_present: bool
    key_type: Literal["paper", "live"] | None
    capabilities: CapabilitiesOut
    symbols: SymbolsOut
    last_error: LastError | None
    rate: Rate


class TestResult(BaseModel):
    __test__ = False  # not a pytest class

    ok: Literal[True]
    latency_ms: int


class MissingKey(EngineError):
    """A local setup problem (no key saved), so 409 rather than the upstream-fault 502."""

    status = 409

    def __init__(self) -> None:
        super().__init__(
            "provider.missing_credentials",
            "Quantora needs your Alpaca key before it can test the connection.",
            "Add your Alpaca key in Settings, then try again.",
        )


def _provider(ctx: EngineContext, provider_id: str) -> ProviderImpl:
    p = ctx.providers.get(provider_id)
    if not isinstance(p, AlpacaProvider | BinanceProvider):
        raise NotFound(f"There is no data provider called {provider_id!r}.")
    return p


def _symbols(ctx: EngineContext, provider_id: str) -> SymbolsOut:
    with ctx.market_db.cursor() as cur:
        count, fetched = cur.execute(
            "SELECT count(*), epoch_ms(max(fetched_at)) FROM symbol_universe WHERE provider = ?",
            [provider_id],
        ).fetchone() or (0, None)
    return SymbolsOut(count=count, fetched_at_ms=fetched)


def _last_error(ctx: EngineContext, provider_id: str) -> LastError | None:
    with ctx.market_db.cursor() as cur:
        row = cur.execute(
            "SELECT last_error_code, last_error, epoch_ms(last_error_at) FROM coverage "
            "WHERE source = ? AND last_error IS NOT NULL "
            "ORDER BY last_error_at DESC NULLS LAST LIMIT 1",
            [provider_id],
        ).fetchone()
    if row is None:
        return None
    return LastError(code=row[0] or "provider.sync_failed", message=row[1], at_ms=row[2])


def _status(ctx: EngineContext, p: ProviderImpl) -> ProviderStatus:
    caps = p.capabilities()
    used, limit = p.rate_state()
    is_alpaca = isinstance(p, AlpacaProvider)
    key_present = (
        is_alpaca
        and ctx.secrets.get("alpaca.key_id") is not None
        and ctx.secrets.get("alpaca.secret_key") is not None
    )
    key_type: Literal["paper", "live"] | None = None
    if key_present:
        key_type = "live" if ctx.secrets.get("alpaca.key_type") == "live" else "paper"
    return ProviderStatus(
        id="alpaca" if is_alpaca else "binance",
        needs_key=is_alpaca,
        key_present=key_present,
        key_type=key_type,
        capabilities=CapabilitiesOut(
            timeframes=list(caps.timeframes),
            asset_classes=list(caps.asset_classes),
            earliest=caps.earliest.isoformat(),
            volume_scope=caps.volume_scope,
            has_turnover=caps.has_turnover,
            delay_ms=caps.delay_ms,
        ),
        symbols=_symbols(ctx, p.id),
        last_error=_last_error(ctx, p.id),
        rate=Rate(
            kind="token_bucket" if is_alpaca else "weight",
            used=used,
            limit=limit,
        ),
    )


# Plain `def`: DuckDB reads run in FastAPI's threadpool, never on the event loop.
@router.get("/providers")
def list_providers(ctx: Ctx) -> list[ProviderStatus]:
    return [_status(ctx, _provider(ctx, pid)) for pid in ("alpaca", "binance")]


@router.post("/providers/{provider_id}/test")
async def test_provider(provider_id: str, ctx: Ctx) -> TestResult:
    p = _provider(ctx, provider_id)
    if isinstance(p, AlpacaProvider) and not (
        ctx.secrets.get("alpaca.key_id") and ctx.secrets.get("alpaca.secret_key")
    ):
        raise MissingKey()
    started = time.monotonic()
    await p.ping()  # through the gateway: audited, refused when offline
    return TestResult(ok=True, latency_ms=round((time.monotonic() - started) * 1000))
