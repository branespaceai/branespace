# ADR-116: Agent Run Authority, Durable Runtime, And Bounded Proof Profile

Date: 2026-07-10

## Status

Accepted

Amended with ADR-040/153/159 on 2026-11-23. Once a conversation admits live app
data, every subsequent history disclosure requires that conversation's recorded
consent for the actual recipients. The ordinary Profile grants also apply.

Amended by ADR-144 on 2026-08-26 to add two distinct single-Move conversation
artifact profiles with a separately versioned provider/public result. The
existing profiles and their text-only result retain their exact meaning.

Accepted on 2026-07-10.

Clarified 2026-11-05 with ADR-175: single-Move initialization, model claim and
settlement, and terminal closure use owned phases with canonical validation.

Amended in place on 2026-07-14 to add honest direct local-operator CLI and HTTP
initiation while preserving the accepted plugin-caller contract.

Amended in place on 2026-07-16 to clarify that agentic Move-limit policy,
token/cost accounting, time policy, and termination policy belong to the
agentic-engine plugin while preserving all accepted single-Move v1 semantics
and Core-owned authority enforcement.

Amended by ADR-121 on 2026-07-17 to admit the distinct
`agent.run.single_move.memory_aware.v1` profile and exact Memory roles without
reinterpreting the model-only profile.

Amended by ADR-123 on 2026-07-26 to admit
`agent.run.sequential.trusted_host.v1`, a dynamic sequential non-resumable
profile with zero or more just-in-time Moves, optional correlated Memory, one
finite Run-delegated computer role, and one clean-exec per-Run engine worker.
The engine owns semantic task and subtask verification, continuation, and
termination; Core retains authority, lifecycle, provenance, and no
Move/token/cost/time strategy. The existing single-Move profiles remain
unchanged.

Amended in place on 2026-08-21 to admit explicit trusted-Shell management of
the exact leaf-model grant for one prepared direct model-only profile, while
preserving independent grant enforcement and prohibiting silent authorization
or Run submission.

Amended by ADR-134 on 2026-08-22 to let a separate Core-owned conversation-turn
service asynchronously invoke the unchanged model-only profile and retain its
validated public request/result as object-backed messages. The profile's
binding, authority, one-Move execution, and terminal semantics remain
unchanged.

Amended by ADR-136 on 2026-08-23 to admit the separate
`agent.run.single_move.contextual.v1` profile. It preserves the one-Move proof
shape while selecting exact artifact versions and the distinct contextual
model-inference contract; the model-only v1 profile remains unchanged.

Amended by ADR-137 on 2026-08-23 to admit a bounded, transient, Core-owned live
activity sink for actual provider deltas and sanitized engine/tool progress.
Activity is not lifecycle truth or raw chain-of-thought.

Amended by ADR-138 on 2026-08-24 to admit the distinct
`agent.run.single_move.conversation_history.model_only.v1` and
`agent.run.single_move.conversation_history.contextual.v1` profiles. The exact
bound agent provider owns context composition through a restricted,
operation-scoped host source and needs a separate exact history-egress grant
in addition to leaf-model authority; the existing model-only and contextual
profiles remain unchanged.

ADR-117 governs source capability-contract packages. ADR-118 governs
activated runtime artifact identity and provider contract sidecars; it does
not change `agent.run.binding.v1`.

Amended by ADR-159 on 2026-09-06: only the additive function-tool profiles gain the finite host broker, private transcript and known tool-settlement observations; existing Agent packages, caller identity and lifecycle semantics remain immutable.

## Context

Durable agent execution is not a model transformation. An agentic engine may
interpret goals, decompose work, plan, reflect, coordinate other agents, use
memory, and orchestrate computer resources. Those behaviors need durable
authority and causality, but they do not belong in `model.infer` or in the
kernel's implementation.

The first real consumer needed a bounded proof that Core's Job, Run, Move,
event, relation, authority, and revocation primitives can support an
independently installed agent provider without exposing runtime mutation or
ambient capability access to plugin code.

