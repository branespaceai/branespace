# ADR-034: Capability Invocation Envelope, Execution, And Trace

Date: 2026-06-23

## Status

Accepted

Amended by ADR-122 on 2026-07-22 to exclude critical computer execution from
generic invocation and preserve its dedicated binding, authority, intent,
cancellation, and terminal protocol.

Amended by ADR-124 on 2026-08-14 to admit one dedicated host-initiated,
plan-sealed construction-stage path outside generic plugin-caller invocation.
Every exact stage retains registered-handler identity, execution-time
revalidation, contract-valid response, sanitized failure, and content-free
attribution; provider-less routing and plugin-visible generic invocation remain
unavailable.

Amended by ADR-139 on 2026-08-24 to recognize one exact immutable
`capability.provider_failure.v1` value as a closed alternate provider outcome.
Generic state remains `provider_failed`; arbitrary exceptions and malformed or
unknown values still collapse to the fixed generic failure.

Amended by ADR-141 on 2026-08-25 to reserve `construction.transform` for the
dedicated host-sealed construction path. Generic invocation rejects it before
routing or provider work; typed construction registration grants no generic
caller or trace authority.

Amended by ADR-159 on 2026-09-06: generic envelopes, preflight, direct/prepared invocation and tracing reject the providerless Agent-use gate, delegated function-tool leaves and typed MCP catalog coordinator; dedicated paths retain only metadata causal facts.

Amended by ADR-160 on 2026-09-06: all four fixed OAuth effects are excluded from generic invocation and payload tracing; their dedicated initiator/caller envelopes produce only closed metadata effect traces, never secret protocol material.

Amended by ADR-171 on 2026-10-01: `profile.route` uses dedicated host-owned
admission with an exact scoped disclosure grant, original host conversation
principal, active registered provider and risk, command policy and current
trusted conversation custody. Its inert conversation stewardship manifest is
not a runtime participant.
Generic invocation and payload tracing reject it. This optional path creates no
mandatory routing-provider dependency for ordinary conversations and no
synthetic activation or unscoped grant.

## Context

ADR-028 establishes command-aware routing, selected-provider admission, and
handler readiness. Actual invocation still needs one host-owned data boundary,
one validated handler lookup, bounded result semantics, and a durable fact that
does not turn synchronous provider execution into a second job runtime.

Raw caller dictionaries, ambient provider state, callable references in DTOs,
or provider-authored authority metadata would make the capability membrane
uninspectable and unsafe.

## Decision

The generic capability invocation path is a synchronous, process-local
application-service composition:

```text
command admission
-> JSON-object payload validation
-> routing, permission, and handler-aware preflight
-> host-owned request envelope
-> execution-time revalidation and exact registered-handler lookup
-> provider call
-> host-owned result and response envelope
-> eligible metadata-only durable trace
```

Capability-specific contracts may add stricter request, authority, binding,
context, response, and durability rules. They cannot weaken this generic
membrane.

The pre-routing JSON-object check above is only the bounded generic envelope
shape needed to copy and freeze finite data safely. Capability-specific typed
or semantic validation occurs at the position required by its accepted
authority contract, after any authority gate that must precede content
interpretation and always before provider effects. For `model.infer`, exact
provider/model authority precedes typed request validation; command denial
still precedes all payload validation.

## Request Envelope

The immutable `CapabilityInvocationRequestEnvelope` contains:

- a host-generated invocation id;
- trusted command name and origin;
- caller plugin id and requested capability name;
- optional requested provider id;
- selected provider id, provider plugin id, capability name, and risk class;
  and
- a copied and frozen caller payload.

The caller payload must be a JSON object with string keys and finite,
JSON-compatible values. Arbitrary Python objects, bytes, tuples, sets,
callables, non-finite numbers, and non-object top-level values are rejected.

The caller cannot supply or override command origin, invocation id, selected
provider metadata, risk, permission state, or handler identity. The invocation
id is correlation metadata, not authority, an idempotency key, a retry token,
or a lease.

Command denial occurs before payload validation and local-state access.
Payload rejection occurs before runtime loading. An envelope is created only
when handler-aware preflight is `ready`.

## Registered Handler Execution

Only a handler validated and staged by the selected active provider's runtime
under ADR-016 may execute. Lookup must match all of:

- selected provider id;
- selected provider plugin id; and
- selected capability name.

Callables remain inside application runtime composition. They must not appear
in kernel contracts, public DTOs, HTTP projections, CLI output, events,
database rows, or logs.

Immediately before execution, the service revalidates current command,
routing, permission, provider metadata, and handler availability. Drift or
unavailability produces a non-executing result. Prepared invocation state is
not a transferable execution right.

A handler receives the request envelope. A handler that declared the supported
context-aware signature also receives a host-owned, operation-scoped provider
context. That context exposes only capabilities accepted by its governing
ADRs, and it is revoked when the handler returns or raises. Provider-specific
runtime adapters remain plugin-owned under ADR-081.

The generic call is synchronous. Streaming, generators, background execution,
retry, cancellation, timeout, and concurrency policy are not implied.

## Response And Failure Semantics

On success, the provider returns a JSON object. The host copies and freezes it
inside `CapabilityInvocationResponseEnvelope` with invocation id, provider
id, provider plugin id, and capability name copied from the request envelope.
Provider data cannot forge those fields.

