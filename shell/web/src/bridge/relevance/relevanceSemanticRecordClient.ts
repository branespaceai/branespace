import { ApiClientError } from "../transport/apiClient";
import {
  MAX_RESULTS,
  authorityCoordinates,
  braneId,
  braneReferencesEqual,
  canonicalUuid,
  integer,
  parseFederation,
  type BraneReference,
  type ParsedContribution,
  type ParsedContributionRoute,
  type ParsedFederation,
  type ParsedResult,
  type SourceLineage,
} from "./relevanceSemanticRecordProtocol";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";
import type {
  DomainRecord,
  DomainRecordOperations,
  DomainRecordType,
  DomainRecordTypeCatalog,
} from "../../contracts/records/domainRecords";
import type {
  DomainRecordAuthority,
  DomainRecordAuthorityList,
  DomainRecordAuthorityOperations,
} from "../../contracts/records/domainRecordAuthorities";
import {
  RELEVANCE_FEDERATION_PROVIDER_ID,
  RELEVANCE_FEDERATION_PROVIDER_PLUGIN_ID,
  RELEVANCE_QUERY_CAPABILITY,
  SPATIAL_RELEVANCE_RECORD_NEIGHBORHOOD_SCHEMA_ID,
  SpatialRelevanceQueryError,
  SpatialRelevanceQueryBusy,
  SpatialRelevanceIndexingPending,
  type SpatialRelevanceFederationState,
  type SpatialRelevanceProviderProvenance,
  type SpatialRelevanceRecordNeighborhoodV1,
  type SpatialSemanticRecordOperations,
  type SpatialSemanticRecordPagedQueryOptions,
} from "../../contracts/relevance/spatial";

const MAX_RESPONSE_BYTES = 4_194_304;
const MAX_CANONICAL_READ_CONCURRENCY = 8;

type RelevanceSemanticRecordOperations = Pick<
  SpatialSemanticRecordOperations,
  "queryPagedSpatialSemanticRecordNeighborhood"
>;

interface RecordCandidate {
  readonly result: ParsedResult;
  readonly recordType: DomainRecordType;
  readonly authority: DomainRecordAuthority;
}

interface CanonicalRecordCandidate extends RecordCandidate {
  readonly record: DomainRecord;
}

/**
 * Replaces the trusted Shell's legacy lexical record page with one bounded
 * authority-affine federation read. There is deliberately no fallback to the
 * old route: permission, route, and availability failures remain observable.
 */
export function createRelevanceSemanticRecordOperations(
  client: TrustedRouteClient,
  domainRecords: DomainRecordOperations,
  domainRecordAuthorities: DomainRecordAuthorityOperations,
): RelevanceSemanticRecordOperations {
  return Object.freeze({
    async queryPagedSpatialSemanticRecordNeighborhood(
      options: SpatialSemanticRecordPagedQueryOptions,
    ) {
      return queryRelevanceSemanticRecordNeighborhood(
        client,
        domainRecords,
        domainRecordAuthorities,
        options,
      );
    },
  });
}

