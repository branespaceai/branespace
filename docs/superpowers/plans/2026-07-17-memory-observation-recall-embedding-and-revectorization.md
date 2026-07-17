# Memory Observation, Recall, Embedding, And Revectorization Implementation Plan

Date: 2026-07-17

Status: approved implementation sequence; non-authoritative supporting work

Purpose: define the test-first, cross-repository path to a working Memory PoC
with embeddings, settings, agent consumption, private storage, revectorization,
CLI, and HTTP.

Authority: Accepted ADR-121 and its reciprocal amendments govern. This plan
sequences implementation but allocates no identity and cannot override the
Accepted ADR corpus.

Design input:
`docs/superpowers/specs/2026-07-17-memory-observation-recall-embedding-and-revectorization-boundary-design.md`

Direct governing ADRs: ADR-002, ADR-003, ADR-004, ADR-005, ADR-006, ADR-008,
ADR-013, ADR-016, ADR-023, ADR-028, ADR-034, ADR-040, ADR-064, ADR-071,
ADR-074, ADR-079, ADR-081, ADR-088, ADR-095, ADR-097, ADR-103, ADR-105,
ADR-115, ADR-116, ADR-117, ADR-118, and ADR-121.

## Goal

Deliver a production-shaped first Memory plugin that:

- observes accepted prompts and uses an exact configured inference model to
  retain or decline;
- embeds retained propositions through exact configured OpenAI or Ollama
  providers;
- recalls by same-space cosine similarity from its own SQLite database;
- contributes attributed context to a Memory-aware agentic-engine profile;
- supports zero, one, or many selected Memory plugins without Core semantic
  merging;
- exposes validated settings, dynamic model choices, and a typed
  revectorization action;
- revectorizes through a durable restart-resumable Job and atomic shadow
  generation;
- works through CLI and authenticated/idempotent HTTP over the same application
  services; and
- passes local Ollama and authorized OpenAI live gates.

The plan does not promote the test-only dynamic multi-Move agent path, implement
computer execution, or create generic action, scheduler, event-subscriber, or
vector-store systems.

## Exact Starting Baselines

Reverify these values and repository cleanliness immediately before Task 0:

```text
CORE_REPO=/Users/ivansivak/dev/projects/branespace
CORE_HEAD=91fd0ccb80cb141b62c3603a595a23d4dde89243

AGENTIC_REPO=/Users/ivansivak/dev/projects/branespace_plugins/agentic_engine
AGENTIC_HEAD=7858d5a7f24d17e314540c31a8f3136f1ba5d583

MEMORY_REPO=/Users/ivansivak/dev/projects/branespace_plugins/memory
MEMORY_HEAD=20156d461baf4eed1ee206d5c0fcd5f352ef8d97

COMPUTER_REPO=/Users/ivansivak/dev/projects/branespace_plugins/agentic_computer_resource_local
COMPUTER_HEAD=100ca0b1dc0a910e1248cd9a294c36f3c5d835f2
```

Do not modify or repin the computer-resource repository as an incidental part
of Memory implementation.

## Delivery Rules

Every task is a small reviewable commit boundary:

1. add focused red tests;
2. implement only enough production code to make them green;
3. run the focused suite;
4. run architecture/metadata tests when a boundary changes;
5. run Ruff lint and format checks for touched Python;
6. inspect the diff and content-leak sentinels; and
7. commit only the task's own scope.

Provider manifests must not advertise a capability before Core can safely load,
bind, authorize, validate, and invoke it.

External plugin commits must pin one exact clean Core commit. No repository is
left pointing at uncommitted or unaccepted authority.

## Task 0 — Close The Architecture Gate (completed 2026-07-17)

Repository: Core

Status: completed by the atomic ADR-121 acceptance and reciprocal-amendment
package. The checklist below remains the evidence definition for that gate.

Write and review the durable decision package before production code:

1. move ADR-120 from Proposed to Rejected and keep its historical premise
   intact;
2. propose one concise Memory decision covering observe/recall ownership,
   private corpus truth, vector-space identity, revectorization, and agent data
   flow;
3. apply bounded amendments to ADR-013, ADR-040, ADR-064, ADR-071, ADR-079,
   ADR-081, and ADR-116;
