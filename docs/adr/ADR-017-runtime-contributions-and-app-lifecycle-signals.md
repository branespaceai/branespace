# ADR-017: Runtime Contributions And App Lifecycle Signals

Date: 2026-06-19

## Status

Accepted

## Context

ADR-016 introduced runtime loading as the first phase that may import activated
plugin runtime code. The first implementation intentionally admits only one
runtime contribution type: active capability provider descriptors.

That wording leaves an important product and architecture question unresolved.
Users may expect an installed plugin to be ready in several different senses:
visible in a shell, available as a capability provider, listening for relevant
events, running a projection, opening a stream, or starting background work.
Plugin developers may also need a way to react when the local branespace app is
fully composed and ready.

Those needs are legitimate, but they must not collapse installation,
activation, runtime loading, provider routing, event reactions, background
workers, UI surfaces, and HTTP routing into one mechanism. branespace already
has durable events, jobs, runs, moves, capabilities, policies, activated
contracts, and process-local runtime loading. The next design boundary should
reuse those primitives instead of adding a broad plugin messaging subsystem.

HTTP raises the same pressure. Plugin authors will eventually need frontend and
backend communication paths, but plugin-defined route registration in the core
HTTP surface would create unbounded route growth and make the surface a second
application core. Plugin communication must continue to flow through universal
kernel-mediated primitives rather than private HTTP endpoints.

## Options Considered

### Option A: Treat Runtime Loading As Full Plugin Readiness

Define `runtime_loaded` to mean the plugin is fully ready for all behaviors:
providers, UI surfaces, event reactions, streams, projections, and background
work.

This is too broad. It hides many independent failure modes behind one phase and
would pressure the runtime loader to become a router, worker supervisor, event
dispatcher, surface mount point, and policy engine.

### Option B: Model Runtime Readiness As Contribution Facets

Keep runtime loading as a process-local phase that imports activated plugin
code and collects explicit runtime contribution descriptors. Each contribution
facet has its own validation and operational semantics. Active capability
provider descriptors are the first implemented facet.

Future facets may include app lifecycle hooks, event consumers, projection
runners, stream handlers, surface contributors, and background worker
descriptors. Adding a facet requires a deliberate design slice and tests.

### Option C: Add Durable System Lifecycle Events For Process Startup

Append durable events such as `branespace.started` or
`kernel.app.lifecycle.ready` on every process start, then let plugins react to
those events.

This makes process coordination look like durable semantic truth. Startup
signals are useful operational facts, but app launch frequency can create noisy
ledger history. Durable process lifecycle history may be valuable later, but it
should require a separate ADR.

### Option D: Let Plugins Register HTTP Routes

Allow plugins to mount their own paths under the local HTTP surface.

This does not fit the early branespace architecture. A user with many plugins
could produce a large and fragile route surface, and route handlers could
bypass capability, event, brane, relation, projection, policy, and stream
boundaries. ADR-005 already keeps plugin-defined HTTP routes out of the early
kernel phase.

## Decision

Use Option B.

`runtime_loaded` means only that an activated plugin's runtime code has been
imported in the current process and that its explicit runtime contributions
have passed validation for the current activated contract identity. It does
not mean the plugin is ready for every possible product behavior.

Plugin readiness is facet-based:

- `installed`: durable local-node registry state.
- `enabled`: durable administrative intent that a plugin may participate.
- `activated`: durable contract admission for a current source identity.
- `runtime_loaded`: process-local imported runtime contributions are valid.
- `operational`: a specific contribution facet is usable under its own rules.

Runtime contributions are explicit descriptors staged by plugin runtime code
through a narrow branespace-provided context. The active capability provider
descriptor is the first implemented contribution facet. Future contribution
facets must remain separately designed and validated.

The reserved contribution facets are:

- `capability_provider`: a process-local active provider descriptor. This is
  implemented by ADR-016.
- `app_lifecycle_hook`: a future process-local hook for lifecycle signals such
  as `app.lifecycle.ready`.
- `event_consumer`: a future descriptor for mediated reaction to durable event
  patterns.
- `projection_runner`: a future descriptor for maintaining derived read models.
- `stream_handler`: a future descriptor for transient high-frequency streams.
- `surface_contributor`: a future descriptor for shell/UI surfaces mediated
  through universal branespace surface contracts.
- `background_worker`: a future descriptor for long-lived process work that
  must become durable jobs, runs, or moves when the work matters.

The app-ready signal is an app composition lifecycle signal, not a durable
kernel event by default. The reserved signal name is:

```text
app.lifecycle.ready
```

The signal is ephemeral and process-local. It may be delivered by app
composition after the local node has been composed and is ready to accept work.
It must not be appended to the durable event ledger unless a later ADR decides
that process lifecycle history is durable truth.

If a future lifecycle hook starts meaningful work, that work must cross back
into durable branespace primitives as soon as it matters: jobs, runs, moves,
events, branes, relations, objects, or capability requests. Lifecycle hooks
must not grant permissions, bypass policy, directly invoke other plugins, write
settings, mutate another plugin's storage, or route capabilities.

Durable plugin reactivity should also reuse existing primitives. A future
event-consumer facet should behave as:

```text
durable event appended
-> app-level dispatcher observes committed event
-> dispatcher checks activated/runtime-loaded contribution descriptors
-> dispatcher schedules durable work or invokes a narrow handler adapter
-> plugin reacts by appending events, creating branes/relations, or requesting capabilities
```

This is not a new plugin communication substrate. It is a mediated binding over
existing kernel primitives.

HTTP remains a universal inbound surface. Plugins must not register arbitrary
routes in the branespace HTTP app during the early kernel phase. Future plugin
frontend/backend communication should use shared branespace primitives and
surface contracts, such as events, branes, relations, objects, jobs, runs,
moves, capabilities, projections, streams, and settings. HTTP may expose those
universal primitives, but it must not become a route catalog for plugin private
APIs.

## Consequences

Runtime loading stays narrow and inspectable. Provider descriptors remain only
one runtime contribution facet rather than a stand-in for complete plugin
readiness.

Plugin developers get a future path for startup and background behavior without
making process lifecycle signals durable truth or adding a broad plugin
messaging system.

The event ledger remains reserved for durable facts. Process coordination
signals remain process-local unless a later ADR deliberately promotes them to
durable events.

Future event reactions can reuse the event ledger, app-level dispatch,
capability policy, and jobs/runs/moves instead of introducing direct
plugin-to-plugin calls.

The HTTP surface remains bounded. It can expose universal branespace primitives
without allowing each plugin to grow the route table and bypass kernel-mediated
contracts.

## Out Of Scope

This ADR does not implement:

- app lifecycle hook descriptors;
- `app.lifecycle.ready` delivery;
- event-consumer descriptors;
- durable subscription tables or cursors;
- event replay or backpressure;
- projection runners;
- stream handlers;
- surface contributor descriptors;
- background worker supervision;
- provider routing or invocation;
- permission prompts or grant mutation;
- durable process lifecycle events;
- plugin-defined HTTP routes;
- frontend or shell work.
