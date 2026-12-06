// @vitest-environment jsdom
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { Instrument } from "./data";
import { chosenComparisons } from "./comparisons";
import {
  RelationshipsPanel,
  type RelationshipsPanelProps,
} from "./RelationshipsPanel";
import type {
  RelationshipsResponse,
  UseRelationships,
} from "./useRelationships";

const T0 = Date.UTC(2026, 0, 5);
const DAY = 86_400_000;

function inst(id: number, symbol: string, asset_class = "crypto"): Instrument {
  return {
    id,
    symbol,
    asset_class,
    name: null,
    base_asset: null,
    quote_asset: null,
    provider_symbol: symbol,
  } as unknown as Instrument;
}

const BASE = inst(2, "BTCUSDT");
const OTHERS = [
  inst(5, "ETHUSDT"),
  inst(7, "SOLUSDT"),
  inst(8, "ADAUSDT"),
  inst(9, "XRPUSDT"),
  inst(10, "DOGEUSDT"),
  inst(11, "LTCUSDT"),
];

const win = (
  corr: number | null,
  n: number,
  lo: number | null,
  hi: number | null,
) => ({
  corr,
  n,
  lo,
  hi,
});

function response(over: Record<string, unknown> = {}): RelationshipsResponse {
  return {
    n: 1420,
    aligned_bars: 1421,
    matrix: [
      [1, 0.82, 0.41],
      [0.82, 1, 0.55],
      [0.41, 0.55, 1],
    ],
    spearman: [
      [1, 0.78, 0.39],
      [0.78, 1, 0.5],
      [0.39, 0.5, 1],
    ],
    per_instrument: [
      { instrument_id: 2, symbol: "BTCUSDT", bars: 1500, dropped: 79 },
      { instrument_id: 5, symbol: "ETHUSDT", bars: 1450, dropped: 29 },
      { instrument_id: 7, symbol: "SOLUSDT", bars: 1421, dropped: 0 },
    ],
    pair: {
      base_id: 2,
      benchmark_id: 5,
      beta: 1.12,
      alpha_per_bar: 0.0002,
      r2: 0.67,
      corr: 0.82,
      residual_stdev: 0.011,
      window: 60,
      recent: win(0.9, 60, 0.84, 0.94),
      prior: win(0.64, 60, 0.46, 0.77),
      full: win(0.82, 1420, 0.8, 0.84),
      change: 0.26,
      rolling: [
        { ts: T0, corr: 0.6 },
        { ts: T0 + DAY, corr: 0.7 },
        { ts: T0 + 2 * DAY, corr: 0.9 },
      ],
    },
    notes: ["Outliers are not removed."],
    definitions_version: "2e",
    evidence: [],
    ...over,
  };
}

const ready = (data: RelationshipsResponse): UseRelationships => ({
  state: "ready",
  data,
});

function panel(over: Partial<RelationshipsPanelProps> = {}) {
  const props: RelationshipsPanelProps = {
    result: ready(response()),
    base: BASE,
    candidates: OTHERS,
    selected: [5, 7],
    onSelected: () => undefined,
    tf: "1D",
    ...over,
  };
  return render(<RelationshipsPanel {...props} />);
}

afterEach(cleanup);

