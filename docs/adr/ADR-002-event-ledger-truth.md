# ADR-002: Event Ledger Is Append-Only Truth

Date: 2026-06-05

## Status

Accepted

## Context

branespace needs one canonical record of what happened before it can safely
build projections such as branes, relations, settings, memories, runtime state,
or UI layouts.

## Decision

The kernel stores events in an append-only SQLite `events` table. The event
repository appends typed events with a generated stable ID, optional actor,
source, canonical JSON payload, and timestamp.

SQLite triggers reject direct updates and deletes against the `events` table so
append-only semantics are enforced at the database boundary, not only by
repository convention.

Mutable tables introduced later are projections of the event ledger or explicit
kernel state with their own invariants. They are not the source of truth for
meaningful history.

## Consequences

Early kernel features should append events before deriving branes, relations,
runtime state, or other projections. The first implementation is intentionally
small and does not yet include event replay APIs, snapshots, causality links, or
streaming subscriptions.
