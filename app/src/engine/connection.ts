/**
 * Where the engine is and the token to reach it.
 *
 * In the app, the Tauri shell hands `{port, token}` to the main window through
 * `engine_connection`. Both change when the engine restarts, so the cached value is dropped
 * on every `engine://state` Ready (see `lifecycle.ts`). Under the dev-web harness the
 * connection comes from `VITE_QUANTORA_DEV_CONNECTION` (JSON `{baseUrl, wsUrl, token}`).
 *
 * The token is never logged, put in a URL, or included in an error.
 */

import { invoke, isTauri } from "@tauri-apps/api/core";

import { EngineUnavailable } from "./errors";

export interface EngineConnection {
  /** `http://127.0.0.1:<port>`, without a trailing slash. */
  baseUrl: string;
  /** The `/events` WebSocket URL. */
  wsUrl: string;
  token: string;
}

interface ShellConnection {
  port: number;
  token: string;
}

let cached: Promise<EngineConnection> | null = null;

/** The current connection, resolved once and reused until `invalidateConnection()`. */
export function getConnection(): Promise<EngineConnection> {
  if (cached === null) {
    const pending = resolveConnection();
    cached = pending;
    // A failure is not cached: the next call asks again.
    pending.catch(() => {
      if (cached === pending) cached = null;
    });
  }
  return cached;
}

/** Forget the cached connection: the next `getConnection()` asks the shell again. */
export function invalidateConnection(): void {
  cached = null;
}

async function resolveConnection(): Promise<EngineConnection> {
  if (!isTauri()) {
    return parseDevConnection(import.meta.env.VITE_QUANTORA_DEV_CONNECTION);
  }
  let shell: unknown;
  try {
    shell = await invoke<ShellConnection | null>("engine_connection");
  } catch {
    throw new EngineUnavailable();
  }
  if (!isShellConnection(shell)) throw new EngineUnavailable();
  return {
    baseUrl: `http://127.0.0.1:${String(shell.port)}`,
    wsUrl: `ws://127.0.0.1:${String(shell.port)}/events`,
    token: shell.token,
  };
}

function isShellConnection(value: unknown): value is ShellConnection {
  if (typeof value !== "object" || value === null) return false;
  const v = value as Record<string, unknown>;
  return (
    typeof v.port === "number" &&
    Number.isInteger(v.port) &&
    v.port > 0 &&
    v.port < 65536 &&
    typeof v.token === "string" &&
    v.token.length > 0
  );
}

const BAD_DEV_CONNECTION = (): EngineUnavailable =>
  new EngineUnavailable(
    "The dev-web harness did not provide a usable engine connection.",
    "Start the UI with `make dev-web`, which sets VITE_QUANTORA_DEV_CONNECTION.",
  );

/** Validate the harness JSON. Errors never echo the value: it holds the token. */
export function parseDevConnection(raw: string | undefined): EngineConnection {
  if (raw === undefined || raw === "") throw BAD_DEV_CONNECTION();
  let value: unknown;
  try {
    value = JSON.parse(raw);
  } catch {
    throw BAD_DEV_CONNECTION();
  }
  if (typeof value !== "object" || value === null) throw BAD_DEV_CONNECTION();
  const { baseUrl, wsUrl, token } = value as Record<string, unknown>;
  if (typeof token !== "string" || token === "") throw BAD_DEV_CONNECTION();
  const base = loopbackUrl(baseUrl, "http:");
  const ws = loopbackUrl(wsUrl, "ws:");
  if (base === null || ws === null) throw BAD_DEV_CONNECTION();
  return { baseUrl: base.href.replace(/\/+$/, ""), wsUrl: ws.href, token };
}

function loopbackUrl(value: unknown, protocol: "http:" | "ws:"): URL | null {
  if (typeof value !== "string" || !URL.canParse(value)) return null;
  const url = new URL(value);
  const ok =
    url.protocol === protocol &&
    // The engine's Host check accepts exactly `127.0.0.1:<port>`.
    url.hostname === "127.0.0.1" &&
    url.username === "" &&
    url.password === "" &&
    url.search === "" &&
    url.hash === "";
  return ok ? url : null;
}
