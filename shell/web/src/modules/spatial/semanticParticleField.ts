import * as THREE from "three";
import type {
  DomAnchorProvider,
  SpatialMessageAnchor,
  SpatialPrimarySeed,
} from "./domAnchorProvider";
import { stepCriticalScalar, stepCriticalVector } from "./spatialConversation";
import {
  DARK_SPATIAL_PALETTE,
  type ResolvedSpatialPalette,
} from "./spatialPalette";
import { compareOpaqueSpatialIds } from "./spatialIdentityOrder";

export type SemanticFieldMode = "reader" | "helix" | "sphere";

export interface SemanticSatelliteInput {
  readonly id: string;
  readonly type: string;
  readonly title: string;
  readonly summary: string;
  readonly role?: "user" | "assistant" | "neutral";
  readonly accent?: string;
  readonly sessionId?: string;
  /** Already-decoded, Shell-custodied image used only by this projection. */
  readonly thumbnail?: HTMLImageElement;
  /** Stable exact-content identity used to invalidate the disposable texture. */
  readonly thumbnailIdentity?: string;
}

export interface SemanticRelationInput {
  readonly anchorId: string;
  readonly satelliteId: string;
  readonly similarity: number;
  readonly rank?: number;
  /** Deterministic contract lane; similarity is comparable only within a lane. */
  readonly streamOrder?: number;
}

export type SemanticRelationFocusSource =
  | "hovered-primary"
  | "hovered-satellite"
  | "selected-primary"
  | "selected-satellite";

/**
 * One-hop graph focus derived only from supplied semantic relations.
 *
 * `primaryIds` is intentionally public so the owning renderer can apply the
 * same focus to conversation cards without reimplementing graph traversal.
 */
export interface SemanticRelationFocus {
  readonly active: boolean;
  readonly source?: SemanticRelationFocusSource;
  readonly primaryIds: ReadonlySet<string>;
  readonly satelliteIds: ReadonlySet<string>;
  readonly relationKeys: ReadonlySet<string>;
}

export interface SemanticFieldInteraction {
  readonly hoveredPrimaryId?: string;
  readonly selectedPrimaryId?: string;
  readonly hoveredSatelliteId?: string;
  readonly selectedSatelliteId?: string;
  /** Shell-derived source focus; never inferred from semantic scores. */
  readonly sourceFocusActive?: boolean;
  readonly emphasizedSatelliteIds?: ReadonlySet<string>;
}

export function semanticRelationKey(
  relation: Pick<SemanticRelationInput, "anchorId" | "satelliteId">,
): string {
  return `${relation.anchorId}\u0000${relation.satelliteId}`;
}

/**
 * Resolves the exact incident subgraph for the active interaction target.
 * Hover always wins over persisted selection. A satellite may be shared by
 * several primaries, so every supplied incident edge and endpoint is retained.
 * The resolver deliberately stops after one hop and never infers an edge.
 */
export function resolveSemanticRelationFocus(
  relations: readonly SemanticRelationInput[],
  interaction: SemanticFieldInteraction,
): SemanticRelationFocus {
  const target = interaction.hoveredSatelliteId !== undefined
    ? {
      kind: "satellite" as const,
      id: interaction.hoveredSatelliteId,
      source: "hovered-satellite" as const,
    }
    : interaction.hoveredPrimaryId !== undefined
      ? {
        kind: "primary" as const,
        id: interaction.hoveredPrimaryId,
        source: "hovered-primary" as const,
      }
      : interaction.selectedSatelliteId !== undefined
        ? {
          kind: "satellite" as const,
          id: interaction.selectedSatelliteId,
          source: "selected-satellite" as const,
        }
        : interaction.selectedPrimaryId !== undefined
          ? {
            kind: "primary" as const,
            id: interaction.selectedPrimaryId,
            source: "selected-primary" as const,
          }
          : undefined;

  const primaryIds = new Set<string>();
  const satelliteIds = new Set<string>();
  const relationKeys = new Set<string>();
  if (target === undefined) {
    return { active: false, primaryIds, satelliteIds, relationKeys };
  }

  for (const relation of relations) {
    const incident = target.kind === "satellite"
      ? relation.satelliteId === target.id
      : relation.anchorId === target.id;
    if (!incident) continue;
    primaryIds.add(relation.anchorId);
    satelliteIds.add(relation.satelliteId);
    relationKeys.add(semanticRelationKey(relation));
  }
  return {
    active: relationKeys.size > 0,
    source: target.source,
    primaryIds,
    satelliteIds,
    relationKeys,
  };
}

export interface SemanticFieldPick {
  readonly satelliteId: string;
  readonly anchorId: string;
}

export interface SemanticFieldProjectionStatus {
  /** Semantic labels that are currently represented by GPU card meshes. */
  readonly renderedSatelliteIds: readonly string[];
  /** Semantic labels withheld because a readable card texture could not be made. */
  readonly omittedSatelliteIds: readonly string[];
}

export interface SemanticScreenRect {
  readonly left: number;
  readonly top: number;
  readonly right: number;
  readonly bottom: number;
  readonly width: number;
  readonly height: number;
}

export interface ReaderArtifactLayout {
  readonly centerX: number;
  readonly centerY: number;
  readonly width: number;
  readonly height: number;
  readonly rect: SemanticScreenRect;
}

export type ReaderArtifactDepthBand = "near" | "middle" | "far";

export interface ReaderArtifactPresentation {
  readonly band: ReaderArtifactDepthBand;
  /** Signed offset from the primary message's camera depth, in world units. */
  readonly cameraDepthOffset: number;
  /** Screen-space scale after depth compensation. */
  readonly scale: number;
  /** Whole-card alpha. The nearest layer remains the legible cluster face. */
  readonly opacity: number;
  /** CSS fallback depth with the same near/middle/far ordering. */
  readonly cssDepthPx: number;
}

export interface ReaderArtifactClusterTransform {
  readonly x: number;
  readonly y: number;
  readonly rotationDegrees: number;
}

export interface ReaderSemanticRelationCandidate {
  readonly anchorId: string;
  readonly satelliteId: string;
  readonly similarity: number;
  readonly rank?: number;
  /** Deterministic provider-contract lane; scores compare only within one lane. */
  readonly streamOrder?: number;
}

interface SatelliteRecord {
  data: SemanticSatelliteInput;
  readonly mesh: THREE.Mesh<THREE.PlaneGeometry, THREE.MeshBasicMaterial>;
  readonly material: THREE.MeshBasicMaterial;
  texture?: THREE.CanvasTexture;
  readonly velocity: THREE.Vector3;
  readonly targetPosition: THREE.Vector3;
  readonly targetQuaternion: THREE.Quaternion;
  readonly scaleVelocity: THREE.Vector3;
  readonly targetScale: THREE.Vector3;
  opacity: number;
  opacityVelocity: number;
  targetOpacity: number;
  anchorId?: string;
}

const MAX_RENDERED_SATELLITES = 64;
const MAX_RENDERED_RELATIONS = 192;
export const MAX_READER_SEMANTIC_CARDS_PER_CLUSTER = 3;
export const MAX_READER_ARTIFACT_OVERLAP_RATIO = 0.24;
const PARTICLE_SPRING_FREQUENCY = 10;
const READER_ENTRY_PARTICLE_SPRING_FREQUENCY = 6.2;
const PARTICLE_ORIENTATION_FREQUENCY = 8;
const BASE_CARD_WIDTH_WORLD = 2.15;
const BASE_CARD_ASPECT = 2.55;
const READER_CARD_PREFERRED_WIDTH_PX = 196;
const READER_CARD_MIN_WIDTH_PX = 136;
const READER_CARD_WIDTH_STEP_PX = 12;
const READER_CARD_GAP_PX = 10;
const READER_VIEWPORT_MARGIN_PX = 8;
const ORIENTATION_EPSILON = 0.0008;
const FULL_SPATIAL_MIN_DEPTH = 1.35;
const FULL_SPATIAL_SCORE_DEPTH = 3.65;
const GOLDEN_ANGLE = Math.PI * (3 - Math.sqrt(5));
export interface ReaderSemanticAnchor {
  readonly side: -1 | 1;
  readonly screenY: number;
  readonly rect: SemanticScreenRect;
  readonly readerRect: SemanticScreenRect;
}

