# ADR-161: Durable Relevance Projection Maintenance Authority Boundary

Date: 2026-09-04

## Status

Accepted

Amended by ADR-167 on 2026-09-17 for explicit registered recovery delegating
exact-target work to the existing host-local maintenance owner. The worker facet
stays private; ordinary Shell traffic and status reads cannot acquire work, and
existing authority and uncertainty fences remain unchanged.

In-place amended on 2026-09-22, with ADR-167, after the owner authorized an
explicit discard-and-rebuild action that preserves uncertain attempt history.

Clarified with ADR-157 on 2026-09-23: model-declared modalities select material
facets. Images require separate model authority alongside source and Job authority,
with unchanged generation, dispatch, uncertainty, and recovery rules. Amended on
2026-09-23 with owner approval for explicit, target-fenced operator reindexing.

Accepted on 2026-09-04 for restart-safe relevance without per-client remote
backfill or ambient plugin database/worker authority. Amended the same day to
place target/ranking selection in the provider's pure planner, retaining Core
sealing, authorization, generation, currentness, and validation.

Amends: ADR-013, ADR-156, ADR-158

Builds on ADR-008, ADR-010, ADR-016, ADR-023, ADR-028, ADR-034, ADR-040, ADR-064,
ADR-074, ADR-079, ADR-117, ADR-118, ADR-121, ADR-150, ADR-154, and ADR-157.

In-place amended on 2026-09-10 to apply the existing host maintenance boundary
to canonical immutable messages and their archive/restore/delete change feed.
The source adapter owns canonical materialization; providers own vector storage
and physical index maintenance, including bounded model-free compaction.

## Context

ADR-156 requires durable relevance work without assigning its exact owner;
ADR-158 defers persistent plugin-local relevance pending that boundary.
Core-local messages and records need one host projection, while shared CRM/ERP
and plugin-local sources must index beside canonical authority without ambient
host database custody. The admission gate is met: Job truth, restart ownership,
transactions, readiness, and coordination differ materially between Core-owned,
provider-owned, per-client, synchronous, and deferred work. This choice is
independent of an index algorithm, model, plugin, datastore, or endpoint.

## Decision

In-place amendment on 2026-09-10: Core-owned immutable message sources use the
same host projection Jobs, generation custody, embedding authority, and worker
contract as domain-record sources. Their rebuildable, contiguous mutation feed
includes accepted input, published output, and archive/restore/deletion
eligibility changes. A source adapter supplies canonical material and validates
references; it does not select a scoring algorithm or own another vector index.

Relevance projection maintenance follows the effective ADR-156 placement. It has exactly two ownership regimes:

- `host_local_projection`: Core owns durable maintenance Job, target generation,
  source checkpoint, attempt fencing, and promotion authority.
- `authority_local_provider`: The selected canonical authority/provider owns durable
  work, claims/leases, retries, generation, checkpoint, and promotion. Core owns none
  of those records and observes only bounded readiness and watermarks.

The selected relevance provider continues to own features, embeddings, index representation,
ANN or other ranking implementation, private projection state, and score meaning in both
regimes. Source canonical truth remains with its existing authority. A route kind never
changes because maintenance is slow or unavailable.

Jobs, queues, leases, checkpoints, embeddings, indexes, receipts, and active projection
generations are derived state. They are not branes, relations, canonical records, durable
similarity claims, or permission to read or present a result.

### Host-Local Maintenance

The exact host-owned identities are:

```text
Job type                 relevance.projection.host_local.v1
Job metadata             relevance.projection.host_local.job_metadata.v1
Job authorization        relevance.projection.host_local.job_authorization.v1
planner facet            relevance.projection.host_local.planner.v1
worker facet             relevance.projection.host_local.worker.v1
provider context         relevance.projection.host_local.provider_context.v1
database facet           relevance.projection.host_local.database_maintenance.v1
```

