// @vitest-environment jsdom
/**
 * The chart's edge requests against a stand-in for Lightweight Charts that behaves like
 * 5.3.0 where it matters here (checked in Chromium against the real library): `setData`
 * fires the visible-logical-range handlers synchronously, and when the last bar is in view
 * new bars on the right move the view along with them.
 */
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
} from "@testing-library/react";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";

import { CANVAS_FONT } from "../../design/tokens";
import type { BarsPage } from "../../engine/bars";
import type { IndicatorDef, IndicatorResult } from "../../engine/indicators";
import type { Drawing } from "./drawings";
import { Chart } from "./Chart";
import { CloudPrimitive } from "./cloudPrimitive";
import type { Detection } from "./patternLines";
import type { ChartIndicator } from "./indicatorSeries";
import type { LiveCandleFrame } from "./liveCandle";
import { type BarWindow, mergeNewer, windowFromPage } from "./window";

type Range = { from: number; to: number } | null;

const BASE_COLORS = {
  night: "#101011",
  deepSlate: "#151516",
  raised: "#1d1d1f",
  hover: "#242427",
  hairline: "#2a2a2d",
  mist: "#a3a3a3",
  snow: "#fafafa",
  rise: "#4ade80",
  fall: "#ff6b6b",
  riseText: "#4ade80",
  fallText: "#ff6b6b",
  amber: "#ff9f0a",
  amberText: "#ff9f0a",
  primary: "#0ddd8d",
  onPrimary: "#06281b",
  accent: "#31d495",
  accentSoft: "#0f2a22",
  series1: "#7AA2FF",
  series2: "#C084FC",
  series3: "#F472B6",
  series4: "#22D3EE",
  series5: "#E5E24A",
  series6: "#2DD4BF",
  series7: "#A3E635",
  series8: "#9A8CFF",
};

const lwc = vi.hoisted(() => {
  const state = {
    n: 0,
    range: null as { from: number; to: number } | null,
    listeners: new Set<(r: { from: number; to: number } | null) => void>(),
    stretch: {} as { price?: number; volume?: number },
    moves: new Set<(p: { logical?: number; time?: number }) => void>(),
    clicks: new Set<(p: unknown) => void>(),
    colors: null as Record<string, string> | null,
    options: null as unknown,
    // Real Lightweight Charts works the visible range out lazily, so a range set from
    // code is not always reported to subscribers at once. Quiet models that.
    quiet: false,
  };
  const fire = () => {
    for (const l of state.listeners) l(state.range);
  };
  const setRange = (r: { from: number; to: number }) => {
    const prev = state.range;
    state.range = r;
    if (!state.quiet && (prev?.from !== r.from || prev.to !== r.to)) fire();
  };
  interface Pane {
    series: Set<MockSeries>;
    stretch: number | null;
  }
  interface MockSeries {
    kind: string;
    pane: Pane;
    options: Record<string, unknown>;
    data: unknown[];
    priceLines: unknown[];
    [k: string]: unknown;
  }
  const panes: Pane[] = [];
  const all = new Set<MockSeries>();
  interface MockMarkers {
    host: unknown;
    markers: Record<string, unknown>[];
    detached: boolean;
  }
  const markerPlugins: MockMarkers[] = [];
  let made = 0;
  const series = (kind: string, pane: Pane): MockSeries => {
    const main = made++ === 0;
    const s: MockSeries = {
      kind,
      pane,
      options: {},
      data: [],
      priceLines: [],
      coordinateToPrice: (y: number) => 100 - y,
      applyOptions: (o: Record<string, unknown>) => {
        Object.assign(s.options, o);
      },
      attachPrimitive: (p: unknown) => {
        s.primitives = ((s.primitives as number | undefined) ?? 0) + 1;
        s.live = [...((s.live as unknown[] | undefined) ?? []), p];
      },
      detachPrimitive: (p: unknown) => {
        s.live = ((s.live as unknown[] | undefined) ?? []).filter(
          (x) => x !== p,
        );
      },
      priceScale: () => ({ applyOptions: () => undefined }),
      createPriceLine: (o: object) => {
        const line = { ...o, applyOptions: () => undefined };
        s.priceLines.push(line);
        return line;
      },
      removePriceLine: (l: unknown) => {
        s.priceLines = s.priceLines.filter((x) => x !== l);
      },
      update: (point: unknown) => {
        s.data = [...s.data.slice(0, -1), point];
      },
      setData: (data: unknown[]) => {
        s.data = data;
        if (!main) return;
        const added = data.length - state.n;
        const lastVisible =
          state.range !== null && state.range.to >= state.n - 1;
        state.n = data.length;
        if (state.range && added > 0 && lastVisible)
          setRange({
            from: state.range.from + added,
            to: state.range.to + added,
          });
      },
    };
    return s;
  };
  const chart = {
    applyOptions: () => undefined,
    // Like the library: an index past the last pane makes a new one.
    addSeries: (def: { kind: string }, options: object, index = 0) => {
      let pane = panes[index];
      if (!pane) {
        pane = { series: new Set(), stretch: null };
        panes.push(pane);
      }
      const s = series(def.kind, pane);
      Object.assign(s.options, options);
      pane.series.add(s);
      all.add(s);
      return s;
    },
    // Like the library: a pane left without series goes away.
    removeSeries: (s: MockSeries) => {
      s.pane.series.delete(s);
      all.delete(s);
      if (s.pane.series.size === 0) panes.splice(panes.indexOf(s.pane), 1);
    },
    removePane: (i: number) => {
      const pane = panes[i];
      if (!pane) return;
      for (const s of pane.series) all.delete(s);
      panes.splice(i, 1);
    },
    priceScale: () => ({ applyOptions: () => undefined }),
    panes: () =>
      panes.map((pane, i) => ({
        setStretchFactor: (f: number) => {
          pane.stretch = f;
          if (i === 0) state.stretch.price = f;
          if (i === 1) state.stretch.volume = f;
        },
      })),
    subscribeCrosshairMove: (
      l: (p: { logical?: number; time?: number }) => void,
    ) => {
      state.moves.add(l);
    },
    unsubscribeCrosshairMove: (
      l: (p: { logical?: number; time?: number }) => void,
    ) => {
      state.moves.delete(l);
    },
    subscribeClick: (l: (p: unknown) => void) => {
      state.clicks.add(l);
    },
    unsubscribeClick: (l: (p: unknown) => void) => {
      state.clicks.delete(l);
    },
    setCrosshairPosition: () => undefined,
    remove: () => undefined,
    timeScale: () => ({
      getVisibleLogicalRange: () => state.range,
      setVisibleLogicalRange: setRange,
      subscribeVisibleLogicalRangeChange: (l: (r: Range) => void) => {
        state.listeners.add(l);
      },
      unsubscribeVisibleLogicalRangeChange: (l: (r: Range) => void) => {
        state.listeners.delete(l);
      },
      logicalToCoordinate: () => null,
    }),
  };
  return {
    state,
    panes,
    seriesCount: () => all.size,
    allSeries: () => [...all],
    markerPlugins,
    seriesOf: (kind: string) => [...all].filter((s) => s.kind === kind),
    reset: () => {
      state.n = 0;
      state.range = null;
      state.listeners.clear();
      state.moves.clear();
      state.clicks.clear();
      state.stretch = {};
      state.options = null;
      state.quiet = false;
      state.colors = null;
      panes.length = 0;
      markerPlugins.length = 0;
      all.clear();
      made = 0;
    },
    module: {
      createChart: (_el: unknown, options: unknown) => {
        state.options = options;
        return chart;
      },
      CandlestickSeries: { kind: "candles" },
      HistogramSeries: { kind: "histogram" },
      LineSeries: { kind: "line" },
      ColorType: { Solid: "solid" },
      CrosshairMode: { Normal: 0 },
      LineStyle: { Solid: 0, Dashed: 2, LargeDashed: 3 },
      createSeriesMarkers: (
        host: unknown,
        initial: Record<string, unknown>[],
      ) => {
        const plugin: MockMarkers = {
          host,
          markers: initial,
          detached: false,
        };
        markerPlugins.push(plugin);
        return {
          setMarkers: (m: Record<string, unknown>[]) => {
            plugin.markers = m;
          },
          markers: () => plugin.markers,
          detach: () => {
            plugin.detached = true;
            plugin.markers = [];
          },
        };
      },
    },
  };
});

vi.mock("lightweight-charts", () => lwc.module);
vi.mock("../../shared/chartColors", () => ({
  useChartColors: () => lwc.state.colors ?? BASE_COLORS,
  withAlpha: (c: string) => c,
}));

beforeAll(() => {
  Object.defineProperty(document, "fonts", {
    configurable: true,
    value: { ready: new Promise(() => undefined) },
  });
});

afterEach(() => {
  cleanup();
  lwc.reset();
});

const HOUR = 3_600_000;
const T0 = Date.UTC(2026, 0, 1);

