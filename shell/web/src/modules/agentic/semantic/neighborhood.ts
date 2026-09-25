import { ApiClientError } from "../../../bridge/transport/apiClient";
import type { Disposable } from "../../../composition/contracts";
import type { AgenticViewOperations, AgentSessionView } from "../../../contracts/agents/agentic";
import {
  SpatialRelevanceIndexingPending,
  SpatialRelevanceQueryBusy,
  SpatialRelevanceQueryError,
  SPATIAL_SEMANTIC_NEIGHBORHOOD_V2_SCHEMA_ID,
  type SpatialSemanticNeighborhood,
  type SpatialSemanticNeighborhoodFreshness,
  type SpatialSemanticNeighborhoodNode,
  type SpatialSemanticNeighborhoodV2,
} from "../../../contracts/relevance/spatial";
import type { BoundedRequest } from "../lifecycle/requests";
import type { SpatialCandidateGeneration, SpatialNeighborhoodQueryLane } from "./candidates";

const QUERY_DEADLINE_MS = 8_000;
const MAX_SPATIAL_NEIGHBORS = 24;

type SpatialReadProblem = "unavailable" | "permission_needed" | "indexing_needs_attention";

interface SpatialNeighborhoodOptions {
  readonly sessionId: string;
  readonly query?: AgenticViewOperations["querySpatialSemanticNeighborhood"];
  readonly candidateGeneration: SpatialCandidateGeneration;
  readonly queryLane: SpatialNeighborhoodQueryLane;
  readonly abortSignal: AbortSignal;
  readonly isActive: () => boolean;
  readonly isDisposed: () => boolean;
  readonly isProfileLoading: () => boolean;
  readonly getSession: () => AgentSessionView | undefined;
  readonly request: (deadlineMs: number) => BoundedRequest;
  readonly onChange: () => void;
}

/** View-local currentness and pagination; canonical selection stays in Core. */
export class SpatialNeighborhoodController {
  #projection: SpatialSemanticNeighborhood | null = null;
  #freshness: SpatialSemanticNeighborhoodFreshness = "unavailable";
  #queryKey: string | undefined;
  #problem: SpatialReadProblem | undefined;
  #sequence = 0;
  #request: BoundedRequest | undefined;
  #disposed = false;
  readonly #subscription: Disposable;

