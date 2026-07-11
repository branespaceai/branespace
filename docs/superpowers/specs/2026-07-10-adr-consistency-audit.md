# ADR Consistency Audit

Date: 2026-07-10

## Status

Completed full-corpus semantic cross-check of ADR-001 through ADR-114. ADR-115
is the accepted reconciliation decision for the critical composite-provider
findings. A post-implementation follow-up on 2026-07-10 also checked ADR-115,
ADR-116, the committed Core implementation, and the external agentic-engine
release candidate. A 2026-07-11 follow-up corrected the unaccepted exact-Move
profile sequencing recommendation and reconciled the permanent dynamic-loop
ownership boundary across ADR-063, ADR-064, ADR-097, and ADR-116. A second
2026-07-11 follow-up independently reproduced and closed ADR-116's immutable
external production gate. This report is audit evidence, not a new
architecture decision.

## Method

The corpus was divided into three independent tranches, cross-checked against
the current source and external agentic-engine fixture, then merged by
invariant rather than by wording similarity. Normal incremental deferral was
not treated as contradiction when a later accepted ADR clearly supplied the
missing slice.

The audit prioritized:

- authority and data-egress identity;
- kernel/plugin ownership;
- runtime activation gates;
- durable provenance and transactionality;
- command-origin and HTTP ordering;
- secret persistence;
- bounded reads and context composition;
- status, amendment, and roadmap drift.

## Critical Reconciliation

### Composite egress authority

**Finding:** ADR-079 required exact provider/model/egress authority, while the
ADR-114 child call admitted only the delegator. A primary provider classified
as local could therefore delegate original-caller data to a cloud provider
without an exact downstream grant held by the original caller.

**Disposition:** ADR-115 requires the `composite_model` / `delegated`
classification and exact downstream authority from both original caller and
delegator. The first profile also fixes the child model id to the parent model
id.

### Activation gate bypass

**Finding:** ADR-113 and ADR-114 explicitly left production agentic-engine
activation blocked, but the external repository registered the provider after
passing a fixture gate.

**Disposition:** ADR-115 states that cross-repository compatibility cannot lift
a Core gate. Stale self-providing/self-requiring `model.infer` runtimes fail
validation until they publish the accepted runtime declaration and authority
classification. Follow-up verification on 2026-07-10 confirmed that the
revised external agentic-engine implementation passes all 47 acceptance tests
against the accepted Core gate, including fresh-process provenance inspection.

### Caller-authored provider requirements

**Finding:** downstream requirements were supplied by app-service callers and
tests rather than loaded from the selected provider's runtime contribution.

**Disposition:** ADR-115 makes requirements runtime-owned declarations.
Caller-supplied declarations are non-authoritative and fail closed.

### Model primitive versus agent runtime

**Finding:** ADR-073 excluded planning, tools, memory, and runs from
`model.infer`; ADR-112 nevertheless described full agentic orchestration behind
a composite model provider.

**Disposition:** ADR-115 limits composite model providers to one bounded
model-like transformation. ADR-116 accepts the first distinct bounded
`agent.run.single_move.model_only.v1` profile with host-owned durable lifecycle,
authority, and provenance. Broader loops, tools, memory, computer resources,
and multi-agent behavior remain future versioned agent profiles rather than
extensions of `model.infer`.

### Optional provenance

**Finding:** ADR-112 made traceable parent/child facts an activation
prerequisite, while ADR-114 suppressed relation failures.

**Disposition:** ADR-115 requires a pre-call delegation intent and atomic
parent-terminal/child-trace/intent linkage. Failure cannot produce successful
parent provenance and never reinvokes a provider. A denied, failed, invalid,
or otherwise non-successful child also forces a failed parent while preserving
the validated metadata-only relation.

## High-Priority Corrections

### Provider operation lifetime

Retained `ProviderInvocationContext` and `RuntimeConnection` objects could
resolve new secrets after handler return because only the bound model callback
was revoked. One shared thread-affine operation scope now governs every host
callback and revokes them together.

### Missing command origin

Conversation app services upgraded missing or empty origins to `local.cli`.
Transport-neutral command boundaries now require an explicit non-empty origin;
only CLI composition supplies `local.cli`.

### Secret-like field variants

The settings invariant recognized exact names only. Normalized provider-prefixed,
camel-case, private-key, authorization, and session-cookie variants are now
covered while explicit secret-reference fields and benign token-budget fields
remain valid.

### Read-only HTTP runtime execution

HTTP preflight queries could import and execute activated plugin entrypoints.
Read-only server queries must consume the runtime snapshot mounted during
server composition. Explicit CLI runtime loading remains an operational
diagnostic, not a pure query.

### Generic HTTP model invocation