If the operation-scoped context revealed a secret, provider output containing
that revealed value is rejected rather than returned. ADR-074 governs secret
and connection authority; successful secret resolution never authorizes
secret exfiltration.

The generic invocation states are:

- `command_denied`;
- `payload_invalid`;
- `unavailable`;
- `not_routed`;
- `admission_denied`;
- `handler_missing`;
- `provider_failed`;
- `response_invalid`; and
- `succeeded`.

No non-success state carries a response envelope. Provider exceptions map to a
fixed, sanitized provider-failure category and reason. Exception messages,
tracebacks, locals, source paths, callable metadata, and secret values are not
returned or persisted. Invalid or secret-bearing provider output maps to
`response_invalid`.

ADR-139 adds one non-exception alternate outcome. The host recognizes only the
exact canonical `CapabilityProviderFailure` value containing one closed
`CapabilityProviderFailureCode`; it copies that code into the typed invocation
result and eligible metadata-only trace while preserving state
`provider_failed`. Duck-typed, subclassed, malformed, or unknown values are not
recognized. Arbitrary exceptions still follow the fixed collapse above and
cannot acquire signal meaning from their type, message, cause, or attributes.

New provider-failure traces use only ADR-139's closed code in
`provider_error_reason`. Existing fixed generic reasons remain readable and
normalize to `provider_failed` in new diagnostic projections; Core does not
rewrite durable history. The code is diagnostic only and never changes
admission, routing, permission, handler selection, retry, fallback, or effect
semantics.

## Durable Invocation Trace

Every trace-eligible final generic invocation attempts to append exactly one:

```text
event_type: kernel.capability.invocation.traced
source: kernel.capabilities.invocation
actor_id: caller plugin id
```

Schema version 1 records only host-owned metadata:

- invocation, command, origin, caller, capability, and requested provider ids;
- selected provider, plugin, capability, and risk metadata when known;
- final state and bounded reason or error categories; and
- `payload_persisted=false` and `response_data_persisted=false`.

Schema version 2 is a deliberately narrow capability-specific extension used
only by ADR-116's direct local-operator `agent.run` command. It replaces
`caller_plugin_id` with one closed `agent.run.initiator.v1` value and is valid
only when the capability is `agent.run`, the initiator is the fixed local
operator, and the initiator origin matches the trace origin. It is not a
generic plugin-authored initiator envelope and grants no authority. Shared
trace inspection and ADR-116 outer-fact validation opt into versions 1 and 2
as a closed discriminated union. Existing model, message, and causality
consumers remain strictly version 1. Wrong-version, mixed-caller,
missing-version, or malformed facts are bounded invalid traces rather than
partially projected data.

The trace never contains request payload, provider response data, authority
tokens, raw secrets, exception messages, tracebacks, handler names, module
names, locals, or source paths.

`command_denied` and `payload_invalid` are not trace-eligible because their
short-circuit rules preclude local-state access. A missing or unusable event
ledger is not created or repaired just to trace. Other final states may be
traced when an initialized writable event ledger already exists.

Trace recording is reported separately as `recorded`, `skipped`, or
`failed`. A trace failure preserves the underlying invocation outcome and
never reinvokes the provider. The trace is durable audit truth, not an
invocation table, response store, queue, lease, or retry record.

Read-only trace inspection is bounded and metadata-only. A malformed event or
storage row is returned only as a fixed structural diagnostic; inspection must
never expose raw event JSON, partially parsed payload fields, request or
response content, exception text, tracebacks, paths, or secrets. HTTP or shell
projections cannot weaken this redaction boundary and do not repair malformed
facts.

## Capability-Specific Exclusions

`agent.run` is rejected by every generic preflight, envelope, direct,
prepared, and traced invocation entry point before generic runtime or provider
execution. ADR-116 owns its dedicated binding, restricted context, lifecycle,
provenance, and atomic terminal trace semantics. Its host-owned terminal write
may reuse the trace event identity and the closed schema-version-2 payload
above; this does not admit `agent.run` through a generic invocation entry
point.

`model.infer` uses the accepted typed model contract and exact authority
rules governed by ADR-071, ADR-079, ADR-115, and ADR-117. Its use of the shared
invocation substrate does not make the untyped JSON-object contract its
semantic authority.

`computer.execute` and its authority operations are rejected by generic
preflight and invocation. ADR-122 owns their exact resource binding, critical
supervised or Run-delegated authority, pre-effect intent, operation-affine
cancellation, one-attempt execution, and terminal provenance.

## Package Boundary

The kernel owns immutable envelope and trace-payload validation. Runtime
handler references, provider contexts, execution, trace composition, and
concrete persistence remain outside the kernel. Inbound surfaces call
transport-neutral application services and do not import provider handlers,
runtime loaders, event stores, permission stores, or data-layer adapters.

Generic invocation does not create jobs, runs, or moves and is not a durable
agent runtime. Any operation that requires durable lifecycle, multi-step
execution, or capability-specific atomic provenance must define that behavior
separately.

## Consequences

Provider execution crosses one inspectable host envelope, calls only the
selected registered handler, returns only validated host-wrapped data, and
leaves one bounded durable completion fact when tracing is possible. Execution
failure and trace failure remain distinct, and neither recovery nor audit can
duplicate provider side effects.