describe("RelationshipsPanel", () => {
  it("RelationshipsPanel empty state explains the picker", () => {
    panel({ result: { state: "idle" }, selected: [] });
    expect(
      screen.getByText(
        /Choose up to 5 other instruments to compare BTCUSDT with/,
      ),
    ).toBeTruthy();
    expect(
      screen.getByText(/Nothing is calculated until you choose one/),
    ).toBeTruthy();
    // The picker is there to act on it.
    expect(
      screen.getByRole("combobox", { name: "Add an instrument to compare" }),
    ).toBeTruthy();
    expect(screen.queryByRole("table")).toBeNull();
  });

  it("RelationshipsPanel renders sentence, matrix table and pair block", () => {
    panel();
    const sentences = screen.getByRole("list", { name: "Correlation by pair" });
    expect(
      within(sentences).getByText(
        "BTCUSDT and ETHUSDT: correlation 0.82 over 1,420 aligned daily returns",
      ),
    ).toBeTruthy();
    expect(
      within(sentences).getByText(
        "BTCUSDT and SOLUSDT: correlation 0.41 over 1,420 aligned daily returns",
      ),
    ).toBeTruthy();

    const matrix = screen.getByRole("table", { name: "Correlation matrix" });
    const heads = within(matrix)
      .getAllByRole("columnheader")
      .map((h) => h.textContent);
    expect(heads).toEqual(["Instrument", "BTCUSDT", "ETHUSDT", "SOLUSDT"]);
    const rows = within(matrix).getAllByRole("row");
    expect(
      within(rows.at(2) ?? matrix)
        .getAllByRole("cell")
        .map((c) => c.textContent),
    ).toEqual(["0.82", "1.00", "0.55"]);
    expect(
      screen.getByRole("table", { name: "Rank correlation matrix" }),
    ).toBeTruthy();

    const pair = screen.getByRole("region", {
      name: "BTCUSDT against ETHUSDT",
    });
    expect(within(pair).getByText("Beta")).toBeTruthy();
    expect(within(pair).getByText("1.12")).toBeTruthy();
    expect(within(pair).getByText(/R²/)).toBeTruthy();
    expect(within(pair).getByText("0.67")).toBeTruthy();
    const windows = within(pair).getByRole("table", {
      name: "Correlation, recent and before",
    });
    expect(within(windows).getByText("0.90")).toBeTruthy();
    expect(within(windows).getByText("0.84 to 0.94")).toBeTruthy();
    expect(within(windows).getByText("0.64")).toBeTruthy();
    expect(within(pair).getByText(/Recent minus before: \+0\.26/)).toBeTruthy();
    // The bars each instrument contributed.
    expect(screen.getByRole("table", { name: "Bars used" })).toBeTruthy();
    // And the rolling line with its table.
    expect(
      screen.getByRole("img", { name: /Rolling correlation/ }),
    ).toBeTruthy();
    expect(screen.getByText("Outliers are not removed.")).toBeTruthy();
  });

  it("RelationshipsPanel null values show n/a", () => {
    const nothing = win(null, 12, null, null);
    panel({
      result: ready(
        response({
          matrix: [
            [1, null, 0.41],
            [null, null, null],
            [0.41, null, 1],
          ],
          spearman: [
            [1, null, null],
            [null, null, null],
            [null, null, 1],
          ],
          pair: {
            ...response().pair,
            beta: null,
            alpha_per_bar: null,
            r2: null,
            corr: null,
            residual_stdev: null,
            recent: nothing,
            prior: nothing,
            full: nothing,
            change: null,
            rolling: [],
          },
        }),
      ),
    });
    expect(
      screen.getByText(
        "BTCUSDT and ETHUSDT: correlation n/a over 1,420 aligned daily returns",
      ),
    ).toBeTruthy();
    const pair = screen.getByRole("region", {
      name: "BTCUSDT against ETHUSDT",
    });
    const beta = within(pair).getByText("Beta").closest("div");
    expect(beta?.textContent).toContain("n/a");
    const windows = within(pair).getByRole("table", {
      name: "Correlation, recent and before",
    });
    // Correlation and interval both n/a for the three windows, n kept.
    expect(within(windows).getAllByText("n/a").length).toBeGreaterThanOrEqual(
      6,
    );
    expect(within(pair).getByText(/Recent minus before: n\/a/)).toBeTruthy();
    expect(screen.queryByText("NaN")).toBeNull();
  });

  it("RelationshipsPanel says correlation is not causation", () => {
    panel({ result: ready(response({ notes: [] })) });
    const pair = screen.getByRole("region", {
      name: "BTCUSDT against ETHUSDT",
    });
    expect(pair.textContent).toMatch(/not causation/i);
    // Association in this sample only: no claim about what moves what, or what follows.
    expect(pair.textContent).not.toMatch(/\bwill\b|causes|drives|predict/i);
  });

  it("says the intervals assume independent returns", () => {
    panel();
    expect(screen.getByText(/assume independent returns/i)).toBeTruthy();
  });

  it("names the timeframe and range limit in words for other timeframes", () => {
    panel({ tf: "1h" });
    expect(
      screen.getByText(
        "BTCUSDT and ETHUSDT: correlation 0.82 over 1,420 aligned 1h returns",
      ),
    ).toBeTruthy();
  });

  it("shows loading, and the engine's error with a retry", async () => {
    const retry = vi.fn();
    const { rerender } = panel({ result: { state: "loading" } });
    expect(screen.getByRole("status").textContent).toMatch(/Comparing/);
    rerender(
      <RelationshipsPanel
        result={{
          state: "error",
          error: new Error("ETHUSDT has no 1D bars."),
          retry,
        }}
        base={BASE}
        candidates={OTHERS}
        selected={[5]}
        onSelected={() => undefined}
        tf="1D"
      />,
    );
    expect(screen.getByRole("alert").textContent).toMatch(
      /ETHUSDT has no 1D bars/,
    );
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(retry).toHaveBeenCalled();
    // The picker stays, so the choice can be changed.
    expect(screen.getByRole("combobox")).toBeTruthy();
  });
});

