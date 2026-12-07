// @vitest-environment jsdom
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { PATTERN_KINDS } from "./patternLines";
import { StructurePanel } from "./StructurePanel";
import type { LevelsResponse, UseLevels } from "./useLevels";
import type { PatternsResponse, UsePatterns } from "./usePatterns";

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

const HOUR = 3_600_000;

type Det = PatternsResponse["detections"][number];
type Row = PatternsResponse["history"][number];

const det = (over: Partial<Det> = {}): Det => ({
  id: "double_top:1",
  kind: "double_top",
  start_ts: T0,
  end_ts: T0 + 30 * HOUR,
  confirmed_ts: T0 + 40 * HOUR,
  status: "confirmed",
  direction: "down",
  points: [],
  neckline: { ts0: T0, price0: 100, ts1: T0 + 30 * HOUR, price1: 100 },
  outcome: "followed",
  favourable_atr: 2.34,
  adverse_atr: 0.5,
  detail: { height_atr: 2.5, neckline_price: 100 },
  broke_other_way: false,
  ...over,
});

const row = (over: Partial<Row> = {}): Row => ({
  kind: "double_top",
  count: 25,
  classified: 20,
  followed: 12,
  opposed: 5,
  neither: 3,
  pending: 5,
  broke_other_way: 3,
  median_favourable_atr: 1.8,
  median_adverse_atr: 0.9,
  small_sample: false,
  ...over,
});

function patternsData(over: Partial<PatternsResponse> = {}): PatternsResponse {
  return {
    detections: [
      det(),
      det({
        id: "channel:2",
        kind: "channel",
        status: "unconfirmed",
        direction: "either",
        confirmed_ts: null,
        outcome: null,
        favourable_atr: null,
        adverse_atr: null,
        neckline: null,
        detail: { n: 61, r2: 0.72, slope_atr_per_bar: 0.2 },
      }),
    ],
    history: [
      row(),
      row({ kind: "channel", count: 6, classified: 4, small_sample: true }),
    ],
    rules: {
      double_top: "Two pivot highs within 0.5 ATR of each other.",
      channel: "A least-squares line with R-squared of at least 0.6.",
    },
    definitions_version: "2d.2",
    evidence: { notes: ["Patterns are descriptions of past price."] },
    ...over,
  } as unknown as PatternsResponse;
}

const patternsReady = (data: PatternsResponse): UsePatterns => ({
  state: "ready",
  data,
});

const withPatterns = (result: UsePatterns, on = true) => ({
  on,
  result,
  tf: "1D" as const,
});

