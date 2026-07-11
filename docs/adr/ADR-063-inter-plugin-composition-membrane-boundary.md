# ADR-063: Inter-Plugin Composition Membrane Boundary

Date: 2026-06-29

## Status

Accepted

Extended by ADR-117: plugins may publish inert, versioned source
capability-contract packages and exact provided/required compatibility
references through the kernel-mediated manifest vocabulary. These claims do
not create routing, binding, authority, invocation, or runtime conformance.

Extended by ADR-116: future agent-runtime profiles compose agent, model,
memory, tool, computer-resource, and child/peer-agent participants only through
versioned kernel-mediated contracts and finite typed operation-bound roles.
The finite role set bounds one operation's authority surface; it does not fix
the number or algorithmic order of Moves. Agentic-engine plugins own dynamic
continuation and termination within host policy and budget.
Concrete strategies and providers remain plugins. Engine-local protocols,
abstract classes, registries, and input seams are implementation ports, not
kernel contracts, authority, or binding. No direct plugin import, hidden
provider selection, provider-specific request/configuration field, unbounded
registry, generic capability invoker, or service locator may cross the
composition membrane.

Extended by ADR-118: an exact provider may publish a host-enriched runtime
contract sidecar through the registration membrane. The sidecar contains only
versioned contract/runtime identities; it is not direct plugin communication,
authority, routing, or semantic proof.

## Context

ADR-062 defined the Milestone 1 core plugin dogfood entry boundary. It paused
before `core.chat`, `core.artifacts`, `core.scene`, and model provider plugins
because those plugins are not independent product silos. The user raised the
central architectural requirement: many plugins will complement, substitute,
and extend each other. An agentic engine plugin may contain chat behavior,
planning, model use, tool use, artifact creation, and memory-like retrieval.
Other plugins may contribute alternate providers, projections, runtimes,
artifact handlers, model roles, or shell surfaces.

This requirement is not secondary. It is the core reason branespace cannot be a
chat app with plugins attached, a gateway with tools attached, or a set of
isolated feature packages. If plugins interact through direct imports, private
service calls, hidden globals, or product-specific override hooks, the kernel
will lose its shape. If plugins are prevented from complementing each other,
the product cannot become the operating space described by the project thesis.

The current substrate already points in the right direction:

- the blueprint defines an Interaction Membrane of events, branes, relations,
  capabilities, projections, policies, and streams;
- source plugin discovery is inert and reads `plugin.json` as data;
- activation and runtime loading are separate from source discovery;
- the active capability registry allows multiple providers for one capability
  and treats single-provider lookup as ambiguous when more than one provider
  exists;
- capability route policy separates provider coexistence from provider
  selection;
- permission grants are durable local-node policy state, not manifest state;
- plugin runtime entrypoints are loaded only through the accepted app-service
  runtime path.

External precedents reinforce the same shape:

- OSGi uses a service registry so components discover services by contract
  rather than importing concrete bundles:
  <https://docs.osgi.org/specification/osgi.core/8.0.0/framework.service.html>
- Kubernetes custom resources and controllers separate declarative resources
  from independent reconcilers:
  <https://kubernetes.io/docs/concepts/extend-kubernetes/api-extension/custom-resources/>
- VS Code contribution points are manifest-declared extension contracts:
  <https://code.visualstudio.com/api/references/contribution-points>
- object-capability systems treat authority as explicit references rather than
  ambient access:
  <https://capnproto.org/rpc.html>

These precedents are useful but not sufficient. branespace needs a stricter
local-first semantic rule: plugins compose through shared durable facts and
policy-gated effects, not through feature ownership.

The rule must not close the system to unknown future ideas. branespace should
invite contributors to create capabilities, brane types, projections, streams,
and other contract families that the core team cannot predict. The membrane
therefore needs a controlled extension path for ad-hoc contracts: new contracts
may enter the system as data with ownership, namespace, risk, provenance, and
policy boundaries, but they must not bypass the same inert discovery,
activation, runtime, and permission rules that govern core contracts.

## Problem Statement

The dangerous model is:

```text
chat plugin owns chat
agent plugin calls chat plugin
model plugin serves chat plugin
artifact plugin attaches to chat plugin
shell plugin overrides chat plugin UI
```

This creates hidden dependency direction, privileged feature owners, and
eventual pressure for plugin-to-plugin imports.

The required model is:

```text
plugin -> kernel-mediated contract -> shared brane space -> plugin
```

In this model, "chat" is not a concrete app owned by one plugin. It is an
emergent composition of conversation branes, message/event contracts,
capabilities, projections, model providers, agentic engines, artifact
relations, policies, and shell surfaces.

