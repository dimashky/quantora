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
import { Chart } from "./Chart";
import { type BarWindow, mergeNewer, windowFromPage } from "./window";

type Range = { from: number; to: number } | null;

const lwc = vi.hoisted(() => {
  const state = {
    n: 0,
    range: null as { from: number; to: number } | null,
    listeners: new Set<(r: { from: number; to: number } | null) => void>(),
    stretch: {} as { price?: number; volume?: number },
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
  const series = (main: boolean) => ({
    applyOptions: () => undefined,
    attachPrimitive: () => undefined,
    detachPrimitive: () => undefined,
    setData: (data: unknown[]) => {
      if (!main) return;
      const added = data.length - state.n;
      const lastVisible = state.range !== null && state.range.to >= state.n - 1;
      state.n = data.length;
      if (state.range && added > 0 && lastVisible)
        setRange({
          from: state.range.from + added,
          to: state.range.to + added,
        });
    },
  });
  let made = 0;
  const chart = {
    applyOptions: () => undefined,
    addSeries: () => series(made++ === 0),
    panes: () => [
      {
        setStretchFactor: (f: number) => {
          state.stretch.price = f;
        },
      },
      {
        setStretchFactor: (f: number) => {
          state.stretch.volume = f;
        },
      },
    ],
    subscribeCrosshairMove: () => undefined,
    unsubscribeCrosshairMove: () => undefined,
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
    reset: () => {
      state.n = 0;
      state.range = null;
      state.listeners.clear();
      state.stretch = {};
      state.options = null;
      state.quiet = false;
      made = 0;
    },
    module: {
      createChart: (_el: unknown, options: unknown) => {
        state.options = options;
        return chart;
      },
      CandlestickSeries: {},
      HistogramSeries: {},
      ColorType: { Solid: "solid" },
      CrosshairMode: { Normal: 0 },
      LineStyle: { Solid: 0, Dashed: 2 },
    },
  };
});

vi.mock("lightweight-charts", () => lwc.module);
vi.mock("../../shared/chartColors", () => ({
  useChartColors: () => ({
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
  }),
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
