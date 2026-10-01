import * as THREE from "three";
import {
  DARK_SPATIAL_PALETTE,
  type ResolvedSpatialPalette,
} from "../../geometry/spatialPalette";
import { spatialHeadline, splitSpatialLead } from "../../../text/spatialText";
import type { SpatialRendererMode } from "../host/contracts";
import { additiveLineMaterial, depthFade, tracePolyline } from "../layers/sceneGeometry";
import {
  HUD_PLATE_LAYOUT,
  primaryCalloutLines,
  satelliteCalloutLines,
  shout,
  type SpatialHudFacts,
  type SpatialHudPositionSources,
  type SpatialHudTarget,
} from "./hudCallout";
import {
  createTelemetryTexture,
  pixelsPerUnit,
  plateDetailFor,
  telemetryAspect,
  type PlateDetail,
  type SpatialTelemetryLine,
  type SpatialTelemetryTexture,
} from "./telemetryTexture";

export const SPATIAL_RELATION_CALLOUT_NAME_PREFIX = "spatial-relation-callout:";
/** At most this many related branes get a plate; the rest keep their lit edge only. */
export const MAX_RELATION_CALLOUTS = 6;

/** A plate still at its brane is sized by that brane, as the HUD plate would be. */
const HOME_MIN_WIDTH = 0.9;
const HOME_MAX_WIDTH = 1.3;
const STACK_GAP = 0.06;
/** One plate's flight from its brane to its slot; the next plate leaves a beat later. */
const GLIDE_SECONDS = 0.32;
const STAGGER_SECONDS = 0.05;
const MAX_STEP_SECONDS = 0.05;
/** Corner to elbow, elbow to rail, and the rail itself. */
const RAIL_SEGMENTS = 3;
const LEADER_OPACITY = 0.9;
/** A tether shows the flight at full strength, then settles to a faint trace. */
const TETHER_TRACE_OPACITY = 0.3;
const TETHER_FADE_SECONDS = 0.4;
/** While one plate is hovered the others rest, so its tether reads alone. */
const PLATE_REST_OPACITY = 0.72;
const LEAD_CHARS = 30;
const KIND_CHARS = 10;
const SOURCE_CHARS = 10;
/** Up close a plate adds the brane's own telemetry, to this many lines. */
const MAX_PLATE_LINES = 5;
const DEFAULT_FOOTPRINT = { width: 2.2, height: 1 } as const;

export interface RelationCalloutEntry {
  /** The related brane the plate belongs to. */
  readonly target: SpatialHudTarget;
  /** For a related particle, the hovered message it anchors to; a pick carries it. */
  readonly anchorId?: string;
  readonly role: "user" | "assistant" | "neutral";
  readonly lines: readonly SpatialTelemetryLine[];
}

/** A plate under the pointer: which slot, and the brane it stands for. */
export interface RelationCalloutPick {
  readonly index: number;
  readonly target: SpatialHudTarget;
  readonly anchorId?: string;
}

/** The brane's own first phrase, short enough for one plate line. */
function leadOf(title: string, summary: string): string {
  return splitSpatialLead(spatialHeadline(title, summary).lead, LEAD_CHARS).lead;
}

/** A line with nothing to say is left out. */
function said(lines: readonly SpatialTelemetryLine[]): SpatialTelemetryLine[] {
  return lines.filter((line) => line.text !== "");
}

/**
 * The lines a plate shows up close: its own two, then the brane's telemetry
 * as the HUD plate would state it, without the identity line both carry.
 */
export function detailedCalloutLines(
  entry: RelationCalloutEntry,
  facts: SpatialHudFacts,
  now: number,
): readonly SpatialTelemetryLine[] {
  const telemetry = entry.target.kind === "primary"
    ? (() => {
      const primary = facts.primaries.find((candidate) => candidate.id === entry.target.id);
      return primary === undefined ? [] : primaryCalloutLines(primary, facts, now);
    })()
    : (() => {
      const satellite = facts.satellites.find((candidate) => candidate.id === entry.target.id);
      return satellite === undefined ? [] : satelliteCalloutLines(satellite, facts);
    })();
  return [...entry.lines, ...telemetry.slice(1)].slice(0, MAX_PLATE_LINES);
}

/**
 * The strongest relations of the hovered target, each as the plate it gets:
 * the score, then who the brane is (a message's ordinal and role, or a
 * particle's kind and source), then the brane's own lead line. Only the top
 * few by similarity, so a busy hub stays legible.
 */
