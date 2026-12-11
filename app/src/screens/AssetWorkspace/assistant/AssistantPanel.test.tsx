// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { useEngineStatus } from "../../../state/engineStatus";
import { useUi } from "../../../state/ui";
import { useDrawerTab } from "../drawerTab";
import { LAYOUT_DEFAULTS, useLayoutStore } from "../layout";
import { AssistantPanel, type AssistantPanelProps } from "./AssistantPanel";
import { COPY } from "./copy";

type Call = [string, string, unknown?];
const apiCall = vi.hoisted(() =>
  vi.fn<(method: string, path: string, opts?: unknown) => Promise<unknown>>(),
);
vi.mock("../../../engine/client", () => ({ api: apiCall }));

const calls = () => apiCall.mock.calls as Call[];
const posted = (path: string) =>
  calls().filter(([m, p]) => m === "post" && p === path);

interface Script {
  confirm?: boolean;
  blockedBy?: string | null;
  chat: Record<string, unknown>;
  snapshot?: Record<string, unknown>;
  chatPromise?: Promise<Record<string, unknown>>;
}

function engine(s: Script) {
  apiCall.mockImplementation((method, path) => {
    if (path === "/llm/status")
      return Promise.resolve({
        backend: "api_key",
        blocked_by: s.blockedBy ?? null,
        can_send: s.blockedBy == null,
        credential_present: true,
        prices_as_of: "x",
        tiers: [],
      });
    if (path === "/drawings" && method === "get") return Promise.resolve([]);
    if (path === "/assistant/sessions")
      return Promise.resolve({
        session_id: "s1",
        awaiting_confirmation: s.confirm === true,
        payload_preview: [{ role: "system", content: "SYSTEM PROMPT" }],
      });
    if (path === "/assistant/sessions/{session_id}/chat")
      return s.chatPromise ?? Promise.resolve(s.chat);
    if (path === "/assistant/analysis/apply")
      return Promise.resolve(s.snapshot);
    if (path === "/assistant/analysis" || path === "/assistant/analysis/undo")
      return Promise.resolve(null);
    return Promise.resolve(undefined);
  });
}

const chat = (over: Record<string, unknown> = {}) => ({
  reply: "Added RSI.",
  evidence_ids: [],
  evidence: [],
  actions: [],
  rejected: [],
  llm_calls: 1,
  cost_usd_micros: 0,
  fell_back_from: null,
  ...over,
});

function mount(p: Partial<AssistantPanelProps> = {}) {
  useEngineStatus.getState().applyShellState({ kind: "ready", port: 7 });
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const props: AssistantPanelProps = {
    instrumentId: 7,
    symbol: "BTCUSDT",
    tf: "1D",
    source: "binance",
    datasetKey: "1D:binance",
    layout: LAYOUT_DEFAULTS,
    range: { from: 1, to: 2 },
    ...p,
  };
  const element = (overrides: Partial<AssistantPanelProps>) => (
    <QueryClientProvider client={client}>
      <AssistantPanel {...props} {...overrides} />
    </QueryClientProvider>
  );
  const result = render(element({}));
  return {
    setProps: (overrides: Partial<AssistantPanelProps>) => {
      result.rerender(element(overrides));
    },
  };
}

const ask = (text: string) => {
  fireEvent.change(screen.getByLabelText("Ask the assistant"), {
    target: { value: text },
  });
  fireEvent.click(screen.getByRole("button", { name: COPY.send }));
};

beforeEach(() => {
  useLayoutStore.setState({ byInstrument: {} });
  useDrawerTab.getState().setTab("assistant");
});
afterEach(() => {
  cleanup();
  useEngineStatus.getState().reset();
  useUi.getState().reset();
  apiCall.mockReset();
});

