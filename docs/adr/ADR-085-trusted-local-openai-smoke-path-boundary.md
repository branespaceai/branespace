# ADR-085: Trusted Local OpenAI Smoke Path Boundary

Date: 2026-07-04

## Status

Accepted

## Context

ADR-071 accepted `model.infer` as the provider-agnostic model inference
capability. ADR-073 accepted the text-only request and response contracts.
ADR-079 accepted exact provider/model scoped authority. ADR-080 accepted
metadata-only durable model invocation facts. ADR-081 accepted the first
official OpenAI provider runtime boundary. ADR-082 added the trusted local
model inference command. ADR-083 added trusted local authority grant and
revoke commands. ADR-084 added the source-only first-party local model caller
plugin:

```text
ai.branespace.core.local_model_caller
```

The intended first real local provider path now has the correct ingredients:

```text
activated source-only caller
-> activated OpenAI provider runtime
-> onboarded OpenAI connection and default
-> exact model authority grant
-> trusted local model inference invocation
-> OpenAI provider handler
-> durable metadata-only invocation facts
-> model.infer.response.v1
```

The next step is not another provider and not chat. The next step is a narrow
smoke-path proof that these already accepted boundaries fit together without
fixture caller shortcuts.

## Problem Statement

branespace needs a deterministic proof that the first production-shaped local
OpenAI inference path works through the real plugin, connection, secret,
authority, and event substrate.

The proof must use:

- the real `ai.branespace.core.local_model_caller` source-only manifest;
- the real `ai.branespace.provider.openai` runtime;
- connection onboarding and default selection;
- required `api_key` secret resolution through the provider invocation
  context;
- exact `model.infer.authority_scope.v1` authority over caller, provider, and
  model;
- the trusted local model inference command/app-service path;
- metadata-only durable model invocation facts.

The proof must not use a no-op fixture caller runtime for the primary smoke
path.

The automated test suite must not depend on real network access, real API
keys, or provider spend. A live OpenAI smoke run is useful, but it belongs in
manual documentation and must remain optional.

## Decision

Add a trusted local OpenAI smoke path boundary.

The required automated proof is:

```text
install/enable/activate ai.branespace.core.local_model_caller
install/enable/activate ai.branespace.provider.openai
onboard OpenAI connection with generated api_key secret ref
set that connection as the global default for the OpenAI connection type
grant exact model.infer authority for caller/provider/model
invoke trusted local model inference with explicit caller/provider/model
execute OpenAI provider handler through fake HTTP and fake vault
record started/completed model invocation events
return validated model.infer.response.v1 text output
```

The automated proof uses deterministic fakes for HTTP and vault access. It
must not make live OpenAI calls.

The optional manual live smoke recipe may use the same command path with a
real OpenAI API key, but it must be documented as manual, network-dependent,
and cost-bearing.

## Manual Live Smoke Recipe

The local operator sequence is:

```bash
branespace init

branespace plugins install ai.branespace.core.local_model_caller
branespace plugins enable ai.branespace.core.local_model_caller
branespace plugins activate ai.branespace.core.local_model_caller

branespace plugins install ai.branespace.provider.openai
branespace plugins enable ai.branespace.provider.openai
branespace plugins activate ai.branespace.provider.openai

printf '{"api_key":"sk-..."}' | branespace connections onboard \
  --connection-type-id ai.branespace.provider.openai.connection.account \
  --display-name "OpenAI default" \
  --settings-json '{}' \
  --secret-values-json-stdin \
  --set-default

branespace model-inference authority grant \
  --caller-plugin-id ai.branespace.core.local_model_caller \
  --provider-id ai.branespace.provider.openai.default \
  --model-id <openai-model-id>

branespace model-inference invoke \
  --caller-plugin-id ai.branespace.core.local_model_caller \
  --provider-id ai.branespace.provider.openai.default \
  --model-id <openai-model-id> \
  --input-text "Reply with one short sentence."
```

`<openai-model-id>` must be supplied by the operator. This ADR does not define
a model catalog or default model.

The recipe requires an OpenAI API key, network access, and may incur provider
cost. Operators must not paste secrets into prompts, logs, or issue reports.

## Constraints

The smoke path preserves these constraints:

- caller plugin id remains explicit;
- provider id remains explicit;
- model id remains explicit;
- authority grant remains explicit;
- the only default used is the accepted global default connection per
  connection type;
- prompt text, model output text, raw provider JSON, and secret values are not
  persisted in durable model invocation facts;
- OpenAI protocol mapping remains inside `plugins/provider.openai`;
- `ai.branespace.core.local_model_caller` remains source-only and has no
  Python runtime entrypoint.

## Consequences

The project gains a real architecture stress test for the first model provider
path without broadening the product surface.

This boundary makes it easier to decide whether the next provider should be
Ollama, Anthropic, or Gemini, because the first path has to prove the generic
substrate before provider count increases.

This ADR does not add chat, assistant identity, model routing, HTTP model
invocation, Web Shell behavior, or artifact behavior.

## Acceptance Criteria

- A deterministic automated test proves the full local caller to OpenAI
  provider smoke path without a fixture caller runtime.
- The test uses fake HTTP and fake vault access.
- The test uses connection onboarding and default selection.
- The test uses the trusted local model authority command.
- The test uses the trusted local model invocation command/app-service path.
- Durable model invocation facts remain metadata-only.
- The local caller remains manifest-only.
- The manual live smoke recipe is documented as optional and cost-bearing.