describe("comparison picker", () => {
  it("comparison picker caps at 5 and is keyboard operable", async () => {
    const user = userEvent.setup();
    const chosen: number[][] = [];
    let selected: number[] = [];
    const props = (): RelationshipsPanelProps => ({
      result: { state: "idle" },
      base: BASE,
      candidates: OTHERS,
      selected,
      onSelected: (ids) => {
        selected = ids;
        chosen.push(ids);
      },
      tf: "1D",
    });
    const { rerender } = render(<RelationshipsPanel {...props()} />);
    const select = () =>
      screen.getByRole("combobox", { name: "Add an instrument to compare" });

    // Reach the picker with Tab, choose with the keyboard: nothing needs a pointer.
    await user.tab();
    expect(document.activeElement).toBe(select());
    for (const id of [5, 7, 8, 9]) {
      await user.selectOptions(select(), String(id));
      rerender(<RelationshipsPanel {...props()} />);
      // Focus stays on the picker for the next choice.
      expect(document.activeElement).toBe(select());
    }
    expect(selected).toEqual([5, 7, 8, 9]);
    // A chosen instrument is no longer offered.
    expect(
      within(select()).queryByRole("option", { name: "ETHUSDT" }),
    ).toBeNull();
    expect(
      within(select()).getByRole("option", { name: "DOGEUSDT" }),
    ).toBeTruthy();

    // The fifth is the last: the picker closes and says why; focus moves to a button.
    await user.selectOptions(select(), "10");
    rerender(<RelationshipsPanel {...props()} />);
    expect(selected).toEqual([5, 7, 8, 9, 10]);
    expect((select() as HTMLSelectElement).disabled).toBe(true);
    expect(
      screen.getByText(/5 instruments is the most that can be compared/),
    ).toBeTruthy();
    expect(document.activeElement).toBe(
      screen.getByRole("button", { name: "Remove DOGEUSDT" }),
    );
    const list = screen.getByRole("list", {
      name: "Instruments compared with BTCUSDT",
    });
    expect(within(list).getAllByRole("listitem")).toHaveLength(5);

    // Remove with Enter: the picker is back, with focus on it.
    await user.keyboard("{Enter}");
    rerender(<RelationshipsPanel {...props()} />);
    expect(selected).toEqual([5, 7, 8, 9]);
    expect((select() as HTMLSelectElement).disabled).toBe(false);
    expect(document.activeElement).toBe(select());
    expect(chosen).toHaveLength(6);
  });

  it("lists only the instruments given, never the open one, and drops ids that are gone", () => {
    expect(
      chosenComparisons([5, 99, 2, 7, 5], [BASE, ...OTHERS], 2).map(
        (i) => i.id,
      ),
    ).toEqual([5, 7]);
    panel({
      candidates: [BASE, ...OTHERS],
      selected: [],
      result: { state: "idle" },
    });
    const options = within(screen.getByRole("combobox")).getAllByRole("option");
    expect(options.map((o) => o.textContent)).not.toContain("BTCUSDT");
  });

  it("explains when there is nothing else to compare with", () => {
    panel({ candidates: [], selected: [], result: { state: "idle" } });
    expect(screen.getByText(/no other instruments/i)).toBeTruthy();
    expect(screen.queryByRole("combobox")).toBeNull();
  });
});
