# ADR-123: Dynamic Sequential Agent Run, Memory, Computer, And Run-Delegation Boundary

Date: 2026-07-26

## Status

Accepted

Amended in place on 2026-11-30 with ADR-117/147/159. Before the first public
release, the seven live conversation packages retain their labels and take
fresh commitments to the host-owned history descriptor. The companion fixes
their exact bytes. Admission checks current digests and grants independently.

Clarified in place on 2026-11-27 with ADR-153 for local presentation of
committed file acquisitions in their conversation.

Amended in place 2026-11-25 for explicit Web Shell consent to repeat a
reviewed computer command within the current request. The same live Run,
worker generation, presenter, delegation, predicate, resource, executable,
arguments and working directory are required. Each invocation consumes its
own exact approval and allowance. Closing the presenter or Run discards the
choice. The owner also admits a separate read-only folder choice for the same
request. Only native directory enumeration and file acquisition with enforced
path containment qualify. A file edit or transmission of file contents to a model
requires its own decision. General-purpose commands retain their exact review.

Amended in place 2026-11-05: cancellation of an exactly bound durable turn no
longer assumes its execution authority remains ready after worker return. The
original owner selects `operator_cancelled` for ready authority or
`outer_authority_revoked` for known denial inside the revocation writer. Explicit
callers retain their reason-specific admission checks. After the delegation CAS
wins, cancellation closure admits current ready or denied facts, preserving the
winning reason despite later denial or reapproval. Unavailable evidence, changed
private custody, unknown effects/commits and unproven termination still prohibit
closure. This corrects a stranded running Run after an acknowledged cancellation
request and grant revocation; it grants no new execution or disclosure authority.

Clarified 2026-11-05 with ADR-175: initial challenge preparation, expiry,
approval and invalidation each own one admitted writer. Their native commands
return exact validated receipts; acknowledged commit and confirmed cleanup
replace routine post-commit challenge lookup. A winning decision remains that
writer's result even if a later owner advances the challenge. Receipts grant no
later consumption or effect authority; live custody and the consumption CAS
retain their independent owner. Standalone inspection owns one fresh snapshot.

Clarified 2026-11-04: a known callback or delivery authority denial retains
`binding_or_authority_changed` through settlement and failure closure. Later
reapproval cannot erase that fatal attempt. The original owner may close its
known failure under current ready or denied authority facts; unavailable facts,
unknown effects/commits and unproven worker termination still prohibit closure.

Clarified 2026-11-04 after regression review: a local cancellation reservation
does not suppress normal terminalization; its writer decides from durable facts.
A known no-effect cancellation result preserves that terminal outcome. After
worker return closes external attempt admission, the original Run owner may
finish an already observed durable cancellation request through the same CAS
and handoff, without reopening callbacks or permitting another external attempt.
An acknowledged terminal CAS also survives uncertainty in a later losing
attempt's classification or bounded publication wait. That uncertainty belongs to that attempt;
it cannot erase the owner's acknowledged terminal. Missing terminal acknowledgement
or committed revocation custody still withholds publication through the existing path.

Clarified 2026-11-04 with ADR-121: a Run-owned Recall result passes from the
semantic provider to its existing settlement owner without an intermediate
disclosure read. Exact committed intent custody binds this internal handoff;
it is not destination authority. Settlement preserves the known attempt, and
the actual worker delivery window observes current Memory/Run authority before
enqueue. Standalone Memory consumers retain their own final reveal owner.

Clarified 2026-11-04 with ADR-175: the aggregate terminal writer validates its
acknowledged Move prefix once. Its fixed terminal command changes only the
terminal event, delegation and Run/Job state, so receipt validation consumes
the exact command results and that same writer's detached prefix facts rather
than reconstructing the unchanged history again. Mutation guards, cancellation,
delegation CAS, commit acknowledgement and confirmed cleanup remain required.

Clarified 2026-11-04 with ADR-159/175: an internal host handoff after acknowledged
Move settlement is not a destination disclosure. Its local session bookkeeping
accepts the exact validated terminal Move without opening storage. The actual
worker delivery window observes the current Run, delegation, authority and
acknowledged prefix once before enqueue; a revoked, cancelled or substituted
destination receives no result. No internal acknowledgement grants later effect
or disclosure authority, and no provisional or uncertain settlement can escape.

Clarified 2026-11-04 with ADR-121/175: the Recall claim writer binds the exact
current delegation revision and validates its Memory intent before commit.
After acknowledged commit and confirmed cleanup, the same intent passes to the
one-use invocation owner. Neither a separate pre-claim delegation read nor a
post-claim intent lookup is required. This receipt grants no later effect or
disclosure authority and cannot be acknowledged from a provisional writer.
Clarified 2026-11-05: Web/Image claims likewise bind the delegation revision
inside their writer. Inert command preparation precedes the writer; only its
admitted revision may be rebound there. No separate pre-claim revision read
grants authority, and subsequent effect/disclosure gates remain independent.

Clarified 2026-11-04 with ADR-175 under the approved operation-owned storage
plan: function-tool worker initialization observes current Profile, runtime,
participant and Run facts in one owned read after Computer resource preparation.
It does not repeat that resolver inside the snapshot. The already-consumed launch
handoff validates captured binding, expiry and one-use custody without independent
Profile or turn reads. Inert Run/model owner constructors validate captured identity
without acquiring authority. The initial definition-disclosure gate owns current
facts; later effects and disclosures
retain their own fresh authority. Initial challenge consumption and its strict
readback, worker identity/lifetime and plugin boundaries are unchanged. The initial
gate compares the current canonical turn with the captured turn before any semantic
request, settings, plan or callback authority reaches the worker.
Transferring a consumed Run's presealed Memory pair likewise checks local custody;
its current pair authority belongs to that initial disclosure read.

Clarified 2026-11-04 with ADR-175: model claim also owns the local steering-queue
observation. An empty queue and local transcript materialization add no separate
preparation acquisition. Steering committed after that observation is eligible
for a later model round; actual input application remains an authorized writer.
The claim grants no later provider-disclosure or result-delivery authority.

Amended 2026-11-04 with ADR-175 under the approved operation-owned storage plan:
conversation publication owns its completed Run proof, cancellation observation,
output writes and exact turn receipt in one writer. Immutable Run facts proven in
that transaction are reused while validating its new turn facts. Pure validation
cannot mutate the writer; acknowledged commit and confirmed cleanup replace the
normal post-publication Run inspection. Exceptional uncertainty classification
retains its independent observation and permits no replay.

