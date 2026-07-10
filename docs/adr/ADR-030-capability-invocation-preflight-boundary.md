# ADR-030: Capability Invocation Preflight Boundary

Date: 2026-06-23

## Status

Accepted

Amended by ADR-032: `ready` additionally requires a validated handler for the
selected provider; an admitted provider without a handler is
`handler_missing`.

Amended by ADR-116: generic `kernel.capability_invocations.invoke` preflight
reports `command_denied` for `agent.run` before home resolution, runtime
loading, routing, grant reads, or handler inspection. `agent.run` requires the
dedicated bound command.

## Context

ADR-027 made capability permission decisions inspectable without invoking a
provider. ADR-028 made provider routing explicit. ADR-029 joined explicit route
selection with selected-provider permission policy and exposed a read-only
capability admission diagnostic.

Those pieces now answer:

```text
Which active provider would this capability request route to?
Would this caller be admitted to request that selected provider?
```

The next pressure is provider invocation. A future invocation path will be a
mutation because it may call plugin-owned code, access local data, spend money,
send network traffic, create objects, operate devices, or append durable facts.
That future path must pass through command admission before operational work
begins. At the same time, branespace should not jump directly from admission
inspection to provider calls. Provider invocation still needs handler
registration, request and response contracts, execution failure semantics,
audit expectations, durable work placement, cancellation, trust tiers, and
sandboxing.

The next boundary should therefore answer a narrower diagnostic question:

```text
Would this local composition path be allowed to attempt capability invocation,
and would the requested capability pass route and permission admission now?
```

That question is separate from:

- provider callable registration;
- provider invocation;
- provider request and response schemas;
- durable invocation records;
- jobs, runs, moves, or durable execution;
- HTTP read or mutation APIs;
- plugin runtime command APIs;
- marketplace trust, signing, sandboxing, and provenance.

## Definitions

A **capability invocation command** is the future mutation that will attempt to
invoke one selected active provider for one requested capability.

The first command name reserved for that future mutation is:

```text
kernel.capability_invocations.invoke
```

A **capability invocation preflight request** is a read-only diagnostic request
over current local state. It includes:

- caller plugin id;
- capability name;
- optional explicit provider id;
- local home;
- plugin source roots used for runtime diagnostics.

The request does not include command origin. Command origin is supplied by
trusted branespace composition code, never by user payloads, plugin payloads, or
browser clients. The first CLI diagnostic supplies:

```text
local.cli
```

A **capability invocation preflight result** reports:

- command admission decision for the reserved future invocation command;
- capability admission result from ADR-029 when command admission allows;
- a single preflight state;
- route, selected provider, permission, source, runtime, and grant-read
  diagnostics needed to explain the state.

The first preflight states are:

- `ready`: command admission allowed and capability admission is `admitted`;
- `command_denied`: command admission denied before runtime, database, grant,
  route, or permission work is attempted;
- `not_routed`: command admission allowed, but ADR-029 admission did not select
  a provider;
- `admission_denied`: command admission allowed, route selected a provider, but
  selected-provider permission denied the caller;
- `unavailable`: command admission allowed, but database, source catalog,
  runtime loading, or permission-grant reads are unavailable.

## Options Considered

### Option A: Treat ADR-029 Admission As Invocation Preflight

Use `capability-admissions inspect` as the only pre-invocation diagnostic.

This is not enough. It proves route and permission admission, but it does not
prove that the future invocation mutation will pass through command admission.
Provider invocation must not become a direct call merely because admission is
`admitted`.

### Option B: Add Command-Aware Read-Only Invocation Preflight

Add a new read-only app-service and CLI diagnostic that evaluates command
admission for the reserved future invocation command, then delegates to
ADR-029 capability admission only when command admission allows.

This proves the intended future invocation gate without registering callable
providers, invoking provider code, appending events, creating jobs, exposing
HTTP, or adding provider request schemas.

### Option C: Add Provider Callable Registration Plus Preflight

Allow plugins to register provider handler references and expose a preflight
diagnostic that confirms which handler would be invoked later.

This is too much for this slice. Handler registration pressures runtime host
APIs, function identity, sync/async execution, lifecycle ownership, request and
response typing, plugin trust, and failure semantics before the command-aware
preflight state model is proven.

### Option D: Add First CLI-Only Provider Invocation

Create a CLI command that performs command admission, route selection,
permission admission, and then calls the selected provider.

This is premature. Even a CLI-only invocation path must decide request schema
shape, response schema shape, audit events, provider exceptions, side effects,
idempotency, cancellation, and durable work placement. Those decisions should
come after command-aware preflight is stable.

## Decision

Use Option B.

Add a read-only capability invocation preflight boundary. The first slice should
compose command admission with ADR-029 capability admission and report whether a
future invocation attempt would be ready to proceed.

The app-service query should be transport-neutral:

