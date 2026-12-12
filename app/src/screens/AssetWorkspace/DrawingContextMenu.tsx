import * as DropdownMenu from "@radix-ui/react-dropdown-menu";
import { useRef } from "react";

import {
  Menu,
  MenuContent,
  MenuItem,
  MenuTrigger,
} from "../../design/primitives";
import { DrawingColorMenu } from "./DrawingColorMenu";
import type { ManualDrawing, ManualDrawings } from "./useManualDrawings";

export interface DrawingContextTarget {
  id: string;
  key: string;
  x: number;
  y: number;
}

export function DrawingContextMenu({
  target,
  item,
  drawing,
  onClose,
}: {
  target: DrawingContextTarget;
  item: ManualDrawing;
  drawing: ManualDrawings;
  onClose: () => void;
}) {
  const skipFocusRestore = useRef(false);

  return (
    <Menu
      open
      modal={false}
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
    >
      <DropdownMenu.Portal>
        <MenuTrigger
          className="q-drawing-context-anchor"
          style={{ left: target.x, top: target.y }}
          tabIndex={-1}
          aria-hidden="true"
        />
      </DropdownMenu.Portal>
      <MenuContent
        className="q-drawing-context-menu"
        aria-label="Drawing actions"
        collisionPadding={8}
        sideOffset={0}
        onInteractOutside={() => {
          skipFocusRestore.current = true;
        }}
        onCloseAutoFocus={(event) => {
          event.preventDefault();
          if (!skipFocusRestore.current)
            document
              .getElementById(drawing.triggerId)
              ?.focus({ preventScroll: true });
        }}
      >
        <DrawingColorMenu
          current={item.color}
          label="Color"
          disabled={!drawing.canWrite}
          menuClass="q-drawing-context-menu"
          onChange={(color) => {
            drawing.save({ ...item, color }, item.id);
          }}
        />
        <MenuItem
          disabled={!drawing.canWrite}
          onSelect={() => {
            skipFocusRestore.current = true;
            drawing.editLabel(item.id);
          }}
        >
          Edit label
        </MenuItem>
        <MenuItem
          disabled={!drawing.canWrite}
          onSelect={() => {
            drawing.save(null, item.id);
          }}
        >
          Delete
        </MenuItem>
      </MenuContent>
    </Menu>
  );
}
