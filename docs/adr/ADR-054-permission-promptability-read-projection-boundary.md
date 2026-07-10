# ADR-054: Permission Promptability Read Projection Boundary

Date: 2026-06-27

## Status

Accepted

## Context

ADR-045 introduced the first first-party high-risk permission-gated dogfood
path. ADR-046 added durable grant revocation. ADR-047 through ADR-049 made
grant history inspectable. ADR-050 and ADR-051 made the current permission
decision visible through local HTTP and the Web Shell. ADR-052 made fixed
local HTTP preflight diagnostics visible in the Web Shell. ADR-053 then defined
permission prompt and recovery vocabulary without adding prompt behavior,
mutation, persistence, HTTP prompt routes, or browser controls.

After ADR-053, promptability is defined but not computed by a system-owned read
model. The next small step is to add a bounded projection for the fixed
permission-gated dogfood subject before any prompt presentation, recovery
command, HTTP promptability route, Web Shell display, persistence, replay, or
permission mutation is designed.

## Options Considered

### Option A: Keep ADR-053 Conceptual Only

Keep relying on permission decision, grant audit, and preflight diagnostics.
This keeps code unchanged, but leaves promptability as prose and would force a
future UI or recovery design to define classification rules while also
designing presentation or authority.

### Option B: Add A Fixed App-Service And Trusted CLI Read Projection

Add a small transport-neutral app-service query that computes promptability for
the fixed first-party permission gate probe subject. Add a trusted CLI
diagnostic that displays the bounded result. Do not add local HTTP or Web Shell
surfaces.

This is the chosen option. It creates the first executable promptability model
without increasing browser or HTTP authority. It follows the existing cadence
where transport-neutral diagnostics are proven before local HTTP and Web Shell
read boundaries are added.

### Option C: Add A Local HTTP Promptability Endpoint Now

This is premature. Route naming, authority requirements, subject controls, and
future Web Shell presentation should be designed after the app-service
projection shape is proven.

### Option D: Add Web Shell Promptability Display Now

This is rejected for now. Browser promptability display can look like a
permission prompt or recovery flow. It needs a separate presentation boundary
after the read projection and likely after a local HTTP read boundary.

### Option E: Add CLI Recovery Commands Now

This is rejected. Recovery is authority-bearing even if the final grant uses
the existing grant lifecycle command. Promptability should first be observable
without combining read diagnostics and mutation.

## Decision

Use Option B.

Add a read-only promptability inspection query under the existing permissions
application-service area. The query composes existing read paths:

1. local HTTP capability invocation preflight for the fixed permission gate
   probe caller and capability;
2. effective grant lifecycle state for the selected caller, capability, and
   risk class; and
3. conservative promptability classification over bounded facts.

Promptability is not authority. Grant and revoke events remain the durable
source of truth. Admission and preflight remain the source of route-aware
invocation readiness. Promptability is a diagnostic projection over existing
facts.

## Fixed Subject

ADR-054 inspects only the fixed permission-gated dogfood subject:

```text
caller_plugin_id: ai.branespace.system.permission_gate_probe_caller
capability_name: system.permission_gate_probe.observe
requested_provider_id: none
command_origin: local.http
diagnostic_source: local_http_capability_invocation_preflight
```

`local.http` is the canonical command-origin value. `local_http` appears only
as a diagnostic surface/source label and must not be used as command authority.

The implementation must not import top-level `plugins/` or plugin runtime
source files. It must not accept request-selected caller, capability, provider,
source-root, or payload controls that alter the fixed subject.

## Promptability States

The projection returns only:

- `promptable`; or
- `not_promptable`.

It returns `promptable` only when local HTTP preflight is command-allowed,
preflight state is `admission_denied`, admission state is `denied`, permission
is explicitly denied, the caller is active, the caller declares the capability,
selected provider metadata is known, selected risk class is `high`, the
effective grant state is `absent` or `revoked`, and no raw request data is
needed to explain the result.

All other states are `not_promptable`.

## Effective Grant State

The projection includes a bounded effective grant state:

- `active`: a matching active grant exists;
- `revoked`: a matching grant exists but is revoked;
- `absent`: no matching grant exists;
- `unavailable`: grant state could not be read safely; or
- `unknown`: selected risk class or required matching facts are missing.

`active`, `unavailable`, and `unknown` are never promptable.

## Surface Boundary

ADR-054 exposes promptability through trusted CLI inspection only.

No local HTTP promptability endpoint is added. No Web Shell promptability display
is added. No grant, revoke, approve, prompt, recovery, retry, replay, provider
selector, caller/capability selector, source-root control, payload editor,
browser storage, or prompt lifecycle UI is added.

## Non-Mutation Rules

The promptability projection and CLI diagnostic must not grant permission, must
not revoke permission, must not approve a request, must not retry or replay a
denied request, must not invoke provider handlers, must not reserve idempotency,
must not create request envelopes, must not append capability
invocation traces, must not append prompt events, must not append permission
grant or revoke events, must not mutate plugin lifecycle state, must not
activate plugins, must not mount runtime state, must not deliver lifecycle ready
signals, must not mutate settings or secrets, must not create jobs or runs, must
not mutate branes or relations, and must not create database migrations.

Existing trusted CLI denied invocation behavior remains governed by ADR-035.
Existing local HTTP denied invocation behavior remains governed by ADR-045 and
must still deny before idempotency, request envelopes, provider invocation,
trace append, prompt event append, or any other event append.

## Consequences

The system gains a first executable promptability read model while preserving
the no-HTTP and no-Web Shell prompt/recovery boundary from ADR-053.

Future local HTTP and Web Shell promptability displays can build on a proven
DTO shape. Future recovery flows still need separate authority and
user-intent designs.
