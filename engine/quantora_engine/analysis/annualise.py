"""Bars per year, used to annualise volatility and similar statistics."""

_CRYPTO_PER_DAY = {"1m": 1440, "5m": 288, "15m": 96, "30m": 48, "1h": 24, "4h": 6}
# Regular 390-minute session. 1h is 7, not 6.5: equity 1h bars are derived from 30m
# regular-session bars, so a day has six full hours plus one half-hour bucket. 4h is 2.
_EQUITY_PER_DAY = {"1m": 390, "5m": 78, "15m": 26, "30m": 13, "1h": 7, "4h": 2}
_CRYPTO_DAYS = 365
_EQUITY_DAYS = 252
_CALENDAR = {"1W": 52.0, "1M": 12.0}


def periods_per_year(tf: str, asset_class: str) -> float:
    """Bars per year for a timeframe: 1D crypto is 365, 1D equity is 252.

    Equity 1h is an approximation (7 per session): the derived 1h buckets are two 30m bars
    each, with a trailing half-hour bucket, so this slightly overstates a full-hour count.
    """
    if asset_class not in ("equity", "etf", "crypto"):
        raise ValueError(f"unknown asset class '{asset_class}'")
    if tf in _CALENDAR:
        return _CALENDAR[tf]
    crypto = asset_class == "crypto"
    if tf == "1D":
        return float(_CRYPTO_DAYS if crypto else _EQUITY_DAYS)
    table, days = (_CRYPTO_PER_DAY, _CRYPTO_DAYS) if crypto else (_EQUITY_PER_DAY, _EQUITY_DAYS)
    if tf not in table:
        raise ValueError(f"unknown timeframe '{tf}'")
    return float(days * table[tf])


def bars_per_day(tf: str, asset_class: str) -> int | None:
    """Bars in one trading day for an intraday timeframe; None for daily and above."""
    table = _CRYPTO_PER_DAY if asset_class == "crypto" else _EQUITY_PER_DAY
    return table.get(tf)
