# ADR-156: Authority-Affine Relevance Providers And Federated Retrieval Boundary

Date: 2026-09-04

## Status

Accepted

Amended by ADR-167 on 2026-09-25 for owner-proved query completion, withheld
response diagnosis and exact-scope recovery. A completed host-local response
rejection is distinct from uncertain execution; later validated same-scope
availability does not settle older unknown effects or grant replay authority.

Amended by ADR-166 on 2026-09-10 for shared contextual feedback facts and
provider-owned interpretation through the feedback contract leaf.

Accepted on 2026-09-04 for conversation-specific relevance across local, LAN,
and remote branes without a mandatory host index or embedding algorithm.

Amended by ADR-158 on 2026-09-04. Before first publication, relevance v1 adds
exact authority kind and conditional connection presence so plugin-local
authority can use host-local or connectionless authority-local routing.

Amended by ADR-161 on 2026-09-04. Core owns durable host-local projection Jobs;
authority-local providers own their durable equivalent, including the bounded
plugin-local maintenance worker and database path.

Amends: ADR-004, ADR-064, ADR-140, ADR-151, ADR-154, ADR-155

Builds on ADR-010, ADR-013, ADR-023, ADR-028, ADR-034, ADR-040, ADR-065, ADR-074,
ADR-079, ADR-097, ADR-117, ADR-118, ADR-128, and ADR-150.

In-place amended on 2026-09-10 for immutable messages, paged whole-conversation
focus, and replacement of the lexical Shell lane. ADR-140/155 record precedence.

Clarified on 2026-09-25: ADR-153's independently authorized contextual views
may consume validated targets. This changes no relevance response, facet,
disclosure or effect authority. A provider cannot inject view assets or cause
query text/vectors to be released to frontend code by returning a relevant hit.

## Context

ADR-140/151/155's bounded lexical windows and 256-target snapshots cannot discover
all eligible messages and records. ADR-154 also forbids an external-record search
index. Yet conversations, local records, shared CRM and ERP data are independent
authorities that must contribute relevant branes. Per-client re-embedding wastes
work; a mandatory host vector store excludes authority-native and specialist methods.

The admission gate is met: semantic lanes, local/external records, embeddings, and
Spatial are concrete consumers. Durable projections, cross-plugin contracts, authority,
egress, and federated failures change. A global index, authority-local indexes,
query-scoped scans, and deferral have materially different costs.

## Decision

Immutable branes use identical stable/version references without a version relation.
Core canonical adapters materialize messages and records through one host projection
contract; plugin-owned sources retain their declared authority. Inert semantic sources
may declare event/projection types and inert capability contract packages without an
entrypoint. Clarified on 2026-09-25: ADR-117 contract definitions do not make such a
source executable or grant provision, invocation or requirement authority. All other
semantic-only admission restrictions remain; a contract steward without semantic
source declarations remains source-only. Activation executes no code,
migrations, streams or effects. Focus includes every retained eligible message, including
pending submitted input; bounded pages transport the complete sealed membership.
Providers interpret ADR-166 feedback and aggregate relevance. This replaces the lexical
message lane before release, with no compatibility requirement.

Branespace admits a provider-neutral **relevance federation**. A relevance
provider makes bounded, time-qualified claims that exact brane versions are
relevant to one exact conversation focus and purpose. Relevance claims,
features, embeddings, scores, ranks, indexes, and federation output are derived
and replaceable; they never become branes, relations, events, canonical record
truth, or universal confidence.

Embeddings are one default. Providers may use lexical, graph, temporal, symbolic,
domain-specific or hybrid evidence without inventing vectors or cosine scores.

### Generic Relevance Grammar

The exact public identities are:
```text
contract steward       ai.branespace.core.relevance
capability             relevance.query
contract               relevance.query.v1
request schema         relevance.query.request.v1
response schema        relevance.query.response.v1
authority scope        relevance.query.authority_scope.v1
public projection      relevance.federation.v1
manifest families      semantic_facets, relevance_routes
```

The kernel owns provider-neutral types and ports for this closed grammar. The
inert steward owns only ADR-117 packages. Neither contains an index, embedding
model, ranking algorithm, data adapter, domain field, or provider preference.

An application-built request seals:

```text
caller and purpose
focus conversation and exact completed-content watermark
bounded query representation and modality
eligible target classes and result bound
selected authority, provider, release, runtime, and contract coordinates
privacy, tenant, connection-or-explicit-absence, grant, deadline, and operation coordinates
```

A provider response consists of an ordered, bounded set of relevance claims.
Each accepted claim names:

```text
exact authority-qualified target brane and version
exact declared semantic facet and presentable parent/source lineage
provider-local rank and typed evidence coordinate
provider, algorithm, corpus, index-generation, and ranking-space coordinates
canonical corpus revision and indexed-through revision
coverage and freshness state
```

A score is optional and meaningful only under its exact ranking-space and score
semantics. A claim grants no read, mutation, relation, Agent context, or egress.
The application coordinator owns request construction, routing, validation,
federation, currentness, and public projection. The provider owns features,
candidate discovery, ranking, score meaning, and its private projection.

### Mode-Independent Semantic Facets

An activated source plugin may declare bounded **semantic facets** for its brane
types. A facet is mode-independent domain meaning: exact stable/version identity
pattern, canonical material selector, modality, bounded representation recipe,
presentable parent/source relation, and inherited privacy and custody. Core
does not infer fields, serialize whole records, or inspect plugin databases.

Facet declarations are inert. Discovery, installation, activation, opening a
view, selecting a data source, or declaring a facet performs no read,
backfill, embedding, network request, migration, or grant. Multimodal material
and embedding authority require their own accepted contract; this decision
does not reinterpret text-only `model.embed.v1`.

Plugins do not write arbitrary vectors into a global store. A host projector
receives only authorized canonical facet material through a bounded feed; an
authority-local provider indexes only its authority. A specialist plugin may
register a conforming provider, but selection and invocation remain host policy.

### Authority-Affine Placement And Optional Participation

The semantic projection follows canonical data authority. A plugin declares
routes supported by each immutable authority mode; Core owns the selected mode,
optional semantic enablement, grants, route resolution, and revalidation. Data
authority, semantic participation, placement, and embedding are separate.

For each selected authority mode the effective route is exactly one of:

```text
not_participating
host_local_projection
authority_local_provider
```

Core-local material normally uses a host-local projection. A plugin-private
local database, LAN service, or cloud database may use an authority-local
provider. External material is indexed beside its authority, not mirrored into
a host corpus. A mode may decline semantics without disabling ordinary CRUD.

The effective route seals the exact plugin release, facet declaration, selected
authority mode and settings selection, authority and connection-or-absence binding,
provider runtime and contract, grants, corpus, algorithm or vector space, and
index generation. Drift makes the route ineligible. The plugin may implement
mode-specific storage and computation but cannot secretly branch, substitute a
provider, or change placement after dispatch.

Changing authority mode selects another dataset, not synchronization. Old
routes and jobs are fenced; a dormant projection cannot answer. The new route
participates only after proving readiness and coverage. An outage never falls
back to the old dataset or creates a local remote-data mirror.

### Exact Query Disclosure Modes

Every authority-local invocation chooses one declared request mode; no failure
or optimization silently changes it:

```text
host_vector
  Core sends a bounded query vector plus its exact vector-space digest only to
  providers that advertise that identical space.
authority_query
  Core sends bounded, purpose-selected query material and the authority embeds
  or otherwise interprets it inside its private ranking space.
```

Equal dimensions or a shared distance name do not establish vector-space
compatibility. The vector-space digest commits provider artifact, model and
revision, dimensions, modality-specific preprocessing, encoding,
normalization, and distance semantics. Query vectors remain sensitive derived
content and require destination-scoped egress authority. `authority_query`
discloses content and requires the stronger exact content-egress, retention,
cost, and downstream-provider authority. Selecting a remote record store or
configuring its connection grants neither mode.

The exact closed `relevance.query.authority_scope.v1` value commits caller and purpose; selected authority kind, provider, plugin release, runtime, contract, corpus, privacy, tenant, exact settings selection, connection binding or explicit absence, and request mode;
exactly one disclosure class (`query_vector` with exact vector-space digest, or `query_content` with exact modality and material class); and destination and egress class. Unknown fields are invalid; the scope contains no query content, vector, credential, or secret.
The matching grant and operation seal separately bind its digest, deadline, and nonce. Its use is recipient- and operation-scoped and non-bearer; no connection or other authority substitutes. Another later-admitted representation inherits no permission by analogy.

### Federated Ranking And Comparability

The coordinator fans out only to eligible ready routes under provider, result,
and deadline bounds. It validates each result against its sealed authority and
current source. Providers return identities and evidence, not display content;
presentation rereads through the existing authorized source surface.

Raw scores may be merged only when every contributing result proves the exact
same ranking-space and score-semantics identity and the same exact-rerank rule.
Otherwise they are incomparable. A selected versioned federation strategy may
combine ordinal ranks using fair interleaving, reciprocal-rank fusion, quotas,
or another declared algorithm while retaining each original provider rank and
evidence coordinate. Core and the Shell never normalize unrelated cosine,
lexical, graph, or proprietary scores onto a fabricated universal scale.

