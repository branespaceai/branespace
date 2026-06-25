# ADR-046: Permission Grant Lifecycle Boundary

Date: 2026-06-25

## Status

Proposed

## Context

ADR-010 introduced durable permission grants as local-node policy state keyed
by:

```text
caller plugin id + capability name + provider-declared risk class
```

ADR-024 made grant creation dogfoodable through a CLI-only command admitted
from:

```text
local.cli
```

ADR-027 through ADR-045 then connected durable grants to permission decision
inspection, selected-provider admission, CLI invocation, local HTTP invocation,
trace semantics, and the first checked-in high-risk permission-gated dogfood
path:

```text
ai.branespace.system.permission_gate_probe_caller
-> system.permission_gate_probe.observe
-> ai.branespace.system.permission_gate_probe.default
```

That path proves branespace can deny a high-risk capability until an explicit
grant exists, then admit and invoke it after the CLI grant command records the
durable policy fact.

What is now missing is the opposite lifecycle transition. Once a high-risk
grant exists, the local node has no designed way to make it ineffective again
without direct database manipulation or deleting local state. That is the wrong
shape before branespace adds broader plugin power, permission UX, external
providers, marketplace trust, or more browser-accessible command surfaces.

The next boundary should define how durable grants become inactive while
preserving audit history and keeping mutation local, explicit, and small.

## Definitions

A **permission grant lifecycle** is the local-node state machine for one grant
tuple:

```text
caller plugin id + capability name + risk class
```

The first lifecycle states are:

- `active`: the tuple currently authorizes matching non-low-risk admission
  when all other broker checks pass.
- `revoked`: the tuple is retained for audit and inspection but must not
  authorize admission.

A **permission revoke command** is a CLI-only mutation that makes an active
grant tuple ineffective.

A **permission revoke event** is the durable event fact that an active grant
tuple was revoked:

```text
kernel.permission.revoked
```

An **effective permission grant** is an active grant considered by the
permission broker. Revoked grants are durable history and read-model data, but
they are not effective grants.

## Options Considered

### Option A: Do Nothing Yet

Leave grants effectively sticky and defer revocation until the Web Shell or a
larger permission UX exists.

This avoids a schema and command change, but it leaves high-risk grants harder
to undo exactly as the project begins dogfooding real permission-gated
first-party plugins. That is the wrong security gradient for Milestone 0.

### Option B: CLI-Only Durable Revoke With Active/Revoked Inspection

Add a CLI-only revoke command and explicit active/revoked grant state. Revoke
appends a durable event, marks the tuple revoked, and makes admission deny
again. Read-only CLI and HTTP inspection show whether each retained grant row
is active or revoked.

This is the smallest security-positive lifecycle boundary. It preserves audit
history, keeps grant mutation out of HTTP and the Web Shell, and gives future
permission UX a clean lifecycle contract to build on.

### Option C: Add HTTP Revoke Now

Expose permission revocation through a mutating HTTP route.

This is rejected for now. Revocation is security-sensitive local policy
mutation. Browser-accessible grant/revoke UX needs a separate design for user
intent, authority, confusion resistance, audit display, provider trust
presentation, and recovery. The existence of local HTTP command authority for
capability invocation does not authorize permission policy mutation over HTTP.

### Option D: Add Expiration, TTLs, Or Background Cleanup Now

Add expiring grants, time windows, or a background worker that deactivates old
grants.

This is rejected for this slice. Expiration semantics are useful later, but
they introduce clocks, scheduling, retention, background work, and more policy
questions than are needed to make grants revocable. The first lifecycle should
be explicit and user-commanded.

## Decision

Use Option B.

Add a CLI-only durable permission grant revocation boundary.

The command descriptor is:

```text
kernel.permission_grants.revoke
```

It is admitted only from:

```text
local.cli
```

The command makes the exact tuple inactive:

```text
caller plugin id + capability name + risk class
```

It must not inspect source roots, validate plugin lifecycle state, load runtime
modules, route providers, invoke handlers, mutate settings, create jobs, or
touch HTTP/Web Shell command authority.

