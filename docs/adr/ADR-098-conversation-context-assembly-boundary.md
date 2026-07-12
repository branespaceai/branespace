# ADR-098: Conversation Context Assembly Boundary

Date: 2026-07-06

## Status

Accepted

Implementation status: this remains a semantic boundary. ADR-099 and ADR-100
later added inert source capability names and their stewardship manifest; no
resolver, binding profile, profile brane, context runtime, provider-call
change, route, migration, or runtime plugin entrypoint is accepted by this
ADR.

## Context

ADR-095 accepted that conversation-stage behavior is plugin-owned product
behavior over shared brane-space contracts. ADR-096 accepted a bounded,
read-only context preview as a temporary trusted local bridge. ADR-097 then
accepted the broader rule that plugin activation is availability, not
selection, and that authoritative execution requires deterministic binding.

Conversation context is one of the first places where this matters. Context
sent to a model may include recent dialogue, user messages, tool results,
agentic run state, memory, artifacts, summaries, environment state, location,
time, policy reminders, and future multimodal references. Multiple plugins may
legitimately contribute to this space.

The risk is direct prompt mutation:

```text
plugin enabled
-> plugin appends content to every model request
-> final prompt depends on load order and hidden plugin behavior
```

That is not acceptable. Context assembly decides what user data may enter a
model invocation, including possible cloud-provider egress. It must therefore
be bounded, inspectable, policy-aware, and deterministic for a given operation.

## Problem Statement

branespace needs a context assembly vocabulary that supports plural plugin
participation without allowing ambient injection.

The unsafe shortcut is:

```text
many plugins inject messages
-> prompt is assembled by side effects
-> no clear owner, order, budget, privacy boundary, or provenance
```

Another unsafe shortcut is:

```text
one hard-coded host service owns all context behavior
```

That would violate ADR-095 and make future memory, agentic, artifact, and
conversation-stage plugins subordinate to one built-in algorithm.

The required shape is:

```text
contributors propose candidates
-> filters/scorers/rankers/packers/compactors process candidates
-> a bound composer assembles the final ContextPacket under a profile/binding
-> ContextTrace records what happened
-> provider invocation uses only accepted context provenance
```

## Options Considered

### Option A: Direct Prompt Injection By Plugins

Let any enabled plugin append system, developer, user, or hidden context text
to model requests.

This is rejected. It creates prompt mutation by side effect, hidden authority,
ordering ambiguity, and unbounded privacy risk.

### Option B: Single Built-In Context Algorithm

Keep all context behavior in a host app-service or kernel service.

This is rejected as the long-term design. A temporary host bridge may exist
while plugin runtime surfaces mature, but final conversation context behavior
is product and policy behavior that should be plugin-owned and replaceable.

### Option C: Context Assembly Roles

Define a context assembly protocol with distinct roles for contribution,
filtering, scoring, ranking, packing, compaction, composition, and audit. Many
plugins may participate in contributory or advisory roles, while final
composition remains deterministically bound.

This is the chosen option.

## Decision

Use Option C.

branespace adopts context assembly as the future conversation-context
vocabulary:

> Contributors propose candidates. Policy and binding coordinate participation.
> A selected composer assembles the final `ContextPacket` under a
> profile/binding. Every model inference should eventually produce a
> `ContextTrace` that records context provenance and assembly decisions.

This ADR does not implement that protocol. It defines names, authority
boundaries, and non-goals for later source contracts and runtime work.

## Context Assembly Roles

The accepted role vocabulary is:

| Role | Multiplicity | Authority | Meaning |
| --- | --- | --- | --- |
| `context.contributor` | `fan_in` or `sidecar` | contributory | Proposes bounded `ContextCandidate` values from messages, memory, artifacts, time, location, tool state, or other sources. |
| `context.filter` | `pipeline` | advisory or authoritative when policy-bound | Excludes or marks candidates according to privacy, incognito, safety, source, or scope rules. |
| `context.scorer` | `fan_out`, `pipeline`, or `ensemble` | advisory | Adds relevance, importance, freshness, trust, cost, locality, or privacy scores. |
| `context.ranker` | `pipeline` or `ensemble` | advisory or authoritative when bound | Orders candidates or combines scores for later packing. |
| `context.packer` | `singleton`, `routed`, or `pipeline` | authoritative when it decides inclusion under budget | Chooses which candidates fit within structural or model-specific budgets. |
| `context.compactor` | `pipeline` or `routed` | authoritative when it rewrites included content | Summarizes, compresses, or transforms overflow content under explicit provenance rules. |
| `context.composer` | `singleton` or `routed` | authoritative | Assembles the final `ContextPacket` from bound inputs and accepted candidate decisions. |
| `context.auditor` | `observer` | observational | Observes and reports assembly metadata, diagnostics, policy warnings, or trace projections. |