export async function queryRelevanceSemanticRecordNeighborhood(
  client: TrustedRouteClient,
  domainRecords: DomainRecordOperations,
  domainRecordAuthorities: DomainRecordAuthorityOperations,
  options: SpatialSemanticRecordPagedQueryOptions,
): Promise<SpatialRelevanceRecordNeighborhoodV1> {
  if (options.cursor !== undefined) {
    throw new TypeError("Relevance federation v1 has no continuation cursor.");
  }
  const focusSessionId = canonicalUuid(
    options.focusSessionId,
    "Relevance focus session identity",
  );
  const focusTurnId = options.focusTurnId === undefined
    ? null
    : canonicalUuid(options.focusTurnId, "Relevance focus turn identity");
  const resultLimit = integer(
    options.pageSize ?? 24,
    1,
    MAX_RESULTS,
    "Relevance result limit",
  );
  const presentationAnchorBraneId = options.presentationAnchorBraneId === undefined
    ? null
    : braneId(
      options.presentationAnchorBraneId,
      "Relevance presentation anchor",
    );

  // Capture the dataset before ranking: taking this snapshot after federation
  // could bind an older result to a replacement connection with cloned IDs.
  const [initialCatalog, initialAuthorities] = await loadCanonicalCoordinates(
    domainRecords,
    domainRecordAuthorities,
    options.signal,
  );
  // The conversation lane already queries message relevance. Narrow this
  // independent presentation read before provider dispatch, so message hits
  // neither repeat that work nor consume the bounded record result space.
  const sourcePluginIds = [...new Set(initialCatalog.recordTypes.map(type => type.declaringPluginId))].sort();
  if (sourcePluginIds.length === 0) {
    throw new SpatialRelevanceQueryError("no_routes", "No record relevance sources are available.");
  }
  if (sourcePluginIds.length > 64) throw new TypeError("Record relevance source bound is invalid.");
  let response: unknown;
  try {
    response = await client.post("/api/v1/relevance-federations/query", {
      errorDetails: { 425: ["relevance.indexing_pending", "relevance.source_refresh_pending"], 429: ["relevance.query_busy"] },
      body: {
        focus_session_id: focusSessionId,
        ...(focusTurnId === null ? {} : { focus_turn_id: focusTurnId }),
        max_results: resultLimit,
        source_plugin_ids: sourcePluginIds,
      },
      signal: options.signal,
      maxResponseBytes: MAX_RESPONSE_BYTES,
    });
  } catch (error) {
    throw classifyQueryFailure(error);
  }
  const federation = parseFederation(response, resultLimit);
  if (federation.state === "unavailable" || federation.results.length === 0) {
    return projection({
      federation,
      focusSessionId,
      focusTurnId,
      presentationAnchorBraneId,
      records: [],
      state: federation.state,
    });
  }

  const selected = selectRecordCandidates(
    federation.results,
    initialCatalog,
    initialAuthorities,
  );
  const canonical = await boundedMap(
    selected.candidates,
    MAX_CANONICAL_READ_CONCURRENCY,
    async (candidate): Promise<CanonicalRecordCandidate | undefined> => {
      try {
        const record = await domainRecords.readDomainRecord({
          declaringPluginId: candidate.recordType.declaringPluginId,
          recordTypeId: candidate.recordType.recordTypeId,
          declarationDigest: candidate.recordType.declarationDigest,
          recordId: candidate.result.presentableParent.braneId,
          ...(candidate.authority.authorityScopeDigest == null ? {} : {
            expectedAuthority: {
              modeId: candidate.authority.selectedModeId,
              settingsRevision: candidate.authority.settingsRevision,
              scopeDigest: candidate.authority.authorityScopeDigest,
            },
          }),
          signal: options.signal,
        });
        return canonicalRecordMatches(candidate, record)
          ? { ...candidate, record }
          : undefined;
      } catch {
        return undefined;
      }
    },
  );
  if (options.signal?.aborted === true) {
    throw new SpatialRelevanceQueryError(
      "unavailable",
      "The relevance-federation query was cancelled.",
    );
  }

  const [currentCatalog, currentAuthorities] = await loadCanonicalCoordinates(
    domainRecords,
    domainRecordAuthorities,
    options.signal,
  );
  const currentCatalogByKey = catalogFence(currentCatalog);
  const currentAuthorityByPlugin = authorityFence(currentAuthorities);
  const admitted = canonical.flatMap((candidate) => {
    if (candidate === undefined) return [];
    const catalogCurrent = currentCatalogByKey.get(
      domainRecordTypeKey(candidate.recordType),
    );
    const authorityCurrent = currentAuthorityByPlugin.get(
      candidate.authority.pluginId,
    );
    return catalogCurrent === domainRecordTypeFence(candidate.recordType) &&
        authorityCurrent === domainRecordAuthorityFence(candidate.authority)
      ? [candidate]
      : [];
  });

  const verificationFailures =
    selected.rejectedKnownRecords + canonical.length - admitted.length;
  let state: SpatialRelevanceFederationState = federation.state;
  if (verificationFailures > 0) state = "partial";
  if (
    selected.candidates.length + selected.rejectedKnownRecords > 0 &&
    admitted.length === 0
  ) {
    state = "unavailable";
  }
  return projection({
    federation,
    focusSessionId,
    focusTurnId,
    presentationAnchorBraneId,
    records: admitted,
    state,
  });
}

