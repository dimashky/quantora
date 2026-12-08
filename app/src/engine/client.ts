/**
 * A thin typed wrapper over `fetch` for the engine's HTTP API, driven by the generated
 * `schema.d.ts` paths. It adds the bearer token, turns error responses into
 * `EngineApiError` (the engine's own message and hint), and network failures into
 * `EngineUnavailable`. The token only ever travels in the `Authorization` header.
 */

import { type EngineConnection, getConnection } from "./connection";
import { EngineUnavailable, toEngineApiError } from "./errors";
import type { paths } from "./schema";

type HttpMethod = "get" | "put" | "post" | "delete" | "patch";

export type ApiPath = keyof paths;

/** The methods a path defines. */
export type MethodOf<P extends ApiPath> = {
  [M in HttpMethod]-?: [NonNullable<paths[P][M]>] extends [never] ? never : M;
}[HttpMethod];

type Operation<P extends ApiPath, M extends MethodOf<P>> = NonNullable<
  paths[P][M]
>;

// Required when the schema requires it, optional when optional, absent when `never`.
type PathPart<O> = O extends { parameters: { path: infer T } }
  ? { path: T }
  : unknown;
type QueryPart<O> = O extends { parameters: { query: infer T } }
  ? { query: T }
  : O extends { parameters: { query?: infer T } }
    ? [T] extends [undefined]
      ? unknown
      : { query?: T }
    : unknown;
type BodyPart<O> = O extends {
  requestBody: { content: { "application/json": infer B } };
}
  ? { body: B }
  : O extends { requestBody?: { content: { "application/json": infer B } } }
    ? { body?: B }
    : unknown;

export type ApiOptions<P extends ApiPath, M extends MethodOf<P>> = PathPart<
  Operation<P, M>
> &
  QueryPart<Operation<P, M>> &
  BodyPart<Operation<P, M>> & { signal?: AbortSignal };

type SuccessOf<R> = 200 extends keyof R
  ? R[200]
  : 201 extends keyof R
    ? R[201]
    : 202 extends keyof R
      ? R[202]
      : never;
type ContentOf<S> = S extends { content: { "application/json": infer J } }
  ? J
  : S extends { content: Record<string, unknown> }
    ? ArrayBuffer
    : undefined;

/** The decoded 2xx body: JSON as typed by the schema, any other media type as bytes. */
export type ApiResponse<P extends ApiPath, M extends MethodOf<P>> = ContentOf<
  SuccessOf<Operation<P, M>["responses"]>
>;

/** All parameters are optional exactly when the operation needs none. */
type ApiArgs<P extends ApiPath, M extends MethodOf<P>> =
  object extends ApiOptions<P, M>
    ? [options?: ApiOptions<P, M>]
    : [options: ApiOptions<P, M>];

export type Api = <P extends ApiPath, M extends MethodOf<P>>(
  method: M,
  path: P,
  ...args: ApiArgs<P, M>
) => Promise<ApiResponse<P, M>>;

export interface ApiDeps {
  getConnection: () => Promise<EngineConnection>;
  fetch: (url: string, init: RequestInit) => Promise<Response>;
}

interface RawOptions {
  path?: Record<string, string | number>;
  query?: Record<string, unknown>;
  body?: unknown;
  signal?: AbortSignal;
}

export function createApi(deps: ApiDeps): Api {
  const call = async (
    method: string,
    path: string,
    options: RawOptions = {},
  ) => {
    const conn = await deps.getConnection();
    const url =
      conn.baseUrl + fillPath(path, options.path) + queryString(options.query);
    const headers = new Headers({ Authorization: `Bearer ${conn.token}` });
    const init: RequestInit = { method: method.toUpperCase(), headers };
    if (options.body !== undefined) {
      headers.set("Content-Type", "application/json");
      init.body = JSON.stringify(options.body);
    }
    if (options.signal) init.signal = options.signal;

    let response: Response;
    try {
      response = await deps.fetch(url, init);
    } catch (err) {
      if (isAbort(err)) throw err;
      // Not chained: a platform error message may quote the request.
      throw new EngineUnavailable();
    }
    if (!response.ok) {
      const body = parseJson(await readBody(response, (r) => r.text()));
      throw toEngineApiError(response.status, body);
    }
    const type = response.headers.get("content-type") ?? "";
    if (type.includes("application/json")) {
      const body = parseJson(await readBody(response, (r) => r.text()));
      if (body === undefined) throw UNREADABLE();
      return body;
    }
    return readBody(response, (r) => r.arrayBuffer());
  };
  return call as unknown as Api;
}

/** The app's API client, bound to the live engine connection. */
export const api: Api = createApi({
  getConnection,
  fetch: (url, init) => fetch(url, init),
});

function fillPath(template: string, params: RawOptions["path"]): string {
  return template.replace(/\{(\w+)\}/g, (_, name: string) => {
    const value = params?.[name];
    if (value === undefined)
      throw new TypeError(`Missing path parameter "${name}".`);
    return encodeURIComponent(String(value));
  });
}

function queryString(query: RawOptions["query"]): string {
  if (!query) return "";
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    for (const item of Array.isArray(value) ? value : [value]) {
      if (item === undefined || item === null) continue;
      params.append(key, String(item as string | number | boolean));
    }
  }
  const text = params.toString();
  return text === "" ? "" : `?${text}`;
}

/**
 * Read the body. The engine dying mid-reply is the same failure as not reaching it at all:
 * `EngineUnavailable` (an abort passes through).
 */
async function readBody<T>(
  response: Response,
  read: (r: Response) => Promise<T>,
): Promise<T> {
  try {
    return await read(response);
  } catch (err) {
    if (isAbort(err)) throw err;
    throw new EngineUnavailable();
  }
}

/** Parsed JSON, or `undefined` when the text is not JSON. */
function parseJson(text: string): unknown {
  try {
    return JSON.parse(text) as unknown;
  } catch {
    return undefined;
  }
}

const UNREADABLE = (): EngineUnavailable =>
  new EngineUnavailable(
    "The Quantora engine sent a reply the app could not read.",
    "Try again. If it keeps happening, restart the engine.",
  );

function isAbort(err: unknown): boolean {
  return err instanceof DOMException && err.name === "AbortError";
}
