import * as THREE from "three";
import { afterEach, describe, expect, test, vi } from "vitest";
import { DARK_SPATIAL_PALETTE } from "../../geometry/spatialPalette";
import { fakeCanvasContext } from "../../semantics/fixtures.test.fixture";
import type { SpatialRendererPrimary, SpatialRendererSatellite } from "../host/contracts";
import type { SpatialHudFacts, SpatialHudPositionSources } from "./hudCallout";
import { createSpatialHudCallout } from "./hudCallout";
import { calloutSpaceContains, projectCalloutAnchor } from "./calloutLayout";
import {
  MAX_RELATION_CALLOUTS,
  SPATIAL_RELATION_CALLOUT_NAME_PREFIX,
  createSpatialRelationCallouts,
  relationCalloutEntries,
} from "./relationCallouts";

afterEach(() => vi.restoreAllMocks());

function primary(id: string, role: "user" | "assistant", summary: string): SpatialRendererPrimary {
  return {
    id, role, title: role === "user" ? "You" : "Assistant", summary, braneId: id, turnId: "turn",
    element: document.createElement("article"),
    cardElement: document.createElement("button"),
  };
}

function satellite(id: string, title: string, sourceTitle?: string): SpatialRendererSatellite {
  return { id, type: "Related response", title, summary: "", role: "assistant", sourceTitle, sourceKind: "conversation" };
}

function facts(): SpatialHudFacts {
  return {
    turns: [],
    primaries: [
      primary("p1", "user", "List my Downloads folder. Then sort it by size please."),
      primary("p2", "assistant", "Your folder holds eight files."),
    ],
    satellites: Array.from({ length: 8 }, (_, index) => satellite(`s${index}`, `Neighbor ${index} says hello.`, index % 2 ? "Simple CRM" : undefined)),
    relations: [
      { anchorId: "p2", satelliteId: "s0", similarity: 0.61, rank: 1 },
      { anchorId: "p1", satelliteId: "s0", similarity: 0.93, rank: 1 },
      { anchorId: "p1", satelliteId: "s0", similarity: 0.93, rank: 1 },
      ...Array.from({ length: 8 }, (_, index) => ({ anchorId: "p2", satelliteId: `s${index}`, similarity: 0.9 - index * 0.05, rank: index + 1 })),
    ],
    bodies: [],
  };
}

describe("relation callout entries", () => {
  test("interleaves provider ranks even when one lane reports larger scores", () => {
    const all = facts();
    const relations = [0, 1, 2, 3, 4, 5].map((index) => ({
      anchorId: "p2", satelliteId: `s${index}`, rank: Math.floor(index / 2) + 1,
      streamOrder: index % 2, similarity: index % 2 === 0 ? 0.3 - index * 0.01 : 1,
    }));
    const sorted = relationCalloutEntries({kind: "primary", id: "p2"}, {...all, relations: [...relations].reverse()});
    expect(sorted.map(entry => entry.target.id)).toEqual(relations.map(relation => relation.satelliteId));
    const unranked = relations.map(({anchorId, satelliteId, similarity}) => ({anchorId, satelliteId, similarity}));
    expect(relationCalloutEntries({kind: "primary", id: "p2"}, {...all, relations: unranked})[0]?.target.id).toBe("s1");
  });
  test("rank the strongest related branes first, capped, score then identity then lead", () => {
    const all = facts();
    const forParticle = relationCalloutEntries({ kind: "satellite", id: "s0" }, all);
    expect(forParticle.map((entry) => entry.target)).toEqual([
      { kind: "primary", id: "p1" },
      { kind: "primary", id: "p2" },
    ]);
    expect(forParticle[0]?.lines.map((line) => line.text)).toEqual([
      "0.93 · 01 · YOU",
      "List my Downloads folder.",
    ]);
    const forMessage = relationCalloutEntries({ kind: "primary", id: "p2" }, all);
    expect(forMessage).toHaveLength(MAX_RELATION_CALLOUTS);
    expect(forMessage[0]?.target).toEqual({ kind: "satellite", id: "s0" });
    expect(forMessage[0]?.lines[0]?.text).toBe("0.90 · RESPONSE");
    expect(forMessage[1]?.lines.map((line) => line.text)).toEqual([
      "0.85 · RESPONSE · SIMPLE CRM",
      "Neighbor 1 says hello.",
    ]);
    expect(relationCalloutEntries({ kind: "primary", id: "none" }, all)).toEqual([]);
  });
});

