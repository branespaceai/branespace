# Permission Promptability Read Projection Boundary Design

Date: 2026-06-27

## Context

ADR-045 introduced the first first-party high-risk permission-gated dogfood
path. ADR-046 added durable grant revocation. ADR-047 through ADR-049 made
grant history inspectable. ADR-050 and ADR-051 made the current permission
decision visible through local HTTP and the Web Shell. ADR-052 made fixed
local HTTP preflight diagnostics visible in the Web Shell. ADR-053 then defined
permission prompt and recovery vocabulary without adding prompt behavior,
mutation, persistence, HTTP prompt routes, or browser controls.

After ADR-053 the system has the words `promptable` and `not_promptable`, but
there is no bounded projection that computes those states for the first
permission-gated dogfood path. Direct permission decision and preflight
diagnostics remain useful, but they still leave promptability as a human
interpretation rather than a narrow system-owned read model.

The next small step is to implement a read-only promptability projection for
the fixed permission-gated dogfood subject. This should establish the derived
facts and conservative classification rules before any HTTP prompt endpoint,
Web Shell display, recovery command, prompt persistence, or grant/revoke UI is
considered.

## Goals

1. Add a transport-neutral promptability read projection for the first
   permission-gated dogfood path.
2. Keep the projection fixed to:
   - caller plugin id:
     `ai.branespace.system.permission_gate_probe_caller`;
   - capability: `system.permission_gate_probe.observe`; and
   - provider selection through the existing route-aware preflight path.
3. Derive promptability from existing bounded permission, grant lifecycle,
   admission, and local HTTP preflight facts.
4. Expose the projection through trusted CLI inspection only, not through local
   HTTP or the Web Shell.
5. Preserve ADR-035 trusted CLI denial tracing and ADR-045 local HTTP denied
   invocation non-mutation.
6. Add tests and architecture guards proving the projection is read-only,
   fixed-subject, non-authoritative, and does not create prompt events.

## Non-Goals

This design does not add:

- HTTP promptability routes;
- HTTP grant or revoke mutation;
- Web Shell promptability display;
- Web Shell prompt, approve, grant, revoke, or recovery controls;
- prompt presentation state;
- prompt persistence or prompt lifecycle events;
- automatic replay after a grant;
- command retry or recovery commands;
- provider selectors;
- caller, capability, source-root, or payload controls;
- database migrations;
- new grant lifecycle semantics;
- provider routing expansion;
- provider invocation;
- idempotency reservation;
- request envelopes;
- invocation traces for local HTTP denied requests;
- browser storage;
- background workers;
- settings or secrets behavior;
- sandboxing;
- marketplace or trust scoring;
- cloud sync; or
- plugin-provided frontend surfaces.

## Options Considered

### Option A: Keep ADR-053 Conceptual Only

Do not implement promptability yet. Continue to rely on permission decision,
grant audit, and preflight diagnostics.

This keeps code unchanged, but it leaves promptability as prose only. The next
UI or CLI recovery design would have to decide classification rules while also
designing presentation or authority, which is exactly the coupling ADR-053
tried to avoid.

### Option B: Add A Fixed App-Service And Trusted CLI Read Projection

Add a small transport-neutral app-service query that computes promptability for
the fixed first-party permission gate probe subject. Add a trusted CLI
diagnostic that displays the bounded result. Do not add HTTP or Web Shell
surfaces.

This is the recommended option. It creates the first executable promptability
model without increasing browser or HTTP authority. It follows the earlier
cadence where transport-neutral diagnostics are proven before local HTTP and
Web Shell read boundaries are added.

### Option C: Add A Local HTTP Promptability Endpoint Now

Expose promptability through a read-only local HTTP endpoint in the same ADR.

This is safe in principle but premature. Route naming, authority requirements,
allowed subject controls, and future Web Shell presentation should be designed
after the app-service projection shape is proven. Keeping HTTP out of this ADR
also keeps ADR-053's browser prompt/recovery boundary intact.

### Option D: Add Web Shell Promptability Display Now

Show promptability in the Web Shell, likely near the permission decision or
capability probe panels.

This is rejected for now. Browser promptability display can easily look like a
permission prompt or recovery flow. It needs a separate presentation boundary
after the read projection and, likely, after the HTTP read boundary.

### Option E: Add CLI Recovery Commands Now

Add a CLI flow that reads promptability and then grants the required
permission.

This is rejected. Recovery is authority-bearing even when the final grant uses
the existing grant lifecycle command. Promptability should first be observable
without combining read diagnostics and mutation.

## Recommended Approach

Use Option B.

Add a read-only promptability inspection query under the existing permissions
application-service area. The query should compose existing read paths:

1. run local HTTP capability invocation preflight for the fixed permission gate
   probe caller and capability;
2. read the effective grant lifecycle state for the selected caller,
   capability, and risk class; and
