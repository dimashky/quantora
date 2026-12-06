"""Indicator definitions, parameter validation and canonical keys."""

import math
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, Field

from quantora_engine.analysis.annualise import bars_per_day
from quantora_engine.analysis.errors import BadParams

MAX_SPECS = 8
# relvol_tod keeps one history per time-of-day slot: more than this many bars a day makes its
# cache and first-valid scan too costly (crypto 1m is 1440; equity 1m is 390 in regular hours,
# up to 960 with extended hours, which this table does not see). Its n is capped at 60 for the
# same reason: the state is slots x n floats.
MAX_SLOTS_PER_DAY = 500

INTRADAY_TFS: frozenset[str] = frozenset({"1m", "5m", "15m", "30m", "1h", "4h"})

Number = int | float


class ParamSpec(BaseModel):
    name: str
    kind: Literal["int", "float"]
    default: float
    min: float
    max: float


class OutputDef(BaseModel):
    name: str
    kind: Literal["float", "flag"]


Cluster = Literal["trend_following", "oscillator", "volatility_band", "volume_flow"]


class IndicatorDef(BaseModel):
    id: str
    label: str
    family: Literal["trend", "momentum", "volatility", "volume"]
    cluster: Cluster
    inputs: tuple[str, ...]
    outputs: tuple[OutputDef, ...]
    params: tuple[ParamSpec, ...]
    recursive: bool
    needs_volume: bool
    intraday_only: bool


class Spec(BaseModel):
    id: str
    params: dict[str, float] = Field(default_factory=dict)


@dataclass(frozen=True)
class ResolvedSpec:
    id: str
    params: dict[str, Number]
    key: str  # canonical, e.g. "sma(n=50)"
    prefix: str  # column prefix, e.g. "sma_50"


def _period(name: str, default: int) -> ParamSpec:
    return ParamSpec(name=name, kind="int", default=default, min=2, max=1000)


def _count(name: str, default: int) -> ParamSpec:
    """A smoothing length: a whole number from 1 (no smoothing) to 1000."""
    return ParamSpec(name=name, kind="int", default=default, min=1, max=1000)


def _out(*names: str, flag: tuple[str, ...] = ()) -> tuple[OutputDef, ...]:
    return tuple(OutputDef(name=n, kind="flag" if n in flag else "float") for n in names)


def _def(
    id_: str,
    label: str,
    family: Literal["trend", "momentum", "volatility", "volume"],
    cluster: Cluster,
    inputs: tuple[str, ...],
    outputs: tuple[OutputDef, ...],
    params: tuple[ParamSpec, ...],
    *,
    recursive: bool,
    needs_volume: bool = False,
    intraday_only: bool = False,
) -> IndicatorDef:
    return IndicatorDef(
        id=id_,
        label=label,
        family=family,
        cluster=cluster,
        inputs=inputs,
        outputs=outputs,
        params=params,
        recursive=recursive,
        needs_volume=needs_volume,
        intraday_only=intraday_only,
    )


