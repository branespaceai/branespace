import type { Disposable } from "../../../composition/contracts";
import {
  SPATIAL_RELEVANCE_RECORD_NEIGHBORHOOD_SCHEMA_ID,
  SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_V2_SCHEMA_ID,
  SpatialRelevanceQueryError,
  SpatialRelevanceQueryBusy,
  SpatialRelevanceIndexingPending,
  type SpatialSemanticFocus,
  type SpatialSemanticItem,
  type SpatialSemanticNeighborhood,
  type SpatialSemanticNeighborhoodFreshness,
  type SpatialSemanticRecordNeighborhood
} from "../../../contracts/relevance/spatial";
import { DomainRecordPresentationHost } from "../../../host/recordPresentations/domainRecordPresentationHost";
import { semanticProviderLabel } from "../presentation/dom";
import type {
  DomainRecordRelevanceUiState,
  DomainRecordSpatialTarget
} from "../presentation/projection";
import type { SpatialModuleOptions } from "../workspace/options";
import {
  discardDomainRecordContinuation,
  domainRecordPresentationAnchor,
  domainRecordTargetIdentity,
  mergeDomainRecordNeighborhoodPages
} from "./neighborhoodPages";
const MAX_DOMAIN_RECORD_NEIGHBORS = 24;
// Federation can consume the message-query budget before presentation starts.
// Also allow its three bounded canonical-read phases (catalog, records, and
// currentness). This is a UI wait bound, not renewed provider authority.
const DOMAIN_RECORD_QUERY_DEADLINE_MS = 45_000;
interface RecordQueryContext {
  readonly focus: SpatialSemanticFocus | undefined;
  readonly neighborhood: SpatialSemanticNeighborhood | null;
  readonly neighborhoodFreshness: SpatialSemanticNeighborhoodFreshness;
  readonly items: readonly SpatialSemanticItem[];
}

