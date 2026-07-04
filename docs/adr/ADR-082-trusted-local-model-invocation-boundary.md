# ADR-082: Trusted Local Model Invocation Boundary

Date: 2026-07-04

## Status

Accepted

## Context

ADR-071 accepted `model.infer` as a provider-agnostic, policy-gated model
inference capability. ADR-073 accepted the text-first
`model.infer.request.v1` and `model.infer.response.v1` contracts. ADR-074
through ADR-078 added connection, vault, onboarding, and operation-scoped
runtime secret-resolution boundaries. ADR-079 added exact provider/model
scoped authority. ADR-080 added metadata-only durable model invocation facts.
ADR-081 added the first official OpenAI runtime boundary using plugin-local
direct HTTP.

The project can now invoke a real model provider through the substrate, but
the only local command path is still the generic trusted capability invocation
command:

```text
branespace capability-invocations invoke
  --capability-name model.infer
  --payload-json '{...model.infer.request.v1...}'
```

That command is useful for diagnostics and contract testing, but it is not the
right first serious local model invocation surface. It requires callers to
assemble raw JSON and it obscures the model-specific boundary behind a generic
capability command.

The next unsafe shortcut would be:

```text
trusted local model command
-> synthetic built-in caller identity
-> hidden provider/default selection
-> model provider execution
```

That shortcut would make the local host or CLI a privileged implicit caller
instead of proving the existing caller-plugin, capability, permission,
scoped-authority, connection, vault, durable-fact, and provider-runtime
boundaries.

## Problem Statement

branespace needs a first serious local model invocation path that can be used
from the CLI and later from trusted local surfaces without weakening the
architecture.

The operation must:

- build the accepted `model.infer.request.v1` contract from simple local input;
- require an explicit real caller plugin id;
- require explicit provider and model selection in the first slice;
- use the existing model inference app-service path;
- preserve scoped model authority, connection, vault, durable invocation
  facts, and generic traces;
- return only sanitized `model.infer.response.v1` output to the local caller.

It must not become the first assistant plugin, conversation runtime, chat
surface, provider router, model catalog, prompt store, output store, HTTP API,
or Web Shell feature.

## Options Considered

### Option A: Keep Using Generic Capability Invocation Only

Use the existing `capability-invocations invoke` command for `model.infer` and
document the required JSON payload.

This is rejected as the first serious local model invocation surface. It keeps
code smaller, but it forces users and future trusted local callers to know raw
capability payload details and does not prove a model-specific app-service
boundary.

### Option B: Trusted Local Model Invocation With Explicit Caller Plugin

Add a narrow model-specific app-service operation and CLI command that builds
`model.infer.request.v1` from text input, requires explicit
`--caller-plugin-id`, `--provider-id`, and `--model-id`, and delegates to the
existing `invoke_model_inference_with_trace` path.

This is the chosen option. It creates a real local model invocation surface
without inventing a hidden caller identity or broadening model/provider
semantics.

### Option C: First-Party Local Assistant Caller Plugin Now

Add a first-party caller plugin such as a local assistant plugin and let the
new command use that identity by default.

This is rejected for this ADR. A first-party assistant identity is likely
important, but it should be designed when conversation, message, assistant,
and active interaction-stage semantics are ready. Adding it here would make a
central product identity appear as an incidental CLI convenience.

### Option D: HTTP Or Web Shell Model Invocation Now

Expose the new model invocation operation over local HTTP or the temporary Web
Shell.

This is rejected. HTTP and Web Shell model invocation surfaces require their
own accepted boundary because they introduce request authentication,
onboarding UX, browser-origin behavior, and prompt/output exposure questions.

## Decision

Use Option B.

branespace adopts this boundary:

> The first serious local model invocation surface is a trusted local,
> model-specific app-service and CLI operation that builds
> `model.infer.request.v1` from text input, requires an explicit real caller
> plugin id, requires explicit provider and model ids, and delegates to the
> existing model inference invocation path. It does not introduce a default
> assistant caller, HTTP route, Web Shell surface, provider default, model
> catalog, or prompt/output persistence.

This ADR accepts the trusted local model invocation boundary. It does not add
or accept a first-party assistant plugin, conversation/message branes, memory,
agents, artifacts, HTTP/Web Shell model routes, model defaults, provider
selection policy, streaming, tool calls, multimodal input, prompt persistence,
or output persistence.

## Boundary Rules

### 1. Caller Identity Is Explicit

The first trusted local model invocation command must require:

```text
--caller-plugin-id
```

The command must not use a built-in synthetic caller, host caller, CLI caller,
or hidden first-party assistant identity.

The existing capability substrate remains responsible for verifying that the
caller is an activated plugin and that it is allowed to request `model.infer`.

### 2. Provider And Model Selection Are Explicit

The first command must require:

```text
--provider-id
--model-id
```

