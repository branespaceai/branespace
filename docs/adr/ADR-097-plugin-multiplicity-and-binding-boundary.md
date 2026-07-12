# ADR-097: Plugin Multiplicity And Binding Boundary

Date: 2026-07-06

## Status

Accepted

Extended by ADR-117: exact source compatibility references remain inert and do
not select or bind providers. Future binding must intersect trusted source
packages with an exact runtime provider contract identity sidecar and policy.

Extended by ADR-116: `agent.run.binding.v1` is the first concrete
contract-specific operation-scoped routed binding. It binds one explicit agent
provider and one explicit different-plugin terminal model provider/model id,
including activated manifest and runtime requirement digests. It adds no
generic `BindingPlan` resolver, defaults, precedence lattice, or binding
persistence. Future agent profiles must define explicit multiplicity and
authority for finite typed roles such as memory, tools, computer resources,
and child/peer agents. Activation remains availability; host policy resolves
exact provider/plugin/capability bindings before execution, and private
engine-local interfaces are not binding inputs.

"Finite" applies to the role and authority set materialized for one
operation-specific binding. It does not require a fixed Move count, fixed action
sequence, or kernel-owned agent loop. A future profile must decide whether and
how a role may be reused; within that accepted protocol, the agentic-engine
plugin owns continuation and termination.

Implementation status: documentation-only boundary. No resolver, manifest
claim schema, profile branes, routes, migrations, runtime loading changes, or
selection machinery is accepted by this ADR.

Extended by ADR-118: exact runtime provider sidecars now exist as host-enriched
facts, but no consumer/provider intersection, precedence rule, selection, or
binding enforcement is accepted. A later binding decision must opt in
explicitly.

## Context

ADR-063 accepted the inter-plugin composition membrane:

```text
plugin -> kernel-mediated contract -> shared brane space -> plugin
```

ADR-064 then clarified that source plugin declarations are inert contract data,
not behavior or authority. Later ADRs accepted real model-provider,
connection, conversation, local-main, and bounded context-preview substrate.
The project is now close to concrete user-facing composition: conversation
behavior, agentic runtimes, model providers, memory, context assembly,
artifact work, surfaces, and future device/robot interactions may all be
provided by multiple plugins.

This raises a core entropy risk. branespace must allow many enabled plugins to
claim similar domains without turning the system into a distributed monolith.
For example, users may legitimately enable multiple:

- model inference providers;
- agentic runtimes;
- context assembly components;
- memory retrievers;
- verification engines;
- tool policy plugins;
- shell surfaces;
- channel integrations;
- device controllers.

Forbidding that multiplicity would weaken the plugin architecture. Treating
enablement as automatic participation would create nondeterminism and hidden
cross-plugin influence.

The missing distinction is:

```text
activation/enablement = availability
binding = operation-specific participation
```

An enabled plugin is allowed to participate in branespace. It is not thereby
selected for every operation.

## Problem Statement

The unsafe shortcut is:

```text
plugin enabled
-> plugin automatically participates in every matching operation
-> plugin mutates prompts, runtime state, context, tools, or provider choice
```

That would make plugin behavior ambient. It would also make headless
operations unsafe because no surface choice exists for:

- CLI commands;
- HTTP/API requests;
- scheduled jobs;
- background reactions;
- remote channel messages;
- agent-to-agent requests;
- autonomous agent runs;
- future device or robot events.

Another unsafe shortcut is:

```text
multiple plugins claim the same contract
-> activation fails
```

That would confuse coexistence with conflict. Many contract families are
intentionally plural. Several plugins may contribute candidates, projections,
observations, verification results, or surfaces for the same brane space.

The required boundary is:

```text
many plugins may be enabled
-> contract multiplicity defines how claims compose
-> authoritative operations require deterministic binding
-> ambiguity blocks execution without side effects
```

## Options Considered

### Option A: One Active Plugin Per Domain

Allow only one enabled plugin for a broad domain such as context, memory,
agent runtime, model provider, or shell.

This is rejected. It would make branespace less extensible than its
architecture requires. It also fails domains where multiple providers are
valid, such as observers, surfaces, retrievers, verifiers, and candidate
contributors.

