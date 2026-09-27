import {
  RELEVANCE_FEDERATION_PROVIDER_ID,
  type SpatialRelevanceFederationState,
  type SpatialRelevanceSourceDiagnostic,
  type SpatialRelevanceScore,
} from "../../contracts/relevance/spatial";
import { parseRelevanceScore } from "./relevanceScore";

export const MAX_RESULTS = 256;
const MAX_ROUTES = 64;
const MAX_CONTRIBUTIONS = 64;
const MAX_LINEAGE_ITEMS = 32;
const MAX_ID_LENGTH = 255;
const MAX_AUTHORITY_ID_LENGTH = 511;
const IDENTIFIER = /^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$/;
const SHA256 = /^sha256:[0-9a-f]{64}$/;
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;

export interface BraneReference {
  readonly authorityId: string;
  readonly braneTypeId: string;
  readonly braneId: string;
  readonly versionBraneTypeId: string;
  readonly versionBraneId: string;
}

interface FacetReference {
  readonly sourcePluginId: string;
  readonly facetId: string;
  readonly facetDeclarationDigest: string;
}

export interface SourceLineage {
  readonly relationTypeId: string;
  readonly source: BraneReference;
}

interface ParsedRoute {
  readonly sourcePluginId: string;
  readonly authorityId: string;
  readonly authorityModeId: string;
  readonly routeKind:
    | "not_participating"
    | "host_local_projection"
    | "authority_local_provider";
  readonly routeCoordinateDigest: string;
  readonly requestRouteDigest?: string;
}

interface ParsedParticipatingRoute extends ParsedRoute {
  readonly routeKind: "host_local_projection" | "authority_local_provider";
  readonly requestRouteDigest: string;
  readonly operationId: string;
  readonly providerId: string;
  readonly state: "indexing" | "ready" | "degraded" | "unavailable";
  readonly coverage: "complete" | "partial" | "lagging";
  readonly freshness: "current" | "stale" | "indeterminate";
  readonly corpusRevision: number;
  readonly indexedThroughRevision: number;
  readonly claimCount: number;
}

interface ParsedDiscoveryFailedRoute {
  readonly sourcePluginId: string;
  readonly failureCode: string;
}

export interface ParsedContributionRoute extends ParsedRoute {
  readonly routeKind: "host_local_projection" | "authority_local_provider";
  readonly requestRouteDigest: string;
}

interface ParsedProvider {
  readonly providerId: string;
  readonly providerPluginId: string;
  readonly providerRuntimeArtifactDigest: string;
  readonly algorithmDigest: string;
  readonly corpusId: string;
  readonly indexGeneration: number;
  readonly rankingSpaceId: string;
  readonly rankingSpaceDigest: string;
}

interface ParsedEvidence {
  readonly evidenceTypeId: string;
  readonly evidenceDigest: string;
}

interface ParsedBasis {
  readonly providerId: string;
  readonly algorithmDigest: string;
  readonly corpusId: string;
  readonly indexGeneration: number;
  readonly rankingSpaceDigest: string;
  readonly corpusRevision: number;
  readonly indexedThroughRevision: number;
  readonly coverage: "complete" | "partial" | "lagging";
  readonly freshness: "current" | "stale" | "indeterminate";
}

export interface ParsedContribution {
  readonly route: ParsedParticipatingRoute;
  readonly provider: ParsedProvider;
  readonly providerRank: number;
  readonly scoreDetails?: SpatialRelevanceScore;
  readonly target: BraneReference;
  readonly facet: FacetReference;
  readonly presentableParent: BraneReference;
  readonly sourceLineage: readonly SourceLineage[];
  readonly evidence: ParsedEvidence;
}

export interface ParsedResult {
  readonly rank: number;
  readonly target: BraneReference;
  readonly facet: FacetReference;
  readonly presentableParent: BraneReference;
  readonly sourceLineage: readonly SourceLineage[];
  readonly contributions: readonly ParsedContribution[];
}

