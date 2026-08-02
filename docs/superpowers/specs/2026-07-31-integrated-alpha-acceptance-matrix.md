# Integrated-Alpha Acceptance Matrix

Date: 2026-07-31; Sub-goal 2 evidence updated 2026-08-01

Status: Point-in-time acceptance audit with a later implementation delta;
non-authoritative

Purpose: Record the integrated-alpha conformance snapshot at the exact
worktree evidence coordinate below and narrowly track the later private
ADR-123 computer-delegation implementation delta without turning it into a
release coordinate.

Authority: This matrix is non-authoritative acceptance and release evidence.
It does not accept, amend, supersede, or reject architecture; authorize
implementation or production; make a plugin eligible; or replace any gate in
an Accepted ADR or exact companion. Accepted ADRs and their exact normative
companions govern on conflict.

Governing decisions: ADR-004, ADR-005, ADR-016, ADR-040, ADR-042, ADR-097,
ADR-117, ADR-118, ADR-121, ADR-122, and ADR-123.

Implementation plan:
`docs/superpowers/plans/2026-07-26-alpha-repository-stabilization.md`.

## Question

Can the current repository run the intended first alpha with:

- OpenAI or Ollama model inference;
- a production sequential agentic engine;
- optional Memory recall and observation backed by a Memory-owned vector
  database;
- delegated local-computer execution;
- plugin management; and
- equivalent user workflows through the CLI and local HTTP/Web Shell boundary?

## Executive Result

No. The repository substrate is extensively verified and the real Ollama
model-provider slice works through the CLI, but the complete four-plugin alpha
does not yet exist.

The combined baseline and Sub-goal 2 worktree evidence proves:

- a 4,557-test behavior-preserving refactor baseline;
- explicit fast, extended, and opt-in live test lanes;
- real OpenAI and Ollama `model.infer` and `model.embed` provider runtimes;
- a live local Ollama embedding invocation;
- a live local Ollama inference through the trusted CLI path;
- one-time Web Shell authority handoff over HTTP;
- live Ollama model discovery through authenticated HTTP;
- a real private one-use ADR-123 initial challenge and exact
  controlling-terminal consent path;
- private Run-delegated and per-operation computer approval with atomic T1/T2,
  shared locking/quarantine, cancellation, and non-resuming inspection; and
- an external Agentic Engine `0.3.0` source-candidate proof of three ordered
  computer -> model -> computer Moves through the exact clean-exec handler.

The current worktree does not ship:

- a publicly eligible ADR-123 sequential agent provider or initiation surface;
- a production Memory strategy/provider with its own private vector database;
- a production local-computer resource provider;
- a public sequential CLI, HTTP, or trusted Web Shell approval workflow;
- HTTP plugin install, enable, disable, or activate commands; or
- the Web Shell approval composition needed for high-risk computer execution.

Contract packages, host orchestration, state machines, test fixtures, and
private conformance proofs are not counted as publicly eligible, shipped
provider workflows.

## Evidence Coordinate

The exact table below remains the original 2026-07-31 dirty-refactor evidence
coordinate, not a release pin. The Sub-goal 2 statements are a later Core plus
external-candidate worktree delta; this matrix deliberately does not convert
that mutable evidence into release authority.

| Coordinate | Value |
| --- | --- |
| Repository | `branespace` |
| Branch | `codex/test-only-dynamic-agent-callback-proof` |
| Base `HEAD` | `80650773769e4b367f6c9ada36af92c291d96e4c` |
| Worktree state | Dirty refactor tree; 886 `git status --short` path entries at this evidence freeze |
| Test modules | 421 explicit modules |
| Test identities | 4,557 |
| Test-ID SHA-256 | `3ba1ae0bfefd590cbf0847d8b400f6a158624104a6ee42cfe2693e02c31371ce` |
| Module-map SHA-256 | `4cd3518fc3e04274d02b4a99263385e1fadbc97e73b881050a3f926262f92b7f` |

The worktree must receive a clean commit and a fresh complete verification run
before any of these coordinates can become an alpha release pin.

## Verification Baseline

