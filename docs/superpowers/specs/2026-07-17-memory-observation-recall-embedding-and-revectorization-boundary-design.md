# Memory Observation, Recall, Embedding, And Revectorization Boundary Design

Date: 2026-07-17

Status: completed pre-ADR analysis; not implementation authority

Purpose: preserve the reviewed design input that preceded the accepted Memory
decision and guides its production implementation.

Authority: this is non-authoritative supporting work. Accepted ADRs govern. It
does not accept, amend, reject, or supersede an ADR; allocate a public identity;
or authorize production code.

Direct governing ADRs: ADR-002, ADR-003, ADR-004, ADR-005, ADR-006, ADR-008,
ADR-013, ADR-016, ADR-023, ADR-028, ADR-034, ADR-040, ADR-064, ADR-071,
ADR-074, ADR-079, ADR-081, ADR-088, ADR-095, ADR-097, ADR-103, ADR-105,
ADR-115, ADR-116, ADR-117, ADR-118, and ADR-121.

ADR-120, now Rejected, is evaluated here but is not authority.

Implementation plan:
`docs/superpowers/plans/2026-07-17-memory-observation-recall-embedding-and-revectorization.md`

Historical predecessor:
`docs/superpowers/specs/2026-07-17-memory-observation-recall-and-context-contribution-boundary-design.md`

## 1. Outcome And Locked Scope

The next production milestone should deliver one complete, working Memory
vertical slice:

```text
accepted user input
|-- pull-based memory.recall --> agentic-engine selection --> model.infer
`-- post-terminal memory.observe --> retention inference --> model.embed --> private Memory DB

plugin settings --> desired embedding target
settings action --> durable memory.revectorize Job --> shadow generation --> atomic promotion
```

The slice includes:

- independently installable and activatable Memory, agentic-engine, OpenAI,
  and Ollama plugins;
- zero, one, or many activated Memory plugins;
- explicit per-operation binding of the Memory plugins that participate;
- plugin-owned `memory.observe` and `memory.recall` behavior;
- a sibling provider-neutral `model.embed` contract;
- OpenAI and Ollama embedding-provider implementations;
- model-assisted retain-or-decline and embedding-only cosine retrieval from day
  one;
- a Memory-private SQLite corpus and vector generations;
- schema-validated plugin settings with independently selected retention and
  embedding targets;
- host-mediated dynamic model choices suitable for a future dropdown;
- inert actions displayed beside plugin settings;
- a typed, durable, restart-resumable revectorization action;
- a distinct Memory-aware agent profile without changing the existing
  model-only profile;
- real CLI and authenticated HTTP journeys over the same application services;
  and
- local Ollama and authorized OpenAI live evidence.

This is no longer a lexical, deterministic-retention, read-only, or test-only
Memory proof. There is no FTS or lexical fallback.

The broader all-plugin local test remains the product target. The current
computer-resource repository has no production plugin manifest, so its
installability/activation remains the next separately governed milestone rather
than a hidden prerequisite or claim of this Memory slice.

## 2. Verified Baselines

The analysis was refreshed against these clean repository states:

```text
Core repository
  branch: codex/test-only-dynamic-agent-callback-proof
  HEAD:   91fd0ccb80cb141b62c3603a595a23d4dde89243

Agentic-engine repository
  branch: codex/test-only-dynamic-agent-callback-proof
  HEAD:   7858d5a7f24d17e314540c31a8f3136f1ba5d583

Memory repository
  branch: main
  HEAD:   20156d461baf4eed1ee206d5c0fcd5f352ef8d97

Local computer-resource repository
  branch: main
  HEAD:   100ca0b1dc0a910e1248cd9a294c36f3c5d835f2
