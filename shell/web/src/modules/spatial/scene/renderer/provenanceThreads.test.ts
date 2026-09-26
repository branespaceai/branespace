import * as THREE from "three";
import { describe, expect, test } from "vitest";
import { DARK_SPATIAL_PALETTE } from "../geometry/spatialPalette";
import type { SpatialRendererPrimary, SpatialRendererTurn } from "./contracts";
import {
  SPATIAL_PROVENANCE_NAME_PREFIX,
  createSpatialProvenanceThreads,
} from "./provenanceThreads";

function primary(id: string, braneId: string, role: "user" | "assistant"): SpatialRendererPrimary {
  return {
    id,
    braneId,
    turnId: "turn",
    role,
    title: id,
    summary: "",
    element: document.createElement("article"),
    cardElement: document.createElement("button"),
  };
}

function turn(values: Partial<SpatialRendererTurn> = {}): SpatialRendererTurn {
  return {
    turnId: "turn",
    state: "completed",
    submittedMessageBraneId: "u1",
    outputMessageBraneId: "a1",
    modelProviderId: "openai-provider",
    modelProviderPluginId: "ai.branespace.provider.openai",
    modelId: "gpt",
    startedAt: null,
    terminalAt: null,
    attachmentCount: 0,
    outputArtifactCount: 0,
    acquiredArtifactCount: 0,
    providerFailureCode: null,
    toolActivity: [
      { kind: "started", toolName: "a", timestamp: "t1" },
      { kind: "started", toolName: "b", timestamp: "t2" },
      { kind: "completed", toolName: "b", timestamp: "t3" },
      { kind: "failed", toolName: "a", timestamp: "t4" },
    ],
    awaitingApproval: false,
    ...values,
  };
}

const positions = new Map<string, THREE.Vector3>([
  ["prompt", new THREE.Vector3(0, 0, 0)],
  ["reply", new THREE.Vector3(2, 0, 0)],
]);
const sources = {
  primaryPosition: (id: string, target: THREE.Vector3): boolean => {
    const position = positions.get(id);
    if (position === undefined) return false;
    target.copy(position);
    return true;
  },
  providerPosition: (providerId: string, _modelId: string, target: THREE.Vector3): boolean => {
    if (providerId !== "openai-provider") return false;
    target.set(2, 5, 0);
    return true;
  },
  primaryFootprint: () => ({ width: 2, height: 1 }),
};

describe("Spatial provenance threads", () => {
  test("threads a focused reply to its prompt and provider with one bead per tool attempt", () => {
    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(48, 1, 0.1, 100);
    camera.position.set(0, 0, 10);
    camera.updateMatrixWorld();
    const threads = createSpatialProvenanceThreads(scene);
    threads.setPalette(DARK_SPATIAL_PALETTE);
    threads.setMode("sphere");
    threads.sync([turn()], [primary("prompt", "u1", "user"), primary("reply", "a1", "assistant")]);
    const lines = scene.getObjectByName(`${SPATIAL_PROVENANCE_NAME_PREFIX}threads`) as THREE.LineSegments;

    threads.update(camera, sources);
    expect(lines.visible).toBe(false);

    threads.setFocus("reply");
    expect([...threads.emphasizedPrimaryIds()].sort()).toEqual(["prompt", "reply"]);
    threads.update(camera, sources);
    expect(lines.visible).toBe(true);
    expect(lines.geometry.drawRange.count).toBe(4);
    const beads = [0, 1, 2].map((index) =>
      scene.getObjectByName(`${SPATIAL_PROVENANCE_NAME_PREFIX}tool:${index}`) as THREE.Mesh<THREE.PlaneGeometry, THREE.MeshBasicMaterial>
    );
    expect(beads.map((bead) => bead.visible)).toEqual([true, true, false]);
    expect(beads[0]!.material.color.getHexString()).toBe(new THREE.Color(DARK_SPATIAL_PALETTE.muted).getHexString());
    expect(beads[1]!.material.color.getHexString()).toBe(new THREE.Color(DARK_SPATIAL_PALETTE.attention).getHexString());
    expect(beads[0]!.position.distanceTo(positions.get("reply")!)).toBeCloseTo(Math.hypot(2, 1) * 0.5 * 1.18, 6);

    // A prompt whose reply is not rendered yet still threads to its provider.
    threads.sync([turn({ outputMessageBraneId: null })], [primary("prompt", "u1", "user")]);
    threads.setFocus("prompt");
    threads.update(camera, sources);
    expect(lines.geometry.drawRange.count).toBe(2);
    expect(lines.geometry.getAttribute("position").getX(0)).toBe(0);
    expect(lines.geometry.getAttribute("position").getY(1)).toBe(5);

    threads.setFocus(undefined);
    threads.update(camera, sources);
    expect(lines.visible).toBe(false);
    expect(beads[0]!.visible).toBe(false);

    threads.setFocus("prompt");
    threads.setMode("reader");
    expect(threads.current()).toBeUndefined();
    threads.update(camera, sources);
    expect(lines.visible).toBe(false);
    threads.dispose();
    expect(scene.children).toEqual([]);
  });
});
