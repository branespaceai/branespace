import * as THREE from "three";
import {
  DARK_SPATIAL_PALETTE,
  type ResolvedSpatialPalette,
} from "../../geometry/spatialPalette";
import type {
  SpatialRendererMode,
  SpatialRendererPrimary,
  SpatialRendererSatellite,
  SpatialRendererTurn,
} from "../host/contracts";
import {
  createBillboard,
  createRadialFalloffTexture,
  glowMaterial,
  toolSlots,
  ARC_SEGMENTS,
  arcControl,
  bezierPoint,
} from "./sceneGeometry";

/** Provenance threads are transient, data-bearing affordances, never atmosphere. */
export const SPATIAL_PROVENANCE_NAME_PREFIX = "spatial-provenance:";

/** Prompt to reply, reply to provider, and a particle to its source. */
const MAX_THREADS = 3;
const MAX_TOOL_BEADS = 12;
const BEAD_SIZE = 0.24;
const BEAD_ARC = THREE.MathUtils.degToRad(110);
const DEFAULT_HALF_DIAGONAL = 1.1;
const BEAD_RADIUS_FACTOR = 1.18;
const PROVIDER_THREAD_END_DIM = 0.55;

export interface ProvenanceFocus {
  readonly turn: SpatialRendererTurn;
  readonly focusedPrimaryId: string;
  readonly promptPrimaryId: string | undefined;
  readonly replyPrimaryId: string | undefined;
}

export interface ProvenancePositionSources {
  readonly primaryPosition: (primaryId: string, target: THREE.Vector3) => boolean;
  readonly satellitePosition: (satelliteId: string, target: THREE.Vector3) => boolean;
  /** A source card's live position: the module or conversation a brane came from. */
  readonly sourcePosition: (sourceId: string, target: THREE.Vector3) => boolean;
  readonly providerPosition: (
    providerId: string,
    modelId: string,
    target: THREE.Vector3,
  ) => boolean;
  readonly primaryFootprint: (
    primaryId: string,
  ) => { readonly width: number; readonly height: number } | undefined;
}

/**
 * Draws what provably fed one focused message: its prompt, the provider that
 * produced it, and one bead per tool attempt the browser observed. Nothing
 * here claims which earlier messages the model saw; that selection is not a
 * fact this projection holds.
 */
