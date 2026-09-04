# ADR-121: Plugin-Owned Memory Observation, Recall, Private Corpus, And Vector-Space Boundary

Date: 2026-07-17

## Status

Accepted

Accepted on 2026-07-17.

In-place amendment on 2026-07-17: the old rule required normal observe and
recall to use the plugin-private effective active generation but did not admit
the pre-final-binding read needed to discover that target. The new rule admits
one Memory-specific, content-free, read-only active-generation pin facet. The
reason is to break that binding cycle without exposing Memory content, teaching
Core a plugin schema, or creating generic metadata/private-SQL inspection.

In-place amendment on 2026-07-18: the old active-generation-pin rule applied
only to Observe/Recall and made its opaque pin valid for one ensuing semantic
provider context. That could not honestly identify and restart-reacquire the
private source generation of the already accepted durable revectorization Job.
The new rule also admits one freshly sealed, content-free, read-only
active-generation read during revectorization start admission. After Job
creation, it admits one before each newly acquired or restart-reacquired
provider context for the same exact nonterminal Job. The opaque pin remains
volatile and plugin-private; Core persists no opaque pin and seals closed source
and target vector-space identities instead. Provider-owned target
inspection by this bounded autonomous revectorization path is initially limited
to an exact secretless `local_runtime` / `local_process` embedding provider through
`model.provider_options.v1`. The reason is restart-safe drift detection without
generic metadata, private-SQL, or generic or ambient worker authority.
This amendment also corrects an overbroad grant/revoke sentence:
revectorization's authority scope belongs only to its one-attempt direct start
and exact non-bearer Job authorization, never to a reusable scoped grant.

In-place clarification on 2026-07-18: HTTP revectorization start and cancel
consume separate caller-supplied bounded idempotency keys. Trusted local CLI
consumes no key and creates no command-idempotency row, consistently with
ADR-040. The Job metadata request digest is deterministic non-content sealing
metadata, not a retry key.

Amended by ADR-123 on 2026-07-26 to admit Recall and Observe as one correlated
optional pair in `agent.run.sequential.trusted_host.v1`.
`memory_mode=disabled` seals no Memory binding, authority, disclosure, Move,
or Observe lane; `memory_mode=bound` seals exactly one same-plugin and
same-scope Recall/Observe pair under all existing ADR-121 rules.

Amended by ADR-149 on 2026-08-29 to add separate bounded provider-private item
inspection and logical-forget contracts. Forget creates a content-free private
tombstone and removes one exact revision from active recall and revectorization;
it is not physical deletion, portable Memory, editing, or forensic erasure.

In-place amendment on 2026-09-02: the old binding rule always populated
`model.embed.vector_space.v1.provider_artifact_digest` with the embedding
plugin's whole `runtime_artifact_revision`, so an unrelated provider tool file
could make an unchanged active Memory generation unavailable. The corrected
rule uses ADR-118's host-derived provider/capability-scoped artifact digest
where declared and retains the whole revision only as the legacy fallback.
Exact historical v1 vectors may be admitted without relabeling only through
the bounded host-verified legacy-equivalence rule below. A real scoped-artifact
change still fails closed and requires a new shadow generation through
revectorization. This changes neither the v1 vector payload nor its digest
algorithm.

Amended by ADR-157 on 2026-09-04 to add a separate multimodal embedding
contract, vector space, and authority scope without changing Memory's private
text-only corpus, `model.embed.v1` binding, active-generation pin, recall,
observation, or revectorization semantics.

Amends: ADR-013, ADR-040, ADR-064, ADR-071, ADR-074, ADR-079, ADR-081, ADR-116

Builds on ADR-002, ADR-003, ADR-004, ADR-005, ADR-013, ADR-016, ADR-023, ADR-028, ADR-034,
ADR-040, ADR-064, ADR-071, ADR-074, ADR-079, ADR-081, ADR-088, ADR-095, ADR-097, ADR-103,
ADR-105, ADR-115, ADR-116, ADR-117, and ADR-118.

The non-authoritative 2026-07-17 Memory design and plan remain available only
through annotated tag `docs-baseline-2026-08-13`. They are historical inputs,
not incorporated material.

## Context

A real external Memory plugin now requires recall into agent-owned selection,
post-terminal retain/decline observation into a private embedded corpus, and
explicit revectorization to a changed embedding target.

