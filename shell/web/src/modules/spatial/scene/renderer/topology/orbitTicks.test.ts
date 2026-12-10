// @vitest-environment node
import * as THREE from "three";
import { describe, expect, test, vi } from "vitest";
import type { SpatialClusterLayoutPlan } from "../../geometry/spatialClusterLayout";
import { DARK_SPATIAL_PALETTE } from "../../geometry/spatialPalette";
import {
  SPATIAL_ORBIT_TICKS_NAME_PREFIX,
  azimuthScaleVertices,
  createSpatialOrbitTicks,
  memberTickVertices,
} from "./orbitTicks";

function plan(): SpatialClusterLayoutPlan {
  const clusterCenter = new THREE.Vector3(0, 0, -5);
  return {
    positions: new Map([
      ["satellite:a", new THREE.Vector3(1, 0, -5)],
      ["satellite:b", new THREE.Vector3(0, 2, -5)],
    ]),
    fitPoints: [],
    sourceShell: { center: new THREE.Vector3(1, 2, 3), radius: 2 },
    sources: [{
      sourceId: "crm",
      title: "Simple CRM",
      kind: "module",
      position: new THREE.Vector3(0, 0, 0),
      normal: new THREE.Vector3(0, 0, 1),
      clusterCenter,
      clusterRadius: 1,
      count: 2,
      memberKeys: ["satellite:a", "satellite:b", "satellite:missing"],
      focusPoints: [],
    }],
  };
}

describe("orbit ticks", () => {
  test("a refreshed satellite never draws with disposed tick geometry", () => {
    const scene = new THREE.Scene();
    const marks = createSpatialOrbitTicks(scene);
    const layout = plan();
    const source = layout.sources[0]!;
    marks.updateLayout({ ...layout, positions: new Map([["satellite:a", source.clusterCenter]]) }, "sphere");
    const cluster = scene.getObjectByName(`${SPATIAL_ORBIT_TICKS_NAME_PREFIX}crm`) as THREE.LineSegments;
    const first = cluster.geometry;
    const releaseFirst = vi.fn();
    first.addEventListener("dispose", releaseFirst);
    expect(first.getAttribute("position").count).toBe(0);
    expect(cluster.visible).toBe(false);

    marks.updateLayout(layout, "sphere");
    expect(releaseFirst).toHaveBeenCalledOnce();
    expect(cluster.geometry).not.toBe(first);
    expect(cluster.geometry.getAttribute("position").count).toBe(4);
    expect(cluster.visible).toBe(true);
    const releaseCurrent = vi.fn();
    cluster.geometry.addEventListener("dispose", releaseCurrent);
    marks.dispose();
    expect(releaseCurrent).toHaveBeenCalledOnce();
    expect(releaseFirst).toHaveBeenCalledOnce();
  });

  test("the azimuth scale has a longer tick every thirty degrees with zero toward +Z", () => {
    const vertices = azimuthScaleVertices();
    expect(vertices).toHaveLength(36 * 6);
    // The first tick points along +Z, where the readout reads 000°.
    expect(vertices.slice(0, 3)).toEqual([0, 0, 1.62]);
    const length = (index: number) =>
      Math.hypot(vertices[index * 6 + 3]! - vertices[index * 6]!, vertices[index * 6 + 5]! - vertices[index * 6 + 2]!);
    expect(length(0)).toBeCloseTo(0.08, 6);
    expect(length(1)).toBeCloseTo(0.035, 6);
    expect(length(3)).toBeCloseTo(0.08, 6);
    // A quarter turn later the tick points along +X, the readout's 090°.
    expect(vertices[9 * 6]).toBeCloseTo(1.62, 6);
    expect(vertices[9 * 6 + 2]).toBeCloseTo(0, 6);
  });

  test("a cluster gets one tick per placed member at its bearing, and the marks hide in the reader", () => {
    const layout = plan();
    const ticks = memberTickVertices(layout.sources[0]!, layout.positions);
    expect(ticks).toHaveLength(2 * 6);
    expect(ticks[0]).toBeCloseTo(1.04, 6);
    expect(ticks[1]).toBeCloseTo(0, 6);
    expect(ticks[6]).toBeCloseTo(0, 6);
    expect(ticks[7]).toBeCloseTo(1.04, 6);

    const scene = new THREE.Scene();
    const marks = createSpatialOrbitTicks(scene);
    marks.setPalette(DARK_SPATIAL_PALETTE);
    marks.updateLayout(layout, "sphere");
    const root = scene.getObjectByName("spatial-orbit-ticks")!;
    const azimuth = scene.getObjectByName(`${SPATIAL_ORBIT_TICKS_NAME_PREFIX}azimuth`) as THREE.LineSegments;
    const cluster = scene.getObjectByName(`${SPATIAL_ORBIT_TICKS_NAME_PREFIX}crm`) as THREE.LineSegments;
    expect(root.visible).toBe(true);
    expect(azimuth.position.toArray()).toEqual([1, 2, 3]);
    expect(azimuth.scale.x).toBe(2);
    expect(cluster.geometry.getAttribute("position").count).toBe(4);
    expect(cluster.position.toArray()).toEqual([0, 0, -5]);
    expect(cluster.scale.x).toBeCloseTo(1.7, 6);
    marks.updateLayout({ ...layout, sources: [] }, "sphere");
    expect(scene.getObjectByName(`${SPATIAL_ORBIT_TICKS_NAME_PREFIX}crm`)).toBeUndefined();
    marks.setMode("reader");
    expect(root.visible).toBe(false);
    marks.dispose();
    expect(scene.children).toEqual([]);
  });
});
