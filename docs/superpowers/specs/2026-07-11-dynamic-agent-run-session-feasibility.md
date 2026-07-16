# Dynamic Agent Run Session Feasibility

Date: 2026-07-11

## Status

Completed architecture correction and feasibility audit. Proposed for review.

Proposed ADR-119 now covers only a test-only exact same-owner connection-
binding proof. An entropy-reduction review rejected its earlier generalized
static-admission design and left the dynamic engine exchange, role contracts,
Move behavior, and lifecycle for evidence-driven follow-up. This document
remains non-authoritative input to that later dynamic decision.

This document is not an accepted architecture decision and grants no
implementation or production authority. ADR-116 and its accepted companion
remain authoritative for `agent.run.single_move.model_only.v1`.

Historical-precedence note (2026-07-16): sections below that assign operation,
Move, token/cost, or time budgets to Core are retained only as unadopted
feasibility input. ADR-116 as amended on 2026-07-16 governs: agentic Move-limit
policy, token/cost accounting, time policy, and termination policy belong to
the agentic-engine plugin, while Core retains capability policy, scoped-grant
enforcement, revocation, generic platform safeguards, lifecycle, and
provenance.

ADR-116's 2026-07-11 clarification accepts only the permanent ownership rule:
exact cardinality is proof-specific, finite role binding is not an execution
graph, and a future general engine owns continuation and termination inside an
accepted host protocol. Every concrete profile, schema, budget, failure,
checkpoint, rebinding, and runtime semantic below remains proposed.

This revision withdraws the unaccepted recommendation to progress through an
exact two-Move profile. No `agent.run.two_move.*` or fixed-sequence replacement
is proposed.

## Correction

The one-Move profile accepted by ADR-116 is a closed conformance proof. It
proves that one host-mediated agent operation can cross the plugin boundary with
exact binding, authority, lifecycle, provenance, revocation, failure closure,
commit-uncertainty behavior, and restart inspection.

It is not the template for a general agentic runtime.

A general agentic-engine plugin owns a stochastic control process. Goal
decomposition, planning, reflection, retries selected by strategy, role choice,
and termination may depend on model or capability results that are unavailable
before execution. The plugin, not Core, must decide whether another step is
needed.

The permanent distinction is:

```text
Core observes, authorizes, bounds, persists, and validates Moves that occur.
Core does not prescribe the exact number or algorithmic order of Moves in a
general agent run.
```

There must be no product progression of:

```text
single_move -> two_move -> three_move -> configurable_move_count
```

Renaming an exact two-Move contract to `fixed_sequence` would not correct the
boundary. It would still encode an engine algorithm into a kernel-visible
execution profile.

## Verified Baseline

The ADR-116 Core implementation exists at:

```text
39d699f26d8d2f3a2c98409398042a155b04072b
```

That revision implements the closed single-Move contracts, dedicated admission
and authority path, restricted provider context, one-attempt controller,
host-created Job/Run/Move lifecycle, strict child model facts, Move/model
provenance, failure closure, commit-uncertainty behavior, and restart
inspection.

The complete Core suite passed 2,044 tests at that revision. The external
ADR-116 production gate subsequently closed at immutable agentic-engine commit
`a6c2c596e9857c272990d7e3569cc16b86909e1f`: all 62 external tests passed
against that exact clean Core revision, as recorded below.

The current Core revision for this updated feasibility note is:

```text
8f45ef3cce29c9d7ac791fb6ad331194e4eae87a
```

That later revision accepts ADR-117 source capability-contract packages and
ADR-118 host-derived runtime artifact revisions plus exact provider contract
sidecars. It does not change the ADR-116 proof profile or authorize dynamic
agent execution.

The generic Runtime substrate already stores multiple Moves per Run and orders
them by host-assigned sequence. That storage capability does not define a
general agent protocol, dynamic role binding, recoverable Move failure,
continuation, concurrency, or checkpoint semantics.

## Permanent Ownership Boundary

### Core

Core owns only stable substrate and safety semantics:

- Job, Run, and Move identities and state machines;
- capability contracts, risk, policy, and exact authority;
- operation-scoped binding and revocable attenuation;
- host-authored budgets and cancellation plus future lease identity, admission,
  expiry, revocation, state, and durable facts;
