# ADR-121: Plugin-Owned Memory Observation, Recall, Private Corpus, And Vector-Space Boundary

Date: 2026-07-17

## Status

Accepted

Clarified 2026-11-26 with ADR-171. An observing provider may supply bounded
equivalent wordings of its proposed facts when it commits retention. The
selected store checks active revisions within the same private scope under its
existing writer lock. It records only new facts and settles a wholly repeated
observation as declined. Existing observations and forgotten revisions retain
their history. Observe receives its own receipt and no earlier private text.
A router may describe the presence of Observe and Recall on an exact candidate.
Neither a candidate label nor a successful route grants either operation.

Clarified 2026-11-05 with ADR-175: the Memory-aware selection owner validates
the current Run prefix, appends its canonical selection and validates that
receipt in one admitted writer. Native mutation guards protect both validators;
acknowledged commit and confirmed cleanup replace routine post-commit readback.
The receipt grants no authority for a later model effect or disclosure.

Clarified 2026-11-04 with ADR-071/175: an optional retention-model child's
construction uses captured binding/publication metadata without a database
observation. It grants no child authority; actual child invocation retains fresh
runtime and exact grant admission. Declining retention requires no model-child
admission merely because the Profile offers that capability.

Clarified 2026-11-04 with ADR-175: local provider/scope coordination uses native
file locks instead of SQLite lock databases. Shared preflight, exclusive scope
writers and provider-wide exclusion retain their ordering and lifetime. Corpus
generation comparison and atomic mutation remain selected-database operations;
file custody carries no content or authority. Every waiting writer still admits
current authority after acquisition. Only one code generation may run per home.

Clarified 2026-11-04 with ADR-123: when a Run owns the exact committed Recall
intent and outcome settlement, a validated provider result returns to that
host owner as internal value data. This handoff acquires no separate disclosure
authority. The caller records the known outcome and owns fresh destination
authorization before any worker enqueue. Revocation can withhold the result
without changing the completed provider attempt into a failed Recall. Standalone
Memory fanout retains its own final reveal check. Provider entry, corpus reads
and child effects retain their independent authority owners in both paths.

Clarified 2026-11-04 with ADR-175: claiming an exact prepared fanout plan and
collecting its sealed lane metadata are local custody transitions. They may
validate supplied claim-writer runtime facts but acquire no independent storage
observation. They grant no effect, corpus or disclosure authority. Actual
participant entry, each corpus callback and result disclosure retain fresh
authority admission; local identity, one-use state and cleanup remain mandatory.
The same local custody rule applies when transferring a consumed Run's presealed
Memory pair. ADR-123's initial worker-disclosure read owns its current pair
authority; constructing the transfer opens no independent observation.

Clarified 2026-11-04 with ADR-123/175: caller-owned Recall claim validation
supplies its exact intent after acknowledged commit and clean scope release;
dispatch does not reread that immutable fact. Each selected corpus read owns
authority admission in its coherent snapshot. It returns after successful
cleanup and local lifetime validation, without an independent runtime read.
This does not authorize subsequent provider effects or destination disclosure.

Amended by ADR-175 on 2026-10-16: private Memory content, vectors, generations,
mutations and recovery records reside in the selected instance database. Privacy
is a logical contract boundary, not separate SQLite custody. Native persistence
belongs to the selected adapter; Memory behavior, grants and effect semantics
remain owned here. The earlier physical private-database requirements yield to
this amendment without making Memory public or granting cross-plugin SQL.
Clarified with ADR-175 on 2026-11-03: constructing a database handle checks local custody;
each actual callback acquires fresh authority after waiting. A handle grants no data access.
Clarified with ADR-175 on 2026-11-04: an exact caller-owned committed intent
needs no independent authority acquisition while constructing inert Memory
handles. Preparing, validating and activating a database handle's local lifetime
do not admit corpus access or invoke the semantic provider, and acquire no
independent authority. Actual provider entry, each corpus transaction after
waiting, and Recall release still admit current authority.
A profile Observe corpus callback's selected writer owns participant authority
after generation-fence and native admission; its outer caller's custody check
remains separate. The frontend verifies the exact bound corpus context and does
not repeat the writer's participant read before acquisition. Standalone intent
owners retain their admission until their own writer provides that contract.
Clarified with ADR-123/175 on 2026-11-03: a sequential Observe caller owns Memory
intent/outcome persistence inside its observation claim/settlement transactions.
Standalone callers retain their own writers. Content-free fact meaning, current
effect/corpus authority, plugin behavior and no-replay semantics are unchanged.
Clarified with ADR-175 on 2026-11-04: a bound embedding child may consume its
parent's sealed metadata. Its claim owns fresh parent/child authority and the
started fact; settlement owns outcome, trace and release validation. Neither
transaction spans provider execution, and later credential callbacks retain
fresh authority. Sealed metadata is never a retained permission verdict.