Amended 2026-11-04 with ADR-095/175 under the approved operation-owned storage
plan: model settlement owns its terminal facts, Context-generation use and exact
receipt validation in one writer. The writer consumes the terminal event it just
appended; no later terminal lookup or Context-use transaction is required. Pure
receipt validation cannot mutate the writer. Only acknowledged commit and confirmed
cleanup release the result; an attempted effect is never replayed after uncertainty.

Amended 2026-11-03 with ADR-175 under the approved operation-owned storage plan:
aggregate Run completion owns cancellation observation, the current delegation
revision, acknowledged-prefix validation, terminal writes and exact receipt in
one transaction. This replaces separate normal cancellation/delegation/prefix
reads and the post-commit receipt transaction. Local freeze only seals existing
acknowledgements. Receipt validation precedes commit; release follows acknowledged
commit and confirmed cleanup. Requested cancellation rolls back normal completion
and transfers to the existing cancellation owner before closing local handoff
admission. Terminal metadata validation does not resolve a Computer resource.

Clarified 2026-11-03 with ADR-175 under the approved operation-owned storage
plan: result delivery owns one coherent acquisition of current Run, delegation,
private turn, Profile, runtime, grants and exact acknowledged Move-prefix facts.
Its pure validators share that observation. Computer resource resolution belongs
to effect admission; delivery validates the captured binding and current runtime
metadata without invoking a resource resolver again. Current authority at release,
worker/cancellation exclusion and exact destination custody remain mandatory.

Amended 2026-11-03 with ADR-175 under the approved operation-owned storage
plan: Observe claim and terminal receipts are validated inside their owning
serialized writers and released only after acknowledged commit and confirmed
cleanup. The terminal writer also validates its supplied Memory facts. This
replaces separate normal-path observation receipt snapshots; it does not replace
aggregate Run receipts, current effect authority or at-most-once Observe custody.
Receipt validation cannot mutate storage or acknowledge custody before commit.

Clarified 2026-11-03: the live Observe ledger retains its exact acknowledged
claim as local, thread-affine custody. Terminal Job/Run states and the claim
event are immutable; repeated claim-affinity checks perform no database work.
Only the issuing ledger may settle that claim, and a settlement attempt retires
it. Current Memory grants, selected-history admission and provider dependencies
remain with their actual effect/corpus owners; a claim is not permission.

Amended 2026-11-03 under the same approved operation-owned storage plan: the
Observe claim writer also owns its exact content-free Memory intent, and the
settlement writer owns the Memory outcome and observation terminal atomically.
Inert intent preparation may precede claim commit; claiming the prepared lane or
disclosing content may not. Current authority is checked in the claim writer and
at actual effect/corpus use. The live owner supplies an outcome draft; no separate
outcome write or provider-fact readback is required. Uncertainty permits no replay.

Amended 2026-11-03 with ADR-122/175 under the approved operation-owned storage
plan: the shared Move lifecycle validates its exact T1/T2 rows and receipts inside
their serialized writer. Acknowledged commit and confirmed cleanup replace a
separate normal-path receipt acquisition. Post-commit custody notifications run
only afterward; validation cannot release an effect or acknowledge settlement.
Unknown outcomes, separate current delivery authority and aggregate Run receipts
retain their existing meaning. Lifecycle construction and acknowledged-prefix
staging are inert; the claim writer validates the complete durable prefix.

Amended 2026-11-03 with owner approval: model-start authority and conditional
writes belong to one serialized writer. An exact closed-command result after
acknowledged commit and confirmed cleanup replaces its routine start readback.
Terminal settlement and subsequent effect authority remain separate. Shared Move
receipt ownership follows the amendment above; aggregate Run receipts remain.

Clarified 2026-11-03: content sealing and its empty acknowledgement are local
protocol operations, with no storage acquisition or grant of effect authority.
Worker affinity, ordering, lifetime and cancellation exclusion still apply.

Clarified 2026-11-03 with ADR-095/175: pure Context preparation validates fresh
Run/model/Memory/Context facts in one acquisition. Computer resource resolution
belongs to actual role admission; selected remote-parent and retained-source
callbacks remain mandatory. Model dispatch still follows fresh participant
resolution and authority observation, with no native transaction spanning it.

Clarified 2026-11-02 with ADR-175's operation-owned command amendment: one
atomic model start may include its child invocation-started fact. Exact intent
and started receipts precede provider execution; no effect spans the transaction.

Amended by ADR-159 on 2026-10-02 only for additive unified-callable v4 model
presentation and correlation. Existing role ownership, approvals, grants, limits,
byte custody and historical packages retain their meanings.

Amended by ADR-159's owner-approved 2026-09-30 temporary-debugger amendment:
previously enabled local diagnostic copies may remain until their bounded expiry,
independently of unchanged execution-custody erasure. They are prepared requests,
not recovered output, durable audit, restart continuation or replay authority.

Amended by ADR-159's owner-approved 2026-09-30 instruction-separation amendment:
the additive contextual-tools v3 Agent profile exclusively uses its optional SDK
instruction callback, with explicit separate handle selections and content-free
selection v3. It preserves contextual-tools v2 authority, artifact custody,
effect settlement and Run limits. Old profiles, callbacks and facts stay exact;
no new worker transport major, provider continuation or execution lane is added.

Amended by ADR-159's owner-approved 2026-09-26 exact-material acquisition
amendment for optional contextual-tools v2 Runs. A distinct registered acquisition
capability and separate exact read/disclosure reviews admit canonical acquired
inputs without widening existing execute packages, initial-input consent, model
encoding or uncertain-outcome semantics.

Amended by ADR-170 on 2026-09-25 for a locally paired remote channel route and
host-owned, route-bound single-use approval presenter. Existing grants remain
conjunctive; remote access and outbound disclosure require separate local
authorization. Local CLI and Web authority are not inherited or impersonated.

Amended in place on 2026-09-25 for content-free approval absence queries. When
the live Run owner proves no computer approval is pending, an explicitly
selected other live presenter in the same actor, authority scope, Shell Origin,
and host generation may receive only `none`. This exact-session read performs
no search or rebinding. Pending packets and every decision retain exact
Run-bound presenter affinity; unavailable ownership and unknown outcomes remain
unavailable or unknown. No public package, grant, or effect authority changes.

Amended by ADR-159's owner-approved 2026-09-22 model-round policy amendment only
for its function-tool execution profiles: a prepared/current `agent.run` policy
replaces their fixed 33-round ceiling, with initial and historical value 33.
The exact captured snapshot belongs to canonical `Job.created` metadata. Plugin
stopping preferences, accepted-turn schemas and published packages are unchanged.

