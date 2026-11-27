# OAuth current-state projection design

Date: 2026-10-27. Status: R&D implementation; native performance remains open.

This document records the ceremony-storage correction. It is
non-authoritative. The [persistence audit](persistence-audit.md) records the
measurements, including the SQLite 23-read workflow and unresolved native costs.
This design is not release qualification. It does
not cover the separate registration/selection or recipient-rejection changes.

## Outcome and governing decisions

An ordinary readiness check or refresh must read the current authorization and
its exact dependencies without reconstructing all previous attempts. The amount
of work may depend on the current operation's bounded protocol records, but not
on the number of completed authorizations or refreshes. A cold process must have
the same property.

[ADR-002](../../adr/decisions/substrate/ADR-002-event-ledger-truth.md) permits
current-state projections while keeping events canonical.
[ADR-160](../../adr/decisions/governance/ADR-160-oauth-connection-authorization-and-reauthorization-lifecycle-boundary.md)
and its [companion](../../adr/companions/2026-09-06-oauth-authorization-v1-contract.md)
expressly admit authorization, operation, lease, pointer, quarantine and
readiness projections. [ADR-175](../../adr/decisions/substrate/ADR-175-startup-selected-core-storage-adapters.md)
requires normalized native facts, atomic event/projection writes, exact CAS,
coherent snapshots, history fencing and equivalent adapter behavior. No new
authority owner, datastore, background synchronization service or authorization
rule is proposed.

The design relies on the existing trusted adapter, database-enforced append-only
ledger and controlled writer model. It does not promise detection of arbitrary
hostile database-administrator edits to both canonical and projected records.
Recognized history replacement must still invalidate admitted sessions. Current
facts and their exact canonical evidence must agree; a stored validity Boolean
or revision number is not sufficient evidence.

## Why the existing snapshot is the wrong current read model

[`AuthorizationCeremonySnapshot`](../../../branespace/data_layer/common/authorization_journal/ceremony/projection/ceremony_records.py)
contains every operation, approval, effect, custody item, callback, validation,
quarantine and disconnect. [`replay_ceremony`](../../../branespace/data_layer/common/authorization_journal/ceremony/history/ceremony_replay.py)
loads all authorization events, folds those records, checks their graph and
returns the whole collection. Serializing this object into a table would retain
history-sized reads and writes. It is not the proposed projection.

[`AuthorizationCeremonyJournal.get_operation`](../../../branespace/data_layer/common/authorization_journal/ceremony/commands/ceremonies.py)
also reconstructs the whole authorization to find one operation. Many mutation
preconditions compare an entire snapshot or search its tuples. These consumers
must change alongside storage; an accelerated implementation behind the same
unbounded semantic contract is insufficient.

## Representations and ownership

Names below are design names, not existing public APIs or a final SQL schema.
Adapters own native columns, constraints, indexes and queries. Shared data-layer
code owns the protocol's projection reducer and pure evidence validation. Kernel
ports expose opaque validated records, as the existing ceremony port does; they
must not acquire OAuth wire vocabulary or SQL.

| Projection | Native keys and current fields | Canonical evidence |
| --- | --- | --- |
| Authorization head | Authorization ID; unique connection/profile pair; lifecycle state/revision; lease generation, owner and unresolved flag; initial/latest operation IDs; current binding/pointer revisions and references; current disconnect ID; maximum credential generation | Initial reservation, latest lifecycle, binding, pointer and latest mutation event IDs |
| Operation | Operation ID; authorization ID; kind, stage, revision and outcome; lease generation; introduction order | Reservation and latest stage/settlement event references |
| Approval | Approval ID; operation ID; phase, state and revision; digest | Preparation and latest transition event references |
| Effect | Effect ID; operation ID; role/kind; stage and revision; dispatch flag; introduction order | Reservation, dispatch and trace event references |
| Custody | Custody ID; authorization/operation IDs; generation, kind, bundle revision, status and state revision | Reservation and latest observation event references |
| Validation | Exact validation identity/digest; operation ID; authorization ID; generation and bundle revision | Candidate-validation event reference |
| Disconnect | Exact request/operation ID; authorization ID; requested/retired/proven state | Request, retirement and proof event references |
| Quarantine | Operation ID; generation, bundle revision, outcome and closed diagnostic | Exact quarantine event reference |

