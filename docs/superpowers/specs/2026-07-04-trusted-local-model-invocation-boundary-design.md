# Trusted Local Model Invocation Boundary Design

Date: 2026-07-04

## Status

Accepted. Companion to ADR-082.

## Target ADR

ADR-082: Trusted Local Model Invocation Boundary

## Goal

Define the smallest serious local model invocation surface for branespace.

The design answers one question:

```text
How should a trusted local caller invoke model.infer without using raw generic
capability JSON and without inventing a hidden assistant or host caller?
```

The answer is:

```text
real caller plugin id
-> trusted local model-inference command
-> model.infer.request.v1 built from text
-> existing invoke_model_inference_with_trace path
-> existing scoped authority
-> existing connection and vault context
-> existing durable metadata-only model invocation events
-> existing provider runtime
-> validated model.infer.response.v1 output
```

## Current State

The repository currently has:

- `model.infer` accepted as a high-risk provider-agnostic capability;
- `model.infer.request.v1` and `model.infer.response.v1` validators;
- exact `model.infer.authority_scope.v1` provider/model authority;
- source-only and runtime provider plugin boundaries;
- durable local connection instances and defaults;
- operation-scoped provider secret resolution;
- metadata-only model invocation lifecycle events;
- an official OpenAI direct HTTP runtime provider;
- a generic trusted local capability invocation CLI command.

The repository does not have:

- a model-specific local invocation command;
- a first-party local assistant plugin;
- conversation or message branes;
- model defaults or provider defaults;
- model catalogs;
- prompt or output persistence;
- HTTP or Web Shell model invocation routes;
- streaming, tool calls, or multimodal model input.

## Recommended Design

Add a narrow trusted local model invocation operation.

The first implementation should add:

```text
branespace model-inference invoke
```

with required identity and selection arguments:

```text
--caller-plugin-id
--provider-id
--model-id
```

The command should build `model.infer.request.v1` from one text input and call
the existing traced model inference app-service path. It should print a
sanitized local result summary and model text output only after response
contract validation succeeds.

Do not add a first-party assistant plugin in this slice. The caller identity
must be explicit and real.

## Alternatives Considered

### Option A: Continue With Generic Capability Invocation Only

Rejected. It is useful for diagnostics, but too raw for the first serious
local model invocation operation.

### Option B: Model-Specific Trusted Local Command With Explicit Caller

Recommended. It gives branespace a production-shaped local model command while
keeping caller identity, capability admission, provider selection, and model
authority explicit.

### Option C: First-Party Assistant Caller Now

Rejected for this slice. The assistant identity should be designed with
conversation, message, memory, and interaction-stage semantics instead of
being introduced as a CLI convenience.

### Option D: HTTP Or Web Shell Invocation Now

Rejected. Browser-facing and HTTP-facing model invocation surfaces need their
own authority, onboarding, and prompt/output exposure boundary.

## Architecture

The intended path is:

```text
CLI parser
-> local model invocation app-service wrapper
-> build model.infer.request.v1
-> invoke_model_inference_with_trace
-> capability admission and routing
-> scoped model authority
-> kernel.model.invocation.started
-> provider context and secret resolution
-> provider handler
-> model.infer.response.v1 validation
-> terminal kernel.model.invocation event
-> generic capability trace
-> sanitized CLI output
```

The wrapper should be thin. It exists to translate local command input into
the accepted model request contract and to translate the traced result into a
local result DTO. It must not own provider routing, authority, secret
resolution, durable event recording, or provider protocol behavior.

## Command Shape

Accepted first command:

```text
branespace model-inference invoke
  --caller-plugin-id <plugin-id>
  --provider-id <provider-id>
  --model-id <model-id>
  [--input-text <text>]
```

The command should also support stdin input when `--input-text` is omitted.
Exactly one text input is used to build one text block in
`model.infer.request.v1`.

The first command should not accept:

- `--payload-json`;
- files or file paths;
- URLs;
- artifact ids;
- object ids;
- multimodal blocks;
- tool-call options;
- provider-specific options;
- free-form metadata.

The generic `capability-invocations invoke` command remains the lower-level
diagnostic path for raw contract payloads.

## Request Construction

The app-service wrapper should construct the accepted contract shape:

```json
{
  "schema_version": 1,
  "model": {
    "requested_model_id": "<model-id>"
  },
  "input": [
    {
      "type": "text",
      "text": "<input-text>"
    }
  ],
  "generation": {},
  "metadata": {}
}
```

The implementation plan may include a narrowly typed optional
`--max-output-tokens` flag only if it maps directly to the already accepted
`generation.max_output_tokens` field and is covered by tests. It should not
add any provider-specific generation options.

## Caller And Permission Boundary

The command must require `--caller-plugin-id`. It must not default to:

- the host;
- the CLI;
- a system caller;
- a first-party assistant;
- any synthetic fixed caller.

The existing capability path must verify that the caller is an activated
plugin and that `model.infer` is permitted for that caller. If the selected
provider declares model authority, the existing scoped authority grant must
also match provider id, provider plugin id, provider class, selected model id,
data-egress class, and capability.

## Provider And Model Selection

The first command must require `--provider-id` and `--model-id`.

It must not add:

- default provider selection;
- default model selection;
- model aliases;
- model catalogs;
- provider ranking;
- fallback providers;
- automatic retry on another provider.

Provider and model selection are explicit local command inputs until later
product boundaries accept defaults and user-facing model management.

## Output Boundary

The command should print a sanitized summary containing:

- invocation state;
- invocation reason;
- caller plugin id;
- selected provider id;
- selected provider plugin id;
- selected model id when available;
- trace state;
- trace event sequence when available.

When invocation succeeds, it may print text output derived only from validated
`model.infer.response.v1` output blocks.

The command must not print:

- raw provider JSON;
- raw request JSON;
- prompt text;
- request or response headers;
- secret refs;
- secret values;
- local credential paths.

## Exit Semantics

The model-specific command should return `0` only when:

- the model invocation state is `succeeded`; and
- trace recording did not fail.

It should return non-zero for:

- command denial;
- payload invalidity;
- admission denial;
- route failure;
- handler unavailability;
- provider failure;
- response invalidity;
- trace failure.

The command should still print a sanitized summary for non-zero outcomes so
local users and tests can diagnose the boundary.

## Durable Event Scope

ADR-080 remains mandatory.

The command must not persist prompt text or output text. Durable model events
and generic capability traces must remain metadata-only:

```text
payload_persisted: false
response_data_persisted: false
```

Conversation, message, artifact, memory, and transcript persistence remain
future plugin-owned contracts.

## Error Handling

The command should reject empty text input before invoking the model path.

All downstream failures should come from the existing traced model inference
result. The CLI should display sanitized state and reason fields, not raw
exceptions or provider bodies.

The app-service wrapper should not catch and reclassify provider protocol
details. Provider-specific sanitization belongs in the provider runtime, and
model-response validation belongs in the existing model inference service.

## Testing Strategy

Tests should be deterministic and network-free.

Use existing fake providers or monkeypatched model inference service calls to
prove:

- the command help exposes `model-inference invoke`;
- `--caller-plugin-id`, `--provider-id`, and `--model-id` are required;
- stdin input is accepted when `--input-text` is omitted;
- empty input is rejected before model invocation;
- the app-service wrapper builds the exact accepted request contract;
- the wrapper calls the existing traced model inference path;
- successful response text is printed from `model.infer.response.v1`;
- non-succeeded invocation states return non-zero;
- trace failure returns non-zero;
- prompt text and output text are not persisted in durable model events or
  traces;
- no HTTP or Web Shell route is added;
- no first-party assistant plugin or synthetic caller identity is added;
- no provider defaults, model defaults, or model catalogs are added.

## Out Of Scope

This design does not add:

- first-party local assistant plugin;
- chat UI;
- conversation branes;
- message branes;
- memory;
- agents;
- artifact creation;
- HTTP model invocation route;
- Web Shell model invocation control;
- model/provider settings UI;
- model defaults;
- provider defaults;
- model catalogs;
- streaming;
- files or multimodal input;
- provider-specific generation options;
- prompt or output persistence.

## Next Step

Write a focused implementation plan for the trusted local model invocation
slice.

The implementation plan should use the existing OpenAI runtime only as one
possible provider path. It should not add OpenAI-specific shortcuts to the
CLI or app-service wrapper.