Amended in place on 2026-09-22 with owner approval, coordinated with ADR-147/159:
remove the fixed 16-action and 3600-second upper ceilings from host-owned computer
allowance and delegation lifetime. Current user-configured capability policy is
the operational ceiling. Positive exact-integer and numeric/timestamp
representability checks remain; initial policy values 16/1800, historical accepted
v1 interpretation, exact captured authority and published plugin packages do not
change. The distinct computer predicate-count bound remains unchanged.

Amended in place on 2026-09-21 with owner approval, coordinated with ADR-147/159:
computer allowance and delegation lifetime are capability-policy ceilings,
independent of the selected Engine, not Engine defaults or execution duration.
Current policy fences every new delegated-computer authority admission, including
retained preparation. Sealed requests and historical grants are never rewritten;
tightening blocks an excessive envelope and raising never enlarges it.

Clarified on 2026-09-22: policy inspection projects the owner's field schema for
generic Shell rendering. This read-only description changes neither the closed
policy value nor backend validation, authority, admission or revision semantics.

Amended by ADR-159's 2026-09-16 ordered-text composition amendment only for its
two function-tool profiles: a plugin may select an optional composed model
callback with original handle order and Recall provenance recorded in selection
v2. Existing flat callbacks, selection v1 and published packages stay exact.

Amended by ADR-159's 2026-09-16 optional-attachment amendment for its additive
contextual-tools v2 profile only. Its Agent request v4 retains Core-private
artifact custody but admits zero to eight selected artifacts; old contextual
packages, callbacks and exact grant identities are unchanged.

ADR-147's 2026-09-13 amendment seals explicitly captured ordinary-conversation
computer limits before acceptance and uses them for presenter runway and this
unchanged preparation envelope. Legacy shapes and limits remain exact; no
execution package, approval rule or response-construction sink is widened.
ADR-147's 2026-09-20 amendment additionally captures ordinary conversation response
operators in accepted-event v3 and admits a distinct reviewed conversation sink.
Its separate one-use signed Web review precedes source dispatch; this ADR's
published packages, preparation envelope and execution authority remain unchanged.

Amended by ADR-165 on 2026-09-09 for plugin-declared skill resources and the
optional Run-bound skill-reading context. It adds no effect authority or generic
provider invoker; existing public execution packages retain their bytes.

Amended by ADR-163 on 2026-09-05. Current composition-options v2 adds an opaque
restart-stable computer selection id beside each live resource reference; v1 is
an exact historical identity outside current registration. A v5 durable profile
resolves that id to exactly one ready current binding and then seals this ADR's
unchanged fresh generation-local reference, plan, authority, and approvals. One
computer participant per Run never implies one resource in the runtime, and no
selection by sole availability or fallback is admitted. A closed v4 bridge
exists only for one-time migration and an already accepted nonterminal turn.

Amended by ADR-135 to admit one separately owned, non-authorizing durable
composition-preset family for this exact sequential trusted-host execution
profile. Every Run still performs this ADR's complete resolution, plan,
authority, and approval flow.

Amended by ADR-137 on 2026-08-23 to admit an operation-scoped public activity
sink for sanitized engine summaries and tool lifecycle while preserving
plugin-owned decomposition and Core-owned durable Run truth. It does not expose
raw reasoning, arguments, results, or secrets.

Amended by ADR-147 on 2026-08-27 so a Core-owned durable conversation may use
this trusted-host machinery through an additive conversation-specific profile,
with a refreshable per-operation presenter and an operation-local output
workspace. The outer challenge may be consumed without a second user prompt
only when every computer predicate remains exact `per_operation`; every actual
effect still requires its fresh one-use decision. ADR-147's 2026-08-28
in-place amendment additionally requires each Web turn to seal its exact
request-bound presenter-session selector and prove sufficient preparation
runway before acceptance. Later custody may resolve only that session or its
authenticated rotation successor, never a singleton, latest, or otherwise
inferred presenter session. Its later 2026-08-28 amendment keeps the submitted
current-turn blocks as the sole operative goal and allocates the exact additive
profiles `agent.run.sequential.conversation_trusted_host.v1` and
`agent.run.sequential.conversation_contextual_trusted_host.v1`, semantic
profiles `agent.run.semantics.sequential.conversation_trusted_host.v1` and
`agent.run.semantics.sequential.conversation_contextual_trusted_host.v1`, and
request schemas
`agent.run.request.sequential_conversation.v1` and
`agent.run.request.sequential_conversation_contextual.v1`. The existing generic
sequential contracts, profiles, schemas, and digests remain unchanged and are
not selected for ordinary durable conversations.

Amended by ADR-148 on 2026-08-29 to add two explicit typed callbacks to
additive tool-capable conversation profiles: one bound image-generation role
and one bound Web-search role. The Engine still receives no generic capability
invoker, provider identities, service locator, or ambient tool registry, and
every invocation remains one just-in-time Move.

ADR-148's 2026-08-30 immutable-package correction restores ADR-147's two
conversation-v1 packages to their first-published request-schema and package
bytes. The widened conversation-history text rule receives text request-schema
v2/profile v4 and contextual request-schema v3/profile v5 identities. The
contextual v5 request carries no artifact bytes; Core retains those exact bytes
in private challenge-affine custody for every contextual model callback.
Conversation v1, tool-capable v2/v3, and contextual v4 profiles remain exact
historical packages but leave live source registration and cannot be newly
bound. A bounded historical validator may recognize only their already-recorded
exact profile,
request-schema, component-digest, and package-digest coordinates; that path is
read-only and cannot make a provider eligible, prepare or dispatch a Run, or
confer current authority.

Accepted on 2026-07-26.

Normative companion: docs/adr/companions/2026-07-26-dynamic-sequential-agent-run-and-computer-delegation-contract.md

Amends: ADR-016, ADR-040, ADR-116, ADR-121, ADR-122

Builds on ADR-004, ADR-023, ADR-034, ADR-042, ADR-071, ADR-079, ADR-097,
ADR-115, ADR-117, and ADR-118.

Amended by ADR-124 on 2026-08-14 at the first live CLI/HTTP disclosure
boundary only. The exact provider result, host-synthesized sequential response,
and terminal Run truth remain unchanged. When an exact construction profile is
selected, only a distinct gate-approved disclosure generation may reach its
sink; denial, failure, or uncertainty cannot rewrite lifecycle, reinvoke a
role, materialize an artifact, or fall back to the raw response.

Amended by ADR-125 on 2026-08-15 only for the explicitly selected v2
constructed-disclosure envelope around the first live terminal response. The
execution profile and provider package, `agent.run.provider_result.v1`,
`agent.run.sequential.response.v1`, Job/Run/Move truth, Memory observation,
worker and role semantics, and computer-output flow remain unchanged. The
unselected v1 prepare, challenge, approval, start, result, CLI, and HTTP path
is byte-exact. Only a distinct gate-approved disclosure may reach the selected
sink. Withholding, failure, and uncertainty remain separate from lifecycle
truth; there is no raw-v1 fallback.