Provider/facet quotas, target grouping, and bounded diversification prevent
flooding. Output records participating, nonparticipating, failed, and incomplete
routes; it never hides an absent corpus.

### Projection Lifecycle, Freshness, And Deletion

Embeddings and indexes are rebuildable projections bound to source versions,
facets, production recipes, ranking/vector space, privacy scope, and immutable
generation. Persistent providers expose restart-safe progress and may atomically
promote a caught-up shadow generation; incompatible spaces are never mixed.

Every response reports canonical corpus and `indexed-through` revisions.
`complete` means every eligible mutation through that revision is indexed or
provably ineligible in the generation; unresolved or failed work makes coverage
partial. Providers expose `indexing`, `ready`, `degraded`, and `unavailable`;
coverage is `complete`, `partial`, or `lagging`. Only ready, complete coverage with zero
claims means that the authority proved no relevant result under that query.

Replacement, tombstone, permission loss, disablement, authority switch, or
facet drift makes material ineligible immediately even if cleanup lags. The
authority filters before release and Core revalidates every final identity.
Unknown, stale, unauthorized, malformed, or foreign claims are rejected.

Installation and ordinary application writes never wait for indexing.
Authorized background work uses durable idempotent jobs or an authority-owned
equivalent with observable watermark and recovery. Multiple clients must not
backfill one shared authority independently. Index failure does not disable CRUD.

### Security, Failure, And Consumer Boundaries

Risk derives from exact capability, disclosure, destination, connection, model,
and effect contract. Secrets remain connection-owned references and never enter
semantic state. A service credential, tenant id, or working connection is not
user authorization. Filtering unrestricted remote hits afterwards is forbidden.

Timeout, provider absence, stale coverage, invalid output, and denied egress
are explicit per-authority unavailable states, not empty result sets. A trusted
interactive surface may present a visibly partial federation. A consumer that
requires complete evidence, including Agent-context construction, must reject
partial coverage unless its own separately admitted profile explicitly allows
it. Relevance publication never itself supplies Agent context.

Read-only search has no mutation authority. Paid or remote indexing may have
cost, egress, and uncertain-effect semantics under its own contracts and is not
blindly retried. Private material never enters public errors or projections.

### Amendments To Existing Boundaries

ADR-140, ADR-151, and ADR-155 retain historical v1/v2 semantics. The active message
lane uses relevance contracts for arbitrary-brane discovery, persistent indexing,
target corpora beyond 256, model-backed ranking, and background projection work.
No old coordinate is reinterpreted.

ADR-154's external database remains singular canonical truth with no local record
mirror, synchronization, or host search index. Its no-search-index rule is amended
to permit a derived relevance projection owned and queried by the exact external
authority route. It returns only qualified identities and evidence through this
contract; it is neither record truth nor a generic database capability.

ADR-064 is amended to admit the closed inert `semantic_facets` and
`relevance_routes` manifest families; they add no execution or authority. ADR-004's
external facade gains exactly `branespace.plugin_api.contracts.relevance.query_v1`,
exposing only v1 constants, types, bounds, and validators, with no index, database,
connection, secret resolver, provider selection, or ambient service.

### Explicit Non-Goals

This decision does not choose HNSW, pgvector, cosine, a model, chunker, reranker,
database, layout, UI, endpoint, or benchmark. It admits no universal vector space,
Core-owned ranking, ambient database access, arbitrary vector contribution, durable
similarity relation, implicit mirror, synchronization, offline remote fallback,
cross-authority transaction, automatic fetch, or unvalidated result. Multimodal
decoding, image-region extraction, artifact-byte release, remote provisioning,
tenancy, billing, and Agent disclosure remain separate boundaries.

## Alternatives Considered

- **One Core-owned global vector index.** Rejected because it duplicates remote
  corpora, centralizes algorithms, and contradicts authority and local custody.
- **Expose plugin search results directly to the Shell.** Rejected because it loses
  common identity, policy, freshness, provenance, federation, and failure semantics.
- **Require embeddings and one score.** Rejected because spaces are incomparable
  and graph, temporal, exact-match, and domain relevance are valid.
- **Infer semantics from storage settings.** Rejected because data authority grants
  neither background indexing nor query egress, and modes may not participate.
- **Keep query-scoped scans.** Rejected because they cannot meet multimillion-object
  relevance at interactive latency.

## Consequences

Plugins contribute qualified branes while retaining databases, vectors, and algorithms.
Local plugins can use host-managed projections; remote and specialist providers compute
at their authority. Federation does not treat their scores as equivalent.
The cost is a contract family, facet declarations, authority-qualified routes, explicit
egress, projection lifecycle, coverage watermarks, conformance work, and partial failures.
ANN and model performance require measurement of the actual implementation.
