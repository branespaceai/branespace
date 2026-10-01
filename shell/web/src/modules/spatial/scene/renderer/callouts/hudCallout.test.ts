import * as THREE from "three";
import { afterEach, describe, expect, test, vi } from "vitest";
import { DARK_SPATIAL_PALETTE } from "../../geometry/spatialPalette";
import { fakeCanvasContext } from "../../semantics/fixtures.test.fixture";
import type {
  SpatialRendererPrimary,
  SpatialRendererSatellite,
  SpatialRendererTurn,
} from "../host/contracts";
import {
  SPATIAL_HUD_NAME_PREFIX,
  createSpatialHudCallout,
  primaryCalloutLines,
  satelliteCalloutLines,
  type SpatialHudFacts,
  type SpatialHudPositionSources,
} from "./hudCallout";

afterEach(() => vi.restoreAllMocks());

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
    terminalAt: "2026-09-26T15:31:19.200Z",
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

const satellite: SpatialRendererSatellite = {
  id: "sat",
  type: "Related response",
  title: "Shared neighbor",
  summary: "",
  role: "assistant",
  sourceId: "conversation:crm",
  sourceTitle: "Simple CRM",
  sourceKind: "conversation",
  media: [{ identity: "m1", displayName: "a.png", url: "blob:a" }],
};

function facts(values: Partial<SpatialHudFacts> = {}): SpatialHudFacts {
  return {
    turns: [turn()],
    primaries: [primary("prompt", "user", "u1"), primary("reply", "assistant", "a1")],
    satellites: [satellite],
    relations: [{ anchorId: "reply", satelliteId: "sat", similarity: 0.92, rank: 1 }],
    bodies: [{
      role: "leaf_model",
      providerId: "openai-provider",
      providerPluginId: "ai.branespace.provider.openai",
      modelId: "gpt-6-sol",
      providerClass: "cloud_api",
      dataEgressClass: "external_provider",
      connectionTypeId: "openai.account",
      grantState: "active",
    }],
    ...values,
  };
}

const text = (lines: readonly { text: string }[]) => lines.map((line) => line.text);

describe("HUD telemetry lines", () => {
  test("state only Core facts for a reply and its prompt, one line per fact", () => {
    const now = Date.parse("2026-09-26T15:31:55.000Z");
    const all = facts();
    const reply = text(primaryCalloutLines(all.primaries[1]!, all, now));
    expect(reply[0]).toBe("02 · REPLY · COMPLETED");
    expect(reply[1]).toMatch(/^← 01 · TURN 9\.2 S · \d\d:\d\d$/);
    expect(reply[2]).toBe("OPENAI · GPT-6-SOL · EXTERNAL PROVIDER");
    expect(reply[3]).toBe("FS.LIST OK");
    expect(reply[4]).toBe("2 ARTIFACTS · 1 ATTACHED");
    expect(reply[5]).toBe("1 RELATED · BEST 0.92 · SIMPLE CRM");
    expect(reply).toHaveLength(6);

    const prompt = text(primaryCalloutLines(all.primaries[0]!, all, now));
    expect(prompt[0]).toBe("01 · PROMPT · COMPLETED");
    expect(prompt[1]).toMatch(/^→ 02 · TURN 9\.2 S · \d\d:\d\d$/);
    // No related particle anchors to the prompt, so no relation line.
    expect(prompt).toHaveLength(5);
  });

  test("shows live elapsed time, failures, approval waits and unnamed tools", () => {
    const now = Date.parse("2026-09-26T15:31:55.000Z");
    const live = facts({
      turns: [turn({ state: "running", outputMessageBraneId: null, terminalAt: null, awaitingApproval: true })],
      bodies: [],
    });
    const lines = text(primaryCalloutLines(live.primaries[0]!, live, now));
    expect(lines[0]).toBe("01 · PROMPT · RUNNING");
    expect(lines[1]).toMatch(/^TURN 0:45 LIVE · \d\d:\d\d$/);
    expect(lines[2]).toBe("OPENAI · GPT-6-SOL");
    expect(lines[4]).toBe("2 ARTIFACTS · 1 ATTACHED · AWAITING APPROVAL");

    const failed = facts({
      turns: [turn({
        state: "failed",
        providerFailureCode: "rate_limited",
        attachmentCount: 0,
        outputArtifactCount: 0,
        toolActivity: [
          { kind: "started", toolName: null, timestamp: "t" },
          { kind: "failed", toolName: null, timestamp: "t" },
          { kind: "started", toolName: "web_search", timestamp: "t" },
        ],
      })],
    });
    const failedLines = text(primaryCalloutLines(failed.primaries[1]!, failed, now));
    expect(failedLines[0]).toBe("02 · REPLY · FAILED");
    expect(failedLines[3]).toBe("TOOL FAIL · WEB_SEARCH OPEN");
    expect(failedLines[4]).toBe("RATE_LIMITED");

    const bare = text(primaryCalloutLines(
      { ...primary("m", "user", "x", "none"), createdAt: undefined },
      facts({ primaries: [primary("m", "user", "x", "none")], turns: [] }),
      now,
    ));
    expect(bare).toEqual(["01 · YOU"]);
  });

  test("describe a related particle: kind, source, anchors with similarity, and media", () => {
    const all = facts({
      relations: [
        { anchorId: "reply", satelliteId: "sat", similarity: 0.92, rank: 1 },
        { anchorId: "prompt", satelliteId: "sat", similarity: 0.61, rank: 2 },
      ],
    });
    expect(text(satelliteCalloutLines(satellite, all))).toEqual([
      "RELATED · RESPONSE",
      "CONVERSATION · SIMPLE CRM",
      "0.92 · ANCHORS 01 · 02",
      "1 IMAGE",
    ]);
    expect(text(satelliteCalloutLines({ ...satellite, sourceTitle: undefined, media: undefined }, facts({ relations: [] }))))
      .toEqual(["RELATED · RESPONSE"]);
  });
});

