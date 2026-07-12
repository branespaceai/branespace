# ADR-115: Composite Model Provider Safety And Agent Runtime Separation Boundary

Date: 2026-07-10

## Status

Accepted

Amends: ADR-041, ADR-079, ADR-112, ADR-113, ADR-114

Implementation status: the Core fail-closed composite-provider gate is
implemented. Core derives downstream requirements from runtime registration,
requires explicit downstream selection, enforces dual-subject downstream
authority, bounds delegation to one attempt, fails the parent when the child
does not succeed, and requires metadata-only delegation intent plus atomic
terminal provenance. Shared operation-scope revocation and
transaction-composable runtime primitives are also implemented as
prerequisites for a later `agent.run` slice.

The external agentic-engine provider remains outside this repository. Its
current implementation has adopted this contract and passed all 47
cross-repository acceptance tests against this Core implementation on
2026-07-10.

This ADR does not grant provider code Job, Run, or Move mutation authority and
does not activate a durable agent loop. Those behaviors belong to a distinct
agent-runtime capability contract, not to `model.infer`.

Extended by ADR-117: `model.infer.v1` now has an exact steward-authored source
package and provided/required compatibility-reference vocabulary. Those source
claims do not select the downstream provider or prove runtime conformance.

Extended by ADR-116: durable single-Move execution belongs to the distinct
high-risk `agent.run` capability. Its first profile is a proof slice, not a
ceiling on future multi-Move, multi-agent, memory, tool, or computer-resource
profiles. ADR-116 does not broaden composite `model.infer` or grant model
providers Job/Run/Move authority.

Extended by ADR-118: composite and terminal model providers may identify their
staged runtime bytes and exact source contract package through sidecars. This
does not change one-hop delegation, downstream binding, dual authority, or
agent-runtime separation.

## Context

ADR-073 established that `model.infer` is a primitive model transformation. It
explicitly excludes planning, tools, memory, autonomous runs, and agentic
harness behavior.

ADR-112 through ADR-114 later introduced host-bound delegated model inference
for composite model providers. That work correctly rejected provider discovery,
provider-selected routing, and direct plugin imports. The first runtime slice,
however, left four activation-critical gaps:

1. a caller could supply the primary provider's downstream requirement to an
   app service instead of the requirement coming from the provider's loaded
   runtime contract;
2. the original caller could authorize a primary provider classified as
   `local_runtime` / `local_process` while that provider delegated the caller's
   data to a cloud provider under only the delegator's grant;
3. parent/child provenance was best effort and could disappear after a real
   downstream call; and
4. ADR-112 described full agentic behavior as valid inside a `model.infer`
   provider, contradicting ADR-073.

The external agentic-engine repository then proved the one-hop API but
registered an active provider before ADR-113 and ADR-114's activation gate had
been formally lifted. Its proposed durable single-step run would add Job, Run,
and Move behavior to that same `model.infer` provider, deepening the
contradiction with ADR-073.

These are authority and product-boundary defects, not documentation polish.
The durable-run work must pause until they are corrected.

## Decision

branespace adopts the following boundary:

> A composite `model.infer` provider is a bounded model-like transformation,
> not an agent runtime. It may perform exactly one host-bound downstream model
> inference only when its requirement is declared by its loaded runtime,
> downstream selection is explicit and host-owned, both the original caller
> and delegator hold exact downstream authority, and the complete delegation
> provenance is durable. Planning, tools, Jobs, Runs, Moves, retries, and loops
> require a distinct agent-runtime capability.

## Composite Runtime Declaration

A provider that both provides and delegates `model.infer` must register a
closed runtime declaration conceptually shaped as:

```python
registration.declare_model_inference_downstream_requirement(
    provider_id="ai.example.composite",
    execution_profile="model.infer.composite.single_hop.v1",
)
```

The declaration is runtime contribution data. It is not caller input, request
metadata, a manifest routing field, or private provider configuration.

The first execution profile has fixed semantics:

```text
profile: model.infer.composite.single_hop.v1
downstream role: model.infer.downstream_provider
downstream capability: model.infer
downstream required: true
minimum calls: 1
maximum calls: 1
nested delegation: forbidden
provider-selected routing: forbidden
```

Runtime loading must fail closed when any of these are true:

- a plugin provides and requires `model.infer` but does not declare the
  downstream requirement;
- the declared provider is not a loaded `model.infer` provider owned by that
  plugin;
- the handler cannot receive operation context;
- the plugin manifest does not require `model.infer`;
- the execution profile is unknown;
- the provider authority classification is not the composite classification;
- a composite classification has no matching downstream requirement.

