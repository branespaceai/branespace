import * as THREE from "three";
import { describe, expect, test } from "vitest";
import { DARK_SPATIAL_PALETTE } from "../../geometry/spatialPalette";
import { mockRect, rect } from "../../semantics/fixtures.test.fixture";
import type { SpatialHudPositionSources } from "./hudCallout";
import {
  SPATIAL_INSTRUMENT_TETHER_NAME,
  createSpatialInstrumentTether,
  paneEdgeToward,
} from "./instrumentTether";

describe("instrument tether", () => {
  test("picks the pane edge that faces the particle", () => {
    const pane = rect(600, 200, 300, 400);
    expect(paneEdgeToward(pane, 100, 300)).toEqual({ x: 600, y: 300 });
    expect(paneEdgeToward(pane, 100, 50)).toEqual({ x: 600, y: 200 });
    expect(paneEdgeToward(pane, 1000, 700)).toEqual({ x: 900, y: 600 });
    expect(paneEdgeToward(pane, 700, 50)).toEqual({ x: 700, y: 200 });
    expect(paneEdgeToward(pane, 700, 900)).toEqual({ x: 700, y: 600 });
  });

  test("runs from the particle's facing corner to the pane edge at the particle's depth, only with a view in hand", () => {
    const overlay = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(48, 2, 0.1, 100);
    camera.position.set(0, 0, 4);
    camera.updateMatrixWorld();
    camera.updateProjectionMatrix();
    const canvas = document.createElement("canvas");
    mockRect(canvas, rect(0, 0, 1000, 500));
    const pane = document.createElement("article");
    mockRect(pane, rect(700, 100, 250, 300));
    const tether = createSpatialInstrumentTether(overlay);
    tether.setPalette(DARK_SPATIAL_PALETTE);
    const sources: SpatialHudPositionSources = {
      primaryPosition: () => false,
      providerPosition: () => false,
      sourcePosition: () => false,
      primaryFootprint: () => undefined,
      satellitePosition: (id, target) => id === "sat" && (target.set(-1, 0, -6), true),
      satelliteFootprint: () => ({ width: 2, height: 1 }),
    };
    const line = overlay.getObjectByName(SPATIAL_INSTRUMENT_TETHER_NAME) as THREE.Line<THREE.BufferGeometry, THREE.LineBasicMaterial>;
    expect(tether.update(1 / 60, camera, true, sources)).toBe(false);
    expect(line.visible).toBe(false);

    tether.setMode("sphere");
    tether.setInstrument({ satelliteId: "sat", element: pane }, canvas);
    expect(tether.update(1 / 60, camera, true, sources)).toBe(true);
    expect(line.visible).toBe(true);
    const positions = line.geometry.getAttribute("position");
    // The pane end sits at the particle's depth, to the right of it, and on
    // the first frame the tether has barely left it.
    expect(positions.getZ(1)).toBeCloseTo(-6, 4);
    expect(positions.getX(1)).toBeGreaterThan(0);
    expect(Math.abs(positions.getX(0) - positions.getX(1))).toBeLessThan(0.1);
    for (let frame = 0; frame < 30; frame += 1) tether.update(1 / 60, camera, true, sources);
    expect(tether.update(1 / 60, camera, true, sources)).toBe(false);
    expect(line.material.opacity).toBeCloseTo(0.9, 6);
    // Settled, the particle end sits on its footprint corner toward the pane (right, up).
    expect(positions.getX(0)).toBeCloseTo(0, 6);
    expect(positions.getY(0)).toBeCloseTo(0.5, 6);
    expect(positions.getZ(0)).toBeCloseTo(-6, 6);

    // Without animation the tether is complete at once.
    tether.setInstrument(undefined, canvas);
    tether.update(1 / 60, camera, true, sources);
    tether.setInstrument({ satelliteId: "sat", element: pane }, canvas);
    tether.update(1 / 60, camera, false, sources);
    expect(positions.getX(0)).toBeCloseTo(0, 6);
    expect(line.material.opacity).toBeCloseTo(0.9, 6);

    tether.setInstrument({ satelliteId: "missing", element: pane }, canvas);
    tether.update(1 / 60, camera, true, sources);
    expect(line.visible).toBe(false);
    tether.setInstrument(undefined, canvas);
    tether.update(1 / 60, camera, true, sources);
    expect(line.visible).toBe(false);
    tether.dispose();
    expect(overlay.children).toEqual([]);
  });
});
