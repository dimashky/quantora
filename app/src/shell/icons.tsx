/**
 * The rail's icons: inline SVG on a 20 px grid, 1.5 px strokes in `currentColor`, so they
 * take the rail's text colour and need no font, file or network.
 */

import type { ReactElement, SVGProps } from "react";

import type { Screen } from "../state/ui";

function Icon(props: SVGProps<SVGSVGElement>) {
  return (
    <svg
      width="20"
      height="20"
      viewBox="0 0 20 20"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.5"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
      {...props}
    />
  );
}

/** A dial: the overview of every instrument. */
function DashboardIcon() {
  return (
    <Icon>
      <path d="M3 14a7 7 0 0 1 14 0" />
      <path d="M10 14l3.5-4" />
      <path d="M3 17h14" />
    </Icon>
  );
}

/** Two candles: one asset's chart. */
function AssetIcon() {
  return (
    <Icon>
      <path d="M7 3v3M7 14v3M13 2v4M13 12v4" />
      <rect x="5" y="6" width="4" height="8" rx="0.75" />
      <rect x="11" y="6" width="4" height="6" rx="0.75" />
    </Icon>
  );
}

/** Rows with marks: lists of symbols. */
function WatchlistsIcon() {
  return (
    <Icon>
      <path d="M8 5h9M8 10h9M8 15h9" />
      <path d="M3.5 5h.01M3.5 10h.01M3.5 15h.01" strokeWidth="2.25" />
    </Icon>
  );
}

/** A magnifier over rows: look across many instruments. */
function ScannerIcon() {
  return (
    <Icon>
      <circle cx="8.5" cy="8.5" r="4.5" />
      <path d="M12 12l5 5" />
      <path d="M6.5 8.5h4" />
    </Icon>
  );
}

/** A stored dataset. */
function DataIcon() {
  return (
    <Icon>
      <ellipse cx="10" cy="4.5" rx="6" ry="2" />
      <path d="M4 4.5v11c0 1.1 2.7 2 6 2s6-.9 6-2v-11" />
      <path d="M4 10c0 1.1 2.7 2 6 2s6-.9 6-2" />
    </Icon>
  );
}

/** Three lines opening to the right: a forecast from one point. */
function LabIcon() {
  return (
    <Icon>
      <path d="M4 10h3" />
      <path d="M7 10l8-5M7 10h8M7 10l8 5" />
    </Icon>
  );
}

/** Stacked layers: the models on this Mac. */
function ModelsIcon() {
  return (
    <Icon>
      <path d="M4 6l6-3 6 3-6 3-6-3z" />
      <path d="M4 10l6 3 6-3" />
      <path d="M4 14l6 3 6-3" />
    </Icon>
  );
}

/** A speech bubble with a spark: ask a question, get a report. */
function ResearchIcon() {
  return (
    <Icon>
      <path d="M3.5 4.5h13v9h-6l-3 3v-3h-4z" />
      <path d="M8 9h4" />
    </Icon>
  );
}

/** A chip: this Mac's memory and processes. */
function SystemIcon() {
  return (
    <Icon>
      <rect x="5" y="5" width="10" height="10" rx="1.5" />
      <path d="M8 2.5v2.5M12 2.5v2.5M8 15v2.5M12 15v2.5M2.5 8H5M2.5 12H5M15 8h2.5M15 12h2.5" />
    </Icon>
  );
}

/** Sliders: preferences. */
function SettingsIcon() {
  return (
    <Icon>
      <path d="M3 5h8M15 5h2M3 10h2M9 10h8M3 15h9M16 15h1" />
      <circle cx="13" cy="5" r="2" />
      <circle cx="7" cy="10" r="2" />
      <circle cx="14" cy="15" r="2" />
    </Icon>
  );
}

export const SCREEN_ICONS: Readonly<Record<Screen, () => ReactElement>> = {
  dashboard: DashboardIcon,
  asset: AssetIcon,
  watchlists: WatchlistsIcon,
  scanner: ScannerIcon,
  research: ResearchIcon,
  data: DataIcon,
  lab: LabIcon,
  models: ModelsIcon,
  system: SystemIcon,
  settings: SettingsIcon,
};
