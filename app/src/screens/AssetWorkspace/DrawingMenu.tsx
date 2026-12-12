import { Pencil } from "lucide-react";
import { useEffect, useLayoutEffect, useRef, useState } from "react";

import {
  Button,
  Menu,
  MenuContent,
  MenuItem,
  MenuLabel,
  MenuSeparator,
  MenuTrigger,
} from "../../design/primitives";
import { DrawingColorMenu } from "./DrawingColorMenu";
import {
  TOOL_LABELS,
  type ManualDrawings,
  type Tool,
} from "./useManualDrawings";

const SHORTCUTS = {
  trend: "T",
  level: "H",
  rectangle: "R",
  fibonacci: "F",
  ruler: "M",
} as const satisfies Record<Tool, string>;

const TOOLS = Object.keys(SHORTCUTS) as Tool[];

function shortcutLetter(event: KeyboardEvent): string {
  // Option can produce a symbol, even though the user pressed a letter key.
  return /^[a-z]$/i.test(event.key)
    ? event.key.toUpperCase()
    : event.code.startsWith("Key")
      ? event.code.slice(3)
      : "";
}

export function DrawingMenu({ drawing }: { drawing: ManualDrawings }) {
  const focusChart = useRef(false);
  const latest = useRef(drawing);
  const [open, setOpen] = useState(false);
  const selected = drawing.selectedDrawing;
  const mac = /Mac|iPhone|iPad/.test(navigator.userAgent);
  const modifier = mac ? "⌥" : "Alt+";

  useLayoutEffect(() => {
    latest.current = drawing;
  });
  useEffect(() => {
    const keyDown = (event: KeyboardEvent) => {
      if (
        event.defaultPrevented ||
        event.repeat ||
        event.isComposing ||
        event.getModifierState("AltGraph")
      )
        return;
      const state = latest.current;
      if (!state.ready) return;
      const unmodified = !event.ctrlKey && !event.metaKey && !event.shiftKey;
      const option = event.altKey && !event.metaKey && !event.ctrlKey;
      const letter = shortcutLetter(event);
      const tool =
        option && !event.shiftKey
          ? TOOLS.find((candidate) => SHORTCUTS[candidate] === letter)
          : undefined;
      const deleting =
        unmodified &&
        !event.altKey &&
        (event.key === "Delete" || event.key === "Backspace");
      const control = !mac && !event.altKey && event.ctrlKey && !event.metaKey;
      let action: (() => void) | undefined;
      if ((option || control) && letter === "Z")
        action = event.shiftKey ? state.redo : state.undo;
      else if (control && !event.shiftKey && letter === "Y")
        action = state.redo;
      else if (deleting) action = state.deleteSelected;
      else if (tool && (tool === "ruler" || state.canWrite)) {
        action = () => {
          state.choose(tool);
        };
      }
      if (!action) return;
      const target = event.target;
      if (!(target instanceof Element)) return;
      if (
        (target instanceof HTMLElement && target.isContentEditable) ||
        target.closest(
          'input, textarea, select, [role="textbox"], [role="combobox"], [role="listbox"]',
        ) ||
        document.querySelector('[role="dialog"], [role="alertdialog"]')
      )
        return;
      const menu = target.closest('[role="menu"]');
      if (menu && !menu.classList.contains("q-drawing-menu")) return;

      event.preventDefault();
      if (menu) {
        focusChart.current = tool !== undefined;
        setOpen(false);
      }
      action();
    };
    window.addEventListener("keydown", keyDown);
    return () => {
      window.removeEventListener("keydown", keyDown);
    };
  }, [mac]);

  return (
    <Menu open={open} onOpenChange={setOpen}>
      <MenuTrigger asChild>
        <Button
          id={drawing.triggerId}
          size="compact"
          icon={Pencil}
          className="q-draw-trigger"
          aria-label={
            drawing.tool ? `Draw · ${TOOL_LABELS[drawing.tool]}` : "Draw"
          }
          data-active={drawing.tool ? "" : undefined}
          disabled={!drawing.ready}
        >
          <span>Draw</span>
        </Button>
      </MenuTrigger>
      <MenuContent
        className="q-drawing-menu"
        onCloseAutoFocus={(event) => {
          if (focusChart.current) event.preventDefault();
          focusChart.current = false;
        }}
      >
        <MenuItem
          onSelect={() => {
            drawing.choose(null);
          }}
        >
          Cursor
        </MenuItem>
        {TOOLS.map((tool) => (
          <MenuItem
            key={tool}
            className="q-drawing-tool-item"
            aria-keyshortcuts={`Alt+${SHORTCUTS[tool]}`}
            textValue={TOOL_LABELS[tool]}
            disabled={tool !== "ruler" && !drawing.canWrite}
            onSelect={() => {
              focusChart.current = true;
              drawing.choose(tool);
            }}
          >
            {TOOL_LABELS[tool]}
            <kbd aria-hidden="true">
              {modifier}
              {SHORTCUTS[tool]}
            </kbd>
          </MenuItem>
        ))}
        <MenuSeparator />
        <MenuItem
          className="q-drawing-tool-item"
          aria-keyshortcuts={mac ? "Alt+Z" : "Alt+Z Control+Z"}
          textValue="Undo drawing change"
          disabled={!drawing.undo}
          onSelect={drawing.undo}
        >
          Undo drawing change
          <kbd aria-hidden="true">{mac ? "⌥Z" : "Alt+Z"}</kbd>
        </MenuItem>
        <MenuItem
          className="q-drawing-tool-item"
          aria-keyshortcuts={
            mac ? "Alt+Shift+Z" : "Alt+Shift+Z Control+Shift+Z Control+Y"
          }
          textValue="Redo drawing change"
          disabled={!drawing.redo}
          onSelect={drawing.redo}
        >
          Redo drawing change
          <kbd aria-hidden="true">{mac ? "⌥⇧Z" : "Alt+Shift+Z"}</kbd>
        </MenuItem>
        <MenuItem onSelect={drawing.toggleHidden}>
          {drawing.hidden ? "Show manual drawings" : "Hide manual drawings"}
        </MenuItem>
        {selected && (
          <DrawingColorMenu
            current={selected.color}
            label="Drawing color"
            disabled={!drawing.canWrite}
            onChange={(color) => {
              drawing.save({ ...selected, color }, selected.id);
            }}
          />
        )}
        {selected && (
          <MenuItem
            disabled={!drawing.canWrite}
            onSelect={() => {
              focusChart.current = true;
              drawing.editLabel(selected.id);
            }}
          >
            Edit label
          </MenuItem>
        )}
        {drawing.selectedDrawing && (
          <MenuItem
            className="q-drawing-tool-item"
            aria-keyshortcuts="Delete Backspace"
            textValue="Delete selected drawing"
            disabled={!drawing.deleteSelected}
            onSelect={drawing.deleteSelected}
          >
            Delete selected drawing
            <kbd aria-hidden="true">{mac ? "⌫" : "Del"}</kbd>
          </MenuItem>
        )}
        <MenuLabel>Manage drawings</MenuLabel>
        {drawing.items.length === 0 && (
          <MenuLabel>
            {drawing.loading
              ? "Loading drawings…"
              : drawing.error
                ? "Drawings unavailable"
                : "No saved drawings"}
          </MenuLabel>
        )}
        {drawing.items.map((item, index) => (
          <MenuItem
            key={item.id}
            className="q-drawing-list-item"
            textValue={item.label || TOOL_LABELS[item.shape]}
            onSelect={() => {
              if (drawing.hidden) drawing.toggleHidden();
              else drawing.choose(null);
              drawing.select(item.id);
            }}
          >
            <span>
              {TOOL_LABELS[item.shape]} {index + 1}
              {item.id === drawing.selected ? " · Selected" : ""}
            </span>
            {item.label && (
              <span className="q-drawing-list-label">{item.label}</span>
            )}
          </MenuItem>
        ))}
      </MenuContent>
    </Menu>
  );
}