## Decision

branespace accepts the distinct high-risk capability `agent.run`. Its first
accepted execution profile is the stable compatibility identity
`agent.run.single_move.model_only.v1`.

That profile is a bounded conformance proof. It creates one Job, one Run, one
sequence-1 Move, and admits one bound leaf-model attempt. Its fixed cardinality
is a property of this exact versioned profile, not the general architecture of
`agent.run`, not a kernel-owned reasoning loop, and not the first member of a
required `one_move`, `two_move`, and `three_move` profile ladder.

The permanent ownership boundary assigns authority, typed bindings, capability
policy, scoped-grant enforcement, durable Job/Run/Move primitives, lifecycle
events, provenance, revocation, and strict inspection to the kernel.
Agentic-engine plugins own the harness, loop, decomposition, planning,
reflection, continuation, Move-limit policy, token/cost accounting, time
policy, termination policy, and orchestration strategy. Role-provider plugins
own concrete memory, computer-resource, tool, channel, device, model, and other
strategies or integrations.

Core assigns identities and validates admitted state transitions. It does not
decide how many logical steps a general agent needs, how a goal is decomposed,
or when an engine should stop. Another accepted profile may let the engine make
those dynamic decisions and apply its resource policy while Core mediates
authority and role bindings and enforces generic lifecycle rules and
provenance. ADR-123 later accepts one such exact profile; it uses a distinct
versioned contract rather than reinterpreting this v1 proof.

## Bounded Proof Semantics

`agent.run.single_move.model_only.v1` fixes one explicitly selected agent
provider; one different-plugin terminal model provider and model id; one
host-created Job, Run, and sequence-1 Move; one accepted bound model callback;
one strict child model fact chain; one host-authored Move/model relation; and
one host-owned terminal outcome. It has no tools, retry, continuation, child
agent, or second Move.

Provider code owns goal interpretation, prompt construction, and transient
text-output interpretation. Core owns route binding, authority, ids, durable
metadata, proof-profile cardinality, lifecycle mutation, provenance, failure
closure, and public response synthesis.

## Contract Identities

The external compatibility surface of the bounded proof remains:

```text
capability                         agent.run
execution profile                  agent.run.single_move.model_only.v1
agent authority schema             agent.run.authority_scope.v1
binding schema                     agent.run.binding.v1
runtime requirement schema         agent.run.runtime_requirement.v1
request schema                     agent.run.request.v1
provider result schema             agent.run.provider_result.v1
public response schema             agent.run.response.v1
Job metadata schema                agent.run.job_metadata.v1
Move metadata schema               agent.run.move_metadata.v1
model-intent payload schema        agent.run.model_inference_intent.v1
failure payload schema             agent.run.failure_closure.v1
Job type                           agent.run.v1
Move type                          agent.run.model_inference.v1
agent provider role                agent.run.agent_provider
bound model role                   agent.run.model_provider
agent runtime event source         kernel.agent.runtime
model-intent event                 kernel.agent.move.model_inference.intent_recorded
failure-closure event              kernel.agent.run.failure_closed
Move/model relation                core.move.attempted_model_inference
```

Direct local-operator initiation adds only provenance versions around that
same provider and execution-profile membrane:

```text
initiator schema                    agent.run.initiator.v1
direct-operator Job metadata        agent.run.job_metadata.v2
direct-operator model intent        agent.run.model_inference_intent.v2
direct-operator failure closure     agent.run.failure_closure.v2
direct-operator outer trace         capability trace payload schema version 2
local operator actor                local.node.operator
direct authority mode               direct_command
```

The v1 Job, intent, failure, and trace shapes remain valid only for an actual
caller plugin. The v2 provenance shapes do not change `agent.run.request.v1`,
`agent.run.provider_result.v1`, `agent.run.response.v1`,
`agent.run.binding.v1`, provider eligibility, or the bounded Move cardinality.

