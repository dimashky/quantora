/**
 * The UI's two engine failures. Neither carries the token, a request URL, a header or the
 * underlying cause: their text is shown to the user and may end up in a log.
 */

/** The engine answered with a non-2xx status. `message` and `hint` are the engine's own. */
export class EngineApiError extends Error {
  override readonly name = "EngineApiError";

  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
    readonly hint: string | null,
  ) {
    super(message);
  }
}

/** The engine could not be reached: not started yet, restarting, or gone. */
export class EngineUnavailable extends Error {
  override readonly name = "EngineUnavailable";
  readonly hint: string;

  constructor(
    message = "The Quantora engine is not reachable right now.",
    hint = "It may be starting or restarting. Quantora reconnects on its own.",
  ) {
    super(message);
    this.hint = hint;
  }
}

/** The `{code, message, hint}` body every engine error response carries. */
export interface EngineErrorBody {
  code: string;
  message: string;
  hint: string | null;
}

export function isEngineErrorBody(value: unknown): value is EngineErrorBody {
  if (typeof value !== "object" || value === null) return false;
  const v = value as Record<string, unknown>;
  return (
    typeof v.code === "string" &&
    typeof v.message === "string" &&
    (v.hint === undefined || v.hint === null || typeof v.hint === "string")
  );
}

/** Map a non-2xx response body (already parsed, or `undefined`) to an EngineApiError. */
export function toEngineApiError(
  status: number,
  body: unknown,
): EngineApiError {
  if (isEngineErrorBody(body)) {
    return new EngineApiError(
      status,
      body.code,
      body.message,
      body.hint ?? null,
    );
  }
  return new EngineApiError(
    status,
    `http.${String(status)}`,
    `The Quantora engine answered with an unexpected error (${String(status)}).`,
    null,
  );
}