4. explicitly approve the deferral of a general uninstall mechanism while
   locking its private-data-removal semantics, or amend ADR-008 and add typed
   uninstall to this plan before implementation;
5. update the register, next eligible identity, current-corpus identity tests,
   proposal list, decision spine, reciprocal amendment metadata, and exact
   companion status at the correct proposal/acceptance stages; do not add a
   `LEGACY-MAP` row for retained ADR-120 or new ADR-121; and
6. keep schemas, routes, SQL, batch algorithms, model names, and test fixtures
   out of numbered ADR prose.

Tests:

- ADR identity reservation;
- proposal/register completeness;
- current-spine completeness;
- reciprocal amendment metadata;
- companion status/path checks; and
- full `tests.test_project_metadata`.

Gate: satisfied; production work proceeds only within the Accepted boundary.

## Task 1 — Add Inert Contract Packages

Repository: Core

Add contract source and golden artifacts for:

```text
model.embed.v1
memory.observe.v1
memory.recall.v1
memory.revectorize.v1
```

Likely source locations:

- extend `plugins/core.models/plugin.json` for `model.embed.v1`;
- add the `ai.branespace.core.memory` contract-only source package under the
  repo-local plugin catalog; and
- add typed domain DTO/validation modules under `branespace/kernel/domain`.

`model.embed.v1` must cover:

- ordered bounded text batches;
- exact requested model ID;
- `retrieval_query` and `retrieval_document` purpose;
- `base64-f32le` vectors;
- positive dimensions;
- exact response cardinality/order; and
- closed resolved vector-space metadata.

The Memory contracts must separate semantic prompt input from immutable
host-authored mediation context. They must not expose provider registries,
database paths, generic invokers, arbitrary action payloads, or lifecycle
mutators.

Tests first:

- canonical package/artifact digests;
- closed-schema acceptance/rejection vectors;
- maximum input/output bounds;
- malformed base64 and dimension mismatch;
- unknown fields and unsupported schema versions;
- capability-risk registration; and
- package install/activation inertness.

Gate: packages load as data and execute nothing.

## Task 2 — Implement Typed Embedding Authority And Invocation

Repository: Core

Add a sibling model-embedding path beside model inference:

- `branespace/kernel/domain/model_embedding.py`;
- a distinct `model.embed.authority_scope.v1`;
- embedding grant/admission services;
- `ModelEmbeddingProviderAuthorityDescriptor`;
- `declare_model_embedding_authority()`;
- `branespace/app/services/model_embedding/`;
- metadata-only embedding invocation facts; and
- typed dispatch that excludes the generic capability invocation path.

Do not generalize inference tuples or authority structures merely for
aesthetic symmetry if a small sibling implementation is safer.

Admission order:

```text
typed command/parent admission
-> exact caller/provider/model/vector-space/egress authority
-> closed request validation
-> metadata-only start fact
-> connection and secret resolution
-> provider call
-> strict vector validation
-> metadata-only terminal fact
```

Validation decodes every vector and rejects malformed length, NaN, infinity,
zero norm, wrong order/cardinality, unexpected dimensions, mixed fingerprints,
or unexpected model identity. Normalize defensively at the Memory boundary
only when the accepted fingerprint says that is the strategy.

Tests first:

- inference grants cannot authorize embedding;
- caller/provider/model/connection/egress isolation;
- denial before prompt or runtime disclosure;
- late revocation;
- malformed provider results;
- started/terminal effect truth;
- provider-attempt unknown outcomes;
- no input/vector/provider-body persistence; and
- generic CLI/HTTP bypass rejection.

Gate: one deterministic fixture provider passes the full typed path before real
provider manifests change.

## Task 3 — Add OpenAI Embeddings And Model Options

Repository: Core repo-local `provider.openai` plugin

Manifest:

- add a separate high-risk `model.embed.v1` capability;
- use provider ID `ai.branespace.provider.openai.embedding`;
- pin the exact contract artifact; and
- advertise embedding on the existing account connection without storing
  another secret.

Runtime:

- map to `POST /v1/embeddings`;
- reuse current API-key, organization, TLS, redirect, and sanitized-error
  controls;
- reconstruct indexed results into exact input order;
- emit `base64-f32le` contract vectors;
- expose a bounded provider-owned list of supported inference/embedding model
  options; and
- represent cloud vector-space revision honestly as provider-managed when no
  immutable weight digest exists.

