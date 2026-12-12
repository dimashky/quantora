import { useId, useRef, useState } from "react";

import {
  Button,
  Dialog,
  DialogClose,
  DialogContent,
} from "../../design/primitives";
import type { ManualDrawing, ManualDrawings } from "./useManualDrawings";

export function DrawingLabelDialog({
  drawing,
  item,
}: {
  drawing: ManualDrawings;
  item: ManualDrawing;
}) {
  const input = useRef<HTMLInputElement>(null);
  const inputId = useId();
  const [text, setText] = useState(item.label);
  const label = text.trim();
  const canSave = drawing.canWrite && label !== item.label;
  const close = () => {
    drawing.editLabel(null);
  };

  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open) close();
      }}
    >
      <DialogContent
        title="Edit drawing label"
        description="Leave the label blank to remove it."
        className="q-drawing-label-dialog"
        onOpenAutoFocus={(event) => {
          event.preventDefault();
          input.current?.focus();
          input.current?.select();
        }}
        onCloseAutoFocus={(event) => {
          event.preventDefault();
          document
            .getElementById(drawing.triggerId)
            ?.focus({ preventScroll: true });
        }}
      >
        <form
          onSubmit={(event) => {
            event.preventDefault();
            if (!canSave) return;
            drawing.save({ ...item, label }, item.id);
            close();
          }}
        >
          <label htmlFor={inputId}>Label</label>
          <input
            id={inputId}
            ref={input}
            className="q-input"
            value={text}
            maxLength={80}
            onChange={(event) => {
              setText(event.target.value);
            }}
          />
          <div className="q-drawing-label-actions">
            <DialogClose asChild>
              <Button size="compact">Cancel</Button>
            </DialogClose>
            <Button
              type="submit"
              size="compact"
              variant="primary"
              disabled={!canSave}
            >
              Save label
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}
