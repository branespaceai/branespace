import * as THREE from "three";
import { fitCalloutColumn, projectCalloutAnchor, type CalloutRect, type CalloutViewport } from "./calloutLayout";
import {
  DARK_SPATIAL_PALETTE,
  type ResolvedSpatialPalette,
} from "../../geometry/spatialPalette";
import type { SemanticRelationInput } from "../../semantics/semanticRelations";
import type {
  SpatialRendererMode,
  SpatialRendererPrimary,
  SpatialRendererProviderBody,
  SpatialRendererSatellite,
  SpatialRendererTurn,
} from "../host/contracts";
import { providerLabel } from "../layers/providerBodies";
import type { ProvenancePositionSources } from "../layers/provenanceThreads";
import { additiveLineMaterial, formatElapsed, toolAttempts, tracePolyline } from "../layers/sceneGeometry";
import {
  createTelemetryTexture,
  pixelsPerUnit,
  plateDetailFor,
  telemetryAspect,
  type PlateDetail,
  type SpatialTelemetryLine,
  type SpatialTelemetryTexture,
} from "./telemetryTexture";

/** The callout is a transient, data-bearing affordance, never atmosphere. */
export const SPATIAL_HUD_NAME_PREFIX = "spatial-hud:";

/**
 * The plate stays well inside the card it annotates, a leader's run and
 * rise from its corner. The related-brane stack shares this layout so its
 * rail lines up with the plate.
 */
export const HUD_PLATE_LAYOUT = {
  widthRatio: 0.62,
  minWidth: 1,
  maxWidth: 1.5,
  margin: 0.16,
  run: 0.24,
  rise: 0.2,
} as const;
const PLATE_WIDTH_RATIO = HUD_PLATE_LAYOUT.widthRatio;
const PLATE_MIN_WIDTH = HUD_PLATE_LAYOUT.minWidth;
const PLATE_MAX_WIDTH = HUD_PLATE_LAYOUT.maxWidth;
const RETICLE_MARGIN = HUD_PLATE_LAYOUT.margin;
const RETICLE_ARM = 0.34;
const RETICLE_SPREAD = 0.35;
const LEADER_RUN = HUD_PLATE_LAYOUT.run;
const LEADER_RISE = HUD_PLATE_LAYOUT.rise;
const REVEAL_SECONDS = 0.28;
const MAX_STEP_SECONDS = 0.05;
const RETICLE_SEGMENTS = 8;
const LEADER_SEGMENTS = 2;
const SEGMENT_COUNT = RETICLE_SEGMENTS + LEADER_SEGMENTS;
const DEFAULT_FOOTPRINT = { width: 2.2, height: 1 } as const;
const MAX_TOOL_NAMES = 3;
const MAX_ANCHOR_ORDINALS = 3;
/** A far plate keeps its identity and timing lines only. */
const COMPACT_LINES = 2;

interface Footprint {
  readonly width: number;
  readonly height: number;
}

export interface SpatialHudPositionSources extends ProvenancePositionSources {
  readonly satelliteFootprint: (satelliteId: string) => Footprint | undefined;
}

export interface SpatialHudTarget {
  readonly kind: "primary" | "satellite";
  readonly id: string;
}

export interface SpatialHudFocus {
  /** Card that wears the bracket reticle: the hovered, else selected, message. */
  readonly reticlePrimaryId?: string;
  /** Hovered card or particle that gets the telemetry plate; never a selection. */
  readonly plate?: SpatialHudTarget;
}

/** Everything the plate may state; all of it comes from the projection. */
export interface SpatialHudFacts {
  readonly turns: readonly SpatialRendererTurn[];
  readonly primaries: readonly SpatialRendererPrimary[];
  readonly satellites: readonly SpatialRendererSatellite[];
  readonly relations: readonly SemanticRelationInput[];
  readonly bodies: readonly SpatialRendererProviderBody[];
}

const EMPTY_FACTS: SpatialHudFacts = {
  turns: [],
  primaries: [],
  satellites: [],
  relations: [],
  bodies: [],
};

function ordinalOf(facts: SpatialHudFacts, primaryId: string): string | undefined {
  const index = facts.primaries.findIndex((candidate) => candidate.id === primaryId);
  return index < 0 ? undefined : String(index + 1).padStart(2, "0");
}

function turnFor(
  facts: SpatialHudFacts,
  primary: SpatialRendererPrimary,
): SpatialRendererTurn | undefined {
  return facts.turns.find((candidate) =>
    (primary.turnId !== undefined && candidate.turnId === primary.turnId) ||
    (primary.braneId !== undefined &&
      (candidate.submittedMessageBraneId === primary.braneId ||
        candidate.outputMessageBraneId === primary.braneId))
  );
}

