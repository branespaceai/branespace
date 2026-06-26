# ADR-048: Permission Audit HTTP Read Boundary

Date: 2026-06-26

## Status

Proposed

## Context

ADR-045 added the first high-risk permission-gated dogfood path. ADR-046 added
explicit durable grant lifecycle state and CLI-only revocation. ADR-047 then
made permission grant lifecycle history inspectable through a typed,
transport-neutral app-service query and a read-only CLI command:

```text
branespace permission-grants audit
```

The current local HTTP surface can already inspect retained permission grant
state through:

```text
GET /api/v1/permission-grants
```

It can also inspect capability invocation traces through a read-only typed HTTP
boundary added after the trace app-service contract was proven:

```text
GET /api/v1/capability-invocations/traces
```

Permission grant audit history now has the same shape of need. The
transport-neutral ADR-047 query is proven, bounded, metadata-only, and
read-only. Exposing it through local HTTP would let local diagnostic clients
inspect grant, revoke, and re-grant history without depending on raw generic
event payloads.

This remains separate from:

- permission grant or revoke mutation;
- HTTP permission mutation;
- Web Shell grant/revoke UI;
- Web Shell audit display;
- permission prompts;
- provider routing or invocation;
- plugin runtime loading;
- source plugin discovery;
- durable projection tables;
- background workers, expiration, retention, or cleanup;
- secrets, settings, marketplace trust, sandboxing, or frontend work.

## Options Considered

### Option A: Keep Audit Inspection CLI-Only

Do not add an HTTP read boundary. Local operators can use the ADR-047 CLI
command.

This keeps HTTP unchanged, but it leaves permission audit history less
available than retained grant state and capability trace history. It also
encourages future HTTP or browser code to reach for raw event inspection instead
of a permission-specific typed projection.

### Option B: Add Read-Only Local HTTP Audit Inspection

Add a typed local HTTP `GET` endpoint over the ADR-047 app-service query.

This follows the existing read-only HTTP pattern. It does not introduce
mutation, command authority, idempotency, plugin source roots, runtime loading,
provider routing, or Web Shell UI. It simply adapts an existing app-service
read model to the HTTP surface.

### Option C: Add HTTP Grant/Revoke Mutation Together With Audit Inspection

Expose permission grant and revoke mutation over HTTP while adding audit
inspection.

This is too broad and security-sensitive. HTTP grant/revoke mutation requires a
separate user-intent, authority, CSRF/confusion, audit, and UX design. Audit
inspection must not become a path for quietly introducing HTTP permission
mutation.

### Option D: Add Web Shell Permission Audit UI Now

Display audit history in the Web Shell.

This is premature. The browser permission UX has not yet been designed. A
read-only HTTP contract can come first, but browser-facing interaction and
presentation should remain separate.

## Decision

Use Option B.

Add a read-only local HTTP boundary for permission grant audit inspection.

The endpoint is:

```text
GET /api/v1/permission-grants/audit
```

The endpoint adapts the existing ADR-047 app-service query:

```python
list_permission_grant_audit_entries(
    *,
    home: Path | None,
    after_sequence: int = 0,
    limit: int = 50,
    caller_plugin_id: str | None = None,
    capability_name: str | None = None,
) -> PermissionGrantAuditListResult
```

HTTP query parameters are:

- `after_sequence`, default `0`, constrained to `>= 0`;
- `limit`, default `50`, constrained to `1..100`;
- `caller_plugin_id`, optional non-empty string;
- `capability_name`, optional non-empty string.

The HTTP route must not accept or interpret plugin source root parameters.
Unexpected query parameters may be ignored by FastAPI's normal query binding,
but they must not be reflected in the response, used to load plugins, or used
to inspect source catalogs.

## Placement

Follow the existing local HTTP layering pattern:

```text
app/services/permissions/audit_queries.py
  transport-neutral read model from ADR-047

app/server/permissions.py
  app composition adapter from service DTOs to HTTP projections

surfaces/http/contracts/permissions.py
  framework-neutral projection dataclasses and reader protocol

surfaces/http/schemas/permissions.py
  Pydantic response schemas

surfaces/http/routes/permissions.py
  FastAPI inbound route

surfaces/http/contracts/services.py
  HttpServices reader slot

app/server/main.py
  server composition root wiring
```

Do not create a new HTTP route package for permission audit unless the existing
permissions route file becomes materially unclear. The retained grant-state
endpoint and audit-history endpoint are both permission read endpoints.

## Projection And Response Shape

The HTTP response mirrors the ADR-047 audit result without exposing raw event
payloads.

Top-level response fields:

- `app_home`;
- `database_error`;
- `after_sequence`;
- `limit`;
- `caller_plugin_id`;
- `capability_name`;
- `returned_count`;
- `invalid_entry_count`;
- `entries`;
- `invalid_entries`.

A valid audit entry includes:

- `sequence`;
- `event_id`;
- `actor_id`;
- `source`;
- `created_at`;
- `action`;
- `caller_plugin_id`;
- `capability_name`;
- `risk_class`.

An invalid audit entry includes only:

