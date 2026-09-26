import * as THREE from "three";
import { describe, expect, test } from "vitest";
import { DARK_SPATIAL_PALETTE } from "../geometry/spatialPalette";
import type { SpatialRendererPrimary, SpatialRendererTurn } from "./contracts";
import {
  SPATIAL_HUD_NAME_PREFIX,
  calloutPlate,
  createSpatialHudCallout,
} from "./hudCallout";
import type { ProvenancePositionSources } from "./provenanceThreads";

function primary(id: string, role: "user" | "assistant", braneId: string, turnId = "turn-1"): SpatialRendererPrimary {
  return {
    id,
    role,
    title: id,
    summary: "",
    braneId,
    turnId,
    createdAt: "2026-09-26T15:31:00.000Z",
    element: document.createElement("article"),
    cardElement: document.createElement("button"),
  };
}

function turn(values: Partial<SpatialRendererTurn> = {}): SpatialRendererTurn {
  return {
    turnId: "turn-1",
    state: "completed",
    submittedMessageBraneId: "u1",
    outputMessageBraneId: "a1",
    modelProviderId: "openai-provider",
    modelProviderPluginId: "ai.branespace.provider.openai",
    modelId: "gpt-6-sol",
    startedAt: "2026-09-26T15:31:10.000Z",
    terminalAt: null,
    attachmentCount: 1,
    outputArtifactCount: 2,
    acquiredArtifactCount: 0,
    providerFailureCode: null,
    toolActivity: [
      { kind: "started", toolName: "fs.list", timestamp: "2026-09-26T15:31:11.000Z" },
      { kind: "completed", toolName: "fs.list", timestamp: "2026-09-26T15:31:12.000Z" },
    ],
    awaitingApproval: false,
    ...values,
  };
}

const positions = new Map<string, THREE.Vector3>([
  ["prompt", new THREE.Vector3(-2, 1, -8)],
  ["reply", new THREE.Vector3(2, -1, -8)],
]);
const sources: ProvenancePositionSources = {
  primaryPosition: (id, target) => {
    const position = positions.get(id);
    if (position === undefined) return false;
    target.copy(position);
    return true;
  },
  providerPosition: () => false,
  primaryFootprint: () => ({ width: 3, height: 1.4 }),
};

describe("HUD callout plate", () => {
  test("states Core's turn facts for a reply and a prompt without inventing any", () => {
    const now = Date.parse("2026-09-26T15:31:55.000Z");
    const reply = calloutPlate(primary("reply", "assistant", "a1"), turn(), now);
    expect(reply.eyebrow).toBe("REPLY · COMPLETED");
    expect(reply.title).toBe("gpt-6-sol");
    expect(reply.detail).toMatch(/^1 tool · 2 artifacts · 1 attached · \d\d:\d\d$/);

    const live = calloutPlate(
      primary("prompt", "user", "u1"),
      turn({ state: "running", outputMessageBraneId: null }),
      now,
    );
    expect(live.eyebrow).toBe("PROMPT · RUNNING");
    expect(live.detail).toContain("0:45");

    const failed = calloutPlate(
      primary("prompt", "user", "u1"),
      turn({ state: "failed", providerFailureCode: "rate_limited", toolActivity: [], attachmentCount: 0, outputArtifactCount: 0 }),
      now,
    );
    expect(failed.eyebrow).toBe("PROMPT · FAILED");
    expect(failed.detail).toMatch(/^rate_limited · \d\d:\d\d$/);

    const bare = calloutPlate({ ...primary("m", "user", "x"), createdAt: undefined }, undefined, now);
    expect(bare).toEqual({ eyebrow: "MESSAGE · YOU", title: "You", detail: "You" });
  });
});

describe("HUD callout layer", () => {
  test("snaps a reticle and plate onto the focused card, only outside the reader", () => {
    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(48, 1, 0.1, 100);
    camera.position.set(0, 0, 4);
    camera.updateMatrixWorld();
    const hud = createSpatialHudCallout(scene);
    hud.setPalette(DARK_SPATIAL_PALETTE);
    hud.sync([turn()], [primary("prompt", "user", "u1"), primary("reply", "assistant", "a1")]);
    const reticle = scene.getObjectByName(`${SPATIAL_HUD_NAME_PREFIX}reticle`) as THREE.LineSegments<THREE.BufferGeometry, THREE.LineBasicMaterial>;
    const plate = scene.getObjectByName(`${SPATIAL_HUD_NAME_PREFIX}plate`) as THREE.Mesh<THREE.PlaneGeometry, THREE.MeshBasicMaterial>;

    hud.setFocus("reply");
    expect(hud.update(1 / 60, camera, sources)).toBe(false);
    expect(reticle.visible).toBe(false);

    hud.setMode("sphere");
    expect(hud.update(1 / 60, camera, sources)).toBe(true);
    expect(reticle.visible).toBe(true);
    expect(reticle.geometry.drawRange.count).toBe(20);
    expect(reticle.material.opacity).toBeGreaterThan(0);
    expect(reticle.material.opacity).toBeLessThan(0.95);
    // The plate sits up and to the right of the card, in the camera plane.
    const card = positions.get("reply")!;
    expect(plate.position.x).toBeGreaterThan(card.x + 1.5);
    expect(plate.position.y).toBeGreaterThan(card.y + 0.7);
    expect(plate.quaternion.angleTo(camera.quaternion)).toBeLessThan(1e-6);
    // The reticle contracts onto the footprint as it reveals.
    const positionsAttribute = reticle.geometry.getAttribute("position");
    const firstCornerX = positionsAttribute.getX(0);
    for (let frame = 0; frame < 30; frame += 1) hud.update(1 / 60, camera, sources);
    expect(hud.update(1 / 60, camera, sources)).toBe(false);
    expect(reticle.material.opacity).toBeCloseTo(0.95, 6);
    expect(Math.abs(positionsAttribute.getX(0) - card.x)).toBeLessThan(Math.abs(firstCornerX - card.x));
    expect(Math.abs(positionsAttribute.getX(0) - card.x)).toBeCloseTo(3 * 0.5 + 0.16, 6);

    hud.setFocus(undefined);
    hud.update(1 / 60, camera, sources);
    expect(reticle.visible).toBe(false);
    expect(plate.visible).toBe(false);
    hud.setFocus("missing");
    hud.update(1 / 60, camera, sources);
    expect(reticle.visible).toBe(false);
    hud.dispose();
    expect(scene.children).toEqual([]);
  });
});