function page(start: number, n: number, hasMoreAfter: boolean): BarsPage {
  const ts = Float64Array.from({ length: n }, (_, i) => start + i * HOUR);
  const f = () => Float64Array.from({ length: n }, (_, i) => 100 + i);
  return {
    ts,
    tsDisplay: ts.slice(),
    open: f(),
    high: f(),
    low: f(),
    close: f(),
    volume: f(),
    flags: new Uint8Array(n),
    session: new Uint8Array(n),
    meta: {
      source: "binance",
      volumeScope: "single_venue",
      evidenceKind: "observed",
      adjust: "split",
      hasMoreBefore: false,
      hasMoreAfter,
    },
  };
}

function trimmedWindow(n: number): BarWindow {
  return windowFromPage(page(T0, n, true), {
    key: "2|1h|binance|all|UTC",
    instrumentId: 2,
    tf: "1h",
    source: "binance",
    zone: "UTC",
  });
}

describe("Chart fonts", () => {
  it("the price chart draws its axes in Geist", () => {
    render(<Chart win={trimmedWindow(100)} precision={2} onEdge={vi.fn()} />);
    const options = lwc.state.options as { layout: { fontFamily: string } };
    expect(options.layout.fontFamily).toBe(CANVAS_FONT);
  });
});

it("updates the forming candle separately and yields its timestamp to saved history", () => {
  const win = { ...trimmedWindow(100), hasMoreAfter: false };
  const ts = T0 + 100 * HOUR;
  const candle = {
    ts,
    end_ts: ts + HOUR,
    open: 100,
    high: 103,
    low: 99,
    close: 101,
  };
  const live: LiveCandleFrame = {
    status: "live",
    feed: "binance",
    observed_at: ts + 1000,
    price: 101,
    price_ts: null,
    closed_ts: ts - HOUR,
    candle,
  };
  const onEdge = vi.fn();
  const view = render(
    <Chart win={win} live={live} precision={2} onEdge={onEdge} />,
  );
  const [history, preview] = lwc.seriesOf("candles");
  expect(preview?.data).toEqual([
    { time: ts / 1000, open: 100, high: 103, low: 99, close: 101 },
  ]);
  act(() => {
    for (const move of lwc.state.moves) move({ logical: 100, time: ts / 1000 });
  });
  expect(view.getByText("Forming · Binance")).toBeTruthy();
  const original = history?.data;
  act(() => {
    lwc.state.range = { from: 10, to: 60 };
    view.rerender(
      <Chart
        win={win}
        live={{ ...live, price: 102, candle: { ...candle, close: 102 } }}
        precision={2}
        onEdge={onEdge}
      />,
    );
  });
  expect(history?.data).toBe(original);
  expect(preview?.data[0]).toMatchObject({ close: 102 });
  expect(view.container.querySelector('[data-k="c"]')?.textContent).toBe(
    "102.00",
  );
  expect(lwc.state.range).toEqual({ from: 10, to: 60 });

  const { win: saved } = mergeNewer(win, page(ts, 1, false));
  view.rerender(
    <Chart win={saved} live={live} precision={2} onEdge={onEdge} />,
  );
  expect(lwc.seriesOf("candles")).toEqual([history]);
  expect(history?.data).toHaveLength(101);
});

describe("Chart edge requests", () => {
  it("one forward load asks for one newer page, not a chain", () => {
    const onEdge = vi.fn();
    const win = trimmedWindow(1000);
    const view = render(<Chart win={win} precision={2} onEdge={onEdge} />);
    // Opened on its latest bars: the right edge is near, and the window was trimmed.
    expect(onEdge.mock.calls.filter(([e]) => e === "newer")).toHaveLength(1);

    // The newer page arrives. Lightweight Charts moves the view with the new bars and
    // reports it from inside setData; that is the chart's own update, not the user's.
    const { win: next } = mergeNewer(win, page(T0 + 1000 * HOUR, 500, true));
    act(() => {
      view.rerender(<Chart win={next} precision={2} onEdge={onEdge} />);
    });
    expect(onEdge.mock.calls.filter(([e]) => e === "newer")).toHaveLength(1);
    // The same bars stay in view.
    expect(lwc.state.range?.to).toBeLessThan(1000 + 6 + 1);

    // The user scrolls to the new right edge: now the next page is wanted.
    act(() => {
      lwc.state.range = null;
      for (const l of lwc.state.listeners) l({ from: 1300, to: 1499 });
    });
    expect(onEdge.mock.calls.filter(([e]) => e === "newer")).toHaveLength(2);
  });
});

describe("Chart volume splitter", () => {
  it("splitter moves by keyboard", () => {
    const onVolumeRatio = vi.fn();
    render(
      <Chart
        win={trimmedWindow(100)}
        precision={2}
        onEdge={() => undefined}
        volumeRatio={0.22}
        onVolumeRatio={onVolumeRatio}
      />,
    );
    const sep = screen.getByRole("separator", { name: "Resize volume pane" });
    expect(sep.getAttribute("aria-orientation")).toBe("horizontal");
    expect(sep.getAttribute("aria-valuenow")).toBe("0.22");
    expect(sep.getAttribute("aria-valuemin")).toBe("0.12");
    expect(sep.getAttribute("aria-valuemax")).toBe("0.4");
    expect(sep.tabIndex).toBe(0);
    // Up gives the volume pane more room, down less; steps of 0.02.
    fireEvent.keyDown(sep, { key: "ArrowUp" });
    expect(onVolumeRatio).toHaveBeenLastCalledWith(0.24);
    fireEvent.keyDown(sep, { key: "ArrowDown" });
    expect(onVolumeRatio).toHaveBeenLastCalledWith(0.2);
    fireEvent.keyDown(sep, { key: "Home" });
    expect(onVolumeRatio).toHaveBeenLastCalledWith(0.12);
    fireEvent.keyDown(sep, { key: "End" });
    expect(onVolumeRatio).toHaveBeenLastCalledWith(0.4);
  });

  it("the ratio sets the panes' stretch factors", () => {
    const view = render(
      <Chart
        win={trimmedWindow(100)}
        precision={2}
        onEdge={() => undefined}
        volumeRatio={0.3}
        onVolumeRatio={() => undefined}
      />,
    );
    expect(lwc.state.stretch).toEqual({ price: 0.7, volume: 0.3 });
    view.rerender(
      <Chart
        win={trimmedWindow(100)}
        precision={2}
        onEdge={() => undefined}
        volumeRatio={0.14}
        onVolumeRatio={() => undefined}
      />,
    );
    expect(lwc.state.stretch).toEqual({ price: 0.86, volume: 0.14 });
  });
});

describe("Chart focus", () => {
  /** Hourly bars with the opens at `hours` (UTC hours after T0). */
  function gappy(hours: number[]): BarWindow {
    const p = page(T0, hours.length, false);
    const ts = Float64Array.from(hours, (h) => T0 + h * HOUR);
    return windowFromPage(
      { ...p, ts, tsDisplay: ts.slice() },
      {
        key: "5|1h|alpaca|regular|UTC",
        instrumentId: 5,
        tf: "1h",
        source: "alpaca",
        zone: "UTC",
      },
    );
  }
  const centre = () =>
    lwc.state.range ? (lwc.state.range.from + lwc.state.range.to) / 2 : NaN;
  // 100 bars, then a weekend-sized hole of 60 h, then 100 more.
  const hours = [
    ...Array.from({ length: 100 }, (_, i) => i),
    ...Array.from({ length: 100 }, (_, i) => 160 + i),
  ];

  it("a ts in a gap between two bars centres on the first bar after it", () => {
    const win = gappy(hours);
    const view = render(
      <Chart win={win} precision={2} onEdge={() => undefined} />,
    );
    act(() => {
      view.rerender(
        <Chart
          win={win}
          precision={2}
          onEdge={() => undefined}
          focus={{ ts: T0 + 130 * HOUR, nonce: 1 }}
        />,
      );
    });
    expect(centre()).toBe(100);
  });

  it("a ts before the window's first bar centres on its first bar", () => {
    const win = gappy(hours);
    const view = render(
      <Chart win={win} precision={2} onEdge={() => undefined} />,
    );
    act(() => {
      view.rerender(
        <Chart
          win={win}
          precision={2}
          onEdge={() => undefined}
          focus={{ ts: T0 - 65 * HOUR, nonce: 1 }}
        />,
      );
    });
    expect(centre()).toBe(0);
  });
});

function fullWindow(n: number): BarWindow {
  return windowFromPage(page(T0, n, false), {
    key: "2|1h|binance|all|UTC",
    instrumentId: 2,
    tf: "1h",
    source: "binance",
    zone: "UTC",
  });
}

const scrollTo = (from: number, to: number) => {
  act(() => {
    lwc.state.range = { from, to };
    for (const l of lwc.state.listeners) l({ from, to });
  });
};