Memory remains replaceable plugin behavior. Core owns generic validation,
binding, authority, policy, lifecycle, Jobs, and metadata-only audit. Model
providers remain Memory-blind; agent engines own context, cost, continuation,
Move limits, and termination.

The current Accepted corpus does not authorize that path:

- ADR-013 limits plugin databases to implementation/cache state and requires
  shared Memory truth to use Core-mediated structures;
- ADR-071/079/081 govern text inference, its exact authority, and inference
  providers, but not embeddings;
- ADR-064 makes settings schemas inert and requires an Accepted decision for a
  new first-class manifest family;
- ADR-040 excludes only the currently named sensitive typed operations from
  generic HTTP invocation; and
- ADR-116 admits only `agent.run.single_move.model_only.v1`.

ADR-120 proposed a different topology: explicit materialization into a
Core-canonical Memory graph followed by private provider projection. It also
excluded retrieval, models, agent integration, HTTP, rebuild, and recovery.
That premise was not adopted and ADR-120 is Rejected rather than rewritten.

The admission gate is met: real Memory/agent consumers force durable choices
over private truth, cross-plugin contracts, disclosure, vector identity,
migration, and agent/model ownership, with materially different alternatives.

Architecture review on 2026-07-17: this anchor intentionally remains above 400
lines because one coherent Memory decision must keep its private-corpus,
embedding, revectorization, and agent-flow trust boundaries together;
deliberate review found no exhaustive schema, algorithm, test, or rollout
detail to extract.

## Decision

### Plugin-owned Memory operations

branespace admits independently installable Memory providers through three
typed high-risk contract families:

```text
memory.observe / memory.observe.v1
memory.recall / memory.recall.v1
memory.revectorize / memory.revectorize.v1
```

`memory.observe` has idempotent accepted private state, but uncertain
outcomes may repeat nested model calls and cost. `memory.recall` is read-only
only with respect to semantic Memory; query embedding may cause egress/cost.
`memory.revectorize` is required for vector-backed providers that permit
embedding-target changes, and optional for non-vector or immutable targets.

A declined observation may retain content-free dedupe/outcome evidence, never
the prompt, extraction output, or vector.

The admitted original input is the only semantic observe/recall argument.
Scope, causality, persistence policy, exact bindings, idempotency, recipient,
downstream flow, deadlines, limits, and runtime facets are immutable
host-authored mediation context. Plugins cannot supply or relax them.

There is no ambient prompt subscription. Installation, enablement, activation,
settings, catalog entries, and visible actions grant no participation, prompt
access, routing, disclosure, or execution authority.

### Explicit multiplicity and binding

Zero, one, or many Memory plugins may be installed and active. Each owning
operation seals the exact participant set, order, required/optional
classification, contracts, artifacts, scopes, grants, and downstream flow
before any Memory plugin receives content.

The transport-neutral application service performs mechanical fan-out and
attribution; it does not normalize scores or judge semantic usefulness.

### Private corpus truth and custody

A Memory plugin's retained propositions, source metadata, embeddings,
generations, dedupe evidence, and private checkpoints may be authoritative
only inside that exact plugin's typed Memory service. They are not shared,
portable, or editable branespace truth and need not be published as branes.
Another plugin can access Memory only through admitted typed contracts.

The Memory plugin owns schema, SQL, retention, extraction, retrieval, ranking,
generations, and private progress. The data layer owns SQLite custody and
migration-ledger enforcement; application services own operation-scoped facets
and callback lifetime; kernel services own generic policy/lifecycle and
content-free outcome facts.

The facet exposes no filesystem path, raw connection, Core/other-plugin data,
retained transaction, attachment, extension, or migration control. A database
transaction cannot span a model/network call.

### Content-free active-generation pin facet

For a vector-backed `memory.observe.v1`, `memory.recall.v1`, or
`memory.revectorize.v1` provider, the host may retain one exact provider-owned
runtime resolver under `memory.active_generation_pin.v1`. This host-only facet
exists solely to break the cycle in which the plugin-private active generation
determines the exact operation binding while ordinary private-database access
requires that final binding or Job acquisition.

For Observe/Recall, after exact caller, Memory provider, plugin/artifact,
contract sidecar, scope, recipient, downstream flow, policy, limits, and
resolver selection, but before original-input disclosure, final Memory binding
or grant, or any child-model call, the application service may invoke the
resolver once. It receives only the host-authored Memory scope, one operation
nonce, and a one-shot read-only transaction surface for that exact provider
plugin's migration-current private database. This pre-binding exception admits
exactly one known read and ends before the semantic Memory operation.

