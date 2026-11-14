import { describe, expect, test, vi } from "vitest";

import { ApiClientError } from "../transport/apiClient";
import {
  createRelevanceSemanticRecordOperations,
  queryRelevanceSemanticRecordNeighborhood,
} from "./relevanceSemanticRecordClient";
import { parseFederation } from "./relevanceSemanticRecordProtocol";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";
import type { DomainRecordOperations } from "../../contracts/records/domainRecords";
import type {
  DomainRecordAuthority,
  DomainRecordAuthorityKind,
  DomainRecordAuthorityOperations,
} from "../../contracts/records/domainRecordAuthorities";
import { SpatialRelevanceIndexingPending, SpatialRelevanceQueryBusy, SpatialRelevanceQueryError } from "../../contracts/relevance/spatial";

const SESSION_ID = "11111111-1111-4111-8111-111111111111";
const TURN_ID = "22222222-2222-4222-8222-222222222222";
const RECORD_ID = "33333333-3333-4333-8333-333333333333";
const VERSION_ID = "44444444-4444-4444-8444-444444444444";
const DIGEST_A = `sha256:${"a".repeat(64)}`;
const DIGEST_B = `sha256:${"b".repeat(64)}`;
const DIGEST_C = `sha256:${"c".repeat(64)}`;
const DIGEST_D = `sha256:${"d".repeat(64)}`;

