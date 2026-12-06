/**
 * Indicator parameters, resolved and checked: the specs the picker writes carry every
 * parameter (registry order), so equal choices compare equal by `specKey`.
 */

import type { IndicatorDef, IndicatorSpec } from "../../engine/indicators";
import { specKey } from "./layout";

/** The indicator's defaults as a spec: every parameter, in registry order. */
export function defaultSpec(def: IndicatorDef): IndicatorSpec {
  return {
    id: def.id,
    params: Object.fromEntries(def.params.map((p) => [p.name, p.default])),
  };
}

/** An error for the values, per parameter and for the set; empty when they are fine. */
export function validateParams(
  def: IndicatorDef,
  raw: Record<string, string>,
  others: readonly IndicatorSpec[],
): {
  fields: Record<string, string>;
  form: string | null;
  spec: IndicatorSpec | null;
} {
  const fields: Record<string, string> = {};
  const values: Record<string, number> = {};
  for (const p of def.params) {
    const text = (raw[p.name] ?? "").trim();
    const value = text === "" ? NaN : Number(text);
    if (!Number.isFinite(value)) fields[p.name] = "Enter a number";
    else if (p.kind === "int" && !Number.isInteger(value))
      fields[p.name] = "Enter a whole number";
    else if (value < p.min || value > p.max)
      fields[p.name] = `Between ${String(p.min)} and ${String(p.max)}`;
    else values[p.name] = value;
  }
  let form: string | null = null;
  if (
    def.id === "macd" &&
    values.fast !== undefined &&
    values.slow !== undefined &&
    values.fast >= values.slow
  )
    form = "Fast must be below slow";
  const spec: IndicatorSpec = { id: def.id, params: values };
  if (
    form === null &&
    Object.keys(fields).length === 0 &&
    others.some((o) => specKey(o) === specKey(spec))
  )
    form = "Already on the chart";
  const ok = form === null && Object.keys(fields).length === 0;
  return { fields, form, spec: ok ? spec : null };
}