The resolver receives no settings, prompt, Memory item or text, vector,
filesystem path, raw or retained connection, secret, vault, connection
context, model callback, route, provider override, or authority token. It may
perform no write, model or network effect, durable Core fact, retry, or retained
transaction.

The closed result is `empty` or `active`. `active` supplies one bounded opaque
operation-scoped generation pin plus the exact stored embedding provider id,
model id, `model.embed.vector_space.v1` schema id, and vector-space digest. The
opaque pin is supplied only to the same exact Memory provider context for
operation-scoped equality confirmation. It is repr-hidden, non-authorizing,
volatile, and excluded from binding, fact, and diagnostic payloads. For
Observe/Recall it is invalid after the ensuing semantic provider context
closes; revectorization has the newly acquired-context rule below. The resolver
context and database read close before handoff; only the validated opaque value
survives into the provider context. Core does not interpret the pin's
provider-private meaning or any plugin schema.

The Observe/Recall operation-preflight read uses its own exact host seal over
caller, Memory provider, plugin/artifact, contract sidecar, scope, profiles,
limits, migrations, and operation nonce. It is never represented as, or
substituted for, a fabricated final Memory operation binding or grant.

Observe and Recall keep the one-read, one-ensuing-context rules above.
`memory.revectorize.v1` uses a distinct revectorization-preflight seal and must
not fabricate participant ordinal, recipient, downstream-flow, or prompt-policy
fields from the Observe/Recall shape. Start admission permits one read with a
fresh nonce. Reacquisition permits one read only after Core has matched exactly
one nonterminal `memory.revectorize.v1` Job and its exact active Job
authorization; every newly acquired or restart-reacquired provider context uses
a fresh nonce and seal.

The revectorization resolver still receives only the Memory scope, nonce, and
one-shot read-only access to its own migration-current database. It receives no
Job or action id, settings, target, model callback, authority, route, secret,
content, or network access. `empty` during start means there is no generation
to migrate, so start creates no Job; it is not an already-active-target result.
`empty` after Job creation is unavailable.

Core never persists, hashes, logs, or exposes the opaque generation pin outside
the same exact provider context, and never places it in durable or diagnostic
surfaces. Its only interpretation is an operation-scoped equality confirmation
supplied back by that context; it cannot compare pins across contexts. From
active-generation evidence, Core may persist only the content-free source
provider id, model id, vector-space schema id, and vector-space digest. The
Memory plugin transactionally binds the exact private source and target
generation pins to the Core Job/action in its private action row. During build
or resume, reacquired evidence must match the sealed source fingerprint. The
sealed target fingerprint is accepted only to enter committed-promotion
reconciliation, where the provider must match the exact private pin and
promotion marker to that Job/action. Any other fingerprint or private mismatch
fails closed.

For an `active` Observe/Recall result, the host application service
independently resolves the returned provider/model through
`model.provider_options.v1`, requires exact vector-space equality, derives
child authority, and only then seals the final Memory dependency and binding.
The resolver's database read and context are closed before provider-options or
other model metadata inspection begins. The semantic handler rechecks the
opaque pin and stored active generation before query embedding, document
embedding, reveal, or commit. Revectorization instead treats that result as the
sealed source identity and independently resolves only the desired target; the
source embedding provider need not remain available because it is not invoked.

For an `empty` recall, the application service may seal a dependency-free final
Memory binding and grant and record metadata-only intent/outcome, but it does
not disclose the original input, invoke the semantic handler, or perform an
embedding. Empty observe may bind the exact desired settings snapshot and
atomically establish the first active generation. Once an active generation
exists, ordinary observe and recall bind that effective generation rather than
the desired setting. Any invalid or unavailable pin evidence fails closed
before prompt disclosure or model invocation. A database, custody,
migration-ledger, or read failure is `unavailable`; it can never be interpreted
as `empty`.

This facet is not a capability invocation, generic metadata or private-SQL
inspection facility, router, persistent catalog/projection, setting, or grant.
For Observe/Recall it does not restrict the resulting exact embedding target to
a local model; downstream connection, egress, and model authority remain
independently sealed under `model.embed.v1`. The bounded autonomous
revectorization runner has the narrower local/secretless eligibility rule below.

