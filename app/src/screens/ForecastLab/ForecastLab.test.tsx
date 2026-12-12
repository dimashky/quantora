// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { Timeframe } from "../../engine/bars";
import type { components } from "../../engine/schema";
import { COPY } from "../forecastCopy";
import type { CapModel } from "../labDefaults";
import { LabForm } from "./LabForm";

afterEach(cleanup);

const KRONOS: CapModel = {
  id: "kronos-base",
  name: "Kronos-base",
  max_context: 512,
  max_horizon: 120,
  uses_volume: true,
  outputs: "sample_paths",
};

const CHRONOS: CapModel = {
  id: "chronos-bolt-small",
  name: "Chronos-Bolt small",
  max_context: 2048,
  max_horizon: 64,
  uses_volume: false,
  outputs: "quantiles",
};

const btc = {
  id: 7,
  symbol: "BTCUSDT",
  asset_class: "crypto",
} as components["schemas"]["Instrument"];

const coverage = [
  {
    instrument_id: 7,
    timeframe: "1m",
    source: "binance",
    bar_count: 10,
    is_primary: true,
  },
] as components["schemas"]["Coverage"][];

function renderForm(
  models: CapModel[] = [KRONOS],
  busy = false,
  pending: "run" | "compare" | null = null,
  coveragePending = false,
  initialTf?: Timeframe,
) {
  const onRun = vi.fn();
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <LabForm
        instruments={[btc]}
        coverage={coverage}
        models={models}
        profile="economy"
        {...(initialTf ? { initialTf } : {})}
        busy={busy}
        pending={pending}
        coveragePending={coveragePending}
        onInstrument={() => undefined}
        onPickSymbol={() => Promise.resolve(7)}
        onRun={onRun}
        onCompare={() => undefined}
      />
    </QueryClientProvider>,
  );
  return onRun;
}

describe("Lab form", () => {
  it("names the run button as running while a forecast is in flight", () => {
    renderForm([KRONOS], true);
    const button = screen.getByRole("button", { name: COPY.runningForecast });
    expect(button.getAttribute("aria-busy")).toBe("true");
    expect(button.hasAttribute("disabled")).toBe(true);
  });

  it("names compare while a walk is in flight", () => {
    renderForm([KRONOS], true, "compare");
    const button = screen.getByRole("button", { name: COPY.comparing });
    expect(button.getAttribute("aria-busy")).toBe("true");
    expect(button.hasAttribute("disabled")).toBe(true);
  });

  it("says stored bars are loading", () => {
    renderForm([KRONOS], false, null, true);
    expect(screen.getAllByText(COPY.loadingCoverage).length).toBeGreaterThan(0);
    expect(screen.getByRole("status").textContent).toContain(
      COPY.loadingCoverage,
    );
  });

  it("starts from the timeframe default and the profile sample count", async () => {
    const user = userEvent.setup();
    renderForm();
    await user.selectOptions(screen.getByLabelText(COPY.timeframe), "1m");
    expect(screen.getByLabelText(COPY.context)).toHaveProperty("value", "256");
    expect(screen.getByLabelText(COPY.horizon)).toHaveProperty("value", "12");
    expect(screen.getByLabelText(COPY.samples)).toHaveProperty("value", "10");
    expect(screen.getByText(/12 minutes/)).toBeTruthy();
  });

  it("caps the horizon at the stricter model and names it", async () => {
    const user = userEvent.setup();
    renderForm([KRONOS, CHRONOS]);
    await user.click(screen.getByRole("checkbox", { name: /Kronos-base/ }));
    await user.click(
      screen.getByRole("checkbox", { name: /Chronos-Bolt small/ }),
    );
    expect(screen.getByLabelText(COPY.horizon)).toHaveProperty("max", "64");
    expect(screen.getByLabelText(COPY.context)).toHaveProperty("max", "512");
    expect(
      screen.getByText(/Chronos-Bolt small sets the horizon cap at 64/),
    ).toBeTruthy();
    expect(
      screen.getByText(/Kronos-base sets the context cap at 512/),
    ).toBeTruthy();
    expect(screen.queryByLabelText(COPY.volume)).toBeNull();
    expect(screen.getByText(COPY.volumeSelection)).toBeTruthy();
  });

  it("does not run a context longer than the stored bars", async () => {
    const user = userEvent.setup();
    const onRun = renderForm();
    await user.selectOptions(screen.getByLabelText(COPY.asset), "7");
    await user.selectOptions(screen.getByLabelText(COPY.timeframe), "1m");
    await user.click(screen.getByRole("checkbox", { name: /Kronos-base/ }));
    expect(screen.getByText(/Only 10 bars are available/)).toBeTruthy();
    expect(screen.getByRole("button", { name: COPY.run })).toHaveProperty(
      "disabled",
      true,
    );
    expect(onRun).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: COPY.adjustContext }));
    await user.click(screen.getByRole("button", { name: COPY.run }));
    expect(onRun).toHaveBeenCalledWith([
      expect.objectContaining({
        context_bars: 10,
        horizon: 12,
        source: "binance",
      }),
    ]);
  });

  it("uses the selected asset timeframe’s defaults on first open", () => {
    renderForm([KRONOS], false, null, false, "1D");
    expect(screen.getByLabelText(COPY.timeframe)).toHaveProperty("value", "1D");
    expect(screen.getByLabelText(COPY.context)).toHaveProperty("value", "256");
    expect(screen.getByLabelText(COPY.horizon)).toHaveProperty("value", "20");
  });
});