One coalesced Job is scoped to one exact source authority and corpus, complete exact ordered semantic facet declaration set, source and relevance-provider releases and runtime artifacts, representation recipe, ranking descriptor, privacy and tenant scope, maintenance authorization, immutable target generation, and optional exact currently Core-promoted base generation.
Its stable maintenance route is reusable across authorized consumers and therefore excludes the revocable maintenance-authorization scope digest. Core derives that separate exact scope only after the pure planner selects the embedding target and Core resolves its binding; placing the scope digest in the earlier route identity would create an identity cycle. The declared operation-route digest is provenance, never a caller- or query-specific route.
Core target generations are never reused and increase monotonically per `(source_authority_id, source_corpus_id, source_plugin_id, provider_plugin_id, provider_id)` across route, runtime, settings, privacy, tenant, and facet drift; distinct source plugins sharing a corpus have independent sequences.
The separate operator grant is host-authored, non-bearer, persisted, and revocable. Core atomically snapshots its exact digest and payload-bound coordinates into Job authorization at Job creation; that snapshot proves what the Job was allowed to do but is never itself an active grant.
Plugin activation, route selection, and a generic or exact `model.embed` grant do not authorize source-corpus traversal or projection maintenance. Job metadata contains no source content, embedding, vector, credential, secret, provider response, or raw private identifier.

An application worker may acquire an exact nonterminal Job for new work only after proving the current route, active exact maintenance grant, persisted Job authorization, provider handler, source authority, separately required model grant, and target generation.
Core revalidates the maintenance grant before each source materialization, embedding/model dispatch, ordinary provider execution, checkpoint advance, reservation or promotion, and query-result release. Revocation or an unreadable grant registry fails closed at each boundary; it does not rely on a process-local decision made when the Job was created.
The worker, not plugin code, chooses bounded batches, materializes the declared facet through its authorized source surface, and coordinates any separately authorized embedding call. Installation, activation, runtime loading, source writes, ordinary Shell traffic, and `relevance.query.v1` never acquire maintenance work. A separately confirmed local-owner reindex command may create one exact durable maintenance Job; only the worker acquires it. Read-only inspection reports the provider-selected target, affected source, saved Job and source-revision progress without invoking maintenance. A changed target/binding or route for an existing index requires this confirmation before a full rebuild; saving settings, inspecting status, or choosing Later does not supply consent. Initial authorized indexing and incremental source updates retain their existing worker admission. Confirmation is fenced to the inspected target and latest generation, retains the promoted index until replacement, and cannot bypass grants or an unresolved effect. Shells project this same owner-scoped operation beside declared module settings and after saved changes, without interpreting plugin-specific fields.

The worker facet selects one dedicated context-accepting maintenance callable
owned by the same exact relevance provider release and runtime as the route. It
is neither the `relevance.query.v1` handler nor a generic capability contract,
and no other caller may invoke it.

The separate planner facet is one synchronous pure `(request, context)` callable under the same exact provider, release, runtime, and host-local route-support custody; it is host-private, not a capability, worker, generic provider handler, or bearer authority.
Construction has two ordered stages. `select_embedding_target` receives the exact route, Core-chosen generation, source/facet and current validated provider-settings fences plus bounded eligible content-free model-target identities, echoes every fence, and selects exactly one supplied identity; Core then resolves and preseals only that target under a separate exact `model.embed` grant.
`describe_ranking` receives the same fences plus the selection digest, exact resolved binding and vector-space facts and sealed `source_item_upper_bound`; this construction-only evidence is never persisted. It echoes the fences and returns the provider-owned ranking descriptor, which Core validates and durably seals; the provider never chooses or reuses a generation.
`revalidate_ranking` proves that fresh settings continue to admit the exact promoted descriptor recipe with the unchanged selected target, not a same-space substitute, binding, vector space, and provider artifact. It neither receives the size bound, reruns the size-dependent construction choice, nor scans corpus or content. Fresh maintenance plan resolution recounts and redescribes; a size-band descriptor change invalidates the plan, while query corpus-revision fences staleness and never starts maintenance.
Job metadata and authorization persist only the content-free selected embedding-target and resolved embedding-binding digests; after restart Core re-resolves and compares both before work or query execution because vector-space equality alone cannot prove an unchanged target or binding. The planner receives no content, vector, secret, database, I/O, model-call, or source-read authority. Absence, ambiguity, grant denial, malformed output, or fence, target, space, or descriptor drift makes the route unavailable without fallback.