Disablement preserves the private database. This decision adds no uninstall
operation. Any future successful uninstall must remove only that plugin's
active-home private database, without claiming forensic erasure; export/import
and portability require separate work.

### Embedding provider boundary

branespace admits `model.embed / model.embed.v1` as a high-risk sibling of
`model.infer.v1`. Inference contracts and grants cannot authorize embedding.
Provider plugins own vendor protocol translation, supported-model translation,
batching, timeouts, and sanitized diagnostics.

Retention inference and embedding are independently configured exact
provider/model targets. Stored settings are desired configuration, not
selection or authority. Dynamic model choices are inert host-mediated options,
not a new JSON value type, a persistent global model registry, or a routing
default.

The contracts do not require every strategy to use embeddings. Vector-backed
providers bind that dependency exactly and obey the rules below.

### Content-free model target and options query

Exact vector-space authority and useful dynamic options require a provider to
resolve model metadata before an embedding request can be authorized. The host
therefore mediates one typed, provider-owned, content-free query used either to
resolve one exact model target or to return bounded model options. It is a
runtime facet, not a semantic capability invocation, router, persistent model
catalog, setting, or grant.

After selecting one exact active provider and verifying its runtime artifact,
contract sidecar, authority descriptor, and declared connection type, the host
may make only that provider's current valid default connection settings
available to the query. The query receives a deeply immutable snapshot of
validated non-secret settings only when it explicitly requests them; static
target/options queries need no connection. It receives no connection selector
or id, secret refs, requirement names, secret values, vault, environment or
dotenv access, paths, database handle, provider override, invocation callback,
or authority token. When settings are requested, missing, disabled, deleted,
ownership-mismatched, digest-drifted, schema-invalid, or incomplete connection
state makes the query unavailable; there is no ambient or provider-chosen
fallback.

The query may conduct bounded provider-owned metadata inspection, but receives
no prompt, Memory text, embedding input, or other semantic content. It cannot
invoke inference or embedding, mutate provider state, install, pull, start,
delete, or substitute a model, persist a choice, route a request, or grant
authority. Its output is closed, sanitized, inert data. For exact embedding
target resolution, the host validates and seals that output into the
vector-space identity; an options result alone never authorizes selection or
execution.

Because the vector-space digest is part of the exact embedding grant key, this
content-free query may run after exact provider/runtime/contract selection but
before grant matching and the embedding started fact. It receives at most the
bounded model selector in that path. The secret-capable
`ProviderInvocationContext` remains a distinct post-authority invocation
context and is never exposed to model target or options queries.

For `model.embed`, the provider artifact supplied to the resolver and sealed
into its returned vector space is ADR-118's scoped provider artifact digest
when the exact provider/capability declaration exists. Without one, it is the
whole runtime artifact revision. The operation binding separately seals the
currently activated whole runtime revision in both cases; scoped identity
never weakens full-stage loading or currentness checks.

The bounded autonomous revectorization path invokes
`model.provider_options.v1` only for its exact desired embedding target during
start admission and each newly acquired or restart-reacquired runner context.
Before that provider-owned resolver runs, the host requires the exact authority
descriptor `provider_class = local_runtime`, `data_egress_class =
local_process`, and an exact provider-owned connection type with no secret
requirements. The resolver receives only the bounded model selector and
validated non-secret settings. It may establish only the selected model's
availability, embedding capability, and closed `model.embed.vector_space.v1`
identity. Any mismatch, drift, unavailable inspection, or nonmatching provider
classification blocks start or acquisition before corpus disclosure.

That revectorization-path restriction is not inspection of Core state, Memory schema,
plugin SQL, model files, or arbitrary metadata, and it creates no reusable
inspection facility. It is an initial eligibility limit on this autonomous
runner, not a permanent architectural ban on external revectorization.
External revectorization remains unavailable until complete corpus-wide source
policy and target-specific egress admission can satisfy the conjunctive rule
below; this amendment grants it no metadata-inspection exception.

### Vector-space invariant

Every vector-backed corpus generation has one identity covering the exact
provider, provider artifact, model, strongest honestly exposed revision or
digest, dimensions, preprocessing, encoding, normalization, and distance
semantics.

The `provider_artifact_digest` leaf identifies the declared local
provider/capability implementation bytes, not every unrelated executable byte
shipped in the same plugin release. A matching ADR-118 declaration uses its
host-derived scoped digest; omission uses the whole runtime revision. The
declaration and digest do not prove transitive dependency closure, behavioral
equivalence, or immutable remote weights or service behavior. Those limits do
not permit Core to omit any other vector-space leaf or relax provider-managed
revision honesty.