The companion is incorporated only for the exact identities, schemas, limits,
state machines, effect ordering, vectors, surfaces, and conformance
requirements inside this decision's scope. Acceptance does not by itself
publish an ADR-117 package, prove provider conformance, or make this profile
production-eligible.

ADR-117 was amended in place on 2026-07-31 to admit the exact
`agent.run.provider_result.v1` provider return as the `agent.run` package's
response-schema role while keeping ADR-116's host-synthesized
`agent.run.response.v1` and this profile's host-synthesized
`agent.run.sequential.response.v1` outside that provider membrane. This removes
the identifier-grammar contradiction only; it does not publish this profile's
package or digests, prove conformance, or grant eligibility.

Clarified on 2026-08-02: only the authenticated, read-only live
computer-operation approval GET used through the same-origin Web Shell proxy
may omit the request `Origin` header, because ordinary browser GET requests
may not send it. If present, `Origin` must exactly match the configured trusted
Shell Origin. Presenter bootstrap and both approval-decision POSTs still
require that exact Origin. The command bearer, exact live Run-bound presenter
session selector, no-store response, and no-effect query semantics remain
unchanged; this narrow transport clarification grants no approval authority.

Amended in place on 2026-08-22 with ADR-042's exact trusted-Shell
reattachment proof. Reload may establish fresh memory-only command and
presenter material for the same live host generation, but it does not resume,
recreate, redispatch, or alter an Agent Run, recover transient output, or turn
this synchronous non-resumable profile into background execution.

Package implementation evidence finalized on 2026-08-01: the inert
`ai.branespace.core.agent_runtime` `0.1.3` manifest now publishes the exact
profile package with package digest
`sha256:883ffc246d1113340401a1b9c247f646a09d92690706aeab518eb538b6d02bf6`.
Its byte-exact semantic document preserves engine-owned callback ordering and
permits at most one Recall over the original input; it adds no pre-strategy
ordering constraint.
This satisfies only the source-package and independently reproduced digest
gate. The external `ai.branespace.core.agentic_engine` `0.3.0` source candidate
declares the exact provided-capability reference and matching provider sidecar
for `ai.branespace.core.agentic_engine.agent_run.sequential_trusted_host`.
Its worker-only handler retains optional one-shot Recall and repeatable bound
model inference under the plugin's private `max_moves` policy and adds one
closed private computer -> model -> computer strategy without importing Core
or another plugin. The current-Core exact-source proof records three ordered
just-in-time Moves, two known-terminal Run-delegated computer operations,
released shared reservations, and deferred one-shot callback delivery while
keeping raw command markers out of Core-managed SQLite and marking response
content non-persisted. This is
source and conformance evidence, not release or execution authority by itself.

Trusted-host implementation evidence recorded on 2026-08-01 first established
a production-shaped, then-private `local.cli` application path that prepares
and persists a real one-use, content-free initial challenge, performs the exact
controlling-terminal `run <fingerprint>` ceremony, and atomically consumes the
same live challenge custody with Job, Run, and finite delegation creation.
There is no lifecycle or worker launch before consumption, and restart cannot
reconstruct the token or launch owner. The clean-exec child still receives only
the sealed semantic request, settings, provider-free computer plan, and bounded
typed callbacks.

The private computer callback now implements both `run_delegated` predicates
and exact controlling-terminal `per_operation` approval. Per-operation T0
persists only content-free approval metadata and creates no Move, allowance,
intent, lock, or effect. Computer T1 atomically consumes that approval when
required, reserves one permanent allowance ordinal, creates and starts the
Move, records intent and the operation, and acquires the shared physical lock
before exactly one ADR-122 supervised provider attempt. Known valid responses
use atomic T2 terminal provenance, relation and Move completion, lock release,
active-operation clearing, strict readback, and the revocation-serialized
one-shot delivery gate. Cancellation invalidates pending approval and shares
the delegation revision fence; uncertainty and fresh-process inspection remain
fail-closed, quarantined where required, metadata-only, and non-resuming.

Public-surface implementation evidence recorded on 2026-08-02: Core now
exposes the profile through `agent-runs sequential-invoke`,
`agent-runs sequential-approve`, sequential inspection dispatch, the accepted
authenticated local HTTP route family, and the host-owned Web Shell presenter
handoff/session/proof path over the same transport-neutral application service.
This removes the public-Core-surface gate only. Production eligibility still
requires the external Agentic Engine, a real leaf model/provider, and the real
macOS current-user computer provider to operate together against the final
exact clean Core and plugin pins, with the complete scoped matrix and external
review passing. Until then, the public surface and existing source proofs are
conformance evidence, not release authority.

Architecture review deliberately accepts this ADR above 400 lines because one
security boundary must reconcile the agent, optional Memory, computer,
approval, worker, and restart decisions without splitting their authority
invariants. Mechanical schemas, matrices, and vectors remain only in the
single named companion.

Amended by ADR-159 on 2026-09-06: only the additive function-tool profiles use binding/context/worker v2, finite callbacks and approval-before-Move consumption; known tool failure completes a Move with separate settlement, while uncertain effects leave the running lifecycle unclosed.
Its 2026-09-08 presenter-key clarification binds each tool-only child key to the existing private parent and exact public Job-session metadata, retaining parent expiry, retirement, and one-use proof semantics.
Its 2026-09-14 no-additional-effect initiation amendment applies ADR-147's existing rule only to original undelegated, unconstructed already accepted Shell turns with per-operation computer/tool approval; direct initial endpoints, one-use custody and independent effect authority remain unchanged.

Amended by ADR-172 on 2026-10-04 for plugin-owned calendar calculation,
canonical scheduled occurrence admission and its explicit, finite deferred
local presentation authority. Only ADR-172's named scheduling boundary changes;
ordinary execution, browser authority and per-effect permissions remain exact.

## Context

The first model-only and Memory-aware `agent.run` profiles have proved exact
binding, authority, one-Move lifecycle, strict child provenance, and
metadata-only restart inspection. The independent Memory and trusted-host
computer contracts are also implemented, and direct supervised computer
execution is available through CLI and HTTP.

The first product proof now needs all four real plugin families together:

```text
agentic-engine plugin
-> exact model provider
-> optional exact Memory provider
-> exact trusted-host computer resource
```

The engine must own a dynamic loop. One model or computer operation may be
followed by another depending on transient results, and the number of Moves is
not a useful proxy for token or inference cost. Core must not impose an
arbitrary Move ceiling, parse an engine's action grammar, or turn an exact-N
proof into the general runtime.