const positions = new Map<string, THREE.Vector3>([
  ["prompt", new THREE.Vector3(-2, 1, -8)],
  ["reply", new THREE.Vector3(2, -1, -8)],
  ["sat", new THREE.Vector3(5, 2, -9)],
]);
const sources: SpatialHudPositionSources = {
  primaryPosition: (id, target) => {
    const position = positions.get(id);
    if (position === undefined || id === "sat") return false;
    target.copy(position);
    return true;
  },
  providerPosition: () => false,
  sourcePosition: () => false,
  primaryFootprint: () => ({ width: 3, height: 1.4 }),
  satellitePosition: (id, target) => {
    if (id !== "sat") return false;
    target.copy(positions.get("sat")!);
    return true;
  },
  satelliteFootprint: () => ({ width: 2, height: 0.9 }),
};

describe("HUD callout layer", () => {
  test("brackets the selected card, plates only hovered cards and particles, never in the reader", () => {
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockImplementation(
      () => fakeCanvasContext() as unknown as CanvasRenderingContext2D,
    );
    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(48, 1, 0.1, 100);
    camera.position.set(0, 0, 4);
    camera.updateMatrixWorld();
    const hud = createSpatialHudCallout(scene);
    hud.setPalette(DARK_SPATIAL_PALETTE);
    hud.sync(facts());
    const reticle = scene.getObjectByName(`${SPATIAL_HUD_NAME_PREFIX}reticle`) as THREE.LineSegments<THREE.BufferGeometry, THREE.LineBasicMaterial>;
    const plate = scene.getObjectByName(`${SPATIAL_HUD_NAME_PREFIX}plate`) as THREE.Mesh<THREE.PlaneGeometry, THREE.MeshBasicMaterial>;

    // Nothing in the reader.
    hud.setFocus({ reticlePrimaryId: "reply", plate: { kind: "primary", id: "reply" } });
    expect(hud.update(1 / 60, camera, sources)).toBe(false);
    expect(reticle.visible).toBe(false);
    expect(plate.visible).toBe(false);

    // A selection alone: bracket, no plate.
    hud.setMode("sphere");
    hud.setFocus({ reticlePrimaryId: "reply" });
    expect(hud.update(1 / 60, camera, sources)).toBe(true);
    expect(reticle.visible).toBe(true);
    expect(reticle.geometry.drawRange.count).toBe(16);
    expect(plate.visible).toBe(false);
    const positionsAttribute = reticle.geometry.getAttribute("position");
    const firstCornerX = positionsAttribute.getX(0);
    for (let frame = 0; frame < 30; frame += 1) hud.update(1 / 60, camera, sources);
    expect(hud.update(1 / 60, camera, sources)).toBe(false);
    const card = positions.get("reply")!;
    expect(Math.abs(positionsAttribute.getX(0) - card.x)).toBeLessThan(Math.abs(firstCornerX - card.x));
    expect(Math.abs(positionsAttribute.getX(0) - card.x)).toBeCloseTo(3 * 0.5 + 0.16, 6);

    // Hovering the card adds the leader and a compact plate up and to the right.
    hud.setFocus({ reticlePrimaryId: "reply", plate: { kind: "primary", id: "reply" } });
    expect(hud.update(1 / 60, camera, sources)).toBe(true);
    expect(reticle.geometry.drawRange.count).toBe(20);
    expect(plate.visible).toBe(true);
    expect(plate.scale.x).toBeLessThanOrEqual(1.5);
    expect(plate.scale.x).toBeLessThan(3 * 0.65);
    expect(plate.scale.y).toBeLessThan(plate.scale.x);
    expect(plate.position.x).toBeGreaterThan(card.x + 1.5);
    expect(plate.position.y).toBeGreaterThan(card.y + 0.7);
    expect(plate.quaternion.angleTo(camera.quaternion)).toBeLessThan(1e-6);
    for (let frame = 0; frame < 30; frame += 1) hud.update(1 / 60, camera, sources);
    expect(hud.update(1 / 60, camera, sources)).toBe(false);
    expect(plate.material.opacity).toBeCloseTo(1, 6);

    // Hovering a related particle keeps the selected card's bracket and
    // moves the plate to the particle.
    hud.setFocus({ reticlePrimaryId: "reply", plate: { kind: "satellite", id: "sat" } });
    hud.update(1 / 60, camera, sources);
    expect(reticle.geometry.drawRange.count).toBe(20);
    expect(plate.visible).toBe(true);
    const particle = positions.get("sat")!;
    expect(plate.position.x).toBeGreaterThan(particle.x + 1);
    expect(plate.position.y).toBeGreaterThan(particle.y + 0.45);
    expect(Math.abs(positionsAttribute.getX(0) - card.x)).toBeCloseTo(3 * 0.5 + 0.16, 6);

    // A particle alone: leader and plate, no bracket.
    hud.setFocus({ plate: { kind: "satellite", id: "sat" } });
    hud.update(1 / 60, camera, sources);
    expect(reticle.geometry.drawRange.count).toBe(4);
    expect(plate.visible).toBe(true);

    hud.setFocus(undefined);
    hud.update(1 / 60, camera, sources);
    expect(reticle.visible).toBe(false);
    expect(plate.visible).toBe(false);
    hud.setFocus({ reticlePrimaryId: "missing", plate: { kind: "primary", id: "missing" } });
    hud.update(1 / 60, camera, sources);
    expect(reticle.visible).toBe(false);
    expect(plate.visible).toBe(false);
    hud.dispose();
    expect(scene.children).toEqual([]);
  });
});

