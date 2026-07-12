# ADR-081: Official Model Provider Runtime Boundary

Date: 2026-07-04

## Status

Accepted

## Context

ADR-071 accepted `model.infer` as a provider-agnostic, policy-gated model
inference capability. ADR-073 accepted the text-first
`model.infer.request.v1` and `model.infer.response.v1` contracts. ADR-074
through ADR-078 added connection, vault, onboarding, and operation-scoped
runtime secret-resolution boundaries. ADR-079 added exact provider/model
scoped authority. ADR-080 added metadata-only durable model invocation facts
around approved model provider execution.

The project can now prove, without network calls, that:

- a caller can request `model.infer` through the generic capability substrate;
- model requests and responses are contract-validated;
- selected model providers can require exact provider/model/data-egress
  authority;
- provider handlers can resolve their own default connection through an
  operation-scoped context;
- model invocation intent is recorded before provider execution;
- generic capability traces and model invocation events remain secret-free and
  content-free.

The project still has no official OpenAI, Anthropic, Gemini, Ollama, or other
real provider runtime behavior. That absence has been correct until now.

The next unsafe shortcut would be:

```text
approved model.infer invocation
-> provider SDK dependency
-> provider-specific request/response shape
-> raw provider error or response leakage
```

That shortcut would make one adapter the hidden owner of dependency policy,
endpoint selection, error taxonomy, response translation, and secret handling.

## Problem Statement

The first real model provider call must prove the substrate end to end:

```text
typed model.infer request
-> capability routing and exact scoped authority
-> operation-scoped provider connection secret
-> durable model invocation started event
-> external provider call
-> typed model.infer response
-> durable terminal model invocation event
-> generic capability trace
```

It must do this without turning branespace into a provider SDK wrapper,
chatbot, model catalog, streaming runtime, HTTP API surface, Web Shell feature,
or hidden prompt/output store.

The project also needs to decide whether first-party provider plugins should
depend on third-party Python SDK packages. SDKs can be useful, but they add
dependency drift, transitive dependency risk, version pinning pressure, and
provider-specific abstractions that may not match the branespace capability
contract.

## Options Considered

### Option A: Direct HTTP In Provider-Local Runtime Adapters

Use Python standard-library HTTP from provider plugin runtime code. Translate
between `model.infer.*` contracts and the provider's official HTTP API inside
the provider adapter. Add one provider first.

This is the chosen option. It keeps dependencies minimal, keeps provider
behavior inside plugins, and forces the adapter to map explicitly between
branespace contracts and provider APIs.

### Option B: Official Provider SDK Packages

Add packages such as provider SDKs and call them from first-party provider
runtime code.

This is rejected for the first slice. SDKs would create visible progress, but
they would make early runtime behavior depend on third-party package release
cycles and transitive dependencies before the branespace provider boundary is
proven.

### Option C: Generic App-Service HTTP Provider Client

Add a reusable HTTP model-provider client under `branespace.app.services` and
let provider plugins configure it.

This is rejected. It would pull provider protocol behavior into the host
application layer and risk making the app service the hidden model provider
platform. The host should supply operation-scoped context; provider plugins
should own provider protocol mapping.

### Option D: Multi-Provider Cloud Pack Now

Implement OpenAI, Anthropic, and Gemini together in one first-party provider
pack.

This is rejected as the first implementation. The three providers have
different HTTP request shapes, response shapes, authentication details, error
formats, and model conventions. Implementing all three at once would obscure
whether the boundary is sound.

### Option E: Streaming Provider Runtime First

Implement streaming, cancellation, retry, timeout recovery, and incremental
output before the first non-streaming provider call.

This is rejected. Streaming is important, but it should follow after the
basic non-streaming provider path proves authority, secret resolution, durable
facts, and response translation.

## Decision

Use Option A.

branespace adopts this boundary:

> First-party official model providers use direct HTTP in plugin-local runtime
> adapters. The first implementation slice activates only the OpenAI provider
> for text-only, non-streaming `model.infer` calls. The adapter must use the
> existing connection, secret, scoped-authority, durable invocation fact, and
> generic trace boundaries. It must not add provider SDK dependencies or new
> host/provider shortcuts.

