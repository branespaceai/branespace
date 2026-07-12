# ADR-116: Agent Run Authority, Durable Runtime, And Bounded Proof Profile

Date: 2026-07-10

## Status

Accepted

Accepted on 2026-07-10.

ADR-117 governs source capability-contract packages. ADR-118 governs
activated runtime artifact identity and provider contract sidecars; it does
not change `agent.run.binding.v1`.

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

branespace accepts the distinct high-risk capability `agent.run`. Its only
currently accepted execution profile is the stable compatibility identity
`agent.run.single_move.model_only.v1`.

That profile is a bounded conformance proof. It creates one Job, one Run, one
sequence-1 Move, and admits one bound leaf-model attempt. Its fixed cardinality
is a property of this exact versioned profile, not the general architecture of
`agent.run`, not a kernel-owned reasoning loop, and not the first member of a
required `one_move`, `two_move`, and `three_move` profile ladder.

The permanent ownership boundary assigns authority, typed bindings, policy,
budgets, durable Job/Run/Move primitives, lifecycle events, provenance,
revocation, and strict inspection to the kernel. Agentic-engine plugins own the
harness, loop, decomposition, planning, reflection, continuation, termination,
move count, and orchestration strategy. Role-provider plugins own concrete
memory, computer-resource, tool, channel, device, model, and other strategies
or integrations.

Core assigns identities and validates admitted state transitions. It does not
decide how many logical steps a general agent needs, how a goal is decomposed,
or when an engine should stop. A future general profile may let the engine make
those dynamic decisions within host-owned authority, role bindings, budgets,
lifecycle rules, and provenance. It must use a new versioned contract rather
than reinterpret this v1 proof.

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

They admit only the host-supplied `local.cli` origin. Generic capability
invocation and generic HTTP preflight/invocation reject `agent.run`; this ADR
adds no HTTP mutation or Web Shell command. This is the accepted access surface
for the v1 proof, not a permanent prohibition on a separately designed agent
surface.

The dedicated invocation service receives explicit original caller, agent
provider, model provider, and model id. No registry order, sole-candidate
fallback, request metadata, setting, environment value, or provider code may
choose them.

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

Generic unscoped grants do not substitute for either exact grant. Core derives
grant scopes from active runtime descriptors and explicit host selection;
callers cannot author opaque authority payloads. Activity, route, requirement,
and both grants are checked before lifecycle creation, after initialization,
and immediately before the model attempt. Read failure, revocation, or runtime
drift fails closed.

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

## Durable Lifecycle And Provenance

All admission and binding complete before lifecycle creation. A denied,
invalid, ambiguous, unavailable, or unbound request creates no agent Job, Run,
or Move.

One initialization transaction creates and transitions the Job from `queued`
to `running`, its Run from `queued` to `running`, and its sequence-1 Move from
`pending` to `running`.

Provider code executes outside database transactions. Core is the only direct
mutator. Actor attribution identifies the original caller for Job facts and
the agent provider for Run/Move and agent provenance facts; it does not grant
plugin mutation power.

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

Commit-dispatch uncertainty or terminal readback uncertainty returns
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
roles from its own dynamic harness under a future accepted profile. It may not
import those plugins, discover active registries, accept hidden provider
defaults, or receive a generic capability invoker. Users may independently
select an agentic-engine plugin, memory plugin, and one or more computer-
resource plugins through host-resolved operation bindings.

Multi-agent parent/child or peer relationships are durable causal
relationships between admitted agent operations. They are not direct
implementation dependencies. An engine-local `Protocol`, abstract class, or
provider registry remains a private implementation port unless an accepted
Branespace contract explicitly promotes the boundary.

## Stewardship And Evolution

The inert source plugin `ai.branespace.core.agent_runtime` stewards the v1
agent identities, event types, and relation type. It has no runtime entrypoint
and does not declare `provides: agent.run`; stewardship grants no authority or
exclusive implementation right.

No exact ADR-117 `agent.run` package is inferred from that stewardship. The v1
provider result and public response are distinct, and a general dynamic profile
has not been accepted. A future package must describe its real provider
membrane rather than freezing proof-specific assumptions as general agent
semantics.

## Non-Goals

The v1 proof does not add tools, another Move or model call, retries,
configurable step counts, streaming, cancellation, workers, leases,
checkpoints, background continuation, recovery, replay, nested agents,
provider-selected routing, direct agent-provider secrets or egress, durable
content, run branes, output artifacts, conversation integration, migrations,
new tables, HTTP mutation, Web Shell controls, or product UI.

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