```python
inspect_capability_invocation_preflight(
    *,
    home: Path | None,
    caller_plugin_id: str,
    capability_name: str,
    command_origin: str,
    provider_id: str | None = None,
    plugin_source_roots: Iterable[Path] = (),
) -> CapabilityInvocationPreflightInspectionResult
```

The public CLI wrapper must not expose `command_origin` as a user argument.
The CLI composition layer supplies `LOCAL_CLI_COMMAND_ORIGIN`.

The query composes existing boundaries:

```text
trusted origin from composition
-> CommandPolicy.decide(kernel.capability_invocations.invoke, origin)
-> if denied: command_denied result
-> ADR-029 inspect_capability_admission(...)
-> map admission state to invocation preflight state
```

The query is read-only. It must not call provider code, mount runtime state,
start runtime state, deliver app lifecycle signals, record runtime
observations, append events, create grants, mutate plugin lifecycle state, or
create jobs, runs, or moves.

## Command Admission Semantics

ADR-030 reserves a trusted command descriptor:

```text
name: kernel.capability_invocations.invoke
allowed_origins:
  - local.cli
```

The preflight query evaluates this descriptor through the existing
`CommandPolicy`. A command denial must short-circuit before resolving home,
checking for a database, loading runtime providers, reading grants, routing, or
asking permission policy.

Malformed command origins, such as empty or padded values, remain validation
errors. Syntactically valid origins that are not listed for the invocation
command, such as `local.http`, produce `command_denied`.

This short-circuit proves the outer mutation gate. It also prevents a future
HTTP route or plugin runtime payload from gaining information about runtime
state merely by choosing a command origin. Origins remain composition-owned:

- CLI supplies `local.cli`;
- future HTTP route composition may supply `local.http` only after a separate
  HTTP mutation ADR;
- future plugin host context may supply `plugin.runtime` only after a separate
  plugin command API ADR.

The first descriptor intentionally allows only `local.cli`. That does not mean
provider invocation exists from CLI. It only means the trusted local CLI origin
would be allowed to attempt the future invocation command if all later gates
also pass.

## Preflight Semantics

Preflight maps command and admission state deterministically:

```text
command denied
-> command_denied

command allowed + admission unavailable
-> unavailable

command allowed + admission not_routed
-> not_routed

command allowed + admission denied
-> admission_denied

command allowed + admission admitted
-> ready
```

`ready` is not a capability handle, bearer token, durable grant, route default,
or promise that invocation will succeed later. It is a diagnostic snapshot over
current local state. A future invocation command must recompute command
admission, routing, selected-provider permission admission, and request
validation at execution time.

Preflight should preserve the ADR-029 diagnostics rather than hiding them.
Results should include:

- command name;
- command origin supplied by composition;
- command allowed state and reason;
- app home, except `command_denied` may report `None` because the query must not
  resolve home after command policy denies the command;
- caller plugin id;
- capability name;
- requested provider id;
- admission state and reason;
- route state and reason;
- provider count and bounded omitted count;
- selected provider id, provider plugin id, selected capability name, and risk
  class when selected;
- permission allowed state and reason when a selected provider exists;
- caller active status;
- whether the active caller declares the requested capability;
- source, runtime, and grant-read diagnostics needed to explain unavailable
  states.

Provider diagnostics should reuse the ADR-029 cap shape.

## CLI Shape

Add a read-only CLI diagnostic command:

```bash
branespace capability-invocations preflight \
  --caller-plugin-id ai.branespace.system.caller_probe \
  --capability-name system.provider_probe.observe \
  --plugin-source-root plugins
```

Optional provider id disambiguation:

```bash
branespace capability-invocations preflight \
  --caller-plugin-id ai.branespace.system.caller_probe \
  --capability-name system.provider_probe.observe \
  --provider-id ai.branespace.system.provider_probe.default \
  --plugin-source-root plugins
```

The command should print deterministic, script-inspectable output.

Preflight states of `ready`, `command_denied`, `not_routed`,
`admission_denied`, and `unavailable` are successful inspection results and
should exit 0. Invalid input should exit non-zero. Missing or uninitialized
home should produce `unavailable` after command admission allows, without
creating a database.

The CLI must not expose:

```text
--command-origin
```

Command origin is not caller input.

## Relationship To ADR-029 Admission

Invocation preflight depends on admission but does not replace it.

ADR-029 remains the place that composes:

```text
runtime loading diagnostics
-> durable permission grants
-> route selection
-> selected-provider permission decision
```

ADR-030 adds an outer command-admission preflight around that existing query.
It should not duplicate routing or permission rules, and it should not call
`CapabilityRoutePolicy` or `PermissionBroker` directly unless a later
implementation plan identifies a strong reason to avoid ADR-029 result reuse.

## Relationship To Provider Invocation

ADR-030 does not add provider invocation.

The future invocation ADR should use this shape:

```text
command admission
-> capability invocation preflight gates recomputed for execution
-> provider request validation
-> provider callable lookup
-> provider invocation
-> durable result, event, job, run, or move handling
```

ADR-030 intentionally leaves the following unresolved:

- provider callable registration;
- provider handler identity;
- sync versus async invocation;
- request schema contracts;
- response schema contracts;
- provider exception mapping;
- timeout and cancellation;
- durable execution placement;
- event/audit semantics;
- idempotency and retry behavior;
- plugin trust tiers and sandboxing.

Those require separate ADRs or implementation slices.

## Relationship To Runtime Loading

Preflight may indirectly call existing runtime loading through ADR-029
admission when command admission allows.

It must preserve these runtime constraints:

- source discovery, install, enable, activation preflight, and activation
  remain separate from runtime loading;
- runtime loading imports only activated plugin runtime modules with Python
  entrypoints;
- runtime loading validates provider descriptors against activated
  declarations;
- runtime loading remains diagnostic and process-local;
- active providers, active callers, routes, admissions, and preflight results
  are not persisted;
- app lifecycle delivery is not triggered.

If command admission denies, runtime loading should not run.

## Relationship To HTTP

This ADR does not add HTTP routes.

HTTP remains read-only and unchanged. A future HTTP mutation ADR must design
local authority, browser origin policy, CSRF, idempotency, response semantics,
and route-level command descriptors before any browser-origin invocation
attempt can exist.

## Boundaries

This ADR does not add:

- provider callable registration;
- provider invocation;
- provider request schemas;
- provider response schemas;
- durable invocation records or events;
- generic event appending;
- jobs, runs, or moves;
- provider routing defaults;
- route mutation commands;
- permission grant creation, revocation, prompts, scopes, or expiration;
- plugin runtime command APIs;
- generic command dispatch;
- HTTP endpoints;
- HTTP mutation;
- settings writes or validators;
- migrations;
- frontend or shell UI work;
- background workers;
- new checked-in provider or caller plugins;
- marketplace, signing, sandboxing, or provenance enforcement.

The preflight query must not pass raw stores, database connections, service
locators, provider routers, permission mutators, callable provider handlers, or
direct plugin implementation objects into plugin runtime code.

## Testing Requirements

The implementation should prove:

1. Preflight validates caller plugin id, capability name, optional provider id,
   and trusted command origin before home resolution.
2. CLI preflight does not accept command origin as a user-supplied option.
3. Syntactically valid but disallowed command origins produce
   `command_denied`.
4. Command denial short-circuits before database checks, runtime loading, grant
   reads, routing, or admission.
5. Missing or uninitialized home reports `unavailable` without creating a
   database after command admission allows.
6. With provider and caller probes activated, preflight for
   `system.provider_probe.observe` is `ready`.
7. With two active providers and no explicit provider id, preflight is
   `not_routed` with route state `ambiguous`.
8. With a selected higher-risk provider and no grant, preflight is
   `admission_denied`.
9. With a selected higher-risk provider and a matching durable grant, preflight
   is `ready`.
10. Unknown explicit provider id maps to `not_routed`.
11. Explicit provider id for a different capability maps to `not_routed`.
12. Source discovery errors and source conflicts report `unavailable`.
13. Runtime loading failures report `unavailable`.
14. Permission grant read failures report `unavailable`.
15. Preflight inspection does not append events.
16. Preflight inspection does not create, update, or revoke grants.
17. Preflight inspection does not activate, enable, install, or disable
    plugins.
18. Preflight inspection does not trigger app lifecycle ready delivery or
    runtime observations.
19. Preflight inspection does not register provider callables or invoke
    provider code.
20. CLI preflight prints deterministic `ready`, `command_denied`,
    `not_routed`, `admission_denied`, and `unavailable` results.
21. CLI preflight exits 0 for inspection states and non-zero for invalid input.
22. HTTP remains unchanged.
23. Architecture tests prevent preflight from importing HTTP, top-level
    `plugins/`, provider invocation paths, event stores, lifecycle mutation
    stores, grant mutation commands, or plugin lifecycle mutation commands.

Tests should use the real repo-local source root `plugins/` for the provider
probe and caller probe happy path, and temporary plugin fixtures for
multi-provider, higher-risk, mismatch, command-denied, and failure cases.

## Consequences

branespace gains one more explicit, inspectable gate before provider
invocation:

```text
trusted origin may attempt invocation command?
-> route selected?
-> selected-provider permission admitted?
```

The design keeps command admission, route selection, permission policy, and
provider execution separate. It also creates a stable seam for the next
provider invocation ADR without adding callable providers, durable execution,
HTTP mutation, jobs/runs/moves, or plugin trust changes in this slice.

The local node remains blank by default. Source catalog presence, installation,
enablement, activation, route selection, permission grants, admission, and
invocation preflight still do not invoke providers or create durable invocation
records.