export interface ParsedFederation {
  readonly focusVersionId?: string;
  readonly state: SpatialRelevanceFederationState;
  readonly algorithmDigest: string;
  readonly routeIdentity: string;
  readonly results: readonly ParsedResult[];
  readonly sourceDiagnostics: readonly SpatialRelevanceSourceDiagnostic[];
}

export function parseFederation(value: unknown, expectedLimit: number): ParsedFederation {
  const hasFocusVersion = typeof value === "object" && value !== null && "focus_version_id" in value;
  const record = exactRecord(value, [
    ...(hasFocusVersion ? ["focus_version_id"] : []),
    "schema_id",
    "schema_version",
    "algorithm",
    "state",
    "result_limit",
    "routes",
    "results",
  ], "Relevance federation response");
  if (record.schema_id !== "relevance.federation.v1" || record.schema_version !== 1) {
    throw new TypeError("Relevance federation response schema is unsupported.");
  }
  const algorithm = exactRecord(record.algorithm, [
    "algorithm_id",
    "algorithm_digest",
    "rank_constant",
    "score_policy",
  ], "Relevance federation algorithm");
  if (
    algorithm.algorithm_id !== RELEVANCE_FEDERATION_PROVIDER_ID ||
    algorithm.rank_constant !== 60 ||
    algorithm.score_policy !== "provider_scores_not_compared"
  ) {
    throw new TypeError("Relevance federation algorithm is unsupported.");
  }
  const algorithmDigest = digest(
    algorithm.algorithm_digest,
    "Relevance federation algorithm digest",
  );
  const state = oneOf(
    record.state,
    ["complete", "partial", "unavailable"] as const,
    "Relevance federation state",
  );
  const resultLimit = integer(
    record.result_limit,
    1,
    MAX_RESULTS,
    "Relevance federation result limit",
  );
  if (resultLimit !== expectedLimit) {
    throw new TypeError("Relevance federation result limit is inconsistent.");
  }
  const routes = parseRoutes(record.routes);
  const participatingByKey = new Map(
    routes.participating.map((route) => [routeKey(route), route]),
  );
  const results = array(record.results, MAX_RESULTS, "Relevance results")
    .map((item, index) => parseResult(item, index + 1, participatingByKey));
  const retainedContributionsByRoute = new Map<string, number>();
  const retainedProviderRanksByRoute = new Map<string, Set<number>>();
  for (const result of results) {
    const resultRouteKeys = result.contributions.map((item) => routeKey(item.route));
    unique(resultRouteKeys, "Relevance result contains duplicate route contributions.");
    for (const contribution of result.contributions) {
      const routeIdentity = routeKey(contribution.route);
      retainedContributionsByRoute.set(
        routeIdentity,
        (retainedContributionsByRoute.get(routeIdentity) ?? 0) + 1,
      );
      const providerRanks = retainedProviderRanksByRoute.get(routeIdentity) ?? new Set<number>();
      if (providerRanks.has(contribution.providerRank)) {
        throw new TypeError("Relevance route contains duplicate provider ranks.");
      }
      providerRanks.add(contribution.providerRank);
      retainedProviderRanksByRoute.set(routeIdentity, providerRanks);
    }
  }
  for (const [routeIdentity, retainedCount] of retainedContributionsByRoute) {
    const route = participatingByKey.get(routeIdentity);
    if (route === undefined || retainedCount > route.claimCount) {
      throw new TypeError("Relevance route contribution count is inconsistent.");
    }
  }
  const blockerCount = routes.nonparticipatingCount
    + routes.failedCount
    + routes.incompleteCount;
  const expectedState: SpatialRelevanceFederationState =
    blockerCount === 0
      ? "complete"
      : routes.participating.length > 0
      ? "partial"
      : "unavailable";
  if (
    results.length > resultLimit ||
    state !== expectedState ||
    (state === "unavailable" && results.length > 0)
  ) {
    throw new TypeError("Relevance federation state is inconsistent.");
  }
  unique(
    results.map((result) => braneReferenceKey(result.presentableParent)),
    "Relevance federation contains duplicate presentable parents.",
  );
  return {
    state,
    algorithmDigest,
    ...(record.focus_version_id == null ? {} : { focusVersionId: braneId(record.focus_version_id, "Relevance focus version") }),
    routeIdentity: routes.participating
      .map((route) => `${route.routeCoordinateDigest}:${route.requestRouteDigest}`)
      .join("\u0000"),
    results,
    sourceDiagnostics: routes.sourceDiagnostics,
  };
}

