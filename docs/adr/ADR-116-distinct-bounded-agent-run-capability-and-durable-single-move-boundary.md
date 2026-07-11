# ADR-116: Distinct Bounded Agent Run Capability And Durable Single-Move Boundary

Date: 2026-07-10

## Status

Accepted

Accepted on 2026-07-10.

Clarified on 2026-07-11: exact Move cardinality is specific to the accepted
conformance proof. Future general agent profiles must leave continuation and
termination to the agentic-engine plugin within host-owned typed roles, policy,
budgets, lifecycle, and provenance.

Amended by ADR-117 on 2026-07-11: the inert
`ai.branespace.core.agent_runtime` manifest no longer declares
`provides: agent.run`. Its named event and relation stewardship remains, while
an exact `agent.run` capability-contract package is deferred until the provider
handler request/response membrane and general profile semantics are accepted.

Extended by ADR-118 on 2026-07-11: activated plugins may expose a host-derived
runtime artifact revision and exact provider contract sidecars. The existing
`agent.run.binding.v1` payload remains unchanged and does not become an
exact-code or sidecar-enforced binding. A later binding/profile version must
decide explicitly whether durable cross-generation work pins artifact
revisions.

This clarification accepts only that permanent ownership boundary. It accepts
no new execution profile, schema, repeated-role semantic, budget contract,
recoverable-Move grammar, controller, checkpoint, continuation, rebinding, or
runtime implementation.

This ADR extends ADR-023, ADR-063, ADR-064, ADR-080, ADR-097, and ADR-115;
amends ADR-030, ADR-033, ADR-034, ADR-035, ADR-038, ADR-041, and ADR-044; and
admits one bounded Causal Weave proof slice while the broader project remains
in Milestone 1.

Implementation status: the Core contract and runtime are implemented at commit
`39d699f26d8d2f3a2c98409398042a155b04072b`; the complete Core suite and the
ADR-116 focused matrices pass. The exact-revision external production gate
closed on 2026-07-11 at agentic-engine commit
`a6c2c596e9857c272990d7e3569cc16b86909e1f` on `main`, with a fully clean
external worktree and exact clean Core pin
`39d699f26d8d2f3a2c98409398042a155b04072b`. Independent reproduction against
`/private/tmp/branespace-core-adr116-39d699` passed all 62 external tests.
The staged production surface was exactly `plugin.json`,
`agentic_engine_runtime/__init__.py`, and
`agentic_engine_runtime/runtime.py`; legacy development adapters were not
staged. Production eligibility is limited to this immutable external revision
and the unchanged `agent.run.single_move.model_only.v1` contract. It grants no
authority for a later dynamic profile.

## Context

ADR-115 established the required separation between model transformation and
durable agent execution:

```text
model.infer -> bounded model-like transformation
agent.run   -> distinct durable agent capability
```

The active external agentic-engine composite provider now satisfies the first
boundary. It performs one explicit host-bound model inference and passed the
cross-repository ADR-115 gate. It does not create Jobs, Runs, or Moves.

The next product proof needs one durable agent operation. Existing Core
substrate already includes:

- explicit capability routing and high-risk admission;
- exact scoped model authority;
- runtime-owned provider declarations;
- operation-scoped callback revocation;
- transaction-composable Job, Run, and Move services;
- durable runtime lifecycle events;
- model-started, model-terminal, and capability-trace events;
- Move and Event relation target types; and
- restart-safe runtime and relation storage.

Those primitives make a bounded run feasible without a new table. They do not
by themselves grant provider code runtime mutation authority or define a safe
agent contract.

The first agent slice must avoid these failure modes:

1. expanding composite `model.infer` into an agent runtime;
2. exposing a provider-facing Job/Run/Move service or generic capability
   invoker;
3. using generic capability routing without an exact bound model role;
4. allowing a generic high-risk grant to authorize a substituted agent or
   model/egress route;
5. leaking the agent provider's transitive `model.infer` dependency into the
   original caller's manifest;
6. giving the agent provider ambient connection or secret access;
7. completing a Move when child model facts or causal provenance are missing,
   malformed, duplicated, or reused; and
8. treating commit-acknowledgement uncertainty as either known success or known
   failure.

## Decision

branespace accepts a distinct high-risk capability:

```text
agent.run
```

The first and only accepted execution profile is:

```text
agent.run.single_move.model_only.v1
```

Its fixed semantics are:

```text
one explicitly selected agent provider
one explicitly selected terminal model provider and model id
one host-created Job
one host-created Run belonging to that Job
one host-created sequence-1 Move belonging to that Run
exactly one accepted bound model callback attempt
one strict child model fact chain
one host-authored Move/model provenance relation
one host-owned terminal lifecycle outcome
no tools, retry, continuation, or second Move
```

Provider code owns goal interpretation, model prompt construction, and
transient text-output interpretation. Core owns all authority, route binding,
ids, lifecycle mutation, durable metadata, cardinality, provenance, failure
closure, and public response synthesis.

## Accepted Contract Identities

The first profile uses these versioned identities:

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

The companion specification defines the exact closed fields, types, digest
rules, actor/source rules, failure reason codes, and acceptance matrix for
these identities. Those companion details are part of the accepted contract
and may not be widened incidentally during implementation.

Acceptance incorporates the exact companion revision from the same
documentation commit. Its contract, request/result/response, command,
registration, binding, authority, context, cardinality, lifecycle, provenance,
terminal, crash, content, package, future-profile, non-goal,
acceptance-matrix, and external resume-gate sections are normative. Its
implementation sequence and historical explanation are guidance. ADR-116
prevails if wording conflicts.

