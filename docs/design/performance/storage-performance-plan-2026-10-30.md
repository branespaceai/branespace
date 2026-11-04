# Storage performance correction plan

Date: 2026-10-30; status corrected 2026-11-04. Status: approved; implementation
in progress. Mode: R&D.

Current outcomes, remaining costs and manual retest scope are summarized in the
[results](storage-performance-results-2026-10-31.md). The earlier “implementation
complete” status covered foundations too broadly and did not establish this
plan's workflow-wide acceptance. Historical foundation commands remain in the
[execution ledger](storage-performance-execution-2026-10-30.md); the results link
the later operation and bug-repair evidence separately.

The correction establishes explicit ownership of database connections, coherent
fact acquisition, and incremental semantic storage. Completion requires all
identified workflows to meet justified cost and correctness contracts across
SQLite, PostgreSQL, Oracle, MySQL, and SQL Server. Improving one fixture or one
adapter does not complete the work. Plugin extensibility, logical ownership,
kernel mediation, and independently released application/provider contracts are
equally binding acceptance criteria.

The owner's 2026-10-30 clarification replaces the earlier percentage target:
99.5% was an experience-based estimate after the original roughly 8,000 repeated
calls, not a measured requirement. Neither that percentage nor the derived
39-read and approximately 24-read figures is a fixed acceptance threshold for
this effort. Final counts must follow from necessary operations and measured
behavior. Existing tested ceilings remain regression checks until an explicit,
evidence-backed replacement; raising limits cannot substitute for correction.

This plan is non-authoritative. Accepted ADRs govern implementation. The
[stopped-state handoff](handoff-2026-10-30.md) and earlier audits retain their
historical measurements; they do not prescribe the implementation sequence.

Owner approval on 2026-10-30 covers the staged R&D correction and its acceptance criteria.
Numeric cost and resource budgets are explicit measurement-stage deliverables,
frozen before the corresponding optimization or representation choice. The
incremental vector representation is selected through the bounded feasibility
gate. Necessary public storage lifecycle changes follow the existing contract
version/admission and ADR workflow. Approval of the plan does not select those
unresolved details or establish runtime conformance. Execution began with the
measurement stage; runtime changes remain subject to its exit criteria.

Subsequent owner approval selected the bounded two-index native vector design
and an in-place replacement of the existing v1 contract; no parallel legacy
compatibility path is required for this unreleased product. Current Accepted
ADR-161/175 amendments govern that implementation. The owner's further
clarification trusts supported native VECTOR/ANN internals: unavailable internal
work counters are not a capability defect or an admission gate. Collect readily
available diagnostics when useful, but assess Branespace's issued queries,
connection ownership, mutations, native-index use and observable correctness.
Normal native maintenance work alone does not justify another application
projection or redesign.

## Outcome and scope

For each meaningful consistency or effect boundary within an ordinary workflow,
one owner acquires the required facts coherently and consumers reuse those
values. Database work grows with changed data, requested pages, and necessary
boundaries, not with helper count, unrelated history, or redundant reconstruction.

Scope includes all runtime storage facets and their first-party consumers:
OAuth sign-in/refresh, conversation execution and queues, context/compaction,
Memory retention/recall/revectorization, scheduling, MCP inventory/profile
preparation, notifications, and relevance maintenance/query. Inventory startup,
configuration, inspection, and recovery paths as well, classifying their costs
separately from warm ordinary operations. Operator maintenance remains separate
from runtime storage; changes to runtime lifetime must preserve its exclusion.
This corrects existing supported behavior; it does not add native ANN profiles
or complete unrelated unfinished features. Classify unsupported combinations
from their governing contracts before testing, not after a failed result.

Preserve bounded current-state projections, canonical change feeds, exact
receipts, compare-and-set rules, native correctness fixes, and useful regression
coverage. Remove obsolete acquisition and retention mechanisms as consumers
move to their replacements. Avoid a second cache framework or a permanent old
and new execution path.

The current worktree contains substantial accumulated work. Capture exact source
coordinates and content identities for comparisons; do not reset, clean, stash,
bulk revert, or infer ownership of unrelated edits. Related provider changes
must be explicitly scoped. Cutroom, Shumbark, the live development home, installed
plugins, and unrelated remote services are outside this correction's effects.

## Governing boundaries

