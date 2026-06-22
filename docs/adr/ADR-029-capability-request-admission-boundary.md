# ADR-029: Capability Request Admission Boundary

Date: 2026-06-23

## Status

Proposed

## Context

ADR-027 made permission decisions inspectable without provider invocation.
ADR-028 then made provider routing explicit and inspectable without changing
permission policy. The system can now answer two separate questions:

```text
Would this caller be allowed to request this capability?
Which provider would this capability request route to?
```

Those questions remain deliberately separate. That separation was correct for
the first diagnostics, but provider invocation needs one more boundary before
it can exist safely. A future invocation path must not call a provider merely
because routing selected one, and it must not let permission policy perform a
second implicit provider lookup after an explicit route has already selected a
provider.

Today, `PermissionBroker.decide(...)` resolves a provider from
`ActiveCapabilityRegistry.descriptor_for(capability_name)`. That keeps the
existing broker conservative: it denies when the capability has no active
provider or multiple active providers. After ADR-028, however, an explicit
provider id can legitimately disambiguate a multi-provider capability. The
next boundary should combine explicit route selection with permission policy
without invoking a provider.

The question for this ADR is:

```text
Would this active caller be admitted to request this capability from the
selected active provider?
```

That question is separate from:

- provider callable registration;
- provider invocation;
- provider request or response schemas;
- durable default provider selection;
- permission grant mutation;
- command admission for mutations;
- jobs, runs, moves, or durable execution;
- HTTP read or mutation APIs;
- marketplace trust, signing, sandboxing, and provenance.

## Definitions

A **capability admission request** is a read-only query over current local state.
It includes:

- caller plugin id;
- capability name;
- optional explicit provider id;
- local home;
- plugin source roots used for runtime diagnostics.

A **capability admission result** reports whether the request is currently
admitted by the route and permission boundaries. It includes:

- admission state;
- admission reason;
- route state and route reason;
- selected provider descriptor when route selection succeeds;
- permission decision when a selected provider exists;
- caller and provider diagnostics;
- bounded source and runtime diagnostic counts needed to explain unavailable
  states.

The first admission states are:

- `admitted`: route selected one provider and permission policy allowed the
  caller to request it;
- `denied`: route selected one provider but permission policy denied the
  caller;
- `not_routed`: route inspection completed, but no selected provider exists
  because the route is `none`, `ambiguous`, `invalid_provider`, or
  `capability_mismatch`;
- `unavailable`: database, source catalog, runtime loading, or permission-grant
  reads are unavailable, so no authoritative admission result is fabricated.

## Options Considered

### Option A: Jump Directly To Provider Invocation

Add provider callable registration and invoke the selected provider when route
and permission diagnostics look favorable.

This is too much scope. Provider invocation needs handler registration,
request/response contracts, sync/async behavior, failure semantics, audit
events, durable execution, job/run/move placement, cancellation, and plugin
trust decisions. Adding invocation now would blur too many boundaries at once.

### Option B: Add Read-Only Capability Admission Inspection

Add a route-aware, selected-provider permission admission boundary. The first
slice is read-only and exposes only an app-service query and CLI diagnostic.

The query composes the existing pieces:

```text
home + source roots
-> runtime loading diagnostics
-> CapabilityRoutePolicy.decide(...)
-> selected-provider permission decision
-> admission inspection result
```

This proves the future invocation gate without registering provider callables,
calling provider code, mutating grants, or adding HTTP.

### Option C: Modify PermissionBroker To Accept Provider Ids Everywhere

Change `PermissionBroker.decide(...)` so every permission decision can include
an optional provider id and perform routing internally.

This would collapse routing and permission back into one hidden step, undoing
part of ADR-028. It would also make permission policy responsible for routing
diagnostics. The better shape is to keep route selection explicit, then ask
permission policy about the selected provider descriptor.

### Option D: Add Durable Provider Defaults First

Introduce local policy state that maps a capability to a default provider id,
then admission can use that default when the caller does not specify a provider.

This will likely become useful, but it is premature. Defaults need mutation
commands, events, precedence rules, scopes, and conflict behavior across user,
workspace, brane, channel, agent, and trust tier. ADR-029 should keep provider
selection explicit and process-local.

## Decision

Use Option B.

Add a read-only capability request admission boundary. The first slice should
join route selection and permission policy, then report whether a request would
be admitted. It must not invoke providers.

The selected-provider permission check belongs in the kernel permission
boundary. `PermissionBroker.decide(...)` should remain available for the
existing unambiguous-provider path. ADR-029 should add a small selected-provider
policy entrypoint:

```python
PermissionBroker.decide_for_provider(
    request: PermissionRequest,
    provider: ActiveCapabilityProviderDescriptor,
) -> PermissionDecision
```