- durable events, relations, causal provenance, and strict inspection;
- transaction and commit-uncertainty classification;
- provider-context freezing and retained-handle denial; and
- public lifecycle outcomes that do not overclaim external effects.

Core must not own prompt construction, goal decomposition, reflection strategy,
tool-selection policy, memory ranking, computer-resource implementation, or a
fixed loop length.

### Agentic-engine plugins

Agentic-engine plugins own:

- the loop or harness architecture;
- planning, decomposition, delegation, and reflection;
- transient working state and interpretation;
- selection among the finite roles bound to the operation;
- the decision to continue, finish, or yield; and
- provider-specific engine algorithms and configuration.

Different marketplace engine plugins may implement materially different
algorithms while conforming to the same host-visible runtime protocol.

### Role-provider plugins

Model, memory, computer-resource, tool, artifact, channel, device, and child
agent providers remain independent plugins. An engine may require their public
contracts but must not import them, call private services, inspect their active
registries, or carry their provider-specific configuration.

### Shell and host policy

The shell and host policy resolve explicit operation bindings. Selection made
in a frontend is host input, not an untrusted field in the agent goal and not a
hidden engine default.

## Deterministic Kernel Around A Stochastic Engine

Stochastic engine behavior does not require stochastic kernel rules.

Given one observed provider proposal or result, Core can deterministically:

1. validate the current Run and binding revision;
2. enforce budget and authority;
3. create the next Move when an admitted action requires one;
4. record intent before an external effect;
5. invoke one exact bound role;
6. validate and persist the resulting facts;
7. expose only the accepted sanitized observation; and
8. accept another proposal or a terminal engine result.

The engine chooses the next proposal. Core validates the boundary around that
choice. Replaying the same goal need not reproduce the same proposals, number
of Moves, provider outputs, or final answer.

## Move Meaning

A Move remains one atomic durable cognitive or action step within a Run.

The kernel must not model every Python branch, token, private scratch object,
or internal engine component as a Move. Pure in-process computation with no
separate authority, durable claim, checkpoint, or external effect may remain
transient engine behavior.

Every meaningful delegated operation crossing the plugin membrane does require
its own host-mediated Move or another separately accepted durable operation
shape. Examples include:

- model inference;
- memory retrieval or mutation;
- computer-resource allocation or execution;
- a typed tool or device action; and
- a delegated child-agent run.

One Move must not conceal multiple independently authoritative effects. A model
Move cannot contain an unrecorded tool execution merely because the model
requested it.

The next profile decision must explicitly decide whether a valid engine may
complete without any delegated Move. Its acceptance matrix must exercise zero
proposals whether zero is accepted as a no-op completion or rejected as an
invalid terminal shape. Core must never fabricate a Move solely to satisfy a
cardinality assumption.

## Execution Profile Identity

Execution profiles should identify host-visible protocol semantics, such as:

- sequential versus concurrent active-Move rules;
- synchronous-only versus checkpointed/resumable execution;
- binding and authority protocol versions;
- cancellation, lease, and recovery behavior;
- content and observation persistence policy; and
- aggregate terminal and commit-uncertainty semantics.

They should not identify:

- an exact successful Move count;
- a prompt, planning, reflection, or decomposition algorithm;
- a model-call count;
- one engine vendor's loop name;
- a particular memory strategy;
- a particular computer-resource provider; or
- the concrete set of tools selected for one operation.

Role composition belongs in an operation binding. Engine strategy belongs in
the engine plugin. Profile versions change only when the host-visible protocol
or compatibility contract changes.

`agent.run.single_move.model_only.v1` remains closed and may coexist as a
minimal conformance or compatibility profile. A future general profile must be
new; it must not widen the v1 schemas or reinterpret v1 cardinality.

## Finite Typed Roles

"Finite" constrains the authority surface of one admitted operation. It does
not constrain the Run to a fixed Move count or fixed action graph.

A host-resolved operation binding may contain a finite set such as:

```text
model.reasoner       -> exact model provider/model
model.verifier       -> exact model provider/model
memory.long_term     -> exact memory provider
compute.primary      -> exact local-host resource provider
compute.sandbox      -> exact E2B-like resource provider
agent.delegate       -> exact compatible agent provider
```

