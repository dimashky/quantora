# ADR 003: Alpaca and Binance as data providers

Status: accepted

## Context
Phase 1 needs free, official market data for equities and crypto, plus file import. It must be usable for personal research.

## Decision
- **Alpaca** (free plan) for equities: history since 2016, 200 calls/min (we stay at 180), consolidated SIP bars with the last 15 minutes withheld. A free account is required.
- **Binance** public klines for crypto: no key, 1m to 1M timeframes, with `data-api.binance.vision` first and `api.binance.com` as fallback.
- File import (CSV/Parquet) for everything else.

## Consequences
- Alpaca SIP volume must be verified live in M4. If it is not consolidated, it is relabelled `single_venue`.
- Binance volume is single-venue and labelled that way.
- A Coinbase adapter is built only if Binance becomes unreachable.

## Alternatives
- **Tiingo:** free intraday volume is IEX-only and limited to 50 requests/hour. Rejected.
