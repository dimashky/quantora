// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { useEngineStatus } from "../../state/engineStatus";
import { useSystem } from "../../state/system";
import { COPY } from "./copy";
import { Research } from "./index";

const apiCall = vi.hoisted(() =>
  vi.fn<(method: string, path: string, opts?: unknown) => Promise<unknown>>(),
);
vi.mock("../../engine/client", () => ({ api: apiCall }));

const REPORT = {
  version: "1",
  mode: "ai",
  banner: "",
  as_of_ms: 1,
  skipped: ["Kronos-base was not run: it is not installed."],
  concerns: [
    {
      code: "forecast_uncalibrated",
      severity: "info",
      text: "A model's output is not calibrated.",
      evidence_ids: [],
    },
  ],
  sections: [
    {
      key: "executive_summary",
      title: "Executive summary",
      note: "",
      claims: [
        { text: "The close rose.", kind: "fact", evidence_ids: ["E1"] },
        {
          text: "Momentum looks firm.",
          kind: "interpretation",
          evidence_ids: ["E2"],
        },
      ],
    },
    {
      key: "fundamentals",
      title: "Fundamental analysis",
      note: "Not available until a later phase.",
      claims: [],
    },
  ],
};

const EVIDENCE = [
  {
    id: "E1",
    kind: "observed",
    tool: "price_summary",
    as_of_ms: 1_700_000_000_000,
    dataset: {
      instrument_id: 1,
      tf: "1D",
      source: "binance",
      symbol: "BTCUSDT",
    },
    quality_flags: ["gap:2"],
    summary: { last_close: 100 },
  },
  {
    id: "E2",
    kind: "calculated",
    tool: "indicators",
    as_of_ms: 1_700_000_000_000,
    dataset: { instrument_id: 1, tf: "1D", source: "binance" },
    quality_flags: [],
    summary: {},
  },
];

interface Scenario {
  status?: "running" | "completed";
  start?: () => Promise<unknown>;
  taskMissing?: boolean;
  report?: unknown;
  awaiting?: boolean;
  blockedBy?: string | null;
  asked?: unknown[];
  confirmed?: string[];
}

function engine(s: Scenario) {
  apiCall.mockImplementation((method, path, opts) => {
    if (path === "/llm/status") {
      return Promise.resolve({
        backend: "api_key",
        blocked_by: s.blockedBy ?? null,
        can_send: s.blockedBy == null,
        credential_present: s.blockedBy == null,
        prices_as_of: "2026-12-09",
        tiers: [],
      });
    }
    if (path === "/research/sessions") {
      const q = (opts as { query?: { q?: string } }).query?.q;
      return Promise.resolve(
        q ? [] : [{ id: "s1", title: "BTC trend", created: 1, updated: 2 }],
      );
    }
    if (path === "/research/sessions/{session_id}") {
      return Promise.resolve({
        session: { id: "s1", title: "BTC trend", created: 1, updated: 2 },
        messages: [
          {
            role: "user",
            content: "Is BTCUSDT trending?",
            run_id: "r1",
            ts: 1,
          },
          { role: "assistant", content: "Done", run_id: "r1", ts: 2 },
        ],
      });
    }
    if (path === "/research/runs/{run_id}") {
      return Promise.resolve({
        run: { id: "r1", status: s.status ?? "completed", cost_usd_micros: 0 },
        evidence: EVIDENCE,
        report: s.report ?? null,
        rendered_md: "# md",
        validator: null,
        task_id: s.status === "running" && !s.taskMissing ? "t1" : null,
      });
    }
    if (path === "/tasks/{task_id}") {
      return Promise.resolve({
        id: "t1",
        progress: 0.5,
        notes: [],
        state: s.awaiting === true ? "awaiting_confirmation" : "running",
        result: {
          kind: "research_confirm",
          payload_preview: [{ role: "user", content: "Is BTCUSDT trending?" }],
          est_cost_usd_micros: 1234,
          est_peak_mb: 0,
          steps: ["price_summary"],
          skipped: ["Kronos-base was not run: it is not installed."],
        },
      });
    }
    if (method === "post" && path === "/research") {
      s.asked?.push(opts);
      return (
        s.start?.() ??
        Promise.resolve({ task_id: "t1", run_id: "r1", session_id: "s1" })
      );
    }
    if (method === "post" && path === "/research/runs/{run_id}/confirm") {
      s.confirmed?.push("r1");
      return Promise.resolve(undefined);
    }
    return Promise.reject(new Error(path));
  });
}