These roles are contract names, not implemented manifest fields in this ADR.
Future ADRs must define how they are declared, activated, bound, invoked, and
inspected.

## ContextCandidate

A `ContextCandidate` is proposed context material. It is not final prompt
content.

Future candidate metadata should be able to represent:

- candidate id;
- contributor plugin id;
- source brane, relation, event, object, or external reference;
- lane or category;
- content type and content reference;
- text or object byte budget metadata when reveal is authorized;
- privacy class;
- trust/source classification;
- relevance or importance hints;
- required/optional inclusion hint;
- omission and error metadata;
- provenance digest where useful.

Candidate lanes may later include:

- current user request;
- recent dialogue;
- tool results;
- active run state;
- memory;
- artifacts;
- project or workspace state;
- environment;
- time;
- location;
- device state;
- user profile;
- policy guidance;
- safety guidance.

A contributor may propose high-priority candidates, but it must not
unilaterally force inclusion in every model request. Hard inclusion is a
profile or policy decision, not a contributor privilege.

## ContextPacket

A `ContextPacket` is the assembled, operation-scoped context result that may be
eligible for a future model invocation.

It should eventually record:

- operation id or invocation id;
- conversation id or relevant brane scope;
- bound profile or binding identity when that exists;
- composer identity;
- included candidate ids;
- omitted candidate counts and reasons;
- budget inputs and effective usage;
- content reveal state;
- ordering and role/lane decisions;
- model/provider locality or egress boundary when known;
- digest or metadata for final assembled content.

The packet is not the event ledger truth. It is an operation result or derived
record whose durability and brane representation require a later ADR.

## ContextTrace

Every inference should eventually produce a `ContextTrace`.

The trace should answer:

```text
Why did this model invocation receive this context?
```

It should eventually include metadata such as:

- contributors invoked;
- candidates proposed;
- candidates excluded;
- exclusion reasons;
- filters and policy stages applied;
- score/rank/packing summaries;
- compaction use;
- final budget usage;
- composer identity;
- profile or binding identity;
- final context digest;
- provider/model target;
- local-only or external-egress classification.

`ContextTrace` does not need to store full private content forever. The trace
must be sufficient to inspect provenance and policy without turning audit logs
into another secret store.

## Authority Boundary

Context assembly follows ADR-097's authority language:

- contributors are contributory;
- auditors are observational;
- scorers and rankers are advisory unless accepted policy assigns their bound
  output an authoritative role;
- a binding selects and records filters, packers, compactors, and composers;
  accepted policy and capability authority, not the binding itself, determine
  whether their effects are authoritative;
- no role is allowed to bypass capability policy, content reveal rules, or
  provenance requirements.

No plugin may directly mutate another plugin's prompt, runtime state, provider
request, or model input. All participation must flow through accepted context
assembly contracts and future binding.

## Relationship To ADR-096

ADR-096 remains valid as a bounded, trusted local preview of recent
conversation content. It is a temporary bridge, not the final context assembly
architecture.

Future context-backed model turns should not simply reuse preview output as a
hidden prompt. They must define how a `ContextPacket` is assembled, how its
authority is bound, and how `ContextTrace` records provenance before selected
content enters a model request.

## Non-Goals

ADR-098 does not add or accept:

- implementation code;
- source plugin manifests;
- manifest `claims`;
- new manifest fields;
- role declaration schemas;
- resolver services;
- profile branes;
- `ContextPacket` persistence;
- `ContextTrace` persistence;
- context runtime invocation;
- provider/model request changes;
- context-backed model turns;
- prompt templates;
- system prompts;
- assistant identity;
- message role semantics;
- memory retrieval;
- semantic search;
- embeddings;
- compaction implementation;
- token estimation;
- HTTP routes;
- Web Shell behavior;
- migrations;
- background workers;
- direct imports from top-level `plugins/`.

## Consequences

The project gains context-specific vocabulary for plural plugin participation
without accepting prompt mutation by side effect.

This ADR intentionally slows the path to context-backed model turns. Before
model requests can include prior conversation, memory, artifacts, or
environmental context, a later ADR must define the smallest accepted source
contracts, binding behavior, packet shape, and trace/provenance behavior.

The next safe step is source-contract design for context assembly roles, not a
runtime resolver or provider-backed context execution path.
