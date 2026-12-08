// @vitest-environment jsdom
import { act, renderHook } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";

import {
  INDICATOR_IDS,
  LAYOUT_KEY,
  MAX_INDICATORS,
  specKey,
  useAssetLayout,
  useLayoutStore,
} from "./layout";
import { PATTERN_KINDS } from "./patternLines";

beforeEach(() => {
  localStorage.clear();
  useLayoutStore.setState({ byInstrument: {} });
  localStorage.clear();
});

describe("asset layout", () => {
  it("layout persists per instrument and clamps", async () => {
    const one = renderHook(() => useAssetLayout(1));
    const two = renderHook(() => useAssetLayout(2));

    // Defaults: drawer open, 360 px, volume 0.22.
    expect(one.result.current).toMatchObject({
      drawerOpen: true,
      drawerWidth: 360,
      volumeRatio: 0.22,
      forecastOn: [],
      forecastPick: [],
    });

    act(() => {
      one.result.current.set({ drawerOpen: false, drawerWidth: 400 });
    });
    expect(one.result.current).toMatchObject({
      drawerOpen: false,
      drawerWidth: 400,
      volumeRatio: 0.22,
    });
    // Another instrument is untouched.
    expect(two.result.current).toMatchObject({
      drawerOpen: true,
      drawerWidth: 360,
    });

    // Clamps: drawer 280-520 px, volume 0.12-0.4.
    act(() => {
      one.result.current.set({ drawerWidth: 9999, volumeRatio: 0.9 });
    });
    expect(one.result.current.drawerWidth).toBe(520);
    expect(one.result.current.volumeRatio).toBe(0.4);
    act(() => {
      one.result.current.set({ drawerWidth: 10, volumeRatio: 0 });
    });
    expect(one.result.current.drawerWidth).toBe(280);
    expect(one.result.current.volumeRatio).toBe(0.12);

    // Stored under the versioned key: layout numbers and booleans by instrument id, only.
    const raw = localStorage.getItem(LAYOUT_KEY);
    expect(raw).not.toBeNull();
    const stored = JSON.parse(raw ?? "{}") as {
      state: { byInstrument: Record<string, unknown> };
    };
    expect(Object.keys(stored.state)).toEqual(["byInstrument"]);
    expect(stored.state.byInstrument["1"]).toEqual({
      drawerOpen: false,
      drawerWidth: 280,
      volumeRatio: 0.12,
      indicators: [],
      structure: [],
      patterns: [],
      patternKinds: null,
      compare: [],
      forecastOn: [],
      forecastPick: [],
    });

    // A reload reads it back.
    useLayoutStore.setState({ byInstrument: {} });
    localStorage.setItem(LAYOUT_KEY, raw ?? "");
    await act(async () => {
      await useLayoutStore.persist.rehydrate();
    });
    expect(one.result.current).toMatchObject({
      drawerOpen: false,
      drawerWidth: 280,
      volumeRatio: 0.12,
    });
  });

  it("stored values that are not valid layouts are ignored or clamped", async () => {
    localStorage.setItem(
      LAYOUT_KEY,
      JSON.stringify({
        version: 1,
        state: {
          byInstrument: {
            "1": { drawerOpen: "yes", drawerWidth: 99999, volumeRatio: "x" },
            "2": "nonsense",
          },
        },
      }),
    );
    await act(async () => {
      await useLayoutStore.persist.rehydrate();
    });
    const one = renderHook(() => useAssetLayout(1));
    const two = renderHook(() => useAssetLayout(2));
    expect(one.result.current).toMatchObject({
      drawerOpen: true,
      drawerWidth: 520,
      volumeRatio: 0.22,
    });
    expect(two.result.current).toMatchObject({
      drawerOpen: true,
      drawerWidth: 360,
    });
  });

  it("without an instrument it shows the defaults and stores nothing", () => {
    const none = renderHook(() => useAssetLayout(undefined));
    act(() => {
      none.result.current.set({ drawerWidth: 500 });
    });
    expect(none.result.current.drawerWidth).toBe(360);
    expect(localStorage.getItem(LAYOUT_KEY)).toBeNull();
  });
});

async function loadStored(byInstrument: Record<string, unknown>) {
  localStorage.setItem(
    LAYOUT_KEY,
    JSON.stringify({ version: 1, state: { byInstrument } }),
  );
  await act(async () => {
    await useLayoutStore.persist.rehydrate();
  });
}

