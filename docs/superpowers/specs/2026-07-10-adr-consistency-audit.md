# ADR Consistency Audit

Date: 2026-07-10

## Status

Completed full-corpus semantic cross-check of ADR-001 through ADR-114. ADR-115
is the accepted reconciliation decision for the critical composite-provider
findings. This report is audit evidence, not a new architecture decision.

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

## Deferred Decisions

The following remain intentionally unimplemented and must not be inferred from
this audit:

- agent-run profiles beyond `agent.run.single_move.model_only.v1`;
- provider-facing Job/Run/Move mutation authority;
- tools or generic bound capability invocation;
- multi-agent, memory, and computer-resource agent roles beyond ADR-116's
  future-modularity boundary;
- semantic occurrence-time ordering for imported/backfilled messages;
- crash recovery, leases, retries, cancellation, or exactly-once egress;
- a product model or agent HTTP surface;
- final migration of generic causality stewardship.

These are explicit gaps, not contradictions. Each needs an implementation
boundary before active use.