Changing a closed schema, identity, profile, authority scope, cardinality,
terminal shape, relation contract, or failure semantic requires a new schema or
profile version and an accepted ADR. Editorial clarification that preserves
those semantics does not.

## Request And Response Boundary

`agent.run.request.v1` contains only:

- schema version `1`;
- a non-empty array of exact text goal blocks; and
- optional empty metadata.

It contains no provider id, model id, binding digest, lifecycle id, tool,
retry, limit, authority scope, or routing field.

The agent provider returns only `agent.run.provider_result.v1`, containing
schema version `1` and a non-empty array of one or more exact non-empty text
output blocks. It does not return durable ids or lifecycle state.

After strict success commit and readback, Core synthesizes
`agent.run.response.v1` with the host-generated Job, Run, and Move ids plus the
validated transient text output. Failed and `outcome_unknown` operations have
no successful response envelope.

The first profile is text-only because `model.infer.response.v1` is text-only.

## Command Admission

The dedicated invocation command is exactly:

```text
kernel.agent_runs.invoke
```

V1 admits only the host-supplied `local.cli` origin. Every other origin,
including `local.http` and `plugin.runtime`, is denied before request payload
validation, home resolution, database inspection, runtime loading, grant
reads, binding, lifecycle creation, event append, relation creation, provider
context construction, or provider execution.

The outer capability trace records `kernel.agent_runs.invoke` and `local.cli`
exactly. Direct application-service calls do not bypass this command policy.

The dedicated exact-scope authority commands are:

```text
kernel.agent_runs.authority.grant
kernel.agent_runs.authority.revoke
```

They also admit only `local.cli`. They require explicit caller plugin, agent
provider, model provider, and model ids; derive every other scope field; and do
not execute providers or create Job/Run/Move state. No generic caller-authored
authority-scope command is accepted.

Command denial for all three commands preserves ADR-023 short-circuit
semantics and occurs before local state or runtime access.

## Dedicated Invocation Path

`agent.run` requires a dedicated transport-neutral application service with
these explicit host inputs:

```text
original caller plugin id
command origin
agent.run request payload
agent provider id
model provider id
model id
plugin source roots
secret vault composition
```

Agent provider, model provider, and model id have no implicit default in v1.
Registry order, sole-candidate selection, request metadata, settings,
environment variables, and provider code cannot choose them.

Every generic entry point must reject `agent.run`, including:

- command preflight;
- request-envelope preparation;
- direct provider invocation;
- prepared provider invocation;
- traced provider invocation;
- read-only `local.cli`-subject HTTP preflight;
- authenticated `local.http` preflight; and
- local-HTTP command composition.

No generic entry point may dispatch implicitly to the dedicated service because
its signature cannot carry the complete agent/model binding. Rejection occurs
before home resolution, runtime loading, routing, grant reads, handler lookup,
generic provider-context construction, idempotency reservation, tracing, event
append, or durable mutation.

For HTTP, bearer-authority verification and syntactic header/body validation
remain first where their governing ADRs require them. Once a valid capability
name is available, `agent.run` is rejected before home, database, runtime,
grant, idempotency, event, relation, or lifecycle work.

This ADR adds no HTTP mutation route or Web Shell command.

## Runtime Declaration And Loading

An eligible agent provider must:

1. provide `agent.run` at Core-enforced risk class `high`;
2. require `model.infer` in its activated manifest;
3. register exactly one matching context-aware handler; and
4. register exactly one runtime-owned bound-model requirement for
   `agent.run.single_move.model_only.v1`.

The narrow requirement API is conceptually:

```python
registration.declare_agent_run_model_requirement(
    provider_id="ai.example.agent",
    execution_profile="agent.run.single_move.model_only.v1",
)
```

Core materializes that declaration as the exact closed requirement object:

```json
{
  "schema_id": "agent.run.runtime_requirement.v1",
  "schema_version": 1,
  "provider_id": "...",
  "provider_plugin_id": "...",
  "execution_profile": "agent.run.single_move.model_only.v1",
  "required_model_role": "agent.run.model_provider",
  "required_capability": "model.infer",
  "accepted_bound_model_callback_attempts": 1
}
```

All strings are non-empty and unpadded, the attempt count is exactly integer
`1`, and unknown, missing, nullable, or differently typed fields are invalid.
Its digest uses the same canonical JSON and sha256 rules as the binding object.
Provider code supplies only the registration arguments shown above; Core
derives the plugin id and every fixed field.

Runtime loading fails closed for missing, duplicate, unsupported, stale,
low-risk, non-context-aware, manifest-mismatched, or caller-supplied
declarations.

Plugin activation remains inert contract admission. It does not inspect source
behavior or prove that in-process Python code has no ambient OS access.

The first-party external agentic-engine release therefore also requires a
separate release/trust audit proving that its `agent.run` entrypoint has no
direct network, filesystem, environment, vault, connection, subprocess,
foreign-service, cross-plugin import, runtime-mutation, or routing path and no
goal/prompt/model/result logging or telemetry. That evidence is not activation
semantics or a durable permission grant.

## Explicit Binding

Core creates an immutable `agent.run.binding.v1` plan containing:

- the selected agent provider id, plugin id, capability, and risk class;
- the selected model provider id, plugin id, capability, and risk class;
- the selected model id;
- the execution profile; and
- a canonical sha256 binding digest.

The closed binding object is exactly:

```json
{
  "schema_id": "agent.run.binding.v1",
  "schema_version": 1,
  "execution_profile": "agent.run.single_move.model_only.v1",
  "agent_provider": {
    "role": "agent.run.agent_provider",
    "provider_id": "...",
    "provider_plugin_id": "...",
    "capability_name": "agent.run",
    "risk_class": "high",
    "activated_manifest_digest": "sha256:..."
  },
  "model_provider": {
    "role": "agent.run.model_provider",
    "provider_id": "...",
    "provider_plugin_id": "...",
    "capability_name": "model.infer",
    "risk_class": "high",
    "activated_manifest_digest": "sha256:...",
    "provider_class": "...",
    "data_egress_class": "...",
    "connection_type_id": null
  },
  "selected_model_id": "...",
  "model_authority_scope_digest": "sha256:...",
  "runtime_requirement_digest": "sha256:..."
}
```

`connection_type_id` is either `null` or a non-empty unpadded string. Every
other string is non-empty and unpadded; all digest fields use lowercase
`sha256:` plus 64 hexadecimal characters. Unknown, missing, or differently
typed fields are invalid.

The binding digest is sha256 over the UTF-8 encoding of this JSON object using
ASCII escaping, lexicographically sorted object keys, no insignificant
whitespace, separators `,` and `:`, and finite JSON values only. The object has
no self-referential `binding_digest` field; its two subordinate digest fields
remain part of the canonical input.

`runtime_requirement_digest` is the digest of the validated
`agent.run.runtime_requirement.v1` object materialized during runtime loading.
It is never provider or caller input.

Both activated manifest digests participate in the binding. An honest agent or
model plugin manifest/version change therefore invalidates the composed
`agent.run` grant and requires explicit reauthorization. This does not claim
code-signing or same-version source integrity. ADR-118 later adds a host-derived
local runtime artifact identity and verified-byte loader, but does not add that
revision to `agent.run.binding.v1`, prove publisher trust, or remove the
first-party release/trust gate.

The caller and provider cannot supply or override the binding or digest.

The model provider must:

- be active and have exactly one handler;
- have a loaded model-inference authority descriptor;
- be owned by a different plugin from the agent provider;
- declare no downstream model requirement; and
- not be classified `composite_model` / `delegated`.

This keeps the first profile agent-to-leaf-model. It cannot bind the
agentic-engine plugin's existing composite model adapter or introduce a hidden
multi-hop route.

## Authority

Admission is conjunctive and fail-closed.

### Original Caller

The original caller must be runtime-active and its activated manifest must
require `agent.run`.

It must hold an exact high-risk scoped grant using
`agent.run.authority_scope.v1`. The scope binds:

- exact agent provider and plugin identity;
- fixed in-process-strategy / no-declared-direct-egress classification;
- exact execution profile;
- the complete existing `model.infer.authority_scope.v1` payload for the
  selected leaf model provider, model, egress class, and connection type; and
- the exact host binding digest.

A generic `agent.run` grant does not satisfy this scope. Grant and revoke
operations use dedicated trusted-local agent-authority commands backed by the
existing scoped-permission service. They derive the scope from active runtime
descriptors and explicit host selection; they do not accept caller-authored
opaque scopes or digests. This ADR does not add a generic authority-scope
mutation command.

The original caller does not need to require or receive `model.infer`
directly. The nested model scope records exact consent without leaking the
agent provider's transitive implementation dependency.

### Agent Provider

The selected agent provider plugin must independently hold the existing exact
`model.infer.authority_scope.v1` grant for the same bound leaf model scope.
Its manifest requirement is dependency intent, not permission.

The exact composed caller grant and exact provider model grant are the complete
permission set for this profile. Additional generic unscoped `agent.run` or
`model.infer` grants are neither required nor sufficient substitutes.

### Revalidation

Caller activity, caller requirement, route identity, exact agent authority,
and exact provider model authority are validated before lifecycle creation,
then revalidated after initialization immediately before handler execution. A
known failure in that post-initialization check invokes no provider and enters
failure closure as `agent_authority_denied`. The composed caller authority and
provider model authority are revalidated again immediately before the bound
model attempt.

Grant-read failure, runtime drift, missing authority descriptors, or revocation
fails closed.

## Restricted Agent Provider Context

The provider receives a distinct `AgentRunProviderInvocationContext`. It is not
the generic provider context and exposes exactly:

```text
immutable schema/profile/binding-digest metadata
invoke_bound_model_inference(payload)
```

It exposes no:

- Job, Run, or Move id or mutation method;
- runtime store or service;
- connection or secret resolver;
- generic capability invoker;
- event or relation writer;
- transaction or database handle; or
- service locator.

The bound callback accepts one narrowed model request with input, optional
generation, and optional empty metadata. Provider-supplied model or routing
fields are rejected. Core injects the immutable bound model id before typed
model request validation and invocation.

The first active-scope callback consumes the only attempt before validation.
Normal handler return with zero calls, multiple active-scope calls, invalid
requests, override attempts, reentrancy, active-scope cross-thread use, and
ignored child failure all fail the agent operation.

All callbacks share one thread-affine operation scope. Handler return or raise
atomically revokes the scope and freezes the controller snapshot used for
terminalization. A retained callback invoked after that boundary is denied
without host work and cannot retroactively change an in-progress or terminal
operation. Core does not reinvoke either provider during failure handling.

The one-call guarantee covers callback acceptance and one selected model
handler invocation. It does not claim that a model provider performs only one
internal transport attempt.

## Host-Owned Durable Lifecycle

Complete admission and binding happen before lifecycle creation. Denied,
invalid, ambiguous, unavailable, or unbound requests create no agent Job, Run,
Move, or lifecycle event.

Pre-lifecycle result policy is exact:

- `command_denied` and `payload_invalid` preserve ADR-023/ADR-035
  short-circuiting and append no trace;
- trace-eligible `not_routed`, `admission_denied`, or `handler_missing` results
  may append one ordinary best-effort content-free outer trace through the
  dedicated command path, but create no runtime lifecycle and invoke no
  provider;