The provider receives one operation-scoped context for the acquired attempt. It may apply only
the sealed batch to its own migration-current private projection database and return a bounded
idempotent receipt. It receives no source store, arbitrary brane query, Job mutator, scheduler,
grant service, provider selector, model router, connection resolver, path, raw database connection,
or cross-plugin transaction.

Before dispatch, Core durably opens exactly one `seed`, `apply`, or `finalize` operation with acquisition, checkpoint, target, generation, revision-range, and batch-digest fences but no source payload.
Core advances the checkpoint only after validating the receipt against every fence. A provider commit followed by a lost Core update is recovered through the same operation identity and durable provider receipt, never a rebuilt changed payload or a second logical application.
A recovery-only terminal `not_committed`/`aborted` proof bound to the exact recovery-request and operation digests permits invalidation only when the provider proves the entire building generation never crossed model dispatch; Core persists its code and digest, never advances the checkpoint, and never redispatches that operation.
Any current or prior model dispatch whose effect cannot be proved instead returns `outcome_unknown`/`effect_unresolved`; Core durably freezes the exact generation as `outcome_unknown`, retains the operation and proof, and blocks automatic recovery, successors, or re-embedding for that source authority, corpus, and plugin across route or provider drift until explicit operator resolution exists.

Explicit registered operator recovery may retire the exact unfinished generation
only after disclosing that rebuilding may repeat an embedding call. Abandonment
never resolves the prior effect's uncertainty. Core preserves the frozen Job,
operation, outcome, and failure history; an append-only abandonment fact binds the
target and provider retirement receipt. The provider retires only its private
unfinished index, preserving canonical data, the promoted base, and uncertainty.
The content-free retirement context has no source or model authority. An activated
replacement release may retire its predecessor only through this explicit recovery,
with old target and current runtime fenced; ordinary recovery retains the original release.

Only the confirmed receipt and Core fact release quarantine. Lost replies recover
that receipt without materialization or embedding. Successors need new Job,
generation, and operation identities and current model/maintenance authorization.
Abandonment grants none. Query/status reads cannot start abandonment or rebuilding.
Dispatch bookkeeping occurs after preflight and the started fact, at the admitted
model boundary; proven pre-dispatch failure must not impersonate a model call.

If an in-flight operation loses its exact recovery route before provider proof, Core applies the same conservative model-effect freeze. Transient exact receipt lookup remains nonterminal. No source read, model or network call, provider-private write, and Core Job write share one transaction.

Revocation has one narrow recovery exception for an operation already durably opened under the sealed Job authorization. Core may reacquire only that exact in-flight operation and issue a content-free receipt-recovery request.
Its recovery context exposes no usable source accessor, embedding callback, connection, network facility, or ability to open a successor operation; an embedding attempt fails before dispatch. The provider may perform only the private exact CAS needed to return a prior completed receipt or persist `not_committed`/`aborted` or `outcome_unknown`/`effect_unresolved`, and Core may persist only that exact reconciliation.
A validated completed receipt may advance the exact checkpoint because it records an effect completed under the already-open authority; Core then stops without opening another operation. Revocation still forbids source materialization, model dispatch, ordinary provider execution, a checkpoint not backed by that recovered receipt, reservation, promotion, and query-result release.
If the exact grant remains revoked, the next poll atomically invalidates and fails that now non-in-flight Job; a later regrant starts a fresh monotonically increasing generation rather than resuming it.
If Core cannot construct that narrow context or prove the sealed operation identity, it freezes the generation. This exception settles uncertain prior authority; it neither revives the grant nor authorizes new work.
The provider builds a shadow generation from zero or atomically seeds it from the exact Core-
selected promoted base, then applies only later revisions. Core may promote it only after every
declared facet for every eligible source mutation through the sealed canonical corpus revision is
applied or proved ineligible, no unresolved work remains, and route, release, facet set, recipe,
privacy, ranking descriptor, and authority still match. Provider-private data cannot select or
relabel the active host generation. Queries accept only the exact Core-promoted generation and
ranking facts and revalidate every returned identity against current source truth.

