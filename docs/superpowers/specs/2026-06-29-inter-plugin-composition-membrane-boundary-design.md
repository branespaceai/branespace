# Inter-Plugin Composition Membrane Boundary Design

Date: 2026-06-29

## Status

Drafted for review. ADR-063 is accepted as the proposed boundary for this
checkpoint.

## Target ADR

ADR-063: Inter-Plugin Composition Membrane Boundary

## Goal

Define the architectural rule that lets plugins complement, substitute, extend,
and eventually supersede each other without direct coupling.

The design answers one critical question:

```text
How can branespace support deeply intertwined plugins, including a powerful
agentic engine with chat-like behavior, without turning plugins into feature
silos or direct dependencies?
```

The answer is the Inter-Plugin Composition Membrane:

```text
plugin -> kernel-mediated contract -> shared brane space -> plugin
```

## Current State

The codebase already has several pieces of this architecture:

- source plugin discovery reads `plugin.json` as data;
- top-level `plugins/` is not a Python package;
- source manifests can declare brane types, relation types, event types,
  projections, streams, settings schemas, and capabilities;
- activation preflight checks dependency satisfiability without loading runtime
  code;
- runtime loading is confined to app-service plugin runtime paths;
- `ActiveCapabilityRegistry` allows multiple providers for one capability;
- single-provider lookup raises ambiguity when multiple providers exist;
- capability route policy can represent `none`, `selected`, `ambiguous`,
  `invalid_provider`, and `capability_mismatch`;
- permission policy derives authority from durable grants, not manifests.

The current gap is semantic. The project needs an explicit rule for how core
plugins, agentic engines, model providers, artifact plugins, and shell surfaces
compose without direct imports or feature ownership.

## External Precedents

The design borrows patterns but does not copy any one system:

- OSGi service registry: contract-based service discovery rather than hard
  bundle references.
- Kubernetes custom resources and controllers: declarative shared resource
  state with independent reconcilers.
- VS Code contribution points: manifest-declared extension points as data.
- Object-capability systems: authority flows through explicit references and
  policy, not ambient access.

These systems validate the direction, but branespace adds a specific semantic
constraint: durable branes and events are the shared truth, while capabilities
are controlled effects.

The design must also reserve controlled room for unknown future ideas. External
contributors will invent contract families that the core team cannot predict.
Those contracts should be possible, but only as namespaced, owned, inspectable,
policy-aware extension data that follows the same inert discovery, activation,
runtime, and permission boundaries as core contracts.

## Design Principles

### 1. No Plugin Owns A Product Feature

`core.chat` must not mean "the chat app." It should mean a small set of
conversation-related contracts, projections, or providers when those are
separately designed.

Likewise, an agentic engine plugin can contain chat-like behavior without being
subordinate to a chat plugin. A model provider plugin can serve many callers.
An artifact plugin can provide artifact contracts to chat, agents, shell
surfaces, and generated apps.

### 2. Plugins Meet At Contracts

A plugin may depend on a capability, brane type, relation type, event type,
projection, stream, or settings schema contract. It must not depend on another
plugin's private implementation.

Contracts should be:

- named;
- owned;
- namespaced;
- versionable when schema evolution begins;
- inspectable;
- policy-gated when they produce effects;
- testable without runtime side effects.

Ad-hoc contracts are not second-class, but they are not ungoverned. A plugin may
introduce a new contract family only through the membrane. Unknown contracts
must not become a way to smuggle direct calls, private shared state, or ambient
authority into the system.

### 3. Branes And Events Are Shared Truth

Shared state should become durable facts: events, branes, relations, object
references, jobs, runs, moves, and later artifact versions. Projections are
views over that truth.

Plugins may contribute facts to the same brane graph. They must not hide shared
truth in private state that other plugins can only access by direct call.

### 4. Capabilities Are Controlled Effects

When a plugin needs something done, it requests a capability. The caller asks
for a contract; policy and routing select a provider. The caller must not know
or import the concrete provider unless an explicit routing request is accepted
by policy.

Multiple providers are normal. Ambiguity is a routing state, not an activation
failure.

### 5. Override Is Scoped Supersession

The word "override" is dangerous. It can imply monkey-patching, load-order
priority, or private replacement.

In branespace, override should mean one of:

- provider selection for a capability within a scope;
- projection precedence within a scope;
- future explicit supersession of a fact, provider, or projection, with scope,
  subject, provenance, and auditability.

The original contribution remains inspectable unless a separate deletion or
retention policy says otherwise.

### 6. Composition Is Monotonic By Default

Plugins should add new facts rather than silently rewriting existing truth.
Non-monotonic actions need stronger policy:

- deletion;
- revocation;
- external messaging;
- financial actions;
- physical-world actuation;
- contradiction resolution;
- provider supersession.

### 7. Agentic Engines Are First-Class Providers And Participants

A powerful agentic engine should be able to:

- provide `agent.run` or conversation response capabilities;
- require model, artifact, memory, tool, browser, device, or shell capabilities;
- create agent runs and relate them to conversation branes;
- emit model call, tool call, artifact, and planning events;
- project agentic state as chat, task, timeline, workspace, or spatial state.

It should not need to import `core.chat`, own all chat state, or become a
special kernel subsystem.

The current external agentic engine research prototype lives at:

```text
/Users/ivansivak/dev/scratch_pads/multi_agentic_engine
```

That prototype may inform future plugin boundary design, but it is not part of
the branespace source tree and is not a dependency. No implementation should
import, vendor, probe, or assume that path without a separate ADR.

The default branespace agentic engine must also be decomposable. It may ship
with excellent default memory, planning, retrieval, model-role, and tool-use
components, but those components should themselves become plugin-addressable
contracts when they are meaningful independent extension points. A future
memory architecture should be able to complement or replace the default memory
component through contracts and policy, not by forking the whole agentic
engine.

