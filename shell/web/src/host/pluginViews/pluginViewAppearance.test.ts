import { afterEach, describe, expect, test, vi } from "vitest";
import { observePluginViewAppearance, readPluginViewAppearance } from "./pluginViewAppearance";

describe("installed view appearance metadata", () => {
  afterEach(() => vi.useRealTimers());

  test("reads only the closed resolved appearance fields with bounded defaults", () => {
    const root = document.createElement("html");
    root.dataset.skin = "pearl";
    root.dataset.density = "comfortable";
    root.dataset.motion = "reduced";
    root.dataset.glass = "true";
    root.dataset.privateSetting = "not disclosed";
    root.style.setProperty("--br-roundness", "0.8");
    expect(readPluginViewAppearance(root)).toEqual({
      schema_version: 1, skin: "pearl", density: "comfortable", motion: "reduced", glass: true, roundness: 80,
    });
    root.dataset.skin = "https://untrusted.example/skin.css";
    root.dataset.density = "unbounded";
    root.dataset.motion = "animation";
    root.dataset.glass = "yes";
    root.style.setProperty("--br-roundness", "100000");
    expect(readPluginViewAppearance(root)).toEqual({
      schema_version: 1, skin: "lunar", density: "compact", motion: "system", glass: false, roundness: 140,
    });
    root.style.setProperty("--br-roundness", "-10");
    expect(readPluginViewAppearance(root).roundness).toBe(20);
    root.style.setProperty("--br-roundness", "calc(1 + 1)");
    expect(readPluginViewAppearance(root).roundness).toBe(100);
    root.style.removeProperty("--br-roundness");
    expect(readPluginViewAppearance(root).roundness).toBe(100);
  });

  test("coalesces changes, ignores unrelated style and disconnects pending updates", async () => {
    vi.useFakeTimers();
    const root = document.createElement("html");
    const changed = vi.fn();
    const subscription = observePluginViewAppearance(changed, root);
    try {
      root.dataset.skin = "eclipse";
      root.dataset.glass = "true";
      root.dataset.density = "comfortable";
      await Promise.resolve();
      await vi.advanceTimersByTimeAsync(99);
      expect(changed).not.toHaveBeenCalled();
      root.style.setProperty("--br-roundness", "0.75");
      await vi.advanceTimersByTimeAsync(1);
      expect(changed).toHaveBeenCalledExactlyOnceWith({
        schema_version: 1, skin: "eclipse", density: "comfortable", motion: "system", glass: true, roundness: 75,
      });
      root.style.setProperty("--unrelated", "private");
      root.dataset.skin = "eclipse";
      await Promise.resolve();
      await vi.advanceTimersByTimeAsync(100);
      expect(changed).toHaveBeenCalledOnce();
      root.dataset.skin = "pearl";
      await Promise.resolve();
      subscription.dispose();
      await vi.advanceTimersByTimeAsync(100);
      root.dataset.skin = "lunar";
      await Promise.resolve();
      await vi.advanceTimersByTimeAsync(100);
      expect(changed).toHaveBeenCalledOnce();
    } finally { subscription.dispose(); }
  });
});