Each role binding needs:

- a stable operation-local role key and typed role contract;
- exact provider, plugin, capability, and contract identities;
- exact activated manifest digest, runtime artifact revision, provider sidecar
  identities, connection revisions, and binding digests where applicable;
- a host-owned configuration/resource reference and digest rather than raw
  provider configuration;
- multiplicity and concurrency semantics;
- effective risk and composed authority;
- request/result schema identities and host-readable limits;
- result visibility and persistence policy;
- operation lifetime, budget, revocation, and retained-handle behavior; and
- required durable intent, terminal facts, and causal relations.

The engine may choose dynamically among those handles and may use an admitted
handle repeatedly while budget and policy permit. It cannot add a provider,
change a route, expand a schema, or increase a budget.

This is not a generic ambient capability invoker. The forbidden form is:

```text
invoke_capability(arbitrary_name, arbitrary_provider, arbitrary_payload)
```

The permitted shape is a finite host-materialized set of attenuated handles.
Each handle is already bound to one contract and provider, accepts only its
canonical request schema, and can be revoked without granting registry access.

An engine may inspect public role aliases and canonical capability schemas
needed to construct a request. It does not need provider secrets or private
configuration. Whether concrete provider identity is visible to the engine is
a separate minimum-disclosure decision; it remains fully visible to host
policy, audit, and the user.

## Recommended First General Runtime Shape

The smallest useful general proof is dynamically sized and sequential. It is
not an exact-N profile.

Its host-visible semantics should include:

```text
one explicitly selected agent provider
one host-created Job and Run
a finite immutable role binding for the active execution phase
zero or more just-in-time host-created Moves, subject to the accepted terminal
  lower bound
at most one active Move
plugin-selected next role and termination
host-enforced budget and revocation
per-Move strict intent, child facts, and provenance
aggregate Run completion independent of exact Move count
no implicit continuation, parallelism, or crash recovery
```

The first synchronous slice must also exclude yield, budget extension, active
Run rebinding, phase revision, checkpoints, child-agent delegation, leases,
cancellation, and recovery. Those behaviors require durable states and
protocols that do not exist today.

The engine may perform one, two, or many model calls, may alternate among bound
roles, and may finish after recovering from an ordinary failed attempt. The
profile enforces sequential execution, not a predetermined sequence.

### Provider protocol

A long-lived operation-scoped callback controller can prove a synchronous
dynamic loop, but it must not silently become the permanent recovery protocol.
It cannot survive process loss and encourages retained in-process state.

The preferred durable direction is a host-driven advance/yield protocol:

```text
Core invokes engine advance with bounded observation and checkpoint context
-> engine returns one typed bound-role proposal, terminal result, or yield
-> Core persists the required state and executes the admitted proposal
-> Core records and validates the Move outcome
-> Core invokes engine advance again only when policy permits
```

The engine still owns the harness. Core does not choose the proposal or know in
advance how many advances will occur. Host-driven advancement makes revocation,
budgeting, checkpointing, process restart, and one-effect-per-Move provenance
possible without retaining a live callback.

Engine advance has no bound-role invocation authority of its own. For resumable
execution, Core assigns an advance identity and supplies the exact terminal
prefix, binding, budget, observation, and checkpoint revision. The engine
returns at most one closed proposal, terminal result, or yield plus a bounded
checkpoint candidate. Core persists and strictly reads back that decision and
checkpoint revision before creating a Move. An uncertain or lost advance
decision is not automatically repeated, because a stochastic re-entry may
produce a different proposal.

Yield is not admitted until a profile defines a durable nonterminal phase plus
wake and resume contracts. Leaving `Run.state` as `running` cannot distinguish
active execution from a quiescent yielded session.

The first accepted profile may remain synchronous and non-resumable if that
limitation is explicit. Its provider context must still be operation-scoped,
atomically frozen after return, and incapable of use from another thread,
process, Run, or binding revision.

### Just-in-time lifecycle

Core should not pre-create an arbitrary number of Moves.

For each admitted role proposal, the host should:

```text
strictly validate the terminal prefix and absence of another active Move
validate the proposal against the exact role contract
consume or reserve the applicable budget
revalidate caller, engine, role, provider, connection, and binding authority
create and start the next host-numbered Move
commit and strictly read back that Move before provider work
record metadata-only intent
invoke the exact bound provider outside the SQLite transaction
validate strict child terminal facts
record causal provenance and terminalize the Move
read back the terminal prefix before returning an observation to the engine
```

Sequence values are contiguous for committed Moves. A new Move cannot start
while another Move is pending or running in the sequential profile.

### Recoverable Move outcomes

Move lifecycle state, role outcome, recoverability disposition, and aggregate
Run outcome are distinct.

For the proposed sequential profile, `completed` means that Core proved the
bound role's canonical success predicate and atomically committed its mandatory
provenance. A successful role invocation may return a negative domain result,
such as not found or a contract-defined nonzero process result, and still be
completed. `failed` means that an admitted Move reached a canonical, known
non-success terminal outcome. Failed does not by itself terminalize the Run.

Core may admit another Move after a failed Move only when strict readback proves
the exact terminal lifecycle, closed outcome code, required provenance, and a
host-derived recoverable disposition under the current binding, authority,
policy, and remaining budget. A role contract may declare an outcome
recoverable-capable, but provider prose or exception type never decides
continuation.

A rejection before Move creation creates no Move. Missing or contradictory
provenance, commit or external-outcome uncertainty, operation-wide authority or
binding invalidation, and controller/checkpoint corruption are session-fatal or
`outcome_unknown` and forbid another advance.

Core must never automatically retry an external effect. A later engine proposal
is a new Move with its own budget, intent, authority checks, and provenance.

These conditions are session-fatal and forbid another Move:

- authority or binding corruption that invalidates the operation itself;
- retained, concurrent, reentrant, or cross-scope controller misuse;
- malformed or contradictory parent lifecycle facts;
- missing mandatory provenance after an external effect;
- commit-dispatch or external-outcome uncertainty; and
- any structural state for which Core cannot prove a canonical terminal prefix.

The accepted design must classify every error as recoverable Move failure,
terminal Run failure, cancellation, pause/yield, or `outcome_unknown`. It must
not rely on exception type or provider prose.

Recoverability requires a new profile-specific terminal grammar. It must define
per-Move failure closure and provenance, which failed states may appear in a
canonical terminal prefix, and whether aggregate Run success may follow each
fixed failure reason. ADR-116's aligned one-Move Job/Run/Move states do not
supply that grammar and remain unchanged.

### Aggregate termination

Successful Run completion should require:

- a valid engine terminal result;
- no pending or running Move;
- a canonical contiguous terminal Move prefix;
- exact binding and authority facts for the execution phase;
- no fatal controller or commit-uncertainty state;
- mandatory outer trace and aggregate lifecycle facts; and
- strict committed-state readback before a success response.

A canonical terminal Move prefix contains contiguous sequences `1..M`. Every
Move is completed or canonically failed and has exactly one accepted terminal
lifecycle and outcome shape. `skipped` is not admitted by this just-in-time
profile. Every failed Move preceding a later Move carries a durable
host-derived recoverable disposition.

Success must not require an exact Move count. Failure must preserve previously
terminal Moves rather than rewriting them to match the aggregate Run outcome.

### Budgets

Dynamic does not mean unbounded.

The host must issue a finite safety envelope for every execution phase. The
following are possible future dimensions, not claims that Core can meter them
today:

- Move or role-invocation count;
- concurrent active work;
- model tokens or monetary cost;
- wall-clock or lease duration;
- request, result, checkpoint, and persisted-content bytes;
- external egress or high-risk effects; and
- child-agent depth, breadth, and aggregate descendant budget.

A Move limit is a policy ceiling, not an expected algorithm, request field, or
profile identity. The engine cannot increase it. A user or policy may issue a
larger envelope or, under a future continuation contract, extend a paused Run
through a new host-authored budget revision.

