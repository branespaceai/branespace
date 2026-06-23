# Capability Invocation Trace HTTP Inspection Boundary Design

## Goal

Expose the ADR-036 capability invocation trace inspection read model through a
typed, read-only HTTP endpoint.

The endpoint should make trace diagnostics available to local HTTP consumers
without creating a command path, runtime path, projection table, or frontend
dependency.

## Recommended Option

Use **Option B: read-only typed HTTP trace inspection**.

Add:

```http
GET /api/v1/capability-invocations/traces
```

The route reuses:

```python
list_capability_invocation_traces(
    *,
    home: Path | None,
    after_sequence: int = 0,
    limit: int = 50,
)
```

It does not parse ledger payloads directly in the HTTP surface.

## Alternatives

### Option A: Keep CLI Only

This keeps the surface smaller, but leaves local HTTP clients and future shell
views with only raw generic event inspection.

### Option B: Add Typed Read-Only HTTP Endpoint

This exposes the proven ADR-036 typed result through the same route/schema/
contract/server-reader pattern used by existing HTTP inspection endpoints.

This is the recommended path because it is useful, narrow, and does not add
execution semantics.

### Option C: Add Endpoint And Frontend Usage

This would be useful later, but it mixes API boundary work with shell product
behavior. The endpoint should be independently designed and tested first.

## Architecture

The implementation should follow the current HTTP layering:

```text
app-service query
  -> app/server reader adapter
  -> surfaces/http contract protocol
  -> surfaces/http route
  -> surfaces/http response schema
```

Expected files:

```text
branespace/app/server/capability_invocation_traces.py
branespace/surfaces/http/contracts/capability_invocation_traces.py
branespace/surfaces/http/routes/capability_invocation_traces.py
branespace/surfaces/http/schemas/capability_invocation_traces.py
```

Existing files to update:

```text
branespace/app/server/main.py
branespace/surfaces/http/application/asgi.py
branespace/surfaces/http/contracts/services.py
tests/test_http_capability_invocation_traces.py
tests/test_architecture.py
```

## HTTP Contract

Endpoint:

```http
GET /api/v1/capability-invocations/traces
```

Query parameters:

- `after_sequence`: integer, default `0`, `>= 0`;
- `limit`: integer, default `50`, `1 <= limit <= 100`.

The route returns `200 OK` for:

- valid trace lists;
- empty results;
- missing database diagnostics;
- unreadable database diagnostics;
- invalid trace payload diagnostics;
- malformed trace row diagnostics.

The route returns FastAPI validation errors for invalid query parameters.

The route must not accept:

- `plugin_source_root`;
- `caller_plugin_id`;
- `capability_name`;
- `provider_id`;
- payload filters;
- response data selectors;
- runtime controls.

## Response Schema

Top-level response:

```json
{
  "app_home": "...",
  "database_error": null,
  "after_sequence": 0,
  "limit": 50,
  "returned_count": 1,
  "invalid_trace_count": 0,
  "traces": [],
  "invalid_traces": []
}
```

Valid trace entries expose only ADR-036 metadata:

- event metadata;
- command metadata;
- caller and capability names;
- requested and selected provider metadata;
- invocation state and bounded reason;
- bounded provider/response error fields;
- persisted-data booleans.

Invalid trace entries expose only:

- `sequence`;
- `event_id`;
- `created_at`;
- `error`.

The response must not expose raw payloads, raw event JSON, provider response
data, handler names, handler callables, modules, source paths, tracebacks,
locals, or raw secrets.

## Data Flow

```text
HTTP GET /api/v1/capability-invocations/traces
-> route validates query parameters
-> HttpServices.capability_invocation_trace_reader
-> AppCapabilityInvocationTraceReader
-> list_capability_invocation_traces(home=app_home, ...)
-> response schema maps projection to JSON
```

The route does not take plugin source roots because trace inspection reads
durable local event facts only.

## Error Handling

Missing or unreadable databases are not HTTP service failures. They are
successful inspection responses with `database_error`.

The route returns `503` only when the trace reader service is not configured.

Invalid query parameters return standard FastAPI validation errors.

Invalid or malformed trace events are returned in `invalid_traces` without raw
payload exposure.

## Boundaries

This design does not add:

- HTTP mutation;
- provider invocation;
- command admission;
- provider routing;
- runtime loading;
- lifecycle delivery;
- event append from the read path;
- migrations;
- projection tables;
- jobs, runs, moves, workers, leases, or retries;
- payload or response persistence;
- frontend work.

`surfaces/http` must not import `branespace.app`, `branespace.data_layer`, or
plugins. It depends on contracts and schemas only.

`app/server` remains the composition root that adapts app-service results into
HTTP contract projections.

## Tests

Add HTTP tests proving:

1. The endpoint returns a valid trace after a traced CLI/app-service invocation.
2. Missing database returns `200 OK`, `database_error`, and does not create the
   database.
3. Invalid trace payloads return bounded invalid diagnostics without raw
   payload keys or values.
4. Malformed trace rows return bounded invalid diagnostics without aborting the
   route.
5. Invalid `after_sequence` and `limit` query parameters return validation
   errors.
6. The endpoint rejects unsupported query parameters by not defining them as
   behavior. If FastAPI ignores unknown parameters by default, tests should at
   least prove they have no effect and do not trigger runtime/provider work.
7. Calling the endpoint does not append events.
8. Calling the endpoint does not invoke providers.
9. Calling the endpoint does not load runtime modules beyond existing server
   lifespan behavior.
10. Architecture tests keep `surfaces/http` decoupled from app/data-layer/plugin
    imports.

## Open Questions Resolved

The endpoint should be under:

```text
/api/v1/capability-invocations/traces
```

This keeps it grouped with invocation diagnostics while avoiding the existing
generic event endpoint.

The endpoint should not support filtering by caller, capability, provider, or
state in this slice. Those filters would add query semantics beyond ADR-036.

The endpoint should not be consumed by the frontend yet. The first step is to
lock down the read-only HTTP contract.
