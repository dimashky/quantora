// @vitest-environment jsdom
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { RegimesPanel } from "./RegimesPanel";
import type { RegimesResponse, UseRegimes } from "./useRegimes";

const DAY = 86_400_000;
const T0 = Date.UTC(2026, 0, 5);

function summaryRow(
  dimension: string,
  label: string,
  share: number,
  over: Record<string, unknown> = {},
) {
  return {
    dimension,
    label,
    share,
    segments: 3,
    mean_duration_bars: 12.5,
    mean_return: 0.00045,
    stdev_return: 0.012,
    n: 120,
    ...over,
  };
}

function response(over: Record<string, unknown> = {}): RegimesResponse {
  return {
    current: {
      trend: {
        label: "up",
        close: 105,
        sma50: 102.8,
        close_vs_sma50_pct: 2.1,
        sma50_slope_pct_10: 0.84,
      },
      volatility: { label: "high", atr_pct: 2.15, percentile: 85.4 },
      momentum: { label: "strong_up", roc_pct: 8.2, percentile: 93 },
      drawdown: {
        label: "recovery",
        drawdown_pct: 6.1,
        high: 1234.5,
        bars_since_correction: 14,
      },
    },
    segments: {
      trend: [
        { start_ts: T0, end_ts: T0 + 3 * DAY, bars: 4, label: "sideways" },
        { start_ts: T0 + 4 * DAY, end_ts: T0 + 9 * DAY, bars: 6, label: "up" },
      ],
      volatility: [
        { start_ts: T0, end_ts: T0 + 9 * DAY, bars: 10, label: "high" },
      ],
      momentum: [],
      drawdown: [
        { start_ts: T0, end_ts: T0 + 2 * DAY, bars: 3, label: "recovery" },
      ],
    },
    summary: [
      summaryRow("trend", "up", 0.6),
      summaryRow("trend", "down", 0.1, { mean_return: -0.0006 }),
      summaryRow("trend", "sideways", 0.3),
      summaryRow("volatility", "high", 0.2),
      summaryRow("volatility", "normal", 0.6),
      summaryRow("volatility", "low", 0.2),
      summaryRow("momentum", "strong_up", 0.1),
      summaryRow("momentum", "none", 0.8),
      summaryRow("momentum", "strong_down", 0.1),
      summaryRow("drawdown", "correction", 0.2),
      summaryRow("drawdown", "recovery", 0.1),
      summaryRow("drawdown", "none", 0.7, {
        mean_return: null,
        stdev_return: null,
        mean_duration_bars: null,
        segments: 0,
        n: 0,
      }),
    ],
    min_history: 60,
    bars: 400,
    notes: ["Thresholds are fixed."],
    definitions_version: "2e",
    evidence: {},
    ...over,
  } as unknown as RegimesResponse;
}

const ready = (data: RegimesResponse): UseRegimes => ({
  state: "ready",
  data,
});

const view = (result: UseRegimes, precision = 2) =>
  render(<RegimesPanel result={result} tf="1D" precision={precision} />);

afterEach(cleanup);

