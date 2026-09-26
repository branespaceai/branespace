import { describe, expect, test } from "vitest";
import * as THREE from "three";
import { HOT_LIGHT, sceneFogFor } from "./sceneGeometry";

function luminance(color: THREE.Color): number {
  return 0.2126 * color.r + 0.7152 * color.g + 0.0722 * color.b;
}

describe("scene light", () => {
  test("hot light sits above 1.0 so only light sources cross a bloom threshold", () => {
    expect(HOT_LIGHT).toBeGreaterThan(1);
    const hot = new THREE.Color("#7fd6ea").multiplyScalar(HOT_LIGHT);
    expect(Math.max(hot.r, hot.g, hot.b)).toBeGreaterThan(1);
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
