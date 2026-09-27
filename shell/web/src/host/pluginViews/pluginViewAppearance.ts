import type { Disposable } from "../../composition/contracts";

/** Closed presentation metadata; no CSS, settings handles or authority crosses the port. */
export interface PluginViewAppearance {
  readonly schema_version: 1;
  readonly skin: "lunar" | "pearl" | "eclipse";
  readonly density: "compact" | "comfortable";
  readonly motion: "system" | "reduced";
  readonly glass: boolean;
  readonly roundness: number;
}

const APPEARANCE_NOTIFICATION_INTERVAL_MS = 100;

export function readPluginViewAppearance(root = document.documentElement): PluginViewAppearance {
  const skin = root.dataset.skin;
  const rawRoundness = root.style.getPropertyValue("--br-roundness").trim();
  const roundness = rawRoundness === "" ? 100 : Number(rawRoundness) * 100;
  return {
    schema_version: 1,
    skin: skin === "pearl" || skin === "eclipse" ? skin : "lunar",
    density: root.dataset.density === "comfortable" ? "comfortable" : "compact",
    motion: root.dataset.motion === "reduced" ? "reduced" : "system",
    glass: root.dataset.glass === "true",
    roundness: Number.isFinite(roundness) ? Math.min(140, Math.max(20, roundness)) : 100,
  };
}

/** One opt-in frame observer, with at most ten bounded appearance updates per second. */
export function observePluginViewAppearance(
  changed: (appearance: PluginViewAppearance) => void,
  root = document.documentElement,
): Disposable {
  let previous = JSON.stringify(readPluginViewAppearance(root));
  let timer: number | undefined;
  let disposed = false;
  const observer = new MutationObserver(() => {
    if (disposed || timer !== undefined) return;
    timer = window.setTimeout(() => {
      timer = undefined;
      if (disposed) return;
      const appearance = readPluginViewAppearance(root);
      const serialized = JSON.stringify(appearance);
      if (serialized === previous) return;
      previous = serialized;
      changed(appearance);
    }, APPEARANCE_NOTIFICATION_INTERVAL_MS);
  });
  observer.observe(root, {
    attributes: true,
    attributeFilter: ["data-skin", "data-density", "data-motion", "data-glass", "style"],
  });
  return {
    dispose() {
      disposed = true;
      observer.disconnect();
      window.clearTimeout(timer);
      timer = undefined;
    },
  };
}