describe("trusted relevance semantic-record bridge", () => {
  test("empty ranking retains diagnostics without a second canonical inventory", async () => {
    const value = federation();
    value.results = [];
    const records = recordOperations();
    const authorities = authorityOperations();
    const result = await query(value, records, authorities);
    expect(result.records).toEqual([]);
    expect(result.federationState).toBe("complete");
    expect(records.listDomainRecordTypes).toHaveBeenCalledOnce();
    expect(authorities.listDomainRecordAuthorities).toHaveBeenCalledOnce();
    expect(records.readDomainRecord).not.toHaveBeenCalled();
  });

  test("inspects omitted implicit local authorities before and after canonical reads", async () => {
    const records = recordOperations();
    const authorities = authorityOperations();
    vi.mocked(authorities.listDomainRecordAuthorities).mockResolvedValue({ authorities: [] });
    vi.mocked(authorities.inspectDomainRecordAuthority).mockResolvedValue(authorityProjection());
    const post = vi.fn<TrustedRouteClient["post"]>().mockResolvedValue(federation());
    const result = await queryRelevanceSemanticRecordNeighborhood(
      { post } as unknown as TrustedRouteClient, records, authorities,
      { focusSessionId: SESSION_ID },
    );
    expect(result.records).toHaveLength(1);
    expect(authorities.inspectDomainRecordAuthority).toHaveBeenCalledTimes(2);
    expect(authorities.inspectDomainRecordAuthority).toHaveBeenCalledWith({
      pluginId: "ai.example.records", signal: undefined,
    });
    expect(authorities.selectLocalDomainRecordAuthority).not.toHaveBeenCalled();
  });

  test("does not synthesize local authority when exact inspection fails", async () => {
    const records = recordOperations();
    const authorities = authorityOperations();
    vi.mocked(authorities.listDomainRecordAuthorities).mockResolvedValue({ authorities: [] });
    vi.mocked(authorities.inspectDomainRecordAuthority).mockRejectedValue(new Error("unavailable"));
    const post = vi.fn<TrustedRouteClient["post"]>();
    await expect(queryRelevanceSemanticRecordNeighborhood(
      { post } as unknown as TrustedRouteClient, records, authorities,
      { focusSessionId: SESSION_ID },
    )).rejects.toBeInstanceOf(SpatialRelevanceQueryError);
    expect(post).not.toHaveBeenCalled();
    expect(records.readDomainRecord).not.toHaveBeenCalled();
  });

  test("withholds a canonical result if its implicit authority scope changes", async () => {
    const authorities = authorityOperations();
    vi.mocked(authorities.listDomainRecordAuthorities).mockResolvedValue({ authorities: [] });
    vi.mocked(authorities.inspectDomainRecordAuthority)
      .mockResolvedValueOnce(authorityProjection())
      .mockResolvedValueOnce({ ...authorityProjection(), authorityScopeDigest: DIGEST_D });
    const result = await query(federation(), recordOperations(), authorities);
    expect(result.records).toEqual([]);
    expect(result.edges).toEqual([]);
    expect(result.federationState).toBe("unavailable");
  });

  test("rejects an implicit authority response for another plugin before ranking", async () => {
    const authorities = authorityOperations();
    vi.mocked(authorities.listDomainRecordAuthorities).mockResolvedValue({ authorities: [] });
    vi.mocked(authorities.inspectDomainRecordAuthority).mockResolvedValue({
      ...authorityProjection(), pluginId: "ai.example.other",
    });
    const post = vi.fn<TrustedRouteClient["post"]>();
    await expect(queryRelevanceSemanticRecordNeighborhood(
      { post } as unknown as TrustedRouteClient, recordOperations(), authorities,
      { focusSessionId: SESSION_ID },
    )).rejects.toBeInstanceOf(SpatialRelevanceQueryError);
    expect(post).not.toHaveBeenCalled();
  });

  test.each([undefined, null])("preserves unknown record contributions (%s), never inferring cosine from rank or provider", async score => {
    const value = federation();
    if (score !== undefined) Object.assign(value.results[0]!.contributions[0]!, { score_details: score });
    expect((await query(value)).edges[0]).toMatchObject({ score: 1, relevanceScores: [null] });
  });

  test.each(["cosine_similarity", null, undefined])("keeps the provider's raw record score and optional metric (%s)", async metric => {
    const value = federation();
    Object.assign(value.results[0]!.contributions[0]!, { score_details: {
      value: "0.64", ...(metric === undefined ? {} : { metric }),
      ranking_space_id: "example.records.embedding.v1", ranking_space_digest: DIGEST_B,
      score_semantics_id: "example.score.v1", score_semantics_digest: DIGEST_A,
    } });
    const result = await query(value);
    expect(result.edges[0]).toMatchObject({ score: 1, relevanceScores: [{
      value: "0.64", rankingSpaceId: "example.records.embedding.v1", rankingSpaceDigest: DIGEST_B,
      scoreSemanticsId: "example.score.v1", scoreSemanticsDigest: DIGEST_A,
    }] });
    expect(result.edges[0]?.relevanceScores?.[0]?.metric).toBe(metric ?? undefined);
  });

  test.each([
    { ranking_space_id: "other.space" }, { ranking_space_digest: DIGEST_C }, { metric: "cosine" },
    { value: "-1.0000000000000001" }, { value: "0.640" }, { score_semantics_digest: "invalid" },
  ])("rejects record scores outside the exact provider score contract %j", change => {
    const value = federation();
    Object.assign(value.results[0]!.contributions[0]!, { score_details: {
      value: "0.64", metric: "cosine_similarity",
      ranking_space_id: "example.records.embedding.v1", ranking_space_digest: DIGEST_B,
      score_semantics_id: "example.score.v1", score_semantics_digest: DIGEST_A,
      ...change,
    } });
    expect(() => parseFederation(value, 24)).toThrow(/Relevance score/);
  });

  test("recognizes admission refusal without repeating a federation or reading records", async () => {
    for (const [status, detailCode, expected] of [
      [429, "relevance.query_busy", SpatialRelevanceQueryBusy],
      [429, undefined, SpatialRelevanceQueryError],
      [503, "relevance.query_busy", SpatialRelevanceQueryError],
      [425, "relevance.indexing_pending", SpatialRelevanceIndexingPending],
      [425, "relevance.source_refresh_pending", SpatialRelevanceQueryBusy],
      [503, "relevance.source_refresh_pending", SpatialRelevanceQueryError],
      [425, undefined, SpatialRelevanceQueryError],
      [503, "relevance.indexing_pending", SpatialRelevanceQueryError],
    ] as const) {
      const post = vi.fn<TrustedRouteClient["post"]>().mockRejectedValue(
        new ApiClientError("Unavailable", "http", status, detailCode),
      );
      const records = recordOperations();
      const result = queryRelevanceSemanticRecordNeighborhood(
        { post } as unknown as TrustedRouteClient, records, authorityOperations(),
        { focusSessionId: SESSION_ID },
      );
      await expect(result).rejects.toBeInstanceOf(expected);
      expect(post).toHaveBeenCalledOnce();
      expect(records.listDomainRecordTypes).toHaveBeenCalledOnce();
      expect(records.readDomainRecord).not.toHaveBeenCalled();
    }
  });

  test("rereads and verifies canonical records before exposing ranked presentation", async () => {
    const post = vi.fn<TrustedRouteClient["post"]>().mockResolvedValue(
      federation(),
    );
    const domainRecords = recordOperations();
    const authorities = authorityOperations();

    const result = await queryRelevanceSemanticRecordNeighborhood(
      { post } as unknown as TrustedRouteClient,
      domainRecords,
      authorities,
      {
        focusSessionId: SESSION_ID,
        focusTurnId: TURN_ID,
        pageSize: 24,
        presentationAnchorBraneId: "message-brane-1",
        conversationRevision: 99,
      },
    );

    expect(post).toHaveBeenCalledWith(
      "/api/v1/relevance-federations/query",
      {
        body: {
          focus_session_id: SESSION_ID,
          focus_turn_id: TURN_ID,
          max_results: 24,
          source_plugin_ids: ["ai.example.records"],
        },
        signal: undefined,
        maxResponseBytes: 4_194_304,
        errorDetails: { 425: ["relevance.indexing_pending", "relevance.source_refresh_pending"], 429: ["relevance.query_busy"] },
      },
    );
    expect(domainRecords.listDomainRecordTypes).toHaveBeenCalledTimes(2);
    expect(authorities.listDomainRecordAuthorities).toHaveBeenCalledTimes(2);
    expect(domainRecords.readDomainRecord).toHaveBeenCalledWith({
      declaringPluginId: "ai.example.records",
      recordTypeId: "example.record.v1",
      declarationDigest: DIGEST_A,
      recordId: RECORD_ID,
      expectedAuthority: { modeId: "local", settingsRevision: null, scopeDigest: DIGEST_C },
      signal: undefined,
    });
    expect(result).toMatchObject({
      schemaId: "spatial.relevance_record_neighborhood.v1",
      federationState: "complete",
      state: "ready",
      nextCursor: null,
      records: [{
        recordId: RECORD_ID,
        revision: 7,
        versionBraneId: VERSION_ID,
        label: "Canonical label",
        summary: "Canonical summary",
        relevance: {
          sourcePluginId: "ai.example.records",
          authorityId: "ai.example.records/local",
          authorityScopeDigest: DIGEST_C,
          federatedRank: 1,
          providers: [{
            providerId: "ai.branespace.relevance.local_vector",
            providerRank: 1,
          }],
        },
      }],
      edges: [{
        sourceBraneId: "message-brane-1",
        targetRecordId: RECORD_ID,
        targetRevision: 7,
        rank: 1,
        score: 1,
      }],
    });
    expect(vi.mocked(authorities.listDomainRecordAuthorities).mock.invocationCallOrder[0])
      .toBeLessThan(post.mock.invocationCallOrder[0]!);
  });

  test("an empty record catalog never falls back to querying all semantic sources", async () => {
    const post = vi.fn<TrustedRouteClient["post"]>().mockResolvedValue(federation());
    const records = recordOperations();
    vi.mocked(records.listDomainRecordTypes).mockResolvedValue({ schemaVersion: 1, recordTypes: [] });
    await expect(queryRelevanceSemanticRecordNeighborhood(
      { post } as unknown as TrustedRouteClient, records, authorityOperations(),
      { focusSessionId: SESSION_ID },
    )).rejects.toMatchObject({ outcome: "no_routes" });
    expect(post).not.toHaveBeenCalled();
    expect(records.readDomainRecord).not.toHaveBeenCalled();
  });

  test("queries each declared record source once without adding conversation sources", async () => {
    const post = vi.fn<TrustedRouteClient["post"]>().mockResolvedValue(federation());
    const records = recordOperations();
    const authorities = authorityOperations();
    vi.mocked(authorities.inspectDomainRecordAuthority).mockResolvedValue({
      ...authorityProjection(), pluginId: "ai.example.other", recordTypeIds: ["example.record.other"],
    });
    const catalog = await records.listDomainRecordTypes();
    vi.mocked(records.listDomainRecordTypes).mockResolvedValue({ schemaVersion: 1, recordTypes: [
      ...catalog.recordTypes,
      { ...catalog.recordTypes[0]!, recordTypeId: "example.record.two", stableBraneType: "example.two", versionBraneType: "example.two.version" },
      { ...catalog.recordTypes[0]!, declaringPluginId: "ai.example.other", recordTypeId: "example.record.other", stableBraneType: "example.other", versionBraneType: "example.other.version" },
    ] });
    await queryRelevanceSemanticRecordNeighborhood(
      { post } as unknown as TrustedRouteClient, records, authorities,
      { focusSessionId: SESSION_ID },
    );
    expect(post).toHaveBeenCalledOnce();
    expect(post.mock.calls[0]?.[1]?.body).toMatchObject({
      source_plugin_ids: ["ai.example.other", "ai.example.records"],
    });
  });

  test.each(["federation", "canonical read"] as const)(
    "rejects a connection scope change during %s even when mode, settings revision and record IDs are unchanged",
    async (during) => {
      const initial = authorityProjection("external_provider");
      const current = { ...initial, authorityScopeDigest: DIGEST_D };
      const authorities = authorityOperations("external_provider");
      const records = recordOperations();
      const value = federation();
      value.routes.participating[0]!.route_kind = "authority_local_provider";
      value.results[0]!.contributions[0]!.route.route_kind = "authority_local_provider";
      const swapConnection = () => vi.mocked(authorities.listDomainRecordAuthorities)
        .mockResolvedValue({ authorities: [current] });
      const post = vi.fn<TrustedRouteClient["post"]>().mockImplementation(async () => {
        expect(authorities.listDomainRecordAuthorities).toHaveBeenCalledOnce();
        if (during === "federation") swapConnection();
        return value;
      });
      if (during === "canonical read") vi.mocked(records.readDomainRecord).mockImplementation(async () => {
        swapConnection();
        return canonicalRecord();
      });
      const result = await queryRelevanceSemanticRecordNeighborhood(
        { post } as unknown as TrustedRouteClient, records, authorities,
        { focusSessionId: SESSION_ID, presentationAnchorBraneId: "message-brane-1" },
      );
      expect(records.readDomainRecord).toHaveBeenCalledWith(expect.objectContaining({
        expectedAuthority: { modeId: "local", settingsRevision: "revision-1", scopeDigest: DIGEST_C },
      }));
      expect(result).toMatchObject({ federationState: "unavailable", state: "empty", records: [], edges: [] });
    },
  );

  test("includes the canonical authority scope in projection identity", async () => {
    const first = await query(federation());
    const authorities = authorityOperations();
    vi.mocked(authorities.listDomainRecordAuthorities).mockResolvedValue({
      authorities: [{ ...authorityProjection(), authorityScopeDigest: DIGEST_D }],
    });
    const second = await query(federation(), recordOperations(), authorities);
    expect(first.records[0]?.relevance.authorityScopeDigest).toBe(DIGEST_C);
    expect(second.records[0]?.relevance.authorityScopeDigest).toBe(DIGEST_D);
    expect(first.projectionIdentity).not.toBe(second.projectionIdentity);
  });

  test("retains legacy reads without fabricating an exact authority scope", async () => {
    const { authorityScopeDigest: _scope, ...legacy } = authorityProjection();
    const authorities = authorityOperations();
    vi.mocked(authorities.listDomainRecordAuthorities).mockResolvedValue({ authorities: [legacy] });
    const records = recordOperations();
    const result = await query(federation(), records, authorities);
    expect(result.federationState).toBe("complete");
    expect(result.records[0]?.relevance).not.toHaveProperty("authorityScopeDigest");
    expect(vi.mocked(records.readDomainRecord).mock.calls[0]![0]).not.toHaveProperty("expectedAuthority");
  });

  test.each(["missing scope", "not ready"] as const)("rejects a current authority with %s", async (failure) => {
    const authority = authorityProjection();
    const authorities = authorityOperations();
    vi.mocked(authorities.listDomainRecordAuthorities).mockResolvedValue({ authorities: [{
      ...authority,
      ...(failure === "missing scope" ? { authorityScopeDigest: null } : {
        modes: authority.modes.map((mode) => ({ ...mode, ready: false, blockerCodes: ["authorization_required"] })),
      }),
    }] });
    const records = recordOperations();
    await expect(query(federation(), records, authorities)).resolves.toMatchObject({
      federationState: "unavailable", records: [],
    });
    expect(records.readDomainRecord).not.toHaveBeenCalled();
  });

  test("rejects raw scores and route collections beyond the closed bounds", async () => {
    const withRawScore = federation();
    Object.assign(withRawScore.results[0], { score: 0.99 });
    await expect(query(withRawScore)).rejects.toThrow("shape is invalid");

    const tooManyRoutes = federation();
    tooManyRoutes.routes.nonparticipating = Array.from(
      { length: 64 },
      (_, index) => ({
        source_plugin_id: `example.source_${index}`,
        authority_id: `example.source_${index}/local`,
        authority_mode_id: "local",
        route_kind: "not_participating",
        route_coordinate_digest: DIGEST_D,
      }),
    );
    await expect(query(tooManyRoutes)).rejects.toThrow("route bound");

    const tooManyContributions = federation();
    tooManyContributions.results[0]!.contributions = Array.from(
      { length: 65 },
      () => tooManyContributions.results[0]!.contributions[0]!,
    );
    await expect(query(tooManyContributions)).rejects.toThrow(
      "Relevance contributions is invalid",
    );

    const tooManyResults = federation();
    tooManyResults.results = Array.from(
      { length: 257 },
      () => tooManyResults.results[0]!,
    );
    await expect(query(tooManyResults)).rejects.toThrow(
      "Relevance results is invalid",
    );
  });

  test("admits only closed resolved or coordinate-free discovery failures", () => {
    const value = federation();
    value.state = "partial";
    value.routes.failed = [
      {
        source_plugin_id: "example.unresolved",
        failure_code: "relevance.route_unavailable",
      },
      {
        source_plugin_id: "example.failed",
        authority_id: "example.failed/local",
        authority_mode_id: "local",
        route_kind: "host_local_projection",
        route_coordinate_digest: DIGEST_D,
        failure_code: "relevance.provider_unavailable",
      },
    ];

    expect(parseFederation(value, 24).state).toBe("partial");

    const unresolvedOnly = structuredClone(value);
    unresolvedOnly.state = "unavailable";
    unresolvedOnly.routes.participating = [];
    unresolvedOnly.routes.failed = [value.routes.failed[0]!];
    unresolvedOnly.results = [];
    expect(parseFederation(unresolvedOnly, 24).state).toBe("unavailable");

    const partialCoordinates = structuredClone(value);
    partialCoordinates.routes.failed[0] = {
      source_plugin_id: "example.unresolved",
      failure_code: "relevance.route_unavailable",
      authority_id: "example.unresolved/local",
    };
    expect(() => parseFederation(partialCoordinates, 24)).toThrow(
      "coordinates are incomplete",
    );

    const duplicateSource = structuredClone(value);
    duplicateSource.routes.failed[0] = {
      source_plugin_id: "ai.example.records",
      failure_code: "relevance.route_unavailable",
    };
    expect(() => parseFederation(duplicateSource, 24)).toThrow(
      "duplicate source plugins",
    );

    const completeWithDiscoveryFailure = structuredClone(value);
    completeWithDiscoveryFailure.state = "complete";
    expect(() => parseFederation(completeWithDiscoveryFailure, 24)).toThrow(
      "state is inconsistent",
    );

    const omittedIncomplete = federation();
    Object.assign(omittedIncomplete.routes.participating[0]!, {
      state: "degraded",
      coverage: "partial",
      freshness: "indeterminate",
    });
    omittedIncomplete.results = [];
    expect(() => parseFederation(omittedIncomplete, 24)).toThrow(
      "do not match provider state",
    );

    const mismatchedAuthority = federation();
    mismatchedAuthority.routes.participating[0]!.authority_id = "example.other/local";
    expect(() => parseFederation(mismatchedAuthority, 24)).toThrow(
      "authority coordinate is inconsistent",
    );
  });

  test("preserves missing, incomplete and failed sources alongside admitted records", async () => {
    const value = federation();
    value.state = "partial";
    value.routes.nonparticipating = [{
      source_plugin_id: "example.disabled", authority_id: "example.disabled/local",
      authority_mode_id: "local", route_kind: "not_participating", route_coordinate_digest: DIGEST_A,
    }];
    value.routes.failed = [{ source_plugin_id: "example.permission", failure_code: "relevance.scoped_grant_unavailable" }];
    const partial = { coverage: "lagging", freshness: "stale", indexed_through_revision: 10 };
    Object.assign(value.routes.participating[0]!, partial);
    Object.assign(value.results[0]!.contributions[0]!.basis, partial);
    value.routes.incomplete = [structuredClone(value.routes.participating[0]!)];
    const result = await query(value);
    expect(result.records).toHaveLength(1);
    expect(result.records[0]?.relevance.federatedRank).toBe(1);
    expect(result.sourceDiagnostics).toEqual([
      { sourcePluginId: "example.disabled", state: "not_participating" },
      { sourcePluginId: "example.permission", state: "failed", failureCode: "relevance.scoped_grant_unavailable" },
      { sourcePluginId: "ai.example.records", state: "incomplete", providerState: "ready", coverage: "lagging", freshness: "stale" },
    ]);
    expect(Object.isFrozen(result.sourceDiagnostics)).toBe(true);
    expect(JSON.stringify(result.sourceDiagnostics)).not.toContain("authority_id");

    const unavailable = federation();
    unavailable.state = "unavailable";
    unavailable.routes.participating = [];
    unavailable.results = [];
    unavailable.routes.failed = [{ source_plugin_id: "example.failed", failure_code: "relevance.indexing_needs_attention" }];
    await expect(query(unavailable)).resolves.toMatchObject({
      federationState: "unavailable", records: [],
      sourceDiagnostics: [{ sourcePluginId: "example.failed", state: "failed", failureCode: "relevance.indexing_needs_attention" }],
    });
  });

  test.each([
    [
      "indexed beyond corpus",
      { indexed_through_revision: 13 },
      "exceeds the corpus revision",
    ],
    [
      "incomplete complete coverage",
      { indexed_through_revision: 8 },
      "Complete relevance coverage is inconsistent",
    ],
    ["caught-up lagging coverage", {
      coverage: "lagging",
      freshness: "stale",
    }, "Lagging relevance coverage is inconsistent"],
    ["current partial coverage", {
      coverage: "partial",
      freshness: "current",
    }, "Partial relevance coverage is inconsistent"],
    ["indexing with claims", {
      state: "indexing",
      coverage: "partial",
      freshness: "indeterminate",
    }, "Non-queryable relevance provider state is inconsistent"],
    [
      "unavailable complete coverage",
      { state: "unavailable" },
      "Non-queryable relevance provider state is inconsistent",
    ],
  ])("rejects impossible participating route facts: %s", (_, mutation, message) => {
    const value = federation();
    Object.assign(value.routes.participating[0]!, mutation);

    expect(() => parseFederation(value, 24)).toThrow(message);
  });

  test("reconciles retained contributions with exact route claim counts", () => {
    const zeroClaims = federation();
    zeroClaims.routes.participating[0]!.claim_count = 0;
    expect(() => parseFederation(zeroClaims, 24)).toThrow(
      "provider rank exceeds route claim count",
    );

    const duplicateRoute = federation();
    duplicateRoute.results[0]!.contributions.push(
      structuredClone(duplicateRoute.results[0]!.contributions[0]!),
    );
    expect(() => parseFederation(duplicateRoute, 24)).toThrow(
      "duplicate route contributions",
    );

    const nonqueryable = federation();
    Object.assign(nonqueryable.routes.participating[0]!, {
      state: "indexing",
      coverage: "partial",
      freshness: "indeterminate",
      claim_count: 0,
    });
    nonqueryable.routes.incomplete = [
      structuredClone(nonqueryable.routes.participating[0]!),
    ];
    Object.assign(nonqueryable.results[0]!.contributions[0]!.basis, {
      coverage: "partial",
      freshness: "indeterminate",
    });
    nonqueryable.state = "partial";
    expect(() => parseFederation(nonqueryable, 24)).toThrow(
      "provider rank exceeds route claim count",
    );

    const rankBeyondClaims = federation();
    rankBeyondClaims.results[0]!.contributions[0]!.provider_rank = 2;
    expect(() => parseFederation(rankBeyondClaims, 24)).toThrow(
      "provider rank exceeds route claim count",
    );
  });

  test("binds contribution basis and provider ranks to the exact route", () => {
    for (const [field, value] of [
      ["corpus_revision", 13],
      ["indexed_through_revision", 11],
      ["coverage", "partial"],
      ["freshness", "stale"],
    ] as const) {
      const drifted = federation();
      Object.assign(drifted.results[0]!.contributions[0]!.basis, { [field]: value });
      expect(() => parseFederation(drifted, 24)).toThrow(
        "contribution basis is inconsistent",
      );
    }

    const duplicateRank = federation();
    duplicateRank.routes.participating[0]!.claim_count = 2;
    const second = structuredClone(duplicateRank.results[0]!);
    second.rank = 2;
    for (const reference of [
      second.presentable_parent,
      second.source_lineage[0]!.source,
      second.contributions[0]!.presentable_parent,
      second.contributions[0]!.source_lineage[0]!.source,
    ]) {
      reference.brane_id = "00000000-0000-4000-8000-00000000000c";
      reference.version_brane_id = "00000000-0000-4000-8000-00000000000d";
    }
    duplicateRank.results.push(second);
    expect(() => parseFederation(duplicateRank, 24)).toThrow(
      "duplicate provider ranks",
    );
  });

  test.each([
    [403, "permission_needed"],
    [423, "indexing_needs_attention"],
    [409, "no_routes"],
    [503, "unavailable"],
  ])("distinguishes HTTP %s and never calls a legacy endpoint", async (status, outcome) => {
    const post = vi.fn<TrustedRouteClient["post"]>().mockRejectedValue(
      new ApiClientError("Request failed", "http", status),
    );
    const operations = createRelevanceSemanticRecordOperations(
      { post } as unknown as TrustedRouteClient,
      recordOperations(),
      authorityOperations(),
    );

    const failure = await operations.queryPagedSpatialSemanticRecordNeighborhood({
      focusSessionId: SESSION_ID,
      pageSize: 24,
    }).catch((error: unknown) => error);

    expect(failure).toBeInstanceOf(SpatialRelevanceQueryError);
    expect(failure).toMatchObject({ outcome });
    expect(post).toHaveBeenCalledTimes(1);
    expect(post.mock.calls[0]?.[0]).toBe(
      "/api/v1/relevance-federations/query",
    );
  });

  test("fails closed when the canonical record is tombstoned", async () => {
    const domainRecords = recordOperations();
    vi.mocked(domainRecords.readDomainRecord).mockResolvedValue({
      ...canonicalRecord(),
      lifecycleState: "tombstoned",
      document: null,
    });

    await expect(query(federation(), domainRecords)).resolves.toMatchObject({
      federationState: "unavailable",
      state: "empty",
      records: [],
      edges: [],
    });
  });

  test("fails closed when the federation claims a stale record version", async () => {
    const domainRecords = recordOperations();
    vi.mocked(domainRecords.readDomainRecord).mockResolvedValue({
      ...canonicalRecord(),
      versionBraneId: "55555555-5555-4555-8555-555555555555",
      revision: 8,
    });

    await expect(query(federation(), domainRecords)).resolves.toMatchObject({
      federationState: "unavailable",
      state: "empty",
      records: [],
      edges: [],
    });
  });

  test.each([
    ["declaring plugin", { declaringPluginId: "ai.example.other" }],
    ["record type", { recordTypeId: "example.other.v1" }],
    ["declaration", { declarationDigest: DIGEST_D }],
    ["record id", { recordId: "55555555-5555-4555-8555-555555555555" }],
  ])("fails closed when the canonical %s identity drifts", async (_, change) => {
    const domainRecords = recordOperations();
    vi.mocked(domainRecords.readDomainRecord).mockResolvedValue({
      ...canonicalRecord(),
      ...change,
    });

    await expect(query(federation(), domainRecords)).resolves.toMatchObject({
      federationState: "unavailable",
      state: "empty",
      records: [],
    });
  });

  test("fails closed when the claimed authority is not the selected authority", async () => {
    const value = federation();
    const result = value.results[0]!;
    const contribution = result.contributions[0]!;
    for (const reference of [
      result.target,
      result.presentable_parent,
      result.source_lineage[0]!.source,
      contribution.target,
      contribution.presentable_parent,
      contribution.source_lineage[0]!.source,
    ]) reference.authority_id = "ai.example.records/remote";
    Object.assign(value.routes.participating[0]!, {
      authority_id: "ai.example.records/remote",
      authority_mode_id: "remote",
    });
    Object.assign(contribution.route, {
      authority_id: "ai.example.records/remote",
      authority_mode_id: "remote",
    });

    await expect(query(value)).resolves.toMatchObject({
      federationState: "unavailable",
      state: "empty",
      records: [],
    });
  });

  test.each([
    ["core local", "core_local", "host_local_projection", true],
    ["core local", "core_local", "authority_local_provider", false],
    ["plugin local", "plugin_local_provider", "host_local_projection", true],
    ["plugin local", "plugin_local_provider", "authority_local_provider", true],
    ["external", "external_provider", "host_local_projection", false],
    ["external", "external_provider", "authority_local_provider", true],
  ] as const)(
    "enforces the closed %s relevance-route matrix for %s",
    async (_, authorityKind, routeKind, admitted) => {
      const value = federation();
      value.routes.participating[0]!.route_kind = routeKind;
      value.results[0]!.contributions[0]!.route.route_kind = routeKind;

      await expect(
        query(value, recordOperations(), authorityOperations(authorityKind)),
      ).resolves.toMatchObject({
        federationState: admitted ? "complete" : "unavailable",
        state: admitted ? "ready" : "empty",
        records: admitted ? [{ recordId: RECORD_ID }] : [],
      });
    },
  );

  test("accepts immutable source claims without inventing a version relation", async () => {
    const value = federation();
    const result = value.results[0]!;
    for (const claim of [result, ...result.contributions]) {
      Object.assign(claim.target, {
        brane_type_id: "core.message", version_brane_type_id: "core.message",
        version_brane_id: claim.target.brane_id,
      });
      claim.presentable_parent = structuredClone(claim.target);
      claim.source_lineage = [];
    }
    await expect(query(value, recordOperations(), authorityOperations("core_local")))
      .resolves.toMatchObject({ federationState: "complete", records: [] });
    result.target.version_brane_id = VERSION_ID;
    await expect(query(value, recordOperations(), authorityOperations("core_local")))
      .rejects.toBeInstanceOf(TypeError);
  });

  test("marks retained verified records partial when one canonical reread fails", async () => {
    const value = federation();
    const second = structuredClone(value.results[0]!);
    second.rank = 2;
    second.presentable_parent.brane_id =
      "55555555-5555-4555-8555-555555555555";
    second.presentable_parent.version_brane_id =
      "66666666-6666-4666-8666-666666666666";
    second.source_lineage[0]!.source = structuredClone(second.presentable_parent);
    second.target = structuredClone(second.presentable_parent);
    second.contributions[0]!.presentable_parent =
      structuredClone(second.presentable_parent);
    second.contributions[0]!.source_lineage[0]!.source =
      structuredClone(second.presentable_parent);
    second.contributions[0]!.target = structuredClone(second.presentable_parent);
    second.contributions[0]!.provider_rank = 2;
    value.results.push(second);
    value.routes.participating[0]!.claim_count = 2;

    const domainRecords = recordOperations();
    vi.mocked(domainRecords.readDomainRecord).mockImplementation(async (options) => {
      if (options.recordId !== RECORD_ID) throw new Error("missing");
      return canonicalRecord();
    });

    await expect(query(value, domainRecords)).resolves.toMatchObject({
      federationState: "partial",
      state: "ready",
      records: [{ recordId: RECORD_ID }],
    });
  });

  test("rejects a continuation because federation v1 is one bounded page", async () => {
    const post = vi.fn<TrustedRouteClient["post"]>();
    await expect(queryRelevanceSemanticRecordNeighborhood(
      { post } as unknown as TrustedRouteClient,
      recordOperations(),
      authorityOperations(),
      { focusSessionId: SESSION_ID, cursor: "opaque-cursor" },
    )).rejects.toThrow("has no continuation cursor");
    expect(post).not.toHaveBeenCalled();
  });
});

