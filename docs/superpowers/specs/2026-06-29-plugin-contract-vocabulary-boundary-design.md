# Plugin Contract Vocabulary Boundary Design

Date: 2026-06-29

## Status

Approved for implementation planning. ADR-064 is accepted as the vocabulary
boundary for this checkpoint.

## Target ADR

ADR-064: Plugin Contract Vocabulary Boundary

## Goal

Define the vocabulary that future plugin authors and core plugin ADRs should
use when they declare contracts.

The design answers one question:

```text
What does a plugin contract declaration mean before it becomes runtime
behavior, authority, UI, storage, or a provider?
```

The answer is deliberately narrow:

```text
contract declaration = inert, inspectable, plugin-authored semantic data
```

## Current State

The current manifest schema is intentionally strict. The accepted top-level
fields are:

```text
id
name
version
type
entrypoints
capabilities
brane_types
relation_types
event_types
projections
streams
migrations
settings_schema
```

The current source/contract services are:

- `branespace/kernel/services/plugins/manifest_loader.py`
  - reads `plugin.json` as JSON data;
  - does not import runtime modules.
- `branespace/kernel/domain/plugins.py`
  - rejects unknown top-level fields;
  - validates lowercase dotted identifiers for named contract lists;
  - allows empty `entrypoints` only in source validation;
  - keeps activation validation stricter.
- `branespace/kernel/services/plugins/source_catalog.py`
  - records source-discovered manifests as source catalog data.
- `branespace/kernel/services/plugins/contract_catalog.py`
  - lists brane, relation, event, projection, and stream declarations.
- `branespace/kernel/services/plugins/settings_schema_catalog.py`
  - lists non-empty settings schema declarations separately.

The current `core.settings` manifest declares only an inert settings schema:

```json
"settings_schema": {
  "type": "object",
  "additionalProperties": false,
  "description": "Source-only Core Settings schema boundary. It declares no accepted setting keys yet."
}
```

It has no runtime entrypoints, capabilities, contract lists, migrations, or
behavior.

## Design Recommendation

Use ADR-064 to define semantics before adding machinery.

Do not add a new manifest field in this step. Do not add a generic contract
registry. Do not add activation behavior. Do not add provider routing.

The design should make the existing fields safer by giving each one a precise
meaning:

| Field | Vocabulary | Meaning |
| --- | --- | --- |
| `capabilities.provides` | capability contract | a potential effect provider contract with declared risk, not an active provider |
| `capabilities.requires` | capability dependency | a contract dependency, not a concrete provider dependency |
| `brane_types` | brane type contract | a semantic object shape, not a created brane or table |
| `relation_types` | relation type contract | an edge shape, not a relation mutation |
| `event_types` | event type contract | a durable fact shape, not an appended event or subscription |
| `projections` | projection contract | a derived view name, not canonical truth or a route |
| `streams` | stream contract | a transient flow name, not durable truth or a running stream |
| `settings_schema` | settings schema contract | future settings shape, not settings values, secrets, validators, or writes |

## Design Principles

### 1. Contract Declarations Are Inert

Source discovery must continue to treat declarations as data only. A
declaration does not:

- activate a plugin;
- load runtime code;
- register an active provider;
- grant permission;
- append events;
- create branes or relations;
- run migrations;
- create settings values;
- create secrets;
- expose HTTP routes;
- render Web Shell controls.

### 2. Contract Names Are Semantic, Not Implementations

A contract name identifies a shared semantic shape. It is not a Python module,
JavaScript module, URL, plugin directory, table name, or class name.

Valid contract names currently follow the existing lowercase dotted identifier
grammar. This design does not change that grammar.

Good names should describe nouns or effects:

```text
model.infer
memory.retrieve
conversation.message
artifact.version
agent.run
```

Weak names imply feature ownership or implementation:

```text
core_chat_service
selected_agent_engine
use_openai_directly
plugin_override
```

### 3. Ownership Is Stewardship

The manifest owner plugin is responsible for initial meaning and compatibility
expectations, but the owner does not control every valid use.

For example, a future conversation contract owner may steward conversation
brane and event shapes. An agentic engine may still provide response
capabilities, create related agent-run branes, append events, and publish
projections under those contracts when policy allows.

### 4. Duplicates Are Visible, Not Hidden Priority

The current contract catalog allows multiple plugins to declare the same
contract name. That should remain visible.

Duplicate declarations must not imply:

- load-order priority;
- first-wins semantics;
- last-wins semantics;
- automatic activation failure;
- silent override.

Future ADRs may define compatibility, ownership, or conflict rules for specific
contract families. Until then, visibility is safer than hidden resolution.

### 5. Settings Schema Is Not A Catch-All

`settings_schema` is a settings-shape declaration only.

It must not be used to smuggle:

- generic extension contracts;
- provider routing policy;
- plugin runtime metadata;
- secrets;
- user preferences;
- lifecycle state;
- direct plugin references.

If a concept is not a setting, it does not belong in `settings_schema`.

### 6. Ad-Hoc Contracts Need A Future Gate

