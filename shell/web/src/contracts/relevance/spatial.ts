import type { ConversationRecoveryOutlet } from "./recovery";
import type { Disposable } from "../../composition/contracts";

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

export const SPATIAL_RELEVANCE_RECORD_NEIGHBORHOOD_SCHEMA_ID =
  "spatial.relevance_record_neighborhood.v1";

export const RELEVANCE_FEDERATION_PROVIDER_ID =
  "relevance.federation.ordinal_rrf_k60.v1";

export const RELEVANCE_FEDERATION_PROVIDER_PLUGIN_ID =
  "ai.branespace.core.relevance";

export const RELEVANCE_QUERY_CAPABILITY = "relevance.query";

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
  readonly relevanceScores?: readonly (SpatialRelevanceScore | null)[];
}

/** Provider-authored score meaning; ordinal presentation scores never imply this metric. */
export interface SpatialRelevanceScore {
  readonly value: string;
  readonly metric?: "cosine_similarity";
  readonly rankingSpaceId: string;
  readonly rankingSpaceDigest: string;
  readonly scoreSemanticsId: string;
  readonly scoreSemanticsDigest: string;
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
 * Asks the conversation to show one exact artifact of a message in its own
 * file preview dialog. The media lane's freshness fence applies unchanged:
 * only an artifact that lane would admit for this target is ever presented.
 */
export interface SpatialSemanticArtifactPreviewQuery {
  readonly target: SpatialSemanticNavigationTarget;
  /** Required for current-session targets derived from a rendered exact turn. */
  readonly sourceRevision?: number;
  /** Required for non-focus targets from a validated semantic projection. */
  readonly sourceWatermark?: number;
  readonly versionId: string;
  /** Focus returns here when the dialog closes. */
  readonly trigger?: HTMLElement;
  /** Finds the current focus control if the original particle was redrawn. */
  readonly fallbackFocus?: () => HTMLElement | undefined;
  readonly signal?: AbortSignal;
}

/** Explicit local turn action. The host chooses the eligible acquisition from its conversation. */
export interface SpatialAcquiredFilePreviewQuery extends Pick<SpatialSemanticArtifactPreviewQuery,
  "target" | "trigger" | "fallbackFocus" | "signal"> {
  readonly sourceRevision: number;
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
  readonly providerId: string;
  readonly providerPluginId: string;
  readonly providerCapabilityName: "relevance.query";
  readonly candidateSnapshotTruncated: boolean;
  readonly nextCursor: string | null;
  readonly nodes: readonly SpatialSemanticNeighborhoodNode[];
  readonly edges: readonly SpatialSemanticNeighborhoodEdge[];
  readonly focusVersionId?: string;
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

export type SpatialRelevanceFederationState =
  | "complete"
  | "partial"
  | "unavailable";

export type SpatialRelevanceQueryFailure =
  | "permission_needed"
  | "indexing_needs_attention"
  | "source_unavailable"
  | "no_routes"
  | "unavailable";

export class SpatialRelevanceIndexingPending extends Error {
  constructor() { super("Related context is being indexed."); }
}

export class SpatialRelevanceQueryBusy extends Error {
  constructor() { super("The related-context query has not been dispatched yet."); }
}

export class SpatialRelevanceQueryError extends Error {
  readonly outcome: SpatialRelevanceQueryFailure;

  constructor(outcome: SpatialRelevanceQueryFailure, message: string) {
    super(message);
    this.name = "SpatialRelevanceQueryError";
    this.outcome = outcome;
  }
}

export interface SpatialRelevanceProviderProvenance {
  readonly routeCoordinateDigest: string;
  readonly providerId: string;
  readonly providerPluginId: string;
  readonly providerRuntimeArtifactDigest: string;
  readonly providerRank: number;
  readonly algorithmDigest: string;
  readonly rankingSpaceDigest: string;
  readonly evidenceTypeId: string;
  readonly evidenceDigest: string;
}

export interface SpatialRelevanceRecordProvenance {
  readonly sourcePluginId: string;
  readonly authorityId: string;
  /** Exact inspected dataset scope spanning ranking and canonical rereads; absent on legacy hosts. */
  readonly authorityScopeDigest?: string;
  readonly facetId: string;
  readonly facetDeclarationDigest: string;
  readonly federatedRank: number;
  readonly providers: readonly SpatialRelevanceProviderProvenance[];
}

export interface SpatialRelevanceRecordNode extends SpatialSemanticRecordNode {
  /** Identity/rank provenance only. Human-facing content is reread from Core. */
  readonly relevance: SpatialRelevanceRecordProvenance;
}

export interface SpatialSemanticRecordEdge {
  readonly sourceBraneId: string;
  readonly targetRecordTypeId: string;
  readonly targetRecordId: string;
  readonly targetRevision: number;
  readonly kind: "semantic_similarity";
  readonly score: number;
  readonly rank: number;
  /** One original score per contribution; null preserves unscored evidence. */
  readonly relevanceScores?: readonly (SpatialRelevanceScore | null)[];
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

/**
 * Trusted-Shell projection over the authority-affine relevance federation.
 * Its record text is always the result of a subsequent canonical Core read;
 * provider output contributes identities, ordinal rank, provenance, and optional
 * explicitly qualified scores for presentation filtering, never display content.
 */
export interface SpatialRelevanceRecordNeighborhoodV1 {
  readonly focusVersionId?: string;
  readonly schemaId: typeof SPATIAL_RELEVANCE_RECORD_NEIGHBORHOOD_SCHEMA_ID;
  readonly state: "ready" | "empty";
  readonly federationState: SpatialRelevanceFederationState;
  /** Validated source observations; absence is legacy, never proof of full coverage. */
  readonly sourceDiagnostics?: readonly SpatialRelevanceSourceDiagnostic[];
  readonly focusSessionId: string;
  readonly focusTurnId: string | null;
  readonly projectionIdentity: string;
  readonly providerId: typeof RELEVANCE_FEDERATION_PROVIDER_ID;
  readonly providerPluginId: typeof RELEVANCE_FEDERATION_PROVIDER_PLUGIN_ID;
  readonly providerCapabilityName: typeof RELEVANCE_QUERY_CAPABILITY;
  readonly candidateSnapshotTruncated: false;
  readonly nextCursor: null;
  readonly records: readonly SpatialRelevanceRecordNode[];
  readonly edges: readonly SpatialSemanticRecordEdge[];
}

export type SpatialRelevanceSourceDiagnostic =
  | { readonly sourcePluginId: string; readonly state: "not_participating" }
  | { readonly sourcePluginId: string; readonly state: "failed"; readonly failureCode: string }
  | {
      readonly sourcePluginId: string;
      readonly state: "incomplete";
      readonly providerState: "indexing" | "ready" | "degraded" | "unavailable";
      readonly coverage: "complete" | "partial" | "lagging";
      readonly freshness: "current" | "stale" | "indeterminate";
    };

export type SpatialSemanticRecordNeighborhood =
  | SpatialSemanticRecordNeighborhoodV1
  | SpatialSemanticRecordNeighborhoodV2
  | SpatialRelevanceRecordNeighborhoodV1;

export interface SpatialSemanticRecordOperations {
  querySpatialSemanticRecordNeighborhood(
    options: SpatialSemanticRecordQueryOptions,
  ): Promise<SpatialSemanticRecordNeighborhoodV1>;
  queryPagedSpatialSemanticRecordNeighborhood(
    options: SpatialSemanticRecordPagedQueryOptions,
  ): Promise<
    SpatialSemanticRecordNeighborhoodV2 | SpatialRelevanceRecordNeighborhoodV1
  >;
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
      /** Shell-local layout anchor; never serialized as provider input. */
      readonly presentationAnchorBraneId?: string;
      /** Shell-local freshness hint; never serialized as provider input. */
      readonly conversationRevision?: number;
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
  readonly archived?: boolean;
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

export type SpatialTurnState =
  | "queued"
  | "running"
  | "cancellation_requested"
  | "cancelled"
  | "completed"
  | "failed"
  | "outcome_unknown";

/** One disposable live tool observation the browser already holds. */
export interface SpatialToolActivityFact {
  readonly kind: "started" | "progress" | "completed" | "failed";
  readonly toolName: string | null;
  readonly timestamp: string;
}

/**
 * Canonical facts about one durable turn that the Agentic view already holds,
 * reduced to identity, state, the exact model that answered, artifact counts
 * and the browser's disposable live tool activity. No text, arguments,
 * results, prompts, secrets or context selection cross this seam, and no
 * fact here claims which earlier messages were disclosed to the model.
 */
export interface SpatialTurnFact {
  readonly turnId: string;
  readonly state: SpatialTurnState;
  readonly submittedMessageBraneId: string;
  readonly outputMessageBraneId: string | null;
  readonly modelProviderId: string;
  readonly modelProviderPluginId: string;
  readonly modelId: string;
  readonly createdAt: string;
  readonly startedAt: string | null;
  readonly terminalAt: string | null;
  readonly attachmentCount: number;
  readonly outputArtifactCount: number;
  readonly acquiredArtifactCount: number;
  readonly providerFailureCode: string | null;
  readonly toolActivity: readonly SpatialToolActivityFact[];
  /** True while a local approval blocks this turn's work. */
  readonly awaitingApproval: boolean;
}

export type SpatialProviderRole =
  | "leaf_model"
  | "memory_embedding"
  | "image_generation"
  | "web_search";

/**
 * One provider bound to the current Agent Profile, carrying Core's own
 * data-egress class and grant state from the run authority inspection or the
 * Tool Profile grant review. The provider class is present only when that
 * source reports it. The scene places the body by egress class; the
 * classification is Core's, never inferred from a plugin name or endpoint.
 */
export interface SpatialProviderBody {
  readonly role: SpatialProviderRole;
  readonly providerId: string;
  readonly providerPluginId: string;
  readonly modelId: string;
  readonly providerClass: string | null;
  readonly dataEgressClass: string;
  readonly connectionTypeId: string | null;
  readonly grantState: "active" | "missing" | "revoked";
}

/**
 * Same-realm, presentation-only seam between two audited bundled modules.
 * It carries no Core client, durable mutation, bearer, presenter material, or
 * approval operation. DOM references and spatial state are intentionally
 * ephemeral and die with the owning view.
 */
export interface AgenticSpatialSurfaceV3 {
  readonly apiVersion: 3;
  readonly viewId: string;
  /** Owning view activity; optional background reads must wait while inactive. */
  isActive(): boolean;
  readonly readerRoot: HTMLElement;
  readonly composerRoot: HTMLElement;
  readonly recoveryNotice?: ConversationRecoveryOutlet;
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
  /** Confirmed read failures only; an invalidated or pending projection is not an error. */
  getSemanticNeighborhoodProblem?():
    | "unavailable"
    | "permission_needed"
    | "indexing_needs_attention"
    | "source_unavailable"
    | undefined;
  getSemanticFocus?(): SpatialSemanticFocus | undefined;
  /** Bounded canonical turn facts for the rendered conversation. */
  getTurnFacts?(): readonly SpatialTurnFact[];
  /** Providers bound to the current Profile with Core's egress classification. */
  getProviderBodies?(): readonly SpatialProviderBody[];
  /** Explicitly starts a fresh related-conversation read for the current view. */
  refreshSemanticNeighborhood?(): void;
  /** Loads one exact continuation page, when the current v2 projection has one. */
  loadMoreSemanticNeighborhood?(): Promise<boolean>;
  resolveMessagePresentation(
    query: SpatialSemanticMediaQuery,
  ): Promise<SpatialSemanticMessagePresentation>;
  /** Resolves true once the conversation's own file preview shows the artifact. */
  previewArtifact?(query: SpatialSemanticArtifactPreviewQuery): Promise<boolean>;
  previewAcquiredFile?(query: SpatialAcquiredFilePreviewQuery): Promise<boolean>;
  /** Resolves true only after the exact canonical message is rendered and focused. */
  navigateToTarget(target: SpatialSemanticNavigationTarget): Promise<boolean>;
  subscribe(listener: () => void): Disposable;
}