The identities and durable boundary rules in this ADR are architecture
authority. Exact field catalogs, canonical vectors, and crash-state matrices
remain pinned implementation-contract evidence until an exact ADR-117 package
is accepted; the historical design specification is not a hidden normative
layer. External eligibility therefore requires an immutable Core pin and
cross-repository conformance proof. A schema, authority, cardinality, terminal,
or relation semantic cannot be changed incompatibly under the same v1 identity.
A materially different runtime requires a new versioned profile or schema.

## Request And Result Boundary

`agent.run.request.v1` contains schema version `1`, one or more non-empty text
goal blocks, and optional empty metadata. It contains no provider, model,
binding, lifecycle, tool, retry, limit, authority, or routing field.

The provider returns `agent.run.provider_result.v1`: schema version `1` and one
or more non-empty text output blocks. It cannot return durable ids or lifecycle
state. After strict durable success, Core synthesizes `agent.run.response.v1`
with the host-generated Job, Run, and Move ids plus the validated transient
output. Failure and `outcome_unknown` have no successful response envelope.

The v1 boundary is text-only because its bound `model.infer` contract is
text-only.

## Admission And Explicit Binding

The bounded proof uses the dedicated commands `kernel.agent_runs.invoke`,
`kernel.agent_runs.authority.grant`, and
`kernel.agent_runs.authority.revoke`.

The original plugin-caller form admits the host-supplied `local.cli` origin.
The direct local-operator form admits `local.cli` and authority-verified
`local.http`. Generic capability invocation and generic HTTP
preflight/invocation still reject `agent.run`; the HTTP form is a distinct
typed command governed jointly with ADR-040.

For an HTTP-initiated run, the bound `model.infer` child retains `local.http`
as provenance. This does not expose direct HTTP model inference: the generic
HTTP invocation and public preflight surfaces continue to reject it, while the
already-admitted agent operation uses the provider plugin's exact model grant.

The dedicated invocation service receives an explicit agent provider, model
provider, and model id. Plugin-delegated invocation also receives the original
caller plugin. Direct local-operator invocation receives no caller plugin and
uses the host-authored `agent.run.initiator.v1` value instead. No registry
order, sole-candidate fallback, request metadata, setting, environment value,
or provider code may choose any identity.

An eligible provider must provide high-risk `agent.run`, require
`model.infer`, register one context-aware handler, and declare one runtime-owned
requirement for `agent.run.single_move.model_only.v1`. Core derives the closed
`agent.run.runtime_requirement.v1` object and its digest. Missing, duplicate,
stale, unsupported, caller-supplied, or manifest-mismatched declarations fail
closed.

Core creates `agent.run.binding.v1`, binding the exact agent provider, exact
different-plugin leaf model provider, selected model, activated manifest
digests, execution profile, model authority digest, and runtime requirement
digest. The bound model provider must be active, handler-ready, non-composite,
and have no downstream model requirement. Caller and provider cannot supply or
override the binding or its canonical digest.

The binding intentionally does not contain an ADR-118 runtime artifact
revision. Any future durable cross-generation profile must decide artifact
pinning explicitly rather than changing `agent.run.binding.v1`.

## Authority

Admission is conjunctive and fail-closed:

- the original caller is runtime-active and its manifest requires `agent.run`;
- the caller holds exact `agent.run.authority_scope.v1` authority for the
  selected agent provider, profile, complete bound model scope, and binding
  digest; and
- the agent provider plugin independently holds exact
  `model.infer.authority_scope.v1` authority for the same leaf provider and
  model.

The first two bullets apply to plugin-delegated invocation. Direct
local-operator invocation replaces them with a named, one-attempt
`direct_command` authority admitted by trusted CLI composition or by the
ADR-040 HTTP authority boundary. It does not create a caller plugin, manifest
requirement, scoped `agent.run` grant, reusable handle, or background
delegation. The exact binding and authority-scope digest are still host-derived
and recorded, and the selected agent provider's independent exact
`model.infer` grant remains mandatory at every existing revalidation point.