describe("Chart jump to now", () => {
  it("is hidden while the latest bar is in view", () => {
    render(<Chart win={fullWindow(500)} precision={2} onEdge={vi.fn()} />);
    expect(screen.queryByRole("button", { name: "Jump to now" })).toBeNull();
  });

  it("appears after scrolling back and brings the latest bar into view", () => {
    render(<Chart win={fullWindow(500)} precision={2} onEdge={vi.fn()} />);
    scrollTo(100, 220);
    fireEvent.click(screen.getByRole("button", { name: "Jump to now" }));
    // The same zoom, ending just past the latest bar.
    expect(lwc.state.range).toEqual({ from: 506 - 120, to: 506 });
    expect(screen.queryByRole("button", { name: "Jump to now" })).toBeNull();
  });

  it("is hidden when another dataset opens on its latest bars", () => {
    const view = render(
      <Chart win={fullWindow(500)} precision={2} onEdge={vi.fn()} />,
    );
    scrollTo(100, 220);
    expect(screen.getByRole("button", { name: "Jump to now" })).toBeTruthy();
    lwc.state.quiet = true;
    act(() => {
      view.rerender(
        <Chart
          win={windowFromPage(page(T0, 300, false), {
            key: "2|1D|binance|all|UTC",
            instrumentId: 2,
            tf: "1D",
            source: "binance",
            zone: "UTC",
          })}
          precision={2}
          onEdge={vi.fn()}
        />,
      );
    });
    expect(lwc.state.range).toEqual({ from: 300 - 160, to: 306 });
    expect(screen.queryByRole("button", { name: "Jump to now" })).toBeNull();
  });

  it("a window that stops short of the latest bar loads it, then moves there", () => {
    const onLatest = vi.fn();
    const view = render(
      <Chart
        win={trimmedWindow(500)}
        precision={2}
        onEdge={vi.fn()}
        onLatest={onLatest}
      />,
    );
    scrollTo(100, 220);
    fireEvent.click(screen.getByRole("button", { name: "Jump to now" }));
    expect(onLatest).toHaveBeenCalledTimes(1);
    // The latest page arrives: a window that reaches the dataset's end.
    act(() => {
      view.rerender(
        <Chart
          win={windowFromPage(page(T0 + 5000 * HOUR, 300, false), {
            key: "2|1h|binance|all|UTC",
            instrumentId: 2,
            tf: "1h",
            source: "binance",
            zone: "UTC",
          })}
          precision={2}
          onEdge={vi.fn()}
          onLatest={onLatest}
        />,
      );
    });
    expect(lwc.state.range).toEqual({ from: 306 - 120, to: 306 });
  });
});

