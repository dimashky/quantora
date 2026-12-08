// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { useEngineStatus } from "../../state/engineStatus";
import { COPY } from "../forecastCopy";
import { Models } from "./index";

const apiCall = vi.hoisted(() =>
  vi.fn<(method: string, path: string) => Promise<unknown>>(),
);
vi.mock("../../engine/client", () => ({ api: apiCall }));

const MODEL = {
  id: "chronos-bolt-small",
  name: "Chronos-Bolt small",
  family: "chronos",
  variant: "bolt-small",
  licence: "Apache-2.0",
  revision: "772f3d25d38aec6d914c8949dab4462e2d46f5d8",
  state: "ready",
  installed: true,
  environment_ready: true,
  missing: [],
  bytes: 1,
  outputs: "quantiles",
  channels: ["close"],
  uses_volume: false,
  max_context: 2048,
  max_horizon: 64,
  backend: "cpu",
  backend_requested: "cpu",
  pending_runs: 0,
  last_used_at: 1,
  last_peak_mb: 648,
  last_load_ms: 800,
  idle_unload_s: 0,
  error: null,
  install_task_id: null,
};

afterEach(() => {
  cleanup();
  useEngineStatus.getState().reset();
});

describe("Models screen", () => {
  it("shows the loaded backend and an uncalibrated walk", async () => {
    useEngineStatus.getState().applyShellState({ kind: "ready", port: 7 });
    apiCall.mockImplementation((_method, path) => {
      if (path === "/models") {
        return Promise.resolve({
          models: [MODEL],
          pool: { slots: 1, resident: 1, used_mb: 648, budget_mb: 3072 },
        });
      }
      if (path === "/evaluations") {
        return Promise.resolve([
          {
            id: "walk-1",
            created_at: 1,
            status: "completed",
            origin_index: 3,
            small_sample: true,
            config: { model_id: "chronos-bolt-small" },
            metrics: {
              mae: 1.5,
              rmse: 2,
              interval_low: 0.1,
              interval_high: 0.9,
            },
            forecast_ids: [],
          },
        ]);
      }
      return Promise.reject(new Error(path));
    });
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    render(
      <QueryClientProvider client={client}>
        <Models />
      </QueryClientProvider>,
    );
    expect(await screen.findByText(/Backend: CPU/)).toBeTruthy();
    expect(screen.getByText(/Ready/)).toBeTruthy();
    expect(screen.getByText(COPY.uncalibrated)).toBeTruthy();
    expect(screen.getByText(/Fewer than 20 origins/)).toBeTruthy();
    expect(screen.getByText(/0.1 and 0.9/)).toBeTruthy();
  });
});