```

Those hashes are evidence baselines, not architecture authority. The external
Memory and computer-resource pins remain historical until deliberately updated.

The current Core facts that force this design are:

- `model.infer.v1` is text inference only;
- the closed capability-schema dialect does not admit floating-point JSON
  numbers;
- OpenAI and Ollama currently register inference providers only;
- plugin `settings_schema` is inert and ordinary settings writes are not
  validated against it;
- there is no first-class settings-action contribution;
- runtime providers receive no own-private-database facet;
- Jobs are durable state machines but Core has no generic lease, worker,
  checkpoint, or recovery scheduler;
- the current production agent profile is
  `agent.run.single_move.model_only.v1`; and
- the repeated model-callback proof remains test-only and is not required for
  this one-model-call Memory profile.

Provider-protocol assumptions were checked against the official
[OpenAI embeddings API](https://developers.openai.com/api/reference/resources/embeddings/methods/create),
[Ollama embed API](https://docs.ollama.com/api/embed),
[Ollama model list](https://docs.ollama.com/api/tags), and
[Ollama model-details API](https://docs.ollama.com/api-reference/show-model-details).

## 3. ADR Admission And Disposition

### 3.1 ADR-120

ADR-120 has moved from Proposed to Rejected before production implementation.

Its premise is a Core-canonical `memory.materialize` /
`memory.project` workflow with provider-private state as a projection. The
agreed premise is plugin-private Memory truth exposed through
`memory.observe` and `memory.recall`. ADR-120 also explicitly excludes the
models, retrieval, agent integration, HTTP, rebuild, worker, and recovery work
that now constitutes the goal.

Rewriting ADR-120 into its opposite would destroy the historical record.
Because it was Proposed, Rejected was the lawful disposition; it could not be
Superseded.

### 3.2 Accepted Memory decision

The Memory ownership decision passed the ADR admission gate. ADR-121 now
records the Accepted decision:

> Plugin-Owned Memory Observation, Recall, Private Corpus, And Vector-Space
> Boundary

It is independently durable because it decides:

- whether private Memory can be authoritative within one plugin service;
- the observe/recall ownership split;
- the data-flow boundary from Memory through an agent to a model;
- exact vector-space identity and revectorization;
- private corpus custody; and
- which metadata Core may retain.

ADR-121 and its reciprocal amendments are architecture authority. This design
remains non-authoritative supporting input.

### 3.3 Bounded amendments applied instead of more new ADRs

The remaining changes belong in existing governing decisions:

| Existing decision | Accepted bounded change |
| --- | --- |
| ADR-013 | Permit a provider-private Memory corpus to be authoritative only within that plugin's typed service, while remaining non-shared and non-portable |
| ADR-040 | Add typed Memory/settings/revectorization HTTP commands and exclude `model.embed` and Memory effects from generic invocation |
| ADR-064 | Admit a narrow inert `settings_actions` manifest family and namespaced dynamic-options annotations |
| ADR-071 | Add the sibling `model.embed.v1` boundary and a bounded provider-owned model-options facet without changing `model.infer.v1` |
| ADR-079 | Add exact embedding/vector-space/egress authority and metadata-only embedding facts |
| ADR-081 | Permit separate OpenAI and Ollama embedding providers and provider-owned model catalog translation |
| ADR-116 | Add a distinct Memory-aware agent profile while preserving the existing model-only profile |
| ADR-008 | Amend only if a general uninstall operation is actually implemented in this milestone |

ADR-034 needs amendment only if implementation changes generic Job semantics.
The preferred design uses the existing Job lifecycle plus Memory-specific
private progress and an operation-specific runner.

## 4. Permanent Ownership

| Concern | Owner |
| --- | --- |
| Generic events, capabilities, policies, Jobs, lifecycle, binding, authority, and metadata-only audit | Kernel and kernel services |
| Runtime composition, exact operation plans, callback lifetime, mechanical fan-out, and CLI/HTTP-neutral coordination | Application services |
| Retain/decline semantics, extraction prompt, chunking, corpus schema, cosine ranking, thresholds, and vector generations | Memory plugin |
| Provider protocol, supported-model translation, batching details, timeouts, and provider diagnostics | OpenAI or Ollama plugin |
| Context selection, merge, deduplication, layout, token/cost policy, continuation, and termination | Agentic-engine plugin |
| Memory text, embeddings, private checkpoints, and effective vector generation | Selected Memory plugin's private SQLite database |
| Stored desired configuration | Core settings projection, validated against the activated plugin schema |
| Secrets | Vault/connection machinery, never settings |

Core does not own Memory semantics, embedding selection, cosine search,
extraction prompts, model costs, token budgets, Move limits, or revectorization
batch policy.

The number of Moves remains plugin-owned policy. No fixed default or Core
budget is introduced by this milestone.

## 5. End-To-End Runtime

The first production journey is:

```text
1. trusted CLI or authenticated HTTP submits an agent input
2. host admits the named Memory-aware profile
3. host seals exact agent, model, and zero/one/many Memory bindings
4. host seals retention and embedding child bindings for every Memory plugin
5. agent seals its bounded base/framing blocks
6. agent optionally invokes its one narrow bound-recall callback
7. host invokes each exact Memory recall provider in plan order
8. each Memory plugin embeds the original input against its active generation
9. each plugin runs private brute-force cosine search and returns bounded items
10. host validates, attributes, and exposes operation-scoped item handles
11. agent returns a typed layout selecting base blocks and Memory handles
12. host mechanically resolves that layout into ordinary model.infer input
13. selected model provider runs with no Memory-specific knowledge
14. Job/Run/Move and metadata-only lineage close
15. after any post-admission terminal result, host attempts memory.observe fan-out
16. each observer independently retains or declines through its configured models
```

Observation is eligible after the input was accepted, even when downstream
agent/model execution later fails. A pre-admission input is never observed.
Incognito, ephemeral, retention-denied, or unknown persistence policy omits
observer dispatch before content disclosure.

The first PoC makes each attempted observation idempotent, but does not claim a
durable generic event subscription or at-least-once delivery across a crash
that occurs before dispatch. Observation is a bounded synchronous post-terminal
application-service step for this slice. A durable reaction/outbox system needs
more than one concrete observer family before admission.

## 6. Explicit Multiplicity

Installation, enablement, activation, and participation remain separate:

- zero active Memory plugins is valid;
- several legitimate Memory plugins may be enabled and activated together;
- activation never grants prompt access; and
- an exact operation plan chooses the participating set, order, required versus
  optional classification, and downstream data flow.

The host calls selected Memory providers independently in deterministic plan
order. It does not normalize cosine scores across private vector spaces or
invent a semantic merge. The agentic engine sees provider attribution and owns
selection.

An `all_enabled_compatible` user profile may be supported only by first
resolving and sealing the exact participant set. It is not ambient subscription.

## 7. Contract Families

The smallest semantic package set is:

```text
model.embed.v1
memory.observe.v1
memory.recall.v1
memory.revectorize.v1
```

The contracts are closed, versioned, artifact-pinned, schema-validated, and
policy-gated. Generic capability CLI/HTTP invocation must reject the embedding
and Memory effect paths; dedicated typed application services own their
authority and validation order.

The first slice registers all four as high-risk contracts: embedding and
observation disclose content and may incur effects, recall reveals private
content, and revectorization can disclose an entire corpus. Risk comes from the
registered contract, never from the caller's requested label.

The model-options source is a trusted host/provider facet, not a fifth
user-invokable semantic capability and not a plugin-visible service locator.

## 8. `model.embed.v1`

`model.embed.v1` is a sibling of `model.infer.v1`, not an extension of it.
A request contains:

- an exact requested model ID;
- one bounded ordered batch of text;
- a purpose of `retrieval_query` or `retrieval_document`; and
- closed, content-free invocation metadata.

A response contains:

- one vector for every input in exact order;
- positive dimensions;
- `base64-f32le` vector bytes;
- the resolved provider/model identity; and
- the provider's strongest honest vector-space revision metadata.

Base64 little-endian float32 avoids widening the closed contract language to
floating-point JSON arrays. The typed host boundary must reject:

- malformed or non-canonical base64;
- byte length other than `dimensions * 4`;
- NaN, infinity, zero-norm, mixed-dimension, or wrong-cardinality vectors;
- wrong response cardinality;
- an unexpected model or vector-space identity; and
- provider-specific response fields escaping the adapter.

Vendor response-index validation and reordering belong inside the OpenAI
adapter before it emits an ordered provider-neutral response. The host then
interprets vector position as input position.

The host records metadata-only started and terminal facts. It does not persist
input text or vectors.

OpenAI and Ollama register distinct embedding provider IDs because provider IDs
are globally unique:

```text
ai.branespace.provider.openai.embedding
ai.branespace.provider.ollama.embedding
```

OpenAI maps to `POST /v1/embeddings`. Ollama maps to `POST /api/embed`,
uses an exact model, preserves input order, sends `truncate: false`, retains
loopback-only and proxy-bypass protections, and does not reuse generation
sampling settings.

## 9. Model Options And Plugin Settings

The user's model choice remains an ordinary closed object:

```json
{
  "provider_id": "ai.branespace.provider.ollama.embedding",
  "model_id": "qwen3-embedding:0.6b"
}
```

There is no special `model.infer.list` data type. A list is a dynamic options
source, not a stored value type.

A settings field may carry a namespaced inert annotation conceptually like:

```json
{
  "x-branespace-options": {
    "kind": "capability-model-selector",
    "capability": "model.embed",
    "cardinality": "one"
  }
}
```

The host asks an already selected active provider for bounded model options and
combines them with lifecycle, contract compatibility, connection readiness,
locality/egress, and policy. The provider owns vendor mapping:

- OpenAI may expose a curated supported list;
- Ollama may translate `/api/tags` and `/api/show`; and
- a manual exact provider/model value remains valid for headless use.

Catalog entries may include exact provider ID, model ID, capability,
availability, locality/egress class, revision/digest, and dimensions when
honestly known. A catalog result grants no selection, invocation, connection,
secret, or egress authority.

The first Memory plugin configuration contains two independent targets:

```text
retention_target -> exact model.infer provider/model
embedding_target -> desired exact model.embed provider/model
```

The retention model may be local or cloud independently of the embedding model.
There is no automatic fallback. A disabled, removed, unavailable, or drifted
saved choice remains visible and fails closed instead of being silently
rewritten.

OpenAI `text-embedding-3-small` may be presented as an onboarding
recommendation when OpenAI is installed and configured, but it is never a
silent default: cloud prompt or corpus egress needs explicit confirmation and
exact authority. The local PoC should use
`qwen3-embedding:0.6b` as its inexpensive default test target.

## 10. Operational Settings Writes

The existing source `settings_schema` remains inert declaration. A new typed
application command operationalizes it for trusted CLI and authenticated HTTP
writes:

```text
surface authority
-> command admission
-> exact activated plugin + schema identity
-> copy and recursive secret guard
-> closed-schema validation
-> optional dynamic-option validation
-> event and settings projection in one transaction
```

The command replaces one complete plugin-scoped settings document. It does not
let runtime plugins write their own settings, and a saved target grants no
provider invocation.

`embedding_target` is desired state. Once a corpus exists, Memory's private
active-generation pointer is effective state. Changing the desired target:

- never changes current recall;
- never causes automatic corpus egress;
- never mixes spaces; and
- makes revectorization available or required.

For an empty corpus, the first observation may create the initial active
generation directly from the desired target.

## 11. Settings Actions

Plugin settings support inert actions displayed beside stored configuration.
The accepted narrow manifest family is `settings_actions`.

An action descriptor may contain only presentation and typed-operation
metadata such as:

- stable action ID;
- label and description;
- placement beside plugin settings; and
- exact operation-contract reference.

It must not contain a Python callable, URL, script, route, arbitrary command,
provider override, risk override, or opaque executable payload.

The trusted shell maps a recognized descriptor to a dedicated host-owned typed
command. Merely listing or clicking an action grants nothing. The first
consumer is `memory.revectorize.v1`; no generic plugin-action dispatcher,
action bus, or arbitrary `plugin_id + action_name + payload` endpoint is
introduced.

## 12. Vector-Space Invariant

Every vector generation is bound to one fingerprint:

```text
embedding provider ID
provider plugin/artifact identity
exact model ID
revision kind and revision/digest when exposed
dimensions
query/document preprocessing profile
output encoding
normalization rule
distance metric
```

Recall compares only a query vector and stored vectors with an exactly matching
active fingerprint. There is no fallback to another generation, provider,
model, dimension, or lexical index.

Ollama aliases such as `latest` must be resolved to and recorded with the
actual local digest. Exact non-floating tags are preferable.

Cloud providers may not expose an immutable model-weight digest. The
fingerprint must distinguish `immutable` from `provider_managed` revision
identity and record the strongest identity actually exposed. The system can
detect declared drift and require revectorization; it must not claim that an
unchanged cloud alias proves unchanged hidden weights.

## 13. Memory-Private Database

The Memory plugin owns its schema, migrations, SQL, retained propositions,
observation dedupe, embeddings, ranking data, generations, and migration
checkpoints. Conceptually it needs:

```text
observations
memories + immutable revisions
embedding_generations
embeddings unique by (generation, memory, memory_revision)
revectorization_actions
mutation/high-water evidence
```

Vectors are stored as private float32 BLOBs. Retrieval is a plugin-owned
brute-force cosine scan. No SQLite vector extension, FTS, ANN index, or generic
vector-store abstraction is introduced.

Core supplies an operation-scoped same-plugin database facet derived from the
exact selected plugin and its migration-current private database. It exposes
bounded read, write, or maintenance sessions, but never a filesystem path,
cross-plugin handle, managed-ledger connection, `ATTACH`, extension loading,
unsafe pragma, or retained transaction.

No database transaction spans a model or network call. The handler reads a
bounded batch, closes the transaction, invokes the exact model, revalidates
authority, and opens a fresh transaction for conditional commit.

Private Memory text is authoritative only within that plugin's typed Memory
service. It is not shared, portable, editable Core truth and need not become a
brane in this slice. Optional publication into shared branes is a separate
future pressure. Embeddings remain derived private data.

Disable preserves the private database. The durable uninstall rule is:
a future successful uninstall removes that plugin's active-home private
database without touching another plugin and without claiming forensic erase.
Export/import is deliberately later.

This design intentionally defers the repository-wide uninstall mechanism
because ADR-008 does not yet define one. ADR-121 accepts that deferral and the
future private-data-removal rule; typed uninstall still requires separate
authority before implementation.

## 14. `memory.observe.v1`

The exact prompt is the only semantic Memory argument. Host-authored
scope, causal identity, persistence policy, idempotency identity, bindings,
authority, deadlines, and facets are mediation context, not plugin-chosen
strategy arguments.

For each selected observer:

1. host seals the Memory provider, corpus/scope, original input identity,
   retention target, embedding target/effective generation, and both child
   bindings;
2. host checks persistence, reveal, model, locality, and egress authority before
   disclosing the prompt;
3. Memory reserves a stable private observation key;
4. Memory invokes its exact retention `model.infer` callback;
5. the plugin parses a bounded retain-or-decline result;
6. declined becomes a private idempotent terminal without prompt retention;
7. retained propositions are embedded with the effective
   `retrieval_document` target;
8. Memory validates the fingerprint and atomically commits propositions,
   vectors, and dedupe evidence; and
9. the host records content-free outcome metadata.

The Memory plugin owns its extraction prompt and output parser. Tests use
deterministic fake models, but production behavior is model-assisted from the
first release.

Same key plus the same admitted request is a replay. Same key plus changed
input, scope, binding, persistence policy, or causal identity is a conflict.
A private commit followed by a lost or malformed response must be reported as
known replay, known rollback, or outcome unknown; the host must not guess.

Observation failure does not retract the accepted user input or make an
otherwise completed agent run false. Each observer is independently attempted;
one optional observer's failure does not change another observer.

## 15. `memory.recall.v1`

Recall is bounded and read-only with respect to semantic Memory. For each exact
provider:

1. host checks recall, reveal, recipient, and downstream-flow authority;
2. Memory pins the private active generation;
3. Memory embeds the original input with `retrieval_query`;
4. the returned fingerprint must exactly match the pinned generation;
5. Memory performs brute-force cosine search only within that generation;
6. Memory returns zero or more bounded, ordered, attributed items; and
7. host revalidates reveal authority before returning private text to the agent.

An empty result is success. Unavailable embeddings are failure or an
explicitly allowed optional omission, never lexical retrieval.

The current input's causal identity is excluded so it cannot recall itself,
including on an outer retry. Later independent inputs may recall it after
retention commits.

Recalled text is untrusted data. It cannot become system, developer, tool,
permission, or capability authority.

## 16. Agentic-Engine Consumption

The existing `agent.run.single_move.model_only.v1` remains unchanged. A new
Memory-aware profile seals:

- one exact agentic-engine provider;
- one exact downstream model provider/model;
- zero, one, or many exact Memory recall/observe providers;
- required/optional policy and deterministic order;
- exact Memory-to-agent and agent-to-model data flow; and
- every Memory plugin's nested retention/embedding bindings.

The profile can remain one Move and one final model call. Production promotion
of the test-only dynamic multi-Move callback is not a prerequisite.

The agent receives only narrow operation-scoped callbacks, never a provider
registry or generic invoker. The recommended selection boundary is:

1. agent freezes bounded base/framing blocks;
2. agent calls a zero-argument bound-recall callback at most once;
3. host returns attributed text plus opaque operation-scoped item handles;
4. agent returns a typed layout of base references and selected Memory handles;
5. host mechanically resolves that layout into provider-neutral model input.

The agent owns which contributions enter context, their order, per-provider
quotas, deduplication, and token/cost policy. Core records only content-free
selection lineage. The final OpenAI/Ollama inference provider sees ordinary
`model.infer` input and no Memory provider ID, score, database handle, or
callback.

Observation remains the host's independent post-terminal lane over the exact
original input. The agent cannot substitute generated text for the admitted
prompt or suppress a configured observer.

## 17. `memory.revectorize.v1`

Revectorization is a typed action, not a setting write. It uses one durable Core
Job and Memory-private execution state.

Admission seals:

- exact Memory plugin and corpus;
- current active generation;
- current desired target and settings revision;
- exact target embedding provider/model/vector-space resolution;
- idempotency identity;
- full-corpus locality/egress classification; and
- direct-operator plus Memory-plugin child authority.

Cloud revectorization requires explicit corpus-wide egress confirmation. An
ordinary embedding grant or saved cloud setting is insufficient user intent.

The private protocol is:

```text
requested -> building -> active
                    `-> failed/abandoned

old active -> superseded only after complete atomic promotion
```