describe("RegimesPanel", () => {
  it("RegimesPanel renders current sentences and summary tables", () => {
    view(ready(response()));
    const now = screen.getByRole("list", { name: "Current labels" });
    const sentences = within(now)
      .getAllByRole("listitem")
      .map((li) => li.textContent);
    expect(sentences).toEqual([
      "Trend: up. The close is 2.10% above its 50-bar average, which rose 0.84% over the last 10 bars.",
      "Volatility: high. ATR(14) is 2.15% of the close, at the 85th percentile of the trailing 250 bars.",
      "Momentum: strong up. The 12-bar change is +8.20%, at the 93rd percentile of the trailing 250 bars.",
      "Drawdown: recovery. The close is 6.10% below the highest close of the trailing 250 bars (1,234.50); it was last in a correction 14 bars ago.",
    ]);

    for (const dim of ["Trend", "Volatility", "Momentum", "Drawdown"]) {
      expect(
        screen.getByRole("table", { name: `${dim} summary` }),
      ).toBeTruthy();
    }
    const trend = screen.getByRole("table", { name: "Trend summary" });
    const heads = within(trend)
      .getAllByRole("columnheader")
      .map((h) => h.textContent);
    expect(heads).toEqual([
      "Label",
      "Share of labelled bars",
      "Runs",
      "Mean run (bars)",
      "Mean return per bar",
      "Stdev of returns",
      "Returns",
    ]);
    const up = within(trend).getByRole("row", { name: /^up/ });
    expect(
      within(up)
        .getAllByRole("cell")
        .map((c) => c.textContent),
    ).toEqual(["60%", "3", "12.5", "+0.045%", "1.200%", "120"]);
    const down = within(trend).getByRole("row", { name: /^down/ });
    expect(within(down).getByText("-0.060%")).toBeTruthy();
    // A label never seen is a row of n/a, not a gap.
    const none = within(
      screen.getByRole("table", { name: "Drawdown summary" }),
    ).getByRole("row", { name: /^none/ });
    expect(
      within(none)
        .getAllByRole("cell")
        .map((c) => c.textContent),
    ).toEqual(["70%", "0", "n/a", "n/a", "n/a", "0"]);

    // Latest runs, newest first, in words.
    const latest = screen.getByRole("list", { name: "Latest trend runs" });
    const runs = within(latest)
      .getAllByRole("listitem")
      .map((li) => li.textContent);
    expect(runs).toEqual([
      "up: 9 Jan 2026 to 14 Jan 2026, 6 bars",
      "sideways: 5 Jan 2026 to 8 Jan 2026, 4 bars",
    ]);
    expect(
      screen.getByRole("list", { name: "Latest momentum runs" }).textContent,
    ).toMatch(/No runs/);
  });

  it("RegimesPanel has no score or composite", () => {
    const { container } = view(ready(response()));
    const text = container.textContent;
    expect(text).not.toMatch(/score|composite|combined|overall|signal/i);
    expect(text).not.toMatch(/\bwill\b|forecast|predict/i);
    // Four dimensions, each its own sentence and table: nothing joins them.
    expect(
      within(screen.getByRole("list", { name: "Current labels" })).getAllByRole(
        "listitem",
      ),
    ).toHaveLength(4);
    expect(screen.getAllByRole("table")).toHaveLength(4);
    // The past, not what follows: stated by the panel itself.
    expect(text).toMatch(/Labels describe the past, not what follows/);
  });

  it("states what each label needs when there are too few bars", () => {
    const none = {
      trend: {
        label: null,
        close: 1,
        sma50: null,
        close_vs_sma50_pct: null,
        sma50_slope_pct_10: null,
      },
      volatility: { label: null, atr_pct: null, percentile: null },
      momentum: { label: null, roc_pct: null, percentile: null },
      drawdown: {
        label: null,
        drawdown_pct: null,
        high: null,
        bars_since_correction: null,
      },
    };
    view(
      ready(
        response({
          current: none,
          segments: { trend: [], volatility: [], momentum: [], drawdown: [] },
          summary: [],
        }),
      ),
    );
    const items = within(
      screen.getByRole("list", { name: "Current labels" }),
    ).getAllByRole("listitem");
    for (const li of items)
      expect(li.textContent).toMatch(/n\/a.*labels start once 60 bars exist/);
    expect(screen.queryByText("NaN")).toBeNull();
    expect(screen.queryAllByRole("table")).toHaveLength(0);
  });

  it("says how many bars a percentile or high really covers when under 250", () => {
    view(ready(response({ bars: 120 })));
    const items = within(
      screen.getByRole("list", { name: "Current labels" }),
    ).getAllByRole("listitem");
    expect(items[1]?.textContent).toContain(
      "percentile of the 120 bars loaded.",
    );
    expect(items[2]?.textContent).toContain(
      "percentile of the 120 bars loaded.",
    );
    expect(items[3]?.textContent).toContain(
      "highest close of the 120 bars loaded (",
    );
    for (const li of items) expect(li.textContent).not.toContain("250");
  });

  it("calls a slope that rounds to zero flat, not rose 0.00%", () => {
    for (const slope of [0, 0.004, -0.004]) {
      const r = response();
      (r.current as { trend: Record<string, unknown> }).trend = {
        label: "sideways",
        close: 1,
        sma50: 1,
        close_vs_sma50_pct: 0.5,
        sma50_slope_pct_10: slope,
      };
      const { unmount } = view(ready(r));
      expect(
        within(
          screen.getByRole("list", { name: "Current labels" }),
        ).getAllByRole("listitem")[0]?.textContent,
      ).toBe(
        "Trend: sideways. The close is 0.50% above its 50-bar average, which was flat over the last 10 bars.",
      );
      unmount();
    }
  });

  it("writes missing numbers as n/a inside a label", () => {
    const r = response();
    (r.current as { trend: Record<string, unknown> }).trend = {
      label: "sideways",
      close: 1,
      sma50: 1,
      close_vs_sma50_pct: null,
      sma50_slope_pct_10: 0.05,
    };
    view(ready(r));
    expect(
      within(screen.getByRole("list", { name: "Current labels" })).getAllByRole(
        "listitem",
      )[0]?.textContent,
    ).toBe(
      "Trend: sideways. The close is n/a against its 50-bar average, which rose 0.05% over the last 10 bars.",
    );
  });

  it("shows only the latest runs, with how many there were", () => {
    const many = Array.from({ length: 30 }, (_, i) => ({
      start_ts: T0 + i * DAY,
      end_ts: T0 + i * DAY,
      bars: 1,
      label: i % 2 === 0 ? "up" : "down",
    }));
    view(
      ready(
        response({
          segments: { trend: many, volatility: [], momentum: [], drawdown: [] },
        }),
      ),
    );
    const latest = screen.getByRole("list", { name: "Latest trend runs" });
    expect(within(latest).getAllByRole("listitem")).toHaveLength(8);
    expect(screen.getByText("Showing the latest 8 of 30 runs.")).toBeTruthy();
  });

  it("says when the runs listed are the most the engine sends", () => {
    const many = Array.from({ length: 200 }, (_, i) => ({
      start_ts: T0 + i * DAY,
      end_ts: T0 + i * DAY,
      bars: 1,
      label: "up",
    }));
    view(
      ready(
        response({
          segments: { trend: many, volatility: [], momentum: [], drawdown: [] },
        }),
      ),
    );
    expect(
      screen.getByText(
        "Showing the latest 8 of 200 runs (the most the engine sends).",
      ),
    ).toBeTruthy();
  });

  it("lists the engine's notes", () => {
    view(ready(response()));
    expect(screen.getByText("Thresholds are fixed.")).toBeTruthy();
  });

  it("is idle, loading and failing in words", async () => {
    const retry = vi.fn();
    const { rerender } = view({ state: "idle" });
    expect(screen.getByText(/No bars to label/)).toBeTruthy();
    rerender(<RegimesPanel result={{ state: "loading" }} tf="1D" />);
    expect(screen.getByRole("status").textContent).toMatch(/Labelling/);
    rerender(
      <RegimesPanel
        result={{ state: "error", error: new Error("No bars."), retry }}
        tf="1D"
      />,
    );
    expect(screen.getByRole("alert").textContent).toMatch(/No bars\./);
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(retry).toHaveBeenCalled();
  });
});
