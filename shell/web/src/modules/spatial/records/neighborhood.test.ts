import { afterEach, describe, expect, test, vi } from "vitest";
import type { DomainRecordOperations, DomainRecordTypeCatalog } from "../../../contracts/records/domainRecords";
import {
  SPATIAL_LOCAL_LEXICAL_PLUGIN_ID,
  SPATIAL_LOCAL_LEXICAL_RECORD_V2_PROVIDER_ID,
  SPATIAL_RELEVANCE_RECORD_NEIGHBORHOOD_SCHEMA_ID,
  RELEVANCE_FEDERATION_PROVIDER_ID,
  RELEVANCE_FEDERATION_PROVIDER_PLUGIN_ID,
  RELEVANCE_QUERY_CAPABILITY,
  SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_CAPABILITY,
  SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_V2_SCHEMA_ID,
  SpatialRelevanceQueryBusy,
  SpatialRelevanceIndexingPending,
  SpatialRelevanceQueryError,
  type SpatialSemanticRecordNeighborhoodV2,
  type SpatialRelevanceRecordNeighborhoodV1,
  type SpatialSemanticRecordOperations,
  type SpatialSemanticRecordPagedQueryOptions,
} from "../../../contracts/relevance/spatial";
import { SpatialRecordNeighborhood } from "./neighborhood";
import type { SpatialModuleOptions } from "../workspace/options";
import { SpatialNeighborhoodController } from "../../agentic/semantic/neighborhood/neighborhood";
import { SpatialCandidateGeneration, SpatialNeighborhoodQueryLane } from "../../agentic/semantic/projection/candidates";
import { sessionFixture, neighborhoodFixture, requestFixture, flushPromises } from "../../agentic/semantic/projection/testFixtures";

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason: unknown) => void;
  const promise = new Promise<T>((finish, fail) => { resolve = finish; reject = fail; });
  return { promise, resolve, reject };
}

const emptyCatalog: DomainRecordTypeCatalog = { schemaVersion: 1, recordTypes: [] };
const recordCatalog: DomainRecordTypeCatalog = { schemaVersion: 1, recordTypes: [{
  declaringPluginId: "example.records", recordTypeId: "example.record.v1",
  declarationDigest: `sha256:${"a".repeat(64)}`, stableBraneType: "example.record",
  versionBraneType: "example.record.version", hasVersionRelationType: "example.record.has_version",
  recordSchemaId: "example.record.schema.v1", fields: [], references: [], presentations: [],
}] };
function domainOperations(list = async () => recordCatalog): DomainRecordOperations {
  const unexpected = async () => { throw new Error("Unexpected record operation"); };
  return {
    listDomainRecordTypes: list,
    queryDomainRecords: unexpected,
    readDomainRecord: unexpected,
    createDomainRecord: unexpected,
    replaceDomainRecord: unexpected,
    tombstoneDomainRecord: unexpected,
  };
}

function context(revision: number, freshness: "current" | "refreshing" = "current") {
  return {
    active: true,
    focus: { sessionId: "session", conversationRevision: revision },
    neighborhood: null,
    neighborhoodFreshness: freshness,
    items: [{
      id: "message", braneId: "brane", type: "conversation.message", role: "user" as const,
      title: "Question", summary: "Question", element: document.createElement("article"),
      target: { sessionId: "session", turnId: "turn", messageBraneId: "brane" },
    }],
  };
}

function page(revision: number): SpatialSemanticRecordNeighborhoodV2 {
  return {
    schemaId: SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_V2_SCHEMA_ID, state: "empty",
    focusSessionId: "session", focusTurnId: null, conversationWatermark: revision,
    domainRecordCorpusWatermark: "records", providerId: SPATIAL_LOCAL_LEXICAL_RECORD_V2_PROVIDER_ID,
    providerPluginId: SPATIAL_LOCAL_LEXICAL_PLUGIN_ID,
    providerCapabilityName: SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_CAPABILITY,
    candidateSnapshotTruncated: false, nextCursor: null, records: [], edges: [],
  };
}

function feedbackHarness(
  query: SpatialSemanticRecordOperations["queryPagedSpatialSemanticRecordNeighborhood"],
  options: SpatialModuleOptions = {},
) {
  let feedback!: () => void;
  let authorization!: () => void;
  const unsubscribe = vi.fn();
  const records = domainOperations();
  const semantic: SpatialSemanticRecordOperations = {
    queryPagedSpatialSemanticRecordNeighborhood: query,
    querySpatialSemanticRecordNeighborhood: async () => { throw new Error("Unexpected v1 query"); },
  };
  const changed = vi.fn();
  const owner = new SpatialRecordNeighborhood({
    domainRecords: () => records,
    semanticRecords: () => semantic,
    subscribeFeedbackInvalidation(listener) {
      feedback = listener;
      return { dispose: unsubscribe };
    },
    subscribeRelevanceAuthorizationInvalidation(listener) {
      authorization = listener;
      return { dispose() {} };
    },
    ...options,
  }, changed);
  owner.mount(document.createElement("div"), document.createElement("section"), document.createElement("section"), vi.fn());
  return { owner, changed, feedback: () => feedback(), authorization: () => authorization(), unsubscribe };
}