Tests first:

- exact request mapping;
- indexed response reorder;
- missing/duplicate/out-of-range index;
- mixed dimension, non-finite value, redirect, timeout, and provider error;
- no secret/header/body leakage;
- catalog inertness and deterministic order; and
- connection/authority separation from inference.

Gate: mocked protocol suite passes. Live OpenAI use remains credential-gated
until the final acceptance task.

## Task 4 — Add Ollama Embeddings And Model Options

Repository: Core repo-local `provider.ollama` plugin

Manifest:

- add a separate high-risk `model.embed.v1` capability;
- use provider ID `ai.branespace.provider.ollama.embedding`; and
- pin the exact contract artifact.

Runtime:

- call loopback `POST /api/embed`;
- send exact model, ordered input, and `truncate: false`;
- preserve proxy bypass and loopback-only URL validation;
- use an embedding-specific cold-start timeout;
- translate finite uniform vectors to `base64-f32le`;
- list local models through bounded `/api/tags` and `/api/show` mapping;
  and
- report the resolved local model digest and dimensions.

Do not apply generation settings such as temperature or top-p.

Tests first:

- loopback and proxy protections;
- exact payload;
- batch order/count;
- malformed/non-finite/mixed-dimension response;
- digest drift;
- catalog availability and capability filtering; and
- sanitized timeout/failure.

Gate: mocked suite plus one live
`qwen3-embedding:0.6b` embedding with its current digest and 1024 dimensions.

## Task 5 — Operationalize Plugin Settings

Repository: Core

Keep manifest `settings_schema` inert as source declaration. Add a separate
transport-neutral `kernel.plugin_settings.replace` command that:

- resolves the exact activated plugin and schema artifact;
- accepts one complete replacement settings object;
- recursively rejects raw secret-like values;
- validates the existing closed schema subset;
- validates namespaced model-selector annotations against trusted provider
  options from `model.provider_options.v1` when available, using
  `plugin.settings.capability_model_options.v1`;
- commits one event and one settings projection transactionally;
- returns an immutable settings revision/snapshot; and
- never grants provider invocation.

Add read/list/replace adapters for CLI and authenticated HTTP over the same
service.

For Memory, validate:

```text
retention_target: exact model.infer provider/model
embedding_target: desired exact model.embed provider/model
```

A stale saved choice remains inspectable after provider disablement or drift.
No automatic fallback or rewrite occurs.

Tests first:

- closed object and unknown-key rejection;
- wrong types and schema drift;
- raw secrets;
- plugin namespace isolation;
- inactive/unavailable provider options;
- stale saved target;
- full replacement;
- authority and HTTP idempotency;
- CLI/HTTP result parity; and
- no inference/embedding effect, mutation, or unauthorized disclosure during
  catalog or save.

Gate: a Memory settings document can be saved and read using exact OpenAI or
Ollama targets without any Memory runtime code.

## Task 6 — Add Inert Settings Actions

Repository: Core

Amend manifest parsing and the settings-schema catalog for the accepted narrow
`settings_actions` contribution using `plugin.settings.action.v1`:

- stable action ID;
- bounded label/description;
- `plugin.settings` placement;
- exact operation-contract reference; and
- no executable path or opaque payload.

Expose a read-only settings-surface projection for CLI/HTTP/future GUI. Add one
trusted mapping from the recognized Memory action to
`kernel.memory_revectorizations.start`.

Do not create:

- a generic plugin action endpoint;
- plugin-chosen routes or command names;
- arbitrary handlers/callables;
- an action ledger separate from the Job;
- provider/risk overrides; or
- execution authority from discovery.

Tests first:

- manifest fail-closed vectors;
- duplicate action IDs;
- unrecognized operation contracts;
- inert activation;
- descriptor tampering;
- discovery without grants;
- generic-dispatch rejection; and
- exact typed-command mapping.

Gate: Memory's revectorization action is discoverable beside settings but
cannot execute until the typed command is independently admitted.

## Task 7 — Add Own-Plugin Private Database Facets

Repository: Core

Under ADR-121, promote the test-only Gate-A custody seam into production as
`memory.provider_database.transaction.v1`:

- provision and migrate the exact selected plugin's private SQLite database;
- expose operation-scoped read, write, and maintenance sessions;
- derive access from exact plugin/artifact/operation binding;
- enforce current lifecycle and migration state;
- revoke on handler return, failure, timeout, or runtime shutdown; and
- distinguish known commit, known rollback, and outcome unknown.

The data-layer adapter retains paths and SQLite connections. Runtime code sees
no path, raw connection, managed ledger, other plugin DB, `ATTACH`, extension
loading, unsafe pragma, or cross-thread/reentrant retained session.

Tests first:

- two-plugin own-only isolation;
- disabled and stale-artifact denial;
- read/write/maintenance mode separation;
- prohibited SQL/pragma/extension operations;
- transaction non-retention;
- callback revocation;
- commit failure and uncertain readback; and
- no path/SQL/content in diagnostics.

Gate: deterministic fixture plugins can commit/read only their own private
state through a fresh-process runtime load.

## Task 8 — Implement Core Memory Mediation

Repository: Core

Add contract-specific application services for:

- exact zero/one/many Memory provider binding;
- bounded sequential recall fan-out;
- provider-attributed volatile contribution handles;
- reveal revalidation;
- metadata-only selection lineage;
- post-terminal observation fan-out;
- narrow retention-inference and embedding callbacks; and
- per-provider private DB facets.

The operation plan seals the original input, causal exclusion, Memory set/order,
required/optional policy, recipient, downstream model flow, retention targets,
embedding targets, connections, grants, artifacts, and limits before any plugin
receives prompt content.

Core must not:

- discover providers from Memory code;
- normalize scores;
- choose relevant text;
- mutate a prompt;
- persist contribution text;
- invoke an unbound child model; or
- create a generic context-contribution framework.

Observation is attempted synchronously after the accepted owning operation
reaches a terminal state. This slice claims idempotent attempts, not durable
pre-dispatch delivery across process death.

Tests first:

- zero, one, and two Memory providers;
- deterministic order;
- required/optional failure and partial-result policy;
- nested dual-subject authority;
- exact Memory-to-agent-to-model data flow;
- reveal revocation;
- causal self-exclusion;
- observation after model success/failure but never pre-admission;
- persistence-denied omission;
- one observer failure independent of another; and
- Core database/log sentinel scans.

Gate: deterministic fixture Memory providers can recall and observe through the
typed services without production Memory strategy code.

## Task 9 — Build The External Memory Plugin

Repository: Memory

Use small internal commit boundaries.

### 9.1 Production scaffold

- real plugin manifest and runtime artifact;
- exact Core and contract pins;
- provider registrations for recall, observe, and revectorize;
- settings schema with the two model selectors;
- inert revectorization settings action; and
- private SQLite migrations.

### 9.2 Observation

- stable observation-key reservation;
- plugin-owned retain-or-decline extraction prompt/parser;
- exact bound retention-inference callback;
- exact effective document-embedding callback;
- immutable retained propositions;
- atomic proposition/vector/dedupe commit; and
- replay/conflict/outcome-unknown handling.

No deterministic production fallback and no raw prompt retention on decline.

### 9.3 Recall

- pin one active generation;
- exact query embedding;
- vector fingerprint equality;
- private float32 BLOB decode;
- brute-force cosine;
- bounded plugin-owned order;
- valid-empty result; and
- causal exclusion.

No FTS, lexical fallback, ANN, provider fallback, mixed generations, or score
normalization.

Private schema should minimally cover observations, memories/revisions,
embedding generations, vectors unique by generation/memory/revision,
mutation/high-water evidence, and revectorization actions.

Tests first in the external repository:

- manifest/sidecar/pin acceptance;
- retain, decline, malformed inference output;
- exact model-role separation;
- cosine fixtures with misleading lexical overlap;
- idempotency and transaction faults;
- same-space enforcement;
- two private DBs do not collide;
- no content leakage; and
- fresh-process recall.

Gate: the plugin passes its external suite against one exact clean Core pin
before agent integration.

## Task 10 — Add The Memory-Aware Agent Profile

Repositories: Core, then Agentic Engine

Core:

- add `agent.run.single_move.memory_aware.v1` with its exact
  `agent.run.memory_aware.binding.v1`,
  `agent.run.memory_aware.runtime_requirement.v1`, and
  `agent.run.memory_aware.authority_scope.v1`; do not reinterpret
  `agent.run.single_move.model_only.v1`;
