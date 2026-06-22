# ADR-028: Capability Provider Routing Boundary

Date: 2026-06-22

## Status

Proposed

## Context

ADR-024 made durable permission grants dogfoodable through a CLI-origin
command. ADR-025 added a checked-in provider probe that runtime-registers an
active provider descriptor. ADR-026 added a checked-in caller probe that
declares a required capability and becomes an active caller after runtime
loading. ADR-027 then made the permission broker decision inspectable without
invoking a provider.

The remaining hidden boundary before provider invocation is provider routing.
Today, `PermissionBroker` asks `ActiveCapabilityRegistry` for a single provider
descriptor for a capability. This is useful for the first policy diagnostic,
but it means provider selection is still implicit inside permission evaluation.
If no provider exists, the broker denies. If more than one provider exists, the
broker denies as ambiguous. That behavior is safe, but it is not yet an
explicit routing boundary.

branespace must expect many plugins to provide the same capability. That is not
an error. A local node may eventually have multiple model providers, multiple
filesystem adapters, multiple artifact stores, multiple channel senders, and
multiple robotics connectors that satisfy the same capability contract. Some
may wrap the same external provider with different privacy, cost, caching,
observability, prompt, or execution strategies.

At the same time, provider selection must not be decided by load order,
filesystem order, source-root order, plugin install order, or arbitrary
sorting. Hidden first-wins routing would make behavior fragile and would create
a security and policy footgun. Generic fan-out is also not a safe default:
many capabilities have side effects, monetary cost, privacy impact, or future
physical-world risk.

Before any provider can be invoked, branespace needs a small deterministic
routing boundary that answers one read-only diagnostic question:

```text
Which active provider, if any, would this capability request route to?
```

That question is separate from:

- permission broker decisions;
- durable permission grants;
- provider invocation;
- command admission for mutations;
- provider request schemas;
- jobs, runs, moves, or durable execution;
- HTTP mutation or read APIs;
- marketplace trust and plugin sandboxing.

## Definitions

A **capability route request** is a read-only query over current process-local
runtime state. It includes:

- capability name;
- optional explicit provider id.

A **capability route decision** is deterministic and inspectable. It includes:

- route state;
- reason;
- capability name;
- optional requested provider id;
- provider count for the capability;
- matching provider descriptors, bounded for diagnostics;
- selected provider descriptor when exactly one provider is selected.

The first route states are:

- `none`: no active provider is registered for the capability;
- `selected`: exactly one provider has been selected;
- `ambiguous`: multiple active providers match and no explicit provider id was
  supplied;
- `invalid_provider`: an explicit provider id was supplied but no active
  provider with that id exists;
- `capability_mismatch`: an explicit provider id exists but provides a
  different capability.

A **provider id** is the process-local identity of one active runtime provider
descriptor. Active provider ids must remain globally unique in
`ActiveCapabilityRegistry` and must remain distinct from active plugin ids.

## Options Considered

### Option A: Keep Routing Implicit In PermissionBroker

Keep the existing behavior where the broker looks up a single descriptor by
capability name and denies ambiguous capabilities.

This is safe for ADR-027, but it leaves provider selection hidden inside
permission policy. It also makes it harder to design later invocation because
the system would lack an explicit place to apply provider id selection, durable
defaults, user/workspace/brane preferences, cost or privacy constraints, and
future routing diagnostics.

### Option B: Add Read-Only Provider Route Inspection

Introduce a small routing policy boundary over `ActiveCapabilityRegistry`.
The first slice is read-only and exposes only app-service and CLI inspection.

Rules:

```text
zero providers for capability
-> none

one provider for capability, no explicit provider id
-> selected

multiple providers for capability, no explicit provider id
-> ambiguous

explicit provider id exists and provides requested capability
-> selected

explicit provider id does not exist
-> invalid_provider

explicit provider id exists for another capability
-> capability_mismatch
```

This makes route selection explicit without invoking providers, mutating
policy, or adding durable defaults.

### Option C: Add Durable Capability Defaults Now

Introduce durable local policy state such as:

```text
capability_name -> default_provider_id
```

This will likely become necessary, but it is premature for this slice. Durable
defaults raise scope questions around user, workspace, brane, channel, agent,
trust tier, and risk-class precedence. They also need mutation commands,
events, migration design, conflict behavior, and future UI. Adding defaults
before route inspection is stable would overfit the first routing surface.

