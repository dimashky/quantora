import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { useUi } from "../../../state/ui";
import { useDrawerTab } from "../drawerTab";
import { LAYOUT_DEFAULTS, useLayoutStore } from "../layout";
import { type ActionEnv, type EngineAction, applyActions } from "./actions";

const env = (over: Partial<ActionEnv> = {}): ActionEnv => ({
  instrumentId: 7,
  datasetKey: "1D:binance",
  tf: "1D",
  deleteDrawing: vi.fn(() => Promise.resolve()),
  restoreDrawing: vi.fn(() => Promise.resolve()),
  ...over,
});
const layout = () =>
  useLayoutStore.getState().byInstrument[7] ?? LAYOUT_DEFAULTS;
const a = (x: EngineAction) => x;

beforeEach(() => {
  useLayoutStore.setState({ byInstrument: {} });
  useDrawerTab.getState().setTab("evidence");
});
afterEach(() => {
  useUi.getState().reset();
});

describe("applyActions", () => {
  it("adds and removes indicators, and undoes each", async () => {
    const batch = applyActions(
      [
        a({ type: "indicator_add", id: "rsi", params: { n: 14 } }),
        a({ type: "indicator_add", id: "sma", params: {} }),
        a({ type: "indicator_remove", id: "sma" }),
      ],
      env(),
    );
    expect(layout().indicators.map((i) => i.id)).toEqual(["rsi"]);
    expect(batch.applied.map((x) => x.label)).toEqual([
      "Added rsi (n=14)",
      "Added sma",
      "Removed sma",
    ]);
    await batch.revertAll();
    expect(layout().indicators).toEqual([]);
  });

  it("turns layers on for this dataset only, and off again", async () => {
    let forecastOn = false;
    const e = env({
      setForecast: (on) => {
        const previous = forecastOn;
        forecastOn = on;
        return previous;
      },
    });
    const batch = applyActions(
      [
        a({ type: "layer_set", layer: "structure", on: true }),
        a({ type: "layer_set", layer: "forecast", on: true }),
      ],
      e,
    );
    expect(layout().structure).toEqual(["1D:binance"]);
    expect(forecastOn).toBe(true);
    applyActions(
      [a({ type: "layer_set", layer: "structure", on: false })],
      env(),
    );
    expect(layout().structure).toEqual([]);
    await batch.revertAll();
    expect(forecastOn).toBe(false);
  });

  it("opens a panel and the drawer, and puts both back", async () => {
    useLayoutStore.getState().update(7, { drawerOpen: false });
    const batch = applyActions(
      [a({ type: "panel_show", panel: "statistics" })],
      env(),
    );
    expect(useDrawerTab.getState().tab).toBe("statistics");
    expect(layout().drawerOpen).toBe(true);
    await batch.revertAll();
    expect(useDrawerTab.getState().tab).toBe("evidence");
    expect(layout().drawerOpen).toBe(false);
  });

  it("switches the timeframe and back", async () => {
    useUi.getState().setAssetInstrument(7);
    useUi.getState().setAssetTf("1D");
    const batch = applyActions([a({ type: "timeframe_set", tf: "1h" })], env());
    expect(useUi.getState().assetTf).toBe("1h");
    await batch.revertAll();
    expect(useUi.getState().assetTf).toBe("1D");
  });

  it("keeps drawings in step with the engine on Undo", async () => {
    const e = env();
    const batch = applyActions(
      [
        a({
          type: "draw",
          drawing: { id: "d1", shape: "hline", label: "Key level" },
        }),
        a({ type: "drawings_clear", drawing_ids: ["d2", "d3"] }),
      ],
      e,
    );
    expect(batch.applied.map((x) => x.label)).toEqual([
      "Drew hline: Key level",
      "Removed 2 drawings",
    ]);
    await batch.revertAll();
    expect(e.restoreDrawing).toHaveBeenCalledTimes(2);
    expect(e.deleteDrawing).toHaveBeenCalledWith("d1");
  });

  it("never runs a forecast: it waits for the owner", () => {
    const batch = applyActions(
      [
        a({
          type: "request_forecast",
          model_id: "baseline:last",
          tf: "1D",
          horizon: 12,
        }),
      ],
      env(),
    );
    expect(batch.applied).toEqual([]);
    expect(batch.pending.map((p) => p.label)).toEqual([
      "Run the baseline:last forecast",
    ]);
  });

  it("ignores what is malformed, and a layout cannot be broken by a bad indicator", () => {
    const batch = applyActions(
      [
        a({ type: "layer_set", layer: "nope", on: true }),
        a({ type: "indicator_add" }),
        a({ type: "mystery" }),
        a({ type: "indicator_add", id: "not-an-indicator", params: {} }),
      ],
      env(),
    );
    expect(batch.pending).toEqual([]);
    expect(batch.applied).toEqual([]); // the store's whitelist refused the last one
    expect(layout().indicators).toEqual([]);
  });
});
