# Trusted Local Ollama Manual Smoke Path Design

Date: 2026-07-05

## Status

Accepted as design. Intended companion to ADR-087.

## Goal

Define the smallest manual live smoke path for the accepted local-only Ollama
provider runtime.

The design answers one question:

```text
How should a local operator prove that branespace can call a real local Ollama
daemon through the existing plugin, connection, authority, and invocation
substrate?
```

The answer is:

```text
operator-managed Ollama daemon and model
-> branespace init
-> install/enable/activate local model caller
-> install/enable/activate Ollama provider
-> onboard no-secret Ollama runtime connection and set default
-> grant exact model authority for caller/provider/model
-> invoke trusted local model inference with explicit input
-> inspect CLI success output and metadata-only durable facts
```

This is a manual host-dependent smoke path. It is not a new product feature,
new command surface, daemon manager, model catalog, or automated test.

## Current State

The repository currently has:

- accepted `model.infer` request and response contracts;
- exact provider/model scoped authority;
- metadata-only durable model invocation facts;
- trusted local model authority and invocation CLI commands;
- durable local connection onboarding and default selection;
- source-only first-party local model caller plugin:
  `ai.branespace.core.local_model_caller`;
- strict local-only Ollama provider runtime:
  `ai.branespace.provider.ollama.local`;
- deterministic fake-HTTP Ollama tests and architecture guards.

The repository does not have:

- a live Ollama smoke procedure written against the current CLI;
- a dedicated smoke command;
- model pull or model list behavior;
- Ollama daemon management;
- HTTP or Web Shell model invocation;
- model defaults, provider defaults, routing, ranking, or catalog discovery;
- conversation/message branes or chat behavior.

## Recommended Design

Add a docs-only manual live smoke boundary for Ollama.

The first slice should not add new code. It should document the exact current
operator sequence and success criteria. The operator remains responsible for:

- installing Ollama outside branespace;
- starting the Ollama daemon outside branespace;
- making the chosen model available outside branespace;
- choosing the exact model id;
- accepting any local machine cost, latency, and model quality behavior.

branespace remains responsible for:

- plugin lifecycle;
- connection metadata/default selection;
- exact authority grant;
- provider invocation through the trusted local command path;
- metadata-only model invocation facts;
- keeping Ollama protocol mapping inside `plugins/provider.ollama`.

## Manual Command Recipe

The recipe uses the current CLI command surface.

The operator chooses:

```text
<ollama-model-id>
```

Example model ids may include values such as `llama3.2`, but the recipe must
not define a default model or require any specific model to exist.

When running from the repository checkout, pass the repo-local source catalog
explicitly as `--plugin-source-root plugins`.

Activate the Ollama provider before activating the local model caller. The
caller activation preflight requires its declared `model.infer` requirement to
be satisfiable by an activated provider contract.

The local operator sequence is:

```bash
branespace init

branespace plugins install ai.branespace.provider.ollama \
  --plugin-source-root plugins
branespace plugins enable ai.branespace.provider.ollama
branespace plugins activate ai.branespace.provider.ollama \
  --plugin-source-root plugins

branespace plugins install ai.branespace.core.local_model_caller \
  --plugin-source-root plugins
branespace plugins enable ai.branespace.core.local_model_caller
branespace plugins activate ai.branespace.core.local_model_caller \
  --plugin-source-root plugins

branespace connections onboard \
  --plugin-source-root plugins \
  --connection-type-id ai.branespace.provider.ollama.connection.runtime \
  --display-name "Local Ollama" \
  --settings-json '{"base_url":"http://localhost:11434"}' \
  --set-default

branespace model-inference authority grant \
  --plugin-source-root plugins \
  --caller-plugin-id ai.branespace.core.local_model_caller \
  --provider-id ai.branespace.provider.ollama.local \
  --model-id <ollama-model-id>

branespace model-inference invoke \
  --plugin-source-root plugins \
  --caller-plugin-id ai.branespace.core.local_model_caller \
  --provider-id ai.branespace.provider.ollama.local \
  --model-id <ollama-model-id> \
  --input-text "Reply with one short sentence from local Ollama."
```

The connection settings may omit `base_url` to use the provider default:

```bash
branespace connections onboard \
  --plugin-source-root plugins \
  --connection-type-id ai.branespace.provider.ollama.connection.runtime \
  --display-name "Local Ollama" \
  --settings-json '{}' \
  --set-default
```