ADR-063 intentionally leaves room for unknown plugin ideas. ADR-064 keeps that
room, but makes the gate explicit.

If a new concept fits an existing family, declare it there:

- new durable object shape: `brane_types`;
- new edge shape: `relation_types`;
- new durable fact: `event_types`;
- new derived read model: `projections`;
- new transient flow: `streams`;
- new effect: `capabilities`;
- new settings shape: `settings_schema`.

If the concept does not fit, stop and design a new extension-contract boundary.
Do not abuse current fields.

## Options Considered

### Option A: Vocabulary Only In ADR Text

Write ADR-064 and rely on future readers to follow it.

This is the minimum useful step and is acceptable for the design checkpoint.
It has low implementation risk but weaker enforcement.

### Option B: ADR Plus Focused Documentation Spec

Write ADR-064 and this companion spec so future implementation plans have a
clearer checklist and examples.

This is recommended for the current step. It still avoids code changes, but
captures enough detail to guide the next plan.

### Option C: ADR Plus Manifest Schema Expansion

Add `extension_contracts`, owner metadata, or per-contract versioning now.

Rejected for this checkpoint. These are plausible later, but not needed before
the next core plugin source declaration.

## Example: Current `core.settings`

Current `core.settings` is the minimal source-only example:

- owner plugin: `ai.branespace.core.settings`;
- contract family: settings schema;
- behavior: none;
- accepted keys: none;
- runtime entrypoints: none;
- migrations: none;
- routes: none;
- settings writes: none;
- secrets: none.

This proves a first-party core plugin can own a source declaration without
becoming an active feature.

## Example: Future Conversation And Agentic Engine

A future conversation contract might define brane and event shapes. That does
not make `core.chat` the owner of all chat-like behavior.

A future agentic engine may:

- require `model.infer`;
- provide a future response or agent-run capability;
- append planning and response events;
- create agent-run branes related to conversation branes;
- publish projections over the same durable facts.

It must not:

- import `core.chat`;
- call private chat services;
- hide conversation truth in private tables;
- select model providers through private settings when routing is a policy
  concern.

## Example: Replaceable Memory

The default branespace agentic engine may ship with memory behavior. That does
not make memory a private engine monopoly.

When memory becomes an independent extension point, contracts should let memory
plugins complement or replace parts of the default:

- `memory.retrieve` as an effect capability;
- memory brane types for durable memory objects;
- event types for memory observations or consolidation;
- projections for retrieved context or memory provenance;
- policy for scope, privacy, and provider selection.

This design does not implement those contracts. It only establishes that they
should become vocabulary entries rather than private engine internals when the
time comes.

## Example: Unknown Research Contract

A research plugin might want to introduce a reasoning trace.

If the trace is a durable fact, it can honestly declare an event type such as a
lowercase dotted reasoning-trace contract. If the trace becomes a semantic
object, it can declare a brane type. If it needs a new contract family that is
neither brane, relation, event, projection, stream, capability, nor settings
schema, it should trigger a new ADR for a controlled extension-contract field.

The plugin must not encode that new family as opaque settings or rely on other
plugins importing its runtime module.

## Future Extension-Contract Requirements

A future generic extension-contract mechanism should include at least:

- contract kind;
- contract name;
- owner plugin id;
- optional schema or schema reference;
- compatibility/versioning strategy;
- lifecycle phase where it becomes operational;
- policy implications;
- whether it represents truth, projection, stream, or effect;
- inspection surfaces;
- conflict/duplicate handling.

That mechanism is explicitly out of scope for ADR-064.

## Non-Goals

This design does not add:

- code changes;
- manifest fields;
- `extension_contracts`;
- a contract registry;
- a contract resolver;
- version metadata;
- activation validation changes;
- runtime loading changes;
- capability routing changes;
- provider defaults;
- supersession;
- settings validators;
- settings writes;
- secrets;
- migrations;
- HTTP routes;
- Web Shell UX;
- chat;
- model providers;
- memory;
- agents;
- artifact persistence;
- stream runtime;
- background workers;
- marketplace behavior.

## Review Checklist

Before approving ADR-064, verify:

1. The vocabulary does not turn source declarations into behavior.
2. The vocabulary does not make core plugin owners feature monopolies.
3. The vocabulary leaves a controlled future path for ad-hoc contracts.
4. The vocabulary does not require manifest schema changes now.
5. The settings schema boundary stays narrow.
6. Agentic engine and memory examples are illustrative only.
7. Future implementation can still be small and testable.

## Proposed Next Step After Approval

After user review, the next step should be a small implementation plan only if
there is something worth enforcing immediately.

Likely candidates:

- add documentation references from ADR-063 or the blueprint to ADR-064;
- add focused tests documenting that unknown manifest fields remain rejected
  and settings schemas are not included in the generic contract catalog;
- add no code at all and proceed to the next source-only core plugin contract
  ADR.

Do not implement any runtime, provider, HTTP, Web Shell, chat, agent, memory,
artifact, or extension-contract behavior from this design.