- [ADR-002](../../adr/decisions/substrate/ADR-002-event-ledger-truth.md)
  retains canonical events and rebuildable projections.
- [ADR-175](../../adr/decisions/substrate/ADR-175-startup-selected-core-storage-adapters.md)
  owns selected storage, coherent sessions, current authority revisions, cleaned
  connection reuse, serialized writers in the current profile, history custody,
  and uncertain outcomes. Transactions never span external effects.
- [ADR-161](../../adr/decisions/relevance/ADR-161-durable-relevance-projection-maintenance-authority-boundary.md)
  owns relevance maintenance, provider semantics, publication, and recovery.
- [ADR-160](../../adr/decisions/governance/ADR-160-oauth-connection-authorization-and-reauthorization-lifecycle-boundary.md)
  and its [exact companion](../../adr/companions/2026-09-06-oauth-authorization-v1-contract.md)
  retain OAuth effect, credential, lease, and recovery boundaries.
- [ADR-013](../../adr/decisions/extensions/ADR-013-plugin-activation-orchestrates-plugin-owned-migrations.md),
  [ADR-150](../../adr/decisions/domain_records/ADR-150-plugin-authored-canonical-domain-record-brane-crud-boundary.md),
  [ADR-154](../../adr/decisions/domain_records/ADR-154-provider-neutral-remote-authoritative-domain-record-boundary.md),
  and [ADR-158](../../adr/decisions/domain_records/ADR-158-plugin-local-canonical-domain-record-authority-boundary.md),
  with their current ADR-175 amendments, retain plugin declarations, activation,
  logical record authority, and separately owned external databases.

Apply the [ADR register](../../adr/README.md) before changing a cross-boundary
contract or durable state-machine semantics. Prefer bounded amendments to the
existing owners. Do not allocate an ADR to turn an unresolved feasibility
question into an accepted decision. Read additional governing anchors only
when a scoped consumer change requires them.

## Ownership model

| Resource | Owner | Lifetime |
| --- | --- | --- |
| Selected storage runtime | Application composition creates one owner for each admitted process/selection | Server lifetime or bounded CLI invocation |
| Physical connections | Adapter-owned resources shared by all runtime facets | Reused between exclusive leases; bounded and explicitly closed |
| Transaction and repositories | One database operation owner | One coherent read or atomic write boundary |
| Raw loaded facts | Acquisition owner | Immutable values belonging to an exact snapshot; writer-local state is private |
| Retained storage materialization | Shared data-layer mechanism, for explicitly admitted fact classes | Bounded memory with exact revision and scope matching |
| Compiled Profiles and provider planning | Existing application/runtime/provider owner | Existing semantic lifecycle, supplied with shared change evidence |
| History and maintenance custody | Existing host/adapter authority | Its required exclusion lifetime, independently of transport checkout |

Business logic continues to consume typed, provider-neutral ports. Shared
acquisition/reuse rules apply to every adapter. Adapters retain responsibility
for SQL, native transaction behavior, reset, indexes, and capability-specific
physical plans. No driver handles, SQL, or concrete engine branching enter
business logic. No generic cache service is added to the kernel.

## Plugin modularity and storage authority

Connection ownership is infrastructure ownership, not ownership of plugin
behavior. Plugins retain their schemas and field meaning, domain rules,
retention, model selection, ranking, and authority-local work under their
existing contracts. A new application using admitted declaration shapes must
not require Core feature code, a concrete plugin-ID branch, or a custom cache
invalidation handler. Physical tables continue to derive from declarations
through the domain-neutral selected-adapter compiler.

| Plugin storage use | Boundary preserved by the correction |
| --- | --- |
| Core-managed application records | Plugin declarations and behavior use the generic mediated record service; the selected adapter owns physical schema and persistence |
| Provider-private Memory and relevance state | The exact provider retains logical semantics and scoped transaction composition; selected storage supplies physical custody |
| Plugin-local canonical authority | Plugin-owned record truth and authority-qualified identity remain distinct from Core-owned records, despite selected-database co-location |
| Separately declared external authority | The provider retains its database, engine, canonical truth, connection and lifecycle; it is not absorbed into the selected Core pool or materialization cache |
| Independently packaged startup storage adapter | The same admitted infrastructure contract and observable semantics apply as for bundled adapters |

