# ADR-016: Runtime Loading Produces Validated Process-Local Contributions

Date: 2026-06-19

## Status

Accepted

Amended by ADR-175 on 2026-10-05 for exact host-admitted startup storage code uses a pre-Core infrastructure lifecycle; ordinary feature activation/loading remains unchanged.

Amended by ADR-170 on 2026-09-25 for a locally paired remote channel route and
host-owned, route-bound single-use approval presenter. Existing grants remain
conjunctive; remote access and outbound disclosure require separate local
authorization. Local CLI and Web authority are not inherited or impersonated.

Amended by ADR-169 on 2026-09-25 for optional notification publication from an
admitted app-lifecycle hook. Exact loaded attribution and callback lifetime are
host-owned; publication is revoked when delivery ends and registration alone
has no notification effect.

Clarified on 2026-09-25 with ADR-118: verified in-process snapshot callbacks
use a private module namespace owned by their loaded release. Independent
callbacks need not serialize unrelated provider I/O merely to swap Python
module names. This changes no activation, grant, currentness, worker-launch,
or uncertain-effect rule. Unpinned legacy loading retains its isolated lane.

Amended by ADR-159 on 2026-09-15: prepared Profile configuration consumes the
published release snapshot and committed dependency changes instead of repeated
source inspection. Out-of-band source edits leave that loaded release in use;
explicit lifecycle changes invalidate affected preparation. New executable
loading and worker launch still verify pinned bytes.

Amended by ADR-123 on 2026-07-26 to admit one narrow exception to the
exclusive-import rule: only the exact per-Run clean-exec child bootstrap for
`agent.run.sequential.trusted_host.v1` may import its already-validated
dynamic-handler module from the sealed launch recipe. Parent runtime loading
and every other profile retain the existing rule.

Amended by ADR-133 on 2026-08-21 to admit one host-owned, monotonic expansion
of a mounted generation for the closed first-party onboarding runtime set.
Activation remains inert; generic load, reload, replacement, and unload remain
unavailable.

Amended by ADR-164 on 2026-09-05 to admit one supervisor-owned runtime
generation rollover (including fixed-origin development under its 2026-09-25 amendment) after a durable successful lifecycle transition explicitly
requires process reconciliation. The old mounted generation remains immutable;
generic load, reload, replacement, unload, and plugin-controlled restart remain
unavailable.

Amended by ADR-159 on 2026-09-06: only ai.branespace.core.remote_tool_catalog_caller is admitted as a source-only declarative mcp.catalog.read caller with no provider, stewardship, runtime entrypoint, or mcp.tool.invoke authority; runtime rollover remains governed by ADR-164.

## Context

An activated manifest proves that the local node admitted a release's
contracts. It does not prove that executable code is loaded, a callable exists,
or a provider is available in the current process. Runtime availability needs a
separate boundary that cannot be triggered by source inspection, read-only
queries, routing, or invocation.

## Decision

Verified Python snapshot loading may give each loaded release private process-local
module identities and resolve its declared absolute, relative and lazy imports
from the captured bytes. Module names remain implementation details, never
release or authority identities. Ordinary plugin/host module entries are not
swapped during a verified callback. Reflection-only private entries live through
registration and all overlapping callbacks, then the owning scope removes them;
a legacy import scope must not remove or resurrect them. Registered callable
code provenance and logical imported-module evidence remain complete, including
forbidden parent imports of clean-exec worker modules. Namespace isolation is
not sandboxing, thread-safety of arbitrary plugin state, or unlimited capacity.

The plugin execution sequence is:

```text
source discovery
-> install
-> enable
-> activate
-> runtime load
-> mount
-> start
-> operate through separately admitted facets
```

The first four phases establish source data, durable administrative intent, and
contract admission. `runtime load`, `mount`, and `start` are process-local and
do not create durable current-runtime truth.

`runtime_loaded` means that the plugin's staged contributions passed loading
validation. It does not mean every possible plugin facet is operational; each
callable, lifecycle, worker, projection, stream, or surface facet needs its own
admitted authority and readiness rules.