export type RecordNeighborhoodChange = "catalog" | "status" | "cleared" | "result";
/** Owns one view's catalog and exact, abortable record-neighborhood reads. */
export class SpatialRecordNeighborhood {
  #domainRecordNeighborhood: SpatialSemanticRecordNeighborhood | null = null;
  #domainRecordFreshness: SpatialSemanticNeighborhoodFreshness = "unavailable";
  #domainRecordRelevanceState: DomainRecordRelevanceUiState = "idle";
  #domainRecordQueryKey: string | undefined;
  #domainRecordQuerySequence = 0;
  #domainRecordRequest: AbortController | undefined;
  #domainRecordHost: DomainRecordPresentationHost | undefined;
  #domainRecordCatalogRevision: number | undefined;
  #domainRecordCatalogRefresh: Promise<void> | undefined;
  #disposed = false;
  #context: RecordQueryContext = {
    focus: undefined,
    neighborhood: null,
    neighborhoodFreshness: "unavailable",
    items: []
  };
  readonly #domainRecordTargetById = new Map<string, DomainRecordSpatialTarget>();
  #authorizationSubscription: Disposable | undefined;

  constructor(
    private readonly options: SpatialModuleOptions,
    private readonly changed: (
      change: RecordNeighborhoodChange
    ) => void
  ) { }

  mount(toolbar: HTMLElement, overlayOwner: HTMLElement): void {
    this.#domainRecordHost = new DomainRecordPresentationHost({
      toolbar,
      overlayOwner,
      operations: () => this.options.domainRecords?.(),
      onRecordsChanged: () => this.invalidateDomainRecordProjection(),
    });
    this.#authorizationSubscription = this.options.subscribeRelevanceAuthorizationInvalidation?.(
      () => this.invalidateDomainRecordProjection()
    );
  }

  sync(context: RecordQueryContext): void {
    this.#context = context;
    this.ensureDomainRecordCatalog();
  }

  get neighborhood() { return this.#domainRecordNeighborhood; }

  get freshness() { return this.#domainRecordFreshness; }

  get relevanceState() { return this.#domainRecordRelevanceState; }

  get targets(): ReadonlyMap<string, DomainRecordSpatialTarget> { return this.#domainRecordTargetById; }

  async open(identity: string, trigger?: HTMLElement): Promise<boolean> {
    const target = this.#domainRecordTargetById.get(identity);
    if (this.#domainRecordFreshness !== "current" || target === undefined || this.#disposed)
      return false;
    return await this.#domainRecordHost?.openRecord(
      target.node.recordTypeId,
      target.node.recordId,
      trigger
    ) ?? false;
  }

  dispose(): void {
    this.#disposed = true;
    this.#domainRecordRequest?.abort();
    this.#domainRecordRequest = undefined;
    this.#domainRecordHost?.dispose();
    this.#domainRecordHost = undefined;
    this.#authorizationSubscription?.dispose();
    this.#authorizationSubscription = undefined;
    this.#domainRecordTargetById.clear();
  }

  ensureDomainRecordCatalog(): void {
    if (this.#disposed)
      return;
    const operations = this.options.domainRecords?.();
    const revision = this.options.catalogRevision?.() ?? 0;
    if (operations === undefined) {
      this.#domainRecordCatalogRevision = undefined;
      this.#domainRecordCatalogRefresh = undefined;
      this.#domainRecordHost?.releaseCatalog();
      this.clearDomainRecordProjection();
      return;
    }
    if (this.#domainRecordCatalogRevision === revision ||
      this.#domainRecordCatalogRefresh !== undefined) {
      if (this.#domainRecordHost?.catalog() !== undefined) {
        this.refreshDomainRecordProjection();
      }
      return;
    }
    this.#domainRecordCatalogRevision = revision;
    const refresh = this.#domainRecordHost?.refreshCatalog() ?? Promise.resolve();
    this.#domainRecordCatalogRefresh = refresh;
    void refresh.finally(() => {
      if (this.#domainRecordCatalogRefresh !== refresh || this.#disposed)
        return;
      this.#domainRecordCatalogRefresh = undefined;
      this.#domainRecordQueryKey = undefined;
      this.rebuildDomainRecordIndex();
      this.changed("catalog");
      this.refreshDomainRecordProjection();
    });
  }

  invalidateDomainRecordProjection(): void {
    this.#domainRecordQueryKey = undefined;
    this.refreshDomainRecordProjection();
  }

  private clearDomainRecordProjection(): void {
    this.#domainRecordQuerySequence += 1;
    this.#domainRecordRequest?.abort();
    this.#domainRecordRequest = undefined;
    if (this.#domainRecordNeighborhood === null &&
      this.#domainRecordFreshness === "unavailable" &&
      this.#domainRecordRelevanceState === "idle" &&
      this.#domainRecordTargetById.size === 0)
      return;
    this.#domainRecordNeighborhood = null;
    this.#domainRecordFreshness = "unavailable";
    this.#domainRecordRelevanceState = "idle";
    this.#domainRecordQueryKey = undefined;
    this.rebuildDomainRecordIndex();
    this.changed("cleared");
  }

  private refreshDomainRecordProjection(admissionDeferrals = 0): void {
    const operations = this.options.semanticRecords?.();
    const query = operations?.queryPagedSpatialSemanticRecordNeighborhood;
    const focus = this.#context.focus;
    const catalog = this.#domainRecordHost?.catalog();
    const presentationAnchorBraneId = focus === undefined
      ? undefined
      : domainRecordPresentationAnchor(focus, this.#context.neighborhood, this.#context.items);
    if (operations === undefined ||
      typeof query !== "function" ||
      focus === undefined ||
      catalog === undefined ||
      catalog.recordTypes.length === 0 ||
      presentationAnchorBraneId === undefined ||
      this.#disposed) {
      this.clearDomainRecordProjection();
      return;
    }
    // Conversation indexing and its query already own the current refresh.
    // Do not spend the record query on that intermediate state and retain its
    // failure for the rest of the conversation revision.
    if (this.#context.neighborhoodFreshness === "refreshing") {
      if (this.#domainRecordQueryKey !== undefined) {
        this.#domainRecordQuerySequence += 1;
        this.#domainRecordRequest?.abort();
        this.#domainRecordRequest = undefined;
        this.#domainRecordQueryKey = undefined;
      }
      this.#domainRecordFreshness = "refreshing";
      this.changed("status");
      return;
    }
    const catalogFence = catalog.recordTypes
      .map((item) => `${item.recordTypeId}:${item.declarationDigest}`)
      .sort()
      .join("|");
    const queryKey = [
      focus.sessionId,
      focus.conversationRevision ?? focus.turnId ?? "",
      catalogFence,
    ].join(":");
    if (queryKey === this.#domainRecordQueryKey)
      return;
    this.#domainRecordQueryKey = queryKey;
    this.#domainRecordFreshness = "refreshing";
    this.changed("status");
    const sequence = ++this.#domainRecordQuerySequence;
    this.#domainRecordRequest?.abort();
    const request = new AbortController();
    this.#domainRecordRequest = request;
    const timeout = window.setTimeout(() => request.abort(), DOMAIN_RECORD_QUERY_DEADLINE_MS);
    void query({
      focusSessionId: focus.sessionId,
      pageSize: MAX_DOMAIN_RECORD_NEIGHBORS,
      presentationAnchorBraneId,
      ...(focus.conversationRevision === undefined
        ? {}
        : { conversationRevision: focus.conversationRevision }),
      signal: request.signal,
    }).then((projection) => {
      if (this.#disposed ||
        request.signal.aborted ||
        sequence !== this.#domainRecordQuerySequence ||
        operations !== this.options.semanticRecords?.())
        return;
      this.#domainRecordNeighborhood = projection;
      if (projection.schemaId ===
        SPATIAL_RELEVANCE_RECORD_NEIGHBORHOOD_SCHEMA_ID) {
        this.#domainRecordRelevanceState = projection.federationState;
        this.#domainRecordFreshness = projection.federationState === "unavailable"
          ? "unavailable"
          : "current";
      } else {
        this.#domainRecordRelevanceState = "complete";
        this.#domainRecordFreshness = "current";
      }
      this.changed("result");
    }).catch((error: unknown) => {
      if (this.#disposed ||
        sequence !== this.#domainRecordQuerySequence)
        return;
      const indexingPending = error instanceof SpatialRelevanceIndexingPending;
      if ((indexingPending || error instanceof SpatialRelevanceQueryBusy && admissionDeferrals < 3) &&
        !request.signal.aborted && operations === this.options.semanticRecords?.()) {
        window.setTimeout(() => {
          if (this.#disposed || sequence !== this.#domainRecordQuerySequence ||
            request.signal.aborted || operations !== this.options.semanticRecords?.()) return;
          this.#domainRecordQueryKey = undefined;
          this.refreshDomainRecordProjection(indexingPending ? admissionDeferrals : admissionDeferrals + 1);
        }, 2_000);
        return;
      }
      this.#domainRecordRelevanceState =
        error instanceof SpatialRelevanceQueryError &&
          (error.outcome === "permission_needed" ||
            error.outcome === "indexing_needs_attention")
          ? error.outcome
          : error instanceof SpatialRelevanceQueryError && error.outcome === "no_routes"
            ? "idle"
            : "unavailable";
      // One bounded read only. Preserve a previous result as visibly stale;
      // the same focus key is not retried automatically.
      this.#domainRecordFreshness = this.#domainRecordNeighborhood === null
        ? "unavailable"
        : "degraded";
      this.changed("result");
    }).finally(() => {
      window.clearTimeout(timeout);
      if (this.#domainRecordRequest === request) {
        this.#domainRecordRequest = undefined;
      }
    });
  }

  rebuildDomainRecordIndex(): void {
    this.#domainRecordTargetById.clear();
    const neighborhood = this.#domainRecordNeighborhood;
    const host = this.#domainRecordHost;
    if (neighborhood === null || host === undefined)
      return;
    const related = new Set(neighborhood.edges
      .map(
        (edge) => domainRecordTargetIdentity(
          edge.targetRecordTypeId,
          edge.targetRecordId,
          edge.targetRevision
        )
      ));
    for (const node of neighborhood.records) {
      const identity = domainRecordTargetIdentity(node.recordTypeId, node.recordId, node.revision);
      const recordType = host.recordType(node.recordTypeId);
      const read = recordType?.presentations.find((candidate) => candidate.operation === "read");
      if (!related.has(identity) || recordType === undefined || read === undefined) {
        continue;
      }
      this.#domainRecordTargetById.set(identity, {
        id: identity,
        node,
        typeLabel: read.title,
        declaringPluginId: recordType.declaringPluginId,
        sourceTitle: semanticProviderLabel(recordType.declaringPluginId),
      });
    }
  }

  hasDomainRecordContinuation(): boolean {
    return (this.#domainRecordNeighborhood?.schemaId ===
      SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_V2_SCHEMA_ID &&
      this.#domainRecordNeighborhood.nextCursor !== null &&
      this.#domainRecordFreshness === "current" &&
      typeof this.options.semanticRecords?.()
        ?.queryPagedSpatialSemanticRecordNeighborhood === "function");
  }

  async loadMoreDomainRecordNeighborhood(): Promise<boolean> {
    const operations = this.options.semanticRecords?.();
    const query = operations?.queryPagedSpatialSemanticRecordNeighborhood;
    const current = this.#domainRecordNeighborhood;
    if (typeof query !== "function" ||
      current?.schemaId !==
      SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_V2_SCHEMA_ID ||
      current.nextCursor === null ||
      this.#domainRecordFreshness !== "current" ||
      this.#domainRecordRequest !== undefined ||
      this.#disposed) {
      return false;
    }
    const cursor = current.nextCursor;
    const sequence = this.#domainRecordQuerySequence;
    const request = new AbortController();
    this.#domainRecordRequest = request;
    const timeout = window.setTimeout(() => request.abort(), DOMAIN_RECORD_QUERY_DEADLINE_MS);
    const isCurrent = () => sequence === this.#domainRecordQuerySequence &&
      this.#domainRecordNeighborhood === current &&
      this.#domainRecordFreshness === "current" &&
      operations === this.options.semanticRecords?.() &&
      !this.#disposed;
    try {
      const page = await query({
        focusSessionId: current.focusSessionId,
        ...(current.focusTurnId === null
          ? {}
          : { focusTurnId: current.focusTurnId }),
        cursor,
        signal: request.signal,
      });
      if (!isCurrent() || request.signal.aborted)
        return false;
      if (page.schemaId !==
        SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_V2_SCHEMA_ID) {
        throw new TypeError("Semantic record continuation changed projection protocols.");
      }
      this.#domainRecordNeighborhood = mergeDomainRecordNeighborhoodPages(current, page);
      this.changed("result");
      return true;
    }
    catch {
      if (isCurrent()) {
        this.#domainRecordNeighborhood = discardDomainRecordContinuation(current);
        this.#domainRecordFreshness = "degraded";
        this.changed("result");
      }
      return false;
    }
    finally {
      window.clearTimeout(timeout);
      if (this.#domainRecordRequest === request) {
        this.#domainRecordRequest = undefined;
      }
    }
  }
}
