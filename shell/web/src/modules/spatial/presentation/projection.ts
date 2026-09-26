import {
  type SpatialProviderBody,
  type SpatialRelevanceFederationState,
  type SpatialSemanticItem,
  type SpatialSemanticNeighborhood,
  type SpatialSemanticNeighborhoodFreshness,
  type SpatialSemanticNeighborhoodNode,
  type SpatialSemanticRecordNeighborhood,
  type SpatialSemanticRecordNode,
  type SpatialTurnFact
} from "../../../contracts/relevance/spatial";

export interface DomainRecordSpatialTarget {
  readonly id: string;
  readonly node: SpatialSemanticRecordNode;
  readonly typeLabel: string;
  readonly declaringPluginId: string;
  readonly sourceTitle: string;
}

export type DomainRecordRelevanceUiState = SpatialRelevanceFederationState | "permission_needed" | "indexing_needs_attention" | "idle";

export interface SpatialViewProjection {
  readonly items: readonly SpatialSemanticItem[];
  readonly itemById: ReadonlyMap<string, SpatialSemanticItem>;
  readonly satelliteById: ReadonlyMap<string, SpatialSemanticNeighborhoodNode>;
  readonly neighborhood: SpatialSemanticNeighborhood | null;
  readonly neighborhoodFreshness: SpatialSemanticNeighborhoodFreshness;
  readonly itemProjectionAvailable: boolean;
  readonly neighborhoodProjectionAvailable: boolean;
  readonly domainRecordTargetById: ReadonlyMap<string, DomainRecordSpatialTarget>;
  readonly domainRecordNeighborhood: SpatialSemanticRecordNeighborhood | null;
  readonly domainRecordFreshness: SpatialSemanticNeighborhoodFreshness;
  readonly domainRecordRelevanceState: DomainRecordRelevanceUiState;
  /** Canonical turn facts for the rendered conversation; presentation only. */
  readonly turnFacts?: readonly SpatialTurnFact[];
  /** Providers bound to the current Profile with Core's egress classes. */
  readonly providerBodies?: readonly SpatialProviderBody[];
}

export function combinedSemanticFreshness(
  value: SpatialViewProjection
): SpatialSemanticNeighborhoodFreshness {
  if (value.neighborhoodFreshness === "refreshing" || value.domainRecordFreshness === "refreshing")
    return "refreshing";
  if (value.neighborhoodFreshness === "degraded" || value.domainRecordFreshness === "degraded")
    return "degraded";
  if (value.neighborhoodFreshness === "current" || value.domainRecordFreshness === "current")
    return "current";
  return "unavailable";
}

export function readerSemanticFallbackEligible(
  value: SpatialViewProjection,
  fullSpatial: boolean
): boolean {
  return !fullSpatial && ((value.neighborhoodFreshness === "current" && value.satelliteById.size > 0) ||
    (value.domainRecordFreshness === "current" && value.domainRecordTargetById.size > 0));
}

/** Retained text may remain visible while its actions and media are fenced. */
export function readerSemanticFallbackVisible(
  value: SpatialViewProjection,
  fullSpatial: boolean
): boolean {
  return !fullSpatial && ((value.neighborhoodFreshness !== "unavailable" && value.satelliteById.size > 0) ||
    (value.domainRecordFreshness !== "unavailable" && value.domainRecordTargetById.size > 0));
}