Runtime loading is the only phase that imports activated plugin Python code. It
collects explicit runtime contributions; it does not deliver lifecycle signals,
invoke providers, choose routes, grant permissions, mutate settings, register
HTTP routes, start workers, or perform feature work.

## Authority And Ownership

Runtime loading may use only current activation-matched inputs:

- the enabled lifecycle record;
- activation success for the same plugin ID, version, manifest path, manifest
  digest, and runtime artifact revision where applicable;
- activation-admitted contracts and runtime entrypoint metadata; and
- migration prerequisites already represented by activation success.

Source manifests, installation or enablement alone, preflight diagnostics,
permission grants, caller payloads, and surface hints cannot create runtime
contributions.

The kernel defines descriptor values, validation, registries, and policy. It
does not import plugin modules or know `importlib`, plugin source paths, or
concrete packages. Importing, staging, validation, mounting, and startup
composition belong to transport-neutral application services. The data layer
persists state only, and HTTP never imports plugin runtime code.

Python in-process loading is a trusted local-plugin mechanism, not a security
sandbox. Untrusted code requires a separately designed isolated runtime.

## Active Callers And Providers

An activated manifest contributes an `ActivePluginDescriptor` containing its
declared required capabilities, even when the plugin has no runtime entrypoint.
This is declarative caller identity only. It lets a source-only activated plugin
request a capability through normal policy without inventing an empty runtime
module.

Declarative caller activation cannot contribute provider descriptors, provider
handlers, model/provider authority descriptors, lifecycle hooks, or any other
callable behavior. The retained first-party declarative caller is:

```text
plugin id: ai.branespace.core.local_model_caller
requires:  model.infer
provides:  nothing
runtime:   no entrypoint
```

It is never an implicit or default caller and does not acquire assistant,
conversation, prompt, output, memory, routing, or UI behavior. Invocation and
scoped authority continue to name its caller ID explicitly, and it follows the
ordinary install, enable, and activate lifecycle.

An active capability provider exists only when loaded runtime code stages and
passes validation for this four-field descriptor:

- `provider_id`;
- `provider_plugin_id`;
- `capability_name`; and
- `risk_class`.

Provider ID and plugin ID are distinct. One plugin may register zero, one, or
many providers, including multiple providers for one capability. Multiple
plugins may provide the same capability. The registry records coexistence and
detects ambiguity; it does not choose by cost, privacy, locality, model,
modality, role, or user preference.

Provider validation requires:

- the provider plugin ID is the currently loaded activated plugin;
- the activated contracts declare the provided capability;
- runtime risk exactly matches the admitted declaration and never downgrades
  it;
- provider IDs are non-empty, stable within the mounted generation, unique,
  and disjoint from active plugin IDs; and
- caller requirements come from activated declarations, not runtime claims.

Each plugin's contributions are staged and published atomically into a sealed
process-local registry. A failed import, entrypoint, or validation leaves no
partial contribution from that plugin. Active providers are rebuilt on process
start; no SQLite runtime-loaded table, active-provider table, lifecycle JSON
cache, or durable provider registry represents current availability.

## Provider Handlers

A runtime may stage an optional callable with a provider descriptor through the
narrow registration context. A handler is accepted only when it is callable,
owned by the loaded plugin, uniquely registered for the provider ID, and exactly
matches that provider's capability identity. A handler cannot make an
undeclared or invalid provider active.

Handler registration is import-time staging, not invocation. Loading,
inspection, and preflight do not call handlers. A provider may remain an active
descriptor without a handler, but it is not handler-ready for invocation.

Callable references remain inside mounted app-service state. They are never
kernel values, durable rows, event payloads, logs, CLI output, or HTTP DTOs.
Read-only inspection exposes only bounded identity and handler-presence facts.

## Registration, Mount, And Inspection

The runtime registration context is descriptor-oriented. The host supplies the
current plugin identity; plugin code cannot override it. The context does not
expose raw stores, database connections, app or kernel service locators,
permission mutation, settings writes, routing, generic capability invocation,
another plugin's state, or HTTP framework objects.

Loading produces both:

- full process-local state containing validated descriptors and callable
  references; and