Ordinary source mutation never waits for embedding, index construction, or promotion. It may
only advance canonical revision and coalesce bounded derived work. A tombstone, permission loss,
semantic disablement, authority switch, or facet drift fences release immediately even if
physical index cleanup lags.

### Authority-Local Maintenance

For an external, LAN, or other connection-backed authority-local route, the authority owns
its durable work ledger or datastore-native equivalent, coordination lease, retries, projection
database, checkpoints, and generation promotion. A canonical write may atomically enqueue a
bounded identity/revision marker, but it does not run embedding, ranking, or index construction.
The single authority coordinates backfill; Branespace clients never independently scan, mirror,
queue, or rebuild that corpus.

Core invokes only the selected `relevance.query.v1` provider under the existing
route, connection, disclosure, and grant. The response's canonical-corpus,
indexed-through, generation, readiness, coverage, and freshness coordinates
are provider claims that Core validates and seals. Core may retain a
rebuildable last-observed status projection, never an authority-local Job,
checkpoint, vector, document, or fallback index.

An external provider's internal scheduler, trigger, queue, vector store, model,
or service credential is its implementation and deployment responsibility.
Selecting a data source, connection, or relevance route does not by itself
authorize paid indexing, query-content egress, or another downstream model.
Those effects require the provider's separately explicit configuration and
authority; Core never fabricates them from query permission.

### Plugin-Local Authority-Owned Worker

ADR-158's connectionless `plugin_local_provider + authority_local_provider`
route is now eligible for persistent maintenance through these distinct
runtime identities:

```text
worker facet             relevance.projection.plugin_local.worker.v1
provider context         relevance.projection.plugin_local.provider_context.v1
database facet           relevance.projection.plugin_local.database_maintenance.v1
```

The same source plugin owns canonical records, its derived relevance
projection, and a provider-private durable work ledger in its one
migration-current database. Its canonical record transaction may append or
coalesce only bounded maintenance work for the committed record revision.
Indexing remains asynchronous and cannot change the record operation outcome.

The host may lend process time to one exact activated worker facet. Before each
bounded attempt, application composition proves the selected mode, source and
relevance provider, release and runtime, declarations, migrations, route,
local-process egress, deadline, and fresh nonce, then supplies one short
same-plugin maintenance transaction. The provider claims its own work, updates
its own projection and checkpoint, and releases its own claim. Core creates no
Job, lease, checkpoint, generation, or success fact for that authority-local
work and does not interpret the provider's private schema.

The context has no path, raw or retainable connection, managed migration
ledger, generic SQL service, cross-plugin access, Core Job store, network,
connection secret, capability invoker, or canonical-record mutation authority.
It cannot outlive the attempt or span a model or network call. A provider
needing such a call must close the transaction and use a separately admitted
exact operation; this decision grants none.

The existing plugin-local query context remains read-only and separate. A query
cannot claim work, advance a checkpoint, repair an index, or promote a
generation. Missing worker/context implementation, mismatched private durable
state, or unproved readiness remains unavailable rather than falling back to a
host-local or external dataset.

### Readiness, Recovery, And Failure

