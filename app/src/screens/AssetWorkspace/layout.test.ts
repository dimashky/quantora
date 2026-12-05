// @vitest-environment jsdom
import { act, renderHook } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";

import { LAYOUT_KEY, useAssetLayout, useLayoutStore } from "./layout";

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
