// @vitest-environment jsdom
import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { RollingCorrChart } from "./RollingCorrChart";

const DAY = 86_400_000;
const T0 = Date.UTC(2026, 0, 5);

const points = [
  { ts: T0, corr: 0.5 },
  { ts: T0 + DAY, corr: 0.7 },
  { ts: T0 + 2 * DAY, corr: null },
  { ts: T0 + 3 * DAY, corr: -0.2 },
  { ts: T0 + 4 * DAY, corr: 0.9 },
];

function chart(over: Partial<Parameters<typeof RollingCorrChart>[0]> = {}) {
  return render(
    <RollingCorrChart
      points={points}
      window={60}
      tf="1D"
      pairLabel="BTCUSDT and ETHUSDT"
      {...over}
    />,
  );
}

afterEach(cleanup);

describe("RollingCorrChart", () => {
  it("RollingCorrChart has a table alternative", () => {
    chart();
    const img = screen.getByRole("img");
    const label = img.getAttribute("aria-label") ?? "";
    expect(label).toMatch(/Rolling correlation of BTCUSDT and ETHUSDT/);
    expect(label).toMatch(/60 returns/);
    expect(label).toMatch(/latest 0\.90/);
    expect(label).toMatch(/lowest -0\.20/);
    expect(label).toMatch(/highest 0\.90/);
    expect(label).toMatch(/table/i);

    const table = screen.getByRole("table", {
      name: "Rolling correlation values",
    });
    const rows = within(table).getAllByRole("row");
    // A header row and one row per point.
    expect(rows).toHaveLength(points.length + 1);
    expect(within(table).getByText("0.50")).toBeTruthy();
    expect(within(table).getByText("-0.20")).toBeTruthy();
    // A point without a value is written out, not dropped.
    expect(within(table).getByText("n/a")).toBeTruthy();
    expect(within(table).getByText("5 Jan 2026")).toBeTruthy();
  });

  it("breaks the line at a missing value and labels the axis in text", () => {
    const { container } = chart();
    const d = container.querySelector("path.q-rolling-line")?.getAttribute("d");
    // Two runs: before and after the missing value.
    expect(d?.match(/M/g)).toHaveLength(2);
    const ticks = [...container.querySelectorAll("svg text")].map(
      (t) => t.textContent,
    );
    expect(ticks).toEqual(expect.arrayContaining(["1", "0", "-1"]));
    // The latest value is written beside the line, not left to the line's height.
    expect(ticks).toContain("0.90");
  });

  it("says so when there is nothing to draw", () => {
    chart({ points: [] });
    expect(screen.queryByRole("img")).toBeNull();
    expect(screen.getByText(/No rolling correlation/)).toBeTruthy();
  });

  it("all-missing values draw no line but keep the table", () => {
    chart({ points: points.map((p) => ({ ...p, corr: null })) });
    const label = screen.getByRole("img").getAttribute("aria-label") ?? "";
    expect(label).toMatch(/no values/);
    expect(label).not.toMatch(/latest/);
    expect(screen.getAllByText("n/a")).toHaveLength(points.length);
  });
});
