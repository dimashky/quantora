/**
 * The desktop app's native open and save dialogs (the shell's `tauri-plugin-dialog`,
 * granted `dialog:allow-open` and `dialog:allow-save`). Called through the plugin's own
 * commands, so no extra JS package is needed. Paths come back as strings, or null when the
 * dialog is dismissed. Only the desktop app has them: under the browser harness
 * (`isTauri()` false) screens offer a plain path field instead (ruling R16).
 */

import { invoke, isTauri } from "@tauri-apps/api/core";

export interface FileFilter {
  name: string;
  extensions: string[];
}

export function hasNativeDialogs(): boolean {
  return isTauri();
}

/** One existing file, or null when the dialog is dismissed. */
export async function chooseFile(
  title: string,
  filters: FileFilter[],
): Promise<string | null> {
  const picked = await invoke<string | null>("plugin:dialog|open", {
    options: { title, filters, multiple: false, directory: false },
  });
  return typeof picked === "string" ? picked : null;
}

/** Where to save a new file, or null when the dialog is dismissed. */
export async function chooseSavePath(
  title: string,
  defaultPath: string,
  filters: FileFilter[],
): Promise<string | null> {
  const picked = await invoke<string | null>("plugin:dialog|save", {
    options: { title, defaultPath, filters },
  });
  return typeof picked === "string" ? picked : null;
}
