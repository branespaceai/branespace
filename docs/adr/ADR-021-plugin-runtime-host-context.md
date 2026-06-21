# ADR-021: Plugin Runtime Host Context

Date: 2026-06-21

## Status

Proposed

## Context

ADR-004 requires plugin communication to be mediated by kernel primitives
rather than direct imports, hidden globals, private service calls, shared
mutable state, or private plugin-to-plugin knowledge. ADR-019 defined
`app.lifecycle.ready` as a process-local app composition signal. ADR-020 added
the mounted runtime boundary and explicitly rejected a broad plugin
`main(app, db, http, services)` model.

The current implementation can:

- discover source plugins inertly;
- install, enable, and activate plugins through durable lifecycle state;
- runtime-load activated plugin modules;
- collect runtime contribution descriptors and process-local lifecycle handler
  references;
- mount plugin runtime state;
- start the mounted runtime during ASGI lifespan;
- deliver `app.lifecycle.ready` once per mounted runtime instance;
- expose runtime load and lifecycle delivery diagnostics read-only.

This makes plugin startup real and inspectable, but lifecycle handlers still
receive only signal metadata. A started plugin cannot yet affect branespace
through a safe, mediated API. That is a deliberate gap: the first write path
from plugin runtime code into branespace is an authority boundary, not a
convenience method.

The next slice should let a started plugin produce one useful, durable,
observable fact without granting arbitrary event writes, raw services, raw
database access, provider invocation, HTTP route registration, settings
mutation, permission grant mutation, background worker supervision, or private
plugin communication.

## Options Considered

### Option A: Keep Lifecycle Handlers Metadata-Only

Leave `AppLifecycleSignalContext` as signal metadata and continue using
runtime fixtures that write process-local markers in tests.

This is safe, but the project is now blocked on dogfooding a real first-party
system plugin. ADR-020 says the first system plugin should perform one useful
behavior through an already-designed mediated API. Metadata-only hooks do not
provide that API.

### Option B: Give Plugins A Generic Event Appender

Expose a method such as:

```python
context.append_event(event_type="...", payload={...})
```

This is too broad for the first plugin runtime write path. A generic appender
would let plugin code choose event type, source, actor identity, and payload
shape. That would make it easy to forge kernel events, bypass future event
contract validation, smuggle commands through event names, or create
plugin-to-plugin protocols before event consumer policy exists.

Generic plugin event publication may become valid later, but only after event
contracts, policy, causal metadata, idempotency, and loop-prevention semantics
are deliberately designed.

### Option C: Add A Fixed Plugin Runtime Observation Recorder

Give lifecycle handlers a narrow host context that can record one kind of
well-defined durable fact: a plugin runtime observation.

Conceptually:

```python
def on_ready(context):
    context.record_observation(
        kind="ready",
        data={"detail": "plugin prepared local cache"},
    )
```

The plugin supplies only:

- an observation `kind`, scoped to the plugin runtime observation event;
- a JSON object `data` payload.

branespace supplies:

- the event type;
- the event source;
- the actor identity;
- the plugin id;
- the lifecycle hook id;
- the lifecycle signal name;
- event validation and persistence.

This creates the first narrow, monotonic, kernel-mediated write path from
started plugin code into branespace without granting raw event authority.

### Option D: Let Plugins Request Durable Work First

Expose a method such as:

```python
context.request_job(job_type="...", payload={...})
```

This is likely necessary soon, but it is too much for the first host action.
Durable work requests pressure job ownership, run creation, worker scheduling,
retries, cancellation, policy, and background supervision. A lifecycle
observation is smaller: it records that a plugin observed or prepared
something, but it does not imply execution by a worker system.

## Decision

Use Option C.

Introduce a plugin runtime host context as a delivery-time app-service
boundary. The host context is a narrow object made available to lifecycle hook
handlers. It is not the runtime registration context, not a kernel primitive,
not durable state, and not a generic application service locator.

The first admitted host action is:

```python
record_observation(
    kind: str,
    data: Mapping[str, Any] | None = None,
) -> PluginRuntimeObservationResult
```

The exact class and method names may follow the implementation's local style,
but the authority shape is fixed by this ADR:

- plugin code must not choose the persisted event type;
- plugin code must not choose the persisted event source;
- plugin code must not choose the actor id;
- plugin code must not choose another plugin id;
- plugin code must not receive a raw `EventAppender`;
- plugin code must not receive a raw SQLite connection or transaction manager;
- plugin code must not receive a general kernel or app service container.

The recorded event type is:

```text
kernel.plugin.runtime.observation.recorded
```

The recorded event source is:

```text
kernel.plugins.runtime
```