These are typed domain projections, not a generic JSON/EAV entity table. Closed
protocol records remain in their original canonical events; read them by exact
event identity when constructing a DTO. Do not duplicate a complete serialized
authorization history. Shared pure validators decode event records and compare
the native coordinates and current evidence references.

Indexes must support exact authorization, connection/profile, operation, effect
and custody lookup. Cleanup needs an index beginning with authorization ID and
custody status, followed by a stable continuation key. Historical entities stay
addressable without belonging to every current read. Exact uniqueness and CAS
constraints are required, not assumptions about caller serialization alone.

The head must retain the maximum credential generation explicitly. Existing
ceremony setup computes it from all historical custody entries; omitting deleted
entries from current reads must not permit generation reuse. Similarly, the
initial operation and most recent operation have distinct purposes and cannot
be conflated with the currently leased operation.

## Current, exact-operation and historical reads

Introduce distinct read contracts before changing existing getter semantics:

- **Current authorization facts:** lifecycle, lease, current binding/pointer,
  their exact evidence, current disconnect, current credential custody and the
  relevant active operation. No all-history collections.
- **Exact operation facts:** one operation plus its finite approval/effect/
  callback/candidate records, selected by exact operation ID. Historical reads
  are permitted, but cannot imply current authority.
- **Custody inventory page:** explicitly paged outstanding custody for cleanup
  and disconnect. A separate audit can include already deleted custody.
- **History/audit/rebuild:** canonical event replay and complete graph checks.
  This remains the route for inspection, repair and reconstruction.

For refresh, a current loader needs the head, current pointer validation, the
original binding's ceremony approval/operation/code-exchange effect, and the
active refresh operation/effect/candidate custody. The pointer may have changed
many times while the original binding remains the same. Those are exact joins,
not instructions to walk every intervening refresh.

The existing reducers already bound each operation's stage path, each effect's
three-event lifecycle and each custody item's acyclic state path. A bounded
loader may read these exact component witnesses. It must not use an unrestricted
authorization event scan as a hidden fallback. The contract needs explicit row
and payload limits, duplicate detection and fail-closed decoding.

Returned facts carry the selected storage/history identity and observation
scope. They authorize no effect on their own. Clock, runtime, owner, grant and
recipient decisions are evaluated for the relevant effect within that scope,
then reacquired at the coordinator's real boundaries. No SQL transaction spans
network or vault work; a snapshot obtained before an external interaction is
not reused as current authority afterward.

## Write path and intermediate state

[`AuthorizationCeremonyJournal._append`](../../../branespace/data_layer/common/authorization_journal/ceremony/commands/ceremonies.py)
is the common ceremony event append point. Current mutation methods already
enter adapter-owned savepoints. Extend that owner to append the event and apply
its projection delta atomically, under the exact writer and expected revisions.
An expected-revision conflict appends neither an event nor a projection change.

Projection maintenance cannot occur only at `_mutation` exit. Candidate
validation, publication, custody observation and other methods reread during
their own mutation. Every appended event must update the writer's internal
facts and corresponding rows before those internal reads occur.

An event prefix inside a mutation is not necessarily publishable. For example,
binding publication precedes pointer publication, and the pointer precedes the
old/new custody transitions. The phase owner must distinguish internal reducer
state from a completed public read result. It validates the complete mutation
invariants before releasing the savepoint; ordinary read methods must reject
an intermediate or inconsistent binding/pointer/custody state. An exception
rolls back both events and projections.

Extract transition validation from full replay into a shared pure reducer over
explicitly loaded parents. The online projector and offline replay call the
same transition rules. Do not create a second, weaker implementation of OAuth
state-machine semantics in five SQL adapters. Evidence acquisition, historical
grant lookup and graph loading remain explicit inputs to that reducer; a
validator must not open another session or trigger nested history replay.

