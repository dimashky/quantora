/**
 * The System monitor (mockup for the M5b design gate): what Quantora is using on this Mac,
 * how much room is left, and what is running.
 *
 * The memory chart leads, as the price chart leads the Asset workspace. Around it, quiet
 * sections read like the Evidence drawer: pressure and its signals, footprint by process,
 * tasks and the network log in the main column; this Mac, the profile and later-phase
 * placeholders in the side column.
 *
 * Live values reach only the components that show them: the chart is fed outside React at
 * most once per second, and the readouts, pressure and process rows subscribe to the
 * metrics store themselves, so the screen as a whole does not re-render on each sample.
 */

import "./system.css";

import { useQuery } from "@tanstack/react-query";

import { Button } from "../../design/primitives";
import { api } from "../../engine/client";
import { queryKeys } from "../../engine/queries";
import { ProfileControl } from "../../shared/ProfileControl";
import { ErrorState } from "../../shared/states";
import { useEngineStatus } from "../../state/engineStatus";
import { useUi } from "../../state/ui";
import { COPY } from "../forecastCopy";
import {
  formatBytes,
  formatPct,
  NA_REASONS,
  useLiveMetrics,
  useHardware,
  selectProfile,
  selectResources,
  useSystemStatus,
} from "./data";
import { Egress } from "./Egress";
import { MemoryChart } from "./MemoryChart";
import { LastKnown, SectionHeading, Value } from "./parts";
import { Pressure } from "./Pressure";
import { Processes } from "./Processes";
import { Tasks } from "./Tasks";
import { UsagePanel } from "./UsagePanel";

const MIB = 1024 ** 2;

export function SystemMonitor() {
  // No data here: each section reads its own slice, so a poll or a metrics event never
  // re-renders the screen (or the chart) as a whole.
  return (
    <div className="q-sys">
      <div className="q-sys-main">
        <Readouts />
        <section className="q-sys-chart" aria-labelledby="sys-memory">
          <SectionHeading
            id="sys-memory"
            aside={
              <>
                <MetricsLastKnown />
                <span className="q-sys-aside">Last 10 minutes</span>
              </>
            }
          >
            Memory
          </SectionHeading>
          <div className="q-sys-chart-stage">
            <MemoryChart />
          </div>
        </section>
        <Pressure />
        <div className="q-sys-row q-sys-row--fill">
          <Tasks />
          <Egress />
        </div>
      </div>
      <aside
        className="q-sys-side"
        aria-label="This Mac, profile and processes"
      >
        <ThisMac />
        <Profile />
        <LiveProcesses />
        <LoadedModels />
      </aside>
    </div>
  );
}

function LoadedModels() {
  const ready = useEngineStatus((s) => s.status.kind === "ready");
  const setScreen = useUi((s) => s.setScreen);
  const models = useQuery({
    queryKey: queryKeys.models(),
    queryFn: ({ signal }) => api("get", "/models", { signal }),
    enabled: ready,
  });
  const pool = models.data?.pool;
  return (
    <section className="q-sys-section" aria-labelledby="sys-models">
      <SectionHeading id="sys-models">Models</SectionHeading>
      {models.isError ? (
        <ErrorState
          error={models.error}
          retry={() => {
            void models.refetch();
          }}
        />
      ) : pool ? (
        <p className="q-later">
          {pool.resident} {COPY.poolLine} {pool.used_mb} {COPY.of}{" "}
          {pool.budget_mb} {COPY.mib}
        </p>
      ) : (
        <p className="q-later" aria-busy="true">
          {COPY.loading}
        </p>
      )}
      <Button
        type="button"
        variant="quiet"
        onClick={() => {
          setScreen("models");
        }}
      >
        {COPY.openModels}
      </Button>
      <UsagePanel />
    </section>
  );
}