This ADR accepts the runtime boundary for the first official cloud provider
slice. It does not add Anthropic, Gemini, Ollama, streaming, model catalogs,
conversation behavior, Web Shell behavior, provider routing defaults, tool
calling, embeddings, search, agents, or artifact behavior.

## Boundary Rules

### 1. Provider Runtime Is Plugin-Local

The first OpenAI runtime adapter belongs to the OpenAI provider plugin runtime
path. It may register an ordinary `model.infer` provider handler and an
ordinary `ModelInferenceProviderAuthorityDescriptor`.

It must not add OpenAI-specific imports, endpoints, request models, response
models, credential formats, or HTTP behavior to:

- `branespace.kernel`;
- `branespace.data_layer`;
- `branespace.surfaces`;
- generic capability invocation code;
- generic connection or vault code.

The host application may continue to supply existing operation-scoped provider
context. The provider adapter owns provider protocol translation.

### 2. Direct HTTP Means Standard Library First

The first implementation must use Python standard-library HTTP facilities from
plugin-local runtime code.

It must not add dependencies on:

```text
openai
anthropic
google-generativeai
google-genai
requests
httpx
aiohttp
```

or any other provider SDK or third-party HTTP client package.

This is a first-slice dependency decision, not a permanent claim that SDKs can
never be used. A future ADR may revisit SDKs after the provider contract is
proven.

### 3. One Provider First

The first implementation slice is OpenAI only:

```text
plugin id: ai.branespace.provider.openai
connection type: ai.branespace.provider.openai.connection.account
capability: model.infer
provider_class: cloud_api
data_egress.class: external_provider
```

The concrete provider id must be plugin-qualified and stable. It must not
encode a model id, secret name, connection id, user profile, or arbitrary base
URL.

Anthropic and Gemini should follow only after the OpenAI slice proves the
pattern. Ollama requires a separate local-runtime boundary because its
provider class, data-egress class, connection behavior, and failure modes are
different.

### 4. Text-Only And Non-Streaming

The first official provider runtime accepts only the already accepted
`model.infer.request.v1` text-block request contract and returns only the
already accepted `model.infer.response.v1` text-block response contract.

The adapter must reject or fail before provider execution when request payload
validation fails through the existing model inference path.

The first slice does not add:

- image, audio, video, file, artifact, object, URL, or tool-call blocks;
- streaming chunks;
- partial output;
- cancellation;
- retry or recovery workers;
- token accounting semantics;
- pricing or budget ledgers.

### 5. Existing Authority And Secret Boundaries Remain Mandatory

An official provider runtime call is allowed only after:

- command admission succeeds;
- `model.infer.request.v1` validation succeeds;
- provider routing selects the OpenAI provider handler;
- exact `model.infer.authority_scope.v1` admission succeeds;
- `kernel.model.invocation.started` is appended;
- the provider handler resolves its own usable default OpenAI connection
  through the operation-scoped provider context;
- the provider handler resolves the required `api_key` secret by requirement
  name.

The provider adapter must not read arbitrary secret refs, environment
variables, private settings, or ordinary settings values as credentials.

### 6. Custom Base URLs Are Deferred

The OpenAI connection type currently declares optional non-secret connection
settings such as `organization_id` and `base_url`.

The first official OpenAI runtime slice may use non-secret settings only when
their semantics are explicitly included in the implementation plan and tests.
Custom `base_url` behavior is deferred out of the first implementation slice.

Custom base URLs must never lower data-egress classification, bypass scoped
authority, or imply local-runtime behavior. User-owned remote runtimes and
OpenAI-compatible local/LAN endpoints require later boundaries if they need
different provenance or policy.

### 7. Durable Facts Stay Metadata-Only

ADR-080 remains mandatory.

The provider adapter must not persist:

- prompt text or input blocks;
- model output text or output blocks;
- raw HTTP request or response bodies;
- raw provider JSON;
- request or response headers;
- provider request ids unless separately accepted as non-secret trace
  metadata;
- secret refs;
- secret values;
- local credential paths.

The response envelope may return `model.infer.response.v1` data to the caller,
but generic traces and model invocation events still report:

```text
payload_persisted: false
response_data_persisted: false
```

Conversation, message, artifact, and memory persistence remain future
plugin-owned contracts.

### 8. Provider Response Translation Is Explicit

The OpenAI adapter must translate provider HTTP responses into
`model.infer.response.v1` before returning to the generic capability layer.

The adapter must not return raw provider JSON as the branespace model
response. Raw provider response data is transient implementation detail.

Current `model.infer.response.v1` allows a text output, optional stop reason,
empty usage object, and limited provider trace object. Provider-specific token
usage, pricing, request ids, safety annotations, and tool-call data require
later contract expansion before they can be returned or recorded.

### 9. Error Handling Is Sanitized And Coarse

The first implementation should use a small explicit timeout and no retries.
A timeout of 30 seconds is the recommended default for the first slice.

Provider runtime errors must be converted to sanitized provider failure
results through the existing invocation path. Error messages must not include:

- request body text;
- response body text;
- headers;
- API keys;
- secret refs;
- local file paths;
- raw provider error JSON.

The first slice may use coarse failure categories such as provider failure,
HTTP failure, timeout, invalid provider JSON, and provider response contract
failure. Detailed provider error taxonomies, retryability, rate-limit
handling, and recovery policy require later ADRs.

### 10. Tests Must Not Use Real Network Or API Keys

The implementation plan must prove the runtime boundary with deterministic
tests only.

Tests may use injected or monkeypatched standard-library HTTP behavior, local
fake response objects, and fake vaults. They must not require:

- internet access;
- real API keys;
- provider SDK packages;
- live provider accounts;
- provider billing;
- provider model availability.

Before implementation, the concrete provider HTTP mapping must be checked
against current official provider documentation. The ADR owns the branespace
boundary, not a frozen provider endpoint guess.

## Historical First Implementation Boundary

The first implementation plan following this ADR was required to:

- activate the OpenAI source plugin as a runtime provider;
- register one `model.infer` provider handler;
- declare OpenAI model authority metadata with `cloud_api` and
  `external_provider`;
- resolve the default OpenAI connection and `api_key` through
  `ProviderInvocationContext`;
- use standard-library direct HTTP in plugin-local code;
- map the existing text-only model request to the provider HTTP API;
- map the provider response to `model.infer.response.v1`;
- prove that durable model invocation facts are written before and after the
  provider handler path;
- add architecture guards for dependency, package, HTTP route, Web Shell, and
  raw content persistence boundaries.

That first plan was not to:

- add Anthropic, Gemini, Ollama, Brave Search, Slack, or generic provider
  runtime behavior;
- add provider SDK or HTTP client dependencies;
- add streaming;
- add retries, cancellation, or background workers;
- add model catalogs or model defaults;
- add HTTP/Web Shell model invocation surfaces;
- add conversation/message/artifact persistence;
- add token usage normalization or cost ledgers.

This historical sequencing constraint did not prohibit later independent
provider decisions. ADR-086 subsequently accepted the Ollama runtime boundary.

## Consequences

Positive:

- the first real model call proves the existing substrate rather than
  bypassing it;
- provider SDK dependency pressure is avoided in the first runtime slice;
- OpenAI protocol details stay inside the OpenAI provider plugin runtime;
- secret access remains operation-scoped and requirement-name based;
- durable model invocation facts remain metadata-only.

Negative:

- branespace owns the direct HTTP mapping and must track provider API changes;
- the first adapter may be more verbose than using an SDK;
- streaming, retries, richer provider errors, and usage accounting remain
  deferred.

Neutral:

- this ADR does not decide the permanent provider abstraction for every
  provider;
- Anthropic and Gemini should reuse lessons from the OpenAI slice, but they
  should not be generalized before that slice is proven;
- future SDK use remains possible with a separate accepted boundary.

## Acceptance Criteria

- ADR-081 is accepted before runtime code is added.
- The first implementation plan is OpenAI-only and direct-HTTP-only.
- No third-party provider SDK or HTTP client dependency is added.
- No HTTP/Web Shell route is added.
- No raw prompt, output, provider request, provider response, header, secret
  ref, or secret value is persisted.
- Full verification remains deterministic without network access.
