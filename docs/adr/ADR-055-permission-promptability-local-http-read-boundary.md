# ADR-055: Permission Promptability Local HTTP Read Boundary

Date: 2026-06-27

## Status

Accepted

## Context

ADR-053 defined permission prompt and recovery vocabulary without adding prompt
behavior, persistence, HTTP routes, Web Shell controls, recovery, or mutation.
ADR-054 then added the first executable promptability projection for the fixed
permission-gated dogfood path:

```text
caller_plugin_id: ai.branespace.system.permission_gate_probe_caller
capability_name: system.permission_gate_probe.observe
requested_provider_id: none
source_surface: local_http
diagnostic_source: local_http_capability_invocation_preflight
```

ADR-054 exposed that projection only through a transport-neutral app-service
query and a trusted CLI diagnostic. It deliberately did not add local HTTP
promptability, Web Shell promptability display, prompt persistence, replay,
recovery, or permission mutation.

The next smallest step is to expose the same fixed diagnostic through a
constrained local HTTP read boundary. This follows the recent cadence:
transport-neutral query and CLI first, local HTTP read boundary second, and
Web Shell display only later through a separate ADR.

This boundary remains separate from permission prompts, prompt lifecycle
persistence, recovery commands, grant/revoke mutation, provider routing
expansion, capability invocation, Web Shell presentation, settings, secrets,
background workers, marketplace trust, cloud sync, and frontend permission UX.

## Options Considered

### Option A: Keep Promptability CLI/App-Only

Leave ADR-054 available only through the app service and trusted CLI.

This is the lowest-risk path, but it leaves future local clients without a
typed HTTP contract and increases pressure to infer promptability from adjacent
permission decision and preflight fields.

### Option B: Add Fixed Local HTTP Promptability Read Endpoint

Add one read-only local HTTP endpoint over the fixed ADR-054 projection.

This is the chosen option. It exposes the already proven promptability DTO
through the existing HTTP contract/schema/composition pattern, keeps the
subject fixed, requires existing local command authority, and preserves all
non-mutation guarantees.

### Option C: Add Web Shell Promptability Display Now

Display promptability in the Web Shell near the permission decision or
capability probe panels.

This is premature. A browser promptability display can look like a permission
prompt or recovery UX. It needs a separate presentation boundary after the
local HTTP contract exists.

### Option D: Add Recovery Or Grant Flow Now

Add CLI or browser recovery behavior that turns a promptable denial into a
grant, approval, retry, or replay.

This is rejected. Recovery is authority-bearing and needs separate user-intent,
authority, confusion-resistance, audit, and replay semantics. Promptability is
diagnostic, not authority.

### Option E: Add Generic Promptability Inspector

Let HTTP callers choose caller plugin id, capability name, provider id, risk
class, source surface, payload, or source roots.

This is rejected. ADR-054 intentionally fixed the subject. Generic
promptability would create provider routing, request validation, source-root,
payload privacy, and permission UX pressure before fixed dogfood paths have
fully proven the model.

## Decision

Use Option B.

Add a read-only local HTTP endpoint:

```text
GET /api/v1/permission-promptability/system-gate
```

The endpoint returns the fixed ADR-054 promptability projection for the first
permission-gated dogfood path. It accepts no query parameters that alter the
subject. The server composition root supplies configured plugin source roots,
as it does for existing runtime-aware diagnostics.

The endpoint requires the existing local HTTP command authority verifier. This
does not make the endpoint a command. It is still read-only, but the diagnostic
is sensitive enough to require the same local trust boundary as the fixed
local HTTP preflight read.

## HTTP Semantics

For valid authorized requests, the endpoint returns HTTP `200` for all
diagnostic states:

- promptable;
- not promptable;
- missing database diagnostic;
- runtime or source diagnostic unavailability;
- grant-read diagnostic unavailability; and
- incomplete selected-provider metadata.

Unauthorized requests return HTTP `401` with a bounded reason from the existing
authority verifier. Missing verifier or reader wiring returns HTTP `503`.

The endpoint defines no subject query parameters. Unexpected query parameters
may be ignored by FastAPI's normal binding, but they must not be reflected in
the response or used to alter source roots, caller, capability, provider, risk
class, command origin, payload, grant state, runtime loading, or output shape.