export interface ReaderArtifactLayoutRequest {
  readonly anchor: ReaderSemanticAnchor;
  readonly viewport: SemanticScreenRect;
  /** Hard exclusions: conversation, composer, controls and the source anchor. */
  readonly occupied: readonly SemanticScreenRect[];
  /** Other semantic cards may overlap in one restrained depth stack. */
  readonly artifacts?: readonly SemanticScreenRect[];
}

/**
 * Selects a bounded, deterministic reader neighborhood without changing the
 * richer set available after entering full spatial mode. The first pass gives
 * each message at most two cards before a global rank-ordered fill, preventing
 * one long turn from monopolizing both reader gutters.
 */
export function selectReaderSemanticRelations<
  T extends ReaderSemanticRelationCandidate,
>(
  relations: readonly T[],
  limit = Number.MAX_SAFE_INTEGER,
): readonly T[] {
  if (limit <= 0) return [];
  const sorted = rankReaderSemanticRelations(relations);
  const selected: T[] = [];
  const selectedIds = new Set<string>();
  const perAnchor = new Map<string, number>();
  for (const relation of sorted) {
    if ((perAnchor.get(relation.anchorId) ?? 0) >= 2) continue;
    selected.push(relation);
    selectedIds.add(relation.satelliteId);
    perAnchor.set(
      relation.anchorId,
      (perAnchor.get(relation.anchorId) ?? 0) + 1,
    );
    if (selected.length >= limit) return selected;
  }
  for (const relation of sorted) {
    if (selectedIds.has(relation.satelliteId)) continue;
    if (
      (perAnchor.get(relation.anchorId) ?? 0) >=
        MAX_READER_SEMANTIC_CARDS_PER_CLUSTER
    ) continue;
    selected.push(relation);
    perAnchor.set(
      relation.anchorId,
      (perAnchor.get(relation.anchorId) ?? 0) + 1,
    );
    if (selected.length >= limit) break;
  }
  return selected;
}

/**
 * Preserves the provider-owned rank order while removing duplicate semantic
 * targets. The dedicated reader wall uses the complete validated result pool;
 * its progressive disclosure must not inherit the ambient layout's visual cap
 * or per-message cluster restraint.
 */
export function rankReaderSemanticRelations<
  T extends ReaderSemanticRelationCandidate,
>(relations: readonly T[]): readonly T[] {
  const seenSatellites = new Set<string>();
  return [...relations]
    .sort(compareReaderRelations)
    .filter((relation) => {
      if (seenSatellites.has(relation.satelliteId)) return false;
      seenSatellites.add(relation.satelliteId);
      return true;
    });
}

/**
 * Converts a measured card height to deterministic CSS Grid row occupancy.
 * Including the row gap in both terms keeps adjacent measured cards flush
 * without overlap while allowing variable-height media cards.
 */
export function readerMasonryRowSpan(
  measuredHeightPx: number,
  rowHeightPx: number,
  rowGapPx: number,
): number {
  if (
    !Number.isFinite(measuredHeightPx) ||
    !Number.isFinite(rowHeightPx) ||
    !Number.isFinite(rowGapPx) ||
    rowHeightPx <= 0 ||
    rowGapPx < 0
  ) {
    return 1;
  }
  return Math.max(
    1,
    Math.ceil((Math.max(0, measuredHeightPx) + rowGapPx) /
      (rowHeightPx + rowGapPx)),
  );
}

/**
 * Converts provider-owned ordinal rank to a shared visual salience without
 * assuming that raw scores from different capability contracts share a
 * calibration. The square-root decay keeps the bounded tail discoverable.
 */
export function semanticRelationOrdinalSalience(
  rank: number | undefined,
  fallbackIndex = 0,
): number {
  const ordinal = typeof rank === "number" &&
      Number.isSafeInteger(rank) &&
      rank > 0
    ? rank
    : Math.max(1, Math.floor(fallbackIndex) + 1);
  return 1 / Math.sqrt(ordinal);
}

/**
 * Shared depth grammar for accelerated and DOM fallback reader projections.
 * Higher-ranked cards sit at the front and remain readable. Rear layers are
 * intentionally much quieter until the user expands the cluster.
 */
export function readerArtifactPresentation(
  index: number,
  total: number,
  similarity: number,
): ReaderArtifactPresentation {
  const safeTotal = Math.max(1, Math.floor(total));
  const safeIndex = clamp(Math.floor(index), 0, safeTotal - 1);
  const bandIndex = Math.min(2, safeIndex);
  void similarity;
  const bands = ["near", "middle", "far"] as const;
  const cameraDepthOffsets = [-0.18, 0.08, 0.34] as const;
  const scales = [1, 0.975, 0.95] as const;
  const opacities = [0.98, 0.38, 0.18] as const;
  // Keep the fallback's nearest layer on the measured layout plane and send
  // the remaining layers backward. Positive CSS depth would enlarge a card
  // beyond the safety rectangle reserved by the layout solver.
  const cssDepths = [0, -24, -48] as const;
  return {
    band: bands[bandIndex],
    cameraDepthOffset: cameraDepthOffsets[bandIndex],
    scale: scales[bandIndex],
    opacity: opacities[bandIndex],
    cssDepthPx: cssDepths[bandIndex],
  };
}

/** Deterministic stack/fan geometry; no ambient or randomized movement. */
export function readerArtifactClusterTransform(
  index: number,
  total: number,
  side: -1 | 1,
  expanded: boolean,
): ReaderArtifactClusterTransform {
  const safeTotal = Math.max(1, Math.floor(total));
  const safeIndex = clamp(Math.floor(index), 0, safeTotal - 1);
  if (safeIndex === 0) return { x: 0, y: 0, rotationDegrees: 0 };
  if (!expanded) {
    return {
      x: side * safeIndex * 4,
      y: safeIndex * 3,
      rotationDegrees: side * safeIndex,
    };
  }
  const rearCount = Math.max(1, safeTotal - 1);
  const rearIndex = safeIndex - 1;
  const angleDegrees = rearCount === 1
    ? 0
    : -28 + (56 * rearIndex) / (rearCount - 1);
  const angle = THREE.MathUtils.degToRad(angleDegrees);
  const radius = 84;
  return {
    x: side * Math.cos(angle) * radius,
    y: Math.sin(angle) * radius,
    rotationDegrees: side * angleDegrees * 0.16,
  };
}

/**
 * Returns the reader's primary content column as one full-height exclusion.
 *
 * Reader messages and the composer share a visual column even where no DOM
 * box currently occupies the space between them. Semantic cards belong in
 * the surrounding gutters, so treating only the individual boxes as occupied
 * lets a card appear to invade the conversation. Full spatial mode does not
 * use this exclusion.
 */
export function readerContentColumnExclusion(
  readerRect: SemanticScreenRect,
  contentRects: readonly SemanticScreenRect[],
): SemanticScreenRect | undefined {
  const reader = normalizeScreenRect(readerRect);
  if (reader.width <= 0 || reader.height <= 0) return undefined;

  const visibleContent = contentRects
    .map(normalizeScreenRect)
    .filter((rect) =>
      rect.width > 0 &&
      rect.height > 0 &&
      rect.right > reader.left &&
      rect.left < reader.right
    );
  if (visibleContent.length === 0) return undefined;

  const left = Math.max(
    reader.left,
    Math.min(...visibleContent.map((rect) => rect.left)),
  );
  const right = Math.min(
    reader.right,
    Math.max(...visibleContent.map((rect) => rect.right)),
  );
  if (right <= left) return undefined;

  return {
    left,
    top: reader.top,
    right,
    bottom: reader.bottom,
    width: right - left,
    height: reader.height,
  };
}