The current Accepted corpus deliberately withholds this authority:

- ADR-116 keeps both current profiles at one Move and requires a new profile
  for dynamic execution;
- ADR-121 admits Memory only through its fixed Memory-aware profile and leaves
  dynamic computer integration unavailable; and
- ADR-122 accepts the computer contract and direct-supervised path but
  explicitly reserves the computer agent role and finite Run delegation for a
  later decision.

Trusted-host computer execution is critical. Approving one dynamic Run is not
equivalent to approving one displayed command: the agent may choose later
commands from model results. A finite delegation therefore needs exact human
consent, resource and principal binding, executable predicates, expiry,
allowance reservation, revocation serialization, shared physical-resource
quarantine, and honest output-disclosure policy.

A synchronous in-process engine callback is also not safely operable as a
production dynamic loop. A provider may hang after its last mediated callback.
The selected engine execution therefore needs a process that the host can
terminate and reap without claiming that same-user Python code is sandboxed.

The ADR admission gate is met. Real external plugins and the completed
multi-Move proof force durable choices over a public profile, critical
authority, dynamic lifecycle, process custody, and cross-plugin disclosure.
Deferral, per-command supervision, in-process execution, a kernel-owned loop,
and a generic capability invoker are materially different alternatives.

## Decision

### One closed product profile

branespace admits one new `agent.run` execution profile:

```text
agent.run.sequential.trusted_host.v1
```

It is synchronous, sequential, and non-resumable. Before Job creation, one
host-authored binding seals exactly:

- one selected agent provider;
- one different-plugin leaf `model.infer.v1` provider and model;
- `memory_mode=disabled|bound`; `disabled` binds no Memory participant, while
  `bound` selects one Memory plugin contributing one `memory.recall.v1` and
  one `memory.observe.v1` provider for the same scope; and
- one `computer.execute` trusted-host resource under exactly one accepted
  ADR-122 platform contract.

Many plugins may remain installed, enabled, activated, and runtime-active.
This profile selects only the exact participants admitted by its mode.
`memory_mode=disabled` means zero Memory provider, scope, grant, preflight,
pin, callback, Move, disclosure, observation, retention, or Memory cost.
Registry order, sole availability, settings, request content, provider code,
and fallback never select or replace a role. The agent provider's
manifest-wide requirements are not widened for its older profiles; the new
runtime requirement owns the optional Memory roles and required computer role.

The host may publish a profile-specific, non-authorizing composition-options
projection for eligible model, Memory, and computer choices. Agent-plugin
settings or UI may keep preferences and propose a default, including whether
Memory is enabled, but the host validates and seals every exact Run binding.
The plugin receives neither registries nor provider discovery, and a saved
preference is never authority or fallback.

The first public initiation path is the direct local operator through
`local.cli` or authority-verified `local.http`, including the host-owned Web
Shell presenter. Plugin-delegated, scheduled, remote, and child-agent
initiation remain unavailable.

### Plugin-owned loop and typed host mediation

The agentic-engine plugin owns goal interpretation, prompt and transcript
construction, action parsing, planning, task/subtask decomposition, semantic
result verification, critique, retry/replan decisions, continuation,
termination, and token/cost/time policy. Core verifies only structure,
authority, lifecycle, policy, binding, and provenance. Core has no Move ceiling
and never interprets an engine's Move-limit, token, cost, or time setting. The
first-party
`agentic_engine` plugin owns `max_moves: int | None = None`; an absent optional
positive-integer setting maps internally to `None`, which means no engine-local
Move limit. Other conforming engines may own a different private continuation
policy.

ADR-159's function-tool profiles additionally enforce an abstract host model-round
admission policy, independently of these plugin preferences. Its captured and
current ceilings limit host-mediated model calls; they do not set a semantic
Move limit, choose Engine continuation, or interpret a plugin setting. A plugin
may plan within its read-only captured budget and report a preference mismatch
through existing public activity, without changing authority or delegation.

Core's generic plugin-settings custody may validate, persist, and transport the
selected agent plugin's own non-secret settings document without knowing any
key. No Core-owned schema, request, binding, authority, runtime requirement,
fact, inspection result, or setting vocabulary names `max_moves`.

The engine receives only an execution-profile-specific operation context with:

- opaque base, recalled-Memory, and transient-content handles;
- the exact `memory_mode`, with recall callable only in `bound` mode;
- one safe, provider-free computer-resource planning projection;
- at most one recall operation over the original input;
- repeatable bound leaf-model inference; and
- repeatable bound computer execution while finite delegation remains.

The callbacks accept canonical role-specific inputs. They accept no provider,
plugin, model, resource, authority, risk, route, deadline, retry, lifecycle,
or budget override. There is no `invoke_role`, generic capability invoker,
provider discovery, registry, service locator, database, event appender,
relation writer, or Job/Run/Move mutator.

The engine's private model-output grammar is not a Branespace contract. Core
does not parse `continue`, `computer_execute`, `final`, or any equivalent
engine strategy value.

### Dynamic just-in-time Moves

Initialization atomically creates and starts one Job and one Run and creates no
Move. Zero-Move success is valid.

Every accepted top-level role callback requested by the engine creates one
next-sequence Move just in time:

- Memory recall;
- leaf-model inference; or
- computer execution.

At most one Move is active. Committed Move sequences are contiguous. The host
records the role-specific pre-effect intent, invokes exactly one bound role
outside Core transactions, commits mandatory terminal provenance, and closes
and strictly reads back the Move before returning its closed, bounded,
provider-free callback result to the engine. For a computer Move, this includes
the exact validated ADR-122 response and retained stream prefixes; Core does
not classify or redact their content. Pure engine computation, content sealing,
and final-result construction are not Moves. Sealing only the worker's supplied
text and acknowledging it requires no database observation; it grants no later
effect or result-release authority. Nested effects already owned by a
role contract, such as Memory's embedding call, retain their own accepted facts
rather than becoming peer agent Moves.

For a model Move, one serialized writer checks current authority and atomically
appends selection, intent and the exact child invocation-started event in canonical
order. A closed command returns their exact validated facts only after acknowledged
commit and confirmed cleanup; no separate preflight, database-wide change comparison
or normal start reread is required. Other start owners retain independent readback
until they provide that contract. Failure before commit rolls back the whole start;
unknown commit or failed cleanup forbids dispatch and retry. A known commit remains
committed even when cleanup fails. The shared Move lifecycle applies the same
acknowledgement rule to its T1/T2 receipts: exact validation remains inside each
writer, while custody acknowledgement follows commit and confirmed cleanup. Receipt
validators cannot mutate storage, including through rolled-back savepoints. These
receipts grant no later delivery authority and do not replace aggregate Run receipts;
the exact companion states the order.