The lifecycle model is:

```text
missing -> grant -> active
active -> revoke -> revoked
revoked -> revoke -> revoked
revoked -> grant -> active
active -> grant -> active
```

Grant creation remains idempotent while a tuple is active. Re-granting a
revoked tuple reactivates it and appends a new `kernel.permission.granted`
event. Revoke is idempotent when the tuple is already revoked or missing and
must not append duplicate revoke events.

## Durable Events

Grant activation continues to append:

```text
kernel.permission.granted
```

Revoking an active grant appends:

```text
kernel.permission.revoked
```

The revoke event payload must remain metadata-only:

```json
{
  "caller_plugin_id": "ai.branespace.example.caller",
  "capability_name": "example.capability.invoke",
  "risk_class": "high"
}
```

It must not include raw provider payloads, provider responses, secrets, request
headers, command authority tokens, idempotency keys, handler names, module
names, local file paths, tracebacks, or permission store internals.

Repeated revoke for an already revoked or missing tuple appends no event. This
preserves an event-ledger rule: lifecycle transition events record actual
state transitions, not idempotent no-op attempts.

## Effective Registry Semantics

The existing SQLite permission grant table should become the effective
lifecycle registry for grant tuples. It may retain one row per tuple and add
bounded lifecycle fields such as:

- `status`: `active` or `revoked`;
- `revoked_by`;
- `revoked_at`.

The row must not be hard-deleted by revoke. Preserving the row keeps read-only
inspection honest and keeps local audit history available without querying raw
events for common diagnostics.

Admission and permission decisions must read only active grants as effective
policy. The broker should continue to receive plain grant values, but the app
service/data-layer composition must filter revoked rows out of the effective
grant set.

Read-only grant listing should continue to expose retained grant rows, now with
lifecycle status and revoke metadata. It is an inspection surface, not a raw
event-history endpoint. It may show the current retained row for each tuple; a
later audit-log ADR can expose full grant/revoke event history if needed.

## CLI Shape

Add:

```bash
branespace permission-grants revoke \
  --caller-plugin-id ai.branespace.example.caller \
  --capability-name example.capability.invoke \
  --risk-class high \
  --actor-id local-user
```

`--actor-id` is optional. When supplied, it records who revoked the grant. The
CLI output should remain script-inspectable and include:

- caller plugin id;
- capability name;
- risk class;
- lifecycle status;
- revoked by;
- revoked at;
- whether the tuple was already revoked;
- whether a matching grant row was found.

Repeated revoke should exit successfully and report that no new lifecycle
transition occurred.

Grant CLI output should also reflect lifecycle state. Re-granting a revoked
tuple should report that it reactivated the grant rather than silently looking
like an always-active repeated grant.

## Read-Only Inspection

Existing read-only permission grant inspection should show lifecycle fields in
both CLI and HTTP:

```text
status: active|revoked
revoked_by: <actor or unknown>
revoked_at: <timestamp or none>
```

The existing HTTP endpoint remains read-only:

```http
GET /api/v1/permission-grants
```

It may include lifecycle fields in each grant projection. It must not add
grant, revoke, reactivate, expiration, or cleanup mutation.

No Web Shell grant/revoke controls are added. Architecture tests should
continue to guard against Web Shell references to permission grant mutation.

## Admission And Invocation Semantics

After revocation, the ADR-045 permission-gated dogfood path must behave like
the before-grant state for admission:

```text
preflight_state: admission_denied
admission_state: denied
permission_allowed: no
selected_risk_class: high
reason: risk class high requires an explicit grant.
```

Trusted local CLI invocation after revoke should preserve ADR-035 behavior:
denied local CLI invocation attempts remain traceable when the event ledger
exists.

Local HTTP invocation after revoke must preserve the ADR-045 denied behavior.
It must reject before:

- idempotency reservation;
- request-envelope creation;
- provider handler invocation;
- capability invocation trace append; and
- any event append for that denied HTTP request.

