import * as THREE from "three";
import type { SpatialClusterLayoutPlan } from "../../geometry/spatialClusterLayout";
import type { ResolvedSpatialPalette } from "../../geometry/spatialPalette";
import type { SpatialRendererMode } from "../host/contracts";
import { additiveLineMaterial } from "./sceneGeometry";

export const SPATIAL_INDEX_SWEEP_NAME = "spatial-index-sweep";
/** The sweep runs just outside the orbit rings, in shell radii. */
const SWEEP_RADIUS = 1.3;
const SWEEP_ARC_DEGREES = 40;
const SWEEP_SEGMENTS = 24;
const SWEEP_RADIANS_PER_SECOND = 0.9;
const SWEEP_OPACITY = 0.7;
const MAX_STEP_SECONDS = 0.05;

/**
 * A radar sweep around the globe while Core still has relevance work
 * pending for this view: sources indexing, a refresh under way or a busy
 * query. It turns only while the scene animates, holds still under reduced
 * motion, and disappears the moment Core reports the work settled. It never
 * says what will be found, only that looking is still in progress.
 */
export function createSpatialIndexSweep(scene: THREE.Scene) {
  const geometry = new THREE.BufferGeometry();
  const positions: number[] = [];
  const colors: number[] = [];
  for (let index = 0; index <= SWEEP_SEGMENTS; index += 1) {
    const progress = index / SWEEP_SEGMENTS;
    const angle = THREE.MathUtils.degToRad(-SWEEP_ARC_DEGREES + SWEEP_ARC_DEGREES * progress);
    positions.push(Math.sin(angle) * SWEEP_RADIUS, 0, Math.cos(angle) * SWEEP_RADIUS);
    // The tail fades in behind the head, so the arc reads as motion.
    colors.push(progress, progress, progress);
  }
  geometry.setAttribute("position", new THREE.Float32BufferAttribute(positions, 3));
  geometry.setAttribute("color", new THREE.Float32BufferAttribute(colors, 3));
  const material = additiveLineMaterial(SWEEP_OPACITY, false);
  material.vertexColors = true;
  const sweep = new THREE.Line(geometry, material);
  sweep.name = SPATIAL_INDEX_SWEEP_NAME;
  sweep.renderOrder = 5;
  sweep.frustumCulled = false;
  sweep.visible = false;
  scene.add(sweep);

  let pending = false;
  let mode: SpatialRendererMode = "reader";
  let angle = 0;

  function show(): void {
    sweep.visible = pending && mode !== "reader";
  }

  /** Whether Core reports relevance work still pending for this view. */
  function setPending(next: boolean): void {
    pending = next;
    show();
  }

  function setMode(next: SpatialRendererMode): void {
    mode = next;
    show();
  }

  function updateLayout(plan: SpatialClusterLayoutPlan, nextMode: SpatialRendererMode): void {
    sweep.position.copy(plan.sourceShell.center);
    sweep.scale.setScalar(Math.max(plan.sourceShell.radius, 1e-3));
    setMode(nextMode);
  }

  function setPalette(palette: ResolvedSpatialPalette): void {
    material.color.set(palette.hologram);
  }

  /** Returns true while the sweep turns; frames then continue. */
  function update(dt: number, animate: boolean): boolean {
    if (!sweep.visible || !animate || !(dt > 0)) return false;
    angle = (angle + Math.min(dt, MAX_STEP_SECONDS) * SWEEP_RADIANS_PER_SECOND) % (Math.PI * 2);
    sweep.rotation.y = angle;
    return true;
  }

  function dispose(): void {
    sweep.removeFromParent();
    geometry.dispose();
    material.dispose();
  }

  return { setPending, setMode, updateLayout, setPalette, update, dispose };
}