That entrypoint should reuse the same broker rules after validating that the
selected provider descriptor matches the request capability. It should not
perform another provider lookup and should not route.

The transport-neutral app-service query should compose existing diagnostics:

```text
home + source roots
-> runtime loading diagnostics
-> durable permission grants
-> CapabilityRouteRequest
-> CapabilityRoutePolicy.decide(...)
-> PermissionBroker.decide_for_provider(...) when route is selected
-> admission inspection result
```

Runtime loading remains diagnostic and process-local. The query must not mount
or start runtime state, deliver app lifecycle signals, record runtime
observations, append events, create grants, or invoke providers.

## CLI Shape

Add a read-only CLI diagnostic command:

```bash
branespace capability-admissions inspect \
  --caller-plugin-id ai.branespace.system.caller_probe \
  --capability-name system.provider_probe.observe \
  --plugin-source-root plugins
```

Optional provider id disambiguation:

```bash
branespace capability-admissions inspect \
  --caller-plugin-id ai.branespace.system.caller_probe \
  --capability-name system.provider_probe.observe \
  --provider-id ai.branespace.system.provider_probe.default \
  --plugin-source-root plugins
```

The command should print deterministic, script-inspectable output. Admission
states of `admitted`, `denied`, `not_routed`, and `unavailable` are successful
inspection results and should exit 0. Invalid input should exit non-zero.
Missing or uninitialized home should produce an unavailable inspection result
without creating a database.

The output should include:

- Branespace home;
- caller plugin id;
- capability name;
- requested provider id, when supplied;
- admission state;
- admission reason;
- route state and route reason;
- provider count and bounded omitted count;
- selected provider id, provider plugin id, capability name, and risk class
  when selected;
- permission allowed state and permission reason when a selected provider
  exists;
- caller active status;
- whether the active caller declares the requested capability;
- bounded source, runtime, and grant-read diagnostics needed to explain
  unavailable states.

## Admission Semantics

Admission should be fail-closed:

```text
database, source catalog, runtime loading, or grants unavailable
-> unavailable

route state is none, ambiguous, invalid_provider, or capability_mismatch
-> not_routed

route state is selected and selected-provider permission allows
-> admitted

route state is selected and selected-provider permission denies
-> denied
```

If the caller omits `provider_id` and exactly one active provider matches the
capability, routing selects that provider and admission may proceed.

If the caller omits `provider_id` and multiple active providers match, routing
returns `ambiguous` and admission returns `not_routed`. ADR-029 must not select
the first provider.

If the caller supplies a matching explicit provider id, routing selects that
provider even when multiple providers exist for the capability. Admission then
evaluates permission policy against that selected provider descriptor.

If the selected provider descriptor does not provide the requested capability,
the selected-provider permission entrypoint must deny rather than silently
using the descriptor. The app-service should normally avoid this state by using
`CapabilityRoutePolicy`, but the kernel permission boundary should still guard
against direct misuse.

## Relationship To Permission Decisions

ADR-029 extends permission policy for selected-provider admission. It should not
remove or weaken the ADR-027 permission decision inspection path.

Existing `PermissionBroker.decide(...)` remains conservative and can continue
to deny ambiguous capabilities. The new selected-provider entrypoint should
reuse the same policy checks:

- caller plugin must be active;
- caller must declare the requested capability;
- matching durable grant allows;
- low-risk selected provider allows without an explicit grant;
- medium, high, critical, and physical risk classes require an explicit grant.

The effective risk class still comes from the selected provider descriptor, not
from caller input.

## Relationship To Routing

Admission depends on routing but does not own routing.

ADR-029 should reuse `CapabilityRoutePolicy`. It should not duplicate route
selection rules in the app-service layer, `PermissionBroker`, or CLI.

Route states remain independently inspectable through ADR-028. Admission merely
turns a selected route into a permission question, or reports `not_routed` when
no selected provider exists.

ADR-029 does not add durable route defaults or route mutation commands.

## Relationship To Provider Invocation

ADR-029 does not register provider callables and does not invoke providers.

The first invocation ADR should later use this shape:

```text
route selection
-> selected-provider permission admission
-> provider request validation
-> provider invocation
-> durable event/job/run/move result
```

Until that future ADR exists, admission inspection is only a diagnostic query.
It must not call plugin-owned provider functions, runtime objects, network APIs,
shell commands, model APIs, or device APIs.

## Relationship To Runtime Loading

Admission inspection depends on active provider descriptors and active caller
requirements, so the app-service query may call the existing runtime-loading
service for activated plugins.

The inspection must preserve these constraints:

