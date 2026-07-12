# ADR-119: Exact Operation Connection Binding And Agent Role Deferral Boundary

Date: 2026-07-11

## Status

Proposed

Normative companion: docs/superpowers/specs/2026-07-11-exact-operation-connection-binding-boundary.md

This proposal is not implementation authority. It may move to Accepted only
after its reduced normative companion and amendment metadata pass independent
architecture, security, and documentation review.

Acceptance would authorize only the deterministic exact-connection proof
described below. It would not authorize a general agent engine protocol,
static agent admission service, memory role, computer-resource role, trust
registry, production provider, or external plugin eligibility.

If accepted, this ADR would amend ADR-075, ADR-078, ADR-079, and ADR-080. It
builds on, but would not amend, ADR-076, ADR-097, ADR-116, ADR-117, and ADR-118.
Every accepted ADR-116 identity and behavior remains unchanged.

While this ADR remains Proposed, the declared companion is non-authoritative.
If accepted, it would be incorporated only for the exact schemas, algorithms,
limits, failure codes, vectors, and acceptance matrix inside this decision's
scope.

## Context

ADR-116 proved one bounded `agent.run` operation. Its one-Move shape is a
profile-specific conformance proof, not the architecture of a general agent
runtime. A general engine may decide dynamically how to decompose a goal, use
models, consult memory, allocate computer resources, coordinate agents, and
terminate. Core must not encode that algorithm or predict a Move count.

The previous draft of ADR-119 attempted to formalize the entire future static
admission boundary before a dynamic engine protocol, memory role, or
computer-resource role existed. It consequently introduced a standalone
admission lifecycle, a new trust registry, bridge and optional-dependency
grammar, approximately forty-eight named identities, and a two-store object
publication and recovery protocol.

Those mechanisms could be made internally coherent, but coherence is not
enough. They would make speculative details permanent before two independent
role families had demonstrated the abstraction. They would also duplicate
durable state that can later belong to the Run which actually consumes it.

One concrete missing behavior is already demonstrated and independent of the
future agent protocol: an operation may need to bind one exact connection
instance rather than let a provider resolve a global default. That smaller
boundary can be proved without general role admission.

## Decision

branespace will take the smaller path:

1. Add an opt-in exact connection-binding path for one deterministic direct
   `model.infer` fixture.
2. Keep ADR-078's existing provider-owned default-connection path unchanged.
3. Treat exact same-owner connection selection as a narrowing of the already
   granted ADR-079 provider/model/connection-type authority.
4. Persist the complete non-secret binding fact directly in the event ledger
   and append it atomically with the existing model-invocation start fact.
5. Defer general agent role admission, engine bridge contracts, trust
   lifecycles, cross-plugin connection authority, and dynamic execution
   contracts until their concrete consumers exist.

The admitted proof is:

```text
explicit host connection selection
-> exact active provider connection requirement
-> current same-owner connection snapshot
-> existing model authority
-> one complete non-secret binding event
-> atomic model-start event
-> operation-scoped bound connection handle
-> deterministic provider fixture
```

It adds no Job, Run, Move, role plan, admission object, or general capability
invoker.

## Identity Budget

ADR-119 adds only two independently versioned identities:

```text
provider connection requirement  provider.connection_requirement.v1
durable binding event            kernel.connection.operation_binding.recorded
```

The event payload carries `schema_version: 1`; it does not introduce a second
payload-schema identity. Provider, connection, authority, and binding
fragments are closed nested records owned by this event contract. Their
internal digest domains are implementation constants, not independently
selectable plugin contracts.

An identity becomes independently versioned only when at least one of these is
true:

- a plugin or process exchanges it independently;
- policy or authority scopes it independently;
- another durable fact references it independently;
- it must evolve independently; or
- another repository verifies it independently.

Otherwise it remains a nested record.

The following proposed identity families are removed from ADR-119:

- static agent admission selection, role-plan, budget, observation, evidence,
  binding, specification, authority, bundle, profile, and event identities;
- package-source and provider-release trust records, commands, receipts, and
  lifecycle events;
- engine bridge, engine role-requirement, and internal engine-protocol
  identities;
- standalone connection revision, connection-use authority, binding bundle,
  grant-revision, and security-route identities.

Already accepted identities from older ADRs remain unchanged. Removing them
from this proposal neither revokes nor redefines them.

## Exact Binding Contract

An exact-capable provider may declare at most one closed
`provider.connection_requirement.v1` record containing `schema_id`, `slot_id`,
and `connection_type_id`. The host binds it to the exact provider, plugin,
activated manifest, and ADR-118 runtime artifact revision. A provider without a
requirement keeps ADR-078's existing default path; a malformed or contradictory
requirement rejects that plugin's runtime contribution atomically.

The provider receives only an operation-scoped `require_connection(slot_id)`
handle. It cannot nominate or enumerate connections, inspect defaults, read a
`SecretRef`, or access a vault. Trusted host composition selects one exact
active connection owned by the provider and matching the declared type.

The host binds the selection to the current full-snapshot connection lifecycle
event and to a digest of the connection's non-secret configuration and
`SecretRef` mapping. Any later update, disable, or delete makes the binding
stale. Rotating a secret value behind the same `SecretRef` does not alter the
snapshot; every reveal resolves and revalidates the current value.

