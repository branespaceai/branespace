# ADR-073: Model Inference Invocation Contract Boundary

Date: 2026-07-01

## Status

Accepted

Reaffirmed by ADR-115: `model.infer` remains a primitive model
transformation. Planning, tools, memory, Jobs, Runs, Moves, retries, and agent
loops belong to a distinct agent-runtime capability.

Amended by ADR-117: `ai.branespace.core.models` is the inert declared steward
of the exact `model.infer.v1` capability package, not a source provider. The
durable v1 generation object contains only optional positive-integer
`max_output_tokens`; the conceptual `temperature` placeholder below was never
implemented and is removed. Contract strings are Unicode scalar sequences;
the prior Python helper's accidental acceptance of lone surrogate code points
was malformed transport behavior and is explicitly rejected.

## Context

ADR-071 accepted `model.infer` as the first serious model inference capability
boundary. ADR-072 accepted provider metadata facets so providers can describe
capability-specific metadata without expanding `ActiveCapabilityProviderDescriptor`.
At ADR-073 acceptance, the repository had a source-only `core.models` manifest
conceptually declaring:

```text
capability: model.infer
risk_class: high
facet schema: model.infer.provider_metadata.v1
```

The project still has no model invocation contract, no provider runtime
behavior, no provider SDK calls, no provider credentials, no provider/model
scoped grants, and no conversation or agent behavior.

The next pressure point is the invocation shape. A real model provider should
not receive arbitrary JSON whose meaning is known only to a caller and one
provider plugin. At the same time, the project must not prematurely implement
chat, multimodal file ingestion, streaming, tool use, memory retrieval,
artifacts, or an agentic engine.

Modern model inference is also only a primitive. The larger product direction
includes first-class agentic engines and harnesses that orchestrate model
calls, tools, jobs, runs, moves, permissions, artifacts, and memory. Those
agentic engines must be plugins over the substrate. They must not be hidden
inside the basic `model.infer` provider contract.

The existing generic capability invocation substrate already provides:

- route selection by capability and optional provider id;
- permission admission through the active capability registry and grants;
- process-local provider handlers;
- JSON-object request envelopes;
- JSON-object response envelopes;
- trace events that record routing/admission/invocation state without raw
  payload or response persistence.

That substrate is valuable, but it is intentionally generic. `model.infer`
needs a typed contract layered over it.

## Problem Statement

The project must decide what a `model.infer` invocation means before adding a
deterministic local provider or any official OpenAI, Anthropic, Gemini, Ollama,
or local model provider.

The wrong shortcut is:

```text
caller plugin -> provider-specific JSON -> provider SDK -> provider-specific JSON
```

That would hide request semantics, multimodal evolution, provider provenance,
usage accounting, and error shape inside provider adapter code.

The desired shape is:

```text
caller plugin
-> typed model.infer payload
-> generic capability routing and permission gate
-> selected provider plugin
-> typed model.infer response data
-> generic invocation trace
-> future durable model invocation events/streams when accepted
```

The contract must be small enough to implement next, but broad enough not to
force a rewrite as soon as image/audio/file/artifact inputs arrive.

## Options Considered

### Option A: Text-Only Prompt Contract

Define the first request as a single prompt string and the first response as a
single output string.

This is rejected. It is simple, but it bakes a chat-completion shaped
assumption into the contract. The project already knows it must support
multimodal and artifact-oriented inputs later.

### Option B: Text-First Content Blocks

Define a typed request and response envelope with content blocks. The first
accepted block type is `text`. Future multimodal block types are reserved but
invalid until separately accepted.

This is the chosen option. It keeps the first implementation text-only while
making the contract vocabulary compatible with future multimodal inputs and
outputs.

### Option C: Generic JSON Payload Per Provider

Let each provider plugin decide the payload and response shape.

This is rejected. It would reuse the generic invocation path directly, but it
would make `model.infer` a name without contract semantics and create hidden
coupling between callers and concrete providers.

### Option D: Full Multimodal Contract Now

Accept text, image, audio, video, file, artifact, object, URL, and tool-call
blocks now.

This is rejected. The project has not yet accepted artifact creation behavior,
object upload/import behavior, file handling, tool use, or streaming model
output. Naming future block types is acceptable; accepting behavior is not.

## Decision

Use Option B.

`model.infer` adopts a typed, provider-agnostic invocation contract layered
over the existing generic capability invocation substrate.

The first accepted request and response schema version is:

```text
model.infer.request.v1
model.infer.response.v1
```

Both are JSON objects. Both use content blocks. The only accepted content
block type in the first implementation is:

```text
text
```

Future content block types such as image, audio, video, file, artifact,
object, URL, and tool-call are reserved vocabulary only. They remain invalid
until separate ADRs accept their semantics, security rules, and source data.

## Contract Shape

The first request is conceptually:

```text
schema_version: 1
input:
  - type: text
    text: non-empty string
generation:
  max_output_tokens?: positive integer
model:
  requested_model_id?: non-empty unpadded Unicode-scalar string
metadata: object
```

The first response is conceptually:

```text
schema_version: 1
output:
  - type: text
    text: Unicode-scalar string
stop_reason?: string
usage?: object
provider_trace?: object
```

The exact implementation may use Python value objects, validators, or schema
helpers, but the durable contract is the JSON shape above. All string values
in the accepted v1 request and response contain Unicode scalar values only;
U+D800 through U+DFFF are invalid.

## Boundary Rules

### 1. `model.infer` Is A Primitive, Not An Agentic Engine

`model.infer` transforms supplied model input into model output under policy.

It does not own:

- planning;
- tool selection;
- browser control;
- memory retrieval;
- artifact creation;
- conversation state;
- autonomous runs;
- agentic harness behavior;
- long-running job orchestration.

Agentic engines are future plugins that may request `model.infer`, create
jobs/runs/moves, use capabilities, and emit durable facts. They must not be
implemented inside the model provider contract.

### 2. The Contract Is Text-First, Not Text-Only Forever

The first accepted behavior is text input to text output. The contract uses
content blocks so future multimodal behavior can extend the request and
response vocabulary without replacing the whole contract.

The first implementation must reject all non-text block types.

### 3. Generic Capability Invocation Remains The Transport Substrate

`model.infer` should initially ride through the existing generic capability
invocation path:

```text
route -> permission -> provider handler -> response envelope -> trace
```

ADR-073 does not add a new invocation transport, HTTP endpoint, stream
transport, queue, worker, or event ledger.

### 4. Typed Validation Belongs Above Generic JSON

The generic capability envelope proves only that payload and response data are
JSON objects. `model.infer` must add typed validation for request and response
semantics before a provider handler treats data as a model request.

Provider plugins must not accept private provider-specific request shapes as
the public `model.infer` contract.

### 5. The First Provider Should Be Deterministic And Local

The first executable slice after this ADR should use a deterministic local
test provider. It should prove:

- source and runtime plugin loading;
- handler shape;
- request validation;
- response validation;
- routing;
- permission admission;
- trace recording.

It should not use network access, provider SDKs, secrets, model lists, cost
classification, or real model output.

### 6. Official Provider Calls Need More Boundaries

Official OpenAI, Anthropic, Gemini, Ollama, and local model providers require
later accepted boundaries for:

- provider settings and secret references;
- local secret storage and runtime secret access;
- provider/model/data-egress scoped grants;
- provider metadata facet values;
- provider/model selection defaults;
- error normalization;
- usage and cost metadata;
- streaming and cancellation.

ADR-073 does not authorize official provider SDK calls.

### 7. Current Traces Are Sufficient Only For The First Slice

The existing capability invocation trace records selected provider metadata,
invocation state, and failure/success reasons. It deliberately does not persist
raw payloads or response data.

That is enough for a deterministic local provider smoke path. It is not enough
for durable streaming model calls, replay, long-running jobs, or full model
audit.

Durable model invocation events and streams require a later ADR.

### 8. Provider Trace Data Is Non-Secret

`provider_trace` may contain non-secret provenance such as provider label,
adapter version, request schema identity, response schema identity, and safe
provider request id summaries when accepted later.

It must not contain:

- API keys;
- bearer tokens;
- OAuth tokens;
- raw headers;
- credential paths;
- full provider request/response dumps;
- private provider SDK objects;
- personal contact/payment identifiers.

### 9. Conversation Is A Consumer, Not The Owner

Conversation and message branes will later consume `model.infer`. They do not
define this contract.

The infinite conversation and interaction-stage requirements should pressure
the contract, but they must not cause conversation UI assumptions to enter the
provider boundary.

## Non-Goals

ADR-073 does not add:

- Python code;
- tests;
- plugin runtime behavior;
- provider SDK dependencies;
- OpenAI, Anthropic, Gemini, Ollama, or local model calls;
- provider settings;
- settings mutation;
- secret storage;
- secret references;
- provider/model scoped grants;
- provider metadata facet values;
- routing defaults;
- HTTP routes;
- Web Shell behavior;
- chat UI;
- conversation branes;
- message branes;
- agentic engine behavior;
- tool/function calling;
- memory retrieval;
- artifact creation;
- object upload/import;
- embeddings;
- semantic search;
- streaming;
- cancellation;
- background workers;
- marketplace behavior.

## Consequences

The project gets a narrow next implementation path:

```text
typed model.infer validators
-> deterministic local provider plugin
-> generic capability invocation path
-> trace verification
```

The main cost is one more contract layer before real provider SDKs. The
benefit is that real provider implementations will not define the public model
inference shape by accident.

The next implementation plan should avoid network calls and should prove the
contract with a deterministic local provider before any external model work.