- initialization failure with a typed known rollback returns `unavailable`,
  exposes no rolled-back lifecycle ids, may be traced best effort, and invokes
  no provider; and
- initialization commit-dispatch uncertainty returns `outcome_unknown`,
  exposes the allocated lifecycle ids for inspection, appends no later trace,
  and performs no provider invocation or compensating mutation.

Core then performs one initialization transaction:

```text
create Job(queued)
transition Job(running)
create Run(queued)
transition Run(running)
create Move(pending, sequence=1)
transition Move(running)
commit
```

Core uses the existing transaction-composable RuntimeService operations. It
does not hold a database transaction open while agent or model provider code
executes.

A transaction-scope assertion is an implementation prerequisite. Every
`*_in_current_transaction` operation participating in initialization or
terminalization must receive or validate the same active host-created
transaction scope. Missing, inactive, or mismatched scope fails closed; method
naming alone is not evidence of atomicity. Fallback terminalization is allowed
only after a typed known rollback. Once commit dispatch begins, uncertainty
returns `outcome_unknown`.

The original caller is the accountable actor for Job creation and all Job
transitions. The selected agent provider plugin is the accountable actor for
Run/Move creation and transitions, agent intent/failure events, and the
relation-created event. Core remains the direct mutator; actor attribution does
not grant provider mutation authority.

Job and Move payloads use exact closed metadata-only schemas. They contain
host ids, provider/model identity, profile, binding and authority digests, and
false content-persistence flags. They never contain goals, prompts, model
input/output, provider results, tools, secrets, connection values, or exception
text.

Strict finalization requires exactly one Job for the agent invocation, one Run
for that Job, one sequence-1 Move for that Run, and all six canonical
creation/running events with exact type, source, actor, order, metadata, links,
and state. Missing, duplicate, malformed, skipped, or contradictory facts
prevent terminal success.

## Strict Model Attempt And Provenance

Core prepares the child model invocation without executing it, captures the
host child invocation id, and appends the exact metadata-only
`kernel.agent.move.model_inference.intent_recorded` event before the model
side effect. Intent failure prevents model invocation.

The child then runs through the ordinary bound model path in a strict
agent-fact mode. Agent success requires exactly one canonical:

- model-started event;
- model-terminal event; and
- capability-trace event

for the captured child invocation id. Ordinary best-effort terminal facts are
not sufficient for an agent completion.

This is a narrow strict-child extension to ADR-080. Ordinary standalone
`model.infer` retains ADR-080's existing terminal-event and residual-audit
semantics. Only a model invocation admitted as the bound child of this exact
agent profile must expose transactionally verifiable started and terminal event
identities and fail agent completion when either fact is missing, malformed,
duplicated, contradictory, or commit-uncertain.

Core creates `core.move.attempted_model_inference` with exactly five
participants:

```text
Move
Move/model intent event
child model-started event
child model-terminal event
child capability-trace event
```

Before creation, Core validates exact ids, roles, target types, event
types/sources/actors, provider/model identity, schemas, authority digests,
content-persistence flags, ordering, lifecycle membership, and child result.
Strict readers reject malformed or duplicate facts rather than selecting a
latest convenient row.

No preexisting contract relation may touch the Move or any child fact. No child
fact may be reused by another Move. After commit, exactly one canonical
relation may exist for the Move.

## Contract Stewardship

The source-only first-party contract plugin
`ai.branespace.core.agent_runtime`, at
`plugins/core.agent_runtime/plugin.json`, is the source-catalog steward for:

```text
the accepted agent.run.*.v1 schemas, roles, profile, Job type, and Move type
kernel.agent.move.model_inference.intent_recorded
kernel.agent.run.failure_closed
core.move.attempted_model_inference
```

Its manifest declares both event types and the relation type. It deliberately
does not declare `provides: agent.run`: source provision is a claim about a
plugin's possible provider surface, not a representation of inert stewardship.
An exact ADR-117 `agent.run` package is also deferred because ADR-116's public
response and provider-handler result are distinct contracts and the general
profile semantics are not yet accepted. The plugin has no runtime entrypoint
or provider handler. It is not installed, enabled, activated, or runtime-loaded
as a prerequisite for `agent.run`. Its declarations grant no write authority.

Stewardship grants neither runtime authority nor exclusive authorship. For
`agent.run.single_move.model_only.v1`, the accepted contract-specific authority
policy makes the Core agent-run host the only admitted author of the durable
agent facts. A future author requires a separately accepted profile and
authority decision; the restriction does not arise from ownership alone.

The relation uses schema version `1`. Its roles, positions, target types, and
uniqueness rules are compatibility semantics, not incidental implementation.

## Terminal Outcomes

### Terminalization Eligibility

Strict inspection partitions known states before either terminal path:

- a canonical running prefix has exactly one linked Job/Run/Move in `running`,
  exactly the six accepted initialization lifecycle events, no terminal
  lifecycle event, and no outer trace, failure-closure event, or contract
  relation touching the current facts;
- a closure-eligible operational failure has that canonical parent prefix but
  a post-initialization authority, controller, provider, bound-child, or
  known-rolled-back success-write fault; a deterministically missing,
  duplicate, malformed, or contradictory previously committed intent or child
  fact is classified as `bound_model_provenance_invalid` and is never used in
  a relation; and
- structural parent corruption includes malformed or duplicate lifecycle
  rows/events, an unexpected terminal state/event, a preexisting outer trace or
  failure-closure event, or a preexisting/foreign/reused contract relation.

