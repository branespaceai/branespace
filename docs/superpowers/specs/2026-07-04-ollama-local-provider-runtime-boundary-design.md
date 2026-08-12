# Ollama Local Provider Runtime Boundary Design

Date: 2026-07-04

## Status

Accepted as design. Intended companion to ADR-086.

## Target ADR

ADR-086: Ollama Local Provider Runtime Boundary

## Goal

Define the smallest local-first model provider runtime that complements the
OpenAI cloud provider path without turning Ollama into another cloud provider,
model catalog, chat runtime, or routing layer.

The design answers one question:

```text
How should branespace call a locally running Ollama model while preserving
plugin, connection, authority, and metadata-only event boundaries?
```

The answer is:

```text
activated source-only local caller
-> activated Ollama provider runtime
-> default Ollama runtime connection
-> exact model authority grant
-> trusted local model inference invocation
-> Ollama native generate API over loopback
-> durable invocation facts
-> validated model.infer.response.v1
```

Automated tests must remain deterministic. A live Ollama smoke recipe may be
documented, but it is optional and must never be part of the required test
suite.

## Current State

The repository currently has:

- accepted `model.infer` capability and request/response contracts;
- exact `model.infer.authority_scope.v1` scoped grants;
- metadata-only durable model invocation facts;
- trusted local model invocation and authority commands;
- durable local connections and default connection selection;
- operation-scoped provider connection and secret context;
- a first official OpenAI provider runtime using plugin-local direct HTTP;
- a first-party source-only local model caller manifest:
  `ai.branespace.core.local_model_caller`;
- a deterministic OpenAI smoke path proving cloud API key, connection,
  authority, provider runtime, and event boundaries;
- a source-only Ollama provider manifest with connection type:
  `ai.branespace.provider.ollama.connection.runtime`.

The repository does not have:

- an Ollama runtime entrypoint;
- local Ollama HTTP calls;
- Ollama model catalog or tag discovery;
- model pull/create/delete behavior;
- chat, conversation, or message branes;
- assistant identity;
- model defaults or provider defaults;
- provider routing expansion;
- HTTP or Web Shell model invocation;
- streaming, tool calls, multimodal input, embeddings, or search.

## Recommended Design

Add a strict local-only Ollama provider runtime boundary.

The first implementation should convert:

```text
plugins/provider.ollama
```

from a source-only connection declaration into an activated runtime provider
that:

- declares `model.infer` as a provided capability;
- registers a context-aware provider handler;
- declares model authority metadata:

```text
provider_id: ai.branespace.provider.ollama.local
provider_class: local_runtime
data_egress_class: local_process
connection_type_id: ai.branespace.provider.ollama.connection.runtime
```

- resolves its own default Ollama runtime connection through
  `ProviderInvocationContext`;
- uses no required secret;
- maps text-only `model.infer.request.v1` input to Ollama native generate
  requests;
- performs plugin-local direct HTTP using the Python standard library;
- maps Ollama non-streaming generate responses to `model.infer.response.v1`;
- returns no raw provider JSON.

The provider must be local-only in the first slice. It must reject cloud and
non-loopback URLs, including `https://ollama.com/api`.

## Alternatives Considered

### Option A: Strict Local Ollama Runtime

Recommended. It tests local-first model execution with no cloud egress, no
API key, and no dependency expansion.

### Option B: LAN-Capable Local Runtime

Rejected for the first slice. LAN endpoints are useful, but they create a
different authority and data-egress boundary. They should use
`local_network` or another later accepted classification.

### Option C: Ollama Cloud-Compatible Runtime

Rejected. `https://ollama.com/api` and API keys are cloud provider behavior,
not the local runtime boundary needed now.

### Option D: Ollama OpenAI-Compatible Runtime

Rejected for this slice. OpenAI-compatible local endpoints should be designed
after the native Ollama path proves the local runtime boundary.

## Architecture

The intended automated path is:

```text
source plugin lifecycle services
-> active local caller descriptor from source-only manifest
-> active Ollama provider descriptor from runtime manifest
-> Ollama runtime connection creation/default
-> model authority grant command
-> trusted local model invocation command/app service
-> model.infer.request.v1 validation
-> scoped authority check
-> kernel.model.invocation.started
-> ProviderInvocationContext
-> Ollama handler resolves default runtime connection
-> fake Ollama HTTP response
-> model.infer.response.v1 validation
-> kernel.model.invocation.completed
```

