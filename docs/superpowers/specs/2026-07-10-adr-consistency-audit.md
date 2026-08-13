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
external production gate. A third 2026-07-11 follow-up checked ADR-117,
ADR-118, Core revision `8f45ef3`, and the finite-role prerequisites for exact
connection selection, memory independence, computer-resource independence,
budgets, and composed authority. A 2026-07-12 follow-up then checked the
accepted corpus and current runtime against the open-composition mental model,
including plural middleware participation, exact operation binding, provider
isolation, authority, irreversible effects, and production surfaces. This
report is audit evidence, not a new architecture decision.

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

At the ADR-117 audit point, exact runtime provider/package identity remained
deferred. The next required slice was an atomically published provider-specific
sidecar tied to activated manifest and runtime artifact revisions, followed by
operation-scoped exact-contract intersection and policy enforcement. A
resolved ADR-117 source reference could not substitute for that proof.

### ADR-118 runtime identity and finite-role follow-up

The preceding ADR-117 paragraph is now historical sequencing. ADR-118 is
accepted at Core revision:

```text
8f45ef3cce29c9d7ac791fb6ad331194e4eae87a
```

It implements manifest-declared runtime artifact sets, host-derived activated
artifact revisions, verified-byte Python loading, and atomically published
provider contract sidecars. The complete Core suite passed 2,257 tests at that
revision, with focused runtime, architecture, Ruff, formatting, and diff
checks.

ADR-118 deliberately calls sidecars identity claims, not semantic conformance.
The dynamic-agent feasibility note previously retained two stale statements:
that no accepted runtime sidecar existed and that the next step was a
"provider conformance sidecar." Those statements are corrected. The remaining
general-agent design questions include operation-scoped contract selection,
host-readable operational semantics, policy, authority, connections,
disclosure, and budgets. They need not become one static admission substrate
before concrete dynamic consumers exist.

The accepted ADR corpus remains coherent after the terminology corrections.
The proposed handoff initially overlapped static role-plan and dynamic-profile
decision ownership and omitted the accepted active-caller manifest gate. The
subsequent entropy-reduction review also found that the first correction still
promoted too many future questions into present contracts. The resulting
classification is:

1. ADR-078 accepts only global-default connection resolution, while ADR-079
   binds only a connection type. Exact operation selection needs an exact-id
   usability resolver, a canonical non-secret connection snapshot, named
   connection slots, and a stable non-secret snapshot. For one same-owner
   provider, exact selection is a narrowing of ADR-079's existing provider and
   connection-type authority; cross-plugin or per-connection policy would need
   new authority later. `connection_type_digest` alone is not a connection
   instance snapshot.
2. ADR-117's package shape has one response schema, while the accepted agent
   proof separates provider result from public response. The exact dynamic
   engine exchange remains deferred; proposed ADR-119 does not reserve its
   capability family or package shape.
3. ADR-117 semantic Markdown is not machine-readable effect, retry,
   disclosure, provenance, or authority policy. Concrete role families may
   need host-readable semantics in addition to package and sidecar identity,
   but their common shape must be demonstrated rather than predicted.
4. The generic `CapabilityBindingPlan` remains diagnostic availability data and
   cannot be promoted into authority. That does not imply that Core needs a
   generalized replacement before a concrete dynamic role path exists.
5. Restart inspection requires the facts actually used by an operation. The
   default future preference is to persist them with the consuming Run rather
   than create a separate static admission lifecycle without demonstrated need.
6. Runtime sidecars, activation, and artifact revisions remain identity rather
   than adversarial trust. A reusable package/release trust registry is
   deferred until a real distribution and containment model defines the user
   decision it represents.
7. Memory retrieval, disclosure, recording, consolidation, and context
   contribution are distinct authority and content-owner boundaries. Computer
   connection, configuration, instance, lease, execution, and release are
   distinct lifecycle and authority boundaries.

The consolidated non-authoritative design is preserved at tag
`docs-baseline-2026-08-13` as
`docs/superpowers/specs/2026-07-11-finite-agent-role-plan-and-independent-provider-binding-feasibility.md`.
It proposes one later normative role-plan ADR rather than separate ADRs for
every subtopic. It does not accept schemas, capability names, runtime behavior,
or production providers.

Only that design's demonstrated exact same-owner connection subset was reduced
into proposed ADR-119 and its proposed companion, preserved at tag
`docs-baseline-2026-08-13` as
`docs/superpowers/specs/2026-07-11-exact-operation-connection-binding-boundary.md`.
The generalized static-admission design remains non-authoritative history. The
dynamic engine package, role contracts, and runtime protocol remain deferred.

## 2026-07-12 Open-Composition And Runtime Follow-Up

### Architecture verdict

The open-composition mental model is aligned with ADR-063, ADR-097, ADR-098,
and ADR-101. No new ADR and no semantic amendment to ADR-097 or ADR-101 is
required.