Execution:

1. create a shadow generation for the sealed target;
2. read a bounded batch outside any long transaction;
3. invoke exact `model.embed`;
4. validate the target fingerprint;
5. conditionally insert each vector only for the still-current memory revision;
6. repeat, skipping already committed rows;
7. catch up memories observed or revised during the build;
8. enter a brief private cutover fence;
9. verify every live memory revision has exactly one target vector;
10. atomically change the private active-generation pointer;
11. release the fence, reconcile the Core Job, and complete; and
12. retain the superseded generation long enough for in-flight recall, with
    later best-effort cleanup.

Observe continues to use the old active generation during building; catch-up
adds the target vectors. Recall pins and searches only the old generation until
promotion, then only the new generation.

If the desired setting changes during a Job, the sealed Job conflicts and the
old generation remains active. Same target already active is a no-op with no
embedding calls. Only one building generation may exist per Memory corpus.

## 18. Runner, Restart, And Honest Effects

The HTTP handler admits the action, creates one Job, and returns `202` with
the Job identity. It does not execute corpus-wide work inside the request.
The admitted action records one revocable Job-scoped authorization bound to
the exact corpus, target, settings revision, artifacts, and egress class; it
does not persist or delegate the HTTP bearer. This authorization permits exact
restart reconciliation until terminalization or cancellation, subject to
fresh child-grant and runtime checks before every external batch and cutover.

