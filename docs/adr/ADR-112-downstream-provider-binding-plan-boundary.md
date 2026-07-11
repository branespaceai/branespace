# ADR-112: Downstream Provider Binding Plan Boundary

Date: 2026-07-08

## Status

Accepted

Amended by ADR-115. Composite `model.infer` is limited to bounded model-like
transformations; downstream requirements are loaded runtime declarations, not
app-caller assertions; activation requires dual-subject exact downstream
authority and mandatory delegation provenance.

Historical implementation status: this ADR was accepted as a
documentation-only boundary. No `BindingPlan` storage, resolver, provider
context extension, manifest schema, runtime loading change, provider routing
change, permission grant change, model invocation change, migration, command,
route, stream, Web Shell behavior, or agentic engine runtime registration was
accepted by this ADR. ADR-115 now governs the active contract and activation
gate.

## Context

ADR-063 accepted the inter-plugin composition membrane:

```text
plugin -> kernel-mediated contract -> shared brane space -> plugin
```

ADR-071 through ADR-080 accepted `model.infer` as a provider-agnostic,
policy-gated model inference capability with typed request/response contracts,
provider metadata facets, operation-scoped secret resolution, provider/model
scoped authority, and metadata-only durable invocation facts.

ADR-097 then accepted the broader plugin multiplicity rule:

```text
activation/enablement = availability
binding = operation-specific participation
```

It also reserved the future `BindingPlan` concept but deliberately did not
define concrete storage, APIs, schemas, or resolver behavior.

The next architectural pressure came from composite providers. This ADR
originally used an agentic engine performing planning, context handling, tool
use, verification, or orchestration as an example behind `model.infer`. ADR-115
supersedes that example: composite `model.infer` is limited to bounded
model-like transformations such as filtering, verification, routing, or an
ensemble. Planning, tools, memory, Jobs, Runs, Moves, retries, and loops require
a distinct agent-runtime capability.

That shape is valid only if the engine can call a separate downstream
`model.infer` provider under kernel-mediated policy. branespace does not
currently pass an explicit downstream provider binding into provider handlers.
The existing invocation envelope tells a handler which provider was selected
for the current invocation. It does not tell a composite provider which other
provider, model, authority scope, or binding role it may use for delegated
model inference.

Without that explicit downstream binding, an active composite `model.infer`
provider could route a delegated `model.infer` request back into itself.

## Problem Statement

The unsafe shortcut is:

```text
caller
-> model.infer route selects composite provider
-> composite provider calls model.infer without an explicit downstream binding
-> routing selects composite provider again
-> recursion, ambiguity, or hidden private fallback
```

Another unsafe shortcut is:

```text
composite provider stores "real provider" in private settings
-> calls that provider by private knowledge
-> bypasses branespace binding, routing, authority, and trace visibility
```

A third unsafe shortcut is:

```text
caller payload or metadata names the downstream provider
-> provider trusts caller-supplied routing data
```

That would let untrusted request payload influence provider selection and could
bypass the host-owned policy and authority facts accepted by prior ADRs.

The required boundary is:

```text
operation-specific BindingPlan
-> host-selected primary provider binding
-> host-selected downstream provider binding
-> fail-closed ambiguity and self-cycle checks
-> ordinary policy-gated downstream invocation
-> traceable parent/child invocation facts
```

## Options Considered

### Option A: Let Composite Providers Discover Downstream Providers

Allow a composite provider to inspect the active registry and choose another
`model.infer` provider at runtime.

This is rejected. Provider selection is a branespace policy and binding
concern, not private provider behavior. Registry discovery would also make
self-routing and load-order-sensitive decisions too easy.

### Option B: Put Downstream Provider Ids In Request Metadata

Let callers place a downstream provider id, model id, or model role inside
`model.infer.request.v1.metadata`.

This is rejected. Caller payload is untrusted input. Metadata is part of the
typed model request, not host-owned authority. Routing and policy data must not
be smuggled through the model request object.

### Option C: Forbid Composite `model.infer` Providers Forever

Disallow any provider that implements `model.infer` by delegating to another
`model.infer` provider.

This is rejected. Agentic engines, verifiers, routers, ensembles, local
privacy filters, and future model harnesses may legitimately provide a
model-like capability while using a bound downstream model provider.

### Option D: Require Explicit Downstream Provider Binding

Allow composite `model.infer` providers only when the host can supply an
operation-scoped, deterministic downstream binding and can reject missing,
ambiguous, self-recursive, or cyclic binding plans before unsafe execution.

This is the chosen option.

## Decision

Use Option D.

branespace adopts this boundary:

> A composite `model.infer` provider must not choose or discover its own
> downstream `model.infer` provider. Delegated model inference requires an
> explicit, host-resolved downstream provider binding in the operation
> `BindingPlan`, plus fail-closed cycle checks, scoped authority, and
> traceable parent/child invocation facts.