describe("StructurePanel Patterns", () => {
  it("StructurePanel Patterns table renders detections and history wording", () => {
    render(
      <StructurePanel
        on={false}
        levels={{ state: "idle" }}
        patterns={withPatterns(patternsReady(patternsData()))}
      />,
    );
    expect(screen.getByRole("heading", { name: "Patterns" })).toBeTruthy();
    // Levels are not asked for: nothing about them but the toolbar hint.
    expect(
      screen.queryByRole("table", { name: /support and resistance/i }),
    ).toBeNull();

    const table = screen.getByRole("table", { name: "Chart patterns found" });
    const rows = within(table).getAllByRole("row");
    expect(rows).toHaveLength(3);
    const first = within(at(rows, 1));
    expect(first.getByText("Double top")).toBeTruthy();
    expect(first.getByText("Confirmed")).toBeTruthy();
    expect(first.getByText("Down")).toBeTruthy();
    expect(first.getByText("Followed within 20 bars")).toBeTruthy();
    expect(first.getByText("2.3 ATR")).toBeTruthy();
    expect(first.getByText("neckline 100.00; height 2.5 ATR")).toBeTruthy();
    const second = within(at(rows, 2));
    expect(second.getByText("Channel")).toBeTruthy();
    expect(second.getByText("Unconfirmed")).toBeTruthy();
    expect(second.getByText("Either side")).toBeTruthy();
    expect(second.getByText(/R² 0\.72/)).toBeTruthy();
    expect(second.getByText(/0\.20 ATR per bar/)).toBeTruthy();

    // The history says what was measured, on this instrument, and that it is not a forecast.
    expect(
      screen.getByText(
        /Patterns of each kind in this range: followed \/ opposed \/ neither within 20 bars on this instrument \(measured history, not a forecast\)/,
      ),
    ).toBeTruthy();
    // Range and channel name no side: followed means the breakout side.
    expect(
      screen.getByText(
        /for ranges, channels and symmetrical triangles, the breakout side/,
      ),
    ).toBeTruthy();
    const hist = screen.getByRole("table", {
      name: "Pattern history on this instrument",
    });
    const h = within(at(within(hist).getAllByRole("row"), 1));
    expect(h.getByText("Double top")).toBeTruthy();
    expect(h.getByText("25")).toBeTruthy();
    expect(
      h.getByText("followed 12, opposed 5, neither 3 (of 20 classified)"),
    ).toBeTruthy();
    expect(h.getByText("5 pending")).toBeTruthy();
    // Detections whose other line broke first are counted, not hidden.
    expect(h.getByText("3 broke the other line first")).toBeTruthy();
    expect(h.getByText("favourable 1.8 ATR, adverse 0.9 ATR")).toBeTruthy();
    // No wording that says what will happen.
    expect(screen.queryByText(/\bwill\b/i)).toBeNull();

    // Each kind's rule, in words, and the engine's notes.
    expect(
      screen.getByText("Two pivot highs within 0.5 ATR of each other."),
    ).toBeTruthy();
    expect(
      screen.getByText("A least-squares line with R-squared of at least 0.6."),
    ).toBeTruthy();
    expect(
      screen.getByText("Patterns are descriptions of past price."),
    ).toBeTruthy();
  });

  it("StructurePanel Patterns empty state", () => {
    render(
      <StructurePanel
        on={false}
        levels={{ state: "idle" }}
        patterns={withPatterns(
          patternsReady(patternsData({ detections: [], history: [] })),
        )}
      />,
    );
    expect(
      screen.getByText("No chart patterns met the rules in this range"),
    ).toBeTruthy();
    expect(screen.queryByRole("table")).toBeNull();
  });

  it("StructurePanel flags small samples", () => {
    render(
      <StructurePanel
        on={false}
        levels={{ state: "idle" }}
        patterns={withPatterns(patternsReady(patternsData()))}
      />,
    );
    const hist = screen.getByRole("table", {
      name: "Pattern history on this instrument",
    });
    const rows = within(hist).getAllByRole("row");
    expect(within(at(rows, 1)).queryByText(/small sample/i)).toBeNull();
    // The channel row says its rule still fits some of a random walk: the history is a base rate.
    expect(within(at(rows, 1)).queryByText(/base rate/i)).toBeNull();
    expect(
      within(at(rows, 2)).getByText(
        /12% of the bars at k=5 and 23% at k=2.*base rate/,
      ),
    ).toBeTruthy();
    expect(
      within(at(rows, 2)).getByText(
        "Small sample: 4 classified, fewer than 20. Read the counts with care.",
      ),
    ).toBeTruthy();
  });

  it("StructurePanel patterns null values show n/a", () => {
    const data = patternsData({
      detections: [
        det({
          status: "unconfirmed",
          confirmed_ts: null,
          outcome: null,
          favourable_atr: null,
          adverse_atr: null,
          neckline: null,
          detail: {},
        }),
      ],
      history: [row({ median_favourable_atr: null, median_adverse_atr: null })],
    });
    render(
      <StructurePanel
        on={false}
        levels={{ state: "idle" }}
        patterns={withPatterns(patternsReady(data))}
      />,
    );
    const r = within(
      at(
        within(
          screen.getByRole("table", { name: "Chart patterns found" }),
        ).getAllByRole("row"),
        1,
      ),
    );
    // Confirmed on, outcome, favourable and adverse excursions, detail.
    expect(r.getAllByText("n/a")).toHaveLength(5);
    const h = within(
      at(
        within(
          screen.getByRole("table", {
            name: "Pattern history on this instrument",
          }),
        ).getAllByRole("row"),
        1,
      ),
    );
    expect(h.getByText("favourable n/a, adverse n/a")).toBeTruthy();
  });

  it("shows the detail keys that are present and ignores the rest", () => {
    const data = patternsData({
      detections: [
        det({
          kind: "range",
          direction: "either",
          neckline: null,
          detail: { n: 40, height_atr: 3.5, breakout: 1 },
        }),
      ],
      history: [],
    });
    render(
      <StructurePanel
        on={false}
        levels={{ state: "idle" }}
        patterns={withPatterns(patternsReady(data))}
      />,
    );
    expect(
      screen.getByText("40 bars; height 3.5 ATR; broke out up"),
    ).toBeTruthy();
  });

  it("shows the width and pole of a triangle or flag in words", () => {
    const data = patternsData({
      detections: [
        det({
          kind: "flag",
          direction: "up",
          neckline: null,
          detail: {
            n: 25,
            start_width_atr: 2.25,
            end_width_atr: 2.2,
            pole_atr: 7,
          },
        }),
      ],
      history: [],
    });
    render(
      <StructurePanel
        on={false}
        levels={{ state: "idle" }}
        patterns={withPatterns(patternsReady(data))}
      />,
    );
    expect(screen.getByText("Flag")).toBeTruthy();
    expect(
      screen.getByText(
        "25 bars; 2.3 ATR wide at the start, 2.2 at the end; pole 7.0 ATR",
      ),
    ).toBeTruthy();
  });

  it("says when patterns are loading or failed, and shows levels beside them", () => {
    const retry = vi.fn();
    const { rerender } = render(
      <StructurePanel
        on={false}
        levels={{ state: "idle" }}
        patterns={withPatterns({ state: "loading" })}
      />,
    );
    expect(screen.getByRole("status").textContent).toMatch(/chart patterns/i);
    rerender(
      <StructurePanel
        on={false}
        levels={{ state: "idle" }}
        patterns={withPatterns({
          state: "error",
          error: new Error("pattern boom"),
          retry,
        })}
      />,
    );
    expect(screen.getByRole("alert").textContent).toMatch(/pattern boom/);
    rerender(
      <StructurePanel
        on
        levels={ready(levels())}
        patterns={withPatterns(patternsReady(patternsData()))}
      />,
    );
    expect(screen.getByRole("heading", { name: "Levels" })).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Patterns" })).toBeTruthy();
  });

  it("with Patterns off the panel is as before", () => {
    render(
      <StructurePanel
        on={false}
        levels={{ state: "idle" }}
        patterns={withPatterns({ state: "idle" }, false)}
      />,
    );
    expect(screen.getByText(/Structure is off/)).toBeTruthy();
  });
});

