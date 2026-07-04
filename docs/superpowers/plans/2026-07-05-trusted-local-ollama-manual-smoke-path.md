# Trusted Local Ollama Manual Smoke Path Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Accept a docs-only ADR for the trusted local Ollama manual live smoke path using existing CLI commands.

**Architecture:** This is a boundary/documentation slice only. The ADR records an operator-managed live smoke recipe over existing plugin lifecycle, connection onboarding/default, exact authority grant, and trusted local invocation commands; it must not add runtime code, CLI commands, HTTP/Web Shell behavior, model pull/catalog behavior, or provider routing.

**Tech Stack:** Markdown ADR/spec docs, existing Python CLI command surface, git verification.

---

## Source Documents

Read before implementing:

- `docs/superpowers/specs/2026-07-05-trusted-local-ollama-manual-smoke-path-design.md`
- `docs/adr/ADR-086-ollama-local-provider-runtime-boundary.md`
- `docs/adr/ADR-085-trusted-local-openai-smoke-path-boundary.md`
- `branespace/app/cli/main.py`
- `plugins/provider.ollama/plugin.json`
- `plugins/provider.ollama/ollama_provider.py`

## Scope

Implement:

- ADR-087 documenting the trusted local Ollama manual live smoke path.
- Verification that the ADR recipe uses the current CLI command names and ids.

Do not implement:

- a `branespace smoke ollama` command;
- runtime code changes;
- CLI command changes;
- tests;
- architecture guards;
- HTTP or Web Shell behavior;
- Ollama daemon management;
- model pull, tag listing, model catalog, defaults, routing, ranking, fallback, or provider default selection;
- chat, conversation, message, assistant, memory, agent, artifact, streaming, tool, multimodal, embedding, or search behavior.

## File Structure

Create:

- `docs/adr/ADR-087-trusted-local-ollama-manual-smoke-path-boundary.md`
  - Accepted decision record for the docs-only manual live Ollama smoke path boundary.

Do not modify:

- `branespace/**`
- `plugins/**`
- `shell/**`
- `tests/**`
- `pyproject.toml`
- migrations
- existing ADRs/specs/plans

## Constants

Use these exact ids:

```text
caller plugin id: ai.branespace.core.local_model_caller
provider plugin id: ai.branespace.provider.ollama
provider id: ai.branespace.provider.ollama.local
connection type id: ai.branespace.provider.ollama.connection.runtime
provider class: local_runtime
data egress class: local_process
default local API root: http://localhost:11434/api
```

The model id must remain an operator-supplied placeholder:

```text
<ollama-model-id>
```

Do not declare a default model.

## Task 1: ADR-087 Manual Smoke Boundary

**Files:**

- Create: `docs/adr/ADR-087-trusted-local-ollama-manual-smoke-path-boundary.md`

- [ ] **Step 1: Verify ADR-087 is absent**

Run:

```bash
test ! -f docs/adr/ADR-087-trusted-local-ollama-manual-smoke-path-boundary.md
```

Expected: exit code `0`.

- [ ] **Step 2: Verify current CLI command surface**

Run:

```bash
rg -n "connections_onboard_parser|model_inference_invoke_parser|model_inference_authority_grant_parser|plugins_install_parser|plugins_enable_parser|plugins_activate_parser" branespace/app/cli/main.py
```

Expected: output includes the parser definitions for:

```text
plugins install
plugins enable
plugins activate
connections onboard
model-inference authority grant
model-inference invoke
```

- [ ] **Step 3: Add ADR-087**

Create `docs/adr/ADR-087-trusted-local-ollama-manual-smoke-path-boundary.md`:

```markdown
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

The local operator sequence is:

```bash
branespace init

branespace plugins install ai.branespace.core.local_model_caller
branespace plugins enable ai.branespace.core.local_model_caller
branespace plugins activate ai.branespace.core.local_model_caller

branespace plugins install ai.branespace.provider.ollama
branespace plugins enable ai.branespace.provider.ollama
branespace plugins activate ai.branespace.provider.ollama

branespace connections onboard \
  --connection-type-id ai.branespace.provider.ollama.connection.runtime \
  --display-name "Local Ollama" \
  --settings-json '{"base_url":"http://localhost:11434"}' \
  --set-default

branespace model-inference authority grant \
  --caller-plugin-id ai.branespace.core.local_model_caller \
  --provider-id ai.branespace.provider.ollama.local \
  --model-id <ollama-model-id>

branespace model-inference invoke \
  --caller-plugin-id ai.branespace.core.local_model_caller \
  --provider-id ai.branespace.provider.ollama.local \
  --model-id <ollama-model-id> \
  --input-text "Reply with one short sentence from local Ollama."
```

The connection settings may omit `base_url` to use the provider default:

```bash
branespace connections onboard \
  --connection-type-id ai.branespace.provider.ollama.connection.runtime \
  --display-name "Local Ollama" \
  --settings-json '{}' \
  --set-default
```

The connection settings may include provider-owned generation defaults:

```bash
branespace connections onboard \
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

The next step after this ADR may be to run the manual smoke on a host with
Ollama and record observations. Running that smoke remains optional and
outside the required automated suite.
```

- [ ] **Step 4: Verify ADR-087 formatting and stale wording**

Run:

```bash
git diff --check -- docs/adr/ADR-087-trusted-local-ollama-manual-smoke-path-boundary.md
rg -n "Draft for review|proposed ADR-087|If ADR-087 is accepted|after approval|Next Step After Approval" docs/adr/ADR-087-trusted-local-ollama-manual-smoke-path-boundary.md
```

Expected:

- `git diff --check` exits `0` with no output.
- `rg` exits `1` with no matches.

- [ ] **Step 5: Commit ADR-087**

Run:

```bash
git add docs/adr/ADR-087-trusted-local-ollama-manual-smoke-path-boundary.md
git commit -m "Accept trusted local Ollama manual smoke boundary"
```

Expected: commit succeeds.

## Final Verification

After Task 1 is complete, run:

```bash
git status --short --branch
git log --oneline -5
git diff --check HEAD~1..HEAD
rg -n "Draft for review|proposed ADR-087|If ADR-087 is accepted|after approval|Next Step After Approval" docs/adr/ADR-087-trusted-local-ollama-manual-smoke-path-boundary.md
```

Expected:

- branch is `main`;
- worktree is clean;
- latest commit is `Accept trusted local Ollama manual smoke boundary`;
- diff check is clean;
- stale wording scan has no matches and exits `1`.

## Execution Notes

- Use `superpowers:subagent-driven-development` if executing with agents.
- This is docs-only. Do not add or modify runtime code, CLI code, tests, plugin manifests, migrations, or Web Shell files.
- If the current CLI command surface differs from the ADR recipe, stop and report the mismatch instead of changing code.
- Do not run a live Ollama smoke as part of this plan.
