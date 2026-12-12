/** Small pieces shared by the System monitor's sections. */

import type { ReactNode } from "react";

import { Tooltip } from "../../design/primitives";
import { useEngineStatus } from "../../state/engineStatus";
import { formatClock } from "./data";

/** "n/a", with its reason in a tooltip and in the accessible name. */
export function NotAvailable({
  label,
  reason,
}: {
  label: string;
  reason: string;
}) {
  return (
    <Tooltip content={reason}>
      <span
        className="q-na"
        role="note"
        tabIndex={0}
        aria-label={`${label}: n/a. ${reason}`}
      >
        n/a
      </span>
    </Tooltip>
  );
}

/** A value, or n/a with a reason when it is null. */
export function Value({
  label,
  value,
  reason,
  format,
}: {
  label: string;
  value: number | null | undefined;
  reason: string;
  format: (n: number) => string;
}) {
  return value === null || value === undefined ? (
    <NotAvailable label={label} reason={reason} />
  ) : (
    <>{format(value)}</>
  );
}

export function SectionHeading({
  children,
  aside,
  id,
}: {
  children: ReactNode;
  aside?: ReactNode;
  id?: string;
}) {
  return (
    <div className="q-sys-heading q-workspace-header">
      <h2 id={id} className="q-workspace-heading">
        {children}
      </h2>
      {aside}
    </div>
  );
}

/**
 * A quiet marker beside live readouts while the event socket is down: they hold the last
 * value received, and this says when. It is status, not an alert, so it stays in Mist.
 * Renders nothing while events flow, or when there is no sample time yet.
 */
export function LastKnown({ at }: { at: number | null | undefined }) {
  const down = useEngineStatus(
    (s) => s.stream === "closed" || s.stream === "connecting",
  );
  // Nothing was ever received (a cold start): there is no last known value to mark.
  if (!down || !at) return null;
  return <span className="q-sys-stale">Last known {formatClock(at)}</span>;
}
