import * as THREE from "three";
import { describe, expect, test } from "vitest";
import { DARK_SPATIAL_PALETTE } from "../../geometry/spatialPalette";
import { SPATIAL_CHRONOMETER_NAME_PREFIX, createSpatialChronometer } from "./chronometer";
import type { SpatialRendererPrimary, SpatialRendererTurn } from "../host/contracts";

function primary(id: string, role: "user" | "assistant"): SpatialRendererPrimary {
  return {
    id,
    role,
    title: id,
    summary: "",
    element: document.createElement("article"),
    cardElement: document.createElement("button"),
  };
}

function turn(values: Partial<SpatialRendererTurn> = {}): SpatialRendererTurn {
  return {
    turnId: "turn-live",
    state: "running",
    submittedMessageBraneId: "u1",
    outputMessageBraneId: null,
    modelProviderId: "provider",
    modelProviderPluginId: "plugin",
    modelId: "model",
    startedAt: "2026-09-27T10:00:00.000Z",
    terminalAt: null,
    attachmentCount: 0,
    outputArtifactCount: 0,
    acquiredArtifactCount: 0,
    providerFailureCode: null,
    toolActivity: [],
    awaitingApproval: false,
    ...values,
  };
}

const plan = {
  positions: new Map(),
  fitPoints: [],
  sourceShell: { center: new THREE.Vector3(0, 0, -9.5), radius: 3.5 },
  sources: [],
};

describe("spatial chronometer", () => {
  test("ticks once per message around the globe and sweeps only while a turn runs", () => {
    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(48, 1, 0.1, 100);
    camera.position.set(0, 2, 6);
    camera.updateMatrixWorld();
    const chronometer = createSpatialChronometer(scene);
    chronometer.setPalette(DARK_SPATIAL_PALETTE);
    const dial = scene.getObjectByName("spatial-chronometer")!;
    const ticks = scene.getObjectByName(`${SPATIAL_CHRONOMETER_NAME_PREFIX}ticks`) as THREE.LineSegments;
    const hand = scene.getObjectByName(`${SPATIAL_CHRONOMETER_NAME_PREFIX}hand`) as THREE.Line;

    chronometer.sync([primary("u1", "user"), primary("a1", "assistant"), primary("u2", "user")], []);
    expect(dial.visible).toBe(false);
    chronometer.updateLayout(plan, "sphere");
    expect(dial.visible).toBe(true);
    expect(dial.position.z).toBe(-9.5);
    expect(dial.scale.x).toBeCloseTo(3.5 * 1.62, 6);
    expect(ticks.geometry.drawRange.count).toBe(6);
    // Replies get the longer tick.
    const positions = ticks.geometry.getAttribute("position");
    const length = (index: number) => {
      const outer = new THREE.Vector3(positions.getX(index * 2), positions.getY(index * 2), 0);
      const inner = new THREE.Vector3(positions.getX(index * 2 + 1), positions.getY(index * 2 + 1), 0);
      return outer.distanceTo(inner);
    };
    expect(length(1)).toBeGreaterThan(length(0));
    expect(hand.visible).toBe(false);

    chronometer.update(camera);
    expect(dial.quaternion.angleTo(camera.quaternion)).toBeLessThan(1e-6);

    // A live turn puts the hand on the dial; it advances with elapsed time.
    chronometer.sync([primary("u1", "user"), primary("a1", "assistant"), primary("u2", "user")], [turn()]);
    expect(hand.visible).toBe(true);
    const start = Date.parse("2026-09-27T10:00:00.000Z");
    chronometer.update(camera, start + 1_000);
    const handPositions = hand.geometry.getAttribute("position");
    const first = new THREE.Vector2(handPositions.getX(1), handPositions.getY(1));
    chronometer.update(camera, start + 16_000);
    const later = new THREE.Vector2(handPositions.getX(1), handPositions.getY(1));
    // Fifteen seconds is a quarter turn, clockwise.
    expect(first.angle() - later.angle()).toBeCloseTo(Math.PI / 2, 3);

    chronometer.sync([primary("u1", "user")], [turn({ state: "completed", startedAt: null })]);
    expect(hand.visible).toBe(false);
    chronometer.setMode("reader");
    expect(dial.visible).toBe(false);
    chronometer.dispose();
    expect(scene.children).toEqual([]);
  });
});