| Gate | Current evidence | Result |
| --- | --- | --- |
| Complete regression | 4,557 tests in 2,541.627 seconds; three expected skips; zero failures and zero errors | Pass |
| Frozen Memory matrix | 1,055 tests in 1,608.185 seconds; canonical SHA-256 `97ad0c2e2be105b4b2abd06dd271c71dc0de45ab77c289f450528a94bf14b0b6`; zero skips, failures, or errors | Pass |
| Fast lane | 1,177 tests; SHA-256 `6600f5b71a4239ab141d13d846445908085e7ea9327800e8868551b282562abc` | Pass |
| Extended lane | 3,379 tests; SHA-256 `7ca2ec0d4e118139906ea76c19aa106f6cc7876d9773a8f5b49956e1e3337f8d` | Pass |
| Architecture lane | 350 tests; SHA-256 `4871e06c9d96a4f06e13b106e6cf9fa44f7d04d38a78933af0b582b9586582a2` | Pass |
| Tier manifest | Exact discovery of all 4,557 tests across 421 modules | Pass |
| Repository architecture guard | 1,402 governed source files, 310 Python packages, 77 warnings, zero errors | Pass with an empty exception ledger |
| Repository lint and format | Repository-wide Ruff and format checks after the last structural cut | Pass |
| Diff integrity | `git diff --check` after the last structural cut | Pass |
| ADR reduction review | No Accepted ADR proved safely redundant; no authority removed | Complete with no deletion |
| Test reduction review | No duplicate test proved safely removable; shared fixtures moved to support owners instead | Complete with no deletion |

The approved coordinated Memory cut removed the final sixteen
architecture-ledger entries: one package-fanout entry, six production files,
and nine dependent test files. The ledger is now empty. All 4,557 test
identities and their canonical digest remain exact, every governed handwritten
Python file is at most 1,000 physical lines, and the three removed legacy
Memory package paths are absent and non-importable.

The exact backend reproduction gates are:

```bash
.venv/bin/python -B -m unittest discover -s tests -t . -v
.venv/bin/python -B tools/test_tiers.py validate
.venv/bin/python -B tools/test_tiers.py run fast
.venv/bin/python -B tools/architecture_guard.py --check
.venv/bin/python -B -m unittest \
  tests.architecture.repository.test_project_metadata \
  tests.architecture.repository.test_accepted_runtime_contract_adrs \
  tests.architecture.repository.test_repository_architecture_policy -v
.venv/bin/ruff check .
.venv/bin/ruff format --check .
git diff --check
```

`git diff --check` proves patch whitespace integrity; it does not prove a clean
worktree.

## Shipped Runtime Inventory

### Product provider runtimes

| Plugin | Runtime entrypoint | Provided capabilities | Classification |
| --- | --- | --- | --- |
| `ai.branespace.provider.openai` | `openai_provider:register` | `model.infer`, `model.embed` | Shipped product provider |
| `ai.branespace.provider.ollama` | `ollama_provider:register` | `model.infer`, `model.embed` | Shipped product provider |

The repository also contains runtime-enabled `system.*` probes. They are
substrate diagnostics and test fixtures, not alpha product providers.

### Contract-only or source-only plugins

| Plugin | What it owns now | What it does not provide |
| --- | --- | --- |
| `ai.branespace.core.models` | Model contract packages and schemas | No runtime entrypoint or provider |
| `ai.branespace.core.local_model_caller` | A trusted source caller identity | No runtime handler |
| `ai.branespace.core.agent_runtime` | Agent relations and event vocabulary | No runtime entrypoint or `agent.run` provider |
| `ai.branespace.core.memory` | `memory.recall.v1`, `memory.observe.v1`, and `memory.revectorize.v1` contracts | No Memory strategy, handler, private database, or capability provider |
| `ai.branespace.core.computer_resources` | POSIX and Windows trusted-host computer execution contract packages | No concrete resource, process handler, or capability provider |

The distinction matters: installing a contract steward does not install an
implementation of the capability.