3. classify the bounded facts as `promptable` or `not_promptable`.

The query should not create a second permission system. Grant and revoke events
remain the durable source of truth. Admission and preflight remain the source
of route-aware invocation readiness. Promptability is a conservative
projection over those existing facts.

## Fixed Promptability Subject

The first projection is intentionally not generic. It inspects only the
repo-local permission gate dogfood subject:

```text
caller_plugin_id: ai.branespace.system.permission_gate_probe_caller
capability_name: system.permission_gate_probe.observe
requested_provider_id: none
command_origin: local_http
diagnostic_source: local_http_capability_invocation_preflight
```

The implementation may define these fixed identifiers in the app-service query
module or another non-kernel application-service module. It must not import
from top-level `plugins/` or from plugin runtime source files.

Generic promptability inspection, request-selected callers, request-selected
capabilities, request-selected providers, and source-root controls remain out
of scope.

## Promptability Classification

The projection returns `promptable` only when all of these are true:

1. local HTTP command preflight is command-allowed;
2. preflight state is `admission_denied`;
3. admission state is `denied`;
4. permission decision in the preflight is explicitly denied;
5. caller plugin id and capability name match the fixed dogfood subject;
6. caller is active;
7. caller declares the required capability;
8. selected provider id is known;
9. selected provider plugin id is known;
10. selected capability name is known;
11. selected risk class is known and is `high`;
12. denial reason is a bounded system-produced permission or admission reason;
13. effective grant state for the selected caller/capability/risk tuple is
    `absent` or `revoked`; and
14. no raw request payload, secret, request header, idempotency key, provider
    payload, source root, event JSON, traceback, or plugin internals are needed
    to explain the result.

The projection returns `not_promptable` for every other state. Examples:

- the request is already admitted or ready after an active grant;
- the selected provider has no handler but permission is already admitted;
- command admission is denied;
- route selection is unavailable or ambiguous;
- the database or grant store is unavailable;
- runtime loading or activation diagnostics are unavailable;
- selected provider metadata is incomplete;
- caller activation or declared capability facts are false;
- the selected risk class is not `high`;
- the denial is not permission-related; or
- the system would need raw request data to explain the result.

Promptability must be conservative. If classification is uncertain, return
`not_promptable` with a bounded reason.

## Effective Grant State

The projection should include a bounded effective grant state:

- `active`: a matching active grant exists;
- `revoked`: a matching grant exists but is revoked;
- `absent`: no matching grant exists;
- `unavailable`: grant state could not be read safely; or
- `unknown`: selected risk class or required matching facts are missing.

`active` must make the result `not_promptable`, because permission recovery is
not needed. `revoked` and `absent` may be `promptable` only when the preflight
denial and all required subject facts are otherwise trustworthy.
`unavailable` and `unknown` must be `not_promptable`.

The projection must not expose raw grant rows, grant timestamps, actor ids, or
event payloads. Grant audit and grant list inspection remain their own read
boundaries.

## Result Shape

The app-service DTO should expose only bounded diagnostic fields:

- `app_home`;
- `source_surface`, fixed to `local_http`;
- `diagnostic_source`, fixed to
  `local_http_capability_invocation_preflight`;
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

`promptability` is one of:

- `promptable`;
- `not_promptable`.

`promptability_reason` should be a bounded string produced by the service, such
as:

- `permission grant required for selected high-risk provider`;
- `permission already admitted`;
- `request is not permission-denied`;
- `selected provider metadata unavailable`;
- `effective grant state unavailable`;
- `caller is not active`;
- `caller does not declare capability`; or
- `diagnostic unavailable`.

`missing_subject_facts` should be a tuple of bounded identifiers such as
`selected_provider_id`, `selected_risk_class`, or `effective_grant_state`. It
must never include raw values from request payloads, headers, source roots, or
event JSON.

## Trusted CLI Diagnostic

Add a read-only CLI diagnostic for the fixed promptability subject. The command
name can follow the existing CLI grouping style, for example:

```sh
python -m branespace permission-prompts inspect-system-gate \
  --home /path/to/home \
  --plugin-source-root plugins
```

The command must not accept request-selected caller, capability, provider,
payload, prompt id, event id, request envelope id, idempotency key, grant,
revoke, recovery, or source-root controls that alter the fixed promptability
subject. The existing `--home` and `--plugin-source-root` arguments are allowed
because the CLI diagnostic needs the same local runtime context as other
trusted developer diagnostics.

The CLI output should show the bounded result. It must not print raw grant
rows, raw event JSON, request payloads, provider payloads, source roots,
headers, command authority tokens, idempotency keys, tracebacks, or secret
values.

The CLI diagnostic is a read, not a recovery flow. It must not call
`grant_permission`, `revoke_permission`, local HTTP invocation, idempotency
reservation, request-envelope creation, trace append, prompt event append, or
provider handlers.