describe("record neighborhood lifetime", () => {
  afterEach(() => { document.body.replaceChildren(); vi.restoreAllMocks(); vi.useRealTimers(); });

  test("record lookup starts beside message lookup and its completion does not replay records", async () => {
    let active = true;
    const pending = deferred<ReturnType<typeof neighborhoodFixture>>();
    const queryMessages = vi.fn(() => pending.promise);
    const queryRecords = vi.fn<SpatialSemanticRecordOperations["queryPagedSpatialSemanticRecordNeighborhood"]>(async () => page(1));
    const { owner: records } = feedbackHarness(queryRecords);
    const session = sessionFixture();
    const messages = new SpatialNeighborhoodController({
      sessionId: session.summary.sessionId, query: queryMessages,
      candidateGeneration: new SpatialCandidateGeneration(), queryLane: new SpatialNeighborhoodQueryLane(),
      abortSignal: new AbortController().signal, isActive: () => active,
      isDisposed: () => false,
      getSession: () => session, request: requestFixture,
      onChange: () => records.sync({ ...context(1), active,
        focus: { sessionId: session.summary.sessionId, conversationRevision: 1 },
        items: context(1).items.map(item => ({ ...item,
          target: { ...item.target, sessionId: session.summary.sessionId },
        })),
        neighborhood: messages.projection, neighborhoodFreshness: messages.freshness,
      }),
    });
    try {
      messages.refresh(session);
      await flushPromises();
      expect(queryMessages).toHaveBeenCalledOnce();
      expect(queryRecords).toHaveBeenCalledOnce();
      expect(queryRecords.mock.calls[0]?.[0]).toMatchObject({ presentationAnchorBraneId: "brane" });
      active = false;
      messages.release();
      await flushPromises();
      expect(queryRecords).toHaveBeenCalledOnce();
      active = true;
      messages.prepareActivation();
      messages.refresh(session);
      pending.resolve(neighborhoodFixture());
      await flushPromises();
      expect(queryRecords).toHaveBeenCalledOnce();
      expect(records.freshness).toBe("current");
    } finally { messages.dispose(); records.dispose(); }
  });

  test.each(["busy", "indexing", "unknown"] as const)("hidden views pause %s admission without replaying uncertain reads", async state => {
    vi.useFakeTimers();
    const error = state === "busy" ? new SpatialRelevanceQueryBusy()
      : state === "indexing" ? new SpatialRelevanceIndexingPending() : new Error("Response lost");
    const query = vi.fn().mockRejectedValueOnce(error).mockResolvedValue(page(1));
    const { owner } = feedbackHarness(query);
    try {
      owner.sync(context(1));
      await vi.advanceTimersByTimeAsync(0);
      expect(query).toHaveBeenCalledOnce();
      owner.sync({ ...context(1), active: false });
      await vi.advanceTimersByTimeAsync(20_000);
      expect(query).toHaveBeenCalledOnce();
      owner.sync(context(1));
      await vi.advanceTimersByTimeAsync(0);
      expect(query).toHaveBeenCalledTimes(state === "unknown" ? 1 : 2);
      owner.sync(context(1));
      await vi.advanceTimersByTimeAsync(20_000);
      expect(query).toHaveBeenCalledTimes(state === "unknown" ? 1 : 2);
    } finally { owner.dispose(); }
  });

  test.each(["busy", "unknown"] as const)("a dispatched read may settle %s while hidden without cancellation or replay", async state => {
    vi.useFakeTimers();
    const pending = deferred<SpatialSemanticRecordNeighborhoodV2>();
    const query = vi.fn().mockReturnValueOnce(pending.promise).mockResolvedValue(page(1));
    const { owner } = feedbackHarness(query);
    try {
      owner.sync(context(1));
      await vi.advanceTimersByTimeAsync(0);
      const signal = query.mock.calls[0]![0].signal;
      owner.sync({ ...context(1), active: false });
      expect(signal.aborted).toBe(false);
      pending.reject(state === "busy" ? new SpatialRelevanceQueryBusy() : new DOMException("Read interrupted", "AbortError"));
      await vi.advanceTimersByTimeAsync(20_000);
      expect(query).toHaveBeenCalledOnce();
      owner.sync(context(1));
      await vi.advanceTimersByTimeAsync(0);
      expect(query).toHaveBeenCalledTimes(state === "unknown" ? 1 : 2);
    } finally { owner.dispose(); }
  });

  test("hidden views defer catalogs and unchanged active snapshots reuse them", async () => {
    const list = vi.fn(async () => recordCatalog);
    const records = domainOperations(list);
    const query = vi.fn(async () => page(1));
    const { owner } = feedbackHarness(query, { domainRecords: () => records });
    try {
      owner.sync({ ...context(1), active: false });
      await flushPromises();
      expect(list).not.toHaveBeenCalled();
      expect(query).not.toHaveBeenCalled();
      owner.sync(context(1));
      await flushPromises();
      owner.sync(context(1));
      owner.sync(context(1));
      await flushPromises();
      expect(list).toHaveBeenCalledOnce();
      expect(query).toHaveBeenCalledOnce();
    } finally { owner.dispose(); }
  });

  test("reactivation revalidates a changed focus before a late hidden result can become current", async () => {
    const oldRead = deferred<SpatialSemanticRecordNeighborhoodV2>();
    const currentRead = deferred<SpatialSemanticRecordNeighborhoodV2>();
    const query = vi.fn().mockReturnValueOnce(oldRead.promise).mockReturnValueOnce(currentRead.promise);
    const { owner } = feedbackHarness(query);
    try {
      owner.sync(context(1));
      await flushPromises();
      owner.sync({ ...context(2), active: false });
      oldRead.resolve(page(1));
      await flushPromises();
      expect(query).toHaveBeenCalledOnce();
      owner.sync(context(2));
      expect(query).toHaveBeenCalledTimes(2);
      expect(query.mock.calls[1]![0].conversationRevision).toBe(2);
      expect(owner.freshness).toBe("refreshing");
      currentRead.resolve(page(2));
      await flushPromises();
      expect(owner.neighborhood).toEqual(page(2));
      expect(owner.freshness).toBe("current");
      owner.sync({ ...context(2), active: false });
      owner.sync(context(2));
      await flushPromises();
      expect(query).toHaveBeenCalledTimes(2);
    } finally { owner.dispose(); }
  });

  test.each([true, false])("validates optional score metadata before publishing record projections (%s)", async valid => {
    const projection = page(1);
    const score = {
      value: valid ? "0.64" : "1.0000000000000001", metric: "cosine_similarity" as const,
      rankingSpaceId: "example.space.v1", rankingSpaceDigest: `sha256:${"a".repeat(64)}`,
      scoreSemanticsId: "example.score.v1", scoreSemanticsDigest: `sha256:${"b".repeat(64)}`,
    };
    const scoredProjection = { ...projection, state: "ready" as const, records: [{
      recordTypeId: "example.record.v1", recordId: "record", revision: 1, versionBraneId: "version",
      label: "Record", summary: "Record", updatedAt: "2026-09-27T10:00:00Z", sourceEventSequence: 1,
    }], edges: [{
      sourceBraneId: "brane", targetRecordTypeId: "example.record.v1", targetRecordId: "record",
      targetRevision: 1, kind: "semantic_similarity" as const, score: 1, rank: 1,
      relevanceScores: [score, null],
    }] };
    const { owner } = feedbackHarness(vi.fn().mockResolvedValue(scoredProjection));
    try {
      owner.sync(context(1));
      await flushPromises();
      if (valid) {
        expect(owner.neighborhood?.edges[0]?.relevanceScores).toEqual([score, null]);
        expect(owner.freshness).toBe("current");
      } else {
        expect(owner.neighborhood).toBeNull();
        expect(owner.relevanceState).toBe("unavailable");
      }
    } finally { owner.dispose(); }
  });

  test("retains both semantic lanes across warm view switches and refreshes after corpus invalidation", async () => {
    const session = sessionFixture();
    const queryRecords = vi.fn<SpatialSemanticRecordOperations["queryPagedSpatialSemanticRecordNeighborhood"]>()
      .mockResolvedValue({ ...page(1), focusSessionId: session.summary.sessionId });
    const { owner: records } = feedbackHarness(queryRecords);
    const queryMessages = vi.fn().mockResolvedValue(neighborhoodFixture());
    const candidates = new SpatialCandidateGeneration();
    let active = true;
    const messages = new SpatialNeighborhoodController({
      sessionId: session.summary.sessionId, query: queryMessages,
      candidateGeneration: candidates, queryLane: new SpatialNeighborhoodQueryLane(),
      abortSignal: new AbortController().signal, isActive: () => active,
      isDisposed: () => false,
      getSession: () => session, request: requestFixture,
      onChange: () => records.sync({ ...context(1),
        focus: { sessionId: session.summary.sessionId, conversationRevision: 1 },
        neighborhood: messages.projection,
        neighborhoodFreshness: messages.freshness,
      }),
    });
    try {
      messages.refresh(session);
      await flushPromises();
      expect(queryMessages).toHaveBeenCalledOnce();
      expect(queryRecords).toHaveBeenCalledOnce();
      expect(records.freshness).toBe("current");
      for (let index = 0; index < 3; index += 1) {
        active = false;
        messages.release();
        active = true;
        messages.prepareActivation();
        messages.refresh(session);
        await flushPromises();
      }
      expect(queryMessages).toHaveBeenCalledOnce();
      expect(queryRecords).toHaveBeenCalledOnce();
      expect(records.freshness).toBe("current");
      active = false;
      messages.release();
      candidates.observeCorpus("changed");
      active = true;
      messages.prepareActivation();
      expect(records.freshness).toBe("refreshing");
      messages.refresh(session);
      await flushPromises();
      expect(queryMessages).toHaveBeenCalledTimes(2);
      expect(queryRecords).toHaveBeenCalledTimes(2);
      expect(records.freshness).toBe("current");
    } finally { messages.dispose(); records.dispose(); candidates.dispose(); }
  });

  test("feedback keeps current cards usable and coalesces updates without cancelling the active read", async () => {
    vi.useFakeTimers();
    const next = deferred<SpatialSemanticRecordNeighborhoodV2>();
    const latest = deferred<SpatialSemanticRecordNeighborhoodV2>();
    const initial = { ...page(1), nextCursor: "older-page" };
    const query = vi.fn<SpatialSemanticRecordOperations["queryPagedSpatialSemanticRecordNeighborhood"]>()
      .mockResolvedValueOnce(initial).mockReturnValueOnce(next.promise).mockReturnValueOnce(latest.promise);
    const { owner, changed, feedback, unsubscribe } = feedbackHarness(query);
    try {
      owner.sync(context(1));
      await vi.advanceTimersByTimeAsync(0);
      changed.mockClear();
      feedback();
      expect(owner.neighborhood).toBe(initial);
      expect(owner.freshness).toBe("current");
      expect(owner.relevanceState).toBe("complete");
      expect(changed).not.toHaveBeenCalled();
      expect(await owner.loadMoreDomainRecordNeighborhood()).toBe(false);
      feedback();
      feedback();
      expect(query).toHaveBeenCalledTimes(2);
      expect(query.mock.calls[1]![0].signal?.aborted).toBe(false);
      next.resolve(page(1));
      await vi.advanceTimersByTimeAsync(0);
      expect(query).toHaveBeenCalledTimes(3);
      expect(owner.freshness).toBe("current");
      expect(owner.neighborhood).toBe(initial);
      expect(changed).not.toHaveBeenCalled();
      latest.resolve(page(1));
      await vi.advanceTimersByTimeAsync(0);
      expect(changed.mock.calls).toEqual([["result"]]);
      await vi.advanceTimersByTimeAsync(60_000);
      expect(query).toHaveBeenCalledTimes(3);
      expect(owner.freshness).toBe("current");
      owner.dispose();
      feedback();
      expect(unsubscribe).toHaveBeenCalledOnce();
      expect(query).toHaveBeenCalledTimes(3);
    } finally { owner.dispose(); }
  });

  test("feedback admission delay blocks old pagination until the replacement ranking arrives", async () => {
    vi.useFakeTimers();
    const next = deferred<SpatialSemanticRecordNeighborhoodV2>();
    const initial = { ...page(1), nextCursor: "older-page" };
    const query = vi.fn<SpatialSemanticRecordOperations["queryPagedSpatialSemanticRecordNeighborhood"]>()
      .mockResolvedValueOnce(initial).mockRejectedValueOnce(new SpatialRelevanceQueryBusy())
      .mockReturnValueOnce(next.promise);
    const { owner, feedback, changed } = feedbackHarness(query);
    try {
      owner.sync(context(1));
      await vi.advanceTimersByTimeAsync(0);
      changed.mockClear();
      feedback();
      await vi.advanceTimersByTimeAsync(0);
      expect(owner.freshness).toBe("current");
      expect(owner.neighborhood).toBe(initial);
      expect(owner.hasDomainRecordContinuation()).toBe(false);
      expect(await owner.loadMoreDomainRecordNeighborhood()).toBe(false);
      expect(query).toHaveBeenCalledTimes(2);
      feedback();
      await vi.advanceTimersByTimeAsync(2_000);
      expect(query).toHaveBeenCalledTimes(3);
      expect(query.mock.calls[2]![0].cursor).toBeUndefined();
      expect(await owner.loadMoreDomainRecordNeighborhood()).toBe(false);
      next.resolve(initial);
      await vi.advanceTimersByTimeAsync(0);
      expect(owner.hasDomainRecordContinuation()).toBe(true);
      expect(changed.mock.calls).toEqual([["result"]]);
      await vi.advanceTimersByTimeAsync(60_000);
      expect(query).toHaveBeenCalledTimes(3);
    } finally { owner.dispose(); }
  });

  test("feedback waiting for a continuation discards that old page and starts one replacement read", async () => {
    vi.useFakeTimers();
    const continuation = deferred<SpatialSemanticRecordNeighborhoodV2>();
    const refreshed = deferred<SpatialSemanticRecordNeighborhoodV2>();
    const initial = { ...page(1), nextCursor: "older-page" };
    const query = vi.fn<SpatialSemanticRecordOperations["queryPagedSpatialSemanticRecordNeighborhood"]>()
      .mockResolvedValueOnce(initial).mockReturnValueOnce(continuation.promise).mockReturnValueOnce(refreshed.promise);
    const { owner, feedback, changed } = feedbackHarness(query);
    try {
      owner.sync(context(1));
      await vi.advanceTimersByTimeAsync(0);
      changed.mockClear();
      const loading = owner.loadMoreDomainRecordNeighborhood();
      expect(query.mock.calls[1]![0].cursor).toBe("older-page");
      feedback();
      feedback();
      expect(query).toHaveBeenCalledTimes(2);
      expect(query.mock.calls[1]![0].signal?.aborted).toBe(false);
      continuation.resolve(page(1));
      expect(await loading).toBe(false);
      expect(owner.neighborhood).toBe(initial);
      expect(owner.freshness).toBe("current");
      expect(changed).not.toHaveBeenCalled();
      expect(query).toHaveBeenCalledTimes(3);
      expect(query.mock.calls[2]![0].cursor).toBeUndefined();
      refreshed.resolve(page(1));
      await vi.advanceTimersByTimeAsync(0);
      expect(owner.freshness).toBe("current");
    } finally { owner.dispose(); }
  });

  test.each(["authorization", "context", "catalog"] as const)("%s changes fence background feedback results", async (invalidation) => {
    vi.useFakeTimers();
    const next = deferred<SpatialSemanticRecordNeighborhoodV2>();
    const replacement = deferred<SpatialSemanticRecordNeighborhoodV2>();
    const catalog = deferred<DomainRecordTypeCatalog>();
    let catalogRevision = 1;
    const list = vi.fn().mockResolvedValueOnce(recordCatalog).mockReturnValue(catalog.promise);
    const records = domainOperations(list);
    const initial = page(1);
    const query = vi.fn<SpatialSemanticRecordOperations["queryPagedSpatialSemanticRecordNeighborhood"]>()
      .mockResolvedValueOnce(initial).mockReturnValueOnce(next.promise).mockReturnValueOnce(replacement.promise);
    const { owner, feedback, authorization } = feedbackHarness(query, {
      domainRecords: () => records, catalogRevision: () => catalogRevision,
    });
    try {
      owner.sync(context(1));
      await vi.advanceTimersByTimeAsync(0);
      feedback();
      feedback();
      if (invalidation === "authorization") authorization();
      else if (invalidation === "context") owner.sync(context(2));
      else {
        catalogRevision += 1;
        owner.sync(context(1));
      }
      expect(query.mock.calls[1]![0].signal?.aborted).toBe(true);
      expect(owner.freshness).toBe("refreshing");
      next.resolve(page(1));
      await vi.advanceTimersByTimeAsync(0);
      expect(owner.neighborhood).toBe(initial);
      expect(owner.freshness).toBe("refreshing");
      if (invalidation === "catalog") {
        authorization();
        expect(query).toHaveBeenCalledTimes(2);
        catalog.resolve(emptyCatalog);
        await vi.advanceTimersByTimeAsync(0);
        expect(owner.neighborhood).toBeNull();
        expect(owner.freshness).toBe("unavailable");
      } else {
        replacement.resolve(page(invalidation === "context" ? 2 : 1));
        await vi.advanceTimersByTimeAsync(0);
        expect(owner.freshness).toBe("current");
        expect(query).toHaveBeenCalledTimes(3);
      }
    } finally { owner.dispose(); }
  });

  test("failed background reads remain visible and queued feedback does not replay an uncertain read", async () => {
    vi.useFakeTimers();
    const next = deferred<SpatialSemanticRecordNeighborhoodV2>();
    const query = vi.fn<SpatialSemanticRecordOperations["queryPagedSpatialSemanticRecordNeighborhood"]>()
      .mockResolvedValueOnce(page(1)).mockReturnValueOnce(next.promise);
    const { owner, feedback } = feedbackHarness(query);
    try {
      owner.sync(context(1));
      await vi.advanceTimersByTimeAsync(0);
      feedback();
      feedback();
      next.reject(new SpatialRelevanceQueryError("indexing_needs_attention", "Unconfirmed"));
      await vi.advanceTimersByTimeAsync(0);
      expect(owner.freshness).toBe("degraded");
      expect(owner.relevanceState).toBe("indexing_needs_attention");
      await vi.advanceTimersByTimeAsync(60_000);
      expect(query).toHaveBeenCalledTimes(2);
    } finally { owner.dispose(); }
  });

  test.each(["partial", "unavailable"] as const)("coalescing preserves known %s federation results", async (federationState) => {
    vi.useFakeTimers();
    const next = deferred<SpatialRelevanceRecordNeighborhoodV1>();
    const latest = deferred<SpatialSemanticRecordNeighborhoodV2>();
    const query = vi.fn<SpatialSemanticRecordOperations["queryPagedSpatialSemanticRecordNeighborhood"]>()
      .mockResolvedValueOnce(page(1)).mockReturnValueOnce(next.promise).mockReturnValueOnce(latest.promise);
    const { owner, feedback, changed } = feedbackHarness(query);
    try {
      owner.sync(context(1));
      await vi.advanceTimersByTimeAsync(0);
      changed.mockClear();
      feedback();
      feedback();
      next.resolve({
        schemaId: SPATIAL_RELEVANCE_RECORD_NEIGHBORHOOD_SCHEMA_ID, state: "empty",
        federationState, focusSessionId: "session", focusTurnId: null, projectionIdentity: "failure",
        providerId: RELEVANCE_FEDERATION_PROVIDER_ID,
        providerPluginId: RELEVANCE_FEDERATION_PROVIDER_PLUGIN_ID,
        providerCapabilityName: RELEVANCE_QUERY_CAPABILITY,
        candidateSnapshotTruncated: false, nextCursor: null, records: [], edges: [],
      });
      await vi.advanceTimersByTimeAsync(0);
      expect(owner.relevanceState).toBe(federationState);
      expect(changed).toHaveBeenCalledWith("result");
      latest.resolve(page(1));
      await vi.advanceTimersByTimeAsync(0);
      expect(owner.relevanceState).toBe("complete");
    } finally { owner.dispose(); }
  });

  test("allows canonical presentation after a slow successful federation without replaying it", async () => {
    vi.useFakeTimers();
    const pending = deferred<SpatialSemanticRecordNeighborhoodV2>();
    const query = vi.fn<SpatialSemanticRecordOperations["queryPagedSpatialSemanticRecordNeighborhood"]>(() => pending.promise);
    const records = domainOperations();
    const owner = new SpatialRecordNeighborhood({
      domainRecords: () => records,
      semanticRecords: () => semantic,
    }, vi.fn());
    const semantic: SpatialSemanticRecordOperations = {
      queryPagedSpatialSemanticRecordNeighborhood: query,
      querySpatialSemanticRecordNeighborhood: async () => { throw new Error("Unexpected v1 query"); },
    };
    owner.mount(document.createElement("div"), document.createElement("section"), document.createElement("section"), vi.fn());
    try {
      owner.sync(context(1));
      await vi.advanceTimersByTimeAsync(21_000);
      expect(query).toHaveBeenCalledOnce();
      expect(query.mock.calls[0]![0].signal?.aborted).toBe(false);
      pending.resolve(page(1));
      await vi.advanceTimersByTimeAsync(0);
      expect(owner.freshness).toBe("current");
      expect(owner.relevanceState).toBe("complete");
      await vi.advanceTimersByTimeAsync(60_000);
      expect(query).toHaveBeenCalledOnce();
      query.mockImplementation(({ signal }) => new Promise((_resolve, reject) => {
        signal?.addEventListener("abort", () => reject(new DOMException("Read expired", "AbortError")), { once: true });
      }));
      owner.sync(context(2));
      await vi.advanceTimersByTimeAsync(45_000);
      expect(query.mock.calls[1]![0].signal?.aborted).toBe(true);
      expect(owner.relevanceState).toBe("unavailable");
      await vi.advanceTimersByTimeAsync(60_000);
      expect(query).toHaveBeenCalledTimes(2);
    } finally { owner.dispose(); }
  });

  test("an empty record catalog never queries the conversation federation; plugin changes reopen and close the lane", async () => {
    vi.useFakeTimers();
    let catalog = emptyCatalog;
    let revision = 1;
    const records = domainOperations(async () => catalog);
    const pending = deferred<SpatialSemanticRecordNeighborhoodV2>();
    const query = vi.fn(() => pending.promise);
    const semantic: SpatialSemanticRecordOperations = {
      queryPagedSpatialSemanticRecordNeighborhood: query,
      querySpatialSemanticRecordNeighborhood: async () => { throw new Error("Unexpected v1 query"); },
    };
    const owner = new SpatialRecordNeighborhood({
      domainRecords: () => records, semanticRecords: () => semantic, catalogRevision: () => revision,
    }, vi.fn());
    owner.mount(document.createElement("div"), document.createElement("section"), document.createElement("section"), vi.fn());
    try {
      owner.sync(context(1));
      await vi.advanceTimersByTimeAsync(0);
      owner.sync(context(2, "refreshing"));
      owner.sync(context(2));
      owner.invalidateDomainRecordProjection();
      await vi.advanceTimersByTimeAsync(20_000);
      expect(query).not.toHaveBeenCalled();
      expect(owner.relevanceState).toBe("idle");

      catalog = recordCatalog;
      revision += 1;
      owner.sync(context(2));
      await vi.advanceTimersByTimeAsync(0);
      expect(query).toHaveBeenCalledOnce();

      catalog = emptyCatalog;
      revision += 1;
      owner.sync(context(2));
      await vi.advanceTimersByTimeAsync(0);
      pending.resolve(page(2));
      await vi.advanceTimersByTimeAsync(0);
      expect(owner.neighborhood).toBeNull();
      expect(owner.relevanceState).toBe("idle");
      expect(query).toHaveBeenCalledOnce();
    } finally { owner.dispose(); }
  });

  test("pending indexing stays quiet, preserves a known problem, and never retries an uncertain read", async () => {
    vi.useFakeTimers();
    const records = domainOperations();
    const query = vi.fn().mockRejectedValue(new SpatialRelevanceIndexingPending());
    const semantic: SpatialSemanticRecordOperations = {
      queryPagedSpatialSemanticRecordNeighborhood: query,
      querySpatialSemanticRecordNeighborhood: async () => { throw new Error("Unexpected v1 query"); },
    };
    const owner = new SpatialRecordNeighborhood({
      domainRecords: () => records, semanticRecords: () => semantic,
    }, vi.fn());
    owner.mount(document.createElement("div"), document.createElement("section"), document.createElement("section"), vi.fn());
    try {
      owner.sync(context(1));
      await vi.advanceTimersByTimeAsync(6_000);
      expect(query).toHaveBeenCalledTimes(4);
      expect(owner.relevanceState).toBe("idle");
      expect(owner.freshness).toBe("refreshing");
      query.mockResolvedValueOnce(page(1));
      await vi.advanceTimersByTimeAsync(2_000);
      expect(owner.freshness).toBe("current");

      query.mockRejectedValue(new SpatialRelevanceQueryError("indexing_needs_attention", "Unconfirmed"));
      owner.sync(context(2));
      await vi.advanceTimersByTimeAsync(20_000);
      expect(query).toHaveBeenCalledTimes(6);
      expect(owner.relevanceState).toBe("indexing_needs_attention");
      query.mockRejectedValue(new SpatialRelevanceIndexingPending());
      owner.invalidateDomainRecordProjection();
      await vi.advanceTimersByTimeAsync(4_000);
      expect(owner.relevanceState).toBe("indexing_needs_attention");
      query.mockResolvedValueOnce(page(2));
      await vi.advanceTimersByTimeAsync(2_000);
      expect(owner.relevanceState).toBe("complete");

      query.mockRejectedValue(new Error("Response lost"));
      owner.sync(context(3));
      await vi.advanceTimersByTimeAsync(0);
      const calls = query.mock.calls.length;
      await vi.advanceTimersByTimeAsync(20_000);
      expect(query).toHaveBeenCalledTimes(calls);
      expect(owner.relevanceState).toBe("unavailable");
      query.mockRejectedValue(new SpatialRelevanceIndexingPending());
      owner.invalidateDomainRecordProjection();
      await vi.advanceTimersByTimeAsync(0);
      owner.dispose();
      await vi.advanceTimersByTimeAsync(20_000);
      expect(query).toHaveBeenCalledTimes(calls + 1);
    } finally { owner.dispose(); }
  });

  test("backs off through prolonged undispatched contention, recovers quietly and stops after disposal", async () => {
    vi.useFakeTimers();
    const records = domainOperations();
    const query = vi.fn().mockRejectedValueOnce(new SpatialRelevanceQueryBusy())
      .mockResolvedValueOnce(page(1));
    const semantic: SpatialSemanticRecordOperations = {
      queryPagedSpatialSemanticRecordNeighborhood: query,
      querySpatialSemanticRecordNeighborhood: async () => { throw new Error("Unexpected v1 query"); },
    };
    const owner = new SpatialRecordNeighborhood({
      domainRecords: () => records, semanticRecords: () => semantic,
    }, vi.fn());
    owner.mount(document.createElement("div"), document.createElement("section"), document.createElement("section"), vi.fn());
    try {
      owner.sync(context(1));
      await vi.advanceTimersByTimeAsync(0);
      expect(query).toHaveBeenCalledOnce();
      expect(owner.freshness).toBe("refreshing");
      await vi.advanceTimersByTimeAsync(2_000);
      expect(query).toHaveBeenCalledTimes(2);
      expect(owner.freshness).toBe("current");

      query.mockRejectedValue(new SpatialRelevanceQueryBusy());
      owner.sync(context(2));
      await vi.advanceTimersByTimeAsync(20_000);
      expect(query).toHaveBeenCalledTimes(6);
      expect(owner.freshness).toBe("refreshing");
      expect(owner.relevanceState).not.toBe("unavailable");
      query.mockResolvedValue(page(1));
      await vi.advanceTimersByTimeAsync(10_000);
      expect(query).toHaveBeenCalledTimes(7);
      expect(owner.freshness).toBe("current");
      query.mockRejectedValue(new SpatialRelevanceQueryBusy());
      owner.sync(context(3));
      await vi.advanceTimersByTimeAsync(0);
      owner.dispose();
      await vi.advanceTimersByTimeAsync(20_000);
      expect(query).toHaveBeenCalledTimes(8);
    } finally { owner.dispose(); }
  });

  test("defers optional record queries through an active turn and reads the final focus once", async () => {
    vi.useFakeTimers();
    const query = vi.fn<SpatialSemanticRecordOperations["queryPagedSpatialSemanticRecordNeighborhood"]>(async () => page(4));
    const records = domainOperations();
    const semantic: SpatialSemanticRecordOperations = {
      queryPagedSpatialSemanticRecordNeighborhood: query,
      querySpatialSemanticRecordNeighborhood: async () => { throw new Error("Unexpected v1 query"); },
    };
    const owner = new SpatialRecordNeighborhood({
      domainRecords: () => records, semanticRecords: () => semantic,
    }, vi.fn());
    owner.mount(document.createElement("div"), document.createElement("section"), document.createElement("section"), vi.fn());
    try {
      for (const revision of [1, 2, 3]) {
        owner.sync({ ...context(revision, "refreshing"), turnActive: true });
        await vi.advanceTimersByTimeAsync(10_000);
        expect(query).not.toHaveBeenCalled();
      }
      owner.sync({ ...context(4), turnActive: false });
      await vi.advanceTimersByTimeAsync(0);
      expect(query).toHaveBeenCalledOnce();
      expect(query.mock.calls[0]?.[0]).toMatchObject({ conversationRevision: 4 });
      expect(owner.freshness).toBe("current");
      owner.sync({ ...context(4), turnActive: false });
      await vi.advanceTimersByTimeAsync(10_000);
      expect(query).toHaveBeenCalledOnce();
    } finally { owner.dispose(); }
  });

  test("pauses only undispatched retry admission during a turn and resumes on its settled snapshot", async () => {
    vi.useFakeTimers();
    const query = vi.fn().mockRejectedValueOnce(new SpatialRelevanceQueryBusy()).mockResolvedValue(page(3));
    const semantic: SpatialSemanticRecordOperations = {
      queryPagedSpatialSemanticRecordNeighborhood: query,
      querySpatialSemanticRecordNeighborhood: async () => { throw new Error("Unexpected v1 query"); },
    };
    const records = domainOperations();
    const owner = new SpatialRecordNeighborhood({
      domainRecords: () => records, semanticRecords: () => semantic,
    }, vi.fn());
    owner.mount(document.createElement("div"), document.createElement("section"), document.createElement("section"), vi.fn());
    try {
      owner.sync(context(1));
      await vi.advanceTimersByTimeAsync(0);
      expect(query).toHaveBeenCalledOnce();
      owner.sync({ ...context(2, "refreshing"), turnActive: true });
      await vi.advanceTimersByTimeAsync(60_000);
      expect(query).toHaveBeenCalledOnce();
      owner.sync({ ...context(3), turnActive: false });
      await vi.advanceTimersByTimeAsync(0);
      expect(query).toHaveBeenCalledTimes(2);
      expect(owner.freshness).toBe("current");
    } finally { owner.dispose(); }
  });

  test("a catalog completing after disposal cannot start a query or publish", async () => {
    const catalog = deferred<DomainRecordTypeCatalog>();
    const records = domainOperations(() => catalog.promise);
    const query = vi.fn(async () => page(1));
    const semantic: SpatialSemanticRecordOperations = {
      queryPagedSpatialSemanticRecordNeighborhood: query,
      querySpatialSemanticRecordNeighborhood: async () => { throw new Error("Unexpected v1 query"); },
    };
    const changed = vi.fn();
    const unsubscribe = vi.fn();
    const owner = new SpatialRecordNeighborhood({
      domainRecords: () => records, semanticRecords: () => semantic,
      subscribeRelevanceAuthorizationInvalidation: () => ({ dispose: unsubscribe }),
    }, changed);
    owner.mount(document.createElement("div"), document.createElement("section"), document.createElement("section"), vi.fn());
    owner.sync(context(1));
    owner.dispose();
    catalog.resolve(emptyCatalog);
    await catalog.promise;
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(query).not.toHaveBeenCalled();
    expect(changed).not.toHaveBeenCalled();
    expect(unsubscribe).toHaveBeenCalledOnce();
  });

  test("refresh invalidation rejects the old exact query, and disposal rejects its replacement", async () => {
    const pending = [deferred<SpatialSemanticRecordNeighborhoodV2>(), deferred<SpatialSemanticRecordNeighborhoodV2>()];
    const requests: SpatialSemanticRecordPagedQueryOptions[] = [];
    const records = domainOperations();
    const query = vi.fn((request: SpatialSemanticRecordPagedQueryOptions) => {
      requests.push(request);
      return pending[requests.length - 1]!.promise;
    });
    const semantic: SpatialSemanticRecordOperations = {
      queryPagedSpatialSemanticRecordNeighborhood: query,
      querySpatialSemanticRecordNeighborhood: async () => { throw new Error("Unexpected v1 query"); },
    };
    const changed = vi.fn();
    const owner = new SpatialRecordNeighborhood({
      domainRecords: () => records, semanticRecords: () => semantic,
    }, changed);
    owner.mount(document.createElement("div"), document.createElement("section"), document.createElement("section"), vi.fn());
    try {
      owner.sync(context(1));
      await vi.waitFor(() => expect(query).toHaveBeenCalledOnce());
      owner.sync(context(2, "refreshing"));
      expect(requests[0]?.signal?.aborted).toBe(true);
      expect(owner.freshness).toBe("refreshing");
      expect(query).toHaveBeenCalledTimes(2);
      pending[0]!.resolve(page(1));
      await pending[0]!.promise;
      expect(owner.neighborhood).toBeNull();
      expect(changed).not.toHaveBeenCalledWith("result");
      owner.sync(context(2));
      expect(query).toHaveBeenCalledTimes(2);
      expect(requests[1]).toMatchObject({ conversationRevision: 2, presentationAnchorBraneId: "brane" });
      owner.dispose();
      expect(requests[1]?.signal?.aborted).toBe(true);
      changed.mockClear();
      pending[1]!.resolve(page(2));
      await pending[1]!.promise;
      await new Promise((resolve) => setTimeout(resolve, 0));
      expect(owner.neighborhood).toBeNull();
      expect(changed).not.toHaveBeenCalled();
    } finally {
      owner.dispose();
    }
  });
});
