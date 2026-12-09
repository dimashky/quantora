/**
 * The window: the rail on the left, the current screen behind the
 * engine gate, and the status bar along the bottom.
 *
 * The title bar is an overlay, so the top of the rail (under the inset traffic lights) and
 * the screen's title row are drag regions. A drag region only acts on its own element, so
 * the title text ignores the pointer and the row beneath it takes the drag.
 */

import "./shell.css";

import { lazy, Suspense, useEffect } from "react";

import { Dashboard } from "../screens/Dashboard";
import { Data } from "../screens/Data";
import { Onboarding } from "../screens/Onboarding";
import { Scanner } from "../screens/Scanner";
import { Settings } from "../screens/Settings";
import { Watchlists } from "../screens/Watchlists";
import { useSettings } from "../shared/settings";
import { ErrorState } from "../shared/states";
import { SCREEN_LABELS, useUi } from "../state/ui";
import { EngineGate } from "./EngineGate";
import { afterPaint, markLaunch } from "./launchTiming";
import { PressureBanner } from "./PressureBanner";
import { Rail } from "./Rail";
import { StatusBar } from "./StatusBar";

// The workspace brings the chart library; it loads when the Asset screen first opens.
const AssetWorkspace = lazy(() =>
  import("../screens/AssetWorkspace").then((m) => ({
    default: m.AssetWorkspace,
  })),
);

// The monitor brings the chart library too; it loads when the System screen first opens.
const SystemMonitor = lazy(() =>
  import("../screens/SystemMonitor").then((m) => ({
    default: m.SystemMonitor,
  })),
);

const ForecastLab = lazy(() =>
  import("../screens/ForecastLab").then((m) => ({
    default: m.ForecastLab,
  })),
);

const Research = lazy(() =>
  import("../screens/Research").then((m) => ({
    default: m.Research,
  })),
);

const Models = lazy(() =>
  import("../screens/Models").then((m) => ({
    default: m.Models,
  })),
);

export function Layout() {
  const screen = useUi((s) => s.screen);
  const settings = useSettings();
  // Until settings are read nothing shows, so a first run never flashes the rail screens.
  const checking = settings.isPending;
  // Without settings we cannot tell a first run from a later one: say so, show neither.
  const failed = settings.isError && settings.data === undefined;
  const onboarding = settings.data?.onboarded === false;
  const label = onboarding ? "Set up Quantora" : SCREEN_LABELS[screen];
  useEffect(() => {
    afterPaint(() => {
      markLaunch("shell-visible");
    });
  }, []);
  useEffect(() => {
    if (screen === "asset") markLaunch("asset-open");
  }, [screen]);
  return (
    <div className="q-shell">
      <Rail />
      <main className="q-shell-main" aria-labelledby="q-screen-title">
        <header className="q-titlebar" data-tauri-drag-region>
          <h1 id="q-screen-title" className="q-titlebar-title">
            {label}
          </h1>
        </header>
        <div className="q-shell-content">
          <PressureBanner />
          <EngineGate>
            {checking ? null : failed ? (
              <ErrorState
                error={settings.error}
                retry={() => {
                  void settings.refetch();
                }}
              />
            ) : onboarding ? (
              <Onboarding />
            ) : screen === "asset" ? (
              <Suspense fallback={null}>
                <AssetWorkspace />
              </Suspense>
            ) : screen === "watchlists" ? (
              <Watchlists />
            ) : screen === "scanner" ? (
              <Scanner />
            ) : screen === "research" ? (
              <Suspense fallback={null}>
                <Research />
              </Suspense>
            ) : screen === "data" ? (
              <Data />
            ) : screen === "lab" ? (
              <Suspense fallback={null}>
                <ForecastLab />
              </Suspense>
            ) : screen === "models" ? (
              <Suspense fallback={null}>
                <Models />
              </Suspense>
            ) : screen === "system" ? (
              <Suspense fallback={null}>
                <SystemMonitor />
              </Suspense>
            ) : screen === "settings" ? (
              <Settings />
            ) : (
              <Dashboard />
            )}
          </EngineGate>
        </div>
      </main>
      <StatusBar />
    </div>
  );
}
