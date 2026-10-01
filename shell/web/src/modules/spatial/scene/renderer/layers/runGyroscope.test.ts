import * as THREE from "three";
import { HOT_LIGHT } from "./sceneGeometry";
import { describe, expect, test } from "vitest";
import { DARK_SPATIAL_PALETTE } from "../../geometry/spatialPalette";
import type { SpatialRendererPrimary, SpatialRendererTurn } from "../host/contracts";
import {
  LIVE_RESULT_PRIMARY_ID,
  SPATIAL_RUN_NAME_PREFIX,
  createSpatialRunGyroscopes,
} from "./runGyroscope";

function primary(id: string, braneId?: string): SpatialRendererPrimary {
  return {
    id,
    braneId,
    role: "assistant",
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
    startedAt: null,
    terminalAt: null,
    attachmentCount: 0,
    outputArtifactCount: 0,
    acquiredArtifactCount: 0,
    providerFailureCode: null,
    toolActivity: [
      { kind: "started", toolName: "search", timestamp: "t1" },
      { kind: "completed", toolName: "search", timestamp: "t2" },
    ],
    awaitingApproval: false,
    ...values,
  };
}

const positions = new Map<string, THREE.Vector3>([
  ["prompt", new THREE.Vector3(0, 0, 0)],
  ["reply", new THREE.Vector3(3, 0, 0)],
  [LIVE_RESULT_PRIMARY_ID, new THREE.Vector3(1, 2, 3)],
]);
const sources = {
  primaryPosition: (id: string, target: THREE.Vector3): boolean => {
    const position = positions.get(id);
    if (position === undefined) return false;
    target.copy(position);
    return true;
  },
  primaryFootprint: () => ({ width: 2, height: 1 }),
};
const attention = new THREE.Color(DARK_SPATIAL_PALETTE.attention).getHexString();