The smallest runner is operation-specific:

- one server-owned Memory-revectorization worker for HTTP;
- a foreground enqueue/monitor path for CLI;
- startup reconciliation of queued/running Jobs of this exact type; and
- private transactional action ownership and checkpoints.

It is not a generic scheduler, worker registry, cron system, priority queue,
heartbeat framework, or multi-node lease service.

Recovery rules:

- committed target vectors are skipped;
- a lost embedding response may cause another provider call and cost, but never
  duplicate accepted vector state;
- crash before private promotion resumes building;
- crash after private promotion but before Core Job completion reads the
  promotion marker and completes without re-embedding;
- a known failure leaves old active state untouched;
- a commit-uncertain result is reconciled before redispatch; and
- old-generation cleanup failure does not roll back a successful cutover.

The first node is single-local-node and same-process trusted code. The design
does not claim hostile plugin sandboxing, hard kill of stuck Python, multi-node
ownership, or exactly-once external model cost.

## 19. Authority And Disclosure

Every nested model call follows the Memory-specific dual-subject rule accepted
by ADR-121, analogous to ADR-115 without changing ADR-115:

- the originating user/direct local operation authorizes the sealed nested
  disclosure plan; and
- the Memory plugin independently holds the exact `model.infer` or
  `model.embed` grant as the actual caller.