export function relationCalloutEntries(
  target: SpatialHudTarget,
  facts: SpatialHudFacts,
  limit = MAX_RELATION_CALLOUTS,
): RelationCalloutEntry[] {
  const incident = facts.relations
    .filter((relation) =>
      target.kind === "satellite"
        ? relation.satelliteId === target.id
        : relation.anchorId === target.id
    )
    .sort((a, b) => b.similarity - a.similarity);
  const entries: RelationCalloutEntry[] = [];
  const seen = new Set<string>();
  for (const relation of incident) {
    if (entries.length >= limit) break;
    const score = relation.similarity.toFixed(2);
    if (target.kind === "satellite") {
      const index = facts.primaries.findIndex((primary) => primary.id === relation.anchorId);
      if (index < 0 || seen.has(relation.anchorId)) continue;
      seen.add(relation.anchorId);
      const primary = facts.primaries[index]!;
      const role = primary.role === "user" ? "YOU" : primary.role === "assistant" ? "ASSISTANT" : "MESSAGE";
      entries.push({
        target: { kind: "primary", id: primary.id },
        role: primary.role,
        lines: said([
          { tone: "accent", text: `${score} · ${String(index + 1).padStart(2, "0")} · ${role}` },
          { tone: "text", text: leadOf(primary.title, primary.summary) },
        ]),
      });
      continue;
    }
    const satellite = facts.satellites.find((candidate) => candidate.id === relation.satelliteId);
    if (satellite === undefined || seen.has(relation.satelliteId)) continue;
    seen.add(relation.satelliteId);
    const kind = shout(satellite.type.replace(/^related\s+/iu, ""), KIND_CHARS);
    const source = satellite.sourceTitle;
    entries.push({
      target: { kind: "satellite", id: satellite.id },
      anchorId: relation.anchorId,
      role: satellite.role ?? "neutral",
      lines: said([
        {
          tone: "accent",
          text: [score, kind, ...(source !== undefined && source !== "" ? [shout(source, SOURCE_CHARS)] : [])]
            .join(" · "),
        },
        { tone: "text", text: leadOf(satellite.title, satellite.summary) },
      ]),
    });
  }
  return entries;
}

interface CalloutSlot {
  readonly plate: THREE.Mesh<THREE.PlaneGeometry, THREE.MeshBasicMaterial>;
  key: string;
  texture: SpatialTelemetryTexture | undefined;
}

function positionOf(
  sources: SpatialHudPositionSources,
  target: SpatialHudTarget,
  out: THREE.Vector3,
): boolean {
  return target.kind === "primary"
    ? sources.primaryPosition(target.id, out)
    : sources.satellitePosition(target.id, out);
}

function footprintOf(
  sources: SpatialHudPositionSources,
  target: SpatialHudTarget,
): { readonly width: number; readonly height: number } {
  return (target.kind === "primary"
    ? sources.primaryFootprint(target.id)
    : sources.satelliteFootprint(target.id)) ?? DEFAULT_FOOTPRINT;
}

/**
 * Content plates for the branes a hovered target relates to, in the
 * overlay so they stay crisp. They stack on a rail below the HUD plate at
 * the hovered brane's own depth and width, strongest first, so they read
 * exactly when the HUD plate does. Each plate lifts off from its brane,
 * however deep, and glides to its slot, keeping a tether to the brane's
 * corner so the relation stays visible; once every plate has landed the
 * tethers settle to a faint trace, because the lit relation edges already
 * draw the same connections. Without animation the stack simply appears in
 * place. Each plate is a target: hovering one keeps the stack, rests the
 * others and brightens its tether, and a pick names the brane it stands
 * for. Hover only: a selection leaves the inspector to do this work.
 */
