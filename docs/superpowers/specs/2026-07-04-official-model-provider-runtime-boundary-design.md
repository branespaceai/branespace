# Official Model Provider Runtime Boundary Design

Date: 2026-07-04

## Status

Proposed. Companion to ADR-081.

## Target ADR

ADR-081: Official Model Provider Runtime Boundary

## Goal

Define the smallest safe runtime boundary for the first official real model
provider call in branespace.

The design answers one question:

```text
How should branespace call a real cloud model provider for the first time
without bypassing the plugin, connection, permission, and durable event
substrate?
```

The answer is:

```text
OpenAI provider plugin runtime
-> existing model.infer capability path
-> existing scoped model authority
-> existing operation-scoped default connection secret
-> existing durable model invocation facts
-> plugin-local direct HTTP adapter
-> existing model.infer.response.v1 contract
```

## Current State

The repository currently has:

- source-only first-party provider manifests for OpenAI, Anthropic, Gemini,
  Ollama, Brave Search, and Slack;
- `model.infer` accepted as a high-risk provider-agnostic capability;
- `model.infer.request.v1` and `model.infer.response.v1` validators;
- deterministic non-network model inference proof behavior;
- source-only connection type declarations for provider accounts;
- durable local connection instances and global defaults;
- host-mediated vault backends and operation-scoped secret resolution;
- exact scoped model authority grants;
- metadata-only durable model invocation events.

The repository does not have:

- real OpenAI, Anthropic, Gemini, Ollama, or other provider runtime calls;
- provider SDK dependencies;
- provider HTTP clients;
- live-network tests;
- streaming model output;
- model catalogs or model defaults;
- provider-specific usage or cost accounting;
- conversation, message, artifact, memory, or agent runtime behavior.

## Recommended Design

Use direct HTTP in a provider-local runtime adapter and implement OpenAI first.

The first implementation should convert `plugins/provider.openai` from a
source-only connection declaration into an activated runtime provider that:

- declares `model.infer` as a provided capability;
- registers a context-aware provider handler;
- declares model authority metadata:

```text
provider_class: cloud_api
data_egress_class: external_provider
connection_type_id: ai.branespace.provider.openai.connection.account
```

- resolves the default OpenAI connection through `ProviderInvocationContext`;
- resolves the `api_key` secret by requirement name;
- maps the text-only branespace model request to the provider HTTP request;
- maps the provider HTTP response to `model.infer.response.v1`;
- returns no raw provider JSON.

No other provider should be implemented in the first slice.

## Alternatives Considered

### Option A: Provider-Local Direct HTTP, OpenAI First

This is the recommended option. It keeps dependency footprint small and
exercises the real branespace substrate without broadening the platform.

### Option B: Provider SDKs

Rejected for the first slice. SDKs would reduce adapter code, but they would
bring external package drift and transitive dependency risk before the
provider boundary is proven.

### Option C: Shared Host HTTP Client

Rejected. A generic host-owned model-provider HTTP client would pull provider
protocol knowledge into app services. The host should supply authority,
connection, and secret context; provider plugins should own protocol mapping.

### Option D: OpenAI, Anthropic, And Gemini Together

Rejected. Multi-provider implementation would hide boundary mistakes behind
provider-specific branching.

## Architecture

The intended runtime path is:

```text
caller plugin
-> invoke model.infer app service
-> validate model.infer.request.v1
-> route to OpenAI provider handler
-> require exact model.infer.authority_scope.v1 grant
-> append kernel.model.invocation.started
-> create ProviderInvocationContext
-> OpenAI runtime handler resolves default connection and api_key
-> OpenAI runtime handler performs direct HTTP
-> OpenAI runtime handler returns model.infer.response.v1 data
-> append terminal kernel.model.invocation event
-> record generic capability invocation trace
```

The provider adapter is allowed to know OpenAI HTTP details. The kernel,
data layer, HTTP surface, and generic capability path are not.

## Direct HTTP Policy

Use Python standard-library HTTP for the first provider implementation.

Do not add dependencies on:

```text
openai
anthropic
google-generativeai
google-genai
requests
httpx
aiohttp
```