Aggregate Run completion applies the same writer-owned receipt rule. Its writer
validates the frozen acknowledged prefix against canonical Move/provenance facts,
checks the private turn for requested cancellation, selects the current delegation
revision and uses that revision for the terminal CAS. Explicit cancellation
callers still supply their exact reserved revision. A cancellation request observed
before normal completion rolls back that writer and enters cancellation; neither
path replays effects. Frozen local records cannot repair lost acknowledgements.
Before/after receipt validators cannot mutate the transaction. Unknown commit or
unconfirmed cleanup withholds the result without retry; known commit stays known.
The fixed terminal command validates its exact native write results. It does not
change Move facts, relations or approvals; the writer's detached, validated prefix
therefore supplies those facts to receipt validation without a second scan.
Only pure captured Computer binding/runtime metadata is checked at completion;
resource resolution remains an actual-effect responsibility.

Conversation publication likewise owns one writer. It proves the completed Run
and exact private turn, observes cancellation, writes the output graph or cancelled
terminal, and validates the resulting canonical turn facts before commit. The
completed Run facts stay inside this writer; the fixed publication command does
not modify them. Their reuse grants no later effect authority. Native guards
protect pure validation. Acknowledged commit and confirmed cleanup release the
exact terminal without a separate full Run inspection. Failed or uncertain paths
retain explicit classification and never replay the model or Memory effects.

Result delivery acquires its current canonical and authority facts coherently,
including the complete bounded Move prefix. Pure Run, Profile, runtime and Memory
validators consume those facts without independent reads. Delivery inspects the
captured Computer binding and current runtime metadata; it does not prepare a new
Computer resource. Resource resolution and its post-callback authority check remain
at actual effect admission. This avoids unrelated provider callbacks while releasing
a settled result. Remote destination callbacks keep their own fresh authority checks.
Revocation committed before the delivery observation withholds the result, and the
local cancellation lock spans the final decision and bounded enqueue.

Core imposes no successful Move-count ceiling and carries no agent token,
monetary-cost, inference-cost, or time budget. Generic sequence overflow,
bounded IPC, one-active-Move enforcement, cancellation, authority revocation,
critical computer allowance, and process custody remain platform safeguards,
not engine strategy or inference accounting. ADR-159's separate function-tool
profiles retain their model-round admission policy and structural tool capacities;
that bounded exception does not add those limits to this ADR's other profiles.

A contract-valid empty Memory result or known computer response, including a
nonzero exit or a valid launch/cancel/deadline/output-limit observation,
completes its Move and may inform the engine's next decision. A model or
Memory provider failure, malformed callback/result, authority or binding
drift, worker protocol violation, or structural provenance failure is
Run-fatal in this first profile. A known failure preserves the completed
prefix and may add at most one final failed Move. No recoverable failed-Move
grammar is admitted.

### Optional Memory remains autonomous

In `bound` mode, Memory remains pull-based and plugin-owned. Recall receives
only the original input and uses ADR-121's exact binding, active-generation,
vector-space, authority, recipient, and downstream-flow rules. Recalled
content remains untrusted data and gains no instruction or computer authority.

The initiating surface explicitly selects `memory_mode`. Bound mode also
selects one Memory scope. A process-local, challenge-affine owner prepares the
exact Recall and Observe coordination once and transfers that same ownership
into the consumed Run; Core never reconstructs a provider binding or opaque
active-generation pin from a digest. Disabled mode creates no such owner.

Only in bound mode, ADR-121's observation remains host-coordinated over the
original input after a known terminal agent outcome. On every live
known-terminal path, the owning process must attempt it exactly once before the
effect-owning start winner or terminalizing cancellation winner finalizes or
returns that outcome; the engine cannot suppress or replace it. It remains its
own Memory operation rather than reopening a terminal Run or manufacturing an
agent Move. Observation uncertainty does not rewrite an already known agent
outcome. Process or owner loss before claim may omit delivery, but that path
cannot finalize or return the effect-owning terminal command and restart never
redispatches it. Disabled mode reports its observation lane as `disabled`.

The observation claim and terminal writers own exact receipt validation under
native exclusion. Their facts become usable only after acknowledged commit and
confirmed cleanup; an independent normal receipt acquisition is unnecessary.
The terminal writer validates the exact supplied Memory facts in the same cut.
Known rollback, unknown commit and committed cleanup failure retain their
distinct meanings and never permit replay or an unconfirmed result to escape.
The live issuing ledger owns acknowledged claim custody, rather than reacquiring
immutable terminal and claim facts at each helper boundary. Custody cannot be
reconstructed from event IDs, copied to another ledger/thread, or reused after
settlement begins. Memory still admits each actual effect and corpus operation
against its selected history, current grants and provider dependencies.

The claim transaction appends both its observation claim and exact Memory intent.
The settlement transaction appends the Memory outcome, if known, and observation
terminal together, deriving their event references inside that writer. Raw intent
preparation is inert; it does not claim the lane, disclose input or admit an effect.
The live owner returns a content-free outcome draft for settlement. Its acknowledged
intent receipt and the settlement's canonical cardinality check replace independent
provider-fact readback. Standalone Memory operations retain their own claim/settle
owner through the same Memory intent/outcome contracts.

### Finite trusted-host Run delegation

The 2026-09-21 ownership amendment assigns the configurable maximum operation
allowance and delegation lifetime to the stable `computer.execute` capability's
`computer.execute.policy.run_delegated.v1` authority profile. These are policy
ceilings for mediated computer authority; they are neither an Engine's iteration
budget nor a maximum Engine runtime. Engine strategy, its defaults, and user
configuration of those defaults remain plugin-declared settings. This policy
requires no concrete Agentic Engine dependency. The 2026-09-22 amendment removes
the former fixed 16-action and 3600-second upper bounds: only current configured
policy provides these operational ceilings. Values must remain positive, exact
integers within the shared numeric representation, and deadline arithmetic must
remain representable. These validation requirements do not install a replacement
operational limit. Computer predicate cardinality remains independently bounded.

The policy owner defines its fields and validation bounds once and exposes their
read-only schema with the current policy snapshot. The Shell renders that schema
without owning a second list of field names, labels or bounds. These policy
fields have a positive minimum and no artificial maximum in the schema. Schema
metadata describes the policy; it cannot replace exact representation validation
or grant authority.
It is not plugin settings, an executable form, or a generic policy registry.