### Option D: Execute All Matching Providers

Treat multiple providers as complementary and route one capability request to
all of them.

Fan-out is valid for event subscribers, observation streams, and future
explicit aggregate capability contracts. It is not safe as the default routing
rule for ordinary capabilities. Calling every provider for a command-like
capability could duplicate side effects, leak private data, multiply cost, or
actuate physical devices more than once.

## Decision

Use Option B.

Add a read-only capability provider routing boundary and CLI diagnostic. The
first slice inspects route selection only; it does not invoke providers and
does not change permission decisions.

The routing boundary belongs in the kernel as deterministic policy over an
`ActiveCapabilityRegistry`. It should not import app services, CLI, HTTP,
SQLite, plugin runtime modules, or data-layer code.

The transport-neutral app-service query composes existing runtime diagnostics:

```text
home + source roots
-> runtime loading diagnostics
-> ActiveCapabilityRegistry
-> CapabilityRouteRequest
-> CapabilityRoutePolicy.decide(...)
-> inspection result
```

Runtime loading remains diagnostic and process-local. The query must not mount
or start runtime state, deliver app lifecycle signals, record runtime
observations, append events, create grants, or invoke providers.

## CLI Shape

Add a read-only CLI diagnostic command:

```bash
branespace capability-routes inspect \
  --capability-name system.provider_probe.observe \
  --plugin-source-root plugins
```

Optional provider id disambiguation:

```bash
branespace capability-routes inspect \
  --capability-name system.provider_probe.observe \
  --provider-id ai.branespace.system.provider_probe.default \
  --plugin-source-root plugins
```

The command should print deterministic, script-inspectable output. A route
state of `none`, `selected`, `ambiguous`, `invalid_provider`, or
`capability_mismatch` is a successful inspection and should exit 0. Invalid
input should exit non-zero. Missing or uninitialized home should produce an
unavailable inspection result without creating a database.

The output should include:

- Branespace home;
- capability name;
- requested provider id, when supplied;
- route state;
- reason;
- provider count for the requested capability;
- selected provider id, provider plugin id, capability name, and risk class
  when selected;
- bounded matching provider descriptors for diagnostics;
- bounded runtime diagnostic counts or errors needed to explain unavailable
  route decisions.

## Routing Semantics

Multiple active providers for the same capability are valid. They are not an
activation error and not a runtime-loading error when their provider ids are
distinct and each descriptor validates against its owning activated plugin
contract.

Duplicate active provider ids remain invalid runtime contributions. Duplicate
ids must continue to fail provider validation during runtime loading, before
route selection receives an `ActiveCapabilityRegistry`.

The first routing slice must not choose the first provider by:

- runtime load order;
- source-root order;
- filesystem order;
- installation order;
- activation sequence;
- provider id sorting;
- plugin id sorting.

If multiple providers match a capability and no explicit provider id is
supplied, routing returns `ambiguous`.

The first routing slice must not execute all matching providers. A later ADR
may introduce explicit aggregate or broadcast capability contract kinds, but
ordinary capabilities route to at most one selected provider.

## Relationship To Permission Decisions

Routing is separate from permission policy.

ADR-027 keeps the existing broker behavior unchanged. The broker still denies
ambiguous capabilities because no selected provider is supplied to it. ADR-028
does not change `PermissionBroker`, durable grants, or permission decision
inspection.

Future invocation should use an explicit pipeline:

```text
route selection
-> permission decision against the selected provider
-> provider invocation
-> durable event/job/run/move result
```

That future design may require a broker input that includes a selected provider
descriptor. ADR-028 should not make that change yet.

## Relationship To Runtime Loading

Route inspection depends on active provider descriptors, so the app-service
query may call the existing runtime-loading service for activated plugins.

The inspection must preserve these constraints:

- source discovery, install, enable, activation preflight, and activation
  remain separate from runtime loading;
- runtime loading imports only activated plugin runtime modules with Python
  entrypoints;
- runtime loading validates provider descriptors against activated
  declarations;
- runtime loading publishes active provider descriptors as process-local state;
- runtime loading remains diagnostic and does not persist active providers,
  selected routes, or routing decisions;
- app lifecycle delivery is not triggered.

Runtime loading failures should make route inspection unavailable with clear
diagnostics, not produce a fabricated route decision.

