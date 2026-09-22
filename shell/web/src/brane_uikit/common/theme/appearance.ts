/** Presentation only. A host owns persistence, DOM lifetime and settings policy. */
export type Density = "compact" | "comfortable";
export type Motion = "system" | "reduced";
export interface ThemeAppearance {
  /** Built-in ID or a custom skin implemented by the host's CSS. No URL loading. */
  skin: string;
  density: Density;
  motion: Motion;
  glass: boolean;
  /** Percentage, clamped to 60–140 by applyTheme. */
  roundness: number;
}
export const themeDefaults: Readonly<ThemeAppearance> = Object.freeze({
  skin: "lunar", density: "compact", motion: "system", glass: true, roundness: 100,
});

/** Explicit DOM operation. Never called automatically by the UIKit. */
export function applyTheme(target: HTMLElement, theme: ThemeAppearance): void {
  target.classList.add("br-uikit");
  target.dataset.skin = theme.skin;
  target.dataset.density = theme.density;
  target.dataset.motion = theme.motion;
  target.dataset.glass = String(theme.glass);
  const roundness = Number.isFinite(theme.roundness)
    ? Math.min(140, Math.max(20, theme.roundness)) : themeDefaults.roundness;
  target.style.setProperty("--br-roundness", String(roundness / 100));
}
