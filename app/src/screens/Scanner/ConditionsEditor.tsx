/** Up to four conditions, all of which must hold. Values stay text until the run. */

import { Plus, X } from "lucide-react";
import { useId } from "react";

import { Button } from "../../design/primitives";
import type { components } from "../../engine/schema";
import { type Draft, OPS, draftFrom, numberValue } from "./drafts";
import { MAX_CONDITIONS } from "./presets";

type FeatureDef = components["schemas"]["FeatureDef"];

export interface ConditionsEditorProps {
  features: readonly FeatureDef[];
  drafts: readonly Draft[];
  onChange: (drafts: Draft[]) => void;
}

export function ConditionsEditor({
  features,
  drafts,
  onChange,
}: ConditionsEditorProps) {
  const id = useId();
  const patch = (key: number, p: Partial<Draft>) => {
    onChange(drafts.map((d) => (d.key === key ? { ...d, ...p } : d)));
  };
  const full = drafts.length >= MAX_CONDITIONS;
  return (
    <fieldset className="q-scan-conditions">
      <legend className="q-scan-label">
        Conditions <span className="q-scan-quiet">Match all</span>
      </legend>
      {drafts.map((d, i) => {
        const n = i + 1;
        const feature = features.find((f) => f.id === d.feature);
        const hint = [feature?.unit, feature?.description]
          .filter(Boolean)
          .join(" · ");
        const hintId = `${id}-hint-${String(d.key)}`;
        return (
          <div
            key={d.key}
            role="group"
            aria-label={`Condition ${String(n)}`}
            className="q-scan-condition"
          >
            <select
              className="q-scan-input q-input q-input--compact"
              aria-label="Feature"
              aria-describedby={hint ? hintId : undefined}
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
            <Button
              icon={X}
              size="compact"
              variant="quiet"
              aria-label={`Remove condition ${String(n)}`}
              title="Remove condition"
              onClick={() => {
                onChange(drafts.filter((x) => x.key !== d.key));
              }}
            />
            <div className="q-scan-threshold">
              <select
                className="q-scan-input q-input q-input--compact"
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
                className="q-scan-input q-scan-value q-input"
                aria-label="Value"
                aria-describedby={hint ? hintId : undefined}
                aria-invalid={numberValue(d.value) === null}
                placeholder={d.op === "between" ? "From" : "Value"}
                inputMode="decimal"
                value={d.value}
                onChange={(e) => {
                  patch(d.key, { value: e.target.value });
                }}
              />
              {d.op === "between" && (
                <input
                  className="q-scan-input q-scan-value q-input"
                  aria-label="Second value"
                  aria-describedby={hint ? hintId : undefined}
                  aria-invalid={
                    numberValue(d.value2) === null ||
                    (numberValue(d.value) ?? -Infinity) >
                      (numberValue(d.value2) ?? Infinity)
                  }
                  placeholder="To"
                  inputMode="decimal"
                  value={d.value2}
                  onChange={(e) => {
                    patch(d.key, { value2: e.target.value });
                  }}
                />
              )}
            </div>
            {hint && (
              <p className="q-scan-hint" id={hintId}>
                {hint}
              </p>
            )}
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
    </fieldset>
  );
}
