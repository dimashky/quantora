/** Whether the command palette is open, and which element to give focus back to. */

import { create } from "zustand";

interface PaletteState {
  open: boolean;
  /** The element focused when the palette opened. */
  returnTo: HTMLElement | null;
  show: () => void;
  hide: () => void;
  toggle: () => void;
}

export const usePalette = create<PaletteState>()((set, get) => ({
  open: false,
  returnTo: null,
  show: () => {
    if (get().open) return;
    const active = document.activeElement;
    set({
      open: true,
      returnTo:
        active instanceof HTMLElement && active !== document.body
          ? active
          : null,
    });
  },
  hide: () => {
    set({ open: false });
  },
  toggle: () => {
    if (get().open) get().hide();
    else get().show();
  },
}));

function isMac(): boolean {
  return /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent);
}

/** A dialog other than the palette is open (a confirmation, Add a symbol). */
function otherDialogOpen(): boolean {
  return (
    document.querySelector(
      '[role="dialog"]:not(.q-palette), [role="alertdialog"]',
    ) !== null
  );
}

/**
 * ⌘K toggles the palette from anywhere; Ctrl+K off macOS. On macOS Ctrl+K is left alone:
 * in a text field it deletes to the end of the line. A held key does not toggle it again,
 * and it does not open over another dialog. Returns the remover.
 */
export function installPaletteShortcut(
  target: Window = window,
  { mac = isMac() }: { mac?: boolean } = {},
): () => void {
  const onKeyDown = (e: KeyboardEvent) => {
    if (e.key.toLowerCase() !== "k" || e.altKey || e.shiftKey) return;
    if (mac ? !e.metaKey || e.ctrlKey : !e.ctrlKey || e.metaKey) return;
    const palette = usePalette.getState();
    if (!palette.open && otherDialogOpen()) return;
    e.preventDefault();
    if (e.repeat) return;
    palette.toggle();
  };
  target.addEventListener("keydown", onKeyDown);
  return () => {
    target.removeEventListener("keydown", onKeyDown);
  };
}
