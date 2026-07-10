# ADR-062: Milestone 1 Core Plugin Dogfood Entry Boundary

Date: 2026-06-29

## Status

Accepted

## Context

ADR-061 recorded the permission promptability and recovery dogfood audit
boundary and the evidence persisted with that ADR. This ADR does not claim
that an external or unpersisted checklist was exhaustively completed, and its
architecture decision does not depend on such a claim. The project is now
operating in Milestone 1, whose blueprint goal is core plugins as dogfood:

```text
core.chat
core.scene
core.models.openai
core.models.ollama
core.settings
core.artifacts
```

Milestone 1 eventually needs the first conversation, first brane, first model
call, first artifact, and first 3D object. Those are product-adjacent outcomes.
Starting with any of them directly would pull multiple unresolved boundaries
into one change: core plugin identity, brane type contracts, model provider
routing, permission authority, artifact persistence, runtime loading, HTTP
shape, and Web Shell behavior.

The current repo-local core catalog contains only:

```text
plugins/core.settings/plugin.json
```

That manifest is source-only catalog data. It has no runtime entrypoint, no
capability providers, no migrations, no settings schema, and no active behavior.
ADR-022 deliberately rejected converting `core.settings` into the first runtime
probe plugin so it could remain focused on its future settings role.

The next responsible step is therefore not a first chat, model call, artifact,
or scene. The next step is to define the Milestone 1 entry boundary for core
plugins: what core plugin contracts may declare while remaining inert, and what
must remain out of scope until separately designed.

## Options Considered

### Option A: Start With `core.chat`

Add a `core.chat` source manifest and begin shaping conversation behavior.

This is rejected as the first Milestone 1 step. A real chat slice would require
conversation brane types, message events, model capability requests, provider
selection, artifact handling, permission flows, and shell UX. A source-only
chat manifest without those decisions would either be empty symbolism or would
imply unowned contracts.

### Option B: Start With Model Provider Plugins

Add `core.models.openai` or `core.models.ollama` as the first Milestone 1
plugin.

This is rejected. Provider plugins are authority-bearing and dependency-prone.
They raise settings, secrets, provider routing, model invocation, network
policy, and test isolation questions. They should not be the first Milestone 1
contract boundary.

### Option C: Start With `core.artifacts`

Define artifact plugin contracts and a first artifact brane shape.

This is plausible but not chosen. Artifacts are closer to durable local value
than chat or providers, but they still raise object storage, projection,
rendering, MIME/type ownership, and shell surface questions. It is better as a
near follow-up after the core plugin contract boundary is explicit.

### Option D: Define A Core Plugin Contract Entry Boundary

Use `core.settings` as the existing source-only anchor and define the first
Milestone 1 rule: core plugin manifests may declare inert contracts only when
the contract type, ownership, and non-behavior are explicit.

This is the chosen option. It keeps Milestone 1 moving while preserving the
microkernel discipline from the substrate and permission-boundary work.

## Decision

Use Option D.

Milestone 1 begins with a core plugin contract entry boundary.

For the next design and implementation slice, the project may tighten or add
source-only core plugin contract declarations only when all of these remain
true:

1. The plugin remains source catalog data until normal lifecycle activation and
   runtime loading are separately designed for that plugin.
2. `plugins/` remains a source catalog, not a Python package.
3. No core plugin source is imported directly by branespace modules.
4. No runtime entrypoint is added to a core plugin unless a separate ADR
   accepts that runtime behavior.
5. No capability provider becomes active from source discovery alone.
6. No permission grant, setting value, secret, migration, HTTP route, Web Shell
   control, job, run, move, model call, chat action, artifact write, or scene
   behavior is created from source discovery.
7. Contract declarations are treated as data: brane types, relation types,
   event types, projections, streams, settings schema declarations, and
   capability declarations describe future plugin shape without activating it.
8. Any contract added for a core plugin must have a named owner plugin and a
   narrow reason tied to Milestone 1 dogfood.

The first implementation candidate after this ADR should be small and
catalog-only. It should prefer strengthening the existing `core.settings`
source manifest and guard coverage before adding additional core plugin
directories.

## Allowed Next Slice

A follow-up implementation may:

- add or tighten inert manifest declarations for `ai.branespace.core.settings`;
- add tests proving the declarations are loaded as source catalog data only;
- add architecture guards proving core plugin manifests do not create runtime
  behavior, active providers, migrations, settings values, secrets, HTTP routes,
  or Web Shell controls;
- update README or blueprint wording only if needed to clarify the Milestone 1
  boundary.

The implementation should not introduce a new generic contract registry unless
the existing manifest loader and tests cannot represent the accepted boundary.

## Non-Goals

ADR-062 does not add:

- runtime behavior;
- runtime entrypoints for core plugins;
- activation shortcuts;
- provider routing;
- real model providers;
- model calls;
- network calls;
- settings validators;
- settings value writes;
- secret storage;
- migrations;
- HTTP routes;
- Web Shell UX;
- chat behavior;
- memory or agents;
- artifact persistence;
- object rendering;
- 3D scene behavior;
- background workers;
- sandboxing;
- marketplace or cloud sync.

## Consequences

Milestone 1 starts with an explicit boundary rather than a product feature. This
slows visible progress but protects the core plugin system from becoming a set
of premature feature shortcuts.

`core.settings` remains source-only until a separate ADR accepts runtime or
behavioral settings work. Future core plugins can be added only through
similarly narrow slices that keep declarations, activation, runtime behavior,
authority, and shell UX separate.
