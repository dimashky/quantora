// Dev-only web harness (`make dev-web`): a real engine on <repo>/.dev-data and Vite on
// http://localhost:1420, so the UI can be reviewed in an ordinary browser. Never imported by
// src/ and never part of the Tauri build.
//
// The connection JSON (with the token) reaches Vite through its environment only; Vite puts
// it in the dev bundle's `import.meta.env`, which is acceptable for this local harness.

import { spawn } from "node:child_process";
import { rmSync } from "node:fs";

import {
  APP,
  DEV_DATA,
  ONBOARDING,
  apiClient,
  setOffline,
  startEngine,
} from "./engine-harness.mjs";

// The onboarding e2e starts from a fresh, never-onboarded folder.
if (ONBOARDING) rmSync(DEV_DATA, { recursive: true, force: true });

const engine = await startEngine();
// The harness always starts offline, whatever an earlier run left in the data folder.
try {
  await setOffline(engine);
  // Every other run sees the rail screens, so the default folder counts as onboarded.
  if (!ONBOARDING)
    await apiClient(engine)("PUT", "/settings", { onboarded: true });
} catch (err) {
  console.error(
    `dev-web: could not switch the engine to offline (${err instanceof Error ? err.message : String(err)})`,
  );
  await engine.stop();
  process.exit(1);
}
console.log(
  `dev-web: engine ready on ${engine.baseUrl} (data: ${ONBOARDING ? ".dev-data-onboarding" : ".dev-data"}, offline)`,
);

const vite = spawn(process.execPath, [`${APP}node_modules/vite/bin/vite.js`], {
  cwd: APP,
  env: {
    ...process.env,
    VITE_QUANTORA_DEV_CONNECTION: JSON.stringify({
      baseUrl: engine.baseUrl,
      wsUrl: engine.wsUrl,
      token: engine.token,
    }),
  },
  stdio: "inherit",
});
const viteExited = new Promise((resolve) => {
  vite.once("exit", (code, signal) => {
    resolve(code ?? signal);
  });
});

let exiting = false;
async function shutdown(code) {
  if (exiting) return;
  exiting = true;
  if (vite.exitCode === null && vite.signalCode === null) vite.kill("SIGTERM");
  await Promise.all([viteExited, engine.stop()]);
  console.log("dev-web: stopped");
  process.exit(code);
}

for (const signal of ["SIGINT", "SIGTERM", "SIGHUP"]) {
  process.on(signal, () => void shutdown(0));
}
void viteExited.then((code) => {
  if (!exiting) console.error(`dev-web: Vite exited (${String(code)})`);
  void shutdown(code === 0 ? 0 : 1);
});
void engine.exited.then((code) => {
  if (!exiting) console.error(`dev-web: the engine exited (${String(code)})`);
  void shutdown(1);
});