The first synchronous dynamic contract should meter only a dimension Core can
prove directly. Its envelope needs at least one non-renewable progress bound
covering every engine advance, including an advance that creates no Move, plus
finite limits for every effect-bearing dimension it admits. Accepted
bound-handle attempts are the simplest first effect budget. The contract must
define atomic reservation, consumption, known rollback/refund, and
commit-uncertainty rules.
Tokens or monetary cost require trusted provider usage facts; wall time
requires cancellable workers or leases; descendant budgets require escrow and
reservation accounting. None may be advertised as enforced before those facts
and mechanisms exist.

Failed or uncertain dispatched attempts consume the applicable attempt, egress,
and risk budgets. A reservation may be released only after Core proves that no
dispatch occurred. A later host-authored budget revision never resets prior
consumption.

The first synchronous profile may fail closed on budget exhaustion. Pause,
approval, replenishment, and continuation require explicit states and an
accepted binding/budget-revision protocol; they must not be simulated by
silently resetting counters.

A resumable design also needs immutable execution-phase epochs. Each epoch
binds exact binding and budget revision digests, and every Move references its
epoch. Advancing an epoch requires a quiescent durable transition that revokes
all old handles. Current Run/Move states do not provide pause, suspension, or
phase-revision semantics, so the first synchronous profile cannot implement
live extension or rebinding.

### Crash and checkpoint direction

A synchronous first proof may leave an inspectable running prefix after process
loss and make no automatic recovery claim. It must never reinvoke a provider
from ambiguous facts.

A production resumable profile needs a separate checkpoint contract covering:

- plugin ownership and schema/version compatibility;
- exact engine revision and binding digest;
- content size, sensitivity, retention, and encryption policy;
- atomic relation to the last canonical Move prefix;
- a durable advance/proposal identity tied atomically to the checkpoint
  revision and any reserved Move;
- rejection of stale checkpoint re-entry after a proposal was admitted;
- lease generation and fencing so a recovering worker cannot race a still-live
  worker;
- restoration without retained live handles;
- authority and provider revalidation after restart; and
- deterministic treatment of an intent with unknown external outcome.

Core may persist an opaque, bounded plugin-owned checkpoint reference. It must
not interpret private planning state or turn one engine's checkpoint schema into
a kernel data model.

A persisted engine checkpoint remains engine-owned Run state. It is not shared
memory merely because it survives a process. Promotion of scratch or checkpoint
content into durable memory requires an explicit memory-provider operation,
memory authority, canonical memory identity, and provenance. Provider-private
checkpoint or memory storage must not become the only canonical identity needed
to inspect or port shared memory facts.

## Memory Independence

Memory has three different boundaries that must not be conflated:

1. **Transient engine scratch state.** Private, process-local state may remain
   inside an engine when it carries no independent durable or shared meaning.
2. **Durable or reusable memory.** Retrieval, recording, consolidation,
   ranking, decay, indexing, and privacy behavior belong to memory-provider
   plugins behind accepted contracts.
3. **Context contribution.** Memory selected for a model context participates
   through context-source/assembly contracts and provenance rather than direct
   prompt mutation.

A memory plugin may run daily conversation consolidation as its own scheduled
Job/Run or event-driven workflow. It does not need to be a private child of an
agentic engine. An engine can consume its retrieval or recording roles without
owning its storage, ranking strategy, or lifecycle.

Memory role contracts need to distinguish read, write, consolidation, and
context-contribution authority. They also need identity, sensitivity,
retention, provenance, bounds, multiplicity, and result-disclosure semantics.
A raw engine `memory_items` list or Python abstract class is not a Branespace
memory contract.

Shared memory identity and provenance must project through accepted branes,
events, relations, and content ownership even when a provider maintains private
indexes or derived storage. That boundary is required for inspection,
replacement, and portability between memory providers.

## Computer-Resource Independence

Computer resources are lifecycle-bearing providers, not a provider name or
workspace field in an agent request.

The resource model must distinguish:

```text
configured connection/account
-> resource template or allocation request
-> allocated resource instance
-> operation lease over that instance
```

Those identities have different authority, lifecycle, and provenance. A
connection grants neither allocation nor execution. A template is not a live
machine. An allocated instance is not an active lease.

Local-host, Docker, E2B-like sandbox, Modal-like compute, Azure VM, remote
machine, and future providers should conform to stewarded resource and
operation contracts while retaining provider-specific behavior in their own
plugins.

