# ADR-031: Capability Provider Handler Registration Boundary

Date: 2026-06-23

## Status

Accepted

## Context

ADR-028 made provider routing explicit. ADR-029 made selected-provider
permission admission explicit. ADR-030 added a command-aware invocation
preflight diagnostic without invoking providers.

The system can now answer:

```text
Which active provider would this capability request route to?
Would this caller be admitted to request that selected provider?
Would this trusted composition path be allowed to attempt invocation?
```

The next pressure is the provider implementation boundary. Runtime plugins can
currently stage active provider descriptors through `provide_capability(...)`,
but there is no process-local handler reference for the selected provider. A
future invocation command must not invent callable lookup semantics at the same
time it invokes providers.

The next boundary should therefore answer a narrower runtime question:

```text
Which active providers have a process-local handler staged by their own
activated runtime plugin?
```

That question is separate from:

- invoking provider handlers;
- request and response schemas;
- sync versus async execution semantics;
- provider exception mapping;
- durable invocation records or events;
- jobs, runs, moves, cancellation, retries, or timeouts;
- HTTP read or mutation APIs;
- plugin runtime command APIs;
- marketplace trust, signing, sandboxing, and provenance.

## Definitions

A **provider descriptor** is the existing process-local runtime claim that an
activated plugin provides a declared capability under a provider id.

A **provider handler reference** is a process-local reference to a callable
staged by the same activated runtime plugin for one provider id and capability
name.

A **handler-registered provider** is an active provider whose staged provider
descriptor has a matching process-local handler reference after runtime
validation.

Handler registration is import-time staging only. It is not an operational
write, not a capability invocation, not a durable fact, and not a command.

## Options Considered

### Option A: Defer Handler Registration Until Invocation

Keep ADR-030 as the last diagnostic and add handler lookup only when the first
invocation command is implemented.

This keeps the current surface smaller, but it makes the first invocation ADR
too broad. Invocation would need to define handler registration, callable
identity, request/response contracts, execution semantics, failure mapping, and
audit behavior in one slice.

### Option B: Add Process-Local Provider Handler Registration

Extend runtime registration so an activated plugin can stage a process-local
handler for a provider descriptor it owns. Runtime loading validates handler
ownership and descriptor match, then exposes only handler presence diagnostics.

This proves the handler boundary without invoking providers, designing
request/response schemas, appending events, creating jobs, or adding HTTP
mutation.

### Option C: Add Manifest-Level Handler Metadata

Add handler names to `plugin.json`, then runtime loading resolves those names
without a runtime registration call.

This makes manifests describe concrete runtime implementation details too
early. It also increases activation contract scope before handler invocation
semantics are known. The runtime entrypoint is the right place to stage
process-local callable references for now.

### Option D: Add First CLI Provider Invocation

Use ADR-030 preflight, look up a handler, and call it from CLI.

This is premature. Even a CLI-only invocation needs request validation,
response shape, exception mapping, audit expectations, idempotency, and durable
work placement.

## Decision

Use Option B.

Add process-local provider handler registration to plugin runtime loading.
Runtime plugins may stage handlers for provider descriptors they own, and
runtime diagnostics may report handler presence. No provider handler is invoked
in this ADR.

The preferred registration shape is to extend `RuntimeRegistrationContext`:

```python
context.provide_capability(
    provider_id="ai.branespace.system.provider_probe.default",
    capability_name="system.provider_probe.observe",
    risk_class="low",
    handler=observe_handler,
)
```

The `handler` argument is optional. Providers without handlers remain valid
active providers. This preserves source/catalog and admission behavior while
allowing the first repo-local provider probe to dogfood handler registration.

Runtime loading should stage handler references in app-service runtime code,
not in the kernel:

```python
ProviderHandlerReference(
    provider_id: str,
    provider_plugin_id: str,
    capability_name: str,
    handler: Callable[..., Any],
)
```

The callable object must remain process-local. It must not appear in DTOs,
HTTP contracts, event payloads, logs, SQLite rows, or CLI output.

## Runtime Validation

Runtime loading should validate provider handlers after running an activated
plugin entrypoint and before publishing runtime contributions.

A handler is valid only when:

- it is callable;
- its provider id is non-empty and unpadded;
- its provider plugin id equals the currently loaded plugin id;
- its capability name is non-empty and unpadded;
- a staged provider descriptor from the same plugin has the same provider id
  and capability name;
- at most one handler is registered for a provider id.

Invalid handler staging should fail only the offending plugin runtime load with
`failed_provider_validation` when it is a handler/descriptor mismatch. A
non-callable handler supplied through the public context API may fail the
entrypoint as invalid runtime code, matching existing lifecycle handler
behavior.

Provider descriptor validation remains authoritative for activated manifest
contracts:

- provider plugin id must match the activated plugin id;
- capability must be declared by the activated plugin;
- runtime risk class must match the activated declaration;
- duplicate provider ids remain invalid.

Handler registration must not make an undeclared provider active.

## Runtime Diagnostics

Runtime inspection should expose handler presence, not handler objects.

Add bounded, read-only diagnostics such as:

- `provider_handler_count`;
- per active provider `handler_registered: bool`;
- optionally per plugin result `provider_handler_ids: tuple[str, ...]`.

The exact DTO names can follow implementation conventions, but the public
meaning must stay narrow:

```text
handler_registered = a callable was staged and validated for this active provider
```

It does not mean:

- the provider can be invoked today;
- the handler has a supported request signature;
- the handler is synchronous or asynchronous;
- the handler will succeed;
- a durable execution record exists.

Read-only HTTP runtime inspection may project the same non-callable diagnostics
because HTTP remains read-only. No HTTP route may invoke or mutate provider
state.

## Relationship To ADR-030 Preflight

ADR-031 does not change ADR-030 preflight states.

ADR-030 `ready` remains a command-and-admission diagnostic over the currently
modeled gates. ADR-031 adds handler presence diagnostics that a future
invocation ADR can compose into execution readiness. The first actual provider
invocation ADR must decide whether missing handlers produce a new preflight
state, an execution denial, or both.

Avoid changing `ready` semantics in this slice because request/response
contracts and invocation execution semantics still do not exist.

## System Provider Probe Dogfood

Update `plugins/system.provider_probe` so its runtime entrypoint registers a
handler for its existing provider descriptor.

The handler must remain inert:

- it is not invoked by runtime loading;
- it is not invoked by runtime inspection;
- it is not invoked by HTTP inspection;
- it does not append events;
- it does not create branes, jobs, runs, moves, or grants;
- it does not call other providers.

The handler implementation may be a minimal callable because its signature is
not a contract yet.

## Boundaries

This ADR does not add:

- provider invocation;
- request schemas;
- response schemas;
- provider exception mapping;
- handler timeout, cancellation, retry, or async execution policy;
- durable invocation records or events;
- generic event appending;
- jobs, runs, or moves;
- command admission changes;
- invocation preflight state changes;
- permission grant mutation;
- plugin lifecycle mutation;
- provider routing defaults;
- plugin runtime command APIs;
- HTTP mutation;
- settings writes or validators;
- migrations;
- frontend or shell UI work;
- background workers;
- marketplace, signing, sandboxing, or provenance enforcement.

No branespace source module may import top-level `plugins/`. Runtime loading
continues to import only currently activated plugin runtime modules with
Python entrypoints from explicitly supplied source roots.

## Testing Requirements

The implementation should prove:

1. `RuntimeRegistrationContext.provide_capability(..., handler=callable)`
   stages a process-local handler reference for the same provider descriptor.
2. Handler registration does not invoke the handler during runtime loading.
3. Runtime inspection reports provider handler presence without exposing the
   callable object.
4. HTTP runtime inspection reports only non-callable handler diagnostics.
5. A provider without a handler remains an active provider with
   `handler_registered` false.
6. `plugins/system.provider_probe` registers a handler for
   `ai.branespace.system.provider_probe.default`.
7. Source-only, disabled, inactive, or no-entrypoint plugins remain inert and
   do not register handlers.
8. Handler registration for an undeclared provider fails only the offending
   plugin runtime load.
9. Handler registration for a provider id owned by another plugin fails only
   the offending plugin runtime load.
10. Handler capability mismatch fails only the offending plugin runtime load.
11. Duplicate handlers for one provider id fail only the offending plugin
    runtime load.
12. Duplicate provider ids still fail provider validation as before.
13. Handler registration does not append events.
14. Handler registration does not create, update, or revoke grants.
15. Handler registration does not activate, enable, install, or disable
    plugins.
16. Handler registration does not deliver app lifecycle signals or runtime
    observations.
17. ADR-030 invocation preflight still does not invoke provider handlers.
18. Architecture tests prevent provider handler references from entering
    kernel, data-layer, HTTP mutation, event-store, grant-mutation, lifecycle
    mutation, or top-level `plugins` imports.

## Consequences

branespace gains a process-local implementation boundary for providers without
crossing into invocation:

```text
activated manifest declares capability
-> runtime stages active provider descriptor
-> runtime stages optional provider handler reference
-> runtime validates descriptor/handler match
-> runtime inspection reports handler presence
```

This prepares the next invocation ADR to focus on request contracts,
execution, failure mapping, and durability. The kernel remains abstract:
provider handler callables stay in app-service runtime loading and never become
kernel state, SQL state, HTTP payloads, or plugin-to-plugin imports.