The connection settings may include provider-owned generation defaults:

```bash
branespace connections onboard \
  --plugin-source-root plugins \
  --connection-type-id ai.branespace.provider.ollama.connection.runtime \
  --display-name "Local Ollama" \
  --settings-json '{"base_url":"http://localhost:11434","temperature":0.2,"top_p":0.9}' \
  --set-default
```

Those settings are connection metadata. They are not secrets and they do not
grant inference authority.

## Success Criteria

The smoke succeeds when `branespace model-inference invoke` exits `0` and
prints:

```text
Model inference: succeeded
selected_provider_id: ai.branespace.provider.ollama.local
selected_provider_plugin_id: ai.branespace.provider.ollama
selected_model_id: <ollama-model-id>
provider_error_type: none
provider_error_reason: none
response_error: none
trace_state: recorded
output_text:
```

The exact model output is intentionally unconstrained.

The smoke also preserves these invariants:

- caller plugin id is explicit;
- provider id is explicit;
- model id is explicit;
- authority grant is explicit;
- the only default is the global default connection for the Ollama connection
  type;
- the connection has no secret refs;
- prompt text and model output text are not persisted in durable model
  invocation facts;
- raw Ollama JSON is not exposed as the model response contract;
- no model is pulled, listed, or selected automatically.

## Failure Criteria

The smoke fails when `branespace model-inference invoke` exits non-zero or
prints a terminal state other than:

```text
Model inference: succeeded
```

Expected operator-level failure causes include:

- Ollama is not installed or the daemon is not running;
- the chosen model is not available to the local Ollama daemon;
- the configured base URL is not a permitted loopback API root;
- the Ollama provider or local model caller plugin is not activated;
- no default Ollama runtime connection exists;
- exact model authority was not granted for the chosen caller/provider/model.

Provider failures must remain sanitized at the app-service result layer. The
operator may see the generic provider failure reason:

```text
provider handler raised an exception.
```

The manual smoke path should not require branespace to expose raw Ollama
network errors, prompt text, model output text, local environment data, or
provider JSON to diagnose the first slice.

## Manual Smoke Observation

On 2026-07-05, the manual smoke was run against a local Ollama daemon with
`gemma4:latest`. The first caller-first activation attempt failed with
`required_capability_unavailable`, confirming that this recipe must activate
the Ollama provider before the local model caller.

With provider-first activation, the smoke invocation exited `0`, printed
`Model inference: succeeded`, selected
`ai.branespace.provider.ollama.local`, selected `gemma4:latest`, recorded the
trace, and produced model output through `model.infer.response.v1`.

The durable event ledger recorded metadata-only model invocation facts:
`payload_persisted` and `response_data_persisted` were false, and a targeted
scan found no persisted prompt or output text in event payloads.

## Non-Goals

This design does not add:

- a `branespace smoke ollama` command;
- live smoke automation in the required test suite;
- model pull, create, copy, delete, or tag listing;
- model catalog discovery or defaults;
- Ollama daemon startup, shutdown, health checks, or supervision;
- LAN or user-owned remote runtime support;
- `https://ollama.com/api` support;
- OpenAI-compatible Ollama endpoint support;
- API keys, secrets, `.env`, or environment-variable reads for Ollama;
- provider routing, ranking, fallback, or default provider selection;
- HTTP or Web Shell invocation routes;
- chat, conversation, message, assistant, memory, agent, or artifact behavior;
- streaming output, tool calling, multimodal input, embeddings, semantic
  search, or cost accounting.

## Acceptance Criteria

The next implementation phase is acceptable when:

- ADR-087 or an equivalent docs-only record accepts the manual live smoke
  boundary;
- the documented command recipe matches the current CLI;
- the recipe uses existing commands only;
- the recipe is explicit about caller id, provider id, model id, authority,
  and connection default;
- no runtime code, CLI command, HTTP route, Web Shell behavior, or provider
  routing behavior is added;
- optional manual execution instructions are clearly marked host-dependent
  and outside the required automated test suite.

## Future Work

After the manual smoke boundary is documented, the project can choose one of:

- design a bounded manual smoke notes template for provider runs;
- add Anthropic or Gemini direct-HTTP provider runtime;
- design conversation/message branes and the first interaction-stage boundary;
- design read-only model catalog/tag discovery as a projection.

The manual smoke path should not decide those future directions.
