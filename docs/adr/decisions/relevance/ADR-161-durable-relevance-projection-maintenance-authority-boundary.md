# ADR-161: Durable Relevance Projection Maintenance Authority Boundary

Date: 2026-09-04

## Status

Accepted

Owner-approved 2026-10-31, coordinated with ADR-175: exact immutable logical base
inheritance replaces physical seed copying in the unreleased v1 storage API.
Bounded serving-slot reuse preserves current-only query authority, callback
custody and unresolved effects; no legacy compatibility layer is required.

Amended by ADR-175 on 2026-10-16: instance-owned projection vectors, generations,
tombstones, receipts and recovery records use the selected database with logical
owner isolation. Separate private SQLite files are no longer the storage boundary.
Maintenance grants, model effects, checkpoints, promotion and uncertainty retain
their existing semantics; changing location does not authorize replay or rebuild.

Amended by ADR-175 on 2026-10-17 with owner approval: the pure planner may consume
bounded storage capabilities, and the selected trusted adapter may provision
exact native vector objects online under separate operator authority. No planner
or ordinary feature plugin receives DDL or database credentials.

Amended by ADR-167 on 2026-09-17 for registered recovery through the existing
host-local owner. Private workers, read-only status, authority and uncertainty fences remain.

In-place amended with ADR-167 on 2026-09-22 for owner-approved discard-and-rebuild preserving uncertain attempt history.

In-place amended on 2026-09-27 with owner approval: exact current-operation non-dispatch plus completed earlier receipts
replaces whole-generation non-dispatch, avoiding false uncertainty when source growth interrupts later work.

Clarified with ADR-157 on 2026-09-23: model modalities select facets; images need
separate model, source and Job authority with unchanged custody/recovery fences.
Amended that day with owner approval for explicit, target-fenced operator reindexing.

Accepted on 2026-09-04 with provider-pure planning and Core custody, without per-client backfill or ambient database/worker authority.

In-place amended on 2026-09-30 with owner approval: completed projection reuse
depends on proved semantic compatibility, not release-byte equality alone.
Current execution authority, historical custody and unresolved effects stay exact.
In-place amended on 2026-10-01 with owner approval: proved semantically neutral
source-settings revisions may reuse a completed Core-local base under fresh authority.

Amends: ADR-013, ADR-118, ADR-121, ADR-156, ADR-157, ADR-158

Builds on ADR-008, ADR-010, ADR-016, ADR-023, ADR-028, ADR-034, ADR-040, ADR-064,
ADR-074, ADR-079, ADR-117, ADR-118, ADR-121, ADR-150, ADR-154, and ADR-157.

In-place amended on 2026-09-10 for immutable messages and eligibility changes;
source adapters own materialization, providers own indexes and model-free compaction.

## Context

ADR-156/158 leave maintenance ownership open. Core-local data needs one host projection; shared and plugin-local sources index beside canonical authority.
Job truth, restart custody and transactions require these distinct owners.

## Decision

In-place amendment on 2026-09-10: Core-owned immutable message sources use the same host
projection Jobs, generation custody, embedding authority, and worker contract as domain-record
sources. Their rebuildable, contiguous mutation feed includes accepted input, published output,
and archive/restore/deletion eligibility changes. A source adapter supplies canonical material
and validates references; it does not select a scoring algorithm or own another vector index.

Relevance projection maintenance follows the effective ADR-156 placement. It has exactly two ownership regimes:

- `host_local_projection`: Core owns durable maintenance Job, target generation,
  source checkpoint, attempt fencing, and promotion authority.
- `authority_local_provider`: The selected canonical authority/provider owns durable
  work, claims/leases, retries, generation, checkpoint, and promotion. Core owns none
  of those records and observes only bounded readiness and watermarks.

In both regimes the relevance provider owns features, embeddings, index and ranking
implementation, private projections and score meaning. Canonical truth keeps its
existing owner; slow or unavailable maintenance never changes route kind.

Jobs, queues, leases, checkpoints, embeddings, indexes, receipts and generations
are derived state, not branes, relations, canonical records, durable similarity or read/presentation permission.