The five-engine correction concerns selected Branespace-managed persistence; it
does not constrain the engine of an explicitly selected external database.
External currentness comes from that authority's contract, not Core's local
revision heads. Preserve admitted bounded external observations, no-mirror and
no-fallback semantics, and uncertain outcomes. The deferred ADR-158 runtime
contexts remain unavailable until separately implemented and admitted; this work
must neither remove their extension boundary nor claim to have completed it.

Closed typed acquisitions describe host/adapter internals. Preserve the supported
plugin-facing `DomainRecordServiceV1`, `MemoryCorpusContext.with_transaction`,
and projection `with_snapshot`/`with_transaction` composition contracts.
Contracts that already expose a transaction-scoped view must continue to let
plugins compose permitted operations atomically within that view.
`DomainRecordServiceV1` retains its existing per-operation, revision-CAS, and
authority semantics; this introduces no cross-operation or cross-plugin transaction.
Callback-view expiry, swallowed-error abort semantics, provider-authored receipts,
and external-effect separation remain exact. Optimize behind these contracts;
do not replace plugin behavior with a fixed catalogue of Core feature commands.

Any necessary public API change is explicit in its version/admission rules and
tested with independently packaged consumers. Do not silently reinterpret an
existing contract, require an internal bundled-adapter class, or demand private
Core imports. Infrastructure lifecycle additions belong in the admitted storage
contract, not in undocumented methods known only to built-in implementations.

Generic mediated writes publish the owner/type/source revisions needed for
invalidation. A newly declared app receives correct invalidation without adding
its identity to an allowlist. Retained facts and operation views preserve exact
owner/private scope, authority/dataset, store/history, declaration/release/runtime,
and operation coordinates as applicable. Equal record IDs do not join owners.
Sharing a transport grants no cross-plugin reads, writes, transactions, or
authority, and retained facts confer no permission on a later borrower.

Discovery remains inert. Schema preparation precedes successful activation under
its existing maintenance rules. Disablement, replacement, revocation, or unload
fences affected contexts and derived preparations without deleting durable data
or allowing a feature plugin to close the shared storage runtime. Unrelated
plugins remain usable where existing lifecycle policy permits. Bound contention
so one busy plugin cannot indefinitely starve other admitted work. No stronger
same-user isolation or sandbox guarantee is implied.

Plugin preservation has its own acceptance gate:

- Run a disposable independently named application through declarations and the
  public record service, with unfamiliar supported fields/references and no Core
  feature edits. Cover CRUD, immutable versions, CAS, tombstones, cached absence
  followed by creation, and visibility to another authorized consumer.
- Run two app/provider fixtures with colliding identifiers and concurrent work;
  prove owner isolation, correct dependency invalidation, bounded contention,
  and no session/authority leakage through reused transports.
- With A's facts warm, increase independent B mutations during a fixed A read
  workload. Measure A's acquisitions, payload reads, and preparation rebuilds;
  reject growth caused by broad invalidation rather than a real dependency.
  Budget shared revision checks and contention explicitly. Then mutate a real
  shared dependency and prove that A refreshes.
- Exercise existing Memory/relevance transaction composition, callback failure,
  retained-view rejection, and lifecycle/revocation changes during cached work.
- Preserve external-mode switching, distinct datasets, independent connection
  custody, no local mirror, and exact uncertain-action reconciliation.
- Admit a conformant independently packaged storage-adapter fixture through the
  public lifecycle contract; reject incompatible contracts explicitly. Keep
  import/contract checks for engine types, raw handles, and private dependencies.

Include these cases in the workflow-by-engine matrix, reusing actual application
and provider contract fixtures where available. Missing adapter coverage is
unverified, not an inferred pass. Use disposable fixtures rather than changing
Cutroom or Shumbark. Modularity failure blocks completion even when SQL and
connection budgets pass.

## Connection lifecycle

Create the resource owner below all ordinary `CoreStorageServices` facets,
including conversations, configuration, statistics, and browser bindings.
Select storage at composition roots and inject it into internal consumers.
Remove hidden selection fallbacks and constructor reads from converted paths.

Checkout covers actual database work. A helper or attempt must not retain an
idle borrowed connection while nested work waits for another. Repositories and
transaction guards cannot outlive the lease that owns their connection. Nested
work uses supplied facts/session where semantically valid; otherwise its bounded
additional resource requirement is explicit. Remove current attempt-long
borrower retention in the same change that introduces bounded pools.

