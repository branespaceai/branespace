// @vitest-environment node
import * as THREE from "three";
import { describe, expect, test } from "vitest";
import {
  FOCUS_FALLOFF,
  FOCUS_MIN_RADIUS,
  MAX_FOCUS_REGIONS,
  RackFocus,
  SceneFocusTracker,
  createFocusRegion,
  focusCandidatesFor,
  focusSoftness,
  projectFocusRegion,
  relatedFocusTargets,
  type SceneFocusSources,
  type SceneFocusTarget,
} from "./sceneFocus";

describe("scene focus region", () => {
  test("projects a card footprint to a centered ellipse that shrinks with distance", () => {
    const camera = new THREE.PerspectiveCamera(48, 2, 0.1, 100);
    camera.position.set(0, 0, 5);
    camera.lookAt(0, 0, 0);
    camera.updateMatrixWorld();
    const region = createFocusRegion();
    expect(projectFocusRegion(camera, new THREE.Vector3(0, 0, 0), { width: 2.2, height: 1 }, region)).toBe(true);
    expect(region.center.x).toBeCloseTo(0.5, 6);
    expect(region.center.y).toBeCloseTo(0.5, 6);
    expect(region.radius.x).toBeGreaterThan(FOCUS_MIN_RADIUS);
    // Wider than tall, and the aspect ratio halves the horizontal uv extent.
    expect(region.radius.x).toBeGreaterThan(region.radius.y);
    const near = { x: region.radius.x, y: region.radius.y };

    camera.position.set(0, 0, 20);
    camera.updateMatrixWorld();
    projectFocusRegion(camera, new THREE.Vector3(0, 0, 0), { width: 2.2, height: 1 }, region);
    expect(region.radius.x).toBeLessThan(near.x);
    expect(region.radius.y).toBeLessThan(near.y);

    // A card off to the right lands right of center, in y-up uv space.
    projectFocusRegion(camera, new THREE.Vector3(4, 3, 0), { width: 2.2, height: 1 }, region);
    expect(region.center.x).toBeGreaterThan(0.5);
    expect(region.center.y).toBeGreaterThan(0.5);

    // Nothing behind the camera can be focused.
    expect(projectFocusRegion(camera, new THREE.Vector3(0, 0, 30), { width: 2.2, height: 1 }, region)).toBe(false);
  });

  test("softness is zero inside the region, ramps through the falloff, and scales with strength", () => {
    const region = { center: new THREE.Vector2(0.5, 0.5), radius: new THREE.Vector2(0.1, 0.2) };
    expect(focusSoftness(region, 0.5, 0.5, 1)).toBe(0);
    expect(focusSoftness(region, 0.6, 0.5, 1)).toBe(0);
    const mid = focusSoftness(region, 0.5 + 0.1 * (1 + FOCUS_FALLOFF) / 2, 0.5, 1);
    expect(mid).toBeGreaterThan(0.4);
    expect(mid).toBeLessThan(0.6);
    expect(focusSoftness(region, 0.5, 0.5 + 0.2 * FOCUS_FALLOFF, 1)).toBe(1);
    expect(focusSoftness(region, 0.9, 0.5, 0.5)).toBe(0.5);
  });

  test("racks between sharp and soft over time and snaps when immediate", () => {
    const rack = new RackFocus();
    expect(rack.update(1 / 60, false)).toBe(false);
    rack.setActive(true);
    expect(rack.update(1 / 60, false)).toBe(true);
    expect(rack.strength).toBeGreaterThan(0);
    expect(rack.strength).toBeLessThan(1);
    let frames = 1;
    while (rack.update(1 / 60, false)) frames += 1;
    expect(rack.strength).toBe(1);
    expect(frames).toBeGreaterThan(10);
    expect(frames).toBeLessThan(30);
    rack.setActive(false);
    expect(rack.update(1 / 60, true)).toBe(false);
    expect(rack.strength).toBe(0);
  });
});