function parseRoutes(value: unknown): {
  readonly participating: readonly ParsedParticipatingRoute[];
  readonly nonparticipatingCount: number;
  readonly failedCount: number;
  readonly incompleteCount: number;
  readonly sourceDiagnostics: readonly SpatialRelevanceSourceDiagnostic[];
} {
  const record = exactRecord(value, [
    "participating",
    "nonparticipating",
    "failed",
    "incomplete",
  ], "Relevance routes");
  const participating = array(
    record.participating,
    MAX_ROUTES,
    "Participating relevance routes",
  ).map(parseParticipatingRoute);
  const nonparticipating = array(
    record.nonparticipating,
    MAX_ROUTES,
    "Nonparticipating relevance routes",
  ).map(parseNonparticipatingRoute);
  const failed = array(record.failed, MAX_ROUTES, "Failed relevance routes")
    .map(parseFailedRoute);
  if (participating.length + nonparticipating.length + failed.length > MAX_ROUTES) {
    throw new TypeError("Relevance route bound is invalid.");
  }
  unique(
    [...participating, ...nonparticipating, ...failed]
      .map((route) => route.sourcePluginId),
    "Relevance routes contain duplicate source plugins.",
  );
  const participatingByKey = new Map(
    participating.map((route) => [routeKey(route), route]),
  );
  const incomplete = array(
    record.incomplete,
    MAX_ROUTES,
    "Incomplete relevance routes",
  ).map(parseParticipatingRoute);
  unique(incomplete.map(routeKey), "Incomplete relevance routes are duplicated.");
  if (incomplete.some((route) =>
    !participatingRouteEqual(route, participatingByKey.get(routeKey(route)))
  )) {
    throw new TypeError("Incomplete relevance routes are inconsistent.");
  }
  const expectedIncompleteKeys = new Set(
    participating
      .filter((route) =>
        route.state !== "ready" ||
        route.coverage !== "complete" ||
        route.freshness !== "current"
      )
      .map(routeKey),
  );
  if (
    incomplete.length !== expectedIncompleteKeys.size ||
    incomplete.some((route) => !expectedIncompleteKeys.has(routeKey(route)))
  ) {
    throw new TypeError("Incomplete relevance routes do not match provider state.");
  }
  return {
    participating,
    nonparticipatingCount: nonparticipating.length,
    failedCount: failed.length,
    incompleteCount: incomplete.length,
    sourceDiagnostics: [
      ...nonparticipating.map(({ sourcePluginId }) => ({ sourcePluginId, state: "not_participating" as const })),
      ...failed.map(({ sourcePluginId, failureCode }) => ({ sourcePluginId, state: "failed" as const, failureCode })),
      ...incomplete.map(({ sourcePluginId, state, coverage, freshness }) => ({
        sourcePluginId, state: "incomplete" as const, providerState: state, coverage, freshness,
      })),
    ],
  };
}