Define adapter lease profiles for read/write mode, runtime credential/trust
binding, destination/namespace, selected revision/history, and thread rules.
Reserve independent confirmation capacity or acquire complete resource sets
without partial starvation. Bound active and idle handles, waiting, and queue
length. Nonblocking callers must remain nonblocking at pool acquisition.

Return only after a known transaction outcome, released owned locks, drained
results/cursors, restored settings, and retired guards. SQLite statement-cache
and authorizer behavior must remain correct, and thread-affine connections
must obey their owner rules. Dirty, replaced, or uncertain connections are
discarded. An acknowledged commit followed by cleanup failure remains committed;
discarding a connection never authorizes replay.

The present credential port has no credential-generation API. Initially retain
the existing fresh vault/trust admission and compare private inputs where
required. A stable secret reference is not a version. Introduce a host-owned
version contract only if measured cost justifies it and its semantics are
explicitly accepted. No secret values or derivatives enter metrics, durable
artifacts, or fact-cache/dependency keys. Private connection-binding comparisons
remain within adapter credential custody and retire with that resource owner.

Returning a transport must not release required history exclusion. Idle pools
must not retain transaction or maintenance locks. Shutdown fences new work,
settles workers/requests/dependent readers, closes storage resources, and only
then releases process maintenance admission. Unsettled work or failed closure
must remain visible; timeout is not successful settlement.

Physical opens must be bounded by admitted concurrency and justified replacement,
not by helper count. Zero additional opens is a warm-fixture expectation only
for its already-warmed roles/threads with unchanged bindings and healthy leases.

## Acquisition and reuse

Prefer closed typed acquisitions and commands for demonstrated consumers.
Adapters execute their fixed bounded operations and return immutable facts or
an exact mutation result. Restricting arbitrary callback/connection exposure
allows guard simplification without weakening the protected invariant. Reuse
existing pure validators; do not add one bespoke query for every helper.

The coordinator declares the facts needed for its next real boundary and passes
them to all consumers. Repeated lookup of the same fact in an unchanged
observation adds no SQL. A command returns updated state needed by subsequent
pure computation rather than forcing an immediate reread.

Classify every callback, await, yield, file/vault access, and external effect in
the call graph. Facts can cross pure computation. Fresh authority is required
after an intervening change opportunity where the governing contract requires
it. A callback may be treated as a closed host operation only when its complete
effects and ownership are established. Do not equate one coordinator method
with one consistency boundary.

Consolidate adjacent native checks only when there is no intervening operation
that can invalidate their evidence. Document what each remaining check protects.
Do not preserve a redundant query merely because a test currently counts it;
replace implementation-coupled assertions with the protected invariant and
failure coverage. Durable commits may combine only when crash/recovery and
state-machine semantics remain valid or receive the required amendment.

Start with boundary-local raw facts and existing cross-boundary configuration
reuse. Admit another retained fact class only for a measured consumer and a
complete dependency contract. Avoid a universal in-memory mirror.

## Invalidation and consistency

Each retained fact class records its key/private scope, store/history/runtime
identity, exact dependency revisions, non-database guards, mutation coverage,
size limit, eviction behavior, and fallback. Coverage includes creation after
cached absence, deletion/recreation, and A-to-B-to-A changes. An unspecified
or incompletely covered fact is not retained across boundaries.

Values and revisions are acquired in the same coherent snapshot. A cache hit
must match the snapshot's exact revisions; a newer global cached value cannot
be substituted into an older snapshot. Concurrent fills publish conditionally;
late fills cannot overwrite newer state or mutate values held by another reader.

| Event | Required behavior |
| --- | --- |
| Owned mutation | Invalidate affected writer-local facts or install the exact returned state |
| Savepoint rollback | Initially clear the writer-local fact map; avoid a second undo mechanism |
| Confirmed commit | Persist dependency revisions atomically with the mutation; retire affected local retained entries |
| Confirmed rollback | Publish no uncommitted values or committed revision advancement |
| Unknown commit/rollback | Discard affected certainty and the unsafe lease; preserve uncertainty without automatic mutation retry |
| Postcommit invalidation/wake failure | Preserve the committed outcome; retire unsafe retained state and recover through durable revision checks/reconciliation |
| Commit from another supported process | Observe durable relevant revisions before the next boundary that requires currentness |
| History change, missing cursor, incomplete feed | Retire affected entries and reacquire; never silently adopt another history |