function projection(options: {
  readonly federation: ParsedFederation;
  readonly focusSessionId: string;
  readonly focusTurnId: string | null;
  readonly presentationAnchorBraneId: string | null;
  readonly records: readonly CanonicalRecordCandidate[];
  readonly state: SpatialRelevanceFederationState;
}): SpatialRelevanceRecordNeighborhoodV1 {
  const records = options.records.map(({ result, record, authority }) => ({
    recordTypeId: record.recordTypeId,
    recordId: record.recordId,
    revision: record.revision,
    // The provider claim was admitted only after exact equality with this
    // canonical version identity. No provider-owned display content survives.
    versionBraneId: record.versionBraneId,
    label: record.label,
    summary: record.summary,
    updatedAt: record.changedAt,
    sourceEventSequence: record.changedEventSequence,
    relevance: Object.freeze({
      sourcePluginId: result.facet.sourcePluginId,
      authorityId: result.presentableParent.authorityId,
      ...(authority.authorityScopeDigest == null ? {} : {
        authorityScopeDigest: authority.authorityScopeDigest,
      }),
      facetId: result.facet.facetId,
      facetDeclarationDigest: result.facet.facetDeclarationDigest,
      federatedRank: result.rank,
      providers: Object.freeze(result.contributions.map(providerProvenance)),
    }),
  }));
  const edges = options.presentationAnchorBraneId === null
    ? []
    : options.records.map(({ result, record }) => ({
      sourceBraneId: options.presentationAnchorBraneId!,
      targetRecordTypeId: record.recordTypeId,
      targetRecordId: record.recordId,
      targetRevision: record.revision,
      kind: "semantic_similarity" as const,
      // A presentation-only monotone transform of the fused ordinal rank.
      // Original provider scores remain separate and retain their own semantics.
      score: 1 / result.rank,
      rank: result.rank,
      relevanceScores: Object.freeze(result.contributions.map(item => item.scoreDetails ?? null)),
    }));
  return Object.freeze({
    schemaId: SPATIAL_RELEVANCE_RECORD_NEIGHBORHOOD_SCHEMA_ID,
    state: records.length === 0 ? "empty" : "ready",
    federationState: options.state,
    sourceDiagnostics: Object.freeze(options.federation.sourceDiagnostics.map(item => Object.freeze(item))),
    focusSessionId: options.focusSessionId,
    focusVersionId: options.federation.focusVersionId,
    focusTurnId: options.focusTurnId,
    projectionIdentity: [
      options.federation.algorithmDigest,
      options.federation.routeIdentity,
      ...records.map((record) =>
        `${record.relevance.authorityId}:${record.relevance.authorityScopeDigest ?? ""}:${record.versionBraneId}:${record.revision}`
      ),
    ].join("\u0000"),
    providerId: RELEVANCE_FEDERATION_PROVIDER_ID,
    providerPluginId: RELEVANCE_FEDERATION_PROVIDER_PLUGIN_ID,
    providerCapabilityName: RELEVANCE_QUERY_CAPABILITY,
    candidateSnapshotTruncated: false,
    nextCursor: null,
    records: Object.freeze(records),
    edges: Object.freeze(edges),
  });
}

function providerProvenance(
  contribution: ParsedContribution,
): SpatialRelevanceProviderProvenance {
  return Object.freeze({
    routeCoordinateDigest: contribution.route.routeCoordinateDigest,
    providerId: contribution.provider.providerId,
    providerPluginId: contribution.provider.providerPluginId,
    providerRuntimeArtifactDigest:
      contribution.provider.providerRuntimeArtifactDigest,
    providerRank: contribution.providerRank,
    algorithmDigest: contribution.provider.algorithmDigest,
    rankingSpaceDigest: contribution.provider.rankingSpaceDigest,
    evidenceTypeId: contribution.evidence.evidenceTypeId,
    evidenceDigest: contribution.evidence.evidenceDigest,
  });
}

async function loadCanonicalCoordinates(
  domainRecords: DomainRecordOperations,
  authorities: DomainRecordAuthorityOperations,
  signal: AbortSignal | undefined,
): Promise<[DomainRecordTypeCatalog, DomainRecordAuthorityList]> {
  try {
    const [catalog, listed] = await Promise.all([
      domainRecords.listDomainRecordTypes({ signal }),
      authorities.listDomainRecordAuthorities({ signal }),
    ]);
    // The selection inventory omits implicit Core-local datasets. Obtain their
    // exact Core-issued coordinates; absence never implies local authority.
    const known = new Set(listed.authorities.map(authority => authority.pluginId));
    const missing = [...new Set(catalog.recordTypes.map(type => type.declaringPluginId))]
      .filter(pluginId => !known.has(pluginId));
    if (missing.length > 64) throw new TypeError("Record authority bound is invalid.");
    const inspected = await boundedMap(missing, MAX_CANONICAL_READ_CONCURRENCY, async pluginId => {
      const authority = await authorities.inspectDomainRecordAuthority({ pluginId, signal });
      if (authority.pluginId !== pluginId) throw new TypeError("Record authority identity changed.");
      return authority;
    });
    return [catalog, { authorities: [...listed.authorities, ...inspected] }];
  } catch {
    throw new SpatialRelevanceQueryError(
      "unavailable",
      "Current record authority and catalog coordinates could not be verified.",
    );
  }
}

