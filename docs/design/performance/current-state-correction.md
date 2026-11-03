# Bounded current-state reads

Date: 2026-10-27. Mode: R&D. Status: implementation in progress.
This is a design record, not architecture authority or release qualification.

Current checkpoint: ceremony, activation, source inputs and resource-custody
projections are implemented, with explicit phase acquisition and independent
confirmation. The SQLite whole-refresh regression passes at 23 reads across
successive rotations. Native query planning and repeated writer-witness calls
remain open; see the [current measured evidence](persistence-audit.md).

## Decision and reason

Adopt incrementally maintained current projections, explicit ownership of each
observation phase, and pure validation of the facts loaded for that phase.
The evidence in [the persistence audit](persistence-audit.md) establishes two
different defects: repeated acquisition of the same facts, and reconstruction
whose cost grows with historical revisions. Transaction-local reuse addressed
only part of the first defect. Even the subsequent 1,613-read refresh remains
far above the target and still grows with each completed operation.

The next correction changes the read model. It does not add another completed
result cache, a separate database, asynchronous projection worker, message bus,
ORM, or database-specific materialized-view service. Ordinary tables in the
selected database are sufficient. Their owning persistence adapters maintain
them in the same transaction as the canonical event and affected graph.

This implements existing accepted authority:

- [ADR-002](../../adr/decisions/substrate/ADR-002-event-ledger-truth.md) permits
  mutable projections for efficient reads and state-machine enforcement.
- [ADR-160](../../adr/decisions/governance/ADR-160-oauth-connection-authorization-and-reauthorization-lifecycle-boundary.md)
  and its [contract](../../adr/companions/2026-09-06-oauth-authorization-v1-contract.md)
  admit rebuildable OAuth authorization, operation, lease, pointer, quarantine
  and readiness projections. Registration publication already requires atomic
  event and current-pointer maintenance.
- [ADR-175](../../adr/decisions/substrate/ADR-175-startup-selected-core-storage-adapters.md)
  requires normalized facts, coherent snapshots, atomic projection maintenance,
  exact storage/history identity and explicit uncertain outcomes on all engines.

No new canonical identity, authority source or kernel policy is introduced.

## Current reads and historical inspection

A current registration or selection read needs its slot revision, exact current
record, introducing event, current canonical slot head, graph and required
parent coordinates. It does not need all superseded selections or all of their
registration histories. Queries must use selective indexes, not merely hide a
historical scan behind `LIMIT 1`.

Historical lookup validates the requested historical record. Explicit audit and
rebuild validate the complete lineage. Rebuild is a writer operation; an ordinary
read must not repair missing evidence or silently promote an unverified row.

The integrity basis is the admitted adapter, controlled atomic writers,
database-enforced append-only events and exact current provenance checks.
A projection is not an independent assertion that authority is valid. Current
source, connection, permission, runtime, deadline and effect fences remain with
their owners. Recognized history replacement still invalidates old sessions.
This does not claim protection against a hostile database administrator or every
out-of-band same-history rollback.

This changes one deliberate inspection boundary: damage to a superseded graph
is detected by inspection of that record or full audit/rebuild; it need not make
every unrelated current read reconstruct the damaged historical graph. Damage
to evidence selected by a current read must still fail that read. Regression coverage must
test both behaviors explicitly rather than deleting the corruption scenario.

Bounded routing pages enumerate independently maintained root and head rows.
Losing either row is detected. Coordinated out-of-band deletion of both rows for
an older profile can omit it from a page while the latest global frontier still
matches. An exact lookup of that profile and explicit full inventory audit reject
the inconsistency. Controlled canonical append updates all these rows atomically
and cannot produce that state. The bounded page does not claim to audit the whole
catalog against arbitrary direct database mutation; focused tests cover this
distinction explicitly.

## Phase ownership

Evolve the existing coordinator and storage session rather than add a parallel
generic context. Acquisition of database facts is explicit. A local protocol
check of request shape, operation identity or encoding does not independently
open a storage session. Pure validators can run repeatedly on supplied facts.

The complete refresh is not one phase. Credential-vault access, DNS/network
dispatch, provider response, durable candidate creation and publication are
separate boundaries. No SQL transaction remains open across external work.
After such a boundary, acquire fresh bounded facts before the next effect.
Clock and runtime checks remain live; a fact snapshot is not a cached grant.

In particular, retain the committed-frontier check for published runtime sources;
an older SQL snapshot cannot prove that the live runtime publication is current.
An uncertain dispatch, credential write or commit is not an instruction to retry
the whole refresh.

