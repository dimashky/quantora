/**
 * Launch timing: one performance mark per milestone, each logged once.
 *
 * - `shell-visible`: the first frame with the shell painted.
 * - `engine-ready`: the engine first reported ready.
 * - `asset-open`: the Asset screen was first opened.
 * - `chart-ready`: the price chart first painted its bars and takes the pointer.
 *
 * Each mark gets a `quantora:launch:<name>` measure from page start; `chart-ready` also gets
 * `quantora:asset-to-chart` from `asset-open`. Read them with
 * `performance.getEntriesByType("measure")`. Under Tauri the shell also prints each one to
 * stderr (with the time since the shell started), so a launch can be timed without
 * devtools. Only the milestone name and a number leave the page.
 */

import { invoke, isTauri } from "@tauri-apps/api/core";

export type LaunchMark =
  "shell-visible" | "engine-ready" | "asset-open" | "chart-ready";

const seen = new Set<LaunchMark>();

/** Record `name` once per page load; later calls do nothing. */
export function markLaunch(name: LaunchMark): void {
  if (seen.has(name)) return;
  seen.add(name);
  const mark = performance.mark(`quantora:${name}`);
  performance.measure(`quantora:launch:${name}`, undefined, mark.name);
  const pageMs = Math.round(mark.startTime);
  let line = `[launch] ${name}: ${String(pageMs)} ms after page start`;
  if (name === "chart-ready" && seen.has("asset-open")) {
    const m = performance.measure(
      "quantora:asset-to-chart",
      "quantora:asset-open",
      mark.name,
    );
    line += ` (${String(Math.round(m.duration))} ms after the Asset screen opened)`;
  }
  console.info(line);
  if (isTauri()) {
    invoke("launch_timing", { mark: name, pageMs }).catch(() => undefined);
  }
}

/** Call `fn` once the frame after next has begun, i.e. after the current frame painted. */
export function afterPaint(fn: () => void): void {
  requestAnimationFrame(() => {
    requestAnimationFrame(fn);
  });
}

/** For tests: forget which milestones were recorded. */
export function resetLaunchTiming(): void {
  seen.clear();
}
