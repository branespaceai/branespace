// @vitest-environment node
import * as THREE from "three";
import { describe, expect, test } from "vitest";
import {
  HOT_LIGHT,
  createRadialFalloffTexture,
  createUnitCircleGeometry,
  arcControl,
  bezierPoint,
  depthFade,
  relationWeight,
  sceneFogFor,
  tracePolyline,
  sceneLensFor,
  toolSlots,
} from "./sceneGeometry";

describe("scene geometry helpers", () => {
  test("closes the unit circle strip so it draws without a line loop", () => {
    const geometry = createUnitCircleGeometry(24);
    const position = geometry.getAttribute("position");
    expect(position.count).toBe(25);
    expect(position.getX(0)).toBeCloseTo(position.getX(24), 9);
    expect(position.getY(0)).toBeCloseTo(position.getY(24), 9);
    geometry.dispose();
  });

  test("builds a soft radial falloff without a canvas", () => {
    const texture = createRadialFalloffTexture(16, 2);
    const data = texture.image.data as Uint8Array;
    const center = ((8 * 16) + 8) * 4 + 3;
    expect(data[center]).toBeGreaterThan(200);
    expect(data[3]).toBe(0);
    texture.dispose();
  });

  test("settles tool observations into per-attempt slots", () => {
    expect(toolSlots([
      { kind: "started", toolName: "a" },
      { kind: "started", toolName: "b" },
      { kind: "progress", toolName: "b" },
      { kind: "completed", toolName: "b" },
      { kind: "failed", toolName: "a" },
      { kind: "completed", toolName: null },
    ], 12)).toEqual(["failed", "completed", "completed"]);
    expect(toolSlots([{ kind: "started", toolName: null }], 12)).toEqual(["open"]);
    expect(toolSlots(
      Array.from({ length: 20 }, () => ({ kind: "started" as const, toolName: null })),
      3,
    )).toHaveLength(3);
  });
});

function luminance(color: THREE.Color): number {
  return 0.2126 * color.r + 0.7152 * color.g + 0.0722 * color.b;
}

describe("scene light", () => {
  test("hot light sits above 1.0 so only light sources cross a bloom threshold", () => {
    expect(HOT_LIGHT).toBeGreaterThan(1);
    const hot = new THREE.Color("#7fd6ea").multiplyScalar(HOT_LIGHT);
    expect(Math.max(hot.r, hot.g, hot.b)).toBeGreaterThan(1);
  });

  test("lifts an arc perpendicular to its chord toward the camera's up, and weights links by similarity", () => {
    const camera = new THREE.PerspectiveCamera(48, 1, 0.1, 100);
    camera.position.set(0, 0, 10);
    camera.lookAt(0, 0, 0);
    camera.updateMatrixWorld();
    const control = arcControl(new THREE.Vector3(-2, 0, 0), new THREE.Vector3(2, 0, 0), camera, new THREE.Vector3());
    expect(control.x).toBeCloseTo(0, 6);
    expect(control.y).toBeCloseTo(4 * 0.22, 6);
    expect(control.z).toBeCloseTo(0, 6);
    const mid = bezierPoint(new THREE.Vector3(-2, 0, 0), control, new THREE.Vector3(2, 0, 0), 0.5, new THREE.Vector3());
    expect(mid.y).toBeCloseTo(control.y / 2, 6);
    expect(bezierPoint(new THREE.Vector3(-2, 0, 0), control, new THREE.Vector3(2, 0, 0), 1, mid).x).toBeCloseTo(2, 6);
    expect(relationWeight(0.95)).toBeCloseTo(1, 6);
    expect(relationWeight(0.2)).toBeCloseTo(0.45, 6);
    expect(relationWeight(0.55)).toBeCloseTo(0.725, 6);
  });

  test("traces a polyline segment by segment from its origin", () => {
    const points = [new THREE.Vector3(0, 0, 0), new THREE.Vector3(2, 0, 0), new THREE.Vector3(2, 2, 0)];
    const drawn: number[][] = [];
    const scratch = new THREE.Vector3();
    tracePolyline(points, 0.25, (index, from, to) => { drawn[index] = [from.x, from.y, to.x, to.y]; }, scratch);
    expect(drawn).toEqual([[0, 0, 1, 0], [2, 0, 2, 0]]);
    tracePolyline(points, 0.75, (index, from, to) => { drawn[index] = [from.x, from.y, to.x, to.y]; }, scratch);
    expect(drawn).toEqual([[0, 0, 2, 0], [2, 0, 2, 1]]);
    tracePolyline(points, 1, (index, from, to) => { drawn[index] = [from.x, from.y, to.x, to.y]; }, scratch);
    expect(drawn).toEqual([[0, 0, 2, 0], [2, 0, 2, 2]]);
  });

  test("thins a link end by its depth beyond the end the eye is on", () => {
    expect(depthFade(10, 10)).toBe(1);
    expect(depthFade(11, 10)).toBe(1);
    expect(depthFade(17, 10)).toBeGreaterThan(0.25);
    expect(depthFade(17, 10)).toBeLessThan(1);
    expect(depthFade(30, 10)).toBeCloseTo(0.25, 9);
    expect(depthFade(5, 0)).toBe(1);
  });

  test("fog fades toward a dark skin's backdrop and stays off on a light one", () => {
    const dark = sceneFogFor("#23252b");
    expect(luminance(dark.color)).toBeLessThan(luminance(new THREE.Color("#23252b")));
    expect(dark.density).toBeGreaterThan(0);
    const light = sceneFogFor("#f4f4f6");
    expect(luminance(light.color)).toBeGreaterThan(luminance(new THREE.Color("#f4f4f6")));
    expect(light.density).toBe(0);
  });
});

describe("scene lens texture", () => {
  test("reads only against a dark backdrop", () => {
    expect(sceneLensFor("#23252b")).toBe(true);
    expect(sceneLensFor("#f4f4f6")).toBe(false);
  });
});
