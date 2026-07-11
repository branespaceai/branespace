# ADR-064: Plugin Contract Vocabulary Boundary

Date: 2026-06-29

## Status

Accepted

Extended by ADR-116: `ai.branespace.core.agent_runtime` is the inert
source-catalog steward for the accepted `agent.run.*.v1` identities,
`kernel.agent.move.model_inference.intent_recorded`,
`kernel.agent.run.failure_closed`, and
`core.move.attempted_model_inference`. It is not an activation/runtime
prerequisite. Stewardship is non-exclusive; ADR-116's contract-specific
authority policy, not ownership, makes the Core agent-run host the sole v1
durable-fact author.

Amended by ADR-117: capability contracts may now be declared as exact
versioned semantic/request/response packages with source-only compatibility
references. This does not version the other named contract families and does
not make source declarations active behavior, authority, or provider
conformance. The inert `core.agent_runtime` manifest no longer claims
`provides: agent.run`; its exact capability-package migration remains deferred.

## Context

ADR-063 accepted the Inter-Plugin Composition Membrane:

```text
plugin -> kernel-mediated contract -> shared brane space -> plugin
```

The next risk is vocabulary drift. The project already uses "contract" in
several closely related ways:

- source manifests declare brane types, relation types, event types,
  projections, streams, settings schemas, and capabilities;
- activation derives activated plugin contracts from lifecycle state;
- runtime loading can later produce active capability providers;
- HTTP contracts describe inbound transport projections;
- permission policy treats capability authority as separate from manifest
  declarations.

The code currently keeps source manifests intentionally strict:

- unknown top-level manifest fields are rejected;
- named contract lists use lowercase dotted identifiers;
- source validation allows empty entrypoints;
- activation validation still requires entrypoints;
- source discovery reads `plugin.json` as data;
- settings schemas are listed separately from generic named contracts;
- no generic extension-contract field exists yet.

ADR-063 also reserved space for ad-hoc contracts. That reservation is
essential: branespace must support plugin authors who invent useful contracts
the core team cannot predict. However, "ad-hoc" cannot mean "unguarded." If
unknown contract families can bypass ownership, namespace, lifecycle, policy,
and inspection, they become a direct-plugin-call system under another name.

The project needs a small vocabulary boundary before adding more core plugin
manifests. This ADR defines what a plugin contract declaration means, what the
current contract families mean, and how future ad-hoc contracts may enter the
system without expanding runtime behavior now.

## Problem Statement

Without a precise vocabulary, future work can accidentally treat a source
declaration as:

- active behavior;
- authority;
- a singleton feature owner;
- a setting value or secret;
- a transport route;
- a provider routing preference;
- a UI extension point;
- a private plugin-to-plugin interface.

That would collapse the membrane before real chat, agents, model providers,
memory, artifacts, and the spatial shell exist.

The vocabulary must also avoid the opposite failure: freezing the manifest so
tightly that future plugin authors cannot introduce new semantic ideas. The
kernel should be small, but the plugin contract language must leave a governed
path for unknown future contracts.

## Options Considered

### Option A: Keep Current Fields And Rely On Local Judgment

Use the current manifest fields without adding semantic rules.

This is rejected. The fields are mechanically strict, but their meaning is not
yet explicit enough. Future contributors could reasonably disagree about
whether a projection is a UI route, whether a settings schema validates writes,
whether a capability declaration grants authority, or whether duplicate
contract names imply conflicts.

### Option B: Add A Generic `extension_contracts` Manifest Field Now

Introduce a new manifest section for arbitrary contract families immediately.

This is rejected for this step. A generic extension-contract field is plausible
later, but adding it now would require schema shape, policy implications,
inspection surfaces, activation rules, conflict handling, and tests. That is
too broad before the vocabulary is settled.

### Option C: Define The Vocabulary Boundary First

Define the semantics of current known contract families and reserve a future
extension-contract path. Do not change manifest schema, runtime behavior,
activation rules, HTTP routes, or plugin loading yet.

This is the chosen option.

### Option D: Build A Contract Registry Or Resolver Now

Implement a generic contract registry with owners, versions, dependencies, and
resolution rules.

This is rejected. The project is not ready for a resolver. The current need is
shared language, not machinery.

## Decision

Use Option C.

branespace adopts this vocabulary rule:

> A plugin contract declaration is inert, inspectable, plugin-authored data
> that names a shared semantic shape. It does not create behavior, authority,
> storage, routes, UI, jobs, settings, secrets, or runtime providers by itself.

The current known manifest contract families are:

1. **Capability contract**
   - A named effect contract that a plugin may require or provide.
   - A provided capability includes a risk class.
   - A source capability declaration is not invokable.
   - Runtime provider descriptors, routing, and permission policy are separate
     authority paths.

2. **Brane type contract**
   - A named persistent semantic object shape.
   - Declaring a brane type does not create branes, tables, migrations,
     projections, or UI.

3. **Relation type contract**
   - A named semantic edge shape between branes or objects.
   - Declaring a relation type does not create relations or grant mutation
     authority.

4. **Event type contract**
   - A named durable fact shape.
   - Declaring an event type does not append events, subscribe workers, or make
     reactions active.

5. **Projection contract**
   - A named derived view over canonical truth.
   - A projection is not truth and is not an HTTP route or Web Shell surface by
     default.

6. **Stream contract**
   - A named transient flow shape for future high-frequency data such as token,
     audio, video, telemetry, or device streams.
   - A stream is not durable truth and does not start a stream worker.