function isLive(turn: SpatialRendererTurn): boolean {
  return turn.state === "queued" ||
    turn.state === "running" ||
    turn.state === "cancellation_requested";
}

/** `9.2 S` under a minute, `m:ss` beyond; unknown when Core gave no bounds. */
function turnDuration(turn: SpatialRendererTurn): string | undefined {
  if (turn.startedAt === null || turn.terminalAt === null) return undefined;
  const milliseconds = Date.parse(turn.terminalAt) - Date.parse(turn.startedAt);
  if (!Number.isFinite(milliseconds) || milliseconds < 0) return undefined;
  return milliseconds < 60_000
    ? `${(milliseconds / 1000).toFixed(1)} S`
    : formatElapsed(milliseconds);
}

function clockLabel(iso: string | undefined): string | undefined {
  if (iso === undefined) return undefined;
  const time = Date.parse(iso);
  if (!Number.isFinite(time)) return undefined;
  const date = new Date(time);
  return `${String(date.getHours()).padStart(2, "0")}:${String(date.getMinutes()).padStart(2, "0")}`;
}

function humanize(value: string): string {
  return value.replace(/[_-]+/g, " ").trim();
}

/** Upper-case telemetry text, cut with an ellipsis past the maximum. */
export function shout(value: string, maximum: number): string {
  const plain = value.replace(/\s+/gu, " ").trim();
  return (plain.length <= maximum ? plain : `${plain.slice(0, maximum - 1).trimEnd()}…`).toUpperCase();
}

function count(value: number, noun: string): string {
  return `${value} ${noun}${value === 1 ? "" : "S"}`;
}

/**
 * Telemetry lines for one message, each line a Core fact the inspector does
 * not repeat: position and state, pairing and turn timing, the provider
 * route, tool attempts by name and outcome, outputs, and how many related
 * particles anchor to it. A line with nothing to say is left out.
 */
export function primaryCalloutLines(
  primary: SpatialRendererPrimary,
  facts: SpatialHudFacts,
  now: number,
): readonly SpatialTelemetryLine[] {
  const lines: SpatialTelemetryLine[] = [];
  const turn = turnFor(facts, primary);
  const ordinal = ordinalOf(facts, primary.id);
  const role = primary.role === "user"
    ? "YOU"
    : primary.role === "assistant"
      ? "ASSISTANT"
      : "MESSAGE";
  const isReply = turn !== undefined &&
    turn.outputMessageBraneId !== null &&
    turn.outputMessageBraneId === primary.braneId;
  const kind = turn === undefined ? role : isReply ? "REPLY" : "PROMPT";
  const state = turn === undefined ? undefined : humanize(turn.state).toUpperCase();
  lines.push({
    tone: "accent",
    text: [ordinal, kind, state].filter((part) => part !== undefined).join(" · "),
  });

  const timing: string[] = [];
  if (turn !== undefined) {
    const pairBrane = isReply ? turn.submittedMessageBraneId : turn.outputMessageBraneId;
    const pair = pairBrane === null
      ? undefined
      : facts.primaries.find((candidate) =>
        candidate.braneId === pairBrane && candidate.id !== primary.id
      );
    const pairOrdinal = pair === undefined ? undefined : ordinalOf(facts, pair.id);
    if (pairOrdinal !== undefined) timing.push(`${isReply ? "←" : "→"} ${pairOrdinal}`);
    if (isLive(turn) && turn.startedAt !== null) {
      timing.push(`TURN ${formatElapsed(now - Date.parse(turn.startedAt))} LIVE`);
    } else {
      const duration = turnDuration(turn);
      if (duration !== undefined) timing.push(`TURN ${duration}`);
    }
  }
  const clock = clockLabel(primary.createdAt);
  if (clock !== undefined) timing.push(clock);
  if (timing.length > 0) lines.push({ tone: "text", text: timing.join(" · ") });

  if (turn !== undefined) {
    const body = facts.bodies.find((candidate) =>
      candidate.providerId === turn.modelProviderId && candidate.modelId === turn.modelId
    ) ?? facts.bodies.find((candidate) => candidate.providerId === turn.modelProviderId);
    const route = [providerLabel(turn.modelProviderPluginId), turn.modelId];
    if (body !== undefined) route.push(humanize(body.dataEgressClass));
    lines.push({ tone: "muted", text: route.join(" · ").toUpperCase() });

    const attempts = toolAttempts(turn.toolActivity, 64);
    if (attempts.length > 0) {
      const named = attempts.slice(0, MAX_TOOL_NAMES).map((attempt) =>
        `${(attempt.toolName ?? "tool").toUpperCase()} ${
          attempt.state === "completed" ? "OK" : attempt.state === "failed" ? "FAIL" : "OPEN"
        }`
      );
      const more = attempts.length - MAX_TOOL_NAMES;
      lines.push({ tone: "text", text: [...named, ...(more > 0 ? [`+${more}`] : [])].join(" · ") });
    }

    const outputs: string[] = [];
    const artifacts = turn.outputArtifactCount + turn.acquiredArtifactCount;
    if (artifacts > 0) outputs.push(count(artifacts, "ARTIFACT"));
    if (turn.attachmentCount > 0) outputs.push(`${turn.attachmentCount} ATTACHED`);
    if (turn.awaitingApproval) outputs.push("AWAITING APPROVAL");
    if (turn.providerFailureCode !== null) outputs.push(turn.providerFailureCode.toUpperCase());
    if (outputs.length > 0) lines.push({ tone: "text", text: outputs.join(" · ") });
  }

  const related = facts.relations.filter((relation) =>
    relation.anchorId === primary.id &&
    facts.satellites.some((satellite) => satellite.id === relation.satelliteId)
  );
  if (related.length > 0) {
    const best = related.reduce((a, b) => (b.similarity > a.similarity ? b : a));
    const source = facts.satellites.find((satellite) => satellite.id === best.satelliteId)?.sourceTitle;
    const parts = [`${related.length} RELATED`, `BEST ${best.similarity.toFixed(2)}`];
    if (source !== undefined && source !== "") parts.push(shout(source, 18));
    lines.push({ tone: "muted", text: parts.join(" · ") });
  }
  return lines;
}