The first implementation should preserve existing returned mutation results
until callers are converted. A compatibility facade may assemble exact bounded
facts for those callers, but it must not pretend that a partial collection is
the old full-history `AuthorizationCeremonySnapshot`.

## Consumer inventory and conversion order

| Existing consumer | Required replacement |
| --- | --- |
| [`refresh.py`](../../../branespace/app/services/governance/authorizations/lifecycle/refresh.py): `_reserve`, `_current`, `_check_current`, `resume_refresh_attempt` | Current head and exact active/binding operation facts; coordinator-owned coherent read phase |
| [`metadata_effects.py`](../../../branespace/data_layer/common/authorization_journal/ceremony/commands/metadata_effects.py): `_parents`, `inspect_current`, reserve/dispatch/trace | Exact effect and operation parents; pure checks; writer-owned incremental readback |
| [`ceremony_credentials.py`](../../../branespace/data_layer/common/authorization_journal/ceremony/commands/ceremony_credentials.py): validate/publish/settle | Exact active candidate and current credential custody, prior/current pointer evidence, same-transaction CAS |
| [`readiness.py`](../../../branespace/app/services/governance/authorizations/lifecycle/readiness.py): credential and binding joins | Current facts plus exact binding ceremony witnesses; no complete authorization history |
| [`commands.py`](../../../branespace/app/services/governance/authorizations/lifecycle/commands.py) | Latest operation, exact requested operation and corresponding quarantine; explicit historical inspection when requested |
| [`review.py`](../../../branespace/app/services/governance/authorizations/ceremony/review.py), [`discovery.py`](../../../branespace/app/services/governance/authorizations/ceremony/discovery.py), [`callback.py`](../../../branespace/app/services/governance/authorizations/ceremony/callback.py) | Current head, exact pending operation, callback state lookup and monotone generation; replace tuple-first/tuple-last assumptions |
| [`reconciliation.py`](../../../branespace/app/services/governance/authorizations/lifecycle/reconciliation.py) | Exact uncertain operation/candidate plus paged retained custody; inspection never retries an external effect |
| [`disconnect.py`](../../../branespace/app/services/governance/authorizations/lifecycle/disconnect.py) | Current disconnect/head, exact initial operation and complete paged outstanding custody inventory |
| [`resource_use.py`](../../../branespace/data_layer/sqlite/governance/authorizations/resource_use.py) and native counterparts | Current binding/pointer facts, independent recipient/current-resource fences; historical resource settlement remains separately inspectable |

The first complete vertical slice is refresh **read and write**, including its
readiness and effect admission dependencies. Converting only `_check_current`
leaves replay in reservation, candidate, publication and settlement and cannot
establish bounded full-refresh work.

## Custody and uncertain outcomes

Do not drop superseded or uncertain custody merely to bound a snapshot. Cleanup
must still see every retained bundle, including arbitrarily old generations.
Read pages by stable identity under one coherent observation, and bind the
inventory to the exact authorization/history and disconnect request. At the
existing exclusive-writer boundary, recheck the inventory commitment and all
affected current revisions before retirement or completion.

The disconnect [inventory commitment](../../../branespace/data_layer/common/authorization_journal/ceremony/commands/disconnect.py)
currently includes all custody entries, including deleted ones. A paged
implementation must preserve that exact commitment or obtain a separately
reviewed semantic change; simply hashing only outstanding entries changes
durable evidence. Complete inventory cost is legitimate for explicit cleanup
and audit. Ordinary refresh must not pay that cost.

An unknown operation retains its lease and evidence. Rebuilding projections,
recognizing an exact idempotent result, or detecting a stale current row cannot
retry token dispatch, clear a credential-reflection fence, or manufacture a
successful settlement. Existing acknowledgement-unknown and owner-quiescence
rules remain independent of the read optimization.

## Migration and cutover

1. Add focused read-model contracts and tests for current versus historical
   semantics. Fix row limits, current evidence sets and mutation completion
   rules before changing production callers.
2. Add native schema, indexes, constraints and migration bookkeeping for all
   five adapters. Include new tables in existing namespace, privilege and
   mutation-tracking inventories. Native DDL recovery remains adapter-owned.