describe("Chart indicators", () => {
  const defOf = (
    id: string,
    outputs: string[],
    params: { name: string; default: number; kind?: "int" | "float" }[],
  ): IndicatorDef => ({
    family: "trend",
    cluster: "trend_following",
    id,
    inputs: ["close"],
    intraday_only: false,
    label: id.toUpperCase(),
    needs_volume: false,
    outputs: outputs.map((name) => ({ kind: "float", name })),
    params: params.map((p) => ({
      name: p.name,
      default: p.default,
      kind: p.kind ?? "int",
      min: 2,
      max: 1000,
    })),
    recursive: false,
  });
  const defs: IndicatorDef[] = [
    defOf("sma", ["value"], [{ name: "n", default: 50 }]),
    defOf(
      "bbands",
      ["mid", "upper", "lower"],
      [
        { name: "n", default: 20 },
        { name: "k", default: 2, kind: "float" },
      ],
    ),
    defOf("rsi", ["value"], [{ name: "n", default: 14 }]),
    defOf(
      "macd",
      ["macd", "signal", "hist"],
      [
        { name: "fast", default: 12 },
        { name: "slow", default: 26 },
        { name: "signal", default: 9 },
      ],
    ),
    defOf("relvol", ["value"], [{ name: "n", default: 20 }]),
    defOf("relvol_tod", ["value"], [{ name: "n", default: 20 }]),
    defOf("pv_flow", ["flow", "div"], [{ name: "n", default: 20 }]),
    defOf(
      "breakout",
      ["value", "dir"],
      [
        { name: "n", default: 20 },
        { name: "rv", default: 20 },
      ],
    ),
    defOf("stoch", ["k", "d"], [{ name: "n", default: 14 }]),
    defOf("swing", ["high", "low", "lag"], [{ name: "k", default: 5 }]),
    {
      ...defOf("mfi", ["value"], [{ name: "n", default: 14 }]),
      needs_volume: true,
    },
    defOf(
      "supertrend",
      ["value", "direction"],
      [
        { name: "n", default: 10 },
        { name: "mult", default: 3, kind: "float" },
      ],
    ),
    defOf(
      "ichimoku",
      ["tenkan", "kijun", "senkou_a", "senkou_b", "chikou"],
      [
        { name: "tenkan", default: 9 },
        { name: "kijun", default: 26 },
        { name: "senkou_b", default: 52 },
      ],
    ),
  ];
  const item = (
    id: string,
    params: Record<string, number>,
    key: string,
    label: string,
    colorIndex: number,
  ): ChartIndicator => ({ spec: { id, params }, key, label, colorIndex });
  const SMA = item("sma", { n: 50 }, "sma(n=50)", "SMA 50", 0);
  const BB = item("bbands", { n: 20, k: 2 }, "bbands(n=20,k=2.0)", "BB 20", 1);
  const RSI = item("rsi", { n: 14 }, "rsi(n=14)", "RSI 14", 2);
  const MACD = item(
    "macd",
    { fast: 12, slow: 26, signal: 9 },
    "macd(fast=12,slow=26,signal=9)",
    "MACD",
    3,
  );

  /** Columns for the given window: value at bar i is `base + i`, NaN for the first 2. */
  function resultFor(w: BarWindow, keys: string[]): IndicatorResult {
    const n = w.ts.length;
    const values = () =>
      Float64Array.from({ length: n }, (_, i) => (i < 2 ? NaN : 10 + i));
    return {
      ts: w.ts,
      tsDisplay: w.tsDisplay,
      flags: new Uint8Array(n),
      columns: keys.map((key) => {
        const dot = key.lastIndexOf(".");
        return {
          key,
          id: key.slice(0, key.indexOf("_")),
          output: key.slice(dot + 1),
          kind: "float" as const,
          values: values(),
        };
      }),
      evidence: {} as IndicatorResult["evidence"],
      provisional: false,
    };
  }
  const COLS = [
    "sma_50.value",
    "bbands_20_2p0.mid",
    "bbands_20_2p0.upper",
    "bbands_20_2p0.lower",
    "rsi_14.value",
    "macd_12_26_9.macd",
    "macd_12_26_9.signal",
    "macd_12_26_9.hist",
  ];
  const props = (w: BarWindow, items: ChartIndicator[], withResult = true) => ({
    win: w,
    precision: 2,
    onEdge: () => undefined,
    indicators: {
      items,
      result: withResult ? resultFor(w, COLS) : null,
      defs,
    },
  });
  const baseline = 2; // candles and volume

  it("adds_one_line_series_per_overlay_output_on_pane_0", () => {
    const w = fullWindow(50);
    render(<Chart {...props(w, [SMA, BB])} />);
    const lines = lwc.seriesOf("line");
    expect(lines).toHaveLength(4); // sma + bbands' three
    expect(lines.every((s) => lwc.panes[0]?.series.has(s))).toBe(true);
    expect(lwc.panes).toHaveLength(2);
    // Whitespace for the warm-up, a value after, on the display times.
    const first = lines[0]?.data as { time: number; value?: number }[];
    expect(first).toHaveLength(50);
    expect("value" in (first[0] ?? {})).toBe(false);
    expect(first[2]?.value).toBe(12);
    expect(first[0]?.time).toBe((w.tsDisplay[0] ?? 0) / 1000);
    // The middle band is thinner than the outer ones.
    const widths = lines.slice(1).map((s) => s.options.lineWidth);
    expect(widths[0]).toBeLessThan(widths[1] as number);
  });

  it("splitter_is_disabled_while_the_price_floor_binds", () => {
    const onVolumeRatio = vi.fn();
    render(
      <Chart
        {...props(fullWindow(50), [RSI, MACD])}
        volumeRatio={0.4}
        onVolumeRatio={onVolumeRatio}
      />,
    );
    const sep = screen.getByRole("separator", { name: "Resize volume pane" });
    expect(sep.getAttribute("aria-disabled")).toBe("true");
    expect(sep.getAttribute("aria-valuetext")).toMatch(/^Fixed/);
    fireEvent.keyDown(sep, { key: "ArrowDown" });
    fireEvent.keyDown(sep, { key: "Home" });
    fireEvent.pointerDown(sep, { button: 0, pointerId: 1 });
    expect(onVolumeRatio).not.toHaveBeenCalled();
  });

  it("adds_a_sub_pane_per_sub_indicator_and_removes_it_when_unselected", () => {
    const w = fullWindow(50);
    const view = render(<Chart {...props(w, [SMA, RSI, MACD])} />);
    // price, volume, rsi, macd
    expect(lwc.panes).toHaveLength(4);
    expect(lwc.panes[2]?.series.size).toBe(1);
    expect(lwc.panes[3]?.series.size).toBe(3);
    expect(lwc.seriesOf("histogram")).toHaveLength(2); // volume + macd hist
    // RSI gets its 30 and 70 lines.
    const rsi = [...(lwc.panes[2]?.series ?? [])][0];
    expect(rsi?.priceLines).toHaveLength(2);
    // Price and volume as today, then an equal share each.
    const stretch = lwc.panes.map((p) => p.stretch);
    expect(stretch[2]).toBeCloseTo(0.18, 12);
    expect(stretch[3]).toBeCloseTo(0.18, 12);
    // Unselect RSI: its pane goes, MACD's remains.
    act(() => {
      view.rerender(<Chart {...props(w, [SMA, MACD])} />);
    });
    expect(lwc.panes).toHaveLength(3);
    expect(lwc.panes[2]?.series.size).toBe(3);
    expect(lwc.panes.map((p) => p.stretch)[2]).toBeCloseTo(0.18, 12);
  });

  it("reference_lines_drawn_for_stoch_and_removed_with_the_pane", () => {
    const w = fullWindow(50);
    const STOCH = item("stoch", { n: 14 }, "stoch(n=14)", "STOCH 14", 4);
    const keys = [...COLS, "stoch_14.k", "stoch_14.d"];
    const stochProps = (items: ChartIndicator[]) => ({
      ...props(w, items),
      indicators: { items, result: resultFor(w, keys), defs },
    });
    const view = render(<Chart {...stochProps([STOCH])} />);
    expect(lwc.panes).toHaveLength(3);
    const [k, d] = [...(lwc.panes[2]?.series ?? [])];
    // The lines hang on %K only; %D is a second line in the same pane.
    expect((k?.priceLines as { price: number }[]).map((l) => l.price)).toEqual([
      20, 80,
    ]);
    expect(d?.priceLines).toHaveLength(0);
    act(() => {
      view.rerender(<Chart {...stochProps([])} />);
    });
    expect(lwc.panes).toHaveLength(2);
    expect(lwc.seriesCount()).toBe(baseline);
  });

  it("no_series_leak_after_remove_all", () => {
    const w = fullWindow(50);
    const view = render(<Chart {...props(w, [])} />);
    expect(lwc.seriesCount()).toBe(baseline);
    act(() => {
      view.rerender(<Chart {...props(w, [SMA, BB, RSI, MACD])} />);
    });
    expect(lwc.seriesCount()).toBe(baseline + 1 + 3 + 1 + 3);
    act(() => {
      view.rerender(<Chart {...props(w, [])} />);
    });
    expect(lwc.seriesCount()).toBe(baseline);
    expect(lwc.panes).toHaveLength(2);
    // The shares are back to price and volume.
    expect(lwc.state.stretch).toEqual({ price: 0.78, volume: 0.22 });
    // And the same through the prop going away altogether.
    act(() => {
      view.rerender(<Chart {...props(w, [SMA, RSI])} />);
    });
    act(() => {
      view.rerender(<Chart win={w} precision={2} onEdge={() => undefined} />);
    });
    expect(lwc.seriesCount()).toBe(baseline);
    expect(lwc.panes).toHaveLength(2);
  });

  it("recolours_series_when_theme_changes", () => {
    const w = fullWindow(50);
    const view = render(<Chart {...props(w, [SMA, RSI])} />);
    const [sma, rsi] = [lwc.seriesOf("line")[0], lwc.seriesOf("line")[1]];
    expect(sma?.options.color).toBe("#7AA2FF"); // colorIndex 0 -> series1
    expect(rsi?.options.color).toBe("#F472B6"); // colorIndex 2 -> series3
    lwc.state.colors = {
      ...BASE_COLORS,
      series1: "#2F5FD0",
      series3: "#B0287A",
    };
    act(() => {
      view.rerender(<Chart {...props(w, [SMA, RSI])} />);
    });
    expect(sma?.options.color).toBe("#2F5FD0");
    expect(rsi?.options.color).toBe("#B0287A");
    expect(lwc.seriesCount()).toBe(baseline + 2);
  });

  describe("Supertrend", () => {
    const ST = item(
      "supertrend",
      { n: 10, mult: 3 },
      "supertrend(n=10,mult=3.0)",
      "Supertrend (10, 3)",
      0,
    );
    /** Up for bars 0..19, down from 20 on; the line is 10 + i from bar 2. */
    const show = (w: BarWindow) => {
      const r = resultFor(w, [
        "supertrend_10_3p0.value",
        "supertrend_10_3p0.direction",
      ]);
      const dir = r.columns[1];
      if (dir)
        dir.values = Float64Array.from(w.ts, (_, i) => (i < 20 ? 1 : -1));
      return (
        <Chart
          win={w}
          precision={2}
          onEdge={() => undefined}
          indicators={{ items: [ST], result: r, defs }}
        />
      );
    };

    it("supertrend_down_segments_are_dashed_and_fall_coloured", () => {
      render(show(fullWindow(40)));
      const [up, down] = lwc.seriesOf("line");
      expect(lwc.seriesOf("line")).toHaveLength(2);
      const vals = (s: typeof up) =>
        (s?.data as { value?: number }[]).map((p) => p.value);
      // Up bars carry the rise token, solid; down bars the fall token, dashed.
      expect(up?.options.color).toBe(BASE_COLORS.rise);
      expect(up?.options.lineStyle).toBe(0);
      expect(down?.options.color).toBe(BASE_COLORS.fall);
      expect(down?.options.lineStyle).toBe(2);
      // Each series holds only its own bars (whitespace elsewhere); warm-up stays empty.
      expect(vals(up)[1]).toBeUndefined();
      expect(vals(up)[10]).toBe(20);
      expect(vals(up)[20]).toBeUndefined();
      expect(vals(down)[19]).toBeUndefined();
      expect(vals(down)[20]).toBe(30);
      expect(vals(down)[39]).toBe(49);
    });

    it("supertrend_legend_names_direction_in_text", () => {
      render(show(fullWindow(40)));
      const group = screen.getByRole("group", { name: "Indicators" });
      const text = () => group.querySelector("[data-ik]")?.textContent;
      // No crosshair: the last bar, which is down.
      expect(text()).toBe("49.00 down");
      act(() => {
        for (const l of lwc.state.moves) l({ logical: 10 });
      });
      expect(text()).toBe("20.00 up");
    });
  });

  describe("Ichimoku", () => {
    const ICHI = (kijun: number) =>
      item(
        "ichimoku",
        { tenkan: 9, kijun, senkou_b: 52 },
        `ichimoku(tenkan=9,kijun=${String(kijun)},senkou_b=52)`,
        `Ichimoku (9, ${String(kijun)}, 52)`,
        5,
      );
    const cols = (kijun: number) =>
      ["tenkan", "kijun", "senkou_a", "senkou_b", "chikou"].map(
        (o) => `ichimoku_9_${String(kijun)}_52.${o}`,
      );
    const show = (w: BarWindow, kijun: number) => (
      <Chart
        win={w}
        precision={2}
        onEdge={() => undefined}
        indicators={{
          items: [ICHI(kijun)],
          result: resultFor(w, cols(kijun)),
          defs,
        }}
      />
    );
    const clouds = () =>
      lwc
        .allSeries()
        .flatMap((s) => (s.live as unknown[] | undefined) ?? [])
        .filter((p) => p instanceof CloudPrimitive);

    it("ichimoku_series_use_displacement_equal_to_kijun", () => {
      const w = fullWindow(50);
      render(show(w, 10));
      const [tenkan, kijun, a, b, chikou] = lwc.seriesOf("line");
      const vals = (s: typeof a) =>
        (s?.data as { time: number; value?: number }[]).map((p) => p.value);
      // Undisplaced: value at bar i is 10 + i from bar 2.
      expect(vals(tenkan)[2]).toBe(12);
      expect(vals(kijun)[2]).toBe(12);
      // Spans forward 10: bar 2's value lands on bar 12; nothing before; the last 10
      // source bars are past the end and dropped.
      for (const s of [a, b]) {
        const v = vals(s);
        expect(v).toHaveLength(50);
        expect(v[11]).toBeUndefined();
        expect(v[12]).toBe(12);
        expect(v[49]).toBe(10 + 39);
      }
      // Chikou back 10: bar 12 shows bar 22's value; the last 10 bars are empty.
      const c = vals(chikou);
      expect(c[0]).toBe(20);
      expect(c[39]).toBe(59);
      expect(c[40]).toBeUndefined();
      // Times are untouched.
      const first = (a?.data as { time: number }[])[0];
      expect(first?.time).toBe((w.tsDisplay[0] ?? 0) / 1000);
      // The legend reads by the displaced index at the crosshair bar.
      act(() => {
        for (const l of lwc.state.moves) l({ logical: 12 });
      });
      const group = screen.getByRole("group", { name: "Indicators" });
      expect(group.querySelector("[data-ik]")?.textContent.split("  ")).toEqual(
        ["22.00", "22.00", "12.00", "12.00", "32.00"],
      );
    });

    it("legend_states_projection_not_drawn", () => {
      render(show(fullWindow(60), 26));
      const group = screen.getByRole("group", { name: "Indicators" });
      expect(group.closest("[aria-hidden='true']")).toBeNull();
      expect(
        screen.getByText(
          "cloud shifted +26 bars; projection beyond the last bar not drawn",
        ),
      ).toBeTruthy();
    });

    it("cloud_removed_when_ichimoku_removed_no_primitive_leak", () => {
      const w = fullWindow(60);
      const view = render(show(w, 26));
      expect(clouds()).toHaveLength(1);
      // The cloud sits on the candles, with the provenance marks.
      expect(lwc.seriesOf("candles")[0]?.live).toHaveLength(2);
      act(() => {
        view.rerender(<Chart {...props(w, [SMA])} />);
      });
      expect(clouds()).toHaveLength(0);
      expect(lwc.seriesOf("candles")[0]?.live).toHaveLength(1);
      act(() => {
        view.rerender(show(w, 26));
        view.rerender(<Chart {...props(w, [])} />);
      });
      expect(clouds()).toHaveLength(0);
    });

    it("ichimoku_on_series_shorter_than_52_bars_draws_what_is_valid_without_error", () => {
      const w = fullWindow(30);
      expect(() => render(show(w, 26))).not.toThrow();
      const [, , a, , chikou] = lwc.seriesOf("line");
      const v = (a?.data as { value?: number }[]).map((p) => p.value);
      // Bars 0..3 are the only ones that can land inside 30 bars from source 2..29.
      expect(v[27]).toBeUndefined();
      expect(v[28]).toBe(12);
      expect(v[29]).toBe(13);
      const c = (chikou?.data as { value?: number }[]).map((p) => p.value);
      expect(c.filter((x) => x !== undefined)).toHaveLength(4);
    });
  });

  it("legend_is_outside_aria_hidden_and_shows_last_value", () => {
    const w = fullWindow(50);
    const view = render(<Chart {...props(w, [SMA, RSI])} />);
    const group = screen.getByRole("group", { name: "Indicators" });
    expect(group.closest("[aria-hidden='true']")).toBeNull();
    expect(group.getAttribute("aria-live")).not.toBe("polite");
    expect(group.textContent).toContain("SMA 50");
    expect(group.textContent).toContain("RSI 14");
    // No crosshair: the last bar's value (10 + 49).
    const value = (k: string) =>
      group.querySelector<HTMLElement>(`[data-ik="${k}"]`)?.textContent;
    expect(value("sma(n=50)")).toBe("59.00");
    expect(value("rsi(n=14)")).toBe("59.00");
    // Hover bar 5, without rendering React again: the same element is written to.
    const el = group.querySelector("[data-ik]");
    act(() => {
      for (const l of lwc.state.moves) l({ logical: 5 });
    });
    expect(value("sma(n=50)")).toBe("15.00");
    expect(group.querySelector("[data-ik]")).toBe(el);
    // A warm-up bar has no value, shown as a dash, never a zero.
    act(() => {
      for (const l of lwc.state.moves) l({ logical: 0 });
    });
    expect(value("sma(n=50)")).toBe("—");
    // Off the data: back to the last bar.
    act(() => {
      for (const l of lwc.state.moves) l({});
    });
    expect(value("sma(n=50)")).toBe("59.00");
    // Nothing selected: no legend.
    act(() => {
      view.rerender(<Chart {...props(w, [])} />);
    });
    expect(screen.queryByRole("group", { name: "Indicators" })).toBeNull();
  });

  it("switch_clears_indicator_series_when_result_null", () => {
    const w = fullWindow(50);
    const view = render(<Chart {...props(w, [SMA])} />);
    const line = lwc.seriesOf("line")[0];
    expect(line?.data).toHaveLength(50);
    // Another instrument opens; its indicators have not arrived.
    const other = windowFromPage(page(T0, 50, false), {
      key: "3|1h|binance|all|UTC",
      instrumentId: 3,
      tf: "1h",
      source: "binance",
      zone: "UTC",
    });
    act(() => {
      view.rerender(<Chart {...props(other, [SMA], false)} />);
    });
    expect(line?.data).toEqual([]);
    expect(lwc.seriesCount()).toBe(baseline + 1);
    const group = screen.getByRole("group", { name: "Indicators" });
    expect(group.querySelector("[data-ik]")?.textContent).toBe("\u2014");
  });

  describe("Volume indicators", () => {
    const RT = item("relvol_tod", { n: 20 }, "relvol_tod(n=20)", "RVT", 0);
    const PV = item("pv_flow", { n: 20 }, "pv_flow(n=20)", "PVF", 1);
    const BO = item(
      "breakout",
      { n: 20, rv: 20 },
      "breakout(n=20,rv=20)",
      "BRK",
      2,
    );
    /** Bar 5 breaks up on 2.34x, bar 7 breaks down on 1.96x; bar 9 is no breakout. */
    const BO_DIR = (i: number) =>
      i === 5 ? 1 : i === 7 ? -1 : i < 3 ? NaN : 0;
    const boResult = (w: BarWindow) => {
      const r = resultFor(w, ["breakout_20_20.value", "breakout_20_20.dir"]);
      const [value, dir] = r.columns;
      if (value)
        value.values = Float64Array.from(w.ts, (_, i) =>
          i === 5 ? 2.34 : i === 7 ? 1.96 : NaN,
        );
      if (dir) dir.values = Float64Array.from(w.ts, (_, i) => BO_DIR(i));
      return r;
    };
    const pvResult = (w: BarWindow) => {
      const r = resultFor(w, ["pv_flow_20.flow", "pv_flow_20.div"]);
      const div = r.columns[1];
      if (div)
        div.values = Float64Array.from(w.ts, (_, i) =>
          i === 4 ? 1 : i === 6 ? -1 : i < 3 ? NaN : 0,
        );
      return r;
    };
    const boProps = (w: BarWindow, items = [BO], result = boResult(w)) => ({
      win: w,
      precision: 2,
      onEdge: () => undefined,
      indicators: { items, result, defs },
    });
    const candlesPlugin = () =>
      lwc.markerPlugins.find((p) =>
        lwc.seriesOf("candles").includes(p.host as never),
      );

    it("relvol_tod_and_pv_flow_get_sub_panes_with_reference_lines", () => {
      const w = fullWindow(20);
      render(
        <Chart
          win={w}
          precision={2}
          onEdge={() => undefined}
          indicators={{
            items: [RT, PV],
            result: resultFor(w, ["relvol_tod_20.value", "pv_flow_20.flow"]),
            defs,
          }}
        />,
      );
      expect(lwc.panes).toHaveLength(4);
      const [rt, pv] = lwc.seriesOf("line");
      expect(lwc.panes[2]?.series.has(rt as never)).toBe(true);
      expect(lwc.panes[3]?.series.has(pv as never)).toBe(true);
      expect(
        rt?.priceLines.map((l) => [
          (l as { price: number }).price,
          (l as { title: string }).title,
        ]),
      ).toEqual([[1, "normal"]]);
      expect(pv?.priceLines.map((l) => (l as { price: number }).price)).toEqual(
        [0],
      );
    });

    it("breakout_has_no_pane_and_marks_the_candles", () => {
      const w = fullWindow(20);
      render(<Chart {...boProps(w)} />);
      expect(lwc.panes).toHaveLength(2);
      expect(lwc.seriesCount()).toBe(2);
      const m = candlesPlugin()?.markers ?? [];
      const at = (i: number) => (w.tsDisplay[i] ?? 0) / 1000;
      expect(m).toEqual([
        {
          time: at(5),
          position: "belowBar",
          shape: "arrowUp",
          color: BASE_COLORS.rise,
          text: "2.3\u00d7",
        },
        {
          time: at(7),
          position: "aboveBar",
          shape: "arrowDown",
          color: BASE_COLORS.fall,
          text: "2.0\u00d7",
        },
      ]);
    });

    it("pv_flow_div_is_marked_in_its_pane_not_drawn_as_a_line", () => {
      const w = fullWindow(20);
      render(
        <Chart
          win={w}
          precision={2}
          onEdge={() => undefined}
          indicators={{ items: [PV], result: pvResult(w), defs }}
        />,
      );
      expect(lwc.seriesOf("line")).toHaveLength(1);
      const plugin = lwc.markerPlugins[0];
      expect(plugin?.host).toBe(lwc.seriesOf("line")[0]);
      expect(
        plugin?.markers.map((m) => [m.shape, m.position, m.color]),
      ).toEqual([
        ["arrowUp", "belowBar", BASE_COLORS.rise],
        ["arrowDown", "aboveBar", BASE_COLORS.fall],
      ]);
      const group = screen.getByRole("group", { name: "Indicators" });
      const text = () => group.querySelector("[data-ik]")?.textContent;
      act(() => {
        for (const l of lwc.state.moves) l({ logical: 4 });
      });
      expect(text()).toBe("14.00  price rising, volume not backing it");
      act(() => {
        for (const l of lwc.state.moves) l({ logical: 6 });
      });
      expect(text()).toBe("16.00  price falling, volume not backing it");
      act(() => {
        for (const l of lwc.state.moves) l({ logical: 5 });
      });
      expect(text()).toBe("15.00");
    });

    it("breakout_legend_names_direction_and_relative_volume", () => {
      render(<Chart {...boProps(fullWindow(20))} />);
      const group = screen.getByRole("group", { name: "Indicators" });
      const text = () => group.querySelector("[data-ik]")?.textContent;
      act(() => {
        for (const l of lwc.state.moves) l({ logical: 5 });
      });
      expect(text()).toBe("breakout up, relative volume 2.3\u00d7");
      act(() => {
        for (const l of lwc.state.moves) l({ logical: 7 });
      });
      expect(text()).toBe("breakout down, relative volume 2.0\u00d7");
      act(() => {
        for (const l of lwc.state.moves) l({ logical: 9 });
      });
      expect(text()).toBe("\u2014");
    });

    it("breakout_markers_cleared_on_removal", () => {
      const w = fullWindow(20);
      const view = render(<Chart {...boProps(w)} />);
      expect(candlesPlugin()?.markers).toHaveLength(2);
      view.rerender(<Chart {...boProps(w, [])} />);
      expect(candlesPlugin()?.detached).toBe(true);
      expect(candlesPlugin()?.markers).toEqual([]);
    });

    it("breakout_markers_recolour_with_the_theme", () => {
      const w = fullWindow(20);
      const r = boResult(w);
      const view = render(<Chart {...boProps(w, [BO], r)} />);
      lwc.state.colors = { ...BASE_COLORS, rise: "#0000ff", fall: "#ff8800" };
      view.rerender(<Chart {...boProps(w, [BO], r)} />);
      expect(candlesPlugin()?.markers.map((m) => m.color)).toEqual([
        "#0000ff",
        "#ff8800",
      ]);
    });

    it("breakout_markers_cleared_on_dataset_switch", () => {
      const w = fullWindow(20);
      const view = render(<Chart {...boProps(w)} />);
      expect(candlesPlugin()?.markers).toHaveLength(2);
      const other = windowFromPage(page(T0, 20, false), {
        key: "3|1h|binance|all|UTC",
        instrumentId: 3,
        tf: "1h",
        source: "binance",
        zone: "UTC",
      });
      view.rerender(
        <Chart
          win={other}
          precision={2}
          onEdge={() => undefined}
          indicators={{ items: [BO], result: null, defs }}
        />,
      );
      expect(candlesPlugin()?.markers).toEqual([]);
    });
  });

  describe("states", () => {
    const REL = item("relvol", { n: 20 }, "relvol(n=20)", "RelVol 20", 4);
    const relDefs = defs.map((d) =>
      d.id === "relvol" ? { ...d, needs_volume: true } : d,
    );
    const withEvidence = (
      w: BarWindow,
      evidence: Partial<IndicatorResult["evidence"]>,
      keys = COLS,
    ): IndicatorResult => {
      const r = resultFor(w, keys);
      return { ...r, evidence: evidence as IndicatorResult["evidence"] };
    };
    const show = (
      w: BarWindow,
      items: ChartIndicator[],
      result: IndicatorResult | null,
      status?: "calculating",
    ) => (
      <Chart
        win={w}
        precision={2}
        onEdge={() => undefined}
        indicators={{
          items,
          result,
          defs: relDefs,
          ...(status ? { status } : {}),
        }}
      />
    );

    it("calculating_chip_has_role_status_and_keeps_previous_values", () => {
      const w = fullWindow(50);
      const result = resultFor(w, COLS);
      const view = render(show(w, [SMA], result));
      const line = lwc.seriesOf("line")[0];
      expect(screen.queryByText("Calculating…")).toBeNull();
      act(() => {
        view.rerender(show(w, [SMA], result, "calculating"));
      });
      const chip = screen.getByText("Calculating…");
      expect(chip.getAttribute("role")).toBe("status");
      expect(line?.data).toHaveLength(50);
      expect((line?.data as { value?: number }[])[5]?.value).toBe(15);
    });

    it("provisional_shows_amber_mark_with_message_text", () => {
      const w = fullWindow(50);
      render(
        show(
          w,
          [SMA],
          withEvidence(w, {
            provisional: {
              active: true,
              message: "The latest bar is still forming.",
            },
          }),
        ),
      );
      const el = screen.getByText("The latest bar is still forming.");
      expect(el.className).toContain("q-ind-provisional");
    });

    it("volume_indicator_with_all_null_volume_is_greyed_with_no_volume_text_and_draws_nothing", () => {
      const w = fullWindow(50);
      const result = withEvidence(
        w,
        { null_counts: { "relvol_20.value": { missing_volume: 50 } } },
        [...COLS, "relvol_20.value"],
      );
      render(show(w, [SMA, REL], result));
      const text = screen.getByText("No volume for this range");
      expect(text.closest(".q-ind-item")?.getAttribute("data-state")).toBe(
        "no-volume",
      );
      // sma, relvol: the first drew values, the second nothing at all.
      const [sma, rel] = lwc.seriesOf("line");
      expect(sma?.data).toHaveLength(50);
      expect(rel?.data).toEqual([]);
    });

    it("needs_volume_new_indicators_show_no_volume_state_like_obv", () => {
      const w = fullWindow(50);
      const MFI = item("mfi", { n: 14 }, "mfi(n=14)", "MFI 14", 4);
      const result = withEvidence(
        w,
        { null_counts: { "mfi_14.value": { missing_volume: 50 } } },
        [...COLS, "mfi_14.value"],
      );
      render(show(w, [MFI], result));
      const text = screen.getByText("No volume for this range");
      expect(text.closest(".q-ind-item")?.getAttribute("data-state")).toBe(
        "no-volume",
      );
      expect(lwc.seriesOf("line")[0]?.data).toEqual([]);
    });

    it("volume_indicator_with_some_volume_is_not_marked", () => {
      const w = fullWindow(50);
      const result = withEvidence(
        w,
        { null_counts: { "relvol_20.value": { missing_volume: 10 } } },
        [...COLS, "relvol_20.value"],
      );
      render(show(w, [REL], result));
      expect(screen.queryByText("No volume for this range")).toBeNull();
      expect(lwc.seriesOf("line")[0]?.data).toHaveLength(50);
    });

    it("flagged_bars_reuse_existing_marks", () => {
      const w = fullWindow(50);
      const result = withEvidence(w, {});
      result.flags[3] = 1;
      result.flags[9] = 2;
      render(show(w, [SMA, RSI], result));
      expect(screen.getByText("2 flagged bars")).toBeTruthy();
      // Only the candle series carries the marks; no new primitive for indicators.
      const withPrimitives = lwc
        .allSeries()
        .filter((s) => (s.primitives as number | undefined) !== undefined);
      expect(withPrimitives).toHaveLength(1);
      expect(withPrimitives[0]?.kind).toBe("candles");
    });
  });

  it("prepend_keeps_series_and_legend_reads_by_ts", () => {
    const w = fullWindow(50);
    const view = render(<Chart {...props(w, [SMA])} />);
    const line = lwc.seriesOf("line")[0];
    const drawn = line?.data;
    // Three older bars are merged in front; the result for it has not arrived.
    const longer = windowFromPage(page(T0 - 3 * HOUR, 53, false), {
      key: "2|1h|binance|all|UTC",
      instrumentId: 2,
      tf: "1h",
      source: "binance",
      zone: "UTC",
    });
    act(() => {
      view.rerender(<Chart {...props(longer, [SMA], false)} />);
    });
    expect(line?.data).toBe(drawn);
    const text = () =>
      screen
        .getByRole("group", { name: "Indicators" })
        .querySelector("[data-ik]")?.textContent;
    // The last bar is still bar 49 of the drawn window.
    expect(text()).toBe("59.00");
    const hover = (logical: number) => {
      act(() => {
        for (const l of lwc.state.moves) l({ logical });
      });
    };
    hover(1); // a prepended bar: nothing drawn for it
    expect(text()).toBe("\u2014");
    hover(5); // drawn bar 2 (the first with a value)
    expect(text()).toBe("12.00");
  });

  it("a result that does not line up draws nothing and says so", () => {
    const w = fullWindow(50);
    const onMisaligned = vi.fn();
    const stale = resultFor(fullWindow(40), COLS);
    render(
      <Chart
        win={w}
        precision={2}
        onEdge={() => undefined}
        indicators={{ items: [SMA], result: stale, defs }}
        onIndicatorsMisaligned={onMisaligned}
      />,
    );
    expect(onMisaligned).toHaveBeenCalled();
    expect(lwc.seriesOf("line")[0]?.data).toEqual([]);
  });

  describe("Swing pivots and level lines", () => {
    const SW = item("swing", { k: 2 }, "swing(k=2)", "SWING", 0);
    const nan = Number.NaN;
    /** Pivot high 123.4 confirmed at bar 8 (pivot bar 6), pivot low 95.5 at 12 (bar 10). */
    const swingResult = (w: BarWindow) => {
      const r = resultFor(w, ["swing_2.high", "swing_2.low", "swing_2.lag"]);
      const [high, low, lag] = r.columns;
      if (high)
        high.values = Float64Array.from(w.ts, (_, i) =>
          i === 8 ? 123.4 : nan,
        );
      if (low)
        low.values = Float64Array.from(w.ts, (_, i) => (i === 12 ? 95.5 : nan));
      if (lag)
        lag.values = Float64Array.from(w.ts, (_, i) => (i < 4 ? nan : 2));
      return r;
    };
    const swProps = (w: BarWindow, items = [SW]) => ({
      win: w,
      precision: 2,
      onEdge: () => undefined,
      indicators: { items, result: swingResult(w), defs },
    });
    const candlesPlugin = () =>
      lwc.markerPlugins.find((p) =>
        lwc.seriesOf("candles").includes(p.host as never),
      );
    const lv = (
      price: number,
      side: "support" | "resistance" | "at",
      touches = 3,
    ) => ({
      price,
      side,
      touches,
      band_low: price,
      band_high: price,
      first_ts: 0,
      last_ts: 0,
      tests: 0,
      held: 0,
      broke: 0,
    });
    const lines = () =>
      (lwc.seriesOf("candles")[0]?.priceLines ?? []) as {
        price: number;
        title: string;
        lineStyle: number;
        color: string;
      }[];
    const levelProps = (
      w: BarWindow,
      items: ReturnType<typeof lv>[] | null,
      key = w.key,
    ) => ({
      win: w,
      precision: 2,
      onEdge: () => undefined,
      levels: items === null ? null : { key, items },
    });

    it("swing_has_no_pane_and_marks_the_pivot_bars_shifted_back", () => {
      const w = fullWindow(20);
      render(<Chart {...swProps(w)} />);
      expect(lwc.panes).toHaveLength(2);
      expect(lwc.seriesCount()).toBe(2);
      const at = (i: number) => (w.tsDisplay[i] ?? 0) / 1000;
      expect(candlesPlugin()?.markers).toEqual([
        {
          time: at(6),
          position: "aboveBar",
          shape: "arrowDown",
          color: BASE_COLORS.fall,
          text: "123.4",
        },
        {
          time: at(10),
          position: "belowBar",
          shape: "arrowUp",
          color: BASE_COLORS.rise,
          text: "95.5",
        },
      ]);
    });

    it("swing_legend_says_when_the_pivot_was_confirmed", () => {
      render(<Chart {...swProps(fullWindow(20))} />);
      const group = screen.getByRole("group", { name: "Indicators" });
      const text = () => group.querySelector("[data-ik]")?.textContent;
      act(() => {
        for (const l of lwc.state.moves) l({ logical: 6 });
      });
      expect(text()).toBe("pivot high 123.4 (confirmed 2 bars later)");
      act(() => {
        for (const l of lwc.state.moves) l({ logical: 10 });
      });
      expect(text()).toBe("pivot low 95.5 (confirmed 2 bars later)");
      act(() => {
        for (const l of lwc.state.moves) l({ logical: 7 });
      });
      expect(text()).toBe("\u2014");
    });

    it("swing_markers_cleared_on_removal_and_recoloured_with_the_theme", () => {
      const w = fullWindow(20);
      const view = render(<Chart {...swProps(w)} />);
      lwc.state.colors = { ...BASE_COLORS, rise: "#0000ff", fall: "#ff8800" };
      view.rerender(<Chart {...swProps(w)} />);
      expect(candlesPlugin()?.markers.map((m) => m.color)).toEqual([
        "#ff8800",
        "#0000ff",
      ]);
      view.rerender(
        <Chart
          win={w}
          precision={2}
          onEdge={() => undefined}
          indicators={{ items: [], result: null, defs }}
        />,
      );
      expect(candlesPlugin()?.detached).toBe(true);
      expect(candlesPlugin()?.markers).toEqual([]);
    });

    it("level lines created per level and removed on toggle off", () => {
      const w = fullWindow(20);
      const view = render(
        <Chart
          {...levelProps(w, [
            lv(118.2, "support", 4),
            lv(130, "resistance", 2),
            lv(120, "at", 1),
          ])}
        />,
      );
      expect(lines().map((l) => [l.price, l.title])).toEqual([
        [118.2, "support 118.20 \u00b7 4 touches"],
        [130, "resistance 130.00 \u00b7 2 touches"],
        [120, "at 120.00 \u00b7 1 touch"],
      ]);
      view.rerender(<Chart {...levelProps(w, null)} />);
      expect(lines()).toEqual([]);
    });

    it("level lines dashed for resistance", () => {
      render(
        <Chart
          {...levelProps(fullWindow(20), [
            lv(118, "support"),
            lv(130, "resistance"),
            lv(120, "at"),
          ])}
        />,
      );
      expect(lines().map((l) => l.lineStyle)).toEqual([0, 2, 0]);
      expect(lines().map((l) => l.color)).toEqual([
        BASE_COLORS.rise,
        BASE_COLORS.fall,
        BASE_COLORS.mist,
      ]);
    });

    it("level lines are capped at twelve", () => {
      const many = Array.from({ length: 15 }, (_, i) => lv(100 + i, "support"));
      render(<Chart {...levelProps(fullWindow(20), many)} />);
      expect(lines()).toHaveLength(12);
    });

    it("level lines cleared on dataset switch", () => {
      const w = fullWindow(20);
      const items = [lv(118, "support"), lv(130, "resistance")];
      const view = render(<Chart {...levelProps(w, items)} />);
      expect(lines()).toHaveLength(2);
      const other = windowFromPage(page(T0, 20, false), {
        key: "3|1h|binance|all|UTC",
        instrumentId: 3,
        tf: "1h",
        source: "binance",
        zone: "UTC",
      });
      // The old dataset's levels are still passed in: they must not draw on the new one.
      view.rerender(<Chart {...levelProps(other, items, w.key)} />);
      expect(lines()).toEqual([]);
      view.rerender(<Chart {...levelProps(other, items, other.key)} />);
      expect(lines()).toHaveLength(2);
    });

    it("level lines are redrawn without leaking when the theme changes", () => {
      const w = fullWindow(20);
      const items = [lv(118, "support"), lv(130, "resistance")];
      const view = render(<Chart {...levelProps(w, items)} />);
      lwc.state.colors = { ...BASE_COLORS, rise: "#0000ff", fall: "#ff8800" };
      view.rerender(<Chart {...levelProps(w, items)} />);
      expect(lines().map((l) => l.color)).toEqual(["#0000ff", "#ff8800"]);
    });

    it("level lines are removed on unmount", () => {
      const view = render(
        <Chart {...levelProps(fullWindow(20), [lv(118, "support")])} />,
      );
      const candles = lwc.seriesOf("candles")[0];
      expect(candles?.priceLines).toHaveLength(1);
      view.unmount();
      expect(candles?.priceLines).toEqual([]);
    });
  });
});

