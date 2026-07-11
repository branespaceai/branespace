# ADR-113: Host-Mediated Delegated Model Inference Invocation Boundary

Date: 2026-07-09

## Status

Accepted

Amended by ADR-115. Delegator-only downstream authority is insufficient;
exactly one child attempt is host-enforced; all provider-context callbacks
share one revocable lifetime; and best-effort provenance cannot support active
composite use.

Historical implementation status: originally accepted as a
documentation-only boundary. ADR-114 later accepts and implements the runtime
slice:
`ProviderInvocationContext.invoke_bound_model_inference(payload)`, a sanitized
provider-visible delegated result, best-effort durable parent/child relation
recording, and metadata-only delegated relation inspection. That best-effort
relation is historical proof behavior and is insufficient under ADR-115.
Parent/child trace schema changes, model invocation event schema changes,
migrations, tables, projections, routes, streams, Web Shell behavior, provider
manifest fields, generic capability delegation, tool runtime behavior, and
active agentic engine runtime activation remain out of scope.

## Context

ADR-071 through ADR-080 accepted `model.infer` as a provider-agnostic,
policy-gated model inference capability with typed request/response contracts,
provider metadata facets, operation-scoped secret resolution, exact
provider/model scoped authority, and metadata-only durable model invocation
facts.

ADR-081 accepted plugin-local official model provider runtime adapters. The
host supplies operation-scoped provider context; provider plugins own provider
protocol translation.

ADR-108 through ADR-111 accepted source vocabulary and read-only inspection for
model-to-capability causality chains, while deliberately not accepting a tool
runtime, agent runtime, or automatic model-requested capability invocation.

ADR-112 accepted the downstream provider binding plan boundary for composite
`model.infer` providers:

```text
operation-specific binding context
-> selected primary model.infer provider
-> selected downstream model.infer provider
-> missing/ambiguous/self-recursive bindings fail closed
```

The repository now has a narrow runtime seam that can pass immutable
operation-binding data into context-aware provider handlers. A composite
provider can know that the host selected a downstream `model.infer` provider.
That is not enough. The composite provider still has no safe way to invoke the
bound downstream provider.

The next unsafe shortcut would be:

```text
provider reads context.operation_binding_context.downstream.provider_id
-> imports branespace app services directly
-> calls model.infer with ad hoc caller/provider arguments
```

or:

```text
provider calls generic model.infer without bound downstream enforcement
-> router can select the composite provider again
```

or:

```text
provider receives a general service locator
-> provider can inspect registries and invoke arbitrary capabilities
```

The missing boundary is a host-mediated delegated invocation path that gives a
context-aware composite provider exactly one power: request model inference
from the bound downstream model provider role for the current operation.

## Problem Statement

Composite `model.infer` providers are valid future participants. Examples
include agentic engines, verifiers, model routers, privacy filters, ensemble
providers, and context-shaping adapters. These providers may need to return a
model-like response while delegating the actual language model call to another
provider.

That delegation must not become private inter-plugin communication.

The dangerous shapes are:

```text
composite provider -> concrete downstream plugin import
```

```text
composite provider -> active registry discovery -> provider preference
```

```text
caller payload metadata -> downstream provider selection
```

```text
provider context -> generic capability invocation power
```

All four bypass the kernel-mediated contract model. They make provider
selection, authority, recursion control, and traces private implementation
details.

The required shape is:

```text
caller
-> host selects primary provider
-> host resolves immutable downstream binding
-> primary provider receives bound context
-> primary provider asks host to invoke the bound downstream role
-> host invokes exactly that bound downstream provider through model.infer
-> parent and child facts remain metadata-only and inspectable
```

## Options Considered

### Option A: Bound Context Method For Downstream Model Inference

Expose a context method conceptually shaped as:

```python
context.invoke_bound_model_inference(payload)
```

The method can invoke only the operation's bound
`model.infer.downstream_provider` role. It cannot accept arbitrary provider
ids, capability names, plugin ids, registry handles, handler callables, or
model-provider defaults.

This is the chosen option. It gives composite providers the one capability
needed by ADR-112 without creating a service locator or provider discovery
API.

### Option B: Give Providers Binding Identifiers And Let Them Call App Services