export function createSpatialRelationCallouts(overlay: THREE.Scene) {
  const root = new THREE.Group();
  root.name = "spatial-relation-callouts";
  function lineSegments(name: string, segments: number, perVertexStrength: boolean) {
    const geometry = new THREE.BufferGeometry();
    const positions = new THREE.Float32BufferAttribute(new Float32Array(segments * 2 * 3), 3);
    geometry.setAttribute("position", positions);
    const colors = new THREE.Float32BufferAttribute(new Float32Array(segments * 2 * 3).fill(1), 3);
    geometry.setAttribute("color", colors);
    geometry.setDrawRange(0, 0);
    const material = additiveLineMaterial(LEADER_OPACITY, false);
    material.vertexColors = perVertexStrength;
    const lines = new THREE.LineSegments(geometry, material);
    lines.name = `${SPATIAL_RELATION_CALLOUT_NAME_PREFIX}${name}`;
    lines.renderOrder = 58;
    lines.frustumCulled = false;
    lines.visible = false;
    root.add(lines);
    return { lines, positions, colors, material, geometry };
  }
  const rail = lineSegments("rail", RAIL_SEGMENTS, false);
  // Each tether has its own strength: full in flight or when its plate is
  // hovered, a trace once settled.
  const tethers = lineSegments("tethers", MAX_RELATION_CALLOUTS, true);
  const slots: CalloutSlot[] = [];
  for (let index = 0; index < MAX_RELATION_CALLOUTS; index += 1) {
    const material = new THREE.MeshBasicMaterial({
      color: 0xffffff,
      alphaTest: 0.04,
      depthTest: false,
      depthWrite: false,
      side: THREE.DoubleSide,
      transparent: true,
    });
    const plate = new THREE.Mesh(new THREE.PlaneGeometry(1, 1), material);
    plate.name = `${SPATIAL_RELATION_CALLOUT_NAME_PREFIX}${index}`;
    plate.renderOrder = 59;
    plate.frustumCulled = false;
    plate.visible = false;
    root.add(plate);
    slots.push({ plate, key: "", texture: undefined });
  }
  overlay.add(root);

  let palette = DARK_SPATIAL_PALETTE;
  let mode: SpatialRendererMode = "reader";
  let facts: SpatialHudFacts = { turns: [], primaries: [], satellites: [], relations: [], bodies: [] };
  let focus: SpatialHudTarget | undefined;
  let focusKey = "";
  let entries: RelationCalloutEntry[] = [];
  let entriesStale = true;
  /** The entry each visible slot shows, for picks. */
  const slotEntries: (RelationCalloutEntry | undefined)[] = [];
  /** How much light each visible tether keeps at its brane end, by depth. */
  const slotFade: number[] = [];
  let hovered: number | undefined;
  const cameraPosition = new THREE.Vector3();
  const raycaster = new THREE.Raycaster();
  /** Seconds since the focus changed; infinite once the stack is shown without animation. */
  let elapsed = 0;
  /** Far away the plates keep their two lines; up close they add telemetry. */
  let detail: PlateDetail = "full";
  const cameraQuaternion = new THREE.Quaternion();
  const right = new THREE.Vector3();
  const up = new THREE.Vector3();
  const focusPosition = new THREE.Vector3();
  const branePosition = new THREE.Vector3();
  const corner = new THREE.Vector3();
  const elbow = new THREE.Vector3();
  const railTop = new THREE.Vector3();
  const railBottom = new THREE.Vector3();
  const slotCenter = new THREE.Vector3();
  const home = new THREE.Vector3();
  const tether = new THREE.Vector3();
  const edge = new THREE.Vector3();
  const traced = new THREE.Vector3();

  function sync(next: SpatialHudFacts): void {
    facts = next;
    entriesStale = true;
  }

  /** The hovered target whose relations get plates; undefined hides them. */
  function setFocus(next: SpatialHudTarget | undefined): void {
    const key = next === undefined ? "" : `${next.kind}:${next.id}`;
    if (key !== focusKey) {
      focusKey = key;
      entriesStale = true;
      elapsed = 0;
      hovered = undefined;
    }
    focus = next;
  }

  /** The slot under the pointer, or none; its plate keeps full strength. */
  function setHovered(index: number | undefined): void {
    hovered = index;
  }

  /** True while at least one plate is on screen. */
  function visible(): boolean {
    return slots.some((slot) => slot.plate.visible);
  }

  /** The plate under a pointer in normalized device coordinates, if any. */
  function pick(ndc: THREE.Vector2, camera: THREE.Camera): RelationCalloutPick | undefined {
    const plates = slots.filter((slot) => slot.plate.visible).map((slot) => slot.plate);
    if (plates.length === 0) return undefined;
    root.updateMatrixWorld(true);
    raycaster.setFromCamera(ndc, camera);
    const hit = raycaster.intersectObjects(plates, false)[0];
    if (hit === undefined) return undefined;
    const index = slots.findIndex((slot) => slot.plate === hit.object);
    const entry = slotEntries[index];
    if (entry === undefined) return undefined;
    return { index, target: entry.target, anchorId: entry.anchorId };
  }

  function setMode(next: SpatialRendererMode): void {
    mode = next;
  }

  function setPalette(next: ResolvedSpatialPalette): void {
    palette = next;
    rail.material.color.set(palette.hologram);
    tethers.material.color.set(palette.hologram);
    for (const slot of slots) slot.key = "";
  }

  function accentFor(role: RelationCalloutEntry["role"]): string {
    return role === "user" ? palette.user : role === "assistant" ? palette.assistant : palette.hologram;
  }

  function setSegment(
    positions: THREE.Float32BufferAttribute,
    index: number,
    from: THREE.Vector3,
    to: THREE.Vector3,
  ): void {
    positions.setXYZ(index * 2, from.x, from.y, from.z);
    positions.setXYZ(index * 2 + 1, to.x, to.y, to.z);
  }

  function hide(): void {
    for (const slot of slots) slot.plate.visible = false;
    slotEntries.fill(undefined);
    for (const lines of [rail, tethers]) {
      lines.lines.visible = false;
      lines.geometry.setDrawRange(0, 0);
    }
    elapsed = 0;
  }

  /** Returns true while a plate is still in flight; frames then continue. */
  function update(
    dt: number,
    camera: THREE.Camera,
    animate: boolean,
    sources: SpatialHudPositionSources,
    viewportHeight = Number.POSITIVE_INFINITY,
    now = Date.now(),
  ): boolean {
    if (mode === "reader" || focus === undefined) {
      hide();
      return false;
    }
    if (entriesStale) {
      entries = relationCalloutEntries(focus, facts);
      entriesStale = false;
    }
    if (entries.length === 0 || !positionOf(sources, focus, focusPosition)) {
      hide();
      return false;
    }
    if (!animate) elapsed = Number.POSITIVE_INFINITY;
    else if (dt > 0) elapsed += Math.min(dt, MAX_STEP_SECONDS);
    camera.getWorldQuaternion(cameraQuaternion);
    camera.getWorldPosition(cameraPosition);
    right.set(1, 0, 0).applyQuaternion(cameraQuaternion);
    up.set(0, 1, 0).applyQuaternion(cameraQuaternion);
    const focusDepth = focusPosition.distanceTo(cameraPosition);

    // The rail leaves the hovered brane's lower-right corner the way the HUD
    // plate's leader leaves its upper-right one, so the two line up.
    const focusFootprint = footprintOf(sources, focus);
    const width = THREE.MathUtils.clamp(
      focusFootprint.width * HUD_PLATE_LAYOUT.widthRatio,
      HUD_PLATE_LAYOUT.minWidth,
      HUD_PLATE_LAYOUT.maxWidth,
    );
    detail = plateDetailFor(width * pixelsPerUnit(camera, focusDepth, viewportHeight), detail);
    corner.copy(focusPosition)
      .addScaledVector(right, focusFootprint.width * 0.5 + HUD_PLATE_LAYOUT.margin)
      .addScaledVector(up, -(focusFootprint.height * 0.5 + HUD_PLATE_LAYOUT.margin));
    elbow.copy(corner)
      .addScaledVector(right, HUD_PLATE_LAYOUT.run)
      .addScaledVector(up, -HUD_PLATE_LAYOUT.rise);
    railTop.copy(elbow).addScaledVector(right, HUD_PLATE_LAYOUT.run);

    let drop = 0;
    let shown = 0;
    let lastRank = 0;
    for (const [rank, entry] of entries.entries()) {
      if (!positionOf(sources, entry.target, branePosition)) continue;
      const slot = slots[shown]!;
      slotEntries[shown] = entry;
      slotFade[shown] = depthFade(branePosition.distanceTo(cameraPosition), focusDepth);
      const braneFootprint = footprintOf(sources, entry.target);
      const accent = accentFor(entry.role);
      const lines = detail === "full" ? detailedCalloutLines(entry, facts, now) : entry.lines;
      const key = `${palette.key}\0${accent}\0${JSON.stringify(lines)}`;
      if (key !== slot.key) {
        slot.key = key;
        slot.texture?.texture.dispose();
        slot.texture = createTelemetryTexture(lines, palette, accent);
        slot.plate.material.map = slot.texture?.texture ?? null;
        slot.plate.material.needsUpdate = true;
      }
      const aspect = slot.texture?.aspect ?? telemetryAspect(lines.length);
      const height = width / aspect;
      slotCenter.copy(railTop)
        .addScaledVector(right, STACK_GAP + width * 0.5)
        .addScaledVector(up, -(drop + height * 0.5));
      // Home: beside the brane itself, sized by it, however deep it sits.
      const homeWidth = THREE.MathUtils.clamp(
        braneFootprint.width * HUD_PLATE_LAYOUT.widthRatio,
        HOME_MIN_WIDTH,
        HOME_MAX_WIDTH,
      );
      const homeHeight = homeWidth / aspect;
      home.copy(branePosition)
        .addScaledVector(right, braneFootprint.width * 0.5 + HUD_PLATE_LAYOUT.margin + homeWidth * 0.5)
        .addScaledVector(up, braneFootprint.height * 0.5 + HUD_PLATE_LAYOUT.margin + homeHeight * 0.5);
      const flight = THREE.MathUtils.clamp((elapsed - rank * STAGGER_SECONDS) / GLIDE_SECONDS, 0, 1);
      const eased = THREE.MathUtils.smoothstep(flight, 0, 1);
      slot.plate.position.lerpVectors(home, slotCenter, eased);
      slot.plate.scale.set(
        THREE.MathUtils.lerp(homeWidth, width, eased),
        THREE.MathUtils.lerp(homeHeight, height, eased),
        1,
      );
      slot.plate.quaternion.copy(cameraQuaternion);
      slot.plate.material.opacity = flight *
        (hovered === undefined || hovered === shown ? 1 : PLATE_REST_OPACITY);
      slot.plate.visible = slot.texture !== undefined;
      // The tether leaves the plate's edge that faces the brane and ends at
      // the brane's upper-right corner, so it never crosses the brane.
      tether.copy(branePosition)
        .addScaledVector(right, braneFootprint.width * 0.5)
        .addScaledVector(up, braneFootprint.height * 0.5);
      const side = edge.copy(tether).sub(slot.plate.position).dot(right) < 0 ? -1 : 1;
      edge.copy(slot.plate.position).addScaledVector(right, side * slot.plate.scale.x * 0.5);
      // The tether grows out of the plate toward the brane as the plate flies.
      setSegment(tethers.positions, shown, edge, traced.lerpVectors(edge, tether, eased));
      lastRank = rank;
      drop += height + STACK_GAP;
      shown += 1;
    }
    for (let index = shown; index < slots.length; index += 1) {
      slots[index]!.plate.visible = false;
      slotEntries[index] = undefined;
    }
    if (shown === 0) {
      hide();
      return false;
    }
    railBottom.copy(railTop).addScaledVector(up, -(drop - STACK_GAP));
    // Lines rise with the first flight; once the last plate has landed the
    // tethers settle to a trace while the rail keeps its strength. The rail
    // builds itself from the brane's corner down the stack as it rises.
    const rise = THREE.MathUtils.clamp(elapsed / GLIDE_SECONDS, 0, 1);
    tracePolyline(
      [corner, elbow, railTop, railBottom],
      THREE.MathUtils.smoothstep(rise, 0, 1),
      (index, from, to) => setSegment(rail.positions, index, from, to),
      traced,
    );
    rail.positions.needsUpdate = true;
    rail.geometry.setDrawRange(0, RAIL_SEGMENTS * 2);
    tethers.positions.needsUpdate = true;
    tethers.geometry.setDrawRange(0, shown * 2);
    const landed = lastRank * STAGGER_SECONDS + GLIDE_SECONDS;
    const settle = THREE.MathUtils.clamp((elapsed - landed) / TETHER_FADE_SECONDS, 0, 1);
    rail.material.opacity = LEADER_OPACITY * rise;
    tethers.material.opacity = LEADER_OPACITY * rise;
    const trace = THREE.MathUtils.lerp(1, TETHER_TRACE_OPACITY, settle);
    for (let index = 0; index < shown; index += 1) {
      const strength = hovered === index ? 1 : trace;
      // The plate end keeps the strength; the brane end thins with depth.
      const deep = strength * slotFade[index]!;
      tethers.colors.setXYZ(index * 2, strength, strength, strength);
      tethers.colors.setXYZ(index * 2 + 1, deep, deep, deep);
    }
    tethers.colors.needsUpdate = true;
    rail.lines.visible = true;
    tethers.lines.visible = true;
    return settle < 1;
  }

  function dispose(): void {
    overlay.remove(root);
    for (const lines of [rail, tethers]) {
      lines.geometry.dispose();
      lines.material.dispose();
    }
    for (const slot of slots) {
      slot.plate.geometry.dispose();
      slot.plate.material.dispose();
      slot.texture?.texture.dispose();
      slot.texture = undefined;
    }
  }

  return { sync, setFocus, setHovered, pick, visible, setMode, setPalette, update, dispose };
}
