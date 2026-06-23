# Capability Invocation Preflight HTTP Inspection Boundary Design

## Goal

Expose the existing command-aware, handler-aware capability invocation
preflight read model through a typed, read-only HTTP endpoint.

The endpoint should help local HTTP clients and future shells inspect whether
the trusted local CLI invocation path would currently pass command admission,
provider routing, selected-provider permission admission, and handler
readiness. It must not invoke providers or create HTTP mutation authority.

## Recommended Option

Use **Option B: read-only HTTP view of trusted local CLI preflight**.

Add:

```http
GET /api/v1/capability-invocations/preflight
```

The route accepts:

- `caller_plugin_id`;
- `capability_name`;
- optional `provider_id`.

The route does not accept command origin or payloads. App/server supplies the
fixed inspected command origin:

```text
local.cli
```

The response includes `command_origin` so the endpoint is explicit about what
authority path was inspected.

## Alternatives

### Option A: Keep Preflight CLI-Only

This preserves the smallest HTTP surface, but leaves future shell work with no
typed pre-execution diagnostic over HTTP.

### Option B: Add Trusted Local CLI Preflight Over HTTP

This exposes the proven transport-neutral preflight result through the same
app/server -> HTTP contract -> schema -> route pattern used by ADR-037.

It is the recommended option because it is useful, read-only, and explicit
about inspecting `local.cli`, not HTTP invocation authority.

### Option C: Add HTTP-Origin Preflight That Denies Today

This would pass an HTTP subject origin and return `command_denied` under
current command policy. It is authority-pure but low value until an HTTP
mutation ADR exists.

### Option D: Add Admission/Handler HTTP Inspection Without Command Admission

This would expose route, permission, and handler readiness while bypassing the
ADR-030 command gate. It is not recommended because it encourages clients to
reason about invocation readiness without command admission.

## Architecture

Follow the established HTTP layering:

```text
inspect_capability_invocation_preflight(...)
  -> app/server reader adapter
  -> surfaces/http contract protocol
  -> surfaces/http response schema
  -> surfaces/http route
```

Expected new files:

```text
branespace/app/server/capability_invocation_preflights.py
branespace/surfaces/http/contracts/capability_invocation_preflights.py
branespace/surfaces/http/routes/capability_invocation_preflights.py
branespace/surfaces/http/schemas/capability_invocation_preflights.py
```

Expected modified files:

```text
branespace/app/server/main.py
branespace/surfaces/http/application/asgi.py
branespace/surfaces/http/contracts/services.py
tests/test_http_capability_invocation_preflights.py
tests/test_architecture.py
```

The HTTP route depends only on `HttpServices`. It does not import app services,
data-layer code, bootstrap code, runtime loaders, or plugins.

The app/server adapter owns composition with:

- `app_home`;
- server-configured plugin source roots;
- `LOCAL_CLI_COMMAND_ORIGIN`.

## HTTP Contract

Endpoint:

```http
GET /api/v1/capability-invocations/preflight
```

Query parameters:

- `caller_plugin_id`: required non-empty, unpadded string;
- `capability_name`: required non-empty, unpadded string;
- `provider_id`: optional non-empty, unpadded string.

The endpoint does not define:

- `command_origin`;
- `payload_json`;
- `plugin_source_root`;
- runtime controls;
- lifecycle controls;
- event or trace writing controls.

Unknown query parameters should not create behavior. Tests should prove
`command_origin`, `payload_json`, and `plugin_source_root` have no effect if
FastAPI ignores them.

## Response Schema

The top-level response mirrors
`CapabilityInvocationPreflightInspectionResult`:

- app home;
- command metadata;
- caller and capability identifiers;
- requested provider id;
- preflight state and reason;
- admission state and reason;
- database, source, runtime, and grant-read diagnostics;
- route state and reason;
- provider counts;
- selected provider metadata;
- permission decision metadata;
- caller active/declaration flags;
- handler readiness fields;
- bounded provider diagnostics.

Provider diagnostics expose only:

- provider id;
- provider plugin id;
- capability name;
- risk class;
- handler registered boolean.

The response must not expose:

- handler callables;
- handler identifiers or function names;
- module names;
- source paths;
- tracebacks;
- locals;
- raw caller payloads;
- provider response data;
- permission grant rows;
- raw event payloads;
- secrets.

## Data Flow

```text
HTTP GET /api/v1/capability-invocations/preflight
-> route validates caller/capability/provider query parameters
-> HttpServices.capability_invocation_preflight_reader
-> AppCapabilityInvocationPreflightReader
-> inspect_capability_invocation_preflight(
     home=app_home,
     command_origin=LOCAL_CLI_COMMAND_ORIGIN,
     plugin_source_roots=server_configured_roots,
     ...
   )
-> response schema maps projection to JSON
```

The route never accepts plugin source roots per request. Source roots come only
from server composition, matching existing plugin and runtime HTTP diagnostics.

## Error Handling

The endpoint returns `200 OK` for inspection states:

- `ready`;
- `handler_missing`;
- `command_denied`;
- `not_routed`;
- `admission_denied`;
- `unavailable`.

Missing databases are `unavailable` inspection responses and must not create a
home or database.

The route returns `503` only if the preflight reader service is not configured.

Invalid identifiers should be rejected before deeper inspection. Tests should
cover empty and padded caller/capability/provider inputs.

## Boundaries

This design does not add:

- HTTP mutation;
- provider invocation;
- request-envelope preparation;
- caller payload transport;
- provider response transport;
- event append;
- trace append;
- plugin lifecycle mutation;
- permission grant mutation;
- runtime lifecycle delivery;
- runtime observation recording;
- migrations;
- projection tables;
- jobs, runs, moves, workers, leases, retries;
- frontend consumption.

The endpoint may reuse the existing app-service preflight behavior. If
implementation reveals duplicate runtime loading problems, use a narrow
app-service helper. Do not leak runtime callables or plugin modules across the
HTTP boundary.

## Tests

Add focused tests for:

1. Ready preflight response over HTTP using the normal first-party probe plugin
   chain and a granted permission.
2. Handler-missing, not-routed, admission-denied, and unavailable response
   states.
3. Missing database response stays `200 OK`, reports unavailable diagnostics,
   and does not create a home or database.
4. Empty or padded identifiers are rejected before runtime/provider work.
5. Unknown `command_origin`, `payload_json`, and `plugin_source_root` query
   parameters have no effect.
6. Response always reports `command_origin: local.cli`.
7. Endpoint does not append events.
8. Endpoint does not invoke provider handlers.
9. Endpoint does not deliver lifecycle signals or record runtime observations.
10. HTTP schema and route expose no handler callables, handler names, modules,
    source paths, tracebacks, payloads, response data, or secrets.
11. Architecture guards keep `surfaces/http` free of app/data/bootstrap/plugin
    imports and mutation paths.

## Open Questions Resolved

The endpoint should use:

```text
/api/v1/capability-invocations/preflight
```

It should not be named `/invoke/preflight` because the route does not create an
invocation command surface.

The endpoint should inspect `local.cli` for this slice. It should not define or
authorize a `local.http` invocation origin. A later HTTP mutation ADR must do
that explicitly.

The endpoint should not be consumed by the frontend yet. First lock down the
contract and tests.
