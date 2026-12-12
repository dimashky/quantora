// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import type { TaskRecord } from "../../engine/queries";
import { COPY } from "../forecastCopy";
import { RunProgress } from "./RunProgress";

afterEach(cleanup);

function task(patch: Partial<TaskRecord>): TaskRecord {
  return {
    id: "t1",
    type: "forecast_run",
    state: "running",
    progress: 0.35,
    created_at: 1,
    started_at: 1,
    finished_at: null,
    error: null,
    notes: [],
    params: {},
    priority: "background",
    result: null,
    ...patch,
  };
}

describe("forecast run progress", () => {
  it("indicates that the task status is loading before the first update", () => {
    render(
      <RunProgress name="Forecast" task={undefined} message={undefined} />,
    );
    expect(screen.getByRole("status").textContent).toContain(COPY.checkRun);
    expect(screen.getByRole("progressbar").hasAttribute("aria-valuenow")).toBe(
      false,
    );
  });

  it("shows the model stage and the percent while the run is going", () => {
    render(
      <RunProgress
        name="Chronos-Bolt small"
        task={task({ progress: 0.35 })}
        message={COPY.runningModel}
      />,
    );
    expect(
      screen.getByRole("heading", { name: "Chronos-Bolt small" }),
    ).toBeTruthy();
    expect(screen.getByRole("status").textContent).toContain(COPY.runningModel);
    expect(screen.getByText("35%")).toBeTruthy();
    expect(
      screen
        .getByRole("progressbar", { name: "Chronos-Bolt small" })
        .getAttribute("aria-valuenow"),
    ).toBe("35");
  });

  it("shows a moving bar with no percent before the first update", () => {
    render(
      <RunProgress
        name="Kronos-base"
        task={task({ state: "queued", progress: 0 })}
        message={undefined}
      />,
    );
    expect(screen.getByRole("status").textContent).toContain(
      COPY.states.queued,
    );
    expect(screen.queryByText(/%/)).toBeNull();
    expect(screen.getByRole("progressbar").hasAttribute("aria-valuenow")).toBe(
      false,
    );
  });

  it("holds the reported value while paused", () => {
    render(
      <RunProgress
        name="Forecast"
        task={task({ state: "paused" })}
        message={undefined}
      />,
    );
    expect(screen.getByRole("progressbar").getAttribute("aria-valuenow")).toBe(
      "35",
    );
    expect(screen.getByRole("progressbar").hasAttribute("data-paused")).toBe(
      true,
    );
    expect(screen.getByRole("status").textContent).toBe(COPY.paused);
  });

  it("shows the error when the run fails", () => {
    render(
      <RunProgress
        name="Chronos-Bolt small"
        task={task({
          state: "failed",
          progress: 0.35,
          error: {
            code: "models.load_failed",
            message: "The model did not become ready.",
            hint: "Try loading it again.",
          },
        })}
        message={undefined}
      />,
    );
    expect(screen.getByRole("alert").textContent).toContain(
      "The model did not become ready.",
    );
    expect(screen.getByRole("alert").textContent).toContain(
      "Try loading it again.",
    );
  });
});
