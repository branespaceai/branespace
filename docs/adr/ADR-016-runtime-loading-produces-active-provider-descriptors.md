# ADR-016: Runtime Loading Produces Active Provider Descriptors

Date: 2026-06-19

## Status

Accepted

Extended by ADR-117: source capability-contract packages and compatibility
references do not change a mounted runtime generation. A running server uses
one startup-mounted provider/handler snapshot for both preflight and invocation;
changed executable releases require explicit lifecycle rollover and restart.

Extended by ADR-118: revision-pinned plugin modules execute from one bounded
host-verified byte snapshot, provider contract identities publish as separate
sidecars, and the four-field active provider descriptor remains unchanged.

## Context

branespace now has inert source discovery, durable installed/enabled/disabled
plugin lifecycle state, activation preflight, activation events,
plugin-owned migration orchestration during activation, activated contract read
models, durable permission grants, and an `ActiveCapabilityRegistry` that
accepts explicit active plugin and provider descriptors.

The next boundary is runtime loading. Runtime loading is the first phase that
may import plugin runtime code. That makes it qualitatively different from
source discovery, installation, enablement, activation preflight, activation,
activated contract catalogs, and declared source catalogs. Those earlier phases
must stay inert and must not accidentally make a plugin callable.

The system must support a wide plugin space:

- model provider plugins with many model-specific providers;
- capability-specific plugins such as image generation, MCP calling, browser
  control, code execution, or embedding generation;
- integration plugins for systems such as GitHub, Google Docs, local files, or
  internal LAN databases;
- plugins that provide no invokable capability but contribute contracts,
  settings schemas, surfaces, projections, streams, or private implementation
  storage;
- future plugin behavior that cannot be predicted now.

This variability requires a strict distinction:

```text
plugin = package / participant / contract owner
capability = semantic operation type
provider = concrete runtime implementation of a capability
router = policy-aware selector of a provider
```

ADR-015 established that active capability providers come from explicit
runtime provider descriptors. This ADR defines the boundary that produces those
descriptors.

## Options Considered

### Option A: Activation Registers Active Providers

Treat activation-admitted capability declarations as active providers.

This keeps startup simple, but it collapses activation and runtime loading.
It would make manifest data look callable without importing the provider
runtime or proving the provider exists in the process. It also loses provider
identity because a plugin id is not a provider id.

### Option B: Runtime Loading Stages And Validates Provider Descriptors

Load plugin runtime code only after activation has admitted the plugin's
contracts and any required plugin-owned migration phase is current. The loader
collects provider descriptors from the loaded runtime, validates them against
activated contracts, then registers them in the process-local
`ActiveCapabilityRegistry`.

This preserves the activation/runtime boundary and gives future routing a
concrete provider identity without introducing invocation or routing yet.

### Option C: Add Durable Runtime And Provider Tables Now

Persist runtime-loaded state and active provider descriptors in SQLite.

This is premature. Current provider availability is process state: after a
restart, a durable row would not prove that code is loaded or callable. Durable
runtime attempt events may be useful later for audit and diagnostics, but they
should not be introduced before the runtime loading boundary itself is stable.

### Option D: Let Routing Or Invocation Load Providers Lazily

Defer runtime loading until a capability request needs a provider, then import
runtime code as part of routing or invocation.

This hides a privileged operational boundary inside request execution. It
would make routing responsible for import failures, provider registration,
contract validation, and policy inputs. That is too much responsibility for the
router and would make failures harder to inspect.

## Decision

Use Option B.

Runtime loading is the process-local phase that imports activated plugin
runtime code and collects runtime contributions. For the first runtime-loading
slice, the only runtime contribution admitted by this ADR is active capability
provider descriptors.

Runtime loading is not activation. It is not provider routing. It is not
provider invocation. It is not permission grant creation. It is not settings
validation, projection execution, stream subscription, or frontend behavior.

The phase meanings are:

- `enabled`: durable administrative intent that a plugin may participate in
  the local node, subject to activation and runtime phases.
- `activated`: durable contract admission for a specific plugin id, version,
  source manifest path, and manifest digest. Activation may orchestrate
  plugin-owned migrations, but it does not import runtime code.
