# ADR-028: Capability Satisfiability, Routing, Admission, And Preflight

Date: 2026-06-22

## Status

Accepted

Amended by ADR-159 on 2026-09-06: only the function-tool Run-sealed exact leaf consumer requirement substitutes for the Engine release's static leaf declaration; exact caller identity, registered provider, policy, package, and scoped grant remain mandatory.

Amended by ADR-160 on 2026-09-06: only the three fixed OAuth setup effects use dedicated one-shot local-operator initiators; refresh retains the sole manifest-declared first-party caller and exact scoped maintenance grant.

## Context

A capability requirement passes through four different decisions:

1. can enabled plugin contracts be dependency-satisfied for activation;
2. which active provider is selected for this runtime request;
3. may the active caller request that selected provider; and
4. is a validated process-local handler present for an invocation attempt.

These decisions use related data but must not collapse into one mechanism.
Multiple plugins providing the same capability is normal. It is neither an
activation error nor permission to select by load order or execute every
provider.

## Decision

branespace keeps dependency satisfiability, runtime routing, selected-provider
permission admission, and handler-aware invocation preflight as explicit,
ordered boundaries.

### 1. Activation Dependency Satisfiability

Activation preflight evaluates enabled, activation-valid manifests without
importing plugin runtime code. A required capability is satisfiable when at
least one dependency-satisfiable candidate declares that it provides the
capability.

The check is a bounded fixed point over the finite candidate set:

- begin with enabled candidates whose source, identity, version, migration,
  and activation manifest checks pass;
- remove a candidate when any of its required capabilities has no provider in
  the remaining set; and
- repeat until the set is stable.

A provider whose own requirements are unsatisfied cannot make a downstream
consumer eligible. Multiple remaining providers satisfy the dependency
without selecting one. Self-provided requirements and mutual capability
cycles may be contract-satisfiable at this phase; that does not prove a safe
runtime import order, startup sequence, or invocation graph.

Activation preflight does not:

- choose or persist a provider;
- populate the active runtime registry;
- import entrypoints or register handlers;
- evaluate permission grants; or
- grant invocation authority.

### 2. Runtime Provider Routing

Runtime routing operates only on the validated, process-local active provider
snapshot produced under ADR-016. Provider ids are globally unique in that
snapshot. Duplicate provider ids are runtime-loading failures, not routing
ties.

An ordinary route request contains:

- a capability name; and
- an optional explicit provider id when the governing operation permits one.

The deterministic route states are:

- `none`: no active provider supplies the capability;
- `selected`: one provider is selected;
- `ambiguous`: multiple providers supply the capability and no provider was
  specified;
- `invalid_provider`: the requested provider id is not active; and
- `capability_mismatch`: the requested provider is active for another
  capability.

Without an explicit provider id, exactly one matching provider is selected and
multiple matches remain ambiguous. Routing must not use source-root order,
filesystem order, install order, activation order, runtime load order,
lexical sorting, or first-wins behavior. Ordinary routing selects at most one
provider and never silently fans out.

Explicit selection is not ambient caller authority. A dedicated capability
contract may reject caller-selected providers and require a host-authored
binding instead. Durable profiles and ordered or multi-provider binding plans
are governed by ADR-097; they do not change activation satisfiability.

### 3. Selected-Provider Permission Admission

Admission joins an explicit route decision to permission policy without
invoking the provider:

```text
active runtime snapshot
-> route decision
-> active permission grants
-> PermissionBroker decision for the selected descriptor
```

The selected-provider decision must validate that:

- the descriptor is active and supplies the requested capability;
- the caller plugin is active;
- the caller declared that it requires the capability;
- a matching active grant exists when required; and
- effective risk comes from the selected provider descriptor.

A low-risk provider is admitted without an explicit grant. Medium, high,
critical, and physical risk require a matching grant unless a narrower
capability-specific authority contract says otherwise. Caller input cannot
lower provider risk.

Admission states are:

- `admitted`: a route is selected and permission allows it;
- `denied`: a route is selected and permission denies it;
- `not_routed`: routing produced no selected provider; and
- `unavailable`: source, lifecycle, activation, caller runtime, database, or
  grant state is too uncertain to produce an authoritative answer.

Ordinary permission inspection that has not been given a selected provider
remains conservative: no provider and multiple providers both deny. It never
performs hidden routing. Selected-provider admission instead evaluates the
descriptor already chosen by the route boundary.

An unrelated runtime failure does not automatically erase a valid selected
route. Uncertainty that can affect the caller or an unresolved route must fail
closed as `unavailable`, not be fabricated as an ordinary denial.

Handler presence may be included as bounded diagnostics in the same runtime
snapshot, but it does not change the admission state.

### 4. Handler-Aware Invocation Preflight

Invocation preflight is a read-only readiness snapshot:

```text
command: kernel.capability_invocations.invoke
```

```text
command admission under ADR-023
-> capability routing
-> selected-provider permission admission
-> selected provider has a validated registered handler
```

Its states are:

- `ready`: command, route, permission, and handler checks pass;
- `handler_missing`: route and permission pass but no handler is registered;
- `command_denied`: the trusted origin or capability-specific command gate
  rejects;
- `not_routed`: no provider is selected;
- `admission_denied`: a provider is selected but permission denies; and
- `unavailable`: authoritative readiness cannot be computed.

`handler_missing` is execution unavailability, not a permission denial. It
must not change the underlying admitted result or create a grant prompt.

Command denial short-circuits before home access, runtime loading, grant reads,
routing, or handler inspection. The generic preflight rejects `agent.run`
under ADR-116. Its `local.http` subject also rejects `model.infer` under
ADR-115. Dedicated capability surfaces must use their own authority and
binding contracts.

`ready` is not a lease, grant, route default, capability handle, or promise
that invocation will succeed. The execution path must revalidate the
applicable gates immediately before the handler call. Preflight exposes only
sanitized ids, booleans, counts, states, and reasons; it never exposes a
handler callable or runtime object.

## Inspection And Side Effects

Routing, permission inspection, admission inspection, and preflight are
queries. Expected states, including denial, ambiguity, and unavailability, are
diagnostic outcomes. They do not:

- invoke providers;
- start or mount plugin runtimes;
- deliver lifecycle signals;
- create or revoke grants;
- append events;
- create jobs, runs, moves, branes, or relations; or
- initialize a missing local database.

Application services may compose runtime diagnostics and durable grant reads,
but kernel route and permission policy remain deterministic and free of app,
HTTP, CLI, plugin-module, and data-layer dependencies.

## Consequences

Provider coexistence remains open while every ordinary invocation has a
deterministic, inspectable path. Activation answers only whether contracts can
be satisfied; routing selects; permission admits; preflight checks executable
readiness. No layer can smuggle provider selection, effective risk, or a
callable handler through caller-controlled metadata.