- a sanitized, bounded, non-callable inspection projection.

Mounting wraps that loading result, active capability registry, handler
references, lifecycle hooks, and diagnostics in a process-local app-service
object. Mounting does not start plugins. Server construction may load and mount
once, but only an explicit process startup/lifespan boundary calls `start()`.
Read-only status and runtime queries consume the mounted inspection projection
and never rescan or reload plugin source.

One running server generation uses one mounted provider/handler snapshot for
preflight and invocation. Source contract package changes, compatibility
references, or executable source changes do not mutate that generation.
Executable release changes require explicit lifecycle replacement and process
restart or another separately accepted generation rollover.

ADR-164 supplies that exact installed-runtime rollover. Only a host-owned
one-shot requester attached after a durably successful lifecycle response may
request graceful exit through the supervised Uvicorn adapter's internal latch.
The supervisor then rebuilds the whole child pair through ordinary startup from
current activation-matched truth; it does not reload a plugin, replace callable
objects, or keep old and new mounted generations active together.

When a release declares a runtime artifact, activation pins a host-verified
artifact revision and runtime loading executes modules from one bounded,
host-verified byte snapshot for that revision. Provider contract identities may
be published as separate host-enriched sidecars, but a sidecar is identity
metadata only; it grants no authority, routing, binding, or semantic
conformance, and it does not change the four-field provider descriptor.

## App Lifecycle Hooks

`app_lifecycle_hook` is an explicit process-local runtime contribution. The
admitted signal is:

```text
app.lifecycle.ready
```

A hook descriptor is identified by plugin ID, plugin-local hook ID, and signal
name. The host supplies plugin identity. Duplicate hook IDs within one plugin
are invalid; the same local hook ID in different plugins is valid. Descriptor
identity may be inspected, but handler references are never exposed.

Runtime loading stages hooks but does not deliver them. Mounted runtime startup
delivers `app.lifecycle.ready` at most once per mounted instance. Delivery is
deterministically ordered by plugin and hook ID, uses cooperative async
handlers, and applies both per-hook and aggregate deadlines. Plugins must not
depend on cross-plugin order.

Each hook failure or timeout is isolated and reported with a bounded fixed
diagnostic. It does not prevent unrelated hooks and does not fail process
startup by default. Lifecycle handlers are short-lived startup reactions, not
daemon supervisors; long-running meaningful work must cross a separately
admitted durable job/run/move or capability boundary.

`app.lifecycle.ready` is ephemeral process coordination, not an automatic
durable event. Restarting or mounting a replacement generation may deliver it
again, so durable effects initiated by handlers must be idempotent.

## Runtime Host Context

Lifecycle delivery exposes no broad app object. Its baseline lifecycle host
action is the constrained observation recorder:

```text
record_observation(kind, data)
```

Plugin input is limited to a non-empty observation kind and a JSON object. The
host supplies the current plugin ID, hook ID, signal name, actor, event type,
and source. The durable event is:

```text
type:   kernel.plugin.runtime.observation.recorded
source: kernel.plugins.runtime
actor:  current activated plugin id
```

The payload contains only host-bound plugin/hook/signal identity plus the
validated kind and data. Existing JSON and secret-boundary validation applies.
The result exposes only event identity and sequence.

This is not a generic event appender or command executor. It cannot choose an
event type, source, actor, another plugin, raw store, provider, route, grant,
setting, or job. Observation failure fails that hook delivery and remains
isolated from process startup.

## Diagnostics And Consequences

Runtime diagnostics distinguish loaded, not-activated, no-entrypoint, import
failure, entrypoint failure, and contribution-validation failure. They are
process observations, not durable lifecycle state, and expose bounded
identities and sanitized errors rather than modules, callables, paths,
tracebacks, payloads, or secrets.

This boundary keeps activation inert, makes provider identity concrete, and
allows source-only callers without fake executable code. Mount/start separation
also makes app construction and read-only inspection side-effect-free.

The costs are explicit phase composition and process rebuild after release
changes. Those costs are preferable to lazy imports during invocation, stale
durable provider claims, broad plugin `main(app, services)` entrypoints, or
private plugin communication.