Either ADR-138 history profile additionally requires the exact bound agent
provider plugin to hold
`agent.run.conversation_history_egress_authority_scope.v1` under
`model.infer`. The scope seals the history execution profile, complete leaf
model scope, binding digest, disclosure class, and closed selection-contract
digest. This applies to plugin-delegated and direct invocation. Core requires
the unchanged leaf-model grant and the history grant from one current
permission snapshot before any history materialization or handle issuance and
again immediately before the bound model callback. Neither substitutes for
the other or for plugin-delegated outer `agent.run` authority. Legacy profiles
remain leaf-only and gain no history meaning.

`local.node.operator` is bounded provenance for the local surface principal,
not proof of a particular human identity. Plugin UI code cannot claim it or
receive the HTTP bearer. Trusted shell code may submit a typed operation after
human interaction; providers receive only the restricted operation context.

Before submission, trusted Shell code may explicitly ask Core to inspect,
grant, or revoke only the selected prepared profile's required leaf-model
authority under ADR-040 and ADR-079. Presets and onboarding remain composition
intent, never grants. Loading or selecting a profile cannot authorize it; the
grant action cannot submit a Run; and an uncertain grant result cannot trigger
an automatic mutation retry or Run. Core re-derives the exact binding and
provider ownership for every authority operation and every Run admission.

Generic unscoped grants do not substitute for either exact grant. Core derives
grant scopes from active runtime descriptors and explicit host selection;
callers cannot author opaque authority payloads. Activity, route, requirement,
and every profile-required grant are checked at their accepted custody
boundaries. Read failure, revocation, or runtime drift fails closed.

## Restricted Provider Context

The agent provider receives a distinct `AgentRunProviderInvocationContext`
containing immutable schema/profile/binding metadata and only:

```python
context.invoke_bound_model_inference(payload)
```

It exposes no Job, Run, or Move id or mutation method; no connection or secret
resolver; no generic capability invoker; and no event, relation, transaction,
database, registry, handler, or service-locator access.

Core injects the bound model id. Provider-supplied model or route fields fail.
The first callback attempt consumes the v1 allowance before validation. Zero
calls, another call, invalid input, override attempts, reentrancy, cross-thread
use, ignored child failure, or retained post-return use fails the operation.
Handler return or raise atomically freezes and revokes the thread-affine
operation scope. Neither provider is reinvoked during failure handling.

ADR-138's two conversation-history profiles receive a separate,
profile-specific invocation context; they do not widen the model-only context
above. The exact bound agent provider receives one restricted history source
and one bound model callback. It may call
`read_bounded_conversation_history()` exactly once to receive Core's already
hard-bounded, materialized immutable snapshot, then make at most one model
callback with the full ordered handle tuple issued by that snapshot. Core
requires exact tuple equality; no subset, substitution, duplicate, or reorder
is admitted. There is no provider candidate-selection or second
materialization callback. Core exposes neither source material nor accepted
handles until both exact model grants pass the first ADR-138 revalidation, and
the callback performs the second. The history text profile calls the existing bound
`model.infer` contract, while the history contextual profile calls ADR-136's bound
`model.infer.contextual.v1` contract with only current-turn attachments. Both
preserve one Job, one Run, one Move, and at most one leaf-model attempt.

## Durable Lifecycle And Provenance

All admission and binding complete before lifecycle creation. A denied,
invalid, ambiguous, unavailable, or unbound request creates no agent Job, Run,
or Move.

One initialization transaction creates and transitions the Job from `queued`
to `running`, its Run from `queued` to `running`, and its sequence-1 Move from
`pending` to `running`. Current authority and the initialized prefix share the
subsequent pre-dispatch observation. Scoped canonical commands retain kernel
validation and register only their own writes in the selected transaction.

