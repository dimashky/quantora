/** The conditions editor's draft rows (values are text until the run) and their checks. */

import { CORR_FEATURES, type Condition, MAX_CONDITIONS } from "./presets";

export interface Draft {
  key: number;
  feature: string;
  op: Condition["op"];
  value: string;
  value2: string;
}

export const OPS: readonly { op: Condition["op"]; label: string }[] = [
  { op: ">", label: ">" },
  { op: ">=", label: "≥" },
  { op: "<", label: "<" },
  { op: "<=", label: "≤" },
  { op: "between", label: "between" },
];

export const opLabel = (op: Condition["op"]): string =>
  OPS.find((o) => o.op === op)?.label ?? op;

let nextKey = 1;

export function draftFrom(c: Partial<Condition> & { feature: string }): Draft {
  return {
    key: nextKey++,
    feature: c.feature,
    op: c.op ?? ">=",
    value: c.value === undefined ? "" : String(c.value),
    value2: c.value2 == null ? "" : String(c.value2),
  };
}

export const numberValue = (s: string): number | null => {
  if (s.trim() === "") return null;
  const n = Number(s);
  return Number.isFinite(n) ? n : null;
};

/** What stops a run, in plain words; empty when the drafts can be sent. */
export function problems(
  drafts: readonly Draft[],
  sort: string,
  benchmark: number | null,
): string[] {
  const out: string[] = [];
  if (drafts.length === 0) out.push("Add at least one condition.");
  drafts.forEach((d, i) => {
    const n = i + 1;
    const first = numberValue(d.value);
    const second = numberValue(d.value2);
    if (first === null) out.push(`Enter a value for condition ${String(n)}.`);
    else if (d.op === "between") {
      if (second === null)
        out.push(`Enter a second value for condition ${String(n)}.`);
      else if (first > second)
        out.push(`Put the lower value first in condition ${String(n)}.`);
    }
  });
  if (usesBenchmark(drafts, sort) && benchmark === null)
    out.push("Choose a benchmark for the correlation feature.");
  return out;
}

export function usesBenchmark(drafts: readonly Draft[], sort: string): boolean {
  return (
    CORR_FEATURES.has(sort) || drafts.some((d) => CORR_FEATURES.has(d.feature))
  );
}

export function toConditions(drafts: readonly Draft[]): Condition[] {
  return drafts.slice(0, MAX_CONDITIONS).map((d) => ({
    feature: d.feature,
    op: d.op,
    value: numberValue(d.value) ?? 0,
    value2: d.op === "between" ? numberValue(d.value2) : null,
  }));
}
