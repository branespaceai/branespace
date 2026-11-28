import * as THREE from "three";

/**
 * Screen-space focus region in canvas uv (0..1, y up), an ellipse around the
 * focused card's footprint. The scene is transparent and most of its light
 * writes no depth, so a depth-of-field pass cannot tell a link at the card's
 * distance from the far backdrop; rack focus is therefore a soft focus mask
 * around what the pointer holds, applied alike to the GPU frame and to the
 * CSS3D cards.
 */
export interface SceneFocusRegion {
  readonly center: THREE.Vector2;
  readonly radius: THREE.Vector2;
}

/** Beyond this multiple of the region radius the periphery is fully soft. */
export const FOCUS_FALLOFF = 2.4;
/** The sharp region reaches past the card to its plate and near neighbours. */
export const FOCUS_REGION_SCALE = 1.7;
/** A tiny far-away card still keeps a readable island sharp. */
export const FOCUS_MIN_RADIUS = 0.06;
/** How long the focus takes to rack from sharp to soft, or back. */
export const RACK_SECONDS = 0.32;
/** Sharp islands per frame: the focus plus what it relates to, strongest first. */
export const MAX_FOCUS_REGIONS = 16;

const point = new THREE.Vector3();
const edge = new THREE.Vector3();
const right = new THREE.Vector3();
const up = new THREE.Vector3();
const orientation = new THREE.Quaternion();

export function createFocusRegion(): SceneFocusRegion {
  return { center: new THREE.Vector2(0.5, 0.5), radius: new THREE.Vector2(1, 1) };
}

/**
 * Projects a card's world footprint into `target`. Returns false when the
 * card is behind the camera, in which case nothing should be focused.
 */
export function projectFocusRegion(
  camera: THREE.Camera,
  position: THREE.Vector3,
  footprint: { readonly width: number; readonly height: number },
  target: SceneFocusRegion,
): boolean {
  point.copy(position).applyMatrix4(camera.matrixWorldInverse);
  if (!(point.z < 0)) return false;
  point.copy(position).project(camera);
  if (!Number.isFinite(point.x) || !Number.isFinite(point.y)) return false;
  camera.getWorldQuaternion(orientation);
  right.set(1, 0, 0).applyQuaternion(orientation);
  up.set(0, 1, 0).applyQuaternion(orientation);
  edge.copy(position).addScaledVector(right, footprint.width * 0.5).project(camera);
  const halfWidth = Math.abs(edge.x - point.x) * 0.5;
  edge.copy(position).addScaledVector(up, footprint.height * 0.5).project(camera);
  const halfHeight = Math.abs(edge.y - point.y) * 0.5;
  target.center.set((point.x + 1) * 0.5, (point.y + 1) * 0.5);
  target.radius.set(
    Math.max(FOCUS_MIN_RADIUS, halfWidth * FOCUS_REGION_SCALE),
    Math.max(FOCUS_MIN_RADIUS, halfHeight * FOCUS_REGION_SCALE),
  );
  return true;
}

/** Softness at a uv point: 0 inside the region, 1 beyond the falloff. */
export function focusSoftness(
  region: SceneFocusRegion,
  u: number,
  v: number,
  strength: number,
): number {
  const dx = (u - region.center.x) / region.radius.x;
  const dy = (v - region.center.y) / region.radius.y;
  const distance = Math.hypot(dx, dy);
  const t = THREE.MathUtils.clamp((distance - 1) / (FOCUS_FALLOFF - 1), 0, 1);
  return t * t * (3 - 2 * t) * strength;
}

/** Racks the focus strength between sharp (0) and soft (1) over time. */
export class RackFocus {
  strength = 0;
  #target = 0;

  setActive(active: boolean): void {
    this.#target = active ? 1 : 0;
  }