The Ollama plugin owns Ollama protocol mapping. The host owns activation,
connection/default selection, authority checks, durable event recording, and
command composition.

The kernel, data layer, HTTP surface, shell, and generic model invocation
path must remain provider-agnostic.

## Connection Settings

Ollama user-facing runtime configuration belongs to the provider-owned
connection type in this slice.

This is intentionally not a new generic plugin-settings runtime read path.
From the user's perspective, the Ollama plugin exposes settings. Technically,
the first runtime slice stores and resolves them as durable connection
settings because provider execution already receives a default connection
through `ProviderInvocationContext`.

Update the Ollama connection type settings schema to a closed object with:

```text
base_url: string, optional
temperature: number, optional
top_p: number, optional
```

The default base URL is:

```text
http://localhost:11434/api
```

The provider runtime should normalize only local API-root URLs:

```text
http://localhost:<port>
http://localhost:<port>/
http://localhost:<port>/api
http://127.0.0.1:<port>
http://127.0.0.1:<port>/
http://127.0.0.1:<port>/api
http://[::1]:<port>
http://[::1]:<port>/
http://[::1]:<port>/api
```

to an API root ending in `/api`.

The first slice should reject:

- any non-HTTP scheme;
- any non-loopback host;
- `https://ollama.com/api`;
- URL paths other than empty, `/`, or `/api`;
- URLs with userinfo;
- URLs with query strings or fragments.

The first slice should map:

```text
connection.settings.temperature -> Ollama options.temperature
connection.settings.top_p -> Ollama options.top_p
```

only when present.

The provider runtime should validate numeric settings before HTTP execution.
The source schema can declare numbers, but current connection schema support
does not include range keywords. Range validation therefore belongs in the
provider runtime for this slice.

Additional local model options such as `num_ctx`, `repeat_penalty`, `seed`,
and `keep_alive` are deferred unless a later ADR or plan explicitly adds them.

## Request Mapping

Use Ollama's native generate endpoint:

```text
POST {base_url}/generate
```

The provider payload should include:

```json
{
  "model": "<selected model id>",
  "prompt": "<joined text input>",
  "stream": false
}
```

The selected model id is the exact `payload.model.requested_model_id` already
required by the model authority boundary.

Text inputs should be joined using the same simple separator pattern as the
OpenAI adapter:

```text
\n\n
```

Map request generation:

```text
model.infer.request.v1 generation.max_output_tokens
-> Ollama options.num_predict
```

Set Ollama `think: false` explicitly. `model.infer.v1` exposes only one
bounded final-text channel; it does not expose provider-specific thinking.
On thinking-capable models, allowing Ollama's default thinking mode would let
discarded thinking tokens consume `num_predict` before final response text is
produced, changing the public meaning of `max_output_tokens`.

If no provider options are present, omit the `options` object.

Do not add per-invocation `temperature`, `top_p`, system prompts, raw mode,
format, images, tool calls, or chat messages in this slice.

## Response Mapping

The first slice should accept one non-streaming Ollama generate response JSON
object with a non-empty `response` string.

It should return:

```json
{
  "schema_version": 1,
  "output": [{"type": "text", "text": "<response>"}],
  "stop_reason": "complete",
  "usage": {},
  "provider_trace": {
    "provider_id": "ai.branespace.provider.ollama.local",
    "provider_plugin_id": "ai.branespace.provider.ollama",
    "request_schema": "model.infer.request.v1",
    "response_schema": "model.infer.response.v1"
  }
}
```

If the provider response is malformed, empty, streaming-like, or lacks text,
the provider should fail with a sanitized provider error.

The first slice should not persist or expose raw Ollama timing, token counts,
thinking output, logprobs, or raw response JSON. Those may become future
diagnostic projections or usage facts, but they are not part of artifact or
model invocation truth now.

## Authority And Data Egress

The first Ollama runtime uses:

```text
provider_class: local_runtime
data_egress.class: local_process
```

`local_process` is appropriate because the first slice only permits loopback
HTTP to a local Ollama daemon. A future LAN or remote user-owned runtime
boundary should use a different data-egress class and its own ADR.

Connection setup does not grant authority. The user must still grant exact
model authority for:

```text
caller plugin id
provider id
model id
provider class
data egress class
connection type id
```

The provider must not read `OLLAMA_HOST`, `OLLAMA_API_KEY`, environment
variables, private settings, or arbitrary secret refs in this slice.

## Manual Live Smoke Recipe

The ADR should describe a manual local sequence, not a mandatory test:

```text
install and run Ollama locally
pull or otherwise make the selected model available outside branespace
branespace init
branespace plugins install/enable/activate ai.branespace.core.local_model_caller
branespace plugins install/enable/activate ai.branespace.provider.ollama
branespace connections onboard or create an Ollama runtime connection and set default
branespace model-inference authority grant ...
branespace model-inference invoke ...
```

The recipe must keep these properties:

- explicit caller plugin id;
- explicit provider id;
- explicit model id;
- explicit authority grant;
- no implicit model default;
- no model pull;
- no daemon management;
- no prompt or response persistence beyond accepted metadata-only invocation
  facts.

The exact command shape should match the current CLI during implementation.
For example, a no-secret default runtime connection can be created through
the existing onboarding path using empty secret values and `--set-default`.

## Official Documentation Checked

The implementation phase should verify the concrete provider mapping against
the current official Ollama API reference before changing request or response
mapping.

As of this design pass, the official Ollama docs describe:

- local API base URL: `http://localhost:11434/api`;
- `POST /api/generate`;
- `stream` defaults to true and can be set false;
- local `http://localhost:11434` access does not require authentication;
- direct `https://ollama.com/api` access uses API-key authentication and is
  therefore outside this local-only slice.

References:

```text
https://docs.ollama.com/api/introduction
https://docs.ollama.com/api/generate
https://docs.ollama.com/api/authentication
```

## Error Handling

The deterministic tests should preserve existing error semantics:

- missing default connection fails before provider HTTP execution;
- invalid or non-local `base_url` fails before provider HTTP execution;
- missing authority fails before provider HTTP execution;
- provider HTTP failures are sanitized;
- invalid provider JSON fails with a sanitized provider failure;
- provider output that exposes unexpected secret-shaped values is rejected by
  existing generic safeguards where applicable;
- terminal failed invocation facts remain metadata-only.

Ollama-specific runtime errors should not expose prompt text, model output,
raw provider JSON, URL credentials, or internal exception details.

## Automated Test Shape

The primary tests should cover:

- Ollama provider registers `model.infer` handler and local-runtime authority;
- default Ollama connection can be resolved with no secret requirements;
- local caller can receive exact authority for the Ollama provider/model;
- local invocation calls fake HTTP with normalized loopback generate URL;
- request payload includes selected model id, joined prompt, and
  `stream: false` plus explicit `think: false`;
- `generation.max_output_tokens` maps to `options.num_predict`;
- connection `temperature` and `top_p` map to Ollama `options`;
- successful response maps to `model.infer.response.v1`;
- started/completed events remain metadata-only;
- missing default connection fails without HTTP;
- invalid base URL fails without HTTP;
- malformed provider response is sanitized;
- no real Ollama daemon, network, API key, model pull, or local subprocess is
  required by tests.

## Non-Goals

This design does not add:

- model pull, create, copy, delete, or tag listing;
- Ollama daemon startup, shutdown, health checks, or process supervision;
- model catalog discovery or defaults;
- provider routing or ranking;
- LAN or user-owned remote runtime support;
- `https://ollama.com/api` support;
- Ollama cloud API keys;
- OpenAI-compatible Ollama endpoint support;
- chat or conversation plane behavior;
- assistant identity;
- HTTP or Web Shell invocation routes;
- streaming output;
- tool calling;
- multimodal input;
- embeddings or semantic search;
- artifact creation or artifact linking;
- agentic harness integration;
- provider cost accounting.

## Acceptance Criteria

The implementation is acceptable when:

- ADR-086 accepts the strict local-only Ollama runtime boundary;
- `plugins/provider.ollama` remains provider-local owner of Ollama protocol
  mapping;
- provider id is `ai.branespace.provider.ollama.local`;
- authority metadata uses `local_runtime` and `local_process`;
- Ollama runtime connection has no required secrets;
- non-loopback and cloud base URLs are rejected in the first slice;
- tests use fake HTTP and no real Ollama daemon;
- local caller to Ollama smoke path is deterministic;
- durable model invocation events remain metadata-only;
- all relevant tests pass.

## Future Work

After this boundary is accepted and implemented, the project can choose one
of:

- add Anthropic or Gemini cloud provider runtime;
- add a LAN/user-owned remote model runtime boundary;
- design model catalog/tag discovery as a read-only projection;
- design conversation/message branes and the first interaction-stage caller;
- revisit `model.infer.request.v1` for richer generation options after
  provider-local defaults have been tested.

The Ollama local runtime should not decide those future directions.
