/**
 * Applies the last used theme before React renders. The CSP forbids inline scripts, so
 * this module is the first import of main.tsx: it runs before the app's own code and
 * before the first frame the app draws, so a Daylight user never sees Night first.
 */

import { applyAppearance } from "../design/theme";
import { bootAppearance } from "./appearance";

applyAppearance(bootAppearance());
