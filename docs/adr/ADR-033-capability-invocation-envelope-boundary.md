# ADR-033: Capability Invocation Envelope Boundary

Date: 2026-06-23

## Status

Accepted

Amended by ADR-116: after generic command-origin admission and syntactic
capability-name validation, request-envelope preparation reports
`command_denied` for `agent.run` before caller-payload validation, home
resolution, runtime loading, routing, grant reads, handler inspection, or
envelope construction. `agent.run` requires its dedicated closed request and
binding path.

## Context

ADR-028 made provider routing explicit. ADR-029 joined route selection with
selected-provider permission admission. ADR-030 added command-aware invocation
preflight. ADR-031 added process-local provider handler registration. ADR-032
made invocation preflight handler-aware without invoking providers.

The system can now answer:

```text
Which active provider would this capability request route to?
Would this caller be admitted to request that selected provider?
Would this trusted composition path be allowed to attempt invocation?
Does the selected provider have a validated process-local handler?
```

The next pressure is the data contract that crosses the invocation boundary.
Even a local CLI-only invocation must not pass arbitrary Python objects or a raw
caller dictionary directly to a provider handler. The host must separate
caller-supplied payload from branespace-supplied authority such as command
origin, caller plugin id, selected provider id, capability name, and risk class.

The next boundary should therefore answer one narrower question:

```text
If command admission allows, the caller payload is syntactically valid, and
handler-aware preflight is ready, what process-local request envelope would a
future provider invocation receive?
```

That question is still separate from:

- invoking provider handlers;
- selecting a Python handler call signature;
- provider-specific request schema validation;
- provider response execution;
- provider exception mapping;
- timeout, cancellation, retry, or async execution policy;
- durable invocation records or events;
- jobs, runs, moves, or idempotency;
- HTTP read or mutation APIs;
- plugin runtime command APIs;
- marketplace trust, signing, sandboxing, and provenance.

## Definitions

A **capability invocation caller payload** is the caller-supplied JSON object
intended for the selected capability provider. It is untrusted input. ADR-033
only validates that it is a JSON object with JSON-compatible values.

A **capability invocation request envelope** is a process-local host-owned
object that combines:

- a branespace-generated invocation id;
- the trusted command name and command origin;
- caller plugin id;
- requested capability name;
- optional requested provider id;
- selected provider id, plugin id, capability name, and risk class from
  handler-aware preflight;
- the validated caller payload.

A **capability invocation response envelope** is the corresponding host-owned
success response shape for a future provider result. ADR-033 defines only the
successful response payload contract. Provider exceptions and failed invocation
result mapping remain out of scope.

The invocation id is a process-local correlation id. It is not a durable
invocation record, retry token, idempotency key, grant, route lease, or promise
that an invocation will be executed.

## Options Considered

### Option A: Pass Raw Caller Payloads To Providers Later

Treat future provider handlers as functions that receive the caller-supplied
payload directly.

This is too weak. It blurs caller data with host authority, makes provider
handlers infer selected-provider context from ambient state, and leaves no
stable place for future durable records, audit events, policy traces, or
response validation.

### Option B: Add Minimal Host-Owned Invocation Envelopes

Define a small request envelope and success response envelope with validated
JSON-object payloads and branespace-supplied metadata. Add a read-only
preparation boundary that can produce a request envelope only after command
admission, payload validation, and ADR-032 handler-aware preflight.

This is the narrowest useful next step. It gives the first real invocation ADR
a concrete contract while still avoiding provider execution, durable records,
HTTP mutation, schema registries, and async policy.

### Option C: Add Provider-Specific Schemas First

Require plugins to declare JSON Schemas or Pydantic models for each provided
capability before any request envelope exists.

Those schemas will be important later, but they are premature now. A schema
registry needs versioning, compatibility rules, validation diagnostics, and
possibly migration behavior. The generic host envelope should come first.

### Option D: Add Durable Invocation Records First

Create a durable invocation table or event before defining the process-local
request and response contract.