describe("relation callouts layer", () => {
  test("keeps the HUD and every paged relation inside a short viewport beside the actual inspector", () => {
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockImplementation(
      () => fakeCanvasContext() as unknown as CanvasRenderingContext2D,
    );
    const overlay = new THREE.Scene();
    const camera = new THREE.OrthographicCamera(-2, 2, 1, -1, 0.1, 100);
    camera.updateMatrixWorld();
    const view = {width: 360, height: 180, inspector: {left: 205, right: 357, top: 67, bottom: 177}};
    const primaryPosition = new THREE.Vector3(1.7, -0.83, -5);
    const sources: SpatialHudPositionSources = {
      primaryPosition: (_, out) => { out.copy(primaryPosition); return true; },
      satellitePosition: (_, out) => { out.set(-4, -5, -5); return true; },
      providerPosition: () => false, sourcePosition: () => false,
      primaryFootprint: () => ({width: 2, height: 1}), satelliteFootprint: () => ({width: 1, height: 0.4}),
    };
    const focus = {kind: "primary", id: "p2"} as const;
    const hud = createSpatialHudCallout(overlay);
    hud.sync(facts());
    hud.setMode("sphere");
    hud.setFocus({plate: focus});
    hud.update(0, camera, sources, Date.now(), view.height, false, view);
    expect(hud.bounds()).toBeDefined();
    expect(calloutSpaceContains(view, hud.bounds()!)).toBe(true);
    const callouts = createSpatialRelationCallouts(overlay);
    callouts.sync(facts());
    callouts.setMode("sphere");
    callouts.setFocus(focus);
    const keys = ["0", "1", "2", "3", "4", "5", "more"];
    const found: string[] = [];
    let firstCount = 0;
    for (let page = 0; found.length < 8 && page < 8; page++) {
      callouts.update(1 / 60, camera, true, sources, view.height, Date.now(), view, hud.bounds());
      let count = 0;
      for (const key of keys) {
        const plate = overlay.getObjectByName(SPATIAL_RELATION_CALLOUT_NAME_PREFIX + key)!;
        if (!plate.visible) continue;
        const point = projectCalloutAnchor(plate.position, camera, view)!;
        const bounds = {
          left: point.x - point.scaleX * plate.scale.x / 2, right: point.x + point.scaleX * plate.scale.x / 2,
          top: point.y - point.scaleY * plate.scale.y / 2, bottom: point.y + point.scaleY * plate.scale.y / 2,
        };
        // Projecting the world position back to CSS pixels introduces float round-off.
        const interior = {left: bounds.left + 0.001, right: bounds.right - 0.001, top: bounds.top + 0.001, bottom: bounds.bottom - 0.001};
        expect(calloutSpaceContains(view, interior, hud.bounds())).toBe(true);
        const ndc = plate.position.clone().project(camera);
        const pick = callouts.pick(new THREE.Vector2(ndc.x, ndc.y), camera)!;
        if (key === "more") expect(pick).toEqual({index: MAX_RELATION_CALLOUTS, page: true});
        else if ("target" in pick) { found.push(pick.target.id); count++; }
      }
      if (page === 0) firstCount = count;
      expect(count).toBeGreaterThan(0);
      callouts.nextPage();
    }
    expect(firstCount).toBeLessThan(MAX_RELATION_CALLOUTS);
    expect(found).toEqual(Array.from({length: 8}, (_, index) => `s${index}`));
    callouts.update(0, camera, false, sources, view.height, Date.now(), view, hud.bounds());
    const first = overlay.getObjectByName(SPATIAL_RELATION_CALLOUT_NAME_PREFIX + "0")!.position.clone().project(camera);
    expect(callouts.pick(new THREE.Vector2(first.x, first.y), camera)).toMatchObject({target: {id: "s0"}});
    hud.dispose();
    callouts.dispose();
  });
  test("glides each plate from its brane into a ranked stack beside the hovered brane, then answers picks", () => {
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockImplementation(
      () => fakeCanvasContext() as unknown as CanvasRenderingContext2D,
    );
    const overlay = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(48, 1, 0.1, 100);
    camera.position.set(0, 0, 4);
    camera.updateMatrixWorld();
    const callouts = createSpatialRelationCallouts(overlay);
    callouts.setPalette(DARK_SPATIAL_PALETTE);
    callouts.sync(facts());
    const positions = new Map<string, THREE.Vector3>([
      ["p1", new THREE.Vector3(-2, 1, -8)],
      ["p2", new THREE.Vector3(2, -1, -40)],
      ["s0", new THREE.Vector3(4, 2, -9)],
    ]);
    const sources: SpatialHudPositionSources = {
      primaryPosition: (id, target) => {
        const value = positions.get(id);
        if (value === undefined || id.startsWith("s")) return false;
        target.copy(value);
        return true;
      },
      providerPosition: () => false,
      sourcePosition: () => false,
      primaryFootprint: () => ({ width: 3, height: 1.4 }),
      satellitePosition: (id, target) => {
        const value = positions.get(id);
        if (value === undefined || !id.startsWith("s")) return false;
        target.copy(value);
        return true;
      },
      satelliteFootprint: () => ({ width: 2, height: 0.9 }),
    };
    const plate = (index: number) =>
      overlay.getObjectByName(`${SPATIAL_RELATION_CALLOUT_NAME_PREFIX}${index}`) as THREE.Mesh<THREE.PlaneGeometry, THREE.MeshBasicMaterial>;
    const lines = (name: string) =>
      overlay.getObjectByName(`${SPATIAL_RELATION_CALLOUT_NAME_PREFIX}${name}`) as THREE.LineSegments<THREE.BufferGeometry, THREE.LineBasicMaterial>;
    const rail = lines("rail");
    const tethers = lines("tethers");
    const tetherStrength = (index: number) =>
      (tethers.geometry.getAttribute("color") as THREE.BufferAttribute).getX(index * 2);
    const tetherBraneEnd = (index: number) =>
      (tethers.geometry.getAttribute("color") as THREE.BufferAttribute).getX(index * 2 + 1);
    const ndcOf = (object: THREE.Object3D) => {
      const projected = object.position.clone().project(camera);
      return new THREE.Vector2(projected.x, projected.y);
    };
    const focus = positions.get("s0")!;

    callouts.setFocus({ kind: "satellite", id: "s0" });
    expect(callouts.update(1 / 60, camera, true, sources)).toBe(false);
    expect(plate(0).visible).toBe(false);

    // First frame in a scene: the strongest plate has just left its brane,
    // small and faint, and the second still waits its beat.
    callouts.setMode("sphere");
    expect(callouts.update(1 / 60, camera, true, sources)).toBe(true);
    expect(plate(0).visible).toBe(true);
    expect(plate(1).visible).toBe(true);
    expect(plate(2).visible).toBe(false);
    expect(plate(0).position.distanceTo(positions.get("p1")!)).toBeLessThan(3);
    expect(plate(0).material.opacity).toBeGreaterThan(0);
    expect(plate(0).material.opacity).toBeLessThan(0.1);
    expect(plate(1).material.opacity).toBe(0);
    // The rail's three segments and one tether per plate, rising together.
    expect(rail.geometry.drawRange.count).toBe(6);
    expect(tethers.geometry.drawRange.count).toBe(4);
    expect(tethers.material.opacity).toBeCloseTo(rail.material.opacity, 6);
    expect(rail.material.opacity).toBeGreaterThan(0);
    expect(rail.material.opacity).toBeLessThan(0.1);
    expect(tetherStrength(0)).toBe(1);

    // Landed but the tethers still settling: frames keep coming.
    for (let frame = 0; frame < 30; frame += 1) callouts.update(1 / 60, camera, true, sources);
    expect(plate(1).material.opacity).toBe(1);
    expect(callouts.update(1 / 60, camera, true, sources)).toBe(true);
    expect(tetherStrength(0)).toBeLessThan(1);
    expect(tetherStrength(0)).toBeGreaterThan(0.3);
    expect(rail.material.opacity).toBeCloseTo(0.9, 6);

    // Settled: both plates share the rail's column right of the hovered
    // brane, the strongest on top, at the hovered brane's width, and the
    // tethers rest as a trace.
    for (let frame = 0; frame < 30; frame += 1) callouts.update(1 / 60, camera, true, sources);
    expect(callouts.update(1 / 60, camera, true, sources)).toBe(false);
    expect(tethers.material.opacity).toBeCloseTo(0.9, 6);
    expect(tetherStrength(0)).toBeCloseTo(0.3, 6);
    expect(tetherStrength(1)).toBeCloseTo(0.3, 6);
    // A brane far deeper than the hovered one keeps a quarter of the light
    // at its end of the tether; one at the same depth keeps it all.
    expect(tetherBraneEnd(0)).toBeCloseTo(0.3, 6);
    expect(tetherBraneEnd(1)).toBeCloseTo(0.3 * 0.25, 6);
    expect(plate(0).material.opacity).toBe(1);
    expect(plate(1).material.opacity).toBe(1);

    // A pick names the brane a plate stands for; hovering it rests the
    // other plates and gives its tether full strength.
    expect(callouts.pick(ndcOf(plate(1)), camera)).toEqual({
      index: 1,
      target: { kind: "primary", id: "p2" },
      anchorId: undefined,
    });
    expect(callouts.pick(new THREE.Vector2(-0.95, -0.95), camera)).toBeUndefined();
    callouts.setHovered(1);
    callouts.update(1 / 60, camera, true, sources);
    expect(plate(0).material.opacity).toBeCloseTo(0.72, 6);
    expect(plate(1).material.opacity).toBe(1);
    expect(tetherStrength(0)).toBeCloseTo(0.3, 6);
    expect(tetherStrength(1)).toBe(1);
    callouts.setHovered(undefined);
    expect(plate(0).position.x).toBeCloseTo(plate(1).position.x, 6);
    expect(plate(0).position.x).toBeGreaterThan(focus.x + 1);
    expect(plate(0).position.z).toBeCloseTo(focus.z, 6);
    expect(plate(0).position.y).toBeLessThan(focus.y);
    expect(plate(1).position.y).toBeLessThan(plate(0).position.y - 0.3);
    expect(plate(0).scale.x).toBeCloseTo(1.24, 6);
    expect(plate(1).scale.x).toBeCloseTo(1.24, 6);

    // Without animation the stack simply appears in place.
    callouts.setFocus({ kind: "primary", id: "p2" });
    callouts.update(1 / 60, camera, false, sources);
    expect(plate(0).visible).toBe(true);
    expect(plate(1).visible).toBe(false);
    expect(plate(0).material.opacity).toBe(1);
    expect(plate(0).position.x).toBeGreaterThan(positions.get("p2")!.x + 1.5);
    expect(tethers.geometry.drawRange.count).toBe(2);
    expect(tetherStrength(0)).toBeCloseTo(0.3, 6);
    expect(rail.material.opacity).toBeCloseTo(0.9, 6);
    // A related particle's plate carries the hovered message as its anchor.
    expect(callouts.pick(ndcOf(plate(0)), camera)).toEqual({
      index: 0,
      target: { kind: "satellite", id: "s0" },
      anchorId: "p2",
    });
    // Up close the plate adds the particle's telemetry; far away it keeps two lines.
    const lineCount = () => ((plate(0).material.map as THREE.CanvasTexture).image.height - 40) / 40;
    expect(lineCount()).toBeGreaterThanOrEqual(3);
    callouts.update(1 / 60, camera, false, sources, 40);
    expect(lineCount()).toBe(2);

    callouts.setFocus(undefined);
    callouts.update(1 / 60, camera, true, sources);
    expect(plate(0).visible).toBe(false);
    expect(rail.visible).toBe(false);
    expect(tethers.visible).toBe(false);
    callouts.dispose();
    expect(overlay.children).toEqual([]);
  });
});
