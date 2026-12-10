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
import { Onboarding } from "../screens/Onboarding";
import { Scanner } from "../screens/Scanner";
import { SettingsWorkspace } from "../screens/Settings/SettingsWorkspace";
import { Watchlists } from "../screens/Watchlists";
import { useSettings } from "../shared/settings";
import { LoadingStatus } from "../shared/Activity";
import { ErrorState } from "../shared/states";
import { isSettingsTab, SCREEN_LABELS, useUi } from "../state/ui";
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

export function Layout() {
  const screen = useUi((s) => s.screen);
  const settings = useSettings();
  // Until settings are read nothing shows, so a first run never flashes the rail screens.
  const checking = settings.isPending;
  // Without settings we cannot tell a first run from a later one: say so, show neither.
  const failed = settings.isError && settings.data === undefined;
  const onboarding = settings.data?.onboarded === false;
  const label = onboarding
    ? "Set up Quantora"
    : SCREEN_LABELS[isSettingsTab(screen) ? "settings" : screen];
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
            <span key={label} className="q-screen-heading-text">
              {label}
            </span>
          </h1>
        </header>
        <div className="q-shell-content">
          <PressureBanner />
          <EngineGate>
            {checking ? (
              <LoadingStatus
                className="q-screen-loading"
                label="Loading workspace settings…"
              />
            ) : failed ? (
              <ErrorState
                error={settings.error}
                retry={() => {
                  void settings.refetch();
                }}
              />
            ) : onboarding ? (
              <Onboarding />
            ) : screen === "asset" ? (
              <Suspense
                fallback={
                  <LoadingStatus
                    className="q-screen-loading"
                    label={`Opening ${label}…`}
                  />
                }
              >
                <AssetWorkspace />
              </Suspense>
            ) : screen === "watchlists" ? (
              <Watchlists />
            ) : screen === "scanner" ? (
              <Scanner />
            ) : screen === "research" ? (
              <Suspense
                fallback={
                  <LoadingStatus
                    className="q-screen-loading"
                    label={`Opening ${label}…`}
                  />
                }
              >
                <Research />
              </Suspense>
            ) : isSettingsTab(screen) ? (
              <SettingsWorkspace tab={screen} />
            ) : screen === "lab" ? (
              <Suspense
                fallback={
                  <LoadingStatus
                    className="q-screen-loading"
                    label={`Opening ${label}…`}
                  />
                }
              >
                <ForecastLab />
              </Suspense>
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
