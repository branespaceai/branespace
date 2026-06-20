# ADR-020: Plugin Runtime Mount And Start Boundary

Date: 2026-06-20

## Status

Proposed

## Context

ADR-016 made runtime loading the first phase that may import activated plugin
runtime code and publish active provider descriptors. ADR-017 made plugin
readiness facet-based instead of treating `runtime_loaded` as full operational
readiness. ADR-018 added descriptor-only app lifecycle hook contributions.
ADR-019 separated `app.lifecycle.ready` delivery from runtime loading and
defined a process-local dispatcher boundary.

The current implementation can load activated plugin runtime code, collect
active capability provider descriptors, collect app lifecycle hook descriptors,
collect process-local lifecycle handler references, and explicitly deliver
`app.lifecycle.ready` through an app-service dispatcher. The dispatcher is not
yet wired into app/server startup.

That leaves a larger boundary question. A real branespace process may have many
activated plugins. Users will expect enabled and activated plugins to become
available after the local node starts. Plugin developers will expect a
well-defined place where a plugin can prepare process-local state, register
facets, react to lifecycle signals, and later participate in kernel-mediated
work. First-party features should eventually be plugins too.

The pressure is to introduce a plugin `main()` concept. That instinct is
understandable, but an unconstrained `main(app, db, http, services)` would turn
the plugin runtime into a service locator and bypass the kernel-mediated plugin
model. The safer model is to split the lifecycle into explicit phases with
narrow authority at each phase.

## Options Considered

### Option A: Wire `app.lifecycle.ready` Directly Into ASGI Lifespan

Keep the existing server composition shape and add ASGI lifespan startup that
calls the current lifecycle dispatcher.

This makes lifecycle delivery real, but it skips an important composition
boundary. The current server code builds an HTTP-safe runtime inspection DTO
and discards process-local handler references by design. Wiring delivery
directly would either require leaking callables into inspection or reloading
plugins during lifespan startup. Both are wrong.

### Option B: Introduce A Process-Local Mounted Runtime

Make runtime loading produce process-local runtime state that app composition
mounts once into a `MountedPluginRuntime` or equivalent host object. The mounted
runtime owns the process-local loading result, descriptor-only inspection
projection, active provider registry, lifecycle handler references, and
delivery diagnostics. Startup delivery is then a method on the mounted runtime
or a closely related lifecycle service.

This creates the missing boundary between loading and starting. Server
construction may create a mounted runtime, but it must not start it. ASGI
lifespan or another explicit process-start boundary may later call `start()`.

### Option C: Add A Broad Plugin `main(args)` Entrypoint

Let each plugin define a primary entrypoint that receives a broad branespace app
object and performs setup, routing, background work, UI registration, and
communication.

This is convenient but structurally unsafe. It would make plugin runtime code
depend on concrete app/server internals, invite direct plugin-to-plugin calls,
and collapse capabilities, events, surfaces, workers, settings, and routing
into one unchecked API.

### Option D: Build A First System-Level Plugin Immediately

Start a first first-party plugin now and let its needs drive the runtime model.

This will become necessary soon, but it is premature if the only available
host authority is either too narrow to be useful or too broad to be safe. The
first system-level plugin should dogfood the same lifecycle as third-party
plugins, but only after the mount/start boundary and at least one narrow
kernel-mediated host capability are explicit.

## Decision

Use Option B.

Define the plugin runtime lifecycle in these phases:

```text
source discovery
-> install
-> enable
-> activate
-> runtime load
-> mount
-> start
-> operate
```

These phases mean:

- **source discovery**: read plugin source manifests as inert data.
- **install**: record durable local-node plugin lifecycle state.
- **enable**: record durable administrative intent that a plugin may
  participate.
- **activate**: admit a specific source identity and contract into durable
  activation state.
- **runtime load**: import activated plugin runtime code in the current
  process and collect explicit runtime contributions. Runtime loading must not
  deliver lifecycle signals, start workers, route providers, mount HTTP routes,
  write settings, grant permissions, or invoke operational work.
- **mount**: compose a process-local mounted runtime from the runtime loading
  result. Mounting may build process-local registries and read models, but it
  must not invoke plugin lifecycle handlers or start long-running work.
- **start**: at an explicit process startup/lifespan boundary, deliver
  process-local lifecycle signals such as `app.lifecycle.ready` once per
  mounted runtime generation.
- **operate**: respond through separately designed mediated facets such as
  capability routing, event consumers, jobs/runs/moves, background workers,
  projections, streams, settings, and surface bridges.

`runtime load`, `mount`, and `start` are process-local. They do not create
durable plugin truth by default. Install, enable, and activate remain durable
local-node state.

## Mounted Runtime Boundary

A mounted runtime is a process-local app-service composition object. It is not
a kernel primitive, not durable state, and not an HTTP schema.

A mounted runtime may hold:

- the full `PluginRuntimeLoadingResult`, including handler references;
- the descriptor-only `PluginRuntimeInspectionResult`;
- the process-local `ActiveCapabilityRegistry`;
- app lifecycle hook descriptors and handler references;
- process-local lifecycle delivery diagnostics;
- a future runtime generation id;
- future facet-specific registries, if each facet has its own ADR.

A mounted runtime must not expose:

- raw plugin runtime modules;
- callable handler references through HTTP or other external surfaces;
- raw SQLite connections;
- FastAPI, Starlette, or HTTP request objects;
- broad kernel service locators;
- another plugin's private implementation;
- direct provider invocation;
- permission grant mutation;
- settings writes;
- plugin-owned storage for unrelated plugins.