App-service callers may select the operation's downstream provider id. They
must not supply or override the primary provider's requirement declaration.
Existing caller-supplied declaration arguments are non-authoritative and must
fail closed when non-empty until removed from the public surface.

## Explicit Binding

The first composite profile requires both provider ids to be explicit host
inputs for the operation:

```text
primary_provider_id
downstream_provider_id
```

Registry order, a sole remaining candidate, request metadata, provider code,
settings, environment variables, and private defaults must not choose the
downstream provider.

The host creates an immutable binding context containing only bounded identity:

```text
execution_profile
binding_digest
primary provider and plugin ids
downstream provider and plugin ids
capability names
risk classes
binding roles
```

The binding digest is a canonical digest of host-owned binding identity. It
contains no prompt, output, secret, connection value, or provider payload.

## Authority

### Composite Classification

The first composite provider classification is:

```text
provider_class: composite_model
data_egress.class: delegated
```

This pair means the primary provider's own process is not the final egress
boundary. A composite provider must not claim `local_runtime` /
`local_process` merely because its orchestration code executes locally.

The ordinary primary scoped grant remains required for the original caller.
That grant identifies that the caller selected a composite provider. It does
not replace downstream authority.

### Dual-Subject Downstream Authority

Before the primary handler executes, the host must prove that the original
caller holds exact `model.infer.authority_scope.v1` authority for the bound
downstream provider and selected model.

Before the child handler executes, the ordinary downstream invocation path
must independently prove the same exact authority for the delegator plugin.

The required subjects are therefore:

```text
original caller -> exact downstream provider/model/egress/connection scope
delegator plugin -> exact downstream provider/model/egress/connection scope
```

The first profile requires the child request's selected model id to equal the
parent request's selected model id. A provider cannot change the child model
under authority established for another model. Future host-owned binding plans
may bind distinct exact model roles, but provider input may never choose them.

Either missing grant denies before the corresponding provider call. A local
primary grant can never launder cloud egress.

## Cardinality And Failure Semantics

The host, not plugin convention, enforces exactly one accepted child attempt.

- zero child attempts makes the composite parent fail;
- a second attempted child call is denied;
- catching the second-call error does not restore success;
- nested delegated invocation is denied;
- child trace failure makes the parent fail;
- provider or provenance repair never reinvokes a provider.

The profile provides process-local at-most-once admission. It does not claim
crash-resilient exactly-once execution. A process crash after external egress
can leave durable intent without a terminal relation. Recovery, leases, and
reconciliation require a later design.

## Mandatory Delegation Provenance

Before the child provider call, Core must append a metadata-only delegation
intent event containing:

```text
parent invocation id
original caller plugin id
delegator plugin id
primary provider id and plugin id
downstream provider id and plugin id
selected model id
execution profile
binding digest
payload_persisted: false
response_data_persisted: false
```

If intent recording fails, the child provider is not called.

After the child attempt and after the primary response has passed generic and
`model.infer.response.v1` validation, Core must atomically append the parent
terminal model event and create the delegated-inference relation. The relation
must identify:

- the parent terminal model invocation event;
- the exact child capability trace event; and
- the delegation intent event.

Before relation creation, Core validates exact event types, event sources,
schema versions, caller/delegator identity, selected providers, capability,
selected model, execution profile, binding digest, and non-persistence flags.

If the child trace is unavailable or terminal relation recording fails:

1. no completed parent terminal event or successful delegation relation is
   committed;
2. the parent result fails closed with a fixed sanitized reason;
3. Core records an explicit failed parent terminal fact when possible; and
4. neither primary nor downstream provider is reinvoked.

Best-effort provenance is not sufficient for an active composite provider.

## Operation Lifetime

Every host callback exposed through `ProviderInvocationContext` belongs to one
shared operation lifetime. This includes connection resolution, secret reads
through returned `RuntimeConnection` objects, bound model inference, and any
future admitted runtime control.

The lifetime is thread-affine and revoked when the handler returns or raises.
Retained contexts and retained connections cannot perform new host operations
after revocation. A raw secret value already disclosed to same-process plugin
code cannot be erased; revocation prevents future host reads, not memory
recovery from untrusted in-process code.

## Agent Runtime Separation

Durable agent behavior must not be implemented by expanding the composite
profile.

The agentic engine may keep a separately named, narrowly bounded composite
model adapter if it genuinely behaves as a model-like transformation and
satisfies every rule above. Its durable product runtime must instead provide a
distinct high-risk agent capability, expected to begin with `agent.run`.

