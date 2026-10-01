import * as THREE from "three";
import {
  DARK_SPATIAL_PALETTE,
  type ResolvedSpatialPalette,
} from "../../geometry/spatialPalette";
import type {
  SpatialRendererMode,
  SpatialRendererPrimary,
  SpatialRendererTurn,
} from "../host/contracts";
import {
  HOT_LIGHT,
  Z_AXIS,
  additiveLineMaterial,
  createBillboard,
  createRadialFalloffTexture,
  createTickRingGeometry,
  createUnitCircleGeometry,
  formatElapsed,
  glowMaterial,
  toolSlots,
} from "./sceneGeometry";
import { READOUT_TEXTURE_ASPECT, createReadoutTexture } from "../../semantics/labelTexture";

/** Run gyroscopes are data-bearing state presentations, never atmosphere. */
export const SPATIAL_RUN_NAME_PREFIX = "spatial-run:";

/** The live output card the Agentic reader keeps for the active turn. */
export const LIVE_RESULT_PRIMARY_ID = "current-agent-run-result";

const RING_SCALES = [1.06, 1.24, 1.42] as const;
const RING_TILTS: readonly THREE.Euler[] = [
  new THREE.Euler(0, 0, 0),
  new THREE.Euler(1.22, 0, 0),
  new THREE.Euler(0, 1.22, 0),
];
const RING_SPIN_RADIANS_PER_SECOND = [0.9, -0.7, 0.55] as const;
// Each ring's tilt axis itself drifts slowly, so the gyroscope tumbles
// rather than spinning in place.
const RING_PRECESSION_RADIANS_PER_SECOND = [0.16, -0.11, 0.09] as const;
const RETICLE_SCALE = 1.6;
const RETICLE_TICKS = 36;
const RETICLE_TICK_LENGTH = 0.05;
const RETICLE_APPROACH_PER_SECOND = 6;
const SWEEP_PERIOD_SECONDS = 2.6;
const BEAM_PULSE_PERIOD_SECONDS = 1.6;
const BEAM_PULSE_SIZE = 0.26;
const READOUT_WIDTH = 0.9;
const READOUT_ANGLE = Math.PI / 4;
const QUEUED_SPIN_FACTOR = 0.35;
const APPROVAL_PULSE_HZ = 0.8;
const APPROVAL_PULSE_AMPLITUDE = 0.06;
const DEFAULT_HALF_DIAGONAL = 1.1;
const MAX_TOOL_BEADS = 12;
const BEAD_SIZE = 0.2;
const CORE_GLOW_SCALE = 0.9;
const MAX_STEP_SECONDS = 0.05;
const GOLDEN_ANGLE = Math.PI * (3 - Math.sqrt(5));

type RunKind = "live" | "uncertain";

interface RunRecord {
  readonly turnId: string;
  readonly group: THREE.Group;
  readonly rings: readonly THREE.Line[];
  readonly uncertainRing: THREE.Line;
  readonly core: THREE.Mesh;
  readonly beads: readonly THREE.Mesh[];
  readonly reticle: THREE.LineSegments;
  readonly sweep: THREE.Line;
  readonly sweepPositions: THREE.Float32BufferAttribute;
  readonly beam: THREE.Line;
  readonly beamPositions: THREE.Float32BufferAttribute;
  readonly beamPulse: THREE.Mesh;
  readonly readout: THREE.Mesh;
  readonly readoutMaterial: THREE.MeshBasicMaterial;
  readoutTexture: THREE.CanvasTexture | undefined;
  readoutText: string;
  turn: SpatialRendererTurn;
  kind: RunKind;
  anchorPrimaryId: string;
  angles: number[];
  precession: number[];
  reticleAngle: number;
  sweepPhase: number;
  beamPhase: number;
  approvalPhase: number;
}

export interface RunPositionSources {
  readonly primaryPosition: (primaryId: string, target: THREE.Vector3) => boolean;
  readonly primaryFootprint: (
    primaryId: string,
  ) => { readonly width: number; readonly height: number } | undefined;
  /** The provider body a live turn is bound to, when the scene shows one. */
  readonly providerPosition?: (
    providerId: string,
    modelId: string,
    target: THREE.Vector3,
  ) => boolean;
}