Durability matters, but without a stable envelope the durable record would
either store arbitrary caller data or force too many execution decisions into
the database design. The in-process contract should precede storage.

## Decision

Use Option B.

Add a minimal capability invocation envelope boundary. The boundary is still
non-operative: it prepares and validates the process-local contract a future
invocation command would use, but it does not call provider handlers.

The preparation order is intentionally fail-closed:

```text
command denied
-> command_denied

command allowed + caller payload is not a JSON object
-> payload_invalid

command allowed + payload valid + handler-aware preflight unavailable
-> unavailable

command allowed + payload valid + handler-aware preflight not_routed
-> not_routed

command allowed + payload valid + handler-aware preflight admission_denied
-> admission_denied

command allowed + payload valid + handler-aware preflight handler_missing
-> handler_missing

command allowed + payload valid + handler-aware preflight ready
-> ready with request envelope
```

Command admission remains the outer gate. A command denial must not resolve
home, validate the payload deeply, load runtime modules, read grants, route
capabilities, ask permission policy, or inspect handler readiness.

Payload validation should happen before runtime loading when command admission
allows. Invalid payloads should not import activated plugin runtime modules.

## Request Envelope Shape

The first request envelope should be an immutable Python contract, not a public
HTTP schema and not a database row. Exact class names may follow implementation
conventions, but the contract should include:

```python
CapabilityInvocationRequestEnvelope(
    invocation_id: str,
    command_name: str,
    command_origin: str,
    caller_plugin_id: str,
    capability_name: str,
    requested_provider_id: str | None,
    selected_provider_id: str,
    selected_provider_plugin_id: str,
    selected_capability_name: str,
    selected_risk_class: str,
    payload: Mapping[str, JsonValue],
)
```

Host-supplied fields are authoritative. The caller supplies only the payload
and the ordinary request selectors already used by preflight:

- caller plugin id;
- capability name;
- optional requested provider id.

The caller must not supply or override:

- command name;
- command origin;
- invocation id;
- selected provider id;
- selected provider plugin id;
- selected capability name;
- selected risk class;
- handler readiness;
- permission decision.

The request envelope should be created only when ADR-032 preflight returns
`ready`. It must not contain a provider handler callable, module name, function
name, function repr, or plugin runtime object.

## Payload Rules

The caller payload must be a JSON object:

- top-level value is an object;
- object keys are strings;
- values are JSON-compatible:
  - `null`;
  - booleans;
  - strings;
  - finite numbers;
  - arrays;
  - nested objects.

Reject:

- top-level arrays, strings, numbers, booleans, or null;
- non-string object keys;
- NaN or infinite numbers;
- bytes, sets, tuples, dataclasses, callables, or arbitrary Python objects;
- values that cannot be represented as JSON without custom encoders.

The validator may normalize accepted values into plain immutable or copied
Python containers. The caller must not be able to mutate the original input
after envelope preparation and thereby change the prepared envelope.

ADR-033 does not add provider-specific schema validation. A payload such as:

```json
{}
```

is syntactically valid even if a future provider-specific contract would reject
it as semantically incomplete.

## Response Envelope Shape

ADR-033 defines only the successful response envelope shape that future
invocation code should produce after a provider returns a valid JSON object.

The first shape should be:

```python
CapabilityInvocationResponseEnvelope(
    invocation_id: str,
    provider_id: str,
    provider_plugin_id: str,
    capability_name: str,
    data: Mapping[str, JsonValue],
)
```

`data` follows the same JSON-object rules as request `payload`.

Providers should not be allowed to forge host metadata in the response. A
future invocation command should copy authoritative ids from the request
envelope and wrap only the provider-returned data.

ADR-033 does not define failed response envelopes. Provider exceptions, invalid
provider return values, cancellation, timeouts, and partial outputs need a
separate failure-mapping ADR.

## Composition

The envelope preparation service should remain transport-neutral under
`branespace.app.services`.

It may compose:

```text
trusted origin from composition
-> CommandPolicy.decide(kernel.capability_invocations.invoke, origin)
-> if denied: command_denied result
-> generic JSON-object payload validation
-> ADR-032 handler-aware invocation preflight
-> if ready: create request envelope
```

The pure envelope and JSON-value validation contracts may live in the kernel
domain because they are abstract invocation contracts, not concrete provider
behavior. The kernel must not import app services, plugin runtime, data-layer,
HTTP, or top-level plugins.

The app-service preparation result should preserve enough diagnostics to
explain why an envelope was not prepared:

- command denial reason;
- payload validation error when payload is invalid;
- ADR-032 preflight state and reason when preflight is not ready;
- selected provider diagnostics when preflight reaches them.

## CLI Shape

ADR-033 does not require a new CLI command.

The existing CLI preflight remains useful for readiness diagnostics. A future
CLI invocation command may accept a JSON object payload and then use this
envelope preparation boundary internally before calling a provider.

If an implementation adds a diagnostic-only CLI for envelope preparation, it
must remain read-only and must not expose:

```text
--command-origin
```

Command origin is still trusted composition data, not caller input.

## Boundaries

This ADR does not add:

- provider invocation;
- provider handler lookup beyond ADR-032 handler-ready diagnostics;
- provider-specific request schemas;
- failed response envelopes or exception mapping;
- timeout, cancellation, retry, async, or concurrency policy;
- durable invocation records or events;
- generic event appending;
- jobs, runs, or moves;
- idempotency keys or retry tokens;
- command admission changes;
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

No envelope DTO, diagnostic result, CLI output, HTTP schema, event payload, or
database row may expose provider handler callables.

No branespace source module may import top-level `plugins/`. Runtime loading
continues to import only currently activated plugin runtime modules with Python
entrypoints from explicitly supplied source roots.

## Testing Requirements

The implementation should prove:

1. Command denial short-circuits before home resolution, payload validation,
   runtime loading, grants, routing, permission, or handler diagnostics.
2. Non-object payloads return `payload_invalid` after allowed command
   admission and before runtime loading.
3. Object payloads with non-string keys are rejected.
4. Payloads containing NaN, infinity, bytes, sets, tuples, dataclasses,
   callables, or arbitrary objects are rejected.
5. Nested JSON-compatible object payloads are accepted and copied or frozen so
   later caller mutation cannot change the envelope.
6. Handler-aware preflight states `unavailable`, `not_routed`,
   `admission_denied`, and `handler_missing` are preserved and do not produce a
   request envelope.
7. A ready caller/provider pair produces a request envelope with host-supplied
   selected provider metadata from preflight.
8. Caller-supplied payload keys cannot override host metadata.
9. Request envelopes never include provider handler callables, function names,
   module names, or reprs.
10. Successful response envelope validation accepts JSON-object data and copies
    or freezes it.
11. Successful response envelope validation rejects non-object or non-JSON data.
12. Envelope preparation does not invoke provider handlers.
13. Envelope preparation does not append events.
14. Envelope preparation does not create, update, or revoke grants.
15. Envelope preparation does not activate, enable, install, or disable
    plugins.
16. Envelope preparation does not deliver app lifecycle signals or runtime
    observations.
17. Architecture tests keep envelope contracts free of plugin runtime callables,
    SQL, HTTP mutation, lifecycle mutation, grant mutation, and top-level
    `plugins/` imports.

## Consequences

branespace gains a stable process-local contract immediately before provider
execution:

```text
command policy allowed
-> caller payload is a JSON object
-> route selected provider
-> selected-provider permission admitted caller
-> selected provider handler is registered
-> host-owned request envelope is prepared
```

The first actual provider invocation ADR can now focus on handler lookup,
calling semantics, provider return validation, exception mapping, and whether
the first execution path remains CLI-only. The kernel remains abstract: it owns
the envelope contract, while concrete provider code stays behind plugin runtime
and app-service composition.
