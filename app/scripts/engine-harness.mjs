// Dev-only: start and stop a real engine for the web harness. Never imported by src/.
//
// The engine runs on <repo>/.dev-data (never the real data folder), with a random 256-bit
// token and no secrets. The token is kept in memory: it is never printed or written to disk.

import { spawn } from "node:child_process";
import { randomBytes } from "node:crypto";
import { existsSync, mkdirSync } from "node:fs";
import { createInterface } from "node:readline";
import { fileURLToPath } from "node:url";

export const REPO = fileURLToPath(new URL("../../", import.meta.url));
export const APP = fileURLToPath(new URL("../", import.meta.url));
// `QUANTORA_HARNESS_DATA=onboarding` selects the fresh folder the onboarding e2e runs on
// (wiped by dev-web at start). Only these two folders exist: never the real data folder.
export const ONBOARDING = process.env.QUANTORA_HARNESS_DATA === "onboarding";
export const DEV_DATA = `${REPO}${ONBOARDING ? ".dev-data-onboarding" : ".dev-data"}`;
export const ENGINE_PYTHON = `${REPO}engine/.venv/bin/python`;

const READY_TIMEOUT_MS = 30_000;
// The engine exits within 4 s of a shutdown line; the Tauri shell escalates at 5 s and 7 s.
const TERM_AFTER_MS = 5_000;
const KILL_AFTER_MS = 7_000;

/** The environment for anything that touches the harness data folder. */
export function harnessEnv(extra = {}) {
  return { ...process.env, QUANTORA_DATA_DIR: DEV_DATA, ...extra };
}

/**
 * Start the engine and wait for `READY port=N`.
 * Resolves to `{ baseUrl, wsUrl, token, exited, stop }`; `exited` resolves with the exit code.
 */
export async function startEngine() {
  if (!existsSync(ENGINE_PYTHON)) {
    throw new Error(
      "engine/.venv is missing. Run `make setup` from the repo root first.",
    );
  }
  mkdirSync(DEV_DATA, { recursive: true });
  const token = randomBytes(32).toString("hex");

  const child = spawn(ENGINE_PYTHON, ["-m", "quantora_engine"], {
    cwd: `${REPO}engine`,
    env: harnessEnv(),
    stdio: ["pipe", "pipe", "inherit"],
    // Its own process group: a terminal Ctrl-C reaches only this script, which then sends
    // the shutdown line. If this script dies, the engine sees EOF on stdin and stops.
    detached: true,
  });
  const exited = new Promise((resolve) => {
    child.once("exit", (code, signal) => {
      resolve(code ?? signal);
    });
  });

  child.stdin.write(
    `${JSON.stringify({ type: "init", token, secrets: {} })}\n`,
  );

  const port = await new Promise((resolve, reject) => {
    const lines = createInterface({ input: child.stdout });
    const timer = setTimeout(() => {
      reject(new Error("The engine did not report READY in time."));
    }, READY_TIMEOUT_MS);
    lines.on("line", (line) => {
      const match = /^READY port=(\d+)$/.exec(line);
      if (match) {
        clearTimeout(timer);
        resolve(Number(match[1]));
      }
    });
    void exited.then((code) => {
      clearTimeout(timer);
      reject(
        new Error(
          `The engine exited before it was ready (${String(code)}). ` +
            "If `make dev-web` is already running, stop it first: one engine per data folder.",
        ),
      );
    });
  }).catch(async (err) => {
    child.kill("SIGKILL");
    await exited;
    throw err;
  });

  let stopping = null;
  const stop = () => {
    stopping ??= (async () => {
      if (child.exitCode !== null || child.signalCode !== null) return;
      if (child.stdin.writable) {
        child.stdin.write(`${JSON.stringify({ type: "shutdown" })}\n`);
        child.stdin.end();
      }
      const term = setTimeout(() => child.kill("SIGTERM"), TERM_AFTER_MS);
      const kill = setTimeout(() => child.kill("SIGKILL"), KILL_AFTER_MS);
      await exited;
      clearTimeout(term);
      clearTimeout(kill);
    })();
    return stopping;
  };

  return {
    baseUrl: `http://127.0.0.1:${String(port)}`,
    wsUrl: `ws://127.0.0.1:${String(port)}/events`,
    token,
    exited,
    stop,
  };
}

// -- talking to it ----------------------------------------------------------

const OFFLINE_TIMEOUT_MS = 3_000;

export class ApiError extends Error {
  constructor(status, body) {
    super(
      `${String(status)} ${body?.code ?? ""}: ${body?.message ?? "request failed"}`,
    );
    this.status = status;
    this.code = body?.code;
  }
}

/** `api(method, path, body?, { timeoutMs? })` for one engine; throws ApiError on non-2xx. */
export function apiClient(engine) {
  return async (method, path, body, { timeoutMs } = {}) => {
    const res = await fetch(`${engine.baseUrl}${path}`, {
      method,
      headers: {
        Authorization: `Bearer ${engine.token}`,
        ...(body === undefined ? {} : { "Content-Type": "application/json" }),
      },
      body: body === undefined ? undefined : JSON.stringify(body),
      signal:
        timeoutMs === undefined ? undefined : AbortSignal.timeout(timeoutMs),
    });
    const text = await res.text();
    const json = text === "" ? null : JSON.parse(text);
    if (!res.ok) throw new ApiError(res.status, json);
    return json;
  };
}

/** Switch the engine to `offline`; throws if it can't within the timeout. */
export async function setOffline(engine, timeoutMs = OFFLINE_TIMEOUT_MS) {
  await apiClient(engine)(
    "PUT",
    "/settings/network-mode",
    { mode: "offline" },
    { timeoutMs },
  );
}

/**
 * Every exit path: best-effort switch to `offline` (the mode is persisted, so a run cut
 * short must not leave the data folder in `sync`), then stop the engine.
 * Resolves to whether the switch to offline succeeded.
 */
export async function stopSafely(engine, timeoutMs = OFFLINE_TIMEOUT_MS) {
  let offline = false;
  try {
    await setOffline(engine, timeoutMs);
    offline = true;
  } catch {
    console.error(
      "harness: could not switch the engine to offline before stopping it",
    );
  }
  await engine.stop();
  return offline;
}
