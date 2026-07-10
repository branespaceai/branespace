# ADR-038: Capability Invocation Preflight HTTP Inspection Boundary

Date: 2026-06-23

## Status

Accepted

Amended on 2026-07-10: HTTP inspection must consume an already-mounted,
sanitized runtime snapshot and must not import or execute plugin code. Earlier
wording that permitted diagnostic runtime loading from server-configured source
roots is superseded.

Amended by ADR-116: the read-only `local.cli`-subject generic capability
preflight reports `command_denied` for `agent.run` before mounted-runtime
access, routing, grant reads, or handler inspection. It is not an agent-run
preflight.

## Context

ADR-030 introduced a command-aware, read-only capability invocation preflight
diagnostic. ADR-032 made that preflight handler-aware. ADR-034 then added the
first trusted local CLI provider invocation path. ADR-035 through ADR-037 made
eligible invocation outcomes durably traceable and inspectable through CLI and
HTTP.

The local HTTP surface can now inspect completed invocation traces:

```http
GET /api/v1/capability-invocations/traces
```

However, HTTP still cannot inspect the pre-execution diagnostic that answers:

```text
For this caller and requested capability, would the currently trusted local
invocation composition path pass command admission, provider routing,
selected-provider permission admission, and handler readiness?
```

That diagnostic is useful to future local shells and developer tooling, but it
must not become provider invocation over HTTP. HTTP mutation remains out of
scope until command policy, browser authority, idempotency, CSRF, payload
transport, and response semantics are designed explicitly.

The subtle design question is command origin. Existing invocation preflight is
command-aware and currently only allows:

```text
local.cli
```

If an HTTP route supplies a future HTTP origin such as `local.http`, current
preflight will correctly short-circuit as `command_denied` and will not inspect
routing or permissions. That is safe but not very useful. If the HTTP route
supplies `local.cli`, the route becomes a read-only HTTP view of the trusted
local CLI invocation path, not a claim that HTTP invocation is allowed.

## Definitions

A **capability invocation preflight HTTP inspection** is a read-only HTTP view
over the existing ADR-030/ADR-032 invocation preflight app-service result.

A **preflight subject origin** is the command origin being inspected. In this
ADR the subject origin is fixed by app/server composition to:

```text
local.cli
```

The endpoint reports that subject origin in the response. Clients must not
interpret `command_allowed: true` as authorization for HTTP invocation.

## Options Considered

### Option A: Keep Invocation Preflight CLI-Only

Do not add an HTTP preflight endpoint. Users and future shells can inspect only
completed traces over HTTP.

This avoids a new HTTP route, but it leaves the future shell unable to inspect
the safer pre-execution diagnostic without shelling out to the CLI or waiting
for HTTP mutation design.

### Option B: Add Read-Only HTTP View Of Trusted Local CLI Preflight

Expose the existing invocation preflight read model through:

```http
GET /api/v1/capability-invocations/preflight
```

The route accepts caller, capability, and optional provider identifiers. It
does not accept command origin, payloads, plugin source roots, runtime controls,
or mutation controls. The app/server reader supplies the trusted subject origin
`local.cli` and an already-mounted, sanitized runtime snapshot.

This provides useful route/admission/handler readiness diagnostics while
keeping HTTP read-only. The response explicitly includes `command_origin:
local.cli`, and the ADR states that this is not HTTP invocation readiness.

### Option C: Add HTTP-Origin Preflight That Always Denies Today

Expose the same endpoint, but app/server supplies an HTTP subject origin such
as `local.http`. Under current command policy, the result is
`command_denied`.

This is the strictest authority model, but it provides little diagnostic value
until a separate HTTP mutation ADR exists. It also does not advance the future
shell's need to understand current route/admission/handler readiness.

### Option D: Add Route/Admission/Handler HTTP Inspection Without Command Admission

Expose provider routing, selected-provider permission admission, and handler
readiness over HTTP without invoking the command-aware preflight boundary.

This would be useful, but it weakens the ADR-030 architecture by encouraging
clients to reason about invocation readiness without the outer command gate.

## Decision

Use Option B.

Add a read-only HTTP endpoint:

```http
GET /api/v1/capability-invocations/preflight
```

The endpoint is a typed HTTP view of the existing command-aware, handler-aware
invocation preflight result for the trusted local CLI subject origin.

The HTTP route must not:

- invoke providers;
- prepare request envelopes;
- validate or accept caller payloads;
- append invocation trace events;
- append any other events;
- mutate plugin lifecycle;
- mutate permission grants;
- start jobs, runs, moves, workers, leases, or retries;
- add migrations or projection tables;
- expose handler callables, handler names, module names, source paths,
  tracebacks, locals, provider exception messages, or raw secrets.

The endpoint must also not accept:

- `command_origin`;
- `payload_json`;
- `plugin_source_root`;
- `runtime` controls;
- lifecycle controls;
- trace-writing controls.

## HTTP Shape

The first endpoint is:

```http
GET /api/v1/capability-invocations/preflight
```

Query parameters:

- `caller_plugin_id`: required non-empty, unpadded string;
- `capability_name`: required non-empty, unpadded string;
- `provider_id`: optional non-empty, unpadded string.

The route returns `200 OK` for successful inspections, including:

- `ready`;
- `handler_missing`;
- `command_denied`;
- `not_routed`;
- `admission_denied`;
- `unavailable`.