The generic synchronous HTTP capability command admitted all capability names,
conflicting with later model-operation boundaries. It now rejects
`model.infer` before runtime loading, idempotency reservation, provider
invocation, or event append.

### Protected request ordering

ADR-005's generic decode-first sequence conflicted with secret-bearing
protected routes. The corpus now distinguishes public/read-only parsing from
protected mutations, which establish host authority before body decoding or
deep validation.

## Medium-Priority Reconciliation

### Runtime transaction composition

Every RuntimeService mutation previously opened its own transaction, preventing
atomic Job/Run/Move composition. Transaction-owned variants now permit one
outer transaction while public methods retain existing behavior.

### Context decode bounds

ADR-096's character budget was applied after full object reads. The corrected
path applies per-object and cumulative byte caps plus decoded-character bounds
before content can enter the context packet.

### Conversation recency terminology

ADR-091 correctly called relation sequence a traversal cursor, while ADR-094
called it chronological and ADR-096 used it for recency. The consistent term is
append/ingestion order. It is a deterministic current policy input, not a final
semantic occurrence-time contract.

### Temporary host context composer

ADR-095 assigns authoritative conversation stages to plugins; ADR-102 permits a
temporary host bridge. The bridge remains diagnostic and cannot become the
product-authoritative conversation path until deterministic plugin binding is
accepted.

### Generic causality stewardship

The model-invocation-to-capability-invocation relation is generic provenance,
not conversation vocabulary. Stewardship should migrate from
`core.conversations` to `core.models` or a generic invocation-provenance owner
without changing existing durable relation identity.

## Documentation Drift

The audit also reconciled:

- ADR-041's implemented-but-`Proposed` status;
- ADR-030 readiness semantics amended by ADR-032;
- ADR-040's later `local.http` extension;
- ADR-053 generic grant tuple terminology;
- ADR-054 `local.http` command-origin spelling;
- ADR-078 roadmap phase numbering;
- unsupported clean-audit claims in ADR-062 and ADR-071;
- the blueprint's stale Milestone 0 and runtime-future wording;
- ADR-112 through ADR-114 amendment metadata.

The post-ADR-116 follow-up also corrected stale implementation status in
ADR-098 through ADR-100, ADR-103 through ADR-106, and ADR-116. Those corrections
record implementation and gate evidence only; they do not widen any accepted
contract.

The `next implementation` and similar rollout sections in ADR-071 through
ADR-081 are historical sequencing records. They are not current work-order
authority; later accepted ADRs and the decision spine govern current behavior.
ADR-112 through ADR-114 now label their pre-ADR-115 activation-delay
consequences as historical rather than presenting them as the current gate.

## Post-ADR-116 Implementation Follow-Up

### Core implementation

Core is clean at exact commit:

```text
39d699f26d8d2f3a2c98409398042a155b04072b
```

The bounded `agent.run.single_move.model_only.v1` implementation exists under
the accepted package boundaries. Independent verification completed the full
2,044-test Core suite plus the focused agent, causality, runtime, architecture,
Ruff, formatting, and diff checks. The Core implementation gate is closed.

### External production gate

The initial external source at
`/Users/ivansivak/dev/projects/branespace_plugins/agentic_engine` passed 55
tests but did not close ADR-116's normative external production gate. The
post-implementation audit found:

1. The source tree and its parents had no Git metadata, so no external commit,
   branch, or clean-worktree state existed to pin.
2. The external feasibility document and its documentation assertion contained
   `39d699f26d8f3a2c98409398042a155b04072b`, which is not the committed Core
   SHA. The runtime acceptance test and README used the correct SHA, so the
   documentation test accepted contradictory pins instead of rejecting them.
3. The test named as a clean-Core check used
   `git status --short --untracked-files=no`, which intentionally ignores
   untracked files and therefore did not prove a fully clean checkout.
4. The external integration suite did not cover the complete matrix required
   by the companion specification: agent revocation, zero/two callback
   attempts, agent-provider failure and invalid result, relation failure,
   agent-context retention, missing/duplicate/malformed child facts,
   same-plugin/composite-model rejection, and the complete ambient-path and
   content-logging audit were absent or only covered by Core-local tests.
5. The staged production package copied legacy adapter modules that carried
   operation-selected downstream/model identity, workspace, step-count,
   memory, tool-capability, and computer-resource fields. Those modules were
   not used by the thin `agent.run` handler, but they remained executable
   production source and conflicted with the external resume gate's
   release-surface rule.

All findings were resolved at immutable external commit
`a6c2c596e9857c272990d7e3569cc16b86909e1f` on `main`:

- the external worktree is fully clean, including untracked files;
- `acceptance/adr116-core-baseline.json` is the sole canonical Core pin;
- `scripts/verify.py` rejects commit drift and tracked or untracked Core
  changes;
- the staged production package contains exactly `plugin.json`,
  `agentic_engine_runtime/__init__.py`, and
  `agentic_engine_runtime/runtime.py`; and
- the complete external gate matrix contains 62 tests.

Core independently reproduced the gate with
`PYTHONDONTWRITEBYTECODE=1` against the exact clean checkout at
`/private/tmp/branespace-core-adr116-39d699`. All 62 tests passed, and both
the external and temporary Core worktrees remained fully clean afterward.

Disposition: the ADR-116 external production gate is closed. Eligibility is
limited to the immutable external revision and the unchanged single-Move
profile. This result neither accepts nor authorizes a dynamic agent profile.

### Future agent-run sequencing correction

The generic runtime tables and services already support multiple sequential
Moves without a migration. The ADR-116 agent implementation does not: its
schemas, callback controller, lifecycle initialization, failure closure,
strict readers, response, and inspection DTOs are all deliberately closed
around one sequence-1 model Move.

Post-audit review rejected an exact two-model-Move profile as the next general
architecture. The single-Move contract is a valid conformance proof, but a
one/two/three-Move profile ladder would encode stochastic engine control flow
into kernel-visible contracts. Renaming an exact sequence would not correct the
boundary.

The next general profile should be dynamically sized. The agentic-engine plugin
chooses the next admitted role and termination from runtime observations. Core
owns host-created Moves, one-active-Move rules for an initial sequential
profile, budgets, exact role authority, revocation, per-Move provenance,
aggregate lifecycle, commit uncertainty, and strict inspection. A finite role
set bounds the operation's authority surface; it does not predetermine the
Move count or action graph.

Execution-profile identities should describe host-visible protocol semantics
such as sequential versus concurrent work, synchronous versus resumable
execution, binding/authority version, cancellation/recovery, content policy,
and aggregate terminal behavior. Role composition belongs in an operation
binding. Loop, decomposition, recovery strategy within admitted outcomes, and
termination belong to the engine plugin.

Under the accepted general Move definition, model -> capability/tool -> model
still requires three separately proven Moves if that sequence occurs. The
kernel records the observed sequence; the profile does not require it in
advance or conceal the capability effect inside a model Move.

Before any tool-bearing profile, separate accepted work must define
host-validatable capability request/result schemas, finite operation-bound role
plans, exact composed authority, host-authored budgets, strict pre-call intent
and terminal facts, Move/capability provenance, result visibility and
ownership, recoverable-versus-fatal outcome taxonomy, and no-implicit-retry
crash semantics. A provider-native tool-call adapter is downstream of those
canonical contracts, not their source.

### ADR-117 source contract-package follow-up

ADR-117 implements the source-description portion of the previously deferred
contract work. It adds bounded, versioned capability-contract packages plus
exact provided and required compatibility references. Those declarations are
inert source claims: they do not prove runtime provider conformance, trust,
selection, activation, authority, or invocation eligibility.

The implementation reconciles three older decisions explicitly:

- ADR-008 now permits atomic replacement of a changed durable plugin release
  identity, resets the lifecycle to `installed`, and preserves exact-reinstall
  idempotency;
- ADR-064's historical statement that per-contract versioning was absent now
  points to ADR-117's narrow capability-contract package boundary; and
- ADR-073 now distinguishes `core.models` stewardship from concrete
  `model.infer` provision, removes the never-implemented `temperature` field,
  and records rejection of malformed lone-surrogate transport strings.

Runtime provider conformance remains deferred. It requires an atomically
published provider-specific sidecar tied to activated manifest and runtime
artifact revisions, followed by operation-scoped exact-contract intersection
and policy enforcement. A resolved ADR-117 source reference cannot substitute
for that proof.

## Deferred Decisions

The following remain intentionally unimplemented and must not be inferred from
this audit:

- agent-run profiles beyond `agent.run.single_move.model_only.v1`;
- a dynamically sized sequential agent-run protocol and its lifecycle;
- provider-facing Job/Run/Move mutation authority;
- typed capability request/result descriptors, finite operation role plans,
  host-authored budgets, binding revision, runtime provider conformance, and
  per-operation connection selection;
- tool execution or any generic bound capability invocation;
- multi-agent, memory, and computer-resource agent roles beyond ADR-116's
  future-modularity boundary;
- semantic occurrence-time ordering for imported/backfilled messages;
- crash recovery, leases, retries, cancellation, or exactly-once egress;
- a product model or agent HTTP surface;
- final migration of generic causality stewardship.

These are explicit gaps, not contradictions. Each needs an implementation
boundary before active use.
