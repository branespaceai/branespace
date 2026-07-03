# Durable Model Invocation Facts Boundary Design

Date: 2026-07-04

## Status

Accepted. Companion to ADR-080.

## Target ADR

ADR-080: Durable Model Invocation Facts Boundary

## Goal

Define the smallest durable model-specific fact boundary required before
branespace adds official OpenAI, Anthropic, Gemini, Ollama, or other real
provider runtime calls.

The design answers one question:

```text
What must the local ledger record before and after a real model provider side effect?
```

The answer is:

```text
approved model.infer invocation
-> metadata-only model invocation started event
-> provider execution
-> metadata-only model invocation terminal event
-> generic capability trace remains unchanged
```

## Current State

The repository currently has:

- `model.infer` accepted as a provider-agnostic capability;
- `model.infer.request.v1` and `model.infer.response.v1` validators;
- deterministic non-network model inference proof behavior;
- operation-scoped runtime provider context and secret resolution;
- durable local connection lifecycle and vault backends;
- exact scoped authority grants for provider/model/data-egress admission;
- generic secret-free capability invocation traces.

The repository does not have:

- official provider SDK calls;
- network model inference behavior;
- durable model invocation lifecycle events;
- model invocation projections or query surfaces;
- streaming chunks;
- retries, cancellation, recovery, or reconciliation;
- model catalogs, model defaults, or model picker UI;
- conversation, message, artifact, memory, or agentic engine behavior.

## Problem

A real model provider call may spend money, send user data outside the local
node, and use user-configured credentials. If branespace performs that side
effect before writing any model-specific durable fact, a crash can leave the
local ledger with no record that the call was attempted.

The generic capability trace is useful, but it is intentionally generic. It
does not own model-specific facts such as:

- selected model id;
- `model.infer` request and response schema ids;
- provider class;
- data-egress class;
- connection type provenance;
- model authority scope schema and digest;
- model response contract validity.

At the same time, model invocation facts must not become durable prompt or
output storage. Conversations, messages, artifacts, and future memories should
own durable content under their own accepted contracts.

## Recommended Design

Add a model-specific event-only lifecycle around approved `model.infer`
provider execution.

Event source:

```text
kernel.model.invocation
```

Event types:

```text
kernel.model.invocation.started
kernel.model.invocation.completed
kernel.model.invocation.failed
kernel.model.invocation.response_invalid
```

No SQLite projection, HTTP route, Web Shell surface, CLI query command, or
streaming subsystem is introduced by this design.

## Alternatives Considered

### Option A: Event-Only Metadata-Only Lifecycle

Append a `started` event before provider execution and one terminal event
after provider execution or response-contract validation.

This is the recommended option. It records durable intent before the external
side effect while keeping the implementation small and content-free.

### Option B: Projection-Backed Model Invocation Ledger

Add lifecycle events and a derived model invocation table.

This is rejected for the first slice. Projection repair, stale started states,
query APIs, pagination, and read surfaces should follow after the event shape
is proven.

### Option C: Full Durable Streaming Runtime

Add started, streamed, completed, failed, cancellation, retry, timeout, and
reconciliation behavior.

This is rejected. Streaming and cancellation need their own boundary after the
first real provider path proves basic lifecycle facts.

### Option D: Generic Trace Only

Use only `kernel.capability.invocation.traced`.

This is rejected. A terminal generic trace does not provide a model-specific
started fact before the external side effect.

## Event Identity

The model invocation id is the capability invocation id already carried by the
request envelope. ADR-080 does not introduce another id.

This keeps these facts joinable:

```text
kernel.model.invocation.started
kernel.model.invocation.completed | failed | response_invalid
kernel.capability.invocation.traced
```

## Started Event Payload

The started payload is a closed non-secret JSON object:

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
payload_persisted
response_data_persisted
```

Rules:

- `schema_version` is `1`.
- `capability_name` is `model.infer`.
- `request_schema_id` is `model.infer.request.v1`.
- `response_schema_id` is `model.infer.response.v1`.
- `payload_persisted` is `false`.
- `response_data_persisted` is `false`.
- `authority_scope_schema_id` and `authority_scope_digest` are required for
  providers that declare scoped model authority.

The started event is appended only after command admission, typed request
validation, route selection, handler availability, and scoped authority
admission.

## Terminal Event Payload

Terminal payloads repeat durable identity and add terminal state:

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
payload_persisted
response_data_persisted
```

Accepted `terminal_state` values:

```text
completed
failed
response_invalid
```

