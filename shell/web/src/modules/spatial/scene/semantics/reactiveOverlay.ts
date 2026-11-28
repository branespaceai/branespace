import * as THREE from "three";
import { HOT_LIGHT } from "../renderer/layers/sceneGeometry";

/** Scan pulse: edge lengths per second, and its length as a fraction of the edge. */
const PULSE_SPEED = 0.6;
const PULSE_LENGTH = 0.16;
/** The reticle lands on its particle from slightly outside, then holds. */
const RETICLE_SNAP_SECONDS = 0.18;
const RETICLE_START_SCALE = 1.45;
const RETICLE_MARGIN = 1.16;
const RETICLE_ARM = 0.22;
/** A record that opens a native dialog wears a tick off its top-right corner. */
const RETICLE_TICK_GAP = 0.06;
const RETICLE_TICK = 0.14;
const BRACKET_VERTICES = 16;
const BRACKET_WITH_TICK_VERTICES = 18;

export interface PulsePhase {
  /** Fraction of the edge the pulse's head has travelled from the hovered end. */
  readonly head: number;
  readonly tail: number;
}

/**
 * The particle field's answer to the pointer: a hot scan pulse that leaves
 * the hovered end of every lit relation edge, and a bracket reticle that
 * snaps onto the hovered, else selected, particle. Both ride real relations
 * and real particles; nothing here is drawn without one.
 */