### Host-Local Maintenance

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
The worker, not plugin code, chooses bounded batches, materializes the declared facet through its authorized source surface, and coordinates any separately authorized embedding call. Installation, activation, runtime loading, source writes, ordinary Shell traffic, and `relevance.query.v1` never acquire maintenance work. A separately confirmed local-owner reindex command may create one exact durable maintenance Job; only the worker acquires it. Read-only inspection reports the provider-selected target, affected source, saved Job and source-revision progress without invoking maintenance. A proved incompatible target/binding or route requires this confirmation before a full rebuild; compatible reuse follows the separate rule below; saving settings, inspecting status, or choosing Later does not supply consent. Initial authorized indexing and incremental source updates retain their existing worker admission. Confirmation is fenced to the inspected target and latest generation, retains the promoted index until replacement, and cannot bypass grants or an unresolved effect. Shells project this same owner-scoped operation beside declared module settings and after saved changes, without interpreting plugin-specific fields.

The worker facet selects one dedicated context-accepting callable owned by the
same exact relevance provider release and runtime as the route. It is neither the `relevance.query.v1` handler nor a generic capability contract; no other caller may invoke it.

The separate planner facet is one synchronous pure `(request, context)` callable under the same exact provider, release, runtime, and host-local route-support custody; it is host-private, not a capability, worker, generic provider handler, or bearer authority.
Construction has two ordered stages. `select_embedding_target` receives the exact route, Core-chosen generation, source/facet and current validated provider-settings fences plus bounded eligible content-free model-target identities, echoes every fence, and selects exactly one supplied identity; Core then resolves and preseals only that target under a separate exact `model.embed` grant.
`describe_ranking` receives the same fences plus the selection digest, exact resolved binding and vector-space facts and sealed `source_item_upper_bound`; this construction-only evidence is never persisted. It echoes the fences and returns the provider-owned ranking descriptor, which Core validates and durably seals; the provider never chooses or reuses a generation.
`revalidate_ranking` proves that fresh settings continue to admit the exact promoted descriptor recipe with the unchanged selected target, not a same-space substitute, binding, vector space, and provider artifact, except for the proved release compatibility below. It neither receives the size bound, reruns the size-dependent construction choice, nor scans corpus or content. Fresh maintenance plan resolution recounts and redescribes; a size-band descriptor change invalidates the plan, while query corpus-revision fences staleness and never starts maintenance.
Job metadata and authorization persist only the content-free selected embedding-target and resolved embedding-binding digests; after restart Core re-resolves and compares both, or proves the bounded compatibility below, before work or query execution because vector-space equality alone cannot prove an unchanged target or binding. The planner receives no content, vector, secret, database, I/O, model-call, or source-read authority. Absence, ambiguity, grant denial, malformed output, or fence, target, space, or descriptor drift makes the route unavailable without fallback.

The acquired attempt supplies one operation-scoped context for a sealed batch,
migration-current private projection database and bounded idempotent receipt.
It exposes no source store, arbitrary brane query, Job mutator, scheduler, grant service,
provider selector, model router, connection resolver, path, raw connection or cross-plugin transaction.

Under ADR-175's bounded online provisioning amendment, the host supplies a
validated, content-free description of the selected adapter's native vector and
index capabilities to construction and revalidation. The pure planner receives
no database handle, DDL callback or credential. Its ranking descriptor seals the
chosen dimensions, representation, metric and algorithm/version; an unavailable
HNSW recipe cannot silently become IVF or an exact scan under the same descriptor.
Only the trusted adapter provisions the resulting exact space/generation objects,
through ADR-175's independent operator boundary and durable custody. Query-time
validation is read-only. Existing model and maintenance grants, incompatible
rebuild confirmation, effect receipts and promotion rules remain required.
Old promoted generations continue serving while replacement storage is prepared.

Before dispatch, Core durably opens exactly one `seed`, `apply`, or `finalize` operation with acquisition, checkpoint, target, generation, revision-range, and batch-digest fences but no source payload.
Core advances the checkpoint only after validating the receipt against every fence. A provider commit followed by a lost Core update is recovered through the same operation identity and durable provider receipt, never a rebuilt changed payload or a second logical application.
A recovery-only terminal `not_committed`/`aborted` proof bound to the exact recovery-request and operation digests permits invalidation only when the provider proves the exact current operation never crossed model dispatch, every earlier dispatch in the building generation has an exact completed receipt, and no unresolved operation or effect remains.
Before returning that proof, the provider atomically persists a terminal tombstone and excludes late execution or model entry for that exact operation; absence of an operation row alone is not proof. Core persists its code and digest, preserves earlier completed receipts, history, and checkpoint, never advances the checkpoint for the unstarted operation, and never redispatches that operation.
Successors require fresh identities and current maintenance and model grants; a fresh authorized generation may recompute previously confirmed embedding work. This proof grants no authority, revives no revoked grant, and permits no replay of the closed operation or an uncertain effect. Provider-private proof construction remains provider-owned; missing or inconsistent dispatch or receipt evidence fails closed.
Any current or prior model dispatch whose effect cannot be proved instead returns `outcome_unknown`/`effect_unresolved`; Core durably freezes the exact generation as `outcome_unknown`, retains the operation and proof, and blocks automatic recovery, successors, or re-embedding for that source authority, corpus, and plugin across route or provider drift until explicit operator resolution exists.

