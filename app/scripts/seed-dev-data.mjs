// Dev-only (`make seed-dev`): fill <repo>/.dev-data with real data for design review.
//
// Starts its own harness engine (same data folder, random token, no secrets; stop
// `make dev-web` first, since one engine owns a data folder at a time), then:
//   - switches the network mode to `sync`;
//   - adds Binance BTCUSDT and ETHUSDT (public market data, no key);
//   - syncs 1h for 1 year and 1D for 5 years (later runs sync incrementally);
//   - imports engine/tests/fixtures/import_ok.csv as a demo equity's 1D dataset;
//   - imports app/scripts/fixtures/demo_30m.csv as its 30m dataset: 3 regular sessions with
//     one missing bar (a gap), one zero-volume bar and one bar with no volume;
//   - marks the folder onboarded, so the harness shows the rail screens;
//   - switches the network mode back to `offline`, prints the bar counts, stops the engine;
//   - derives DEMO's regular-hours 1h bars from that 30m dataset (no engine running), so
//     the Asset screen's "regular hours only" path (`bars.rth_only`) is reachable.

import { execFileSync } from "node:child_process";

import {
  ApiError,
  ENGINE_PYTHON,
  REPO,
  apiClient,
  harnessEnv,
  setOffline,
  startEngine,
  stopSafely,
} from "./engine-harness.mjs";

const DAY_MS = 86_400_000;
const CRYPTO = ["BTCUSDT", "ETHUSDT"];
const SYNCS = [
  { tf: "1h", days: 365 },
  { tf: "1D", days: 5 * 365 },
];
const IMPORTS = [
  { file: `${REPO}engine/tests/fixtures/import_ok.csv`, tf: "1D" },
  { file: `${REPO}app/scripts/fixtures/demo_30m.csv`, tf: "30m" },
];
const TERMINAL = new Set(["completed", "failed", "cancelled", "interrupted"]);
// A first sync of 1h x 1 year per symbol takes about a minute; this is a generous ceiling.
const TASK_TIMEOUT_MS = 20 * 60_000;

async function waitTask(api, id, states = TERMINAL) {
  const deadline = Date.now() + TASK_TIMEOUT_MS;
  let last = "";
  for (;;) {
    const task = await api("GET", `/tasks/${id}`);
    if (states.has(task.state)) return task;
    if (Date.now() > deadline) {
      throw new Error(
        `Task ${task.type} is still ${task.state} after ${String(TASK_TIMEOUT_MS / 60_000)} minutes; giving up. ` +
          "Re-run `make seed-dev` to continue where it stopped.",
      );
    }
    const line = `${task.type} ${task.state}`;
    if (line !== last) {
      console.log(`seed-dev:   ${line}`);
      last = line;
    }
    await new Promise((resolve) => setTimeout(resolve, 500));
  }
}

function requireCompleted(task) {
  if (task.state !== "completed") {
    throw new Error(
      `Task ${task.type} ended ${task.state}: ${task.error?.message ?? "no detail"}`,
    );
  }
}

async function addBinance(api, symbol) {
  const body = { provider: "binance", provider_symbol: symbol };
  try {
    return await api("POST", "/instruments", body);
  } catch (err) {
    if (!(err instanceof ApiError) || err.code !== "instruments.unknown_symbol")
      throw err;
    console.log("seed-dev: refreshing the Binance symbol list");
    const task = await api("POST", "/symbols/refresh/binance");
    requireCompleted(await waitTask(api, task.id));
    return api("POST", "/instruments", body);
  }
}

