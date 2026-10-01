import { describe, expect, test, vi } from "vitest";

// Install the shared Three.js mocks before importing the renderer.
import {
  drainFrames,
  frameCallbacks,
  mockRect,
  rect,
  rendererState,
} from "./threeRenderer.test.fixture";
import type { SpatialRendererPrimary } from "./contracts";

const optics = vi.hoisted(() => ({ renders: 0, focus: [] as unknown[], lens: [] as boolean[] }));

vi.mock("../optics/scenePost", () => ({
  createScenePost: async () => ({
    render: () => {
      optics.renders += 1;
      if (optics.renders === 2) throw new Error("pipeline lost");
    },
    setFocus: (regions: unknown, strength: number) => optics.focus.push([regions, strength]),
    setLens: (enabled: boolean) => optics.lens.push(enabled),
    dispose: () => {},
  }),
}));

import { mountThreeSpatialRenderer } from "./threeRenderer";

describe("ThreeSpatialRenderer scene optics", () => {
  test("feeds the pipeline and falls back to direct rendering when it throws", async () => {
    const container = document.createElement("div");
    mockRect(container, rect(0, 0, 1000, 600));
    const reader = document.createElement("main");
    mockRect(reader, rect(100, 60, 800, 480));
    const composer = document.createElement("form");
    mockRect(composer, rect(350, 470, 300, 110));
    const element = document.createElement("article");
    mockRect(element, rect(400, 120, 200, 90));
    const cardElement = document.createElement("button");
    Object.defineProperties(cardElement, {
      offsetWidth: { configurable: true, value: 220 },
      offsetHeight: { configurable: true, value: 100 },
    });
    container.append(element, cardElement, reader, composer);
    document.body.append(container);
    const primary: SpatialRendererPrimary = {
      id: "prompt", role: "user", title: "prompt", summary: "", element, cardElement,
    };
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    const renderer = await mountThreeSpatialRenderer(container, {});
    // The lens follows the skin as soon as the palette resolves.
    expect(optics.lens.length).toBeGreaterThan(0);
    renderer?.syncProjection({ readerRoot: reader, composerRoot: composer, primary: [primary] });
    const directBefore = rendererState.gpuScenes.length;
    renderer?.setMode("sphere");
    expect(drainFrames(frameCallbacks)).toBeLessThan(300);
    // The first spatial frame went through the pipeline, the second threw, and
    // every frame since rendered directly without stopping the loop.
    expect(optics.renders).toBe(2);
    expect(rendererState.gpuScenes.length).toBeGreaterThan(directBefore);
    expect(warn).toHaveBeenCalledTimes(1);
    // Every frame hands the pipeline the focus state; nothing is hovered, so it is sharp.
    expect(optics.focus.some((entry) => {
      const [regions, strength] = entry as [unknown[], number];
      return regions.length === 0 && strength === 0;
    })).toBe(true);
    renderer?.dispose();
  });
});
