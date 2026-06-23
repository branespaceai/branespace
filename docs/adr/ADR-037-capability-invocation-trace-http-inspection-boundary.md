# ADR-037: Capability Invocation Trace HTTP Inspection Boundary

Date: 2026-06-23

## Status

Proposed

## Context

ADR-035 introduced a metadata-only durable trace event for eligible trusted
local capability invocations:

```text
kernel.capability.invocation.traced
```

ADR-036 then added a typed, read-only app-service and CLI inspection boundary
for those trace events. That read model deliberately avoided HTTP until the
transport-neutral shape was proven.

The CLI and app-service query now provide a stable local diagnostic boundary:

```python
list_capability_invocation_traces(
    *,
    home: Path | None,
    after_sequence: int = 0,
    limit: int = 50,
) -> CapabilityInvocationTraceListResult
```

The next question is whether to expose that already-proven read model through
the local HTTP surface.

This remains separate from:

- provider invocation over HTTP;
- HTTP mutation;
- browser command authority;
- CSRF, idempotency, and command policy;
- runtime plugin loading;
- lifecycle signal delivery;
- event append from the read path;
- durable invocation execution records;
- projection tables;
- jobs, runs, moves, workers, leases, or retries;
- raw payload or response persistence;
- frontend work.

## Definitions

A **capability invocation trace HTTP inspection** is a read-only HTTP view over
the ADR-036 trace inspection app-service result.

A **trace HTTP response** is a transport schema that mirrors the typed
ADR-036 result without exposing raw payloads, provider response data, handler
callables, module names, source paths, tracebacks, locals, or provider exception
messages.

## Options Considered

### Option A: Keep CLI And Generic Event HTTP Inspection Only

Do not add a trace-specific HTTP endpoint. Users and future shells can inspect
raw events through the existing event HTTP endpoint.

This avoids a new route, but it pushes clients back toward raw event payload
knowledge. That undermines ADR-036's typed trace boundary and makes future UI
diagnostics more likely to depend on ledger internals.

### Option B: Add Read-Only Typed HTTP Trace Inspection

Expose the ADR-036 app-service query through a new read-only HTTP endpoint:

```http
GET /api/v1/capability-invocations/traces
```

The route accepts ledger pagination parameters and returns a typed response
schema for valid trace entries and invalid trace diagnostics.

This keeps HTTP as a read-only inbound surface, reuses the transport-neutral
app-service query, and does not create new invocation semantics.

### Option C: Add HTTP Trace Inspection And Frontend Shell Usage

Expose the HTTP endpoint and immediately consume it from the web shell.

This is useful later, but too broad for this slice. It would combine API
boundary design with frontend product behavior and risk coupling the shell to a
new endpoint before the HTTP contract is independently tested.

### Option D: Add HTTP Trace Projection Table

Create a durable projection optimized for HTTP trace reads.

This is premature. ADR-036 intentionally reads the event ledger directly. A
projection table would require migration, backfill, rebuild, schema evolution,
and consistency rules that are not needed for a bounded diagnostic endpoint.

## Decision

Use Option B.

Add a read-only HTTP endpoint over the ADR-036 trace inspection result:

```http
GET /api/v1/capability-invocations/traces
```

The endpoint must call the existing transport-neutral app-service query through
an app/server reader adapter. It must not reimplement trace parsing in the HTTP
surface.

The HTTP surface remains an inbound read-only surface. The route must not:

- invoke providers;
- run capability preflight;
- route providers;
- load runtime modules;
- deliver lifecycle signals;
- record runtime observations;
- append events;
- mutate plugin lifecycle;
- mutate permission grants;
- create jobs/runs/moves;
- initialize a missing home or database;
- add migrations or projections.

## HTTP Shape

The first endpoint is:

```http
GET /api/v1/capability-invocations/traces
```

Query parameters:

- `after_sequence`: integer, default `0`, must be `>= 0`;
- `limit`: integer, default `50`, must be between `1` and `100`.

The route returns `200 OK` for:

- valid trace results;
- empty trace results;
- missing database diagnostics;
- unreadable database diagnostics;
- invalid or malformed trace row diagnostics.