describe("HUD plate detail by distance", () => {
  test("keeps only the identity and timing lines while the plate is small on screen", () => {
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockImplementation(
      () => fakeCanvasContext() as unknown as CanvasRenderingContext2D,
    );
    const overlay = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(48, 1, 0.1, 100);
    camera.position.set(0, 0, 4);
    camera.updateMatrixWorld();
    const hud = createSpatialHudCallout(overlay);
    hud.setPalette(DARK_SPATIAL_PALETTE);
    hud.setMode("sphere");
    hud.sync({
      turns: [turn()],
      primaries: [primary("u1", "user", "u1"), primary("a1", "assistant", "a1")],
      satellites: [],
      relations: [],
      bodies: [],
    });
    const sources: SpatialHudPositionSources = {
      primaryPosition: (_id, target) => {
        target.set(0, 0, -8);
        return true;
      },
      providerPosition: () => false,
      sourcePosition: () => false,
      primaryFootprint: () => ({ width: 3, height: 1.4 }),
      satellitePosition: () => false,
      satelliteFootprint: () => undefined,
    };
    const plate = overlay.getObjectByName("spatial-hud:plate") as THREE.Mesh<THREE.PlaneGeometry, THREE.MeshBasicMaterial>;
    const lineCount = () => ((plate.material.map as THREE.CanvasTexture).image.height - 40) / 40;
    hud.setFocus({ reticlePrimaryId: "a1", plate: { kind: "primary", id: "a1" } });
    const now = Date.parse("2026-09-26T15:32:00.000Z");
    hud.update(1 / 60, camera, sources, now, 4000);
    expect(lineCount()).toBeGreaterThanOrEqual(4);
    hud.update(1 / 60, camera, sources, now, 40);
    expect(lineCount()).toBe(2);
    // Between the two thresholds the plate keeps what it shows.
    hud.update(1 / 60, camera, sources, now, 900);
    expect(lineCount()).toBe(2);
    hud.update(1 / 60, camera, sources, now, 4000);
    expect(lineCount()).toBeGreaterThanOrEqual(4);
    hud.dispose();
  });
});
