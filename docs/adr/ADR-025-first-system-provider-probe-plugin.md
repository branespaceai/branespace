# ADR-025: First System Provider Probe Plugin

Date: 2026-06-22

## Status

Proposed

## Context

ADR-015 established that active capability providers come from explicit runtime
provider descriptors, not manifests, activation state, permission grants, or
caller input. ADR-016 made runtime loading the process-local phase that imports
activated plugin runtime code and publishes validated active provider
descriptors. ADR-017 through ADR-021 then split runtime contribution facets,
mounted runtime startup, lifecycle delivery, and the first narrow runtime host
write path. ADR-022 added the first repo-local runtime dogfood plugin, but that
plugin intentionally registers no provider descriptors. ADR-024 added a
registry-only CLI command for durable permission grants without provider
routing or invocation.

The provider descriptor path is therefore implemented but still mostly proven
with temporary test fixtures. A checked-in first-party plugin does not yet
declare a capability and register a matching runtime provider descriptor
through the normal source catalog, install, enable, activate, runtime load,
mount, and read-only inspection path.

The next slice should dogfood provider descriptor admission without making any
provider callable. The goal is to prove that a normal repo-local plugin can
become an inspected active provider while preserving the existing boundaries:
activation is not runtime loading, active provider registration is not routing,
permission grants are not provider selection, and HTTP remains read-only.

## Options Considered

### Option A: Add Permission Decision Inspection First

Add a local command or read service that asks the permission broker whether a
caller plugin would be allowed to request a capability.

This would make grants easier to reason about, but it still depends on active
provider descriptors. Building decision inspection before a repo-local provider
descriptor plugin would keep provider admission dogfooding fixture-based.

### Option B: Add A First System Provider Probe Plugin

Add a new repo-local plugin under:

```text
plugins/system.provider_probe/
```

with canonical plugin id:

```text
ai.branespace.system.provider_probe
```

The manifest declares one low-risk provided capability. The runtime entrypoint
registers one matching provider descriptor through `context.provide_capability`.
The provider is inert: it has no invocation function, no route, no worker, no
settings, no secrets, no migration, and no lifecycle hook.

This dogfoods the existing provider descriptor admission path while keeping the
slice strictly inspectable.

### Option C: Add Durable Provider Admission Events

Append durable events when runtime loading admits active provider descriptors.

This may become useful for observability, but active providers are current
process-local facts. Durable admission history would be easy to misread as
current availability after process restart. Runtime attempt events or provider
observation events should wait until provider operation or runtime audit
requirements are clearer.

## Decision

Use Option B.

Add a new repo-local diagnostic plugin named `System Provider Probe` with
canonical plugin id:

```text
ai.branespace.system.provider_probe
```

The directory name should be:

```text
plugins/system.provider_probe/
```

The plugin declares one provided capability:

```text
system.provider_probe.observe
```

with risk class:

```text
low
```

The runtime entrypoint registers one active provider descriptor:

```text
provider_id: ai.branespace.system.provider_probe.default
provider_plugin_id: ai.branespace.system.provider_probe
capability_name: system.provider_probe.observe
risk_class: low
```

The provider id is distinct from the plugin id and globally descriptive enough
for the local node. It is still only a process-local descriptor identity, not a
durable provider table row and not a routing binding.

## Plugin Contract

The manifest should declare only the minimum required fields:

- id: `ai.branespace.system.provider_probe`
- name: `System Provider Probe`
- version: `0.1.0`
- type: `system`
- entrypoints: `{"python": "provider_probe:register"}`
- capabilities.provides:
  - name: `system.provider_probe.observe`
  - risk_class: `low`
- capabilities.requires: `[]`
- brane_types: `[]`
- relation_types: `[]`
- event_types: `[]`
- projections: `[]`
- streams: `[]`
- migrations: `[]`
- settings_schema: `{}`

The runtime module should define only a registration function:

```python
def register(context):
    context.provide_capability(
        provider_id="ai.branespace.system.provider_probe.default",
        capability_name="system.provider_probe.observe",
        risk_class="low",
    )
```

The module should not import branespace internals. It receives all authority
through the runtime registration context.

## Boundaries

This plugin must not:

- expose a callable provider implementation;
- implement provider invocation;
- implement capability routing;
- request or create permission grants;
- add permission broker decision APIs;
- declare required capabilities;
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
- import branespace app, server, surface, data-layer, or kernel internals;
- receive raw database connections, event stores, service locators, HTTP
  routers, provider routers, or another plugin's implementation objects.

