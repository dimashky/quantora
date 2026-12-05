import { beforeEach, describe, expect, it } from "vitest";

import { parseShellState, selectIsLive, useEngineStatus } from "./engineStatus";

beforeEach(() => {
  useEngineStatus.getState().reset();
});

describe("engineStatus", () => {
  it("starts in starting with no stream", () => {
    const s = useEngineStatus.getState();
    expect(s.status).toEqual({ kind: "starting" });
    expect(s.stream).toBe("idle");
  });

  it.each([
    [{ state: "starting" }, { kind: "starting" }],
    [
      { state: "ready", port: 5000 },
      { kind: "ready", port: 5000 },
    ],
    [
      { state: "restarting", attempt: 2, in_ms: 1000 },
      { kind: "restarting", attempt: 2, inMs: 1000 },
    ],
    [
      {
        state: "failed",
        error: { code: "store.locked", message: "Locked.", hint: "Close it." },
      },
      {
        kind: "failed",
        error: { code: "store.locked", message: "Locked.", hint: "Close it." },
      },
    ],
    [
      { state: "failed", error: null },
      { kind: "failed", error: null },
    ],
    [{ state: "stopped" }, { kind: "stopped" }],
  ])("maps the shell state %j", (raw, expected) => {
    expect(parseShellState(raw)).toEqual(expected);
  });

  it.each([
    null,
    "ready",
    { state: "ready" },
    { state: "bogus" },
    { state: "restarting", attempt: "x" },
  ])("rejects a malformed shell state %j", (raw) => {
    expect(parseShellState(raw)).toBeNull();
  });

  it("fatal sticks until the shell reports a new ready engine", () => {
    const store = useEngineStatus.getState();
    store.setFatal("The app could not authenticate.");
    store.applyShellState({ kind: "restarting", attempt: 1, inMs: 500 });
    expect(useEngineStatus.getState().status.kind).toBe("fatal");
    store.applyShellState({ kind: "ready", port: 7 });
    expect(useEngineStatus.getState().status).toEqual({
      kind: "ready",
      port: 7,
    });
  });

  it("isLive only when the engine is ready and the event stream is open", () => {
    const store = useEngineStatus.getState();
    store.applyShellState({ kind: "ready", port: 7 });
    expect(selectIsLive(useEngineStatus.getState())).toBe(false);
    store.setStream("open");
    expect(selectIsLive(useEngineStatus.getState())).toBe(true);
    store.applyShellState({ kind: "restarting", attempt: 1, inMs: 250 });
    expect(selectIsLive(useEngineStatus.getState())).toBe(false);
  });
});
