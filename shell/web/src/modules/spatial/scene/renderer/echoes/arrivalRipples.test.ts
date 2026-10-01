import * as THREE from "three";
import { describe, expect, test } from "vitest";
import { DARK_SPATIAL_PALETTE } from "../../geometry/spatialPalette";
import type { SpatialRendererPrimary, SpatialRendererProjection } from "../host/contracts";
import { SPATIAL_ARRIVAL_RIPPLE_NAME_PREFIX, createSpatialArrivalRipples } from "./arrivalRipples";

function primary(id: string): SpatialRendererPrimary {
  return {
    id, role: "user", title: id, summary: "",
    element: document.createElement("article"), cardElement: document.createElement("button"),
  };
}

function projection(ids: readonly string[]): SpatialRendererProjection {
  return { readerRoot: document.createElement("main"), composerRoot: document.createElement("form"), primary: ids.map(primary) };
}

describe("arrival ripples", () => {
  test("spread once from a message that has just landed, never from the baseline or without animation", () => {
    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(48, 1, 0.1, 100);
    camera.position.set(0, 0, 4);
    camera.updateMatrixWorld();
    const ripples = createSpatialArrivalRipples(scene);
    ripples.setPalette(DARK_SPATIAL_PALETTE);
    ripples.setMode("sphere");
    const sources = {
      primaryPosition: (id: string, target: THREE.Vector3) => id === "b" && (target.set(1, 2, -6), true),
      satellitePosition: () => false,
      sourcePosition: () => false,
      providerPosition: () => false,
      primaryFootprint: () => undefined,
    };
    const ring = scene.getObjectByName(`${SPATIAL_ARRIVAL_RIPPLE_NAME_PREFIX}0`) as THREE.Line<THREE.BufferGeometry, THREE.LineBasicMaterial>;

    // The first projection is the baseline.
    ripples.sync(projection(["a"]));
    expect(ripples.update(1 / 60, camera, true, sources)).toBe(false);
    expect(ring.visible).toBe(false);

    // A new primary spreads a ring from its card, growing and fading.
    ripples.sync(projection(["a", "b"]));
    expect(ripples.update(1 / 60, camera, true, sources)).toBe(true);
    expect(ring.visible).toBe(true);
    expect(ring.position.toArray()).toEqual([1, 2, -6]);
    const early = ring.scale.x;
    const earlyOpacity = ring.material.opacity;
    for (let frame = 0; frame < 20; frame += 1) ripples.update(1 / 60, camera, true, sources);
    expect(ring.scale.x).toBeGreaterThan(early);
    expect(ring.material.opacity).toBeLessThan(earlyOpacity);
    for (let frame = 0; frame < 60; frame += 1) ripples.update(1 / 60, camera, true, sources);
    expect(ring.visible).toBe(false);
    expect(ripples.update(1 / 60, camera, true, sources)).toBe(false);

    // The same projection again is not an arrival; a still scene spreads nothing.
    ripples.sync(projection(["a", "b"]));
    expect(ripples.update(1 / 60, camera, true, sources)).toBe(false);
    ripples.sync(projection(["a", "b", "c"]));
    expect(ripples.update(1 / 60, camera, false, sources)).toBe(false);
    expect(ring.visible).toBe(false);
    ripples.dispose();
    expect(scene.children).toEqual([]);
  });
});