async function seed(api, equityId) {
  await api("PUT", "/settings/network-mode", { mode: "sync" });
  try {
    const ids = [];
    for (const symbol of CRYPTO) {
      const inst = await addBinance(api, symbol);
      console.log(`seed-dev: ${symbol} is instrument ${String(inst.id)}`);
      ids.push(inst.id);
    }
    for (const { tf, days } of SYNCS) {
      console.log(
        `seed-dev: syncing ${tf} (first sync starts ${String(days)} days back)`,
      );
      const submitted = await api("POST", "/sync", {
        instrument_ids: ids,
        timeframes: [tf],
        start_ms: Date.now() - days * DAY_MS,
      });
      for (const id of submitted.task_ids)
        requireCompleted(await waitTask(api, id));
    }
  } finally {
    await api("PUT", "/settings/network-mode", { mode: "offline" });
    console.log("seed-dev: network mode back to offline");
  }

  for (const { file, tf } of IMPORTS) await importFile(api, equityId, file, tf);
}

async function importFile(api, equityId, file, tf) {
  console.log(`seed-dev: importing ${file.split("/").pop()} as DEMO ${tf}`);
  const preview = await api("POST", "/import/preview", { path: file });
  const task = await api("POST", "/import", {
    path: file,
    mapping: preview.suggested_mapping,
    tz: "America/New_York",
    instrument_id: equityId,
    tf,
  });
  const awaiting = await waitTask(
    api,
    task.id,
    new Set([...TERMINAL, "awaiting_confirmation"]),
  );
  if (awaiting.state !== "awaiting_confirmation") requireCompleted(awaiting);
  await api("POST", `/tasks/${task.id}/commit`);
  requireCompleted(await waitTask(api, task.id));
}

async function report(api) {
  const page = await api("GET", "/coverage?limit=500");
  console.log("seed-dev: datasets");
  for (const c of page.items) {
    const span =
      c.start_ts === null
        ? "empty"
        : `${new Date(c.start_ts).toISOString().slice(0, 10)} .. ${new Date(c.end_ts).toISOString().slice(0, 10)}`;
    console.log(
      `  ${c.symbol.padEnd(8)} ${c.timeframe.padEnd(3)} ${c.source.padEnd(22)} ${String(c.bar_count).padStart(6)} bars  ${span}`,
    );
  }
}

// The DEMO helper, which opens the data folder itself: only while no engine runs.
function demoHelper(args, what) {
  try {
    return execFileSync(
      ENGINE_PYTHON,
      [`${REPO}app/scripts/seed_equity_instrument.py`, ...args],
      {
        cwd: `${REPO}engine`,
        env: harnessEnv(),
        encoding: "utf8",
        stdio: ["ignore", "pipe", "pipe"],
      },
    ).trim();
  } catch (err) {
    // The helper prints its own one-line reason (e.g. "stop `make dev-web` first").
    const reason = String(err.stderr ?? "").trim();
    console.error(reason || `seed-dev: ${what} failed.`);
    return null;
  }
}

const added = demoHelper([], "adding the DEMO equity");
if (added === null) process.exit(1);
const equityId = Number(added);
console.log(`seed-dev: DEMO equity is instrument ${String(equityId)}`);

const engine = await startEngine();

// Every exit path goes through here: back to offline (the mode is persisted), then stop.
// The first caller's exit code wins.
let finishing = null;
function finish(code) {
  finishing ??= stopSafely(engine).then((offline) => {
    if (offline) console.log("seed-dev: network mode is offline");
    if (code === 0) {
      const derived = demoHelper(["derive"], "deriving DEMO 1h");
      if (derived === null) process.exit(1);
      console.log(`seed-dev: DEMO 1h derived from 30m: ${derived}`);
    }
    process.exit(code);
  });
  return finishing;
}
for (const signal of ["SIGINT", "SIGTERM", "SIGHUP"]) {
  process.on(signal, () => {
    if (finishing === null) console.error("seed-dev: interrupted; stopping");
    void finish(130);
  });
}

let code = 0;
try {
  const api = apiClient(engine);
  await setOffline(engine); // a run cut short earlier may have left it in sync
  await api("PUT", "/settings", { onboarded: true }); // the rail screens, not onboarding
  await seed(api, equityId);
  await report(api);
} catch (err) {
  if (finishing === null) {
    console.error(
      `seed-dev: failed: ${err instanceof Error ? err.message : String(err)}`,
    );
  }
  code = 1;
}
await finish(code);
