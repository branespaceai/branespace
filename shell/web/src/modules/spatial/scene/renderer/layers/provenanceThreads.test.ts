import * as THREE from "three";
import { describe, expect, test } from "vitest";
import { DARK_SPATIAL_PALETTE } from "../../geometry/spatialPalette";
import { ARC_SEGMENTS } from "./sceneGeometry";
import type { SpatialRendererPrimary, SpatialRendererTurn } from "../host/contracts";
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
  satellitePosition: () => false,
  sourcePosition: () => false,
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
    expect(lines.geometry.drawRange.count).toBe(4 * ARC_SEGMENTS);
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
    expect(lines.geometry.drawRange.count).toBe(2 * ARC_SEGMENTS);
    expect(lines.geometry.getAttribute("position").getX(0)).toBe(0);
    expect(lines.geometry.getAttribute("position").getY(2 * ARC_SEGMENTS - 1)).toBeCloseTo(5, 6);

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

describe("record provenance", () => {
  test("threads a hovered particle to the source card it came from", () => {
    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(48, 1, 0.1, 100);
    const threads = createSpatialProvenanceThreads(scene);
    threads.setMode("sphere");
    threads.setSatelliteFocus({
      id: "r1", type: "Account details", title: "OpenAI", summary: "", sourceId: "module:crm", sourceKind: "module",
    });
    const sources = {
      primaryPosition: () => false,
      providerPosition: () => false,
      sourcePosition: (id: string, target: THREE.Vector3) => id === "module:crm" && (target.set(4, 5, 6), true),
      primaryFootprint: () => undefined,
      satellitePosition: (id: string, target: THREE.Vector3) => id === "r1" && (target.set(1, 2, 3), true),
    };
    threads.update(camera, sources);
    const lines = scene.getObjectByName("spatial-provenance:threads") as THREE.LineSegments;
    expect(lines.visible).toBe(true);
    expect(lines.geometry.drawRange.count).toBe(2 * ARC_SEGMENTS);
    const positions = lines.geometry.getAttribute("position");
    expect([positions.getX(0), positions.getY(0), positions.getZ(0)]).toEqual([1, 2, 3]);
    const end = 2 * ARC_SEGMENTS - 1;
    expect([positions.getX(end), positions.getY(end), positions.getZ(end)].map((v) => +v.toFixed(6))).toEqual([4, 5, 6]);
    // A particle without a source, or the reader, threads nothing.
    threads.setSatelliteFocus({ id: "r2", type: "Related response", title: "Loose", summary: "" });
    threads.update(camera, sources);
    expect(lines.visible).toBe(false);
    threads.setMode("reader");
    threads.setSatelliteFocus({ id: "r1", type: "Account details", title: "OpenAI", summary: "", sourceId: "module:crm" });
    threads.update(camera, sources);
    expect(lines.visible).toBe(false);
    threads.dispose();
  });
});
