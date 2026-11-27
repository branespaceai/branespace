import type { Disposable } from "../../../composition/contracts";
import { validSpatialRelevanceScores } from "../../../contracts/relevance/scoreValidation";
import {
  SPATIAL_RELEVANCE_RECORD_NEIGHBORHOOD_SCHEMA_ID,
  SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_V2_SCHEMA_ID,
  SpatialRelevanceQueryError,
  SpatialRelevanceQueryBusy,
  SpatialRelevanceIndexingPending,
  type SpatialSemanticFocus,
  type SpatialSemanticItem,
  type SpatialTurnFact,
  type SpatialSemanticNeighborhood,
  type SpatialSemanticNeighborhoodFreshness,
  type SpatialSemanticRecordNeighborhood,
  type SpatialSemanticRecordNode,
  type SpatialSemanticRecordOperations
} from "../../../contracts/relevance/spatial";
import { DomainRecordPresentationHost } from "../../../host/recordPresentations/domainRecordPresentationHost";
import { ContextualPluginViewHost } from "../../../host/contextualViews/ContextualPluginViewHost";
import type { ToolResultFeedback } from "../../../host/contextualViews/ToolResultViewHost";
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
  readonly turnFacts?: readonly SpatialTurnFact[];
  readonly active: boolean;
  readonly turnActive?: boolean;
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
  #domainRecordQueryOperations: SpatialSemanticRecordOperations | undefined;
  #domainRecordQuerySequence = 0;
  #domainRecordRequest: AbortController | undefined;
  #domainRecordRetryTimer: number | undefined;
  #feedbackRefreshPending = false;
  #domainRecordHost: DomainRecordPresentationHost | undefined;
  #contextualViewHost: ContextualPluginViewHost | undefined;
  #domainRecordCatalogRevision: number | undefined;
  #domainRecordCatalogRefresh: Promise<void> | undefined;
  #disposed = false;
  #context: RecordQueryContext = {
    active: false,
    focus: undefined,
    neighborhood: null,
    neighborhoodFreshness: "unavailable",
    items: []
  };
  readonly #domainRecordTargetById = new Map<string, DomainRecordSpatialTarget>();
  #authorizationSubscription: Disposable | undefined;
  #feedbackSubscription: Disposable | undefined;
  #sessionSubscription: Disposable | undefined;
  #automaticOfferPending = false;

  constructor(
    private readonly options: SpatialModuleOptions,
    private readonly changed: (
      change: RecordNeighborhoodChange
    ) => void,
    private readonly eligibleForAutomaticOffer?: (identity: string) => Promise<boolean>,
    private readonly stillEligibleForAutomaticOffer?: (identity: string) => boolean,
    private readonly toolResultFeedback?: ToolResultFeedback,
  ) { }

  mount(toolbar: HTMLElement, overlayOwner: HTMLElement, contextualOwner: HTMLElement,
    onContextualLayout: () => void): void {
    this.#domainRecordHost = new DomainRecordPresentationHost({
      toolbar,
      overlayOwner,
      operations: () => this.options.domainRecords?.(),
      pluginName: id => this.options.sourceName?.(id),
      onRecordsChanged: () => this.invalidateDomainRecordProjection(),
    });
    this.#contextualViewHost = new ContextualPluginViewHost({
      overlayOwner,
      contextualOwner,
      filePreviewSlot: this.options.filePreviewSlot,
      toolResultFeedback: this.toolResultFeedback,
      onLayoutChanged: onContextualLayout,
      pluginViews: () => this.options.pluginViews?.(),
      domainRecords: () => this.options.domainRecords?.(),
      authorities: () => this.options.domainRecordAuthorities?.(),
      onRecordsChanged: () => this.invalidateDomainRecordProjection(),
    });
    this.#authorizationSubscription = this.options.subscribeRelevanceAuthorizationInvalidation?.(
      reason => {
        if (reason !== "index") this.#contextualViewHost?.invalidate();
        this.invalidateDomainRecordProjection();
      }
    );
    this.#sessionSubscription = this.options.subscribeSessionChanges?.(() => this.#contextualViewHost?.refreshToolResults());
    this.#feedbackSubscription = this.options.subscribeFeedbackInvalidation?.(() => {
      this.#contextualViewHost?.refreshResultAssessments();
      this.#feedbackRefreshPending = true;
      this.refreshAfterFeedback();
    });
  }

  sync(context: RecordQueryContext): void {
    // A formerly current message projection becoming stale also signals corpus
    // invalidation. Refresh independently; its eventual ranking is not a gate.
    if (this.#context.neighborhoodFreshness === "current" &&
      context.neighborhoodFreshness === "refreshing") {
      this.retireDomainRecordQuery();
      this.#domainRecordFreshness = "refreshing";
    }
    this.#context = context;
    this.#contextualViewHost?.setConversation(context.focus?.sessionId);
    if (this.options.pluginViews?.() === undefined) this.#contextualViewHost?.invalidate();
    else this.syncFileSources(context);
    if ((!context.active || context.turnActive) && this.#domainRecordRetryTimer !== undefined) {
      window.clearTimeout(this.#domainRecordRetryTimer);
      this.#domainRecordRetryTimer = undefined;
      // Only proved pre-dispatch refusals have a retry timer. Resume that
      // admission on activation; keep settled uncertain attempts fenced.
      this.#domainRecordQueryKey = undefined;
    }
    this.ensureDomainRecordCatalog();
    this.refreshAfterFeedback();
  }

  refreshFeedbackVisibility(): void { this.#contextualViewHost?.refreshFeedbackVisibility(); }

  private syncFileSources(context: RecordQueryContext): void {
    const active = context.active && !!context.focus && !context.focus.archived;
    const turns = active ? context.turnFacts?.filter(t => t.attachmentCount || t.acquiredArtifactCount) ?? [] : [];
    const summaries = new Map<string, string>();
    if (turns.length) {
      for (const item of context.items) {
        if (item.target && item.target.sessionId === context.focus?.sessionId && item.role === "assistant") {
          summaries.set(item.target.messageBraneId, item.summary);
        }
      }
    }
    const sources = turns.map(turn => ({
      id: turn.turnId, attachments: turn.attachmentCount, acquired: turn.acquiredArtifactCount,
      text: summaries.get(turn.outputMessageBraneId ?? "") ?? "",
    }));
    this.#contextualViewHost?.setFileSources(active, sources, this.options.catalogRevision?.() ?? 0);
  }

  get neighborhood() { return this.#domainRecordNeighborhood; }

  get freshness() { return this.#domainRecordFreshness; }

  get relevanceState() { return this.#domainRecordRelevanceState; }

  get targets(): ReadonlyMap<string, DomainRecordSpatialTarget> { return this.#domainRecordTargetById; }

  async open(identity: string, trigger?: HTMLElement): Promise<boolean> {
    const target = this.#domainRecordTargetById.get(identity);
    if (this.#domainRecordFreshness !== "current" || target === undefined || this.#disposed)
      return false;
    const reference = this.#domainRecordHost?.recordType(target.node.recordTypeId);
    if (reference !== undefined && !reference.presentations.some((item) => item.operation === "read"))
      return this.openInteractive(identity, trigger);
    return await this.#domainRecordHost?.openRecord(
      target.node.recordTypeId,
      target.node.recordId,
      trigger
    ) ?? false;
  }

  supportsInteractive(identity: string): boolean {
    const target = this.#domainRecordTargetById.get(identity);
    const reference = target === undefined ? undefined :
      this.#domainRecordHost?.recordType(target.node.recordTypeId);
    return !this.#disposed && this.#domainRecordFreshness === "current" &&
      reference !== undefined && this.#contextualViewHost?.hasView(reference) === true &&
      this.interactiveSourceAvailable(target!.node, reference.declaringPluginId);
  }

  async openInteractive(identity: string, trigger?: HTMLElement, automatic = false): Promise<boolean> {
    if (!this.supportsInteractive(identity)) return false;
    const target = this.#domainRecordTargetById.get(identity)!;
    const reference = this.#domainRecordHost!.recordType(target.node.recordTypeId)!;
    const provenance = this.domainRecordProvenance(target.node);
    const contextualTarget = {
      reference,
      recordId: target.node.recordId,
      observedRevision: target.node.revision,
      versionBraneId: target.node.versionBraneId,
      ...(provenance === undefined ? {} : { authorityId: provenance.authorityId }),
      ...(provenance?.authorityScopeDigest === undefined ? {} : {
        authorityScopeDigest: provenance.authorityScopeDigest,
      }),
      title: target.node.label,
      ...(trigger === undefined ? {} : { trigger }),
    };
    return automatic
      ? await this.#contextualViewHost?.offer(contextualTarget, () =>
        this.supportsInteractive(identity) && this.#domainRecordTargetById.get(identity)?.node === target.node &&
        this.stillEligibleForAutomaticOffer?.(identity) === true) ?? false
      : await this.#contextualViewHost?.open(contextualTarget) ?? false;
  }

  private domainRecordProvenance(target: SpatialSemanticRecordNode) {
    return this.#domainRecordNeighborhood?.schemaId === SPATIAL_RELEVANCE_RECORD_NEIGHBORHOOD_SCHEMA_ID
      ? this.#domainRecordNeighborhood.records.find((node) =>
        node.recordTypeId === target.recordTypeId && node.recordId === target.recordId &&
        node.revision === target.revision && node.versionBraneId === target.versionBraneId)?.relevance
      : undefined;
  }

  private interactiveSourceAvailable(node: SpatialSemanticRecordNode, declaringPluginId: string): boolean {
    if (this.#domainRecordNeighborhood?.schemaId !== SPATIAL_RELEVANCE_RECORD_NEIGHBORHOOD_SCHEMA_ID)
      return true;
    const provenance = this.domainRecordProvenance(node);
    return provenance?.sourcePluginId === declaringPluginId && provenance.authorityScopeDigest !== undefined;
  }

  dispose(): void {
    this.#disposed = true;
    this.#domainRecordRequest?.abort();
    this.#domainRecordRequest = undefined;
    window.clearTimeout(this.#domainRecordRetryTimer);
    this.#domainRecordRetryTimer = undefined;
    this.#domainRecordHost?.dispose();
    this.#domainRecordHost = undefined;
    this.#contextualViewHost?.dispose();
    this.#contextualViewHost = undefined;
    this.#authorizationSubscription?.dispose();
    this.#authorizationSubscription = undefined;
    this.#feedbackSubscription?.dispose();
    this.#sessionSubscription?.dispose();
    this.#feedbackSubscription = undefined;
    this.#domainRecordTargetById.clear();
  }

  ensureDomainRecordCatalog(): void {
    if (this.#disposed || !this.#context.active)
      return;
    const operations = this.options.domainRecords?.();
    const revision = this.options.catalogRevision?.() ?? 0;
    if (operations === undefined) {
      if (this.#domainRecordCatalogRevision !== undefined) this.#contextualViewHost?.invalidate();
      this.#domainRecordCatalogRevision = undefined;
      this.#domainRecordCatalogRefresh = undefined;
      this.#domainRecordHost?.releaseCatalog();
      this.clearDomainRecordProjection();
      return;
    }
    if (this.#domainRecordCatalogRefresh !== undefined)
      return;
    if (this.#domainRecordCatalogRevision === revision) {
      if (this.#domainRecordHost?.catalog() !== undefined) {
        this.refreshDomainRecordProjection();
      }
      return;
    }
    // Configuration revision is a refresh signal, not proof of changed source
    // authority. The view owner reconciles exact renderers and live sources,
    // preserving unchanged frames and drafts across ordinary settings saves.
    this.retireDomainRecordQuery();
    if (this.#domainRecordNeighborhood !== null) {
      this.#domainRecordFreshness = "refreshing";
      this.changed("status");
    }
    this.#domainRecordCatalogRevision = revision;
    const refresh = Promise.all([
      this.#domainRecordHost?.refreshCatalog(),
      this.#contextualViewHost?.refreshCatalog(),
    ]).then(() => undefined);
    this.#domainRecordCatalogRefresh = refresh;
    void refresh.finally(() => {
      if (this.#domainRecordCatalogRefresh !== refresh || this.#disposed)
        return;
      this.#domainRecordCatalogRefresh = undefined;
      if ((this.options.catalogRevision?.() ?? 0) !== revision) {
        this.ensureDomainRecordCatalog();
        return;
      }
      this.#domainRecordQueryKey = undefined;
      this.rebuildDomainRecordIndex();
      this.changed("catalog");
      this.refreshDomainRecordProjection();
    });
  }

  invalidateDomainRecordProjection(): void {
    this.retireDomainRecordQuery();
    this.refreshDomainRecordProjection();
  }

  private retireDomainRecordQuery(): void {
    this.#domainRecordQuerySequence += 1;
    this.#domainRecordRequest?.abort();
    this.#domainRecordRequest = undefined;
    window.clearTimeout(this.#domainRecordRetryTimer);
    this.#domainRecordRetryTimer = undefined;
    this.#domainRecordQueryKey = undefined;
    this.#domainRecordQueryOperations = undefined;
    this.#feedbackRefreshPending = false;
  }

  private refreshAfterFeedback(): void {
    if (!this.#feedbackRefreshPending || this.#disposed || !this.#context.active || this.#context.turnActive ||
      this.#domainRecordRequest !== undefined ||
      this.#domainRecordRetryTimer !== undefined ||
      this.#domainRecordCatalogRefresh !== undefined)
      return;
    this.#feedbackRefreshPending = false;
    this.refreshDomainRecordProjection(0, true);
  }

  private clearDomainRecordProjection(): void {
    this.retireDomainRecordQuery();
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

  private refreshDomainRecordProjection(admissionDeferrals = 0, feedbackOnly = false): void {
    // Navigation pauses optional admission, not an already dispatched read.
    // Its result may settle once, without replay on the next activation.
    if (this.#disposed || !this.#context.active) return;
    // The canonical turn already drives surface notifications. Defer optional
    // federation work until it settles, without another timer or polling lane.
    // An earlier dispatched read keeps its existing settlement/fencing rules.
    if (this.#context.turnActive) {
      if (this.#domainRecordFreshness === "current") {
        this.#domainRecordFreshness = "refreshing";
        this.changed("status");
      }
      return;
    }
    if (this.#domainRecordCatalogRefresh !== undefined) {
      this.#domainRecordFreshness = "refreshing";
      this.changed("status");
      return;
    }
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
    // Record and message relevance share canonical focus, not each other's
    // ranking result. Each Core lane owns its readiness and currentness checks.
    const catalogFence = catalog.recordTypes
      .map((item) => `${item.recordTypeId}:${item.declarationDigest}`)
      .sort()
      .join("|");
    const queryKey = [
      focus.sessionId,
      focus.conversationRevision ?? focus.turnId ?? "",
      presentationAnchorBraneId,
      catalogFence,
    ].join(":");
    const sameContext = queryKey === this.#domainRecordQueryKey &&
      operations === this.#domainRecordQueryOperations;
    if (sameContext && !feedbackOnly)
      return;
    const keepCurrent = feedbackOnly && sameContext && this.#domainRecordFreshness === "current";
    this.retireDomainRecordQuery();
    this.#domainRecordQueryKey = queryKey;
    this.#domainRecordQueryOperations = operations;
    if (!keepCurrent) {
      this.#domainRecordFreshness = "refreshing";
      this.changed("status");
    }
    const sequence = this.#domainRecordQuerySequence;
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
      // Newer feedback supersedes this ranking. Keep the existing cards until
      // its coalesced read completes, while still publishing known failures.
      if (this.#feedbackRefreshPending &&
        (projection.schemaId !== SPATIAL_RELEVANCE_RECORD_NEIGHBORHOOD_SCHEMA_ID ||
          projection.federationState === "complete"))
        return;
      if (projection.edges.some(edge => !validSpatialRelevanceScores(edge.relevanceScores))) {
        throw new TypeError("Spatial record relevance score is invalid.");
      }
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
      if ((indexingPending || error instanceof SpatialRelevanceQueryBusy) &&
        !request.signal.aborted && operations === this.options.semanticRecords?.()) {
        if (!this.#context.active) {
          this.#domainRecordQueryKey = undefined;
          return;
        }
        this.#domainRecordRetryTimer = window.setTimeout(() => {
          this.#domainRecordRetryTimer = undefined;
          if (this.#disposed || sequence !== this.#domainRecordQuerySequence ||
            request.signal.aborted || operations !== this.options.semanticRecords?.()) return;
          // These errors prove the read was not dispatched. Its next admission
          // includes all feedback observed while waiting.
          if (!keepCurrent) this.#domainRecordQueryKey = undefined;
          this.refreshDomainRecordProjection(indexingPending ? admissionDeferrals : Math.min(admissionDeferrals + 1, 3), keepCurrent);
        }, indexingPending ? 2_000 : Math.min(10_000, 2_000 * 2 ** admissionDeferrals));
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
      this.#feedbackRefreshPending = false;
      this.changed("result");
    }).finally(() => {
      window.clearTimeout(timeout);
      if (this.#domainRecordRequest === request) {
        this.#domainRecordRequest = undefined;
        this.refreshAfterFeedback();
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
      if (!related.has(identity) || recordType === undefined ||
        (read === undefined && (this.#contextualViewHost?.hasView(recordType) !== true ||
          !this.interactiveSourceAvailable(node, recordType.declaringPluginId)))) {
        continue;
      }
      this.#domainRecordTargetById.set(identity, {
        id: identity,
        node,
        typeLabel: read?.title ?? recordType.recordTypeId,
        declaringPluginId: recordType.declaringPluginId,
        sourceTitle: semanticProviderLabel(recordType.declaringPluginId),
      });
    }
    void this.offerContextualCard();
  }

  private async offerContextualCard(): Promise<void> {
    if (this.#automaticOfferPending || !this.eligibleForAutomaticOffer || !this.stillEligibleForAutomaticOffer ||
      this.#contextualViewHost?.hasAutomaticOffer || this.#domainRecordFreshness !== "current") return;
    const projection = this.#domainRecordNeighborhood;
    const conversation = this.#context.focus?.sessionId;
    this.#automaticOfferPending = true;
    try {
      const inspected = new Set<string>();
      for (const edge of [...(projection?.edges ?? [])].sort((left, right) => left.rank - right.rank)) {
        const identity = domainRecordTargetIdentity(edge.targetRecordTypeId, edge.targetRecordId, edge.targetRevision);
        if (inspected.has(identity)) continue;
        inspected.add(identity);
        const type = this.#domainRecordHost?.recordType(edge.targetRecordTypeId);
        if (!type || type.presentations.some(item => item.operation === "read") || !this.supportsInteractive(identity)) continue;
        const eligible = await this.eligibleForAutomaticOffer(identity);
        if (this.#disposed || projection !== this.#domainRecordNeighborhood ||
          conversation !== this.#context.focus?.sessionId || !this.supportsInteractive(identity)) return;
        if (!eligible) continue;
        await this.openInteractive(identity, undefined, true);
        return;
      }
    } catch { /* An automatic offer is optional; explicit activation remains available. */ }
    finally {
      this.#automaticOfferPending = false;
      if (!this.#disposed && projection !== this.#domainRecordNeighborhood) void this.offerContextualCard();
    }
  }

  hasDomainRecordContinuation(): boolean {
    return (this.#domainRecordNeighborhood?.schemaId ===
      SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_V2_SCHEMA_ID &&
      this.#domainRecordNeighborhood.nextCursor !== null &&
      this.#domainRecordFreshness === "current" &&
      this.#domainRecordRequest === undefined &&
      this.#domainRecordRetryTimer === undefined &&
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
      this.#domainRecordRetryTimer !== undefined ||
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
      !this.#feedbackRefreshPending &&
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
        this.refreshAfterFeedback();
      }
    }
  }
}