ADR-115 narrows this decision further: the provider's need for the downstream
role comes from its validated loaded runtime declaration, while the app-service
caller may select the explicit downstream provider for the operation but may
not declare or override that requirement.

This ADR applies ADR-097's BindingPlan concept to one concrete risk: active
`model.infer` providers that need another `model.infer` provider downstream.

ADR-114 later implemented a proof seam. That seam alone does not permit active
registration: every ADR-115 activation requirement must also be satisfied.

## BindingPlan Vocabulary

A future operation `BindingPlan` may bind named roles to selected participants.
For composite model inference, the first relevant conceptual roles are:

```text
model.infer.primary_provider
model.infer.downstream_provider
```

The primary provider is the provider selected to satisfy the caller's current
`model.infer` request.

The downstream provider is the separate provider the primary provider may use
when it delegates model inference as part of the same operation.

This ADR accepts the vocabulary and safety requirements only. It does not
accept a concrete schema, persistence model, resolver, profile hierarchy, route
API, manifest field, or provider handler signature.

Conceptually, each bound provider role should carry enough host-owned data for
policy and traceability:

```text
provider_id
provider_plugin_id
capability_name
risk_class
selected_model_id or explicitly unresolved model role
provider metadata facets required for authority
binding source and scope
binding digest
```

If a future resolver supports model roles or defaults, those roles must be
resolved to an exact selected provider and exact selected model before any real
provider call whose authority requires exact model scope under ADR-079.

## Boundary Rules

### 1. Downstream Binding Is Host-Owned

The downstream provider binding must be created by branespace host policy,
profiles, explicit operation selection, or another accepted resolver path.

The fact that the primary provider requires the downstream role must come from
the primary provider's validated loaded runtime contribution. An app-service
caller may explicitly select the operation's downstream provider id; it must
not supply, synthesize, or override the provider requirement declaration.

It must not come from:

- `model.infer.request.v1.metadata`;
- arbitrary caller payload fields;
- provider private settings;
- provider load order;
- active registry iteration by the provider;
- environment variables;
- hidden defaults inside the composite provider.

### 2. Missing Or Ambiguous Binding Fails Closed

If a composite provider declares or otherwise requires a downstream
`model.infer` provider and the operation has no deterministic downstream
binding, invocation must fail cleanly before delegated model execution.

If multiple downstream providers are applicable and no accepted binding
selects one, the operation is ambiguous. Ambiguity may be resolved by a future
explicit selection surface or profile policy, but it must not be resolved by
runtime load order or provider preference.

### 3. Self-Recursion Is Rejected

The selected downstream provider must not be the same active provider as the
current primary provider.

The first mandatory comparison is exact provider identity:

```text
primary.selected_provider_id != downstream.selected_provider_id
```

Future provider chains must also reject cycles across more than one hop. A
binding plan or invocation context should carry enough ancestry to detect:

```text
provider A -> provider B -> provider A
```

No recursive composite provider behavior is accepted by this ADR.

### 4. Delegation Does Not Bypass Capability Policy

A downstream model call remains an ordinary `model.infer` capability
invocation under branespace policy.

Delegation must not skip:

- active provider lookup for the bound downstream provider;
- handler readiness checks;
- scoped model authority;
- operation-scoped secret resolution;
- command or operation admission;
- trace recording;
- response validation.

ADR-115 defines the delegated authority subjects as both:

- the original actor or caller that caused the operation;
- the composite provider plugin that performs delegation.

Neither identity may disappear from policy, trace, or audit context. Before
the primary handler executes, the original caller must hold exact downstream
provider/model authority. Before the child handler executes, the delegator
must independently hold the same exact downstream authority through the
ordinary invocation path.

### 5. Provider Handlers Receive Bound Context, Not Ambient Power

A future provider handler context may expose only the binding data needed for
the current invocation.

It should not expose a general mutable service locator, active registry handle,
unbounded plugin catalog, global provider defaults, or direct access to another
provider's runtime object.

If a composite provider needs delegated inference, it should receive a
host-mediated way to request exactly the bound downstream role, or enough
immutable binding identifiers to call the normal invocation path with the
bound downstream provider.

### 6. Request Metadata Remains Non-Authoritative

`model.infer.request.v1.metadata` remains provider-agnostic request metadata.
It must not carry authoritative binding facts.

A provider may use metadata only within the semantics accepted for the model
request contract. It must not treat metadata as permission to choose a
provider, model, connection, secret, tool, route, or policy exception.

### 7. Trace And Idempotency Include Binding Identity

An active composite model invocation must record bounded, secret-free binding
identity and the mandatory intent/terminal provenance required by ADR-115:

- binding plan id or digest;
- primary provider id;
- downstream provider id when delegation occurs;
- parent invocation id;
- child invocation id;
- original-caller and delegator identity fields required by ADR-115.

Raw prompts, raw model outputs, secrets, connection values, and provider
private payloads remain excluded unless a later ADR accepts a narrower durable
payload contract.

