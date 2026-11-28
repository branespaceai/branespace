import { beforeEach, describe, expect, test, vi } from "vitest";
import { type LineSegments, type Mesh, Scene } from "three";

// Install the shared Three.js mocks before importing the renderer.
import {
  drainFrames,
  frameCallbacks,
  mockRect,
  rect,
  rendererState,
} from "./threeRenderer.test.fixture";
import type { SpatialRendererInteraction, SpatialRendererPrimary } from "./contracts";

const optics = vi.hoisted(() => ({
  renders: 0, focus: [] as unknown[], lens: [] as boolean[], routeParents: [] as string[],
  failAt: 0, drawnRoutes: [] as Array<[number, number]>,
}));

vi.mock("../optics/scenePost", () => ({
  createScenePost: async (_renderer: unknown, _backend: string, _scene: Scene, overlay: Scene) => ({
    render: () => {
      optics.renders += 1;
      const routes = overlay.getObjectByName("spatial-active-routes");
      if (routes?.getObjectByName("semantic-relation-edges") && routes.getObjectByName("spatial-source-connector-selected"))
        optics.routeParents.push(overlay.name);
      const edges = routes?.getObjectByName("semantic-relation-edges") as LineSegments | undefined;
      const endpoints = routes?.getObjectByName("semantic-relation-endpoints") as Mesh | undefined;
      optics.drawnRoutes.push([edges?.visible ? edges.geometry.drawRange.count : 0,
        endpoints?.visible ? endpoints.geometry.drawRange.count : 0]);
      if (optics.renders === optics.failAt) throw new Error("pipeline lost");
    },
    setFocus: (regions: unknown, strength: number) => optics.focus.push([regions, strength]),
    setLens: (enabled: boolean) => optics.lens.push(enabled),
    dispose: () => {},
  }),
}));

import { mountThreeSpatialRenderer } from "./threeRenderer";

describe("ThreeSpatialRenderer scene optics", () => {
  beforeEach(() => {
    optics.renders = optics.failAt = 0;
    for (const samples of [optics.focus, optics.lens, optics.routeParents, optics.drawnRoutes]) samples.length = 0;
  });
  test("feeds the pipeline and falls back to direct rendering when it throws", async () => {
    optics.failAt = 2;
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
    expect(optics.routeParents).toEqual(["spatial-overlay", "spatial-overlay"]);
    const world = rendererState.gpuScenes.find((scene): scene is Scene =>
      scene instanceof Scene && scene.name === "spatial-scene")!;
    expect(world.getObjectByName("spatial-active-routes")?.getObjectByName("semantic-relation-edges")).toBeDefined();
    expect(rendererState.gpuScenes.length).toBeGreaterThan(directBefore);
    expect(warn).toHaveBeenCalledTimes(1);
    // Every frame hands the pipeline the focus state; nothing is hovered, so it is sharp.
    expect(optics.focus.some((entry) => {
      const [regions, strength] = entry as [unknown[], number];
      return regions.length === 0 && strength === 0;
    })).toBe(true);
    renderer?.dispose();
    expect(world.getObjectByName("spatial-active-routes")).toBeUndefined();
  });

  test("the first reduced-motion post frame draws the current routes on hover and leave", async () => {
    vi.stubGlobal("matchMedia", () => ({ matches: true }));
    const container = document.createElement("div"), reader = document.createElement("main");
    const composer = document.createElement("form");
    for (const el of [container, reader, composer]) mockRect(el, rect(0, 0, 1000, 600));
    container.append(reader, composer);
    document.body.append(container);
    const primary = ["a", "b"].map(id => {
      const element = document.createElement("article"), cardElement = document.createElement("button");
      mockRect(element, rect(400, 120, 200, 90));
      reader.append(element);
      return { id, title: id, role: "assistant" as const, summary: "", element, cardElement };
    });
    const renderer = (await mountThreeSpatialRenderer(container, {}))!;
    try {
      renderer.syncProjection({ primary, readerRoot: reader, composerRoot: composer,
        satellites: primary.map(p => ({ id: `file-${p.id}`, title: p.id, type: "File", summary: "" })),
        relations: primary.map(p => ({ satelliteId: `file-${p.id}`, anchorId: p.id, similarity: .9 })),
      });
      renderer.setMode("sphere");
      drainFrames(frameCallbacks);
      const draw = (interaction: SpatialRendererInteraction) => {
        optics.drawnRoutes.length = 0;
        renderer.setInteraction(interaction);
        expect(drainFrames(frameCallbacks)).toBe(1);
        expect(optics.drawnRoutes).toHaveLength(1);
        return optics.drawnRoutes[0]!;
      };
      const selected = { selectedSatelliteId: "file-a" };
      const [edgeVertices, markIndices] = draw(selected);
      expect(edgeVertices).toBeGreaterThan(0);
      expect(markIndices).toBeGreaterThan(0);
      expect(draw({ ...selected, hoveredSatelliteId: "file-b" })).toEqual([2 * edgeVertices, 2 * markIndices]);
      expect(draw(selected)).toEqual([edgeVertices, markIndices]);
    } finally { renderer.dispose(); }
  });
});