Computer-resource plugins own:

- settings and secret references;
- SDK, CLI, and transport integration;
- readiness and provider-specific diagnostics;
- concrete acquire, renew, release, and provider-side lease effects;
- allocation, attachment, and isolation implementation and claims;
- file or artifact staging and synchronization;
- process execution and observation;
- cleanup and resource release; and
- provider-specific cost and locality metadata.

The host binding references an exact configured resource or connection without
copying provider configuration into the engine request. High-risk operations
such as unrestricted local-host execution require their own exact authority and
cannot inherit a cloud-sandbox grant.

Core owns lease identity, admission, expiry, revocation, state transitions, and
durable facts. The resource provider owns the concrete provider-side acquire,
renew, release, and diagnostic behavior. Provider success does not let the
plugin invent or mutate host lease facts.

A user may bind one resource as `compute.primary`, bind several resources under
distinct aliases, or choose a different provider for the next Run. A live
provider swap cannot occur inside an active Move. Switching an existing Run
requires an explicit paused/continuation boundary, a new binding revision,
authority revalidation, handle revocation/rematerialization, and durable audit.

This supports frontend selection without giving the engine provider discovery
or arbitrary routing authority.

The current connection-selection contract does not yet support this complete
operation-specific resource binding. ADR-078 currently accepts only its narrow
connection-resolution slice and rejects per-invocation connection selection.
The future resource-binding decision must explicitly amend that boundary; it
cannot infer selection from a global default.

The frontend edits or requests host-owned profiles and binding revisions. It
does not own their durable truth or route providers directly. Profile
persistence, precedence, resolver behavior, commands, and readback remain
separate unimplemented decisions.

## Capability Contract Prerequisites

Current capability descriptors do not yet contain enough information for a
schema-driven finite role set. Before a general bound-role profile, accepted
work must define provider-agnostic capability contracts containing at least:

```text
capability and contract-steward identity
request schema id/version/digest
response schema id/version/digest
host-readable validation language and limits
compatibility and deprecation rules
request/result size bounds
side-effect and retry-safety classification
default result-disclosure and content-persistence policy
```

A future authoritative role binding must combine ADR-118's exact provider
contract sidecar with separately accepted host-readable operational semantics:

```text
provider/plugin identity and activated manifest digest
host-derived effective risk from provider declaration and policy floor
egress, connection, and locality classification
readiness and resource-lifecycle semantics
supported result-disclosure contract
```

ADR-117 provides bounded source contract packages and exact compatibility
references. ADR-118 now provides an atomically published runtime sidecar that
binds the exact provider, activated manifest digest, host-derived runtime
artifact revision, and contract digest. Both are declared identity claims, not
semantic conformance proof, trust, routing, authority, or binding.

No accepted memory contract steward, computer-resource contract steward,
selected-package trust policy, role-plan resolver, or structured operational
descriptor exists. A role plan must fail closed unless it proves the exact
ADR-117/ADR-118 selected-scope intersection plus those later gates. Resolved
source references or sidecar presence alone are never sufficient execution
authority.

Role authority must be dual-subject and operation-specific: the original caller
authorizes the exact composed role plan, and the delegating engine independently
holds exact authority for each role it may exercise. A live handle is only a
revocable attenuation of those durable grants.

Memory scopes must separate retrieval, record, consolidation, and
context-disclosure authority. Computer-resource scopes must bind the exact
provider/configuration reference, resource class, isolation claims, mounts,
network/egress policy, cost envelope, instance count, lifetime, and permitted
operations. These scope schemas do not exist yet.

Core must validate canonical request structure before provider side effects
without executing plugin-supplied validation code. Provider-native model tool
payloads are adapter inputs to canonical contracts, not permission or durable
truth.

Raw results may contain secrets, personal data, binary content, external
handles, or unbounded provider details. Role contracts must separate result
size from result visibility. The default is no engine-visible raw result. Any
transient observation requires a bounded canonical disclosure contract and
exact authority. Persisted content additionally requires a message, artifact,
or other content owner with retention, privacy, and provenance.

## Multi-Agent Evolution

Meaningful child or peer agents are separate admitted agent operations, not
private plugin calls.

