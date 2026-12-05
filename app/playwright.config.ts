import { defineConfig, devices } from "@playwright/test";

// `make e2e`: Chromium against the dev-web harness (a real engine on <repo>/.dev-data and
// Vite on localhost:1420). Not part of `make test`: it needs a browser and the harness.
const URL = "http://localhost:1420";
// `make e2e` runs twice: the rail-screen specs on <repo>/.dev-data, then the onboarding spec
// on a fresh <repo>/.dev-data-onboarding (QUANTORA_HARNESS_DATA=onboarding, wiped at start).
// The screenshots spec (skipped unless QUANTORA_SCREENSHOTS is set) runs in both passes.
const onboarding = process.env.QUANTORA_HARNESS_DATA === "onboarding";

export default defineConfig({
  testDir: "./e2e",
  testMatch: onboarding
    ? /(onboarding|screenshots)\.spec\.ts$/
    : /(?<!onboarding)\.spec\.ts$/,
  outputDir: "./node_modules/.cache/playwright/results",
  forbidOnly: true,
  workers: 1,
  reporter: "list",
  // No traces: they would record the bearer token and the dev bundle's env on disk.
  use: { baseURL: URL, trace: "off", screenshot: "only-on-failure" },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
  webServer: {
    command: "node scripts/dev-web.mjs",
    url: URL,
    // Always a fresh harness, started here and stopped after the run (SIGTERM: the script
    // sends the engine its shutdown line). Stop `make dev-web` before `make e2e`.
    reuseExistingServer: false,
    gracefulShutdown: { signal: "SIGTERM", timeout: 10_000 },
    stdout: "pipe",
    timeout: 60_000,
  },
});
