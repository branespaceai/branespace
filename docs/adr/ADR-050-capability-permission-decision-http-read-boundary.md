# ADR-050: Capability Permission Decision HTTP Read Boundary

Date: 2026-06-26

## Status

Accepted

## Context

ADR-027 added a transport-neutral app-service query and CLI diagnostic for
capability permission decisions:

```text
Would this active caller currently be allowed to request this active capability?
```

That query composes runtime-loaded active provider descriptors, active caller
requirements, active durable permission grants, and `PermissionBroker` without
provider routing or provider invocation.

ADR-029 later added route-aware capability admission inspection. ADR-038 and
ADR-044 then exposed invocation preflight over HTTP, including command
admission, route selection, selected-provider permission admission, and handler
readiness. That preflight endpoint is intentionally invocation-shaped.

There is still no direct local HTTP read boundary for the smaller ADR-027
permission decision result. Local HTTP clients can inspect grants, grant audit
history, invocation traces, and invocation preflight, but cannot directly ask
for the conservative permission broker decision.

This ADR remains separate from:

- permission grant or revoke mutation;
- HTTP permission mutation;
- Web Shell permission decision UI;
- Web Shell grant or revoke controls;
- permission prompts;
- provider routing or invocation;
- command authority changes;
- idempotency;
- request envelopes;
- capability invocation traces;
- plugin source root controls;
- settings, secrets, sandboxing, marketplace trust, and cloud sync.

## Options Considered

### Option A: Keep Permission Decisions CLI/App-Only

Leave ADR-027 available only through the app service and CLI.

This keeps HTTP unchanged, but it makes a proven permission diagnostic less
available than adjacent read models that already have local HTTP boundaries.

### Option B: Add Read-Only HTTP Permission Decision Inspection

Add a typed local HTTP `GET` endpoint over the existing ADR-027 app-service
query.

This follows the established read-boundary pattern: the app-service query
remains transport-neutral, `app/server` adapts it to framework-neutral
projections, and `surfaces/http` owns schemas and inbound route binding.

### Option C: Use Invocation Preflight As The Permission Decision API

Tell local HTTP clients to call capability invocation preflight and read its
permission/admission fields.

This conflates separate boundaries. Invocation preflight includes command
admission, route selection, handler readiness, and invocation-specific states.
Permission decision inspection should stay a smaller ADR-027 diagnostic.

### Option D: Add Web Shell Permission Decision UI Now

Expose the permission decision result in the Web Shell together with HTTP.

This is premature. The current project cadence is transport-neutral query,
HTTP read boundary, then Web Shell read boundary. Browser presentation should
have a separate ADR after this HTTP contract exists.

## Decision

Use Option B.

Add a read-only endpoint:

```text
GET /api/v1/permission-decisions/inspect
```

Required query parameters:

- `caller_plugin_id`;
- `capability_name`.

The endpoint adapts the existing ADR-027 app-service query:

```python
inspect_permission_decision(
    *,
    home: Path | None,
    caller_plugin_id: str,
    capability_name: str,
    plugin_source_roots: Iterable[Path] = (),
) -> PermissionDecisionInspectionResult
```

The server composition root supplies configured plugin source roots. HTTP
requests must not accept or use `plugin_source_root`, `plugin_source_roots`,
`source_root`, or `source_roots` as source controls.

The endpoint does not accept `provider_id`. Permission decision inspection
uses ADR-027's conservative broker path, so multiple active providers still
deny as ambiguous. Route-aware selected-provider admission remains ADR-029,
and invocation preflight remains ADR-038/ADR-044.

## HTTP Semantics

The endpoint returns HTTP `200` for valid diagnostic results:

- allowed permission decision;
- denied permission decision;
- unavailable decision, such as a missing database or runtime diagnostic
  unavailability.

Invalid query parameters return HTTP `422`. Missing configured reader services
return HTTP `503`.

The endpoint does not require, verify, mint, echo, or persist command authority
tokens. It does not reserve idempotency keys.

Unexpected query parameters may be ignored by normal FastAPI query binding, but
they must not be reflected in the response or used to alter source roots,
routing, provider selection, grants, runtime loading behavior, or output shape.

## Response Shape

The response mirrors `PermissionDecisionInspectionResult` using the existing
HTTP snake_case style:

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

The response must not include raw permission grant rows, raw event payloads,
provider request or response payloads, command authority tokens, idempotency
keys, request headers, plugin source roots, runtime module names, handler
names, tracebacks, or secret values.

## Runtime Behavior

The endpoint inherits ADR-027 runtime behavior. The app-service query may load
diagnostic runtime provider descriptors because active providers and caller
requirements are process-local runtime facts.

It must not:

- mount or start plugin runtime state;
- deliver `app.lifecycle.ready`;
- record runtime observations;
- call lifecycle hook handlers;
- invoke provider handlers;
- append events;
- persist active providers, active callers, or decisions.

## Security And Privacy

The endpoint is read-only but security-sensitive.

It must not grant permissions, revoke permissions, reactivate grants, append
events, reserve idempotency, create request envelopes, invoke provider
handlers, route providers, accept provider payloads, create jobs/runs/moves,
touch settings or secrets, or add Web Shell UI.

Local HTTP remains constrained. Any future HTTP permission mutation requires a
separate ADR.

## Consequences

Local HTTP clients get a direct typed diagnostic for the ADR-027 permission
decision boundary.

The system keeps permission decisions, route-aware admission, and invocation
preflight as separate boundaries.

Web Shell permission decision display remains future work and should be
designed separately.
