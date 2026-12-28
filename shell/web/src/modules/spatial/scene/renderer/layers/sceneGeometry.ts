import * as THREE from "three";

/** Shared, backend-neutral building blocks for the scene's hologram layers. */
export const Z_AXIS = new THREE.Vector3(0, 0, 1);

/**
 * Color multiplier for the few things that read as light sources rather than
 * lines: live run rings, active provider light, the globe core. The bloom
 * threshold sits at SDR white, so a hot material must still exceed 1.0 after
 * its opacity is applied; without bloom the extra simply clamps.
 */
export const HOT_LIGHT = 2.8;

export interface SceneFog {
  readonly color: THREE.Color;
  readonly density: number;
}

const DARK_FOG_DENSITY = 0.045;

/**
 * Fog fades far light toward the skin's backdrop, derived from the card
 * surface so the GPU never resolves a `light-dark()`/`color-mix()` token
 * itself. Additive light cannot fade toward white without vanishing, so a
 * light skin gets no fog at all rather than a washed-out scene.
 */
/**
 * Light left on a link end this deep, relative to the end the eye is on.
 * Ends near that depth keep their light; ends far beyond it thin to a
 * quarter, so distant relations read as hairlines instead of clutter.
 */
const DEPTH_FADE_FLOOR = 0.25;
const DEPTH_FADE_NEAR_RATIO = 1.15;
const DEPTH_FADE_FAR_RATIO = 2.4;

export function depthFade(depth: number, reference: number): number {
  if (!(reference > 0)) return 1;
  return THREE.MathUtils.lerp(
    1,
    DEPTH_FADE_FLOOR,
    THREE.MathUtils.smoothstep(depth / reference, DEPTH_FADE_NEAR_RATIO, DEPTH_FADE_FAR_RATIO),
  );
}

/** Every link arcs: this many straight pieces per curve, lifted this much of its chord. */
export const ARC_SEGMENTS = 10;
export const ARC_LIFT = 0.22;

/**
 * The control point of a lifted arc between two points: perpendicular to
 * the chord within the screen plane and bulging toward the camera's up, so
 * every link leaves as a trajectory and crossings separate in height.
 */
export function arcControl(
  from: THREE.Vector3,
  to: THREE.Vector3,
  camera: THREE.Camera,
  out: THREE.Vector3,
  lift = ARC_LIFT,
): THREE.Vector3 {
  const chord = ARC_SCRATCH_CHORD.copy(to).sub(from);
  const length = chord.length();
  const forward = ARC_SCRATCH_FORWARD;
  camera.getWorldDirection(forward);
  const perpendicular = ARC_SCRATCH_PERPENDICULAR.crossVectors(chord, forward);
  const up = ARC_SCRATCH_UP.set(0, 1, 0).applyQuaternion(camera.getWorldQuaternion(ARC_SCRATCH_QUATERNION));
  if (perpendicular.lengthSq() < 1e-10) perpendicular.copy(up);
  else if (perpendicular.dot(up) < 0) perpendicular.negate();
  perpendicular.normalize();
  return out.copy(from).addScaledVector(chord, 0.5).addScaledVector(perpendicular, length * lift);
}

/** A point on the quadratic curve from `a` over `control` to `b`. */
export function bezierPoint(
  a: THREE.Vector3,
  control: THREE.Vector3,
  b: THREE.Vector3,
  t: number,
  out: THREE.Vector3,
): THREE.Vector3 {
  const inverse = 1 - t;
  return out.set(
    inverse * inverse * a.x + 2 * inverse * t * control.x + t * t * b.x,
    inverse * inverse * a.y + 2 * inverse * t * control.y + t * t * b.y,
    inverse * inverse * a.z + 2 * inverse * t * control.z + t * t * b.z,
  );
}

const ARC_SCRATCH_CHORD = new THREE.Vector3();
const ARC_SCRATCH_FORWARD = new THREE.Vector3();
const ARC_SCRATCH_PERPENDICULAR = new THREE.Vector3();
const ARC_SCRATCH_UP = new THREE.Vector3();
const ARC_SCRATCH_QUATERNION = new THREE.Quaternion();

