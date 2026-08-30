import type { Disposable } from "../composition/contracts";

export const AGENTIC_SPATIAL_EXTENSION_TARGET =
  "ai.branespace.agentic.spatial-surface.v1";

export const SPATIAL_SEMANTIC_NEIGHBORHOOD_SCHEMA_ID =
  "spatial.semantic_neighborhood.v1";

export const SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_SCHEMA_ID =
  "spatial.semantic_record_neighborhood.v1";

/**
 * The first bounded semantic ranking provider. This is deliberately not a
 * model-embedding provider: Core owns the exact semantic-provider binding and
 * returns its provenance with every projection.
 */
export const SPATIAL_LOCAL_LEXICAL_PROVIDER_ID =
  "ai.branespace.spatial.local_lexical.default";

export const SPATIAL_LOCAL_LEXICAL_PLUGIN_ID =
  "ai.branespace.spatial.local_lexical";

export const SPATIAL_SEMANTIC_NEIGHBORHOOD_CAPABILITY =
  "spatial.semantic_neighborhood.rank";

export const SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_CAPABILITY =
  "spatial.semantic_record_neighborhood.rank";

export type SpatialSemanticRole = "user" | "assistant" | "neutral";

export interface SpatialSemanticItem {
  readonly id: string;
  readonly braneId?: string;
  readonly type: string;
  readonly role: SpatialSemanticRole;
  readonly title: string;
  readonly summary: string;
  readonly createdAt?: string;
  readonly element: HTMLElement;
}

export interface SpatialSemanticNeighborhoodNode {
  readonly braneId: string;
  readonly sessionId: string;
  readonly turnId: string;
  readonly role: SpatialSemanticRole;
  readonly title: string;
  readonly summary: string;
  readonly createdAt: string;
  readonly sourceEventSequence: number;
  readonly isFocus: boolean;
}

export interface SpatialSemanticNeighborhoodEdge {
  readonly sourceBraneId: string;
  readonly targetBraneId: string;
  readonly kind: "semantic_similarity";
  readonly score: number;
  readonly rank: number;
}

/**
 * Exact canonical identity behind a disposable semantic satellite. Navigation
 * must preserve all three fields so the Shell can restore the owning session
 * and land on the precise durable message after its bounded Core read.
 */
export interface SpatialSemanticNavigationTarget {
  readonly sessionId: string;
  readonly messageBraneId: string;
  readonly turnId: string;
}

/**
 * Bounded, disposable semantic projection read from Core. It intentionally
 * contains neither embedding vectors nor coordinates; layout remains a Shell
 * concern while source identity and semantic-provider provenance remain Core
 * facts.
 */
export interface SpatialSemanticNeighborhood {
  readonly schemaId: typeof SPATIAL_SEMANTIC_NEIGHBORHOOD_SCHEMA_ID;
  readonly state: "ready" | "empty";
  readonly focusSessionId: string;
  readonly focusTurnId: string | null;
  readonly sourceWatermark: number;
  readonly providerId: string;
  readonly providerPluginId: string;
  readonly providerCapabilityName: string;
  readonly truncated: boolean;
  readonly nodes: readonly SpatialSemanticNeighborhoodNode[];
  readonly edges: readonly SpatialSemanticNeighborhoodEdge[];
}

export interface SpatialSemanticRecordNode {
  readonly recordTypeId: string;
  readonly recordId: string;
  readonly revision: number;
  readonly versionBraneId: string;
  readonly label: string;
  readonly summary: string;
  readonly updatedAt: string;
  readonly sourceEventSequence: number;
}

export interface SpatialSemanticRecordEdge {
  readonly sourceBraneId: string;
  readonly targetRecordTypeId: string;
  readonly targetRecordId: string;
  readonly targetRevision: number;
  readonly kind: "semantic_similarity";
  readonly score: number;
  readonly rank: number;
}

/**
 * Core-owned heterogeneous semantic projection. The current joined record
 * catalog remains the sole source of plugin identity, declaration digest, and
 * inert presentation metadata; this disposable response carries no authority.
 */
export interface SpatialSemanticRecordNeighborhood {
  readonly schemaId: typeof SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_SCHEMA_ID;
  readonly state: "ready" | "empty";
  readonly focusSessionId: string;
  readonly focusTurnId: string | null;
  readonly conversationWatermark: number;
  readonly domainRecordCorpusWatermark: number;
  readonly providerId: string;
  readonly providerPluginId: string;
  readonly providerCapabilityName: typeof SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_CAPABILITY;
  readonly truncated: boolean;
  readonly records: readonly SpatialSemanticRecordNode[];
  readonly edges: readonly SpatialSemanticRecordEdge[];
}

export interface SpatialSemanticRecordOperations {
  querySpatialSemanticRecordNeighborhood(
    options: SpatialSemanticRecordQueryOptions,
  ): Promise<SpatialSemanticRecordNeighborhood>;
}

export interface SpatialSemanticRecordQueryOptions {
  readonly focusSessionId: string;
  readonly focusTurnId?: string;
  readonly maxNeighbors: number;
  readonly signal?: AbortSignal;
}

export interface SpatialSemanticFocus {
  readonly sessionId: string;
  readonly turnId?: string;
}

/**
 * Shell-local freshness for the last validated Core projection. A retained
 * projection is stale whenever this is not `current`; presentation modules
 * may show it as degraded context but must not offer its targets as currently
 * eligible navigation.
 */
export type SpatialSemanticNeighborhoodFreshness =
  | "unavailable"
  | "current"
  | "refreshing"
  | "degraded";

/**
 * Same-realm, presentation-only seam between two audited bundled modules.
 * It carries no Core client, durable mutation, bearer, presenter material, or
 * approval operation. DOM references and spatial state are intentionally
 * ephemeral and die with the owning view.
 */
export interface AgenticSpatialSurfaceV1 {
  readonly apiVersion: 1;
  readonly viewId: string;
  readonly readerRoot: HTMLElement;
  readonly composerRoot: HTMLElement;
  getItems(): readonly SpatialSemanticItem[];
  getSemanticNeighborhood(): SpatialSemanticNeighborhood | null;
  getSemanticNeighborhoodFreshness(): SpatialSemanticNeighborhoodFreshness;
  getSemanticFocus?(): SpatialSemanticFocus | undefined;
  /** Resolves true only after the exact canonical message is rendered and focused. */
  navigateToTarget(target: SpatialSemanticNavigationTarget): Promise<boolean>;
  subscribe(listener: () => void): Disposable;
}
