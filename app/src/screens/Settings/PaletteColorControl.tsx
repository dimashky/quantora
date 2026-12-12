import { useId, useState } from "react";

import {
  normalizeHex,
  PALETTE_PRESETS,
  paletteHex,
  type PaletteRole,
} from "../../design/paletteColors";
import { Button } from "../../design/primitives";
import { saveColor, storedColor } from "../../shared/appearance";

export function PaletteColorControl({
  id,
  label,
  role,
  defaultLabel,
  defaultHex,
  disabled,
}: {
  id: string;
  label: string;
  role: PaletteRole;
  defaultLabel: string;
  defaultHex: string;
  disabled?: boolean;
}) {
  const descriptionId = useId();
  const errorId = useId();
  const [choice, setChoice] = useState(() => storedColor(role));
  const [draft, setDraft] = useState<string | null>(null);
  const [problem, setProblem] = useState<"hex" | "storage" | null>(null);

  const custom = draft !== null || choice.startsWith("#");
  const appliedHex = paletteHex(role, choice) ?? defaultHex;
  const text = draft ?? appliedHex;
  const preview = normalizeHex(text) ?? appliedHex;
  const updateDraft = (next: string) => {
    setDraft(next);
    setProblem(null);
  };
  const apply = (next: string) => {
    if (saveColor(role, next)) {
      setChoice(next);
      setDraft(null);
      setProblem(null);
    } else {
      setProblem("storage");
    }
  };

  return (
    <div className="q-palette-control">
      <div className="q-palette-picker">
        <span
          className="q-palette-swatch"
          style={{
            backgroundColor:
              role === "accent" ? "var(--q-primary)" : "var(--q-rise)",
          }}
          aria-hidden="true"
        />
        <select
          id={id}
          className="q-input q-select"
          value={custom ? "custom" : choice}
          disabled={disabled}
          aria-describedby={disabled ? descriptionId : undefined}
          onChange={(event) => {
            const next = event.currentTarget.value;
            if (next === "custom") updateDraft(appliedHex);
            else apply(next);
          }}
        >
          <option value="default">{defaultLabel}</option>
          {PALETTE_PRESETS[role].map(({ id, label }) => (
            <option key={id} value={id}>
              {label}
            </option>
          ))}
          <option value="custom">Custom</option>
        </select>
      </div>
      {disabled ? (
        <p id={descriptionId} className="q-settings-note q-workspace-note">
          The colour-blind safe palette uses blue for upward moves.
        </p>
      ) : (
        custom && (
          <form
            className="q-palette-picker"
            onSubmit={(event) => {
              event.preventDefault();
              const hex = normalizeHex(text);
              if (hex) apply(hex);
              else setProblem("hex");
            }}
          >
            <input
              type="color"
              className="q-palette-native"
              aria-label={`Pick custom ${label.toLowerCase()}`}
              value={preview}
              onChange={(event) => {
                updateDraft(event.currentTarget.value);
              }}
            />
            <input
              type="text"
              className="q-input q-palette-hex"
              aria-label={`${label} hex code`}
              aria-invalid={problem === "hex"}
              aria-describedby={problem === "hex" ? errorId : undefined}
              autoComplete="off"
              spellCheck={false}
              value={text}
              onChange={(event) => {
                updateDraft(event.currentTarget.value);
              }}
            />
            <Button
              type="submit"
              variant="primary"
              disabled={normalizeHex(text) === choice}
            >
              Apply
            </Button>
          </form>
        )
      )}
      {problem !== null && (
        <p id={errorId} className="q-settings-problem" role="alert">
          {problem === "hex"
            ? "Enter a hex colour such as #5795ee."
            : "Quantora couldn't save this colour on this device."}
        </p>
      )}
    </div>
  );
}