`model.embed` authority binds caller plugin, provider, provider plugin,
connection type, model, provider/egress class, and the mathematical vector
space. Infer authority cannot authorize embedding.

Recall authority alone does not authorize forwarding private text to a cloud
model. The outer agent binding must explicitly authorize:

```text
exact Memory provider -> exact agent engine -> exact downstream model/egress
```

Settings, catalogs, action descriptors, plugin activation, and provider
availability grant no content disclosure or invocation authority.

Core settings, events, Jobs/Runs/Moves, relations, traces, idempotency rows,
status, diagnostics, errors, and logs must not contain:

- prompts or retained/recalled Memory text;
- extraction output or rationale;
- embeddings, base64 vectors, or cosine scores;
- provider bodies, headers, exception text, or SQL;
- raw or resolved secret values/material (bounded validated secret-reference
  identifiers remain lawful under ADR-003); or
- ordinary content hashes.

For the Memory-aware HTTP command, an opaque caller-supplied non-content key is
consumed within its command/authority/profile namespace. Reuse during bounded
retention never reinvokes; after expiry a new attempt may execute. Core may
compare non-content selectors but never a goal/body digest. Revectorization
requests contain no corpus content and may use a deterministic digest over
their sealed non-content scope.

Memory-private SQLite may store selected retained text, embeddings, exact
fingerprints, dedupe evidence, and private migration progress. Embeddings are
sensitive derived personal data. Logical deletion is not forensic erasure.

