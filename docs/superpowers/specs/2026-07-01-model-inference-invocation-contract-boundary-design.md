# Model Inference Invocation Contract Boundary Design

Date: 2026-07-01

## Status

Draft for review. Companion to proposed ADR-073.

## Target ADR

ADR-073: Model Inference Invocation Contract Boundary

## Goal

Define the smallest model inference invocation contract before implementing
any provider runtime behavior.

The design answers this question:

```text
What does a `model.infer` invocation mean?
```

The answer is:

```text
model.infer = typed content-block request/response contract
transport   = existing generic capability invocation substrate
first block = text only
first proof = deterministic local provider
not owner   = conversation, artifacts, memory, tools, or agentic engine
```

## Current State

The current repository has:

- source-only `core.models` plugin data;
- `model.infer` declared as a high-risk capability;
- `model.infer.provider_metadata.v1` declared as an inert source facet schema;
- minimal active provider descriptors;
- generic capability routing and permission admission;
- generic JSON-object invocation request and response envelopes;
- process-local provider handlers;
- capability invocation trace events;
- no provider runtime behavior for models.

The current repository does not have:

- model request or response validators;
- deterministic local model provider;
- model provider settings;
- secret references;
- secret storage;
- provider/model scoped grants;
- provider metadata facet values;
- model invocation ledger;
- model output streams;
- conversation/message contracts;
- agentic engine plugin behavior.

## Design Summary

Use a typed model inference contract inside the existing generic capability
invocation payload and response data.

Generic envelope:

```text
CapabilityInvocationRequestEnvelope.payload
CapabilityInvocationResponseEnvelope.data
```

Model-specific contract:

```text
model.infer.request.v1
model.infer.response.v1
```

This keeps routing, permission, handler validation, and trace behavior shared
with the rest of the capability system while preventing model providers from
inventing private payload shapes.

## Request Contract

The first accepted request is a JSON object with these conceptual fields:

```text
schema_version
input
generation
model
metadata
```

### `schema_version`

Required integer:

```text
1
```

### `input`

Required non-empty list of content blocks.

First accepted block type:

```text
{
  "type": "text",
  "text": "..."
}
```

Validation rules:

- `input` must be a non-empty list;
- every block must be a JSON object;
- every block must have `type`;
- only `type: "text"` is valid in the first implementation;
- `text` must be a non-empty string;
- unknown fields inside text blocks are rejected.

Reserved future block types:

```text
image
audio
video
file
artifact
object
url
tool_result
```

These names are reserved vocabulary only. They must be rejected until separate
ADRs define their semantics, security rules, source data, and persistence.

### `generation`

Optional object.

The first implementation may accept only:

```text
max_output_tokens
temperature
```

Recommended validation:

- unknown fields rejected;
- `max_output_tokens`, if present, is a positive integer;
- `temperature`, if present, is a number in a small accepted range chosen by
  the implementation plan.

The implementation plan may also choose to omit `temperature` from the first
slice if that keeps the deterministic provider simpler.

### `model`

Optional object.

The first implementation may keep this empty or accept:

```text
requested_model_id
```

`requested_model_id` is a caller preference, not authority. Provider selection
still comes from capability routing and permission policy. A deterministic
local provider may ignore it while preserving it in validation.

Provider/model scoped grants and model role defaults are deferred.

### `metadata`

Optional object.

It is non-authoritative and non-secret. It may be useful for caller-side
correlation in tests, but it must not affect provider selection, grants, or
secret access in the first slice.

Unknown metadata keys may be allowed only if the implementation treats the
object as opaque non-secret caller metadata. If the implementation cannot
guard this well, it should require an empty object for the first slice.

## Response Contract

The first accepted response is a JSON object with these conceptual fields:

```text
schema_version
output
stop_reason
usage
provider_trace
```

### `schema_version`

Required integer:

```text
1
```

### `output`

Required list of content blocks.

First accepted block type:

```text
{
  "type": "text",
  "text": "..."
}
```

Validation rules:

- `output` must be a list;
- each block must be a JSON object;
- only `type: "text"` is valid in the first implementation;
- `text` must be a string;
- unknown fields inside text blocks are rejected.

The output list may be empty only if the implementation explicitly represents
no-output stop/failure states elsewhere. The recommended first slice requires
at least one text output block for successful deterministic provider calls.

### `stop_reason`

Optional string.

Suggested first values:

```text
complete
max_output_tokens
provider_stopped
```

The implementation plan may restrict this further for the deterministic
provider.

### `usage`

Optional object.

For a deterministic local provider this can be omitted or contain simple
non-authoritative counts. Real provider usage accounting is deferred.

### `provider_trace`

Optional object containing non-secret provenance.

Allowed first deterministic-provider fields may include:

```text
provider_id
provider_plugin_id
request_schema
response_schema
```

Forbidden:

- API keys;
- tokens;
- raw headers;
- credential paths;
- raw provider request/response dumps;
- provider SDK objects;
- personal contact/payment identifiers.

## Data Flow

The first implementation should follow the existing path:

```text
caller
-> prepare generic capability invocation envelope
-> validate model.infer request payload
-> route and permission gate
-> selected provider handler
-> provider validates request envelope capability == model.infer
-> deterministic local response data
-> validate model.infer response data
-> generic response envelope
-> generic trace event
```

The precise ordering of request validation relative to generic preflight may
be chosen in the implementation plan. The key rule is that invalid model
payloads must fail before a provider treats them as a valid model request.

## Deterministic Local Provider

The next implementation should use a deterministic local provider, not a real
LLM provider.

The provider may return a predictable text output derived from the input text,
for example an echo-like response. The exact output string is not important;
the important behavior is that it proves:

- runtime provider registration;
- handler invocation;
- typed request validation;
- typed response validation;
- permission gating for high-risk `model.infer`;
- generic trace recording;
- no network dependency;
- no secrets;
- no provider SDK.

The deterministic provider can live in tests first. A source plugin fixture or
first-party dogfood plugin shape should be decided in the implementation plan.

## Agentic Engine Boundary

Agentic engines are a larger plugin family above `model.infer`.

An agentic engine may later:

- construct model requests;
- choose model roles;
- request tool capabilities;
- create jobs, runs, and moves;
- read memory projections;
- create artifacts;
- recover from failed moves;
- coordinate multiple model calls.

None of that belongs in the `model.infer` primitive.

This separation is important because branespace should support multiple
agentic engines and harness styles as plugins. A model provider must not
become the hidden agent runtime.

## Permission Boundary

The first implementation may use existing capability/risk grants:

```text
caller_plugin_id + capability_name + risk_class
```

That is acceptable only for deterministic local provider proof.

Before official provider calls, the project needs a separate permission ADR
for provider/model/data-egress scope. A grant for one high-risk model provider
must not silently authorize every future high-risk model provider.

## Durability Boundary

The first implementation may rely on existing generic capability invocation
trace events.

These traces record:

- invocation id;
- command;
- caller;
- capability;
- requested provider;
- selected provider;
- selected risk class;
- invocation state;
- failure/success reason;
- whether raw payload/response data was persisted.

The first implementation should not persist raw model input/output. Durable
model invocation records, output streams, cancellation, retry, and replay are
deferred.

## Package Boundary Expectations

Likely future implementation shape:

- kernel domain may own model inference request/response value objects and
  validators;
- app/services may compose validation with generic capability invocation;
- plugin runtime may continue to expose generic provider handlers;
- data_layer remains unchanged for the deterministic first slice;
- surfaces/http remains unchanged;
- `plugins/` remains a source catalog;
- no provider SDK dependency enters the base package.

The implementation plan must revisit this before code changes.

## Explicit Non-Goals

This design does not add:

- implementation code;
- tests;
- runtime provider plugin;
- provider SDK calls;
- network access;
- provider settings;
- settings mutation;
- secret references;
- secret storage;
- provider/model scoped grants;
- provider metadata facet values;
- routing defaults;
- durable model invocation ledger;
- streaming;
- cancellation;
- background workers;
- HTTP mutation endpoints;
- Web Shell behavior;
- conversation branes;
- message branes;
- model picker UI;
- file upload;
- artifact creation;
- memory retrieval;
- embeddings;
- semantic search;
- tool/function calling;
- agentic engine behavior.

## Options

### Option A: Text-Only Prompt

Rejected. Too narrow and likely to force a rewrite.

### Option B: Text-First Content Blocks

Accepted for the design. Text is the only first behavior, but the vocabulary
can grow through later ADRs.

### Option C: Provider-Specific JSON

Rejected. It weakens the public contract and creates hidden coupling.

### Option D: Full Multimodal Now

Rejected. Too much unaccepted behavior.

## Review Checklist

Before implementation planning, confirm:

1. `model.infer.request.v1` and `model.infer.response.v1` are the right
   schema identities for the first slice.
2. The first implementation should accept only text blocks.
3. The first provider should be deterministic and local.
4. Existing generic invocation traces are enough for the first proof.
5. Official provider calls remain blocked on secrets and scoped permissions.
6. Agentic engine behavior remains a future plugin layer above `model.infer`.

## Verification Expectations

This docs-only step should verify:

```text
git status --short --branch
git diff --check
```

If committed, also verify:

```text
git log --oneline -5
```

No Python tests, provider SDKs, network calls, HTTP server, or frontend checks
are required because this design must not change runtime behavior.

## Proposed Next Step

After ADR-073 and this companion spec are reviewed, write an implementation
plan for the deterministic local `model.infer` proof slice.

That plan should be TDD-first and should decide exact file ownership before
adding validators or test provider fixtures.
