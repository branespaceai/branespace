import { applyTheme, isSkin, themeDefaults, type Skin, type ThemeAppearance } from "@brane-uikit";

// This is the existing Shell preference slot, including its older string values.
export const SHELL_THEME_STORAGE_KEY = "branespace.shell.theme.v1";
export type ShellTheme = Skin | "system";
export interface ShellAppearance extends Omit<ThemeAppearance, "skin"> { skin: ShellTheme }
export const appearanceDefaults: Readonly<ShellAppearance> = {
  ...themeDefaults, skin: "lunar", glass: false,
};
export const SHELL_THEMES: readonly { id: ShellTheme; label: string }[] = [
  { id: "lunar", label: "Lunar" }, { id: "pearl", label: "Pearl" },
  { id: "eclipse", label: "Eclipse" }, { id: "system", label: "System" },
];

export function savedShellAppearance(): ShellAppearance {
  try {
    const raw = window.localStorage.getItem(SHELL_THEME_STORAGE_KEY);
    if (!raw) return { ...appearanceDefaults };
    const legacy: Record<string, ShellTheme> = { dark: "lunar", light: "pearl", windows98: "pearl", system: "system" };
    if (legacy[raw]) return { ...appearanceDefaults, skin: legacy[raw] };
    if (isSkin(raw)) return { ...appearanceDefaults, skin: raw };
    const value: unknown = JSON.parse(raw);
    if (typeof value !== "object" || value === null) return { ...appearanceDefaults };
    const saved = value as Record<string, unknown>;
    return {
      skin: isSkin(saved.skin) || saved.skin === "system" ? saved.skin : "lunar",
      density: saved.density === "comfortable" ? "comfortable" : "compact",
      motion: saved.motion === "reduced" ? "reduced" : "system",
      glass: saved.glass === true,
      roundness: typeof saved.roundness === "number" && Number.isFinite(saved.roundness)
        ? Math.min(140, Math.max(60, saved.roundness)) : 100,
    };
  } catch { return { ...appearanceDefaults }; }
}

export function saveShellAppearance(value: ShellAppearance): void {
  try { window.localStorage.setItem(SHELL_THEME_STORAGE_KEY, JSON.stringify(value)); }
  catch { /* Disposable preferences may be unavailable in hardened browsers. */ }
}

export function resolvedSkin(skin: ShellTheme, dark: boolean): Skin {
  return skin === "system" ? (dark ? "lunar" : "pearl") : skin;
}

export function applyShellAppearance(value: ShellAppearance, dark?: boolean): void {
  applyTheme(document.documentElement, {
    ...value,
    skin: resolvedSkin(value.skin, dark ?? window.matchMedia?.("(prefers-color-scheme: dark)").matches ?? true),
  });
}
