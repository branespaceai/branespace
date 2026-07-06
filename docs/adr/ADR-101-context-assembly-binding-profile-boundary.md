# ADR-101: Context Assembly Binding Profile Boundary

Date: 2026-07-06

## Status

Accepted

Implementation status: documentation-only boundary. No resolver, manifest
claim schema, profile brane, profile table, settings command, runtime context
assembly provider, `ContextPacket`, `ContextTrace`, route, migration, Web Shell
behavior, or model invocation change is accepted by this ADR.

## Context

ADR-097 accepted the general rule:

```text
plugin activation is availability, not selection
execution requires deterministic binding for authoritative decisions
```

ADR-098 accepted context assembly roles and made direct prompt injection by
plugins unacceptable. ADR-099 accepted the role names as source capability
contract names. ADR-100 accepted a source-only first-party context assembly
stewardship plugin for those contract names.

The source catalog now has enough vocabulary to describe possible context
assembly participants, but no operation may use those declarations as runtime
participation. The next boundary is the missing middle layer:

```text
source capability declarations
-> profile intent
-> operation binding plan
-> future runtime invocation
```

Without this middle layer, the first real context-backed model turn would be
tempted to either hard-code a single algorithm or let enabled plugins
participate ambiently. Both paths violate ADR-097 through ADR-100.

## Problem Statement

Context assembly needs deterministic, inspectable participation before any
model request can receive assembled context.

The unsafe shortcut is:

```text
enabled plugin declares context.contributor
-> contributor runs for every model request
```

That makes enablement behave like execution binding.

Another unsafe shortcut is:

```text
one enabled context.composer exists
-> use it as the default composer
```

That creates hidden defaults and makes absence of ambiguity look like user or
policy intent. A single available plugin is still only available. It is not
selected for an operation unless a profile, explicit operation request, or
accepted policy binds it.

The required boundary is:

```text
available providers may overlap
-> profile states intended participation constraints
-> operation binding plan resolves concrete participants
-> unresolved ambiguity blocks authoritative execution
```

## Options Considered

### Option A: Activation-Time Binding

Bind context assembly roles when plugins are installed, enabled, or activated.

This is rejected. Activation-time binding confuses availability with
operation intent. It cannot account for conversation scope, user profile,
model locality, provider egress, incognito modes, agentic run purpose, or
per-operation overrides.

### Option B: Host-Owned Default Context Profile

Create a built-in default context profile that silently binds a first-party
composer and a fixed set of contributors.

This is rejected for this step. A future bootstrap fallback may be useful, but
it must be explicit and inspectable. A hidden default would recreate a
hard-coded context algorithm and make plugin replacement mostly cosmetic.

### Option C: Profile Intent Plus Operation Binding Plan

Define two separate concepts:

- a context assembly profile records intended participation constraints;
- a context binding plan records the deterministic per-operation resolution.

This is the chosen option.

### Option D: Structured Manifest Claims First

Extend plugin manifests with multiplicity, authority, lane, and ordering
metadata before defining profiles.

This is rejected for this step. Manifest claims may become useful later, but
source declarations are already sufficient to name possible roles. The more
urgent boundary is where operation-specific authority comes from.

## Decision

Use Option C.

branespace accepts the following conceptual split:

```text
ContextAssemblyProfile = durable intended policy/configuration
ContextBindingPlan = operation-scoped resolved participation
```

These are architecture terms, not accepted Python classes, brane types, tables,
JSON schemas, commands, routes, or runtime services.

A context assembly profile may eventually express what kinds of participants
are intended for a scope. A context binding plan may eventually express which
actual participants are bound for one operation after applying the profile,
operation request, plugin lifecycle state, capability contracts, policy,
authority, locality, and explicit overrides.

No context assembly role may execute for an authoritative model-bound
operation without a deterministic binding plan or a later ADR-accepted
equivalent.

## Profile Boundary

A `ContextAssemblyProfile` is intended configuration. It is not execution.

A future profile may need to describe:

- profile identity and display name;
- scope applicability, such as operation, run, conversation, project,
  workspace, user, or local-node scope;
- admitted role contracts, such as `context.contributor` and
  `context.composer`;
- required, optional, disabled, and denied roles;
- role cardinality, such as one composer and many contributors;
- participant constraints by plugin id, provider id, tag, locality, or policy;
- pipeline order for ordered roles;
- candidate lanes admitted for the operation;
- budget policy inputs;
- data reveal and egress policy references;
- compaction permission;
- audit requirement;
- failure behavior when required roles cannot be resolved.

This ADR does not define the schema for any of those fields.

Profiles must not store raw prompt content, secret values, provider API
payloads, full candidate contents, or final assembled context.

Profiles also must not grant permissions. They may constrain which
participants can be considered, but capability policy and command authority
remain separate gates.

## Binding Plan Boundary

A `ContextBindingPlan` is an operation-scoped result. It is not source
contract data and not a durable profile.

A future binding plan may need to record:

