// @vitest-environment jsdom
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";

import { StatsPanel } from "./StatsPanel";
import type { StatsResponse, UseStats } from "./useStats";

function stats(over: Partial<StatsResponse> = {}): StatsResponse {
  return {
    returns: {
      count: 500,
      mean: 0.0004,
      stdev: 0.012,
      skew: -0.35,
      excess_kurtosis: 3.2,
      var95: 0.019,
      es95: 0.027,
      quantiles: { "0.05": -0.019, "0.5": 0.0003 },
      histogram: {
        edges: [-0.03, -0.01, 0.01, 0.03],
        counts: [40, 410, 50],
      },
    },
    volume_by_time: [
      { slot: 570, mean_rel_volume: 2.5, bars: 100 },
      { slot: 600, mean_rel_volume: 1.1, bars: 100 },
    ],
    breakouts: {
      count_up: 6,
      count_down: 4,
      reversed_up: 2,
      reversed_down: 1,
      median_rel_volume_held: 1.8,
      median_rel_volume_reversed: 0.9,
    },
    evidence: {
      notes: ["Volume is single-venue.", "No order-book data."],
    },
    ...over,
  } as unknown as StatsResponse;
}

const ready = (data: StatsResponse): UseStats => ({ state: "ready", data });

afterEach(cleanup);

describe("StatsPanel", () => {
  it("renders numbers and opens the histogram values table", async () => {
    const user = userEvent.setup();
    render(<StatsPanel stats={ready(stats())} zoneLabel="ET" breakoutN={20} />);
    const facts = screen.getByLabelText("Return statistics");
    expect(within(facts).getByText("Mean")).toBeTruthy();
    expect(within(facts).getByText("1.20%")).toBeTruthy(); // stdev
    expect(within(facts).getByText("3.20")).toBeTruthy(); // excess kurtosis
    expect(within(facts).getByText("1.90%")).toBeTruthy(); // VaR 95
    expect(within(facts).getByText("2.70%")).toBeTruthy(); // ES 95
    // The histogram has an image summary and a table with edges and counts.
    expect(screen.getByRole("img", { name: /histogram/i })).toBeTruthy();
    const values = screen.getByText("Histogram values");
    expect(values.closest("details")?.open).toBe(false);
    await user.click(values);
    expect(values.closest("details")?.open).toBe(true);
    const table = screen.getByRole("table", { name: /histogram/i });
    const rows = within(table).getAllByRole("row");
    expect(rows).toHaveLength(4); // header + 3 bins
    const middle = rows.at(2) as unknown as HTMLElement;
    expect(within(middle).getByText("410")).toBeTruthy();
    expect(within(middle).getByText(/-1\.00%/)).toBeTruthy();
    // The outer bins hold the outliers, so the table says they are open-ended.
    const first = rows.at(1) as unknown as HTMLElement;
    const last = rows.at(3) as unknown as HTMLElement;
    expect(within(first).getByText(/-3\.00% or lower/)).toBeTruthy();
    expect(within(last).getByText(/3\.00% or higher/)).toBeTruthy();
    expect(within(middle).queryByText(/or (lower|higher)/)).toBeNull();
    // Volume by time: slot as a time of day.
    const vol = screen.getByRole("table", { name: /volume by time/i });
    expect(within(vol).getByText("09:30 ET")).toBeTruthy();
    expect(within(vol).getByText("2.50")).toBeTruthy();
    // Evidence notes.
    expect(screen.getByText("No order-book data.")).toBeTruthy();
  });

  it("shows n/a for null values", () => {
    const base = stats();
    render(
      <StatsPanel
        stats={ready(
          stats({
            returns: {
              ...base.returns,
              count: 2,
              mean: null,
              stdev: null,
              skew: null,
              excess_kurtosis: null,
              var95: null,
              es95: null,
              histogram: null,
            },
            breakouts: {
              ...base.breakouts,
              median_rel_volume_held: null,
              median_rel_volume_reversed: null,
            },
          }),
        )}
        zoneLabel="UTC"
        breakoutN={20}
      />,
    );
    const facts = screen.getByLabelText("Return statistics");
    expect(within(facts).getAllByText("n/a")).toHaveLength(6);
    expect(screen.queryByRole("table", { name: /histogram/i })).toBeNull();
    expect(screen.getByText(/too few returns/i)).toBeTruthy();
  });

  it("hides time-of-day on daily", () => {
    render(
      <StatsPanel
        stats={ready(stats({ volume_by_time: null }))}
        zoneLabel="ET"
        breakoutN={20}
      />,
    );
    expect(screen.queryByRole("table", { name: /volume by time/i })).toBeNull();
    expect(screen.queryByText(/time of day/i)).toBeNull();
  });

  it("states reversed breakouts are not a forecast", () => {
    render(<StatsPanel stats={ready(stats())} zoneLabel="ET" breakoutN={20} />);
    expect(
      screen.getByText(
        "10 breakouts; 3 reversed within 20 bars (evidence of past behaviour, not a forecast)",
      ),
    ).toBeTruthy();
    expect(screen.queryByText(/trap/i)).toBeNull();
  });

  it("explains loading, idle and error states", () => {
    const retry = () => undefined;
    const { rerender } = render(
      <StatsPanel stats={{ state: "loading" }} zoneLabel="ET" breakoutN={20} />,
    );
    expect(screen.getByRole("status").textContent).toMatch(/calculating/i);
    rerender(
      <StatsPanel
        stats={{ state: "error", error: new Error("nope"), retry }}
        zoneLabel="ET"
        breakoutN={20}
      />,
    );
    expect(screen.getByRole("alert").textContent).toMatch(/nope/);
    expect(screen.getByRole("button", { name: "Try again" })).toBeTruthy();
  });
});