async function query(
  value: ReturnType<typeof federation>,
  domainRecords = recordOperations(),
  authorities = authorityOperations(),
) {
  return queryRelevanceSemanticRecordNeighborhood(
    {
      post: vi.fn<TrustedRouteClient["post"]>().mockResolvedValue(value),
    } as unknown as TrustedRouteClient,
    domainRecords,
    authorities,
    {
      focusSessionId: SESSION_ID,
      pageSize: 24,
      presentationAnchorBraneId: "message-brane-1",
    },
  );
}

function recordOperations(): DomainRecordOperations {
  return {
    listDomainRecordTypes: vi.fn().mockResolvedValue({
      schemaVersion: 1,
      recordTypes: [{
        declaringPluginId: "ai.example.records",
        recordTypeId: "example.record.v1",
        declarationDigest: DIGEST_A,
        stableBraneType: "example.record",
        versionBraneType: "example.record.version",
        hasVersionRelationType: "example.record.has_version",
        recordSchemaId: "example.record.schema.v1",
        fields: [],
        references: [],
        presentations: [],
      }],
    }),
    queryDomainRecords: vi.fn(),
    readDomainRecord: vi.fn().mockResolvedValue(canonicalRecord()),
    createDomainRecord: vi.fn(),
    replaceDomainRecord: vi.fn(),
    tombstoneDomainRecord: vi.fn(),
  };
}