- seal exact Memory, model, and agent roles before Job creation;
- expose frozen base-block registration;
- expose one zero-argument bound-recall callback;
- return attributed volatile item handles;
- accept a typed layout of base and selected Memory handles;
- mechanically resolve ordinary `model.infer` input; and
- link content-free recall/selection/model lineage through
  `kernel.agent.move.memory_selection.recorded` under `kernel.agent.runtime`
  to the one Move.

Agentic Engine:

- implement `agent.run.single_move.memory_aware.v1` against narrow callbacks;
- own layout, merge, quotas, deduplication, context/token policy, and final
  selection;
- keep model providers Memory-blind; and
- keep continuation, Move-limit, token/cost, time, and termination settings
  plugin-owned.

The host owns post-terminal observe dispatch over the exact original prompt;
the agent does not invent observe input.

Tests first:

- existing model-only behavior unchanged;
- no Memory bound;
- one and two Memory contributors;
- empty and optional-failed slots;
- invalid/stale/foreign handles;
- duplicate layout references;
- base frozen before reveal;
- model provider payload contains no Memory-specific metadata;
- callback revocation/reentrancy;
- Job/Run/Move/provenance closure; and
- more-than-eight-Move test fixture remains free of a Core ceiling.

Gate: external agentic acceptance passes against the exact Core pin, including
CLI/HTTP-neutral application-service invocation.

## Task 11 — Implement Durable Revectorization

Repositories: Core, then Memory

Core:

- add `kernel.memory_revectorizations.start` and
  `kernel.memory_revectorizations.cancel`;
- seal Memory plugin/corpus, current generation, desired target/settings
  revision, exact embedding binding, egress, and idempotency;
- persist one revocable Job-scoped authorization for only that sealed work,
  without retaining the initiating bearer;
- create exactly one `memory.revectorize.v1` Job using
  `memory.revectorize.job_metadata.v1` and host-authored
  `memory.revectorize.job_authorization.v1`;
- return `202` from HTTP;
- run one operation-specific server worker;
- allow CLI to enqueue and monitor;
- reconcile queued/running Jobs of this exact type on startup; and
- expose bounded status without text, vectors, item IDs, or provider bodies.

Memory:

- create one shadow generation per sealed action;
- enforce one building generation per corpus;
- batch missing current memory revisions;
- invoke models outside transactions;
- commit idempotent vector rows;
- catch up concurrent observations;
- hold a brief private cutover fence;
- verify exact per-revision coverage;
- atomically promote the complete generation;
- record promotion evidence for Core reconciliation; and
- retain old active data until in-flight recall is safe.

The desired setting remains Core state; the private active generation remains
effective state. A settings change during a running action creates conflict.

Tests use barriers and injected faults, never timing sleeps:

- same key/same request replay;
- same key/changed request conflict;
- same-target no-op;
- competing different targets;
- multiple batches;
- concurrent observation catch-up;
- recall old during build and new after promotion;
- wrong dimensions/fingerprint;
- provider denial/failure/revocation;
- local-only or unknown retained-item policy blocks cloud migration;
- database failure;
- crash before first batch, mid-build, after shadow completion, and after
  private promotion before Core completion;
- repeated external call after uncertain response without duplicate state;
- cancellation/cutover race reconciles a committed promotion as completion;
- old active generation preserved on failure; and
- no mixed-space query or cutover.

Gate: all restart probes pass from fresh interpreters. No generic scheduler,
lease platform, or exactly-once cost claim is introduced.

## Task 12 — Complete Typed CLI And HTTP Workflows

Repository: Core

Both adapters call the same transport-neutral services for:

- model options;
- Memory settings read/replace;
- Memory settings actions;
- Memory-aware agent run;
- revectorization start;
- Job/action status; and
- existing runtime/health inspection.

Do not add public raw observe/recall endpoints for this PoC.

HTTP requirements:

- host bearer verification before content/body interpretation;
- exact typed route and command admission;
- content-blind Memory-aware agent idempotency: first-key consumption, no
  goal/body digest, no duplicate provider call during bounded retention, honest
  post-expiry reuse, and conflict only on changed non-content selectors;
- bounded non-content idempotency for revectorization;
- `202` for queued revectorization;
- `Cache-Control: no-store` on every Memory-aware HTTP response;
- sanitized errors; and
- generic capability endpoint rejection.