The future `agent.run` contract must separately define:

- its request and response schemas;
- original caller and agent-provider authority;
- explicit bound model and later tool roles;
- admitted Job/Run/Move creation and transition rights;
- fixed-cardinality first-slice execution;
- runtime metadata and provenance;
- cancellation, recovery, and output ownership when those are introduced.

Core may first add transaction-composable Job/Run/Move service methods and a
shared revocable operation-scope mechanism. Those are substrate prerequisites,
not permission for a `model.infer` handler to create an agent run.

## Effect On Amended ADRs

This ADR amends ADR-041:

- generic HTTP capability invocation excludes `model.infer`; and
- this decision creates no model or agent HTTP surface.

This ADR amends ADR-079:

- `composite_model` / `delegated` is an exact provider/egress pair; and
- delegated inference requires exact downstream authority for both the
  original caller and delegating provider.

This ADR amends ADR-112:

- composite `model.infer` is limited to model-like transformations;
- planning, tools, memory, and agentic orchestration are removed from its valid
  examples;
- downstream requirements are runtime-declared, not app-caller assertions;
- activation requires dual-subject authority and mandatory provenance.

This ADR amends ADR-113:

- delegator-only downstream authority is insufficient;
- exactly one child attempt is enforced for the first profile;
- retained operation context is fully revoked, not only the bound invoker.

This ADR amends ADR-114:

- best-effort parent/child relation recording is insufficient for an active
  composite provider;
- the implementation is a historical proof seam until the mandatory gate is
  implemented;
- plugin-side fixture success alone does not lift production activation.

## Activation Gate

The production agentic-engine provider must be disabled or expected to fail
runtime validation until all of the following pass across repositories:

1. runtime-declared downstream requirement and exact profile;
2. composite authority classification;
3. explicit downstream selection;
4. original-caller exact downstream grant;
5. delegator exact downstream grant;
6. one-call cardinality and nested-delegation rejection;
7. mandatory intent, trace, and terminal relation proof;
8. retained context and connection revocation;
9. restart inspection of every durable metadata-only fact;
10. no Job/Run/Move behavior inside the `model.infer` adapter.

Cross-repository acceptance is necessary but cannot override an unaccepted
Core architecture gate.

Gate status, 2026-07-10: the current external agentic-engine implementation
passes all 47 cross-repository acceptance tests against this Core
implementation, including lifecycle activation, exact dual authority,
one-attempt delegation, operation revocation, mandatory provenance, and
fresh-process restart inspection. Older or future plugin revisions that do not
satisfy the conditions above remain fail-closed.

## Non-Goals

This ADR does not accept:

- provider Job, Run, or Move mutation;
- an `agent.run` request or response schema;
- a durable agent loop;
- tools or generic bound capability invocation;
- retries, cancellation, streaming, leases, crash recovery, or replay;
- provider-selected models or providers;
- arbitrary binding chains or multi-hop composites;
- generic provider service locators;
- raw prompt, output, tool, secret, or connection-value persistence;
- a new SQL migration or table;
- a product HTTP model or agent invocation surface.

## Consequences

Positive consequences:

- cloud egress cannot hide behind a local-primary authority grant;
- provider requirements become loaded runtime contracts;
- active composite behavior is bounded and auditable;
- delegation cannot succeed without durable causality;
- the model primitive remains small;
- durable agent work gets an explicit capability and authority boundary.

Negative consequences:

- adopting the gate required a coordinated external agentic-engine revision;
  stale revisions fail runtime validation;
- callers need two exact downstream grants, one for the original caller and one
  for the delegator;
- the first composite profile cannot route to another model id;
- durable single-step agent work is delayed until `agent.run` is designed;
- process crashes remain distinguishable from successful completion but are
  not automatically recovered.

## Verification

Core tests must prove:

- caller-supplied requirement declarations cannot activate delegation;
- stale self-providing/self-requiring plugins fail runtime validation;
- invalid composite classification fails loading;
- missing explicit downstream selection fails before primary execution;
- either missing downstream grant prevents the corresponding call;
- changed child model id fails before child execution;
- zero, second, and nested child attempts fail the parent;
- intent failure prevents child execution;
- child trace failure and relation failure cannot produce completed parent
  provenance;
- endpoint validation rejects unrelated events;
- retained contexts and connections cannot perform host operations;
- all durable facts remain metadata-only and secret-free;
- no provider is reinvoked during trace or relation failure.
