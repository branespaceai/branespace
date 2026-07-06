# Bounded Conversation Context Composition Boundary Design

Date: 2026-07-06

## Status

Accepted as design. Intended companion to ADR-096.

Implementation status: implemented as a trusted local read-only context
preview. Provider execution and durable context provenance remain deferred.

## Target ADR

ADR-096: Bounded Conversation Context Composition Boundary

## Goal

Define the smallest safe context-composition boundary before local-main model
turns or conversation-stage UX use prior messages as model input.

The design answers one question:

```text
How can branespace select prior conversation context without fetching a full
transcript, leaking content by default, or making the kernel own prompt policy?
```

The answer is:

```text
trusted local read-only context preview
-> bounded latest relation-adjacency read
-> valid text content only
-> explicit structural budgets
-> metadata-first context packet
```

## Current State

The repository currently has:

- `core.conversation` and `core.message` branes;
- `core.conversation.has_message`;
- `core.message.has_content_object`;
- `core.message.content.v1`;
- bounded conversation windows through generic relation adjacency;
- trusted local `conversations model-turn`;
- model-turn provenance relations;
- local-main designation and latest/older-before windows;
- ADR-095 ownership rule that conversation-stage algorithms are plugin-owned
  or plugin-shaped.

The repository does not have:

- context composition;
- prior-message prompt assembly;
- context-backed model turns;
- durable context provenance;
- roles or assistant identity;
- memory retrieval;
- summaries or compaction;
- semantic search;
- Web Shell conversation UX.

## Recommended Design

Accept a read-only bounded context preview boundary first.

The first operation should target an explicit conversation id and return a
context packet. It should not call a model provider and should not mutate the
conversation graph.

Inputs:

```text
conversation_id
message_limit
text_character_budget
trusted local command origin
optional reveal_selected_text flag
```

Output:

```text
conversation id
selection mode
effective limits
included/omitted counts
oldest/newest included cursors
has_older
per-message inclusion metadata
optional selected text blocks
```

This is a context selection packet, not a final prompt string.

## Design Options

### Option A: Full Transcript Prompt

Rejected. It cannot scale to long or infinite conversations and makes prompt
policy invisible.

### Option B: Hidden History In Existing Model Turn

Rejected. `conversations model-turn` currently records provenance for the
submitted and generated messages only. Hidden prior-message context would
violate that provenance boundary.

### Option C: Read-Only Bounded Context Preview

Recommended. It lets the project validate selection, budgets, content reveal,
and performance before provider execution.

### Option D: Kernel Context Compiler

Rejected. ADR-095 says conversation-stage algorithms must not become kernel
business logic.

### Option E: Memory/Search Context Now

Rejected. Memory, summaries, embeddings, and semantic retrieval are future
derived projections and need separate boundaries.

## Selection Algorithm

Use the generic relation-adjacency latest-window query shape:

```text
WHERE anchor_target_type = 'brane'
  AND anchor_target_id = <conversation-id>
  AND relation_type = 'core.conversation.has_message'
ORDER BY source_event_sequence DESC, relation_id DESC
LIMIT <message_limit + 1>
```

Then:

1. Use the extra row to calculate `has_older`.
2. Decode content only for the bounded candidate messages.
3. Accept only valid `core.message.content.v1` text blocks.
4. Apply text budget from newest to oldest.
5. Keep only whole messages in the first slice.
6. Return included messages oldest to newest.

## Budget Rules

The first slice should avoid tokenization and provider-specific context
windows. Use:

```text
message_limit
text_character_budget
```

Both limits must be positive and capped.

No truncation in the first slice. If a message does not fit, omit the whole
message and report a bounded omission reason. This keeps context selection
auditable and avoids fabricating partial messages.

## Content Reveal

The context preview must read selected message content internally to calculate
budget and packet eligibility.

Default returned output remains metadata-first:

- message id;
- membership relation id;
- source event sequence;
- content object id;
- content schema state;
- text block count;
- text character count;
- inclusion or omission reason.

Selected text blocks may be returned only under an explicit trusted local
reveal flag. Errors and omission reasons must not echo text or object bytes.

## Provenance Boundary

This design intentionally does not change model execution.

Before context is sent to a provider, a later ADR must define durable
provenance for all included prior messages or for a context packet object.
Possible designs include per-message invocation relations, a context object,
or a digest-plus-selected-message-id record. This design chooses none of those.

## Plugin-Shaped Host Bridge

A near-term implementation may live under app services as a trusted local
bridge, but only as an interim shape. It should be designed as behavior a
future conversation-stage plugin can own.

It must not:

- add kernel context-composition services;
- import top-level `plugins/`;
- runtime-load source-only conversation manifests;
- call model providers;
- create HTTP or Web Shell surfaces;
- introduce provider/model defaults;
- add migrations or transcript tables.

## Testing Shape For Later Implementation

Implementation tests should prove:

- full transcripts are not fetched;
- database reads are bounded by `message_limit + 1`;
- content decoding happens only for bounded candidates;
- budget selection favors newest messages while returning chronological order;
- over-budget messages are omitted whole;
- invalid content objects are reported without leaking bytes;
- default output is metadata-only;
- explicit reveal returns selected text only;
- no provider call happens;
- no graph mutation happens;
- no kernel, HTTP, Web Shell, or plugin-import drift appears.

## Non-Goals

This design does not add:

- implementation code;
- plugin manifests;
- final plugin id;
- runtime entrypoints;
- capability contracts;
- provider calls;
- model-turn changes;
- final prompt formatting;
- roles or assistant identity;
- memory, summaries, or search;
- token estimation;
- truncation;
- Web Shell behavior;
- HTTP routes;
- migrations.

## Next Step

With ADR-096 accepted, the implementation plan should target a read-only
trusted local context preview before any context-backed model turn.
