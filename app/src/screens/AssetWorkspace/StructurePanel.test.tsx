// @vitest-environment jsdom
import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { StructurePanel } from "./StructurePanel";
import type { LevelsResponse, UseLevels } from "./useLevels";

const DAY = 86_400_000;
const T0 = Date.UTC(2026, 9, 1);

function levels(over: Partial<LevelsResponse> = {}): LevelsResponse {
  return {
    levels: [
      {
        price: 101.5,
        band_low: 101.2,
        band_high: 101.8,
        touches: 4,
        side: "resistance",
        tests: 3,
        held: 2,
        broke: 1,
        first_ts: T0,
        last_ts: T0 + 10 * DAY,
      },
      {
        price: 95,
        band_low: 94.8,
        band_high: 95.3,
        touches: 2,
        side: "support",
        tests: 0,
        held: 0,
        broke: 0,
        first_ts: T0 + DAY,
        last_ts: T0 + 3 * DAY,
      },
    ],
    pivots: { highs: 7, lows: 6 },
    evidence: { notes: ["Levels are not predictions."] },
    ...over,
  } as unknown as LevelsResponse;
}

const ready = (data: LevelsResponse): UseLevels => ({ state: "ready", data });

afterEach(cleanup);

function at<T>(items: readonly T[], i: number): T {
  const v = items[i];
  if (v === undefined) throw new Error(`no item at ${String(i)}`);
  return v;
}

describe("StructurePanel", () => {
  it("StructurePanel renders levels and history wording", () => {
    render(<StructurePanel on levels={ready(levels())} />);
    const table = screen.getByRole("table", {
      name: /support and resistance/i,
    });
    const rows = within(table).getAllByRole("row");
    expect(rows).toHaveLength(3); // header + 2 levels
    const first = within(at(rows, 1));
    expect(first.getByText("101.50")).toBeTruthy();
    expect(first.getByText("101.20 to 101.80")).toBeTruthy();
    expect(first.getByText("Resistance")).toBeTruthy();
    expect(
      first.getByText(
        "tested 3 times; held 2, broke 1 (history on this instrument, band drawn with hindsight; not a forecast)",
      ),
    ).toBeTruthy();
    expect(first.getByText("1 Oct 2026")).toBeTruthy();
    expect(first.getByText("11 Oct 2026")).toBeTruthy();
    expect(
      within(at(rows, 2)).getByText(
        "tested 0 times; held 0, broke 0 (history on this instrument, band drawn with hindsight; not a forecast)",
      ),
    ).toBeTruthy();
    // Pivot counts and the note.
    expect(screen.getByText(/7 pivot highs and 6 pivot lows/)).toBeTruthy();
    expect(screen.getByText("Levels are not predictions.")).toBeTruthy();
  });

  it("StructurePanel empty state", () => {
    render(
      <StructurePanel
        on
        levels={ready(levels({ levels: [], pivots: { highs: 1, lows: 0 } }))}
      />,
    );
    expect(
      screen.getByText("No levels met the touch rule in this range"),
    ).toBeTruthy();
    expect(screen.queryByRole("table")).toBeNull();
  });

  it("StructurePanel null values show n/a", () => {
    const data = levels();
    const bad = {
      ...data,
      levels: [
        {
          ...(data.levels[0] as object),
          band_low: null,
          band_high: null,
          last_ts: null,
          first_ts: null,
        },
      ],
    } as unknown as LevelsResponse;
    render(<StructurePanel on levels={ready(bad)} />);
    const row = within(at(screen.getAllByRole("row"), 1));
    expect(row.getByText("n/a to n/a")).toBeTruthy();
    expect(row.getAllByText("n/a")).toHaveLength(2);
  });

  it("says when Structure is off, loading, or failed", () => {
    const retry = vi.fn();
    const { rerender } = render(
      <StructurePanel on={false} levels={{ state: "idle" }} />,
    );
    expect(screen.getByText(/Structure is off/)).toBeTruthy();
    rerender(<StructurePanel on levels={{ state: "loading" }} />);
    expect(screen.getByRole("status")).toBeTruthy();
    rerender(
      <StructurePanel
        on
        levels={{ state: "error", error: new Error("boom"), retry }}
      />,
    );
    expect(screen.getByRole("alert").textContent).toMatch(/boom/);
  });
});