  constructor(private readonly options: SpatialNeighborhoodOptions) {
    this.#subscription = options.candidateGeneration.subscribe((available) => {
      if (available) this.invalidate();
      else this.degrade();
    });
  }

  get projection(): SpatialSemanticNeighborhood | null { return this.#projection; }
  get freshness(): SpatialSemanticNeighborhoodFreshness { return this.#freshness; }
  get problem(): SpatialReadProblem | undefined { return this.#problem; }

  prepareActivation(): void {
    this.#queryKey = undefined;
    this.#freshness = this.#projection === null ? "unavailable" : "refreshing";
    this.options.onChange();
  }

  sessionReadFailed(): void {
    if (this.options.isActive() && this.#freshness === "refreshing") {
      this.#freshness = this.#projection === null ? "unavailable" : "degraded";
      this.options.onChange();
    }
  }

  dispose(): void {
    this.#disposed = true;
    this.#subscription.dispose();
    this.#sequence += 1;
    this.#request = undefined;
  }

  private isDisposed(): boolean {
    return this.#disposed || this.options.isDisposed();
  }

  invalidate(): void {
    this.#queryKey = undefined;
    if (!this.options.isActive() || this.isDisposed()) return;
    if (this.#projection !== null) {
      // The retained projection is no longer known to describe Core's bounded
      // candidate corpus. It remains visible only as non-current context while
      // the active view performs the bounded reread.
      this.#freshness = "refreshing";
      this.options.onChange();
    }
    const selected = this.options.getSession();
    if (selected === undefined) return;
    this.refresh(selected);
  }

  degrade(): void {
    this.#queryKey = undefined;
    this.#sequence += 1;
    // Do not abort a provider invocation merely because its projection became
    // ineligible. The backend lane may still be settling it; the shared Shell
    // lane waits for that read-only request to settle before another view runs.
    this.#request = undefined;
    if (!this.options.isActive()) {
      this.#projection = null;
      this.#freshness = "unavailable";
      return;
    }
    this.#projection = discardSpatialContinuation(
      this.#projection,
    );
    this.#freshness =
      this.#projection === null ? "unavailable" : "degraded";
    this.options.onChange();
  }

  release(): void {
    this.#queryKey = undefined;
    this.#sequence += 1;
    // Detach without aborting for the same single-flight reason documented in
    // degrade(). A late result is rejected by the sequence
    // and active-view checks below.
    this.#request = undefined;
    this.#projection = discardSpatialContinuation(
      this.#projection,
    );
    this.#freshness =
      this.#projection === null ? "unavailable" : "degraded";
    this.options.onChange();
  }

  refresh(view: AgentSessionView, admissionDeferrals = 0): void {
    const query = this.options.query;
    const latest = view.turns.at(-1);
    const turnActive = view.summary.activeTurnId != null ||
      latest !== undefined && ["queued", "running", "cancellation_requested"].includes(latest.state);
    if (turnActive && typeof query === "function" && this.options.isActive() && !this.isDisposed()) {
      // Source revisions advance during a turn. Keep optional related items
      // non-current until it settles, and reject any older read's late reply.
      // A known problem remains visible until a subsequent read proves recovery.
      this.#sequence += 1;
      this.#queryKey = undefined;
      this.#freshness = "refreshing";
      this.options.onChange();
      return;
    }
    // Required run-profile initialization and its Core catalog reads own the
    // startup path. Defer this optional projection until they settle so the
    // one ADR-140 provider attempt is not spent contending with cold startup
    // work. finishProfileLoading() starts the still-current exact query.
    if (this.options.isProfileLoading()) {
      if (
        typeof query === "function" && this.options.isActive() && !this.isDisposed() &&
        view.turns.length > 0
      ) {
        this.#freshness = "refreshing";
        this.options.onChange();
      }
      return;
    }
    if (
      typeof query !== "function" ||
      this.isDisposed() ||
      !this.options.isActive() ||
      !this.options.candidateGeneration.isAvailable()
    ) {
      if (!this.options.candidateGeneration.isAvailable()) {
        this.degrade();
        return;
      }
      this.#projection = null;
      this.#freshness = "unavailable";
      this.#problem = undefined;
      this.options.onChange();
      return;
    }
    const latestTurn = view.turns.at(-1);
    if (latestTurn === undefined) {
      this.#projection = null;
      this.#freshness = "unavailable";
      this.#problem = undefined;
      this.#queryKey = undefined;
      this.options.onChange();
      return;
    }
    const queryKey = [
      view.summary.sessionId,
      latestTurn.submittedMessageId,
      latestTurn.outputMessageId ?? "pending",
    ].join(":");
    if (queryKey === this.#queryKey) {
      return;
    }
    this.#queryKey = queryKey;
    this.#freshness = "refreshing";
    this.options.onChange();
    const sequence = ++this.#sequence;
    const request = this.options.request(20_000);
    this.#request = request;
    const isCurrent = () =>
      sequence === this.#sequence &&
      this.options.isActive() &&
      !this.isDisposed() &&
      !this.options.abortSignal.aborted &&
      this.options.candidateGeneration.isAvailable();
    const isEligible = () => isCurrent() && !request.signal.aborted;
    // Retry only explicit pre-dispatch refusals, while this focus still owns
    // the read. A lost response or provider timeout never enters this path.
    void this.options.queryLane
      .invoke(
        () =>
          query({
            focusSessionId: view.summary.sessionId,
            pageSize: MAX_SPATIAL_NEIGHBORS,
            signal: request.signal,
          }),
        isEligible,
      )
      .then((projection) => {
        if (
          !isEligible() ||
          projection.focusSessionId !== this.options.sessionId
        ) {
          return;
        }
        this.#projection = projection;
        this.#problem = undefined;
        this.#freshness = "current";
        this.options.onChange();
      })
      .catch((error: unknown) => {
        if (isEligible() && error instanceof SpatialRelevanceQueryBusy && admissionDeferrals < 3) {
          window.setTimeout(() => {
            const selected = this.options.getSession();
            if (!isEligible() || selected === undefined) return;
            this.#queryKey = undefined;
            this.refresh(selected, admissionDeferrals + 1);
          }, 2_000);
          return;
        }
        if (isEligible() && error instanceof SpatialRelevanceIndexingPending) {
          this.#problem = undefined;
          this.options.onChange();
          window.setTimeout(() => {
            const selected = this.options.getSession();
            if (!isEligible() || selected === undefined) return;
            this.#queryKey = undefined;
            this.refresh(selected);
          }, 2_000);
          return;
        }
        if (isCurrent()) {
          // Request failure is separate from freshness. Routine invalidation
          // and indexing must not produce warning banners.
          this.#problem = spatialReadProblem(error);
          this.#queryKey = undefined;
          this.#projection = discardSpatialContinuation(
            this.#projection,
          );
          this.#freshness =
            this.#projection === null ? "unavailable" : "degraded";
          this.options.onChange();
        }
      })
      .finally(() => {
        request.finish();
        if (this.#request === request) {
          this.#request = undefined;
        }
      });
  }

  async loadMore(): Promise<boolean> {
    const query = this.options.query;
    const current = this.#projection;
    if (
      typeof query !== "function" ||
      current?.schemaId !== SPATIAL_SEMANTIC_NEIGHBORHOOD_V2_SCHEMA_ID ||
      current.nextCursor === null ||
      this.#freshness !== "current" ||
      this.#request !== undefined ||
      this.isDisposed() ||
      !this.options.isActive() ||
      !this.options.candidateGeneration.isAvailable()
    ) {
      return false;
    }

    const cursor = current.nextCursor;
    const sequence = this.#sequence;
    const request = this.options.request(QUERY_DEADLINE_MS);
    this.#request = request;
    const isEligible = () =>
      sequence === this.#sequence &&
      this.#projection === current &&
      this.#freshness === "current" &&
      this.options.isActive() &&
      !this.isDisposed() &&
      !request.signal.aborted &&
      this.options.candidateGeneration.isAvailable();
    try {
      const nextPage = await this.options.queryLane.invoke(
        () =>
          query({
            focusSessionId: current.focusSessionId,
            ...(current.focusTurnId === null
              ? {}
              : { focusTurnId: current.focusTurnId }),
            cursor,
            signal: request.signal,
          }),
        isEligible,
      );
      if (!isEligible()) return false;
      this.#projection = mergeSpatialNeighborhoodPages(
        current,
        nextPage,
      );
      this.options.onChange();
      return true;
    } catch (error: unknown) {
      if (isEligible()) {
        // Cursor expiry, eviction, watermark drift, and malformed continuation
        // all invalidate this exact snapshot. Keep its already rendered prefix
        // only as stale context and never restart or merge implicitly.
        this.#projection = discardSpatialContinuation(current);
        this.#freshness = "degraded";
        this.#problem = spatialReadProblem(error);
        this.options.onChange();
      }
      return false;
    } finally {
      request.finish();
      if (this.#request === request) {
        this.#request = undefined;
      }
    }
  }

}