function canonicalRecord() {
  return {
    declaringPluginId: "ai.example.records",
    recordTypeId: "example.record.v1",
    declarationDigest: DIGEST_A,
    recordId: RECORD_ID,
    versionBraneId: VERSION_ID,
    revision: 7,
    lifecycleState: "active" as const,
    label: "Canonical label",
    summary: "Canonical summary",
    createdEventSequence: 10,
    createdAt: "2026-09-04T10:00:00Z",
    changedEventSequence: 12,
    changedAt: "2026-09-04T11:00:00Z",
    corpusRevision: 12,
    document: { name: "Canonical label" },
  };
}

function authorityOperations(
  kind: DomainRecordAuthorityKind = "core_local",
): DomainRecordAuthorityOperations {
  return {
    listDomainRecordAuthorities: vi.fn().mockResolvedValue({
      authorities: [authorityProjection(kind)],
    }),
    inspectDomainRecordAuthority: vi.fn(),
    selectExternalDomainRecordAuthority: vi.fn(),
    selectLocalDomainRecordAuthority: vi.fn(),
  };
}

function authorityProjection(kind: DomainRecordAuthorityKind = "core_local"): DomainRecordAuthority {
  return {
    pluginId: "ai.example.records",
    pluginVersion: "1.0.0",
    manifestDigest: DIGEST_B,
    settingsRevision: kind === "external_provider" ? "revision-1" : null,
    authorityScopeDigest: DIGEST_C,
    selectedModeId: "local",
    recordTypeIds: ["example.record.v1"],
    disclosureCodes: [
      "remote_canonical_ownership",
      "user_owned_remote_egress",
      "remote_record_mutation",
      "no_synchronization",
      "dataset_switch",
    ],
    modes: [{
      modeId: "local",
      kind,
      selected: true,
      ready: true,
      blockerCodes: [],
    }],
  };
}

