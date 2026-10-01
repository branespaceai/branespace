import * as THREE from "three";
import { DARK_SPATIAL_PALETTE, type ResolvedSpatialPalette } from "../../geometry/spatialPalette";
import type { SpatialRendererMode, SpatialRendererProjection } from "../host/contracts";
import type { ProvenancePositionSources } from "../layers/provenanceThreads";
import { additiveLineMaterial, createUnitCircleGeometry } from "../layers/sceneGeometry";

export const SPATIAL_ARRIVAL_RIPPLE_NAME_PREFIX = "spatial-arrival-ripple:";
const RIPPLE_POOL = 4;
const RIPPLE_SECONDS = 0.9;
const RIPPLE_START_RADIUS = 0.6;
const RIPPLE_END_RADIUS = 3.4;
const RIPPLE_OPACITY = 0.85;
const MAX_STEP_SECONDS = 0.05;
/** A card that never gets a live position within this long is not echoed. */
const RIPPLE_WAIT_SECONDS = 2;

interface RippleSlot {
  readonly ring: THREE.Line;
  readonly material: THREE.LineBasicMaterial;
  primaryId: string | undefined;
  age: number;
  waited: number;
}

/**
 * A ring that spreads once from a message that has just landed in the
 * scene and dies away, the way a signal ripples across a console. It
 * answers only a real arrival: a primary the projection did not hold a
 * moment ago. The first projection is the baseline, never an arrival, and
 * without animation nothing spreads.
 */
export function createSpatialArrivalRipples(scene: THREE.Scene) {
  const geometry = createUnitCircleGeometry(48);
  const slots: RippleSlot[] = Array.from({ length: RIPPLE_POOL }, (_, index) => {
    const material = additiveLineMaterial(RIPPLE_OPACITY, false);
    const ring = new THREE.Line(geometry, material);
    ring.name = `${SPATIAL_ARRIVAL_RIPPLE_NAME_PREFIX}${index}`;
    ring.renderOrder = 57;
    ring.frustumCulled = false;
    ring.visible = false;
    scene.add(ring);
    return { ring, material, primaryId: undefined, age: 0, waited: 0 };
  });
  let known: Set<string> | undefined;
  let mode: SpatialRendererMode = "reader";
  const pending: string[] = [];
  const position = new THREE.Vector3();
  const cameraQuaternion = new THREE.Quaternion();

  /** New primaries since the last projection are arrivals to echo. */
  function sync(projection: SpatialRendererProjection): void {
    const ids = new Set(projection.primary.map((primary) => primary.id));
    if (known !== undefined) {
      for (const id of ids) if (!known.has(id)) pending.push(id);
    }
    known = ids;
  }

  function setMode(next: SpatialRendererMode): void {
    mode = next;
    if (mode === "reader") clear();
  }

  function setPalette(palette: ResolvedSpatialPalette = DARK_SPATIAL_PALETTE): void {
    for (const slot of slots) slot.material.color.set(palette.hologram);
  }

  function clear(): void {
    pending.length = 0;
    for (const slot of slots) {
      slot.primaryId = undefined;
      slot.ring.visible = false;
    }
  }

  /** Returns true while a ring is still spreading; frames then continue. */
  function update(
    dt: number,
    camera: THREE.Camera,
    animate: boolean,
    sources: ProvenancePositionSources,
  ): boolean {
    if (mode === "reader" || !animate) {
      clear();
      return false;
    }
    for (const slot of slots) {
      if (slot.primaryId !== undefined || pending.length === 0) continue;
      slot.primaryId = pending.shift();
      slot.age = 0;
      slot.waited = 0;
    }
    camera.getWorldQuaternion(cameraQuaternion);
    const step = dt > 0 ? Math.min(dt, MAX_STEP_SECONDS) : 0;
    let moving = false;
    for (const slot of slots) {
      if (slot.primaryId === undefined) continue;
      if (!sources.primaryPosition(slot.primaryId, position)) {
        slot.waited += step;
        if (slot.waited >= RIPPLE_WAIT_SECONDS) slot.primaryId = undefined;
        slot.ring.visible = false;
        continue;
      }
      slot.age += step;
      const progress = slot.age / RIPPLE_SECONDS;
      if (progress >= 1) {
        slot.primaryId = undefined;
        slot.ring.visible = false;
        continue;
      }
      const eased = 1 - (1 - progress) * (1 - progress);
      slot.ring.position.copy(position);
      slot.ring.quaternion.copy(cameraQuaternion);
      slot.ring.scale.setScalar(THREE.MathUtils.lerp(RIPPLE_START_RADIUS, RIPPLE_END_RADIUS, eased));
      slot.material.opacity = RIPPLE_OPACITY * (1 - progress);
      slot.ring.visible = true;
      moving = true;
    }
    return moving || pending.length > 0;
  }

  function dispose(): void {
    for (const slot of slots) {
      slot.ring.removeFromParent();
      slot.material.dispose();
    }
    geometry.dispose();
  }

  return { sync, setMode, setPalette, update, dispose };
}