The endpoint must not mint, redeem, echo, persist, or display authority tokens.
It must not use or require idempotency keys.

## Response Shape

The HTTP response mirrors `PermissionPromptabilityInspectionResult` using the
existing HTTP snake_case style:

- `app_home`;
- `source_surface`;
- `diagnostic_source`;
- `caller_plugin_id`;
- `capability_name`;
- `requested_provider_id`;
- `selected_provider_id`;
- `selected_provider_plugin_id`;
- `selected_capability_name`;
- `selected_risk_class`;
- `preflight_state`;
- `preflight_reason`;
- `admission_state`;
- `admission_reason`;
- `permission_allowed`;
- `permission_reason`;
- `caller_active`;
- `caller_declares_capability`;
- `handler_ready`;
- `effective_grant_state`;
- `promptability`;
- `promptability_reason`;
- `missing_subject_facts`;
- `database_error`;
- `grant_read_error`;
- `runtime_lifecycle_error`;
- `runtime_activation_error`;
- `runtime_failed_import_count`;
- `runtime_failed_entrypoint_count`;
- `runtime_failed_provider_validation_count`;
- `source_error_count`; and
- `source_conflict_count`.

`promptability` is only `promptable` or `not_promptable`.

`effective_grant_state` is only `active`, `revoked`, `absent`, `unavailable`,
or `unknown`.

The response must not include raw permission grant rows, raw event payloads,
raw request payloads, provider request or response payloads, command authority
tokens, idempotency keys, request headers, plugin source roots, runtime module
names, handler names, tracebacks, local source paths, database internals,
settings values, or secret values.

## Placement

Follow the existing HTTP read-boundary layering:

```text
app/services/permissions/promptability_queries.py
  existing ADR-054 transport-neutral promptability query

app/server/permissions.py
  app composition adapter from service DTO to HTTP projection

surfaces/http/contracts/permissions.py
  framework-neutral projection dataclass and reader protocol

surfaces/http/schemas/permissions.py
  Pydantic response schema

surfaces/http/routes/permissions.py
  FastAPI inbound route

surfaces/http/contracts/services.py
  HttpServices reader slot

app/server/main.py
  server composition root wiring
```

The route lives in the existing permissions route file because this is a
permission read endpoint. Do not create a permission prompt route package,
permission management service, or generic prompt subsystem.

## Runtime And Source Behavior

The endpoint inherits ADR-054 behavior. The app-service query may run the
existing diagnostic local HTTP preflight path and read effective grant
lifecycle state. It may perform diagnostic runtime loading exactly as the
accepted preflight query does.

It must not:

- mount or start plugin runtime state;
- deliver `app.lifecycle.ready`;
- record runtime observations;
- call lifecycle hook handlers;
- invoke provider handlers;
- append events;
- append prompt events;
- append invocation traces; or
- persist active providers, callers, decisions, or promptability results.

HTTP must not expose source-root controls. The server-configured
`plugin_source_roots` are the only plugin source roots used by the app/server
adapter.

## Relationship To Existing Diagnostics

This endpoint is not permission decision inspection. ADR-050 remains the direct
broker decision read boundary.

This endpoint is not local HTTP capability invocation preflight. ADR-044
remains the route-aware preflight read boundary.

This endpoint is not a prompt lifecycle API. ADR-053's conceptual prompt states
remain vocabulary only unless a later ADR defines persistence or presentation.

This endpoint is a fixed derived projection over existing facts. It does not
become a new permission system and it does not authorize recovery.

## Security And Privacy

The endpoint is read-only but security-sensitive.

It must not:

- grant permission;
- revoke permission;
- reactivate grants;
- approve a request;
- create a prompt;
- persist prompt state;
- retry or replay a denied request;
- mutate permission lifecycle state;
- append grant, revoke, audit, invocation, trace, prompt, request, or runtime
  events;
- reserve idempotency;
- create request envelopes;
- invoke provider handlers;
- route providers based on request input;
- accept provider payloads;
- inspect or expose plugin source root query parameters;
- change command authority behavior;
- add Web Shell UI or controls;
- create jobs, runs, moves, branes, or relations; or
- touch settings or secrets.

