/**
 * Memory pressure: the state, and the signals that drive it over the last 60 s, each on a
 * gauge marked at the threshold where the engine steps in. The kernel level is shown but is
 * not a trigger on its own: macOS sits at level 2 on a healthy 16 GB Mac.
 *
 * The thresholds come from `/system/status` (the engine's own constants), so a
 * recalibration there reaches this screen without a change here.
 */

import type { PressureState } from "../../shell/labels";
import { useShownPressure } from "../../shell/livePressure";
import { formatDelta, selectPressure, useSystemStatus } from "./data";
import { NA_REASONS } from "./data";
import { LastKnown, NotAvailable, SectionHeading } from "./parts";

const STATE_NAMES: Record<PressureState, string> = {
  normal: "Normal",
  elevated: "Elevated",
  critical: "Critical",
};

const STATE_EFFECTS: Record<PressureState, string> = {
  normal: "Work runs within the profile's limits.",
  elevated:
    "Background tasks run one at a time with half-size batches. Interactive work is unaffected.",
  critical:
    "No new background work starts, and running tasks hold at their next checkpoint.",
};

const LEVELS: Record<number, string> = {
  1: "1, normal",
  2: "2, warn",
  4: "4, critical",
};

interface GaugeProps {
  label: string;
  value: number | null;
  format: (n: number) => string;
  /** Null until the engine has said where it steps in. */
  elevated: number | null;
  critical: number | null;
}

function Gauge({ label, value, format, elevated, critical }: GaugeProps) {
  // The scale runs to the critical threshold (or twice the elevated one).
  const max = elevated === null ? 1 : (critical ?? elevated * 2) * 1.08;
  const share = value === null ? 0 : Math.min(1, Math.max(0, value) / max);
  const over = value !== null && elevated !== null && value >= elevated;
  return (
    <div className="q-gauge" data-over={over || undefined}>
      <span className="q-gauge-label">{label}</span>
      <span className="q-gauge-value">
        {value === null ? (
          <NotAvailable label={label} reason={NA_REASONS.signals} />
        ) : (
          format(value)
        )}
      </span>
      <span
        className="q-gauge-track"
        role="meter"
        aria-label={
          elevated === null
            ? label
            : `${label}, against the elevated threshold of ${format(elevated)}`
        }
        aria-valuemin={0}
        aria-valuemax={max}
        aria-valuenow={value === null ? undefined : Math.max(0, value)}
        aria-valuetext={value === null ? "n/a" : format(value)}
      >
        <span
          className="q-gauge-fill"
          style={{ width: `${String(share * 100)}%` }}
        />
        {elevated !== null && (
          <span
            className="q-gauge-tick"
            style={{ left: `${String((elevated / max) * 100)}%` }}
            title={`Elevated at ${format(elevated)}`}
          />
        )}
        {critical !== null && (
          <span
            className="q-gauge-tick q-gauge-tick--critical"
            style={{ left: `${String((critical / max) * 100)}%` }}
            title={`Critical at ${format(critical)}`}
          />
        )}
      </span>
    </div>
  );
}

export function Pressure() {
  const status = useSystemStatus(selectPressure);
  const signals = status.data;
  const { state, live } = useShownPressure(
    signals?.state,
    status.dataUpdatedAt,
  );
  const level = signals?.level ?? null;
  const t = signals?.thresholds;

  return (
    <section className="q-sys-section" aria-labelledby="sys-pressure">
      <SectionHeading
        id="sys-pressure"
        aside={
          <>
            <LastKnown at={status.dataUpdatedAt || null} />
            <span className="q-sys-aside">Change over the last 60 s</span>
          </>
        }
      >
        Memory pressure
      </SectionHeading>
      <div className="q-pressure-body">
        <div
          className="q-pressure-state"
          data-pressure={state}
          data-live={live || undefined}
        >
          <span className="q-pressure-name">
            {state ? STATE_NAMES[state] : "—"}
          </span>
          {state && (
            <span className="q-pressure-effect">{STATE_EFFECTS[state]}</span>
          )}
          {state && !live && <span className="q-sys-stale">Last known</span>}
          <p className="q-sys-note">
            Kernel level{" "}
            {level === null ? (
              <NotAvailable label="Kernel level" reason={NA_REASONS.signals} />
            ) : (
              (LEVELS[level] ?? String(level))
            )}
            . It counts only together with a signal on the right.
          </p>
        </div>
        <div className="q-gauges">
          <Gauge
            label="Swap"
            value={signals?.swap_delta_60s ?? null}
            format={formatDelta}
            elevated={t?.swap_elevated ?? null}
            critical={t?.swap_critical ?? null}
          />
          <Gauge
            label="Compressed"
            value={signals?.compressed_delta_60s ?? null}
            format={formatDelta}
            elevated={t?.compressed_elevated ?? null}
            critical={null}
          />
          <Gauge
            label="Pageouts"
            value={signals?.pageout_rate ?? null}
            format={(n) => `${Math.round(n).toLocaleString("en-US")}/s`}
            elevated={t?.pageout_elevated ?? null}
            critical={t?.pageout_critical ?? null}
          />
        </div>
      </div>
    </section>
  );
}
