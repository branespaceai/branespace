# Trusted Local OpenAI Smoke Path Design

Date: 2026-07-04

## Status

Accepted as design. Intended companion to ADR-085.

## Target ADR

ADR-085: Trusted Local OpenAI Smoke Path Boundary

## Goal

Define the smallest serious end-to-end proof that branespace can call a real
model provider through its own plugin, connection, secret, authority, and
durable event substrate.

The design answers one question:

```text
How should branespace prove the first production-shaped local OpenAI inference
path without adding chat, provider routing, defaults, or frontend behavior?
```

The answer is:

```text
activated source-only local caller
-> activated OpenAI provider runtime
-> onboarded OpenAI connection and default
-> exact model authority grant
-> trusted local model inference invocation
-> OpenAI provider handler
-> durable invocation facts
-> validated model.infer.response.v1
```

Automated tests must remain deterministic. A live OpenAI smoke recipe may be
documented, but it is optional and must never be part of the required test
suite.

## Current State

The repository currently has:

- accepted `model.infer` capability and request/response contracts;
- exact `model.infer.authority_scope.v1` scoped grants;
- metadata-only durable model invocation facts;
- trusted local model invocation and authority commands;
- durable local connections, default connection selection, and vault-backed
  secret resolution;
- a first official OpenAI provider runtime using plugin-local direct HTTP;
- a first-party source-only local model caller manifest:
  `ai.branespace.core.local_model_caller`;
- activated source-only plugin manifests contributing active required
  capability declarations.

The repository does not have:

- chat, conversation, or message branes;
- assistant identity;
- model defaults or provider defaults;
- provider routing expansion;
- HTTP or Web Shell model invocation;
- streaming, tool calls, multimodal input, embeddings, or search;
- live-network tests;
- Anthropic, Gemini, Ollama, or other provider runtimes.

## Recommended Design

Add a narrow smoke-path proof around the already accepted local caller and
OpenAI provider boundaries.

The first implementation should prove one automated path:

```text
install/enable/activate ai.branespace.core.local_model_caller
install/enable/activate ai.branespace.provider.openai
onboard OpenAI connection with api_key secret ref
set the OpenAI connection as global default for its connection type
grant exact scoped model.infer authority for caller/provider/model
invoke trusted local model inference with explicit caller/provider/model
execute OpenAI provider handler with fake HTTP and fake vault
record durable started/completed invocation facts
return validated model.infer.response.v1 output
```

The automated proof should use deterministic fakes for HTTP and vault access.
It should not require real credentials, network, or API spend.

The optional live recipe should document the same path for a real local
operator. It should be clearly labeled as manual and should state that it
requires an OpenAI API key, network access, and may incur provider cost.

## Alternatives Considered

### Option A: Deterministic Smoke Contract Plus Optional Live Recipe

Recommended. It proves the real architecture path while keeping automated
verification stable and safe.

### Option B: Deterministic Tests Only

Rejected for this phase. Tests are the acceptance gate, but the project also
needs a human-readable recipe for the first real provider call.

### Option C: Live Smoke First

Rejected. Live smoke depends on external credentials, network availability,
provider behavior, and cost. It is useful as a manual confirmation, not as a
development gate.

### Option D: Add More Providers Before The Smoke Path

Rejected. Additional providers would multiply protocol surfaces before the
OpenAI path has proven the plugin and authority substrate.

## Architecture

The intended automated path is:

```text
source plugin lifecycle services
-> active local caller descriptor from source-only manifest
-> active OpenAI provider descriptor from runtime manifest
-> connection onboarding service
-> default connection service
-> model authority grant command
-> trusted local model invocation command/app service
-> model.infer.request.v1 validation
-> scoped authority check
-> kernel.model.invocation.started
-> ProviderInvocationContext
-> OpenAI handler resolves default connection and api_key
-> fake OpenAI HTTP response
-> model.infer.response.v1 validation
-> kernel.model.invocation.completed
```

The OpenAI plugin owns OpenAI protocol mapping. The local caller owns no
runtime behavior. The host owns activation, connection/default selection,
secret context, authority checks, durable event recording, and command
composition.

## OpenAI Documentation Check