export class SemanticReactiveOverlay {
  readonly #pulseGeometry = new THREE.BufferGeometry();
  readonly #pulseMaterial = new THREE.LineBasicMaterial({
    color: 0xffffff,
    depthTest: false,
    depthWrite: false,
    opacity: 0.95,
    transparent: true,
    vertexColors: true,
  });
  readonly #pulses = new THREE.LineSegments(this.#pulseGeometry, this.#pulseMaterial);
  #pulsePositions = new Float32Array(0);
  #pulseColors = new Float32Array(0);
  #pulsePhase = 0;
  #pulseFocusKey = "";
  readonly #reticleMaterial = new THREE.LineBasicMaterial({
    color: 0xffffff,
    depthTest: false,
    depthWrite: false,
    opacity: 0.9,
    transparent: true,
  });
  readonly #reticle = new THREE.LineSegments(createBracketGeometry(RETICLE_ARM), this.#reticleMaterial);
  #reticleTargetId: string | undefined;
  #reticleSnapRemaining = 0;

  constructor(
    group: THREE.Group,
    /** Unscaled particle plane size; the reticle frames it with a margin. */
    private readonly plane: { readonly width: number; readonly height: number },
  ) {
    this.#pulses.name = "semantic-relation-pulses";
    this.#pulses.frustumCulled = false;
    this.#pulses.renderOrder = 20;
    this.#pulses.visible = false;
    this.#reticle.name = "semantic-satellite-reticle";
    this.#reticle.frustumCulled = false;
    this.#reticle.renderOrder = 21;
    this.#reticle.visible = false;
    group.add(this.#pulses, this.#reticle);
  }

  /** Sizes the pulse buffers alongside the field's edge buffers. */
  allocate(edgeCount: number): void {
    this.#pulsePositions = new Float32Array(edgeCount * 6);
    this.#pulseColors = new Float32Array(edgeCount * 8);
    this.#pulseGeometry.setAttribute(
      "position",
      new THREE.BufferAttribute(this.#pulsePositions, 3),
    );
    this.#pulseGeometry.setAttribute(
      "color",
      new THREE.BufferAttribute(this.#pulseColors, 4),
    );
    this.#pulseGeometry.setDrawRange(0, 0);
  }

  hidePulses(): void {
    this.#pulseGeometry.setDrawRange(0, 0);
    this.#pulses.visible = false;
    this.#pulseFocusKey = "";
  }

  /** The pulse leaves the hovered end the moment a new target is hovered. */
  beginPulses(focusKey: string, dt: number, immediate: boolean): PulsePhase {
    if (focusKey !== this.#pulseFocusKey) {
      this.#pulseFocusKey = focusKey;
      this.#pulsePhase = 0;
    } else if (!immediate) {
      this.#pulsePhase = (this.#pulsePhase + Math.max(0, dt) * PULSE_SPEED) % 1;
    }
    const head = this.#pulsePhase;
    return { head, tail: Math.max(0, head - PULSE_LENGTH) };
  }

  /** Writes one pulse travelling from `start` toward `end`, hot at its head. */
  setPulse(
    index: number,
    start: THREE.Vector3,
    end: THREE.Vector3,
    color: THREE.Color,
    phase: PulsePhase,
  ): void {
    const offset = index * 6;
    this.#pulsePositions.set(
      [
        THREE.MathUtils.lerp(start.x, end.x, phase.tail),
        THREE.MathUtils.lerp(start.y, end.y, phase.tail),
        THREE.MathUtils.lerp(start.z, end.z, phase.tail),
        THREE.MathUtils.lerp(start.x, end.x, phase.head),
        THREE.MathUtils.lerp(start.y, end.y, phase.head),
        THREE.MathUtils.lerp(start.z, end.z, phase.head),
      ],
      offset,
    );
    const colorOffset = index * 8;
    this.#pulseColors[colorOffset] = color.r * HOT_LIGHT;
    this.#pulseColors[colorOffset + 1] = color.g * HOT_LIGHT;
    this.#pulseColors[colorOffset + 2] = color.b * HOT_LIGHT;
    this.#pulseColors[colorOffset + 3] = 0;
    this.#pulseColors.copyWithin(colorOffset + 4, colorOffset, colorOffset + 3);
    this.#pulseColors[colorOffset + 7] = 1;
  }

  /** Still frames (reduced motion) show the lit edges without a scan pulse. */
  commitPulses(edgeCount: number, immediate: boolean): void {
    this.#pulseGeometry.getAttribute("position").needsUpdate = true;
    this.#pulseGeometry.getAttribute("color").needsUpdate = true;
    this.#pulseGeometry.setDrawRange(0, immediate ? 0 : edgeCount * 2);
    this.#pulses.visible = !immediate && edgeCount > 0;
  }

  /**
   * Snaps the bracket onto `mesh` (undefined hides it). Returns true while
   * the snap is still landing, so the caller keeps requesting frames.
   */
  updateReticle(
    targetId: string | undefined,
    mesh: THREE.Object3D | undefined,
    color: THREE.Color,
    dt: number,
    immediate: boolean,
    openable = false,
  ): boolean {
    this.#reticle.geometry.setDrawRange(0, openable ? BRACKET_WITH_TICK_VERTICES : BRACKET_VERTICES);
    if (targetId === undefined || mesh === undefined) {
      this.#reticle.visible = false;
      this.#reticleTargetId = undefined;
      this.#reticleSnapRemaining = 0;
      return false;
    }
    if (targetId !== this.#reticleTargetId) {
      this.#reticleTargetId = targetId;
      this.#reticleSnapRemaining = immediate ? 0 : RETICLE_SNAP_SECONDS;
    } else if (this.#reticleSnapRemaining > 0) {
      this.#reticleSnapRemaining = immediate
        ? 0
        : Math.max(0, this.#reticleSnapRemaining - Math.max(0, dt));
    }
    const snap = this.#reticleSnapRemaining / RETICLE_SNAP_SECONDS;
    const spread = 1 + (RETICLE_START_SCALE - 1) * snap * snap;
    this.#reticle.position.copy(mesh.position);
    this.#reticle.quaternion.copy(mesh.quaternion);
    this.#reticle.scale.set(
      mesh.scale.x * this.plane.width * RETICLE_MARGIN * spread,
      mesh.scale.y * this.plane.height * RETICLE_MARGIN * spread,
      1,
    );
    this.#reticleMaterial.color.copy(color);
    this.#reticle.visible = true;
    return this.#reticleSnapRemaining > 0;
  }

  dispose(): void {
    this.#pulses.removeFromParent();
    this.#reticle.removeFromParent();
    this.#pulseGeometry.dispose();
    this.#pulseMaterial.dispose();
    this.#reticle.geometry.dispose();
    this.#reticleMaterial.dispose();
  }
}

/** Four corner brackets of a unit square, scaled to the particle it marks. */
function createBracketGeometry(arm: number): THREE.BufferGeometry {
  const points: number[] = [];
  for (const sx of [-1, 1]) {
    for (const sy of [-1, 1]) {
      const x = sx * 0.5;
      const y = sy * 0.5;
      points.push(x, y, 0, x - sx * arm, y, 0, x, y, 0, x, y - sy * arm, 0);
    }
  }
  // The tick sits last, so a draw range decides whether it shows.
  const tick = 0.5 + RETICLE_TICK_GAP;
  points.push(tick, tick, 0, tick + RETICLE_TICK, tick + RETICLE_TICK, 0);
  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute("position", new THREE.Float32BufferAttribute(points, 3));
  return geometry;
}
