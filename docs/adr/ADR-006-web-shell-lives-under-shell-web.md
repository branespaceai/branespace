# ADR-006: Web Shell Lives Under `shell/web`

Date: 2026-06-12

## Status

Accepted

## Context

The browser experience needs a clear source and authority boundary so it does
not become the application core or a second store of durable truth.

## Decision

Browser frontend source lives under top-level `shell/web/`. It is outside the
Python package. Production builds may be packaged as application assets, but
the source boundary remains `shell/web/`.

The Web Shell is a human-facing operating shell over the local node. It renders
bounded projections and emits user intent through accepted surface contracts.
It is not the kernel, an application-service layer, a plugin runtime, or a
canonical data store.

Backend HTTP remains under `branespace/surfaces/http/`. The shell must not know
SQLite schemas, migration mechanics, Python service internals, raw runtime
callables, or plugin implementation modules. Browser state may support
interaction, but it must not silently duplicate or override durable backend
truth.

## Consequences

The shell can evolve independently while all authoritative behavior remains in
transport-neutral services and kernel-mediated contracts. This requires
explicit DTOs and projections, but prevents UI convenience from bypassing
lifecycle, capability, permission, and durability rules.
