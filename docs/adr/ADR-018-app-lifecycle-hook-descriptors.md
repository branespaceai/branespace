# ADR-018: App Lifecycle Hook Descriptors Are Runtime Contributions

Date: 2026-06-20

## Status

Accepted

## Context

ADR-017 reserved `app_lifecycle_hook` as a future runtime contribution facet
and reserved `app.lifecycle.ready` as an ephemeral app composition signal. The
runtime loader now produces an inspectable process-local snapshot of loaded
plugins and active provider descriptors.

Plugin authors will eventually need a narrow way to say "when the local
branespace app is ready, this plugin has startup work it wants to participate
in." That need is real, but the dangerous step is actual delivery. Delivery
raises questions about startup blocking, sync versus async execution,
timeouts, retries, background supervision, error isolation, durable work
handoff, policy, and what authority a hook receives.

Those questions should not be hidden inside the descriptor boundary. The next
safe step is to make app lifecycle hook intent explicit and inspectable as
runtime contribution data, without invoking hooks.

## Options Considered

### Option A: Add Descriptor-Only App Lifecycle Hooks

Allow activated plugin runtime code to stage an app lifecycle hook descriptor
through the existing runtime registration context. Validate the descriptor as
process-local contribution data and expose it in runtime inspection. Do not
deliver `app.lifecycle.ready`.

This mirrors the active provider path: descriptors become explicit and
inspectable before any operational routing or invocation exists.

### Option B: Add Descriptor Registration And Deliver `app.lifecycle.ready`

Register hook descriptors and immediately invoke them after server composition.

This is too much for the current slice. Delivery would make runtime loading
also define scheduler semantics, error isolation, startup blocking behavior,
and background work rules. Those semantics need their own ADR.

### Option C: Model App Ready As A Durable Event

Append a durable `app.lifecycle.ready` event when the local app starts, then
let future event-consumer machinery react to it.

This makes process coordination look like durable semantic truth. ADR-017
already decided the app-ready signal is process-local by default unless a
future ADR deliberately promotes process lifecycle history to the event
ledger.

## Decision

Use Option A.

`app_lifecycle_hook` is a process-local runtime contribution descriptor. It is
staged by activated plugin runtime code through the runtime registration
context and is included in runtime loading inspection. It is not delivered,
scheduled, retried, persisted, or converted into a durable event.

The only admitted signal in this slice is:

```text
app.lifecycle.ready
```

The descriptor identity is:

- `hook_id`: a non-empty plugin-local hook identifier;
- `hook_plugin_id`: the plugin whose runtime staged the hook;
- `signal_name`: the app lifecycle signal name.

`hook_id` is scoped to `hook_plugin_id`. Duplicate hook ids within one plugin
are invalid. Duplicate hook ids across different plugins are allowed because
the plugin id is part of the descriptor identity.

The runtime registration context may expose a narrow method equivalent to:

```python
context.register_app_lifecycle_hook(
    hook_id="startup",
    signal_name="app.lifecycle.ready",
)
```

The context must set `hook_plugin_id` from the loaded plugin id. Plugin runtime
code must not override it.

Runtime inspection may report:

- total app lifecycle hook descriptor count;
- each hook descriptor's plugin id, hook id, and signal name.

This ADR does not add manifest-declared lifecycle hooks. Lifecycle hook
descriptors are runtime contributions only. If future activation-time
admission needs declared lifecycle hooks, that is a separate design decision.

## Consequences

The runtime loader gains a second contribution facet without making the app
signal operational. Runtime-loaded state remains inspectable and process-local.

Plugins can declare app-ready intent in runtime code, but branespace still has
no hook dispatcher, no startup work execution, and no background worker
supervision.

The `ActiveCapabilityRegistry` remains capability-provider specific. App
lifecycle hook descriptors must not be registered as active providers and must
not affect provider routing.

HTTP remains read-only. The existing plugin runtime inspection endpoint may
expose lifecycle hook descriptor data, but it must not deliver hooks or mutate
state.

No durable `runtime_loaded`, provider, hook, or process lifecycle table is
introduced.

## Out Of Scope

This ADR does not implement:

- `app.lifecycle.ready` delivery;
- lifecycle hook invocation;
- lifecycle hook callables or handler references;
- async/sync scheduling semantics;
- startup blocking semantics;
- retries, timeouts, or backoff;
- durable process lifecycle events;
- durable hook registration tables;
- background worker supervision;
- event-consumer descriptors;
- projection runners;
- stream handlers;
- surface contributors;
- capability routing or provider invocation;
- permission grants or prompts;
- settings writes or validation;
- frontend or shell work.