7. **Settings schema contract**
   - A plugin-owned JSON object describing the shape of future plugin settings.
   - It is not a settings value, not a validator command, not a secret schema,
     and not authority to write settings.

## Naming And Ownership

Contract names and plugin ids are different concepts.

A plugin id names the contributor or owner:

```text
ai.branespace.core.settings
```

A contract name names a shared semantic shape:

```text
core.conversation
model.infer
memory.retrieve
```

The current manifest validation accepts lowercase dotted identifiers. ADR-064
does not change that grammar.

Contract ownership means stewardship, not monopoly. The owner plugin is
responsible for initial schema meaning, compatibility notes, examples, and
deprecation guidance. Other plugins may consume, provide, project, or append
facts under the same contract when they satisfy the contract and policy.

Ownership does not grant:

- exclusive runtime control;
- exclusive UI control;
- exclusive provider status;
- permission to reject other valid providers;
- permission to import dependent plugins;
- permission to hide shared truth in private state.

Duplicate contract declarations are not automatically activation failures.
They are visible facts that future lifecycle, policy, or compatibility work may
classify more precisely. Today, the catalog may show multiple plugins declaring
the same contract name; that visibility must not become hidden precedence.

## Ad-Hoc And Extension Contracts

ADR-064 keeps the door open for unknown future contracts, but does not add a
new manifest field yet.

For now, a plugin may declare new semantic ideas through existing contract
families when the fit is honest:

- a new brane shape belongs in `brane_types`;
- a new relation shape belongs in `relation_types`;
- a new durable fact shape belongs in `event_types`;
- a new derived view belongs in `projections`;
- a new transient flow belongs in `streams`;
- a new effect request belongs in `capabilities`;
- a plugin setting shape belongs in `settings_schema`.

If a new idea does not honestly fit one of those families, it must not be
smuggled through `settings_schema`, `type`, a fake capability, or private
runtime metadata. The correct next step is a separate ADR for a controlled
extension-contract field or a new first-class contract family.

A future ad-hoc extension-contract mechanism must be:

- namespaced;
- owned by a plugin;
- inspectable before activation;
- inert during source discovery;
- lifecycle-aware;
- policy-aware when effects or authority are involved;
- explicit about schema compatibility;
- explicit about durable truth versus projections or streams.

It must not create direct plugin calls, ambient authority, hidden shared state,
source-discovery behavior, or load-order priority.

## Versioning And Compatibility

At ADR-064 acceptance, the repository did not implement contract versioning.
ADR-117 later implements a deliberately narrow form for capability contract
packages only.

The plugin manifest `version` remains the plugin package version. It is not a
contract version. Under ADR-117, a capability package instead carries exact
versioned contract, semantic-profile, request-schema, and response-schema
identities plus a content digest.

For contract families not covered by ADR-117:

- do not assume a manifest version identifies contract compatibility;
- do not add opportunistic `v2` suffixes without a compatibility decision;
- prefer narrow new contract names only when the old name cannot remain
  compatible;
- document compatibility expectations in ADRs and specs before runtime
  behavior depends on them.

## Agentic Engine And Memory Implication

An agentic engine plugin is a participant in the contract vocabulary, not a
special kernel subsystem and not a child of a chat plugin.

It may later require or provide capabilities such as model inference,
conversation response, memory retrieval, artifact creation, tool execution, or
agent runs. It may append events, create branes, publish projections, and
consume streams under accepted contracts.

The engine's private planning algorithm, stochastic branch choices, and exact
Move count are not shared contract vocabulary. Host-visible execution semantics
such as binding, authority, budgets, sequential or concurrent lifecycle,
checkpoint compatibility, and causal facts may be contracts. Concrete loop and
termination strategy remain engine-plugin behavior.

Its default memory architecture must follow the same rule. If memory retrieval,
episodic memory, working context, vector indexing, reflection, or long-horizon
planning become independent extension points, they should become contract
vocabulary entries rather than private internals that can only be replaced by
forking the engine.

The external agentic engine prototype remains reference context only:

```text
/Users/ivansivak/dev/scratch_pads/multi_agentic_engine
```

ADR-064 does not import, vendor, probe, depend on, or design against that path.

## Non-Goals

At its acceptance revision, ADR-064 did not add:

- manifest schema fields;
- `extension_contracts`;
- a contract resolver;
- contract version metadata;
- runtime behavior;
- plugin runtime entrypoints;
- activation rule changes;
- provider routing expansion;
- scoped defaults;
- supersession records;
- settings validators;
- settings writes;
- secrets;
- migrations;
- HTTP routes;
- Web Shell UX;
- chat behavior;
- agent runtime behavior;
- model providers;
- memory;
- artifact persistence;
- streams implementation;
- background workers;
- sandboxing;
- marketplace or cloud sync.

## Consequences

This ADR makes future plugin work slower but safer. Before adding `core.chat`,
`core.artifacts`, model providers, agentic engines, or memory plugins, the team
has a shared language for what a source declaration does and does not mean.

The immediate implementation consequence should be small. A follow-up plan may
add documentation or tests that encode the vocabulary boundary, but it should
not expand the manifest schema unless the accepted design proves the current
fields are insufficient for a concrete next slice.

The main tradeoff is that truly novel contract families remain deferred until a
separate ADR designs the extension-contract mechanism. That is intentional:
unknown ideas are welcome, but they must enter through the membrane rather than
through private coupling.