Let providers read immutable binding ids from `context.operation_binding_context`
and call public app-service APIs themselves.

This is rejected. Provider plugins should not wire host app services. It would
make bypasses easy, blur app/plugin boundaries, and force plugin authors to
understand internal invocation details.

### Option C: Generic Delegated Capability Invocation API

Expose a general context API such as:

```python
context.invoke_capability(role, payload)
```

This is rejected for this boundary. A generic delegated capability API may be
useful later, but it is too broad for the concrete `model.infer` recursion risk
being solved now. It would pull tool runtime, argument schemas, policy
delegation, and non-model side effects into a model-provider boundary.

### Option D: Pass Downstream Handler References To Providers

Give the primary provider a callable handle for the downstream provider.

This is rejected. Handler callables must remain confined to app-service plugin
runtime composition. They must not appear in provider-visible context objects,
DTOs, events, traces, logs, CLI output, HTTP responses, or durable rows.

## Decision

Use Option A.

branespace accepts this boundary:

> A context-aware composite `model.infer` provider may request delegated model
> inference only through a host-mediated context operation that targets the
> current operation's bound `model.infer.downstream_provider` role. The host,
> not the provider, prepares, authorizes, invokes, validates, and traces the
> downstream call.

This boundary completes the conceptual runtime half of ADR-112. It does not
activate the agentic engine as a composite provider yet; it defines what must
exist before such activation is safe.

## Conceptual API Shape

The first accepted shape is intentionally narrow:

```python
context.invoke_bound_model_inference(payload)
```

Conceptually, the host resolves this as:

```text
operation_binding_context.downstream.provider_id
operation_binding_context.downstream.provider_plugin_id
operation_binding_context.downstream.capability_name == model.infer
```

The provider does not supply:

- provider id;
- provider plugin id;
- capability name;
- risk class;
- handler reference;
- connection type;
- secret reference;
- binding override;
- route preference.

ADR-114 implements the provider-visible delegated result as a sanitized
`BoundModelInferenceInvocationResult` that exposes:

- downstream invocation state;
- downstream invocation reason;
- downstream response envelope only when the downstream invocation succeeded;
- downstream response validation error when applicable;
- child trace state;
- child trace reason;
- child trace event id and sequence when recorded.

It must not mirror the internal traced invocation wrapper in provider-visible
form, because that would expose hidden host internals such as preparation and
preflight objects.

## Delegated Authority Subject

A delegated downstream call has two identities:

```text
original_caller_plugin_id
delegator_plugin_id
```

The original caller is the plugin that caused the primary `model.infer`
operation.

The delegator is the selected primary provider plugin whose handler called the
host-mediated delegation method.

ADR-114 historically admitted the child `model.infer` operation as:

```text
caller_plugin_id = delegator_plugin_id
```

That remains the ordinary child-call subject and requires exact downstream
authority for the delegator, but it is not the complete delegated authority
gate.

Before the primary handler executes, ADR-115 additionally requires the
original caller to hold exact authority for the bound downstream provider and
selected model. Both subjects must therefore hold exact downstream authority:

```text
original_caller_plugin_id -> exact downstream authority
delegator_plugin_id -> exact downstream authority
```

Trace, model invocation, relation, and inspection contracts for delegated
calls must preserve both identities:

```text
original_caller_plugin_id
delegator_plugin_id
primary_provider_id
downstream_provider_id
parent_invocation_id
child_invocation_id
```

The original caller's primary composite-provider grant does not replace its
downstream grant. Either missing exact grant fails closed before the
corresponding provider call.

## Boundary Rules

### 1. Delegation Is Bound-Role Only

The context method may target only:

```text
model.infer.downstream_provider
```

for the current operation.

If the operation binding context has no downstream binding, delegation fails
before invoking any provider.

If the binding context is missing, malformed, primary-only, stale, or not a
`model.infer` binding context, delegation fails before invoking any provider.

### 2. Provider IDs Are Not Provider Input

The primary provider must not choose the downstream provider id at delegation
time.

The context method must not accept a provider id argument. The selected
downstream provider comes only from the host-resolved operation binding
context.

Caller payload and `model.infer.request.v1.metadata` remain non-authoritative.
They must not override, select, rank, or influence the downstream provider.