## Composition Taxonomy

### Additive Contribution

A plugin appends facts or declares contracts that complement existing plugins.

Examples:

- an artifact plugin creates an artifact brane related to a conversation brane;
- an agent plugin appends a planning event related to a run brane;
- a shell plugin publishes a projection over conversation and artifact branes.

### Substitutable Provision

Multiple plugins provide the same capability contract.

Examples:

- `core.models.openai` and `core.models.ollama` both provide `model.infer`;
- a simple chat responder and an agentic engine both provide a future
  conversation response capability;
- two renderers provide projections for the same artifact brane type.

### Ad-Hoc Contract Introduction

A plugin declares a new contract family that branespace did not predict.

Examples:

- a research plugin introduces a new reasoning-trace brane type;
- a robotics plugin introduces a sensor-calibration relation type;
- a memory plugin introduces a retrieval-context projection contract;
- an agentic engine introduces a planning-state event type.

The contract can become part of the shared space only if it remains inspectable,
namespaced, owned, lifecycle-aware, and policy-gated where it can cause effects.

### Layered Projection

Multiple plugins project different views over the same canonical facts.

Examples:

- chat transcript view;
- agent plan timeline;
- artifact graph;
- spatial shell representation.

### Scoped Selection

A provider or projection is chosen for a user, workspace, brane, task, role, or
session.

Examples:

- a conversation brane uses the agentic engine for response generation;
- a summarization role uses a small local model;
- a reasoning role uses a stronger remote model;
- an artifact preview uses a trusted renderer.

### Scoped Supersession

A contribution is marked as superseding another for a scope.

Examples:

- a newer artifact version supersedes an older version;
- a policy selects a safer renderer over a generic one for untrusted content;
- an agentic engine supersedes a simple responder for a selected conversation.

Supersession is not implemented yet. This design only reserves the semantics.

## Anti-Patterns

The architecture should reject:

- `import plugins.core.chat`;
- direct calls such as `chat_service.respond(...)` from another plugin;
- private plugin databases as shared truth;
- a global "current chat engine" singleton;
- source manifest declarations that activate behavior;
- provider routing embedded in caller code;
- treating provider ambiguity as installation or activation failure;
- plugin load order as priority;
- unscoped override flags;
- ad-hoc contracts without namespace, owner, inspection, or policy semantics;
- default agentic engine memory or planning internals that can only be replaced
  by forking the whole engine;
- projections that mutate canonical truth;
- reaction loops without causal IDs, budgets, or replay policy.

## Minimal Kernel Implication

The kernel should stay small. ADR-063 does not require a new large subsystem.
It clarifies how existing primitives should be used:

- contracts define the language;
- events and branes hold truth;
- relations connect truth;
- capabilities represent effects;
- policies decide authority and routing;
- projections present derived views;
- streams carry transient flow.

Future implementation should add only the smallest primitive required to make a
specific accepted slice safe. For example, provider role defaults should not be
implemented until a concrete routing ADR needs them.

## Scenario: Agentic Engine Serving A Conversation

1. A conversation brane exists under future conversation contracts.
2. A user action asks for a response on that conversation.
3. The shell or app-service layer requests a conversation response capability
   with the conversation brane as context.
4. Routing policy selects an agentic engine provider for that context.
5. The agentic engine creates an agent run brane related to the conversation.
6. It requests `model.infer` through capability routing.
7. It may create artifact branes and tool call events.
8. It appends response events related to the conversation.
9. Chat, timeline, artifact, and spatial projections all render the resulting
   facts differently.

No plugin imported another plugin. No single plugin owned the whole feature.

## Scenario: Simple Chat And Agentic Chat Coexist

1. A simple responder plugin and an agentic engine plugin both provide a future
   response capability.
2. Activation accepts both if their contracts and dependencies are valid.
3. A route inspection reports ambiguity or available providers.
4. A future scoped policy selects one for a conversation, workspace, or role.
5. The unselected provider remains available and inspectable.

This preserves user choice and local-first control.

## Scenario: Plugin Extends Artifact Behavior

1. `core.artifacts` owns a future artifact brane contract.
2. A renderer plugin provides a projection for one artifact type.
3. A verifier plugin appends validation events related to artifact branes.
4. An agent plugin creates new artifact versions.
5. A shell projects artifact state by combining canonical facts and projection
   outputs.

No artifact behavior needs to be hardwired into chat or agents.

## Required Future Design Questions

Before implementing runtime composition beyond source declarations, future ADRs
must answer:

1. How are contract versions represented?
2. How are capability role defaults stored and scoped?
3. How does a capability request carry brane/workspace/task context?
4. How are projection conflicts and precedence represented?
5. How are reaction loops detected and bounded?
6. Which facts are monotonic, and which require stronger non-monotonic policy?
7. How are supersession facts represented without deleting original truth?
8. How does the shell discover projections without becoming a plugin router?
9. How are ad-hoc contract namespaces, ownership, and trust reviewed?
10. Which default agentic engine components must become replaceable contracts
    first, especially memory and retrieval?

## Non-Goals

This design does not add:

- implementation code;
- manifest schema changes;
- new tests;
- provider routing expansion;
- role/default storage;
- event subscriptions;
- background workers;
- agent runtime;
- chat behavior;
- model providers;
- artifact behavior;
- Web Shell behavior;
- HTTP routes.

## Verification For This Design Step

Docs-only verification should include:

```sh
.venv/bin/python -m unittest tests.test_project_metadata
git diff --check
```

Implementation verification is intentionally deferred until a separate plan is
approved.
