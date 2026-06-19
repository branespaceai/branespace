# ADR-015: Active Capability Providers Come From Runtime Provider Descriptors

Date: 2026-06-19

## Status

Proposed

## Context

branespace now distinguishes source-declared plugin contracts from
activation-admitted plugin contracts. Activated capability declarations are
still declarations. They do not make a capability invokable and must not
populate `ActiveCapabilityRegistry`.

The remaining boundary problem is that `ActiveCapabilityRegistry` currently has
manifest-shaped helpers such as `from_active_manifests` and
`register_active_manifest`. Those helpers were useful while the registry was
only a kernel primitive, but they now encode the wrong mental model: a manifest
or activated declaration can look like an active provider.

ADR-011 already separates capability dependency satisfiability from provider
routing. ADR-012 and ADR-014 reserve active provider registration for a later
runtime boundary. ADR-009 and ADR-010 require the permission broker to derive
effective risk from an active provider descriptor, not from caller input or
grants alone.

Before runtime loading or routing is implemented, the project needs a precise
definition of what active provider descriptors are and how they enter the
registry.

## Options Considered

### Option A: Keep Manifest-Derived Active Registration

Keep `ActiveCapabilityRegistry.from_active_manifests` and treat activated
manifests as the source for active providers.

This is the smallest code change, but it violates the lifecycle boundary. It
would make activation-admitted declarations look invokable before runtime
loading and provider registration exist. It would also make future routing
harder because a plugin id alone is not a provider identity.

### Option B: Require Explicit Runtime Provider Descriptors

Make `ActiveCapabilityRegistry` accept explicit active provider descriptors
only. Descriptors are produced by a future runtime loading and provider
registration boundary. Tests may construct descriptors directly, but source
catalogs, activated-contract catalogs, and manifests must not populate the
registry.

This keeps active provider state process-local and precise while preserving a
clean path to runtime loading and routing.

### Option C: Add Durable Active Provider Tables Now

Persist active provider descriptors in SQLite and derive status/routing from a
durable provider registry.

This is premature. Active providers are tied to process/runtime availability,
loaded code, live adapters, and possibly local resources. A durable table would
look authoritative after process restart even when no provider is loaded.
Durable provider events may be useful later for observability, but they should
not be introduced before runtime loading exists.

## Decision

Use Option B.

Active capability providers come from explicit runtime provider descriptors.
They do not come from source manifests, installed plugins, enabled plugins,
activation preflight, activation events, activated-contract catalogs, or
declared capability catalogs.

An active provider descriptor is a process-local runtime fact that says:

- this runtime-loaded plugin currently offers a callable provider;
- for this capability contract;
- under this provider identity;
- with this effective provider risk class;
- and with enough stable metadata for later policy and routing decisions.

The minimum provider descriptor fields are:

- `provider_id`: a stable non-empty provider id within the local node runtime;
- `provider_plugin_id`: the plugin id whose loaded runtime registered the
  provider;
- `capability_name`: the capability contract offered by the provider;
- `risk_class`: the effective risk class used by the permission broker.

`provider_id` is distinct from `provider_plugin_id`. A single plugin may
register multiple providers for the same capability, such as a fast local model,
a stronger hosted model, a vision model, or an embedding model. Provider
identity must therefore not collapse to plugin id.

The first implementation should keep active provider descriptors in memory.
They are process state, not durable local-node truth. They may be rebuilt by
future runtime loading and provider registration. No SQLite table, materialized
view, lifecycle JSON cache, or durable provider registry should be introduced in
the first descriptor slice.

The registry may also need explicit active plugin/caller entries so the
permission broker can verify that a caller is known and declared the requested
capability. Those caller entries must also be descriptor-like runtime inputs,
not manifests. A caller entry may be constrained by activated capability
requirements, but activation alone must not make the caller active.

Manifest-derived registry helpers such as `from_active_manifests` and
`register_active_manifest` are transitional and should be removed or replaced
in the first implementation after this ADR is accepted. Test helpers may still
create explicit descriptors from concise fixture data, but production registry
APIs must not accept `PluginManifest` as an active-provider input.

Provider descriptor registration must verify, at the registration boundary, that
the provider is consistent with activation-admitted contracts:

- the provider plugin is currently eligible for runtime registration;
- the activated contracts for that plugin include the provided capability;
- the descriptor risk class matches the activated capability declaration for
  the first implementation.

Later policy may deliberately raise an effective risk class or attach richer
policy metadata, but a runtime provider must not silently downgrade the risk
declared in activated contracts.

`ActiveCapabilityRegistry` remains separate from provider routing. It may list
descriptors and detect that multiple active providers exist, but it must not
choose providers by user defaults, role bindings, cost, privacy, modality, or
locality. Routing remains a later subsystem.

The permission broker must evaluate requests against a selected active provider
descriptor. Until routing exists, any single-provider convenience lookup may
continue to deny ambiguous providers. A caller must not supply effective risk.
Durable permission grants remain local-node policy state and do not create or
select active providers.

## First Implementation Slice

After this ADR is accepted, the first code slice should:

- introduce an explicit active provider descriptor type;
- update `ActiveCapabilityRegistry` to register descriptors, not manifests;
- add explicit active caller/requirement registration if needed by the
  permission broker;
- update permission broker tests to construct explicit descriptors;
- remove or deprecate manifest-derived active registry helpers;
- add architecture guardrails preventing source, activation, and
  activated-contract paths from calling manifest-derived active registration;
- keep status/read surfaces reporting zero active providers until a runtime
  registration composition path exists.

The first code slice must not load plugin runtime code, implement
`runtime_loaded`, import plugin modules, call providers, route capabilities,
create permission prompts, write grants, execute plugin SQL, or add mutating
HTTP endpoints.

## Out Of Scope

This ADR does not implement:

- plugin runtime loading;
- durable `runtime_loaded` state;
- provider registration events or tables;
- capability routing;
- provider selection defaults;
- role-specific model bindings;
- cost, privacy, locality, or modality routing;
- permission prompts or grant mutation commands;
- settings validation;
- projection runners;
- stream handlers;
- plugin SQL execution;
- frontend or shell work.

## Consequences

The word `active` keeps its intended meaning: a process-local runtime provider
is available, not merely declared or activated.

Activated contracts become the safe input to future runtime registration
validation, but they still do not make providers invokable.

The permission broker can continue to derive effective risk from active
provider descriptors while avoiding caller-supplied risk and manifest-supplied
authority shortcuts.

Future routing gets the provider identity it needs. Multiple providers for the
same capability can coexist without being treated as activation ambiguity or
collapsed into one plugin id.

The database remains low-entropy. Active provider state stays rebuildable
process state until runtime loading and observability needs justify durable
provider phase events.
