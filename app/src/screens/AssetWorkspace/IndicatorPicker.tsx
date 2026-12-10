/**
 * The toolbar's Indicators menu: add an indicator (with its registry defaults), edit the
 * parameters of one on the chart (a dialog: a menu cannot hold text fields and stay
 * keyboard operable), or remove it.
 *
 * Every spec written out is fully resolved: each parameter present, in registry order. So
 * two instances of the same indicator compare equal by `specKey`, and the engine never
 * sees an empty `params` beside a filled one.
 */

import { Check } from "lucide-react";
import { type SyntheticEvent, useId, useRef, useState } from "react";

import {
  Button,
  Dialog,
  DialogContent,
  Menu,
  MenuContent,
  MenuGroup,
  MenuItem,
  MenuLabel,
  MenuSeparator,
  MenuTrigger,
} from "../../design/primitives";
import type { Timeframe } from "../../engine/bars";
import type { IndicatorDef, IndicatorSpec } from "../../engine/indicators";
import { Chevron } from "../../shared/icons";
import { dataBlocker, isIntraday } from "./data";
import { instanceLabel } from "./indicatorSeries";
import { defaultSpec, validateParams } from "./indicatorParams";
import { MAX_INDICATORS, specKey } from "./layout";

export interface IndicatorPickerProps {
  defs: IndicatorDef[];
  selection: IndicatorSpec[];
  tf: Timeframe;
  /** The instrument's asset class: some indicators cannot run on 24/7 markets at 1m. */
  assetClass?: string | undefined;
  onChange: (next: IndicatorSpec[]) => void;
}

const FAMILIES: { id: IndicatorDef["family"]; label: string }[] = [
  { id: "trend", label: "Trend" },
  { id: "momentum", label: "Momentum" },
  { id: "volatility", label: "Volatility" },
  { id: "volume", label: "Volume" },
];

const CLUSTERS: Record<IndicatorDef["cluster"], string> = {
  trend_following: "Trend following",
  oscillator: "Oscillator",
  volatility_band: "Volatility band",
  volume_flow: "Volume flow",
};

/** Why the indicator cannot be added now, or null. */
function addBlocker(
  def: IndicatorDef,
  selection: readonly IndicatorSpec[],
  tf: Timeframe,
  assetClass: string | undefined,
): string | null {
  const keys = new Set(selection.map(specKey));
  if (keys.has(specKey(defaultSpec(def)))) return "Already on the chart";
  if (def.intraday_only && !isIntraday(tf)) return "Intraday timeframes only";
  const data = dataBlocker(def.id, tf, assetClass);
  if (data !== null) return data;
  if (selection.length >= MAX_INDICATORS)
    return `Up to ${String(MAX_INDICATORS)} indicators`;
  return null;
}

