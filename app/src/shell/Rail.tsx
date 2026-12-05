/**
 * The navigation rail: one icon button per screen.
 *
 * Keyboard: one Tab stop (the current screen, roving tabindex); arrow keys move between the
 * buttons and wrap, Home and End jump to the ends, Enter or Space opens the screen.
 */

import { type KeyboardEvent, useRef, useState } from "react";

import { Tooltip } from "../design/primitives";
import { SCREEN_LABELS, SCREENS, useUi } from "../state/ui";
import { SCREEN_ICONS } from "./icons";

const NEXT_KEYS = new Set(["ArrowDown", "ArrowRight"]);
const PREVIOUS_KEYS = new Set(["ArrowUp", "ArrowLeft"]);

export function Rail() {
  const screen = useUi((s) => s.screen);
  const setScreen = useUi((s) => s.setScreen);
  const buttons = useRef<(HTMLButtonElement | null)[]>([]);
  // The roving stop follows focus inside the rail and returns to the current screen when
  // focus leaves it.
  const [focused, setFocused] = useState<number | null>(null);
  const current = SCREENS.indexOf(screen);
  const stop = focused ?? current;

  const move = (event: KeyboardEvent<HTMLDivElement>) => {
    const last = SCREENS.length - 1;
    const from = focused ?? current;
    let to: number;
    if (NEXT_KEYS.has(event.key)) to = from === last ? 0 : from + 1;
    else if (PREVIOUS_KEYS.has(event.key)) to = from === 0 ? last : from - 1;
    else if (event.key === "Home") to = 0;
    else if (event.key === "End") to = last;
    else return;
    event.preventDefault();
    buttons.current[to]?.focus();
  };

  return (
    <nav className="q-rail" aria-label="Main">
      {/* The traffic lights' strip: part of the title row, in the page's theme. */}
      <div className="q-rail-traffic" data-tauri-drag-region />
      {/* The rail itself is always dark, in both themes. */}
      <div className="q-rail-body" data-theme="dark">
        <div
          className="q-rail-items"
          role="toolbar"
          aria-orientation="vertical"
          aria-label="Screens"
          onKeyDown={move}
          onBlur={(event) => {
            if (!event.currentTarget.contains(event.relatedTarget))
              setFocused(null);
          }}
        >
          {SCREENS.map((id, index) => {
            const label = SCREEN_LABELS[id];
            const Glyph = SCREEN_ICONS[id];
            return (
              <Tooltip key={id} content={label} side="right">
                <button
                  ref={(el) => {
                    buttons.current[index] = el;
                  }}
                  type="button"
                  className="q-rail-item q-press"
                  aria-label={label}
                  aria-current={id === screen ? "page" : undefined}
                  tabIndex={index === stop ? 0 : -1}
                  onFocus={() => {
                    setFocused(index);
                  }}
                  onClick={() => {
                    setScreen(id);
                  }}
                >
                  <Glyph />
                </button>
              </Tooltip>
            );
          })}
        </div>
        <div className="q-rail-fill" data-tauri-drag-region />
      </div>
    </nav>
  );
}
