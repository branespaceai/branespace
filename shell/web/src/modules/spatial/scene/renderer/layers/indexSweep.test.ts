// @vitest-environment node
import * as THREE from "three";
import { describe, expect, test } from "vitest";
import { DARK_SPATIAL_PALETTE } from "../../geometry/spatialPalette";
import { SPATIAL_INDEX_SWEEP_NAME, createSpatialIndexSweep } from "./indexSweep";

describe("index sweep", () => {
  test("turns around the globe only while Core has relevance work pending and the scene animates", () => {
    const scene = new THREE.Scene();
    const sweep = createSpatialIndexSweep(scene);
    sweep.setPalette(DARK_SPATIAL_PALETTE);
    const line = scene.getObjectByName(SPATIAL_INDEX_SWEEP_NAME) as THREE.Line;
    sweep.updateLayout(
      { positions: new Map(), fitPoints: [], sourceShell: { center: new THREE.Vector3(1, 2, 3), radius: 2 }, sources: [] },
      "sphere",
    );
    expect(line.visible).toBe(false);
    expect(sweep.update(1 / 60, true)).toBe(false);

    sweep.setPending(true);
    expect(line.visible).toBe(true);
    expect(line.position.toArray()).toEqual([1, 2, 3]);
    expect(line.scale.x).toBe(2);
    expect(sweep.update(1 / 60, true)).toBe(true);
    const turned = line.rotation.y;
    expect(turned).toBeGreaterThan(0);
    // A still frame holds the sweep where it is.
    expect(sweep.update(1 / 60, false)).toBe(false);
    expect(line.rotation.y).toBe(turned);

    sweep.setMode("reader");
    expect(line.visible).toBe(false);
    sweep.setMode("sphere");
    sweep.setPending(false);
    expect(line.visible).toBe(false);
    sweep.dispose();
    expect(scene.children).toEqual([]);
  });
});