Local notifications accelerate invalidation; they are not its sole correctness
basis. Reconcile required revisions together at each boundary, not independently
inside each getter. Use existing committed event prefixes and source feeds when
they cover the full dependency. Add normalized revision heads only where absent
coverage or measured suffix decoding requires them, maintained atomically by
every supported writer. Batch change payload reads rather than introducing N+1
work on the invalidation path.

The existing preparation cursor remains configuration-specific. Native mutation
witnesses remain transaction-integrity evidence; neither is automatically a
universal committed dependency version. Clock expiry, runtime handler identity,
local owner lifetime, credential custody, and trust changes retain their separate
checks. Permission decisions and secret values do not become retained approvals.

## Incremental maintenance and query design

Keep this representation decision separate from the connection/acquisition
correction. The required outcome is delta-proportional ordinary maintenance,
with no physical full-corpus clone or complete native index rebuild for each
small compatible update. Full initial builds, explicit incompatible rebuilds,
and bounded periodic compaction have separate peak and amortized budgets.

Compare two concrete candidates before choosing a representation:

| Candidate | Evidence needed |
| --- | --- |
| Shared vector collection with versioned membership | Bounded generation filtering, isolation of staging/unknown work, retrieval quality under historical accumulation, and safe reclamation |
| Bounded immutable base/delta segments | Bounded query fan-out and merging, correct ranking semantics, compaction ownership, and safe generation pins |

Current isolated generations with set-based copying provide a comparison
baseline, but still perform corpus-sized work. Physical reuse must follow the
existing exact semantic-compatibility proof, including model/target/binding,
source/facets, provider lineage, privacy/tenant, and ranking semantics. Equal
dimensions or vector-space identity alone are insufficient.

The selected design must define collection/segment ownership, generation
membership, staged and unknown rows, reader/writer pins, retirement, and bounded
reclamation. Abandoning a successor cannot delete a predecessor's shared state.
Compaction/maintenance cannot bypass another generation's custody. No unbounded
parent chains, historical filtering, or deferred garbage collection are admitted.

Test native ANN with many nearby staged, obsolete, deleted, and abandoned
vectors surrounding a small eligible generation. Final filtering alone does
not prove that eligible candidates survive a bounded search. PostgreSQL and
Oracle require separate native evidence; adapters without an admitted native
profile retain the appropriate provider strategy. Do not promise identical
physical ANN implementations or silently substitute an exact scan or larger
limit. Define the retrieval oracle, admitted approximation tolerance, and scale
envelope before comparing candidates.

Queries are part of the correction. Warm reuse must validate a bounded revision
before loading the corpus, not load/hash every vector to discover a cache hit.
Separate cold materialization, lexical state, ANN nomination, exact candidate
hydration, and current result-release authority. The current native lexical
4,096-item limit requires an explicit supported-envelope decision and boundary
tests; do not silently raise it or claim large-corpus support from indexing alone.

Use existing bounded source feeds and the existing maintenance worker. Source
mutation commits canonical revision, eligible counts where justified, and any
bounded derived work marker, then issues a coalesced wake hint. The worker alone
acquires authorized work. A lost wake is repaired by bounded watermark/due-work
reconciliation, including changes from another process. Idle operation avoids
full catalog reconstruction. Define maximum detection delay, fair scheduling,
backlog bounds, cancellation, and restart behavior. Source writes never wait for
embedding or index promotion. Current tombstones/permission loss fence release
even when physical cleanup lags.

## Implementation sequence

### 1 Establish trustworthy measurement and contracts

Inventory real entry points, hidden selection/session owners, callback/effect
boundaries, and mutable dependencies. Record each meaningful transaction and
its crash/recovery purpose; the current commit count is not a requirement.
Capture an exact source manifest, provider fixtures, engine configuration, and
harness version. Keep disposable credentials out of captured artifacts.

Install instrumentation before provider/fixture construction, with measurement
windows independent of connection lifetime. Self-test preexisting connections
and reuse across windows. Record acquisitions, physical opens, lease waits,
SQL fingerprints/counts, native commands/RPCs, transactions/outcomes, rows/bytes,
vector rows copied/written, CPU/memory, and end-to-end latency. Record no bind
values, secrets, or private payloads. Where a metric cannot be observed directly,
state its scope and use an independent work/latency check rather than call it zero.