- `runtime_loaded`: process-local fact that plugin runtime code has been
  imported for the current process and its runtime contributions have passed
  validation for the current activated contract identity.
- `active provider`: process-local runtime descriptor for one concrete
  callable provider exposed by a runtime-loaded plugin.
- `failed`: a phase outcome, not a plugin lifecycle state. Runtime loading
  failures are runtime-loading failures.

## Runtime Loading Inputs

Runtime loading may use only activation-admitted local-node state as its
authority boundary:

- the enabled lifecycle record;
- the current activation success for the same lifecycle version, source path,
  and activation manifest digest;
- activated plugin contracts derived from that state;
- the activation-matched source manifest path and runtime entrypoint metadata;
- any plugin-owned migration success implied by activation success.

Runtime loading must not derive active providers directly from:

- source-discovered manifests;
- installed or enabled lifecycle records alone;
- activation preflight diagnostics;
- activation events without current source/lifecycle identity matching;
- declared capability catalogs;
- activated capability declarations without a loaded runtime contribution;
- durable permission grants;
- caller request payloads;
- frontend or surface hints.

## Runtime Loading Ownership

The kernel may define descriptor types, validation rules, registries, and
phase-independent domain services. The kernel must not import plugin runtime
modules and must not depend on `importlib`, plugin source paths, or concrete
plugin packages.

Runtime imports belong in the application/runtime composition layer, such as
`branespace.app.runtime` or transport-neutral services under
`branespace.app.services`. That layer may compose:

- source path resolution for an activation-matched manifest;
- import/entrypoint loading;
- activated contract lookup;
- staged provider descriptor collection;
- validation against kernel rules;
- process-local registry publication.

`data_layer` owns persistence only and must not import plugin runtime code.
`surfaces/http` remains an inbound query/command surface and must not import
plugin runtime code directly. The top-level `plugins/` directory remains a
source catalog, not a Python package that branespace imports as `plugins.*`.

## Provider Descriptor Registration

A runtime-loaded plugin may register zero, one, or many provider descriptors.
A plugin with zero providers may still be runtime-loaded for future runtime
contributions, but the first implementation should focus on provider
descriptors only.

Provider descriptor registration must be staged per plugin:

```text
load runtime module
-> collect provider descriptors
-> validate descriptors against activated contracts
-> publish active plugin/caller descriptor and provider descriptors atomically
   to the process-local ActiveCapabilityRegistry
```

If validation fails, no partial provider registration for that plugin should
remain in the active registry.

For the first implementation, validation must require:

- the provider plugin id equals the plugin whose runtime is being loaded;
- the plugin is currently enabled and activated for the source identity being
  loaded;
- the plugin's activated capability declarations include the provided
  capability;
- the provider risk class exactly matches the activated capability declaration;
- provider ids are non-empty, stable within the local process, unique among
  provider ids, and disjoint from active plugin ids;
- provider ids remain distinct from plugin ids;
- active caller requirements come from activated capability requirements, not
  from runtime code alone.

Later policy may allow a runtime or policy layer to raise effective risk or
attach richer policy metadata. It must not silently downgrade risk relative to
the activated declaration.

## Runtime Entrypoint Shape

The first runtime API should be narrow. A plugin runtime entrypoint may be
called to return or register descriptors through a branespace-provided runtime
registration context. That context must not expose broad kernel services,
database connections, permission mutation, settings writes, provider routing,
or invocation APIs in the first slice.

The runtime API should be designed so a plugin can explicitly say:

```text
I, plugin X, provide provider Y for capability Z with risk R.
```

It should not make the loader infer providers from manifest capability
declarations.

Python in-process runtime loading is not a security sandbox. Importing plugin
code executes local Python code with process privileges. The first runtime
loading implementation must therefore be treated as a local/trusted plugin
mechanism. Loading untrusted marketplace plugins, OS process isolation, WASM,
containers, seccomp, code signing, and permissioned sandbox execution require
separate future decisions.

## Current Runtime State And Failures

For the first runtime-loading slice, current runtime-loaded state is
process-local. It is rebuilt by runtime loading after process start or reload.
No SQLite `runtime_loaded` table, active provider table, materialized view,
plugin lifecycle JSON cache, or durable active-provider registry should be
introduced.