Core may bind one active generation carrying a historical v1 whole-runtime
artifact leaf to the current runtime only when all of these facts hold:

1. a successful activation event for the same provider plugin and historical
   runtime revision proves whole-runtime fallback: its manifest digest differs
   from the current scoped activation and either (a) it carries an exact empty
   `provider_runtime_artifacts` list, or (b) the field is absent and its
   sequence is strictly earlier than the selected plugin's first
   activation-success event carrying that top-level key, regardless of the
   marker value. A non-empty list is scoped evidence, not fallback evidence.
   Field absence at or after the marker, duplicate top-level keys, or malformed
   selected-plugin compatibility provenance makes the entire proof unavailable;
2. the stored vector-space digest reconstructs exactly with the historical
   successful whole runtime revision as `provider_artifact_digest` and every
   other vector-space leaf exactly equal to the current resolved target;
3. both that historical stage and the current stage verify under ADR-118 for
   the same provider plugin;
4. applying the current provider/capability declaration to both verified
   stages yields the same scoped provider artifact digest; and
5. the current handler, resolver, contract, authority, manifest, and whole
   runtime remain independently current for the operation.

This is an exact compatibility proof, not a vector identity migration. The
operation continues to carry and return the historical vector-space payload
and digest while executing the independently sealed current whole runtime.
Core never rewrites the Memory-private generation, substitutes the scoped
digest into its stored vector, or treats a missing stage or approximate match
as equality. If any proof input is absent, ambiguous, drifted, or unequal,
admission fails before Memory text or an embedding request is disclosed.

The application binding service owns this compatibility path. It supports only
`model.embed.vector_space.v1` generations whose artifact leaf is an exact
successful historical fallback whole runtime revision for the same provider
plugin. Lookup is bounded by distinct canonical fallback revisions, not
activation-row count, so repeated valid success rows cannot crowd out a retained
candidate. Missing or null runtime revisions are otherwise non-candidates. Any
selected-plugin row with duplicate top-level keys, any malformed non-null
`runtime_artifact_revision`, any canonical-revision row with malformed or
contradictory manifest/marker provenance, or any field absence at or after the
first marker denies the whole proof rather than being skipped. It remains
necessary while such generations may be active and may be removed only after no
retained generation can reference that legacy shape or a separately accepted
migration preserves those identities.

Recall pins one exact active generation/fingerprint before query embedding and
uses only it through return; reveal authority is revalidated before private text
crosses to the agent. It never mixes spaces, silently substitutes a model,
falls back to lexical retrieval, or asks Core to normalize provider scores.
Retry may repeat an authorized query-embedding disclosure and cost.

Local aliases resolve to actual digests. Cloud identities without exposed
immutable weights remain honestly provider-managed. Declared drift fails
closed.

### Settings options and actions

Plugin settings remain ordinary closed data validated against the exact active
schema. Raw secret values remain forbidden; validated references follow
ADR-003.

`settings_actions` is admitted as an inert manifest contribution displayed
beside plugin settings. A descriptor may identify presentation and one exact
typed operation, but cannot carry a callable, URL, route, script, arbitrary
command, risk override, provider override, or opaque executable payload.
Discovery or activation grants no execution authority.

Revectorization is a separately admitted typed operation, never a setting
write. The desired embedding target in Core settings and the effective active
generation in the Memory-private database remain distinct and inspectable.

### Recall and agent consumption

Recall is pull-based. A separately admitted Memory-aware agent profile seals
every role before Job creation and does not reinterpret
`agent.run.single_move.model_only.v1`.

The agentic engine receives only narrow operation-scoped recall/selection
mediation, never discovery, generic invocation, database access, routing
override, or provider secrets. It owns selection, order, deduplication, layout,
context/token policy, and final choice. Application services mediate the flow;
kernel services enforce generic authority/binding and content-free lineage.

The final provider receives ordinary `model.infer.v1` input with no Memory
contract, callback, identity, score, or database handle. Recalled content
remains attributed untrusted data and gains no instruction, tool, permission,
or capability authority.

`memory.observe` receives the original input after any post-admission terminal
result and persistence admission. The agent cannot substitute generated text
or suppress an exactly bound observer. Observation failure does not retract the
input; no generic subscriber or pre-dispatch at-least-once promise is created.