function isLive(state: SpatialRendererTurn["state"]): boolean {
  return state === "queued" || state === "running" || state === "cancellation_requested";
}

/**
 * Shows the Agent's work as a gyroscope around the card it works for. Rings
 * spin only while Core says the turn is live, waiting for an approval turns
 * the outer ring amber, and an `outcome_unknown` turn freezes into one
 * dashed ring: uncertainty is presented, never resolved.
 */
export function createSpatialRunGyroscopes(scene: THREE.Scene) {
  const circleGeometry = createUnitCircleGeometry(96);
  const glowTexture = createRadialFalloffTexture(48, 2.2);
  const glowGeometry = new THREE.PlaneGeometry(1, 1);
  const liveRingMaterial = new THREE.LineBasicMaterial({
    color: 0xffffff,
    transparent: true,
    opacity: 0.8,
    depthTest: false,
    depthWrite: false,
    blending: THREE.AdditiveBlending,
  });
  const queuedRingMaterial = new THREE.LineBasicMaterial({
    color: 0xffffff,
    transparent: true,
    opacity: 0.4,
    depthTest: false,
    depthWrite: false,
    blending: THREE.AdditiveBlending,
  });
  const attentionRingMaterial = new THREE.LineBasicMaterial({
    color: 0xffffff,
    transparent: true,
    opacity: 0.95,
    depthTest: false,
    depthWrite: false,
    blending: THREE.AdditiveBlending,
  });
  const uncertainRingMaterial = new THREE.LineDashedMaterial({
    color: 0xffffff,
    dashSize: 0.16,
    gapSize: 0.1,
    transparent: true,
    opacity: 0.7,
    depthTest: false,
    depthWrite: false,
  });
  // Light sources keep enough opacity to stay above SDR white after HOT_LIGHT.
  const coreMaterial = glowMaterial(glowTexture, 0.7, false);
  const attentionCoreMaterial = glowMaterial(glowTexture, 0.75, false);
  const openBeadMaterial = glowMaterial(glowTexture, 0.85, false);
  const completedBeadMaterial = glowMaterial(glowTexture, 0.95, false);
  const failedBeadMaterial = glowMaterial(glowTexture, 0.5, false);
  const reticleGeometry = createTickRingGeometry(RETICLE_TICKS, RETICLE_TICK_LENGTH);
  const reticleMaterial = additiveLineMaterial(0.6, false);
  const sweepMaterial = additiveLineMaterial(0.85, false);
  const beamMaterial = additiveLineMaterial(0.35, false);
  const beamPulseMaterial = glowMaterial(glowTexture, 0.9, false);
  const readoutGeometry = new THREE.PlaneGeometry(READOUT_WIDTH, READOUT_WIDTH / READOUT_TEXTURE_ASPECT);
  const root = new THREE.Group();
  root.name = "spatial-run-gyroscopes";
  scene.add(root);
  const records = new Map<string, RunRecord>();
  const cameraQuaternion = new THREE.Quaternion();
  const tiltQuaternion = new THREE.Quaternion();
  const spinQuaternion = new THREE.Quaternion();
  const anchorPosition = new THREE.Vector3();
  const providerPosition = new THREE.Vector3();
  const beamEnd = new THREE.Vector3();
  const anchorRight = new THREE.Vector3();
  const anchorUp = new THREE.Vector3();
  const precessionQuaternion = new THREE.Quaternion();
  let mode: SpatialRendererMode = "reader";
  let palette = DARK_SPATIAL_PALETTE;

  function sync(
    turns: readonly SpatialRendererTurn[],
    primaries: readonly SpatialRendererPrimary[],
  ): void {
    const desired = new Map<string, { turn: SpatialRendererTurn; kind: RunKind; anchor: string }>();
    for (const turn of turns) {
      const kind: RunKind | undefined = isLive(turn.state)
        ? "live"
        : turn.state === "outcome_unknown"
          ? "uncertain"
          : undefined;
      if (kind === undefined) continue;
      const anchor = anchorFor(turn, kind, primaries);
      if (anchor === undefined) continue;
      desired.set(turn.turnId, { turn, kind, anchor });
    }
    for (const [turnId, record] of records) {
      if (desired.has(turnId)) continue;
      record.group.removeFromParent();
      records.delete(turnId);
    }
    for (const [turnId, { turn, kind, anchor }] of desired) {
      let record = records.get(turnId);
      if (record === undefined) {
        record = createRecord(turnId);
        records.set(turnId, record);
      }
      record.turn = turn;
      record.kind = kind;
      record.anchorPrimaryId = anchor;
      applyState(record);
    }
  }

  function anchorFor(
    turn: SpatialRendererTurn,
    kind: RunKind,
    primaries: readonly SpatialRendererPrimary[],
  ): string | undefined {
    const byBrane = (braneId: string | null): string | undefined =>
      braneId === null
        ? undefined
        : primaries.find((candidate) => candidate.braneId === braneId)?.id;
    if (kind === "live") {
      const liveResult = primaries.find((candidate) => candidate.id === LIVE_RESULT_PRIMARY_ID);
      return liveResult?.id ?? byBrane(turn.submittedMessageBraneId);
    }
    return byBrane(turn.outputMessageBraneId) ?? byBrane(turn.submittedMessageBraneId);
  }

  function createRecord(turnId: string): RunRecord {
    const group = new THREE.Group();
    group.name = `${SPATIAL_RUN_NAME_PREFIX}${turnId}`;
    const rings = RING_SCALES.map((_, index) => {
      const ring = new THREE.Line(circleGeometry, liveRingMaterial);
      ring.name = `${SPATIAL_RUN_NAME_PREFIX}ring:${index}`;
      ring.renderOrder = 56;
      ring.frustumCulled = false;
      return ring;
    });
    const uncertainRing = new THREE.Line(circleGeometry, uncertainRingMaterial);
    uncertainRing.name = `${SPATIAL_RUN_NAME_PREFIX}uncertain`;
    uncertainRing.renderOrder = 56;
    uncertainRing.frustumCulled = false;
    uncertainRing.computeLineDistances();
    const core = createBillboard(`${SPATIAL_RUN_NAME_PREFIX}core`, glowGeometry, coreMaterial, CORE_GLOW_SCALE, 55);
    const beads = Array.from({ length: MAX_TOOL_BEADS }, (_, index) => {
      const bead = createBillboard(`${SPATIAL_RUN_NAME_PREFIX}tool:${index}`, glowGeometry, openBeadMaterial, BEAD_SIZE, 57);
      return bead;
    });
    const reticle = new THREE.LineSegments(reticleGeometry, reticleMaterial);
    reticle.name = `${SPATIAL_RUN_NAME_PREFIX}reticle`;
    reticle.renderOrder = 56;
    reticle.frustumCulled = false;
    const sweepGeometry = new THREE.BufferGeometry();
    const sweepPositions = new THREE.Float32BufferAttribute(new Float32Array(6), 3);
    sweepGeometry.setAttribute("position", sweepPositions);
    const sweep = new THREE.Line(sweepGeometry, sweepMaterial);
    sweep.name = `${SPATIAL_RUN_NAME_PREFIX}sweep`;
    sweep.renderOrder = 57;
    sweep.frustumCulled = false;
    const beamGeometry = new THREE.BufferGeometry();
    const beamPositions = new THREE.Float32BufferAttribute(new Float32Array(6), 3);
    beamGeometry.setAttribute("position", beamPositions);
    const beam = new THREE.Line(beamGeometry, beamMaterial);
    beam.name = `${SPATIAL_RUN_NAME_PREFIX}beam`;
    beam.renderOrder = 54;
    beam.frustumCulled = false;
    const beamPulse = createBillboard(`${SPATIAL_RUN_NAME_PREFIX}beam-pulse`, glowGeometry, beamPulseMaterial, BEAM_PULSE_SIZE, 57);
    const readoutMaterial = new THREE.MeshBasicMaterial({
      color: 0xffffff,
      alphaTest: 0.04,
      depthTest: false,
      depthWrite: false,
      side: THREE.DoubleSide,
      transparent: true,
    });
    const readout = new THREE.Mesh(readoutGeometry, readoutMaterial);
    readout.name = `${SPATIAL_RUN_NAME_PREFIX}readout`;
    readout.renderOrder = 58;
    readout.frustumCulled = false;
    group.add(...rings, uncertainRing, core, ...beads, reticle, sweep, beam, beamPulse, readout);
    root.add(group);
    return {
      turnId,
      group,
      rings,
      uncertainRing,
      core,
      beads,
      reticle,
      sweep,
      sweepPositions,
      beam,
      beamPositions,
      beamPulse,
      readout,
      readoutMaterial,
      readoutTexture: undefined,
      readoutText: "",
      turn: undefined as unknown as SpatialRendererTurn,
      kind: "live",
      anchorPrimaryId: "",
      angles: [0, 0, 0],
      precession: [0, 0, 0],
      reticleAngle: 0,
      sweepPhase: 0,
      beamPhase: 0,
      approvalPhase: 0,
    };
  }

  function applyState(record: RunRecord): void {
    const live = record.kind === "live";
    const { turn } = record;
    const ringMaterial = turn.state === "queued" ? queuedRingMaterial : liveRingMaterial;
    record.rings.forEach((ring, index) => {
      ring.visible = live;
      ring.material = index === RING_SCALES.length - 1 &&
          (turn.awaitingApproval || turn.state === "cancellation_requested")
        ? attentionRingMaterial
        : ringMaterial;
    });
    record.uncertainRing.visible = !live;
    record.core.visible = live;
    record.core.material = turn.awaitingApproval ? attentionCoreMaterial : coreMaterial;
    record.reticle.visible = live;
    record.sweep.visible = live;
    record.readout.visible = live && turn.startedAt !== null;
    if (!live) {
      record.beam.visible = false;
      record.beamPulse.visible = false;
    }
    const slots = live ? toolSlots(turn.toolActivity, MAX_TOOL_BEADS) : [];
    record.beads.forEach((bead, index) => {
      const slot = slots[index];
      bead.visible = slot !== undefined;
      if (slot === undefined) return;
      bead.material = slot === "completed"
        ? completedBeadMaterial
        : slot === "failed"
          ? failedBeadMaterial
          : openBeadMaterial;
    });
  }

  function setMode(next: SpatialRendererMode): void {
    mode = next;
    root.visible = mode !== "reader";
  }

  function setPalette(next: ResolvedSpatialPalette): void {
    palette = next;
    // A live run is the brightest thing in the scene: its rings, core and
    // open tool beads are light sources; settled and uncertain states are not.
    reticleMaterial.color.set(palette.hologram);
    sweepMaterial.color.set(palette.hologram).multiplyScalar(HOT_LIGHT);
    beamMaterial.color.set(palette.hologram);
    beamPulseMaterial.color.set(palette.hologram).multiplyScalar(HOT_LIGHT);
    for (const record of records.values()) record.readoutText = "";
    liveRingMaterial.color.set(palette.hologram).multiplyScalar(HOT_LIGHT);
    queuedRingMaterial.color.set(palette.hologram);
    attentionRingMaterial.color.set(palette.attention).multiplyScalar(HOT_LIGHT);
    uncertainRingMaterial.color.set(palette.muted);
    coreMaterial.color.set(palette.hologram).multiplyScalar(HOT_LIGHT);
    attentionCoreMaterial.color.set(palette.attention).multiplyScalar(HOT_LIGHT);
    openBeadMaterial.color.set(palette.hologram).multiplyScalar(HOT_LIGHT);
    completedBeadMaterial.color.set(palette.attention);
    failedBeadMaterial.color.set(palette.muted);
  }

  /** Returns true while a live gyroscope keeps animating; frames then continue. */
  function update(
    dt: number,
    camera: THREE.Camera,
    animate: boolean,
    sources: RunPositionSources,
    now = Date.now(),
  ): boolean {
    if (mode === "reader" || records.size === 0) return false;
    camera.getWorldQuaternion(cameraQuaternion);
    anchorRight.set(1, 0, 0).applyQuaternion(cameraQuaternion);
    anchorUp.set(0, 1, 0).applyQuaternion(cameraQuaternion);
    const step = animate && dt > 0 ? Math.min(dt, MAX_STEP_SECONDS) : 0;
    let moving = false;
    for (const record of records.values()) {
      if (!sources.primaryPosition(record.anchorPrimaryId, anchorPosition)) {
        record.group.visible = false;
        continue;
      }
      record.group.visible = true;
      record.group.position.copy(anchorPosition);
      const footprint = sources.primaryFootprint(record.anchorPrimaryId);
      const halfDiagonal = footprint === undefined
        ? DEFAULT_HALF_DIAGONAL
        : Math.hypot(footprint.width, footprint.height) * 0.5;
      if (record.kind === "uncertain") {
        record.uncertainRing.quaternion.copy(cameraQuaternion);
        record.uncertainRing.scale.setScalar(halfDiagonal * RING_SCALES[1]);
        continue;
      }
      moving = moving || step > 0;
      const spinFactor = record.turn.state === "queued" ? QUEUED_SPIN_FACTOR : 1;
      record.approvalPhase += step * APPROVAL_PULSE_HZ * Math.PI * 2;
      const pulse = record.turn.awaitingApproval
        ? 1 + Math.sin(record.approvalPhase) * APPROVAL_PULSE_AMPLITUDE
        : 1;
      record.rings.forEach((ring, index) => {
        record.angles[index] = (record.angles[index] ?? 0) +
          step * RING_SPIN_RADIANS_PER_SECOND[index]! * spinFactor;
        record.precession[index] = (record.precession[index] ?? 0) +
          step * RING_PRECESSION_RADIANS_PER_SECOND[index]! * spinFactor;
        ring.quaternion
          .copy(cameraQuaternion)
          .multiply(precessionQuaternion.setFromAxisAngle(Z_AXIS, record.precession[index]!))
          .multiply(tiltQuaternion.setFromEuler(RING_TILTS[index]!))
          .multiply(spinQuaternion.setFromAxisAngle(Z_AXIS, record.angles[index]!));
        ring.scale.setScalar(
          halfDiagonal * RING_SCALES[index]! * (index === RING_SCALES.length - 1 ? pulse : 1),
        );
      });
      // The reticle advances one notch per observed tool event and settles.
      const reticleTarget = record.turn.toolActivity.length * (Math.PI * 2 / RETICLE_TICKS);
      record.reticleAngle += (reticleTarget - record.reticleAngle) *
        Math.min(1, step * RETICLE_APPROACH_PER_SECOND);
      record.reticle.quaternion
        .copy(cameraQuaternion)
        .multiply(spinQuaternion.setFromAxisAngle(Z_AXIS, -record.reticleAngle));
      record.reticle.scale.setScalar(halfDiagonal * RETICLE_SCALE);
      // A scan line crosses the card the run is working for.
      record.sweepPhase = (record.sweepPhase + step / SWEEP_PERIOD_SECONDS) % 1;
      const sweepWidth = footprint?.width ?? halfDiagonal * 1.4;
      const sweepHeight = footprint?.height ?? halfDiagonal;
      const sweepY = (0.5 - record.sweepPhase) * sweepHeight;
      for (const [vertex, x] of [[0, -sweepWidth * 0.5], [1, sweepWidth * 0.5]] as const) {
        record.sweepPositions.setXYZ(
          vertex,
          anchorRight.x * x + anchorUp.x * sweepY,
          anchorRight.y * x + anchorUp.y * sweepY,
          anchorRight.z * x + anchorUp.z * sweepY,
        );
      }
      record.sweepPositions.needsUpdate = true;
      // Intent becoming work: a beam to the provider that is serving the turn,
      // with a pulse travelling from the card toward it.
      const beamVisible = sources.providerPosition?.(
        record.turn.modelProviderId,
        record.turn.modelId,
        providerPosition,
      ) === true;
      record.beam.visible = beamVisible;
      record.beamPulse.visible = beamVisible;
      if (beamVisible) {
        beamEnd.copy(providerPosition).sub(anchorPosition);
        record.beamPositions.setXYZ(0, 0, 0, 0);
        record.beamPositions.setXYZ(1, beamEnd.x, beamEnd.y, beamEnd.z);
        record.beamPositions.needsUpdate = true;
        record.beam.geometry.computeBoundingSphere();
        record.beamPhase = (record.beamPhase + step / BEAM_PULSE_PERIOD_SECONDS) % 1;
        record.beamPulse.position.copy(beamEnd).multiplyScalar(record.beamPhase);
        record.beamPulse.quaternion.copy(cameraQuaternion);
      }
      // Elapsed time since Core started the turn, as a bare readout.
      if (record.readout.visible && record.turn.startedAt !== null) {
        const text = formatElapsed(now - Date.parse(record.turn.startedAt));
        if (text !== record.readoutText) {
          record.readoutText = text;
          record.readoutTexture?.dispose();
          record.readoutTexture = createReadoutTexture(text, palette.hologram);
          record.readoutMaterial.map = record.readoutTexture ?? null;
          record.readoutMaterial.needsUpdate = true;
        }
        const readoutRadius = halfDiagonal * RETICLE_SCALE + READOUT_WIDTH * 0.45;
        record.readout.position
          .set(0, 0, 0)
          .addScaledVector(anchorRight, Math.cos(READOUT_ANGLE) * readoutRadius)
          .addScaledVector(anchorUp, Math.sin(READOUT_ANGLE) * readoutRadius);
        record.readout.quaternion.copy(cameraQuaternion);
      }
      record.core.quaternion.copy(cameraQuaternion);
      record.core.scale.setScalar(halfDiagonal * CORE_GLOW_SCALE);
      const beadRadius = halfDiagonal * RING_SCALES[0];
      record.beads.forEach((bead, index) => {
        if (!bead.visible) return;
        const angle = (record.angles[0] ?? 0) + index * GOLDEN_ANGLE;
        bead.position
          .set(0, 0, 0)
          .addScaledVector(anchorRight, Math.cos(angle) * beadRadius)
          .addScaledVector(anchorUp, Math.sin(angle) * beadRadius);
        bead.quaternion.copy(cameraQuaternion);
      });
    }
    return moving;
  }

  function dispose(): void {
    let cleanupFailed = false;
    let cleanupError: unknown;
    for (const cleanup of [
      () => {
        for (const record of records.values()) {
          record.group.removeFromParent();
          record.sweep.geometry.dispose();
          record.beam.geometry.dispose();
          record.readoutMaterial.dispose();
          record.readoutTexture?.dispose();
        }
        records.clear();
      },
      () => root.removeFromParent(),
      () => circleGeometry.dispose(),
      () => reticleGeometry.dispose(),
      () => readoutGeometry.dispose(),
      () => reticleMaterial.dispose(),
      () => sweepMaterial.dispose(),
      () => beamMaterial.dispose(),
      () => beamPulseMaterial.dispose(),
      () => glowGeometry.dispose(),
      () => liveRingMaterial.dispose(),
      () => queuedRingMaterial.dispose(),
      () => attentionRingMaterial.dispose(),
      () => uncertainRingMaterial.dispose(),
      () => coreMaterial.dispose(),
      () => attentionCoreMaterial.dispose(),
      () => openBeadMaterial.dispose(),
      () => completedBeadMaterial.dispose(),
      () => failedBeadMaterial.dispose(),
      () => glowTexture.dispose(),
    ]) {
      try {
        cleanup();
      } catch (error) {
        if (!cleanupFailed) {
          cleanupFailed = true;
          cleanupError = error;
        }
      }
    }
    if (cleanupFailed) throw cleanupError;
  }

  return { sync, setMode, setPalette, update, dispose };
}