### Option B: All Enabled Plugins Participate Automatically

Let every enabled plugin that claims a relevant contract run during every
operation.

This is rejected. It creates ambient authority, hidden prompt and runtime
mutation, nondeterministic ordering, provider ambiguity, and unclear
provenance.

### Option C: Surface Choice Only

Let each plugin bring a UI surface. The user chooses a surface, and that
surface routes to the plugin's backend behavior.

This is useful but insufficient. Surface choice can create an explicit
operation binding for human-driven workflows, but it does not solve headless
operations, scheduled work, remote channel requests, background jobs, or
plugin-to-plugin requests.

### Option D: Multiplicity-Aware Binding Boundary

Allow many plugins to be enabled. Define contract-level multiplicity and
authority semantics. Require deterministic operation-specific binding before
any authoritative decision executes.

This is the chosen option.

## Decision

Use Option D.

branespace adopts this rule:

> Plugin activation is availability, not selection. Execution requires
> deterministic binding for authoritative decisions.

This ADR defines the boundary and vocabulary for future binding work. It does
not implement a resolver, add manifest fields, create profile branes, or
change runtime behavior.

## Multiplicity Semantics

Future contract families may declare how multiple matching participants compose
for an operation. The accepted vocabulary is:

| Mode | Meaning | Examples |
| --- | --- | --- |
| `singleton` | Exactly one participant must be bound for a scope. Multiple applicable participants are ambiguous unless one is selected. | primary context composer, primary workspace policy owner |
| `routed` | Many participants may exist; one is chosen per request by explicit route, scoped default, or policy. | model provider, search provider, agent runtime |
| `pipeline` | Ordered participants transform or filter an input. Order is part of the binding. | context filters, safety filters, tool policy stages |
| `fan_in` | Many participants contribute candidates or facts that are merged by a later stage. | context contributors, memory retrievers, knowledge sources |
| `fan_out` | One request is sent to many participants independently. | parallel reviewers, verifiers, monitors |
| `ensemble` | Many participants run and a bound aggregator or arbiter decides. | answer verification, rank fusion, multi-engine comparison |
| `observer` | Many participants observe events or state but do not own the operation. | telemetry, analytics, indexers, scene projections |
| `sidecar` | Optional participants enrich an operation without owning its final decision. | current time, location, environment state |
| `exclusive` | One participant or resource holder must own a lease for the operation/scope. | robot actuation, browser control session, write-critical device control |

Multiplicity is not the same as risk or authority. A `fan_in` contribution may
still carry sensitive data. A `singleton` participant may be low-risk if it
only chooses display layout. Authority and policy are separate dimensions.

## Authority Language

Future contracts should distinguish the kind of influence a participant has:

- **Contributory:** may add candidates, facts, projections, relations, or
  observations for later use.
- **Observational:** may observe events or projections and produce diagnostics
  or derived views, without affecting the operation.
- **Advisory:** may produce scores, recommendations, warnings, rankings, or
  policy advice for a later authoritative decision.
- **Authoritative:** may make or assemble the final decision for an operation,
  such as the final context packet, provider route, runtime choice, or command
  admission result.
- **Exclusive:** may hold a resource or actuation lease where concurrent
  authority would be unsafe.

Contributory, observational, and advisory work should usually be additive and
inspectable. Authoritative and exclusive work require explicit coordination,
deterministic binding, and policy visibility.

## Monotonic Contributions And Coordinated Decisions

branespace prefers monotonic plugin behavior:

```text
add event
add brane
add relation
add projection
add context candidate
add score
add observation
add trace metadata
add artifact version
```

Such contributions are broadly allowed when they pass contract and policy
checks because they do not silently erase another plugin's contribution.

Non-monotonic or authority-bearing decisions require coordination. Examples:

- choose the final context packet;
- select the agent runtime for a run;
- route a model request to a provider;
- order a policy pipeline;
- delete or tombstone a brane;
- replace a summary;
- send an external message;
- execute a write-capable tool;
- actuate a device or robot;
- spend money or consume quota;
- publish or sync data outside the local node.

