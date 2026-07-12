# ADR-032: Handler-Aware Invocation Preflight Boundary

Date: 2026-06-23

## Status

Accepted

Amends: ADR-030

Changed rule: `ready` additionally requires a validated handler for the
selected provider while preflight remains read-only and invokes no provider.

## Context

ADR-029 joined provider routing with selected-provider permission admission.
ADR-030 added command-aware invocation preflight without invoking providers.
ADR-031 added process-local provider handler registration and read-only handler
presence diagnostics.

The system can now answer:

```text
Which active provider would this capability request route to?
Would this caller be admitted to request that selected provider?
Would this trusted composition path be allowed to attempt invocation?
Which active providers have validated process-local handlers?
```

ADR-030 intentionally left `ready` as a command-and-admission diagnostic because
handler registration did not exist yet. After ADR-031, that meaning is too weak
for the next execution boundary. A selected provider can be active and admitted
while still having no registered handler. A future invocation command must not
interpret that state as ready to execute.

The next boundary should therefore answer one narrower question:

```text
Would this local composition path be allowed to attempt invocation, would route
and permission admission pass, and does the selected provider have a validated
process-local handler?
```

That question is still separate from:

- invoking provider handlers;
- request and response schemas;
- sync versus async execution semantics;
- provider exception mapping;
- durable invocation records or events;
- jobs, runs, moves, cancellation, retries, or timeouts;
- HTTP read or mutation APIs;
- plugin runtime command APIs;
- marketplace trust, signing, sandboxing, and provenance.

## Definitions

A **handler-aware invocation preflight** is a read-only diagnostic over current
local state. It composes:

```text
command admission
-> capability route and selected-provider permission admission
-> selected provider handler presence
```

A **handler-ready selected provider** is a selected active provider whose
runtime loading diagnostics report `handler_registered` true for the selected
provider id.

Handler readiness is a diagnostic snapshot. It is not a callable handle,
permission token, durable claim, schema guarantee, execution lease, or promise
that invocation will succeed later.

## Options Considered

### Option A: Leave ADR-030 `ready` Unchanged Until Invocation

Keep `ready` as command allowed plus admission admitted, and let the first real
invocation command fail if the selected provider has no handler.

This preserves current behavior, but it makes `ready` misleading now that
handler presence is knowable. It would also force the first invocation ADR to
introduce a new failure mode while already handling request validation,
execution semantics, provider errors, and durability.

### Option B: Add Handler-Aware Read-Only Invocation Preflight

Extend ADR-030 preflight so `ready` requires command admission, route and
permission admission, and selected-provider handler presence. Add a distinct
`handler_missing` state when the first two gates pass but no validated handler
exists for the selected provider.

This is the narrowest useful step. It composes ADR-031 into the existing
preflight boundary without invoking provider code or designing request and
response contracts.

### Option C: Add Request/Response Contracts First

Define capability request and response envelopes before changing preflight
states.

Those contracts will be needed soon, but handler-aware readiness should come
first. A request contract does not help if the selected provider has no callable
implementation boundary.

### Option D: Add First CLI Provider Invocation

Use command admission, route selection, permission admission, handler lookup,
and then call the selected handler from CLI.

This is premature. Even CLI-only invocation needs request schemas, response
schemas, exception mapping, audit expectations, idempotency, cancellation, and
durable work placement.

## Decision

Use Option B.

Extend capability invocation preflight so handler presence is part of the
readiness diagnostic. The preflight state model becomes:

- `ready`: command admission allowed, capability admission is `admitted`, and
  the selected provider has a validated handler;
- `handler_missing`: command admission allowed, capability admission is
  `admitted`, but the selected provider has no validated handler;
- `command_denied`: command admission denied before home resolution, database
  reads, runtime loading, grants, routing, permission, or handler diagnostics;
- `not_routed`: command admission allowed, but capability admission did not
  select a provider;
- `admission_denied`: command admission allowed and route selected a provider,
  but selected-provider permission denied the caller;
- `unavailable`: command admission allowed, but database, source catalog,
  runtime loading, or permission-grant reads are unavailable.

The ordering is intentionally fail-closed:

```text
command denied
-> command_denied

command allowed + admission unavailable
-> unavailable

command allowed + admission not_routed
-> not_routed

command allowed + admission denied
-> admission_denied

command allowed + admission admitted + selected provider missing handler
-> handler_missing

command allowed + admission admitted + selected provider handler registered
-> ready
```

`handler_missing` is not a permission denial. It means the caller is admitted to
request the capability from the selected provider, but there is no process-local
provider implementation boundary to execute.

## Composition

The handler-aware preflight implementation should remain in the existing
transport-neutral app-service boundary:

```text
trusted origin from composition
-> CommandPolicy.decide(kernel.capability_invocations.invoke, origin)
-> if denied: command_denied result
-> ADR-029 capability admission diagnostics
-> ADR-031 selected provider handler diagnostics
-> handler-aware preflight result
```

