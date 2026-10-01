import * as THREE from "three";
import { DARK_SPATIAL_PALETTE, type ResolvedSpatialPalette } from "../../geometry/spatialPalette";
import type { SpatialRendererInstrument, SpatialRendererMode } from "../host/contracts";
import { additiveLineMaterial } from "../layers/sceneGeometry";
import type { SpatialHudPositionSources } from "./hudCallout";

export const SPATIAL_INSTRUMENT_TETHER_NAME = "spatial-instrument-tether";
const REVEAL_SECONDS = 0.28;
const MAX_STEP_SECONDS = 0.05;
const TETHER_OPACITY = 0.9;
const DEFAULT_FOOTPRINT = { width: 2.2, height: 1 } as const;

/** The point on the pane's edge that faces a screen point, in client pixels. */
export function paneEdgeToward(
  rect: DOMRect,
  x: number,
  y: number,
): { readonly x: number; readonly y: number } {
  const clampX = THREE.MathUtils.clamp(x, rect.left, rect.right);
  const clampY = THREE.MathUtils.clamp(y, rect.top, rect.bottom);
  if (x < rect.left) return { x: rect.left, y: clampY };
  if (x > rect.right) return { x: rect.right, y: clampY };
  if (y < rect.top) return { x: clampX, y: rect.top };
  return { x: clampX, y: rect.bottom };
}

/**
 * The line from an interactive view in hand to the particle it stands for.
 * The pane is a DOM element on the screen; its edge that faces the particle
 * is lifted to the particle's own depth so the tether lives in the scene,
 * drawn in the overlay so it stays crisp under rack focus. Nothing is drawn
 * without a view in hand or without a live particle for it.
 */
export function createSpatialInstrumentTether(overlay: THREE.Scene) {
  const geometry = new THREE.BufferGeometry();
  const positions = new THREE.Float32BufferAttribute(new Float32Array(2 * 3), 3);
  geometry.setAttribute("position", positions);
  const material = additiveLineMaterial(TETHER_OPACITY, false);
  const line = new THREE.Line(geometry, material);
  line.name = SPATIAL_INSTRUMENT_TETHER_NAME;
  line.renderOrder = 58;
  line.frustumCulled = false;
  line.visible = false;
  overlay.add(line);

  let instrument: SpatialRendererInstrument | undefined;
  let canvas: HTMLCanvasElement | undefined;
  let mode: SpatialRendererMode = "reader";
  let reveal = 0;
  const particle = new THREE.Vector3();
  const projected = new THREE.Vector3();
  const anchor = new THREE.Vector3();
  const end = new THREE.Vector3();
  const reach = new THREE.Vector3();
  const toward = new THREE.Vector3();
  const right = new THREE.Vector3();
  const up = new THREE.Vector3();
  const cameraQuaternion = new THREE.Quaternion();

  function setInstrument(next: SpatialRendererInstrument | undefined, nextCanvas: HTMLCanvasElement): void {
    if (next?.satelliteId !== instrument?.satelliteId) reveal = 0;
    instrument = next;
    canvas = nextCanvas;
  }

  function setMode(next: SpatialRendererMode): void {
    mode = next;
  }

  function setPalette(palette: ResolvedSpatialPalette = DARK_SPATIAL_PALETTE): void {
    material.color.set(palette.hologram);
  }

  function hide(): void {
    line.visible = false;
    reveal = 0;
  }

  /** Returns true while the tether is still reaching out; frames then continue. */
  function update(
    dt: number,
    camera: THREE.Camera,
    animate: boolean,
    sources: SpatialHudPositionSources,
  ): boolean {
    if (
      mode === "reader" ||
      instrument === undefined ||
      canvas === undefined ||
      !sources.satellitePosition(instrument.satelliteId, particle)
    ) {
      hide();
      return false;
    }
    const canvasRect = canvas.getBoundingClientRect();
    if (canvasRect.width <= 0 || canvasRect.height <= 0) {
      hide();
      return false;
    }
    // The particle on the screen, then the pane edge that faces it, lifted
    // back to the particle's depth.
    projected.copy(particle).project(camera);
    const screenX = canvasRect.left + (projected.x + 1) / 2 * canvasRect.width;
    const screenY = canvasRect.top + (1 - projected.y) / 2 * canvasRect.height;
    const edge = paneEdgeToward(instrument.element.getBoundingClientRect(), screenX, screenY);
    anchor.set(
      (edge.x - canvasRect.left) / canvasRect.width * 2 - 1,
      -((edge.y - canvasRect.top) / canvasRect.height * 2 - 1),
      projected.z,
    ).unproject(camera);
    // The particle end: the footprint corner that faces the pane.
    const footprint = sources.satelliteFootprint(instrument.satelliteId) ?? DEFAULT_FOOTPRINT;
    camera.getWorldQuaternion(cameraQuaternion);
    right.set(1, 0, 0).applyQuaternion(cameraQuaternion);
    up.set(0, 1, 0).applyQuaternion(cameraQuaternion);
    toward.copy(anchor).sub(particle);
    const sx = toward.dot(right) < 0 ? -1 : 1;
    const sy = toward.dot(up) < 0 ? -1 : 1;
    end.copy(particle)
      .addScaledVector(right, sx * footprint.width * 0.5)
      .addScaledVector(up, sy * footprint.height * 0.5);
    if (!animate) reveal = 1;
    else if (dt > 0) reveal = Math.min(1, reveal + Math.min(dt, MAX_STEP_SECONDS) / REVEAL_SECONDS);
    // The tether reaches out from the pane in hand toward its particle.
    reach.lerpVectors(anchor, end, THREE.MathUtils.smoothstep(reveal, 0, 1));
    positions.setXYZ(0, reach.x, reach.y, reach.z);
    positions.setXYZ(1, anchor.x, anchor.y, anchor.z);
    positions.needsUpdate = true;
    material.opacity = TETHER_OPACITY * reveal;
    line.visible = true;
    return reveal < 1;
  }

  function dispose(): void {
    overlay.remove(line);
    geometry.dispose();
    material.dispose();
  }

  return { setInstrument, setMode, setPalette, update, dispose };
}
