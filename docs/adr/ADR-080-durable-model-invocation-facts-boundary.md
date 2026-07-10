# ADR-080: Durable Model Invocation Facts Boundary

Date: 2026-07-04

## Status

Accepted

Extended by ADR-116: a model invocation admitted as the bound child of
`agent.run.single_move.model_only.v1` uses strict agent-child facts. Exact
model-started, model-terminal, and capability-trace identities are mandatory
for agent completion; missing, duplicate, malformed, contradictory, or
commit-uncertain child facts prevent success. Ordinary `model.infer` behavior
retains ADR-080 semantics.

## Context

ADR-071 accepted `model.infer` as a provider-agnostic, policy-gated model
inference capability. ADR-072 kept active provider descriptors small by
moving capability-specific metadata toward provider metadata facets. ADR-073
accepted a text-first `model.infer.request.v1` and
`model.infer.response.v1` contract. ADR-074 through ADR-078 added local
connection, vault, onboarding, and operation-scoped runtime secret-resolution
boundaries. ADR-079 added exact provider/model scoped authority.

The project can now prove, without network calls, that:

- model inference requests and responses are typed;
- selected providers can be routed through the capability substrate;
- provider handlers can receive operation-scoped host context;
- configured connection secrets can be resolved ephemerally;
- `model.infer` providers that declare scoped authority require an exact
  provider/model/data-egress grant;
- generic capability invocation traces remain secret-free.

The project still has no official OpenAI, Anthropic, Gemini, Ollama, or other
real provider SDK behavior. That absence remains correct.

The next unsafe shortcut would be:

```text
approved model.infer invocation
-> external provider SDK call
-> terminal generic trace only
```

That shape would record that a capability invocation finished, but it would
not create a model-specific durable fact that an external model side effect was
intended before the side effect occurred.

## Problem Statement

Real model inference is different from a local deterministic proof. It may:

- send user data outside the local node;
- spend money;
- use a selected user-owned connection;
- depend on a provider/model scoped authority grant;
- return provider-specific usage and provenance summaries;
- fail after the external side effect already happened.

The generic capability trace is intentionally generic and metadata-only. It
records selected provider and invocation state, but it does not know model
semantics, authority scope digests, data-egress classification, selected model
ids, or provider/model schema identities.

The system needs a durable model-specific lifecycle fact before the first real
provider SDK call. It must not become a hidden chat transcript, prompt store,
artifact store, replay log, model catalog, streaming subsystem, or cost ledger.

## Options Considered

### Option A: Event-Only Metadata-Only Model Invocation Lifecycle

Append a model-specific `started` event before provider execution and one
terminal model event afterward. Store only non-secret metadata. Do not add a
projection table or read API yet.

This is the chosen option. It is the smallest durable fact boundary that makes
real provider side effects auditable before they happen.

### Option B: Projection-Backed Model Invocation Ledger

Add the same events plus a SQLite projection table and query/read surface.

This is rejected for this ADR. It will become useful, but it pulls in
projection repair, inspection API, pagination, HTTP/CLI, and stale terminal
state questions before the first provider call proves the event shape.

### Option C: Full Durable Streaming Model Runtime

Add started, streamed, completed, failed, cancellation, retry, and recovery
semantics with chunk persistence.

This is rejected as too broad. Streaming and cancellation matter, but they
should follow after the first real provider path proves the basic durable
side-effect facts.

### Option D: Terminal Trace Only

Rely on the existing `kernel.capability.invocation.traced` event after the
provider returns.

This is rejected. If the process crashes during or after the provider call,
the local ledger may have no model-specific fact that the external side effect
was attempted.

## Decision

Use Option A.

branespace adopts this boundary:

> A real `model.infer` provider invocation must append a metadata-only
> `kernel.model.invocation.started` event after model request validation and
> scoped authority admission, but before provider execution. It must append one
> metadata-only terminal model invocation event after provider execution or
> response-contract validation.

This ADR does not add official provider SDK calls, streaming, retries,
cancellation, model invocation projections, model catalogs, Web Shell
behavior, conversation behavior, artifact behavior, or model output
persistence.

## Event Contract

Accepted event source:

```text
kernel.model.invocation
```

Accepted event types:

```text
kernel.model.invocation.started
kernel.model.invocation.completed
kernel.model.invocation.failed
kernel.model.invocation.response_invalid
```

The model invocation id is the capability invocation id from the request
envelope. ADR-080 does not introduce a second model-invocation identifier.

### Started Payload

The `started` event payload is a closed metadata object with fields
conceptually shaped as:

```text
schema_version
invocation_id
command_name
command_origin
caller_plugin_id
capability_name
selected_provider_id
selected_provider_plugin_id
selected_model_id
request_schema_id
response_schema_id
provider_class
data_egress_class
connection_type_id
authority_scope_schema_id
authority_scope_digest
payload_persisted: false
response_data_persisted: false
```

### Terminal Payload

Terminal event payloads repeat enough identity to be self-describing and add
terminal metadata:

```text
schema_version
invocation_id
caller_plugin_id
capability_name
selected_provider_id
selected_provider_plugin_id
selected_model_id
request_schema_id
response_schema_id
provider_class
data_egress_class
connection_type_id
authority_scope_schema_id
authority_scope_digest
terminal_state
terminal_reason
provider_error_type
provider_error_reason
response_error
usage_summary
provider_trace_summary
payload_persisted: false
response_data_persisted: false
```