/**
 * How much of its light a relation keeps for its similarity: the strongest
 * links burn full and the weakest thin to under half, so a busy hub reads
 * by weight without hiding anything.
 */
export function relationWeight(similarity: number): number {
  return 0.45 + 0.55 * THREE.MathUtils.clamp((similarity - 0.2) / 0.7, 0, 1);
}

/**
 * Traces a polyline in over `progress` in [0, 1]: each segment draws only
 * once the one before it is complete, so a rail or leader builds itself
 * from its origin outward instead of appearing whole.
 */
export function tracePolyline(
  points: readonly THREE.Vector3[],
  progress: number,
  setSegment: (index: number, from: THREE.Vector3, to: THREE.Vector3) => void,
  scratch: THREE.Vector3,
): void {
  const segments = points.length - 1;
  for (let index = 0; index < segments; index += 1) {
    const local = THREE.MathUtils.clamp(progress * segments - index, 0, 1);
    scratch.lerpVectors(points[index]!, points[index + 1]!, local);
    setSegment(index, points[index]!, scratch);
  }
}

export function sceneFogFor(surface: string): SceneFog {
  const color = new THREE.Color().setStyle(surface);
  return surfaceLuminance(color) > 0.5
    ? { color: color.lerp(new THREE.Color(0xffffff), 0.5), density: 0 }
    : { color: color.lerp(new THREE.Color(0x000000), 0.6), density: DARK_FOG_DENSITY };
}

function surfaceLuminance(color: THREE.Color): number {
  return 0.2126 * color.r + 0.7152 * color.g + 0.0722 * color.b;
}

/**
 * Lens texture (chromatic fringe, light streaks, scanlines) reads as a
 * projection only against a dark backdrop; a light skin keeps a clean image.
 */
export function sceneLensFor(surface: string): boolean {
  return surfaceLuminance(new THREE.Color().setStyle(surface)) <= 0.5;
}

/**
 * A white disc whose alpha falls off toward the edge. Generated in memory so
 * the texture never depends on a 2D canvas context and stays deterministic.
 */
export function createRadialFalloffTexture(
  size: number,
  exponent: number,
): THREE.DataTexture {
  const data = new Uint8Array(size * size * 4);
  const center = (size - 1) / 2;
  for (let y = 0; y < size; y += 1) {
    for (let x = 0; x < size; x += 1) {
      const distance = Math.min(
        1,
        Math.hypot((x - center) / center, (y - center) / center),
      );
      const alpha = (1 - distance) ** exponent;
      const offset = (y * size + x) * 4;
      data[offset] = 255;
      data[offset + 1] = 255;
      data[offset + 2] = 255;
      data[offset + 3] = Math.round(alpha * 255);
    }
  }
  const texture = new THREE.DataTexture(data, size, size, THREE.RGBAFormat);
  texture.needsUpdate = true;
  return texture;
}

/**
 * A closed unit circle as a plain line strip. The WebGPU renderer rejects
 * closed-loop line objects, so the first point is repeated at the end instead.
 */
export function createUnitCircleGeometry(segments: number): THREE.BufferGeometry {
  const count = Math.max(12, Math.floor(segments));
  return new THREE.BufferGeometry().setFromPoints(
    Array.from({ length: count + 1 }, (_, index) => {
      const angle = (index % count) / count * Math.PI * 2;
      return new THREE.Vector3(Math.cos(angle), Math.sin(angle), 0);
    }),
  );
}

/** Attempt every layer cleanup in order, even when the first thrown value is undefined. */
export function disposeLayer(cleanups: readonly (() => void)[]): void {
  let failed = false;
  let firstError: unknown;
  for (const cleanup of cleanups) {
    try {
      cleanup();
    } catch (error) {
      if (!failed) {
        failed = true;
        firstError = error;
      }
    }
  }
  if (failed) throw firstError;
}

export function additiveLineMaterial(
  opacity: number,
  depthTest = true,
): THREE.LineBasicMaterial {
  return new THREE.LineBasicMaterial({
    color: 0xffffff,
    depthTest,
    depthWrite: false,
    opacity,
    transparent: true,
    blending: THREE.AdditiveBlending,
  });
}