function federation() {
  const parent = {
    authority_id: "ai.example.records/local",
    brane_type_id: "example.record",
    brane_id: RECORD_ID,
    version_brane_type_id: "example.record.version",
    version_brane_id: VERSION_ID,
  };
  const facet = {
    source_plugin_id: "ai.example.records",
    facet_id: "example.record.name.text.v1",
    facet_declaration_digest: DIGEST_C,
  };
  const route = {
    source_plugin_id: "ai.example.records",
    authority_id: "ai.example.records/local",
    authority_mode_id: "local",
    route_kind: "host_local_projection",
    route_coordinate_digest: DIGEST_A,
    request_route_digest: DIGEST_B,
  };
  const participating = {
    ...route,
    operation_id: "77777777-7777-4777-8777-777777777777",
    provider_id: "ai.branespace.relevance.local_vector",
    state: "ready",
    coverage: "complete",
    freshness: "current",
    corpus_revision: 12,
    indexed_through_revision: 12,
    claim_count: 1,
  };
  const provider = {
    provider_id: "ai.branespace.relevance.local_vector",
    provider_plugin_id: "ai.branespace.relevance.local_vector",
    provider_class: "host_local_projection",
    provider_runtime_artifact_digest: DIGEST_C,
    algorithm_id: "relevance.cosine.exact_rerank.v1",
    algorithm_digest: DIGEST_A,
    corpus_id: "example.records.corpus.v1",
    index_generation: 4,
    ranking_space_id: "example.records.embedding.v1",
    ranking_space_digest: DIGEST_B,
    rerank_rule_digest: DIGEST_D,
  };
  const sourceLineage = [{
    relation_type_id: "example.record.has_version",
    source: structuredClone(parent),
  }];
  const contribution = {
    route,
    provider,
    provider_rank: 1,
    target: structuredClone(parent),
    facet,
    presentable_parent: structuredClone(parent),
    source_lineage: structuredClone(sourceLineage),
    evidence: {
      evidence_type_id: "relevance.cosine.evidence.v1",
      evidence_digest: DIGEST_C,
    },
    basis: {
      provider_id: provider.provider_id,
      algorithm_digest: provider.algorithm_digest,
      corpus_id: provider.corpus_id,
      index_generation: provider.index_generation,
      ranking_space_digest: provider.ranking_space_digest,
      corpus_revision: 12,
      indexed_through_revision: 12,
      coverage: "complete",
      freshness: "current",
    },
  };
  return {
    schema_id: "relevance.federation.v1",
    schema_version: 1,
    algorithm: {
      algorithm_id: "relevance.federation.ordinal_rrf_k60.v1",
      algorithm_digest: DIGEST_D,
      rank_constant: 60,
      score_policy: "provider_scores_not_compared",
    },
    state: "complete",
    result_limit: 24,
    routes: {
      participating: [participating],
      nonparticipating: [] as unknown[],
      failed: [] as unknown[],
      incomplete: [] as unknown[],
    },
    results: [{
      rank: 1,
      target: structuredClone(parent),
      facet,
      presentable_parent: structuredClone(parent),
      source_lineage: sourceLineage,
      contributions: [contribution],
    }],
  };
}
