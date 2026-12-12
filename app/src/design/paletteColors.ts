import { contrastRatio } from "./contrast";
import { TEXT_SURFACES, THEMES, tokens, type ThemeName } from "./tokens";

const PRESETS = [
  { id: "blue", label: "Blue", hex: "#5795ee" },
  { id: "teal", label: "Teal", hex: "#14b8a6" },
  { id: "violet", label: "Violet", hex: "#ad85ed" },
  { id: "rose", label: "Rose", hex: "#ed78a4" },
] as const;

export type PaletteRole = "accent" | "rise";
export const PALETTE_PRESETS = {
  accent: PRESETS,
  rise: PRESETS.filter(({ id }) => id !== "rose"),
};

export function normalizeHex(value: string): string | null {
  const match = /^#?([\da-f]{3}|[\da-f]{6})$/i.exec(value.trim());
  const hex = match?.[1]?.toLowerCase();
  if (!hex) return null;
  return `#${hex.length === 3 ? hex.replace(/./g, "$&$&") : hex}`;
}

function mix(from: string, to: string, amount: number): string {
  return (
    "#" +
    [1, 3, 5]
      .map((i) => {
        const a = parseInt(from.slice(i, i + 2), 16);
        const b = parseInt(to.slice(i, i + 2), 16);
        return Math.round(a + (b - a) * amount)
          .toString(16)
          .padStart(2, "0");
      })
      .join("")
  );
}

/** Keep the selected colour when possible, otherwise tint or shade it for this theme. */
function legible(
  hex: string,
  theme: ThemeName,
  surfaces: readonly string[],
  minimum: number,
): string {
  const target = theme === "dark" ? "#ffffff" : "#000000";
  const meetsContrast = (color: string) =>
    surfaces.every((surface) => contrastRatio(color, surface) >= minimum);
  if (meetsContrast(hex)) return hex;

  let low = 0;
  let high = 256;
  while (high - low > 1) {
    const middle = Math.floor((high + low) / 2);
    if (meetsContrast(mix(hex, target, middle / 256))) high = middle;
    else low = middle;
  }
  return mix(hex, target, high / 256);
}

export function paletteHex(role: PaletteRole, choice: string): string | null {
  return (
    PALETTE_PRESETS[role].find(({ id }) => id === choice)?.hex ??
    normalizeHex(choice)
  );
}

export function applyPaletteColor(
  role: PaletteRole,
  choice: string,
  root: HTMLElement = document.documentElement,
): void {
  const hex = paletteHex(role, choice);
  for (const theme of THEMES) {
    const base = tokens[theme];
    const surfaces = TEXT_SURFACES.map((surface) => base[surface]);
    const onPrimary = theme === "dark" ? "#000000" : "#ffffff";
    const primary = hex && legible(hex, theme, [...surfaces, onPrimary], 4.5);
    const colors =
      role === "accent"
        ? {
            primary,
            "on-primary": hex && onPrimary,
            accent:
              hex &&
              primary &&
              legible(
                hex,
                theme,
                [
                  ...surfaces,
                  mix(base.night, primary, theme === "dark" ? 0.23 : 0.11),
                ],
                4.5,
              ),
          }
        : {
            rise: hex && legible(hex, theme, surfaces, 3),
            "rise-text": hex && legible(hex, theme, surfaces, 4.5),
          };
    for (const [token, color] of Object.entries(colors)) {
      const property = `--q-custom-${token}-${theme}`;
      if (color) root.style.setProperty(property, color);
      else root.style.removeProperty(property);
    }
  }
  const attribute = `data-${role}-color`;
  if (hex) root.setAttribute(attribute, hex);
  else root.removeAttribute(attribute);
}