3. Build projections once from canonical history under explicit maintenance or
   admitted initialization, using the shared replay/reducer. Record completion
   only after event heads, graph evidence and projected current state agree.
   An interrupted build stays unavailable or resumable under that owner; a
   first ordinary readiness read must not silently rebuild all history.
4. Maintain projections for every ceremony mutation inside its existing writer.
   Compare projected results with full replay in disposable tests, not on every
   production read. Verify rollback and unknown commit behavior before cutover.
5. Convert the complete refresh vertical slice to explicit current/operation
   facts. Measure cold reads and complete refreshes at increasing history sizes.
6. Convert the remaining consumers above, retaining explicit historical APIs.
   Remove legacy all-history getters from ordinary workflows only after their
   last caller is gone. Backfill and fresh-instance behavior both need evidence.
7. Remove superseded online replay optimizations: ceremony-specific dependency
   replay, full-history memoization and fold checkpoints. Full replay remains in
   audit/rebuild; keep generic transaction observations only for independent
   remaining consumers with a demonstrated need. Do not retain two online
   sources of current state indefinitely.

The existing files involved in that removal are
[`ceremony_read_memo.py`](../../../branespace/data_layer/sqlite/governance/authorizations/ceremony_read_memo.py),
[`ceremony_fold.py`](../../../branespace/data_layer/common/authorization_journal/ceremony/history/ceremony_fold.py)
and [`ceremony_reads.py`](../../../branespace/data_layer/common/authorization_journal/ceremony/history/ceremony_reads.py).
The generic [`_dependency_memo.py`](../../../branespace/data_layer/sqlite/database/_dependency_memo.py)
has other consumers and is not removable merely because ceremonies stop using
it. `authorization_journal/` groups ceremony commands, current projections,
historical replay, and resource-use custody into cohesive packages. New modules
belong with those responsibilities and remain subject to the structural limit.

## Evidence required before calling this corrected

- Complete refresh with 1, 10, 100 and 1,000 historical revisions, cold sessions
  and fresh processes. Report statement count, returned rows, rows examined
  where available, bytes, writer count and elapsed time. Preserve the 7,999-read
  baseline and the full-refresh acceptance budget of at most 39 reads; projection
  design alone does not establish that budget.
- Equivalent projected and replayed current facts after every legal transition,
  with histories spanning refresh, reauthorization, cancellation, disconnect,
  quarantine, delayed custody deletion and uncertain outcomes.
- Stale CAS, foreign scope/history, current graph corruption, missing/forged
  current references, duplicate identities, grant revocation, callback drift,
  rollback to savepoint, interrupted migration and restart. Historical graph
  corruption must still be detected by explicit history/audit/rebuild checks.
- Failures between event append and projection write, between binding and
  pointer publication, and before/after commit acknowledgement. No partial
  public result and no automatic external retry.
- Native SQLite, PostgreSQL, Oracle, MySQL and SQL Server contract and query-plan
  evidence. Shared tests or SQL-shape mocks do not prove native locking,
  isolation, index usage, transaction cleanup or latency. Unavailable engines
  remain explicitly unverified rather than inheriting SQLite results.

Open implementation decisions are the exact bounded DTO shapes, whether any
existing getter is explicitly historical, the native batched evidence query
shapes, the backfill entry point, and the custody pagination/commitment
mechanism. Resolve them in the first slice; do not conceal them in a cache or
silently reinterpret the existing snapshot contract.

## Current schema evidence

Ordinary current admission now uses the derived `core_schema_current` singleton
and its exact terminal migration receipt. This replaces repeated reconstruction
of every migration receipt in the current observation. In the MySQL profile,
that reconstruction previously contributed 944 receipt rows to each wide joined
result. The immutable selected artifact's manifest is compiled once per closed
reader; no observed storage or permission decision is cached across phases.

The singleton contains typed identity, canonical initialization/source-event,
manifest, receipt-count and terminal-receipt coordinates. Its source must be the
current effective provider admission or schema-changing recovery event, or the
canonical initialization when neither exists. Existing current-history evidence
still establishes the admitted lineage; schema evidence does not replace it.
A same-schema restore can retain the schema source while invalidating callers
from the former history.