The only runtime contribution is the active provider descriptor staged through
`RuntimeRegistrationContext.provide_capability(...)` and admitted by the
existing runtime loading validation path.

## Runtime And Inspection Semantics

The plugin remains explicitly activated only. Source catalog presence,
installation, enablement, activation preflight, and activation must not import
the runtime module and must not register the active provider descriptor.

The normal chain is:

```text
source discovery
-> install
-> enable
-> activate
-> runtime load
-> validate provider descriptor against activated contracts
-> publish process-local ActiveCapabilityRegistry descriptor
-> read-only runtime inspection reports the active provider
```

Runtime loading may import `provider_probe.py` only after activation has
admitted the current manifest identity. Runtime import mechanics remain
confined to `branespace.app.services.plugin_runtime`.

Read-only HTTP runtime inspection may report the active provider descriptor
when the plugin is activated and runtime-loaded. That inspection must not
invoke the provider, route a capability, create grants, append provider events,
or mutate local state beyond the existing runtime loading performed by server
composition.

The general capability catalog remains a source-declaration catalog and may
continue to report `active_provider_count` as zero unless a separate ADR
deliberately composes mounted runtime state into that read model. Provider
descriptor inspection for this slice belongs in the existing runtime
inspection surface.

## Provider Validation

The existing runtime validation rules remain the authority boundary:

- the provider plugin id must match the loaded plugin id;
- the provider capability must be declared in the activated manifest;
- the provider risk class must match the activated capability declaration;
- provider ids must be non-empty and unpadded;
- provider ids must be distinct from plugin ids;
- duplicate provider ids fail provider validation;
- provider registration is process-local and atomic per runtime loading result.

ADR-025 does not change `ActiveCapabilityRegistry` semantics. It dogfoods the
existing registry and validation path with a checked-in first-party plugin.

## Testing Requirements

The implementation should prove the full dogfood chain using the real
repo-local source root `plugins/` and a temporary local home:

1. Source discovery sees `ai.branespace.system.provider_probe` as inert source
   catalog data.
2. Source discovery alone does not import `provider_probe.py`.
3. Installing and enabling the plugin do not import runtime code and do not
   register active providers.
4. Activation admits the plugin but does not import runtime code and does not
   register active providers.
5. Runtime loading imports only the activated provider probe runtime module.
6. Runtime loading reports the plugin as `loaded` with provider id
   `ai.branespace.system.provider_probe.default`.
7. Runtime inspection reports exactly one active provider descriptor for the
   plugin with capability `system.provider_probe.observe` and risk class `low`.
8. Plain server construction and read-only HTTP runtime inspection remain
   read-only and do not invoke any provider.
9. Source-only, enabled-but-not-activated, disabled, and missing-entrypoint
   states remain inert and register no active provider for the probe.
10. A mismatch between manifest capability declaration and runtime provider
    descriptor fails provider validation and publishes no partial active
    provider descriptor.
11. Existing architecture tests continue to prove that top-level `plugins/` is
    not a Python package, branespace source does not import `plugins.*`, and
    runtime import mechanics are confined to the app plugin runtime service.

Tests must not add a first-party plugin bootstrap shortcut. They should use the
same app-service install, enable, and activate commands available to normal
plugins.

## Consequences

branespace gains its first checked-in first-party plugin that declares and
runtime-registers an active provider descriptor. This makes the provider
admission boundary visible through ordinary runtime inspection without making a
provider callable.

The decision keeps provider identity, plugin identity, capability declaration,
activation, runtime loading, permission grants, routing, and invocation
separate.

The local node remains blank by default. Users or tests must explicitly install,
enable, and activate the provider probe before it can runtime-load and appear
as an active provider.

## Out Of Scope

This ADR does not implement:

- provider invocation;
- provider routing or selection defaults;
- permission broker decision inspection;
- permission prompts;
- automatic permission grant creation;
- durable provider tables;
- durable provider admission events;
- runtime-loaded tables;
- settings validation;
- secret handling;
- event consumers;
- projection runners;
- stream handlers;
- background workers;
- app lifecycle hooks for the provider probe;
- plugin runtime observations for the provider probe;
- plugin-defined HTTP routes;
- mutating HTTP endpoints;
- frontend or shell work.
