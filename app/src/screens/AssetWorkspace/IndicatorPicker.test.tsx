// @vitest-environment jsdom
import {
  cleanup,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";

import { TooltipProvider } from "../../design/primitives";
import type { Timeframe } from "../../engine/bars";
import type { IndicatorDef, IndicatorSpec } from "../../engine/indicators";
import { IndicatorPicker } from "./IndicatorPicker";

function def(
  id: string,
  family: IndicatorDef["family"],
  params: IndicatorDef["params"],
  extra: Partial<IndicatorDef> = {},
): IndicatorDef {
  return {
    id,
    family,
    cluster: "trend_following",
    label: id.toUpperCase(),
    inputs: ["close"],
    intraday_only: false,
    needs_volume: false,
    outputs: [],
    params,
    recursive: false,
    ...extra,
  };
}

const DEFS: IndicatorDef[] = [
  def("sma", "trend", [
    { name: "n", kind: "int", default: 20, min: 2, max: 500 },
  ]),
  def("macd", "momentum", [
    { name: "fast", kind: "int", default: 12, min: 2, max: 200 },
    { name: "slow", kind: "int", default: 26, min: 3, max: 400 },
    { name: "signal", kind: "int", default: 9, min: 2, max: 200 },
  ]),
  def("bbands", "volatility", [
    { name: "n", kind: "int", default: 20, min: 2, max: 500 },
    { name: "k", kind: "float", default: 2, min: 0.5, max: 5 },
  ]),
  def("vwap", "volume", [], { intraday_only: true, needs_volume: true }),
  def(
    "stoch",
    "momentum",
    [{ name: "n", kind: "int", default: 14, min: 2, max: 1000 }],
    { cluster: "oscillator" },
  ),
  def(
    "keltner",
    "volatility",
    [{ name: "n", kind: "int", default: 20, min: 2, max: 500 }],
    { cluster: "volatility_band" },
  ),
  ...["relvol_tod", "pv_flow", "breakout"].map((id) =>
    def(
      id,
      "volume",
      [{ name: "n", kind: "int", default: 20, min: 2, max: 1000 }],
      { cluster: "volume_flow", needs_volume: true },
    ),
  ),
  def(
    "cmf",
    "volume",
    [{ name: "n", kind: "int", default: 20, min: 2, max: 500 }],
    {
      cluster: "volume_flow",
      needs_volume: true,
    },
  ),
  def("swing", "trend", [
    { name: "k", kind: "int", default: 5, min: 2, max: 50 },
  ]),
];

beforeAll(() => {
  HTMLElement.prototype.scrollIntoView = () => undefined;
  HTMLElement.prototype.hasPointerCapture = () => false;
  HTMLElement.prototype.releasePointerCapture = () => undefined;
});
afterEach(cleanup);

function Harness({
  initial = [],
  tf = "1h",
  assetClass,
  onChange,
}: {
  initial?: IndicatorSpec[];
  tf?: Timeframe;
  assetClass?: string;
  onChange?: (next: IndicatorSpec[]) => void;
}) {
  const [selection, setSelection] = useState(initial);
  return (
    <TooltipProvider>
      <IndicatorPicker
        defs={DEFS}
        selection={selection}
        tf={tf}
        assetClass={assetClass}
        onChange={(next) => {
          setSelection(next);
          onChange?.(next);
        }}
      />
    </TooltipProvider>
  );
}

const trigger = () => screen.getByRole("button", { name: /^Indicators/ });

describe("IndicatorPicker", () => {
  it("adds_with_defaults_and_removes", async () => {
    const user = userEvent.setup();
    const onChange = vi.fn();
    render(<Harness onChange={onChange} />);

    await user.click(trigger());
    // Grouped by family.
    for (const family of ["Trend", "Momentum", "Volatility", "Volume"])
      expect(screen.getByText(family)).toBeTruthy();
    await user.click(screen.getByRole("menuitem", { name: /^BBANDS/ }));
    // Fully resolved: every parameter, in registry order, floats included.
    expect(onChange).toHaveBeenLastCalledWith([
      { id: "bbands", params: { n: 20, k: 2 } },
    ]);

    await user.click(trigger());
    await user.click(screen.getByRole("menuitem", { name: /^SMA/ }));
    expect(onChange).toHaveBeenLastCalledWith([
      { id: "bbands", params: { n: 20, k: 2 } },
      { id: "sma", params: { n: 20 } },
    ]);

    await user.click(trigger());
    const items = screen.getAllByRole("menuitem");
    expect(items[0]?.getAttribute("aria-label")).toBe("Edit BBANDS (20, 2)");
    expect(items[1]?.getAttribute("aria-label")).toBe("Remove BBANDS (20, 2)");
    expect(items[0]?.parentElement).toBe(items[1]?.parentElement);
    await user.click(
      screen.getByRole("menuitem", { name: "Remove BBANDS (20, 2)" }),
    );
    expect(onChange).toHaveBeenLastCalledWith([
      { id: "sma", params: { n: 20 } },
    ]);
  });

  it("filters the catalog by name or category and keeps chart actions available", async () => {
    const user = userEvent.setup();
    const onChange = vi.fn();
    render(
      <Harness
        initial={[{ id: "sma", params: { n: 20 } }]}
        onChange={onChange}
      />,
    );
    await user.click(trigger());
    const search = screen.getByRole("searchbox", { name: "Search indicators" });
    expect(document.activeElement).toBe(search);
    await user.type(search, "momentum ma");
    expect(screen.getByRole("menuitem", { name: /^MACD/ })).toBeTruthy();
    expect(screen.queryByRole("menuitem", { name: /^STOCH/ })).toBeNull();
    expect(
      screen.getByRole("menuitem", { name: "Edit SMA (20)" }),
    ).toBeTruthy();

    await user.type(search, "xyz");
    expect(screen.getByRole("status").textContent).toMatch(
      /no indicators match/i,
    );
    await user.clear(search);
    await user.type(search, "macd");
    await user.keyboard("{ArrowDown}{Enter}");
    expect(onChange).toHaveBeenLastCalledWith([
      { id: "sma", params: { n: 20 } },
      { id: "macd", params: { fast: 12, slow: 26, signal: 9 } },
    ]);
    await user.click(trigger());
    expect(screen.getByRole<HTMLInputElement>("searchbox").value).toBe("");
  });

  it("picker_lists_new_indicators_by_family", async () => {
    const user = userEvent.setup();
    render(<Harness />);
    await user.click(trigger());
    const item = (name: RegExp) => screen.getByRole("menuitem", { name });
    // Each sits under its family, and the help text names its cluster.
    const group = (title: string): HTMLElement => {
      const el = screen.getByText(title).closest<HTMLElement>("[role=group]");
      if (el === null) throw new Error(`no group for ${title}`);
      return el;
    };
    expect(
      within(group("Momentum")).getByRole("menuitem", { name: /^STOCH/ }),
    ).toBeTruthy();
    expect(
      within(group("Volatility")).getByRole("menuitem", { name: /^KELTNER/ }),
    ).toBeTruthy();
    expect(
      within(group("Volume")).getByRole("menuitem", { name: /^CMF/ }),
    ).toBeTruthy();
    expect(item(/^STOCH/).textContent).toContain("Oscillator");
    expect(item(/^KELTNER/).textContent).toContain("Volatility band");
    expect(item(/^CMF/).textContent).toContain("Volume flow");
    expect(item(/^SMA/).textContent).toContain("Trend following");
  });

  it("picker_lists_the_three_new_indicators_with_cluster", async () => {
    const user = userEvent.setup();
    render(<Harness />);
    await user.click(trigger());
    const volume = screen
      .getByText("Volume")
      .closest<HTMLElement>("[role=group]");
    if (volume === null) throw new Error("no Volume group");
    for (const id of ["RELVOL_TOD", "PV_FLOW", "BREAKOUT"]) {
      const entry = within(volume).getByRole("menuitem", {
        name: new RegExp(`^${id}`),
      });
      expect(entry.textContent).toContain("Volume flow");
    }
  });

  it("picker lists swing with cluster", async () => {
    const user = userEvent.setup();
    const onChange = vi.fn();
    render(<Harness onChange={onChange} />);
    await user.click(trigger());
    const trend = screen
      .getByText("Trend")
      .closest<HTMLElement>("[role=group]");
    if (trend === null) throw new Error("no Trend group");
    const entry = within(trend).getByRole("menuitem", { name: /^SWING/ });
    expect(entry.textContent).toContain("Trend following");
    expect(entry.getAttribute("aria-disabled")).toBeNull();
    await user.click(entry);
    expect(onChange).toHaveBeenCalledWith([{ id: "swing", params: { k: 5 } }]);
  });

  it("edits parameters in a dialog and writes the resolved params", async () => {
    const user = userEvent.setup();
    const onChange = vi.fn();
    render(
      <Harness
        initial={[{ id: "sma", params: { n: 20 } }]}
        onChange={onChange}
      />,
    );
    await user.click(trigger());
    await user.click(screen.getByRole("menuitem", { name: "Edit SMA (20)" }));
    const dialog = await screen.findByRole("dialog");
    const n = within(dialog).getByLabelText("n");
    await user.clear(n);
    await user.type(n, "1");
    expect(within(dialog).getByText(/between 2 and 500/i)).toBeTruthy();
    expect(
      within(dialog)
        .getByRole("button", { name: "Apply" })
        .hasAttribute("disabled"),
    ).toBe(true);
    await user.clear(n);
    await user.type(n, "50");
    await user.click(within(dialog).getByRole("button", { name: "Apply" }));
    expect(onChange).toHaveBeenLastCalledWith([
      { id: "sma", params: { n: 50 } },
    ]);
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
    expect(document.activeElement).toBe(trigger());
  });

  it("rejects_macd_fast_not_below_slow", async () => {
    const user = userEvent.setup();
    const onChange = vi.fn();
    render(
      <Harness
        initial={[{ id: "macd", params: { fast: 12, slow: 26, signal: 9 } }]}
        onChange={onChange}
      />,
    );
    await user.click(trigger());
    await user.click(
      screen.getByRole("menuitem", { name: "Edit MACD (12, 26, 9)" }),
    );
    const dialog = await screen.findByRole("dialog");
    const fast = within(dialog).getByLabelText("fast");
    await user.clear(fast);
    await user.type(fast, "30");
    expect(within(dialog).getByText(/fast must be below slow/i)).toBeTruthy();
    expect(fast.getAttribute("aria-invalid")).toBe("true");
    const apply = within(dialog).getByRole("button", { name: "Apply" });
    expect(apply.hasAttribute("disabled")).toBe(true);
    expect(onChange).not.toHaveBeenCalled();
  });

  it("rejects an edit that duplicates another instance", async () => {
    const user = userEvent.setup();
    render(
      <Harness
        initial={[
          { id: "sma", params: { n: 20 } },
          { id: "sma", params: { n: 50 } },
        ]}
      />,
    );
    await user.click(trigger());
    await user.click(screen.getByRole("menuitem", { name: "Edit SMA (50)" }));
    const dialog = await screen.findByRole("dialog");
    const n = within(dialog).getByLabelText("n");
    await user.clear(n);
    await user.type(n, "20");
    expect(within(dialog).getByText(/already on the chart/i)).toBeTruthy();
  });

  it("disables_add_at_eight_and_explains_why", async () => {
    const user = userEvent.setup();
    const onChange = vi.fn();
    const eight = Array.from({ length: 8 }, (_, i) => ({
      id: "sma",
      params: { n: 10 + i },
    }));
    render(<Harness initial={eight} onChange={onChange} />);
    await user.click(trigger());
    const item = screen.getByRole("menuitem", { name: /^MACD/ });
    expect(item.getAttribute("aria-disabled")).toBe("true");
    expect(within(item).getByText(/up to 8 indicators/i)).toBeTruthy();
    await user.click(item);
    expect(onChange).not.toHaveBeenCalled();
  });

  it("explains a duplicate id and params", async () => {
    const user = userEvent.setup();
    const onChange = vi.fn();
    render(
      <Harness
        initial={[{ id: "sma", params: { n: 20 } }]}
        onChange={onChange}
      />,
    );
    await user.click(trigger());
    const item = screen.getByRole("menuitem", { name: /^SMA/ });
    expect(item.getAttribute("aria-disabled")).toBe("true");
    expect(within(item).getByText(/already on the chart/i)).toBeTruthy();
    await user.click(item);
    expect(onChange).not.toHaveBeenCalled();
  });

  it("disables_vwap_above_4h_with_reason", async () => {
    const user = userEvent.setup();
    const onChange = vi.fn();
    render(<Harness tf="1D" onChange={onChange} />);
    await user.click(trigger());
    const item = screen.getByRole("menuitem", { name: /^VWAP/ });
    expect(item.getAttribute("aria-disabled")).toBe("true");
    expect(within(item).getByText(/intraday timeframes only/i)).toBeTruthy();
    await user.click(item);
    expect(onChange).not.toHaveBeenCalled();
  });

  it("disables_relvol_tod_on_crypto_1m_with_reason", async () => {
    const user = userEvent.setup();
    const onChange = vi.fn();
    render(<Harness tf="1m" assetClass="crypto" onChange={onChange} />);
    await user.click(trigger());
    const item = screen.getByRole("menuitem", { name: /^RELVOL_TOD/ });
    expect(item.getAttribute("aria-disabled")).toBe("true");
    expect(
      within(item).getByText(
        /needs a timeframe of 5m or higher on 24\/7 markets/i,
      ),
    ).toBeTruthy();
    await user.click(item);
    expect(onChange).not.toHaveBeenCalled();
  });

  it.each([
    ["5m", "crypto"],
    ["1m", "equity"],
  ] as const)("offers_relvol_tod_on_%s_%s", async (tf, assetClass) => {
    const user = userEvent.setup();
    render(<Harness tf={tf} assetClass={assetClass} />);
    await user.click(trigger());
    const item = screen.getByRole("menuitem", { name: /^RELVOL_TOD/ });
    expect(item.getAttribute("aria-disabled")).toBeNull();
  });

  it("is_keyboard_operable", async () => {
    const user = userEvent.setup();
    const onChange = vi.fn();
    render(<Harness onChange={onChange} />);
    trigger().focus();
    await user.keyboard("{Enter}");
    await screen.findByRole("menu");
    // Opening by key focuses search. ArrowDown enters the catalog at SMA.
    expect(document.activeElement).toBe(screen.getByRole("searchbox"));
    await user.keyboard("{ArrowDown}{ArrowDown}{ArrowDown}");
    expect(document.activeElement?.textContent).toMatch(/^MACD/);
    await user.keyboard("{Enter}");
    expect(onChange).toHaveBeenCalledWith([
      { id: "macd", params: { fast: 12, slow: 26, signal: 9 } },
    ]);
    await waitFor(() => {
      expect(document.activeElement).toBe(trigger());
    });
  });
});