function mount() {
  useEngineStatus.getState().applyShellState({ kind: "ready", port: 7 });
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <Research />
    </QueryClientProvider>,
  );
}

afterEach(() => {
  cleanup();
  useEngineStatus.getState().reset();
  useSystem.getState().reset();
  apiCall.mockReset();
});

describe("Research screen", () => {
  it("keeps the selected conversation accessible after clearing a search", async () => {
    engine({});
    mount();
    const history = within(
      screen.getByRole("complementary", { name: COPY.history }),
    );
    const saved = await history.findByRole("button", { name: "BTC trend" });
    expect(saved.querySelector("time")?.dateTime).toBe(
      "1970-01-01T00:00:00.002Z",
    );
    fireEvent.click(saved);

    const search = history.getByRole("searchbox", { name: COPY.searchHistory });
    fireEvent.change(search, { target: { value: "unmatched" } });
    expect(await history.findByText("No matching conversations")).toBeTruthy();
    expect(history.queryByRole("button", { name: "BTC trend" })).toBeNull();

    fireEvent.click(history.getByRole("button", { name: "Clear search" }));
    expect(document.activeElement).toBe(search);
    expect(
      (await history.findByRole("button", { name: "BTC trend" })).getAttribute(
        "aria-current",
      ),
    ).toBe("true");
  });

  it("says why AI is off and still lets a question be asked", async () => {
    const asked: unknown[] = [];
    engine({ blockedBy: "llm.needs_hybrid", asked });
    mount();
    expect(
      await screen.findByText(COPY.blocked["llm.needs_hybrid"] ?? ""),
    ).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Research question"), {
      target: { value: "Overview of BTCUSDT" },
    });
    fireEvent.click(screen.getByRole("button", { name: COPY.ask }));
    await vi.waitFor(() => {
      expect(asked).toHaveLength(1);
    });
    expect(asked[0]).toMatchObject({
      body: { question: "Overview of BTCUSDT", session_id: null },
    });
  });

  it("sends with Enter, keeps a newline for Shift+Enter, and shows the question at once", async () => {
    const asked: unknown[] = [];
    engine({ asked });
    mount();
    const box = await screen.findByLabelText("Research question");
    fireEvent.change(box, { target: { value: "Overview of BTCUSDT" } });
    fireEvent.keyDown(box, { key: "Enter", shiftKey: true });
    expect(asked).toHaveLength(0);
    fireEvent.keyDown(box, { key: "Enter" });
    await vi.waitFor(() => {
      expect(asked).toHaveLength(1);
    });
    expect((box as HTMLTextAreaElement).value).toBe("");
  });

  it("fills the box from an example question", async () => {
    engine({});
    mount();
    fireEvent.click(
      await screen.findByRole("button", { name: COPY.examples[0] }),
    );
    expect(
      screen.getByLabelText<HTMLTextAreaElement>("Research question").value,
    ).toBe(COPY.examples[0]);
  });

  it("selects the asset placeholder and keeps the template from being submitted", async () => {
    const asked: unknown[] = [];
    engine({ asked });
    mount();
    fireEvent.click(
      await screen.findByRole("button", { name: COPY.examples[0] }),
    );
    const input = screen.getByRole<HTMLTextAreaElement>("textbox", {
      name: "Research question",
    });
    expect(input.value.slice(input.selectionStart, input.selectionEnd)).toBe(
      "[symbol]",
    );
    fireEvent.keyDown(input, { key: "Enter" });
    expect(asked).toHaveLength(0);
  });

  it("retries the original question and keeps text typed while the request was pending", async () => {
    const asked: unknown[] = [];
    let fail: (error: Error) => void = () => undefined;
    const first = new Promise((_, reject) => {
      fail = reject;
    });
    engine({
      asked,
      start: () =>
        asked.length === 1
          ? first
          : Promise.resolve({ task_id: "t1", run_id: "r1", session_id: "s1" }),
    });
    mount();
    const input = screen.getByRole<HTMLTextAreaElement>("textbox", {
      name: "Research question",
    });
    fireEvent.change(input, { target: { value: "First question" } });
    fireEvent.keyDown(input, { key: "Enter" });
    const history = within(
      screen.getByRole("complementary", { name: COPY.history }),
    );
    const newConversation = history.getByRole<HTMLButtonElement>("button", {
      name: COPY.newSession,
    });
    expect(newConversation.disabled).toBe(true);
    fireEvent.change(input, { target: { value: "Next draft" } });
    fail(new Error("The engine could not start research."));
    fireEvent.click(await screen.findByRole("button", { name: /try again/i }));
    await waitFor(() => {
      expect(asked).toHaveLength(2);
    });
    expect(asked[1]).toMatchObject({ body: { question: "First question" } });
    expect(input.value).toBe("Next draft");
  });

  it("shows a stopped state when a running record has no live task", async () => {
    engine({ status: "running", taskMissing: true });
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "BTC trend" }));
    expect(await screen.findByText(/Research was interrupted/)).toBeTruthy();
    expect(
      screen.queryByRole("progressbar", { name: "Research progress" }),
    ).toBeNull();
  });

  it("uses the engine's live description while collecting evidence", async () => {
    engine({ status: "running" });
    useSystem.getState().setTaskMessage("t1", "Collecting evidence.");
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "BTC trend" }));
    expect(await screen.findByText("Collecting evidence.")).toBeTruthy();
    const meter = screen.getByRole("progressbar", {
      name: "Research progress",
    });
    await waitFor(() => {
      expect(meter.getAttribute("aria-valuenow")).toBe("50");
    });
  });

  it("shows the preview and waits for a confirmation", async () => {
    const confirmed: string[] = [];
    engine({ status: "running", awaiting: true, confirmed });
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "BTC trend" }));
    const group = await screen.findByRole("group", { name: COPY.confirmTitle });
    expect(within(group).getByText(/\$0\.0012/)).toBeTruthy();
    expect(within(group).getByText(/not installed/)).toBeTruthy();
    fireEvent.click(within(group).getByRole("button", { name: COPY.confirm }));
    await vi.waitFor(() => {
      expect(confirmed).toEqual(["r1"]);
    });
  });

  it("renders facts and interpretations apart, with evidence chips", async () => {
    engine({ report: REPORT });
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "BTC trend" }));
    const article = await screen.findByRole("article", {
      name: "Research report",
    });
    expect(within(article).getByText("Fact")).toBeTruthy();
    expect(within(article).getByText("Interpretation")).toBeTruthy();
    expect(
      within(article).getByText("Not available until a later phase."),
    ).toBeTruthy();
    expect(within(article).getByText(/Kronos-base was not run/)).toBeTruthy();
    expect(within(article).getByText(/not calibrated/)).toBeTruthy();
    fireEvent.click(
      within(article).getByRole("button", { name: "Evidence E1" }),
    );
    const panel = within(article).getByRole("complementary", {
      name: "Evidence E1",
    });
    expect(within(panel).getByText(/gap:2/)).toBeTruthy();
    expect(within(panel).getByText(/binance/)).toBeTruthy();
    expect(panel.closest("li")?.textContent).toContain("The close rose.");
    fireEvent.click(within(panel).getByRole("button", { name: COPY.close }));
    expect(document.activeElement).toBe(
      within(article).getByRole("button", { name: "Evidence E1" }),
    );
  });

  it("shows a recoverable error when clipboard access fails", async () => {
    engine({ report: REPORT });
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "BTC trend" }));
    fireEvent.click(await screen.findByRole("button", { name: COPY.exportMd }));
    expect(await screen.findByText(/Could not copy the report/)).toBeTruthy();
  });

  it("labels a local report", async () => {
    engine({
      report: {
        ...REPORT,
        mode: "local",
        banner: "Local report: no AI interpretation.",
      },
    });
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "BTC trend" }));
    expect(await screen.findByText(/Local report: no AI/)).toBeTruthy();
  });

  it("uses no advice wording in its own copy", () => {
    const text = JSON.stringify(COPY).toLowerCase();
    for (const word of ["buy", "sell", "recommend", "guarantee", "will "]) {
      expect(text).not.toContain(word);
    }
  });
});
