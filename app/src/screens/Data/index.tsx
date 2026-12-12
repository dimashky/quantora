/**
 * Data: providers, sync jobs, import and export, coverage and issues, one tab each. The
 * open tab lives in `useDataTab`, so other screens can open a tab (pre-filled) from
 * anywhere.
 */

import "./data.css";

import {
  ArrowDownToLine,
  ArrowUpFromLine,
  Database,
  ListChecks,
  Plug,
  TriangleAlert,
} from "lucide-react";

import {
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
} from "../../design/primitives";
import { DATA_TABS, type DataTab, useDataTab } from "../../state/dataTab";
import { Coverage } from "./Coverage";
import { Export } from "./Export";
import { ImportWizard } from "./ImportWizard";
import { Issues } from "./Issues";
import { Providers } from "./Providers";
import { SyncJobs } from "./SyncJobs";

const WORKFLOWS = {
  providers: { label: "Providers", icon: Plug },
  sync: { label: "Sync jobs", icon: ListChecks },
  import: { label: "Import", icon: ArrowDownToLine },
  export: { label: "Export", icon: ArrowUpFromLine },
  coverage: { label: "Coverage", icon: Database },
  issues: { label: "Issues", icon: TriangleAlert },
} satisfies Record<DataTab, { label: string; icon: typeof Plug }>;

function isDataTab(value: string): value is DataTab {
  return (DATA_TABS as readonly string[]).includes(value);
}

export function Data() {
  const tab = useDataTab((s) => s.tab);
  const open = useDataTab((s) => s.open);
  const preset = useDataTab((s) => s.preset);
  return (
    <section className="q-data" aria-label="Data">
      <Tabs
        className="q-data-tabs"
        value={tab}
        onValueChange={(value) => {
          if (isDataTab(value)) open(value);
        }}
      >
        <TabsList className="q-workspace-tabs" aria-label="Data">
          {DATA_TABS.map((t) => {
            const { label, icon: Icon } = WORKFLOWS[t];
            return (
              <TabsTrigger key={t} value={t}>
                <Icon size={14} aria-hidden="true" />
                {label}
              </TabsTrigger>
            );
          })}
        </TabsList>
        <TabsContent value="providers" className="q-data-panel">
          <Providers />
        </TabsContent>
        <TabsContent value="sync" className="q-data-panel">
          <SyncJobs />
        </TabsContent>
        <TabsContent value="import" className="q-data-panel">
          <ImportWizard />
        </TabsContent>
        <TabsContent value="export" className="q-data-panel">
          <Export />
        </TabsContent>
        <TabsContent
          value="coverage"
          className="q-data-panel q-data-panel--grid"
        >
          <Coverage />
        </TabsContent>
        <TabsContent value="issues" className="q-data-panel q-data-panel--grid">
          {/* Opened again with another preset: the filters start afresh from it. */}
          <Issues
            key={`${String(preset?.instrumentId)}|${String(preset?.source)}`}
            preset={preset}
          />
        </TabsContent>
      </Tabs>
    </section>
  );
}