function selectRecordCandidates(
  results: readonly ParsedResult[],
  catalog: DomainRecordTypeCatalog,
  authorities: DomainRecordAuthorityList,
): {
  readonly candidates: readonly RecordCandidate[];
  readonly rejectedKnownRecords: number;
} {
  const typesByBrane = new Map<string, DomainRecordType>();
  for (const recordType of catalog.recordTypes) {
    const key = recordBraneTypeKey(
      recordType.declaringPluginId,
      recordType.stableBraneType,
      recordType.versionBraneType,
    );
    if (typesByBrane.has(key)) {
      throw new TypeError("Domain record catalog has ambiguous durable brane types.");
    }
    typesByBrane.set(key, recordType);
  }
  const authoritiesByPlugin = new Map(
    authorities.authorities.map((authority) => [authority.pluginId, authority]),
  );
  const candidates: RecordCandidate[] = [];
  let rejectedKnownRecords = 0;
  for (const result of results) {
    const parent = result.presentableParent;
    const [authorityPluginId, authorityModeId] = authorityCoordinates(
      parent.authorityId,
    );
    const recordType = typesByBrane.get(recordBraneTypeKey(
      authorityPluginId,
      parent.braneTypeId,
      parent.versionBraneTypeId,
    ));
    // The federation is generic. Branes unknown to the domain-record catalog
    // belong to other presenters and are intentionally ignored here.
    if (recordType === undefined) continue;
    const authority = authoritiesByPlugin.get(authorityPluginId);
    const selectedMode = authority?.modes.find(
      (mode) => mode.modeId === authorityModeId,
    );
    if (
      result.facet.sourcePluginId !== authorityPluginId ||
      !lineageAdmitsRecord(result.sourceLineage, parent, recordType) ||
      authority === undefined ||
      authority.selectedModeId !== authorityModeId ||
      selectedMode?.selected !== true ||
      selectedMode.ready !== true ||
      authority.authorityScopeDigest === null ||
      !authority.recordTypeIds.includes(recordType.recordTypeId) ||
      result.contributions.some((contribution) =>
        contribution.route.sourcePluginId !== authorityPluginId ||
        contribution.route.authorityId !== parent.authorityId ||
        contribution.route.authorityModeId !== authorityModeId ||
        !routeKindMatchesAuthority(
          contribution.route.routeKind,
          selectedMode.kind,
        ) ||
        contribution.facet.sourcePluginId !== authorityPluginId ||
        !braneReferencesEqual(contribution.presentableParent, parent) ||
        !lineageAdmitsRecord(
          contribution.sourceLineage,
          parent,
          recordType,
        )
      )
    ) {
      rejectedKnownRecords += 1;
      continue;
    }
    candidates.push({ result, recordType, authority });
  }
  return { candidates, rejectedKnownRecords };
}

function routeKindMatchesAuthority(
  routeKind: ParsedContributionRoute["routeKind"],
  authorityKind: DomainRecordAuthority["modes"][number]["kind"],
): boolean {
  switch (authorityKind) {
    case "core_local":
      return routeKind === "host_local_projection";
    case "plugin_local_provider":
      return routeKind === "host_local_projection" ||
        routeKind === "authority_local_provider";
    case "external_provider":
      return routeKind === "authority_local_provider";
    default:
      return unreachableAuthorityKind(authorityKind);
  }
}

function unreachableAuthorityKind(value: never): never {
  throw new TypeError(`Unsupported domain-record authority kind: ${String(value)}`);
}