describe("Chart pattern lines", () => {
  const det = (
    over: Partial<Detection> & { id: string },
    bars: [number, number, string][] = [
      [3, 110, "first_top"],
      [8, 100, "dip"],
      [13, 110.2, "second_top"],
    ],
  ): Detection => ({
    kind: "double_top",
    start_ts: T0 + (bars[0]?.[0] ?? 0) * HOUR,
    end_ts: T0 + (bars[bars.length - 1]?.[0] ?? 0) * HOUR,
    confirmed_ts: T0 + 16 * HOUR,
    status: "confirmed",
    direction: "down",
    points: bars.map(([bar, price, role]) => ({
      ts: T0 + bar * HOUR,
      price,
      role,
    })),
    neckline: {
      ts0: T0 + 3 * HOUR,
      price0: 100,
      ts1: T0 + 13 * HOUR,
      price1: 100,
    },
    outcome: null,
    favourable_atr: null,
    adverse_atr: null,
    detail: {},
    broke_other_way: false,
    ...over,
  });
  const patternProps = (
    w: BarWindow,
    items: Detection[] | null,
    key = w.key,
  ) => ({
    win: w,
    precision: 2,
    onEdge: () => undefined,
    patterns: items === null ? null : { key, items },
  });
  const drawn = () =>
    lwc.seriesOf("line").map((s) => ({
      color: s.options.color,
      lineStyle: s.options.lineStyle,
      lineWidth: s.options.lineWidth,
      data: s.data as { time: number; value: number }[],
    }));
  const labels = () =>
    lwc.markerPlugins
      .filter((p) => !p.detached)
      .flatMap((p) => p.markers.map((m) => m.text));
  const other = () =>
    windowFromPage(page(T0, 20, false), {
      key: "3|1h|binance|all|UTC",
      instrumentId: 3,
      tf: "1h",
      source: "binance",
      zone: "UTC",
    });

  it("draws a polyline and a neckline per detection on the price pane", () => {
    const w = fullWindow(20);
    render(<Chart {...patternProps(w, [det({ id: "a" })])} />);
    const at = (i: number) => (w.tsDisplay[i] ?? 0) / 1000;
    const lines = drawn();
    expect(lines.map((l) => l.data)).toEqual([
      [
        { time: at(3), value: 110 },
        { time: at(8), value: 100 },
        { time: at(13), value: 110.2 },
      ],
      [
        { time: at(3), value: 100 },
        { time: at(13), value: 100 },
      ],
    ]);
    expect(lines.map((l) => l.color)).toEqual([
      BASE_COLORS.fall,
      BASE_COLORS.fall,
    ]);
    expect(lines.map((l) => l.lineStyle)).toEqual([0, 0]);
    // On the price pane: no pane was added.
    expect(lwc.panes).toHaveLength(2);
    // The end label says the kind, at the last point.
    expect(labels()).toEqual(["double top"]);
    expect(lwc.markerPlugins[0]?.markers[0]).toMatchObject({
      time: at(13),
      position: "aboveBar",
    });
  });

  it("draws an unconfirmed pattern dashed and says so in its label", () => {
    render(
      <Chart
        {...patternProps(fullWindow(20), [
          det({ id: "a", status: "unconfirmed", confirmed_ts: null }),
        ])}
      />,
    );
    expect(drawn().map((l) => l.lineStyle)).toEqual([2, 2]);
    expect(labels()).toEqual(["double top, unconfirmed"]);
  });

  it("pattern series removed on toggle off", () => {
    const w = fullWindow(20);
    const view = render(
      <Chart {...patternProps(w, [det({ id: "a" }), det({ id: "b" })])} />,
    );
    expect(lwc.seriesOf("line")).toHaveLength(4);
    view.rerender(<Chart {...patternProps(w, null)} />);
    expect(lwc.seriesOf("line")).toEqual([]);
    expect(labels()).toEqual([]);
    expect(lwc.seriesCount()).toBe(2);
  });

  it("pattern series cleared on dataset switch", () => {
    const w = fullWindow(20);
    const items = [det({ id: "a" })];
    const view = render(<Chart {...patternProps(w, items)} />);
    expect(lwc.seriesOf("line")).toHaveLength(2);
    const next = other();
    // The old dataset's patterns are still passed in: they must not draw on the new one.
    view.rerender(<Chart {...patternProps(next, items, w.key)} />);
    expect(lwc.seriesOf("line")).toEqual([]);
    expect(labels()).toEqual([]);
    view.rerender(<Chart {...patternProps(next, items, next.key)} />);
    expect(lwc.seriesOf("line")).toHaveLength(2);
  });

  it("pattern series are redrawn without leaking when the theme changes", () => {
    const w = fullWindow(20);
    const items = [det({ id: "a" })];
    const view = render(<Chart {...patternProps(w, items)} />);
    lwc.state.colors = { ...BASE_COLORS, fall: "#ff8800" };
    view.rerender(<Chart {...patternProps(w, items)} />);
    expect(drawn().map((l) => l.color)).toEqual(["#ff8800", "#ff8800"]);
    expect(labels()).toEqual(["double top"]);
  });

  it("pattern series are removed on unmount", () => {
    const view = render(
      <Chart {...patternProps(fullWindow(20), [det({ id: "a" })])} />,
    );
    expect(lwc.seriesOf("line")).toHaveLength(2);
    view.unmount();
    expect(lwc.seriesOf("line")).toEqual([]);
    expect(labels()).toEqual([]);
  });

  it("skips points that are not bars of the window", () => {
    render(
      <Chart
        {...patternProps(fullWindow(20), [
          det({ id: "a", neckline: null }, [
            [3, 110, "first_top"],
            [40, 100, "dip"],
          ]),
          det({ id: "b", neckline: null }),
        ])}
      />,
    );
    // The first has one point left, so no line; the second is drawn whole.
    expect(drawn().map((l) => l.data.length)).toEqual([3]);
    expect(labels()).toEqual(["double top"]);
  });
});