describe("saved indicators", () => {
  it("sanitize_drops_unknown_ids_nan_params_and_duplicates", async () => {
    await loadStored({
      "1": {
        indicators: [
          { id: "sma", params: { n: 50 } },
          { id: "sma", params: { n: 50 } },
          { id: "nope", params: {} },
          { id: "ema", params: { n: null } },
          { id: "rsi", params: { n: "14" } },
          { id: "macd", params: { slow: 26, fast: 12, signal: 9 } },
          { id: "macd", params: { signal: 9, fast: 12, slow: 26 } },
          { id: "obv", params: [] },
          { id: 5, params: {} },
          "sma",
          null,
        ],
      },
    });
    const { result } = renderHook(() => useAssetLayout(1));
    expect(result.current.indicators.map(specKey)).toEqual([
      "sma(n=50)",
      "macd(fast=12,signal=9,slow=26)",
    ]);
    expect(INDICATOR_IDS).toHaveLength(26);
  });

  it("saved_layout_accepts_new_ids_and_rejects_unknown", async () => {
    await loadStored({
      "1": {
        indicators: [
          { id: "adx", params: { n: 14 } },
          { id: "ichimoku", params: { tenkan: 9, kijun: 26, senkou_b: 52 } },
          { id: "cmf", params: { n: 20 } },
          { id: "kelter", params: { n: 20 } },
          { id: "zigzag", params: {} },
        ],
      },
    });
    const { result } = renderHook(() => useAssetLayout(1));
    expect(result.current.indicators.map((i) => i.id)).toEqual([
      "adx",
      "ichimoku",
      "cmf",
    ]);
  });

  it("saved_selection_with_new_ids_validates", async () => {
    await loadStored({
      "1": {
        indicators: [
          { id: "relvol_tod", params: { n: 20 } },
          { id: "pv_flow", params: { n: 20 } },
          { id: "breakout", params: { n: 20, rv: 20 } },
        ],
      },
    });
    const { result } = renderHook(() => useAssetLayout(1));
    expect(result.current.indicators.map((i) => i.id)).toEqual([
      "relvol_tod",
      "pv_flow",
      "breakout",
    ]);
  });

  it("sanitize_caps_at_eight", async () => {
    const indicators = Array.from({ length: 12 }, (_, i) => ({
      id: "sma",
      params: { n: i + 2 },
    }));
    await loadStored({ "1": { indicators } });
    const { result } = renderHook(() => useAssetLayout(1));
    expect(MAX_INDICATORS).toBe(8);
    expect(result.current.indicators).toHaveLength(8);
    expect(result.current.indicators[7]?.params.n).toBe(9);
  });

  it("sanitize_defaults_when_field_missing_or_wrong_type", async () => {
    await loadStored({
      "1": { drawerWidth: 400 },
      "2": { indicators: "sma" },
      "3": { indicators: { id: "sma", params: {} } },
    });
    for (const id of [1, 2, 3]) {
      const { result } = renderHook(() => useAssetLayout(id));
      expect(result.current.indicators).toEqual([]);
    }
  });

  it("indicators_persist_per_instrument_and_survive_reload", async () => {
    const one = renderHook(() => useAssetLayout(1));
    const two = renderHook(() => useAssetLayout(2));
    act(() => {
      one.result.current.set({
        indicators: [
          { id: "sma", params: { n: 20 } },
          { id: "vwap", params: {} },
        ],
      });
    });
    expect(two.result.current.indicators).toEqual([]);
    const raw = localStorage.getItem(LAYOUT_KEY) ?? "";
    useLayoutStore.setState({ byInstrument: {} });
    localStorage.setItem(LAYOUT_KEY, raw);
    await act(async () => {
      await useLayoutStore.persist.rehydrate();
    });
    expect(one.result.current.indicators.map(specKey)).toEqual([
      "sma(n=20)",
      "vwap()",
    ]);
    expect(two.result.current.indicators).toEqual([]);
  });
});

describe("structure toggle", () => {
  it("structure_is_off_by_default_and_saved_per_dataset", () => {
    const one = renderHook(() => useAssetLayout(1));
    expect(one.result.current.structure).toEqual([]);
    act(() => {
      one.result.current.set({ structure: ["1h:binance"] });
    });
    expect(one.result.current.structure).toEqual(["1h:binance"]);
    // Only dataset keys of this instrument's layout; another instrument is untouched.
    const two = renderHook(() => useAssetLayout(2));
    expect(two.result.current.structure).toEqual([]);
  });

  it("structure_sanitize_keeps_unique_strings_only", async () => {
    await loadStored({
      "1": { structure: ["1h:binance", "1h:binance", 5, null, "1D:alpaca"] },
      "2": { structure: "1h:binance" },
    });
    const one = renderHook(() => useAssetLayout(1));
    expect(one.result.current.structure).toEqual(["1h:binance", "1D:alpaca"]);
    const two = renderHook(() => useAssetLayout(2));
    expect(two.result.current.structure).toEqual([]);
  });
});

