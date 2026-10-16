# ADR-156: Authority-Affine Relevance Providers And Federated Retrieval Boundary

Date: 2026-09-04

## Status

Accepted

Amended by ADR-175 on 2026-10-16: instance-owned vectors and projection records
reside beside their source records in the selected database. Host-local projection
does not imply a local SQLite file. Native search/storage belongs to that adapter;
provider-owned ranking, scoped disclosure and explicit external authority remain.

Accepted on 2026-09-04 for local/LAN/remote conversation relevance without mandatory host indexes or embeddings.
Amended by ADR-167 on 2026-09-25/28: proved rejection differs from uncertainty;
same-scope host-local read-only recovery restores availability, never old outcomes or replay authority.
Amended by ADR-166 on 2026-09-10 for shared feedback and provider-owned interpretation.
Amended by ADR-158 on 2026-09-04: prepublication v1 adds authority kind and conditional
connection presence for plugin-local host-local or connectionless authority-local routes.
Amended by ADR-161 on 2026-09-04: Core owns host-local Jobs; authority-local providers own their equivalent, including bounded plugin-local maintenance workers and databases.
Amended by ADR-161 on 2026-09-30: proved completed projection compatibility permits
release changes under current authority; missing proof never establishes a need to rebuild.
Amended by ADR-161 on 2026-10-01: canonical settings history may prove neutral source-settings revisions for the same Core-local dataset; fresh route authority and Jobs remain required, without copying, synchronization or fallback.

Amends: ADR-004, ADR-064, ADR-140, ADR-151, ADR-154, ADR-155
Builds on ADR-010, ADR-013, ADR-023, ADR-028, ADR-034, ADR-040, ADR-065, ADR-074,
ADR-079, ADR-097, ADR-117, ADR-118, ADR-128, and ADR-150.

In-place amended on 2026-09-10 for immutable messages, paged whole-conversation focus
and lexical message-lane replacement; ADR-140/155 record precedence.
Clarified on 2026-09-25: ADR-153 authorized contextual views may consume validated
hits without changing contracts or granting view assets, content/vector release or effects.
In-place amended with owner approval on 2026-09-27 for optional cosine presentation metadata (scope below).
Clarified on the owner's 2026-09-28 hybrid-ranking instruction: separately normalized lexical and embedding blocks may form a versioned provider-owned cosine space.
## Context

Bounded scans cannot cover all branes; independent authorities need relevance without duplicated corpora or client re-embedding.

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

Providers may use embeddings, lexical, graph, temporal, symbolic, domain-specific or hybrid evidence without inventing vectors or cosine scores.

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

Core-local material normally uses host-local projection; private, LAN or cloud
databases may use authority-local providers. External material stays beside its
authority, without a host mirror. Declining semantics never disables ordinary CRUD.

The effective route seals the exact plugin release, facet declaration, selected
authority mode and settings selection, authority and connection-or-absence binding,
provider runtime and contract, grants, corpus, algorithm or vector space, and
index generation. Drift makes retained operation custody ineligible. ADR-161 alone
admits proved completed-base reuse with fresh current authority; neither rule allows
hidden branching, provider substitution or placement changes after dispatch.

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

Provider/facet quotas, target grouping, and bounded diversification prevent flooding. Output records participating, nonparticipating, failed, and incomplete
routes; it never hides an absent corpus.

### Optional Cosine Score Disclosure For Presentation

Providers may add `metric: cosine_similarity` only for unchanged canonical-decimal raw
cosine in `[-1, 1]`, retaining exact ranking-space and score-semantics identities.
A provider may compute cosine over a declared concatenation of separately normalized lexical and embedding blocks. The weights, tokenization, IDF corpus, query passage selection and zero-block handling belong to its versioned ranking recipe. This is a different ranking space from raw model embeddings; neither feedback-adjusted priority nor an arbitrary blended scalar may claim cosine.
Absent metric is unqualified. Core validates metric/range without recomputing features or inferring cosine.
Federated and message `score_details` preserve the original provider contribution, never the fused rank.
A disposable Shell visibility threshold applies independently to declared cosine,
preserving provider and federation order. Keep a target if any qualified score meets
the threshold or any contribution is unqualified; identify unfilterable evidence.
This is not cross-provider normalization or calibration: model spaces may have different
distributions. Providers retain query aggregation; the control does not imply latest-prompt-only relevance.
Filtered pages never prove no match. Rank-derived salience cannot replace absent cosine.
Compared with discarding scores or mislabeling ranks, optional disclosure retains useful
evidence without excluding unscored sources. Canonical reads, freshness, permissions,
identity and ordering stay unchanged; no durable state, effect, index or egress is added.

### Projection Lifecycle, Freshness, And Deletion

Embeddings and indexes are rebuildable projections bound to source versions,
facets, production recipes, ranking/vector space, privacy scope, and immutable
generation. Persistent providers expose restart-safe progress and may atomically
promote a caught-up shadow generation; incompatible spaces are never mixed.
Release-byte changes alone do not change vector meaning: ADR-161 governs verified
semantic reuse, immutable history and model-free transfer into a fresh current route.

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

- **Global Core vector index:** duplicates remote corpora and centralizes algorithms against authority/custody.
- **Direct plugin-to-Shell results:** lose shared identity, policy, freshness, provenance and failure semantics.
- **Mandatory embeddings/one score:** exclude valid graph, temporal, exact-match and domain relevance.
- **Storage-implied semantics:** storage authority grants neither indexing nor egress; modes may decline participation.
- **Query-scoped scans:** cannot meet multimillion-object interactive latency.

## Consequences

Exact contracts, authority and coverage add conformance work; ANN and model performance require measurement.
