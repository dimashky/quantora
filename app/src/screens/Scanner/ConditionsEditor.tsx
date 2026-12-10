/** Up to four conditions, all of which must hold. Values stay text until the run. */

import { Plus, X } from "lucide-react";
import { useId } from "react";

import { Button } from "../../design/primitives";
import type { components } from "../../engine/schema";
import { type Draft, OPS, draftFrom } from "./drafts";
import { MAX_CONDITIONS } from "./presets";

type FeatureDef = components["schemas"]["FeatureDef"];

export interface ConditionsEditorProps {
  features: readonly FeatureDef[];
  drafts: readonly Draft[];
  onChange: (drafts: Draft[]) => void;
  /** What stops a run: named beside the editor. */
  problems: readonly string[];
}

export function ConditionsEditor({
  features,
  drafts,
  onChange,
  problems,
}: ConditionsEditorProps) {
  const id = useId();
  const patch = (key: number, p: Partial<Draft>) => {
    onChange(drafts.map((d) => (d.key === key ? { ...d, ...p } : d)));
  };
  const full = drafts.length >= MAX_CONDITIONS;
  return (
    <fieldset className="q-scan-conditions">
      <legend className="q-scan-label">Conditions (all must hold)</legend>
      {drafts.map((d, i) => {
        const n = i + 1;
        const unit = features.find((f) => f.id === d.feature)?.unit;
        const blank = d.value.trim() === "";
        return (
          <div
            key={d.key}
            role="group"
            aria-label={`Condition ${String(n)}`}
            className="q-scan-condition"
          >
            <select
              className="q-scan-input"
              aria-label="Feature"
              value={d.feature}
              onChange={(e) => {
                patch(d.key, { feature: e.target.value });
              }}
            >
              {features.map((f) => (
                <option key={f.id} value={f.id}>
                  {f.label}
                </option>
              ))}
            </select>
            <select
              className="q-scan-input"
              aria-label="Operator"
              value={d.op}
              onChange={(e) => {
                patch(d.key, { op: e.target.value as Draft["op"] });
              }}
            >
              {OPS.map((o) => (
                <option key={o.op} value={o.op}>
                  {o.label}
                </option>
              ))}
            </select>
            <input
              className="q-scan-input q-scan-value"
              aria-label="Value"
              aria-describedby={
                unit ? `${id}-unit-${String(d.key)}` : undefined
              }
              aria-invalid={blank}
              inputMode="decimal"
              value={d.value}
              onChange={(e) => {
                patch(d.key, { value: e.target.value });
              }}
            />
            {d.op === "between" && (
              <input
                className="q-scan-input q-scan-value"
                aria-label="Second value"
                aria-describedby={
                  unit ? `${id}-unit-${String(d.key)}` : undefined
                }
                aria-invalid={d.value2.trim() === ""}
                inputMode="decimal"
                value={d.value2}
                onChange={(e) => {
                  patch(d.key, { value2: e.target.value });
                }}
              />
            )}
            {unit !== undefined && (
              <span className="q-scan-unit" id={`${id}-unit-${String(d.key)}`}>
                {unit}
              </span>
            )}
            <Button
              icon={X}
              size="compact"
              variant="destructive"

              aria-label={`Remove condition ${String(n)}`}
              onClick={() => {
                onChange(drafts.filter((x) => x.key !== d.key));
              }}
            >
              Remove
            </Button>
          </div>
        );
      })}
      <div className="q-scan-row">
        <Button
          icon={Plus}
          disabled={full}
          aria-describedby={full ? `${id}-max` : undefined}
          onClick={() => {
            const first = features[0]?.id ?? "rel_volume";
            onChange([...drafts, draftFrom({ feature: first })]);
          }}
        >
          Add a condition
        </Button>
        {full && (
          <span id={`${id}-max`} className="q-scan-quiet">
            Up to four conditions.
          </span>
        )}
      </div>
      {problems.length > 0 && (
        <ul className="q-scan-problems">
          {problems.map((p) => (
            <li key={p}>{p}</li>
          ))}
        </ul>
      )}
    </fieldset>
  );
}
