/**
 * A confirmation before an action that removes data or stops work, on the Radix Dialog
 * primitive: focus is trapped while it is open and returns to the trigger on close.
 *
 * The confirm button names the action ("Delete AAPL and its bars"), never "OK". Cancel
 * comes first and so holds the initial focus: Return alone never confirms.
 *
 * Controlled (`open` + `onOpenChange`) or opened by a `trigger` element. Either way focus
 * returns to whatever held it when the dialog opened (Radix alone restores it only to a
 * `DialogTrigger`).
 *
 * `onConfirm` may return a promise. While it runs the dialog stays open and busy: both
 * buttons are disabled and Escape, the overlay and the close button do nothing. If it
 * rejects, the error shows inside the dialog (an engine error's message and hint verbatim)
 * and the dialog stays open; if it resolves, the dialog closes.
 *
 * When the action removes the element that opened the dialog (a delete button in the row
 * deleted), `focusAfterConfirm` names where focus goes instead after a confirmed close.
 */

import "./states.css";

import {
  type ReactElement,
  type ReactNode,
  useEffect,
  useRef,
  useState,
} from "react";

import {
  Button,
  Dialog,
  DialogClose,
  DialogContent,
  DialogTrigger,
} from "../design/primitives";
import { EngineApiError, EngineUnavailable } from "../engine/errors";
import { ErrorState, type StateError } from "./states";

export interface ConfirmDialogProps {
  /** Sentence case, a question naming the action ("Delete AAPL?"). */
  title: string;
  /** What happens, including whether it can be undone. */
  body: ReactNode;
  /** The action itself, e.g. "Delete AAPL and its bars". */
  confirmLabel: string;
  cancelLabel?: string;
  destructive?: boolean;
  onConfirm: () => void | Promise<void>;
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
  trigger?: ReactElement;
  /** Where focus goes after the action succeeded and the dialog closed. */
  focusAfterConfirm?: () => HTMLElement | null | undefined;
}

export function ConfirmDialog({
  title,
  body,
  confirmLabel,
  cancelLabel = "Cancel",
  destructive = false,
  onConfirm,
  open,
  onOpenChange,
  trigger,
  focusAfterConfirm,
}: ConfirmDialogProps) {
  const returnTo = useRef<HTMLElement | null>(null);
  const confirmed = useRef(false);
  const [innerOpen, setInnerOpen] = useState(false);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<StateError | null>(null);
  const isOpen = open ?? innerOpen;
  const contentRef = useRef<HTMLDivElement>(null);
  const confirmRef = useRef<HTMLButtonElement>(null);

  // After a failure the buttons are enabled again: put focus back on the action.
  useEffect(() => {
    if (error !== null) confirmRef.current?.focus();
  }, [error]);

  const setOpen = (next: boolean) => {
    if (open === undefined) setInnerOpen(next);
    onOpenChange?.(next);
  };
  const onDialogOpenChange = (next: boolean) => {
    if (pending && !next) return;
    if (next) setError(null);
    setOpen(next);
  };
  const confirm = async () => {
    setError(null);
    const result = onConfirm();
    if (!(result instanceof Promise)) {
      confirmed.current = true;
      setOpen(false);
      return;
    }
    // Disabling the focused button would drop focus out of the dialog: hold it on the
    // dialog itself while the action runs.
    contentRef.current?.focus();
    setPending(true);
    try {
      await result;
      setPending(false);
      confirmed.current = true;
      setOpen(false);
    } catch (err) {
      setPending(false);
      setError(toStateError(err));
    }
  };

  return (
    <Dialog open={isOpen} onOpenChange={onDialogOpenChange}>
      {trigger !== undefined && (
        <DialogTrigger asChild>{trigger}</DialogTrigger>
      )}
      <DialogContent
        title={title}
        description={body}
        role="alertdialog"
        aria-busy={pending}
        ref={contentRef}
        onOpenAutoFocus={() => {
          const active = document.activeElement;
          returnTo.current = active instanceof HTMLElement ? active : null;
          confirmed.current = false;
        }}
        onCloseAutoFocus={(e) => {
          const after = confirmed.current ? focusAfterConfirm?.() : null;
          confirmed.current = false;
          const target = after ?? returnTo.current;
          returnTo.current = null;
          if (target?.isConnected) {
            e.preventDefault();
            target.focus();
          }
        }}
      >
        {error !== null && (
          <div className="q-confirm-error">
            <ErrorState error={error} />
          </div>
        )}
        <div className="q-confirm-actions">
          <DialogClose asChild>
            <Button variant="quiet" disabled={pending}>
              {cancelLabel}
            </Button>
          </DialogClose>
          <Button
            ref={confirmRef}
            variant={destructive ? "destructive" : "default"}
            disabled={pending}
            onClick={() => {
              void confirm();
            }}
          >
            {confirmLabel}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}

/**
 * Engine errors as they are, and the shell's own sentence for a failed command (Tauri
 * rejects with a plain string, which never carries a key value). Anything else becomes a
 * plain sentence: its text may quote data.
 */
function toStateError(err: unknown): StateError {
  if (err instanceof EngineApiError || err instanceof EngineUnavailable) {
    return err;
  }
  if (typeof err === "string" && err.length > 0 && err.length <= 200) {
    return { message: err, hint: null };
  }
  return { message: "The action did not complete.", hint: null };
}
