# ADR-115: Composite Model Provider Safety And Agent Runtime Separation Boundary

Date: 2026-07-10

## Status

Accepted

Accepted on 2026-07-10.

Clarified 2026-11-05 with ADR-175 under the approved operation-owned storage
plan: delegation intent and parent settlement each own one admitted writer.
Canonical validation shares that writer; acknowledged commit and confirmed
cleanup release its receipt without a normal post-commit read. Uncertain commit
or cleanup never permits a replacement terminal. A failed settlement may record
the existing failure variant only after rollback is confirmed by its live owner.

Builds on ADR-071 and ADR-097. ADR-116 governs durable agent execution,
ADR-117 governs capability contract packages, and ADR-118 governs activated
runtime artifact identity and provider contract sidecars.

## Context

`model.infer` is a provider-agnostic model transformation. Some model-like
providers legitimately need one other model provider: for example, a bounded
filter, verifier, router, or ensemble adapter may transform one request by
delegating one inference to a selected leaf model.

Delegation is unsafe when the composite provider discovers providers, reads a
private default, accepts routing metadata from the caller, or calls another
plugin directly. Those shapes make provider selection and authority private,
can route a provider back into itself, and can hide external egress behind a
local primary provider.

The safe shape is:

```text
host-resolved operation binding
-> selected composite model provider
-> narrow host-mediated delegation operation
-> selected downstream model provider
-> distinct, durable parent/child facts
```

This shape is still model inference. Planning, decomposition, tools, memory,
Jobs, Runs, Moves, retries, and dynamic loops are agent-runtime behavior and
must not be added to `model.infer`.

## Decision

A composite `model.infer` provider may perform exactly one host-mediated
downstream `model.infer` attempt under the execution profile:

```text
model.infer.composite.single_hop.v1
```

The profile is a bounded model-like transformation, not an agent harness. Its
downstream requirement is declared by the loaded provider runtime; its exact
primary and downstream providers are selected by the host for the operation;
both relevant subjects hold exact downstream authority; nested delegation is
forbidden; and delegation cannot complete without metadata-only durable
provenance.

## Runtime Declaration

A provider using this profile registers one closed downstream requirement:

```python
registration.declare_model_inference_downstream_requirement(
    provider_id="ai.example.composite",
    execution_profile="model.infer.composite.single_hop.v1",
)
```

Core derives the declaring plugin identity and the fixed requirement fields:

```text
role: model.infer.downstream_provider
capability: model.infer
required: true
minimum accepted child attempts: 1
maximum accepted child attempts: 1
nested delegation: forbidden
provider-selected routing: forbidden
```

The declaring plugin must provide and require `model.infer`. The provider must
be registered exactly once as a context-aware `model.infer` handler and use
the exact authority classification:

```text
provider_class: composite_model
data_egress.class: delegated
```

Missing, duplicate, stale, unsupported, caller-supplied, or classification-
mismatched declarations fail runtime loading. A caller may select the
operation's downstream provider, but it cannot create, suppress, or override
the provider's requirement.

## Explicit Operation Binding

The host resolves an immutable operation-specific binding plan with explicit:

```text
primary_provider_id
downstream_provider_id
selected_model_id
execution_profile
provider and plugin identities
capability names and risk classes
binding roles
binding_digest
```

The binding digest commits to canonical host-owned binding identity. It
contains no prompt, output, secret, connection value, or provider payload.

The downstream provider cannot be selected by registry order, sole-candidate
fallback, request metadata, settings, environment variables, provider code,
or a private default. Missing or ambiguous selection fails before provider
execution. The primary and downstream provider identities must differ.

Because this profile permits only one hop, Core rejects nested delegation
rather than relying on provider cooperation, recursion limits, or timeouts.
Any later profile that permits longer chains must carry ancestry and reject
every cycle before execution.

This decision accepts a contract-specific operation binding. It does not add a
generic binding resolver, profile persistence, provider precedence, or global
default policy.

## Host-Mediated Delegation

The selected context-aware provider receives the narrow operation:

```python
context.invoke_bound_model_inference(payload)
```

The provider supplies only a typed `model.infer` request payload. It cannot
supply a provider id, plugin id, capability name, handler, registry, binding
override, connection, secret, authority scope, or route preference.

Core invokes exactly the bound downstream provider through the ordinary model
inference path. Request validation, handler readiness, exact model authority,
operation-scoped secret access, model invocation facts, capability tracing,
and response validation remain in force. Parent and child invocations have
distinct host-generated invocation identities.