A parent engine may receive a bound child-agent role. Invoking it creates a
parent Move, a separately authorized child Run with its own binding and budget,
and a durable causal relation. Delegated authority is attenuated; it is not the
parent's complete authority copied downward.

Depth, breadth, cycle prevention, descendant budgets, cancellation propagation,
result disclosure, and failure propagation are host policy. They are not exact
parent Move counts.

The first synchronous dynamic profile must not admit child-agent delegation.
Waiting on a child can outlive the parent process and therefore depends on
checkpoint, lease, fencing, cancellation, and budget-escrow semantics. A later
resumable sequential profile may admit at most one active child action and wait
for its terminal observation. Parallel workers, fan-out, races, joins, peer
communication, and partial cancellation require a later profile whose identity
reflects those host-visible concurrency semantics. They do not require profiles
named after the number of agents or Moves.

An engine may use private internal planner objects freely when they have no
independent authority, durable identity, or external effect. Once an internal
participant requires independent authority, lifecycle, resources, or durable
provenance, it must cross the child-agent boundary.

## Acceptance Matrix For A Future Decision

A normative companion for the dynamic sequential profile must cover at least:

1. zero, one, two, and many provider proposals, including the explicitly
   decided zero-Move terminal rule;
2. stochastic branching where the next role depends on a prior sanitized
   observation;
3. repeated use of one role and alternating use of several exact roles;
4. no exact Move count in profile identity, request, successful response, or
   terminal eligibility;
5. one active Move, contiguous host sequences, and a canonical terminal prefix;
6. recoverable failed Moves followed by successful alternative action;
7. fatal versus recoverable error classification with fixed public reasons;
8. progress-budget exhaustion for advances that create no Move, effect-budget
   reservation/consumption/refund, and denial of counter reset;
9. caller, engine, role, provider, connection, and binding revocation between
   Moves and immediately before effects;
10. retained, concurrent, reentrant, cross-thread, cross-Run, and
    cross-binding-revision handle misuse;
11. provider denial, unavailable state, exception, invalid request/result,
    missing intent, malformed child facts, relation failure, and strict readback
    failure;
12. rejection before Move admission creates no Move; invocation failure cannot
    be hidden behind `completed`; and no continuation follows a fatal failure;
13. every commit-uncertainty window before and after external effects;
14. crash after any completed or failed terminal prefix with no automatic
    provider reinvocation;
15. persistence/readback uncertainty around a stochastic advance decision and
    explicit rejection of yield in the first synchronous profile;
16. result disclosure, size limits, content non-persistence, and log/source
    audits;
17. multiple installed engine, memory, and computer-resource providers with
    exact explicit selection and ambiguity denial;
18. frontend-selected resource substitution for a new Run and rejection of an
    unaccepted live swap;
19. explicit absence of child-agent delegation from the first synchronous
    profile;
20. fresh-process inspection of every canonical, interrupted, malformed, and
    `outcome_unknown` shape; and
21. compatibility with the unchanged ADR-116 single-Move profile.

Property and state-machine tests should vary proposal count and failure
position rather than duplicating one test suite per exact count.

A later child-agent profile needs its own depth, cycle, authority attenuation,
budget escrow, cancellation, result-disclosure, and causal-provenance matrix.

## External ADR-116 Gate Closure

The external single-Move production gate closed on 2026-07-11 at:

```text
external commit  a6c2c596e9857c272990d7e3569cc16b86909e1f
external branch  main
external status  fully clean, including untracked files
Core commit      39d699f26d8d2f3a2c98409398042a155b04072b
Core checkout    /private/tmp/branespace-core-adr116-39d699
external tests   62 passed
```

The sole canonical pin is `acceptance/adr116-core-baseline.json`.
`scripts/verify.py` rejects Core commit drift and any tracked or untracked
Core change. The staged package contains exactly:

```text
plugin.json
agentic_engine_runtime/__init__.py
agentic_engine_runtime/runtime.py
```

The complete matrix covers exact authority revocation, zero/two callback
attempts, provider failure and invalid result, relation failure, retained
context, malformed child facts, same-plugin/composite rejection, fresh-process
inspection, content policy, and the staged-source audit. Core independently
reproduced the result, and both checked worktrees remained clean.