describe("Spatial run gyroscopes", () => {
  test("spins around the live result only while the turn is live and asked to animate", () => {
    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(48, 1, 0.1, 100);
    camera.position.set(0, 0, 10);
    camera.updateMatrixWorld();
    const gyroscopes = createSpatialRunGyroscopes(scene);
    gyroscopes.setPalette(DARK_SPATIAL_PALETTE);
    gyroscopes.setMode("sphere");
    gyroscopes.sync([turn()], [primary("prompt", "u1"), primary(LIVE_RESULT_PRIMARY_ID)]);
    const group = scene.getObjectByName(`${SPATIAL_RUN_NAME_PREFIX}turn-live`)!;
    const outerRing = group.getObjectByName(`${SPATIAL_RUN_NAME_PREFIX}ring:2`) as THREE.Line<THREE.BufferGeometry, THREE.LineBasicMaterial>;
    const uncertain = group.getObjectByName(`${SPATIAL_RUN_NAME_PREFIX}uncertain`)!;

    expect(gyroscopes.update(1 / 60, camera, false, sources)).toBe(false);
    expect(group.position.equals(positions.get(LIVE_RESULT_PRIMARY_ID)!)).toBe(true);
    expect(outerRing.visible).toBe(true);
    expect(uncertain.visible).toBe(false);
    const rest = outerRing.quaternion.clone();
    expect(gyroscopes.update(1 / 60, camera, true, sources)).toBe(true);
    expect(outerRing.quaternion.angleTo(rest)).toBeGreaterThan(0);
    expect(outerRing.scale.x).toBeCloseTo(Math.hypot(2, 1) * 0.5 * 1.42, 6);
    const bead = group.getObjectByName(`${SPATIAL_RUN_NAME_PREFIX}tool:0`) as THREE.Mesh<THREE.PlaneGeometry, THREE.MeshBasicMaterial>;
    expect(bead.visible).toBe(true);
    expect(bead.material.color.getHexString()).toBe(attention);
    expect(group.getObjectByName(`${SPATIAL_RUN_NAME_PREFIX}tool:1`)!.visible).toBe(false);
    expect(outerRing.material.color.getHexString()).not.toBe(attention);

    gyroscopes.sync([turn({ awaitingApproval: true })], [primary("prompt", "u1"), primary(LIVE_RESULT_PRIMARY_ID)]);
    // An approval wait is a light source: the attention color runs hot.
    expect(outerRing.material.color.equals(
      new THREE.Color(DARK_SPATIAL_PALETTE.attention).multiplyScalar(HOT_LIGHT),
    )).toBe(true);

    // Gyroscope furniture: reticle, sweep and readout ride along while live.
    const reticle = group.getObjectByName(`${SPATIAL_RUN_NAME_PREFIX}reticle`)!;
    const sweep = group.getObjectByName(`${SPATIAL_RUN_NAME_PREFIX}sweep`) as THREE.Line;
    const readout = group.getObjectByName(`${SPATIAL_RUN_NAME_PREFIX}readout`)!;
    const beam = group.getObjectByName(`${SPATIAL_RUN_NAME_PREFIX}beam`)!;
    expect(reticle.visible).toBe(true);
    expect(sweep.visible).toBe(true);
    expect(readout.visible).toBe(false);
    expect(beam.visible).toBe(false);
    // The reticle settles one notch per observed tool event.
    const notch = Math.PI * 2 / 36;
    const baselineEvents = turn().toolActivity.length;
    for (let frame = 0; frame < 120; frame += 1) gyroscopes.update(1 / 60, camera, true, sources);
    const reticleRest = reticle.quaternion.clone();
    gyroscopes.sync([turn({
      startedAt: "2026-09-26T15:31:10.000Z",
      toolActivity: [
        { kind: "started", toolName: "fs.list", timestamp: "t1" },
        { kind: "completed", toolName: "fs.list", timestamp: "t2" },
        { kind: "started", toolName: "fs.read", timestamp: "t3" },
      ],
    })], [primary("prompt", "u1"), primary("reply", LIVE_RESULT_PRIMARY_ID)]);
    for (let frame = 0; frame < 120; frame += 1) gyroscopes.update(1 / 60, camera, true, sources);
    expect(reticle.quaternion.angleTo(reticleRest)).toBeCloseTo(Math.abs(3 - baselineEvents) * notch, 3);
    expect(readout.visible).toBe(true);
    const sweepBefore = sweep.geometry.getAttribute("position").getY(0);
    gyroscopes.update(1 / 60, camera, true, sources);
    expect(sweep.geometry.getAttribute("position").getY(0)).not.toBe(sweepBefore);
    // A provider body the turn is bound to gets a beam and a travelling pulse.
    const withProvider = {
      ...sources,
      providerPosition: (_providerId: string, _modelId: string, target: THREE.Vector3) => {
        target.set(4, 6, -8);
        return true;
      },
    };
    gyroscopes.update(1 / 60, camera, true, withProvider);
    expect(beam.visible).toBe(true);
    const pulse = group.getObjectByName(`${SPATIAL_RUN_NAME_PREFIX}beam-pulse`)!;
    expect(pulse.visible).toBe(true);
    const end = new THREE.Vector3(4, 6, -8).sub(group.position);
    expect(pulse.position.length()).toBeLessThanOrEqual(end.length() + 1e-6);
    expect(pulse.position.clone().normalize().dot(end.clone().normalize())).toBeCloseTo(1, 6);
    gyroscopes.update(1 / 60, camera, true, sources);
    expect(beam.visible).toBe(false);

    // Without the live result card the submitted message anchors the run.
    gyroscopes.sync([turn()], [primary("prompt", "u1")]);
    gyroscopes.update(1 / 60, camera, true, sources);
    expect(group.position.equals(positions.get("prompt")!)).toBe(true);

    gyroscopes.sync([turn({ state: "completed", outputMessageBraneId: "a1" })], [primary("prompt", "u1"), primary("reply", "a1")]);
    expect(scene.getObjectByName(`${SPATIAL_RUN_NAME_PREFIX}turn-live`)).toBeUndefined();
    expect(gyroscopes.update(1 / 60, camera, true, sources)).toBe(false);
    gyroscopes.dispose();
    expect(scene.children).toEqual([]);
  });

  test("freezes an uncertain outcome into one static dashed ring on the reply", () => {
    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(48, 1, 0.1, 100);
    const gyroscopes = createSpatialRunGyroscopes(scene);
    gyroscopes.setPalette(DARK_SPATIAL_PALETTE);
    gyroscopes.setMode("helix");
    gyroscopes.sync(
      [turn({ turnId: "turn-unknown", state: "outcome_unknown", outputMessageBraneId: "a1" })],
      [primary("prompt", "u1"), primary("reply", "a1")],
    );
    const group = scene.getObjectByName(`${SPATIAL_RUN_NAME_PREFIX}turn-unknown`)!;
    const uncertain = group.getObjectByName(`${SPATIAL_RUN_NAME_PREFIX}uncertain`) as THREE.Line<THREE.BufferGeometry, THREE.LineDashedMaterial>;
    expect(gyroscopes.update(1 / 60, camera, true, sources)).toBe(false);
    expect(group.position.equals(positions.get("reply")!)).toBe(true);
    expect(uncertain.visible).toBe(true);
    expect(uncertain.material).toBeInstanceOf(THREE.LineDashedMaterial);
    expect(group.getObjectByName(`${SPATIAL_RUN_NAME_PREFIX}ring:0`)!.visible).toBe(false);
    expect(group.getObjectByName(`${SPATIAL_RUN_NAME_PREFIX}core`)!.visible).toBe(false);

    gyroscopes.setMode("reader");
    expect(gyroscopes.update(1 / 60, camera, true, sources)).toBe(false);
    expect(scene.getObjectByName("spatial-run-gyroscopes")!.visible).toBe(false);
    gyroscopes.dispose();
  });
});
