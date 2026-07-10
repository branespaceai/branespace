# ADR-109: Trusted Local Model Capability Request Causality Recording Boundary

Date: 2026-07-07

## Status

Accepted

Stewardship correction, 2026-07-10: the current
`kernel.conversations.record_model_capability_request` operation and
`core.conversations` declaration are legacy implementation state. Generic
model-to-capability causality requires migration to `core.models` or a generic
invocation-provenance owner; that migration is not implemented by this ADR.

Implementation status: implemented as a trusted local app-service and CLI
recording operation with focused tests and architecture guards. No turn-step
coordinator, model-output parsing, provider tool-call APIs, automatic
capability invocation, tool argument schemas, raw model output persistence, raw
capability response persistence, context assembly behavior, agentic runtime
behavior, jobs/runs/moves orchestration, streaming, retries, migrations,
tables, projections, HTTP routes, or Web Shell behavior are accepted by this
ADR.

## Context

ADR-108 accepted the source relation:

```text
core.model_invocation.requested_capability_invocation
```

The relation links one completed model invocation event to one capability
invocation trace event and means:

```text
this completed model invocation is durably asserted by trusted local authority
to have requested this capability invocation attempt
```

The source-catalog implementation declared the relation in
`plugins/core.conversations/plugin.json` and kept it inert. The next useful
runtime step is to record this explicit causality edge for already existing
events, without implementing a coordinator or tool runtime.

## Problem Statement

branespace needs a small trusted local operation that can assert model-to-
capability request causality as a durable relation.

The unsafe shortcut is:

```text
model event precedes capability trace
-> infer causality
```

Chronology is not causality.

Another unsafe shortcut is:

```text
model output text
-> parse tool request
-> execute capability
-> record causality
```

That requires provider tool-call contracts, argument schemas, routing,
permission decisions, streaming, retries, and possibly run/move grouping. This
ADR does not accept that behavior.

The required slice is smaller:

```text
trusted local caller supplies two existing event ids
operation validates both event anchors
operation creates or reuses one causality relation
operation returns bounded metadata only
```

## Decision

branespace accepts a trusted local model capability request causality recording
operation:

```text
kernel.conversations.record_model_capability_request
```

The operation accepts:

```text
model_invocation_event_id
capability_invocation_trace_event_id
trusted local command origin
optional actor id
```

It validates that:

- the model event exists;
- the model event type is `kernel.model.invocation.completed`;
- the model event source is `kernel.model.invocation`;
- the model terminal payload is valid and has `terminal_state=completed`;
- the capability trace event exists;
- the capability trace event type is `kernel.capability.invocation.traced`;
- the capability trace event source is `kernel.capabilities.invocation`;
- the capability trace payload is valid;
- the active source catalog declares
  `core.model_invocation.requested_capability_invocation`.

It then records the relation:

```text
relation_type=core.model_invocation.requested_capability_invocation
role=model_invocation_event,        target_type=event, target_id=<completed-model-event-id>
role=capability_invocation_event,   target_type=event, target_id=<trace-event-id>
```

The first CLI surface is:

```text
branespace conversations record-model-capability-request
```

The operation and CLI names above describe the implemented legacy surface.
They must remain compatible until a separate migration changes stewardship and
all callers together, but they are not the target ownership model and should
not be expanded with new conversation-specific coupling.

This remains trusted local only.

## Idempotence

The operation is idempotent for the exact event pair.

If an existing relation of type
`core.model_invocation.requested_capability_invocation` already links the same
completed model invocation event and capability trace event with the accepted
participant roles and positions, the operation returns:

```text
state=found
```

with the existing relation id.

If no such relation exists, the operation creates one and returns:

```text
state=created
```

This avoids duplicate causality edges from repeated trusted local commands
without introducing a generalized conflict, supersession, or correction model.

## Boundary Rules

### 1. Existing Events Only

The operation does not run a model call, invoke a capability, append a message,
or create a conversation.

Both event ids must already exist in the local event ledger.

### 2. Completed Model Invocation Only

The model side targets only:

```text
kernel.model.invocation.completed
```

The operation rejects started, failed, response-invalid, malformed, missing, or
wrong-source model events. Failed or invalid model invocations do not provide
an accepted completed response from which this operation can assert request
causality.

### 3. Capability Trace May Be Any Valid Trace State

The capability side targets:

```text
kernel.capability.invocation.traced
```

The trace may represent success or failure. The relation says a capability
invocation attempt was requested, not that the capability succeeded or returned
safe data.

### 4. Metadata-Only Result

The operation returns bounded metadata:

- relation id and relation source event metadata;
- model event id, invocation id, provider id, provider plugin id, and model id;
- capability trace event id, invocation id, state, capability name, selected
  provider id, and selected provider plugin id.

It does not return raw model output, provider tool-call payloads, tool
arguments, capability request payloads, raw capability responses, result
message content, context packets, secrets, or connection values.

### 5. No Tool Runtime

The operation does not parse model output, infer tool calls, validate tool
arguments, route tools, or call providers.

Any future provider tool-call contract may use this relation as durable
causality vocabulary, but provider tool-call behavior is not accepted here.

### 6. No Context Eligibility

The relation does not make a capability result eligible for model context.

Result messages may enter future model requests only through accepted
context-bound model operations or future context assembly bindings.

### 7. No HTTP Or Web Shell

This ADR accepts app-service and CLI behavior only.

It does not add local HTTP routes, Web Shell controls, browser UI, remote API
access, background workers, or autonomous triggers.

### 8. No Storage Expansion

The existing relation ledger and relation-created event are sufficient.

This ADR does not add migrations, tables, indexes, projections, object writes,
artifact writes, or relation-specific persistence.

## Consequences

Positive consequences:

- branespace can now record explicit model-to-capability request causality;
- repeated trusted local recording of the same pair is stable and non-
  duplicating;
- event validation prevents chronology from silently becoming causality;
- the operation dogfoods the generic relation ledger without kernel changes;
- provider tool-call behavior remains out of core semantics.

Negative consequences:

- runtime code now knows the ADR-108 relation name;
- the operation still requires a trusted local caller to decide causality;
- there is no correction, confidence, evidence, or supersession model yet;
- a real coordinator still needs a future boundary.

## Non-Goals

This ADR does not accept:

- turn-step coordinator behavior;
- automatic capability invocation;
- model-output parsing;
- provider tool-call APIs;
- tool-call or tool-result content blocks;
- tool argument schemas;
- raw model output persistence;
- raw capability response persistence;
- context assembly runtime;
- prompt injection behavior;
- jobs, runs, moves, retries, or streaming;
- HTTP routes;
- Web Shell behavior;
- migrations, tables, projections, or indexes.

## Verification

The implementation is covered by:

- service tests for relation creation, idempotence, missing events, wrong model
  event type, malformed payloads, and stale source contracts;
- CLI tests for metadata-only output and idempotence;
- architecture guards that keep the behavior scoped to conversation runtime and
  out of HTTP, Web Shell, model provider runtime, capability invocation runtime,
  plugin runtime, and SQLite migrations.
