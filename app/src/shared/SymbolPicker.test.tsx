// @vitest-environment jsdom
import { act, cleanup, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {
  afterEach,
  beforeAll,
  beforeEach,
  describe,
  expect,
  it,
  vi,
} from "vitest";

import { useEngineStatus } from "../state/engineStatus";
import { newClient, renderWith, stubLayout } from "../screens/Data/testing";
import { SymbolPicker } from "./SymbolPicker";
import { type SymbolHit, ensureInstrument } from "./symbols";

const apiCall = vi.hoisted(() =>
  vi.fn<(method: string, path: string, opts?: unknown) => Promise<unknown>>(),
);
vi.mock("../engine/client", () => ({ api: apiCall }));

function hit(symbol: string, extra: Partial<SymbolHit> = {}): SymbolHit {
  return {
    provider: "binance",
    provider_symbol: symbol,
    symbol,
    name: null,
    asset_class: "crypto",
    instrument_id: null,
    ...extra,
  } as SymbolHit;
}

const HITS = Array.from({ length: 60 }, (_, i) =>
  hit(`SYM${String(i)}`, i === 1 ? { instrument_id: 7 } : {}),
);

beforeAll(stubLayout);

beforeEach(() => {
  apiCall.mockReset();
  apiCall.mockImplementation((method, path) => {
    if (method === "get" && path === "/instruments/search")
      return Promise.resolve(HITS);
    if (method === "post" && path === "/instruments")
      return Promise.resolve({ id: 42 });
    return Promise.reject(new Error(`unexpected ${method} ${path}`));
  });
  useEngineStatus.getState().reset();
  act(() => {
    useEngineStatus.getState().applyShellState({ kind: "ready", port: 7 });
  });
});

afterEach(() => {
  cleanup();
});

describe("SymbolPicker", () => {
  it("debounces, virtualises, moves with the arrows and skips taken hits", async () => {
    const user = userEvent.setup();
    const onPick = vi.fn();
    renderWith(
      newClient(),
      <SymbolPicker
        listHeight={200}
        prompt="Type to search."
        empty={(q) => <p>{`Nothing for ${q}`}</p>}
        taken={(h) => h.instrument_id === 7}
        onPick={onPick}
      />,
    );
    expect(screen.getByText("Type to search.")).toBeTruthy();
    const box = screen.getByRole("combobox", { name: "Search symbols" });
    await user.type(box, "sym");
    const list = await screen.findByRole("listbox", {
      name: "Matching symbols",
    });
    // One search for the settled word, not one per key.
    await waitFor(() => {
      expect(apiCall).toHaveBeenCalledTimes(1);
    });
    expect(apiCall.mock.calls[0]?.[2]).toMatchObject({
      query: { q: "sym", limit: 100 },
    });
    const options = list.querySelectorAll('[role="option"]');
    expect(options.length).toBeGreaterThan(0);
    expect(options.length).toBeLessThan(HITS.length);
    expect(options[0]?.getAttribute("aria-setsize")).toBe("60");

    await user.keyboard("{ArrowDown}");
    expect(box.getAttribute("aria-activedescendant")).toBe(options[1]?.id);
    expect(options[1]?.getAttribute("aria-label")).toBe(
      "SYM1, already in this list",
    );
    await user.keyboard("{Enter}");
    expect(onPick).not.toHaveBeenCalled();
    await user.keyboard("{ArrowDown}{Enter}");
    expect(onPick).toHaveBeenCalledWith(HITS[2]);
  });

  it("an unknown symbol joins the library first", async () => {
    expect(await ensureInstrument(hit("NEW"))).toBe(42);
    expect(apiCall).toHaveBeenCalledWith("post", "/instruments", {
      body: { provider: "binance", provider_symbol: "NEW" },
    });
    apiCall.mockClear();
    expect(await ensureInstrument(hit("OLD", { instrument_id: 3 }))).toBe(3);
    expect(apiCall).not.toHaveBeenCalled();
  });
});