## Relationship To HTTP

This ADR does not add HTTP routes.

HTTP remains read-only and unchanged. A future ADR may add an HTTP read-only
route inspection endpoint after the CLI/app-service result shape is proven.
Mutating HTTP remains out of scope until a separate HTTP command policy ADR
designs local authority, browser origin policy, CSRF, idempotency, and response
semantics.

## Relationship To Plugin Trust And Marketplace Work

ADR-028 does not make third-party plugin execution safe. The current Python
runtime import path remains suitable for trusted repo-local and explicit local
development plugins only.

Before external marketplace plugins can run as ordinary third-party code,
branespace still needs separate designs for:

- plugin trust tiers;
- artifact provenance and signature verification;
- registry and publisher identity;
- revocation and update policy;
- sandbox/runtime isolation;
- host API authority and capability handles;
- audit semantics for plugin-originated durable effects.

Routing inspection should stay independent from those future trust decisions.
It selects among active descriptors already admitted by the current runtime
loading boundary; it does not decide whether a plugin artifact should be
trusted or executed.

## Boundaries

This ADR does not add:

- provider invocation;
- provider request schemas;
- provider callable function registration;
- provider routing defaults;
- durable route tables;
- route mutation commands;
- permission broker changes;
- permission grant creation, revocation, prompts, scopes, or expiration;
- command admission for the inspection query;
- generic command dispatch;
- plugin runtime command APIs;
- generic event appending;
- HTTP endpoints;
- HTTP mutation;
- settings writes or validators;
- migrations;
- frontend or shell UI work;
- background workers;
- jobs, runs, or moves;
- new checked-in provider or caller plugins;
- marketplace, signing, sandboxing, or provenance enforcement.

The query must not pass raw stores, database connections, service locators,
provider routers, permission mutators, or direct plugin implementation objects
into plugin runtime code.

## Testing Requirements

The implementation should prove:

1. The kernel route policy validates capability name and optional provider id
   as non-empty, unpadded strings.
2. Missing or uninitialized home does not create a database.
3. With no active provider for the capability, route inspection returns
   `none`.
4. With the provider probe activated and runtime-loaded, route inspection for
   `system.provider_probe.observe` returns `selected`.
5. The selected provider includes provider id
   `ai.branespace.system.provider_probe.default`, provider plugin id
   `ai.branespace.system.provider_probe`, capability name
   `system.provider_probe.observe`, and risk class `low`.
6. With two distinct active providers for the same capability, route inspection
   without explicit provider id returns `ambiguous`.
7. With two distinct active providers for the same capability, route inspection
   with a matching explicit provider id returns `selected`.
8. An explicit provider id that does not exist returns `invalid_provider`.
9. An explicit provider id that exists for a different capability returns
   `capability_mismatch`.
10. Duplicate provider ids still fail runtime provider validation and publish
    no partial selected route.
11. Route inspection does not append events.
12. Route inspection does not create, update, or read durable permission grants.
13. Route inspection does not activate, enable, install, or disable plugins.
14. Route inspection does not trigger app lifecycle ready delivery or runtime
    observations.
15. CLI route inspection prints deterministic `selected`, `none`,
    `ambiguous`, `invalid_provider`, `capability_mismatch`, and unavailable
    results.
16. CLI route inspection exits 0 for route states and unavailable diagnostics,
    and exits non-zero for invalid input.
17. HTTP remains unchanged and has no mutating route decorators.
18. Architecture tests continue to prevent direct imports from top-level
    `plugins/`, HTTP command bypasses, and runtime imports outside the app
    runtime-loading boundary.

Tests should use the real repo-local source root `plugins/` for the provider
probe path and temporary plugin fixtures for multiple-provider and mismatch
cases. Tests must not add first-party bootstrap shortcuts.

## Consequences

branespace gains an explicit provider selection boundary before any provider
can be invoked.

The design accepts provider coexistence as normal while refusing hidden
first-wins behavior. It preserves fail-closed ambiguity, keeps route selection
separate from permission policy, and creates a stable seam for future durable
defaults, provider invocation, and selected-provider permission decisions.

The local node remains blank by default. Source catalog presence, installation,
enablement, activation, and grants still do not imply a selected route until
runtime loading publishes active provider descriptors and a route request is
inspected.
