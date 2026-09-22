import { afterEach, describe, expect, test } from "vitest";
import { applyShellAppearance, appearanceDefaults, savedShellAppearance, saveShellAppearance, SHELL_THEME_STORAGE_KEY } from "./appearance";

afterEach(() => localStorage.clear());
describe("Shell appearance preferences", () => {
  test.each([["dark", "lunar"], ["light", "pearl"], ["windows98", "pearl"], ["system", "system"]])("migrates %s in the existing preference slot", (old, expected) => {
    localStorage.setItem(SHELL_THEME_STORAGE_KEY, old!);
    expect(savedShellAppearance().skin).toBe(expected);
  });
  test("persists skin, density, motion and optional glass together", () => {
    const value = {...appearanceDefaults, skin: "eclipse" as const, density: "comfortable" as const, motion: "reduced" as const, glass: true};
    saveShellAppearance(value);
    expect(savedShellAppearance()).toEqual(value);
    expect(localStorage.length).toBe(1);
  });
  test("bounds corrupt and unsupported stored values", () => {
    localStorage.setItem(SHELL_THEME_STORAGE_KEY, '{"skin":"unknown","density":"huge","glass":"yes","roundness":10000}');
    expect(savedShellAppearance()).toEqual({...appearanceDefaults, roundness: 140});
    localStorage.setItem(SHELL_THEME_STORAGE_KEY, "{");
    expect(savedShellAppearance()).toEqual(appearanceDefaults);
  });
  test("resolves system appearance at the document without changing its children", () => {
    const draft = document.createElement("textarea");
    draft.value = "Keep this draft";
    document.body.append(draft);
    applyShellAppearance({...appearanceDefaults, skin:"system"}, false);
    expect(document.documentElement.dataset.skin).toBe("pearl");
    applyShellAppearance({...appearanceDefaults, skin:"system"}, true);
    expect(document.documentElement.dataset.skin).toBe("lunar");
    expect(draft.value).toBe("Keep this draft");
    expect(draft.isConnected).toBe(true);
    draft.remove();
  });
});
