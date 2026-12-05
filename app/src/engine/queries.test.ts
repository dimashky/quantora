import { describe, expect, it } from "vitest";

import { EngineApiError, EngineUnavailable } from "./errors";
import { createQueryClient, queryKeys, shouldRetry } from "./queries";

describe("query client", () => {
  it("never retries a 4xx, retries other failures a little", () => {
    const notFound = new EngineApiError(
      404,
      "instrument.not_found",
      "Not found.",
      null,
    );
    const conflict = new EngineApiError(
      409,
      "network.offline",
      "Offline.",
      null,
    );
    const internal = new EngineApiError(500, "engine.internal", "Oops.", null);
    expect(shouldRetry(0, notFound)).toBe(false);
    expect(shouldRetry(0, conflict)).toBe(false);
    expect(shouldRetry(0, internal)).toBe(true);
    expect(shouldRetry(0, new EngineUnavailable())).toBe(true);
    expect(shouldRetry(2, new EngineUnavailable())).toBe(false);
  });

  it("uses shouldRetry for queries and does not retry mutations", () => {
    const client = createQueryClient();
    expect(client.getDefaultOptions().queries?.retry).toBe(shouldRetry);
    expect(client.getDefaultOptions().mutations?.retry).toBe(false);
  });

  it("bar keys carry instrument, timeframe and source in fixed positions", () => {
    expect(
      queryKeys.bars({
        instrument_id: 3,
        tf: "1D",
        source: "alpaca",
        adjust: "split",
      }),
    ).toEqual(["bars", 3, "1D", "alpaca", { adjust: "split" }]);
    expect(queryKeys.bars({ instrument_id: 3, tf: "1D" })).toEqual([
      "bars",
      3,
      "1D",
      null,
      {},
    ]);
  });

  it("task keys share a prefix", () => {
    expect(queryKeys.tasks.list().slice(0, 2)).toEqual(["tasks", "list"]);
    expect(queryKeys.tasks.detail("x")).toEqual(["tasks", "detail", "x"]);
  });
});
