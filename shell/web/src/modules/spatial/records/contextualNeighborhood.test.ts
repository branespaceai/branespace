import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import type { DomainRecordOperations, DomainRecordType } from "../../../contracts/records/domainRecords";
import type { PluginViewOperations } from "../../../contracts/plugins/pluginViews";
import {
  RELEVANCE_FEDERATION_PROVIDER_ID,
  RELEVANCE_FEDERATION_PROVIDER_PLUGIN_ID,
  RELEVANCE_QUERY_CAPABILITY,
  SPATIAL_RELEVANCE_RECORD_NEIGHBORHOOD_SCHEMA_ID,
  type SpatialRelevanceRecordNeighborhoodV1,
  type SpatialSemanticRecordOperations,
} from "../../../contracts/relevance/spatial";

const contextual = vi.hoisted(() => ({
  open: vi.fn(async (_subject: unknown) => true),
  offer: vi.fn(async (_subject: unknown, stillEligible: () => boolean) => stillEligible()),
  hasView: vi.fn((_reference: unknown) => true),
  refreshCatalog: vi.fn(async () => {}),
  invalidate: vi.fn(),
  refreshResultAssessments: vi.fn(),
  setConversation: vi.fn(),
  setFileSources: vi.fn(),
  dispose: vi.fn(),
}));
vi.mock("../../../host/contextualViews/ContextualPluginViewHost", () => ({
  ContextualPluginViewHost: class {
    open = contextual.open;
    offer = contextual.offer;
    hasView = contextual.hasView;
    refreshCatalog = contextual.refreshCatalog;
    invalidate = contextual.invalidate;
    refreshResultAssessments = contextual.refreshResultAssessments;
    setConversation = contextual.setConversation;
    setFileSources = contextual.setFileSources;
    dispose = contextual.dispose;
  },
}));

import { SpatialRecordNeighborhood } from "./neighborhood";

const recordType: DomainRecordType = {
  declaringPluginId: "example.records", recordTypeId: "example.record.v1",
  declarationDigest: `sha256:${"a".repeat(64)}`, stableBraneType: "example.record",
  versionBraneType: "example.record.version", hasVersionRelationType: "example.record.has_version",
  recordSchemaId: "example.record.schema.v1", fields: [], references: [], presentations: [],
};
const record = {
  recordTypeId: recordType.recordTypeId, recordId: "record-id", revision: 4,
  versionBraneId: "version-id", label: "Customer forecast", summary: "Current estimate",
  updatedAt: "2026-09-25T10:00:00Z", sourceEventSequence: 12,
  relevance: {
    sourcePluginId: recordType.declaringPluginId, authorityId: "selected-authority",
    authorityScopeDigest: `sha256:${"c".repeat(64)}`,
    facetId: "example.facet", facetDeclarationDigest: `sha256:${"b".repeat(64)}`,
    federatedRank: 1, providers: [],
  },
};
const identity = `domain-record:${record.recordTypeId}:${record.recordId}:${record.revision}`;
const result: SpatialRelevanceRecordNeighborhoodV1 = {
  schemaId: SPATIAL_RELEVANCE_RECORD_NEIGHBORHOOD_SCHEMA_ID,
  state: "ready", federationState: "complete", focusSessionId: "session", focusTurnId: null,
  projectionIdentity: "projection-1", providerId: RELEVANCE_FEDERATION_PROVIDER_ID,
  providerPluginId: RELEVANCE_FEDERATION_PROVIDER_PLUGIN_ID,
  providerCapabilityName: RELEVANCE_QUERY_CAPABILITY, candidateSnapshotTruncated: false,
  nextCursor: null, records: [record], edges: [{
    sourceBraneId: "message", targetRecordTypeId: record.recordTypeId,
    targetRecordId: record.recordId, targetRevision: record.revision,
    kind: "semantic_similarity", score: 1, rank: 1,
  }],
};
const owners: SpatialRecordNeighborhood[] = [];