This path adds no permission scope. Exact same-owner selection is a strict
narrowing of ADR-079's existing caller/provider/model/egress/connection-type
authority. The binding records the current authority digest and grant event;
revocation and regrant cannot revive it. Cross-plugin, per-connection, and
delegated-role authority remain deferred.

`kernel.connection.operation_binding.recorded` is the complete bounded,
non-secret event-ledger fact. It identifies the operation, caller, exact
provider release, provider requirement, connection snapshot, authority
revision, and binding digest. It contains no raw setting, `SecretRef`, secret,
request, response, prompt, model content, stdout, or stderr.

The binding event and existing model-invocation start event append in one
SQLite transaction and form an exact one-to-one pair by invocation id. A commit
produces both or neither; fresh-process inspection fails closed on missing,
duplicate, malformed, contradictory, stale, or digest-mismatched facts. An
index-only migration may support bounded lookup without adding a projection or
second source of truth.

The proof is reachable only through host-gated test composition using one
deterministic, non-network, no-egress provider fixture. No production CLI,
HTTP, Web Shell, plugin-runtime, discovered-plugin, or network-provider path can
obtain the dispatcher. The host revalidates release, connection, snapshot, and
authority before commit and before every disclosure, and scope close revokes
retained handles. Lost commit acknowledgement is resolved by probing the exact
event pair in the same store.

The sole companion fixes the closed records, digest inputs, validation limits,
transaction algorithm, failure codes, inspection rules, and acceptance matrix.
It cannot widen this decision or authorize production dispatch.

## General Agent Role Boundary

ADR-119 records the permanent constraints but deliberately accepts no general
agent identities or implementation:

- the engine plugin owns stochastic reasoning, decomposition, continuation,
  termination, and multi-agent scheduling;
- Core may bind only a finite operation-local set of typed roles and authority;
- memory and computer-resource implementations remain independent plugins;
- role providers communicate through kernel contracts, never direct imports;
- exact provider, configuration, authority, budget, disclosure, lifecycle,
  and provenance must be host-mediated; and
- Core does not encode Move counts, harness algorithms, provider defaults, or
  concrete memory/compute behavior.

A later role-admission decision is justified only after:

1. an exact dynamic engine exchange has been designed;
2. at least two independent role families have real request/result and
   authority semantics;
3. their common binding fields can be demonstrated rather than predicted; and
4. there is evidence that admission must exist separately from atomic Run
   creation.

The default future preference is to persist role binding with the Run that
consumes it. A separate pre-execution admission object must prove a concrete
approval, reuse, or scheduling requirement before adding another lifecycle.

ADR-119 therefore does not reserve `agent.engine.protocol`, add an engine
bridge, add `optional_requires`, publish a new `agent.run` package, or define a
static admission command.

## Trust Boundary

ADR-118 artifact revisions provide exact runtime-release identity. ADR-119 does
not enforce ADR-117/ADR-118 contract-package compatibility and does not relabel
artifact identity as semantic conformance or source trust. It does not create a
generic trust registry without a marketplace, signature, publisher, or
containment model to consume it.

The exact path remains test-only. Production eligibility for an external
provider requires a later supply-chain and containment decision appropriate to
the actual distribution model. Installation, activation, artifact hashing, and
permission are necessary but are not silently relabeled as adversarial trust.

## Explicit Non-Goals

This proposal does not add:

- a general agent bridge, role plan, admission service, or engine protocol;
- a capability trust registry or package/release trust commands;
- memory, tools, shell, Docker, E2B, Modal, Azure, SSH, robotics, or other
  computer-resource behavior in Core;
- cross-plugin or per-connection authority;
- a content-addressed authority bundle or object-store publication protocol;
- a new connection-revision event stream;
- a security-event route projection;
- an HTTP or Web Shell mutation surface;
- production network dispatch; or
- a generic connection default, selector, or capability invoker.

## Consequences

Positive consequences:

- the proposal adds two stable identities instead of dozens;
- the first proof closes one demonstrated gap and is useful outside agents;
- one SQLite transaction preserves event-ledger truth without cross-store
  recovery;
- existing authority is narrowed rather than duplicated;
- general agent, memory, and compute contracts remain free to follow real
  semantics; and
- ADR-116 remains unchanged.

Costs:

- general agent execution remains deferred;
- the first exact path supports only same-owner connections and one model
  fixture;
- any connection metadata update conservatively invalidates an in-flight
  binding;
- no new generic source-trust guarantee is claimed; and
- stronger multi-process vault fencing remains future work.

## Implementation And Production Gate

No implementation begins until this proposal and companion are Accepted. One
Core revision must then prove the complete companion matrix, including:

- closed validation and golden vectors without changing ADR-078 defaults,
  ADR-079 authority bytes, or existing event schemas;
- host-only deterministic-fixture admission, explicit same-owner/type
  selection, and rejection of provider-supplied, default, or cross-plugin ids;
- transactional revalidation, atomic one-to-one binding/start facts, strict
  readback, current-value disclosure checks, and retained-handle revocation;
- fail-closed stale, malformed, duplicate, revoked, commit-unknown, rollback,
  and fresh-process cases;
- absence of secret, setting, request, response, or model content from new
  facts; and
- architecture proof that no production surface, provider, agent path, trust
  registry, object-store protocol, or generalized role contract was added.

Production eligibility requires a later Accepted decision grounded in an
actual supply-chain, containment, and caller-authority model.