Explicit registered operator recovery may retire the exact unfinished generation only after
disclosing that rebuilding may repeat an embedding call. Abandonment never resolves the prior
effect's uncertainty. Core preserves the frozen Job, operation, outcome, and failure history;
an append-only abandonment fact binds the target and provider retirement receipt. The provider
retires only its private unfinished index, preserving canonical data, the promoted base, and uncertainty.
The content-free retirement context has no source or model authority. An activated replacement
release may retire its predecessor only through this explicit recovery, with old target and
current runtime fenced; ordinary recovery retains the original release.

Only the confirmed receipt and Core fact release quarantine. Lost replies recover that receipt
without materialization or embedding. Successors need new Job, generation, and operation identities
and current model/maintenance authorization. Abandonment grants none. Query/status reads cannot
start abandonment or rebuilding. Dispatch bookkeeping occurs after preflight and the started fact,
at the admitted model boundary; proven pre-dispatch failure must not impersonate a model call.

If an in-flight operation loses its exact recovery route before provider proof, Core applies the same conservative model-effect freeze. Transient exact receipt lookup remains nonterminal. No source read, model or network call, provider-private write, and Core Job write share one transaction.

Revocation has one narrow recovery exception for an operation already durably opened under the sealed Job authorization. Core may reacquire only that exact in-flight operation and issue a content-free receipt-recovery request.
Its recovery context exposes no usable source accessor, embedding callback, connection, network facility, or ability to open a successor operation; an embedding attempt fails before dispatch. The provider may perform only the private exact CAS needed to return a prior completed receipt or persist `not_committed`/`aborted` or `outcome_unknown`/`effect_unresolved`, and Core may persist only that exact reconciliation.
A validated completed receipt may advance the exact checkpoint because it records an effect completed under the already-open authority; Core then stops without opening another operation. Revocation still forbids source materialization, model dispatch, ordinary provider execution, a checkpoint not backed by that recovered receipt, reservation, promotion, and query-result release.
If the exact grant remains revoked, the next poll atomically invalidates and fails that now non-in-flight Job; a later regrant starts a fresh monotonically increasing generation rather than resuming it.
If Core cannot construct that narrow context or prove the sealed operation identity, it freezes the generation. This exception settles uncertain prior authority; it neither revives the grant nor authorizes new work.
The provider builds a shadow generation from zero or atomically inherits exact immutable logical
membership from the Core-selected compatible promoted base, then applies only later revisions.
Inheritance may share immutable output artifacts; it does not require reading or copying the
base payload corpus. Its bounded selected-storage operation returns a content-free receipt bound
to the exact base, target Job and reserved SEED operation. Logical inheritance completion and
serving readiness are distinct facts. The unreleased v1 `inherit_base` operation replaces the
physical-copy seed contract directly; no v2 protocol negotiation or legacy compatibility layer
is introduced. Core may promote a generation only after every
declared facet for every eligible source mutation through the sealed canonical corpus revision is
applied or proved ineligible, no unresolved work remains, and route, release, facet set, recipe,
privacy, ranking descriptor, and authority still match. Provider-private data cannot select or
relabel the active host generation. Queries accept only the exact Core-promoted generation and
ranking facts and revalidate every returned identity against current source truth.

The selected adapter may retain at most two serving slots for one exact source/provider, corpus,
facet set, vector/index semantics, privacy and tenant scope. Each serving revision binds an exact
logical generation; immutable artifact membership and unfinished-operation custody remain
independent of slot reuse. Preparing a successor cannot change the promoted view. Historical
membership or retained generation facts do not authorize a new query against a superseded index.

Every query callback acquires selected-database shared custody before its coherent snapshot,
verifies the exact promoted generation and serving revision, and retains custody through native
cleanup. Reuse requires exclusive custody across all processes using that object set. Existing
readers may finish coherently, while fresh release checks still reject changed promotion or
authority. A timeout is not proof that native work stopped. Failed cleanup or unresolved effects
block reuse; no third slot, forced reader eviction or automatic replay supplies progress.
Resource exhaustion defers maintenance through the existing worker/status path without blocking
canonical source mutation. Authority-local applications retain their own maintenance and query
contracts; this host-local representation does not restrict their historical-query features.