function context(sessionId = "session", conversationRevision = 1) {
  return {
    active: true,
    focus: { sessionId, conversationRevision }, neighborhood: null,
    neighborhoodFreshness: "current" as const,
    items: [{ id: "message", braneId: "message", type: "conversation.message", role: "user" as const,
      title: "Question", summary: "Question", element: document.createElement("article"),
      target: { sessionId, turnId: "turn", messageBraneId: "message" } }],
  };
}

function harness(eligible?: (identity: string) => Promise<boolean>, stillEligible = () => true,
  type = recordType) {
  let feedback!: () => void;
  let authorization!: (reason?: "index" | "authorization") => void;
  let revision = 1;
  const unexpected = async () => { throw new Error("Unexpected record mutation"); };
  const records: DomainRecordOperations = {
    listDomainRecordTypes: async () => ({ schemaVersion: 1, recordTypes: [type] }),
    queryDomainRecords: unexpected, readDomainRecord: unexpected, createDomainRecord: unexpected,
    replaceDomainRecord: unexpected, tombstoneDomainRecord: unexpected,
  };
  const query = vi.fn<SpatialSemanticRecordOperations["queryPagedSpatialSemanticRecordNeighborhood"]>()
    .mockResolvedValue(result);
  const semantic: SpatialSemanticRecordOperations = {
    queryPagedSpatialSemanticRecordNeighborhood: query,
    querySpatialSemanticRecordNeighborhood: unexpected,
  };
  const views = {} as PluginViewOperations;
  const owner = new SpatialRecordNeighborhood({
    domainRecords: () => records, pluginViews: () => views,
    semanticRecords: () => semantic, catalogRevision: () => revision,
    subscribeFeedbackInvalidation(listener) { feedback = listener; return { dispose() {} }; },
    subscribeRelevanceAuthorizationInvalidation(listener) { authorization = listener; return { dispose() {} }; },
  }, (change) => { if (change === "result") owner.rebuildDomainRecordIndex(); }, eligible, stillEligible);
  owners.push(owner);
  owner.mount(document.createElement("div"), document.createElement("section"), document.createElement("section"), vi.fn());
  return { owner, query, feedback: () => feedback(), authorization: (reason?: "index" | "authorization") => authorization(reason),
    changeCatalog: () => { revision += 1; owner.sync(context()); } };
}