An agentic engine plugin may participate in conversations without being a child
of `core.chat`. A model plugin may provide inference without knowing which
agent or conversation plugin uses it. An artifact plugin may provide artifact
contracts and projections without being attached to chat. A shell plugin may
render conversation or agentic state without owning the truth.

## Options Considered

### Option A: Feature Plugin Ownership

Assign one plugin as the owner of each user-facing feature. For example,
`core.chat` owns chat; agent plugins extend or call it.

This is rejected. It is simple at first, but it turns feature names into
architectural bottlenecks. It makes agentic engines subordinate to chat even
when agentic work has its own conversation, planning, tool, run, artifact, and
memory semantics. It also encourages direct dependencies and override hooks.

### Option B: Service Registry Only

Treat plugins mostly as service providers. Plugins register service interfaces;
callers discover a provider and invoke it.

This is rejected as the whole answer. Service registries are valuable for
capabilities, but branespace is not only a call graph. Its durable truth is the
event and brane space. A service-only model underweights provenance, relations,
projection, replay, local inspection, and semantic object composition.

### Option C: Event Bus Only

Let plugins publish and subscribe to events, with no direct capability routing
or provider selection.

This is rejected. Event-driven composition is excellent for durable facts and
monotonic reactions, but it is insufficient for policy-gated effects such as
model inference, browser control, filesystem access, tool execution, and
physical-world actuation. Capabilities remain necessary.

### Option D: Inter-Plugin Composition Membrane

Define a small kernel-mediated composition membrane. Plugins may complement,
substitute, extend, and supersede each other only through stable contracts:
events, branes, relations, capabilities, projections, policies, and streams.
Direct plugin imports and private calls remain forbidden.

This is the chosen option.

## Decision

Use Option D.

branespace adopts the Inter-Plugin Composition Membrane as a Milestone 1
architectural boundary.

The boundary has five rules:

1. **Plugins do not own features.** Plugins own contract declarations,
   capability providers, runtime handlers, projections, and durable facts.
   User-facing features emerge from composition over branes.
2. **Plugins do not call plugins.** A plugin may request a capability, append
   an event, create or relate branes, publish a projection, or consume a stream
   through kernel-mediated contracts. It must not import or call another
   plugin's private runtime module.
3. **Composition is additive by default.** Plugins should add events, branes,
   relations, observations, projections, streams, or artifact versions. Hidden
   mutation of another plugin's truth is forbidden.
4. **Substitution happens at contract boundaries.** Multiple plugins may
   provide the same capability or projection contract. Selection is performed
   by explicit routing, policy, or scoped defaults, not by hard-coded caller
   knowledge.
5. **Override means scoped supersession, not monkey-patching.** A plugin may
   supersede another contribution only through a future explicit policy-backed
   contract with scope, subject, provenance, and auditability. No plugin may
   replace another plugin's implementation by import, mutation, or load order.

## Composition Modes

The membrane admits these composition modes:

1. **Contract Declaration**
   A source manifest declares inert contracts: brane types, relation types,
   event types, projections, streams, settings schemas, and capability
   requirements/providers. Source declarations are data only.

2. **Extension Contract Declaration**
   A plugin may declare a new contract family that branespace did not predict
   in core ADRs. These ad-hoc contracts are allowed only as controlled extension
   data: namespaced, owned, inspectable, policy-aware when effects are involved,
   and inert until accepted lifecycle/runtime paths make them operational. They
   must not become an escape hatch for direct plugin calls, ambient authority,
   private shared state, or source-discovery behavior.

3. **Capability Provision**
   A runtime plugin registers providers for named capabilities. Multiple
   providers for the same capability are valid. Ambiguity is not resolved by
   the caller unless an accepted routing policy allows a provider, role, or
   context to be selected.

4. **Capability Consumption**
   A plugin requests a capability by contract. The caller must not import a
   concrete provider or downgrade the effective risk class. Policy derives risk
   from provider contracts and durable grants.

5. **Durable Fact Contribution**
   A plugin appends events and creates or relates branes through kernel
   services. Facts carry provenance so later projections can distinguish who
   contributed what.

6. **Projection Contribution**
   A plugin may publish a projection over canonical truth. Projections are
   replaceable views, not truth. Multiple projections over the same branes are
   valid.

7. **Stream Contribution**
   A plugin may publish or consume transient streams for tokens, audio, video,
   telemetry, or similar high-frequency data when that subsystem exists.
   Streams must not become hidden durable truth.

8. **Scoped Selection**
   A future policy may bind a provider or projection to a scope such as user,
   workspace, brane, role, or task. Selection must be visible and auditable.

9. **Scoped Supersession**
   A future policy may mark one contribution as superseding another for a
   defined scope. Supersession must not delete the original fact or contract.