### 3. Delegation Uses The Ordinary Model Inference Path

The downstream call must use the existing `model.infer` invocation path rather
than a private provider-to-provider shortcut.

It must preserve:

- command or operation admission appropriate to trusted local delegation;
- payload validation through `model.infer.request.v1`;
- selected downstream provider handler readiness checks;
- exact provider/model scoped authority under ADR-079;
- operation-scoped secret resolution under ADR-078;
- durable model invocation started/terminal facts under ADR-080;
- response validation through `model.infer.response.v1`;
- metadata-only capability invocation trace semantics under ADR-035.

The host may prepare a child invocation internally. The provider must not
construct request envelopes, response envelopes, event payloads, authority
scopes, or trace payloads by hand.

### 4. No Ambient Registry Or Handler Access

`ProviderInvocationContext` must not expose:

- active capability registries;
- plugin source catalogs;
- plugin runtime loading results;
- provider handler references;
- handler callables;
- handler module names;
- route policies;
- permission stores;
- event stores;
- SQL connections;
- arbitrary app-service objects.

The context may expose immutable binding data and narrow host-mediated
operations accepted by ADRs. It is not a service locator.

### 5. Recursion And Cycles Fail Closed

The immediate self-recursion rule remains:

```text
primary.provider_id != downstream.provider_id
```

A delegated invocation must also carry enough ancestry to reject later cycles:

```text
A -> B -> A
```

The first implementation may reject all nested delegated calls beyond one hop
if that is the smallest safe cycle-control slice. It must not rely on Python
recursion limits, timeouts, provider exceptions, or provider cooperation to
stop cycles.

### 6. Parent And Child Invocations Are Distinct

The primary provider invocation and delegated downstream invocation are two
separate invocation attempts.

They should have distinct invocation ids:

```text
parent_invocation_id
child_invocation_id
```

The parent invocation is the caller-to-primary provider call. The child
invocation is the delegator-to-downstream provider call.

Child invocation facts must not overwrite parent facts, and parent terminal
state must not be inferred from child state. A primary provider may return a
failed response because its delegated call failed, but that is still the
primary provider's response.

### 7. Metadata-Only Trace And Model Facts Remain Mandatory

Delegated invocation must not persist:

- prompt text or input blocks;
- model output text or output blocks;
- raw provider request or response bodies;
- provider SDK objects;
- request or response headers;
- secret refs;
- secret values;
- handler callables;
- tracebacks;
- local credential paths.

Bounded parent/child metadata is acceptable only as metadata:

```text
parent_invocation_id
child_invocation_id
original_caller_plugin_id
delegator_plugin_id
primary_provider_id
downstream_provider_id
binding role
binding digest or immutable binding identity
```

The exact durable representation may be a trace payload extension, model
invocation metadata extension, source relation, or later projection. This ADR
does not implement that representation.

### 8. Delegated Results Are Provider Outputs Only By Choice

The host-mediated downstream result is not automatically the primary provider's
response.

The primary provider may:

- return the downstream model output unchanged;
- transform it into another valid `model.infer.response.v1`;
- fail with a valid provider failure if delegation failed;
- produce a verification or orchestration response that remains within the
  `model.infer.response.v1` contract.

The host still validates the primary provider's final response separately.
Downstream success does not guarantee primary success.

### 9. Trace Failure Does Not Reinvoke Providers

If delegated provider execution completed but recording child trace metadata
fails, the host must not invoke the downstream provider again to repair the
trace.

The delegated result must make trace failure visible through bounded status,
and the parent must fail closed. Mandatory intent and terminal provenance under
ADR-115 must not be downgraded to best effort. Provider side effects must not
be repeated by trace recovery.

### 10. Agentic Engine Activation Remains Blocked Until Plugin Proof

The agentic engine plugin may read immutable binding context for tests or inert
runtime adapter experiments. A plugin-side fixture proving use of the ADR-114
method is necessary but not sufficient for production activation. The provider
must remain disabled or fail runtime validation until every ADR-115 activation
gate passes across repositories.

## Non-Goals

After ADR-114, this boundary still does not accept:

- a generic `context.invoke_capability` API;
- arbitrary delegated provider ids;
- provider registry discovery;
- provider handler references in context;
- model-output tool-call parsing;
- tool-call or tool-result blocks;
- MCP semantics;
- agent runs, moves, plans, retries, or recovery;
- streaming or cancellation;
- new manifest fields;
- binding plan persistence;
- profile branes or resolver policy;
- command, HTTP, or Web Shell surfaces;
- raw prompt/output persistence;
- new SQL migrations, tables, or projections;
- parent/child trace schema extension;
- model invocation event schema extension;
- relation payload attributes or a denormalized parent/child projection;
- active registration of an agentic engine composite provider.

## Historical Runtime Shape And Remaining Implementation

ADR-114 implements the runtime steps needed for bounded delegated model
inference:

1. Add an internal delegated model inference context operation that can be
   constructed only by the app-service provider invocation path.
2. Extend `ProviderInvocationContext` with a narrow
   `invoke_bound_model_inference(payload)` method only when the selected
   provider is context-aware and the operation has a downstream binding.
3. Use the bound downstream provider id from the immutable binding context,
   never from provider input.
4. Historically invoke the existing model inference path with the delegator
   plugin id as the child caller. ADR-115 additionally requires original-caller
   exact downstream authority before primary execution.
5. Historically record a best-effort durable
   `core.model_invocation.delegated_model_inference` relation from the parent
   terminal model invocation event to each child `model.infer` capability trace
   event. ADR-115 supersedes best effort with mandatory intent and terminal
   provenance for active use.
6. Expose read-only metadata inspection through
   `inspect_model_invocation_delegated_model_inference_links(...)` and
   `inspect_delegated_model_inference_trace_parent_links(...)`.

The remaining implementation anticipated by ADR-113 was:

1. Add cycle-control ancestry beyond the first-slice fail-closed rejection of
   self-recursive or nested delegated paths if needed.
2. Only after plugin-side fixture proof passes, allow a source plugin such as
   the agentic engine to register an active composite `model.infer` provider in
   a test fixture.

Those historical fixture steps do not lift the ADR-115 production activation
gate.

## Verification Criteria

ADR-114 implements and tests these criteria:

- a provider cannot delegate without a downstream binding;
- a provider cannot pass an arbitrary downstream provider id;
- caller request metadata cannot override the downstream binding;
- the downstream call invokes the bound downstream provider and not the primary
  provider;
- a primary provider bound as its own downstream is rejected before execution;
- a multi-hop cycle is rejected before unbounded recursion, or nested
  delegation is rejected fail-closed;
- a legacy one-argument provider handler cannot use delegated invocation;
- a context-aware primary provider can invoke exactly one bound downstream role;
- the historical slice checks downstream model authority for the delegator
  plugin under ADR-079; ADR-115 additionally requires original-caller exact
  downstream authority before primary execution;
- child model invocation started/terminal facts are recorded using ADR-080
  semantics before and after downstream provider execution;
- child capability trace metadata remains secret-free and content-free under
  ADR-035;
- child trace failure does not reinvoke the downstream provider;
- downstream response validation failures do not bypass primary response
  validation;
- provider context exposes no active registry, handler callable, SQL
  connection, event store, permission store, or arbitrary app service.

The historical durable relation links endpoint facts. Original caller,
delegator, primary provider, and downstream provider identities remain visible
by reading the bounded parent model invocation event and child trace event
metadata. ADR-115 now requires a binding digest and mandatory intent/terminal
provenance for active use. Ancestry chains and denormalized projections remain
deferred.

## Consequences

Positive consequences:

- composite model providers get a narrow proof path for delegated model
  inference;
- downstream provider choice remains host-owned and auditable;
- provider plugins cannot discover or call arbitrary providers;
- recursion is controlled at the host boundary rather than by provider
  convention;
- the agentic engine plugin has a precise runtime stop/go contract.

Historical negative consequences at acceptance:

- agentic engine activation was delayed pending the later gate now governed and
  reported by ADR-115;
- downstream authority requires exact grants for both the original caller and
  delegator plugin;
- ADR-115 requires binding-digest provenance; richer ancestry chains remain
  deferred;
- a generic tool/capability runtime remains future work.
