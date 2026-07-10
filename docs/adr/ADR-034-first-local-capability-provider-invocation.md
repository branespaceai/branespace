# ADR-034: First Local Capability Provider Invocation

Date: 2026-06-23

## Status

Accepted

Amended by ADR-116: `agent.run` cannot execute through generic direct or
prepared provider invocation. Every unbound generic invocation entry point
rejects before home resolution, runtime loading, handler lookup, generic
provider-context construction, or provider execution.

## Context

ADR-028 made provider routing explicit. ADR-029 joined route selection with
selected-provider permission admission. ADR-030 added command-aware invocation
preflight. ADR-031 added process-local provider handler registration. ADR-032
made invocation preflight handler-aware. ADR-033 added a host-owned request and
success response envelope boundary without invoking providers.

The system can now answer:

```text
Which active provider would this capability request route to?
Would this caller be admitted to request that selected provider?
Would this trusted composition path be allowed to attempt invocation?
Does the selected provider have a validated process-local handler?
What host-owned request envelope would be passed to that handler?
```

The next pressure is the first actual provider call. The first invocation
boundary must prove that the normal plugin and capability chain can execute a
provider, but it must not silently become the general execution runtime. The
first slice should stay local, synchronous, CLI-originated, process-local, and
diagnostic.

The next boundary should therefore answer one narrow question:

```text
If ADR-033 envelope preparation is ready, can a trusted local CLI composition
look up the selected validated process-local handler, call it with the request
envelope, and wrap a valid JSON-object return value?
```

That question is still separate from:

- provider-specific request schemas;
- failed response envelopes as kernel contracts;
- durable invocation records or events;
- jobs, runs, moves, workers, leases, retries, or idempotency;
- async execution, cancellation, timeouts, or concurrency policy;
- HTTP mutation APIs;
- plugin runtime command APIs;
- settings validation or writes;
- real external model/tool/device providers;
- marketplace trust, signing, sandboxing, and provenance.

## Definitions

A **local capability provider invocation** is a trusted process-local call from
branespace app-service composition to a validated provider handler staged by an
activated plugin runtime.

A **provider invocation request** is the ADR-033
`CapabilityInvocationRequestEnvelope`.

A **provider invocation success response** is the ADR-033
`CapabilityInvocationResponseEnvelope`, created by branespace after validating
that a provider returned a JSON object.

A **provider invocation diagnostic result** is the transport-neutral app-service
result that reports success or the reason invocation did not complete. It is
not a durable event, database row, job, run, move, or kernel execution record.

The first invocation id remains the ADR-033 process-local correlation id. It is
not durable and must not be treated as an idempotency key, retry token, lease,
or audit record.

## Options Considered

### Option A: Define Failure Mapping Before Calling Providers

Add a standalone failure taxonomy or failed response envelope before any
provider handler is invoked.

This is clean in isolation, but it risks designing failure contracts without
the concrete pressure of handler lookup, call shape, and return validation. It
would still leave the plugin/capability chain unproved end to end.

### Option B: Add First Local CLI-Only Synchronous Invocation

Add a transport-neutral app-service invocation boundary and expose it through a
trusted local CLI command. The service prepares the ADR-033 request envelope,
looks up the selected process-local handler, calls it synchronously with the
request envelope, validates the returned JSON object, and wraps it in the
ADR-033 success response envelope.

This is the smallest real execution slice. It proves the plugin-provided
capability chain without adding durable execution, HTTP mutation, async policy,
provider-specific schemas, or real external integrations.

### Option C: Add Durable Invocation Jobs First

Represent provider invocation as durable jobs, runs, and moves before the first
handler call.

Durability is important, but premature here. Durable execution should not
encode unclear handler call semantics, return validation, and failure mapping.
The process-local call boundary should come first.

### Option D: Add HTTP Invocation

Expose provider invocation through HTTP now.