The Shell presents the current policy envelope and explicitly requests it;
other callers may explicitly request a narrower envelope. A request above a
current ceiling is rejected, never silently clamped. The default policy ceiling
in the absence of canonical configuration is 16 operations and 1800 seconds.
Valid saved numeric values from the former ADR-159 app-wide request template
are carried forward through new canonical Setting events, without changing old
events. Migration preserves any already established destination policy and fails
closed on inconsistent legacy custody; read-only inspection does not migrate.

Policy replacement uses canonical-revision compare-and-swap. It serializes with
delegation creation and computer-operation admission through the existing
transactional authority fences. The sealed request is checked against current
policy at preparation, authority consumption and every new computer admission;
retained preparation and an earlier approval cannot bypass a tightened ceiling.
If the sealed envelope exceeds current policy, no new computer admission occurs.
The host neither edits that envelope nor extends its expiry or allowance after
policy is raised. Already admitted effects retain their settlement owner and
uncertain-outcome rules; cancellation, revocation and settlement remain possible.
Policy editing grants no execution permission and introduces no effect replay.
The exact companion fixes the closed policy values and event custody.

Computer authority is computer-specific. Before Job creation, a one-use
challenge must be approved over the exact Run and role plan through either the
`local.cli` controlling-terminal presenter or the host-owned trusted Web Shell
presenter. An HTTP bearer proves only `local.http` origin and authority scope;
it is not human consent. The Web Shell transports a one-use presenter proof
produced under its exact host-issued, memory-only presenter-session key and
bound to the exact challenge, plan commitment, fingerprint, operator scope,
presenter session, nonce, and expiry. Plugin UI may ask the Shell to present
approval but cannot render trusted approval chrome, produce or hold that
proof, or approve its own request. Raw `confirmed`, `approved`, or equivalent
Boolean fields always reject.

The approved Run delegation binds one pre-lifecycle invocation identity, its
eventual Job and Run, the agent profile and provider artifact, complete role
binding, exact computer provider contract and artifact, resource, principal,
physical-resource lock, `trusted_host` /
`containment=none` claims, exact working directory, closed executable or
advertised-shell predicates and each predicate's
`run_delegated|per_operation` approval requirement, finite positive operation
allowance, finite expiry, concurrency one, provider limits, and the fixed
transient computer-result destinations to the same worker, exact bound
model/egress, and initiating local operator.

`run_delegated` predicates need no later command approval. A request matching a
`per_operation` predicate enters one bounded pending-approval state before
computer T1, Move creation, allowance reservation, intent, lock, or provider
work. The trusted CLI or Web Shell presenter shows the exact request and binds
one-use consent to its Run, worker generation, delegation revision, predicate,
request commitment, resource, principal, destinations, nonce, and expiry.
Denial or approval expiry creates no Move, consumes no allowance, performs no
computer effect, and fails this first-profile Run; cancellation cancels the
Run, and owner or proof uncertainty fails closed. This fatal v1 rule prevents
an engine from generating unbounded approval prompts outside Move or computer-
allowance accounting. Approval cannot widen, alter, or replay the request.

The delegation cannot be widened, renewed, extended, rebound, or replenished.
The engine receives no authority token. A shell predicate explicitly
authorizes agent-selected shell arguments under the displayed dialect and
warning; one shell invocation may produce arbitrarily broad or persistent
effects despite finite admission count.

Revocation and operation admission serialize on the same delegation revision.
If revocation wins, no Move, allowance reservation, intent, or provider work
occurs. If admission wins, its allowance ordinal is permanently consumed;
revocation blocks later admissions and supplies only best-effort
operation-affine cancellation. Expiry blocks later admissions and does not
claim rollback or automatic cleanup of an in-flight effect.

Every computer effect atomically reserves its allowance ordinal, creates and
starts its Move, records its metadata-only intent and operation, and acquires
the same alias-collapsed physical-resource lock used by the direct-supervised
path before one provider attempt. The agent path does not call the
direct-supervised application service; both paths converge only on the lower
mounted resource, provider-supervisor, reservation, and quarantine safety
spine.

Unknown dispatch, provider custody, IPC, terminal commit, or readback never
refunds authority, retries, selects another provider, returns output, or admits
another Move. An intent without a proven terminal quarantines every alias of
the physical resource across both direct and agent paths.

Every known, bounded, validated ADR-122 response admitted by computer T1
records terminal provenance, completes its Move, clears the active operation,
and is strictly read back even if cancellation has revoked the Run. After that
durable path, a gate serialized with revocation returns the transient response
automatically and exactly once only while the same callback owner and worker
remain live and unfrozen and the delegation remains
`active|exhausted|expired`. Revocation, freeze, or worker death suppresses the
frame without undoing the known operation. On the delivered branch, the engine
may use the response to plan later work and may include response-derived
content in later inference only through the exact bound
leaf-model/provider/egress callback already displayed and sealed for the Run.
That later call still requires ordinary exact model authority, but computer
output creates no additional approval, grant, permission lookup, or per-output
seal. `computer_output_flow_id` is an auditable destination invariant, not
bearer authority or a second permission system. Host-mediated delivery to
Memory, durable storage, another plugin/agent, an alternate model/egress, or
an external destination remains forbidden without a separate contract and
authority.

A confirmed file acquisition under the exact read review establishes custody
of that immutable version in its conversation. ADR-153 v7 may present it
through the matching verified local renderer. Selecting it for model input
requires the separate recipient-bound disclosure review.

### Killable per-Run engine worker

The selected dynamic handler executes only through one dedicated clean-exec
worker process for that Run. Atomic challenge consumption plus Job, Run, and
delegation creation is the one launch fence. Only after strict readback may the
winner launch one worker, load the exact activated handler artifact, and
complete a bounded identity handshake before receiving semantic input. An
ordinary in-process handler is ineligible for this profile.

This is one narrow amendment to ADR-016's exclusive-import rule. Ordinary
runtime loading still imports and validates the plugin registration entrypoint
and stages the immutable worker launch recipe. Only the new profile's
per-Run child bootstrap may subsequently import the one exact activated
dynamic-handler module from that recipe. The parent, source inspection,
queries, generic invocation, and every other profile remain unable to lazy-load
plugin code.

The host remains the only lifecycle, model, Memory, and computer mutator.
Typed callback traffic crosses bounded, ordered, one-in-flight IPC. Retained,
reentrant, concurrent, trailing, cross-Run, stale-generation, or malformed
traffic revokes the session. Success requires callback freeze, no active Move,
one valid final result, normal protocol close, and exact termination evidence
for the same worker generation. No worker substitutes after Run admission.

Operator cancellation, outer authority revocation, host shutdown, worker
protocol failure, or session failure terminates and reaps the exact worker,
using bounded graceful termination followed by forced termination when
needed. Killing the engine does not prove that an already dispatched provider
effect, trusted-host descendant, or side effect stopped.