function canonicalRecordMatches(
  candidate: RecordCandidate,
  record: DomainRecord,
): boolean {
  return record.declaringPluginId === candidate.recordType.declaringPluginId &&
    record.recordTypeId === candidate.recordType.recordTypeId &&
    record.declarationDigest === candidate.recordType.declarationDigest &&
    record.recordId === candidate.result.presentableParent.braneId &&
    record.versionBraneId === candidate.result.presentableParent.versionBraneId &&
    Number.isSafeInteger(record.revision) &&
    record.revision >= 1 &&
    record.lifecycleState === "active";
}

function lineageAdmitsRecord(
  lineage: readonly SourceLineage[],
  parent: BraneReference,
  recordType: DomainRecordType,
): boolean {
  return lineage.some((item) =>
    item.relationTypeId === recordType.hasVersionRelationType &&
    braneReferencesEqual(item.source, parent)
  );
}

function classifyQueryFailure(error: unknown): SpatialRelevanceQueryError | SpatialRelevanceQueryBusy | SpatialRelevanceIndexingPending {
  if (error instanceof SpatialRelevanceQueryError) return error;
  if (error instanceof ApiClientError && error.status === 425 &&
    error.detailCode === "relevance.source_refresh_pending") return new SpatialRelevanceQueryBusy();
  if (error instanceof ApiClientError && error.status === 425 &&
    error.detailCode === "relevance.indexing_pending") return new SpatialRelevanceIndexingPending();
  if (error instanceof ApiClientError && error.status === 429 &&
    error.detailCode === "relevance.query_busy") return new SpatialRelevanceQueryBusy();
  if (error instanceof ApiClientError && error.status === 423) {
    return new SpatialRelevanceQueryError(
      "indexing_needs_attention",
      "Related-item indexing is paused after an unconfirmed request.",
    );
  }
  if (error instanceof ApiClientError && error.status === 403) {
    return new SpatialRelevanceQueryError(
      "permission_needed",
      "Permission is needed before related records can be ranked.",
    );
  }
  if (error instanceof ApiClientError && error.status === 409) {
    return new SpatialRelevanceQueryError(
      "no_routes",
      "No relevance-federation routes are enabled.",
    );
  }
  return new SpatialRelevanceQueryError(
    "unavailable",
    "The relevance-federation query is unavailable.",
  );
}

function catalogFence(catalog: DomainRecordTypeCatalog): ReadonlyMap<string, string> {
  return new Map(
    catalog.recordTypes.map((recordType) => [
      domainRecordTypeKey(recordType),
      domainRecordTypeFence(recordType),
    ]),
  );
}

function authorityFence(
  authorities: DomainRecordAuthorityList,
): ReadonlyMap<string, string> {
  return new Map(authorities.authorities.map((authority) => [
    authority.pluginId,
    domainRecordAuthorityFence(authority),
  ]));
}

function domainRecordTypeKey(recordType: DomainRecordType): string {
  return `${recordType.declaringPluginId}\u0000${recordType.recordTypeId}`;
}

function domainRecordTypeFence(recordType: DomainRecordType): string {
  return [
    recordType.declaringPluginId,
    recordType.recordTypeId,
    recordType.declarationDigest,
    recordType.stableBraneType,
    recordType.versionBraneType,
    recordType.hasVersionRelationType,
  ].join("\u0000");
}

function domainRecordAuthorityFence(authority: DomainRecordAuthority): string {
  const selected = authority.modes.find((mode) => mode.selected);
  return [
    authority.pluginId,
    authority.pluginVersion,
    authority.manifestDigest,
    authority.settingsRevision ?? "",
    authority.authorityScopeDigest ?? "",
    authority.selectedModeId,
    selected?.kind ?? "",
    String(selected?.ready ?? false),
    ...authority.recordTypeIds,
  ].join("\u0000");
}

function recordBraneTypeKey(
  pluginId: string,
  stableBraneType: string,
  versionBraneType: string,
): string {
  return `${pluginId}\u0000${stableBraneType}\u0000${versionBraneType}`;
}

async function boundedMap<Input, Output>(
  values: readonly Input[],
  concurrency: number,
  operation: (value: Input) => Promise<Output>,
): Promise<readonly Output[]> {
  const results = new Array<Output>(values.length);
  let nextIndex = 0;
  async function worker(): Promise<void> {
    while (nextIndex < values.length) {
      const index = nextIndex;
      nextIndex += 1;
      results[index] = await operation(values[index]!);
    }
  }
  await Promise.all(
    Array.from(
      { length: Math.min(concurrency, values.length) },
      () => worker(),
    ),
  );
  return results;
}
