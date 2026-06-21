# ADR-022: First System Runtime Probe Plugin

Date: 2026-06-21

## Status

Accepted

## Context

ADR-020 defined the mounted plugin runtime and start boundary. ADR-021 added the
first narrow host action available to lifecycle handlers:
`record_observation()`. The current implementation can now load activated plugin
runtime code, mount the process-local runtime, start it during ASGI lifespan,
deliver `app.lifecycle.ready`, and let a lifecycle handler record a fixed
plugin runtime observation event.

The project still has no real repo-local runtime plugin. The current source
catalog contains `plugins/core.settings/plugin.json`, but it is source-only and
has no runtime entrypoint. Runtime loading and lifecycle host observations are
therefore still proven by temporary test fixtures rather than by a first-party
plugin that lives in the normal top-level `plugins/` catalog.

This is the right moment for a deliberately small dogfood plugin. It should
prove that first-party code uses the same source discovery, install, enable,
activate, runtime load, mount, start, and host observation path as any other
plugin. It must not introduce a special bootstrap policy, privileged import
path, feature behavior, provider routing, invocation, HTTP mutation, settings
validation, frontend work, or background worker system.

The first plugin should be diagnostic and disposable. Its purpose is to verify
the substrate, not to become a product feature.

## Options Considered

### Option A: Keep Using Test-Only Runtime Fixtures

Continue proving runtime loading, lifecycle delivery, and host observations
with temporary plugin source directories created inside tests.

This has the lowest product impact. It keeps the repo-local plugin catalog
unchanged and avoids adding even a small runtime module. The downside is that it
does not dogfood first-party plugin source. The normal checked-in catalog would
still contain no activated runtime entrypoint, so first-party plugin boundaries
would remain mostly theoretical.

### Option B: Add A New System Runtime Probe Plugin

Add a new repo-local plugin under:

```text
plugins/system.runtime_probe/
```

with canonical plugin id:

```text
ai.branespace.system.runtime_probe
```

and human name:

```text
System Runtime Probe
```

The plugin has a normal `plugin.json` with a Python runtime entrypoint. Its
runtime entrypoint registers exactly one `app.lifecycle.ready` hook. The hook
calls:

```python
context.record_observation(
    kind="ready",
    data={"probe": "app_lifecycle_ready"},
)
```

The plugin provides no active capability providers, declares no migrations,
adds no settings schemas, registers no HTTP routes, starts no background work,
and invokes no providers. It is not auto-installed, auto-enabled, or
auto-activated.

This option gives the project a real first-party runtime plugin while keeping
the behavior narrow, monotonic, and observable through the ADR-021 host context.

### Option C: Convert `core.settings` Into The First Runtime Plugin

Change `plugins/core.settings` so it has a Python runtime entrypoint and records
the lifecycle observation.

This reuses the existing first-party manifest, but it conflates two separate
ideas. `core.settings` has a future semantic purpose around settings contracts,
settings UI, and possibly settings validation. Making it the first runtime
dogfood plugin would imply settings runtime behavior before that behavior has
been designed. It would also make the first lifecycle observation look like a
settings feature rather than a runtime boundary probe.

## Decision

Use Option B.

Add a new repo-local diagnostic plugin named `System Runtime Probe` with
canonical plugin id `ai.branespace.system.runtime_probe`.

The directory name should be:

```text
plugins/system.runtime_probe/
```

The runtime entrypoint should be a plugin-local Python module, for example:

```text
plugins/system.runtime_probe/runtime_probe.py
```

with manifest entrypoint:

```json
{"python": "runtime_probe:register"}
```

This plugin is a normal source catalog entry. It has no special trust or
bootstrap semantics. The `system` name segment describes first-party diagnostic
intent only; it must not grant authority, bypass lifecycle state, or alter
policy.

The plugin should remain explicitly activated only. A local node records an
observation from this plugin only after the user or test performs the normal
chain:

```text
source discovery
-> install
-> enable
-> activate
-> runtime load
-> mount
-> ASGI lifespan start
-> app.lifecycle.ready delivery
-> record_observation()
```

No source catalog presence, installation, enablement, activation preflight,
activation alone, runtime inspection request, or plain server app construction
may record the observation.

## Plugin Contract

The manifest should declare only the minimum required fields:

- id: `ai.branespace.system.runtime_probe`
- name: `System Runtime Probe`
- version: `0.1.0`
- type: `system`
- entrypoints: `{"python": "runtime_probe:register"}`
- capabilities.provides: `[]`
- capabilities.requires: `[]`
- brane_types: `[]`
- relation_types: `[]`
- event_types: `[]`
- projections: `[]`
- streams: `[]`
- migrations: `[]`
- settings_schema: `{}`

The runtime module should define a registration function that registers one
ready hook:

```python
def on_ready(context):
    context.record_observation(
        kind="ready",
        data={"probe": "app_lifecycle_ready"},
    )


def register(context):
    context.register_app_lifecycle_hook(
        hook_id="ready",
        signal_name="app.lifecycle.ready",
        handler=on_ready,
    )
```

The hook id should be `ready`. It is plugin-local, stable, and specific to the
only lifecycle signal used by this plugin.

## Boundaries

This plugin must not:

- provide active capability providers;
- declare required capabilities;
- declare or run migrations;
- create plugin-owned storage;
- add settings schemas or settings validators;
- write settings;
- read or write secrets;
- start background workers or loops;
- create jobs, runs, or moves;
- invoke providers or route capabilities;
- register HTTP routes;
- import `plugins` or `plugins.*`;
- import branespace app, server, surface, data-layer, or kernel internals;
- receive raw database connections, event stores, service locators, HTTP
  routers, or another plugin's implementation objects.

The only durable effect is the fixed ADR-021 observation event recorded through
`AppLifecycleSignalContext.record_observation()`.

The recorded event must keep the ADR-021 authority shape:

- event type: `kernel.plugin.runtime.observation.recorded`
- source: `kernel.plugins.runtime`
- actor id: `ai.branespace.system.runtime_probe`
- branespace-supplied payload fields: `plugin_id`, `hook_id`, `signal_name`
- plugin-supplied payload fields: `kind`, `data`

## Runtime Import Model

The top-level `plugins/` directory remains a source catalog, not a Python
package. It must not contain `plugins/__init__.py`.

branespace source modules must not import `plugins` or `plugins.*`. The runtime
module is imported only by the existing runtime loading service after activation
has admitted the current manifest identity. Runtime import mechanics remain
confined to `branespace.app.services.plugin_runtime`.

The plugin runtime module should not import branespace internals. It receives
all authority through the provided registration context and lifecycle signal
context.

## Testing Requirements

The implementation should prove the full dogfood chain using the real repo-local
source root `plugins/` and a temporary local home:

1. Source discovery sees `ai.branespace.system.runtime_probe` as inert source
   catalog data.
2. Source discovery alone does not import `runtime_probe.py`.
3. Installing and enabling the plugin do not import runtime code and do not
   record observations.
4. Activation admits the plugin but does not import runtime code and does not
   record observations.
5. Runtime loading imports only the activated runtime probe module and reports
   the plugin as loaded with zero provider ids and one app lifecycle hook.
6. Plain `create_server_app()` mounts the runtime but does not start lifecycle
   delivery and does not record observations.
7. ASGI lifespan startup delivers `app.lifecycle.ready` once and records exactly
   one plugin runtime observation event.
8. The persisted observation event has the fixed ADR-021 event type and source,
   actor id `ai.branespace.system.runtime_probe`, hook id `ready`, signal name
   `app.lifecycle.ready`, kind `ready`, and data
   `{"probe": "app_lifecycle_ready"}`.
9. Read-only HTTP runtime inspection without lifespan startup does not record an
   observation.
10. Source-only, enabled-but-not-activated, and disabled states remain inert and
    record no observation.
11. Existing architecture tests continue to prove that top-level `plugins/` is
    not a Python package, branespace source does not import `plugins.*`, and
    runtime import mechanics are confined to the app plugin runtime service.

Tests should not add a first-party plugin bootstrap shortcut. They should use
the same app-service install, enable, and activate commands available to normal
plugins.

## Consequences

branespace gains its first real repo-local first-party runtime plugin without
adding product behavior. The plugin dogfoods the normal lifecycle and proves
that a first-party runtime can create one durable, monotonic fact through the
same constrained host context available to any activated plugin.

The decision keeps `core.settings` focused on its future settings role and
keeps the runtime dogfood plugin explicitly diagnostic.

The local node remains blank by default. Users or tests must explicitly install,
enable, and activate the probe before it can load or record an observation.

The implementation will add a checked-in Python runtime module under
`plugins/system.runtime_probe/`, but this does not change the source catalog
boundary. The module is loaded only by the runtime loader and only after the
normal activation identity checks pass.

## Out Of Scope

This ADR does not implement:

- automatic first-party plugin installation;
- automatic plugin enablement or activation;
- first-party bootstrap policy;
- real settings plugin runtime behavior;
- settings validation;
- generic plugin event appending;
- event consumers or subscriptions;
- durable runtime-loaded or lifecycle-delivery tables;
- active capability providers;
- capability routing or invocation;
- provider defaults or role bindings;
- jobs, runs, moves, or background worker requests from plugins;
- plugin-owned storage;
- plugin-defined HTTP routes;
- frontend or shell work;
- model providers, chat, memory, embeddings, artifacts, channels, devices, or
  robotics connectors.