## Package Boundaries

- `branespace/app/services/permissions` may own the promptability DTO and
  query because this is transport-neutral application composition over
  permission, grant lifecycle, and preflight reads.
- `branespace/app/cli` may format the trusted local CLI diagnostic.
- `branespace/data_layer` remains the only owner of SQL and SQLite access.
- `branespace/kernel` should not change unless implementation discovers a
  missing abstract permission value that cannot be represented at the app
  layer.
- `branespace/app/server`, `branespace/surfaces/http`, and `shell/web` should
  not change except for architecture tests that preserve the no-HTTP and no-Web
  Shell promptability boundary.
- top-level `plugins/` remains a source catalog and must not become a Python
  package or direct import target.

## Read-Only And Non-Mutation Rules

The promptability projection and CLI diagnostic must not:

- grant permission;
- revoke permission;
- approve a request;
- retry or replay a denied request;
- invoke a provider handler;
- reserve idempotency;
- create a request envelope;
- append a capability invocation trace;
- append a prompt event;
- append a permission grant event;
- append a permission revoke event;
- mutate plugin lifecycle state;
- activate plugins;
- load provider handlers outside existing diagnostic runtime loading;
- mount or start plugin runtime state;
- deliver lifecycle ready signals;
- mutate settings, secrets, jobs, runs, moves, branes, relations, or objects;
- create a database migration; or
- write browser or local prompt storage.

Existing trusted CLI denied invocation behavior remains governed by ADR-035.
Existing local HTTP denied invocation behavior remains governed by ADR-045 and
must still deny before idempotency, request envelopes, provider invocation,
trace append, prompt event append, or any other event append.

## Error Handling

Invalid fixed constants should be treated as programmer errors in tests, not as
user input errors. Missing or uninitialized local homes should return a
diagnostic result with `promptability` set to `not_promptable` and a bounded
database error. Runtime lifecycle, activation, import, entrypoint, provider
validation, source, route, and grant-read failures should similarly return a
bounded non-promptable diagnostic.

The CLI should return successfully for a well-formed diagnostic result even
when the result is `not_promptable` or unavailable, matching the inspection
style used by existing read diagnostics. CLI argument validation errors should
continue to use normal CLI parse failures.

## Tests

Focused implementation tests should cover:

1. before a grant, the fixed permission gate probe result is `promptable`;
2. before a grant, selected provider metadata and selected risk class are
   present and high-risk;
3. before a grant, the provider handler is not invoked;
4. before a grant, no idempotency reservation, request envelope, invocation
   trace, prompt event, grant event, revoke event, or other event append occurs;
5. after a CLI grant, the result is `not_promptable` with effective grant state
   `active`;
6. after a revoke, the result is `promptable` with effective grant state
   `revoked`;
7. missing database or runtime diagnostic unavailability returns
   `not_promptable`;
8. selected provider metadata gaps return `not_promptable` with bounded missing
   subject facts;
9. CLI inspection reports promptable, active-grant non-promptable, and revoked
   promptable states without mutating durable state;
10. CLI inspection does not expose source roots, raw events, raw grants,
    payloads, idempotency keys, authority tokens, tracebacks, or secrets;
11. local HTTP denied invocation behavior remains non-mutating and non-tracing;
12. trusted CLI denied invocation trace behavior from ADR-035 remains intact;
13. architecture tests allow promptability references only in the accepted
    app-service, CLI, docs, and tests paths;
14. architecture tests continue to forbid HTTP promptability routes; and
15. architecture tests continue to forbid Web Shell prompt, promptability,
    approve, grant, revoke, recovery, replay, browser storage, provider
    selector, caller/capability input, source-root, and payload controls.

## Verification

Implementation should run at least:

```sh
.venv/bin/python -m unittest tests.test_permission_promptability_inspection
.venv/bin/python -m unittest tests.test_cli
.venv/bin/python -m unittest tests.test_architecture
.venv/bin/python -m unittest tests.test_local_http_capability_invocations
```

Before merge, broader verification should include:

```sh
.venv/bin/python -m unittest
.venv/bin/python -m ruff check .
.venv/bin/python -m ruff format --check .
npm --prefix shell/web run typecheck
npm --prefix shell/web run build
git diff --check
```

## Follow-Up Work

Likely follow-up ADRs:

- local HTTP read-only promptability inspection for the fixed dogfood subject;
- Web Shell read-only promptability display after the HTTP read boundary;
- trusted CLI recovery commands after promptability proves useful;
- Web Shell grant/revoke UX only after dedicated authority, user-intent,
  confusion-resistance, audit, and trust-presentation designs;
- durable prompt presentation and resolution records only after retention,
  deduplication, expiration, and privacy are designed; and
- generic promptability inspection only after fixed dogfood paths prove the
  model.