This boundary provides process-lifetime, callback-custody, and failure
isolation only:

```text
plugin_code_containment = none
```

It does not claim filesystem, network, credential, subprocess, descendant,
confidentiality, resource-quota, secure-erasure, or hostile-plugin
containment. The selected agent plugin is trusted same-user code and can bypass
the mediated computer callback through ordinary operating-system access. The
finite allowance, predicates, quarantine, and output-destination invariant
constrain only conforming host-mediated callbacks; the trusted approval plan
and warning must say so explicitly. Marketplace execution of untrusted plugin
code remains gated on a separately accepted sandbox and trust policy.

### Terminalization, cancellation, and restart

Success requires a frozen context, a canonical contiguous terminal Move
prefix, no active computer operation, no prepared or approved operation
approval, unchanged immutable authority scope and binding, normal worker
termination, exact terminal provenance, atomic Job/Run completion, and strict
readback. Normal computer-delegation exhaustion or admission-only expiry may
still close successfully; revocation or quarantine cannot. Previously
terminal Moves are never rewritten.

Known failure or cancellation closes the Job and Run once when every relevant
effect outcome is known. Commit or effect uncertainty preserves the exact
running prefix, returns `outcome_unknown`, and creates no guessed lifecycle,
terminal fact, relation, retry, refund, or response.

The first profile has no checkpoint, lease, yield, rebinding, background
continuation, or restart resumption. Process or worker-generation loss revokes
every live handle and makes the old delegation inadmissible. Fresh inspection
is read-only; the first later mutating access must fail closed and attempt the
companion's exact stale-generation revocation without recreating the engine,
redispatching a role, reconstructing transient history, or recovering lost
final text. A new Run requires a new exact selection and fresh approval
through either the trusted CLI controlling-terminal presenter or the
host-owned Web Shell presenter.

A browser reload or close is not host-generation loss. Once the HTTP start
lane has accepted a Run, loss or cancellation of its response task does not
signal, cancel, or redispatch the shielded server-owned execution. The exact
ADR-042 reattachment proof may later establish a fresh presenter and command
session for metadata-only inspection and live control that the Run's existing
contracts admit. It neither recovers transient goal/output content nor makes
the current synchronous response a durable conversation. Product surfaces
must describe those limits honestly.

CLI and HTTP use the same transport-neutral application service for challenge
preparation, trusted presentation and approval, invocation, optional
operation approval, cancellation, and metadata-only inspection. HTTP
invocation and cancellation use separate opaque idempotency-key namespaces;
approval proof consumption uses its own one-use presenter state, never command
idempotency or bearer authority. CLI creates no HTTP idempotency rows. CLI
cancellation is only a foreground interrupt handled by the live invocation
coordinator; there is no standalone fresh-process CLI cancel command.
Duplicate, disconnected, serialization, or response-delivery paths never
reinvoke the engine or a role.

### Stewardship and evolution

`ai.branespace.core.agent_runtime` stewards the new agent contract/profile
identities and any later exact ADR-117 package, plus the binding, authority,
runtime requirement, provider membrane, lifecycle metadata, event, relation,
and response identities.
`ai.branespace.core.computer_resources` stewards the distinct Run-delegation
and run-delegated computer-execution identities. Stewardship grants no
provider monopoly, selection, authority, or implementation ownership.

The existing model-only and Memory-aware profiles, the ADR-122 platform
packages, and the direct-supervised normative companion remain unchanged.
Any incompatible callback, authority, trust, lifecycle, or resumption
semantic requires a new versioned profile or contract.

That rule also applies to request validation. The byte-exact generic
`agent.run.sequential.trusted_host.v1` and generic contextual v1 packages remain
live for their already-admitted CLI/HTTP callers. Ordinary conversations use
the text-v4/contextual-v5 pair. ADR-159 adds five function-tool profiles. Frozen conversation v1,
tool-capable v2/v3, and contextual v4 are historical. Their validation is a distinct, non-authorizing parser selected
only by an already-recorded immutable package coordinate. It cannot participate
in source discovery, provider compatibility, preset availability, preparation,
dispatch, or retry. For the seven live conversation profiles, Core commits to
the selected history's count and digest and retains the underlying content.
An Engine positions opaque handles for an independently authorized model call.

Kernel domain/services own closed values, generic policy and grants, lifecycle
validation, facts, and relations. The exact agent-run application coordinator
owns callback lifetime; the computer-execution application boundary owns Run
delegation and the shared reservation/quarantine spine; app runtime owns worker
and provider-supervisor process custody; the data layer owns SQLite CAS; and
plugins own strategies, effects, settings, and private data. Kernel imports no
process/IPC, presenter, Memory-strategy, or provider implementation code.

## Alternatives Considered

- **Defer the all-plugin proof.** Rejected because all four real plugin
  families and the completed dynamic substrate now create concrete product
  pressure.
- **Require approval for every command.** Rejected because it prevents ordinary
  autonomous runs. The plan instead seals each predicate as Run-delegated or
  per-operation; the independent direct-supervised profile remains available.
- **Let the engine own process execution or import the computer plugin.**
  Rejected because resource authority and provider substitution would become
  private engine behavior.
- **Expose a generic capability or role invoker.** Rejected because it creates
  ambient authority and a speculative plugin RPC platform.
- **Place a fixed Move cap, token accounting, or cost accounting in Core.**
  Rejected because those are engine/provider semantics; only critical
  computer authority is finitely delegated here.
- **Run the dynamic handler in process.** Rejected because a stuck engine
  cannot be terminated reliably.
- **Claim the worker is a sandbox.** Rejected because a same-user process does
  not contain trusted Python code from the host.
- **Resume after restart.** Rejected because transient engine state,
  checkpoint fencing, leases, and deterministic re-entry are not available.

## Consequences

branespace now has authority to implement the first complete local agent loop
through independently installed agent, model, optional Memory, and computer
plugins without moving their behavior into Core or coupling them directly.

The cost is deliberate profile-specific coordination, a new computer
delegation state machine, a killable worker and IPC membrane, strict
cross-profile physical-resource serialization, and content-free lifecycle
provenance. The trusted-host role remains powerful and honestly uncontained.

This decision adds no generic role framework, hostile-plugin sandbox,
multi-agent delegation, parallel Moves, multiple Memory participants,
multiple computer resources, isolated-workspace fallback, PTY/background
session, artifact materialization, secret injection, automatic retry,
checkpoint, recovery, rebinding, scheduler, or worker pool. It admits only the
host-owned approval surfaces needed by CLI and the Web Shell, not plugin-owned
security UI or a generic GUI framework.