For each workflow, derive a cost ledger: phase purpose, facts, necessary queries,
native guards, writes, and effect separation. Define representative small and
large corpora, churn, concurrency, cold/warm/idle cases, and user-visible latency
and backlog limits. Freeze the applicable scenario, resource, latency, and
per-adapter cost budgets before modifying that workflow or selecting its
representation. Record the rationale and acceptance impact of later revisions.
Do not derive budgets solely from current defective counts or a percentage.
Each diagnostic has a hypothesis, bounded execution/output, a deciding observation,
and a resulting decision; repeated measurements need a changed hypothesis or
statistical purpose.

Exit: reliable matched measurements, a reviewable boundary/resource model, and
frozen budgets for the initial indexing slice and vector candidate evaluation.
Unexplained high-frequency work is an investigation item, not accepted overhead.

### 2 Correct ownership through one complete indexing path

Implement the selected runtime lifecycle, adapter lease/reset rules, mandatory
injection on the path, and closed fact acquisitions as one coherent slice.
Include independent confirmation and provider callbacks. Eliminate idle borrower
retention as pooling becomes active. Initially preserve vector representation
and durable state semantics so the ownership improvement is attributable.

Use SQLite and SQL Server early to expose local/native differences, then run
the same contract cases on all five adapters before declaring this slice done.
Prove repeated warm execution, tiny-pool progress, nonblocking behavior, fresh
reads after mutation, and clean failure/closure. Keep the change set finite;
do not fold unrelated consumer or vector redesign into it.

Exit: the complete path obeys its ownership/cost model with no helper-created
connections or duplicate unchanged fact acquisition within a real boundary.
This is not overall performance completion.

### 3 Select and implement incremental storage and querying

Conduct a bounded disposable comparison of the two candidates using the agreed
retrieval and cost contracts. This can run alongside stage 2 because its decision
is independent. Stop a candidate when it violates a stated rejection criterion;
do not extend optimizer experiments, limits, or memory to rescue it.

Record the chosen representation and tradeoffs through bounded ADR-161/175
amendments before production implementation. If neither candidate passes,
resolve that design gap explicitly; do not ship one on assumption. Implement
delta maintenance, warm query reuse, count/revision projections, wakes,
reconciliation, and reclamation. Follow current forward-migration/baseline
policy; do not rewrite admitted migrations or reset the live home.

Exit: both maintenance and queries satisfy correctness, ordinary delta cost,
bounded compaction, and historical-churn tests for every supported strategy.

### 4 Close the full consumer inventory

Apply the same ownership and acquisition rules to the matrix below. Convert
callers in bounded groups, freezing each group's applicable budgets before
conversion. Remove replaced helpers and retain one execution path. Add a narrow
architecture check against hidden provider selection and connection creation
outside admitted composition/adapter boundaries.

| Workflow | Required closure |
| --- | --- |
| OAuth initial sign-in and public/confidential refresh | Complete browser/network/vault phase accounting, source/current projections, successive rotations, revocation and uncertain-effect recovery |
| Conversation list/history/submit/queue/claim/complete | Set-based page/title reads, bounded active queue work, shared operation inputs, no growth with unrelated conversations/history |
| Context and compaction | Current eligible-generation lookup, batched source reads, no nested reconstruction, correct coverage and model disclosure |
| Memory retention/recall/forgetting/revectorization | Selected-store injection and reuse, bounded recall/materialization, tombstones, generation custody and delta/rebuild costs appropriate to existing contracts |
| Scheduler | Bounded due-work/ownership query, no writer merely to discover idle state, exact claims, edits, restart and clock changes |
| MCP inventory and Profile preparation | Whole-page batching, shared revision observation, bounded compiled reuse, catalog expiry and current authority at actual use |
| Notifications and status | Exact committed completion facts where possible, bounded recovery reread, independent notification failure handling, provider-neutral status semantics |
| Relevance maintenance and query | Source deltas, idle bounds, compatible reuse, full initial build, ANN/lexical/candidate cost, publication and release authority |
| Plugin apps and replaceable providers | Declaration-driven extension without Core feature edits, scoped callback composition, cross-owner isolation, lifecycle fencing, external authority and public infrastructure replacement |
| Startup/configuration/inspection/recovery facets | Explicit lifetime and batch ownership, separate cold/recovery budgets, no accidental pool or cache bypass |

