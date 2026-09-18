import { afterEach, describe, expect, test, vi } from "vitest";
import type { DomainRecordOperations, DomainRecordTypeCatalog } from "../../../contracts/records/domainRecords";
import {
  SPATIAL_LOCAL_LEXICAL_PLUGIN_ID,
  SPATIAL_LOCAL_LEXICAL_RECORD_V2_PROVIDER_ID,
  SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_CAPABILITY,
  SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_V2_SCHEMA_ID,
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
function domainOperations(list = async () => emptyCatalog): DomainRecordOperations {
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
  afterEach(() => { document.body.replaceChildren(); vi.restoreAllMocks(); });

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
