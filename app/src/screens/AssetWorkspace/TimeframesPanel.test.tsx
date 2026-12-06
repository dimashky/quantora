// @vitest-environment jsdom
import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { TimeframesPanel } from "./TimeframesPanel";
import type { MtfResponse, UseMtf } from "./useMtf";

function row(over: Record<string, unknown> = {}) {
  return {
    tf: "1h",
    source: "binance",
    trend: "up",
    sma50_slope_pct_10: 0.84,
    close_vs_sma50_pct: 2.1,
    adx: 27.3,
    rsi: 61.2,
    rsi_zone: "neutral",
    atr_pct: 1.35,
    atr_percentile: 72,
    range_position: 0.62,
    rel_volume: 1.25,
    flagged_bars: 3,
    provisional: false,
    bars_used: 400,
    last_ts: 1,
    ...over,
  };
}

function mtf(over: Record<string, unknown> = {}): MtfResponse {
  return {
    timeframes: [
      row(),
      row({
        tf: "4h",
        trend: "down",
        sma50_slope_pct_10: -1.2,
        provisional: true,
      }),
      row({
        tf: "1D",
        trend: null,
        sma50_slope_pct_10: null,
        close_vs_sma50_pct: null,
        adx: null,
        rsi: null,
        rsi_zone: null,
        atr_pct: null,
        atr_percentile: null,
        range_position: null,
        rel_volume: null,
      }),
    ],
    agreement: [
      "1h trend is up; 4h trend is down",
      "1D has too few bars to state a trend",
    ],
    omitted: [{ tf: "1m", reason: "no data" }],
    evidence: {
      notes: ["Summaries describe the past; they are not predictions."],
    },
    ...over,
  } as unknown as MtfResponse;
}

const ready = (data: MtfResponse): UseMtf => ({ state: "ready", data });

afterEach(cleanup);

function at<T>(items: readonly T[], i: number): T {
  const v = items[i];
  if (v === undefined) throw new Error(`no item at ${String(i)}`);
  return v;
}

describe("TimeframesPanel", () => {
  it("TimeframesPanel writes RSI zones in words without overbought or oversold", () => {
    const data = mtf({
      timeframes: [
        row({ rsi: 74.5, rsi_zone: "above_70" }),
        row({ tf: "4h", rsi: 22.1, rsi_zone: "below_30" }),
      ],
    });
    render(<TimeframesPanel mtf={ready(data)} />);
    expect(screen.getByText("74.5, above 70")).toBeTruthy();
    expect(screen.getByText("22.1, below 30")).toBeTruthy();
    expect(document.body.textContent).not.toMatch(/overbought|oversold/i);
  });

  it("TimeframesPanel renders one row per timeframe", () => {
    render(<TimeframesPanel mtf={ready(mtf())} />);
    const table = screen.getByRole("table", { name: /timeframes/i });
    const rows = within(table).getAllByRole("row");
    expect(rows).toHaveLength(4); // header + 3
    const h1 = within(at(rows, 1));
    expect(h1.getByText("1h")).toBeTruthy();
    expect(h1.getByText(/up/)).toBeTruthy();
    expect(h1.getByText(/SMA50 slope \+0\.84%/)).toBeTruthy();
    expect(h1.getByText(/close 2\.10% above SMA50/)).toBeTruthy();
    expect(h1.getByText("27.3")).toBeTruthy();
    expect(h1.getByText("61.2, neutral")).toBeTruthy();
    expect(h1.getByText("1.35%, 72nd percentile")).toBeTruthy();
    expect(h1.getByText("62%")).toBeTruthy();
    expect(h1.getByText("1.25x")).toBeTruthy();
    expect(h1.getByText("3")).toBeTruthy();
    expect(h1.getByText("Complete")).toBeTruthy();
    // Provisional is written, not only coloured.
    expect(within(at(rows, 2)).getByText("Provisional")).toBeTruthy();
    // Nulls read n/a.
    const d1 = within(at(rows, 3));
    expect(d1.getAllByText("n/a")).toHaveLength(6);
  });

  it("TimeframesPanel shows agreement sentences and omitted timeframes", () => {
    render(<TimeframesPanel mtf={ready(mtf())} />);
    const agree = screen.getByRole("list", {
      name: "Where the timeframes agree",
    });
    expect(
      within(agree)
        .getAllByRole("listitem")
        .map((l) => l.textContent),
    ).toEqual([
      "1h trend is up; 4h trend is down",
      "1D has too few bars to state a trend",
    ]);
    // Agreement is above the table, omitted below it.
    const table = screen.getByRole("table");
    expect(
      agree.compareDocumentPosition(table) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    const omitted = screen.getByText("1m: no data");
    expect(
      table.compareDocumentPosition(omitted) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    expect(
      screen.getByText(
        "Summaries describe the past; they are not predictions.",
      ),
    ).toBeTruthy();
  });

  it("TimeframesPanel has no score or direction column", () => {
    render(<TimeframesPanel mtf={ready(mtf())} />);
    const heads = screen
      .getAllByRole("columnheader")
      .map((h) => h.textContent.toLowerCase());
    expect(heads).toEqual([
      "timeframe",
      "trend",
      "adx",
      "rsi",
      "atr %",
      "range position",
      "relative volume",
      "flagged bars",
      "status",
    ]);
    for (const h of heads) {
      expect(h).not.toMatch(/score|direction|signal|bias|rating/);
    }
  });

  it("says when there is nothing, is loading, or failed", () => {
    const { rerender } = render(<TimeframesPanel mtf={{ state: "idle" }} />);
    expect(screen.getByText("No bars to summarise.")).toBeTruthy();
    rerender(<TimeframesPanel mtf={{ state: "loading" }} />);
    expect(screen.getByRole("status")).toBeTruthy();
    rerender(
      <TimeframesPanel
        mtf={{
          state: "error",
          error: new Error("boom"),
          retry: () => undefined,
        }}
      />,
    );
    expect(screen.getByRole("alert").textContent).toMatch(/boom/);
    rerender(
      <TimeframesPanel mtf={ready(mtf({ timeframes: [], agreement: [] }))} />,
    );
    expect(
      screen.getByText("No timeframe has bars to summarise."),
    ).toBeTruthy();
  });
});