This violates the current read-only HTTP constraint and would force command
policy, caller identity, payload transport, mutation safety, and future
security questions into the first invocation slice.

## Decision

Use Option B.

Add the first local capability provider invocation boundary. The boundary is
trusted, CLI-originated, synchronous, and process-local. It is intentionally not
the durable execution runtime.

The invocation order is fail-closed:

```text
command denied
-> command_denied

command allowed + caller payload invalid
-> payload_invalid

command allowed + payload valid + envelope preflight unavailable
-> unavailable

command allowed + payload valid + envelope preflight not_routed
-> not_routed

command allowed + payload valid + envelope preflight admission_denied
-> admission_denied

command allowed + payload valid + envelope preflight handler_missing
-> handler_missing

command allowed + payload valid + envelope ready + selected handler missing
-> handler_missing

command allowed + payload valid + envelope ready + handler raises
-> provider_failed

command allowed + payload valid + envelope ready + handler returns invalid data
-> response_invalid

command allowed + payload valid + envelope ready + handler returns JSON object
-> succeeded with response envelope
```

The duplicate `handler_missing` check is intentional. ADR-032/033 readiness is
a diagnostic snapshot. The invocation service must still verify that the
selected handler reference exists in the same process-local runtime snapshot it
uses for the call.

## Handler Call Shape

The first provider handler call shape is exactly one positional argument:

```python
handler(request_envelope)
```

where `request_envelope` is the ADR-033
`CapabilityInvocationRequestEnvelope`.

The handler must return a JSON object. Branespace wraps the returned object in:

```python
CapabilityInvocationResponseEnvelope(
    invocation_id=request_envelope.invocation_id,
    provider_id=request_envelope.selected_provider_id,
    provider_plugin_id=request_envelope.selected_provider_plugin_id,
    capability_name=request_envelope.selected_capability_name,
    data=provider_return_value,
)
```

Host-supplied response metadata is copied from the request envelope. Providers
must not be allowed to forge the invocation id, provider id, provider plugin id,
or capability name by returning similarly named keys in `data`.

ADR-034 does not support alternative signatures, keyword injection, streaming,
async handlers, generators, partial output, or provider-specific typed request
objects.

## Handler Lookup

Handler lookup belongs in `branespace.app.services`, composing existing
process-local plugin runtime loading results. It must not move callable
references into the kernel.

The invocation service may load the runtime snapshot once and derive both:

- active providers and handler references;
- the same admission/preflight diagnostics already used by ADR-032/033.

If implementation cannot avoid duplicate runtime loading without broad
refactoring, it should prefer a small internal app-service helper over exposing
handler callables through public DTOs. No DTO, CLI output, HTTP contract, event,
database row, or log should include a handler object, function name, module
name, or repr.

Handler lookup must match the selected provider id from the request envelope.
Only a validated handler reference staged by the selected provider's own
activated plugin runtime may be invoked.

## Result States

The transport-neutral invocation result should report:

- app home;
- command name, origin, allowed flag, and reason;
- caller plugin id;
- requested capability name;
- requested provider id;
- invocation state;
- invocation reason;
- preparation diagnostics;
- request envelope when prepared;
- response envelope on success;
- provider error summary for provider failure;
- response validation error for invalid provider return values.

The first invocation states are:

- `command_denied`;
- `payload_invalid`;
- `unavailable`;
- `not_routed`;
- `admission_denied`;
- `handler_missing`;
- `provider_failed`;
- `response_invalid`;
- `succeeded`.

For non-success states, `response_envelope` must be absent.

Provider failure diagnostics should be intentionally narrow. They may include
the provider exception type name and a generic failure reason. They must not
include provider exception messages, tracebacks, locals, handler reprs, source
paths, or secrets. Exception-message sanitization can be designed later if a
real diagnostic need appears.

## CLI Shape

Add a local CLI command:

```bash
branespace capability-invocations invoke \
  --caller-plugin-id ai.branespace.system.caller_probe \
  --capability-name system.provider_probe.observe \
  --payload-json '{}' \
  --plugin-source-root plugins
```

