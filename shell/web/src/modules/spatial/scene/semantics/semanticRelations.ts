import {
  compareOpaqueSpatialIds,
} from "../geometry/spatialIdentityOrder";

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

interface FocusedSemanticEdge {
  readonly relation: SemanticRelationInput;
  readonly source: SemanticRelationFocusSource;
}

/**
 * One-hop graph focus derived only from supplied semantic relations.
 *
 * `primaryIds` is intentionally public so the owning renderer can apply the
 * same focus to conversation cards without reimplementing graph traversal.
 */
export interface SemanticRelationFocus {
  readonly active: boolean;
  readonly primaryIds: ReadonlySet<string>;
  readonly satelliteIds: ReadonlySet<string>;
  readonly edges: ReadonlyMap<string, FocusedSemanticEdge>;
}

export interface SemanticFieldInteraction {
  readonly hoveredPrimaryId?: string;
  readonly selectedPrimaryId?: string;
  readonly hoveredSatelliteId?: string;
  readonly selectedSatelliteId?: string;
  /** Shell-derived source focus; never inferred from semantic scores. */
  readonly sourceFocusActive?: boolean;
  readonly emphasizedSatelliteIds?: ReadonlySet<string>;
  /** The particle whose interactive view is in hand; the reticle rests on it. */
  readonly instrumentSatelliteId?: string;
}

export function semanticRelationKey(
  relation: Pick<SemanticRelationInput, "anchorId" | "satelliteId">,
): string {
  return `${relation.anchorId}\u0000${relation.satelliteId}`;
}

/**
 * A selected satellite keeps its direct links while hover previews another
 * target. If both refer to the same edge, it keeps its selected styling.
 * Ordinary primary selection emphasizes its neighbors when the pointer is idle.
 */
export function resolveSemanticRelationFocus(
  relations: readonly SemanticRelationInput[],
  interaction: SemanticFieldInteraction,
): SemanticRelationFocus {
  const primaryIds = new Set<string>();
  const satelliteIds = new Set<string>();
  const edges = new Map<string, FocusedSemanticEdge>();
  const { selectedPrimaryId, selectedSatelliteId, hoveredPrimaryId, hoveredSatelliteId } = interaction;
  const primaryOnly = selectedSatelliteId === undefined && hoveredSatelliteId === undefined && hoveredPrimaryId === undefined;
  if (primaryOnly && selectedPrimaryId === undefined) return { active: false, primaryIds, satelliteIds, edges };
  for (const relation of relations) {
    let source: SemanticRelationFocusSource;
    if (relation.satelliteId === selectedSatelliteId) source = "selected-satellite";
    else if (relation.satelliteId === hoveredSatelliteId) source = "hovered-satellite";
    else if (hoveredSatelliteId === undefined && relation.anchorId === hoveredPrimaryId) source = "hovered-primary";
    else if (primaryOnly && relation.anchorId === selectedPrimaryId) source = "selected-primary";
    else continue;
    primaryIds.add(relation.anchorId);
    satelliteIds.add(relation.satelliteId);
    edges.set(semanticRelationKey(relation), { relation, source });
  }
  return { active: edges.size > 0, primaryIds, satelliteIds, edges };
}

export interface ReaderSemanticRelationCandidate {
  readonly anchorId: string;
  readonly satelliteId: string;
  readonly similarity: number;
  readonly rank?: number;
  /** Deterministic provider-contract lane; scores compare only within one lane. */
  readonly streamOrder?: number;
}

export const MAX_READER_SEMANTIC_CARDS_PER_CLUSTER = 3;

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

export function compareReaderRelations<T extends ReaderSemanticRelationCandidate>(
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
