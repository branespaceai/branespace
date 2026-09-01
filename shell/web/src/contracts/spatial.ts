import type { Disposable } from "../composition/contracts";

export const AGENTIC_SPATIAL_EXTENSION_TARGET =
  "ai.branespace.agentic.spatial-surface.v3";

export const MAX_SPATIAL_MESSAGE_FILE_ITEMS = 6;
export const MAX_SPATIAL_MESSAGE_MEDIA_ITEMS = 6;
export const MAX_SPATIAL_MESSAGE_MEDIA_ITEM_BYTES = 8 * 1024 * 1024;
export const MAX_SPATIAL_MESSAGE_MEDIA_BYTES = 12 * 1024 * 1024;

export const SPATIAL_SEMANTIC_NEIGHBORHOOD_SCHEMA_ID =
  "spatial.semantic_neighborhood.v1";

export const SPATIAL_SEMANTIC_NEIGHBORHOOD_V2_SCHEMA_ID =
  "spatial.semantic_neighborhood.v2";

export const SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_SCHEMA_ID =
  "spatial.semantic_record_neighborhood.v1";

export const SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_V2_SCHEMA_ID =
  "spatial.semantic_record_neighborhood.v2";

/**
 * The first bounded semantic ranking provider. This is deliberately not a
 * model-embedding provider: Core owns the exact semantic-provider binding and
 * returns its provenance with every projection.
 */
export const SPATIAL_LOCAL_LEXICAL_PROVIDER_ID =
  "ai.branespace.spatial.local_lexical.default";

export const SPATIAL_LOCAL_LEXICAL_V2_PROVIDER_ID =
  "ai.branespace.spatial.local_lexical.neighborhood_v2";

export const SPATIAL_LOCAL_LEXICAL_RECORD_V2_PROVIDER_ID =
  "ai.branespace.spatial.local_lexical.semantic_record_v2";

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
  readonly sourceRevision?: number;
  readonly target?: SpatialSemanticNavigationTarget;
  readonly element: HTMLElement;
}