Invalid query parameters use standard FastAPI validation errors.

The endpoint does not accept plugin source roots, caller plugin ids,
capability names, provider ids, payload filters, raw payload selectors, or
runtime controls.

## Response Shape

The response mirrors the ADR-036 trace list result:

- `app_home`;
- `database_error`;
- `after_sequence`;
- `limit`;
- `returned_count`;
- `invalid_trace_count`;
- `traces`;
- `invalid_traces`.

A valid trace entry includes:

- `sequence`;
- `event_id`;
- `actor_id`;
- `source`;
- `created_at`;
- `schema_version`;
- `invocation_id`;
- `command_name`;
- `command_origin`;
- `caller_plugin_id`;
- `capability_name`;
- `requested_provider_id`;
- `selected_provider_id`;
- `selected_provider_plugin_id`;
- `selected_capability_name`;
- `selected_risk_class`;
- `invocation_state`;
- `invocation_reason`;
- `provider_error_type`;
- `provider_error_reason`;
- `response_error`;
- `payload_persisted`;
- `response_data_persisted`.

An invalid trace diagnostic includes only:

- `sequence`;
- `event_id`;
- `created_at`;
- `error`.

The response must not include:

- raw caller payload;
- raw event payload JSON;
- provider response data;
- handler callables;
- handler names;
- module names;
- source paths;
- tracebacks;
- locals;
- provider exception messages;
- raw secrets.

## Placement

The HTTP boundary should follow existing surface patterns:

```text
branespace/surfaces/http/contracts/capability_invocation_traces.py
branespace/surfaces/http/schemas/capability_invocation_traces.py
branespace/surfaces/http/routes/capability_invocation_traces.py
branespace/app/server/capability_invocation_traces.py
```

`HttpServices` gains an optional trace inspection reader protocol field.

`app/server` wires the reader with the configured app home:

```text
AppCapabilityInvocationTraceReader
-> list_capability_invocation_traces(home=app_home, ...)
```

The route returns `503` only if the service is not configured, matching the
existing HTTP route pattern. A missing database is not a service configuration
failure; it is a successful inspection result with `database_error`.

## Relationship To Existing Event HTTP Inspection

The generic event endpoint remains unchanged.

Trace HTTP inspection is not a replacement for event ledger diagnostics. It is
a typed view over one event contract. It should not become a generic event
query language, raw payload filter, projection engine, or browser-side
invocation API.

## Relationship To HTTP Mutation

This ADR does not add HTTP mutation.

Provider invocation over HTTP remains out of scope until command policy,
browser authority, idempotency, CSRF, response semantics, and payload handling
are designed explicitly.

## Testing Requirements

The implementation should prove:

1. The route returns a typed valid trace entry after an eligible invocation has
   recorded a trace event.
2. The route returns `200 OK` and a missing-database diagnostic without creating
   a database.
3. Invalid trace payloads return bounded invalid diagnostics without raw payload
   keys or values.
4. Malformed trace rows that fail row materialization return bounded invalid
   diagnostics instead of aborting the route.
5. Invalid `after_sequence` and `limit` query parameters return HTTP validation
   errors.
6. The route does not accept plugin source roots or provider/caller filters.
7. The route does not append events.
8. The route does not invoke providers.
9. The route does not load runtime modules or deliver lifecycle signals beyond
   the existing server lifespan behavior.
10. The route is wired through `app/server`, not directly through data-layer or
    app-service imports in `surfaces/http`.
11. HTTP schemas do not expose raw payloads, response data, callables, module
    names, source paths, tracebacks, or raw secrets.
12. Architecture tests continue to enforce package boundaries for
    `surfaces/http`.

## Consequences

branespace gains a browser-friendly, read-only diagnostic view over durable
capability invocation traces.

Future frontend or local shell work can depend on a typed HTTP contract instead
of raw event payloads. The kernel, runtime, provider invocation path, and event
ledger remain unchanged.

Future ADRs can still decide whether to add:

- frontend trace inspection;
- HTTP command invocation;
- durable invocation projections;
- jobs/runs/moves execution records;
- payload or response persistence under explicit policy;
- provider-specific schemas;
- command idempotency and browser authority.