The accepted terminal states are:

```text
completed
failed
response_invalid
```

`usage_summary` and `provider_trace_summary` are closed, non-secret JSON
objects. In the first implementation they should remain empty or very small.
Provider-specific usage normalization is not accepted by this ADR.

## Boundary Rules

### 1. Metadata-Only Facts

Model invocation events must not persist:

- prompt text or input blocks;
- model output text or output blocks;
- raw provider request or response bodies;
- provider SDK objects;
- request or response headers;
- secret refs;
- secret values;
- local credential paths;
- personal contact or payment identifiers;
- file paths or object payloads.

`payload_persisted` and `response_data_persisted` must remain `false` in this
ADR.

### 2. Started Is Appended Only For Approved Model Calls

A `started` event is appended only after:

- command admission succeeds;
- model request payload validates as `model.infer.request.v1`;
- capability routing selects a provider handler;
- scoped model authority admission succeeds when the provider declares it;
- a capability invocation id is available.

Denied, unrouted, invalid-payload, command-denied, and handler-missing attempts
remain generic capability trace concerns. They do not create model invocation
started events.

### 3. No Started Event, No Provider Call

If the `started` event cannot be appended, the provider must not be invoked.
The operation should return a sanitized failure such as
`model_invocation_record_failed`.

The system must not perform an external model side effect when it cannot first
record durable local intent.

### 4. Terminal Events Follow Provider Execution

If provider execution raises a sanitized provider failure after `started`, the
system appends `kernel.model.invocation.failed`.

If provider execution returns JSON that passes the generic capability response
layer but fails the `model.infer.response.v1` contract, the system appends
`kernel.model.invocation.response_invalid`.

If provider execution succeeds and the response conforms to
`model.infer.response.v1`, the system appends
`kernel.model.invocation.completed`.

### 5. Response Invalid Means Contract Invalid

`model.infer.response.v1` is the branespace model response contract, not a
claim that provider output is arbitrary JSON. A provider-specific JSON object
such as raw OpenAI, Anthropic, or Gemini response data may be valid JSON while
still being invalid as a branespace model response.

The response-invalid terminal event means:

```text
valid generic provider response shape
-> invalid model.infer.response.v1 contract shape
```

It does not persist the invalid response body.

### 6. Crash Leaves An Incomplete Fact

If the process crashes after `started` and before a terminal model event, the
ledger legitimately shows an incomplete model invocation.

ADR-080 does not add timeout, reconciliation, retry, cancellation, or recovery
behavior. A future projection may display this as
`started_without_terminal_event`.

### 7. Terminal Append Failure Is Residual Audit Risk

If terminal event append fails after the provider side effect, the provider
result may still return to the caller and the generic trace remains
best-effort. The missing terminal model event is residual local audit risk.

ADR-080 does not hide this with fake terminal state, background retries, or
reconciliation workers.

### 8. Generic Capability Trace Remains Separate

`kernel.capability.invocation.traced` remains the generic capability audit.
Model invocation lifecycle events are model-specific side-effect facts.

The two event families should share `invocation_id` where available. The
generic trace remains secret-free and still reports `payload_persisted: false`
and `response_data_persisted: false`.

## Implementation Boundary

The next implementation should:

- add pure kernel/domain validators for model invocation lifecycle event
  payloads;
- append `started` and terminal model events inside the model inference
  app-service path;
- prove behavior with deterministic non-network provider fixtures only;
- keep generic capability traces unchanged;
- add architecture guards preventing provider SDK imports, HTTP/Web Shell
  model invocation routes, model invocation projection tables, and prompt or
  output persistence.

The next implementation should not add:

- OpenAI, Anthropic, Gemini, Ollama, or other provider SDK calls;
- streaming chunks;
- retry, cancel, timeout, or recovery behavior;
- model invocation query API;
- model invocation SQLite projection table;
- conversation, message, memory, or artifact persistence;
- cost ledger or token accounting semantics beyond a small non-secret usage
  summary field.

## Consequences

Positive:

- the first real provider SDK call will have a durable local intent fact
  before the side effect occurs;
- model provider side effects become auditable without storing prompt/output
  content;
- generic capability traces stay generic;
- conversation, artifact, and memory systems remain future owners of durable
  content;
- the design preserves a small path into future streaming and recovery
  boundaries.

Costs:

- provider implementation waits one more slice;
- the first implementation must handle terminal append failure honestly;
- incomplete started events are possible after process crashes;
- immediate read-side inspection remains limited until a later projection is
  accepted.

## Non-Goals

ADR-080 does not add:

- provider SDK dependencies;
- network model inference behavior;
- model catalog or model defaults;
- provider/model picker UI;
- streaming;
- cancellation;
- retries;
- background workers;
- model invocation projection tables;
- HTTP routes;
- Web Shell behavior;
- conversation/message branes;
- artifact creation;
- memory extraction;
- prompt or output persistence;
- usage or cost ledgers.

## Companion Spec

Companion design:

```text
docs/superpowers/specs/2026-07-04-durable-model-invocation-facts-boundary-design.md
```