Middleware is one possible composition mode inside an explicit profile or
operation binding; it is not an alternative to binding. A future profile may
deliberately select every eligible participant for a named contract. The phrase
`all_enabled_compatible` is useful design shorthand, but it cannot mean every
merely enabled source plugin. Its resolved participant set must be the finite,
deterministically ordered intersection of:

```text
explicit open selector
AND current lifecycle eligibility
AND runtime availability
AND exact contract compatibility
AND policy and authority
AND operation-specific resource constraints
```

The selector may remain open across future operations, so newly installed
plugins can become eligible without individual enumeration. Each resolved
operation binding is nevertheless exact, immutable, and inspectable for that
operation. This is the necessary distinction between organic composition and
ambient participation.

The corpus also already supports the remaining mental model:

- composition is per named semantic contract, not one universal mutable
  middleware river;
- immutable envelopes and structured results are preferred over shared mutable
  prompt or runtime state;
- deterministic binding means deterministic selection, order, authority,
  state transitions, and provenance, not deterministic model output;
- warnings about semantically strange combinations may be advisory app-service
  behavior, while kernel invariants remain mandatory; and
- multiple agent engines may coexist and later compose as routed choices,
  separate fan-out Runs, explicit pipelines, or ensembles. They must not
  implicitly race over one mutable Run.

### Current implementation defects

No P0 defect was found. The following are current implementation or accepted-
corpus deltas, rather than missing future product features.

#### P1: agent-run runtime-health uncertainty is not enforced

`load_plugin_runtime_providers()` includes every activated manifest in the
active-plugin registry even when that plugin's runtime contribution failed.
`prepare_agent_run_binding()` then treats registry membership plus a manifest
requirement as sufficient caller activity. It does not reject source errors,
source conflicts, lifecycle or activation uncertainty, or the original
caller's own failed import, entrypoint, or provider validation.

The same omission is present during agent authority derivation and both agent
binding revalidation points. A production-shaped reproduction established
valid authority, replaced the caller runtime with an import-time failure, and
still completed the agent run successfully. This violates ADR-116's active-
caller and revalidation rules and ADR-118's scoped runtime-failure rule.

Disposition: implementation fix under ADR-116 and ADR-118. Add one shared
runtime-health gate that rejects global source/lifecycle/activation uncertainty
and the caller's own failed contribution while preserving unrelated-provider
failure containment. Use it for agent authority derivation, initial binding,
every revalidation, and model authority mutation.

#### P1: bounded diagnostics truncate model-binding authority

Capability admission correctly limits displayed provider diagnostics to 50,
but model binding reconstructs an `ActiveCapabilityRegistry` from that bounded
display list. With 51 providers, an explicitly selected valid provider outside
the first 50 is falsely rejected as inactive. The same defect can hide a bound
downstream provider.

Disposition: implementation fix. Keep diagnostics bounded, but derive model
binding only from the complete sealed runtime registry. Add primary and
downstream regression cases above the diagnostic limit.

#### P1: scoped model authority remains optional for terminal providers

Runtime registration requires an authority declaration for composite model
providers, but accepts a terminal `model.infer` provider without one. The model
invocation path then deliberately falls back to the legacy generic high-risk
grant. This preserves old deterministic probe behavior, but it also lets a
source-loaded third-party provider omit provider/model/egress/connection scope
and still invoke its handler.

The first-party OpenAI and Ollama providers declare exact authority correctly,
so their current paths are not bypassed. The generic exception is nevertheless
too broad now that real providers exist and conflicts with ADR-079's rule that
real model calls require exact scoped authority.

Disposition: retire the legacy exception from production runtime eligibility
through a narrow in-place clarification of ADR-079 and an implementation fix.
Synthetic deterministic tests may retain an explicitly test-only path; an
ordinary discovered provider must not self-select that exception.

#### P2: staged import isolation ends before retained handler execution

The staged-artifact finder, plugin import path, and isolated module cache exist
only while the runtime entrypoint registers handlers. Plugin-origin modules are
removed afterward, but provider and lifecycle handlers execute later. A
declared helper imported lazily inside a handler can therefore fail to resolve
or resolve an unrelated environment package with the same module name.

Current OpenAI and Ollama handlers import their dependencies during module load
and are not affected by this specific failure. The behavior still violates
repeatable activated-artifact execution and needs staged and unstaged tests for
handler-time relative imports and package-name collisions.

Disposition: implementation design and fix under ADR-118. Preserve exact
artifact import identity for the complete retained-handler lifetime. Do not
paper over the defect with an ambient `sys.path` entry or a global module cache
that reintroduces cross-plugin collisions.

#### P2: lifecycle hooks can hold HTTP startup indefinitely

The lifecycle dispatcher calls synchronous handlers directly and has neither a
per-hook nor total delivery budget. FastAPI lifespan invokes that dispatcher
before yielding startup. One activated hook can therefore hold local HTTP
startup indefinitely despite ADR-019's bounded-delivery and no-startup-hostage
requirements.

