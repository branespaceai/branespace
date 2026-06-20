# ADR-019: App Lifecycle Ready Delivery Boundary

Date: 2026-06-20

## Status

Accepted

## Context

ADR-017 reserved `app.lifecycle.ready` as an ephemeral app composition signal.
ADR-018 added descriptor-only app lifecycle hooks as process-local runtime
contributions. Runtime inspection can now report which activated plugins
declared interest in `app.lifecycle.ready`, but nothing invokes those hooks.

The next question is not whether plugins need a startup signal. They do. The
question is how to deliver that signal without turning startup into an
unbounded plugin worker system, a durable event stream, a policy bypass, or a
second plugin communication substrate.

Lifecycle hook delivery must follow conservative operational practices:

- app construction must not perform operational side effects;
- startup hooks must be bounded and observable;
- hook failures must be isolated from other plugins;
- long-running work must not run inside startup delivery;
- meaningful work must cross into durable branespace primitives as soon as it
  matters;
- process lifecycle signals must not be recorded as durable semantic truth by
  default;
- plugin-to-plugin communication must remain mediated by kernel primitives.

## Options Considered

### Option A: Process-Local Ready Signal Dispatcher

Deliver `app.lifecycle.ready` through an explicit process-local dispatcher
owned by app composition. Runtime loading contributes hook descriptors and, in
a future implementation, process-local handler references. A dispatcher emits
the signal after the app is composed and returns diagnostic delivery results.

Hooks are short-lived signal handlers. They may prepare process-local plugin
state or request durable work through narrow branespace APIs when those APIs
exist. They are not background workers and are not capability providers.

### Option B: Durable `app.lifecycle.ready` Event

Append a durable event every time a branespace process starts, then let plugin
event consumers react to that durable fact.

This would make process startup look like durable user/domain truth. Startup
attempts may become useful audit facts in a separate audit design, but they
are not currently part of the event-ledger truth model. ADR-017 and ADR-018
both keep app-ready process coordination ephemeral by default.

### Option C: Immediate Invocation During Runtime Loading

Invoke lifecycle hooks as soon as runtime loading imports each plugin.

This collapses runtime loading and lifecycle delivery. Runtime loading should
collect and validate runtime contributions; it should not also execute startup
work. This would make source inspection, server composition, or read-only
runtime status queries risk hidden operational side effects.

### Option D: Background Worker Facet First

Do not deliver `app.lifecycle.ready` until a full background worker facet
exists.

This is safe, but too limiting. A process-local ready signal can be designed
without supervising long-lived work. The key is to keep delivery short,
bounded, diagnostic, and non-durable while reserving real long-running work
for a separate `background_worker` or job/run/move design.

## Decision

Use Option A.

`app.lifecycle.ready` delivery is an app-composition lifecycle operation. It
is not runtime loading, activation, provider routing, provider invocation, an
HTTP request, a durable event, or a background worker.

A future delivery implementation should introduce a transport-neutral
process-local dispatcher with this conceptual shape:

```text
runtime loading snapshot
-> app composition/lifespan startup
-> process-local lifecycle dispatcher emits app.lifecycle.ready
-> dispatcher calls eligible process-local hook handlers
-> dispatcher records diagnostic delivery results
```

The dispatcher may use runtime-loaded app lifecycle hook descriptors as its
eligibility input. Delivery requires a process-local handler reference keyed by
descriptor identity:

```text
(hook_plugin_id, hook_id, signal_name)
```

Handler references are not durable state and must not be exposed through HTTP
inspection. HTTP may continue to expose descriptor identity and diagnostic
counts, but not callable objects or import paths.

## Delivery Timing

Delivery must not happen inside:

- source plugin discovery;
- installation, enablement, disablement, or activation;
- activation preflight;
- runtime inspection endpoint handlers;
- read-only status or plugin-list queries;
- plain `create_server_app()` object construction if construction is used as a
  cheap test/query composition step.

Delivery should happen only at an explicit process startup/lifespan boundary
after:

- durable stores and app services required by the local process are composed;
- runtime loading has produced the process-local inspection snapshot;
- inbound surfaces are configured enough that future durable work or
  diagnostics can be observed.