### Revectorization

`memory.revectorize` uses one durable Core Job plus Memory-private progress.
It seals the Memory corpus, current generation, desired target, settings
revision, exact embedding binding, idempotency, and egress classification
before work begins.

The Memory plugin builds a shadow generation while recall continues to use the
old active generation. It catches up concurrent observation and promotes only
after complete current-revision coverage. Only the private active-generation
switch is atomic; Core settings/Job state and the private database require
idempotent reconciliation.

The host authors one revocable Job authorization bound to that Job, corpus,
target, settings revision, artifacts, and egress, and persists it atomically
with Job creation/start reservation. It is not bearer data, a reusable grant,
generic Job metadata, or ambient authority. Startup acquisition requires one
matching nonterminal `memory.revectorize.v1` Job and authorization; missing,
duplicate, mismatched, or terminal evidence fails closed. Cancellation or
terminalization invalidates it before the next local/external child batch or
cutover, where the exact child-model grant is also revalidated.

Failure, cancellation, crash, or invalid output before private promotion leaves
the old generation active. After promotion, private state is authoritative and
Core reconciles rather than rolls back. Retries may repeat authorized embedding
effects/cost; hard cancellation and exactly-once cost are not claimed.

Cancellation and cutover share one operation-specific fence. Cutover rechecks
that cancellation has not won before private promotion; cancellation may become
terminal only after proving no promotion marker. A committed marker forces
completion reconciliation, never cancellation. A crash after promotion leaves
the Job/authorization nonterminal and reconcilable until Core records truth.

Exact runtime, artifact, model, and egress authority is revalidated before
every child-provider batch or disclosure, local or external, and before
cutover. Revocation or drift blocks future effects but cannot undo completed
provider calls.

An already-active target is a zero-call no-op; only one build may exist per
corpus, and settings-revision drift before promotion conflicts.

A changed scoped provider artifact is vector-space drift even when the plugin's
provider id and model selector are unchanged. It cannot use legacy equivalence;
the existing generation stays active until ordinary shadow-generation
revectorization proves and promotes the new exact space.

Changing a setting, selecting a catalog entry, or holding an ordinary embedding
grant is not authority to disclose an existing corpus. External
revectorization requires explicit corpus-wide, target-specific egress
admission conjunctive with every retained item's/source's sealed policy.
Disallowed or unknown policy blocks the build; it cannot produce a partial
cloud generation or override a prior local-only restriction.

### Authority, effects, and durable content

All four contract families derive high risk from their registered contracts,
never from caller labels. Generic capability invocation excludes them; any
public CLI/HTTP path is a dedicated typed command with its own admission and
idempotency rules.

HTTP revectorization start and cancel each require an opaque caller-supplied
bounded idempotency key in their separate command namespaces. Local CLI uses
no command-idempotency key or registry row. Its deterministic non-content Job
metadata request digest seals the admitted command and binding but does not
suppress a later CLI attempt.

Nested inference/embedding adopts a Memory-specific rule analogous to
ADR-115's dual-subject invariant without changing ADR-115: the
originating/direct operation authorizes the sealed flow and Memory
independently holds exact child-model authority. Recall authority alone cannot
forward private text; the exact Memory-to-agent-to-model/egress flow is
separately admitted.

Core records content-free pre-effect intent and honest terminal/unknown facts.
Its durable state and diagnostics contain no prompt, Memory text, extraction
output, vector, score/rank, private item or revision id, opaque recall handle,
provider body, secret material, or ordinary content hash. Selection facts hold
only bounded counts and plan/provider identities. Embeddings remain private.

The Memory-aware HTTP operation uses content-blind idempotency with an opaque
caller-supplied non-content key; host code never derives it from content. The first attempt consumes it within
the command/authority/profile namespace. During bounded retention, reuse never
invokes; after expiry, a new admitted attempt may execute. Core may compare
non-content selectors but never hashes or compares content. ADR-040's
model-only agent-run rule is unchanged.

### Ownership and implementation boundary