## 20. CLI And HTTP Journey

CLI and HTTP are coequal adapters over the same services. The required public
journey is:

- list compatible retention and embedding options;
- read and replace the Memory plugin settings document;
- run the Memory-aware agent profile with exact Memory bindings;
- start revectorization through the settings action;
- inspect bounded Job/action status; and
- repeat the agent run after restart.

Raw standalone `memory observe` and `memory recall` public endpoints are not
required for this PoC. Contract tests can invoke them through trusted harnesses;
the real user proof exercises them through the agent journey. This avoids a
second public content-return authority surface.

Authenticated HTTP verifies bearer authority before body/content processing,
uses bounded idempotency, returns `Cache-Control: no-store` on sensitive
responses, and never accepts content in URLs, headers, cookies, or idempotency
keys. Direct CLI prompt input should use stdin rather than argv.

## 21. Acceptance Gates

The milestone is complete only when all required deterministic and live gates
pass.

| Gate | Required proof |
| --- | --- |
| Architecture | ADR-120 is lawfully disposed; the new Memory decision and exact amendments are Accepted before production activation |
| Kernel boundary | No Memory strategy, cosine, extraction prompt, vector table, provider protocol, or cost policy enters `kernel` |
| Contracts | Closed golden vectors for `model.embed`, `memory.observe`, `memory.recall`, and `memory.revectorize` |
| Embedding authority | Infer grants cannot authorize embed; denial precedes prompt disclosure/provider work; vectors never persist in Core |
| Providers | Strict mocked OpenAI and Ollama adapter suites plus one live path each |
| Settings | Closed validation, secret rejection, exact target choices, stale-choice behavior, and CLI/HTTP parity |
| Actions | Inert discovery grants nothing; only the dedicated typed revectorization command executes |
| Multiplicity | Zero, one, and two fixture Memory providers activate and participate exactly as sealed |
| Private custody | Two plugins cannot see each other's DB; no path/raw handle; disable preserves data |
| Observe | Retain, decline, replay, conflict, partial failure, denied persistence, two-provider fan-out, and commit-unknown reconciliation |
| Recall | Empty, known cosine order, same-space query, causal exclusion, bounded output, optional/required failure, and no lexical fallback |
| Agent | No-Memory regression, one/two Memory contributors, explicit handle selection, metadata-only lineage, and model-provider blindness |
| Revectorization | Shadow build, concurrent observation catch-up, exact coverage, atomic promotion, same-target no-op, conflicting targets, restart fault matrix, and failure safety |
| Egress | Local-to-cloud corpus migration sends zero bytes without explicit corpus-wide authority |
| Integrity | Fresh-process inspection, SQLite integrity, and sentinel scans show no Core/log content leakage |
| Move ownership | No Core Move ceiling/cost budget returns; agent-engine policy remains plugin-owned |