The implementation phase should verify the concrete provider mapping against
the current official OpenAI API reference before changing request or response
mapping.

As of this design pass, the official OpenAI API reference documents a
Responses create operation and text input shape at:

```text
https://platform.openai.com/docs/api-reference/responses/create
```

This design does not lock branespace to a provider SDK. ADR-081's direct HTTP
policy remains in force.

## Automated Test Shape

The primary test should avoid a no-op fixture caller runtime. It should use
the real source catalog manifest:

```text
ai.branespace.core.local_model_caller
```

and the real OpenAI provider runtime:

```text
ai.branespace.provider.openai
```

The proof should cover:

- activated source-only caller contributes `model.infer` requirement;
- OpenAI provider registers the provider handler and authority metadata;
- combined connection onboarding can create the OpenAI connection and required
  `api_key` secret binding;
- global default connection resolution chooses the OpenAI connection for the
  OpenAI connection type;
- scoped authority grant allows only the selected caller, provider, and model;
- trusted local invocation records started and completed invocation facts;
- provider output is validated as `model.infer.response.v1`;
- fake HTTP payload uses the selected model id and text input;
- raw provider JSON and secrets are not persisted as durable invocation facts.

Existing OpenAI failure tests may remain focused on provider behavior. The
implementation should only migrate them to the real local caller where that
reduces fixture drift without broad churn.

## Manual Live Smoke Recipe

The spec and ADR should describe a manual local sequence, not a mandatory
test:

```text
branespace init
branespace plugins install/enable/activate ai.branespace.core.local_model_caller
branespace plugins install/enable/activate ai.branespace.provider.openai
branespace connections onboard ... api_key ...
branespace model-inference authority grant ...
branespace model-inference invoke ...
```

The exact command names and arguments should match the implementation's
existing CLI. If a convenient command is missing, the implementation plan may
include only the smallest CLI/documentation adjustment needed to make the
manual recipe executable.

The recipe must keep these properties:

- explicit caller plugin id;
- explicit provider id;
- explicit model id;
- explicit authority grant;
- no implicit provider default beyond the already accepted connection default;
- no automatic authority grant;
- no prompt or response persistence beyond accepted metadata-only invocation
  facts.

## Error Handling

The deterministic smoke path should preserve existing error semantics:

- missing connection default fails before provider HTTP execution;
- missing required secret fails before provider HTTP execution;
- revoked or missing model authority fails before provider HTTP execution;
- provider HTTP failures are sanitized;
- invalid provider JSON fails with a sanitized provider failure;
- provider output that exposes resolved secret values is rejected;
- terminal failed invocation facts remain metadata-only.

The live recipe should warn operators not to paste secrets into prompts,
logs, or issue reports.

## Non-Goals

This design does not add:

- chat or conversation plane behavior;
- assistant identity;
- model catalog discovery;
- provider routing or ranking;
- model defaults;
- HTTP or Web Shell invocation routes;
- Web Shell onboarding changes;
- Anthropic, Gemini, Ollama, Brave, or Slack runtime behavior;
- streaming output;
- tool calling;
- multimodal input;
- embeddings or semantic search;
- artifact creation or artifact linking;
- agentic harness integration;
- provider cost accounting.

## Acceptance Criteria

The implementation is acceptable when:

- at least one deterministic automated test proves the full local caller to
  OpenAI provider smoke path without a fixture caller runtime;
- no test needs real network access or real API credentials;
- durable invocation events contain metadata only and do not store prompt text,
  model output text, raw provider JSON, or secret values;
- the local caller remains source-only and has no Python runtime entrypoint;
- provider protocol knowledge remains inside the OpenAI provider plugin;
- authority remains exact over caller, provider, and model;
- all relevant tests pass;
- the manual live recipe is documented as optional and cost-bearing.

## Future Work

After this smoke path is accepted, the project can choose one of:

- add a similarly narrow Ollama runtime path for local open-source models;
- add Anthropic or Gemini provider runtime boundaries;
- design conversation/message branes and the first interaction-stage caller;
- audit model provider lifecycle and diagnostics before adding more providers.

The smoke path should not decide those future directions.
