import { describe, expect, test } from "vitest";
// Install the shared Three.js mocks before importing the renderer.
import {
  drainFrames,
  frameCallbacks,
  mockRect,
  rect,
  rendererState,
} from "./threeRenderer.test.fixture";
import type * as THREE from "three";
import type { SpatialRendererPrimary, SpatialRendererProjection } from "./contracts";
import { SPATIAL_INSTRUMENT_TETHER_NAME } from "../callouts/instrumentTether";
import { mountThreeSpatialRenderer } from "./threeRenderer";

const last = <T,>(items: readonly T[]): T => items[items.length - 1]!;

describe("ThreeSpatialRenderer instrument in hand", () => {
  test("tethers a projected view to its particle, rests the reticle on it, and lets go", async () => {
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
      id: "prompt", role: "user", title: "prompt", summary: "", braneId: "u1", element, cardElement,
    };
    const projection: SpatialRendererProjection = {
      readerRoot: reader,
      composerRoot: composer,
      primary: [primary],
      satellites: [{
        id: "domain-record:crm.query:q-1:2", type: "Query result", title: "CRM query chart", summary: "",
        sourceId: "module:crm", sourceKind: "module",
      }],
      relations: [{ anchorId: "prompt", satelliteId: "domain-record:crm.query:q-1:2", similarity: 0.8, rank: 1 }],
    };
    const renderer = await mountThreeSpatialRenderer(container, {});
    if (renderer === undefined) throw new Error("Renderer did not mount.");
    renderer.syncProjection(projection);
    renderer.setMode("sphere");
    drainFrames(frameCallbacks);

    const pane = document.createElement("article");
    mockRect(pane, rect(700, 100, 250, 300));
    renderer.setInstrument({ satelliteId: "domain-record:crm.query:q-1:2", element: pane });
    drainFrames(frameCallbacks);
    const overlay = last(rendererState.overlayScenes) as THREE.Scene;
    const scene = last(rendererState.gpuScenes) as THREE.Scene;
    const tether = overlay.getObjectByName(SPATIAL_INSTRUMENT_TETHER_NAME) as THREE.Line;
    const reticle = scene.getObjectByName("semantic-satellite-reticle") as THREE.LineSegments;
    const particle = scene.getObjectByName("semantic-satellite:domain-record:crm.query:q-1:2") as THREE.Mesh;
    expect(tether.visible).toBe(true);
    expect(reticle.visible).toBe(true);
    expect(reticle.position.distanceTo(particle.position)).toBeLessThan(1e-6);
    // A record opens a dialog: its bracket wears the tick.
    expect(reticle.geometry.drawRange.count).toBe(18);

    renderer.setInstrument(undefined);
    drainFrames(frameCallbacks);
    expect(tether.visible).toBe(false);
    expect(reticle.visible).toBe(false);
    renderer.dispose();
  });
});
