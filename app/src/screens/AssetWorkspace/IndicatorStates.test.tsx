// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { EngineApiError } from "../../engine/errors";
import type { IndicatorDef, IndicatorEvidence } from "../../engine/indicators";
import { deriveStates } from "./deriveStates";
import { IndicatorStatusLine } from "./IndicatorStates";

afterEach(cleanup);

const REL = {
  id: "relvol",
  needs_volume: true,
  params: [{ name: "n", default: 20, kind: "int", min: 2, max: 500 }],
  outputs: [{ name: "value", kind: "float" }],
} as unknown as IndicatorDef;
const SMA = {
  id: "sma",
  needs_volume: false,
  params: [{ name: "n", default: 50, kind: "int", min: 2, max: 500 }],
  outputs: [{ name: "value", kind: "float" }],
} as unknown as IndicatorDef;

const ev = (e: Partial<IndicatorEvidence>) => e;
const RELVOL = { id: "relvol", params: { n: 20 } };
const SMA50 = { id: "sma", params: { n: 50 } };

describe("deriveStates", () => {
  it("marks only volume indicators whose every value is missing volume", () => {
    const s = deriveStates(
      ev({
        null_counts: {
          "relvol_20.value": { missing_volume: 100 },
          "sma_50.value": { missing_volume: 100 },
        },
      }),
      [REL, SMA],
      [RELVOL, SMA50],
      "idle",
      { count: 100 },
    );
    expect(s.noVolume).toEqual({ "relvol(n=20)": true });
  });

  it("does not mark a partial or unknown count", () => {
    const partial = deriveStates(
      ev({ null_counts: { "relvol_20.value": { missing_volume: 99 } } }),
      [REL],
      [RELVOL],
      "idle",
      { count: 100 },
    );
    expect(partial.noVolume).toEqual({});
    const none = deriveStates(ev({}), [REL], [RELVOL], "idle", { count: 0 });
    expect(none.noVolume).toEqual({});
  });

  it("reports calculating, provisional and flagged bars", () => {
    const s = deriveStates(
      ev({
        provisional: { active: true, message: "Still forming." },
        flagged_counts: { gap: 2, outlier: 1 },
      }),
      [SMA],
      [],
      "calculating",
    );
    expect(s.calculating).toBe(true);
    expect(s.provisional).toEqual({ active: true, message: "Still forming." });
    expect(s.flaggedBars).toBe(3);
    expect(deriveStates(null, [], [], "idle").provisional.active).toBe(false);
  });

  it("counts flagged bars from the rows' own flags when given", () => {
    const flags = Uint8Array.from([0, 1, 3, 0]);
    const s = deriveStates(ev({ flagged_counts: { gap: 5 } }), [], [], "idle", {
      count: 4,
      flags,
    });
    expect(s.flaggedBars).toBe(2);
  });
});

describe("IndicatorStatusLine", () => {
  it("engine_errors_map_to_plain_messages", () => {
    const cases: [string, string, string][] = [
      ["analysis.bad_params", "settings is not valid", "check the numbers"],
      ["analysis.window_too_large", "too many bars", "Zoom in"],
      ["analysis.data_changed", "bars changed", "Try again"],
    ];
    for (const [code, message, hint] of cases) {
      const { unmount } = render(
        <IndicatorStatusLine
          status="error"
          error={new EngineApiError(422, code, "raw engine text", "raw hint")}
          onRetry={() => undefined}
        />,
      );
      const alert = screen.getByRole("alert");
      expect(alert.textContent).toContain(message);
      expect(alert.textContent).toContain(hint);
      expect(alert.textContent).not.toContain("raw");
      unmount();
    }
  });

  it("keeps the engine's own words for other errors", () => {
    render(
      <IndicatorStatusLine
        status="error"
        error={
          new EngineApiError(500, "engine.internal", "It broke.", "Retry.")
        }
        onRetry={() => undefined}
      />,
    );
    expect(screen.getByRole("alert").textContent).toContain("It broke.");
  });

  it("shows no row while calculating (the chart's chip says it)", () => {
    const { container } = render(
      <IndicatorStatusLine
        status="calculating"
        error={null}
        onRetry={() => undefined}
      />,
    );
    expect(container.firstChild).toBeNull();
  });
});