The separately maintained external `ai.branespace.core.agentic_engine` `0.3.0`
source candidate now implements the exact worker-only sequential identity and
has a current-Core private computer -> model -> computer proof. It remains
outside this Core runtime inventory, and neither that source proof nor this
matrix grants public-route, provider-eligibility, or release authority.

## Alpha Acceptance Matrix

States:

- **Pass**: exercised through a real shipped runtime or exact repository-wide
  verification gate.
- **Partial**: only part of the named product or surface behavior is available.
- **Host-only**: Core contracts and mediation exist, but no production provider
  completes the vertical slice.
- **Missing**: the product runtime or surface required by the intended alpha is
  absent.
- **Externally gated**: the implementation exists, but the current evidence
  requires an external credential, service, or operating-system host.
- **Intentional boundary**: absence is an existing design constraint rather
  than a malfunction.

| Alpha capability | CLI | HTTP/Web Shell | Current state | Exact finding |
| --- | --- | --- | --- | --- |
| Plugin source discovery | Available | Read endpoints available | **Pass** | A fresh node discovered 20 valid manifests with zero invalid manifests or conflicts. |
| Plugin install/enable/disable | Available | No mutation endpoints | **Missing on HTTP** | HTTP exposes plugin inspection and settings operations, but not lifecycle mutation. |
| Plugin activation | Available | No activation endpoint | **Partial** | Ollama and the declarative local caller activated. Standalone activation of contract-only `core.models` was blocked because activation requires a non-empty entrypoint; the user-facing lifecycle must distinguish inert source contracts from runnable plugins coherently. |
| Plugin settings | Available | GET/PUT available | **Pass for existing schemas** | There is no production Memory provider whose model selector, optional-use setting, or revectorization action can yet be configured. |
| OpenAI inference runtime | Available | Provider metadata/read plumbing available | **Externally gated live** | Hermetic suite is green. A live call was not run because it requires an OpenAI API key and current external model availability. |
| OpenAI embedding runtime | Available through host operations | Provider metadata/read plumbing available | **Externally gated live** | Real provider implementation exists; no live credentialed run belongs in this local evidence. |
| Ollama inference runtime | Live | Provider discovery is live | **Pass for provider slice** | `qwen3.6:latest` returned exactly `branespace-live-ok` through the trusted CLI invocation path. |
| Ollama embedding runtime | Live opt-in test | Provider discovery is live | **Pass** | `qwen3-embedding:0.6b` live smoke passed in 2.141 seconds. |
| Authenticated HTTP provider discovery | CLI equivalent available | Live | **Pass** | One-time handoff redemption followed by `GET /api/v1/model-provider-options/ai.branespace.provider.ollama.local` returned `200`, state `ready`, and the live inference-model list. |
| Direct generic HTTP `model.infer` | CLI direct command works | Deliberately denied | **Intentional boundary** | `POST /api/v1/capability-invocations` returned `command_denied`: model inference is not available through the generic local HTTP capability surface. No dedicated `model.infer` HTTP route is wired; architecture coverage proves the generic denial. |
| Single-move model-only agent host | CLI command exists | `POST /api/v1/agent-runs` exists | **Host-only** | Core can bind and supervise this profile in tests, but no production `agent.run` provider ships in the repository. |
| Memory-aware single-move agent host | CLI command exists | `POST /api/v1/agent-runs/memory-aware` exists | **Host-only** | Host composition is tested; no production agent provider and no production Memory provider complete it. |
| ADR-123 sequential agent engine | Private application path; no public command | Not exposed | **Partial** | The external `0.3.0` source candidate and exact clean-exec Core proof exercise the worker-only profile, including a three-Move computer -> model -> computer strategy. They are not a publicly eligible or shipped workflow. |
| Optional Memory use per engine/profile | Private profile proof only | Not exposed | **Partial** | The engine candidate retains the explicit optional Memory mode and one-shot Recall behavior, but no production Memory provider completes the product composition. |
| Memory recall and observation | Host contracts and agent composition exist | No standalone recall/observe product routes | **Host-only** | The memory-aware agent route composes the host path in tests, but there is no provider-owned retention strategy, vector search implementation, or private Memory database runtime. |
| Memory embedding-model selection | No production Memory setting | No production Memory setting | **Missing** | Model-provider option discovery exists, but no Memory plugin consumes it as its configurable embedding binding. |
| Memory revectorization | CLI host command exists | HTTP host operations exist | **Host-only** | Revectorization custody and host orchestration are tested; there is no production Memory corpus/provider to migrate. |
| Direct computer execution | CLI host flow exists | Challenge/execution/read routes exist | **Host-only** | The trusted-host contract and supervisor machinery exist, but no concrete local-computer resource provider ships. |
| Agent-to-computer delegation | Private exact application proof | Not exposed | **Partial** | The exact external handler now completes computer -> model -> computer through Core-owned predicate admission, two permanent allowances, T1/T2 provenance, and deferred one-shot result delivery. The proof uses controlled provider evidence and is not a public production flow. |
| High-risk computer approval | Private initial and per-operation controlling-terminal ceremonies | No browser approval command | **Partial; missing for Web Shell alpha** | The private application path proves exact `run <fingerprint>` and `execute <fingerprint>` consent with no lifecycle/effect before consumption. Public sequential CLI composition and the host-owned Web presenter session/proof remain absent. |
| Full four-plugin CLI smoke | Not executable | N/A | **Missing** | Model inference is the only real product-provider slice among the required four roles. |
| Full four-plugin HTTP smoke | N/A | Not executable | **Missing** | The agent, Memory, computer provider, lifecycle mutation, and browser approval gaps prevent the intended Web Shell path. |
| Frontend integration | N/A | No frontend baseline pinned or run in this audit | **Externally gated** | This backend worktree proves the handoff and HTTP boundary only; the separate Web Shell integration needs its own exact commit and build/interaction evidence. |