Optional provider disambiguation remains:

```bash
branespace capability-invocations invoke \
  --caller-plugin-id ai.branespace.system.caller_probe \
  --capability-name system.provider_probe.observe \
  --provider-id ai.branespace.system.provider_probe.default \
  --payload-json '{}' \
  --plugin-source-root plugins
```

The CLI command origin is fixed by composition as `local.cli`. The command must
not accept:

```text
--command-origin
```

The CLI may print deterministic, script-inspectable diagnostics plus successful
response data. It must not print handler callables, function names, module
names, tracebacks, or plugin runtime object reprs.

Payload input should be a JSON object string supplied with `--payload-json`.
Invalid JSON or non-object JSON should fail before runtime loading.

## Boundaries

This ADR does not add:

- HTTP invocation or mutation;
- durable invocation records or events;
- generic event appending;
- jobs, runs, moves, workers, leases, retries, or idempotency;
- async execution, cancellation, timeout, or concurrency policy;
- provider-specific schemas;
- streaming output or partial output;
- plugin runtime command APIs;
- permission grant mutation;
- plugin lifecycle mutation;
- provider routing defaults;
- settings writes or validators;
- migrations;
- frontend or shell UI;
- real model/tool/device provider integrations;
- marketplace, signing, sandboxing, or provenance enforcement.

The provider handler is trusted first-party/runtime code already imported by
activated plugin runtime loading. ADR-034 does not make untrusted plugin code
safe, sandboxed, or remotely installable.

HTTP remains read-only. Read-only HTTP inspection must not invoke providers.

## Testing Requirements

The implementation should prove:

1. A ready system caller/provider probe request invokes the provider handler and
   returns a success response envelope.
2. The provider handler receives the ADR-033 request envelope with host-owned
   metadata and immutable payload.
3. Caller payload keys cannot override response metadata.
4. Command denial returns `command_denied` before payload validation, home
   resolution, runtime loading, grants, routing, permission, or handler
   diagnostics.
5. Invalid JSON CLI payloads fail before runtime loading.
6. Non-object JSON payloads fail before runtime loading.
7. `unavailable`, `not_routed`, `admission_denied`, and `handler_missing`
   preparation states do not invoke handlers.
8. A missing selected handler at call time returns `handler_missing`.
9. Provider exceptions return `provider_failed` without leaking exception
   messages, tracebacks, locals, handler reprs, or secrets.
10. Provider non-object or non-JSON return values return `response_invalid`.
11. Successful response data is copied or frozen so later provider-owned
    mutation cannot mutate the response envelope.
12. Invocation does not append events, create durable records, mutate grants,
    mutate plugin lifecycle, deliver app lifecycle signals, or record runtime
    observations.
13. The CLI does not accept `--command-origin`.
14. HTTP remains read-only and has no invocation route.
15. Architecture tests prevent invocation code from importing HTTP surfaces,
    SQL mutation paths, event appenders, grant mutation commands, plugin
    lifecycle mutation commands, jobs/runs/moves mutation services, or
    top-level `plugins/`.
16. Architecture tests prevent provider handler callables or callable metadata
    from leaking into DTOs, HTTP contracts, event payloads, database rows, or
    CLI output helpers.

## Consequences

branespace gains the first end-to-end local capability invocation path:

```text
trusted local CLI command
-> command admission
-> caller payload JSON-object validation
-> selected provider routing and permission admission
-> selected process-local handler readiness
-> host-owned request envelope
-> synchronous provider handler call
-> host-owned success response envelope or bounded diagnostic failure
```

The next ADRs can decide, separately, whether to add provider-specific schemas,
durable invocation records, job/run/move execution, async policy, HTTP
mutation, or real provider integrations. The kernel remains abstract: it owns
the invocation contracts, while concrete execution composition stays in app
services and provider behavior stays in plugins.