describe("contextual record particles", () => {
  beforeEach(() => { vi.clearAllMocks(); contextual.hasView.mockReturnValue(true); });
  afterEach(() => { for (const owner of owners.splice(0)) owner.dispose(); document.body.replaceChildren(); });

  test("opens custom-only records with the exact canonical subject and source authority", async () => {
    const { owner } = harness();
    owner.sync(context());
    await vi.waitFor(() => expect(owner.targets.size).toBe(1));
    expect(owner.supportsInteractive(identity)).toBe(true);
    expect(contextual.setConversation).toHaveBeenLastCalledWith("session");
    expect(contextual.setFileSources).toHaveBeenLastCalledWith(true, [], 1);
    const trigger = document.createElement("button");
    expect(await owner.open(identity, trigger)).toBe(true);
    expect(contextual.open).toHaveBeenCalledWith({
      reference: recordType, recordId: record.recordId, observedRevision: 4,
      versionBraneId: "version-id", authorityId: "selected-authority", title: "Customer forecast", trigger,
      authorityScopeDigest: record.relevance.authorityScopeDigest,
    });
  });

  test("reconciles settings refreshes without discarding frames and fences authorization changes", async () => {
    const { owner, query, feedback, authorization, changeCatalog } = harness();
    owner.sync(context());
    await vi.waitFor(() => expect(owner.targets.size).toBe(1));
    await owner.openInteractive(identity);
    contextual.invalidate.mockClear();
    feedback();
    await vi.waitFor(() => expect(query).toHaveBeenCalledTimes(2));
    expect(contextual.invalidate).not.toHaveBeenCalled();
    expect(contextual.open).toHaveBeenCalledOnce();
    contextual.refreshCatalog.mockClear();
    changeCatalog();
    expect(contextual.invalidate).not.toHaveBeenCalled();
    expect(contextual.refreshCatalog).toHaveBeenCalledOnce();
    expect(owner.supportsInteractive(identity)).toBe(false);
    await vi.waitFor(() => expect(query).toHaveBeenCalledTimes(3));
    for (let n = 0; n < 10; n++) authorization("index");
    expect(contextual.invalidate).not.toHaveBeenCalled();
    expect(contextual.open).toHaveBeenCalledOnce();
    authorization("authorization");
    expect(contextual.invalidate).toHaveBeenCalledOnce();
    owner.sync(context("another-session"));
    expect(contextual.setConversation).toHaveBeenLastCalledWith("another-session");
  });

  test("does not admit custom-only targets when their source renderer is unavailable", async () => {
    contextual.hasView.mockReturnValue(false);
    const { owner, query } = harness();
    owner.sync(context());
    await vi.waitFor(() => expect(query).toHaveBeenCalledOnce());
    expect(owner.targets.size).toBe(0);
    expect(await owner.openInteractive(identity)).toBe(false);
    expect(contextual.open).not.toHaveBeenCalled();
  });

  test("offers only the highest-ranked eligible contextual-only subject with no CRUD reader", async () => {
    const eligible = vi.fn(async () => true);
    const { owner, query } = harness(eligible);
    const lower = { ...record, recordId: "lower", versionBraneId: "lower-version" };
    query.mockResolvedValue({ ...result, records: [lower, record], edges: [
      { ...result.edges[0]!, targetRecordId: "lower", rank: 2 }, result.edges[0]!,
    ] });
    owner.sync(context());
    await vi.waitFor(() => expect(contextual.offer).toHaveBeenCalledOnce());
    expect(contextual.offer.mock.calls[0]![0]).toMatchObject({ recordId: record.recordId, observedRevision: record.revision });
    expect(eligible).toHaveBeenCalledWith(identity);
    expect(contextual.open).not.toHaveBeenCalled();
  });

  test("confirmed hidden feedback prevents an automatic offer while explicit activation remains available", async () => {
    const { owner } = harness(async () => false);
    owner.sync(context());
    await vi.waitFor(() => expect(owner.targets.size).toBe(1));
    expect(contextual.offer).not.toHaveBeenCalled();
    expect(await owner.open(identity)).toBe(true);
    expect(contextual.open).toHaveBeenCalledOnce();
  });

  test("a record with existing CRUD read presentation keeps explicit custom-view activation", async () => {
    const eligible = vi.fn(async () => true);
    const { owner } = harness(eligible, () => true, { ...recordType, presentations: [{
      id: "example.record.read.v1", operation: "read", title: "Record", description: "Read the record", fields: [],
    }] });
    owner.sync(context());
    await vi.waitFor(() => expect(owner.targets.size).toBe(1));
    expect(eligible).not.toHaveBeenCalled();
    expect(contextual.offer).not.toHaveBeenCalled();
    expect(await owner.openInteractive(identity)).toBe(true);
    expect(contextual.open).toHaveBeenCalledOnce();
  });

  test("an eligibility read resolving after conversation replacement cannot offer its previous subject", async () => {
    let resolve!: (eligible: boolean) => void;
    const eligible = vi.fn(() => new Promise<boolean>(done => { resolve = done; }));
    const { owner } = harness(eligible);
    owner.sync(context());
    await vi.waitFor(() => expect(eligible).toHaveBeenCalledOnce());
    owner.sync(context("next-conversation"));
    resolve(true);
    await Promise.resolve(); await Promise.resolve();
    expect(contextual.offer).not.toHaveBeenCalled();
  });

  test.each(["source plugin", "missing scope"] as const)("rejects custom-only provenance with %s mismatch", async (mismatch) => {
    const { owner, query } = harness();
    const { authorityScopeDigest: _scope, ...withoutScope } = record.relevance;
    query.mockResolvedValue({ ...result, records: [{ ...record, relevance: {
      ...(mismatch === "missing scope" ? withoutScope : { ...record.relevance, sourcePluginId: "other.plugin" }),
    } }] });
    owner.sync(context());
    await vi.waitFor(() => expect(query).toHaveBeenCalledOnce());
    expect(owner.targets.size).toBe(0);
    expect(await owner.openInteractive(identity)).toBe(false);
    expect(contextual.open).not.toHaveBeenCalled();
  });
});