function parseParticipatingRoute(value: unknown): ParsedParticipatingRoute {
  const record = exactRecord(value, [
    "source_plugin_id",
    "authority_id",
    "authority_mode_id",
    "route_kind",
    "route_coordinate_digest",
    "request_route_digest",
    "operation_id",
    "provider_id",
    "state",
    "coverage",
    "freshness",
    "corpus_revision",
    "indexed_through_revision",
    "claim_count",
  ], "Participating relevance route");
  const route = parseRoute(record, false);
  const state = oneOf(
    record.state,
    ["indexing", "ready", "degraded", "unavailable"] as const,
    "Relevance provider state",
  );
  const coverage = oneOf(
    record.coverage,
    ["complete", "partial", "lagging"] as const,
    "Relevance coverage",
  );
  const freshness = oneOf(
    record.freshness,
    ["current", "stale", "indeterminate"] as const,
    "Relevance freshness",
  );
  const corpusRevision = integer(
    record.corpus_revision,
    0,
    Number.MAX_SAFE_INTEGER,
    "Relevance corpus revision",
  );
  const indexedThroughRevision = integer(
    record.indexed_through_revision,
    0,
    Number.MAX_SAFE_INTEGER,
    "Relevance indexed-through revision",
  );
  const claimCount = integer(
    record.claim_count,
    0,
    MAX_RESULTS,
    "Relevance claim count",
  );
  if (indexedThroughRevision > corpusRevision) {
    throw new TypeError("Relevance indexed-through revision exceeds the corpus revision.");
  }
  if (
    coverage === "complete" &&
    (indexedThroughRevision !== corpusRevision || freshness !== "current")
  ) {
    throw new TypeError("Complete relevance coverage is inconsistent.");
  }
  if (
    coverage === "lagging" &&
    (indexedThroughRevision >= corpusRevision || freshness !== "stale")
  ) {
    throw new TypeError("Lagging relevance coverage is inconsistent.");
  }
  if (coverage === "partial" && freshness !== "indeterminate") {
    throw new TypeError("Partial relevance coverage is inconsistent.");
  }
  if (
    (state === "indexing" || state === "unavailable") &&
    (coverage === "complete" || claimCount !== 0)
  ) {
    throw new TypeError("Non-queryable relevance provider state is inconsistent.");
  }
  return {
    ...route,
    routeKind: oneOf(
      route.routeKind,
      ["host_local_projection", "authority_local_provider"] as const,
      "Relevance route kind",
    ),
    requestRouteDigest: digest(
      record.request_route_digest,
      "Relevance request route digest",
    ),
    operationId: canonicalUuid(record.operation_id, "Relevance operation identity"),
    providerId: identifier(record.provider_id, "Relevance provider"),
    state,
    coverage,
    freshness,
    corpusRevision,
    indexedThroughRevision,
    claimCount,
  };
}

function parseNonparticipatingRoute(value: unknown): ParsedRoute {
  const record = exactRecord(value, [
    "source_plugin_id",
    "authority_id",
    "authority_mode_id",
    "route_kind",
    "route_coordinate_digest",
  ], "Nonparticipating relevance route");
  const route = parseRoute(record, true);
  if (route.routeKind !== "not_participating") {
    throw new TypeError("Nonparticipating relevance route kind is invalid.");
  }
  return route;
}

function parseFailedRoute(
  value: unknown,
): (ParsedRoute & ParsedDiscoveryFailedRoute) | ParsedDiscoveryFailedRoute {
  const record = exactRecord(value, [
    "source_plugin_id",
    "failure_code",
  ], "Failed relevance route", [
    "authority_id",
    "authority_mode_id",
    "route_kind",
    "route_coordinate_digest",
    "request_route_digest",
  ]);
  const failureCode = identifier(record.failure_code, "Relevance route failure code");
  const sourcePluginId = identifier(
    record.source_plugin_id,
    "Relevance route source plugin",
  );
  const coordinateKeys = [
    "authority_id",
    "authority_mode_id",
    "route_kind",
    "route_coordinate_digest",
  ];
  const coordinateCount = coordinateKeys.filter((key) => Object.hasOwn(record, key)).length;
  if (coordinateCount === 0 && !Object.hasOwn(record, "request_route_digest")) {
    return { sourcePluginId, failureCode };
  }
  if (coordinateCount !== coordinateKeys.length) {
    throw new TypeError("Failed relevance route coordinates are incomplete.");
  }
  const route = parseRoute(record, false);
  if (route.routeKind === "not_participating") {
    throw new TypeError("Failed relevance route kind is invalid.");
  }
  return {
    ...route,
    failureCode,
    ...(record.request_route_digest === undefined
      ? {}
      : {
          requestRouteDigest: digest(
            record.request_route_digest,
            "Failed request route digest",
          ),
        }),
  };
}