/**
 * Telemetry lines for one related particle: what it is, where it comes
 * from, how strongly it relates and to which messages, and what it carries.
 */
export function satelliteCalloutLines(
  satellite: SpatialRendererSatellite,
  facts: SpatialHudFacts,
): readonly SpatialTelemetryLine[] {
  const lines: SpatialTelemetryLine[] = [];
  const type = satellite.type.replace(/^related\s+/iu, "");
  lines.push({ tone: "accent", text: `RELATED · ${shout(type, 20)}` });
  if (satellite.sourceTitle !== undefined && satellite.sourceTitle !== "") {
    const kind = satellite.sourceKind === undefined ? undefined : satellite.sourceKind.toUpperCase();
    lines.push({
      tone: "text",
      text: [kind, shout(satellite.sourceTitle, 22)].filter((part) => part !== undefined).join(" · "),
    });
  }
  const anchors = facts.relations
    .filter((relation) => relation.satelliteId === satellite.id)
    .flatMap((relation) => {
      const ordinal = ordinalOf(facts, relation.anchorId);
      return ordinal === undefined ? [] : [{ relation, ordinal }];
    })
    .sort((a, b) => a.ordinal.localeCompare(b.ordinal));
  if (anchors.length > 0) {
    const best = anchors.reduce((a, b) => (b.relation.similarity > a.relation.similarity ? b : a));
    const ordinals = anchors.slice(0, MAX_ANCHOR_ORDINALS).map((anchor) => anchor.ordinal);
    const more = anchors.length - MAX_ANCHOR_ORDINALS;
    lines.push({
      tone: "text",
      text: `${best.relation.similarity.toFixed(2)} · ${anchors.length === 1 ? "ANCHOR" : "ANCHORS"} ${
        ordinals.join(" · ")
      }${more > 0 ? ` +${more}` : ""}`,
    });
  }
  const media = satellite.media?.length ?? 0;
  const files = satellite.files?.length ?? 0;
  if (media > 0 || files > 0) {
    lines.push({
      tone: "muted",
      text: [
        ...(media > 0 ? [count(media, "IMAGE")] : []),
        ...(files > 0 ? [count(files, "FILE")] : []),
      ].join(" · "),
    });
  }
  return lines;
}

