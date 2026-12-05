/**
 * Change the theme or the up/down colours: the new look applies at once, then the engine's
 * answer keeps it (or reverts it). The next look is built from what is applied now (the
 * document root), not from the settings query, which lags the engine's answer by a refetch.
 * Settings and the command palette share this one path.
 */

import { type Appearance as Look, applyAppearance } from "../design/theme";
import { toUpDown } from "./appearance";
import { type Settings, useUpdateSettings } from "./settings";

export function useChangeAppearance() {
  const update = useUpdateSettings();
  const change = (next: Partial<Pick<Settings, "theme" | "updown">>) => {
    const root = document.documentElement;
    const before: Look = {
      theme: root.dataset.theme === "daylight" ? "daylight" : "dark",
      updown: root.dataset.updown === "cb" ? "cb" : "standard",
    };
    applyAppearance({
      theme: next.theme ?? before.theme,
      updown: next.updown ? toUpDown(next.updown) : before.updown,
    });
    update.mutate(next, {
      onError: () => {
        applyAppearance(before);
      },
    });
  };
  return { change, error: update.error, pending: update.isPending };
}
