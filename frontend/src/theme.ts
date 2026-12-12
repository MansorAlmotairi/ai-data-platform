/* Light / dark / follow the system. The choice is a per-viewer convenience (browser storage, guarded); the
   page renders correctly without it. Charts listen to "theme-changed" to redraw with the new colors. */

export type ThemeChoice = "light" | "dark" | "system";

export function getChoice(): ThemeChoice {
  try {
    const v = localStorage.getItem("theme");
    return v === "light" || v === "dark" ? v : "system";
  } catch { return "system"; }
}

export function effective(choice: ThemeChoice = getChoice()): "light" | "dark" {
  if (choice !== "system") return choice;
  return window.matchMedia?.("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

export function applyTheme(choice: ThemeChoice) {
  const root = document.documentElement;
  if (choice === "system") root.removeAttribute("data-theme"); else root.setAttribute("data-theme", choice);
  try { if (choice === "system") localStorage.removeItem("theme"); else localStorage.setItem("theme", choice); } catch { /* blocked storage */ }
  window.dispatchEvent(new Event("theme-changed"));
}

/** A CSS custom property's current value (charts need real colors, not var() references). */
export function cssVar(name: string): string {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}

export function seriesColors(): string[] {
  return [1, 2, 3, 4, 5, 6, 7, 8].map((i) => cssVar(`--s${i}`));
}

applyTheme(getChoice());
window.matchMedia?.("(prefers-color-scheme: dark)").addEventListener?.("change", () => {
  if (getChoice() === "system") window.dispatchEvent(new Event("theme-changed"));
});