or any other provider SDK or third-party HTTP client.

The direct HTTP adapter should be small, explicit, and testable. It should
separate provider request construction, HTTP execution, and provider response
translation enough that deterministic tests can verify each part without
network access.

## OpenAI First Slice

The first slice should use:

```text
plugin id: ai.branespace.provider.openai
connection type id: ai.branespace.provider.openai.connection.account
capability: model.infer
risk_class: high
provider_class: cloud_api
data_egress_class: external_provider
```

The implementation plan should choose one stable plugin-qualified provider id
under `ai.branespace.provider.openai.*`.

The provider id must not encode:

- selected model id;
- connection id;
- user profile;
- API key name;
- base URL;
- transport implementation detail.

## Request And Response Scope

Accepted request behavior:

- `schema_version: 1`;
- text input blocks only;
- optional `generation.max_output_tokens`;
- required exact `model.requested_model_id` for official provider authority;
- empty `metadata`.

Accepted response behavior:

- `schema_version: 1`;
- text output blocks only;
- optional accepted stop reason;
- empty usage object only, if usage is present;
- limited non-secret provider trace fields accepted by
  `model.infer.response.v1`.

The adapter must not return raw OpenAI response JSON as branespace response
data.

## Connection And Secret Scope

The OpenAI handler must use the existing operation-scoped context:

```text
context.require_default_connection(
  "ai.branespace.provider.openai.connection.account"
).require_secret("api_key")
```

The handler must not:

- read environment variables directly;
- read arbitrary secret refs;
- inspect vault internals;
- store secret material;
- include secret refs or values in errors, events, traces, responses, logs, or
  tests.

The current connection type includes optional settings. The first
implementation should use only settings that are explicitly covered by the
implementation plan and tests. Custom `base_url` behavior stays out of the
first OpenAI runtime slice.

## Durable Event Scope

ADR-080 remains the side-effect fact boundary.

No provider call may happen unless `kernel.model.invocation.started` has been
successfully appended. After provider execution, exactly one terminal model
invocation event should be attempted best-effort.

Model invocation events and generic traces must not persist:

- prompt or input text;
- output text;
- raw HTTP request bodies;
- raw HTTP response bodies;
- raw provider JSON;
- request or response headers;
- secret refs;
- secret values.

## Error Handling

Use a small explicit timeout. The recommended first value is 30 seconds.

Use no retries in the first slice.

Provider failures should be sanitized and coarse. The first implementation may
distinguish only:

- connection unavailable;
- secret unavailable;
- HTTP failure;
- timeout;
- provider returned invalid JSON;
- provider response could not be translated;
- provider response failed `model.infer.response.v1`.

Raw provider error bodies and headers must not be returned or persisted.

## Testing Strategy

Tests must be deterministic and network-free.

Use fake vaults, configured test connections, injected or monkeypatched
standard-library HTTP behavior, and local fake response objects.

Test the following:

- OpenAI plugin runtime registers a provider handler and model authority;
- scoped authority is required before the handler runs;
- `kernel.model.invocation.started` is appended before HTTP execution;
- failed started append prevents HTTP execution;
- default connection and `api_key` are resolved through context only;
- returned provider JSON is translated to `model.infer.response.v1`;
- raw provider JSON is not returned;
- provider/network/timeout failures are sanitized;
- secret values are rejected if they appear in provider return data;
- no provider SDK or third-party HTTP client dependency appears;
- no HTTP/Web Shell route appears.

## Out Of Scope

This design does not add:

- Anthropic runtime;
- Gemini runtime;
- Ollama runtime;
- web search runtime;
- Slack runtime;
- provider SDK dependencies;
- streaming;
- retries or recovery workers;
- model catalogs;
- model defaults;
- budget policy;
- provider usage normalization;
- conversation or message branes;
- artifact creation;
- Web Shell model selection UI;
- HTTP model invocation routes.

## Proposed Next Step

After ADR-081 is reviewed and accepted, write a focused implementation plan
for the OpenAI-only direct HTTP provider runtime slice.

The implementation plan should verify current official provider HTTP
documentation immediately before coding concrete request and response mapping.