function parseRoute(
  record: Record<string, unknown>,
  allowNonparticipating: boolean,
): ParsedRoute {
  const sourcePluginId = identifier(
    record.source_plugin_id,
    "Relevance route source plugin",
  );
  const authorityId = authorityIdentifier(
    record.authority_id,
    "Relevance route authority",
  );
  const authorityModeId = identifier(
    record.authority_mode_id,
    "Relevance route authority mode",
  );
  const [authorityPlugin, authorityMode] = authorityCoordinates(authorityId);
  if (authorityPlugin !== sourcePluginId || authorityMode !== authorityModeId) {
    throw new TypeError("Relevance route authority coordinate is inconsistent.");
  }
  const routeKinds = allowNonparticipating
    ? ["not_participating"] as const
    : ["host_local_projection", "authority_local_provider"] as const;
  return {
    sourcePluginId,
    authorityId,
    authorityModeId,
    routeKind: oneOf(record.route_kind, routeKinds, "Relevance route kind"),
    routeCoordinateDigest: digest(
      record.route_coordinate_digest,
      "Relevance route coordinate digest",
    ),
  };
}

function parseResult(
  value: unknown,
  expectedRank: number,
  participatingByKey: ReadonlyMap<string, ParsedParticipatingRoute>,
): ParsedResult {
  const record = exactRecord(value, [
    "rank",
    "target",
    "facet",
    "presentable_parent",
    "source_lineage",
    "contributions",
  ], "Relevance result");
  const rank = integer(record.rank, 1, MAX_RESULTS, "Federated relevance rank");
  if (rank !== expectedRank) {
    throw new TypeError("Federated relevance ranks are not contiguous.");
  }
  const target = parseBraneReference(record.target);
  const facet = parseFacet(record.facet);
  const presentableParent = parseBraneReference(record.presentable_parent);
  const sourceLineage = parseSourceLineage(record.source_lineage);
  const contributions = array(
    record.contributions,
    MAX_CONTRIBUTIONS,
    "Relevance contributions",
    1,
  ).map((item) => parseContribution(item, participatingByKey));
  const [parentPlugin] = authorityCoordinates(presentableParent.authorityId);
  if (
    facet.sourcePluginId !== parentPlugin ||
    target.authorityId !== presentableParent.authorityId ||
    !(sourceLineage.length === 0 &&
      braneReferencesEqual(target, presentableParent) &&
      target.braneTypeId === target.versionBraneTypeId &&
      target.braneId === target.versionBraneId) &&
      !sourceLineage.some((item) => braneReferencesEqual(item.source, presentableParent)) ||
    contributions.some((item) =>
      !braneReferencesEqual(item.presentableParent, presentableParent) ||
      (item.sourceLineage.length === 0 && !(
        braneReferencesEqual(item.target, item.presentableParent) &&
        item.target.braneTypeId === item.target.versionBraneTypeId &&
        item.target.braneId === item.target.versionBraneId
      ))
    )
  ) {
    throw new TypeError("Relevance result source identity is inconsistent.");
  }
  return {
    rank,
    target,
    facet,
    presentableParent,
    sourceLineage,
    contributions,
  };
}

