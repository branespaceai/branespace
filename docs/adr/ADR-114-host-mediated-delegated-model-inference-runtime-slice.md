# ADR-114: Host-Mediated Delegated Model Inference Runtime Slice

Date: 2026-07-09

## Status

Accepted

Amended by ADR-115. This implementation is a historical proof seam, not an
activation gate: provider requirements must be runtime-declared, original
caller and delegator need exact downstream authority, one child attempt is
host-enforced, and delegation provenance is mandatory.

Historical implementation status: implemented as the first host-mediated
delegated `model.infer` runtime slice. The implementation adds the narrow
`ProviderInvocationContext.invoke_bound_model_inference(payload)` operation, a
model-specific app-service invoker, sanitized provider-visible delegated result
data, fail-closed recursion behavior, best-effort durable parent/child relation
recording, metadata-only delegated relation inspection, focused tests, and
architecture guards. Best-effort provenance is insufficient for active use
under ADR-115. This historical slice does not add SQL migrations, tables,
projections, routes, streams, Web Shell behavior, parent/child trace schema
extensions, model invocation event schema extensions, generic delegated
capability invocation, tool runtime behavior, or active agentic engine
composite provider registration.

## Context

ADR-112 accepted the downstream provider binding plan boundary for composite
`model.infer` providers. ADR-113 then accepted the host-mediated invocation
boundary:

```text
caller
-> host selects primary model.infer provider
-> host resolves immutable downstream provider binding
-> primary provider asks host to invoke the bound downstream role
-> host invokes exactly that downstream model.infer provider
```

At the time ADR-113 was accepted, this was documentation-only. The repository
now needs the first runtime slice so a source plugin can prove the boundary in
fixtures without importing branespace app services or choosing downstream
providers privately.

## Decision

branespace accepts the first runtime implementation of ADR-113.

The provider-visible API is:

```python
context.invoke_bound_model_inference(payload)
```

The method accepts exactly one provider-supplied value: the downstream
`model.infer.request.v1` payload. It does not accept:

- provider id;
- provider plugin id;
- capability name;
- risk class;
- handler reference;
- active registry reference;
- binding override;
- route preference;
- app-service object.

Provider-visible runtime context remains generic. The
`runtime_connection_context` app service owns only a narrow optional callable
slot plus the public method. It does not import model inference services,
capability invocation services, plugin runtime loading, SQLite stores,
permission services, or trace services.

The model-specific delegated invoker is constructed only inside the
`model_inference` app service.

## Runtime Shape

For a prepared primary `model.infer` invocation with a valid
`ModelInferenceProviderBindingContext`, the host supplies a bound invoker to the
selected context-aware provider handler only when:

- the prepared operation has a downstream binding;
- the downstream provider is distinct from the primary provider;
- the request envelope is available;
- the selected primary handler accepts provider context.

In the historical ADR-114 slice, when the provider calls
`context.invoke_bound_model_inference(payload)`, the host invokes the ordinary
traced model inference path using:

```text
caller_plugin_id = primary.provider_plugin_id
provider_id = downstream.provider_id
downstream_provider_id = None
downstream_requirement_declarations = ()
```

This makes the delegator plugin the admitted child caller. Its exact downstream
authority remains required. ADR-115 additionally requires the original caller
to hold exact downstream authority before the primary handler executes and
requires the primary provider's downstream requirement to come from validated
runtime registration rather than app-caller declarations.

Nested delegation is unavailable in this first slice. Child invocations are
prepared as primary-only operations, so a downstream provider that tries to call
`context.invoke_bound_model_inference(payload)` receives the unavailable
boundary rather than a second delegated invoker.

## Provider-Visible Result Surface

The host returns a sanitized `BoundModelInferenceInvocationResult` to provider
code. The result exposes:

- downstream invocation state;
- downstream invocation reason;
- downstream response envelope only when the downstream invocation succeeded;
- provider error type and reason;
- response validation error;
- child trace state;
- child trace reason;
- child trace event id and sequence when recorded.

The result must not expose:

- internal `CapabilityProviderInvocationResult`;
- preparation or preflight objects;
- request envelopes;
- app home paths;
- plugin source roots;
- active capability registries;
- provider handler references;
- handler callables;
- SQL connections;
- event stores;
- permission stores;
- arbitrary app services.

The downstream response envelope remains provider-visible only on successful
downstream invocation because ADR-113 explicitly allows a composite provider to
return, transform, or reject the downstream model output as its own final
`model.infer.response.v1` response.

## Parent And Child Invocations

This ADR uses the following vocabulary:

```text
parent invocation = original caller -> selected primary/composite provider
child invocation = delegator provider plugin -> bound downstream provider
```

The parent and child are separate invocation attempts with separate invocation
ids, separate model invocation facts, and separate capability invocation traces.

The historical runtime slice records a best-effort durable relation between
the parent terminal model invocation event and each child capability invocation
trace event:

```text
core.model_invocation.delegated_model_inference

parent_model_invocation_event -> event:{parent terminal model invocation event id}
child_model_inference_trace_event -> event:{child model.infer capability trace event id}
```

The relation is recorded after the parent terminal model invocation event is
available. It is deduplicated by relation type and participants. In the
historical slice it is best-effort: relation recording failure must not
reinvoke parent or child providers, mutate request/response envelopes, or
repair trace state by replaying provider execution.

ADR-115 supersedes best effort for active composite use. Core must record
metadata-only delegation intent before the child call and atomically commit
validated terminal linkage after the primary response passes validation. A
provenance failure fails the parent closed and never reinvokes either provider.

The relation itself stores only event ids, roles, participant target types, and
ordinary relation metadata. It does not persist prompts, outputs, raw provider
payloads, secrets, headers, SDK objects, tracebacks, credential paths, request
envelopes, or response envelopes.

The read-side inspection APIs are:

```text
inspect_model_invocation_delegated_model_inference_links(home, model_invocation_event_id)
inspect_delegated_model_inference_trace_parent_links(home, trace_event_id)
```

These APIs read the relation and endpoint events to return bounded metadata and
diagnostics. They do not create the home directory or database, append events,
repair malformed rows, invoke providers, expose raw payloads, or add HTTP, CLI,
stream, or Web Shell surfaces.

## Boundary Rules

### 1. Downstream Provider Choice Is Host-Owned

The provider cannot select or override the downstream provider at call time.
The selected downstream provider comes only from the operation binding context
resolved before provider execution.

### 2. Delegation Uses Ordinary Model Inference

The child invocation uses the existing `model.infer` path. It preserves request
validation, handler readiness checks, scoped model authority, operation-scoped
secret resolution, durable model invocation facts, response validation, and
metadata-only trace semantics.

### 3. Missing Or Invalid Delegation Fails Closed

No downstream binding, primary-only binding, self-recursive binding, handler
incompatibility, missing delegator authority, and nested delegation all fail
without invoking an unbound provider.

### 4. Provider Context Is Not A Service Locator

`ProviderInvocationContext` remains a bounded context object. It may expose
immutable binding data and narrow host-mediated operations accepted by ADRs.
It must not expose registries, handler references, persistence handles,
permission stores, event stores, or generic app-service invocation power.

### 5. Agentic Engine Activation Remains Blocked By ADR-115

This runtime slice is sufficient for fixture-level proof of the context method.
A successful plugin fixture is necessary but not sufficient for production
activation. The agentic engine composite provider must remain disabled or fail
runtime validation until every ADR-115 gate passes, including runtime-declared
requirements, composite classification, explicit binding, dual-subject exact
authority, enforced cardinality, mandatory provenance, and complete operation
revocation.

## Non-Goals

This ADR does not accept:

- generic `context.invoke_capability(...)`;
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

## Verification

The implementation is covered by:

- runtime connection context tests for unavailable delegation, callback
  invocation, and rejection of provider id arguments;
- model inference invocation tests for successful bound delegation, missing
  downstream binding, provider override rejection, delegator authority checks,
  nested delegation failure, sanitized result surface, stale binding rejection,
  handlerless downstream rejection, legacy primary handler rejection, and
  self-recursive binding rejection;
- model inference invocation tests that record the delegated parent/child
  relation for successful, failed, and denied child traces;
- metadata-only delegated relation inspection tests for parent-to-child and
  child-to-parent queries, malformed participants, missing or invalid endpoint
  events, unsupported child trace capabilities, secret/content leakage, and
  missing database handling;
- architecture tests that keep the context API narrow and model-agnostic,
  confine delegated model invocation construction to the model app service,
  guard the sanitized delegated result surface, keep the delegated relation
  literal contract-scoped, and keep inspection out of CLI, HTTP, and Web Shell
  surfaces;
- full repository unittest and ruff verification at the implementation commit.

## Consequences

Positive consequences:

- composite model providers gained a narrow runtime delegation proof method;
- downstream provider choice remains host-owned;
- provider code cannot pass provider ids or discover providers through context;
- delegator model authority is checked through the ordinary child policy path,
  while ADR-115 adds the original-caller downstream check;
- child traces and model invocation facts are recorded through existing
  metadata-only contracts;
- best-effort parent/child delegated inference links are inspectable as
  historical proof, but active use requires ADR-115 mandatory provenance;
- the agentic engine plugin has a concrete fixture target.

Historical negative consequences at acceptance:

- ADR-115 now requires binding-digest intent and terminal provenance; ancestry
  chains and a denormalized projection remain deferred;
- nested delegation is intentionally unavailable until explicit ancestry and
  cycle controls exist;
- agentic engine activation was delayed pending the later gate now governed and
  reported by ADR-115;
- a generic tool/capability runtime remains future work.