Only the first two categories may enter host terminalization. Structural
parent corruption returns `unavailable` with fixed sanitized reason
`agent_lifecycle_invalid`, appends no replacement fact, performs no further
mutation, and leaves strict restart inspection to report the durable defect.
Commit-dispatch uncertainty remains `outcome_unknown`, not structural
corruption or known failure.

### Success

Before terminal writes, strict current-transaction reads require:

- the canonical running prefix and zero terminal lifecycle events;
- zero outer `agent.run` traces for the parent invocation;
- zero failure-closure events for the parent invocation; and
- zero preexisting Move/model contract relations touching the current facts.

One transaction then:

```text
validates all lifecycle and child facts
creates the five-participant Move/model relation
appends the outer content-free agent.run trace as succeeded
transitions Move to completed and appends kernel.move.state_changed
transitions Run to completed and appends kernel.run.state_changed
transitions Job to completed and appends kernel.job.state_changed
commits
```

Core synthesizes success only after strict readback proves exactly one relation,
exactly one outer trace, all three completed states, and exactly three ordered
terminal lifecycle events from `running` to `completed`. Together with the six
initialization events, strict success has exactly nine lifecycle events with
the accepted sources, actors, links, payloads, and order.

This is a capability-specific exception to ADR-035: successful `agent.run`
tracing is mandatory and atomic with durable terminal success. Generic
capability traces remain best effort outside this accepted profile.

### Failure

Every valid terminal failure contains exactly one metadata-only
`kernel.agent.run.failure_closed` event, all three failed lifecycle states, and
exactly three ordered `running`-to-`failed` lifecycle events in one transaction.
Its closed schema records a fixed sanitized reason code and booleans stating
whether model intent, the canonical child relation, and the outer failed trace
are present in the resulting durable shape.

When multiple faults are observable, the single durable reason code is selected
in this deterministic precedence order:

```text
bound_model_cardinality_violated
bound_model_not_attempted
bound_model_authority_denied
bound_model_request_invalid
bound_model_unavailable
bound_model_provenance_invalid
bound_model_response_invalid
bound_model_failed
agent_authority_denied
agent_provider_failed
agent_provider_result_invalid
agent_terminal_provenance_failed
agent_terminalization_failed
```

The companion's exact applicability predicates are normative. In particular,
a typed known failure during child preparation or initial intent persistence is
`bound_model_unavailable`; a failed post-initialization pre-handler authority
check is `agent_authority_denied`; handler raise before any callback is
`agent_provider_failed`; a deterministically invalid committed intent or known
started/terminal/child-trace fact failure is
`bound_model_provenance_invalid`; known relation or outer-success-trace failure
is `agent_terminal_provenance_failed`; and known completed-transition or
terminal lifecycle-event failure is `agent_terminalization_failed`. The two
agent-terminal codes apply only when the operation would otherwise succeed.
Structural parent corruption follows the no-mutation rule above and is not a
failure-closure reason.

The preferred failure shape includes a valid child relation when child facts
exist, an outer failed trace, and all three failed lifecycle events. Known
transaction rollback may fall back without the relation, then without the
generic outer trace. A state-only terminal failure is forbidden.

Before every closure attempt, strict reads require zero outer parent traces and
zero failure-closure events, zero terminal lifecycle events, and the canonical
running prefix. Rollback must restore those zero counts before a fallback.
Strict readback enforces the exact relation/trace counts declared by the
closure event plus exactly three failed state-change events and nine total
lifecycle events.

Failure reasons and durable facts contain no raw exception, provider message,
database error, goal, prompt, input, output, secret, or connection value.

If failure closure cannot commit, the lifecycle remains running/incomplete and
Core never claims terminal failure.

`agent.run` does not use ADR-035's generic post-invocation wrapper for its
terminal outer trace. Successful trace failure prevents success and enters
sanitized failure closure. A failed outer trace may be absent only in the exact
degraded failure shape containing one failure-closure event, all three failed
states, and all three failed state-change events atomically. Trace failure never
reinvokes either provider.

### Outcome Unknown

Loss of commit acknowledgement after dispatch of any agent-owned transaction,
or terminal readback failure after commit, returns the dedicated non-success
application state:

```text
outcome_unknown
```

This applies to initialization, model intent, strict model-started,
model-terminal, child-trace, success-terminal, and failure-terminal commits.
If uncertainty occurs before the model side effect, Core does not call the
model provider. If it occurs after provider execution, Core performs no later
closure.

Core performs no failure closure, transition, retry, or provider reinvocation
against possibly committed facts. A fresh-process inspector must resolve the
durable state. The application result returns the allocated Job/Run/Move ids
when initialization reached commit dispatch and the child invocation id when
child preparation occurred. It returns no transient provider output, even if
output was computed, because v1 does not persist recoverable output.
`outcome_unknown` has no successful response envelope and is never rewritten
as known failure.

## Crash Semantics

The external model side effect cannot be atomic with SQLite.

The first profile may leave a running Job/Run/Move after crashes between:

- initialization and model intent;
- intent and model started;
- model started and model terminal;
- model terminal and child trace; or
- child trace and terminal commit.

Those are durable interrupted facts, not completed or failed runs. V1 does not
resume, retry, cancel, lease, claim, reconcile, or automatically terminalize
them. Commit-acknowledgement loss may leave durable terminal success/failure
while the immediate caller sees `outcome_unknown`.

This profile makes no exactly-once external-effect claim.

## Content And Inspection Policy

Goals, model prompts, model input/output, provider result data, tools, secrets,
connection values, and raw failures remain transient in v1. They are excluded
from runtime rows, events, relations, traces, diagnostics, and Core logs.

Durable truth consists of:

- Job/Run/Move rows and lifecycle events;
- scoped permission grants and events;
- model intent, started, terminal, and child trace events;
- the Move/model relation;
- the outer agent trace on success and preferred failure; and
- the failure-closure event for every valid terminal failure.

Existing runtime reads remain sufficient for basic Job/Run/Move inspection.
The implementation adds strict agent fact inspection for malformed,
contradictory, duplicate, interrupted, completed, failed, and
`outcome_unknown` investigations. It adds no output table, run brane, artifact,
message, conversation projection, dashboard, or product UI.

The provenance relation proves that the Move attempted the exact bound model
invocation. It does not prove that the agent's returned text is a semantic
derivation of the model output. Durable output ownership and semantic output
provenance require a later artifact/message contract.

## Package And Storage Boundary

Implementation belongs in existing boundaries:

- closed schemas, binding canonicalization, profile/cardinality rules,
  lifecycle validity, terminal-shape rules, relation participants, and pure
  provenance validators under `kernel/domain`;
- generic RuntimeService primitives plus reusable kernel-service validation
  that operates only through ports under `kernel/services`;
- adapter, runtime-descriptor, permission-read, transaction, callback, and
  kernel-rule orchestration under `app/services`;
- narrow runtime requirement validation under `app/services/plugin_runtime`;
- existing SQLite event, runtime, relation, permission, and transaction
  adapters under `data_layer/sqlite`; and
- inert source ownership under `plugins/core.agent_runtime/plugin.json`.

Application services do not own or weaken agent-domain rules. Provider goal
interpretation, prompt construction, and output interpretation remain plugin
behavior.

No migration or new table is accepted.

Provider code must not import Core app services, runtime stores, SQLite
adapters, another plugin, or private service composition.

## Future Agent Runtime Modularity

`agent.run.single_move.model_only.v1` is a proof profile, not an architectural
ceiling on `agent.run` or the agentic-engine product. Later accepted profiles
may add multiple Moves, child or peer agents, typed tools, memory, computer
resources, workers, continuation, recovery, and other bounded role families.
They must do so through new versioned contracts and accepted decisions; they
must not widen or reinterpret this v1 profile.

The exact one-Move cardinality is proof-specific. It must not become a numbered
profile ladder or a general kernel model of agent reasoning. A future general
profile may let the agentic-engine plugin choose dynamically whether and which
logical action to propose next from runtime observations. Core assigns every
durable Move identity and sequence. It may count admitted Moves, enforce a
host-authored safety budget, and validate every lifecycle transition without
choosing the engine's decomposition, expected count, or termination point.

The permanent ownership boundary is:

- Core owns stable contract identities and schemas, finite role binding,
  capability risk and authority, durable lifecycle/provenance, revocation, and
  strict inspection;
- agentic-engine plugins own planning, orchestration, delegation, reflection,
  strategy, and interpretation behavior;
- memory plugins own replaceable extraction, retrieval, ranking,
  consolidation, decay, indexing, and context-contribution strategies, while
  shared memory identity and provenance project through accepted branes,
  events, relations, capabilities, and policies; and
- computer-resource plugins own provider-specific configuration, secret
  references, SDK/CLI use, readiness, allocation, isolation claims, staging,
  execution, synchronization, cleanup, and redacted diagnostics for local
  hosts, containers, sandboxes, remote machines, cloud compute, and future
  resource types.

An engine-local Python `Protocol`, abstract class, provider registry, or memory
input seam is an implementation port, not automatically a Branespace kernel
contract, durable permission, or provider binding. A Branespace adapter may
bridge such a port only from host-resolved operation bindings. Core must not
import the external engine prototype or promote its private interfaces into the
kernel by convenience.

Every future agent operation must materialize a finite set of typed roles under
its accepted profile and binding protocol. Each role needs explicit
multiplicity, selected provider/plugin/capability identity, effective risk,
exact authority, operation lifetime, revocation behavior, and durable causal
provenance. Provider-specific request/configuration fields, hidden defaults,
direct plugin imports, active-registry discovery, unbounded provider registries,
generic capability invokers, and service locators remain forbidden ways to
compose those roles.

Finite role binding means that one operation-specific binding has a closed,
inspectable authority surface. It does not mean a finite predeclared execution
graph or an exact successful Move count. Finiteness alone does not decide
whether or how often a role may be invoked; a future profile must define that
semantic. The engine cannot add roles, providers, routes, authority, or budget.
Execution-profile identity should describe host-visible lifecycle, concurrency,
continuation, recovery, content, and authority semantics; role composition
belongs in the operation binding, and harness strategy belongs in the engine
plugin.

Multi-agent parent/child or peer relationships are durable causal relationships
between admitted agent operations. They are not implementation dependencies or
permission for one agent plugin to call another plugin privately.

## Roadmap Boundary

This ADR admits only the fixed one-Job/one-Run/one-Move proof slice while the
project remains in Milestone 1 substrate dogfooding. It does not declare the
full Milestone 3 Causal Weave Runtime started or complete.

Leases, workers, checkpoints, cancellation, recovery, background continuation,
run monitoring, and general agent loops remain Milestone 3 work.

## Runtime Loading And Implementation Gate

No production `agent.run` provider may load successfully until Core tests prove
all normative invariants in this ADR and the companion acceptance matrix,
including:

- exact dedicated command names, `local.cli`-only origins, and command denial
  before payload, local-state, runtime, grant, lifecycle, or provider work;
- rejection by every named generic application, preflight, tracing, and HTTP
  path before the side effects prohibited for that path;
- exact runtime declaration, Core-enforced high risk, and inert source-catalog
  stewardship that is not an activation or runtime prerequisite;