The closed gate validates the existing proof. It does not make the
single-Move profile the general engine architecture.

## Rejected Alternatives

- **Continue with exact-N profiles:** this encodes engine control flow into the
  host contract and cannot represent stochastic decomposition.
- **Rename exact two-Move as fixed sequence:** the semantic error remains after
  the rename.
- **Let the engine run an opaque loop around private providers:** this hides
  authority, effects, lifecycle, and provenance from Branespace.
- **Expose RuntimeService or Job/Run/Move mutation:** an operation-scoped
  provider must request actions; Core remains the direct lifecycle mutator.
- **Expose an ambient capability registry or service locator:** enablement is
  availability, not operation authority.
- **Put provider/model/resource ids in the agent request:** routes are
  host-authored binding input, not goal data.
- **Use caller `max_steps` as the algorithm:** host budget is a safety ceiling,
  not engine strategy.
- **Treat every provider failure as Run failure:** dynamic engines must be able
  to recover from canonical failed attempts without rewriting history.
- **Permit automatic retries:** every later attempt is a new engine proposal,
  Move, authority check, and causal fact chain.
- **Embed memory or computer-resource implementations in Core:** only their
  stable contracts, authority, lifecycle, and shared provenance cross the
  kernel boundary.
- **Hot-swap a resource during an active Move:** binding revision and handle
  revocation require a quiescent accepted boundary.
- **Claim resumability from a long-lived callback:** durable recovery requires
  checkpoints and host-driven re-entry, not retained process memory.

## Decisions Required Before Implementation

No production Core or external dynamic-loop code should be implemented from
this feasibility note alone. The next accepted dynamic-profile decision must
define execution from one concrete engine exchange rather than depend on a
speculative generic admission substrate:

- the first general profile's host-visible semantics without exact-N identity;
- whether zero-Move success is valid;
- provider advance/yield or synchronous-controller protocol;
- budget reservation, consumption, exhaustion, and any future revision rule;
- execution-phase epochs for any future yield, extension, or rebinding;
- advance idempotency and worker fencing for any resumable protocol;
- recoverable versus fatal Move outcome taxonomy;
- per-Move and aggregate transaction shapes;
- strict intent, child facts, provenance, and inspection;
- result delivery and content ownership during execution;
- crash behavior and whether checkpoint/resume is included or explicitly
  deferred; and
- an immutable external acceptance gate.

Memory and computer-resource contract families need separate accepted designs.
They must remain independent plugins and must not be reduced to private engine
adapters. A common role/binding membrane should be generalized only after at
least two concrete families demonstrate shared semantics.

## Recommended Sequence

Completed prerequisites:

- the external ADR-116 gate is closed and immutably pinned; and
- the permanent exact-cardinality/engine-ownership correction is accepted; and
- ADR-117 source contract packaging and declared compatibility references are
  implemented without claiming runtime conformance; and
- ADR-118 host-derived runtime artifact revisions and provider contract
  sidecars are implemented as exact identity claims without routing or binding
  enforcement.

The phase-2 feasibility design is recorded in
`2026-07-11-finite-agent-role-plan-and-independent-provider-binding-feasibility.md`.
It is proposed and non-authoritative.

Next sequence:

1. Review and accept the reduced ADR-119 only after its exact-connection
   companion passes independent architecture, security, and documentation
   closure.
2. If accepted, prove exact named same-owner connection selection, snapshot
   staleness, existing-authority narrowing, atomic binding/start facts, and
   restart inspection with a deterministic model fixture.
3. Separately accept and implement one dynamically sized agent-engine exchange
   with one concrete bound model role, preserving ADR-116 unchanged.
4. Prove variable proposal counts and recoverable failure with deterministic
   test providers rather than concrete memory or computer implementations in
   Core.
5. Accept independent memory contracts and prove provider substitution.
6. Accept independent computer-resource lifecycle and execution contracts and
   prove local plus remote substitution.
7. Generalize a shared role-binding contract only from the common behavior
   demonstrated by those real families.
8. Add checkpointed continuation, child-agent delegation, and later concurrent
   graph semantics through profiles that describe those host-visible runtime
   guarantees rather than algorithmic step counts.
