import { ApiClientError } from "../../../../bridge/transport/apiClient";
import type { Disposable } from "../../../../composition/contracts";
import type { AgenticViewOperations, AgentSessionView } from "../../../../contracts/agents/agentic";
import {
  SpatialRelevanceIndexingPending,
  SpatialRelevanceQueryBusy,
  SpatialRelevanceQueryError,
  SPATIAL_SEMANTIC_NEIGHBORHOOD_V2_SCHEMA_ID,
  type SpatialSemanticNeighborhood,
  type SpatialSemanticNeighborhoodFreshness,
  type SpatialSemanticNeighborhoodNode,
  type SpatialSemanticNeighborhoodV2,
} from "../../../../contracts/relevance/spatial";
import type { BoundedRequest } from "../../lifecycle/requests";
import type { SpatialCandidateGeneration, SpatialNeighborhoodQueryLane } from "../projection/candidates";

const QUERY_DEADLINE_MS = 8_000;
const MAX_SPATIAL_NEIGHBORS = 24;

type SpatialReadProblem = "unavailable" | "permission_needed" | "indexing_needs_attention" | "source_unavailable";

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
  #pendingQuerySequence: number | undefined;
  #pagePending = false;
  #disposed = false;
  readonly #subscription: Disposable;

  constructor(private readonly options: SpatialNeighborhoodOptions) {
    this.#subscription = options.candidateGeneration.subscribe((available, background) => {
      if (available) this.invalidate(background);
      else this.degrade();
    });
  }

  get projection(): SpatialSemanticNeighborhood | null { return this.#projection; }
  get freshness(): SpatialSemanticNeighborhoodFreshness { return this.#freshness; }
  get problem(): SpatialReadProblem | undefined { return this.#problem; }

  prepareActivation(): void {
    // Switching views does not change the observed corpus or authority. Keep
    // a settled result; inactive invalidations still clear its key below.
    if (this.#queryKey === undefined) {
      const pendingFocus = typeof this.options.query === "function" &&
        (this.options.getSession()?.turns.length ?? 0) > 0;
      this.#freshness = this.#projection !== null || pendingFocus ? "refreshing" : "unavailable";
    }
    this.options.onChange();
  }

  sessionReadFailed(): void {
    if (this.options.isActive() &&
      (this.#freshness === "current" || this.#freshness === "refreshing")) {
      // A failed canonical revalidation cannot keep a warm view current, even
      // before the separate corpus monitor observes the same interruption.
      this.degrade();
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

  invalidate(background = false): void {
    const selected = this.options.getSession();
    const retainProjection = background && selected !== undefined &&
      this.#freshness === "current" && this.#projection !== null &&
      this.#queryKey === spatialQueryKey(selected);
    this.#queryKey = undefined;
    this.#sequence += 1;
    if (this.isDisposed()) return;
    if (this.#projection !== null && !retainProjection) {
      // The retained projection is no longer known to describe Core's bounded
      // candidate corpus. It remains visible only as non-current context while
      // the active view performs the bounded reread.
      this.#projection = discardSpatialContinuation(this.#projection);
      this.#freshness = "refreshing";
    }
    // Presentations retain media even while hidden. Notify before the active
    // guard so invalidation immediately revokes their thumbnails and actions.
    if (!retainProjection) this.options.onChange();
    if (!this.options.isActive()) return;
    if (selected === undefined) return;
    this.refresh(selected, 0, retainProjection);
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
      this.options.onChange();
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
    const pending = this.#pendingQuerySequence !== undefined || this.#pagePending;
    this.#sequence += 1;
    // Detach without aborting for the same single-flight reason documented in
    // degrade(). Pending results remain fenced, but a settled view projection
    // and exact continuation can survive navigation until real invalidation.
    this.#request = undefined;
    this.#pendingQuerySequence = undefined;
    if (pending) {
      this.#queryKey = undefined;
      this.#projection = discardSpatialContinuation(this.#projection);
      this.#freshness = this.#projection === null ? "unavailable" : "refreshing";
    }
    this.options.onChange();
  }

  refresh(view: AgentSessionView, admissionDeferrals = 0, background = false): void {
    // Background canonical polling does not prove semantic recovery. Preserve
    // the last observed result or problem until this exact focus is invalidated.
    if (this.isDisposed() || !this.options.isActive()) return;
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
    if (this.options.candidateGeneration.isAvailable() &&
      this.#queryKey !== undefined && this.#queryKey === spatialQueryKey(view)) return;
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
    const queryKey = spatialQueryKey(view);
    if (queryKey === this.#queryKey) {
      return;
    }
    this.#queryKey = queryKey;
    // A feedback-only change alters ranking, not the retained card identities
    // or disclosure authority. Replace that same-focus result atomically;
    // ordinary corpus, session and permission changes still fence immediately.
    if (!background || this.#freshness !== "current") {
      this.#freshness = "refreshing";
      this.options.onChange();
    }
    const sequence = ++this.#sequence;
    this.#pendingQuerySequence = sequence;
    let request: BoundedRequest | undefined;
    let retryScheduled = false;
    const isCurrent = () =>
      sequence === this.#sequence &&
      this.options.isActive() &&
      !this.isDisposed() &&
      !this.options.abortSignal.aborted &&
      this.options.candidateGeneration.isAvailable();
    const isEligible = () => isCurrent() && request?.signal.aborted !== true;
    // Retry only explicit pre-dispatch refusals, while this focus still owns
    // the read. A lost response or provider timeout never enters this path.
    void this.options.queryLane
      .invoke(
        () => {
          // Queue residence is not a failed Core request. Start its deadline
          // only when this still-current view actually gets the shared lane.
          request = this.options.request(20_000);
          this.#request = request;
          return query({
            focusSessionId: view.summary.sessionId,
            pageSize: MAX_SPATIAL_NEIGHBORS,
            signal: request.signal,
          });
        },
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
        if (isEligible() && error instanceof SpatialRelevanceQueryBusy) {
          retryScheduled = true;
          // Core proved that no provider call started. Prolonged contention
          // remains waiting, not a failed lookup; cap the polling rate instead
          // of turning the fourth refusal into a false warning.
          window.setTimeout(() => {
            const selected = this.options.getSession();
            if (!isEligible() || selected === undefined) return;
            this.#queryKey = undefined;
            this.refresh(selected, Math.min(admissionDeferrals + 1, 3), background);
          }, Math.min(10_000, 2_000 * 2 ** admissionDeferrals));
          return;
        }
        if (isEligible() && error instanceof SpatialRelevanceIndexingPending) {
          retryScheduled = true;
          // Pending work is not evidence that a previously reported failure
          // has recovered. Only a validated result (or no routes) can clear it.
          window.setTimeout(() => {
            const selected = this.options.getSession();
            if (!isEligible() || selected === undefined) return;
            this.#queryKey = undefined;
            this.refresh(selected, 0, background);
          }, 2_000);
          return;
        }
        if (isCurrent()) {
          // Request failure is separate from freshness. Routine invalidation
          // and indexing must not produce warning banners.
          const problem = spatialReadProblem(error);
          if (problem !== undefined || error instanceof SpatialRelevanceQueryError && error.outcome === "no_routes") {
            this.#problem = problem;
          }
          // Retain this focus key. Ordinary canonical snapshots must not
          // automatically repeat a request whose outcome may be uncertain.
          this.#projection = discardSpatialContinuation(
            this.#projection,
          );
          this.#freshness =
            this.#projection === null ? "unavailable" : "degraded";
          this.options.onChange();
        }
      })
      .finally(() => {
        if (!retryScheduled && this.#pendingQuerySequence === sequence)
          this.#pendingQuerySequence = undefined;
        request?.finish();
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
      this.#pendingQuerySequence !== undefined ||
      this.#pagePending ||
      this.isDisposed() ||
      !this.options.isActive() ||
      !this.options.candidateGeneration.isAvailable()
    ) {
      return false;
    }

    const cursor = current.nextCursor;
    const sequence = this.#sequence;
    this.#pagePending = true;
    let request: BoundedRequest | undefined;
    const isCurrent = () =>
      sequence === this.#sequence &&
      this.#projection === current &&
      this.#freshness === "current" &&
      this.options.isActive() &&
      !this.isDisposed() &&
      !this.options.abortSignal.aborted &&
      this.options.candidateGeneration.isAvailable();
    const isEligible = () => isCurrent() && request?.signal.aborted !== true;
    try {
      const nextPage = await this.options.queryLane.invoke(
        () => {
          request = this.options.request(QUERY_DEADLINE_MS);
          this.#request = request;
          return query({
            focusSessionId: current.focusSessionId,
            ...(current.focusTurnId === null
              ? {}
              : { focusTurnId: current.focusTurnId }),
            cursor,
            signal: request.signal,
          });
        },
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
      if (isCurrent()) {
        // Cursor expiry, eviction, watermark drift, and malformed continuation
        // all invalidate this exact snapshot. Keep its already rendered prefix
        // only as stale context and never restart or merge implicitly.
        this.#projection = discardSpatialContinuation(current);
        this.#freshness = "degraded";
        const problem = spatialReadProblem(error);
        if (problem !== undefined || error instanceof SpatialRelevanceQueryError && error.outcome === "no_routes") {
          this.#problem = problem;
        }
        this.options.onChange();
      }
      return false;
    } finally {
      this.#pagePending = false;
      request?.finish();
      if (this.#request === request) {
        this.#request = undefined;
      }
    }
  }

}

function spatialQueryKey(view: AgentSessionView): string | undefined {
  const latestTurn = view.turns.at(-1);
  return latestTurn === undefined ? undefined : [
    view.summary.sessionId,
    latestTurn.submittedMessageId,
    latestTurn.outputMessageId ?? "pending",
  ].join(":");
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
): SpatialReadProblem | undefined {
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