function parseContribution(
  value: unknown,
  participatingByKey: ReadonlyMap<string, ParsedParticipatingRoute>,
): ParsedContribution {
  const record = exactRecord(value, [
    "route",
    "provider",
    "provider_rank",
    "target",
    "facet",
    "presentable_parent",
    "source_lineage",
    "evidence",
    "basis",
  ], "Relevance contribution", ["score_details"]);
  const parsedRoute = parseContributionRoute(record.route);
  const route = participatingByKey.get(routeKey(parsedRoute));
  if (
    route === undefined ||
    route.routeCoordinateDigest !== parsedRoute.routeCoordinateDigest ||
    route.requestRouteDigest !== parsedRoute.requestRouteDigest
  ) {
    throw new TypeError("Relevance contribution route is outside the federation.");
  }
  const provider = parseProvider(record.provider);
  const scoreDetails = parseRelevanceScore(record.score_details, provider);
  if (provider.providerId !== route.providerId) {
    throw new TypeError("Relevance contribution provider is inconsistent.");
  }
  const basis = parseBasis(record.basis);
  if (
    basis.providerId !== provider.providerId ||
    basis.algorithmDigest !== provider.algorithmDigest ||
    basis.corpusId !== provider.corpusId ||
    basis.indexGeneration !== provider.indexGeneration ||
    basis.rankingSpaceDigest !== provider.rankingSpaceDigest ||
    basis.corpusRevision !== route.corpusRevision ||
    basis.indexedThroughRevision !== route.indexedThroughRevision ||
    basis.coverage !== route.coverage ||
    basis.freshness !== route.freshness
  ) {
    throw new TypeError("Relevance contribution basis is inconsistent.");
  }
  const providerRank = integer(
    record.provider_rank,
    1,
    MAX_RESULTS,
    "Provider-local relevance rank",
  );
  if (providerRank > route.claimCount) {
    throw new TypeError("Relevance provider rank exceeds route claim count.");
  }
  return {
    route,
    provider,
    providerRank,
    ...(scoreDetails === undefined ? {} : { scoreDetails }),
    target: parseBraneReference(record.target),
    facet: parseFacet(record.facet),
    presentableParent: parseBraneReference(record.presentable_parent),
    sourceLineage: parseSourceLineage(record.source_lineage),
    evidence: parseEvidence(record.evidence),
  };
}

function parseContributionRoute(value: unknown): ParsedContributionRoute {
  const record = exactRecord(value, [
    "source_plugin_id",
    "authority_id",
    "authority_mode_id",
    "route_kind",
    "route_coordinate_digest",
    "request_route_digest",
  ], "Relevance contribution route");
  const route = parseRoute(record, false);
  return {
    ...route,
    routeKind: oneOf(
      route.routeKind,
      ["host_local_projection", "authority_local_provider"] as const,
      "Contribution route kind",
    ),
    requestRouteDigest: digest(
      record.request_route_digest,
      "Contribution request route digest",
    ),
  };
}

function parseProvider(value: unknown): ParsedProvider {
  const record = exactRecord(value, [
    "provider_id",
    "provider_plugin_id",
    "provider_class",
    "provider_runtime_artifact_digest",
    "algorithm_id",
    "algorithm_digest",
    "corpus_id",
    "index_generation",
    "ranking_space_id",
    "ranking_space_digest",
    "rerank_rule_digest",
  ], "Relevance provider");
  identifier(record.provider_class, "Relevance provider class");
  identifier(record.algorithm_id, "Relevance algorithm identity");
  digest(record.rerank_rule_digest, "Relevance rerank rule digest");
  return {
    providerId: identifier(record.provider_id, "Relevance provider"),
    providerPluginId: identifier(
      record.provider_plugin_id,
      "Relevance provider plugin",
    ),
    providerRuntimeArtifactDigest: digest(
      record.provider_runtime_artifact_digest,
      "Relevance provider runtime digest",
    ),
    algorithmDigest: digest(record.algorithm_digest, "Relevance algorithm digest"),
    corpusId: identifier(record.corpus_id, "Relevance corpus"),
    indexGeneration: integer(
      record.index_generation,
      0,
      Number.MAX_SAFE_INTEGER,
      "Relevance index generation",
    ),
    rankingSpaceId: identifier(record.ranking_space_id, "Relevance ranking space"),
    rankingSpaceDigest: digest(
      record.ranking_space_digest,
      "Relevance ranking space digest",
    ),
  };
}

