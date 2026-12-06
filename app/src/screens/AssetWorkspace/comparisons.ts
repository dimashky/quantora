/** Which of the saved comparison ids can still be asked about. */

import type { Instrument } from "./data";
import { MAX_COMPARE } from "./layout";

/** The chosen instruments that still exist, once each, in the order chosen, never the open one. */
export function chosenComparisons(
  selected: readonly number[],
  instruments: readonly Instrument[],
  baseId: number | undefined,
): Instrument[] {
  const out: Instrument[] = [];
  for (const id of selected) {
    if (id === baseId || out.some((i) => i.id === id)) continue;
    const hit = instruments.find((i) => i.id === id);
    if (hit) out.push(hit);
  }
  return out.slice(0, MAX_COMPARE);
}