describe("Chart: the assistant's drawings", () => {
  const mk = (
    id: string,
    shape: "hline" | "trend" | "zone" | "marker",
    pts: [number, number][],
    label = "Key level",
  ): Drawing => ({
    id,
    instrument_id: 2,
    tf: "1h",
    shape,
    points: pts.map(([ts, price]) => ({ ts, price })),
    label,
    created_by: "ai",
    evidence_ids: [],
  });
  const props = (
    w: BarWindow,
    items: ReturnType<typeof mk>[] | null,
    key = w.key,
  ) => ({
    win: w,
    precision: 2,
    onEdge: () => undefined,
    drawings: items === null ? null : { key, items },
  });
  const candleLines = () =>
    (lwc.seriesOf("candles")[0]?.priceLines ?? []) as {
      price: number;
      title: string;
      color: string;
    }[];

  it("draws a level as a named dashed line, and marks and trends on series of their own", () => {
    const w = fullWindow(20);
    const t = (i: number) => w.ts[i] ?? 0;
    render(
      <Chart
        {...props(w, [
          mk("a", "hline", [[t(19), 120]]),
          mk("b", "trend", [
            [t(2), 100],
            [t(10), 110],
          ]),
          mk("c", "marker", [[t(5), 105]], "Pivot"),
        ])}
      />,
    );
    expect(candleLines()).toEqual([
      expect.objectContaining({
        price: 120,
        title: "AI · Key level",
        color: BASE_COLORS.amber,
      }),
    ]);
    // candles and volume, then the trend line and the mark
    expect(lwc.seriesCount()).toBe(4);
    const text = lwc.markerPlugins.flatMap((m) => m.markers.map((x) => x.text));
    expect(text).toEqual(
      expect.arrayContaining(["AI · Key level", "AI · Pivot"]),
    );
  });

  it("draws each mark in its own colour, amber when it has none", () => {
    const w = fullWindow(20);
    const t = (i: number) => w.ts[i] ?? 0;
    render(
      <Chart
        {...props(w, [
          { ...mk("a", "hline", [[t(19), 120]], "Support"), color: "green" },
          { ...mk("b", "hline", [[t(19), 130]], "Resistance"), color: "red" },
          mk("c", "hline", [[t(19), 140]], "Plain"),
        ])}
      />,
    );
    const byTitle = Object.fromEntries(
      candleLines().map((l) => [l.title, l.color]),
    );
    expect(byTitle["AI · Support"]).toBe(BASE_COLORS.rise);
    expect(byTitle["AI · Resistance"]).toBe(BASE_COLORS.fall);
    expect(byTitle["AI · Plain"]).toBe(BASE_COLORS.amber);
  });

  it("draws nothing for another window, and clears when the drawings go", () => {
    const w = fullWindow(20);
    const items = [mk("a", "hline", [[w.ts[19] ?? 0, 120]])];
    const view = render(<Chart {...props(w, items, "other-key")} />);
    expect(candleLines()).toEqual([]);
    view.rerender(<Chart {...props(w, items)} />);
    expect(candleLines()).toHaveLength(1);
    view.rerender(<Chart {...props(w, [])} />);
    expect(candleLines()).toEqual([]);
  });

  it("redraws on a theme change without leaving series behind, and removes all on unmount", () => {
    const w = fullWindow(20);
    const items = [
      mk("b", "trend", [
        [w.ts[2] ?? 0, 100],
        [w.ts[10] ?? 0, 110],
      ]),
    ];
    const view = render(<Chart {...props(w, items)} />);
    const before = lwc.seriesCount();
    lwc.state.colors = { ...BASE_COLORS, amber: "#112233" };
    view.rerender(<Chart {...props(w, items)} />);
    expect(lwc.seriesCount()).toBe(before);
    view.unmount();
    expect(lwc.seriesCount()).toBe(2); // the chart's own candles and volume remain in the mock
  });

  it("attaches one zone primitive and detaches it when cleared", () => {
    const w = fullWindow(20);
    const zone = mk("z", "zone", [
      [w.ts[3] ?? 0, 100],
      [w.ts[9] ?? 0, 108],
    ]);
    const view = render(<Chart {...props(w, [zone])} />);
    const live = () =>
      ((lwc.seriesOf("candles")[0] as { live?: unknown[] }).live ?? []).length;
    const base = live();
    view.rerender(<Chart {...props(w, [])} />);
    expect(live()).toBe(base - 1);
  });
});

describe("Chart: pinning a point to ask about", () => {
  it("reports the bar and price under a click, and nothing without a handler", () => {
    const w = fullWindow(5);
    const onPin = vi.fn();
    const { rerender } = render(
      <Chart win={w} precision={2} onEdge={() => undefined} onPin={onPin} />,
    );
    const click = (logical: number, y: number) => {
      for (const l of lwc.state.clicks) l({ logical, point: { x: 1, y } });
    };
    click(2.2, 10);
    expect(onPin).toHaveBeenCalledWith({ ts: w.ts[2], price: 90 });
    rerender(<Chart win={w} precision={2} onEdge={() => undefined} />);
    click(1, 10);
    expect(onPin).toHaveBeenCalledTimes(1);
  });
});
