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
  /** The particle whose interactive view is in hand; the reticle rests on it. */
  readonly instrumentSatelliteId?: string;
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