| Owner | Boundary |
| --- | --- |
| Kernel services | Generic vocabulary, registries, validation, policy, binding, grants, lifecycle, Jobs, and metadata-only audit |
| Application services | Exact plans, operation facets, callback lifetime, fan-out, and coordination |
| Data layer | SQLite custody and migration-ledger enforcement |
| Memory provider plugins | Retention, extraction, private schema/SQL, retrieval, generations, and private progress |
| Model provider plugins | Vendor protocols, batching, timeouts, and diagnostics |
| Contract stewards | Identities, schemas, compatibility, and evolution, without monopoly or routing authority |
| Agentic engine | Selection, continuation, Move/time/token/cost policy, and termination |
| Settings/vault | Desired configuration and secret material respectively |

This admits no kernel Memory/vector service, generic executable action
dispatcher, generic private-SQL service, generic worker/scheduler/outbox
platform, mutable context packet, or model router. One operation-specific
runner may compose existing Jobs without changing them.

## Accepted Public Identities

`ai.branespace.core.models` stewards `model.embed` and provider options;
`ai.branespace.core.memory` stewards Memory, its database facet, and the
active-generation pin facet;
`ai.branespace.core.settings` stewards the settings annotation/action schemas;
and `ai.branespace.core.agent_runtime` stewards the Memory-aware agent
identities. Stewardship grants no monopoly, priority, authority, or data access.

```text
model.embed: model.embed.v1; model.embed.semantics.v1; model.embed.request.v1; model.embed.response.v1; model.embed.vector_space.v1
memory.observe: memory.observe.v1; memory.observe.semantics.v1; memory.observe.request.v1; memory.observe.response.v1
memory.recall: memory.recall.v1; memory.recall.semantics.v1; memory.recall.request.v1; memory.recall.response.v1
memory.revectorize: memory.revectorize.v1; memory.revectorize.semantics.v1; memory.revectorize.request.v1; memory.revectorize.response.v1
```

The accepted facets and inert settings vocabulary are:

```text
provider-options facet      model.provider_options.v1
active-generation pin facet memory.active_generation_pin.v1
private-database facet      memory.provider_database.transaction.v1
settings annotation         x-branespace-options / plugin.settings.capability_model_options.v1
settings-action schema      plugin.settings.action.v1
```

The exact binding and authority identities are:

```text
model.embed: model.embed.binding.v1; model.embed.authority_scope.v1
memory.observe: memory.observe.binding.v1; memory.observe.authority_scope.v1
memory.recall: memory.recall.binding.v1; memory.recall.authority_scope.v1
memory.revectorize: memory.revectorize.binding.v1; memory.revectorize.authority_scope.v1
agent: agent.run.single_move.memory_aware.v1; agent.run.memory_aware.binding.v1; agent.run.memory_aware.runtime_requirement.v1; agent.run.memory_aware.authority_scope.v1
agent roles: agent.run.memory_recall_provider; agent.run.memory_observe_provider
```

`model.embed.binding.v1` seals one parent operation's exact provider, model,
artifact, contract, and vector space; it grants no invocation authority.

The profile adds `agent.run.memory_aware.job_metadata.v1`,
`agent.run.memory_aware.move_metadata.v1`,
`agent.run.memory_aware.model_inference_intent.v1`, and
`agent.run.memory_aware.failure_closure.v1`; it reuses `agent.run.request.v1`,
`agent.run.provider_result.v1`, `agent.run.response.v1`, Job type `agent.run.v1`,
and Move type `agent.run.model_inference.v1` without changing their meanings.

The accepted typed commands are:

```text
model: kernel.model_embedding.invoke; kernel.model_embedding.authority.grant; kernel.model_embedding.authority.revoke
Memory authority: kernel.memory_operations.authority.grant; kernel.memory_operations.authority.revoke
settings: kernel.plugin_settings.replace
revectorization: kernel.memory_revectorizations.start; kernel.memory_revectorizations.cancel
```

The Memory-aware profile reuses `kernel.agent_runs.invoke` and its existing
authority grant/revoke commands with the new profile-specific binding and
scope. Raw observe/recall are not public HTTP commands.

`kernel.memory_operations.authority.grant` and
`kernel.memory_operations.authority.revoke` accept only
`memory.observe.authority_scope.v1` and
`memory.recall.authority_scope.v1`. They derive exact
binding/provider/runtime, recipient, flow, and digest fields host-side; no open
operation name, raw scope, or override is accepted, and neither command invokes
a provider.

`memory.revectorize.authority_scope.v1` is host-derived only by
`kernel.memory_revectorizations.start`. Trusted local CLI/HTTP supplies
one-attempt direct-command authority, creates no caller-plugin scoped grant, and
atomically seals that scope into the exact non-bearer Job authorization.
Cancellation or terminalization, not the Memory grant/revoke commands,
invalidates it. Plugin-delegated revectorization start is not admitted by this
decision.

