import * as THREE from "three";
import {
  DARK_SPATIAL_PALETTE,
  type ResolvedSpatialPalette,
} from "../geometry/spatialPalette";
import {
  LABEL_TEXTURE_ASPECT,
  createLabelTexture,
  type SpatialLabelPlate,
} from "../semantics/labelTexture";
import type {
  SpatialRendererMode,
  SpatialRendererPrimary,
  SpatialRendererTurn,
} from "./contracts";
import type { ProvenancePositionSources } from "./provenanceThreads";
import { HOT_LIGHT, additiveLineMaterial, formatElapsed, toolSlots } from "./sceneGeometry";

/** The callout is a transient, data-bearing affordance, never atmosphere. */
export const SPATIAL_HUD_NAME_PREFIX = "spatial-hud:";

const PLATE_WIDTH = 2.6;
const PLATE_HEIGHT = PLATE_WIDTH / LABEL_TEXTURE_ASPECT;
const RETICLE_MARGIN = 0.16;
const RETICLE_ARM = 0.34;
const RETICLE_SPREAD = 0.35;
const LEADER_RUN = 0.32;
const REVEAL_SECONDS = 0.28;
const MAX_STEP_SECONDS = 0.05;
const RETICLE_SEGMENTS = 8;
const LEADER_SEGMENTS = 2;
const SEGMENT_COUNT = RETICLE_SEGMENTS + LEADER_SEGMENTS;
const DEFAULT_FOOTPRINT = { width: 2.2, height: 1 } as const;

export interface SpatialHudFocus {
  readonly primary: SpatialRendererPrimary;
  readonly turn: SpatialRendererTurn | undefined;
}

/**
 * The facts a callout states about one message: the turn's state and model
 * when Core reported a turn for it, the browser-observed tool attempts,
 * artifact and attachment counts, the elapsed time of a live turn, and the
 * message's own clock time. Nothing here is inferred.
 */
export function calloutPlate(
  primary: SpatialRendererPrimary,
  turn: SpatialRendererTurn | undefined,
  now: number,
): SpatialLabelPlate {
  const role = primary.role === "user"
    ? "You"
    : primary.role === "assistant"
      ? "Assistant"
      : "Message";
  const kind = turn === undefined
    ? "message"
    : turn.outputMessageBraneId !== null &&
        turn.outputMessageBraneId === primary.braneId
      ? "reply"
      : "prompt";
  const state = turn === undefined
    ? role.toUpperCase()
    : turn.state.replace(/_/g, " ").toUpperCase();
  const facts: string[] = [];
  if (turn !== undefined) {
    const tools = toolSlots(turn.toolActivity, 64).length;
    if (tools > 0) facts.push(`${tools} tool${tools === 1 ? "" : "s"}`);
    const artifacts = turn.outputArtifactCount + turn.acquiredArtifactCount;
    if (artifacts > 0) {
      facts.push(`${artifacts} artifact${artifacts === 1 ? "" : "s"}`);
    }
    if (turn.attachmentCount > 0) facts.push(`${turn.attachmentCount} attached`);
    if (turn.providerFailureCode !== null) facts.push(turn.providerFailureCode);
    const live = turn.state === "queued" ||
      turn.state === "running" ||
      turn.state === "cancellation_requested";
    if (live && turn.startedAt !== null) {
      facts.push(formatElapsed(now - Date.parse(turn.startedAt)));
    }
  }
  const clock = clockLabel(primary.createdAt);
  if (clock !== undefined) facts.push(clock);
  return {
    eyebrow: `${kind.toUpperCase()} · ${state}`,
    title: turn === undefined ? role : turn.modelId,
    detail: facts.length === 0 ? role : facts.join(" · "),
  };
}

function clockLabel(iso: string | undefined): string | undefined {
  if (iso === undefined) return undefined;
  const time = Date.parse(iso);
  if (!Number.isFinite(time)) return undefined;
  const date = new Date(time);
  return `${String(date.getHours()).padStart(2, "0")}:${String(date.getMinutes()).padStart(2, "0")}`;
}

