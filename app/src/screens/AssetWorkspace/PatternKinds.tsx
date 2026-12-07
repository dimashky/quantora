/**
 * One switch per kind of chart pattern, grouped, with an "All" and a "None" button for each
 * group. Native checkboxes in native fieldsets, so each switch is a checkbox that reads
 * "checked" or "not checked" and each group is a named group, and the Tab and Space keys work
 * as they do everywhere. A switch only chooses what is looked for and drawn: it says nothing
 * about the kind.
 */

import { Button } from "../../design/primitives";
import {
  KIND_NAMES,
  PATTERN_GROUPS,
  PATTERN_KINDS,
  type PatternKind,
} from "./patternLines";

export interface PatternKindsProps {
  /** The kinds that are on. */
  enabled: readonly PatternKind[];
  onChange: (next: readonly PatternKind[]) => void;
}

/** `Double top`: a kind's name with a capital. */
function title(kind: PatternKind): string {
  const name = KIND_NAMES[kind];
  return name.charAt(0).toUpperCase() + name.slice(1);
}

export function PatternKinds({ enabled, onChange }: PatternKindsProps) {
  const on = new Set<PatternKind>(enabled);
  const set = (kinds: readonly PatternKind[], value: boolean) => {
    const next = new Set(on);
    for (const k of kinds) {
      if (value) next.add(k);
      else next.delete(k);
    }
    onChange(PATTERN_KINDS.filter((k) => next.has(k)));
  };
  return (
    <div className="q-kinds">
      {PATTERN_GROUPS.map((group) => {
        const count = group.kinds.filter((k) => on.has(k)).length;
        return (
          <fieldset key={group.id} className="q-kinds-group">
            <legend>{group.label}</legend>
            <span className="q-kinds-all">
              <Button
                variant="quiet"
                aria-label={`Switch on all: ${group.label}`}
                onClick={() => {
                  set(group.kinds, true);
                }}
              >
                All
              </Button>
              <Button
                variant="quiet"
                aria-label={`Switch off all: ${group.label}`}
                onClick={() => {
                  set(group.kinds, false);
                }}
              >
                None
              </Button>
              <span className="q-ev-note" aria-hidden="true">
                {`${String(count)} of ${String(group.kinds.length)} on`}
              </span>
            </span>
            {group.kinds.map((kind) => (
              <label key={kind} className="q-kinds-item">
                <input
                  type="checkbox"
                  checked={on.has(kind)}
                  onChange={(event) => {
                    set([kind], event.target.checked);
                  }}
                />
                {title(kind)}
              </label>
            ))}
          </fieldset>
        );
      })}
    </div>
  );
}
