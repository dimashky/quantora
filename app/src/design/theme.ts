import type { ThemeName, UpDown } from "./tokens";

export interface Appearance {
  theme: ThemeName;
  updown: UpDown;
}

export const DEFAULT_APPEARANCE: Appearance = {
  theme: "dark",
  updown: "standard",
};

/**
 * Applies the theme and up/down colours to the document root, where theme.css
 * reads them. index.html already carries the dark default so the first paint is Night.
 */
export function applyAppearance(
  { theme, updown }: Appearance,
  root: HTMLElement = document.documentElement,
): void {
  root.dataset.theme = theme;
  if (updown === "cb") {
    root.dataset.updown = "cb";
  } else {
    delete root.dataset.updown;
  }
}