Provider code executes outside database transactions. Core is the only direct
mutator. Actor attribution identifies the original caller plugin for v1 Job
facts or `local.node.operator` for direct-operator v2 Job facts. The agent
provider remains the actor for Run/Move and agent provenance facts. Attribution
does not grant mutation power.

The direct-operator v2 Job, model-intent, failure-closure, and outer-trace
payloads embed the same closed `agent.run.initiator.v1` value. Strict
inspection rejects mixed initiators, false caller-plugin attribution, origin
drift, authority-mode drift, or v1/v2 provenance mixing.

Before the model side effect, Core records
`kernel.agent.move.model_inference.intent_recorded`. The child uses the ordinary
bound model path in strict agent-fact mode and must produce exactly one
canonical model-started event, model-terminal event, and capability trace.
Core then validates and creates `core.move.attempted_model_inference` linking
the Move, model-intent event, model-started event, model-terminal event, and
model trace. Facts cannot be malformed, duplicated, contradictory, foreign,
or reused by another Move.

Successful terminalization atomically creates the relation, records the
mandatory outer `agent.run` trace, and transitions Move, Run, and Job to
`completed`. Known operational failure atomically records one sanitized
`kernel.agent.run.failure_closed` fact and transitions all three to `failed`
using one of the exact contract-defined closure shapes. Structural corruption
is not overwritten with replacement facts.

Terminal receipt validation belongs to that same writer, under a native mutation
guard. Only acknowledged commit and confirmed cleanup release the validated
receipt; ordinary closure does not open a separate readback. A confirmed rollback
permits only the already-defined degraded failure shapes. A failed validator
cannot acknowledge a commit or justify retry after commit/cleanup uncertainty.

The strict model child admits current runtime and exact model authority in its
claim writer, then appends intent and started together. Its settlement writer
appends terminal, trace and any Context-generation use together. A rollback
preserves neither half of either pair. Acknowledged commit and confirmed cleanup
replace normal event readbacks; no provisional fact grants dispatch or delivery.
The provider runs outside both writers; subsequent effect callbacks retain fresh
authority. Lost commit or cleanup acknowledgement withholds continuation and
never permits replay.

Commit-dispatch uncertainty or unconfirmed terminal cleanup returns
`outcome_unknown`. Core performs no compensating transition, retry, provider
reinvocation, or guessed terminalization against possibly committed facts.
Crashes may leave an inspectable running prefix; v1 has no automatic recovery
and makes no exactly-once external-effect claim.

Goals, prompts, model input/output, provider result content, tools, secrets,
connection values, and raw failures remain transient. Durable rows, events,
relations, traces, diagnostics, and Core logs contain only bounded metadata and
false content-persistence flags.

## Independent Role Contracts

Future agent operations compose a finite, operation-specific set of typed
roles. Finiteness bounds authority; it does not predeclare an execution graph,
Move count, action order, or termination point. Each accepted role contract
must define multiplicity, selected provider/plugin/capability identity,
effective risk, exact authority, lifetime, revocation, reuse semantics, and
causal provenance.

Memory and computer resources are independently bound plugin contracts, not
built-in `agent.run` behavior and not kernel implementations:

- memory plugins own extraction, retrieval, ranking, consolidation, decay,
  indexing, and context-contribution strategies; and
- computer-resource plugins own provider-specific configuration, secret
  references, allocation, isolation claims, execution, synchronization,
  cleanup, and redacted diagnostics for local hosts, containers, sandboxes,
  remote machines, cloud compute, and future resource types.

An agentic-engine plugin may orchestrate bound memory and computer-resource
roles from its own dynamic harness only under an independently accepted
profile. ADR-123 later admits one exact profile with optional Memory and one
trusted-host computer resource. The engine may not import those plugins,
discover active registries, accept hidden provider defaults, or receive a
generic capability invoker. Users may independently select an agentic-engine
plugin, memory plugin, and one or more computer-resource plugins through
host-resolved operation bindings.