describe("AssistantPanel", () => {
  it("analyzes the visible chart, applies the draft and offers Undo", async () => {
    const snapshot = {
      revision: 1,
      can_undo: true,
      visible_through_ms: 2,
      visible_from_ms: 1,
      as_of_ms: 2,
      bias: "upward",
      reason: "Price is above a rising average.",
      setup: {
        entry: 100,
        take_profit: 110,
        invalidation: 95,
        potential_move_pct: 10,
        reward_risk_ratio: 2,
        evidence_ids: [],
      },
      no_setup_reason: null,
      indicators: [],
      drawings: [],
      evidence: [],
      notes: [],
      truncated: false,
      summary: "Test setup",
    };
    engine({
      chat: chat({ analysis: { draft_id: "draft", snapshot } }),
      snapshot,
    });
    mount();
    fireEvent.click(screen.getByRole("button", { name: "Analyze chart" }));
    expect(await screen.findByText("Entry reference")).toBeTruthy();
    expect(
      posted("/assistant/sessions/{session_id}/chat")[0]?.[2],
    ).toMatchObject({
      body: { analyze: true, view: { visible_from_ms: 1, visible_to_ms: 2 } },
    });
    expect(posted("/assistant/analysis/apply")[0]?.[2]).toMatchObject({
      body: { draft_id: "draft" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Undo analysis" }));
    await vi.waitFor(() => {
      expect(screen.queryByText("Entry reference")).toBeNull();
    });
  });
  it("discards a draft when the viewport changes during research", async () => {
    let respond: (value: Record<string, unknown>) => void = () => undefined;
    const chatPromise = new Promise<Record<string, unknown>>((resolve) => {
      respond = resolve;
    });
    engine({ chat: chat(), chatPromise });
    const { setProps } = mount();
    fireEvent.click(screen.getByRole("button", { name: "Analyze chart" }));
    await vi.waitFor(() => {
      expect(posted("/assistant/sessions/{session_id}/chat")).toHaveLength(1);
    });
    setProps({ range: { from: 12, to: 20 } });
    respond(chat({ analysis: { draft_id: "stale" } }));
    expect(
      await screen.findByText(/chart view changed during analysis/i),
    ).toBeTruthy();
    expect(posted("/assistant/analysis/apply")).toHaveLength(0);
  });

  it("applies the actions of a turn to the chart and lists them with Undo", async () => {
    engine({
      chat: chat({
        actions: [
          { type: "indicator_add", id: "rsi", params: { n: 14 } },
          { type: "layer_set", layer: "structure", on: true },
        ],
      }),
    });
    mount();
    ask("Add RSI and levels");
    expect(await screen.findByText("Added RSI.")).toBeTruthy();
    const list = screen.getByRole("list", { name: COPY.done });
    expect(within(list).getByText("Added rsi (n=14)")).toBeTruthy();
    const layout = () => useLayoutStore.getState().byInstrument[7];
    expect(layout()?.indicators.map((i) => i.id)).toEqual(["rsi"]);
    expect(layout()?.structure).toEqual(["1D:binance"]);
    // The turn sent the chart's state, not bars.
    const body = posted("/assistant/sessions/{session_id}/chat")[0]?.[2] as {
      body: { question: string; view: { instrument_id: number; tf: string } };
    };
    expect(body.body.view).toMatchObject({ instrument_id: 7, tf: "1D" });

    const [firstUndo] = within(list).getAllByRole("button", {
      name: COPY.undo,
    });
    if (!firstUndo) throw new Error("no Undo button");
    fireEvent.click(firstUndo);
    await vi.waitFor(() => {
      expect(layout()?.indicators).toEqual([]);
    });
    fireEvent.click(within(list).getByRole("button", { name: COPY.revertAll }));
    await vi.waitFor(() => {
      expect(layout()?.structure).toEqual([]);
    });
  });

  it("shows what was not done, in plain words", async () => {
    engine({
      chat: chat({
        reply: "Only some of that.",
        rejected: [
          {
            type: "draw",
            reason: "A price is far outside the range of this chart.",
          },
        ],
      }),
    });
    mount();
    ask("Draw a level at 1");
    const rejected = await screen.findByRole("list", {
      name: COPY.rejectedTitle,
    });
    expect(within(rejected).getByText(/far outside/)).toBeTruthy();
  });

  it("asks before the first send when confirmation is on, and sends nothing until then", async () => {
    engine({ confirm: true, chat: chat({ reply: "Hello." }) });
    mount();
    ask("Hi");
    const card = await screen.findByRole("group", { name: COPY.confirmTitle });
    expect(within(card).getByText(/SYSTEM PROMPT/)).toBeTruthy();
    expect(posted("/assistant/sessions/{session_id}/chat")).toHaveLength(0);
    fireEvent.click(within(card).getByRole("button", { name: COPY.confirm }));
    expect(await screen.findByText("Hello.")).toBeTruthy();
    expect(posted("/assistant/sessions/{session_id}/confirm")).toHaveLength(1);
    // The second question in the same chat needs no second confirmation.
    ask("Again");
    await vi.waitFor(() => {
      expect(posted("/assistant/sessions/{session_id}/chat")).toHaveLength(2);
    });
    expect(posted("/assistant/sessions")).toHaveLength(1);
  });

  it("never starts a forecast by itself: the owner clicks first", async () => {
    engine({
      chat: chat({
        actions: [
          {
            type: "request_forecast",
            model_id: "baseline:last",
            tf: "1D",
            horizon: 12,
          },
        ],
      }),
    });
    const started = vi.fn();
    mount({ onForecastStarted: started });
    ask("Forecast it");
    expect(await screen.findByText(COPY.forecastTitle)).toBeTruthy();
    expect(posted("/forecasts")).toHaveLength(0);
    fireEvent.click(screen.getByRole("button", { name: COPY.forecastRun }));
    await vi.waitFor(() => {
      expect(posted("/forecasts")).toHaveLength(1);
    });
    expect(posted("/forecasts")[0]?.[2]).toMatchObject({
      body: { model_id: "baseline:last", instrument_id: 7, horizon: 12 },
    });
    expect(started).toHaveBeenCalled();
    expect(await screen.findByText(COPY.forecastStarted)).toBeTruthy();
  });

  it("says why AI is off, and shows an engine error on the turn", async () => {
    engine({ blockedBy: "llm.needs_hybrid", chat: chat() });
    mount();
    expect(
      await screen.findByText(COPY.blocked["llm.needs_hybrid"] ?? ""),
    ).toBeTruthy();
    apiCall.mockImplementation((_m, path) =>
      path === "/assistant/sessions/{session_id}/chat"
        ? Promise.reject(new Error("AI needs the Hybrid network mode."))
        : path === "/assistant/sessions"
          ? Promise.resolve({
              session_id: "s1",
              awaiting_confirmation: false,
              payload_preview: [],
            })
          : Promise.resolve([]),
    );
    ask("Hi");
    expect((await screen.findByRole("alert")).textContent).toMatch(/Hybrid/);
  });

  it("offers follow-ups after an answer, and a click sends one at once", async () => {
    engine({ chat: chat({ reply: "First." }) });
    mount();
    expect(screen.queryByLabelText(COPY.quickTitle)).toBeNull();
    ask("Hi");
    expect(await screen.findByText("First.")).toBeTruthy();
    const quick = await screen.findByLabelText(COPY.quickTitle);
    fireEvent.click(within(quick).getByRole("button", { name: COPY.quick[0] }));
    await vi.waitFor(() => {
      expect(posted("/assistant/sessions/{session_id}/chat")).toHaveLength(2);
    });
    const second = posted("/assistant/sessions/{session_id}/chat")[1]?.[2] as {
      body: { question: string };
    };
    expect(second.body.question).toBe(COPY.quick[0]);
  });

  it("shows a pinned point and lets it be removed", () => {
    engine({ chat: chat() });
    useUi
      .getState()
      .setAssetPin({ ts: Date.UTC(2026, 0, 2, 3, 4), price: 101.5 });
    mount();
    expect(screen.getByText(/2026-01-02 03:04 UTC/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: COPY.pinClear }));
    expect(useUi.getState().assetPin).toBeNull();
  });

  it("needs an open asset", () => {
    engine({ chat: chat() });
    mount({ instrumentId: undefined, datasetKey: null });
    expect(screen.getByText(COPY.noAsset)).toBeTruthy();
  });
});