export function createSpatialProvenanceThreads(scene: THREE.Scene) {
  const glowTexture = createRadialFalloffTexture(48, 2);
  const beadGeometry = new THREE.PlaneGeometry(1, 1);
  const openBeadMaterial = glowMaterial(glowTexture, 0.85, false);
  const completedBeadMaterial = glowMaterial(glowTexture, 0.95, false);
  const failedBeadMaterial = glowMaterial(glowTexture, 0.5, false);
  const lineGeometry = new THREE.BufferGeometry();
  const linePositions = new THREE.Float32BufferAttribute(
    new Float32Array(MAX_THREADS * ARC_SEGMENTS * 2 * 3),
    3,
  );
  const lineColors = new THREE.Float32BufferAttribute(
    new Float32Array(MAX_THREADS * ARC_SEGMENTS * 2 * 3),
    3,
  );
  lineGeometry.setAttribute("position", linePositions);
  lineGeometry.setAttribute("color", lineColors);
  lineGeometry.setDrawRange(0, 0);
  const lineMaterial = new THREE.LineBasicMaterial({
    color: 0xffffff,
    vertexColors: true,
    transparent: true,
    opacity: 0.9,
    depthTest: false,
    depthWrite: false,
    blending: THREE.AdditiveBlending,
  });
  const lines = new THREE.LineSegments(lineGeometry, lineMaterial);
  lines.name = `${SPATIAL_PROVENANCE_NAME_PREFIX}threads`;
  lines.renderOrder = 58;
  lines.frustumCulled = false;
  lines.visible = false;
  const root = new THREE.Group();
  root.name = "spatial-provenance";
  root.add(lines);
  scene.add(root);
  const beads: THREE.Mesh[] = Array.from({ length: MAX_TOOL_BEADS }, (_, index) => {
    const bead = createBillboard(
      `${SPATIAL_PROVENANCE_NAME_PREFIX}tool:${index}`,
      beadGeometry,
      openBeadMaterial,
      BEAD_SIZE,
      59,
    );
    root.add(bead);
    return bead;
  });

  let palette = DARK_SPATIAL_PALETTE;
  let mode: SpatialRendererMode = "reader";
  let turns: readonly SpatialRendererTurn[] = [];
  let primaries: readonly SpatialRendererPrimary[] = [];
  let focus: ProvenanceFocus | undefined;
  let focusedPrimaryId: string | undefined;
  /** A hovered particle threads to the source it came from. */
  let satelliteFocus: SpatialRendererSatellite | undefined;
  const recordPosition = new THREE.Vector3();
  const originCardPosition = new THREE.Vector3();
  const arcControlPoint = new THREE.Vector3();
  const arcPoint = new THREE.Vector3();
  const arcColor = new THREE.Color();
  let activeCamera: THREE.Camera | undefined;
  const cameraQuaternion = new THREE.Quaternion();
  const promptPosition = new THREE.Vector3();
  const replyPosition = new THREE.Vector3();
  const providerPosition = new THREE.Vector3();
  const anchorRight = new THREE.Vector3();
  const anchorUp = new THREE.Vector3();

  function sync(
    nextTurns: readonly SpatialRendererTurn[],
    nextPrimaries: readonly SpatialRendererPrimary[],
  ): void {
    turns = nextTurns;
    primaries = nextPrimaries;
    focus = resolve(focusedPrimaryId);
  }

  function setFocus(primaryId: string | undefined): void {
    focusedPrimaryId = primaryId;
    focus = resolve(primaryId);
  }

  function setSatelliteFocus(satellite: SpatialRendererSatellite | undefined): void {
    satelliteFocus = satellite;
  }

  function resolve(primaryId: string | undefined): ProvenanceFocus | undefined {
    if (primaryId === undefined) return undefined;
    const primary = primaries.find((candidate) => candidate.id === primaryId);
    if (primary?.braneId === undefined) return undefined;
    const turn = turns.find(
      (candidate) =>
        candidate.submittedMessageBraneId === primary.braneId ||
        candidate.outputMessageBraneId === primary.braneId,
    );
    if (turn === undefined) return undefined;
    const byBrane = (braneId: string | null): string | undefined =>
      braneId === null
        ? undefined
        : primaries.find((candidate) => candidate.braneId === braneId)?.id;
    return {
      turn,
      focusedPrimaryId: primaryId,
      promptPrimaryId: byBrane(turn.submittedMessageBraneId),
      replyPrimaryId: byBrane(turn.outputMessageBraneId),
    };
  }

  function current(): ProvenanceFocus | undefined {
    return mode === "reader" ? undefined : focus;
  }

  /** Primaries that stay bright while a provenance focus is active. */
  function emphasizedPrimaryIds(): ReadonlySet<string> {
    const ids = new Set<string>();
    const active = current();
    if (active === undefined) return ids;
    ids.add(active.focusedPrimaryId);
    if (active.promptPrimaryId !== undefined) ids.add(active.promptPrimaryId);
    if (active.replyPrimaryId !== undefined) ids.add(active.replyPrimaryId);
    return ids;
  }

  function setMode(next: SpatialRendererMode): void {
    mode = next;
  }

  function setPalette(next: ResolvedSpatialPalette): void {
    palette = next;
    openBeadMaterial.color.set(palette.hologram);
    completedBeadMaterial.color.set(palette.attention);
    failedBeadMaterial.color.set(palette.muted);
  }

  function update(camera: THREE.Camera, sources: ProvenancePositionSources): void {
    const active = current();
    const record = mode === "reader" ? undefined : satelliteFocus;
    activeCamera = camera;
    camera.getWorldQuaternion(cameraQuaternion);
    if (active === undefined && record === undefined) {
      hide();
      return;
    }
    let segments = 0;
    const user = new THREE.Color().setStyle(palette.user);
    const hologram = new THREE.Color().setStyle(palette.hologram);
    let origin: THREE.Vector3 | undefined;
    let originPrimaryId: string | undefined;
    if (active !== undefined) {
      const havePrompt = active.promptPrimaryId !== undefined &&
        sources.primaryPosition(active.promptPrimaryId, promptPosition);
      const haveReply = active.replyPrimaryId !== undefined &&
        sources.primaryPosition(active.replyPrimaryId, replyPosition);
      origin = haveReply ? replyPosition : havePrompt ? promptPosition : undefined;
      originPrimaryId = haveReply ? active.replyPrimaryId : havePrompt ? active.promptPrimaryId : undefined;
      if (havePrompt && haveReply) {
        setSegment(segments, promptPosition, replyPosition, user, user);
        segments += 1;
      }
      if (
        origin !== undefined &&
        sources.providerPosition(active.turn.modelProviderId, active.turn.modelId, providerPosition)
      ) {
        setSegment(
          segments,
          origin,
          providerPosition,
          hologram,
          hologram.clone().multiplyScalar(PROVIDER_THREAD_END_DIM),
        );
        segments += 1;
      }
    }
    // A hovered particle threads to the source card it came from, the way
    // a reply threads to the provider that produced it.
    if (
      record?.sourceId !== undefined &&
      sources.satellitePosition(record.id, recordPosition) &&
      sources.sourcePosition(record.sourceId, originCardPosition)
    ) {
      setSegment(
        segments,
        recordPosition,
        originCardPosition,
        hologram,
        hologram.clone().multiplyScalar(PROVIDER_THREAD_END_DIM),
      );
      segments += 1;
    }
    linePositions.needsUpdate = true;
    lineColors.needsUpdate = true;
    lineGeometry.setDrawRange(0, segments * ARC_SEGMENTS * 2);
    lines.visible = segments > 0;

    const slots = active === undefined ? [] : toolSlots(active.turn.toolActivity, MAX_TOOL_BEADS);
    if (active === undefined || origin === undefined || originPrimaryId === undefined || slots.length === 0) {
      for (const bead of beads) bead.visible = false;
      return;
    }
    const footprint = sources.primaryFootprint(originPrimaryId);
    const halfDiagonal = footprint === undefined
      ? DEFAULT_HALF_DIAGONAL
      : Math.hypot(footprint.width, footprint.height) * 0.5;
    const beadRadius = halfDiagonal * BEAD_RADIUS_FACTOR;
    anchorRight.set(1, 0, 0).applyQuaternion(cameraQuaternion);
    anchorUp.set(0, 1, 0).applyQuaternion(cameraQuaternion);
    beads.forEach((bead, index) => {
      const slot = slots[index];
      if (slot === undefined) {
        bead.visible = false;
        return;
      }
      const angle = slots.length === 1
        ? Math.PI / 2
        : Math.PI / 2 - BEAD_ARC / 2 + (BEAD_ARC * index) / (slots.length - 1);
      bead.position
        .copy(origin)
        .addScaledVector(anchorRight, Math.cos(angle) * beadRadius)
        .addScaledVector(anchorUp, Math.sin(angle) * beadRadius);
      bead.quaternion.copy(cameraQuaternion);
      bead.material = slot === "completed"
        ? completedBeadMaterial
        : slot === "failed"
          ? failedBeadMaterial
          : openBeadMaterial;
      bead.visible = true;
    });
  }

  /** One thread is an arc of ARC_SEGMENTS pieces, its colour running end to end. */
  function setSegment(
    index: number,
    from: THREE.Vector3,
    to: THREE.Vector3,
    fromColor: THREE.Color,
    toColor: THREE.Color,
  ): void {
    if (activeCamera === undefined) return;
    arcControl(from, to, activeCamera, arcControlPoint);
    const base = index * ARC_SEGMENTS * 2;
    for (let segment = 0; segment < ARC_SEGMENTS; segment += 1) {
      for (const side of [0, 1]) {
        const t = (segment + side) / ARC_SEGMENTS;
        bezierPoint(from, arcControlPoint, to, t, arcPoint);
        arcColor.copy(fromColor).lerp(toColor, t);
        const vertex = base + segment * 2 + side;
        linePositions.setXYZ(vertex, arcPoint.x, arcPoint.y, arcPoint.z);
        lineColors.setXYZ(vertex, arcColor.r, arcColor.g, arcColor.b);
      }
    }
  }

  function hide(): void {
    lines.visible = false;
    lineGeometry.setDrawRange(0, 0);
    for (const bead of beads) bead.visible = false;
  }

  function dispose(): void {
    let cleanupFailed = false;
    let cleanupError: unknown;
    for (const cleanup of [
      () => root.removeFromParent(),
      () => lineGeometry.dispose(),
      () => lineMaterial.dispose(),
      () => beadGeometry.dispose(),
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

  return {
    sync,
    setFocus,
    setSatelliteFocus,
    current,
    emphasizedPrimaryIds,
    setMode,
    setPalette,
    update,
    dispose,
  };
}