Accepted on 2026-07-17.

Amended by ADR-175 on 2026-10-09 only to persist Core Job authorization,
acquisition and cutover custody through the selected Core storage interfaces.
Plugin-private corpus truth, generation pins, child grants, disclosure, promotion
and restart reconciliation remain governed here and are unchanged.

Amended by ADR-161 on 2026-09-30 only to apply the verified text-vector compatibility
rule to completed relevance projections. Memory custody, pins, current child grants
and revectorization remain unchanged; multimodal proof stays separate under ADR-157.

Amended by ADR-159 on 2026-09-30 with owner approval only for function-tool context-disclosure v5: host-derived consent intent may use the validated Observe establishment target as prospective empty Recall, or the effective active target for an agreeing pair. Exact Memory bindings, private pins, settings fences, child grants and empty Recall's no-egress/no-semantic-call behavior remain unchanged. Explicit v5 consent survives fresh equivalent semantic preparation, never revocation or stale operation custody; historical v3/v4 grants cannot authorize it.

Owner-requested in-place amendment on 2026-09-24, coordinated with ADR-071/081:
Memory requires a complete validated structured result, not a native schema API
or named model family. Provider adapters may convey the exact schema as an
instruction and normalize bounded whole-output JSON framing. Memory's static
schema, domain validation, declared child package, grants, bindings and private
persistence remain unchanged; no provider/model knowledge is added to Memory.

In-place amendment on 2026-09-15: the old retention child admitted only ordinary
`model.infer.v1`, whose valid text envelope did not prove complete JSON
extraction. The focused new rule admits an independently bound
`model.infer.structured.v1` child under ADR-071/081, with a distinct Memory-only
callback and successful-result validation. It applies inside existing
native-function-tool Agent profiles without changing their main model contract
or worker protocol. Existing Memory semantics, exact leaf grants, private corpus,
embedding identity and uncertain-effect rules are preserved.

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

In-place amendment on 2026-09-11: embedding compatibility follows the complete
provider-declared semantic descriptor (provider/plugin, model and revision,
dimensions, both preprocessing identities, encoding, normalization and metric).
The v1 artifact leaf remains historical provenance, not mathematical semantics.
A current runtime may preserve an existing generation's exact descriptor when
successful activation evidence and verified historical artifacts reconstruct
that descriptor with every semantic field unchanged. This applies to scoped
and whole-runtime provenance. Executable integrity and operation authority still
bind the current activated runtime independently. Providers must change their
semantic revision/preprocessing identities whenever embedding behavior changes.
This replaces the byte-identical subset rule, which falsely invalidated Memory
when inference code changed in a shared source file.

The same amendment admits cloud and credential-bearing rebuild targets through
the ordinary exact model binding and secret custody. A trusted local owner must
explicitly approve the exact collection and target binding for an external
rebuild; preview is read-only, selection alone is not consent, and the resulting
Job authorization is the durable, revocable corpus-disclosure authority. It is
checked on acquisition, every batch and promotion together with the exact child
model grant. Approval may atomically grant that exact model scope through the
existing scoped-permission service together with Job creation; preview grants
nothing, and selection does not authorize this grant. The local-owner collection policy applies to the first-party
private Memory corpus; providers with additional source restrictions must reject
a rebuild before disclosing any restricted or policy-unknown source. This does
not authorize silent migration of a collection, a general corpus export, or
bypassing provider-owned source restrictions. Uncertain dispatched batches must
not be automatically repeated.

Amends: ADR-013, ADR-040, ADR-064, ADR-071, ADR-074, ADR-079, ADR-081, ADR-116, ADR-118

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
revectorization runner uses the same provider classes with explicit collection
consent and the exact Job authority described below.

Under ADR-175's selected-database amendment, disabling or uninstalling the
plugin preserves Memory records. ADR-008 removal changes the installation.
Erasure of Memory records requires the Memory owner's separately authorized
operations.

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

### Structured retention inference

The 2026-09-15 amendment admits the separate
`memory.operation.retention_inference_dependency.structured.v1` identity for
the exact `model.infer.structured.v1` child package defined by ADR-071. The
nominal retention dependency may represent either that exact tuple or the
original `model.infer.v1` tuple; no other package is implicitly compatible.
The structured dependency retains the existing closed caller activation,
provider activation, sidecar, authority and binding fields. Its new schema
identity participates in its digest and the parent child reference. Old
dependencies retain their original identity, fields, bytes and digest.

An upgraded Memory release declares only the exact structured retention
requirement and its handler calls only the structured callback. An earlier
loaded release keeps its ordinary requirement, code and context until explicit
lifecycle replacement. The resolver matches the Memory release's declared
accepted package to the selected provider's exact sidecar; missing or ambiguous
matches reject without a host preference or fallback. No new provider identity,
handler facet or context discriminator is required for this exact uptake.

