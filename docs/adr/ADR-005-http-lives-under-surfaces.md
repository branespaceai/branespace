# ADR-005: HTTP Lives Under Surfaces

Date: 2026-06-10

## Status

Accepted

## Context

HTTP is one inbound way to operate and inspect a local branespace node. Without
a strict package and authority boundary, route code would become a second
application core containing persistence, plugin loading, workers, and feature
policy.

## Decision

HTTP protocol code lives under `branespace/surfaces/http/`. Process startup and
concrete composition live under `branespace/app/server/`. HTTP is an inbound
surface, not a kernel primitive and not an outbound infrastructure adapter.

The package responsibilities are:

- `kernel`: transport-neutral domain types, ports, policies, state machines,
  and use-case services;
- `data_layer`: persistence implementations;
- `bootstrap`: built-in local startup adapters required before plugins exist;
- `surfaces`: inbound protocols;
- `app`: transport-neutral app services plus process composition; and
- plugins: feature and provider behavior mediated through kernel contracts.

HTTP handlers are thin adapters. Every endpoint is a **Query**, **Command**, or
**Stream**:

- a Query validates input, calls a read-only composed service, and returns a
  bounded projection;
- a Command authenticates and admits one policy-gated mutation before calling
  one transport-neutral command service; and
- a Stream observes changing state and uses durable cursors when the contract
  requires resumability.

For a protected mutation, bounded authority and idempotency headers are read
and authenticated before the request body is parsed. Request-controlled body
data is never used to establish command origin or authority.

Queries must not scan plugin roots, import plugin modules, execute entrypoints,
load or start runtimes, invoke provider handlers, or mutate durable state.
Runtime diagnostics are projected from an already-mounted, sanitized snapshot
that contains no callable references.

Long-running work does not run in a request handler. A handler may create or
inspect durable jobs, runs, and moves; execution belongs to the corresponding
runtime or worker boundary.

## Dependency Rules

- `kernel` does not import HTTP frameworks, `surfaces`, `app`, `bootstrap`, or
  `data_layer`.
- `surfaces/http` may depend on transport-neutral kernel contracts, service
  protocols, and HTTP DTO/schema adapters. It does not import `app`,
  `bootstrap`, `data_layer`, or feature plugins.
- `app/server` may compose the surface with app services, kernel services,
  bootstrap, persistence, and mounted runtime state.
- FastAPI and Starlette stay in the HTTP surface or server composition; Uvicorn
  stays in the process runner.

## Security Rules

The default server binds to loopback. Mutations require an explicitly accepted
authority boundary, authentication, browser-origin and CSRF defenses where
applicable, command admission, capability/permission checks, bounded
idempotency where applicable, and durable audit facts when the operation
requires them.

Plugins do not register private routes in the shared HTTP application. Plugin
behavior is exposed through branespace-owned contracts for capabilities,
events, branes, relations, projections, policies, and streams.

The generic HTTP capability command does not admit `model.infer`. Model and
agent invocation require dedicated surfaces whose egress, authority,
durability, and provenance semantics are accepted explicitly.

## Consequences

CLI, HTTP, shells, and future inbound channels can share the same application
services without making the kernel transport-aware. The cost is deliberate
composition and DTO mapping, but route growth and plugin execution remain
bounded and auditable.