`usage_summary` and `provider_trace_summary` are closed, non-secret JSON
objects. The first implementation should keep them empty or very small.
Provider-specific token accounting, pricing, billing, and usage normalization
are not accepted by ADR-080.

## Response Contract Failure

`model.infer.response.v1` is the branespace model response contract.

It is different from generic JSON validity. A raw provider response from
OpenAI, Anthropic, Gemini, or another SDK may be valid JSON and still be
invalid as `model.infer.response.v1`.

`kernel.model.invocation.response_invalid` means:

```text
provider returned generic JSON-compatible data
-> data did not conform to model.infer.response.v1
```

The invalid response body is not persisted.

## Content Persistence Policy

Model invocation events must never contain:

- prompt text;
- input content blocks;
- output text;
- output content blocks;
- raw provider request bodies;
- raw provider response bodies;
- headers;
- provider SDK objects;
- secret refs;
- secret values;
- credential paths;
- file paths;
- object payloads;
- personal contact or payment identifiers.

This keeps model invocation facts as audit metadata. Durable content remains a
future responsibility of conversation, artifact, memory, or object contracts.

## Error And Crash Semantics

If appending `started` fails, the provider is not called. The invocation should
fail with a sanitized reason such as:

```text
model_invocation_record_failed
```

If provider execution raises after `started`, append:

```text
kernel.model.invocation.failed
```

If provider execution returns data that fails `model.infer.response.v1`,
append:

```text
kernel.model.invocation.response_invalid
```

If provider execution succeeds and response validation passes, append:

```text
kernel.model.invocation.completed
```

If the process crashes after `started` but before a terminal event, the ledger
legitimately contains an incomplete model invocation. ADR-080 does not add
timeout, recovery, cancellation, retry, or reconciliation behavior. A future
projection may display this as:

```text
started_without_terminal_event
```

If terminal event append fails after provider side effect, the provider result
may still return to the caller and the generic capability trace remains
best-effort. This is residual audit risk. ADR-080 does not add fake terminal
states or background retry workers.

## Relationship To Generic Capability Traces

`kernel.capability.invocation.traced` remains the generic capability audit.
It should not absorb model-specific fields.

Model invocation events and generic traces should share `invocation_id` where
available.

The generic trace remains:

```text
payload_persisted: false
response_data_persisted: false
```

ADR-080 does not change the trace schema or trace read surfaces.

## Implementation Scope

The implementation after ADR-080 should:

- add a pure model invocation event payload domain module;
- append started and terminal events from the app-service model inference path;
- prove success, provider failure, response-contract failure, started append
  failure, and terminal append failure using deterministic non-network
  provider fixtures;
- keep generic traces unchanged;
- add architecture guards for no provider SDKs, no model invocation projection
  table, no HTTP/Web Shell surfaces, and no prompt/output persistence.

The implementation should not add:

- official provider SDK calls;
- provider SDK dependencies;
- network access;
- model catalogs;
- provider defaults;
- streaming chunks;
- cancellation;
- retry;
- timeout;
- background workers;
- model invocation query APIs;
- HTTP routes;
- Web Shell UI;
- conversation/message persistence;
- artifact behavior;
- memory extraction;
- cost ledgers.

## Testing Strategy

Required tests:

- domain validation for started and terminal payloads;
- rejection of unsupported fields and invalid terminal states;
- rejection of raw-secret-like payload values through existing event guards;
- successful deterministic model invocation records started then completed;
- provider exception records started then failed;
- `model.infer.response.v1` contract failure records started then
  response_invalid;
- started append failure prevents provider handler invocation;
- terminal append failure does not persist fake terminal facts;
- generic capability traces still report no payload or response data
  persistence;
- architecture guards prevent provider SDK imports, model invocation tables,
  HTTP/Web Shell routes, and prompt/output persistence.

## Non-Goals

This design does not add:

- provider runtime implementations for OpenAI, Anthropic, Gemini, Ollama, or
  any external service;
- model output persistence;
- prompt persistence;
- durable replay;
- streaming;
- retry or cancellation;
- read-side model invocation projections;
- cost accounting;
- model picker UX;
- conversation, message, memory, artifact, or agentic engine behavior.

## Recommendation

Proceed with ADR-080 as the final durable fact boundary before the first
trusted provider runtime slice.

After ADR-080 is accepted and implemented with deterministic providers, the
next design should be the first trusted provider implementation plan, likely a
single OpenAI provider slice before sibling Anthropic and Gemini slices.