Ordinary source mutation never waits for embedding, index construction, or promotion. It may
only advance canonical revision and coalesce bounded derived work. A tombstone, permission loss,
semantic disablement, authority switch, or facet drift fences release immediately even if
physical index cleanup lags.

### Authority-Local Maintenance

The connection-backed authority owns its durable ledger, lease, retries, projection, checkpoints and promotion.
A canonical write may atomically enqueue a bounded identity/revision marker, never run embedding, ranking or index construction.
Branespace clients never independently scan, mirror, queue, or rebuild that corpus.

Core invokes only selected `relevance.query.v1` under the exact route, connection, disclosure and grant. It validates canonical-corpus, indexed-through, generation,
readiness, coverage and freshness claims. Core may retain last-observed status, never an authority-local Job, checkpoint, vector, document or fallback index.

External scheduling, storage, models and credentials remain provider-owned.
Source, connection or route selection grants no paid indexing, query-content egress
or downstream model use; each requires separately explicit configuration and authority.

### Plugin-Local Authority-Owned Worker

ADR-158's connectionless `plugin_local_provider + authority_local_provider` route
is now eligible for persistent maintenance through these distinct runtime identities:

```text
worker facet             relevance.projection.plugin_local.worker.v1
provider context         relevance.projection.plugin_local.provider_context.v1
database facet           relevance.projection.plugin_local.database_maintenance.v1
```

The source plugin owns records, projection and private durable work in its one migration-current database.
Record transactions may append or coalesce bounded work for that revision; asynchronous indexing cannot change the record operation outcome.

The host may lend process time to one exact activated worker facet. Before each
bounded attempt, application composition proves the selected mode, source and
relevance provider, release and runtime, declarations, migrations, route,
local-process egress, deadline, and fresh nonce, then supplies one short
same-plugin maintenance transaction. The provider claims its own work, updates
its own projection and checkpoint, and releases its own claim. Core creates no
Job, lease, checkpoint, generation, or success fact for that authority-local
work and does not interpret the provider's private schema.

The context exposes no path, raw or retainable connection, migration ledger,
generic SQL, cross-plugin access, Core Jobs, network, secret, capability invoker
or canonical mutation. It cannot outlive the attempt or span a model/network call;
such a call needs a closed transaction and separately admitted exact operation.

The separate query context is read-only. A query cannot claim work, advance a checkpoint, repair an index, or promote a generation.
Missing implementation, mismatched private state or unproved readiness is unavailable,
never a host-local or external dataset fallback.

### Readiness, Recovery, And Failure

Only a ready route with complete coverage through its reported canonical revision may return an
authoritative zero-result answer. Indexing, lag, degradation, denial, timeout, malformed status,
lost runtime, or unresolved work remains explicit partial or unavailable coverage under ADR-156.

Host-local recovery reacquires only a matching nonterminal Job and authorization;
authority-local recovery follows its own ledger/claim rules. Neither guesses the
other's terminal state. A provider commit without proved coordination stays
reconcilable, never blindly reapplied under a new operation identity.

Unproved route, authority, release, facet, recipe, vector space, privacy, permission
or settings drift fences new attempts and result release. Only the completed-base
compatibility rule below admits proved neutral drift. Dormant generations cannot answer;
maintenance failure never disables CRUD, changes authority or revives an older dataset.

### Completed Projection Compatibility

Release or business-logic byte changes alone do not require re-embedding. Core may
reuse only an exact promoted, ready, complete base with no in-flight operation.
It must prove the same source authority, corpus, provider identities, privacy and
tenant semantics, ordered facets, materialization recipe, vector semantics and
ranking recipe. Source changes still follow canonical revisions and tombstones.

Canonical Job authorization and the promoted record prove historical source and
relevance-owner coordinates. Reconstruction preserves unchanged non-release
authority facts except proved settings revisions below; dropping privacy or tenant commitments is forbidden. Current
runtime integrity remains verified. Model identity or dimensions alone is insufficient.
ADR-121's text proof and ADR-157's separate multimodal proof verify successful
embedding activation provenance and current/historical stages. They retain the
historical descriptor only when substituting its verified artifact leaf reconstructs
the stored digest; all other semantic leaves must agree. Current pure recipe revalidation
must accept the exact retained ranking descriptor without corpus scans or model calls.
A different current recipe is typed incompatibility only after response, target, space
and generation validation; exceptions or malformed responses prove no recipe change.