The provider-visible delegated result is sanitized. It may expose bounded
state, reason, successful validated response data, response-validation state,
and child-trace identity. It must not expose internal preparation objects,
service composition, registries, handlers, stores, paths, credentials, or
tracebacks. The composite provider chooses whether to return, transform, or
reject a successful child response; Core independently validates its final
`model.infer` response.

## Authority

Delegated inference has two authority subjects:

```text
original caller -> exact bound downstream provider/model authority
delegator plugin -> exact bound downstream provider/model authority
```

The original caller's grant for the primary composite provider does not imply
downstream consent. Core verifies the original caller's exact downstream
`model.infer.authority_scope.v1` grant before invoking the primary handler.
The ordinary child path independently verifies the delegator plugin's exact
grant before invoking the downstream handler.

For this profile, the child selected model must equal the parent selected
model. Provider input cannot substitute another model. Either missing grant or
any binding drift fails closed before the corresponding provider call. A
locally executing composite provider can never launder cloud egress.

## Cardinality And Lifetime

Core, not plugin convention, enforces one accepted child attempt:

- zero attempts fail the parent;
- a second attempt poisons the operation even if provider code catches the
  denial;
- malformed or model-overriding child input consumes the attempt and fails;
- nested delegation fails; and
- a child that does not succeed cannot yield parent success.

Every host callback and returned runtime connection exposed through the
provider context shares one thread-affine operation lifetime. Handler return
or raise revokes that lifetime. A retained context or connection cannot
perform later host work. Revocation prevents future host access; it cannot
erase secret bytes already disclosed to same-process plugin code.

The one-attempt rule is process-local admission, not crash-resilient
exactly-once execution. Core never reinvokes either provider to repair a trace
or provenance failure.

## Durable Provenance

Before the child side effect, Core records the metadata-only event:

```text
kernel.model.inference.delegation.intent_recorded
```

It identifies the parent invocation, original caller, delegator, primary and
downstream providers, selected model, execution profile, binding digest, and
false payload/response-persistence flags. Intent failure prevents the child
call.

After the child attempt and validation of the primary response, Core
atomically commits the parent terminal model event and the relation:

```text
core.model_invocation.delegated_model_inference
```

The relation links the exact parent terminal model event, child capability
trace event, and delegation-intent event. Core validates their types, sources,
schemas, identities, ordering, model, profile, binding digest, and
non-persistence flags before commit.

Missing child trace, malformed endpoints, duplicate or contradictory facts,
or terminal relation failure prevents parent success. Core records a fixed,
sanitized failed parent terminal fact when possible and does not replay
provider execution. Prompts, outputs, raw provider bodies, headers, secrets,
connection values, SDK objects, tracebacks, and credential paths are never
part of these durable facts.

## Agent Runtime Separation

`model.infer.composite.single_hop.v1` must remain model-like. It grants no Job,
Run, or Move mutation and cannot be widened into planning, tool use, memory,
retry, continuation, or an agent loop.

An agentic-engine plugin may expose both:

- a composite `model.infer` provider that obeys this ADR; and
- a distinct high-risk `agent.run` provider governed by ADR-116.

The two providers have different contracts, authority, contexts, durable
facts, and lifecycle ownership. Sharing plugin packaging or internal code does
not merge those boundaries.

## Alternatives Rejected

- **Provider discovery:** rejected because selection becomes private and
  load-order dependent.
- **Caller or request-metadata routing:** rejected because untrusted payload
  becomes authority.
- **Direct app-service or downstream-plugin access:** rejected because it
  bypasses the kernel-mediated contract membrane.
- **Generic delegated capability invocation:** rejected because this decision
  needs one model-specific operation, not ambient tool or service-locator
  power.
- **Putting an agent harness behind `model.infer`:** rejected because it
  collapses model transformation and durable agent execution.

## Non-Goals

This ADR does not add multi-hop provider chains, generic capability
delegation, provider discovery, binding persistence, default profiles, tools,
streaming, retries, cancellation, crash recovery, raw-content persistence,
new storage tables, or model/agent HTTP or UI surfaces.

## Consequences

Composite model providers remain possible without ambient provider choice or
hidden egress. Their authority and causality are explicit and inspectable, and
self-recursion is structurally unavailable in the accepted profile. The cost
is a deliberately narrow one-hop contract: more general orchestration belongs
to independently authorized agent-runtime and role contracts rather than an
ever-expanding model primitive.