function parseBasis(value: unknown): ParsedBasis {
  const record = exactRecord(value, [
    "provider_id",
    "algorithm_digest",
    "corpus_id",
    "index_generation",
    "ranking_space_digest",
    "corpus_revision",
    "indexed_through_revision",
    "coverage",
    "freshness",
  ], "Relevance basis");
  const corpusRevision = integer(
    record.corpus_revision,
    0,
    Number.MAX_SAFE_INTEGER,
    "Basis corpus revision",
  );
  const indexedThroughRevision = integer(
    record.indexed_through_revision,
    0,
    Number.MAX_SAFE_INTEGER,
    "Basis indexed-through revision",
  );
  const coverage = oneOf(
    record.coverage,
    ["complete", "partial", "lagging"] as const,
    "Basis coverage",
  );
  const freshness = oneOf(
    record.freshness,
    ["current", "stale", "indeterminate"] as const,
    "Basis freshness",
  );
  return {
    providerId: identifier(record.provider_id, "Basis provider"),
    algorithmDigest: digest(record.algorithm_digest, "Basis algorithm digest"),
    corpusId: identifier(record.corpus_id, "Basis corpus"),
    indexGeneration: integer(
      record.index_generation,
      0,
      Number.MAX_SAFE_INTEGER,
      "Basis index generation",
    ),
    rankingSpaceDigest: digest(
      record.ranking_space_digest,
      "Basis ranking space digest",
    ),
    corpusRevision,
    indexedThroughRevision,
    coverage,
    freshness,
  };
}

function parseBraneReference(value: unknown): BraneReference {
  const record = exactRecord(value, [
    "authority_id",
    "brane_type_id",
    "brane_id",
    "version_brane_type_id",
    "version_brane_id",
  ], "Relevance brane reference");
  return {
    authorityId: authorityIdentifier(record.authority_id, "Brane authority"),
    braneTypeId: identifier(record.brane_type_id, "Brane type"),
    braneId: braneId(record.brane_id, "Brane identity"),
    versionBraneTypeId: identifier(
      record.version_brane_type_id,
      "Version brane type",
    ),
    versionBraneId: braneId(record.version_brane_id, "Version brane identity"),
  };
}

function parseFacet(value: unknown): FacetReference {
  const record = exactRecord(value, [
    "source_plugin_id",
    "facet_id",
    "facet_declaration_digest",
  ], "Relevance facet");
  return {
    sourcePluginId: identifier(record.source_plugin_id, "Facet source plugin"),
    facetId: identifier(record.facet_id, "Facet identity"),
    facetDeclarationDigest: digest(
      record.facet_declaration_digest,
      "Facet declaration digest",
    ),
  };
}

function parseSourceLineage(value: unknown): readonly SourceLineage[] {
  return array(value, MAX_LINEAGE_ITEMS, "Relevance source lineage", 0)
    .map((item) => {
      const record = exactRecord(
        item,
        ["relation_type_id", "source"],
        "Relevance source lineage item",
      );
      return {
        relationTypeId: identifier(
          record.relation_type_id,
          "Source-lineage relation",
        ),
        source: parseBraneReference(record.source),
      };
    });
}

function parseEvidence(value: unknown): ParsedEvidence {
  const record = exactRecord(
    value,
    ["evidence_type_id", "evidence_digest"],
    "Relevance evidence",
  );
  return {
    evidenceTypeId: identifier(record.evidence_type_id, "Evidence type"),
    evidenceDigest: digest(record.evidence_digest, "Evidence digest"),
  };
}

function routeKey(route: ParsedRoute): string {
  return `${route.sourcePluginId}\u0000${route.authorityId}\u0000${route.authorityModeId}`;
}