Bounded getters are an intermediate result, not the complete phase design.
Calling a 17-query selection getter independently at every nested guard still
multiplies round trips. The next phase loader must acquire the current
authorization, selection, source, activation and grant evidence as a bounded set
through the owning adapter, then supply those facts to the existing validators.
It must also share the phase's storage admission rather than open nested
sessions. Cold-read projections remove history growth; set-based phase loading
removes repeated acquisition within that valid scope. Both are needed for the
full-refresh budget.

## Complete slices and removal obligations

1. Registration and selection: atomically maintained current slots, indexed
   exact current/history reads, explicit lineage audit/rebuild, and all-adapter
   parity. Remove ordinary `_lineage` reconstruction from these paths.
2. Refresh coordination: distinguish local protocol checks from durable authority
   acquisition. Keep acquisition at actual effects and writer transitions.
3. Recipient acceptance: bounded rejection evidence, separate from complete
   resource custody inspection needed by disconnect and uncertain-effect recovery.
4. Ceremony: normalized current authorization and exact operation facts. Do not
   serialize `AuthorizationCeremonySnapshot`: its historical tuples grow without
   bound. Introduce explicit current and historical reads, then replace ordinary
   consumers and retire their historical replay and SQL-dependency caches.
5. Apply the same measured current/history distinction to routing, indexing,
   conversation/context and queue reads identified by the audit. These are
   separate owners, not justification for a universal cache or projection engine.

Each slice must work through its normal interface, including a fresh session,
before the next optimization is measured. A new representation that leaves the
old ordinary read path in place is not a completed replacement.

## Acceptance evidence

The full-refresh target remains **at most 39 SQL read statements**, approximately
99.5% below 7,999. A small registration result alone does not meet it.

For current reads, use histories of 1, 10, 100 and 1,000 revisions, cold store
instances and reopened connections. Measure statement count, fetched rows,
query plans/work and elapsed time; exclude fixture construction explicitly.
History size must not increase the current read's result set or reconstruction
work. Report metadata/eligibility queries separately rather than hiding them.

Challenge current event/graph corruption, missing and stale projections,
publication/retirement/clear, stale compare-and-set, savepoint and transaction
rollback, rebuild, recognized history replacement, permission revocation at
effect boundaries, time expiry and uncertain outcomes. Native tests must use
disposable databases. Adapter-shape tests and SQLite timings are not native
transaction, query-plan or latency evidence.

The full refresh, native adapter qualification and broader owner corrections
remain open until their measured evidence is recorded in the audit.

## Queue snapshot acquisition

The queue correction implements the existing
[ADR-134](../../adr/ADR-134-durable-agent-session-and-conversation-turn-boundary.md)
conversation owner and ADR-175 selected-storage boundary. It introduces no
canonical object, authority source, durable projection or architecture decision.

All five adapters expose a fixed `snapshot_facts(session_id)` operation under
their existing `_native_operation` boundary. That boundary freshly admits the
principal and current history, shares the exact conversation ownership check
only among nested reads in that operation, and clears the observation on exit
or failure. The fixed composition reads control and its reviewed sequence once,
then acquires the current input, route and referenced-turn facts through their
existing validators. Generic getters and nested turn-owner admission remain
unchanged; no reader-lifetime or time-based cache is added.

The immutable result contains state needed for reconciliation, without command
content or effect authority. Reconciliation decisions are pure. A display read
that needs a change closes its readonly snapshot, reacquires facts in a writer,
and derives the changes again. Any change, including a pause-only control update,
requires fresh final display facts. Commands are materialized afterward so an
input that just completed can leave the active list before its old content is
consulted. Existing claim/enqueue writers retain their focused getter sequence;
they do not repeat a complete display snapshot after already reading the session.

A separate admitted `ledger_is_empty()` read requires absence from both canonical
input events and the input projection, without filtering history, principal or
terminal state. Only that conservative negative result avoids an idle writer.
Any canonical or projected candidate takes the existing writer recovery path.
An enqueue after the negative snapshot remains visible to the next tick; the
negative observation is neither retained nor used for dispatch.

The disposable SQLite action with five empty conversations measured 66 reads per
queue snapshot, down from 136 after identity batching (274 before it). Exact SQL
repetitions fell from 112 to 42. Three actual idle backend ticks each performed
13 reads and no writer commit; the prior writer path used 12 reads and one commit.
The additional readonly exit admission is counted, so this part is a writer
contention improvement, not a query-count reduction. Remaining nested history
and resource checks, and historical candidate growth, are separate unresolved
work. These are focused R&D measurements, not release qualification or a claim
that native engines have the same counts.
