import { describe, expect, test } from "vitest";
import {
  createRadialFalloffTexture,
  createUnitCircleGeometry,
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