/**
 * Places one labeled reader artifact into measured free screen space. The
 * result is either wholly inside the reader/canvas intersection and disjoint
 * from every message, composer/action exclusion, and the source anchor, or it
 * is absent. Other semantic cards may overlap by a small, bounded amount to
 * reveal depth without obscuring the reader. There is deliberately no
 * anonymous-dot fallback.
 */
export function placeReaderSemanticArtifact(
  request: ReaderArtifactLayoutRequest,
): ReaderArtifactLayout | undefined {
  const readerBounds = normalizeScreenRect(request.anchor.readerRect);
  const viewport = normalizeScreenRect(request.viewport);
  const intersection = intersectScreenRects(readerBounds, viewport);
  if (intersection === undefined) return undefined;
  const safeBounds = insetScreenRect(intersection, READER_VIEWPORT_MARGIN_PX);
  if (
    safeBounds.width < READER_CARD_MIN_WIDTH_PX ||
    safeBounds.height < READER_CARD_MIN_WIDTH_PX / BASE_CARD_ASPECT
  ) {
    return undefined;
  }

  const occupied = [
    normalizeScreenRect(request.anchor.rect),
    ...request.occupied.map(normalizeScreenRect),
  ]
    .filter((rect) => rect.width > 0 && rect.height > 0)
    .map((rect) => expandScreenRect(rect, READER_CARD_GAP_PX));
  const artifacts = (request.artifacts ?? [])
    .map(normalizeScreenRect)
    .filter((rect) => rect.width > 0 && rect.height > 0);
  const maximumWidth = Math.min(
    READER_CARD_PREFERRED_WIDTH_PX,
    Math.floor(safeBounds.width),
  );
  const widths: number[] = [];
  for (
    let width = maximumWidth;
    width >= READER_CARD_MIN_WIDTH_PX;
    width -= READER_CARD_WIDTH_STEP_PX
  ) {
    widths.push(width);
  }
  if (
    widths.at(-1) !== READER_CARD_MIN_WIDTH_PX &&
    maximumWidth >= READER_CARD_MIN_WIDTH_PX
  ) {
    widths.push(READER_CARD_MIN_WIDTH_PX);
  }

  for (const width of widths) {
    const height = width / BASE_CARD_ASPECT;
    if (height > safeBounds.height) continue;
    const halfWidth = width * 0.5;
    const halfHeight = height * 0.5;
    const preferredX = request.anchor.side < 0
      ? request.anchor.rect.left - READER_CARD_GAP_PX - halfWidth
      : request.anchor.rect.right + READER_CARD_GAP_PX + halfWidth;
    const preferredY = clamp(
      request.anchor.screenY,
      safeBounds.top + halfHeight,
      safeBounds.bottom - halfHeight,
    );
    const xCenters = uniqueFiniteNumbers([
      preferredX,
      clamp(
        preferredX,
        safeBounds.left + halfWidth,
        safeBounds.right - halfWidth,
      ),
      safeBounds.left + halfWidth,
      safeBounds.right - halfWidth,
      safeBounds.left + safeBounds.width * 0.5,
      ...occupied.flatMap((rect) => [
        rect.left - halfWidth,
        rect.right + halfWidth,
      ]),
    ]);
    const yCenters = uniqueFiniteNumbers([
      preferredY,
      safeBounds.top + halfHeight,
      safeBounds.bottom - halfHeight,
      safeBounds.top + safeBounds.height * 0.5,
      ...occupied.flatMap((rect) => [
        rect.top - halfHeight,
        rect.bottom + halfHeight,
      ]),
      ...artifacts.flatMap((rect) => {
        const overlap = Math.min(rect.height, height) *
          MAX_READER_ARTIFACT_OVERLAP_RATIO;
        return [
          rect.top - halfHeight + overlap,
          rect.bottom + halfHeight - overlap,
        ];
      }),
    ]);
    const candidates = xCenters.flatMap((centerX) =>
      yCenters.map((centerY) => ({ centerX, centerY }))
    );
    candidates.sort((left, right) => {
      const leftDistance = squaredDistance(
        left.centerX,
        left.centerY,
        preferredX,
        preferredY,
      );
      const rightDistance = squaredDistance(
        right.centerX,
        right.centerY,
        preferredX,
        preferredY,
      );
      return leftDistance - rightDistance ||
        left.centerY - right.centerY ||
        left.centerX - right.centerX;
    });

    for (const candidate of candidates) {
      const rect = screenRectFromCenter(
        candidate.centerX,
        candidate.centerY,
        width,
        height,
      );
      if (!containsScreenRect(safeBounds, rect)) continue;
      if (occupied.some((other) => screenRectsIntersect(rect, other))) continue;
      const artifactOverlaps = artifacts.filter((other) =>
        screenRectsIntersect(rect, other)
      );
      if (artifactOverlaps.length > 1) continue;
      if (
        artifactOverlaps.some((other) =>
          screenRectOverlapRatio(rect, other) >
            MAX_READER_ARTIFACT_OVERLAP_RATIO + 1e-6
        )
      ) {
        continue;
      }
      return {
        ...candidate,
        width,
        height,
        rect,
      };
    }
  }
  return undefined;
}

/**
 * Sparse semantic neighborhood projection. Every card and every edge must be
 * justified by supplied projection data; this class never creates ambient
 * dots, random particles or decorative relations.
 */