Only a ready route with complete coverage through its reported canonical revision may return an
authoritative zero-result answer. Indexing, lag, degradation, denial, timeout, malformed status,
lost runtime, or unresolved work remains explicit partial or unavailable coverage under ADR-156.

Host-local crash recovery reacquires only a matching nonterminal Core Job and
authorization. Authority-local recovery is performed by the authority's own
ledger and claim rules. Neither side guesses the other's terminal state. A
provider-visible commit whose coordinating side cannot prove completion stays
reconcilable; it is never blindly reapplied under a new operation identity.

Route, authority, release, facet, recipe, vector space, privacy, permission, or
settings drift fences new attempts and result release. Dormant generations may
remain for bounded cleanup but cannot answer. Maintenance failure never
disables canonical CRUD, changes authority mode, or silently revives an older
dataset.

### Ownership And Boundary

| Owner | Durable responsibility |
| --- | --- |
| Kernel | Provider-neutral Job, route, generation, checkpoint, authority, and validation values |
| Application services | Host-local plan sealing, Job acquisition, bounded batching, contexts, recovery, and federation coordination |
| Data layer | Core Job/checkpoint persistence and isolated plugin-database custody |
| Host-local relevance provider | Pure target/ranking planning, private index representation, idempotent batch application, query, and score semantics |
| Authority-local provider | Its own durable work, lease, projection, checkpoint, promotion, query, and score semantics |
| Source authority | Canonical branes/records, revisions, eligibility, permission, and tombstones |

This is two exact relevance-maintenance paths, not a generic plugin scheduler,
worker pool, outbox, database service, event subscriber, model router, vector
store, or cross-authority transaction.

### Amendments To Existing Boundaries

ADR-156's open "durable idempotent jobs or an authority-owned equivalent" rule
is replaced by the exhaustive placement matrix above. Core durable Jobs are
mandatory only for host-local projection maintenance; authority-local work is
always authority-owned, including when the host lends execution to a
plugin-local provider.

ADR-158's prior persistent-maintenance deferral is replaced by the exact
plugin-local worker and database contexts above. Its record-operation and
read-only relevance-query contexts remain distinct, and runtime eligibility
still requires their actual implementation and current registration.

ADR-013 is amended only to permit the selected relevance provider's derived
projection, idempotency receipts, and durable work state in its own private
database through the exact operation-scoped maintenance facets above. This
creates no new canonical shared truth and no ambient database authority.

### Explicit Non-Goals

This decision does not choose HNSW, pgvector, exact scan, cosine, hybrid search,
an embedding model, database, queue, trigger, scheduler, batch size, endpoint,
UI, deployment, benchmark, or service provider.

It admits no global vector store, plugin vector injection, client-side remote
backfill, local remote-data mirror, synchronous indexing requirement, generic
background job API, provider-written Core checkpoint, Core-written remote
checkpoint, query-time maintenance, Agent context, presentation authority, or
automatic fallback.

## Alternatives Considered

- **One Core Job per route:** duplicates shared backfill; client Jobs cannot be canonical for remote work.
- **Provider-owned Jobs everywhere:** loses host fences for disclosure, model authority, restart, and promotion.
- **Synchronous indexing:** couples CRUD availability to model, network, ANN, and rebuild failures.
- **Repair through `relevance.query.v1`:** read permission cannot authorize mutation, scheduling, or paid effects.
- **Generic workers/database handles:** create ambient authority outside exact routes.
- **Defer plugin-local maintenance:** unnecessarily blocks its concrete same-host consumer.

## Consequences

Host-local maintenance gets restart-safe Core fences; shared authorities index
once, and plugin-local sources index without inventing connections. Queries report
readiness and indexed-through coverage without copying remote truth.

Costs include two recovery models, cross-database idempotency, narrow plugin-local
contexts, status validation, and provider-specific operations. Performance remains
an empirical property of each implementation, not an architectural guarantee.