- source discovery, install, enable, activation preflight, and activation
  remain separate from runtime loading;
- runtime loading imports only activated plugin runtime modules with Python
  entrypoints;
- runtime loading validates provider descriptors against activated
  declarations;
- runtime loading publishes active provider descriptors and active caller
  requirements as process-local state;
- runtime loading remains diagnostic and does not persist active providers,
  callers, routes, admission decisions, or selected providers;
- app lifecycle delivery is not triggered.

Source discovery errors, source conflicts, lifecycle errors, activation errors,
runtime import failures, runtime entrypoint failures, provider validation
failures, and permission grant read failures should make admission inspection
unavailable with clear diagnostics.

## Relationship To Permission Grants

Admission inspection may read durable permission grants as local policy state.
It must not create, update, revoke, prompt for, or validate grants beyond the
existing broker matching semantics.

The existing CLI grant command remains the grant mutation path. ADR-029 adds no
new command origin and no command admission path because admission inspection is
a read-only query.

## Relationship To HTTP

This ADR does not add HTTP routes.

HTTP remains read-only and unchanged. A future ADR may add a read-only HTTP
admission endpoint after the CLI/app-service result shape is proven. Mutating
HTTP remains out of scope until a separate HTTP command policy ADR designs
local authority, browser origin policy, CSRF, idempotency, and response
semantics.

## Boundaries

This ADR does not add:

- provider callable registration;
- provider invocation;
- provider request schemas;
- provider response schemas;
- durable invocation events;
- jobs, runs, or moves;
- provider routing defaults;
- durable route tables;
- route mutation commands;
- permission grant creation, revocation, prompts, scopes, or expiration;
- generic command dispatch;
- plugin runtime command APIs;
- generic event appending;
- HTTP endpoints;
- HTTP mutation;
- settings writes or validators;
- migrations;
- frontend or shell UI work;
- background workers;
- new checked-in provider or caller plugins;
- marketplace, signing, sandboxing, or provenance enforcement.

The admission query must not pass raw stores, database connections, service
locators, provider routers, permission mutators, or direct plugin implementation
objects into plugin runtime code.

## Testing Requirements

The implementation should prove:

1. Selected-provider permission policy validates caller plugin id, capability
   name, and selected provider descriptor.
2. Existing `PermissionBroker.decide(...)` behavior remains unchanged for
   unambiguous, none, and ambiguous provider cases.
3. With provider and caller probes activated, admission for
   `system.provider_probe.observe` is `admitted` through the low-risk selected
   provider path.
4. With two active providers for the same capability and no explicit provider
   id, admission is `not_routed` with route state `ambiguous`.
5. With two active providers and a matching explicit provider id, admission
   evaluates permission against the selected provider.
6. Unknown explicit provider id returns `not_routed` with route state
   `invalid_provider`.
7. Explicit provider id for another capability returns `not_routed` with route
   state `capability_mismatch`.
8. Higher-risk selected providers deny without a matching durable grant.
9. Matching durable grants admit higher-risk selected providers.
10. Caller not active denies when a route is selected.
11. Caller that did not declare the capability denies when a route is selected.
12. Missing or uninitialized home reports unavailable without creating a
    database.
13. Source discovery errors and source conflicts report unavailable.
14. Runtime loading failures report unavailable.
15. Permission grant read failures report unavailable.
16. Admission inspection does not append events.
17. Admission inspection does not create, update, or revoke grants.
18. Admission inspection does not activate, enable, install, or disable plugins.
19. Admission inspection does not trigger app lifecycle ready delivery or
    runtime observations.
20. CLI admission inspection prints deterministic `admitted`, `denied`,
    `not_routed`, and `unavailable` results.
21. CLI admission inspection exits 0 for inspection states and exits non-zero
    for invalid input.
22. HTTP remains unchanged.
23. Architecture tests prevent admission inspection from importing HTTP,
    top-level `plugins/`, provider invocation paths, or mutation command paths.

Tests should use the real repo-local source root `plugins/` for the provider
probe and caller probe happy path, and temporary plugin fixtures for
multi-provider, higher-risk, mismatch, and failure cases. Tests must not add
first-party bootstrap shortcuts.

## Consequences

branespace gains a single inspectable gate immediately before future provider
invocation:

```text
route selected? -> permission admitted?
```

The design keeps provider coexistence valid, keeps ambiguity fail-closed, and
lets explicit provider ids disambiguate without turning permission policy back
into hidden routing. It also creates a stable seam for a future provider
invocation ADR without introducing callable providers, durable execution, HTTP,
or plugin trust changes in this slice.

The local node remains blank by default. Source catalog presence, installation,
enablement, activation, route selection, and permission grants still do not
invoke providers or create durable admission records.