export class SemanticParticleField {
  readonly #group = new THREE.Group();
  readonly #records = new Map<string, SatelliteRecord>();
  readonly #raycaster = new THREE.Raycaster();
  readonly #pointer = new THREE.Vector2();
  readonly #cardGeometry = new THREE.PlaneGeometry(
    BASE_CARD_WIDTH_WORLD,
    BASE_CARD_WIDTH_WORLD / BASE_CARD_ASPECT,
  );
  readonly #edgeGeometry = new THREE.BufferGeometry();
  readonly #edgeMaterial = new THREE.LineBasicMaterial({
    color: 0xffffff,
    // Relation wiring exists only as a transient hover highlight. Keeping it
    // above card depth prevents the selected connection appearing severed.
    depthTest: false,
    depthWrite: false,
    opacity: 0.58,
    transparent: true,
    vertexColors: true,
  });
  readonly #edges = new THREE.LineSegments(
    this.#edgeGeometry,
    this.#edgeMaterial,
  );
  #relations: readonly SemanticRelationInput[] = [];
  #anchors: ReadonlyMap<string, SpatialMessageAnchor> = new Map();
  #spatialLayout: ReadonlyMap<string, THREE.Vector3> = new Map();
  readonly #readerEntrySeedById = new Map<string, SpatialPrimarySeed>();
  #readerEntryTransition = false;
  #readerExclusions: readonly SemanticScreenRect[] = [];
  #anchorSignature = "";
  #interaction: SemanticFieldInteraction = {};
  #mode: SemanticFieldMode = "reader";
  #readerProjectionEnabled = true;
  #edgePositions = new Float32Array(0);
  #edgeColors = new Float32Array(0);
  #palette = DARK_SPATIAL_PALETTE;
  #dirty = true;

  constructor(
    readonly scene: THREE.Scene,
    readonly camera: THREE.PerspectiveCamera,
    readonly canvas: HTMLCanvasElement,
    readonly coordinates: DomAnchorProvider,
  ) {
    this.#group.name = "semantic-particle-field";
    this.#edges.name = "semantic-relation-edges";
    // Positions are rewritten for each hovered relation subset. Do not let a
    // cached bound from an earlier hover cull the next connection.
    this.#edges.frustumCulled = false;
    this.#group.add(this.#edges);
    this.scene.add(this.#group);
  }

  sync(
    satellites: readonly SemanticSatelliteInput[],
    relations: readonly SemanticRelationInput[],
  ): SemanticFieldProjectionStatus {
    const satellitesById = new Map<string, SemanticSatelliteInput>();
    for (const satellite of satellites) {
      if (!satellitesById.has(satellite.id)) satellitesById.set(satellite.id, satellite);
    }
    const relationKeys = new Set<string>();
    const validRelations = relations
      .filter((relation) => satellitesById.has(relation.satelliteId))
      .map((relation) => ({
        ...relation,
        rank: Number.isSafeInteger(relation.rank) && (relation.rank ?? 0) > 0
          ? relation.rank
          : undefined,
        streamOrder:
          Number.isSafeInteger(relation.streamOrder) &&
            (relation.streamOrder ?? -1) >= 0
            ? relation.streamOrder
            : 0,
        similarity: THREE.MathUtils.clamp(relation.similarity, 0, 1),
      }))
      .sort(compareReaderRelations)
      .filter((relation) => {
        const key = semanticRelationKey(relation);
        if (relationKeys.has(key)) return false;
        relationKeys.add(key);
        return true;
      })
      .slice(0, MAX_RENDERED_RELATIONS);
    const connectedIds = new Set<string>();
    for (const relation of validRelations) {
      if (
        connectedIds.size >= MAX_RENDERED_SATELLITES &&
        !connectedIds.has(relation.satelliteId)
      ) {
        continue;
      }
      connectedIds.add(relation.satelliteId);
    }

    for (const [id, record] of this.#records) {
      if (connectedIds.has(id)) continue;
      this.#disposeRecord(record);
      this.#records.delete(id);
    }

    const renderableIds = new Set<string>();
    for (const id of connectedIds) {
      const data = satellitesById.get(id);
      if (data === undefined) continue;
      const existing = this.#records.get(id);
      if (existing !== undefined) {
        if (!sameTextureData(existing.data, data)) {
          const texture = createCardTexture(data, this.#palette);
          if (texture === undefined) {
            this.#disposeRecord(existing);
            this.#records.delete(id);
            continue;
          }
          existing.texture?.dispose();
          existing.texture = texture;
          existing.material.map = texture;
          existing.material.needsUpdate = true;
        }
        existing.data = data;
        renderableIds.add(id);
        continue;
      }

      const texture = createCardTexture(data, this.#palette);
      if (texture === undefined) continue;
      const material = new THREE.MeshBasicMaterial({
        alphaTest: 0.04,
        color: 0xffffff,
        depthTest: true,
        depthWrite: true,
        map: texture,
        opacity: 0,
        side: THREE.DoubleSide,
        transparent: true,
      });
      const mesh = new THREE.Mesh(this.#cardGeometry, material);
      mesh.name = `semantic-satellite:${data.id}`;
      mesh.userData.satelliteId = data.id;
      mesh.visible = false;
      mesh.scale.setScalar(0.01);
      this.#group.add(mesh);
      this.#records.set(id, {
        data,
        mesh,
        material,
        texture,
        velocity: new THREE.Vector3(),
        targetPosition: new THREE.Vector3(),
        targetQuaternion: new THREE.Quaternion(),
        scaleVelocity: new THREE.Vector3(),
        targetScale: new THREE.Vector3(),
        opacity: 0,
        opacityVelocity: 0,
        targetOpacity: 0,
      });
      renderableIds.add(id);
    }

    const omittedSatelliteIds = [...connectedIds].filter(
      (id) => !renderableIds.has(id),
    );
    if (omittedSatelliteIds.length > 0) {
      // A mixed GPU/DOM semantic layer would have two independent placement
      // passes and could make a successful GPU label collide with a DOM
      // fallback label. Fail the semantic layer over as one unit instead: the
      // Shell receives every connected id and presents the exact labels in its
      // measured, pointer-transparent DOM reader fallback.
      for (const record of this.#records.values()) this.#disposeRecord(record);
      this.#records.clear();
      renderableIds.clear();
    }

    this.#relations = validRelations.filter((relation) =>
      renderableIds.has(relation.satelliteId)
    );
    this.#allocateEdges(this.#relations.length);
    this.#resolveTargets();
    this.#dirty = true;
    return {
      renderedSatelliteIds: [...renderableIds],
      omittedSatelliteIds: omittedSatelliteIds.length > 0
        ? [...connectedIds]
        : [],
    };
  }

  setMode(mode: SemanticFieldMode): void {
    if (this.#mode === mode) return;
    const enteringSpatial = this.#mode === "reader" && mode !== "reader";
    this.#mode = mode;
    this.#resolveTargets();
    if (enteringSpatial) {
      this.#readerEntryTransition = true;
      this.#applyReaderEntrySeeds();
    } else if (mode === "reader") {
      this.#readerEntryTransition = false;
      this.#readerEntrySeedById.clear();
    }
    this.#dirty = true;
  }

  /**
   * Captures disposable DOM geometry for the next reader-to-spatial morph.
   * Exact ids are the only bridge between the DOM grid and GPU projection.
   */
  setReaderEntrySeeds(seeds: readonly SpatialPrimarySeed[]): void {
    this.#readerEntrySeedById.clear();
    for (const seed of seeds) this.#readerEntrySeedById.set(seed.id, seed);
  }

  /**
   * Supplies canonical world-space positions for full-spatial satellites.
   * Values are cloned so a layout producer can safely reuse its vectors after
   * handing the projection to this field. An empty map restores the bounded
   * anchor-relative fallback placement.
   */
  setSpatialLayout(layout: ReadonlyMap<string, THREE.Vector3>): void {
    this.#spatialLayout = new Map(
      [...layout].map(
        ([satelliteId, position]): [string, THREE.Vector3] => [
          satelliteId,
          position.clone(),
        ],
      ),
    );
    this.#resolveTargets();
    this.#dirty = true;
  }

  setReaderProjectionEnabled(enabled: boolean): void {
    if (this.#readerProjectionEnabled === enabled) return;
    this.#readerProjectionEnabled = enabled;
    this.#resolveTargets();
    this.#dirty = true;
  }

  setPalette(palette: ResolvedSpatialPalette): void {
    if (this.#palette.key === palette.key) return;
    this.#palette = palette;
    for (const record of this.#records.values()) {
      const texture = createCardTexture(record.data, palette);
      if (texture === undefined) continue;
      record.texture?.dispose();
      record.texture = texture;
      record.material.map = texture;
      // Canvas textures contain their final semantic colors. Any material
      // tint would multiply those colors and make light palettes unreadable.
      record.material.color.set(0xffffff);
      record.material.needsUpdate = true;
    }
    this.#resolveTargets();
    this.#dirty = true;
  }

  setAnchors(
    anchors: ReadonlyMap<string, SpatialMessageAnchor>,
    readerExclusions: readonly SemanticScreenRect[] = [],
  ): void {
    const normalizedExclusions = readerExclusions
      .map(normalizeScreenRect)
      .filter((rect) => rect.width > 0 && rect.height > 0);
    const signature = `${anchorSignature(anchors)}|${screenRectsSignature(normalizedExclusions)}`;
    if (signature === this.#anchorSignature) return;
    this.#anchorSignature = signature;
    this.#anchors = anchors;
    this.#readerExclusions = normalizedExclusions;
    this.#resolveTargets();
    this.#dirty = true;
  }

  setInteraction(interaction: SemanticFieldInteraction): void {
    this.#interaction = interaction;
    this.#resolveTargets();
    this.#dirty = true;
  }

  update(dt: number, immediate = false): boolean {
    // Reader artifacts occupy screen-space safe slots. Teleporting between
    // those slots prevents a spring transition from crossing DOM content.
    // Full spatial mode retains its real-depth motion and camera navigation.
    const settleImmediately = immediate || this.#mode === "reader";
    const springFrequency = this.#readerEntryTransition
      ? READER_ENTRY_PARTICLE_SPRING_FREQUENCY
      : PARTICLE_SPRING_FREQUENCY;
    let moving = false;
    for (const record of this.#records.values()) {
      moving = stepCriticalVector(
        record.mesh.position,
        record.velocity,
        record.targetPosition,
        springFrequency,
        dt,
        settleImmediately,
      ) || moving;
      moving = stepCriticalVector(
        record.mesh.scale,
        record.scaleVelocity,
        record.targetScale,
        springFrequency,
        dt,
        settleImmediately,
      ) || moving;
      const opacity = stepCriticalScalar(
        record.opacity,
        record.opacityVelocity,
        record.targetOpacity,
        springFrequency,
        dt,
        settleImmediately,
        0.002,
      );
      record.opacity = opacity.value;
      record.opacityVelocity = opacity.velocity;
      record.material.opacity = THREE.MathUtils.clamp(record.opacity, 0, 1);
      record.mesh.visible = record.material.opacity > 0.005;
      moving = opacity.moving || moving;
      if (this.#mode !== "reader") {
        // Full-spatial cards are billboards: orbiting the live camera must not
        // leave their text planes facing a stale, fixed gallery viewpoint.
        this.camera.getWorldQuaternion(record.targetQuaternion);
      }
      moving = stepDampedQuaternion(
        record.mesh.quaternion,
        record.targetQuaternion,
        PARTICLE_ORIENTATION_FREQUENCY,
        dt,
        settleImmediately,
      ) || moving;
    }
    this.#updateEdges();
    const wasDirty = this.#dirty;
    this.#dirty = false;
    if (
      this.#readerEntryTransition &&
      (immediate || (!moving && !wasDirty))
    ) {
      this.#readerEntryTransition = false;
    }
    return moving || wasDirty;
  }

  pick(
    clientX: number,
    clientY: number,
    occluders: readonly THREE.Object3D[] = [],
  ): SemanticFieldPick | undefined {
    if (this.#mode === "reader") return undefined;
    const rect = this.canvas.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return undefined;
    this.#pointer.set(
      ((clientX - rect.left) / rect.width) * 2 - 1,
      -((clientY - rect.top) / rect.height) * 2 + 1,
    );
    this.camera.updateMatrixWorld();
    this.#raycaster.setFromCamera(this.#pointer, this.camera);
    const meshes = [...this.#records.values()]
      .filter((record) => record.mesh.visible)
      .map((record) => record.mesh);
    const hit = this.#raycaster.intersectObjects(meshes, false)[0];
    if (hit === undefined) return undefined;
    const occluder = this.#raycaster.intersectObjects([...occluders], false)[0];
    if (occluder !== undefined && occluder.distance <= hit.distance + 1e-5) {
      return undefined;
    }
    const satelliteId = hit?.object.userData.satelliteId;
    if (typeof satelliteId !== "string") return undefined;
    const record = this.#records.get(satelliteId);
    if (record?.anchorId === undefined) return undefined;
    return { satelliteId, anchorId: record.anchorId };
  }

  focusPosition(satelliteId: string): THREE.Vector3 | undefined {
    return this.#records.get(satelliteId)?.targetPosition.clone();
  }

  /** Copies the current spring position without exposing renderer-owned state. */
  copyLivePosition(satelliteId: string, target: THREE.Vector3): boolean {
    const record = this.#records.get(satelliteId);
    if (record === undefined) return false;
    target.copy(record.mesh.position);
    return true;
  }

  hasSatellite(satelliteId: string): boolean {
    return this.#records.has(satelliteId);
  }

  dispose(): void {
    for (const record of this.#records.values()) this.#disposeRecord(record);
    this.#records.clear();
    this.#cardGeometry.dispose();
    this.#edgeGeometry.dispose();
    this.#edgeMaterial.dispose();
    this.#group.removeFromParent();
  }

  #resolveTargets(): void {
    const relationFocus = resolveSemanticRelationFocus(
      this.#relations,
      this.#interaction,
    );
    const bestRelationBySatellite = new Map<string, SemanticRelationInput>();
    for (const relation of this.#relations) {
      const hasAnchor = this.#anchors.has(relation.anchorId);
      const hasFullSpatialTarget = this.#mode !== "reader" &&
        this.#spatialLayout.has(relation.satelliteId);
      if (!hasAnchor && !hasFullSpatialTarget) continue;
      if (!bestRelationBySatellite.has(relation.satelliteId)) {
        bestRelationBySatellite.set(relation.satelliteId, relation);
      }
    }
    const satellitesByAnchor = new Map<string, string[]>();
    for (const [satelliteId, relation] of bestRelationBySatellite) {
      const current = satellitesByAnchor.get(relation.anchorId) ?? [];
      current.push(satelliteId);
      satellitesByAnchor.set(relation.anchorId, current);
    }
    for (const ids of satellitesByAnchor.values()) {
      ids.sort((leftId, rightId) => {
        const left = bestRelationBySatellite.get(leftId);
        const right = bestRelationBySatellite.get(rightId);
        const leftStream = left?.streamOrder ?? 0;
        const rightStream = right?.streamOrder ?? 0;
        return (left?.rank ?? Number.MAX_SAFE_INTEGER) -
            (right?.rank ?? Number.MAX_SAFE_INTEGER) ||
          leftStream - rightStream ||
          (leftStream === rightStream
            ? (right?.similarity ?? 0) - (left?.similarity ?? 0)
            : 0) ||
          compareOpaqueSpatialIds(leftId, rightId);
      });
    }

    const visibleReaderRelations = [...bestRelationBySatellite.values()].filter(
      (relation) => this.#anchors.get(relation.anchorId)?.visible === true,
    );
    const readerCandidatePool = selectReaderSemanticRelations(
      visibleReaderRelations,
      visibleReaderRelations.length,
    );
    const cameraForward = new THREE.Vector3();
    this.camera.getWorldDirection(cameraForward).normalize();

    const readerCanvasRect = this.canvas.getBoundingClientRect();
    const readerViewport = normalizeScreenRect(readerCanvasRect);
    const readerOccupied: SemanticScreenRect[] = [
      ...[...this.#anchors.values()]
        .filter((anchor) => anchor.visible)
        .map((anchor) => normalizeScreenRect(anchor.rect)),
      ...this.#readerExclusions,
    ];
    const readerPlaced: SemanticScreenRect[] = [];
    const readerPlacementBySatellite = new Map<
      string,
      {
        readonly layout: ReaderArtifactLayout;
        readonly presentation: ReaderArtifactPresentation;
      }
    >();
    if (this.#mode === "reader") {
      const successfulPlacements: Array<{
        readonly relation: SemanticRelationInput;
        readonly layout: ReaderArtifactLayout;
      }> = [];
      for (const relation of readerCandidatePool) {
        const anchor = this.#anchors.get(relation.anchorId);
        if (anchor?.visible !== true) continue;
        const layout = placeReaderSemanticArtifact({
          anchor,
          viewport: readerViewport,
          occupied: readerOccupied,
          artifacts: readerPlaced,
        });
        if (layout === undefined) continue;
        readerPlaced.push(layout.rect);
        successfulPlacements.push({ relation, layout });
      }
      for (const [index, placement] of successfulPlacements.entries()) {
        readerPlacementBySatellite.set(placement.relation.satelliteId, {
          layout: placement.layout,
          presentation: readerArtifactPresentation(
            index,
            successfulPlacements.length,
            semanticRelationOrdinalSalience(
              placement.relation.rank,
              index,
            ),
          ),
        });
      }
    }

    for (const [satelliteId, record] of this.#records) {
      const relation = bestRelationBySatellite.get(satelliteId);
      const anchor = relation === undefined
        ? undefined
        : this.#anchors.get(relation.anchorId);
      const spatialTarget = this.#mode === "reader"
        ? undefined
        : this.#spatialLayout.get(satelliteId);
      record.anchorId = relation?.anchorId;
      if (
        relation === undefined ||
        (anchor === undefined && spatialTarget === undefined)
      ) {
        record.targetOpacity = 0;
        record.targetScale.setScalar(0.01);
        continue;
      }

      if (this.#mode === "reader" && !this.#readerProjectionEnabled) {
        record.targetOpacity = 0;
        record.targetScale.setScalar(0.01);
        continue;
      }

      const cluster = satellitesByAnchor.get(relation.anchorId) ?? [satelliteId];
      const index = Math.max(0, cluster.indexOf(satelliteId));
      const visualSalience = semanticRelationOrdinalSalience(
        relation.rank,
        index,
      );
      let readerScale: number | undefined;
      let readerOpacity: number | undefined;
      if (this.#mode === "reader") {
        if (anchor === undefined) {
          record.targetOpacity = 0;
          record.targetScale.setScalar(0.01);
          continue;
        }
        const readerPlacement = readerPlacementBySatellite.get(satelliteId);
        if (readerPlacement === undefined) {
          record.targetOpacity = 0;
          record.targetScale.setScalar(0.01);
          continue;
        }
        const { layout, presentation } = readerPlacement;
        const anchorCameraDepth = anchor.world
          .clone()
          .sub(this.camera.position)
          .dot(cameraForward);
        const targetCameraDepth = Math.max(
          this.camera.near + 0.1,
          anchorCameraDepth + presentation.cameraDepthOffset,
        );
        record.targetPosition.copy(
          this.coordinates.screenToWorldAtCameraDepth(
            layout.centerX,
            layout.centerY,
            targetCameraDepth,
            readerCanvasRect,
          ),
        );
        readerScale = layout.width *
          this.coordinates.worldPerPixelAtCameraDepth(targetCameraDepth) /
          BASE_CARD_WIDTH_WORLD * presentation.scale;
        readerOpacity = presentation.opacity;
        // Camera-parallel orientation and depth-compensated scale preserve the
        // solver's nominal safety envelope while still exposing real Z layers.
        record.targetQuaternion.copy(this.camera.quaternion);
        record.material.depthWrite = false;
        record.mesh.renderOrder = 13;
      } else {
        const target = spatialTarget ??
          (anchor === undefined
            ? undefined
            : fullSpatialSatelliteTarget(
                anchor,
                satelliteId,
                index,
                visualSalience,
              ));
        if (target === undefined) {
          record.targetOpacity = 0;
          record.targetScale.setScalar(0.01);
          continue;
        }
        record.targetPosition.copy(target);
        this.camera.getWorldQuaternion(record.targetQuaternion);
        record.material.depthWrite = true;
        record.mesh.renderOrder = 0;
      }

      const selected = satelliteId === this.#interaction.selectedSatelliteId;
      const hovered = satelliteId === this.#interaction.hoveredSatelliteId ||
        (this.#interaction.hoveredPrimaryId !== undefined &&
          relationFocus.satelliteIds.has(satelliteId));
      const focusActive = this.#interaction.sourceFocusActive === true ||
        relationFocus.active;
      const incident = this.#interaction.sourceFocusActive === true
        ? this.#interaction.emphasizedSatelliteIds?.has(satelliteId) === true
        : !relationFocus.active || relationFocus.satelliteIds.has(satelliteId);
      const muted = focusActive && !incident;
      record.targetScale.setScalar(
        this.#mode === "reader"
          ? readerScale ?? 0.01
          : (0.78 + visualSalience * 0.24) *
            (selected ? 1.18 : hovered ? 1.14 : muted ? 0.82 : 1),
      );
      record.targetOpacity = this.#mode === "reader"
        ? readerOpacity ?? 0
        : hovered || selected
          ? 1
          : muted
            ? 0.1
            : focusActive
              ? 0.82 + visualSalience * 0.16
              : anchor?.overscanOnly === true
                ? 0.26
                : 0.62 + visualSalience * 0.34;
      // Selection is communicated through scale and opacity. Keep the
      // material neutral so it never tints the theme-resolved card texture.
      record.material.color.set(0xffffff);
    }
  }

  #applyReaderEntrySeeds(): void {
    const worldPerPixel = this.coordinates.worldPerPixelAtZ(
      this.coordinates.worldZ,
    );
    for (const [satelliteId, record] of this.#records) {
      const seed = this.#readerEntrySeedById.get(satelliteId);
      const hasVisibleSource = seed?.visible === true &&
        seed.rect.width > 0 && seed.rect.height > 0;
      if (hasVisibleSource && seed !== undefined) {
        record.mesh.position.copy(
          this.coordinates.screenToWorldAtZ(
            seed.rect.left + seed.rect.width * 0.5,
            seed.rect.top + seed.rect.height * 0.5,
            this.coordinates.worldZ,
          ),
        );
        const scaleX = Math.max(
          0.01,
          seed.rect.width * worldPerPixel / BASE_CARD_WIDTH_WORLD,
        );
        const scaleY = Math.max(
          0.01,
          seed.rect.height * worldPerPixel /
            (BASE_CARD_WIDTH_WORLD / BASE_CARD_ASPECT),
        );
        record.mesh.scale.set(
          scaleX,
          scaleY,
          Math.sqrt(scaleX * scaleY),
        );
        record.opacity = 1;
      } else {
        // A spatial object without a visible 2D counterpart must not fly in
        // from an invented origin. It starts at its true target and fades in.
        record.mesh.position.copy(record.targetPosition);
        record.mesh.scale.copy(record.targetScale);
        record.opacity = 0;
      }
      record.velocity.set(0, 0, 0);
      record.scaleVelocity.set(0, 0, 0);
      record.opacityVelocity = 0;
      record.mesh.quaternion.copy(record.targetQuaternion);
      record.material.opacity = record.opacity;
      record.mesh.visible = record.opacity > 0.005;
    }
    this.#readerEntrySeedById.clear();
  }

  #allocateEdges(edgeCount: number): void {
    this.#edgePositions = new Float32Array(edgeCount * 6);
    this.#edgeColors = new Float32Array(edgeCount * 6);
    this.#edgeGeometry.setAttribute(
      "position",
      new THREE.BufferAttribute(this.#edgePositions, 3),
    );
    this.#edgeGeometry.setAttribute(
      "color",
      new THREE.BufferAttribute(this.#edgeColors, 3),
    );
    this.#edgeGeometry.setDrawRange(0, 0);
  }

  #updateEdges(): void {
    if (this.#mode === "reader") {
      this.#edgeGeometry.setDrawRange(0, 0);
      this.#edges.visible = false;
      return;
    }
    const relationFocus = resolveSemanticRelationFocus(
      this.#relations,
      this.#interaction,
    );
    const hoverFocus = relationFocus.source === "hovered-primary" ||
      relationFocus.source === "hovered-satellite";
    if (this.#interaction.sourceFocusActive === true || !hoverFocus) {
      this.#edgeGeometry.setDrawRange(0, 0);
      this.#edges.visible = false;
      return;
    }
    let edgeIndex = 0;
    for (const relation of this.#relations) {
      if (!relationFocus.relationKeys.has(semanticRelationKey(relation))) {
        continue;
      }
      const anchor = this.#anchors.get(relation.anchorId);
      const record = this.#records.get(relation.satelliteId);
      if (anchor === undefined || record === undefined || !record.mesh.visible) continue;
      const offset = edgeIndex * 6;
      this.#edgePositions.set(
        [
          anchor.world.x,
          anchor.world.y,
          anchor.world.z,
          record.mesh.position.x,
          record.mesh.position.y,
          record.mesh.position.z,
        ],
        offset,
      );
      const color = colorFromCss(this.#palette.emphasis);
      const strength = 1;
      this.#edgeColors.set(
        [
          color.r * strength,
          color.g * strength,
          color.b * strength,
          color.r * strength,
          color.g * strength,
          color.b * strength,
        ],
        offset,
      );
      edgeIndex += 1;
    }
    const positions = this.#edgeGeometry.getAttribute("position");
    const colors = this.#edgeGeometry.getAttribute("color");
    positions.needsUpdate = true;
    colors.needsUpdate = true;
    this.#edgeGeometry.setDrawRange(0, edgeIndex * 2);
    this.#edges.visible = edgeIndex > 0;
  }

  #disposeRecord(record: SatelliteRecord): void {
    record.mesh.removeFromParent();
    record.texture?.dispose();
    record.material.dispose();
  }
}

function createCardTexture(
  data: SemanticSatelliteInput,
  palette: ResolvedSpatialPalette,
): THREE.CanvasTexture | undefined {
  const canvas = document.createElement("canvas");
  canvas.width = 640;
  canvas.height = 250;
  let context: CanvasRenderingContext2D | null = null;
  try {
    context = canvas.getContext("2d");
  } catch {
    return undefined;
  }
  if (context === null) return undefined;

  context.clearRect(0, 0, canvas.width, canvas.height);
  roundedRect(context, 4, 4, 632, 242, 28);
  context.fillStyle = palette.surface;
  context.fill();
  const semanticColor = semanticCssColor(data, palette);
  context.strokeStyle = semanticColor;
  context.lineWidth = 4;
  context.stroke();

  const hasThumbnail = drawCardThumbnail(
    context,
    data.thumbnail,
    semanticColor,
  );
  const textWidth = hasThumbnail ? 350 : 568;
  context.fillStyle = semanticColor;
  context.font = "700 25px system-ui, sans-serif";
  context.fillText(
    truncate(data.type.toUpperCase(), hasThumbnail ? 22 : 36),
    34,
    52,
    textWidth,
  );
  context.fillStyle = palette.text;
  context.font = "700 36px system-ui, sans-serif";
  context.fillText(
    truncate(data.title, hasThumbnail ? 20 : 34),
    34,
    111,
    textWidth,
  );
  context.fillStyle = palette.muted;
  context.font = "25px system-ui, sans-serif";
  drawWrappedText(
    context,
    truncate(data.summary, hasThumbnail ? 68 : 112),
    34,
    158,
    textWidth,
    34,
    2,
  );

  const texture = new THREE.CanvasTexture(canvas);
  texture.colorSpace = THREE.SRGBColorSpace;
  texture.needsUpdate = true;
  return texture;
}

function drawCardThumbnail(
  context: CanvasRenderingContext2D,
  thumbnail: HTMLImageElement | undefined,
  borderColor: string,
): boolean {
  const sourceWidth = thumbnail?.naturalWidth ?? 0;
  const sourceHeight = thumbnail?.naturalHeight ?? 0;
  if (
    thumbnail === undefined ||
    !Number.isFinite(sourceWidth) ||
    !Number.isFinite(sourceHeight) ||
    sourceWidth <= 0 ||
    sourceHeight <= 0
  ) {
    return false;
  }

  const x = 420;
  const y = 28;
  const width = 184;
  const height = 194;
  const scale = Math.min(width / sourceWidth, height / sourceHeight);
  const drawWidth = sourceWidth * scale;
  const drawHeight = sourceHeight * scale;
  const drawX = x + (width - drawWidth) * 0.5;
  const drawY = y + (height - drawHeight) * 0.5;

  try {
    context.save();
    roundedRect(context, x, y, width, height, 18);
    context.clip();
    context.drawImage(
      thumbnail,
      0,
      0,
      sourceWidth,
      sourceHeight,
      drawX,
      drawY,
      drawWidth,
      drawHeight,
    );
    context.restore();
  } catch {
    // A broken or not-yet-decoded image must not suppress the readable card.
    try {
      context.restore();
    } catch {
      // The drawing context may have failed before saving any state.
    }
    return false;
  }

  roundedRect(context, x, y, width, height, 18);
  context.strokeStyle = borderColor;
  context.lineWidth = 3;
  context.stroke();
  return true;
}

function roundedRect(
  context: CanvasRenderingContext2D,
  x: number,
  y: number,
  width: number,
  height: number,
  radius: number,
): void {
  context.beginPath();
  context.moveTo(x + radius, y);
  context.lineTo(x + width - radius, y);
  context.quadraticCurveTo(x + width, y, x + width, y + radius);
  context.lineTo(x + width, y + height - radius);
  context.quadraticCurveTo(x + width, y + height, x + width - radius, y + height);
  context.lineTo(x + radius, y + height);
  context.quadraticCurveTo(x, y + height, x, y + height - radius);
  context.lineTo(x, y + radius);
  context.quadraticCurveTo(x, y, x + radius, y);
  context.closePath();
}

function drawWrappedText(
  context: CanvasRenderingContext2D,
  value: string,
  x: number,
  y: number,
  maxWidth: number,
  lineHeight: number,
  maxLines: number,
): void {
  const words = value.split(/\s+/u);
  let line = "";
  let lineIndex = 0;
  for (const word of words) {
    const candidate = line.length === 0 ? word : `${line} ${word}`;
    if (context.measureText(candidate).width <= maxWidth) {
      line = candidate;
      continue;
    }
    context.fillText(line, x, y + lineIndex * lineHeight, maxWidth);
    lineIndex += 1;
    if (lineIndex >= maxLines) return;
    line = word;
  }
  if (line.length > 0 && lineIndex < maxLines) {
    context.fillText(line, x, y + lineIndex * lineHeight, maxWidth);
  }
}

function semanticRole(
  data: SemanticSatelliteInput,
): "user" | "assistant" | "neutral" {
  if (data.role !== undefined) return data.role;
  const type = data.type.toLocaleLowerCase();
  if (type.includes("question")) return "user";
  if (type.includes("response") || type.includes("assistant")) {
    return "assistant";
  }
  return "neutral";
}

function semanticCssColor(
  data: SemanticSatelliteInput,
  palette: ResolvedSpatialPalette,
): string {
  return palette[semanticRole(data)];
}

function colorFromCss(value: string): THREE.Color {
  return new THREE.Color().setStyle(value);
}

function stableSignedUnit(value: string): number {
  let hash = 2166136261;
  for (let index = 0; index < value.length; index += 1) {
    hash ^= value.charCodeAt(index);
    hash = Math.imul(hash, 16777619);
  }
  return ((hash >>> 0) / 0xffffffff) * 2 - 1;
}

function fullSpatialSatelliteTarget(
  anchor: SpatialMessageAnchor,
  satelliteId: string,
  rankIndex: number,
  salience: number,
): THREE.Vector3 {
  const right = anchor.rightWorld.clone().sub(anchor.leftWorld).normalize();
  if (right.lengthSq() < 1e-6) right.set(1, 0, 0);
  const normal = right.clone().cross(new THREE.Vector3(0, 1, 0)).normalize();
  if (normal.lengthSq() < 1e-6) normal.set(0, 0, 1);
  const up = normal.clone().cross(right).normalize();

  const ring = Math.floor(rankIndex / 6);
  const phase = (stableSignedUnit(satelliteId) + 1) * Math.PI +
    rankIndex * GOLDEN_ANGLE;
  const lateralDistance = 0.95 + (1 - salience) * 2.15 + ring * 0.5;
  const depthDistance = FULL_SPATIAL_MIN_DEPTH +
    (1 - salience) * FULL_SPATIAL_SCORE_DEPTH +
    ring * 0.45;
  const depthSign = stableSignedUnit(`${satelliteId}:depth`) < 0 ? -1 : 1;

  return anchor.centerWorld
    .clone()
    .addScaledVector(right, Math.cos(phase) * lateralDistance)
    .addScaledVector(up, Math.sin(phase) * lateralDistance * 0.68)
    .addScaledVector(normal, depthSign * depthDistance);
}

function stepDampedQuaternion(
  value: THREE.Quaternion,
  target: THREE.Quaternion,
  angularFrequency: number,
  dt: number,
  immediate: boolean,
): boolean {
  const angle = value.angleTo(target);
  if (immediate || angle <= ORIENTATION_EPSILON) {
    value.copy(target);
    return false;
  }
  const boundedDt = THREE.MathUtils.clamp(dt, 0, 0.05);
  value.slerp(target, 1 - Math.exp(-angularFrequency * boundedDt));
  return true;
}

function sameTextureData(
  left: SemanticSatelliteInput,
  right: SemanticSatelliteInput,
): boolean {
  return left.type === right.type &&
    left.title === right.title &&
    left.summary === right.summary &&
    left.role === right.role &&
    left.accent === right.accent &&
    left.thumbnailIdentity === right.thumbnailIdentity &&
    (left.thumbnailIdentity !== undefined || left.thumbnail === right.thumbnail);
}

function truncate(value: string, maximum: number): string {
  const plain = value.replace(/\s+/gu, " ").trim();
  return plain.length <= maximum
    ? plain
    : `${plain.slice(0, maximum - 1).trimEnd()}…`;
}

function normalizeScreenRect(
  value: SemanticScreenRect,
): SemanticScreenRect {
  const firstX = Number.isFinite(value.left) ? value.left : 0;
  const secondX = Number.isFinite(value.right)
    ? value.right
    : firstX + (Number.isFinite(value.width) ? value.width : 0);
  const firstY = Number.isFinite(value.top) ? value.top : 0;
  const secondY = Number.isFinite(value.bottom)
    ? value.bottom
    : firstY + (Number.isFinite(value.height) ? value.height : 0);
  const left = Math.min(firstX, secondX);
  const right = Math.max(firstX, secondX);
  const top = Math.min(firstY, secondY);
  const bottom = Math.max(firstY, secondY);
  return {
    left,
    top,
    right,
    bottom,
    width: right - left,
    height: bottom - top,
  };
}

function intersectScreenRects(
  left: SemanticScreenRect,
  right: SemanticScreenRect,
): SemanticScreenRect | undefined {
  const intersectionLeft = Math.max(left.left, right.left);
  const intersectionTop = Math.max(left.top, right.top);
  const intersectionRight = Math.min(left.right, right.right);
  const intersectionBottom = Math.min(left.bottom, right.bottom);
  if (
    intersectionRight <= intersectionLeft ||
    intersectionBottom <= intersectionTop
  ) {
    return undefined;
  }
  return {
    left: intersectionLeft,
    top: intersectionTop,
    right: intersectionRight,
    bottom: intersectionBottom,
    width: intersectionRight - intersectionLeft,
    height: intersectionBottom - intersectionTop,
  };
}

function insetScreenRect(
  rect: SemanticScreenRect,
  amount: number,
): SemanticScreenRect {
  const left = rect.left + amount;
  const top = rect.top + amount;
  const right = Math.max(left, rect.right - amount);
  const bottom = Math.max(top, rect.bottom - amount);
  return {
    left,
    top,
    right,
    bottom,
    width: right - left,
    height: bottom - top,
  };
}

function expandScreenRect(
  rect: SemanticScreenRect,
  amount: number,
): SemanticScreenRect {
  return {
    left: rect.left - amount,
    top: rect.top - amount,
    right: rect.right + amount,
    bottom: rect.bottom + amount,
    width: rect.width + amount * 2,
    height: rect.height + amount * 2,
  };
}

function screenRectFromCenter(
  centerX: number,
  centerY: number,
  width: number,
  height: number,
): SemanticScreenRect {
  const left = centerX - width * 0.5;
  const top = centerY - height * 0.5;
  return {
    left,
    top,
    right: left + width,
    bottom: top + height,
    width,
    height,
  };
}

function containsScreenRect(
  outer: SemanticScreenRect,
  inner: SemanticScreenRect,
): boolean {
  return inner.left >= outer.left &&
    inner.top >= outer.top &&
    inner.right <= outer.right &&
    inner.bottom <= outer.bottom;
}

function screenRectsIntersect(
  left: SemanticScreenRect,
  right: SemanticScreenRect,
): boolean {
  return left.left < right.right &&
    left.right > right.left &&
    left.top < right.bottom &&
    left.bottom > right.top;
}

function screenRectOverlapRatio(
  left: SemanticScreenRect,
  right: SemanticScreenRect,
): number {
  const overlap = intersectScreenRects(left, right);
  if (overlap === undefined) return 0;
  const smallerArea = Math.min(
    left.width * left.height,
    right.width * right.height,
  );
  return smallerArea <= 0
    ? 0
    : (overlap.width * overlap.height) / smallerArea;
}

function compareReaderRelations<T extends ReaderSemanticRelationCandidate>(
  left: T,
  right: T,
): number {
  const leftStream = left.streamOrder ?? 0;
  const rightStream = right.streamOrder ?? 0;
  return (left.rank ?? Number.MAX_SAFE_INTEGER) -
      (right.rank ?? Number.MAX_SAFE_INTEGER) ||
    leftStream - rightStream ||
    (leftStream === rightStream ? right.similarity - left.similarity : 0) ||
    compareOpaqueSpatialIds(left.satelliteId, right.satelliteId) ||
    compareOpaqueSpatialIds(left.anchorId, right.anchorId);
}

function uniqueFiniteNumbers(values: readonly number[]): number[] {
  const seen = new Set<string>();
  const result: number[] = [];
  for (const value of values) {
    if (!Number.isFinite(value)) continue;
    const key = value.toFixed(4);
    if (seen.has(key)) continue;
    seen.add(key);
    result.push(value);
  }
  return result;
}

function squaredDistance(
  leftX: number,
  leftY: number,
  rightX: number,
  rightY: number,
): number {
  return (leftX - rightX) ** 2 + (leftY - rightY) ** 2;
}

function clamp(value: number, minimum: number, maximum: number): number {
  return Math.min(maximum, Math.max(minimum, value));
}

function screenRectsSignature(rects: readonly SemanticScreenRect[]): string {
  return rects.map(screenRectSignature).join(";");
}

function screenRectSignature(rect: SemanticScreenRect): string {
  return [rect.left, rect.top, rect.right, rect.bottom]
    .map((value) => value.toFixed(2))
    .join(",");
}

function anchorSignature(
  anchors: ReadonlyMap<string, SpatialMessageAnchor>,
): string {
  return [...anchors.values()]
    .sort((left, right) => compareOpaqueSpatialIds(left.id, right.id))
    .map((anchor) =>
      [
        anchor.id,
        anchor.visible ? "1" : "0",
        anchor.overscanOnly ? "1" : "0",
        String(anchor.side),
        anchor.screenX.toFixed(2),
        anchor.screenY.toFixed(2),
        screenRectSignature(normalizeScreenRect(anchor.rect)),
        screenRectSignature(normalizeScreenRect(anchor.readerRect)),
        anchor.world.x.toFixed(4),
        anchor.world.y.toFixed(4),
        anchor.world.z.toFixed(4),
      ].join(":")
    )
    .join("|");
}
