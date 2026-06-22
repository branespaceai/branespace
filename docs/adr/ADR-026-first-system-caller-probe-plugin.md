# ADR-026: First System Caller Probe Plugin

Date: 2026-06-22

## Status

Accepted

## Context

ADR-024 made durable permission grants dogfoodable through a CLI-origin command
without routing or invocation. ADR-025 then added the first checked-in
first-party plugin that declares a provided capability and runtime-registers a
matching active provider descriptor.

The permission broker already evaluates a request against process-local active
provider descriptors, active caller requirements, and durable permission
grants. However, the caller side of that runtime path is still mostly proven by
fixtures. A checked-in first-party plugin does not yet declare a required
capability and become a runtime-loaded active caller through the ordinary
source catalog, install, enable, activate, runtime load, and inspection path.

The next slice should dogfood the active caller requirement path without making
any capability request callable. The goal is to prove that a normal repo-local
plugin can become a runtime-loaded caller whose declared requirement is visible
to `ActiveCapabilityRegistry`, while preserving the existing boundaries:
activation is not runtime loading, a required capability is not a permission
grant, an active requirement is not routing, and a permission decision is not
provider invocation.

## Options Considered

### Option A: Keep Using Test-Only Caller Fixtures

Continue proving active caller requirements only with temporary plugin fixtures
and direct registry construction in tests.

This keeps the repo-local plugin catalog smaller, but it leaves the normal
first-party plugin path unproven for caller requirements. ADR-025 closed that
gap for providers; caller requirements should receive the same treatment before
permission decision inspection is exposed.

### Option B: Add A First System Caller Probe Plugin

Add a new repo-local plugin under:

```text
plugins/system.caller_probe/
```

with canonical plugin id:

```text
ai.branespace.system.caller_probe
```

The manifest declares one required capability:

```text
system.provider_probe.observe
```

The plugin has a minimal Python runtime entrypoint so runtime loading can admit
the plugin as an active caller. The entrypoint registers no providers, no app
lifecycle hooks, no observations, and no operational behavior.

This dogfoods the active caller requirement path while keeping the slice
strictly diagnostic and inspectable.

### Option C: Add Permission Decision Inspection Now

Add a read-only app-service, CLI, or HTTP diagnostic that asks the permission
broker whether a caller plugin may request a capability.

This is likely the next useful slice after a real caller probe exists, but
doing it first would keep the end-to-end caller side fixture-heavy or require a
test-only plugin. It would also pressure API shape for permission decisions
before the repo-local caller contract is proven.

## Decision

Use Option B.

Add a new repo-local diagnostic plugin named `System Caller Probe` with
canonical plugin id:

```text
ai.branespace.system.caller_probe
```

The directory name should be:

```text
plugins/system.caller_probe/
```

The plugin declares one required capability:

```text
system.provider_probe.observe
```

and declares no provided capabilities.

The runtime entrypoint should exist only to let the normal runtime loading path
admit the plugin as an active caller. It should not stage any runtime
contribution through the registration context.

## Plugin Contract

The manifest should declare only the minimum required fields:

- id: `ai.branespace.system.caller_probe`
- name: `System Caller Probe`
- version: `0.1.0`
- type: `system`
- entrypoints: `{"python": "caller_probe:register"}`
- capabilities.provides: `[]`
- capabilities.requires:
  - `system.provider_probe.observe`
- brane_types: `[]`
- relation_types: `[]`
- event_types: `[]`
- projections: `[]`
- streams: `[]`
- migrations: `[]`
- settings_schema: `{}`

The runtime module should define only a no-op registration function:

```python
def register(context):
    return None
```

The module should not import branespace internals. It receives the runtime
registration context only because the existing runtime entrypoint contract
passes one. It must not use that context to register providers, hooks,
observations, commands, grants, settings, or other behavior.

## Relationship To The Provider Probe

The caller probe requires the provider probe capability:

```text
system.provider_probe.observe
```

This is a diagnostic dependency between contracts, not a direct plugin import
or private plugin call. The caller probe must not import the provider probe
runtime module, access its implementation, or assume a concrete provider id.

Activation preflight should use the existing dependency satisfiability rules.
The caller probe should activate only when the required capability has a valid
enabled provider candidate in the supplied source catalog. Runtime loading is
still required before the provider probe becomes an active provider and the
caller probe becomes an active caller.

## Runtime And Inspection Semantics

The plugin remains explicitly activated only. Source catalog presence,
installation, enablement, activation preflight, and activation must not import
the runtime module and must not register active caller state.

The normal chain is:

```text
source discovery
-> install
-> enable
-> activation preflight dependency satisfiability
-> activate
-> runtime load
-> publish process-local ActivePluginDescriptor with required capability
-> keep active provider descriptors unchanged
```