For mutation or command paths where provider choice affects the result, a
future idempotency key or replay token should include the binding digest. The
same caller payload with a different provider binding is not the same
operation outcome.

### 8. Composite Registration Requires A Runtime Boundary

Source manifests and documentation may describe an agentic engine's future
adapter seam. That is inert contract planning.

Runtime registration as an active composite `model.infer` provider requires
the ADR-115 implementation boundary to prove:

- the host can resolve and inspect the downstream binding;
- missing and ambiguous downstream bindings fail before unsafe execution;
- self-recursive and cyclic plans are rejected;
- exact downstream scoped model authority is enforced for both original caller
  and delegator;
- delegation intent and parent/child causality are mandatory durable facts;
- no provider-specific SDK call or private provider import bypasses the
  capability path.

Until then, an agentic engine plugin may remain source-only,
documentation-only, or implement non-provider-local tests, but its composite
provider must fail runtime validation or remain disabled.

## Effect On The Agentic Engine Plugin

Historically, this ADR instructed the agentic engine implementation to avoid
active composite `model.infer` registration until the first host-bound seam
existed. ADR-114 supplied that proof seam, but ADR-115 found that the production
gate was still incomplete.

The safe near-term instruction is:

```text
Do not treat the agentic engine model.infer adapter as production-usable until
it passes every ADR-115 gate: runtime-declared requirement, composite
classification, explicit downstream selection, dual-subject exact authority,
one-hop cardinality, mandatory provenance, and full operation revocation.
```

The plugin may still define design documents, source-only contract vocabulary,
tests for its own adapter seam, or future provider descriptors that remain
inactive. It must not rely on private imports of model provider plugins or
private settings to choose a real downstream provider.

## Non-Goals

This ADR does not accept:

- `BindingPlan` persistence;
- binding resolver implementation;
- profile branes or default profile policy;
- new manifest fields;
- provider requirement declarations;
- provider handler signature changes;
- active registry API changes;
- route selection changes;
- permission grant schema changes;
- model authority schema changes;
- new model provider behavior;
- official provider SDK calls;
- agentic engine runtime loading;
- agent, run, move, planning, or tool orchestration behavior;
- model-output parsing;
- streaming, retries, cancellation, or queues;
- durable raw prompt or response storage;
- migrations, tables, projections, or indexes;
- CLI commands, HTTP routes, or Web Shell controls.

The list above records ADR-112's original scope. ADR-115 subsequently accepts a
closed runtime downstream-requirement declaration; that later acceptance does
not retroactively make caller-supplied requirement declarations authoritative.

## Historical Future Implementation Slices

The implementation order anticipated when ADR-112 was written was:

1. Define a small immutable operation binding context in app-service code, not
   in the kernel, and expose read-only diagnostics for resolved bindings.
2. Add an explicit downstream role requirement for composite providers without
   changing source activation semantics.
3. Extend provider invocation context so a handler can see only the bindings
   relevant to its operation.
4. Add fail-closed validation for missing, ambiguous, self-recursive, or cyclic
   downstream bindings.
5. Route delegated downstream calls through the ordinary capability invocation
   path with scoped model authority and operation-scoped secret resolution.
6. Add bounded trace fields that link parent and child invocations by binding
   digest without storing raw prompts, outputs, secrets, or provider payloads.
7. Only then consider active registration of the agentic engine as a composite
   `model.infer` provider.

Each slice should remain test-first and must preserve the package boundaries:
kernel contracts stay abstract, app services compose operation context, data
layer owns persistence, and provider behavior remains plugin-owned.

## Consequences

Positive consequences:

- composite model providers can be supported without ambient provider choice;
- active provider recursion is ruled out before agentic engines register;
- model-provider selection remains policy-visible and auditable;
- caller payloads cannot smuggle provider authority;
- the agentic engine plugin gets a clear stop/go boundary;
- ADR-097's BindingPlan concept is narrowed by a concrete high-risk use case.

Historical negative consequences at acceptance:

- agentic engine `model.infer` registration was intentionally delayed pending
  the later gate now governed and reported by ADR-115;
- a real binding resolver remains future work;
- ADR-115 now supplies the dual-subject delegated authority semantics;
- provider handler context must eventually grow in a carefully bounded way.

## Verification Criteria For The Future Runtime Boundary

A later implementation that claims this ADR must prove at least:

- a composite `model.infer` provider with no downstream binding fails closed;
- multiple applicable downstream providers without an explicit binding are
  reported as ambiguous and do not execute;
- binding the composite provider as its own downstream provider is rejected;
- a multi-hop provider cycle is rejected before unbounded recursion;
- downstream invocation uses the bound provider id, not registry discovery;
- downstream model authority remains provider/model scoped under ADR-079;
- caller payload metadata cannot override the downstream binding;
- mandatory intent and terminal provenance expose bounded parent/child and
  binding identity without raw payloads or secrets;
- the agentic engine plugin cannot become active as a delegating
  `model.infer` provider until these checks exist.