The implementation should avoid loading runtime twice. Runtime loading is
diagnostic and process-local, but plugin runtime entrypoints can still have
import-time staging behavior. Handler diagnostics should therefore be derived
from the same runtime loading snapshot used by admission, or from an internal
app-service composition helper that returns admission plus sanitized runtime
diagnostics.

It is acceptable for admission provider diagnostics to carry non-operative
handler presence booleans if that prevents duplicate runtime loading, but
admission semantics must remain route-and-permission-only. Handler presence must
not change ADR-029 `admission_state`.

## Result Shape

Capability invocation preflight results should add non-callable diagnostics:

- `handler_ready: bool | None`;
- `selected_provider_handler_registered: bool | None`;
- `provider_handler_count: int`;
- per provider `handler_registered: bool` in bounded provider diagnostics.

Suggested meanings:

```text
handler_ready = selected provider is admitted and has a validated handler
selected_provider_handler_registered = selected provider has a validated handler
provider_handler_count = total validated provider handlers in the runtime snapshot
handler_registered = this provider has a validated handler
```

For `command_denied`, these values should not force home resolution or runtime
loading. The selected-handler fields should be `None`, and counts should remain
zero.

For `not_routed` and `unavailable`, selected-handler fields should be `None`.

For `admission_denied`, the selected provider may include handler diagnostics
if already available, but `handler_ready` should be false because permission
admission failed before handler readiness can make execution ready.

For `handler_missing`, `handler_ready` is false and
`selected_provider_handler_registered` is false.

For `ready`, both are true.

## CLI Shape

Keep the existing read-only CLI diagnostic:

```bash
branespace capability-invocations preflight \
  --caller-plugin-id ai.branespace.system.caller_probe \
  --capability-name system.provider_probe.observe \
  --plugin-source-root plugins
```

Optional provider id disambiguation remains unchanged:

```bash
branespace capability-invocations preflight \
  --caller-plugin-id ai.branespace.system.caller_probe \
  --capability-name system.provider_probe.observe \
  --provider-id ai.branespace.system.provider_probe.default \
  --plugin-source-root plugins
```

The CLI should print handler diagnostics in deterministic, script-inspectable
form, for example:

```text
handler_ready: yes
selected_provider_handler_registered: yes
provider_handler_count: 1
```

`handler_missing` is a successful inspection result and should exit 0. Invalid
input remains non-zero. Missing or uninitialized home should still produce
`unavailable` after command admission allows, without creating a database.

The CLI must still not expose:

```text
--command-origin
```

Command origin is trusted composition data, not caller input.

## Boundaries

This ADR does not add:

- provider invocation;
- request schemas;
- response schemas;
- provider exception mapping;
- handler timeout, cancellation, retry, or async execution policy;
- durable invocation records or events;
- generic event appending;
- jobs, runs, or moves;
- command admission changes;
- permission grant mutation;
- plugin lifecycle mutation;
- provider routing defaults;
- plugin runtime command APIs;
- HTTP mutation;
- settings writes or validators;
- migrations;
- frontend or shell UI work;
- background workers;
- marketplace, signing, sandboxing, or provenance enforcement.

Preflight must not expose or retain provider handler callables. It may consume
only sanitized handler diagnostics such as provider ids, booleans, and counts.

No branespace source module may import top-level `plugins/`. Runtime loading
continues to import only currently activated plugin runtime modules with Python
entrypoints from explicitly supplied source roots.

## Testing Requirements

The implementation should prove:

1. A caller/provider pair with an admitted selected provider and registered
   handler returns `ready`.
2. A caller/provider pair with an admitted selected provider but no registered
   handler returns `handler_missing`.
3. High-risk permission denial remains `admission_denied` even when the
   provider lacks a handler.
4. After a grant admits that same high-risk provider, missing handler changes
   the state to `handler_missing`.
5. Explicit provider id disambiguation still works and then applies handler
   readiness to the selected provider.
6. Multiple providers without explicit provider id remain `not_routed`; handler
   diagnostics do not select a provider.
7. Unknown explicit provider id remains `not_routed`.
8. Source discovery, lifecycle, activation, runtime loading, database, and grant
   read failures remain `unavailable`.
9. Command denial still short-circuits before home resolution, runtime loading,
   grants, routing, permission, or handler diagnostics.
10. Handler-aware preflight does not invoke provider handlers.
11. Handler-aware preflight does not append events.
12. Handler-aware preflight does not create, update, or revoke grants.
13. Handler-aware preflight does not activate, enable, install, or disable
    plugins.
14. Handler-aware preflight does not deliver app lifecycle signals or runtime
    observations.
15. CLI output includes deterministic handler diagnostics.
16. Architecture tests prevent invocation preflight from importing or exposing
    provider handler callables or top-level `plugins/`.

## Consequences

branespace gains a stronger pre-invocation diagnostic without crossing into
execution:

```text
command policy allowed
-> capability route selected provider
-> selected-provider permission admitted caller
-> selected provider handler is registered
-> ready
```

The first actual provider invocation ADR can now focus on request envelopes,
response envelopes, execution, failure mapping, and durability. `ready` becomes
a more honest readiness snapshot while remaining non-operative and process-local.
