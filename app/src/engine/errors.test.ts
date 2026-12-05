import { describe, expect, it } from "vitest";

import {
  EngineApiError,
  EngineUnavailable,
  isEngineErrorBody,
  toEngineApiError,
} from "./errors";

describe("engine errors", () => {
  it("keeps the engine's message and hint verbatim", () => {
    const err = toEngineApiError(404, {
      code: "instrument.not_found",
      message: "There is no instrument with id 9.",
      hint: "Search for the symbol again.",
    });
    expect(err).toBeInstanceOf(EngineApiError);
    expect(err).toMatchObject({
      name: "EngineApiError",
      status: 404,
      code: "instrument.not_found",
      message: "There is no instrument with id 9.",
      hint: "Search for the symbol again.",
    });
  });

  it("a missing hint is null", () => {
    expect(toEngineApiError(400, { code: "x", message: "y" }).hint).toBeNull();
  });

  it("recognises only the {code, message, hint} shape", () => {
    expect(isEngineErrorBody({ code: "a", message: "b", hint: null })).toBe(
      true,
    );
    expect(isEngineErrorBody({ detail: [] })).toBe(false);
    expect(isEngineErrorBody({ code: "a", message: "b", hint: 3 })).toBe(false);
    expect(isEngineErrorBody("oops")).toBe(false);
  });

  it("EngineUnavailable has a plain message and hint", () => {
    const err = new EngineUnavailable();
    expect(err.name).toBe("EngineUnavailable");
    expect(err.message).toMatch(/not reachable/);
    expect(err.hint).toMatch(/reconnects/);
  });
});