export function IndicatorPicker({
  defs,
  selection,
  tf,
  assetClass,
  onChange,
}: IndicatorPickerProps) {
  const triggerRef = useRef<HTMLButtonElement>(null);
  const [editing, setEditing] = useState<number | null>(null);
  const defOf = (id: string) => defs.find((d) => d.id === id);
  const editingSpec = editing === null ? undefined : selection[editing];
  const editingDef = editingSpec ? defOf(editingSpec.id) : undefined;

  return (
    <>
      <Menu>
        <MenuTrigger asChild>
          <Button
            ref={triggerRef}
            size="compact"
            className="q-toolbar-menu"
            aria-label={
              selection.length === 0
                ? "Indicators"
                : `Indicators: ${String(selection.length)}`
            }
          >
            Indicators
            {selection.length > 0 && (
              <span className="q-ind-count" aria-hidden="true">
                {selection.length}
              </span>
            )}
            <Chevron />
          </Button>
        </MenuTrigger>
        <MenuContent className="q-indicator-menu">
          {defs.length === 0 && <MenuLabel>No indicators available</MenuLabel>}
          {FAMILIES.map((family) => {
            const members = defs.filter((d) => d.family === family.id);
            if (members.length === 0) return null;
            return (
              <MenuGroup key={family.id}>
                <MenuLabel>{family.label}</MenuLabel>
                {members.map((def) => {
                  const reason = addBlocker(def, selection, tf, assetClass);
                  return (
                    <MenuItem
                      key={def.id}
                      className="q-radio-item"
                      aria-disabled={reason !== null || undefined}
                      data-disabled={reason !== null ? "" : undefined}
                      onSelect={(event) => {
                        // Still focusable, so the reason is read; it just does nothing.
                        if (reason !== null) {
                          event.preventDefault();
                          return;
                        }
                        onChange([...selection, defaultSpec(def)]);
                      }}
                    >
                      <span className="q-radio-label">{def.label}</span>
                      <span className="q-radio-hint">
                        {reason ?? CLUSTERS[def.cluster]}
                      </span>
                    </MenuItem>
                  );
                })}
              </MenuGroup>
            );
          })}
          {selection.length > 0 && (
            <>
              <MenuSeparator />
              <MenuLabel>On the chart</MenuLabel>
              {selection.map((spec, index) => {
                const def = defOf(spec.id);
                const label = instanceLabel(spec, def);
                const hidden =
                  (def?.intraday_only === true && !isIntraday(tf)) ||
                  dataBlocker(spec.id, tf, assetClass) !== null
                    ? "Not drawn on this timeframe"
                    : null;
                return (
                  <MenuGroup key={specKey(spec)} className="q-ind-instance">
                    {def !== undefined && def.params.length > 0 && (
                      <MenuItem
                        aria-label={`Edit ${label}`}
                        onSelect={() => {
                          setEditing(index);
                        }}
                      >
                        <span className="q-radio-label">{label}</span>
                        <span className="q-radio-hint">{hidden ?? "Edit"}</span>
                      </MenuItem>
                    )}
                    <MenuItem
                      aria-label={`Remove ${label}`}
                      onSelect={() => {
                        onChange(selection.filter((_, i) => i !== index));
                      }}
                    >
                      <span className="q-radio-label">
                        {def !== undefined && def.params.length > 0
                          ? "Remove"
                          : `Remove ${label}`}
                      </span>
                    </MenuItem>
                  </MenuGroup>
                );
              })}
            </>
          )}
        </MenuContent>
      </Menu>
      <Dialog
        open={editingSpec !== undefined && editingDef !== undefined}
        onOpenChange={(open) => {
          if (!open) setEditing(null);
        }}
      >
        {editingSpec && editingDef && editing !== null && (
          <DialogContent
            title={`${editingDef.label} settings`}
            className="q-ind-dialog"
            onCloseAutoFocus={(event) => {
              event.preventDefault();
              triggerRef.current?.focus();
            }}
          >
            <ParamForm
              key={specKey(editingSpec)}
              def={editingDef}
              spec={editingSpec}
              others={selection.filter((_, i) => i !== editing)}
              onApply={(next) => {
                onChange(selection.map((s, i) => (i === editing ? next : s)));
                setEditing(null);
              }}
              onCancel={() => {
                setEditing(null);
              }}
            />
          </DialogContent>
        )}
      </Dialog>
    </>
  );
}

function ParamForm({
  def,
  spec,
  others,
  onApply,
  onCancel,
}: {
  def: IndicatorDef;
  spec: IndicatorSpec;
  others: readonly IndicatorSpec[];
  onApply: (spec: IndicatorSpec) => void;
  onCancel: () => void;
}) {
  const uid = useId();
  const [raw, setRaw] = useState<Record<string, string>>(() =>
    Object.fromEntries(
      def.params.map((p) => [p.name, String(spec.params[p.name] ?? p.default)]),
    ),
  );
  const check = validateParams(def, raw, others);
  const submit = (event: SyntheticEvent) => {
    event.preventDefault();
    if (check.spec) onApply(check.spec);
  };
  return (
    <form className="q-ind-form" onSubmit={submit} noValidate>
      {def.params.map((p) => {
        const error = check.fields[p.name];
        const errorId = `${uid}-${p.name}`;
        return (
          <div key={p.name} className="q-ind-field">
            <label htmlFor={errorId + "-in"}>{p.name}</label>
            <input
              id={errorId + "-in"}
              type="number"
              inputMode="decimal"
              step={p.kind === "int" ? 1 : "any"}
              min={p.min}
              max={p.max}
              value={raw[p.name] ?? ""}
              aria-invalid={
                error !== undefined || check.form !== null || undefined
              }
              aria-describedby={error !== undefined ? errorId : undefined}
              onChange={(event) => {
                setRaw({ ...raw, [p.name]: event.target.value });
              }}
            />
            {error !== undefined && (
              <p id={errorId} className="q-ind-error" role="alert">
                {error}
              </p>
            )}
          </div>
        );
      })}
      {check.form !== null && (
        <p className="q-ind-error" role="alert">
          {check.form}
        </p>
      )}
      <div className="q-ind-actions">
        <Button type="button" onClick={onCancel}>
          Cancel
        </Button>
        <Button
          icon={Check}
          variant="primary"
          type="submit"
          disabled={check.spec === null}
        >
          Apply
        </Button>
      </div>
    </form>
  );
}