## Live Evidence

### Ollama inventory observed on this host

The host had these relevant local artifacts installed during the audit:

- inference: `qwen3.6:27b`, `qwen3.6:latest`, and `gemma4:latest`;
- embeddings: `nomic-embed-text-v2-moe:latest`,
  `qwen3-embedding:0.6b`, `qwen3-embedding:4b`, and
  `qwen3-embedding:latest`.

The authenticated HTTP model-options response correctly limited the
`model.infer` result to the three inference models.

### Live embedding command

```bash
BRANESPACE_LIVE_OLLAMA=1 .venv/bin/python -B -m unittest -q \
  tests.integration.models.providers.test_ollama_embedding_provider_runtime.OllamaEmbeddingLiveSmokeTests.test_qwen3_embedding_0_6b
```

Result: one test passed in 2.141 seconds.

### Reproducible CLI inference slice

The following is the currently working provider-only smoke path. `<home>` must
be a fresh local Branespace home.

```bash
.venv/bin/python -B -m branespace init --home <home>

.venv/bin/python -B -m branespace plugins install \
  --home <home> --plugin-source-root plugins \
  ai.branespace.core.models
.venv/bin/python -B -m branespace plugins enable \
  --home <home> ai.branespace.core.models

.venv/bin/python -B -m branespace plugins install \
  --home <home> --plugin-source-root plugins \
  ai.branespace.core.local_model_caller
.venv/bin/python -B -m branespace plugins enable \
  --home <home> ai.branespace.core.local_model_caller
.venv/bin/python -B -m branespace plugins activate \
  --home <home> --plugin-source-root plugins \
  ai.branespace.core.local_model_caller

.venv/bin/python -B -m branespace plugins install \
  --home <home> --plugin-source-root plugins \
  ai.branespace.provider.ollama
.venv/bin/python -B -m branespace plugins enable \
  --home <home> ai.branespace.provider.ollama
.venv/bin/python -B -m branespace plugins activate \
  --home <home> --plugin-source-root plugins \
  ai.branespace.provider.ollama

.venv/bin/python -B -m branespace connections onboard \
  --home <home> --plugin-source-root plugins \
  --connection-type-id ai.branespace.provider.ollama.connection.runtime \
  --display-name "Local Ollama" \
  --settings-json '{"base_url":"http://127.0.0.1:11434/api"}' \
  --set-default

.venv/bin/python -B -m branespace model-inference authority grant \
  --home <home> --plugin-source-root plugins \
  --caller-plugin-id ai.branespace.core.local_model_caller \
  --provider-id ai.branespace.provider.ollama.local \
  --model-id qwen3.6:latest

.venv/bin/python -B -m branespace model-inference invoke \
  --home <home> --plugin-source-root plugins \
  --caller-plugin-id ai.branespace.core.local_model_caller \
  --provider-id ai.branespace.provider.ollama.local \
  --model-id qwen3.6:latest \
  --input-text "Reply with exactly: branespace-live-ok"
```

