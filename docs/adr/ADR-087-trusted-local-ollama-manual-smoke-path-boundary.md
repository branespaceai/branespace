# ADR-087: Trusted Local Ollama Manual Smoke Path Boundary

Date: 2026-07-05

## Status

Accepted

## Context

ADR-071 accepted `model.infer` as the provider-agnostic model inference
capability. ADR-073 accepted the first text-only request and response
contracts. ADR-079 accepted exact provider/model scoped authority. ADR-080
accepted metadata-only durable model invocation facts. ADR-082 and ADR-083
accepted trusted local model invocation and authority commands. ADR-084
accepted the source-only first-party local model caller plugin. ADR-086
accepted the strict local-only Ollama provider runtime:

```text
ai.branespace.provider.ollama.local
```

The automated Ollama path is covered by deterministic fake-HTTP tests. The
project still needs a documented host-dependent manual smoke recipe that
operators can run against a real local Ollama daemon and a real local model.

## Problem Statement

branespace needs a manual live smoke path that proves the accepted Ollama
runtime can call a real local Ollama daemon through existing substrate
boundaries:

```text
plugin lifecycle
-> no-secret runtime connection and global default
-> exact model authority
-> trusted local model inference invocation
-> local Ollama /api/generate
-> model.infer.response.v1 output
```

The smoke path must remain an operator procedure, not a new product surface.
It must not add a smoke command, model pull, model catalog, daemon management,
HTTP/Web Shell route, provider routing, or chat behavior.

## Decision

Accept a docs-only trusted local Ollama manual smoke boundary.

The operator is responsible for:

- installing Ollama outside branespace;
- starting the Ollama daemon outside branespace;
- making the chosen model available outside branespace;
- choosing the exact model id;
- accepting local machine cost, latency, and model quality behavior.

branespace is responsible for:

- plugin lifecycle commands;
- durable local connection metadata and default selection;
- exact model authority grant;
- trusted local model invocation;
- metadata-only durable invocation facts;
- keeping Ollama protocol mapping inside `plugins/provider.ollama`.

## Manual Live Smoke Recipe

The operator chooses:

```text
<ollama-model-id>
```

The recipe must not define a default model and must not require any specific
model to exist.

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

Connection settings are non-secret connection metadata. They do not grant
model inference authority.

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

Provider failures remain sanitized at the app-service result layer. The
operator may see:

```text
provider handler raised an exception.
```

The manual smoke path must not require branespace to expose raw Ollama network
errors, prompt text, model output text, local environment data, or raw
provider JSON.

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

This ADR does not add:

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

## Consequences

The project gains a real host-dependent smoke procedure for the first local
model runtime without broadening the runtime or product surface.

Because the procedure uses existing commands, any friction discovered during
manual execution can inform later onboarding or CLI design without hiding that
friction behind a premature convenience wrapper.

Running this smoke remains optional and outside the required automated suite.