function discardSpatialContinuation(
  projection: SpatialSemanticNeighborhood | null,
): SpatialSemanticNeighborhood | null {
  if (
    projection?.schemaId !== SPATIAL_SEMANTIC_NEIGHBORHOOD_V2_SCHEMA_ID ||
    projection.nextCursor === null
  ) {
    return projection;
  }
  return { ...projection, nextCursor: null };
}

function mergeSpatialNeighborhoodPages(
  current: SpatialSemanticNeighborhoodV2,
  incoming: SpatialSemanticNeighborhood,
): SpatialSemanticNeighborhoodV2 {
  if (
    incoming.schemaId !== SPATIAL_SEMANTIC_NEIGHBORHOOD_V2_SCHEMA_ID ||
    current.nextCursor === null ||
    incoming.state !== "ready" ||
    current.state !== "ready" ||
    incoming.focusSessionId !== current.focusSessionId ||
    incoming.focusTurnId !== current.focusTurnId ||
    incoming.conversationWatermark !== current.conversationWatermark ||
    incoming.sourceWatermark !== current.sourceWatermark ||
    incoming.providerId !== current.providerId ||
    incoming.providerPluginId !== current.providerPluginId ||
    incoming.providerCapabilityName !== current.providerCapabilityName ||
    incoming.candidateSnapshotTruncated !==
    current.candidateSnapshotTruncated ||
    incoming.edges.length === 0 ||
    current.edges.length === 0 ||
    incoming.edges[0]?.rank !== current.edges.at(-1)!.rank + 1 ||
    current.edges.length + incoming.edges.length > 256 ||
    (incoming.nextCursor !== null && incoming.nextCursor === current.nextCursor)
  ) {
    throw new TypeError("Spatial continuation page is inconsistent.");
  }

  const nodeById = new Map(
    current.nodes.map((node) => [node.braneId, node] as const),
  );
  const nodes = [...current.nodes];
  for (const node of incoming.nodes) {
    const retained = nodeById.get(node.braneId);
    if (retained !== undefined) {
      if (!sameSpatialNode(retained, node)) {
        throw new TypeError("Spatial continuation node identity drifted.");
      }
      continue;
    }
    nodeById.set(node.braneId, node);
    nodes.push(node);
  }

  const targetIds = new Set(current.edges.map((edge) => edge.targetBraneId));
  for (const edge of incoming.edges) {
    if (targetIds.has(edge.targetBraneId)) {
      throw new TypeError("Spatial continuation target is duplicated.");
    }
    targetIds.add(edge.targetBraneId);
  }

  return {
    ...current,
    nextCursor: incoming.nextCursor,
    nodes,
    edges: [...current.edges, ...incoming.edges],
  };
}

function sameSpatialNode(
  left: SpatialSemanticNeighborhoodNode,
  right: SpatialSemanticNeighborhoodNode,
): boolean {
  return (
    left.braneId === right.braneId &&
    left.sessionId === right.sessionId &&
    left.turnId === right.turnId &&
    left.role === right.role &&
    left.title === right.title &&
    left.summary === right.summary &&
    left.createdAt === right.createdAt &&
    left.sourceEventSequence === right.sourceEventSequence &&
    left.isFocus === right.isFocus
  );
}

function spatialReadProblem(
  error: unknown,
): "unavailable" | "permission_needed" | "indexing_needs_attention" | undefined {
  if (error instanceof SpatialRelevanceQueryError) {
    return error.outcome === "no_routes" ? undefined : error.outcome;
  }
  if (
    error instanceof SpatialRelevanceIndexingPending ||
    (error instanceof ApiClientError && error.status === 409)
  ) {
    return undefined;
  }
  return error instanceof ApiClientError && error.status === 403
    ? "permission_needed"
    : "unavailable";
}
