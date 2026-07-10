# ADR-005: HTTP Lives Under Surfaces

Date: 2026-06-10

## Status

Accepted

Operational clarification, 2026-07-10: protected mutations authenticate from
bounded headers before parsing request bodies; read-only queries consume an
already-mounted sanitized runtime snapshot and must not import or execute
plugin code; the generic HTTP capability command does not admit `model.infer`
under ADR-115.

## Context

branespace will need a local HTTP server for status, local UI access, event
queries, jobs, runs, objects, branes, capabilities, streams, and future live
surfaces. Without a strict boundary, HTTP route code could become a second
application core where feature behavior, persistence details, plugin loading,
worker execution, and policy shortcuts accumulate.

The project already distinguishes between the abstract kernel, SQLite
persistence, bootstrap-only local startup code, and application entrypoints.
HTTP needs an equally explicit place in that taxonomy.

## Decision

Local HTTP code will live under `branespace/surfaces/http/`, with the server
process entrypoint and concrete runtime composition under `branespace/app/server/`.

HTTP is an inbound surface into branespace. It is not part of the kernel, and it
is not an outbound infrastructure adapter like SQLite, object storage, a secret
vault, or a future model provider. A flat top-level `branespace/adapters/`
package must not be used for HTTP.

The package taxonomy is:

- `kernel`: abstract durable substrate, domain objects, ports, policies, state
  machines, and use-case services.
- `data_layer`: persistence/database implementations only.
- `bootstrap`: built-in local startup implementations required before plugins
  exist.
- `surfaces`: inbound ways to access the local branespace node.
- `app`: process entrypoints and composition roots.
- `plugins`: future feature, provider, channel, runtime, storage, UI, and device
  implementations.

HTTP routes must be thin mappings. For unprotected reads, the ordinary shape
is:

```text
decode request
-> validate schema
-> authorize or policy-check when needed
-> call one composed service, query, command, or capability boundary
-> encode response
```

For a protected mutation, bounded authority and idempotency headers are read
and authenticated before the body is parsed:

```text
read bounded authority headers
-> authenticate
-> decode request body
-> validate schema
-> call one admitted command boundary
-> encode response
```

HTTP endpoints should be classified as one of:

- **Query**: read-only inspection with no side effects.
- **Command**: validated, policy-gated mutation that creates durable state,
  events, jobs, runs, moves, objects, branes, relations, settings, or permission
  decisions.
- **Stream**: observation of changing state, backed by durable cursors where
  possible.

A Query must not import plugin modules, execute runtime entrypoints, mount or
start plugin runtimes, or derive a fresh runtime by scanning source roots. If
runtime diagnostics are needed, composition supplies an already-mounted,
sanitized, non-callable snapshot.

Long-running work must not run inside HTTP request handlers. It must be
represented as durable jobs, runs, and moves. HTTP request handlers may create
or inspect those primitives, but must not become workers.

## Dependency Rules

- `kernel` must not import HTTP, FastAPI, Starlette, Uvicorn, `surfaces`, `app`,
  `bootstrap`, or `data_layer`.
- `surfaces/http` may import transport-neutral kernel domain objects, ports,
  service protocols, and small DTO/schema adapters.
- `surfaces/http` must not import `branespace.data_layer`,
  `branespace.bootstrap`, `branespace.app`, or concrete feature plugins.
- `app/server` is the composition root that may import `surfaces/http`,
  `bootstrap`, `data_layer`, and kernel services.
- Uvicorn belongs only in `app/server` or an equivalent process runner.
- FastAPI and Starlette belong only in `surfaces/http` and server composition
  code.

## Security Rules

The default local server must bind to loopback only. Mutating endpoints must not
be casually exposed without authentication, origin/CSRF protection where
browser-origin requests are possible, permission checks, and audit events where
the action is meaningful or risky.

Plugin-defined HTTP routes are not allowed during the early kernel phase.
Future plugin-visible behavior must go through kernel-mediated capabilities,
events, branes, relations, projections, policies, and streams.

The generic HTTP capability invocation command admitted by ADR-041 excludes
`model.infer`. Model and agent invocation require dedicated surfaces whose
authority, egress, durability, and provenance contracts are accepted
explicitly; ADR-115 does not admit such an HTTP surface.

## Consequences

The first HTTP implementation should expose only the smallest useful status
surface, such as `GET /api/v1/status`, over existing status services. It should
not add frontend code, WebSocket, SSE, background tasks, plugin routes, model
providers, agents, chat, embeddings, or feature plugin loading.

This keeps HTTP as a surface over the local node instead of a place where
product logic lives. CLI, HTTP, future desktop shells, WebSocket streams, local
channels, and device ingress can share the same underlying services without
making the kernel depend on any concrete transport.