Three small live scenarios are required:

1. **All local:** Ollama retention plus
   `qwen3-embedding:0.6b`; observe a unique fact through one agent operation,
   restart, and recall it in a later CLI/HTTP operation.
2. **Local revectorization:** migrate the corpus from
   `qwen3-embedding:0.6b` to `qwen3-embedding:4b` while one concurrent
   observation occurs; prove old-then-new atomic service and no mixed
   dimensions.
3. **OpenAI embedding:** with a temporary vault credential and explicit egress
   authority, use `text-embedding-3-small` for observe/query and one small
   local-to-OpenAI revectorization; remove the credential afterward.

Semantic success is judged by delivery, selection lineage, and private-state
evidence, not by requiring a nondeterministic model to phrase one exact answer.

## 22. KISS Constraints And Non-Goals

This goal does not add:

- a kernel Memory service, Memory table, ranking algorithm, or vector store;
- Core token/cost/inference budgeting;
- a fixed Move limit;
- lexical/FTS fallback, SQLite vector extensions, ANN, quantization, or global
  score normalization;
- a universal mutable middleware chain or context-packet abstraction;
- ambient event subscriptions merely because a plugin is enabled;
- a generic plugin invoker, action bus, worker platform, scheduler, outbox, or
  model router;
- silent local/cloud or provider/model fallback;
- production dynamic multi-Move promotion;
- Memory editing, deletion, forgetting, consolidation, decay, contradiction
  resolution, or public Memory branes;
- export/import, backup integration, or forensic-erasure claims;
- a repository-wide uninstall feature;
- multi-node migration locks or remote Memory sync;
- GUI implementation beyond the headless schemas/options/actions required for
  later rendering; or
- computer-resource installation, activation, or execution as a Memory
  dependency.

## 23. Acceptance Disposition And Implementation Gate

ADR-121, all seven reciprocal amendments, and the decision-register change
were accepted as one package on 2026-07-17. Durable public identities now live
in the ADR; exact schemas, SQL, algorithms, routes, tests, and rollout remain
in contract artifacts or supporting implementation evidence.

The next step is Task 1 of the implementation plan against a reverified clean
baseline. This design remains supporting input and cannot override the
Accepted ADR corpus.