- operation id or invocation id;
- triggering actor and trusted local authority when applicable;
- relevant conversation, run, project, workspace, or brane scope;
- profile identity or explicit operation override identity;
- bound participants by role;
- role order for pipeline stages;
- required roles that resolved;
- optional roles that were omitted;
- ambiguous or unavailable roles;
- effective budget policy inputs;
- content reveal and egress classification;
- policy gates applied;
- reason codes for denied or omitted participants;
- trace correlation id or future trace reference.

The plan must be deterministic for the same accepted inputs and repository
state. If plugin lifecycle state, runtime provider availability, policy, or
profile data changes, a previous plan must not be reused as hidden authority
for a new operation.

This ADR does not define where binding plans are stored, whether they are
persisted, or whether they become branes. Those decisions require later ADRs.

## Binding Inputs

A future context binding resolver may eventually use inputs such as:

- explicit operation request;
- selected model or model provider locality;
- selected conversation or main conversation scope;
- active run or agentic task scope;
- user or local-node profile choice;
- activated plugin declarations;
- runtime-loaded provider descriptors;
- capability permissions;
- connection and secret availability metadata;
- policy state;
- incognito or privacy modes;
- content reveal authority;
- local-only or external-egress constraints.

This ADR accepts the idea that these inputs matter. It does not accept a
resolver or the schema for those inputs.

## Determinism And Ambiguity

Configuration-time ambiguity is allowed. Execution-time ambiguity for
authoritative context assembly is not allowed.

Examples:

- Many available contributors may coexist.
- Many available auditors may coexist.
- Multiple available composers are ambiguous unless the profile or explicit
  operation request binds one.
- A pipeline with no deterministic order is ambiguous.
- A compactor that rewrites content cannot run unless the profile and policy
  allow compaction for the operation.
- A participant requiring content reveal cannot run unless reveal authority is
  present for that operation.

If a required authoritative role cannot be resolved, the operation must fail
cleanly, remain pending for explicit user or trusted local choice, or execute
without context only if that fallback is explicitly accepted by a later ADR.

It must not choose by plugin load order, source catalog sort order, install
time, activation time, package name, or the presence of a single available
participant.

## Profile Precedence

Future profile resolution should be scoped and inspectable. A possible
precedence model is:

```text
explicit operation override
> run or job binding
> conversation binding
> project or workspace binding
> user profile binding
> local-node default
> accepted system fallback
```

This ADR does not implement that lattice. It accepts only the invariant that
precedence must be explicit, deterministic, and inspectable before it affects
model-bound context.

Hidden fallback is not allowed for authoritative context assembly.

## Relationship To Source-Only Stewardship

The source-only `ai.branespace.core.context_assembly` manifest declares role
contract names. It does not own a profile, does not provide a default binding,
and does not become a participant in any binding plan.

The stewardship manifest may help future inspection explain the vocabulary.
It must not be promoted into a runtime composer, contributor, pipeline stage,
or default profile owner.

## Relationship To Future Branes

If profiles become durable user-visible configuration, they may eventually
deserve brane representation. That is not accepted here.

This ADR deliberately avoids adding:

- `core.context_profile`;
- `core.context_binding_plan`;
- profile relation types;
- profile events;
- profile tables;
- profile settings keys.

Those names may be wrong once the first real implementation pressure arrives.
The boundary accepted here is semantic, not persistence-level.

## Relationship To ContextPacket And ContextTrace

A future `ContextPacket` should reference the binding decision that made final
context eligible for model invocation.

A future `ContextTrace` should explain how the binding decision affected
candidate admission, omission, ordering, packing, compaction, reveal, and
egress.

This ADR does not persist packets or traces. It only states that packets and
traces must not appear without a deterministic binding story.

## Non-Goals

ADR-101 does not add or accept:

- implementation code;
- runtime context assembly;
- context runtime providers;
- profile branes;
- binding plan branes;
- profile tables;
- binding plan tables;
- profile settings keys;
- profile commands;
- resolver services;
- manifest `claims`;
- new manifest fields;
- structured multiplicity metadata;
- structured authority metadata;
- profile schema;
- binding plan schema;
- `ContextCandidate` schemas;
- `ContextPacket` persistence;
- `ContextTrace` persistence;
- prompt templates;
- system prompts;
- model invocation changes;
- context-backed model turns;
- memory retrieval;
- semantic search;
- artifact retrieval;
- compaction algorithms;
- HTTP routes;
- Web Shell behavior;
- migrations;
- background workers;
- direct imports from top-level `plugins/`.

## Consequences

The project now has a clear stop line before runtime context assembly:

```text
source contracts are not enough
profiles are not execution
binding plans are operation-scoped
ambiguity blocks authoritative context assembly
```

The tradeoff is that no context-backed model turn can be built yet
without another ADR. That is intentional. The next ADR must choose whether to
define profile storage, binding plan schema, resolver behavior, or a smaller
trusted local preview bridge. It must not jump directly from source capability
declarations to prompt content.