Disposition: implementation design and fix under ADR-019. Choose an honestly
bounded execution model, such as cooperative cancellable async delivery or an
isolation boundary with real termination semantics. A background thread or a
timeout that leaves plugin code running is not a valid fix.

#### P2: context stewardship still conflates vocabulary with provision

ADR-117 explicitly removed inert `provides` claims from `core.models` and
`core.agent_runtime` because stewardship is not concrete capability provision.
ADR-100 and `core.context_assembly` still encode eight vocabulary names as
`capabilities.provides`, and architecture tests preserve that older pattern.

This is operationally inert: activation validation rejects the source-only
manifest because it has no runtime entrypoint, and a dependent plugin cannot
use those claims to satisfy activation. It is still inconsistent accepted-
corpus terminology after ADR-117.

Disposition: narrow in-place amendment to ADR-099 and ADR-100 plus manifest and
test cleanup. Remove the inert provision claims, retain the accepted role
vocabulary in the ADRs, and add a regression proving source-only stewardship
cannot satisfy activation dependencies. Do not invent eight premature contract
packages or allocate another ADR.

### Lower-priority clarity and guard work

1. `CapabilityBindingPlan` is a read-only singleton-role diagnostic despite its
   generic name. It cannot represent pipelines, fan-in/out, ensembles,
   sidecars, repeated roles, or ordering. Keep it out of execution authority
   and narrow its name or documented scope when next touched; do not generalize
   it before a concrete consumer exists.
2. ADR-098 says a future binding may "grant" authoritative ranking. Clarify
   that binding selects and records an authoritative participant only after
   independent policy and authority succeed; profiles do not grant permission.
3. Add an architecture guard that confines unbound
   `PermissionBroker.decide()` to read-only inspection. Mutation paths must use
   an exact routed descriptor or capability-specific scoped authority.
4. Add lifecycle-level agent tests proving that adding another provider cannot
   join or replace a prepared binding, and that removal of the selected
   provider fails closed without substitution.
5. Add first-party source guards and loader fixtures against direct sibling-
   plugin runtime imports. These are regression guards, not a claim of Python
   sandboxing.

### Explicit deferred gates, not current regressions

- ADR-118 artifact identity is not publisher trust or containment. Provider
  risk is validated against the same activated plugin release, not against a
  host-authored semantic risk floor. This is acceptable only for the current
  trusted/cooperative substrate; marketplace or adversarial-plugin claims need
  a real distribution, trust, risk-floor, and containment decision.
- The generic capability path is not sufficient for irreversible, external,
  financial, or physical effects. Current production use does not expose those
  effect families through that path. Before one does, the operation needs exact
  provider/resource authority, durable pre-effect intent, idempotency,
  ownership or leases, participant receipts, and explicit `outcome_unknown`
  semantics, or the generic path must reject it.
- Current ADR-117 packages and ADR-118 sidecars prove identity, not schema or
  semantic conformance. A production `all_enabled_compatible` selector cannot
  be implemented from sidecars alone; its first consumer must enforce the exact
  consumer/provider/package/runtime intersection and validate the selected
  contract's request and result schemas.
- The advisory compatibility-warning service should wait for a concrete open
  profile and warning consumer. It belongs in app-service composition and must
  not become hidden selection or permission authority.
- No tests should freeze an `all_enabled_compatible` schema, universal
  middleware API, or generic effect-trait vocabulary before a concrete runtime
  contract demonstrates those fields.

### Recommended correction order

1. Close agent-run and authority-command runtime-health gaps.
2. Decouple complete model-binding input from bounded diagnostics.
3. Require scoped authority for production source-loaded model providers.
4. Preserve staged import identity through retained handler execution.
5. Replace unbounded startup hooks with an honestly bounded lifecycle model.
6. Apply the context-stewardship and authority-wording cleanups, then add the
   focused architecture and lifecycle regressions.

The first three corrections are narrow and should precede ADR-119 acceptance
or implementation. The import-lifetime and lifecycle-budget corrections need
small design passes because a superficial timeout or process-global import
workaround would make the kernel less reliable.

## Deferred Decisions

The following remain intentionally unimplemented and must not be inferred from
this audit:

- agent-run profiles beyond `agent.run.single_move.model_only.v1`;
- a dynamically sized sequential agent-run protocol and its lifecycle;
- provider-facing Job/Run/Move mutation authority;
- exact packages and runtime semantics for a future dynamic agent exchange;
- selected-package source trust and host-readable operational role semantics;
- finite operation role plans, durable static admission, host-authored role
  budgets, cross-plugin connection authority, and per-connection policy;
- the exact same-owner connection-binding proof while ADR-119 remains Proposed;
- tool execution or any generic bound capability invocation;
- multi-agent, memory, and computer-resource agent roles beyond ADR-116's
  future-modularity boundary;
- semantic occurrence-time ordering for imported/backfilled messages;
- crash recovery, leases, retries, cancellation, or exactly-once egress;
- a product model or agent HTTP surface;
- final migration of generic causality stewardship.

These are explicit gaps, not contradictions. Each needs an implementation
boundary before active use.
