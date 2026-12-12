/**
 * Theme and up/down colours, driven by the engine's settings.
 *
 * The engine stores `theme` ("dark" | "daylight") and `updown` ("standard" | "colorblind");
 * "colorblind" is the blue/orange pair. The last applied values are mirrored to
 * localStorage so the next launch paints the right theme before the settings arrive.
 */

import { useEffect } from "react";

import {
  applyPaletteColor,
  paletteHex,
  type PaletteRole,
} from "../design/paletteColors";
import {
  type Appearance,
  DEFAULT_APPEARANCE,
  applyAppearance,
} from "../design/theme";
import { THEMES, type ThemeName, type UpDown } from "../design/tokens";
import { useSettings } from "./settings";

export const THEME_KEY = "quantora.theme";
export const UPDOWN_KEY = "quantora.updown";

export function toUpDown(engineValue: string): UpDown {
  return engineValue === "colorblind" ? "cb" : "standard";
}

function isTheme(value: unknown): value is ThemeName {
  return (THEMES as readonly unknown[]).includes(value);
}

function storage(): Storage | null {
  try {
    return typeof localStorage === "undefined" ? null : localStorage;
  } catch {
    return null; // storage can be blocked
  }
}

export function storedColor(role: PaletteRole): string {
  try {
    const choice = storage()?.getItem(`quantora.color.${role}`);
    return choice && paletteHex(role, choice) ? choice : "default";
  } catch {
    return "default";
  }
}

export function saveColor(role: PaletteRole, choice: string): boolean {
  if (choice !== "default" && !paletteHex(role, choice)) return false;
  try {
    const store = storage();
    if (!store) return false;
    const key = `quantora.color.${role}`;
    if (choice === "default") store.removeItem(key);
    else store.setItem(key, choice);
  } catch {
    return false;
  }
  applyPaletteColor(role, choice);
  return true;
}

export function systemTheme(): ThemeName {
  if (
    typeof window !== "undefined" &&
    typeof window.matchMedia === "function" &&
    window.matchMedia("(prefers-color-scheme: light)").matches
  ) {
    return "daylight";
  }
  return DEFAULT_APPEARANCE.theme;
}

/** What to show before the settings load: the last applied look, else the system's. */
export function bootAppearance(): Appearance {
  const store = storage();
  const theme = store?.getItem(THEME_KEY);
  const updown = store?.getItem(UPDOWN_KEY);
  return {
    theme: isTheme(theme) ? theme : systemTheme(),
    updown: updown === "cb" ? "cb" : "standard",
  };
}

function remember({ theme, updown }: Appearance): void {
  const store = storage();
  if (!store) return;
  try {
    store.setItem(THEME_KEY, theme);
    store.setItem(UPDOWN_KEY, updown);
  } catch {
    // a full or blocked store only costs the next launch a brief flash
  }
}

/** Mount once. Follows `settings.theme` and `settings.updown` without a reload. */
export function useAppearance(): void {
  const settings = useSettings().data;
  const theme = settings?.theme;
  const updown = settings?.updown;
  useEffect(() => {
    if (theme === undefined || updown === undefined) {
      applyAppearance(bootAppearance());
      return;
    }
    const next: Appearance = { theme, updown: toUpDown(updown) };
    applyAppearance(next);
    remember(next);
  }, [theme, updown]);
}