describe("scene focus tracker", () => {
  test("prefers the hovered particle, falls back to the card when it has no position", () => {
    expect(focusCandidatesFor({ hoveredSatelliteId: "s", hoveredPrimaryId: "h", selectedPrimaryId: "p" }))
      .toEqual([{ kind: "satellite", id: "s" }, { kind: "primary", id: "h" }]);
    expect(focusCandidatesFor({ selectedPrimaryId: "p" })).toEqual([{ kind: "primary", id: "p" }]);
    expect(focusCandidatesFor({ instrumentSatelliteId: "i", selectedPrimaryId: "p" }))
      .toEqual([{ kind: "satellite", id: "i" }, { kind: "primary", id: "p" }]);
    expect(focusCandidatesFor({ hoveredSatelliteId: "s", instrumentSatelliteId: "i" }))
      .toEqual([{ kind: "satellite", id: "s" }, { kind: "satellite", id: "i" }]);
    expect(focusCandidatesFor({})).toEqual([]);

    const camera = new THREE.PerspectiveCamera(48, 2, 0.1, 100);
    camera.position.set(0, 0, 5);
    camera.lookAt(0, 0, 0);
    camera.updateMatrixWorld();
    const sources: SceneFocusSources = {
      position: (target, out) => {
        if (target.kind === "satellite") return false;
        out.set(1, 0, 0);
        return true;
      },
      footprint: () => undefined,
    };
    const tracker = new SceneFocusTracker();
    const none = () => [];
    const state = tracker.track(
      camera,
      focusCandidatesFor({ hoveredSatelliteId: "missing", selectedPrimaryId: "card" }),
      none,
      sources,
      1 / 60,
      true,
    );
    expect(state.strength).toBe(1);
    expect(state.regions).toHaveLength(1);
    expect(state.regions[0]?.center.x).toBeGreaterThan(0.5);
    expect(tracker.track(camera, [], none, sources, 1 / 60, true).regions).toEqual([]);
  });

  test("keeps the focus and its relations sharp, strongest first, and fades out in place", () => {
    const relations = [
      { anchorId: "a", satelliteId: "s", similarity: 0.5 },
      { anchorId: "b", satelliteId: "s", similarity: 0.9 },
      { anchorId: "b", satelliteId: "s", similarity: 0.9 },
      { anchorId: "c", satelliteId: "other", similarity: 0.99 },
    ];
    expect(relatedFocusTargets(relations, { kind: "satellite", id: "s" }, 8))
      .toEqual([{ kind: "primary", id: "b" }, { kind: "primary", id: "a" }]);
    expect(relatedFocusTargets(relations, { kind: "primary", id: "b" }, 1))
      .toEqual([{ kind: "satellite", id: "s" }]);
    expect(relatedFocusTargets(relations, { kind: "primary", id: "none" }, 8)).toEqual([]);

    const camera = new THREE.PerspectiveCamera(48, 2, 0.1, 100);
    camera.position.set(0, 0, 5);
    camera.lookAt(0, 0, 0);
    camera.updateMatrixWorld();
    const placed = new Map<string, number>([["s", 0], ["a", -1.5], ["b", 1.5]]);
    const sources: SceneFocusSources = {
      position: (target, out) => {
        const x = placed.get(target.id);
        if (x === undefined) return false;
        out.set(x, 0, 0);
        return true;
      },
      footprint: () => undefined,
    };
    const related = (focus: SceneFocusTarget) => relatedFocusTargets(relations, focus, MAX_FOCUS_REGIONS - 1);
    const tracker = new SceneFocusTracker();
    const focused = tracker.track(camera, [{ kind: "satellite", id: "s" }], related, sources, 1 / 60, true);
    expect(focused.regions.map((region) => Math.round(region.center.x * 100) / 100))
      .toEqual([0.5, 0.67, 0.33]);
    // The rack-out keeps the last islands so nothing flashes fully soft.
    const fading = tracker.track(camera, [], related, sources, 1 / 60, false);
    expect(fading.strength).toBeGreaterThan(0);
    expect(fading.strength).toBeLessThan(1);
    expect(fading.regions).toHaveLength(3);
    expect(tracker.track(camera, [], related, sources, 1 / 60, true).regions).toEqual([]);
  });

  test("reserves focus for the pinned satellite and hovered target even with many shared anchors", () => {
    const camera = new THREE.PerspectiveCamera(48, 1, 0.1, 100);
    camera.position.z = 5;
    camera.updateMatrixWorld();
    const visited: string[] = [];
    const sources: SceneFocusSources = {
      position: (target, out) => { visited.push(target.id); out.set(0, 0, 0); return true; },
      footprint: () => undefined,
    };
    const hover = { kind: "satellite", id: "hovered" } as const;
    const related = (target: SceneFocusTarget): SceneFocusTarget[] => [
      { kind: "primary", id: "shared" },
      ...Array.from({ length: MAX_FOCUS_REGIONS }, (_, index) =>
        ({ kind: "primary", id: `${target.id}-${index}` }) as const),
    ];
    const tracker = new SceneFocusTracker();
    const state = tracker.track(camera, [hover], related, sources, 0, true, "pinned");
    expect(state.regions).toHaveLength(MAX_FOCUS_REGIONS);
    expect(visited.slice(0, 5)).toEqual(["hovered", "pinned", "shared", "pinned-0", "hovered-0"]);
    expect(new Set(visited).size).toBe(visited.length);
    visited.length = 0;
    tracker.track(camera, [], () => [], sources, 0, true, "pinned");
    expect(visited).toEqual(["pinned"]);
    visited.length = 0;
    tracker.track(camera, [hover], () => [], sources, 0, true, hover.id);
    expect(visited).toEqual(["hovered"]);
  });
});