The existing Memory dependency-profile parent reference shape may carry this
new exact child identity and digest without a new parent schema version. This
admits a new referent; it does not reinterpret or relabel an old child. The
changed reference is committed by the Memory observation binding and the outer
Agent binding. Preparation, currentness, disclosure and operation admission
must use those freshly derived exact bindings; a prior admitted Run, grant or
prepared configuration alone does not authorize the changed binding.

The host selects the distinct nominal `_MemoryObserveStructuredProviderContext`
only from a sealed structured child and the Memory plugin's exact declared
accepted contract requirement. It exposes the one-shot
`infer_retention_structured(text_inputs=..., result_schema=...,
max_output_tokens=...)` callback. `result_schema` is the exact closed ADR-071
schema object; the output-token argument remains optional. Only a complete,
host-validated `ModelInferenceStructuredResponse` returns to the Memory plugin.
There is no ordinary `infer_retention` callback on this context. The original
`_MemoryObserveProviderContext` and `infer_retention` retain their existing
contract and return type. No `hasattr` negotiation, generic invoker, provider
override or silent fallback is admitted. These are host-only context types;
no new public context ABI or Engine worker protocol is introduced.

Memory supplies its static extraction schema and retains all domain checks:
retain/decline consistency, proposition count, uniqueness, bounded scalar text
and private persistence. Core owns only generic schema/value mechanics and
exact mediation. The schema cannot turn output into policy or permission.
Retention instructions, original input order, recalled-context order and the
768-token policy are not changed by this amendment. Token/reasoning tuning is
separate provider or consumer policy, not a substitute for structured validation.
The 2026-09-24 amendment permits provider-local schema instructions under
ADR-071/081. Native JSON-schema APIs are optional implementation details, not
Memory prerequisites. Memory neither enumerates model families nor parses
provider-native wire responses; it still receives only canonical validated JSON.

The exact existing `model.infer.authority_scope.v1` grant for Memory's selected
caller/provider/model/egress/connection is freshly checked. It neither grants
the new package's compatibility nor replaces Memory/outer flow admission.
No grant is migrated, rewritten, revoked or automatically created merely by
this amendment. Missing structured support rejects before inference egress.
Incomplete, stopped, refused or invalid output never becomes a Memory decline
or retained result. Observation failure retains the existing transaction and
`outcome_unknown` rules; an uncertain observation is never automatically retried.

This child is independent of the Agent's main model. ADR-159's current native
MCP profiles retain their exact `model.infer.tools.v1` or
`model.infer.contextual_tools.v1` main binding, scopes and worker callbacks;
their existing bound-Memory role can admit the structured retention child.
Fresh Memory/outer binding admission is required, not a structured native-tools
model mode. Main Engine action/finalizer inference, contextual structured
variants, public Memory contracts, recall and embedding semantics are unchanged.
Schema and result bodies remain transient; durable diagnostics gain no prompts,
Memory text, extraction output, refusal prose or ordinary content hashes.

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

The rebuild runner resolves the exact desired embedding provider using the
ordinary content-free `model.provider_options.v1` contract and validated
non-secret connection settings. Both local and external targets are eligible;
credentials are resolved only inside an authorized embedding invocation. An
external target additionally requires explicit local-owner approval of the
previewed collection and exact target binding. The one Job authorization records
that admission and grants no ambient or reusable corpus access.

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

Core may retain the exact historical v1 descriptor when all semantic leaves
match the current provider's resolved target and its provenance is proven:

- a successful activation for the same plugin identifies the historical runtime
  and its exact provider/capability artifact declaration (or valid pre-declaration
  whole-runtime fallback);
- both the historical and current content-addressed stages verify;
- the historical declaration reconstructs the artifact leaf, and substituting
  only that leaf into the current descriptor reconstructs the stored digest;
- duplicate, malformed, missing or ambiguous evidence denies compatibility.

No old runtime is loaded and no stored vector or private generation is relabeled.
The operation continues to carry the historical descriptor while its separate
binding, capability registry, settings and permission evidence reference the
current runtime. Changes to model revision, dimensions, preprocessing,
normalization, encoding, metric or provider identity require rebuilding.
Provider-declared semantics are a contract: code hashing does not prove model
behavior, and a provider must revise its semantic identifiers when that behavior
changes. Matching dimensions alone never proves compatibility.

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

An artifact-only change may preserve the existing descriptor through the proven
semantic compatibility rule above. A semantic change requires shadow-generation
rebuilding and atomic promotion; settings changes never silently relabel vectors.

Changing a setting, selecting a catalog entry, or holding an ordinary embedding
grant is not authority to disclose an existing corpus. External
revectorization requires the local owner's explicit collection-wide, target-specific
disclosure approval, retained in the Job authorization. Providers must also honor
any additional source restrictions before the first disclosure; a disallowed or
unknown source policy cannot yield a partial cloud generation.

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
runtime loading. Historical compatibility costs bounded reads and verification of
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