function participatingRouteEqual(
  left: ParsedParticipatingRoute,
  right: ParsedParticipatingRoute | undefined,
): boolean {
  return right !== undefined &&
    routeKey(left) === routeKey(right) &&
    left.routeKind === right.routeKind &&
    left.routeCoordinateDigest === right.routeCoordinateDigest &&
    left.requestRouteDigest === right.requestRouteDigest &&
    left.operationId === right.operationId &&
    left.providerId === right.providerId &&
    left.state === right.state &&
    left.coverage === right.coverage &&
    left.freshness === right.freshness &&
    left.corpusRevision === right.corpusRevision &&
    left.indexedThroughRevision === right.indexedThroughRevision &&
    left.claimCount === right.claimCount;
}

export function braneReferencesEqual(left: BraneReference, right: BraneReference): boolean {
  return braneReferenceKey(left) === braneReferenceKey(right);
}

function braneReferenceKey(reference: BraneReference): string {
  return [
    reference.authorityId,
    reference.braneTypeId,
    reference.braneId,
    reference.versionBraneTypeId,
    reference.versionBraneId,
  ].join("\u0000");
}

export function authorityCoordinates(value: string): readonly [string, string] {
  const parts = value.split("/");
  if (parts.length !== 2 || !IDENTIFIER.test(parts[0]!) || !IDENTIFIER.test(parts[1]!)) {
    throw new TypeError("Relevance authority identity is invalid.");
  }
  return [parts[0]!, parts[1]!];
}

function exactRecord(
  value: unknown,
  requiredKeys: readonly string[],
  label: string,
  optionalKeys: readonly string[] = [],
): Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    throw new TypeError(`${label} is invalid.`);
  }
  const record = value as Record<string, unknown>;
  const admitted = new Set([...requiredKeys, ...optionalKeys]);
  if (
    requiredKeys.some((key) => !Object.hasOwn(record, key)) ||
    Object.keys(record).some((key) => !admitted.has(key))
  ) {
    throw new TypeError(`${label} shape is invalid.`);
  }
  return record;
}

function array(
  value: unknown,
  maximum: number,
  label: string,
  minimum = 0,
): readonly unknown[] {
  if (!Array.isArray(value) || value.length < minimum || value.length > maximum) {
    throw new TypeError(`${label} is invalid.`);
  }
  return value;
}

function scalar(value: unknown, maximum: number, label: string): string {
  if (
    typeof value !== "string" ||
    value !== value.trim() ||
    [...value].length < 1 ||
    [...value].length > maximum ||
    /[\u0000-\u001f\u007f]/u.test(value)
  ) {
    throw new TypeError(`${label} is invalid.`);
  }
  return value;
}

function identifier(value: unknown, label: string): string {
  const result = scalar(value, MAX_ID_LENGTH, label);
  if (!IDENTIFIER.test(result)) throw new TypeError(`${label} is invalid.`);
  return result;
}

function authorityIdentifier(value: unknown, label: string): string {
  const result = scalar(value, MAX_AUTHORITY_ID_LENGTH, label);
  authorityCoordinates(result);
  return result;
}

export function braneId(value: unknown, label: string): string {
  return scalar(value, MAX_ID_LENGTH, label);
}

export function canonicalUuid(value: unknown, label: string): string {
  const result = scalar(value, 36, label);
  if (!UUID.test(result)) throw new TypeError(`${label} is invalid.`);
  return result;
}

function digest(value: unknown, label: string): string {
  if (typeof value !== "string" || !SHA256.test(value)) {
    throw new TypeError(`${label} is invalid.`);
  }
  return value;
}

export function integer(
  value: unknown,
  minimum: number,
  maximum: number,
  label: string,
): number {
  if (!Number.isSafeInteger(value) || (value as number) < minimum || (value as number) > maximum) {
    throw new TypeError(`${label} is invalid.`);
  }
  return value as number;
}

function oneOf<const Values extends readonly string[]>(
  value: unknown,
  values: Values,
  label: string,
): Values[number] {
  if (typeof value !== "string" || !values.includes(value)) {
    throw new TypeError(`${label} is invalid.`);
  }
  return value as Values[number];
}

function unique(values: readonly string[], message: string): void {
  if (new Set(values).size !== values.length) throw new TypeError(message);
}
