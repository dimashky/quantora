import * as DropdownMenu from "@radix-ui/react-dropdown-menu";
import { ChevronRight } from "lucide-react";

import { cssVarName } from "../../design/tokens";
import { Check } from "../../shared/icons";
import { DRAWING_COLORS, type DrawingColor } from "./drawings";

const COLORS = Object.keys(DRAWING_COLORS) as DrawingColor[];

export function DrawingColorMenu({
  current,
  label,
  disabled,
  onChange,
  menuClass = "q-drawing-menu",
}: {
  current: DrawingColor;
  label: string;
  disabled: boolean;
  onChange: (color: DrawingColor) => void;
  menuClass?: string;
}) {
  return (
    <DropdownMenu.Sub>
      <DropdownMenu.SubTrigger
        className="q-menu-item q-drawing-tool-item"
        disabled={disabled}
      >
        {label}
        <span className="q-drawing-color-indicator" aria-hidden="true">
          <span
            className="q-drawing-color-swatch"
            style={{
              background: `var(${cssVarName(DRAWING_COLORS[current])})`,
            }}
          />
          <ChevronRight size={14} />
        </span>
      </DropdownMenu.SubTrigger>
      <DropdownMenu.Portal>
        <DropdownMenu.SubContent
          className={`q-menu ${menuClass}`}
          sideOffset={4}
        >
          <DropdownMenu.RadioGroup
            value={current}
            onValueChange={(value) => {
              const color = COLORS.find((name) => name === value);
              if (color && color !== current) onChange(color);
            }}
          >
            {COLORS.map((color) => (
              <DropdownMenu.RadioItem
                className="q-menu-item q-drawing-color-option"
                key={color}
                value={color}
              >
                <span
                  className="q-drawing-color-swatch"
                  style={{
                    background: `var(${cssVarName(DRAWING_COLORS[color])})`,
                  }}
                  aria-hidden="true"
                />
                {color.charAt(0).toUpperCase() + color.slice(1)}
                <DropdownMenu.ItemIndicator className="q-radio-check">
                  <Check />
                </DropdownMenu.ItemIndicator>
              </DropdownMenu.RadioItem>
            ))}
          </DropdownMenu.RadioGroup>
        </DropdownMenu.SubContent>
      </DropdownMenu.Portal>
    </DropdownMenu.Sub>
  );
}
