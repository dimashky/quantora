/**
 * The command palette's commands, built from a context of what is on screen and the ways to
 * change it. Pure: nothing here reads a store or calls the engine, so the groups can be
 * checked without rendering.
 */

import type { Timeframe } from "../engine/bars";
import type { components } from "../engine/schema";
import type { NetworkMode } from "../shell/labels";
import type { DataTab } from "../state/dataTab";
import {
  type AssetShown,
  SCREEN_LABELS,
  SCREENS,
  type Screen,
} from "../state/ui";

export type SymbolHit = components["schemas"]["SymbolHit"];

export const GROUPS = [
  "Go to",
  "Symbols",
  "Timeframe",
  "Actions",
  "Mode",
  "Appearance",
] as const;
export type Group = (typeof GROUPS)[number];

export interface Command {
  id: string;
  label: string;
  group: Group;
  /** Extra words the search matches besides the label. */
  keywords?: string[];
  /** A rejection keeps the palette open and shows the error. */
  run: () => void | Promise<void>;
  /** Shown to the right of the label. */
  hint?: string;
}

export interface PaletteContext {
  screen: Screen;
  asset: AssetShown | null;
  symbols: readonly SymbolHit[];
  networkMode: NetworkMode | undefined;
  theme: "dark" | "daylight";
  updown: "standard" | "colorblind";
  goTo: (screen: Screen) => void;
  openSymbol: (hit: SymbolHit) => Promise<void>;
  setTimeframe: (tf: Timeframe) => void;
  sync: (asset: AssetShown) => Promise<void>;
  openData: (tab: DataTab, instrumentId?: number) => void;
  setMode: (mode: NetworkMode) => Promise<void>;
  setTheme: (theme: "dark" | "daylight") => void;
  setUpdown: (updown: "standard" | "colorblind") => void;
}

const MODE_LABELS: Readonly<Record<NetworkMode, string>> = {
  offline: "Offline",
  sync: "Sync",
  hybrid: "Hybrid",
};

export function symbolLabel(hit: SymbolHit): string {
  return hit.name ? `${hit.symbol} ${hit.name}` : hit.symbol;
}

export function commands(ctx: PaletteContext): Command[] {
  const out: Command[] = [];

  for (const screen of SCREENS) {
    out.push({
      id: `go:${screen}`,
      label: SCREEN_LABELS[screen],
      group: "Go to",
      keywords: ["open", "screen"],
      run: () => {
        ctx.goTo(screen);
      },
    });
  }

  for (const hit of ctx.symbols) {
    out.push({
      id: `symbol:${hit.provider}:${hit.provider_symbol}`,
      label: symbolLabel(hit),
      group: "Symbols",
      keywords: [hit.provider_symbol],
      run: () => ctx.openSymbol(hit),
    });
  }

  const { asset } = ctx;
  if (ctx.screen === "asset" && asset) {
    for (const tf of asset.timeframes) {
      out.push({
        id: `tf:${tf}`,
        label: tf,
        group: "Timeframe",
        keywords: ["timeframe", "interval"],
        ...(tf === asset.tf ? { hint: "Current" } : {}),
        run: () => {
          ctx.setTimeframe(tf);
        },
      });
    }
    out.push({
      id: "action:sync",
      label: `Sync ${asset.symbol} ${asset.tf}`,
      group: "Actions",
      keywords: ["fetch", "download", "update"],
      run: () => ctx.sync(asset),
    });
  }
  out.push(
    {
      id: "action:import",
      label: "Import a file",
      group: "Actions",
      keywords: ["csv", "parquet", "load"],
      run: () => {
        ctx.openData("import", asset?.instrumentId);
      },
    },
    {
      id: "action:export",
      label: "Export…",
      group: "Actions",
      keywords: ["save", "csv", "parquet", "download"],
      run: () => {
        ctx.openData("export", asset?.instrumentId);
      },
    },
  );

  for (const mode of ["offline", "sync", "hybrid"] as const) {
    out.push({
      id: `mode:${mode}`,
      label: `Switch to ${MODE_LABELS[mode]} mode`,
      group: "Mode",
      keywords: ["network"],
      ...(mode === ctx.networkMode ? { hint: "Current" } : {}),
      run: () => ctx.setMode(mode),
    });
  }

  out.push(
    ctx.theme === "dark"
      ? {
          id: "look:theme",
          label: "Use Daylight theme",
          group: "Appearance",
          keywords: ["light", "theme"],
          run: () => {
            ctx.setTheme("daylight");
          },
        }
      : {
          id: "look:theme",
          label: "Use Dark theme",
          group: "Appearance",
          keywords: ["night", "theme"],
          run: () => {
            ctx.setTheme("dark");
          },
        },
    ctx.updown === "standard"
      ? {
          id: "look:updown",
          label: "Use colour-blind safe colours",
          group: "Appearance",
          keywords: ["color", "blue", "orange", "up", "down"],
          run: () => {
            ctx.setUpdown("colorblind");
          },
        }
      : {
          id: "look:updown",
          label: "Use standard colours",
          group: "Appearance",
          keywords: ["color", "green", "red", "up", "down"],
          run: () => {
            ctx.setUpdown("standard");
          },
        },
  );
  return out;
}