describe("StructurePanel pattern kind switches", () => {
  const kinds = (enabled = PATTERN_KINDS, onChange = vi.fn()) => ({
    enabled,
    onChange,
  });

  it("shows a switch per kind in the Patterns section, and none without the section", () => {
    const { rerender } = render(
      <StructurePanel
        on={false}
        levels={{ state: "idle" }}
        patterns={{
          ...withPatterns(patternsReady(patternsData())),
          kinds: kinds(),
        }}
      />,
    );
    const section = screen.getByRole("heading", { name: "Pattern kinds" });
    expect(section).toBeTruthy();
    expect(screen.getAllByRole("checkbox")).toHaveLength(13);
    // Patterns off: the switches are not offered.
    rerender(
      <StructurePanel
        on={false}
        levels={{ state: "idle" }}
        patterns={{
          ...withPatterns(patternsReady(patternsData()), false),
          kinds: kinds(),
        }}
      />,
    );
    expect(screen.queryByRole("checkbox")).toBeNull();
  });

  it("calls back with the kinds left after a switch is turned off", async () => {
    const onChange = vi.fn();
    render(
      <StructurePanel
        on={false}
        levels={{ state: "idle" }}
        patterns={{
          ...withPatterns(patternsReady(patternsData())),
          kinds: kinds(PATTERN_KINDS, onChange),
        }}
      />,
    );
    await userEvent.click(screen.getByRole("checkbox", { name: "Channel" }));
    expect(onChange).toHaveBeenCalledWith(
      PATTERN_KINDS.filter((k) => k !== "channel"),
    );
  });

  it("lists nothing for a kind that is off, even if the answer has it", () => {
    render(
      <StructurePanel
        on={false}
        levels={{ state: "idle" }}
        patterns={{
          ...withPatterns(patternsReady(patternsData())),
          kinds: kinds(["double_top"]),
        }}
      />,
    );
    const table = screen.getByRole("table", { name: "Chart patterns found" });
    // The answer carries a double top and a channel, but only the double top is on.
    expect(within(table).queryByText("Channel")).toBeNull();
    expect(within(table).getByText("Double top")).toBeTruthy();
  });

  it("says so when no kind is on, and does not show the old table", () => {
    render(
      <StructurePanel
        on={false}
        levels={{ state: "idle" }}
        patterns={{
          ...withPatterns({ state: "idle" }),
          kinds: kinds([]),
        }}
      />,
    );
    expect(screen.getByText(/No pattern kinds are switched on/)).toBeTruthy();
    expect(screen.queryByRole("table")).toBeNull();
    // The switches stay, so a kind can be switched back on.
    expect(screen.getAllByRole("checkbox")).toHaveLength(13);
  });
});
