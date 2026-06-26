# Capability Permission Decision HTTP Read Boundary Design

Date: 2026-06-26

## Status

Draft for written review. Captures the approved direction for ADR-050.

## Target ADR

ADR-050: Capability Permission Decision HTTP Read Boundary

## Goal

Expose the existing ADR-027 capability permission decision inspection query
through a narrow read-only local HTTP endpoint.

The endpoint should answer the ADR-027 question for local HTTP clients:

```text
Would this active caller currently be allowed to request this active capability?
```

It must not become route-aware admission inspection, invocation preflight,
permission management, provider execution, or browser permission UX.

## Current State

ADR-027 already added a transport-neutral app-service query and CLI diagnostic:

```python
inspect_permission_decision(
    *,
    home: Path | None,
    caller_plugin_id: str,
    capability_name: str,
    plugin_source_roots: Iterable[Path] = (),
) -> PermissionDecisionInspectionResult
```

ADR-029 later added route-aware capability admission inspection. ADR-038,
ADR-044, and the invocation dogfood work exposed invocation preflight over
HTTP, including route and admission details. That preflight endpoint is useful,
but it is intentionally tied to invocation readiness and command-origin
semantics.

There is still no direct HTTP read boundary for the simpler ADR-027 permission
decision result.

## Recommendation

Add ADR-050 as a read-only HTTP projection over ADR-027.

Do not add new permission policy. Do not add Web Shell UI. Do not add
grant/revoke mutation. Do not add provider routing, provider invocation,
idempotency, request envelopes, traces, background workers, settings, secrets,
or plugin source discovery controls.

## Options Considered

### Option A: Keep Permission Decisions CLI/App-Only

Leave ADR-027 available only through the app service and CLI.

This is the smallest change, but it leaves a proven permission diagnostic less
available than permission grants, permission audit history, capability traces,
and invocation preflight, which are already exposed through local HTTP read
boundaries.

### Option B: Add Read-Only HTTP Permission Decision Inspection

Add a typed local HTTP `GET` endpoint over the existing ADR-027 app-service
query.

This is the recommended option. It follows the same pattern as recent read
boundaries: keep the domain query transport-neutral, adapt it in
`app/server`, define HTTP contracts and schemas under `surfaces/http`, and
reject mutation or broader frontend behavior.

### Option C: Use Invocation Preflight As The Permission Decision API

Tell local HTTP clients to call the existing capability invocation preflight
endpoint and read its permission/admission fields.

This conflates separate boundaries. Invocation preflight includes command
admission, route selection, handler readiness, and invocation-specific states.
Permission-decision inspection should remain a smaller diagnostic that mirrors
ADR-027.

### Option D: Add Web Shell Permission Decision UI Now

Display permission decisions in the Web Shell at the same time as the HTTP
endpoint.

This is premature. The project has intentionally used a cadence of
transport-neutral query, HTTP read boundary, then Web Shell read boundary.
ADR-050 should only establish the HTTP contract.

## Decision

Use Option B.

Add:

```text
GET /api/v1/permission-decisions/inspect
```

Required query parameters:

- `caller_plugin_id`;
- `capability_name`.

The endpoint adapts the existing ADR-027 app-service query and returns a typed
diagnostic response. The server composition root supplies the configured plugin
source roots. The HTTP request must not accept or use plugin source root
parameters.

## HTTP Semantics

The endpoint returns HTTP `200` for all valid diagnostic results:

- allowed permission decision;
- denied permission decision;
- unavailable decision, such as missing database or runtime diagnostic
  unavailability.

Invalid query parameters return HTTP `422`. Missing configured reader services
return HTTP `503`.

The endpoint must use existing local HTTP read semantics. It does not require,
verify, mint, echo, or persist command authority tokens. It does not reserve
idempotency keys.

Unexpected query parameters may be ignored by normal FastAPI query binding, but
they must not be reflected in the response or used to alter source roots,
routing, provider selection, grants, runtime loading behavior, or output
shape.

## Response Shape

The response should mirror `PermissionDecisionInspectionResult` using the
existing HTTP snake_case style:

- `app_home`;
- `database_error`;
- `runtime_lifecycle_error`;
- `runtime_activation_error`;
- `runtime_failed_import_count`;
- `runtime_failed_entrypoint_count`;
- `runtime_failed_provider_validation_count`;
- `source_error_count`;
- `source_conflict_count`;
- `caller_plugin_id`;
- `capability_name`;
- `decision_available`;
- `allowed`;
- `reason`;
- `provider_status`;
- `provider_count`;
- `provider_id`;
- `provider_plugin_id`;
- `risk_class`;
- `caller_active`;
- `caller_declares_capability`.

The response must not include:

- raw permission grant rows;
- raw event payloads;
- provider request or response payloads;
- command authority tokens;
- idempotency keys;
- request headers;
- plugin source roots;
- runtime module names;
- handler names;
- local tracebacks;
- secret values.

## Placement

Follow the existing HTTP read-boundary layering:

```text
app/services/permissions/decision_queries.py
  existing ADR-027 transport-neutral query

app/server/permissions.py
  app composition adapter from service DTOs to HTTP projections

surfaces/http/contracts/permissions.py
  framework-neutral projection dataclasses and reader protocol

surfaces/http/schemas/permissions.py
  Pydantic response schema

surfaces/http/routes/permissions.py
  FastAPI inbound route

surfaces/http/contracts/services.py
  HttpServices reader slot

app/server/main.py
  server composition root wiring
```

The route can live in the existing permissions route file because this is a
permission read endpoint. Do not create a broader permission-management route
or service.

## Runtime And Source Behavior

The endpoint inherits ADR-027 runtime behavior.

The app-service query may perform diagnostic runtime loading because active
providers and active caller requirements are process-local runtime facts. It
must not:

- mount or start plugin runtime state;
- deliver `app.lifecycle.ready`;
- record runtime observations;
- call lifecycle hook handlers;
- invoke provider handlers;
- append events;
- persist active providers, active callers, or decisions.

HTTP must not expose source-root controls. The server's configured
`plugin_source_roots` are the only source roots used by the app/server adapter.

## Relationship To Admission And Preflight

This endpoint is not capability admission inspection and not invocation
preflight.

Permission decision inspection uses the conservative ADR-027 broker path. If
multiple active providers exist for the capability, the decision remains denied
as ambiguous. It does not accept `provider_id` and does not route.

Route-aware selected-provider admission remains the ADR-029 boundary.
Invocation preflight remains the ADR-038/ADR-044 boundary.

## Security And Privacy

The endpoint is read-only but security-sensitive.

It must not:

- grant permissions;
- revoke permissions;
- reactivate grants;
- mutate permission lifecycle state;
- append grant, revoke, audit, invocation, trace, request, or runtime events;
- reserve idempotency;
- create request envelopes;
- invoke provider handlers;
- route providers;
- accept provider payloads;
- inspect or expose plugin source root query parameters;
- change command authority behavior;
- add Web Shell UI or controls;
- create jobs, runs, or moves;
- touch settings or secrets.

Local HTTP remains constrained. Any future HTTP permission mutation needs a
separate ADR.

## Error Handling

The route should validate `caller_plugin_id` and `capability_name` as non-empty
unpadded query strings before calling the reader.

Unavailable local state is a successful diagnostic response, not an HTTP
exception. Missing databases should be reported in `database_error` and must
not initialize a home or create a database.

Implementation errors from missing service wiring should return bounded `503`
responses. Validation errors should return bounded `422` responses. The HTTP
surface must not expose tracebacks, locals, raw exceptions, or raw response
dumps.

## Testing

Add focused tests for:

1. HTTP projection mapping from `PermissionDecisionInspectionResult`.
2. `GET /api/v1/permission-decisions/inspect` returns an allowed low-risk
   provider/caller probe decision after normal install, enable, activate, and
   runtime load state.
3. High-risk permission-gate probe decision denies before grant and allows
   after CLI grant when using the normal lifecycle.
4. Missing database returns HTTP `200` with `decision_available: false` and
   `database_error: "database missing"` without creating a database.
5. Padded or empty query values return `422`.
6. Missing reader service returns `503`.
7. The endpoint appends no events, creates no envelopes, reserves no
   idempotency keys, records no traces, and invokes no providers.
8. Query parameters such as `plugin_source_root` and `provider_id` are not
   used as source controls, route selectors, or request-echo fields. Any
   returned `provider_id` remains derived from the ADR-027 diagnostic result,
   not from an ignored request parameter.

Add architecture guards for:

1. The permission decision HTTP route is `GET`-only.
2. No `POST`, `PUT`, `PATCH`, `DELETE`, or generic mutating API route exists
   for `/permission-decisions/inspect`.
3. The HTTP route imports only HTTP dependencies, contracts, and schemas, not
   app services, data-layer stores, kernel services, runtime loaders, or
   top-level plugins.
4. The HTTP contracts and schemas expose bounded projection fields only.
5. `shell/web` does not reference `/api/v1/permission-decisions/inspect` until
   a separate Web Shell read-boundary ADR exists.
6. No Web Shell permission grant, revoke, prompt, or decision-management
   controls are introduced.

## Out Of Scope

ADR-050 must not add:

- `POST`, `PUT`, `PATCH`, or `DELETE` permission decision routes;
- HTTP grant or revoke mutation;
- Web Shell permission decision UI;
- Web Shell grant or revoke controls;
- permission prompts;
- command authority changes;
- idempotency;
- request envelopes;
- capability invocation;
- provider routing;
- provider defaults;
- provider handler registration;
- new source plugins;
- plugin source root request controls;
- durable permission decision tables;
- background workers;
- settings or secrets work;
- sandboxing, marketplace trust, cloud sync, or frontend permission UX.

## Completion Criteria

ADR-050 design is ready for implementation planning when:

- the written spec is approved;
- the ADR explicitly chooses the read-only HTTP boundary;
- the planned implementation has no permission mutation or Web Shell work;
- test scope covers route behavior, projection behavior, no-mutation behavior,
  and architecture guards.
