import { expect, test } from "vitest";
import { drainFrames, frameCallbacks, mockRect, rect, rendererState } from "../host/threeRenderer.test.fixture";
import * as THREE from "three";
import { DARK_SPATIAL_PALETTE } from "../../geometry/spatialPalette";
import { mountThreeSpatialRenderer } from "../host/threeRenderer";

test("a pinned source and an independent hover each retain their own route and endpoints", async () => {
  const container = document.createElement("div");
  const reader = document.createElement("main");
  const composer = document.createElement("form");
  for (const element of [container, reader]) mockRect(element, rect(0, 0, 1000, 640));
  mockRect(composer, rect(260, 520, 480, 100));
  container.append(reader, composer);
  document.body.append(container);
  const primary = ["a", "b"].map((id, index) => {
    const element = document.createElement("article");
    const cardElement = document.createElement("button");
    mockRect(element, rect(420, 100 + index * 140, 250, 90));
    container.append(element, cardElement);
    return {
      id, element, cardElement, title: id, summary: "A message",
      role: "user" as const, sourceId: id, sourceKind: "conversation" as const,
    };
  });
  const projection = {
    readerRoot: reader, composerRoot: composer, primary,
    satellites: [{
      id: "related-b", type: "Related response", title: "Earlier reply", summary: "A reply",
      sourceId: "b", sourceKind: "conversation" as const,
    }],
    relations: [{ anchorId: "a", satelliteId: "related-b", rank: 1, streamOrder: 0, similarity: 0.9 }],
  };
  const renderer = await mountThreeSpatialRenderer(container);
  try {
    renderer!.syncProjection(projection);
    renderer!.setMode("sphere");
    drainFrames(frameCallbacks);
    const scene = rendererState.gpuScenes.at(-1) as THREE.Scene;
    const sourceCard = (id: string) => (rendererState.cssObjects.find(object =>
      (object as THREE.Object3D).name === `spatial-primary:spatial-source:${id}`
    ) as { element: HTMLButtonElement }).element;
    const a = sourceCard("a");
    const b = sourceCard("b");
    const selected = scene.getObjectByName("spatial-source-connector-selected") as THREE.Line<THREE.BufferGeometry, THREE.LineBasicMaterial>;
    const hover = scene.getObjectByName("spatial-source-connector") as typeof selected;
    a.click();
    b.dispatchEvent(new Event("pointerenter"));
    drainFrames(frameCallbacks);
    expect(a.dataset.spatialRoute).toBe("selected");
    expect(b.dataset.spatialRoute).toBe("hover");
    for (const [line, suffix, color] of [
      [selected, "-selected", DARK_SPATIAL_PALETTE.selected],
      [hover, "", DARK_SPATIAL_PALETTE.hover],
    ] as const) {
      expect(line.visible).toBe(true);
      expect(line.material.color.equals(new THREE.Color(color))).toBe(true);
      expect(line.material.blending).toBe(THREE.NormalBlending);
      const positions = line.geometry.getAttribute("position");
      for (const [index, endpoint] of ["source", "cluster"].entries()) {
        const light = scene.getObjectByName(`spatial-atmosphere:connector-glow-${endpoint}${suffix}`) as THREE.Mesh<THREE.BufferGeometry, THREE.MeshBasicMaterial>;
        expect(light.visible).toBe(true);
        expect(light.material.color.equals(line.material.color)).toBe(true);
        expect(light.material.blending).toBe(THREE.NormalBlending);
        expect(light.position.distanceTo(new THREE.Vector3().fromBufferAttribute(positions, index))).toBeLessThan(0.0001);
      }
    }
    expect(selected.geometry.getAttribute("position").array).not.toEqual(hover.geometry.getAttribute("position").array);
    b.dispatchEvent(new Event("pointerleave"));
    expect(selected.visible).toBe(true);
    expect(hover.visible).toBe(false);
    // A raycast satellite hover arrives through interaction state, outside the CSS source card.
    renderer!.setInteraction({ hoveredSatelliteId: "related-b" });
    expect(b.dataset.spatialRoute).toBe("hover");
    expect(a.dataset.spatialRoute).toBe("selected");
    expect(selected.visible && hover.visible).toBe(true);
    renderer!.setInteraction({ hoveredSatelliteId: undefined });
    expect(hover.visible).toBe(false);
    expect(renderer!.focus("related-b")).toBe(true);
    expect(a.getAttribute("aria-pressed")).toBe("true");
    expect(a.classList.contains("spatial-source-card--selected")).toBe(false);
    expect(a.dataset.spatialRoute).toBeUndefined();
    expect(b.dataset.spatialRoute).toBe("selected");
    expect(renderer!.clearFocus(true)).toBe(true);
    expect(b.dataset.spatialRoute).toBeUndefined();
    expect(a.dataset.spatialRoute).toBe("selected");
    a.dispatchEvent(new Event("pointerenter"));
    expect(a.dataset.spatialRoute).toBe("selected");
    expect(hover.visible).toBe(false);
    a.dispatchEvent(new Event("pointerleave"));
    expect(renderer!.clearFocus()).toBe(true);
    expect(selected.visible).toBe(false);

    // A message opened directly still identifies its source, without pressing the source control.
    expect(renderer!.focus("b")).toBe(true);
    renderer!.syncProjection(projection);
    expect(b.getAttribute("aria-pressed")).toBe("false");
    expect(b.dataset.spatialRoute).toBe("selected");
    expect(selected.visible).toBe(true);
    expect(renderer!.clearFocus(true)).toBe(true);
    expect(b.dataset.spatialRoute).toBeUndefined();
    expect(selected.visible).toBe(false);
    expect(renderer!.focus("related-b")).toBe(true);
    expect(b.dataset.spatialRoute).toBe("selected");
    renderer!.setMode("reader");
    expect(selected.visible).toBe(false);
    expect(hover.visible).toBe(false);
  } finally {
    renderer?.dispose();
  }
});