Runtime loading should return explicit diagnostics for each attempted plugin:

- `loaded`;
- `skipped_not_activated`;
- `skipped_no_runtime_entrypoint`;
- `failed_import`;
- `failed_entrypoint`;
- `failed_provider_validation`.

These diagnostics are process results, not durable current state. Later ADRs
may introduce durable runtime attempt events for audit, such as
`kernel.plugin.runtime_load.succeeded` and
`kernel.plugin.runtime_load.failed`. If introduced, those events must represent
historical attempts, not current provider availability after restart.

## Startup And Reload Semantics

Runtime loading should be idempotent for a process. Re-loading the same plugin
for the same activated source identity should replace that plugin's staged
runtime contributions without duplicating providers or leaving stale providers.

The first implementation should expose a transport-neutral runtime loading
operation that can be called by process composition. It must not automatically
run during source discovery, installation, enablement, activation preflight, or
activation.

A future server startup path may call the same operation for activated plugins
so eligible providers work out of the box. A future explicit reload command may
also call it. Both must use the same runtime loading boundary and must not
bypass activated-contract validation.

Surface request payloads may eventually express user intent, such as a desired
provider or modality. They must not directly load plugins or register
providers. They are inputs to future routing or activation workflows, not to
the runtime import boundary itself.

## Interaction With Routing And Permissions

`ActiveCapabilityRegistry` remains a registry, not a router. It may list active
providers and detect ambiguity. It must not choose providers by cost, privacy,
latency, locality, modality, defaults, role bindings, or user preference.

The future router must choose one active provider descriptor before permission
evaluation and invocation. Until routing exists, single-provider convenience
lookups may continue to deny ambiguous providers.

The permission broker must continue to derive effective risk from the selected
active provider descriptor. Durable permission grants remain local-node policy
state and do not load runtime code, create providers, or select providers.

## First Implementation Slice

After this ADR is accepted, the first implementation should:

- add a transport-neutral runtime loading service boundary in the application
  layer;
- keep import mechanics out of the kernel, data layer, and HTTP surface;
- use activated contracts as the authority input;
- define a narrow runtime registration context for provider descriptors;
- stage and validate descriptors before publishing them to
  `ActiveCapabilityRegistry`;
- support loaded, skipped, and failed diagnostic results in memory;
- add tests proving source discovery, activation, and activated-contract
  queries still do not import runtime modules or populate active providers;
- keep active providers process-local and rebuildable.

The first implementation may use test plugin runtime fixtures to prove import
and registration behavior. It must not add real OpenAI, Gemini, MCP,
Midjourney, GitHub, database gateway, browser, code interpreter, chat,
frontend, or model invocation behavior.

## Out Of Scope

This ADR does not implement:

- capability routing;
- provider invocation;
- model calls;
- tool execution;
- MCP client or server execution;
- code interpreter behavior;
- projection runners;
- stream subscriptions;
- settings write validation;
- permission prompt UX or grant mutation;
- mutating HTTP endpoints;
- provider defaults or role bindings;
- cost, privacy, locality, modality, or latency routing;
- durable runtime-loaded tables or active provider tables;
- durable runtime load events in the first slice;
- plugin sandboxing or untrusted marketplace execution;
- real first-party model, integration, LAN database, image generation, or
  external service plugins;
- frontend or shell work.

## Consequences

The project gains a precise boundary between activated contracts and live
runtime contributions.

Plugins can be broad containers for contracts, settings schemas, projections,
surfaces, streams, and runtime behavior without being collapsed into one
capability provider identity.

Provider descriptors become real runtime facts, not manifest data. Future
routing gets concrete provider identities and metadata without weakening
activation or permission boundaries.

Runtime failures remain inspectable without creating misleading durable current
state. The database stays low-entropy until there is evidence that durable
runtime attempt history or provider observability is needed.

The main risk is that in-process Python plugin loading is not a sandbox. This
is acceptable only for local/trusted early plugins. Untrusted plugin execution
must be designed separately before marketplace-style plugins are loaded.