/**
 * A HUD callout in the full scene. The hovered, else selected, message
 * wears a bracket reticle that snaps in around its card. Hovering a card or
 * a related particle also leads a line to a compact telemetry plate; a
 * selection alone shows no plate, because the inspector owns the details.
 * Nothing is drawn until something is in focus, and never in the reader.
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
  const plateGeometry = new THREE.PlaneGeometry(1, 1);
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
  let facts = EMPTY_FACTS;
  let focus: SpatialHudFocus = {};
  let focusPlateKey = "";
  let reticleReveal = 0;
  let plateReveal = 0;
  let plateKey = "";
  /** Far away the plate keeps its first lines; up close it shows every fact. */
  let plateDetail: PlateDetail = "full";
  const cameraPosition = new THREE.Vector3();
  let plateTexture: SpatialTelemetryTexture | undefined;
  let screenBounds: CalloutRect | undefined;
  const cameraQuaternion = new THREE.Quaternion();
  const cardPosition = new THREE.Vector3();
  const platePosition = new THREE.Vector3();
  const traced = new THREE.Vector3();
  const right = new THREE.Vector3();
  const up = new THREE.Vector3();
  const corner = new THREE.Vector3();
  const arm = new THREE.Vector3();
  const elbow = new THREE.Vector3();
  const plateAnchor = new THREE.Vector3();

  function sync(next: SpatialHudFacts): void {
    facts = next;
  }

  function setFocus(next: SpatialHudFocus | undefined): void {
    const value = next ?? {};
    if (value.reticlePrimaryId !== focus.reticlePrimaryId) reticleReveal = 0;
    const nextPlateKey = value.plate === undefined ? "" : `${value.plate.kind}:${value.plate.id}`;
    if (nextPlateKey !== focusPlateKey) {
      focusPlateKey = nextPlateKey;
      plateReveal = 0;
    }
    focus = value;
  }

  function setMode(next: SpatialRendererMode): void {
    mode = next;
  }

  function setPalette(next: ResolvedSpatialPalette): void {
    palette = next;
    // Drawn in the overlay, past the bloom: plain hologram light, no glow.
    lineMaterial.color.set(palette.hologram);
  }

  function plateLines(target: SpatialHudTarget, now: number): readonly SpatialTelemetryLine[] {
    if (target.kind === "primary") {
      const primary = facts.primaries.find((candidate) => candidate.id === target.id);
      return primary === undefined ? [] : primaryCalloutLines(primary, facts, now);
    }
    const satellite = facts.satellites.find((candidate) => candidate.id === target.id);
    return satellite === undefined ? [] : satelliteCalloutLines(satellite, facts);
  }

  function accentFor(target: SpatialHudTarget): string {
    const role = target.kind === "primary"
      ? facts.primaries.find((candidate) => candidate.id === target.id)?.role
      : facts.satellites.find((candidate) => candidate.id === target.id)?.role;
    return role === "user"
      ? palette.user
      : role === "assistant"
        ? palette.assistant
        : palette.hologram;
  }

  /** Returns true while a reticle or plate is still revealing; frames then continue. */
  function update(
    dt: number,
    camera: THREE.Camera,
    sources: SpatialHudPositionSources,
    now = Date.now(),
    viewportHeight = Number.POSITIVE_INFINITY,
    animate = true,
    viewport?: CalloutViewport,
  ): boolean {
    screenBounds = undefined;
    if (mode === "reader") {
      hide();
      return false;
    }
    camera.getWorldQuaternion(cameraQuaternion);
    camera.getWorldPosition(cameraPosition);
    right.set(1, 0, 0).applyQuaternion(cameraQuaternion);
    up.set(0, 1, 0).applyQuaternion(cameraQuaternion);
    // Without animation every reveal is complete on its first frame.
    const step = !animate ? 1 : dt > 0 ? Math.min(dt, MAX_STEP_SECONDS) / REVEAL_SECONDS : 0;
    let segment = 0;
    let lineOpacity = 0;
    let moving = false;

    const reticleId = focus.reticlePrimaryId;
    if (reticleId !== undefined && sources.primaryPosition(reticleId, cardPosition)) {
      reticleReveal = Math.min(1, reticleReveal + step);
      const footprint = sources.primaryFootprint(reticleId) ?? DEFAULT_FOOTPRINT;
      const spread = 1 + (1 - reticleReveal) * RETICLE_SPREAD;
      const halfWidth = (footprint.width * 0.5 + RETICLE_MARGIN) * spread;
      const halfHeight = (footprint.height * 0.5 + RETICLE_MARGIN) * spread;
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
      lineOpacity = reticleReveal;
      moving = reticleReveal < 1;
    } else {
      reticleReveal = 0;
    }

    const target = focus.plate;
    const facts = target === undefined ? [] : plateLines(target, now);
    const positioned = target !== undefined && facts.length > 0 && (
      target.kind === "primary"
        ? sources.primaryPosition(target.id, platePosition)
        : sources.satellitePosition(target.id, platePosition)
    );
    if (positioned) {
      plateReveal = Math.min(1, plateReveal + step);
      const footprint = (target.kind === "primary"
        ? sources.primaryFootprint(target.id)
        : sources.satelliteFootprint(target.id)) ?? DEFAULT_FOOTPRINT;
      let width = THREE.MathUtils.clamp(
        footprint.width * PLATE_WIDTH_RATIO,
        PLATE_MIN_WIDTH,
        PLATE_MAX_WIDTH,
      );
      const screen = viewport && projectCalloutAnchor(platePosition, camera, viewport);
      const widthPx = width * (screen?.scaleX ??
        pixelsPerUnit(camera, platePosition.distanceTo(cameraPosition), viewportHeight));
      plateDetail = plateDetailFor(widthPx, plateDetail);
      const content = plateDetail === "compact" ? facts.slice(0, COMPACT_LINES) : facts;
      refreshPlate(content, accentFor(target));
      const aspect = plateTexture?.aspect ?? telemetryAspect(content.length);
      const fitted = viewport && screen && fitCalloutColumn(viewport, {
        x: screen.x,
        offsetX: (footprint.width / 2 + RETICLE_MARGIN + 2 * LEADER_RUN) * screen.scaleX,
        y: screen.y - (footprint.height / 2 + RETICLE_MARGIN + LEADER_RISE) * screen.scaleY,
        above: true, width: widthPx, aspects: [aspect * screen.scaleX / screen.scaleY], gap: 0,
      });
      const side = fitted?.side ?? 1;
      if (fitted && screen) width = fitted.width / screen.scaleX;
      const height = width / aspect;
      corner.copy(platePosition)
        .addScaledVector(right, side * (footprint.width * 0.5 + RETICLE_MARGIN))
        .addScaledVector(up, footprint.height * 0.5 + RETICLE_MARGIN);
      elbow.copy(corner)
        .addScaledVector(right, side * LEADER_RUN)
        .addScaledVector(up, LEADER_RISE);
      plateAnchor.copy(elbow).addScaledVector(right, side * LEADER_RUN);
      if (fitted && screen) {
        const edge = side > 0 ? fitted.rect.left : fitted.rect.right;
        plateAnchor.copy(platePosition)
          .addScaledVector(right, (edge - screen.x) / screen.scaleX)
          .addScaledVector(up, (screen.y - fitted.rect.bottom) / screen.scaleY);
      }
      // The leader builds from the card's corner toward the plate as it comes in.
      const base = segment;
      tracePolyline(
        [corner, elbow, plateAnchor],
        THREE.MathUtils.smoothstep(plateReveal, 0, 1),
        (index, from, to) => setSegment(base + index, from, to),
        traced,
      );
      if (viewport === undefined || fitted) segment += LEADER_SEGMENTS;
      plate.position.copy(plateAnchor)
        .addScaledVector(right, side * width * 0.5)
        .addScaledVector(up, height * 0.5);
      plate.scale.set(width, height, 1);
      plate.quaternion.copy(cameraQuaternion);
      plateMaterial.opacity = plateReveal;
      plate.visible = plateTexture !== undefined && (viewport === undefined || fitted !== undefined);
      if (plate.visible) screenBounds = fitted?.rect;
      lineOpacity = Math.max(lineOpacity, plateReveal);
      moving = moving || plateReveal < 1;
    } else {
      plateReveal = 0;
      plate.visible = false;
    }

    linePositions.needsUpdate = true;
    lineGeometry.setDrawRange(0, segment * 2);
    lineMaterial.opacity = 0.95 * lineOpacity;
    lines.visible = segment > 0;
    return moving;
  }

  function refreshPlate(content: readonly SpatialTelemetryLine[], accent: string): void {
    const key = `${palette.key}\0${accent}\0${JSON.stringify(content)}`;
    if (key === plateKey) return;
    plateKey = key;
    plateTexture?.texture.dispose();
    plateTexture = createTelemetryTexture(content, palette, accent);
    plateMaterial.map = plateTexture?.texture ?? null;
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
    reticleReveal = 0;
    plateReveal = 0;
  }

  function dispose(): void {
    scene.remove(root);
    lineGeometry.dispose();
    lineMaterial.dispose();
    plateGeometry.dispose();
    plateMaterial.dispose();
    plateTexture?.texture.dispose();
    plateTexture = undefined;
  }

  return { sync, setFocus, setMode, setPalette, update, dispose, bounds: () => screenBounds };
}
