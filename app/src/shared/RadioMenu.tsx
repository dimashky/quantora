/**
 * A menu that picks one value (timeframe, source), styled like the shared Menu. The
 * current value carries a check and `aria-checked`.
 */

import * as MenuPrimitive from "@radix-ui/react-dropdown-menu";
import type { ReactElement, ReactNode } from "react";

import { MenuContent, MenuLabel } from "../design/primitives";
import { Check } from "./icons";

export interface RadioOption<T extends string> {
  value: T;
  label: ReactNode;
  /** Quiet words after the label, such as "Not synced". */
  hint?: string | undefined;
}

export interface RadioMenuProps<T extends string> {
  label: string;
  value: T;
  options: readonly RadioOption<T>[];
  onChange: (value: T) => void;
  trigger: ReactElement;
  emptyLabel: string;
}

export function RadioMenu<T extends string>({
  label,
  value,
  options,
  onChange,
  trigger,
  emptyLabel,
}: RadioMenuProps<T>) {
  return (
    <MenuPrimitive.Root>
      <MenuPrimitive.Trigger asChild>{trigger}</MenuPrimitive.Trigger>
      <MenuContent>
        <MenuLabel>{label}</MenuLabel>
        {options.length === 0 && <MenuLabel>{emptyLabel}</MenuLabel>}
        <MenuPrimitive.RadioGroup
          value={value}
          onValueChange={(v) => {
            const hit = options.find((o) => o.value === v);
            if (hit) onChange(hit.value);
          }}
        >
          {options.map((o) => (
            <MenuPrimitive.RadioItem
              key={o.value}
              value={o.value}
              className="q-menu-item q-radio-item"
            >
              <span className="q-radio-label">
                {o.label}
                {o.hint !== undefined && (
                  <span className="q-radio-hint">{o.hint}</span>
                )}
              </span>
              <MenuPrimitive.ItemIndicator className="q-radio-check">
                <Check />
              </MenuPrimitive.ItemIndicator>
            </MenuPrimitive.RadioItem>
          ))}
        </MenuPrimitive.RadioGroup>
      </MenuContent>
    </MenuPrimitive.Root>
  );
}