- canonical explicit agent/model binding, activated-manifest and runtime-
  requirement digests, manifest-drift reauthorization, and
  same-plugin/composite rejection;
- independent reproduction of the companion's complete chained golden digest
  set;
- exact composed caller authority and independent provider model authority;
- active-caller requirement and revocation revalidation;
- restricted context with no ambient service or connection authority;
- one-attempt cardinality, atomic controller freeze/revocation, active-scope
  fault poisoning, and side-effect-free post-revocation denial;
- atomic initialization, mandatory matching transaction-scope assertions, and
  exact lifecycle cardinality;
- pre-call model intent and strict ADR-080 child facts without changing
  ordinary `model.infer` semantics;
- relation uniqueness and no cross-Move fact reuse;
- atomic success, valid failure shapes, deterministic failure precedence, and
  `outcome_unknown` for every accepted commit-uncertainty window;
- exact nine-event successful/failed lifecycle chains and the no-mutation
  structural-corruption partition;
- no scratch-engine import, concrete memory/computer-resource provider, or
  provider-specific role/configuration field in the v1 Core contract;
- content-free durable facts;
- fresh-process inspection and malformed-fact rejection;
- no provider reinvocation during any failure path.

After one exact Core commit passes the complete Core suite, the external
agentic-engine repository must pass cross-repository acceptance against that
exact commit. External tests cannot broaden or accept this ADR.

## Non-Goals

For this profile, this ADR does not accept the following behavior. These
profile exclusions are not permanent product prohibitions unless another
governing decision says otherwise:

- Job/Run/Move behavior inside `model.infer`;
- provider-facing runtime mutation;
- tools or generic capability invocation;
- a second model call or Move;
- retries, reflection, planning loops, or configurable step counts;
- timeout policy;
- streaming;
- cancellation;
- workers, leases, heartbeats, queues, or background continuation;
- crash recovery or reconciliation;
- idempotent replay or exactly-once egress;
- nested agents or child runs;
- provider-selected model/provider routing;
- composite or same-plugin bound models;
- direct agent-provider connections, secrets, or egress;
- untrusted or sandboxed agent providers;
- prompt, goal, output, tool, secret, or connection-value persistence;
- a run brane, output artifact, conversation integration, or memory behavior;
- a migration or new table;
- an HTTP mutation surface, Web Shell command, or product UI; or
- multimodal input or output.

## Consequences

Positive consequences:

- durable agent execution gains a distinct capability and authority boundary;
- Core can prove a real Job/Run/Move path without granting providers runtime
  mutation;
- caller consent binds the exact agent and model/egress route without exposing
  transitive capability dependencies;
- one model attempt has durable pre-call intent and exact causal provenance;
- successful lifecycle completion cannot outrun trace/provenance persistence;
- failure and commit uncertainty have explicit, non-retrying semantics; and
- the first slice reuses existing storage and generic state machines.

Negative consequences:

- the first profile is intentionally synchronous, text-only, and model-only;
- first-party in-process provider trust still depends on a release/source audit
  rather than sandbox enforcement;
- strict fact validation and transaction composition add substantial focused
  application-service code;
- crashes can leave inspectable running operations with no recovery; and
- callers must explicitly grant the complete agent/model combination.

## Accepted Amendments

This ADR's acceptance commit applies these exact decision-link changes:

- ADR-023: accept the three dedicated CLI-only command contracts;
- ADR-030, ADR-033, ADR-034, and ADR-035: close generic preflight, envelope,
  invocation, prepared, and traced paths and define agent-specific trace
  semantics;
- ADR-038, ADR-041, and ADR-044: close both generic HTTP preflights and the POST
  command at their actual owners;
- ADR-063: make the permanent agent-component plugin/contract separation and
  engine-local-port distinction explicit;
- ADR-064: name the complete source-catalog steward and contract-specific v1
  author policy;
- ADR-080: add strict agent-child model facts without changing ordinary model
  invocation semantics;
- ADR-097: accept the first contract-specific routed binding without adding a
  generic BindingPlan resolver;
- ADR-115: mark this ADR as the distinct agent-runtime extension without
  broadening composite `model.infer`;
- `docs/adr/README.md`: add ADR-116 to a distinct agent-runtime decision branch;
  and
- `BRANESPACE_PROJECT_BLUEPRINT.md`: record the bounded Milestone 1 proof-slice
  exception without declaring Milestone 3 active.

A 2026-07-11 accepted clarification additionally establishes that exact Move
cardinality is specific to the v1 conformance proof, finite role binding is an
authority boundary rather than an execution graph, and a future general
agentic-engine plugin owns dynamic continuation and termination inside an
accepted host protocol. It accepts no new profile or runtime semantic.

The accepted-status text is:

### ADR-023

```text
Extended by ADR-116: kernel.agent_runs.invoke,
kernel.agent_runs.authority.grant, and kernel.agent_runs.authority.revoke are
dedicated commands admitted only from local.cli for v1. Command admission
precedes payload validation, home/database access, runtime loading, grant
reads, provider execution, event/relation append, and lifecycle creation. No
local.http or plugin.runtime origin is admitted.
```

### ADR-030

```text
Amended by ADR-116: generic kernel.capability_invocations.invoke preflight
reports command_denied for agent.run before home resolution, runtime loading,
routing, grant reads, or handler inspection. agent.run requires the dedicated
bound command.
```

### ADR-033

```text
Amended by ADR-116: after generic command-origin admission and syntactic
capability-name validation, request-envelope preparation reports
command_denied for agent.run before caller-payload validation, home resolution,
runtime loading, routing, grant reads, handler inspection, or envelope
construction. agent.run requires its dedicated closed request and binding path.
```

### ADR-034