REGISTRY: dict[str, IndicatorDef] = {
    d.id: d
    for d in (
        _def(
            "sma",
            "Simple moving average",
            "trend",
            "trend_following",
            ("close",),
            _out("value"),
            (_period("n", 50),),
            recursive=False,
        ),
        _def(
            "ema",
            "Exponential moving average",
            "trend",
            "trend_following",
            ("close",),
            _out("value"),
            (_period("n", 20),),
            recursive=True,
        ),
        _def(
            "bbands",
            "Bollinger bands",
            "volatility",
            "volatility_band",
            ("close",),
            _out("mid", "upper", "lower"),
            (_period("n", 20), ParamSpec(name="k", kind="float", default=2.0, min=0.1, max=10.0)),
            recursive=False,
        ),
        _def(
            "rsi",
            "Relative strength index",
            "momentum",
            "oscillator",
            ("close",),
            _out("value"),
            (_period("n", 14),),
            recursive=True,
        ),
        _def(
            "macd",
            "MACD",
            "momentum",
            "trend_following",
            ("close",),
            _out("macd", "signal", "hist"),
            (_period("fast", 12), _period("slow", 26), _period("signal", 9)),
            recursive=True,
        ),
        _def(
            "atr",
            "Average true range",
            "volatility",
            "volatility_band",
            ("high", "low", "close"),
            _out("value"),
            (_period("n", 14),),
            recursive=True,
        ),
        _def(
            "obv",
            "On-balance volume",
            "volume",
            "volume_flow",
            ("close", "volume"),
            _out("value", "restart", flag=("restart",)),
            (),
            recursive=True,
            needs_volume=True,
        ),
        _def(
            "vwap",
            "Volume-weighted average price",
            "volume",
            "volume_flow",
            ("high", "low", "close", "volume"),
            _out("value"),
            (),
            recursive=False,
            needs_volume=True,
            intraday_only=True,
        ),
        _def(
            "relvol",
            "Relative volume",
            "volume",
            "volume_flow",
            ("volume",),
            _out("value"),
            (_period("n", 20),),
            recursive=False,
            needs_volume=True,
        ),
        _def(
            "relvol_tod",
            "Relative volume (time of day)",
            "volume",
            "volume_flow",
            ("volume",),
            _out("value"),
            (ParamSpec(name="n", kind="int", default=20, min=2, max=60),),
            recursive=False,
            needs_volume=True,
            intraday_only=True,
        ),
        _def(
            "pv_flow",
            "Price-volume flow",
            "volume",
            "volume_flow",
            ("close", "volume"),
            # div is +1 / -1 / 0, so it is a float column (a flag column would lose the sign)
            _out("flow", "div"),
            (_period("n", 20),),
            recursive=False,
            needs_volume=True,
        ),
        _def(
            "breakout",
            "Breakout participation",
            "volume",
            "volume_flow",
            ("high", "low", "close", "volume"),
            _out("value", "dir"),  # dir is +1 / -1 / 0: a float column, as supertrend.direction
            (_period("n", 20), _period("rv", 20)),
            recursive=False,
            needs_volume=True,
        ),
        _def(
            "stoch",
            "Stochastic oscillator",
            "momentum",
            "oscillator",
            ("high", "low", "close"),
            _out("k", "d"),
            (_period("n", 14), _count("k", 3), _count("d", 3)),
            recursive=False,
        ),
        _def(
            "willr",
            "Williams %R",
            "momentum",
            "oscillator",
            ("high", "low", "close"),
            _out("value"),
            (_period("n", 14),),
            recursive=False,
        ),
        _def(
            "roc",
            "Rate of change",
            "momentum",
            "oscillator",
            ("close",),
            _out("value"),
            (_period("n", 12),),
            recursive=False,
        ),
        _def(
            "cci",
            "Commodity channel index",
            "momentum",
            "oscillator",
            ("high", "low", "close"),
            _out("value"),
            (_period("n", 20),),
            recursive=False,
        ),
        _def(
            "cmf",
            "Chaikin money flow",
            "volume",
            "volume_flow",
            ("high", "low", "close", "volume"),
            _out("value"),
            (_period("n", 20),),
            recursive=False,
            needs_volume=True,
        ),
        _def(
            "mfi",
            "Money flow index",
            "volume",
            "volume_flow",
            ("high", "low", "close", "volume"),
            _out("value"),
            (_period("n", 14),),
            recursive=False,
            needs_volume=True,
        ),
        _def(
            "hv",
            "Historical volatility",
            "volatility",
            "volatility_band",
            ("close",),
            _out("value"),
            (_period("n", 20),),
            recursive=False,
        ),
        _def(
            "adx",
            "Average directional index",
            "trend",
            "trend_following",
            ("high", "low", "close"),
            _out("adx", "plus_di", "minus_di"),
            (_period("n", 14),),
            recursive=True,
        ),
        _def(
            "supertrend",
            "Supertrend",
            "trend",
            "trend_following",
            ("high", "low", "close"),
            # direction is +1 / -1, so it is a float column: flag columns are cast to uint8
            # when read, which would lose the sign.
            _out("value", "direction"),
            (
                _period("n", 10),
                ParamSpec(name="mult", kind="float", default=3.0, min=0.1, max=10.0),
            ),
            recursive=True,
        ),
        _def(
            "keltner",
            "Keltner channel",
            "volatility",
            "volatility_band",
            ("high", "low", "close"),
            _out("mid", "upper", "lower"),
            (
                _period("ema", 20),
                _period("atr", 10),
                ParamSpec(name="mult", kind="float", default=2.0, min=0.1, max=10.0),
            ),
            recursive=True,
        ),
        _def(
            "ad",
            "Accumulation/distribution",
            "volume",
            "volume_flow",
            ("high", "low", "close", "volume"),
            _out("value", "restart", flag=("restart",)),
            (),
            recursive=True,
            needs_volume=True,
        ),
        _def(
            "stochrsi",
            "Stochastic RSI",
            "momentum",
            "oscillator",
            ("close",),
            _out("k", "d"),
            (_period("rsi", 14), _period("stoch", 14), _count("k", 3), _count("d", 3)),
            recursive=True,
        ),
        _def(
            "ichimoku",
            "Ichimoku cloud",
            "trend",
            "trend_following",
            ("high", "low", "close"),
            # All five are unshifted: the chart applies the displacement by bar index.
            _out("tenkan", "kijun", "senkou_a", "senkou_b", "chikou"),
            (_period("tenkan", 9), _period("kijun", 26), _period("senkou_b", 52)),
            recursive=False,
        ),
        _def(
            "swing",
            "Swing pivots",
            "trend",
            "trend_following",
            ("high", "low"),
            # high and low are the pivot bar's price, emitted at the confirmation bar; lag is k
            # on every valid row so the chart can shift markers back without the parameters.
            _out("high", "low", "lag"),
            (ParamSpec(name="k", kind="int", default=5, min=2, max=50),),
            recursive=False,
        ),
    )
}


