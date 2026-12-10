import "./activity.css";

import type { CSSProperties } from "react";

export function ActivityMark({ large = false }: { large?: boolean } = {}) {
  return (
    <span
      className="q-activity-mark"
      data-large={large || undefined}
      aria-hidden="true"
    />
  );
}

export function LoadingStatus({
  label,
  className,
}: {
  label: string;
  className?: string;
}) {
  return (
    <div className={className} role="status" aria-label={label}>
      <span className="q-activity-line">
        <ActivityMark />
        {label}
      </span>
    </div>
  );
}

/** A percentage is omitted while the task has not supplied a usable fraction. */
export function ProgressMeter({
  label,
  fraction,
  paused = false,
}: {
  label: string;
  fraction?: number | undefined;
  paused?: boolean;
}) {
  const value =
    fraction !== undefined && Number.isFinite(fraction)
      ? Math.max(0, Math.min(1, fraction))
      : undefined;
  return (
    <div
      className="q-activity-meter"
      role="progressbar"
      aria-label={label}
      aria-valuenow={value === undefined ? undefined : Math.round(value * 100)}
      data-indeterminate={value === undefined || undefined}
      data-paused={paused || undefined}
      style={{ "--q-activity-fraction": value } as CSSProperties}
    >
      <span className="q-activity-meter-fill" aria-hidden="true" />
    </div>
  );
}