export function additiveMeshMaterial(opacity: number): THREE.MeshBasicMaterial {
  return new THREE.MeshBasicMaterial({
    color: 0xffffff,
    depthTest: true,
    depthWrite: false,
    opacity,
    side: THREE.DoubleSide,
    transparent: true,
    blending: THREE.AdditiveBlending,
  });
}

export function glowMaterial(
  texture: THREE.Texture,
  opacity: number,
  depthTest: boolean,
): THREE.MeshBasicMaterial {
  return new THREE.MeshBasicMaterial({
    color: 0xffffff,
    map: texture,
    depthTest,
    depthWrite: false,
    opacity,
    transparent: true,
    blending: THREE.AdditiveBlending,
  });
}

export function createBillboard(
  name: string,
  geometry: THREE.BufferGeometry,
  material: THREE.Material,
  scale: number,
  renderOrder: number,
): THREE.Mesh {
  const mesh = new THREE.Mesh(geometry, material);
  mesh.name = name;
  mesh.renderOrder = renderOrder;
  mesh.frustumCulled = false;
  mesh.visible = false;
  mesh.scale.setScalar(scale);
  return mesh;
}

/** Orients a ring by its base tilt, then spins it about its own normal. */
export function orientSpinningRing(
  ring: THREE.Object3D,
  tilt: THREE.Euler,
  angle: number,
  scratch: THREE.Quaternion,
): void {
  ring.quaternion
    .setFromEuler(tilt)
    .multiply(scratch.setFromAxisAngle(Z_AXIS, angle));
}

/** Collapses live tool observations into per-attempt settlement slots. */
export interface ToolAttempt {
  readonly toolName: string | null;
  readonly state: "open" | "completed" | "failed";
}

/** Tool attempts the browser observed, paired start-to-outcome by name. */
export function toolAttempts(
  activity: readonly {
    readonly kind: "started" | "progress" | "completed" | "failed";
    readonly toolName: string | null;
  }[],
  limit: number,
): readonly ToolAttempt[] {
  const slots: Array<{ readonly toolName: string | null; state: "open" | "completed" | "failed" }> = [];
  for (const item of activity) {
    if (item.kind === "started") {
      slots.push({ toolName: item.toolName, state: "open" });
      continue;
    }
    if (item.kind === "progress") continue;
    const open = [...slots].reverse().find(
      (slot) => slot.state === "open" && (slot.toolName === item.toolName || slot.toolName === null),
    ) ?? [...slots].reverse().find((slot) => slot.state === "open");
    if (open !== undefined) {
      open.state = item.kind;
    } else {
      slots.push({ toolName: item.toolName, state: item.kind });
    }
  }
  return slots.slice(-limit).map((slot) => ({ toolName: slot.toolName, state: slot.state }));
}

export function toolSlots(
  activity: readonly {
    readonly kind: "started" | "progress" | "completed" | "failed";
    readonly toolName: string | null;
  }[],
  limit: number,
): readonly ("open" | "completed" | "failed")[] {
  return toolAttempts(activity, limit).map((slot) => slot.state);
}

/** `m:ss` for a live duration; anything unknown or negative reads as 0:00. */
export function formatElapsed(milliseconds: number): string {
  const total = Number.isFinite(milliseconds) && milliseconds > 0
    ? Math.floor(milliseconds / 1000)
    : 0;
  const minutes = Math.floor(total / 60);
  const seconds = total % 60;
  return `${minutes}:${String(seconds).padStart(2, "0")}`;
}

/**
 * Tick marks around a unit circle, pointing inward: the reticle a run
 * advances one notch per observed tool event.
 */
export function createTickRingGeometry(ticks: number, length: number): THREE.BufferGeometry {
  const positions = new Float32Array(ticks * 2 * 3);
  for (let index = 0; index < ticks; index += 1) {
    const angle = (index / ticks) * Math.PI * 2;
    const long = index % 6 === 0 ? length * 2 : length;
    const cos = Math.cos(angle);
    const sin = Math.sin(angle);
    positions.set([cos, sin, 0, cos * (1 - long), sin * (1 - long), 0], index * 6);
  }
  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute("position", new THREE.Float32BufferAttribute(positions, 3));
  return geometry;
}