/**
 * A HUD callout for the hovered or selected message: a bracket reticle that
 * snaps in around the card, a leader line to a small plate stating Core's
 * facts about that message and its turn. Progressive disclosure: nothing is
 * drawn until a message is in focus, and never in the reader.
 */
export function createSpatialHudCallout(scene: THREE.Scene) {
  const lineGeometry = new THREE.BufferGeometry();
  const linePositions = new THREE.Float32BufferAttribute(
    new Float32Array(SEGMENT_COUNT * 2 * 3),
    3,
  );
  lineGeometry.setAttribute("position", linePositions);
  lineGeometry.setDrawRange(0, 0);
  const lineMaterial = additiveLineMaterial(0.95, false);
  const lines = new THREE.LineSegments(lineGeometry, lineMaterial);
  lines.name = `${SPATIAL_HUD_NAME_PREFIX}reticle`;
  lines.renderOrder = 60;
  lines.frustumCulled = false;
  lines.visible = false;
  const plateGeometry = new THREE.PlaneGeometry(PLATE_WIDTH, PLATE_HEIGHT);
  const plateMaterial = new THREE.MeshBasicMaterial({
    color: 0xffffff,
    alphaTest: 0.04,
    depthTest: false,
    depthWrite: false,
    side: THREE.DoubleSide,
    transparent: true,
  });
  const plate = new THREE.Mesh(plateGeometry, plateMaterial);
  plate.name = `${SPATIAL_HUD_NAME_PREFIX}plate`;
  plate.renderOrder = 61;
  plate.frustumCulled = false;
  plate.visible = false;
  const root = new THREE.Group();
  root.name = "spatial-hud";
  root.add(lines, plate);
  scene.add(root);

  let palette = DARK_SPATIAL_PALETTE;
  let mode: SpatialRendererMode = "reader";
  let turns: readonly SpatialRendererTurn[] = [];
  let primaries: readonly SpatialRendererPrimary[] = [];
  let focusedPrimaryId: string | undefined;
  let focus: SpatialHudFocus | undefined;
  let reveal = 0;
  let plateKey = "";
  let plateTexture: THREE.CanvasTexture | undefined;
  const cameraQuaternion = new THREE.Quaternion();
  const cardPosition = new THREE.Vector3();
  const right = new THREE.Vector3();
  const up = new THREE.Vector3();
  const corner = new THREE.Vector3();
  const arm = new THREE.Vector3();
  const elbow = new THREE.Vector3();
  const plateAnchor = new THREE.Vector3();

  function sync(
    nextTurns: readonly SpatialRendererTurn[],
    nextPrimaries: readonly SpatialRendererPrimary[],
  ): void {
    turns = nextTurns;
    primaries = nextPrimaries;
    focus = resolve(focusedPrimaryId);
  }

  function setFocus(primaryId: string | undefined): void {
    if (primaryId !== focusedPrimaryId) reveal = 0;
    focusedPrimaryId = primaryId;
    focus = resolve(primaryId);
  }

  function resolve(primaryId: string | undefined): SpatialHudFocus | undefined {
    if (primaryId === undefined) return undefined;
    const primary = primaries.find((candidate) => candidate.id === primaryId);
    if (primary === undefined) return undefined;
    const turn = turns.find((candidate) =>
      (primary.turnId !== undefined && candidate.turnId === primary.turnId) ||
      (primary.braneId !== undefined &&
        (candidate.submittedMessageBraneId === primary.braneId ||
          candidate.outputMessageBraneId === primary.braneId))
    );
    return { primary, turn };
  }

  function current(): SpatialHudFocus | undefined {
    return mode === "reader" ? undefined : focus;
  }

  function setMode(next: SpatialRendererMode): void {
    mode = next;
  }

  function setPalette(next: ResolvedSpatialPalette): void {
    palette = next;
    lineMaterial.color.set(palette.hologram).multiplyScalar(HOT_LIGHT);
  }

  /** Returns true while the reticle is still snapping in; frames then continue. */
  function update(
    dt: number,
    camera: THREE.Camera,
    sources: ProvenancePositionSources,
    now = Date.now(),
  ): boolean {
    const active = current();
    if (
      active === undefined ||
      !sources.primaryPosition(active.primary.id, cardPosition)
    ) {
      hide();
      return false;
    }
    if (dt > 0) reveal = Math.min(1, reveal + Math.min(dt, MAX_STEP_SECONDS) / REVEAL_SECONDS);
    const footprint = sources.primaryFootprint(active.primary.id) ?? DEFAULT_FOOTPRINT;
    camera.getWorldQuaternion(cameraQuaternion);
    right.set(1, 0, 0).applyQuaternion(cameraQuaternion);
    up.set(0, 1, 0).applyQuaternion(cameraQuaternion);
    const spread = 1 + (1 - reveal) * RETICLE_SPREAD;
    const halfWidth = (footprint.width * 0.5 + RETICLE_MARGIN) * spread;
    const halfHeight = (footprint.height * 0.5 + RETICLE_MARGIN) * spread;
    let segment = 0;
    for (const sx of [-1, 1]) {
      for (const sy of [-1, 1]) {
        corner.copy(cardPosition)
          .addScaledVector(right, sx * halfWidth)
          .addScaledVector(up, sy * halfHeight);
        arm.copy(corner).addScaledVector(right, -sx * RETICLE_ARM);
        setSegment(segment, corner, arm);
        segment += 1;
        arm.copy(corner).addScaledVector(up, -sy * RETICLE_ARM);
        setSegment(segment, corner, arm);
        segment += 1;
      }
    }
    // Leader from the top-right corner, one elbow, then the plate's corner.
    corner.copy(cardPosition)
      .addScaledVector(right, halfWidth)
      .addScaledVector(up, halfHeight);
    elbow.copy(corner)
      .addScaledVector(right, LEADER_RUN)
      .addScaledVector(up, LEADER_RUN);
    plateAnchor.copy(elbow).addScaledVector(right, LEADER_RUN);
    setSegment(segment, corner, elbow);
    setSegment(segment + 1, elbow, plateAnchor);
    linePositions.needsUpdate = true;
    lineGeometry.setDrawRange(0, SEGMENT_COUNT * 2);
    lineMaterial.opacity = 0.95 * reveal;
    lines.visible = true;

    plate.position.copy(plateAnchor)
      .addScaledVector(right, PLATE_WIDTH * 0.5)
      .addScaledVector(up, PLATE_HEIGHT * 0.5);
    plate.quaternion.copy(cameraQuaternion);
    plateMaterial.opacity = reveal;
    refreshPlate(active, now);
    plate.visible = plateTexture !== undefined;
    return reveal < 1;
  }

  function refreshPlate(active: SpatialHudFocus, now: number): void {
    const content = calloutPlate(active.primary, active.turn, now);
    const accent = active.primary.role === "user"
      ? palette.user
      : active.primary.role === "assistant"
        ? palette.assistant
        : palette.hologram;
    const key = `${palette.key}\0${accent}\0${JSON.stringify(content)}`;
    if (key === plateKey) return;
    plateKey = key;
    plateTexture?.dispose();
    plateTexture = createLabelTexture(content, palette, accent);
    plateMaterial.map = plateTexture ?? null;
    plateMaterial.needsUpdate = true;
  }

  function setSegment(index: number, from: THREE.Vector3, to: THREE.Vector3): void {
    linePositions.setXYZ(index * 2, from.x, from.y, from.z);
    linePositions.setXYZ(index * 2 + 1, to.x, to.y, to.z);
  }

  function hide(): void {
    lines.visible = false;
    plate.visible = false;
    lineGeometry.setDrawRange(0, 0);
  }

  function dispose(): void {
    scene.remove(root);
    lineGeometry.dispose();
    lineMaterial.dispose();
    plateGeometry.dispose();
    plateMaterial.dispose();
    plateTexture?.dispose();
    plateTexture = undefined;
  }

  return { sync, setFocus, setMode, setPalette, update, dispose };
}