  /** Returns true while the rack is still moving; frames then continue. */
  update(dt: number, immediate: boolean): boolean {
    if (immediate) {
      this.strength = this.#target;
      return false;
    }
    const step = Math.max(0, dt) / RACK_SECONDS;
    this.strength = this.strength < this.#target
      ? Math.min(this.#target, this.strength + step)
      : Math.max(this.#target, this.strength - step);
    return this.strength !== this.#target;
  }
}

export interface SceneFocusTarget {
  readonly kind: "primary" | "satellite";
  readonly id: string;
}

/** Live positions and footprints of the things a focus can land on. */
export interface SceneFocusSources {
  position(target: SceneFocusTarget, out: THREE.Vector3): boolean;
  footprint(target: SceneFocusTarget): { readonly width: number; readonly height: number } | undefined;
}

export interface SceneFocusState {
  /** The sharp islands; empty while the scene is sharp everywhere. */
  readonly regions: readonly SceneFocusRegion[];
  readonly strength: number;
  /** True while the rack is still moving; frames then continue. */
  readonly moving: boolean;
}

const DEFAULT_FOCUS_FOOTPRINT = { width: 2.2, height: 1 } as const;

/**
 * Rack focus follows what the HUD frames, in order of preference: the
 * hovered particle, then the hovered card, else the selected card. The first
 * candidate with a live position wins; a hovered particle that is not in
 * the scene yields to the card.
 */
export function focusCandidatesFor(interaction: {
  readonly hoveredSatelliteId?: string;
  readonly instrumentSatelliteId?: string;
  readonly hoveredPrimaryId?: string;
  readonly selectedPrimaryId?: string;
}): readonly SceneFocusTarget[] {
  const candidates: SceneFocusTarget[] = [];
  if (interaction.hoveredSatelliteId !== undefined) {
    candidates.push({ kind: "satellite", id: interaction.hoveredSatelliteId });
  }
  // A view in hand keeps its particle in focus while nothing is hovered.
  if (
    interaction.instrumentSatelliteId !== undefined &&
    interaction.instrumentSatelliteId !== interaction.hoveredSatelliteId
  ) {
    candidates.push({ kind: "satellite", id: interaction.instrumentSatelliteId });
  }
  const primaryId = interaction.hoveredPrimaryId ?? interaction.selectedPrimaryId;
  if (primaryId !== undefined) candidates.push({ kind: "primary", id: primaryId });
  return candidates;
}

/**
 * The other ends of the relations incident to `focus`, strongest first:
 * a hovered particle's anchoring messages, or a hovered message's related
 * particles. These stay sharp beside the focus; everything else softens.
 */
export function relatedFocusTargets(
  relations: readonly {
    readonly anchorId: string;
    readonly satelliteId: string;
    readonly similarity: number;
  }[],
  focus: SceneFocusTarget,
  limit: number,
): SceneFocusTarget[] {
  const incident = relations
    .filter((relation) =>
      focus.kind === "satellite"
        ? relation.satelliteId === focus.id
        : relation.anchorId === focus.id
    )
    .sort((a, b) => b.similarity - a.similarity);
  const kind = focus.kind === "satellite" ? "primary" : "satellite";
  const seen = new Set<string>();
  const targets: SceneFocusTarget[] = [];
  for (const relation of incident) {
    const id = kind === "primary" ? relation.anchorId : relation.satelliteId;
    if (seen.has(id)) continue;
    seen.add(id);
    targets.push({ kind, id });
    if (targets.length >= limit) break;
  }
  return targets;
}

/**
 * Follows the focus frame by frame. The first candidate with a live
 * position becomes the focus. A pinned satellite keeps its own island while
 * another target is hovered. Both keep their strongest links sharp as space permits.
 * While the focus racks out
 * the last islands are kept, so the scene fades in place rather than
 * flashing fully soft.
 */
export class SceneFocusTracker {
  readonly #rack = new RackFocus();
  readonly #pool = Array.from({ length: MAX_FOCUS_REGIONS }, () => createFocusRegion());
  #regions: SceneFocusRegion[] = [];
  readonly #position = new THREE.Vector3();

  track(
    camera: THREE.Camera,
    candidates: readonly SceneFocusTarget[],
    related: (focus: SceneFocusTarget) => readonly SceneFocusTarget[],
    sources: SceneFocusSources,
    dt: number,
    immediate: boolean,
    selectedSatelliteId?: string,
  ): SceneFocusState {
    const regions: SceneFocusRegion[] = [];
    const roots: SceneFocusTarget[] = [];
    for (const target of candidates) {
      if (this.#project(camera, target, sources, regions)) {
        roots.push(target);
        break;
      }
    }
    if (selectedSatelliteId !== undefined &&
      !(roots[0]?.kind === "satellite" && roots[0].id === selectedSatelliteId)) {
      const selected = { kind: "satellite", id: selectedSatelliteId } as const;
      if (this.#project(camera, selected, sources, regions)) roots.unshift(selected);
    }
    if (roots.length) {
      const seen = new Set(roots.map(target => `${target.kind}:${target.id}`));
      const neighbors = roots.map(related);
      const longest = Math.max(...neighbors.map(list => list.length));
      for (let i = 0; i < longest && regions.length < MAX_FOCUS_REGIONS; i++) {
        for (const list of neighbors) {
          const target = list[i];
          if (!target || regions.length >= MAX_FOCUS_REGIONS) continue;
          const key = `${target.kind}:${target.id}`;
          if (seen.has(key)) continue;
          seen.add(key);
          this.#project(camera, target, sources, regions);
        }
      }
      this.#regions = regions;
    }
    this.#rack.setActive(roots.length > 0);
    const moving = this.#rack.update(dt, immediate);
    return {
      regions: this.#rack.strength > 0 ? this.#regions : [],
      strength: this.#rack.strength,
      moving,
    };
  }

  #project(
    camera: THREE.Camera,
    target: SceneFocusTarget,
    sources: SceneFocusSources,
    regions: SceneFocusRegion[],
  ): boolean {
    if (!sources.position(target, this.#position)) return false;
    const region = this.#pool[regions.length]!;
    if (
      !projectFocusRegion(
        camera,
        this.#position,
        sources.footprint(target) ?? DEFAULT_FOCUS_FOOTPRINT,
        region,
      )
    ) return false;
    regions.push(region);
    return true;
  }
}
