import { afterEach, describe, expect, test, vi } from "vitest";
import type { DomainRecordOperations, DomainRecordTypeCatalog } from "../../../contracts/records/domainRecords";
import {
  SPATIAL_LOCAL_LEXICAL_PLUGIN_ID,
  SPATIAL_LOCAL_LEXICAL_RECORD_V2_PROVIDER_ID,
  SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_CAPABILITY,
  SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_V2_SCHEMA_ID,
  SpatialRelevanceQueryBusy,
  SpatialRelevanceIndexingPending,
  SpatialRelevanceQueryError,
  type SpatialSemanticRecordNeighborhoodV2,
  type SpatialSemanticRecordOperations,
  type SpatialSemanticRecordPagedQueryOptions,
} from "../../../contracts/relevance/spatial";
import { SpatialRecordNeighborhood } from "./neighborhood";

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((finish) => { resolve = finish; });
  return { promise, resolve };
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

describe("record neighborhood lifetime", () => {
  afterEach(() => { document.body.replaceChildren(); vi.restoreAllMocks(); vi.useRealTimers(); });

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
    owner.mount(document.createElement("div"), document.createElement("section"));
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
    owner.mount(document.createElement("div"), document.createElement("section"));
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
    owner.mount(document.createElement("div"), document.createElement("section"));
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

  test("defers only undispatched reads, recovers quietly and stops after disposal or repeated contention", async () => {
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
    owner.mount(document.createElement("div"), document.createElement("section"));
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
      expect(owner.freshness).toBe("degraded");
      owner.sync(context(3));
      await vi.advanceTimersByTimeAsync(0);
      owner.dispose();
      await vi.advanceTimersByTimeAsync(20_000);
      expect(query).toHaveBeenCalledTimes(7);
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
    owner.mount(document.createElement("div"), document.createElement("section"));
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
    owner.mount(document.createElement("div"), document.createElement("section"));
    try {
      owner.sync(context(1));
      await vi.waitFor(() => expect(query).toHaveBeenCalledOnce());
      owner.sync(context(2, "refreshing"));
      expect(requests[0]?.signal?.aborted).toBe(true);
      expect(owner.freshness).toBe("refreshing");
      expect(query).toHaveBeenCalledOnce();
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