## Agentic Engine Implication

An agentic engine plugin is a first-class plugin, not an extension of a chat
plugin.

It may:

- provide capabilities such as `agent.run`, `conversation.respond`, or a future
  more specific agentic conversation capability;
- require capabilities such as `model.infer`, `artifact.create`,
  `memory.retrieve`, or tool/device capabilities when those contracts exist;
- create agent run branes, move branes, model call branes, artifact branes, and
  relations to conversation branes;
- publish projections that render agentic state as conversation-like,
  task-like, timeline-like, or spatial state;
- participate in shell surfaces through projection contracts.

Its loop or harness may choose a dynamic number and order of admitted actions
from runtime observations. That strategy remains plugin behavior. The host may
enforce finite budgets, sequential or concurrent lifecycle rules, cancellation,
and exact role authority without prescribing the engine's decomposition or
successful Move count.

It must not:

- import `core.chat`;
- call a private chat service;
- assume that `core.chat` owns conversation truth;
- write another plugin's private tables;
- bypass capability routing or permission policy;
- hide model/provider selection in its own private settings if the selection is
  a branespace policy concern.

This keeps the future powerful agentic engine aligned with branespace instead
of forcing branespace to become a wrapper around that engine.

Current agentic engine research and prototyping is happening outside this
kernel repository at:

```text
/Users/ivansivak/dev/scratch_pads/multi_agentic_engine
```

That path is reference context only. The branespace kernel must not import,
vendor, assume filesystem availability of, or structurally depend on that
prototype without a separate ADR that defines the plugin boundary, contract
surface, lifecycle, and authority model.

The default branespace agentic engine must follow the same rule internally. It
may ship as an excellent default, but its memory architecture, planning
strategies, tool-use policy, model-role bindings, retrieval mechanisms, and
projection surfaces should be replaceable or complementable through contracts
wherever those components become meaningful independent extension points. A
default engine may provide default memory and planning behavior; it must not
make those components private monopolies that future memory, retrieval, or
agent-runtime plugins can only replace by forking the engine.

## Contract Ownership

Contract names need owners, but ownership is not monopoly over behavior.

An owner plugin may define the initial schema and compatibility rules for a
contract family. Other plugins may provide capabilities, projections, or facts
that use that contract if they satisfy the contract and policy. For example,
a future `core.chat` may own conversation contract declarations, while an
agentic engine may provide a conversation response capability and create
conversation-related events.

Contract ownership means:

- schema stewardship;
- compatibility documentation;
- deprecation responsibility;
- test fixtures and examples;
- clear provenance.

When a contract becomes shared infrastructure, ownership should behave more
like stewardship than control. The owner maintains compatibility and clarity;
the kernel and policy preserve fair composition.

Contract ownership does not mean:

- exclusive runtime control;
- exclusive UI control;
- exclusive provider status;
- permission to import dependents;
- permission to reject other valid providers by default.

## Failure Modes To Guard Against

Future ADRs and tests should explicitly guard against:

- direct imports from one plugin runtime into another;
- branespace source imports from top-level `plugins/`;
- hidden provider selection by caller code;
- treating multiple providers as activation errors;
- private plugin tables becoming the only source of shared truth;
- feature names becoming singletons such as "the chat engine";
- broad "override" flags without scope, subject, provenance, and audit;
- ad-hoc contracts that bypass namespace, ownership, policy, or lifecycle
  rules;
- default agentic engine internals becoming private monopolies over memory,
  retrieval, planning, or model role selection;
- projection output being treated as canonical truth;
- non-monotonic reactions without policy and audit;
- plugin reaction loops without causality, budget, or replay guards;
- contract declarations activating behavior from source discovery.

## Non-Goals

ADR-063 does not add:

- new kernel primitives;
- runtime behavior;
- source manifest schema changes;
- provider routing expansion;
- scoped default storage;
- supersession records;
- event subscriptions;
- reaction workers;
- chat behavior;
- agent runtime behavior;
- model providers;
- artifact persistence;
- memory;
- Web Shell UX;
- HTTP routes;
- migrations;
- dependencies.

## Consequences

ADR-062 implementation planning is paused until this composition boundary is
reviewed. The next implementation slice should not merely add `core.settings`
declarations; it should first ensure those declarations do not encode feature
ownership or future direct dependencies.

The project gains a simple rule for Milestone 1:

```text
features emerge from brane-space composition; plugins meet only at contracts.
```

This rule is deliberately stricter than a conventional plugin system. It
protects the future agentic engine, model providers, chat contracts, artifact
plugins, shell surfaces, and physical-world connectors from becoming a tangled
set of feature-specific integrations.