When both the provider probe and caller probe are activated and runtime-loaded:

- `ai.branespace.system.provider_probe` should load with provider id
  `ai.branespace.system.provider_probe.default`;
- `ai.branespace.system.caller_probe` should load with no provider ids;
- `ActiveCapabilityRegistry.required_by("system.provider_probe.observe")`
  should include `ai.branespace.system.caller_probe`;
- `ActiveCapabilityRegistry.required_by_plugin(
  "ai.branespace.system.caller_probe"
  )` should include `system.provider_probe.observe`;
- active provider descriptors should still come only from provider
  registrations, not caller requirements.

Read-only HTTP runtime inspection may report the caller probe as a loaded plugin
with an empty provider id list because that shape already exists. ADR-026 does
not require HTTP to expose active caller requirements. A later permission
decision inspection ADR can decide whether and how to expose broker decisions.

## Boundaries

This plugin must not:

- expose a callable provider implementation;
- implement provider invocation;
- implement capability routing or selection;
- ask the permission broker for a decision;
- request, create, or inspect permission grants;
- add permission prompts;
- declare provided capabilities;
- declare or run migrations;
- create plugin-owned storage;
- add settings schemas or settings validators;
- read or write secrets;
- register app lifecycle hooks;
- record plugin runtime observations;
- start background workers or loops;
- create jobs, runs, or moves;
- register HTTP routes;
- add mutating HTTP endpoints;
- import `plugins` or `plugins.*`;
- import the provider probe runtime module;
- import branespace app, server, surface, data-layer, or kernel internals;
- receive raw database connections, event stores, service locators, HTTP
  routers, provider routers, permission brokers, or another plugin's
  implementation objects.

The only runtime effect is successful runtime loading of the plugin, which lets
the existing runtime loader publish the plugin's activated required capability
as process-local active caller metadata.

## Testing Requirements

The implementation should prove the full dogfood chain using the real
repo-local source root `plugins/` and a temporary local home:

1. Source discovery sees `ai.branespace.system.caller_probe` as inert source
   catalog data.
2. Source discovery alone does not import `caller_probe.py`.
3. The manifest declares no provided capabilities and exactly one required
   capability: `system.provider_probe.observe`.
4. Installing and enabling the caller probe do not import runtime code and do
   not register active caller requirements.
5. Caller probe activation fails cleanly when no activation-valid provider
   candidate for `system.provider_probe.observe` is available.
6. Caller probe activation succeeds through normal dependency satisfiability
   when the provider probe is available as an enabled activation-valid source
   candidate.
7. Activation does not import caller runtime code and does not register active
   caller requirements.
8. Runtime loading imports only currently activated runtime modules.
9. Runtime loading reports the caller probe as `loaded` with no provider ids.
10. Runtime loading records the caller probe as an active plugin requiring
    `system.provider_probe.observe`.
11. Runtime loading keeps active provider descriptors limited to provider
    runtime registrations.
12. Read-only HTTP runtime inspection reports the caller probe as loaded with
    no provider ids and does not expose mutation or invocation behavior.
13. Source-only, enabled-but-not-activated, disabled, and missing-entrypoint
    states remain inert and register no active caller requirement for the
    caller probe.
14. Existing architecture tests continue to prove that top-level `plugins/` is
    not a Python package, branespace source does not import `plugins.*`, HTTP
    remains read-only, and runtime import mechanics are confined to the app
    plugin runtime service.

Tests must not add a first-party plugin bootstrap shortcut. They should use the
same app-service install, enable, and activate commands available to normal
plugins.

## Consequences

branespace gains its first checked-in first-party plugin that declares a
required capability and becomes a runtime-loaded active caller through the
normal plugin lifecycle.

The decision keeps caller identity, provider identity, capability declaration,
activation, runtime loading, permission grants, permission decisions, routing,
and invocation separate.

The local node remains blank by default. Users or tests must explicitly install,
enable, and activate the caller probe before it can runtime-load and appear as
an active caller.

After this ADR, a narrow read-only permission decision inspection ADR can use
real repo-local system probes for both sides of the broker input:

```text
active provider descriptor
+ active caller requirement
+ durable grants
-> PermissionBroker decision
```

That future ADR should still avoid provider invocation and routing.

## Out Of Scope

This ADR does not implement:

- permission broker decision inspection;
- provider invocation;
- provider routing or selection defaults;
- permission prompts;
- automatic permission grant creation;
- durable active caller tables;
- durable provider tables;
- durable runtime-loaded tables;
- durable runtime attempt events;
- settings validation;
- secret handling;
- event consumers;
- projection runners;
- stream handlers;
- background workers;
- app lifecycle hooks for the caller probe;
- runtime observations for the caller probe;
- plugin-defined HTTP routes;
- mutating HTTP endpoints;
- frontend or shell work.