export interface SpatialSemanticFilePreview {
  readonly versionId: string;
  readonly displayName: string;
  readonly mediaType: string;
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
 * One exact, bounded raster artifact returned to the trusted spatial
 * presentation. Durable storage selectors and route authority remain inside
 * the Agentic module; only the stable version identity and validated local
 * bytes cross this same-realm seam.
 */
export interface SpatialSemanticMedia {
  readonly versionId: string;
  readonly displayName: string;
  readonly mediaType: string;
  readonly contentSizeBytes: number;
  readonly content: Blob;
}

/**
 * One exact message's bounded, disposable presentation projection. File
 * descriptors never carry byte selectors; the separately bounded media lane
 * contains only safe-raster bytes admitted for local thumbnail rendering.
 */
export interface SpatialSemanticMessagePresentation {
  readonly files: readonly SpatialSemanticFilePreview[];
  readonly media: readonly SpatialSemanticMedia[];
}

export interface SpatialSemanticMediaQuery {
  readonly target: SpatialSemanticNavigationTarget;
  /** Required for current-session targets derived from a rendered exact turn. */
  readonly sourceRevision?: number;
  /** Required for non-focus targets from a validated semantic projection. */
  readonly sourceWatermark?: number;
  /** Caller-owned live-projection byte budget; zero requests descriptors only. */
  readonly maxContentBytes: number;
  /** Defaults to six media items; zero requests descriptors only. */
  readonly maxItems?: number;
  readonly signal?: AbortSignal;
}

/**
 * Bounded, disposable semantic projection read from Core. It intentionally
 * contains neither embedding vectors nor coordinates; layout remains a Shell
 * concern while source identity and semantic-provider provenance remain Core
 * facts.
 */
export interface SpatialSemanticNeighborhoodV1 {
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

/**
 * One validated page, or an exact prefix assembled from validated pages, of a
 * query-scoped whole-conversation semantic snapshot. `sourceWatermark` is the
 * normalized same-realm freshness fence retained for message-media custody;
 * it is exactly the public v2 `conversationWatermark`.
 */
export interface SpatialSemanticNeighborhoodV2 {
  readonly schemaId: typeof SPATIAL_SEMANTIC_NEIGHBORHOOD_V2_SCHEMA_ID;
  readonly state: "ready" | "empty";
  readonly focusSessionId: string;
  readonly focusTurnId: string | null;
  readonly sourceWatermark: number;
  readonly conversationWatermark: number;
  readonly providerId: typeof SPATIAL_LOCAL_LEXICAL_V2_PROVIDER_ID;
  readonly providerPluginId: typeof SPATIAL_LOCAL_LEXICAL_PLUGIN_ID;
  readonly providerCapabilityName: typeof SPATIAL_SEMANTIC_NEIGHBORHOOD_CAPABILITY;
  readonly candidateSnapshotTruncated: boolean;
  readonly nextCursor: string | null;
  readonly nodes: readonly SpatialSemanticNeighborhoodNode[];
  readonly edges: readonly SpatialSemanticNeighborhoodEdge[];
}

export type SpatialSemanticNeighborhood =
  | SpatialSemanticNeighborhoodV1
  | SpatialSemanticNeighborhoodV2;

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
export interface SpatialSemanticRecordNeighborhoodV1 {
  readonly schemaId: typeof SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_SCHEMA_ID;
  readonly state: "ready" | "empty";
  readonly focusSessionId: string;
  readonly focusTurnId: string | null;
  readonly conversationWatermark: number;
  readonly domainRecordCorpusWatermark: string;
  readonly providerId: string;
  readonly providerPluginId: string;
  readonly providerCapabilityName: typeof SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_CAPABILITY;
  readonly truncated: boolean;
  readonly records: readonly SpatialSemanticRecordNode[];
  readonly edges: readonly SpatialSemanticRecordEdge[];
}

/**
 * One exact page, or a validated prefix assembled from exact pages, of the
 * generic domain-record lane. Its provider-owned rank is meaningful only
 * within this lane and is never compared with message-lane scores.
 */
export interface SpatialSemanticRecordNeighborhoodV2 {
  readonly schemaId: typeof SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_V2_SCHEMA_ID;
  readonly state: "ready" | "empty";
  readonly focusSessionId: string;
  readonly focusTurnId: string | null;
  readonly conversationWatermark: number;
  readonly domainRecordCorpusWatermark: string;
  readonly providerId: typeof SPATIAL_LOCAL_LEXICAL_RECORD_V2_PROVIDER_ID;
  readonly providerPluginId: typeof SPATIAL_LOCAL_LEXICAL_PLUGIN_ID;
  readonly providerCapabilityName: typeof SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_CAPABILITY;
  readonly candidateSnapshotTruncated: boolean;
  readonly nextCursor: string | null;
  readonly records: readonly SpatialSemanticRecordNode[];
  readonly edges: readonly SpatialSemanticRecordEdge[];
}

export type SpatialSemanticRecordNeighborhood =
  | SpatialSemanticRecordNeighborhoodV1
  | SpatialSemanticRecordNeighborhoodV2;

export interface SpatialSemanticRecordOperations {
  querySpatialSemanticRecordNeighborhood(
    options: SpatialSemanticRecordQueryOptions,
  ): Promise<SpatialSemanticRecordNeighborhoodV1>;
  queryPagedSpatialSemanticRecordNeighborhood(
    options: SpatialSemanticRecordPagedQueryOptions,
  ): Promise<SpatialSemanticRecordNeighborhoodV2>;
}

export interface SpatialSemanticRecordQueryOptions {
  readonly focusSessionId: string;
  readonly focusTurnId?: string;
  readonly maxNeighbors: number;
  readonly signal?: AbortSignal;
}

export type SpatialSemanticRecordPagedQueryOptions =
  | {
      readonly focusSessionId: string;
      readonly focusTurnId?: string;
      readonly pageSize?: number;
      readonly cursor?: never;
      readonly signal?: AbortSignal;
    }
  | {
      readonly focusSessionId: string;
      readonly focusTurnId?: string;
      readonly pageSize?: never;
      readonly cursor: string;
      readonly signal?: AbortSignal;
    };

export interface SpatialSemanticFocus {
  readonly sessionId: string;
  /** Bounded display title for the disposable source projection. */
  readonly sourceTitle?: string;
  readonly turnId?: string;
  /** Shell-local completed-conversation fence; never provider input. */
  readonly conversationRevision?: number;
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
export interface AgenticSpatialSurfaceV3 {
  readonly apiVersion: 3;
  readonly viewId: string;
  readonly readerRoot: HTMLElement;
  readonly composerRoot: HTMLElement;
  /**
   * Returns the bounded ordinary-reader primary window. When exact semantic
   * lineage ids are supplied, the owner prioritizes their real rendered
   * messages within that same bound; it never fabricates an anchor.
   */
  getItems(
    requiredSourceBraneIds?: readonly string[],
  ): readonly SpatialSemanticItem[];
  getSemanticNeighborhood(): SpatialSemanticNeighborhood | null;
  getSemanticNeighborhoodFreshness(): SpatialSemanticNeighborhoodFreshness;
  getSemanticFocus?(): SpatialSemanticFocus | undefined;
  /** Loads one exact continuation page, when the current v2 projection has one. */
  loadMoreSemanticNeighborhood?(): Promise<boolean>;
  resolveMessagePresentation(
    query: SpatialSemanticMediaQuery,
  ): Promise<SpatialSemanticMessagePresentation>;
  /** Resolves true only after the exact canonical message is rendered and focused. */
  navigateToTarget(target: SpatialSemanticNavigationTarget): Promise<boolean>;
  subscribe(listener: () => void): Disposable;
}