CLI requirements:

- prompts from stdin rather than argv;
- exact provider/model/Memory bindings visible without content leakage;
- optional foreground monitoring of the revectorization Job; and
- the same outcome classifications as HTTP.

Gate: response semantics and durable effects match across CLI and HTTP.

## Task 13 — Cross-Repository Acceptance

Use a fresh isolated branespace home. Install and enable:

- OpenAI provider;
- Ollama provider;
- Agentic Engine;
- Memory.

The computer-resource repository currently has no production manifest and
remains an independent NO-GO boundary. After the Memory milestone, resume its
separately authorized installability/activation work before claiming the
broader all-plugin local test. Do not invent a placeholder install or relax its
authority to make this demo green.

### Live gate L1 — All local

1. configure an Ollama retention model;
2. configure `qwen3-embedding:0.6b`;
3. submit a unique fact through one CLI agent operation;
4. restart the node;
5. ask for the fact through authenticated HTTP; and
6. prove private retention, selected context lineage, and a Memory-blind model
   provider.

### Live gate L2 — Local revectorization

1. start migration from `qwen3-embedding:0.6b` to
   `qwen3-embedding:4b`;
2. inject one concurrent observation;
3. prove 1024-dimensional recall throughout building;
4. prove atomic promotion to the new 2560-dimensional generation;
5. restart; and
6. recall both old and concurrent memories without mixed vectors.

### Live gate L3 — OpenAI

1. install a temporary vault credential;
2. deny cloud egress and prove zero provider-visible corpus calls;
3. grant exact `text-embedding-3-small` and corpus-wide action authority;
4. run one observe/query path and one small local-to-OpenAI migration;
5. inspect metadata-only lineage and Core/log sentinels; and
6. remove the credential.

Formal success is exact delivery, lineage, private state, and invariants—not
one nondeterministic wording from the final model.

Final verification:

- full Core `unittest`;
- Ruff lint and format checks;
- Core architecture and ADR corpus tests;
- external Memory full suite against exact Core pin;
- external Agentic Engine full suite against exact Core pin;
- all fresh-process/restart probes;
- SQLite integrity for Core and every private DB; and
- sentinel scans across Core DB, private DB boundaries, logs, traces, errors,
  CLI, and HTTP.

## Task 14 — Pin And Evidence Choreography

Avoid circular evidence:

1. finish a clean Core functional commit `F`;
2. pin Memory and Agentic Engine to `F`;
3. pass both external suites and all live gates;
4. record bounded acceptance evidence in Core as commit `G`;
5. repin Memory and Agentic Engine to exact clean Core commit `G`; and
6. rerun their full external suites.

Do not repin the computer-resource repository unless its own governing task
explicitly authorizes that change.

## Stop Conditions

Stop and return to architecture review if implementation requires:

- Memory strategy, cosine ranking, extraction prompts, vector tables, or cost
  logic in Core;
- direct imports between plugins;
- provider discovery or a generic invoker inside Memory/Agentic Engine;
- prompt access merely because Memory is enabled;
- widening `model.infer.v1` into embeddings;
- a generic action payload or plugin route;
- a generic scheduler/worker/outbox for this one operation;
- persisting prompt, recalled text, vectors, provider bodies, or ordinary
  content hashes in Core;
- comparing different vector-space fingerprints;
- hidden local/cloud or model fallback;
- changing the existing model-only agent profile;
- production dynamic multi-Move promotion;
- a claim of hard sandboxing or exactly-once provider cost; or
- making computer execution a prerequisite.

## Definition Of Done

The goal is complete when:

- the durable decision package is Accepted and structurally valid;
- all four semantic contracts are packaged and exactly pinned;
- OpenAI and Ollama embed through distinct exact providers;
- Memory settings and actions work through CLI and HTTP;
- the external Memory plugin privately observes, retains/declines, embeds, and
  recalls with no lexical fallback;
- zero/one/two Memory provider paths pass;
- the agentic engine selects Memory contributions and the final model provider
  remains blind;
- revectorization survives restart and promotes one complete vector space
  atomically;
- local and OpenAI live gates pass;
- all repositories are clean and exactly pinned; and
- tests, lint, integrity, and leak scans are green.