- `sequence`;
- `event_id`;
- `created_at`;
- `event_type`;
- `error`.

The response must not include:

- raw event payload JSON;
- malformed payload fields or partial payloads;
- secret values;
- request headers;
- command authority tokens;
- idempotency keys;
- provider payloads or responses;
- handler names;
- module names;
- local source paths;
- tracebacks;
- locals.

## Read Semantics

The route is read-only.

It returns HTTP `200` for a normal diagnostic response, including missing or
unreadable databases represented in `database_error`, matching the existing
trace-read pattern. Invalid query parameter values are rejected by the HTTP
surface with validation errors.

The endpoint preserves ADR-047 semantics:

- permission grant audit history is read from existing grant/revoke lifecycle
  events only;
- results are ordered by ascending event sequence;
- `limit` bounds returned audit items after valid-entry filters are applied;
- invalid diagnostics are returned regardless of caller/capability filters and
  count toward `returned_count` and `invalid_entry_count`;
- missing homes or databases are not created;
- unreadable database errors are bounded diagnostic strings, not stack traces.

## Security And Privacy

This endpoint is read-only but security-sensitive.

It must not:

- mutate permission grants;
- grant permissions;
- revoke permissions;
- append events;
- reserve idempotency;
- create request envelopes;
- load plugin runtime modules;
- inspect source plugin roots;
- route providers;
- invoke providers;
- create jobs, runs, or moves;
- touch settings or secrets;
- require or mint local HTTP command authority tokens;
- add Web Shell UI or controls.

The local HTTP route should depend only on HTTP contracts, response schemas,
and dependency injection. It should not import app-service mutation commands,
kernel permission services, data-layer stores, plugin runtime modules, or
top-level plugin source modules.

## Architecture Guards

Architecture tests should guard that:

- the new HTTP route does not import permission grant/revoke command paths;
- the new HTTP route does not import data-layer stores or kernel permission
  mutation services;
- the route remains a `GET` route and does not add `POST`, `PUT`, `PATCH`, or
  `DELETE` permission audit behavior;
- existing HTTP grant/revoke mutation guards remain intact;
- Web Shell source still has no grant/revoke/audit controls or displays;
- no top-level `plugins` imports are introduced;
- plugin source root query parameters are not consumed by the audit endpoint.

The existing ADR-047 guard that no HTTP audit endpoint exists should be
replaced or narrowed so that it permits this read-only route while still
forbidding mutation and Web Shell audit display.

## Consequences

Positive consequences:

- Permission lifecycle history becomes available to local HTTP diagnostic
  clients through a typed contract.
- The HTTP surface reuses the proven ADR-047 app-service read model instead of
  raw generic event inspection.
- The system remains consistent with existing read-only HTTP trace and grant
  state endpoints.
- Future permission UX has a stable local HTTP audit contract to build on.

Tradeoffs:

- The HTTP API surface grows by one read-only permission endpoint.
- Browser-accessible local clients can observe permission audit metadata before
  a full permission UX exists.
- Architecture tests need to distinguish allowed read-only audit inspection
  from still-forbidden HTTP grant/revoke mutation.

## Non-Goals

This ADR does not add:

- HTTP grant mutation;
- HTTP revoke mutation;
- HTTP permission prompt UX;
- Web Shell grant/revoke controls;
- Web Shell audit display;
- Web Shell permission management;
- command authority changes;
- idempotency changes;
- provider routing changes;
- capability invocation changes;
- plugin runtime loading;
- source plugin discovery changes;
- real provider plugins;
- settings or secrets changes;
- background workers, TTLs, expiration, retention, or cleanup;
- durable projection tables;
- generic event browser changes;
- raw payload or secret inspection.

## Acceptance Criteria

1. `GET /api/v1/permission-grants/audit` returns typed permission grant audit
   history using the ADR-047 app-service query.
2. The endpoint supports `after_sequence`, `limit`, `caller_plugin_id`, and
   `capability_name`.
3. Grant, revoke, and re-grant history for the same tuple is visible as three
   ordered audit entries.
4. Missing databases produce bounded diagnostic results without creating homes
   or databases.
5. Invalid permission lifecycle event payloads are reported as invalid audit
   diagnostics without exposing raw payloads.
6. Filtered pagination preserves ADR-047 semantics and does not false-empty
   when nonmatching lifecycle events precede matching entries.
7. The endpoint does not append events, reserve idempotency, create request
   envelopes, mutate permissions, load plugin runtimes, invoke providers, or
   inspect plugin source roots.
8. A plugin source root query parameter is ignored and not reflected in the
   response.
9. Invalid query parameters return HTTP validation errors.
10. Architecture tests guard that no HTTP grant/revoke mutation or Web Shell
    permission audit UI is introduced.

## Follow-Up Work

Likely follow-up ADRs:

- Web Shell permission audit display after a permission UX design exists;
- permission prompt and recovery model;
- HTTP grant/revoke mutation only after a dedicated authority and user-intent
  design;
- grant expiration or scoped/time-bounded grants;
- durable audit projection tables if direct event reads become insufficient.