Embedding facts use source `kernel.model.embedding` and event types
`kernel.model.embedding.started`, `kernel.model.embedding.completed`,
`kernel.model.embedding.failed`, and `kernel.model.embedding.response_invalid`.
Memory facts use source `kernel.memory.operation` and event types
`kernel.memory.operation.intent_recorded` and
`kernel.memory.operation.outcome_recorded`. Agent selection uses
`kernel.agent.move.memory_selection.recorded` under source
`kernel.agent.runtime`. Revectorization uses Job type
`memory.revectorize.v1`, metadata `memory.revectorize.job_metadata.v1`, durable
authorization `memory.revectorize.job_authorization.v1`, and existing
`kernel.job.created` / `kernel.job.state_changed` facts.

The first-party provider IDs are `ai.branespace.provider.openai.embedding` and
`ai.branespace.provider.ollama.embedding`.

## Alternatives Considered

- **Create `model.embed.vector_space.v2` solely to narrow the artifact leaf.**
  Rejected for this correction because v1 already names a provider artifact,
  not a whole-plugin release, and the scoped digest preserves that meaning and
  its closed payload. A v2 contract would not by itself recover an exact active
  v1 generation and would multiply binding, authority, event, provider, and
  Memory identities. A future change to vector-space fields or meaning still
  requires ordinary additive versioning.
- **Rewrite or relabel active generation digests.** Rejected because it would
  replace exact historical identity without re-embedding. Compatibility is
  derived at operation time from verified stages and retains the original
  vector payload unchanged.
- **Keep the whole plugin runtime coupled to every embedding space.** Rejected
  because unrelated same-plugin capability changes are not mathematical-space
  changes; omission remains available as the conservative fallback when a
  release owner cannot honestly declare a narrower set.
- **ADR-120's Core-canonical topology.** Rejected because the pressure is
  private observe/recall and agent context, not mandatory publication. Private
  truth sacrifices automatic portability and shared graph visibility.
- **Ambient event subscription.** Rejected because activation cannot disclose
  prompts; explicit plans sacrifice generic crash-durable pre-dispatch reaction.
- **Memory mutates prompts or calls a concrete model provider.** Rejected
  because agents own selection and providers remain replaceable/Memory-blind.
- **Reuse `model.infer` for embeddings.** Rejected because vector output,
  mathematical-space identity, provider mapping, and authority are distinct.
- **Lexical fallback or in-place mixed re-embedding.** Rejected because either
  changes retrieval semantics silently or exposes partial incomparable spaces.
  Shadow generations cost temporary storage and may repeat provider work.
- **Core Memory/vector service or generic executable
  action-dispatcher/database/worker framework.**
  Rejected because semantics/custody belong to replaceable plugins and one
  consumer does not justify reusable kernel machinery.
- **Defer.** Rejected because real Memory and agent consumers now supply
  production pressure over an already proved binding/authority substrate.

## Consequences

A complete Memory PoC becomes possible without moving strategy, embeddings,
context choice, or inference-cost policy into the kernel. Multiple independent
Memory plugins remain legitimate and model providers remain neutral.

Private custody intentionally couples retained Memory availability and
portability to the selected plugin. Revectorization costs storage, compute,
possible cloud egress, recovery logic, and potentially repeated provider calls.
The first observation path is explicit post-terminal coordination rather than a
generic durable reaction system.

The scoped provider artifact corrects incidental coupling between vector-space
availability and unrelated same-plugin features without weakening exact
runtime loading. Legacy compatibility costs bounded reads and verification of
historical content-addressed stages; unavailable stages fail closed and no
manual database rewrite is an accepted recovery path.

ADR-149 adds bounded inspection and exact logical forgetting. This still adds
no editing/consolidation, public Memory branes, export/import, backup, physical
or forensic erasure, repository-wide uninstall, ANN,
cross-provider score normalization, multi-node/remote sync, hostile-plugin
containment, dynamic multi-Move production, computer integration, or a dynamic
plugin-supplied GUI.

Exact schema fields, digests, SQL, algorithms, routes, rollout, tests, and live
gates remain in ADR-117 artifacts or non-authoritative implementation evidence.
The reciprocal amendments and decision-register change are part of this same
acceptance package.