Only the existing native operator can publish this projection. Controlled
maintenance marks it incomplete before DDL. MySQL and Oracle persist this fence
before their nontransactional DDL dispatch; SQLite and PostgreSQL can retain it
inside an already-owned atomic DDL transaction. Full migration validation still
precedes completion. Completion and the canonical initialization, provider
admission or schema-changing recovery publication share one transaction and
compare-and-set the exact prior projection. Unknown commit acknowledgement does
not permit another DDL dispatch or digest-only repair. A legacy schema without
the table uses full validation only inside explicit initialization, maintenance
or restore; ordinary reads never build or repair it.

This is the current-versus-history boundary permitted by the controlled-writer
projection model in ADR-002 and ADR-175. Ordinary reads reject missing,
incomplete, foreign or inconsistent current evidence and terminal receipts.
They do not rescan arbitrary older migration rows for direct administrator
corruption on every action. Startup, maintenance, restore and explicit audit
retain complete receipt ordering, checksums and outcomes. Native runtime
credentials cannot mutate the current schema projection or migration receipts;
this does not claim isolation from administrators with direct database authority.
Trigger inventory, privileges and native mutation witnesses remain independent
checks and are not waived by this projection.

The implementation is in
[schema admission](../../../branespace/data_layer/common/transactions/schema_current/__init__.py)
and
[schema maintenance](../../../branespace/data_layer/common/transactions/schema_current/maintenance.py),
with native queries and lifecycle hooks in all five adapters. Focused tests cover
current-proof forgery and absence, constant read work as unrelated receipt volume
grows, old corruption detected by full audit, initialized legacy forward
maintenance, transactional rollback, retained incomplete DDL, exact source/CAS
checks, same-schema and schema-changing restoration, and lost completion
acknowledgement. These focused results do not establish native release
qualification or the complete-refresh acceptance budget.

## Fixed read transaction ownership

Oracle and MySQL implement dedicated fixed reads under the existing
`oauth_refresh_session` and `oauth_refresh_confirmation_reader` contracts.
Each operation owns its native read-only transaction, the factory-selected
acquisition and pure decoding, and checked rollback. It consumes an exact
`ReadRefreshCurrent` or internally issued `RefreshPhaseConfirmation`; it never
yields the session or transport or invokes an application-supplied callback.
There is no generic unchecked read API, purity flag or stored permission result.

The restricted owner must be selected before any generic use. Confirmations
capture immutable query coordinates instead of retaining the live reader, so
later selector changes cannot change an issued request. Exact type, issuance,
storage pins, namespace, cursor and thread checks remain. A failed begin or
cleanup withholds the result; uncertain or retired transports cannot be reused.
Each effect still acquires fresh current facts. Every writer still independently
confirms committed dependencies and guards its application callback before commit.

The measured Oracle refresh removes 34 read-only witness RPCs, leaving 34 SQL
reads and 15 writer/commit witness RPCs: 49 total read operations. The corresponding
MySQL correction removes 34 SELECT, 34 SHOW and 17 custody-initialization commands,
leaving 167 SELECT/WITH, 28 SHOW and 10 CALLs. Three rotations and independent
durable replay pass on each engine; nine Oracle and eleven MySQL native lifetime
tests cover read-only enforcement, snapshot coherence and unchanged generic guards.
Neither engine yet meets the 39-read target. The audit records complete counters
and qualification limits. Shared request hardening does not establish native
performance parity; SQL Server's complete native rehearsal remains unavailable.

PostgreSQL's closed writer now calls an invoker-privilege adapter routine that
acquires the maintenance gate before resolving and locking the schema-qualified
serialization row, returning the transaction identity in the same call. Its
function-local search path cannot change the caller's path. Ordinary transactions
retain their existing admission path. The full refresh uses 38 application read
calls, including five routine calls and ten precommit witnesses. Both native lock
operations still run inside each routine call; the reduction is in client calls,
not concealed removal of database work. The archive roster retains the routine's
exact TEXT signature, and native backup/restore remains a separate required check.
