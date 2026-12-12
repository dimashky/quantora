/**
 * Applies the last used theme before React renders. The CSP forbids inline scripts, so
 * this module is the first import of main.tsx: it runs before the app's own code and
 * before the first frame the app draws, so a Daylight user never sees Night first.
 */

import { applyPaletteColor } from "../design/paletteColors";
import { applyAppearance } from "../design/theme";
import { bootAppearance, storedColor } from "./appearance";

applyAppearance(bootAppearance());
applyPaletteColor("accent", storedColor("accent"));
applyPaletteColor("rise", storedColor("rise"));