Exit: every inventoried entry point has an owner, cost contract, regression
coverage, and current-source result or a blocker. No row is closed merely because
the shared helper passed its tests. Audit Shell request ownership at the affected
endpoints so duplicate browser callers cannot mask or multiply backend costs.
Maintain an explicit workflow-by-engine matrix: passed, failed, unverified, or
not applicable with the exact capability reason. An unavailable fixture remains
unverified; it cannot pass by analogy with another adapter.

### 5 Verify integration and close the correction

Run focused tests while developing each slice. After they pass, perform the
complete disposable workflow with concurrent conversations, indexing, queries,
scheduling and relevant OAuth activity. Use controlled model/network/vault
fixtures first; report their limits separately from real-provider latency.
Return to manual testing only after the scoped integrated matrix closes.

Run a substantive adversarial review of the final implementation and resolve
material findings. Inspect diffs for architecture boundaries, unrelated changes,
secrets, documentation drift, obsolete paths, and structure limits. Use relevant
Ruff, architecture, and contract/integration checks; do not use the exhaustive
product suite as the debugging loop. Any command expected to exceed ten minutes
follows the repository's explicit approval rule. Release qualification, artifact
rebuilds, compatibility repins, and live rollout remain separate.

## Required adversarial evidence

| Boundary | Required scenarios |
| --- | --- |
| Pool ownership | Minimum declared capacity, nested consumers, confirmation starvation, saturation, cancelled waits, nonblocking callers and actual execution-thread changes |
| Reuse and cleanup | Success, rollback/savepoint rollback, caught callback failure, altered session settings/locks, dirty connection, unknown commit/rollback and cleanup failure after acknowledged commit |
| Snapshot/cache | Concurrent fill/commit/invalidation interleavings, exact old-snapshot reads, cached absence then create, A-to-B-to-A, deletion/recreation, bounded memory and no stampede |
| Authority | Revocation through another connection inside a callback, revoke/regrant, clock expiry without DB writes, runtime/handler replacement and custody closure |
| Commit publication | Successful COMMIT followed by invalidation failure, wake failure or process exit; no duplicate mutation or false rollback |
| Binding and lifecycle | Credential value replaced behind the same reference, changed trust inputs, history replacement, maintenance races, shutdown with active work and failed closure |
| Incremental indexing | One-item delta against increasing existing corpus sizes, bursts, archive/restore/delete, concurrent workers, source growth, incompatible settings and bounded backlog |
| Vector/query custody | Staged/abandoned/unknown rows, pinned generations, retrieval under adverse filtering, compaction/retirement races and warm queries without full corpus loads |
| Durable recovery | Crash or lost acknowledgement at each changed durable boundary, exact receipt reconciliation, no uncertain-effect replay or automatic re-embedding |

Compare cache-enabled behavior against uncached acquisition from the same
snapshot. Exercise actual native drivers for adapter guarantees; mocks establish
only their modeled behavior. Keep correctness, SQL count, physical work, and
latency evidence distinct.

## Completion standard

The correction is complete when every scoped workflow and adapter has a current,
matched result showing justified acquisitions and boundaries; bounded connection,
memory, query, and backlog behavior; and no unresolved material correctness,
ownership, invalidation, scaling, or plugin-contract gap. The plugin preservation
gate, required adversarial cases, and disposable integrated rehearsal all pass.
Unsupported capability combinations have explicit behavior rather than an
undocumented fallback or implied qualification.

Remaining database calls must each have a necessary purpose and an appropriate
access path. Repeated unchanged reads within one boundary, hidden connection
owners, per-item queries replaceable by bounded sets, full-corpus work for an
ordinary delta, and full-corpus warm-cache validation are rejection conditions.
Necessary initial builds and periodic compaction remain measured, bounded work.

Record actual final counts, latency/scale envelopes, resource limits, supported
engine profiles, exact commands and outcomes, and any unrun release/live-provider
gate. A material unresolved item stays open; it cannot become completion through
a percentage reduction, a changed ceiling, or a green narrow test. This is scoped
conformance evidence, not a claim of universal perfection or release qualification.