Those operations must not emerge from whichever enabled plugin happens to load
first. They require deterministic binding and traceable policy.

## BindingPlan Boundary

A future `BindingPlan` should represent operation-specific participation.

Conceptually, it may answer:

```text
For this operation, actor, scope, brane, conversation, workspace, run,
profile, policy, and explicit override, which participants are bound,
in what roles, with what authority, in what order, and with what ambiguity?
```

This ADR accepts the concept but not the implementation. A future ADR must
define concrete storage, APIs, profiles, schemas, resolver behavior, and
inspection surfaces before any `BindingPlan` becomes runtime machinery.

For a future agent Run, the plan may materialize a finite set of exact typed
role handles while leaving the number and order of role uses open to the bound
engine's runtime strategy when the accepted profile permits that behavior.
Role-set finiteness prevents ambient provider discovery and authority growth;
it is not an execution graph. This clarification accepts no live-swap or
binding-revision mechanism. Engine-selected route overrides remain forbidden;
a future decision must define whether and how the host may change an active
binding.

## Ambiguity Rules

Ambiguity is allowed at configuration time. Users may install and enable many
plugins whose claims overlap.

Ambiguity is not allowed at execution time for required authoritative or
exclusive decisions. If an operation cannot resolve a required binding
deterministically, it must fail cleanly, ask for explicit selection through an
accepted surface, or remain pending without side effects.

Examples:

- Many `fan_in` contributors are valid when the downstream binding can merge
  their candidates.
- Many `observer` plugins are valid because they do not own the operation.
- Multiple `singleton` participants for the same scope are ambiguous unless a
  binding selects one.
- A `pipeline` without a deterministic order is ambiguous.
- An `exclusive` resource with multiple concurrent owners must be denied or
  queued behind an accepted lease model.

## No Ambient Injection

No plugin may directly inject into another plugin's prompt, runtime state,
provider request, tool list, policy result, or execution context merely because
it is enabled.

A plugin may contribute through accepted contracts. Profiles, policies,
routes, or future binding plans decide whether and how those contributions
participate in an operation.

The intended rule is:

```text
plugin proposes
policy constrains
binding coordinates
authoritative participant decides
trace records
```

This preserves plugin plurality without allowing hidden prompt mutation,
runtime mutation, load-order priority, or private plugin-to-plugin calls.

## Scope Specificity

Future binding work should support scoped specificity, for example:

```text
explicit operation binding
> run binding
> conversation binding
> workspace/project binding
> user profile binding
> global local-node default
> system fallback
```

This ADR does not implement that precedence lattice. It records that binding
must be scoped and inspectable rather than hidden in plugin enablement state.

## Effect On Current Architecture

Existing ADRs remain valid:

- ADR-063's inter-plugin membrane remains the communication rule.
- ADR-064's source contract vocabulary remains inert.
- ADR-071 through ADR-087 model-provider work remains capability-based.
- ADR-095's conversation-stage ownership rule remains plugin-owned behavior.
- ADR-096's bounded context preview remains a temporary read-only bridge.

This ADR narrows future interpretation: when several plugins provide or
consume similar contracts, activation and enablement alone must not be treated
as operation selection.

## Non-Goals

ADR-097 does not add or accept:

- implementation code;
- manifest `claims`;
- new manifest fields;
- extension contract schema;
- resolver services;
- profile branes;
- `BindingPlan` persistence;
- settings or profile commands;
- activation rule changes;
- runtime loading changes;
- provider routing changes;
- permission grant changes;
- HTTP routes;
- Web Shell behavior;
- migrations;
- background workers;
- agent runtime behavior;
- context assembly behavior;
- memory retrieval;
- model invocation changes;
- device leases;
- marketplace behavior.

## Consequences

The project gains a general rule for plugin plurality before context assembly,
agentic runtimes, memory, and richer surfaces introduce more overlapping
providers.

The main tradeoff is that future feature work must define multiplicity and
authority semantics before it can safely execute. That slows implementation
slightly, but it prevents ambient plugin behavior and keeps the kernel from
becoming a hidden feature coordinator.

The next ADR should apply this boundary to conversation context assembly.