App/server composition may create a mounted runtime during `create_server_app()`
because server composition already performs runtime loading. However,
construction must not call `start()`. This preserves the ADR-019 invariant that
plain app construction is safe for cheap tests and read-only composition.

## Startup Boundary

`app.lifecycle.ready` delivery belongs at an explicit process startup boundary,
not in runtime loading, not in mounting, not in route registration, and not in
read-only HTTP GET handlers.

For the HTTP server, the natural startup boundary is ASGI lifespan startup or
an equivalent server process lifecycle hook. A future implementation may wire:

```text
create_server_app()
-> load runtime
-> mount runtime
-> create ASGI app with services and mounted runtime startup hook
-> ASGI lifespan startup calls mounted_runtime.start()
-> mounted runtime delivers app.lifecycle.ready once
```

The mounted runtime should record process-local diagnostics from startup
delivery. Hook failures should not fail startup by default unless a later ADR
introduces required first-party hooks or a stricter startup policy.

Repeated read-only requests must not redeliver lifecycle hooks. Repeated app
construction without lifespan startup must not deliver lifecycle hooks. A
process restart or explicit future runtime generation replacement may deliver
again.

## Plugin Entrypoint Model

branespace should not define plugin readiness as a single unconstrained
`main(args)`.

The plugin runtime entrypoint used during runtime loading is a registration
entrypoint. Its job is to stage explicit contribution descriptors through a
narrow context:

```python
def register(context):
    context.provide_capability(...)
    context.register_app_lifecycle_hook(...)
```

That registration entrypoint is not the plugin's operational main loop.

The closest equivalent to a startup `main()` is an `app.lifecycle.ready`
handler, but it is intentionally narrow. It receives a lifecycle signal context
and may perform only short-lived process-local preparation or request durable
work through future explicit APIs. It must not become a daemon supervisor, HTTP
router, provider router, settings mutator, permission grant path, or private
plugin communication channel.

Future operational behavior should be represented as separate facets:

- `capability_provider` for provider descriptors and future policy-gated
  provider invocation;
- `app_lifecycle_hook` for short process lifecycle reactions;
- `event_consumer` for mediated reaction to durable event patterns;
- `background_worker` for long-lived work that maps to jobs, runs, or moves;
- `projection_runner` for derived read models;
- `stream_handler` for transient high-frequency streams;
- `surface_contributor` for shell/UI contribution descriptors mediated through
  universal surface contracts.

Each facet needs its own validation, authority model, diagnostics, and tests.

## First System-Level Plugin Criteria

branespace should start dogfooding first-party system-level plugins soon, but
only when doing so will strengthen the substrate instead of smuggling
privileged behavior around it.

The first system-level plugin should meet these criteria:

- it lives in the normal plugin source catalog and has a normal `plugin.json`;
- it is installed, enabled, activated, runtime-loaded, mounted, and started
  through the same path as any other plugin;
- branespace source code does not import its runtime module directly;
- it uses only already-designed contribution facets;
- it receives no broad app object, raw database connection, HTTP router, or
  private service locator;
- it performs one useful, observable behavior through a narrow mediated API;
- tests prove that disabling or failing the plugin does not break unrelated
  kernel or HTTP read-only behavior.

The first suitable system plugin is likely not a model provider or UI feature.
Those would pressure provider routing, settings/secrets, or frontend surfaces
too early. A better first candidate is a small first-party diagnostics or
bootstrap plugin once the mounted runtime can start plugins and provide one
narrow kernel-mediated action, such as requesting durable work or appending a
well-defined event through an explicit app-service API.

Until then, runtime fixtures should continue to dogfood plugin loading and
lifecycle hooks without pretending to be product features.

## Relationship To HTTP And Surfaces

HTTP remains a universal inbound surface. Plugins must not register arbitrary
FastAPI routes in the branespace HTTP app.

Future plugin frontend/backend communication should use branespace-owned
surface contracts. A surface may expose generic endpoints for universal
primitives such as branes, events, objects, jobs, runs, moves, projections,
streams, settings schemas, and capability requests. Plugin UI components should
communicate through those universal contracts, not through plugin-private route
registration.

This keeps route growth bounded even when a local node has many plugins. It
also keeps policy, diagnostics, and data ownership under branespace control.

## Consequences

Runtime inspection remains safe for HTTP because it is a projection of mounted
runtime state, not the mounted runtime itself.

App/server composition must eventually preserve both:

- full process-local runtime loading state for mount/start; and
- descriptor-only inspection state for read-only surfaces.

The next implementation slice can be small:

1. introduce a transport-neutral mounted runtime app service;
2. build it from `PluginRuntimeLoadingResult`;
3. expose descriptor-only inspection from the mounted runtime;
4. keep `create_server_app()` construction non-starting;
5. defer ASGI lifespan delivery to the following slice, or include it only if
   the mounted runtime boundary remains clear and tested.

This ADR deliberately keeps first-party plugin work close but not immediate.
The project should jump into a real system-level plugin after mount/start is
boring, observable, and mediated.

## Out Of Scope

This ADR does not implement:

- mounted runtime code;
- ASGI lifespan wiring;
- lifecycle delivery diagnostics in HTTP;
- runtime generation ids;
- provider routing or invocation;
- event-consumer descriptors;
- durable event subscriptions;
- background worker supervision;
- projection runners;
- stream handlers;
- surface contributor descriptors;
- plugin UI/component protocols;
- plugin-defined HTTP routes;
- settings validation or settings writes;
- permission grant mutation;
- first system-level product plugin.