The audited run succeeded, recorded a durable capability trace, and returned
exactly:

```text
branespace-live-ok
```

`core.models` is installed and enabled in this recipe so its source contract
package is present in lifecycle state. Do not add a standalone activation step
to the recipe until the contract-steward activation inconsistency is resolved.

### Authenticated HTTP provider-discovery slice

The audited HTTP proof used:

```bash
.venv/bin/python -m branespace serve \
  --home <home> \
  --plugin-source-root plugins \
  --host 127.0.0.1 \
  --port 8773 \
  --shell-url http://127.0.0.1:3000/
```

The client:

1. took the one-time `branespace_handoff` code from the URL fragment;
2. redeemed it with `POST /api/v1/shell/authority-handoff`;
3. kept the returned bearer authority in memory only; and
4. requested
   `GET /api/v1/model-provider-options/ai.branespace.provider.ollama.local`.

The result was HTTP `200`, state `ready`, provider
`ai.branespace.provider.ollama.local`, capability `model.infer`, and model IDs
`gemma4:latest`, `qwen3.6:27b`, and `qwen3.6:latest`.

No handoff code or authority token is retained in this record.

## Required Work Before Integrated Alpha

The remaining product work should be closed in this order:

1. Graduate the external Agentic Engine `0.3.0` source candidate from private
   exact-source proof to publicly eligible release evidence under the complete
   ADR-123 matrix; do not treat its source, sidecar, or test proof as authority.
2. Ship a production Memory plugin implementing `memory.recall` and
   `memory.observe`, provider-owned vector storage, configurable embedding
   binding, vector-space invariants, and revectorization.
3. Ship at least one real OS-aware local-computer provider and prove the
   Windows, macOS, and Linux provider/host matrix required for the intended
   v1 scope.
4. Add HTTP plugin lifecycle commands with the same lifecycle and authority
   semantics as the CLI.
5. Expose the already-private trusted sequential coordinator through its
   accepted public CLI workflow and add the Web Shell-compatible high-risk
   presenter session/proof path without allowing HTTP request fields to
   self-approve computer execution.
6. Make the contract-only lifecycle explicit and coherent in CLI/HTTP/GUI:
   inert source stewards must not look like runnable plugins that merely failed
   activation.
7. Add production-to-production CLI and HTTP acceptance tests for the exact
   model + agent + optional Memory + computer composition.
8. Run credentialed OpenAI live inference and embedding smokes as an
   explicitly opted-in external gate.

These are feature-completion tasks. They must not be hidden inside the
behavior-preserving repository refactor.

## Memory Structural Cut Result

The repository-local structural portion of the stabilization goal is complete:

1. the reviewed Memory production graph is divided into seven bounded
   subagendas;
2. all nine dependent oversized test files are split without changing a test
   identity;
3. the final sixteen exception-ledger entries are removed without replacement;
4. the frozen 1,055-test Memory matrix, 350-test architecture lane, 1,177-test
   fast lane, and complete 4,557-test regression pass;
5. repository-wide Ruff, formatting, compilation, diff integrity, tier
   validation, and architecture policy pass; and
6. no legacy compatibility package, forwarding initializer, runtime class
   assembly, or duplicate custody identity remains.

A clean commit and a fresh verification run from that immutable commit are
still required before this dirty worktree can become an alpha release pin.
That release-baseline step was not performed because no commit was requested.

The accurate statement is now:

> The private ADR-123 computer-capable host/engine proof and real
> model-provider slice now exist; the publicly eligible integrated four-plugin
> alpha remains unfinished.