For a Core-local source, settings revision alone is not a semantic change.
Canonical Job creation and settings events prove its historical revision or
absence, and agree with the current settings projection. That revision must reconstruct
historical authority, privacy and tenant digests exactly for the same current Core-local mode, source and corpus.
Facets, materialization, embedding and ranking semantics still need the proof above.
This includes an explicit save of the default, never remote/local fallback, copying or
synchronization. Current settings still fence authority and require the fresh Job and grants below.

Same-route queries may use that exact promoted generation with freshly resolved
current bindings and grants. A source or relevance-owner route change requires
a fresh current-route Job and generation, seeded model-free from the exact proved
old base before query use. The provider must validate the sealed handoff and its
stored format; only unchanged exact material vectors are reused. Later source
revisions are applied before normal coverage and promotion checks. Historical
Jobs, authorizations, receipts, descriptors and generation coordinates remain
immutable; no vector or old runtime is relabeled or revived.

Compatibility supplies no authority: current source, query, maintenance and model
grants and dispatch/release fences remain conjunctive. New Jobs snapshot current
authority; revoked grants never revive. Inspection and queries start no maintenance.
Unfinished or uncertain work retains exact recovery custody and cannot become a
reuse base or escape quarantine through a release change. Proved semantic, facet,
materialization, dataset or ranking changes require the existing rebuild path.
Missing, ambiguous, malformed or unavailable proof means unavailable, not proof
that rebuilding is necessary. Authority-local owners retain their own maintenance.

### Ownership And Boundary

| Owner | Durable responsibility |
| --- | --- |
| Kernel | Provider-neutral Job, route, generation, checkpoint, authority, and validation values |
| Application services | Host-local plan sealing, Job acquisition, bounded batching, contexts, recovery, and federation coordination |
| Data layer | Core Job/checkpoint persistence and isolated plugin-database custody |
| Host-local relevance provider | Pure target/ranking planning, private index representation, idempotent batch application, query, and score semantics |
| Authority-local provider | Its own durable work, lease, projection, checkpoint, promotion, query, and score semantics |
| Source authority | Canonical branes/records, revisions, eligibility, permission, and tombstones |

These two paths admit no generic scheduler, worker pool, outbox, database service, event subscriber, model router, vector store or cross-authority transaction.

### Amendments To Existing Boundaries

ADR-156's open maintenance placement becomes exhaustive: Core Jobs only for
host-local projections; authority-local work stays authority-owned. Route currentness
admits only the proved completed-base release or neutral-settings handoff above.

ADR-158's deferral becomes the exact plugin-local worker/database contexts above;
record and read-only query contexts stay distinct and require actual implementation
and current registration. ADR-118/121/157 separate verified execution provenance
from compatible retained vector semantics only as bounded above.

ADR-013 is amended only to permit the selected relevance provider's derived projection, idempotency receipts, and durable work state in its own private
database through the exact operation-scoped maintenance facets above. This
creates no new canonical shared truth and no ambient database authority.

### Explicit Non-Goals

This decision chooses no index/ranking algorithm, model, database, queue, trigger, scheduler, batch size, endpoint, UI, deployment, benchmark or provider. It admits
no global vector store, plugin vector injection, client remote backfill/mirror,
synchronous indexing requirement, generic background API, provider-written Core
checkpoint, Core-written remote checkpoint, query-time maintenance, Agent context,
presentation authority or automatic fallback.

## Alternatives Considered

- **One Core Job per route:** duplicates shared backfill; client Jobs cannot be canonical for remote work.
- **Provider-owned Jobs everywhere:** loses host fences for disclosure, model authority, restart, and promotion.
- **Synchronous indexing:** couples CRUD availability to model, network, ANN, and rebuild failures.
- **Repair through `relevance.query.v1`:** read permission cannot authorize mutation, scheduling, or paid effects.
- **Generic workers/database handles:** create ambient authority outside exact routes.
- **Defer plugin-local maintenance:** unnecessarily blocks its concrete same-host consumer.
- **Rebuild on every release:** wastes model calls; ignoring release drift instead loses provenance. Verified compatibility preserves both vectors and current authority.

## Consequences

Host-local work gains restart-safe fences; shared authorities index once and plugin-local sources need no invented connection. Queries expose coverage without
copying remote truth. Costs include two recovery models, cross-database idempotency,
narrow contexts, compatibility and status proof. Performance remains empirical.