The command must not add provider defaults, model defaults, model aliases,
model catalogs, provider routing expansion, or automatic provider selection.

The selected provider id is the capability provider id. The selected model id
is carried inside the accepted `model.infer.request.v1` payload and is used by
the existing scoped authority boundary.

### 3. Text-Only Request Construction

The command constructs the accepted request contract:

```text
model.infer.request.v1
```

from a single text input. The first slice may support explicit text input and
stdin input. It must not support:

- arbitrary `--payload-json` on the model-specific command;
- multiple input blocks;
- files;
- URLs;
- artifact references;
- object references;
- images, audio, video, or tool-call input;
- free-form request metadata.

The generic `capability-invocations invoke` command remains available for
diagnostics and lower-level contract inspection.

### 4. Existing Model Path Remains Canonical

The new local model operation delegates to the existing model inference
app-service path:

```text
invoke_model_inference_with_trace
```

or an equivalent thin wrapper over it.

The new command must not duplicate:

- capability admission;
- provider routing;
- scoped model authority;
- durable model invocation event recording;
- provider context construction;
- connection selection;
- vault secret resolution;
- provider execution;
- response-contract validation;
- generic trace recording.

### 5. Prompt And Output Are Not Persisted

The local operation may pass prompt text to the provider and may print model
output to the trusted local caller, but it must not persist prompt text or
model output as durable facts.

ADR-080 remains mandatory:

```text
payload_persisted: false
response_data_persisted: false
```

Model invocation events and generic traces must remain metadata-only.

### 6. Output Is Contract-Derived

The CLI output must be derived from the validated
`model.infer.response.v1` response envelope.

It must not print or return:

- raw provider JSON;
- raw provider request bodies;
- raw provider response bodies;
- headers;
- secret refs;
- secret values;
- local credential paths.

The command may print a sanitized invocation summary and the text output
blocks returned by the accepted model response contract.

### 7. Trusted Local Authority Only

The first implementation is CLI-only.

This ADR does not add:

- local HTTP model invocation routes;
- Web Shell model invocation controls;
- browser-origin invocation;
- remote API access;
- background workers;
- automatic scheduled invocations.

Any HTTP or Web Shell invocation surface requires a separate ADR.

### 8. Exit Semantics Are Action-Oriented

Unlike the generic diagnostic capability command, the model-specific local
command should behave like an action command.

The implementation plan should make the command return success only when the
model invocation succeeds and trace recording does not fail. Admission denial,
payload invalidity, provider failure, response invalidity, trace failure, and
other non-succeeded states should return non-zero while still printing a
sanitized local summary.

## Implementation Boundary

The next implementation plan should:

- add a thin transport-neutral local model invocation app-service wrapper;
- add `branespace model-inference invoke`;
- require `--caller-plugin-id`, `--provider-id`, and `--model-id`;
- build `model.infer.request.v1` from one text input;
- support stdin input in the first slice;
- call the existing traced model inference path;
- print only sanitized model response data and invocation metadata;
- add deterministic tests using fake or existing test providers;
- add architecture guards that no HTTP/Web Shell route, assistant plugin,
  provider default, model catalog, prompt store, or output store is added.

The next implementation plan should not:

- create a first-party assistant plugin;
- create or activate a default caller plugin;
- add provider defaults or model defaults;
- add OpenAI-specific CLI shortcuts;
- add `--payload-json` to the model-specific command;
- add HTTP/Web Shell model invocation behavior;
- add conversation, message, artifact, memory, or agent behavior;
- persist prompt or output content;
- broaden provider runtime behavior.

## Consequences

Positive:

- the first local model invocation surface is serious and product-shaped
  without hiding permission identity;
- caller-plugin permissions remain explicit and auditable;
- future trusted local surfaces can reuse the same app-service boundary;
- the generic capability command remains available for diagnostics;
- prompt/output persistence remains deferred until conversation or artifact
  contracts exist.

Negative:

- the first command is less ergonomic because it requires an explicit caller
  plugin id;
- users cannot invoke a model through a built-in assistant identity until that
  identity is designed;
- there is still no HTTP/Web Shell model invocation path.

Neutral:

- this ADR does not decide the permanent human-facing assistant architecture;
- a future first-party local assistant plugin can be added by separate ADR;
- future UI onboarding can call the same business operation after the HTTP/Web
  Shell boundary is accepted.

## Acceptance Criteria

- ADR-082 is accepted before a model-specific local invocation command is
  added.
- No first-party assistant plugin or synthetic caller identity is added.
- The model-specific command requires explicit caller, provider, and model ids.
- The command builds `model.infer.request.v1` instead of accepting arbitrary
  model payload JSON.
- Existing model inference authority, connection, vault, durable event, and
  trace paths remain canonical.
- No HTTP/Web Shell model invocation route is added.
- No prompt or output content is persisted.
