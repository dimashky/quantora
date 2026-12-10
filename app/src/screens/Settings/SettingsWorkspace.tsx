import { lazy, Suspense } from "react";

import {
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
} from "../../design/primitives";
import { LoadingStatus } from "../../shared/Activity";
import { SCREEN_ICONS } from "../../shell/icons";
import {
  isSettingsTab,
  SCREEN_LABELS,
  SETTINGS_TABS,
  type SettingsTab,
  useUi,
} from "../../state/ui";
import { Data } from "../Data";
import { Settings } from "./index";

const Models = lazy(() =>
  import("../Models").then((module) => ({ default: module.Models })),
);

const SystemMonitor = lazy(() =>
  import("../SystemMonitor").then((module) => ({
    default: module.SystemMonitor,
  })),
);

const CONTENT = {
  settings: Settings,
  models: Models,
  system: SystemMonitor,
  data: Data,
};

const DESCRIPTIONS: Record<SettingsTab, string> = {
  settings: "Configure appearance, charts, connections, and privacy.",
  models: "Install forecasting models and manage what is loaded on this Mac.",
  system: "Monitor resource use, running tasks, and network activity.",
  data: "Manage provider connections, syncs, imports, and stored market data.",
};

export function SettingsWorkspace({ tab }: { tab: SettingsTab }) {
  const setScreen = useUi((s) => s.setScreen);
  return (
    <Tabs
      className="q-settings-workspace"
      value={tab}
      activationMode="manual"
      onValueChange={(value) => {
        if (isSettingsTab(value)) setScreen(value);
      }}
    >
      <div className="q-settings-workspace-header">
        <TabsList className="q-settings-tabs" aria-label="Settings sections">
          {SETTINGS_TABS.map((id) => {
            const Icon = SCREEN_ICONS[id];
            return (
              <TabsTrigger key={id} value={id} className="q-settings-tab">
                <Icon size={16} strokeWidth={1.75} aria-hidden="true" />
                {SCREEN_LABELS[id]}
              </TabsTrigger>
            );
          })}
        </TabsList>
        <p className="q-page-description">{DESCRIPTIONS[tab]}</p>
      </div>
      {SETTINGS_TABS.map((id) => {
        const Content = CONTENT[id];
        return (
          <TabsContent key={id} value={id} className="q-settings-pane">
            <Suspense
              fallback={
                <LoadingStatus
                  className="q-screen-loading"
                  label={`Opening ${SCREEN_LABELS[id]}…`}
                />
              }
            >
              <Content />
            </Suspense>
          </TabsContent>
        );
      })}
    </Tabs>
  );
}