describe("patterns toggle", () => {
  it("patterns_are_off_by_default_and_saved_per_dataset", () => {
    const one = renderHook(() => useAssetLayout(1));
    expect(one.result.current.patterns).toEqual([]);
    act(() => {
      one.result.current.set({ patterns: ["1h:binance"] });
    });
    expect(one.result.current.patterns).toEqual(["1h:binance"]);
    // Independent of the Structure toggle, and of another instrument's layout.
    expect(one.result.current.structure).toEqual([]);
    const two = renderHook(() => useAssetLayout(2));
    expect(two.result.current.patterns).toEqual([]);
  });

  it("patterns_sanitize_keeps_unique_strings_only", async () => {
    await loadStored({
      "1": { patterns: ["1h:binance", "1h:binance", 5, null, "1D:alpaca"] },
      "2": { patterns: "1h:binance" },
    });
    const one = renderHook(() => useAssetLayout(1));
    expect(one.result.current.patterns).toEqual(["1h:binance", "1D:alpaca"]);
    const two = renderHook(() => useAssetLayout(2));
    expect(two.result.current.patterns).toEqual([]);
  });
});

describe("pattern kind switches", () => {
  it("pattern_kinds_default_to_all_and_save_per_instrument", () => {
    const one = renderHook(() => useAssetLayout(1));
    expect(one.result.current.patternKinds).toBeNull();
    act(() => {
      one.result.current.set({ patternKinds: ["flag", "double_top"] });
    });
    // Kept in the engine's order.
    expect(one.result.current.patternKinds).toEqual(["double_top", "flag"]);
    const two = renderHook(() => useAssetLayout(2));
    expect(two.result.current.patternKinds).toBeNull();
    // None is an empty list, not the default.
    act(() => {
      one.result.current.set({ patternKinds: [] });
    });
    expect(one.result.current.patternKinds).toEqual([]);
    // All of them is the default again, so a kind added later starts on.
    act(() => {
      one.result.current.set({ patternKinds: [...PATTERN_KINDS] });
    });
    expect(one.result.current.patternKinds).toBeNull();
  });

  it("a layout saved before the switches existed still loads, with every kind on", async () => {
    await loadStored({
      "1": {
        drawerOpen: false,
        drawerWidth: 300,
        volumeRatio: 0.2,
        indicators: [],
        structure: ["1h:binance"],
        patterns: ["1h:binance"],
        compare: [4],
      },
    });
    const one = renderHook(() => useAssetLayout(1));
    expect(one.result.current.patterns).toEqual(["1h:binance"]);
    expect(one.result.current.compare).toEqual([4]);
    expect(one.result.current.patternKinds).toBeNull();
  });

  it("pattern_kinds_sanitize_keeps_known_ids_once_in_order", async () => {
    await loadStored({
      "1": { patternKinds: ["pennant", "nope", 5, null, "pennant", "range"] },
      "2": { patternKinds: "flag" },
      "3": { patternKinds: ["nope", "also nope"] },
      "4": { patternKinds: [] },
      "5": { patternKinds: [...PATTERN_KINDS, "nope"] },
    });
    const kinds = (id: number) =>
      renderHook(() => useAssetLayout(id)).result.current.patternKinds;
    expect(kinds(1)).toEqual(["range", "pennant"]);
    expect(kinds(2)).toBeNull();
    expect(kinds(3)).toBeNull();
    expect(kinds(4)).toEqual([]);
    expect(kinds(5)).toBeNull();
  });
});

describe("comparison selection", () => {
  it("comparison selection persists per instrument", async () => {
    const one = renderHook(() => useAssetLayout(1));
    const two = renderHook(() => useAssetLayout(2));
    expect(one.result.current.compare).toEqual([]);
    act(() => {
      one.result.current.set({ compare: [5, 7] });
    });
    expect(one.result.current.compare).toEqual([5, 7]);
    // Another instrument keeps its own (empty) choice.
    expect(two.result.current.compare).toEqual([]);
    // Saved with the layout, and read back after a reload.
    const raw = localStorage.getItem(LAYOUT_KEY) ?? "";
    useLayoutStore.setState({ byInstrument: {} });
    localStorage.setItem(LAYOUT_KEY, raw);
    await act(async () => {
      await useLayoutStore.persist.rehydrate();
    });
    expect(one.result.current.compare).toEqual([5, 7]);
    expect(two.result.current.compare).toEqual([]);
  });

  it("compare_sanitize_keeps_unique_positive_ids_up_to_five", async () => {
    await loadStored({
      "1": { compare: [3, 3, 4, "x", -1, 0, 2.5, null, 5, 6, 7, 8] },
      "2": { compare: "3" },
    });
    const one = renderHook(() => useAssetLayout(1));
    expect(one.result.current.compare).toEqual([3, 4, 5, 6, 7]);
    const two = renderHook(() => useAssetLayout(2));
    expect(two.result.current.compare).toEqual([]);
  });
});