For the HTTP server, the natural future boundary is ASGI lifespan startup or an
equivalent server process startup hook, not route registration and not a GET
request.

`app.lifecycle.ready` may be delivered at most once per process composition
generation. A process restart, explicit plugin reload, or future runtime
generation replacement may deliver it again. Plugins must treat delivery as
at-least-once over the lifetime of a local node and write idempotent handlers.

## Handler Shape And Authority

The first delivery handler shape should be narrow and process-local. A handler
may receive only a small lifecycle signal context, such as:

```text
signal name
plugin id
hook id
process/runtime generation id, if one exists
diagnostic logger or collector
future durable-work request API, if separately designed
```

The context must not expose broad kernel services, raw database connections,
HTTP request objects, provider routing, provider invocation, permission grant
mutation, settings writes, another plugin's storage, or plugin-private service
instances.

Lifecycle hooks are not a permission grant path. They do not receive new
capabilities merely because they are delivered. Any future durable work,
capability request, setting mutation, or external action must pass through the
same kernel-mediated policy boundaries as any other plugin operation.

Hook handlers must be short-lived. They may initialize process-local plugin
state or ask branespace to schedule durable work through a future explicit
primitive. They must not run open-ended loops, supervise daemons, poll external
systems forever, or hold startup hostage. Long-lived behavior belongs to a
future `background_worker` facet and should become durable jobs, runs, moves,
events, branes, relations, objects, or capability requests when it matters.

## Ordering, Isolation, And Diagnostics

Delivery order should be deterministic for reproducibility, such as sorting by
`hook_plugin_id` and then `hook_id`. Plugins must not depend on cross-plugin
ordering for correctness.

Each hook delivery attempt is isolated:

- one hook failure must not prevent unrelated plugins from receiving the
  signal;
- failures are process diagnostics, not durable plugin lifecycle state;
- delivery diagnostics should include plugin id, hook id, signal name,
  delivered/skipped/failed state, and a bounded error message;
- diagnostics should be visible through a transport-neutral app-service read
  model before any broader surface work.

By default, hook failures must not make the local branespace process fail to
start. A separate policy decision may introduce required first-party hooks,
but that would change local-node availability semantics.

## Bounds And Cancellation

Delivery must be bounded. A future implementation should define both:

- a per-hook budget;
- a total delivery budget for the signal.

The implementation must not pretend Python code can be safely interrupted when
it cannot. If a synchronous in-process handler cannot be safely preempted, the
first implementation must either:

- accept only cooperative async handlers for bounded delivery; or
- run synchronous handlers only when the absence of hard preemption is explicit
  in the API contract and diagnostics.

Unsafe thread cancellation, process killing of the main app, or hidden
background threads are not acceptable as a lifecycle hook cancellation model.

## Relationship To Runtime Loading

Runtime loading may collect and validate lifecycle hook descriptors and future
process-local handler references. It must not deliver signals.

Runtime inspection may report declared descriptors and delivery diagnostics
when available. It must not expose callable references, invoke handlers, reload
plugins, or mutate durable state.

The existing `ActiveCapabilityRegistry` remains provider-specific. Lifecycle
hooks must not be registered as active providers and must not affect provider
routing or capability dependency satisfiability.

## Consequences

The next implementation slice can be small and testable: add process-local
handler references and a dispatcher, then prove delivery is explicit,
bounded, diagnostic, and not triggered by read-only HTTP requests.

The architecture keeps runtime loading, lifecycle delivery, background work,
durable events, and capability routing as separate facets.

Plugin developers get a path toward startup participation without gaining a
broad service locator or bypassing kernel policy.

The system remains compatible with future event consumers and background
workers. `app.lifecycle.ready` can schedule durable work only after the durable
work API is explicitly designed.

## Out Of Scope

This ADR does not implement:

- lifecycle hook delivery code;
- process-local handler registration code;
- ASGI lifespan wiring;
- runtime generation ids;
- delivery diagnostic DTOs or HTTP fields;
- background workers;
- event-consumer descriptors;
- durable process lifecycle events;
- durable hook registration tables;
- retries, backoff, or replay;
- provider routing or invocation;
- permission grant mutation;
- settings writes or validation;
- plugin-defined HTTP routes;
- frontend or shell work.