Missing or unreadable databases remain inspection results, not HTTP service
failures, when command admission allows the preflight to reach local state.

Invalid query parameters use HTTP validation errors and must not trigger
runtime loading, provider routing, grant reads, or other deeper inspection
work.

The route returns `503` only when the preflight reader service is not
configured, matching existing HTTP route patterns.

## Response Shape

The response mirrors the transport-neutral preflight result and includes:

- `app_home`;
- `command_name`;
- `command_origin`;
- `command_allowed`;
- `command_reason`;
- `caller_plugin_id`;
- `capability_name`;
- `requested_provider_id`;
- `preflight_state`;
- `preflight_reason`;
- `admission_state`;
- `admission_reason`;
- `database_error`;
- `grant_read_error`;
- `runtime_lifecycle_error`;
- `runtime_activation_error`;
- `runtime_failed_import_count`;
- `runtime_failed_entrypoint_count`;
- `runtime_failed_provider_validation_count`;
- `source_error_count`;
- `source_conflict_count`;
- `route_state`;
- `route_reason`;
- `provider_count`;
- `provider_omitted_count`;
- `selected_provider_id`;
- `selected_provider_plugin_id`;
- `selected_capability_name`;
- `selected_risk_class`;
- `permission_allowed`;
- `permission_reason`;
- `caller_active`;
- `caller_declares_capability`;
- `provider_handler_count`;
- `selected_provider_handler_registered`;
- `handler_ready`;
- bounded provider diagnostics.

Each provider diagnostic includes only:

- `provider_id`;
- `provider_plugin_id`;
- `capability_name`;
- `risk_class`;
- `handler_registered`.

The response must not include provider handler identifiers, handler callables,
function names, module names, source paths, tracebacks, locals, payloads,
provider response data, permission grant rows, raw event payloads, or secrets.

## Composition

The HTTP boundary should follow the existing ADR-037 pattern:

```text
app-service query
-> app/server reader adapter
-> surfaces/http contract protocol
-> surfaces/http route
-> surfaces/http response schema
```

Expected placement:

```text
branespace/app/server/capability_invocation_preflights.py
branespace/surfaces/http/contracts/capability_invocation_preflights.py
branespace/surfaces/http/routes/capability_invocation_preflights.py
branespace/surfaces/http/schemas/capability_invocation_preflights.py
```

`HttpServices` gains an optional reader protocol field.

`app/server` wires the reader with:

- configured `app_home`;
- an already-mounted, sanitized runtime snapshot containing no callables; and
- fixed subject command origin `local.cli`.

The app/server adapter delegates to:

```python
inspect_capability_invocation_preflight(
    home=app_home,
    caller_plugin_id=...,
    capability_name=...,
    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    provider_id=...,
    runtime_snapshot=mounted_runtime_snapshot,
)
```

The original implementation discussion allowed a narrow diagnostic runtime
load here. That allowance is superseded. If no mounted sanitized snapshot is
available, the read reports bounded unavailability; it does not scan source
roots, import plugin modules, execute entrypoints, or reconstruct active
runtime state. Do not expose runtime callables, handler references, or plugin
modules through HTTP contracts.

## Relationship To HTTP Invocation

This ADR does not add HTTP invocation.

`command_allowed: true` means only that the inspected subject origin
`local.cli` is command-admitted for the future invocation command. It does not
grant browser or HTTP authority. A future HTTP invocation ADR must define a
separate command origin, authority model, CSRF/idempotency rules, payload
handling, response semantics, and mutation policy.

## Relationship To Runtime Loading

The endpoint may reuse the existing preflight app-service behavior, which can
perform process-local diagnostic runtime loading through app-service
composition. The HTTP route itself must not import runtime loaders or plugin
modules directly.

The endpoint must not mount runtime, deliver lifecycle signals, start
lifecycle hooks, record runtime observations, or invoke provider handlers.

Read-only HTTP inspection must not append observation or invocation events.

## Testing Requirements

Tests should prove:

1. A ready local CLI preflight can be inspected through HTTP when the existing
   plugin/capability chain is installed, enabled, activated, loaded, granted,
   and handler-ready.
2. `handler_missing`, `not_routed`, `admission_denied`, and `unavailable`
   states map to typed HTTP responses without route crashes.
3. Missing database returns `200 OK` with an unavailable diagnostic and does
   not create a home or database.
4. The endpoint rejects empty or padded identifiers before deeper inspection.
5. The endpoint does not accept `command_origin`; unknown query parameters such
   as `command_origin`, `payload_json`, or `plugin_source_root` have no effect.
6. The response always reports `command_origin: local.cli`.
7. The endpoint does not append events.
8. The endpoint does not invoke provider handlers.
9. The endpoint does not deliver lifecycle signals or record runtime
   observations.
10. HTTP schemas and routes expose no handler callables, handler names, module
    names, source paths, tracebacks, payloads, provider response data, or raw
    secrets.
11. Architecture tests keep `surfaces/http` decoupled from app services,
    data-layer code, bootstrap code, runtime loaders, and plugins.

## Consequences

The future shell gains a safe typed diagnostic for the currently trusted local
invocation path before any HTTP command boundary exists.

The response remains explicit enough that clients cannot honestly mistake it
for HTTP invocation readiness: the inspected command origin is visible and
fixed.

The project still needs a later ADR before HTTP can invoke providers.