/** One line of live readings, like the Asset chart's legend: key in Mist, value in Snow. */
function Readouts() {
  const m = useLiveMetrics();
  const reason = m ? null : NA_REASONS.metrics;
  const item = (
    label: string,
    value: number | null | undefined,
    format: (n: number) => string,
    naReason: string,
  ) => (
    <span className="q-readout">
      <span className="q-readout-key">{label}</span>
      <span className="q-readout-value">
        <Value
          label={label}
          value={value}
          reason={reason ?? naReason}
          format={format}
        />
      </span>
    </span>
  );
  return (
    <div className="q-sys-readouts" aria-label="Current readings" role="group">
      {item("CPU", m?.cpu_pct, formatPct, NA_REASONS.metrics)}
      {item("GPU", m?.gpu_pct, formatPct, NA_REASONS.gpu)}
      {item("Wired", m?.wired_bytes, formatBytes, NA_REASONS.metrics)}
      <span className="q-readouts-fill" />
      {item("Disk free", m?.disk_free, formatBytes, NA_REASONS.metrics)}
      {item("Data folder", m?.data_dir_bytes, formatBytes, NA_REASONS.dataDir)}
      <LastKnown at={m?.t} />
    </div>
  );
}

/** Its own component, so a metrics event re-renders this marker and not the screen. */
function MetricsLastKnown() {
  return <LastKnown at={useLiveMetrics()?.t} />;
}

function LiveProcesses() {
  const metrics = useLiveMetrics();
  const memsize = useHardware().data?.memsize_bytes;
  const budgetMb = useSystemStatus(selectProfile).data?.engine_budget_mb;
  return <Processes metrics={metrics} memsize={memsize} budgetMb={budgetMb} />;
}

function Fact({
  label,
  children,
}: {
  label: string;
  children: React.ReactNode;
}) {
  return (
    <div className="q-fact">
      <dt>{label}</dt>
      <dd>{children}</dd>
    </div>
  );
}

function ThisMac() {
  const { data: hw, error } = useHardware();
  return (
    <section className="q-sys-section" aria-labelledby="sys-mac">
      <SectionHeading id="sys-mac">This Mac</SectionHeading>
      {error ? (
        <div className="q-sys-error" role="alert">
          <p>{error.message}</p>
          {"hint" in error && typeof error.hint === "string" && (
            <p className="q-sys-hint">{error.hint}</p>
          )}
        </div>
      ) : !hw ? (
        <p className="q-sys-quiet">Reading the hardware…</p>
      ) : (
        <>
          <p className="q-mac-chip">{hw.chip}</p>
          <p className="q-mac-memory">
            {formatBytes(hw.memsize_bytes)} unified memory
          </p>
          <dl className="q-facts">
            <Fact label="CPU cores">
              {hw.p_cores} performance, {hw.e_cores} efficiency
            </Fact>
            <Fact label="GPU cores">
              <Value
                label="GPU cores"
                value={hw.gpu_cores}
                reason={NA_REASONS.gpuCores}
                format={String}
              />
            </Fact>
            <Fact label="Metal">Checked in Phase 3</Fact>
            <Fact label="macOS">{hw.macos}</Fact>
          </dl>
        </>
      )}
    </section>
  );
}

function Profile() {
  const profile = useSystemStatus(selectProfile).data;
  const resources = useSystemStatus(selectResources).data;
  const usedMb = resources?.used_mb;
  const leases = resources?.active.length;

  return (
    <section className="q-sys-section" aria-labelledby="sys-profile">
      <SectionHeading
        id="sys-profile"
        aside={<span className="q-sys-aside">Applies from the next task</span>}
      >
        Profile
      </SectionHeading>
      <ProfileControl />
      {profile && (
        <dl className="q-facts">
          <Fact label="Engine budget">
            {formatBytes(profile.engine_budget_mb * MIB)}
            {usedMb !== undefined && (
              <span className="q-fact-detail">
                {formatBytes(usedMb * MIB)} leased now
                {leases
                  ? ` by ${String(leases)} ${leases === 1 ? "task" : "tasks"}`
                  : ""}
              </span>
            )}
          </Fact>
          <Fact label="DuckDB">
            {formatBytes(profile.duckdb_memory_mb * MIB)},{" "}
            {profile.duckdb_threads} threads
          </Fact>
          <Fact label="Batch size">
            {profile.batch_rows.toLocaleString("en-US")} rows
          </Fact>
          <Fact label="Background">
            {profile.bg_concurrency}{" "}
            {profile.bg_concurrency === 1 ? "task" : "tasks"} at a time
          </Fact>
          <Fact label="Kept free">
            {formatBytes(profile.headroom_mb * MIB)}
          </Fact>
        </dl>
      )}
    </section>
  );
}