def volume_window(rs: ResolvedSpec) -> int:
    """Bars (ending at, and including, the current one) whose volume feeds one output value.

    A missing-volume bar anywhere in that span makes the value null for that reason.
    """
    if rs.id == "cmf":
        return int(rs.params["n"])
    if rs.id == "mfi":
        return int(rs.params["n"]) + 1  # n flows need n + 1 bars
    return 1


def _bad(message: str, hint: str) -> BadParams:
    return BadParams(message, hint)


def _fmt(value: Number) -> str:
    return str(value) if isinstance(value, int) else repr(value)


def _resolve_param(ind: IndicatorDef, p: ParamSpec, raw: float) -> Number:
    label = f"{p.name} for {ind.id}"
    if isinstance(raw, bool) or not math.isfinite(raw):
        raise _bad(f"The value of {label} is not a usable number.", "Use a plain number.")
    if p.kind == "int":
        if raw != int(raw):
            raise _bad(
                f"The {label} must be a whole number, not {raw}.",
                f"Use a whole number from {int(p.min)} to {int(p.max)}.",
            )
        value: Number = int(raw)
    else:
        value = float(raw)
    if not p.min <= value <= p.max:
        lo, hi = (int(p.min), int(p.max)) if p.kind == "int" else (p.min, p.max)
        raise _bad(
            f"The {label} is {_fmt(value)}, outside the allowed range.",
            f"Use a value from {lo} to {hi}.",
        )
    return value


def _resolve(spec: Spec, tf: str, asset_class: str | None) -> ResolvedSpec:
    ind = REGISTRY.get(spec.id)
    if ind is None:
        raise _bad(
            f"There is no indicator called '{spec.id}'.",
            "Choose one of: " + ", ".join(REGISTRY) + ".",
        )
    names = {p.name for p in ind.params}
    for name in spec.params:
        if name not in names:
            allowed = ", ".join(sorted(names)) or "none"
            raise _bad(
                f"The indicator '{ind.id}' has no parameter called '{name}'.",
                f"Its parameters are: {allowed}.",
            )
    if ind.intraday_only and tf not in INTRADAY_TFS:
        raise _bad(
            f"{ind.label} cannot be calculated on {tf} bars.",
            f"{ind.label} needs intraday bars (4h or shorter), because it works within a day.",
        )
    if ind.id == "relvol_tod" and asset_class is not None:
        per_day = bars_per_day(tf, asset_class)
        if per_day is not None and per_day > MAX_SLOTS_PER_DAY:
            raise _bad(
                f"{ind.label} cannot be calculated on {tf} bars of this market ({per_day} a day).",
                "Time-of-day relative volume needs a timeframe of 5m or higher on 24/7 markets.",
            )
    values: dict[str, Number] = {
        p.name: _resolve_param(ind, p, spec.params.get(p.name, p.default)) for p in ind.params
    }
    if ind.id == "macd" and not values["fast"] < values["slow"]:
        raise _bad(
            "For MACD the fast period must be smaller than the slow period.",
            f"You gave fast={values['fast']} and slow={values['slow']}.",
        )
    key = f"{ind.id}({','.join(f'{n}={_fmt(values[n])}' for n in sorted(values))})"
    parts = [_fmt(values[p.name]).replace(".", "p") for p in ind.params]
    prefix = "_".join([ind.id, *parts])
    return ResolvedSpec(id=ind.id, params=values, key=key, prefix=prefix)


def validate_specs(
    specs: list[Spec], *, tf: str, asset_class: str | None = None
) -> list[ResolvedSpec]:
    if not specs:
        raise _bad("No indicators were requested.", "Name at least one indicator.")
    if len(specs) > MAX_SPECS:
        raise _bad(
            f"{len(specs)} indicators were requested; the limit is {MAX_SPECS}.",
            "Remove some indicators and try again.",
        )
    out: list[ResolvedSpec] = []
    seen: set[str] = set()
    for spec in specs:
        rs = _resolve(spec, tf, asset_class)
        if rs.key in seen:
            raise _bad(
                f"The indicator {rs.key} was requested twice.",
                "Ask for each indicator and parameter set once.",
            )
        seen.add(rs.key)
        out.append(rs)
    return out


def column_names(rs: ResolvedSpec) -> list[str]:
    return [f"{rs.prefix}.{o.name}" for o in REGISTRY[rs.id].outputs]