Promptability remains diagnostic only. A `promptable` result means only that
the fixed denial can be explained as recoverable through a separately designed
authority path. It does not grant permission, imply browser grant authority, or
make the denied request replayable.

## Error Handling

Unavailable local state is a successful diagnostic response, not an HTTP
exception. Missing databases should be reported in `database_error` and must
not initialize a home or create a database.

Grant-read errors should be reported in `grant_read_error` and should produce
`promptability: not_promptable` with diagnostic-unavailable semantics, matching
ADR-054.

Missing service wiring should return bounded `503` responses. Authorization
failures should return bounded `401` responses. The HTTP surface must not
expose tracebacks, locals, raw exceptions, raw response bodies, source paths,
authority tokens, or request metadata.

## Architecture Guards

Architecture tests must guard that:

1. ADR-055 exists and records the accepted local HTTP read boundary.
2. The promptability HTTP route is `GET`-only.
3. No `POST`, `PUT`, `PATCH`, `DELETE`, or generic mutating route exists for
   promptability, prompts, recovery, grant, or revoke behavior.
4. The promptability route imports only HTTP dependencies, contracts, schemas,
   and authority verification dependencies; it does not import app services,
   data-layer stores, kernel mutation services, runtime loaders, or top-level
   plugins.
5. The HTTP contracts and schemas expose bounded projection fields only.
6. The route does not consume request-selected caller, capability, provider,
   payload, risk, actor, source-root, or idempotency controls.
7. The Web Shell does not reference the promptability endpoint until a separate
   Web Shell read-boundary ADR exists.
8. Existing Web Shell guards continue to forbid grant, revoke, prompt,
   approve, recovery, replay, provider selector, caller/capability input,
   source-root, payload editor, browser storage, and promptability controls.

## Consequences

Positive consequences:

- Local HTTP clients get a typed fixed promptability diagnostic.
- The HTTP surface reuses the proven ADR-054 app-service projection instead of
  duplicating promptability classification.
- Future Web Shell display can build on a stable read contract.
- Promptability remains diagnostic and non-authoritative.

Tradeoffs:

- The HTTP API surface grows by one read-only sensitive endpoint.
- The endpoint needs local command authority even though it is not a mutation.
- Architecture guards must distinguish allowed fixed HTTP promptability from
  still-forbidden prompt, recovery, and Web Shell behavior.

## Non-Goals

This ADR does not add:

- HTTP grant mutation;
- HTTP revoke mutation;
- HTTP prompt creation or recovery mutation;
- Web Shell promptability display;
- Web Shell prompt, approve, grant, revoke, or recovery controls;
- generic promptability inspection;
- caller, capability, provider, payload, risk, actor, or source-root request
  controls;
- command retry or replay;
- idempotency;
- request envelopes;
- capability invocation;
- provider routing changes;
- provider defaults or preferences;
- new source plugins;
- durable prompt tables;
- prompt presentation or resolution events;
- database migrations;
- background workers;
- settings or secrets work;
- sandboxing, marketplace trust, cloud sync, or frontend permission UX.

## Acceptance Criteria

1. `GET /api/v1/permission-promptability/system-gate` returns the fixed
   ADR-054 promptability projection.
2. The endpoint requires existing local HTTP command authority and returns
   bounded `401` responses before storage or query validation when authority is
   missing or invalid.
3. The endpoint returns `promptable` before a grant for the fixed permission
   gate dogfood path.
4. The endpoint returns `not_promptable` with effective grant state `active`
   after a grant.
5. The endpoint returns `promptable` with effective grant state `revoked`
   after revoke.
6. Missing databases and grant-read errors return bounded non-promptable
   diagnostics without creating homes or databases.
7. Source-only or incomplete selected-provider metadata returns
   `not_promptable` with bounded missing subject facts.
8. Request query parameters cannot alter caller, capability, provider, risk,
   source roots, payload, actor, command origin, or output shape.
9. The endpoint appends no events, creates no envelopes, reserves no
   idempotency keys, records no traces, invokes no providers, creates no prompt
   events, and mutates no plugin lifecycle state.
10. No Web Shell promptability display, prompt controls, recovery controls, or
    permission mutation controls are added.
