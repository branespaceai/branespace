# ADR-002: Event Ledger Is Append-Only Truth

Date: 2026-06-05

## Status

Accepted

Amended by ADR-173 on 2026-10-05 for canonical principals, private security spaces and ownership facts; event actor remains attribution, not resource authority.


Amended by ADR-175 on 2026-10-05 for engine-independent canonical ledger semantics and committed-prefix ordering; SQLite trigger enforcement remains its concrete implementation.

## Context

branespace needs one canonical account of meaningful history from which branes,
relations, runtime views, and other projections can be inspected or rebuilt.

## Decision

The SQLite `events` ledger is append-only truth. The event repository appends a
typed event with a generated stable identity, ordered sequence, optional actor,
source, canonical JSON payload, and timestamp.

SQLite triggers reject direct update and delete operations against the ledger.
Append-only behavior is therefore a database invariant, not only a repository
convention.

Mutable tables are either rebuildable projections or explicit current-state
registries with their own invariants. They may optimize reads or enforce a
state machine, but they do not replace the event ledger as the history of what
happened. Meaningful state transitions append their durable event facts through
the owning service and transaction boundary.

## Consequences

Durable history remains locally inspectable and projection implementations stay
replaceable. This imposes discipline on mutations and may require explicit
reconciliation when more than one local store participates; replay, snapshots,
and streaming are separate capabilities rather than implicit properties of the
ledger.