Multi-agent parent/child or peer relationships are durable causal
relationships between admitted agent operations. They are not direct
implementation dependencies. An engine-local `Protocol`, abstract class, or
provider registry remains a private implementation port unless an accepted
Branespace contract explicitly promotes the boundary.

## Stewardship And Evolution

The inert `ai.branespace.core.agent_runtime` source stewards the v1 identities;
ADR-121's Memory-aware profile, roles, schemas, and
`kernel.agent.move.memory_selection.recorded`; direct-operator/v2 provenance;
and the event/relation types above. ADR-034
governs the shared trace. The steward has no runtime entrypoint, does not
declare `provides: agent.run`, and gains no authority or implementation monopoly.

No exact ADR-117 `agent.run` package is inferred from that stewardship. The v1
provider result and public response are distinct. At ADR-116 acceptance, no
general dynamic profile had been accepted; ADR-123 later accepts one exact
dynamic profile without publishing its package. Any package must describe its
real provider membrane rather than freezing proof-specific assumptions as
general agent semantics.

## ADR-121 Memory-Aware Profile Amendment

The old rule made `agent.run.single_move.model_only.v1` the only accepted profile.
It remains a stable compatibility identity; `agent.run.binding.v1` and every
model-only schema, callback, cardinality, and lifecycle rule remain unchanged.

ADR-121 adds `agent.run.single_move.memory_aware.v1` with
`agent.run.memory_aware.binding.v1`,
`agent.run.memory_aware.runtime_requirement.v1`, and
`agent.run.memory_aware.authority_scope.v1` seal one agent provider and final model
plus ordered zero-or-more `agent.run.memory_recall_provider` and
`agent.run.memory_observe_provider` roles. Every role records exact identities,
policy, order, scope digest, and nested model bindings before Job creation;
registry order, settings, provider code, or fallback cannot alter the plan.

The agent may only seal base blocks, recall bound Memory, and invoke the final
model from live opaque handles. It owns selection, order, framing, quotas,
deduplication, and token/cost policy. Core rejects raw-text substitution,
forged/stale handles, routing overrides, discovery, generic invocation,
lifecycle mutation, database access, and retained callbacks. The final model
receives ordinary `model.infer.v1` input and no Memory identity or callback.

Admission is conjunctive: the outer agent operation authorizes the complete
sealed flow; the agent provider independently holds exact final-model and
Memory-provider authority; and each Memory provider independently holds its
exact child inference/embedding authority. Core revalidates the relevant
grant, artifact, recipient, and downstream flow before each disclosure or
effect.

The profile still creates one Job, Run, Move, and final model attempt. Recall
and selection occur transiently inside the Move. After a known terminal
outcome, the service attempts every observer over the original input; the agent
cannot suppress/replace it, and observation creates no Move or state rewrite.
No crash-durable pre-dispatch promise is made. This adds a Memory consumer
without a Core Move ceiling or Core loop/token/cost/time/termination policy.

## Non-Goals

The v1 proof does not add tools, another Move or model call, retries,
configurable step counts, streaming, cancellation, workers, leases,
checkpoints, background continuation, recovery, replay, nested agents,
provider-selected routing, direct agent-provider secrets or egress, durable
content, run branes, output artifacts, conversation integration, migrations,
new tables, Web Shell controls, or product UI. The direct HTTP command exposes
the existing bounded operation but does not add those product behaviors.

Those exclusions constrain only this exact profile. The permanent constraints
are the kernel/plugin ownership boundary, explicit typed role binding, exact
authority, durable lifecycle and provenance, revocable host mediation, and no
private inter-plugin communication.

## Consequences

ADR-116 preserves a stable external v1 proof while leaving agent architecture
open-ended. Core can verify durable agent causality without owning an agent
algorithm or granting providers runtime mutation. Future engines may implement
dynamic, multi-agent, memory-rich, and resource-rich loops, but each operation
must expose a finite inspectable authority surface and use independently bound
plugin contracts for concrete memory and computer resources.
