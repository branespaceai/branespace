# Conversation Stage Ownership Boundary Design

Date: 2026-07-06

## Status

Draft for review. Intended companion to ADR-095.

## Target ADR

ADR-095: Conversation Stage Ownership Boundary

## Goal

Define who owns conversation-stage behavior before branespace adds context
composition or real interaction-stage UX.

The design answers one question:

```text
Should the infinite conversation be kernel business logic, host app-service
logic, shell state, or plugin-owned product behavior over shared contracts?
```

The answer is:

```text
kernel substrate
-> source conversation contracts
-> plugin-owned conversation stage behavior
-> shells render and invoke admitted operations
```

## Current State

The repository currently has:

- source-only `ai.branespace.core.conversations`;
- `core.conversation` and `core.message` branes;
- `core.conversation.has_message`;
- `core.message.has_content_object`;
- `core.message.content.v1`;
- message/model-invocation provenance relation types;
- trusted local conversation create, append, inspect, and bounded window
  commands;
- trusted local model turns;
- trusted local model-turn provenance inspection;
- local-main designation and bounded latest/older-before windows.

The repository does not have:

- a runtime conversation-stage plugin;
- context composition;
- assistant identity;
- message roles;
- memory retrieval;
- summaries or compaction;
- inbox behavior;
- Web Shell conversation mutation;
- HTTP conversation mutation;
- provider/model defaults;
- plugin-owned conversation UI mounting.

## Recommended Design

Accept ADR-095 as an ownership boundary, not as an implementation slice.

The boundary should say:

```text
The infinite conversation is a normal conversation brane plus plugin-owned
conversation-stage behavior. It is not kernel business logic.
```

`ai.branespace.core.conversations` should remain the steward of shared
conversation vocabulary, not the monopoly owner of runtime conversation
behavior.

A future first-party conversation stage plugin should own concrete product
algorithms such as:

- opening the local main conversation by default;
- deciding shell-visible conversation controls;
- composing model context;
- coordinating model turns beyond the current trusted local slice;
- using memory, summaries, semantic retrieval, or agentic state after those
  contracts are accepted;
- defining inbox behavior after a separate ADR accepts it.

## Design Options

### Option A: Kernel-Owned Infinite Conversation

Rejected. It would make the microkernel a chat/runtime feature owner.

### Option B: `core.conversations` Runtime Monopoly

Rejected as the long-term rule. Base conversation vocabulary needs a steward,
but runtime behavior should compose through contracts and policy.

### Option C: Plugin-Owned Conversation Stage

Recommended. It keeps conversation behavior replaceable, complementable, and
consistent with the inter-plugin composition membrane.

### Option D: Shell-Owned Conversation Stage

Rejected. Shells are surfaces. They must not own durable truth or authority.

### Option E: Permanent Host App-Service Feature

Rejected as the destination. App services can host narrow trusted local bridge
commands while the runtime plugin surface is maturing, but they should not
accumulate algorithms.

## Ownership Matrix

| Layer | Owns | Must Not Own |
| --- | --- | --- |
| Kernel | Generic primitives, policy, state machines | Infinite conversation behavior, context composition, transcript semantics |
| Data layer | SQLite persistence and generic projections | Conversation transcript tables or feature truth |
| `core.conversations` source contract | Shared vocabulary stewardship | Exclusive runtime control |
| Conversation stage plugin | Product algorithms and user-facing behavior | Direct provider calls, private truth outside contracts |
| App services/CLI | Narrow trusted local bridges | Long-term feature ownership |
| Shells | Rendering and admitted local invocation | Durable truth, provider authority, context policy |

## Current App-Service Interpretation

Existing `branespace.app.services.conversations` code should be interpreted as
host-mediated substrate exercise, not as final product ownership.

It is acceptable while it remains narrow and trusted local:

```text
create
append
inspect
window
model-turn
provenance
local-main ensure/inspect/window
```

It should not absorb:

- context-composition algorithms;
- memory or summary selection;
- agentic posting;
- inbox delivery;
- shell mounting;
- broad defaults;
- provider/model routing policy.

If a near-term implementation must use an app-service bridge before the plugin
runtime can host the behavior, the ADR should label that bridge temporary and
show the plugin-shaped contract it is preserving.

## Future Context Composition Boundary

The next context-composition design should be plugin-owned or plugin-shaped.

Minimum constraints:

- physically bounded message reads;
- explicit content reveal;
- no fetch-all transcript assembly;
- no provider defaults;
- no memory/search/summaries unless accepted separately;
- provenance for what entered a model request;
- locality and external-egress awareness;
- no kernel-owned context composer.

The first context slice can still be small. For example, it may compose only
the latest bounded text messages. The important point is ownership: it should
not become a permanent kernel or shell algorithm.

## Architecture Guards To Add Later

When a later implementation turns ADR-095 into code or guards, tests should
guard against:

- `conversation_stage`, `context_compose`, or `infinite_conversation` modules
  under `branespace/kernel`;
- conversation transcript tables in migrations;
- HTTP/Web Shell mutation surfaces appearing without a separate ADR;
- top-level `plugins/` imports;
- source discovery importing runtime plugin code;
- context composition being added to local-main window readback;
- direct provider calls from conversation-stage code.

This draft does not add those guards yet.

## Non-Goals

This design does not add:

- implementation code;
- a plugin manifest;
- a final plugin id;
- runtime entrypoints;
- activation changes;
- new capability names;
- projection contracts;
- context composition;
- Web Shell behavior;
- HTTP routes;
- memory, summary, or search behavior;
- agentic engine integration;
- provider/model defaults;
- migrations.

## Proposed Next Step

After ADR-095 is reviewed and accepted, the next design should be a bounded
conversation context-composition ADR that follows this ownership split.