The event `actor_id` is the activated plugin id whose lifecycle hook is
currently running.

The event payload shape is:

```json
{
  "plugin_id": "ai.branespace.example",
  "hook_id": "startup",
  "signal_name": "app.lifecycle.ready",
  "kind": "ready",
  "data": {}
}
```

`plugin_id`, `hook_id`, and `signal_name` are supplied by branespace from the
current lifecycle delivery context. They are not plugin input.

`kind` must be a non-empty unpadded string. `data` must be a JSON object and
must pass the existing event payload validation, including the current
prohibition on raw secret values.

The result returned to plugin code should be a small DTO containing only
durable event identity metadata, such as event id and sequence. It must not
expose a database connection, mutable event object, event store, or publisher.

## Host Context Boundary

`RuntimeRegistrationContext` remains an import-time descriptor staging context.
It must not gain operational write methods. Runtime loading must remain
descriptor collection and validation only.

`AppLifecycleSignalContext` remains the delivery-time object passed to
lifecycle hook handlers. It may grow an observation recorder method directly
or hold a narrow host object, as long as plugin handler signatures remain
simple and existing one-argument handlers continue to work.

The host context is created by app-service composition for the current plugin
and hook delivery. It may internally use kernel ports and data-layer adapters
through normal app-service wiring, but plugin code must see only the narrow
recording API.

The host context must not make plugin startup a daemon supervisor. Lifecycle
handlers remain synchronous, short-lived, and diagnostic. Long-running work
continues to require a separate background worker or durable work ADR.

## Event Semantics

Recording a plugin runtime observation is not the same as making
`app.lifecycle.ready` a durable system event.

branespace must not automatically append a durable ready event every time the
process starts in this slice. The app-ready signal remains process-local by
default. A plugin runtime observation is a plugin-initiated durable fact,
recorded through a constrained host API, that the plugin observed or prepared
something during a lifecycle signal.

The observation event is monotonic. It adds a fact to the event ledger. It
does not update settings, grant permissions, invoke providers, route
capabilities, create branes, create jobs, run migrations, or mutate another
plugin's state.

If post-commit event publishing is wired in the current app composition, the
event may be published after persistence through the existing event bus
mechanism. This ADR does not introduce event consumer descriptors,
subscriptions, reaction scheduling, retries, or loop prevention.

## Error Handling

If observation validation or persistence fails, the host method raises an
exception inside the lifecycle handler. The existing lifecycle dispatcher then
records the hook as failed and continues startup under the current diagnostic
failure model.

A failed observation must not fail the entire server startup by default.

Observation failures should be visible through existing lifecycle delivery
diagnostics once the handler fails. A later implementation may add more
specific host-action diagnostics if the need appears, but this ADR does not
require a durable failure table or a new HTTP endpoint.

## Testing Requirements

The implementation should prove:

- runtime loading remains side-effect-free and cannot record observations;
- mounted runtime construction remains non-starting;
- a lifecycle handler can record a plugin runtime observation during
  `app.lifecycle.ready`;
- the persisted event uses the fixed event type and source;
- the persisted actor id is the active plugin id supplied by branespace;
- the persisted payload includes branespace-supplied plugin id, hook id, and
  signal name;
- plugin input can set only observation kind and data;
- malformed kind or data causes only the offending hook delivery to fail;
- disabling, not activating, or omitting a runtime entrypoint prevents the
  observation from being recorded;
- read-only HTTP requests never trigger observation recording;
- lifecycle diagnostics still report hook failures without failing startup.

## Consequences

This creates the first deliberately narrow plugin-runtime write path into the
event ledger. It is useful enough to dogfood with a first-party diagnostics or
bootstrap plugin, but narrow enough to avoid becoming a general command API.

The design preserves the distinction between:

- runtime registration: descriptor staging only;
- lifecycle delivery: short process-local startup reactions;
- host action: one constrained durable observation;
- future event consumers: separately designed reactive behavior;
- future durable work: separately designed jobs/runs/moves requests and worker
  supervision.

The first system-level plugin should still wait until this host context is
implemented and verified. That plugin should use the ordinary source catalog,
activation, runtime loading, mounted runtime, lifecycle delivery, and
observation recording path.

## Out Of Scope

This ADR does not implement:

- generic plugin event appending;
- plugin event type contracts;
- plugin event consumers;
- durable event subscriptions;
- background worker descriptors;
- job/run/move request APIs for plugins;
- provider routing or invocation;
- settings writes or settings validation;
- permission grant mutation;
- plugin-defined HTTP routes;
- frontend or shell surface contribution protocols;
- automatic durable app-started events;
- durable runtime-loaded or lifecycle-delivery tables;
- a first system-level plugin.