Authenticated local HTTP preflight after revoke may report
`admission_denied`, but it must remain read-only and must not create
idempotency rows, traces, events, request envelopes, grants, or revocations.

## Package Boundaries

The implementation should preserve existing package ownership:

- `kernel` may define permission lifecycle domain values, event type constants,
  service methods, validation rules, and ports.
- `data_layer` owns SQLite migrations, SQL, lifecycle columns, effective grant
  filtering, and atomic grant/revoke updates.
- `app/services` owns transport-neutral CLI command composition and DTOs.
- `app/server` may continue wiring only read-only permission grant inspection
  for HTTP.
- `surfaces/http` may expose lifecycle fields in read-only schemas and
  projections, but must not import mutation commands or data-layer adapters.
- `shell/web` must not add permission grant or revoke controls.
- top-level `plugins/` remains a source catalog and must not be imported by
  branespace source modules.

## Non-Goals

This ADR does not add:

- HTTP permission grant mutation;
- HTTP permission revoke mutation;
- Web Shell grant or revoke UI;
- permission prompts;
- expiration, TTL, scheduled revocation, or background workers;
- durable user sessions;
- grant scopes beyond caller/capability/risk;
- provider trust marketplace behavior;
- provider routing preference, priority, fallback, or fan-out;
- real provider plugins;
- settings validators;
- secrets;
- sandboxing;
- durable jobs/runs/moves for permission work;
- raw event-history HTTP endpoints;
- hard deletion of permission audit history.

## Testing Requirements

The implementation should prove:

1. `kernel.permission_grants.revoke` is admitted only from `local.cli`.
2. Disallowed command origins deny before home resolution, database access,
   grant reads, grant writes, or event append.
3. CLI revoke validates caller plugin id, capability name, risk class, and
   actor id as non-empty and unpadded where applicable.
4. Revoking an active grant marks it revoked and appends exactly one
   `kernel.permission.revoked` event.
5. Repeated revoke for the same tuple appends no duplicate revoke event.
6. Revoke for a missing tuple is an idempotent no-op and appends no event.
7. Re-granting a revoked tuple marks it active and appends a new
   `kernel.permission.granted` event.
8. Repeated grant for an active tuple remains idempotent and appends no
   duplicate grant event.
9. Read-only CLI grant listing shows active and revoked lifecycle fields.
10. Read-only HTTP grant listing shows active and revoked lifecycle fields.
11. Admission/preflight allow a high-risk permission-gated probe after grant.
12. Admission/preflight deny the same high-risk probe again after revoke.
13. CLI invocation after revoke reports `admission_denied` and records the
    trusted metadata-only denied trace required by ADR-035.
14. Local HTTP invocation after revoke reports `admission_denied`, does not
    reserve idempotency, does not create a request envelope, does not invoke
    the provider, does not append a trace, and does not append any event for
    the denied HTTP request.
15. Authenticated local HTTP preflight after revoke is read-only and reports
    the actual `local.http` admission state.
16. Status/doctor grant counts remain bounded and do not treat revoked rows as
    active grants unless they explicitly label total versus active counts.
17. Architecture tests confirm no HTTP grant/revoke mutation route was added.
18. Architecture tests confirm no Web Shell grant/revoke controls were added.
19. Architecture tests keep SQL in `branespace/data_layer`, mutation command
    composition in `app/services`, HTTP routes thin, and top-level `plugins/`
    unimported.

## Consequences

branespace gains a small, explicit permission lifecycle before higher-risk
plugin power expands. Durable grants are no longer effectively irreversible,
while mutation remains CLI-only and local.

The cost is a schema and DTO expansion for lifecycle state. That cost is
appropriate because permission lifecycle is a kernel policy primitive, not a
frontend convenience.

Future permission UX can build on a clear state machine:

```text
missing -> active -> revoked -> active
```

without inventing browser-side grant mutation, hard-deleting audit records, or
teaching the permission broker about historical rows.