```text
Amended by ADR-116: agent.run cannot execute through generic direct or prepared
provider invocation. Every unbound generic invocation entry point rejects
before home resolution, runtime loading, handler lookup, generic
provider-context construction, or provider execution.
```

### ADR-035

```text
Amended by ADR-116: agent.run cannot use generic traced invocation. Its
successful outer trace is mandatory and atomic with the canonical Move/model
relation, completed Move/Run/Job states, and their three terminal state-change
events; inability to record it prevents success and enters sanitized failure
closure. A failed outer trace may be absent only in ADR-116's exact degraded
failure shape containing one failure-closure event, all three failed states,
and all three failed state-change events atomically. Generic trace semantics
otherwise remain unchanged, and trace failure never reinvokes a provider.
```

### ADR-038

```text
Amended by ADR-116: the read-only local.cli-subject generic capability
preflight reports command_denied for agent.run before mounted-runtime access,
routing, grant reads, or handler inspection. It is not an agent-run preflight.
```

### ADR-041

```text
Amended by ADR-116: POST /api/v1/capability-invocations excludes agent.run as
well as model.infer. After required authority and syntax checks identify the
capability, rejection occurs before home/database access, runtime loading,
handler lookup, grant reads, idempotency reservation, event append, or
lifecycle mutation. ADR-116 adds no agent HTTP surface.
```

### ADR-044

```text
Amended by ADR-116: authenticated local.http generic capability preflight
reports command_denied for agent.run, after bearer verification and syntactic
request validation but before home/database access, mounted-runtime access,
routing, grant reads, handler inspection, or storage work. It is not an
agent-run preflight.
```

### ADR-063

```text
Extended by ADR-116: future agent-runtime profiles compose agent, model,
memory, tool, computer-resource, and child/peer-agent participants only through
versioned kernel-mediated contracts and finite typed operation-bound roles.
The finite role set bounds one operation's authority surface; it does not fix
the number or algorithmic order of Moves. Agentic-engine plugins own dynamic
continuation and termination within host policy and budget.
Concrete strategies and providers remain plugins. Engine-local protocols,
abstract classes, registries, and input seams are implementation ports, not
kernel contracts, authority, or binding. No direct plugin import, hidden
provider selection, provider-specific request/configuration field, unbounded
registry, generic capability invoker, or service locator may cross the
composition membrane.
```

### ADR-064

```text
Extended by ADR-116 and amended by ADR-117:
ai.branespace.core.agent_runtime is the inert source-catalog steward for the
accepted agent.run.*.v1 identities,
kernel.agent.move.model_inference.intent_recorded,
kernel.agent.run.failure_closed, and core.move.attempted_model_inference. It is
not an activation/runtime prerequisite and does not claim `provides: agent.run`.
Stewardship is non-exclusive; ADR-116's contract-specific authority policy,
not ownership, makes the Core agent-run host the sole v1 durable-fact author.
```

### ADR-080

```text
Extended by ADR-116: a model invocation admitted as the bound child of
agent.run.single_move.model_only.v1 uses strict agent-child facts. Exact
model-started, model-terminal, and capability-trace identities are mandatory
for agent completion; missing, duplicate, malformed, contradictory, or
commit-uncertain child facts prevent success. Ordinary model.infer behavior
retains ADR-080 semantics.
```

### ADR-097

```text
Extended by ADR-116: agent.run.binding.v1 is the first concrete
contract-specific operation-scoped routed binding. It binds one explicit agent
provider and one explicit different-plugin terminal model provider/model id,
including activated manifest and runtime requirement digests. It adds no
generic BindingPlan resolver, defaults, precedence lattice, or binding
persistence. Future agent profiles must define explicit multiplicity and
authority for finite typed roles such as memory, tools, computer resources,
and child/peer agents. Activation remains availability; host policy resolves
exact provider/plugin/capability bindings before execution, and private
engine-local interfaces are not binding inputs.

"Finite" applies to the role and authority set materialized for one
operation-specific binding. It does not require a fixed Move count, fixed action
sequence, or kernel-owned agent loop. A future profile must decide whether and
how a role may be reused; within that accepted protocol, the agentic-engine
plugin owns continuation and termination.
```

### ADR-115

```text
Extended by ADR-116: durable single-Move execution belongs to the distinct
high-risk agent.run capability. Its first profile is a proof slice, not a
ceiling on future multi-Move, multi-agent, memory, tool, or computer-resource
profiles. ADR-116 does not broaden composite model.infer or grant model
providers Job/Run/Move authority.
```

### ADR Register

```text
agent runtime
ADR-115 -> ADR-116
```

### Blueprint Roadmap

```text
ADR-116 admits one bounded synchronous one-Job/one-Run/one-Move model-only
agent.run proof while the project remains in Milestone 1 substrate dogfooding.
This sequencing exception does not start or complete Milestone 3 and does not
admit loops, tools, workers, leases, checkpoints, cancellation, recovery, or
run-monitor UI. Future Causal Weave profiles may compose multi-agent, memory,
tool, and computer-resource roles only through versioned typed bindings and
plugin-provided implementations; concrete memory strategies and compute
providers do not become kernel behavior.
```

### Companion Status

The acceptance commit replaced the companion's entire `## Status` section
with:

```text
Accepted. Normative companion to ADR-116.

This exact revision was accepted in the same documentation commit as ADR-116.
ADR-116 prevails if wording conflicts.
```

## Companion Specification

Companion specification:

```text
docs/superpowers/specs/2026-07-10-agent-run-contract-design.md
```

The companion contains the exact closed schemas, event/relation participant
contracts, failure reason codes, crash table, package guidance, implementation
sequence, and Core/external acceptance matrix reviewed for this decision.
