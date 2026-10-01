import * as THREE from "three";
import {
  DARK_SPATIAL_PALETTE,
  type ResolvedSpatialPalette,
} from "../../geometry/spatialPalette";
import type { SpatialClusterLayoutPlan } from "../../geometry/spatialClusterLayout";
import type {
  SpatialRendererMode,
  SpatialRendererPrimary,
  SpatialRendererTurn,
} from "../host/contracts";
import { HOT_LIGHT, additiveLineMaterial } from "./sceneGeometry";

/** The chronometer states message facts around the globe; never atmosphere. */
export const SPATIAL_CHRONOMETER_NAME_PREFIX = "spatial-chronometer:";

const DIAL_SCALE = 1.62;
const DIAL_ARC = THREE.MathUtils.degToRad(300);
const DIAL_START = Math.PI / 2 + DIAL_ARC / 2;
const MAX_TICKS = 64;
const USER_TICK = 0.05;
const ASSISTANT_TICK = 0.085;
const HAND_INNER = 0.9;
const HAND_REVOLUTION_SECONDS = 60;

/**
 * One tick per rendered message on a dial around the globe, in reading
 * order, longer for replies; while Core reports a live turn a sweep hand
 * runs from the newest tick, one revolution per minute of elapsed time.
 */
export function createSpatialChronometer(scene: THREE.Scene) {
  const tickGeometry = new THREE.BufferGeometry();
  const tickPositions = new THREE.Float32BufferAttribute(new Float32Array(MAX_TICKS * 2 * 3), 3);
  tickGeometry.setAttribute("position", tickPositions);
  tickGeometry.setDrawRange(0, 0);
  const tickMaterial = additiveLineMaterial(0.7, false);
  const ticks = new THREE.LineSegments(tickGeometry, tickMaterial);
  ticks.name = `${SPATIAL_CHRONOMETER_NAME_PREFIX}ticks`;
  ticks.renderOrder = 6;
  ticks.frustumCulled = false;
  const newestGeometry = new THREE.BufferGeometry();
  const newestPositions = new THREE.Float32BufferAttribute(new Float32Array(6), 3);
  newestGeometry.setAttribute("position", newestPositions);
  const newestMaterial = additiveLineMaterial(0.95, false);
  const newest = new THREE.Line(newestGeometry, newestMaterial);
  newest.name = `${SPATIAL_CHRONOMETER_NAME_PREFIX}newest`;
  newest.renderOrder = 7;
  newest.frustumCulled = false;
  const handGeometry = new THREE.BufferGeometry();
  const handPositions = new THREE.Float32BufferAttribute(new Float32Array(6), 3);
  handGeometry.setAttribute("position", handPositions);
  const handMaterial = additiveLineMaterial(0.95, false);
  const hand = new THREE.Line(handGeometry, handMaterial);
  hand.name = `${SPATIAL_CHRONOMETER_NAME_PREFIX}hand`;
  hand.renderOrder = 7;
  hand.frustumCulled = false;
  const dial = new THREE.Group();
  dial.name = "spatial-chronometer";
  dial.add(ticks, newest, hand);
  dial.visible = false;
  scene.add(dial);

  let mode: SpatialRendererMode = "reader";
  let palette = DARK_SPATIAL_PALETTE;
  let primaries: readonly SpatialRendererPrimary[] = [];
  let liveTurn: SpatialRendererTurn | undefined;
  let radius = 0;
  let showDial = false;
  const cameraQuaternion = new THREE.Quaternion();

  function sync(
    nextPrimaries: readonly SpatialRendererPrimary[],
    turns: readonly SpatialRendererTurn[],
  ): void {
    primaries = nextPrimaries.slice(0, MAX_TICKS);
    liveTurn = turns.find((turn) =>
      turn.state === "queued" || turn.state === "running" || turn.state === "cancellation_requested"
    );
    layoutTicks();
  }

  function updateLayout(plan: SpatialClusterLayoutPlan, nextMode: SpatialRendererMode): void {
    mode = nextMode;
    showDial = mode === "sphere" && plan.sourceShell.radius > 0;
    radius = Math.max(0.001, plan.sourceShell.radius) * DIAL_SCALE;
    dial.position.copy(plan.sourceShell.center);
    dial.scale.setScalar(radius);
    layoutTicks();
  }

  function tickAngle(index: number): number {
    const count = Math.max(1, primaries.length);
    const step = count === 1 ? 0 : DIAL_ARC / (count - 1);
    return DIAL_START - index * step;
  }

  function layoutTicks(): void {
    primaries.forEach((primary, index) => {
      const angle = tickAngle(index);
      const length = primary.role === "assistant" ? ASSISTANT_TICK : USER_TICK;
      const cos = Math.cos(angle);
      const sin = Math.sin(angle);
      tickPositions.setXYZ(index * 2, cos, sin, 0);
      tickPositions.setXYZ(index * 2 + 1, cos * (1 - length), sin * (1 - length), 0);
    });
    tickPositions.needsUpdate = true;
    tickGeometry.setDrawRange(0, primaries.length * 2);
    const last = primaries.length - 1;
    if (last >= 0) {
      const angle = tickAngle(last);
      const cos = Math.cos(angle);
      const sin = Math.sin(angle);
      newestPositions.setXYZ(0, cos * 1.03, sin * 1.03, 0);
      newestPositions.setXYZ(1, cos * (1 - ASSISTANT_TICK - 0.04), sin * (1 - ASSISTANT_TICK - 0.04), 0);
      newestPositions.needsUpdate = true;
    }
    dial.visible = showDial && primaries.length > 0;
    newest.visible = last >= 0;
    hand.visible = liveTurn !== undefined && liveTurn.startedAt !== null;
  }

  function setMode(next: SpatialRendererMode): void {
    mode = next;
    if (mode !== "sphere") {
      showDial = false;
      dial.visible = false;
    }
  }

  function setPalette(next: ResolvedSpatialPalette): void {
    palette = next;
    tickMaterial.color.set(palette.hologram);
    newestMaterial.color.set(palette.hologram).multiplyScalar(HOT_LIGHT);
    handMaterial.color.set(palette.attention).multiplyScalar(HOT_LIGHT);
  }

  /** Faces the dial to the camera and moves the hand by real elapsed time. */
  function update(camera: THREE.Camera, now = Date.now()): void {
    if (!dial.visible) return;
    camera.getWorldQuaternion(cameraQuaternion);
    dial.quaternion.copy(cameraQuaternion);
    if (!hand.visible || liveTurn === undefined || liveTurn.startedAt === null) return;
    const elapsed = Math.max(0, (now - Date.parse(liveTurn.startedAt)) / 1000);
    const angle = tickAngle(primaries.length - 1) -
      (elapsed / HAND_REVOLUTION_SECONDS) * Math.PI * 2;
    const cos = Math.cos(angle);
    const sin = Math.sin(angle);
    handPositions.setXYZ(0, cos * HAND_INNER, sin * HAND_INNER, 0);
    handPositions.setXYZ(1, cos * 1.04, sin * 1.04, 0);
    handPositions.needsUpdate = true;
  }

  function dispose(): void {
    dial.removeFromParent();
    tickGeometry.dispose();
    newestGeometry.dispose();
    handGeometry.dispose();
    tickMaterial.dispose();
    newestMaterial.dispose();
    handMaterial.dispose();
  }

  return { sync, updateLayout, setMode, setPalette, update, dispose };
}
