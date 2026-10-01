import * as THREE from "three";
import { describe, expect, test } from "vitest";
import { branePlaneBasis } from "../../geometry/spatialClusterLayout";
import type { SpatialRendererPrimary, SpatialRendererProjection, SpatialRendererTurn } from "../host/contracts";
import { buildCurrentTopology } from "./sourceCards";

function primary(id: string, role: "user" | "assistant", braneId: string): SpatialRendererPrimary {
  return {
    id,
    role,
    title: id,
    summary: id,
    braneId,
    element: document.createElement("article"),
    cardElement: document.createElement("button"),
  };
}

function turn(turnId: string, submitted: string, output: string | null): SpatialRendererTurn {
  return {
    turnId,
    state: "completed",
    submittedMessageBraneId: submitted,
    outputMessageBraneId: output,
    modelProviderId: "provider",
    modelProviderPluginId: "plugin",
    modelId: "model",
    startedAt: null,
    terminalAt: null,
    attachmentCount: 0,
    outputArtifactCount: 0,
    acquiredArtifactCount: 0,
    providerFailureCode: null,
    toolActivity: [],
    awaitingApproval: false,
  };
}

const conversation = {
  measureSpatialPixelFootprint: () => ({ width: 1.64, height: 1 }),
  measureSpatialFootprint: (item: { role: string }) => ({
    width: 3.72,
    height: item.role === "user" ? 0.9 : 1.54,
  }),
};

describe("prompt and reply pairing", () => {
  test("stacks a prompt onto its reply as one member and leaves lone messages alone", () => {
    const root = document.createElement("div");
    const projection: SpatialRendererProjection = {
      readerRoot: root,
      composerRoot: root,
      primary: [primary("u1", "user", "b-u1"), primary("a1", "assistant", "b-a1"), primary("u2", "user", "b-u2")],
      turns: [turn("t1", "b-u1", "b-a1"), turn("t2", "b-u2", null)],
    };
    const plan = buildCurrentTopology(projection, "sphere", new Set(), conversation);
    expect([...plan.positions.keys()].filter((key) => key.startsWith("pair:"))).toEqual([]);
    const source = plan.sources[0]!;
    expect(source.memberKeys).toEqual(["primary:u1", "primary:a1", "primary:u2"]);
    const prompt = plan.positions.get("primary:u1")!;
    const reply = plan.positions.get("primary:a1")!;
    const { tangent, bitangent } = branePlaneBasis(source.normal);
    const delta = prompt.clone().sub(reply);
    // Same column, prompt directly above the reply, touching but for the gap.
    expect(Math.abs(delta.dot(tangent))).toBeLessThan(1e-6);
    expect(Math.abs(delta.dot(source.normal))).toBeLessThan(1e-6);
    expect(delta.dot(bitangent)).toBeCloseTo((0.9 + 1.54) * 0.5 + 0.04, 6);
    // The lone prompt keeps its own slot in the same plane.
    expect(plan.positions.get("primary:u2")).toBeDefined();
    expect(source.count).toBe(2);
  });

  test("never pairs across missing or duplicated messages", () => {
    const root = document.createElement("div");
    const projection: SpatialRendererProjection = {
      readerRoot: root,
      composerRoot: root,
      primary: [primary("u1", "user", "b-u1"), primary("a1", "assistant", "b-a1")],
      turns: [turn("t1", "b-u1", "b-missing"), turn("t2", "b-u1", "b-a1"), turn("t3", "b-u1", "b-a1")],
    };
    const plan = buildCurrentTopology(projection, "helix", new Set(), conversation);
    expect(plan.sources[0]!.memberKeys).toEqual(["primary:u1", "primary:a1"]);
    expect(plan.sources[0]!.count).toBe(1);
    const prompt = plan.positions.get("primary:u1")!;
    const reply = plan.positions.get("primary:a1")!;
    expect(prompt.distanceTo(reply)).toBeCloseTo((0.9 + 1.54) * 0.5 + 0.04, 6);
    expect(new THREE.Vector3().subVectors(prompt, reply).y).toBeGreaterThan(0);
  });
});
