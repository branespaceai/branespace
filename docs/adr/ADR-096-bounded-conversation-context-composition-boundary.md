# ADR-096: Bounded Conversation Context Composition Boundary

Date: 2026-07-06

## Status

Accepted

Order clarification, 2026-07-10: context recency in this temporary selector is
relation append/ingestion recency only. It does not establish semantic message
occurrence time or final conversation ordering.

Implementation status: implemented as a trusted local read-only app-service
and CLI context preview. Context-backed model turns remain deferred.

## Context

ADR-091 accepted bounded conversation windows over the generic
`relation_adjacency` projection. ADR-092 accepted the first trusted local
conversation model turn, but that turn intentionally sends only the submitted
text as `model.infer` input. ADR-094 accepted a local main conversation with
bounded latest and older-before windows. ADR-095 then accepted that
conversation-stage behavior, including infinite-conversation algorithms and
context composition, must be plugin-owned or plugin-shaped behavior rather
than kernel business logic.

The current repository can now run a real model turn and can open a local main
conversation without fetching all messages. The missing piece is controlled
context composition: selecting which bounded prior conversation content may be
eligible for a future model request.

This is a high-risk boundary. Context composition decides which user data may
leave local durable storage and enter a model request. For cloud providers,
that can become external data egress. For local providers, it can still reveal
more private context than the user intended. It also creates performance risk
if long conversations are read as full transcripts.

The first accepted boundary must therefore be smaller than a chat runtime:

```text
existing conversation graph
-> physically bounded latest message selection
-> explicit content decoding budget
-> context packet metadata
-> optional trusted local reveal for inspection
```

It must not yet execute a provider call, modify `conversations model-turn`, add
roles, add prompts, use memory, or create a final infinite conversation
algorithm.

## Problem Statement

branespace needs a bounded way to compose conversation context before adding
local-main model turns, Web Shell conversation UX, agentic response loops, or
memory-backed context.

The unsafe shortcut is:

```text
conversation id
-> fetch all messages
-> concatenate text
-> call selected model
```

That fails the long-conversation requirement and makes context disclosure
invisible.

Another unsafe shortcut is:

```text
latest window readback
-> silently reuse displayed messages as prompt context
```

Readback is not prompt policy. A UI window, a diagnostic CLI window, and a
provider-bound context packet have different authority, privacy, and
provenance requirements.

The required first shape is:

```text
plugin-shaped context selection
-> bounded relation-adjacency read
-> valid text content only
-> whole-message budget discipline
-> metadata-first context packet
```

## Options Considered

### Option A: Full Transcript Context

Fetch every message in a conversation and build a prompt from the whole
transcript.

This is rejected. It does not scale and it collapses conversation readback
into provider-bound prompt policy.

### Option B: Extend `conversations model-turn` Immediately

Modify the existing trusted local model-turn command so it automatically sends
recent conversation history with every request.

This is rejected for this ADR. The existing model-turn provenance links only
the submitted and generated messages to the terminal model invocation event.
Adding hidden prior-message context would make the provider request contain
data not represented by accepted provenance. A context-backed model turn needs
a separate execution and provenance boundary.

### Option C: Read-Only Bounded Context Preview

Define a plugin-shaped, trusted local, read-only context composition boundary
that selects a bounded set of valid text message content and returns a
metadata-first context packet. It may reveal selected text only under an
explicit trusted local reveal flag. It does not call providers or mutate the
conversation graph.

This is the chosen option.

### Option D: Kernel Context Compiler

Add a generic kernel service that composes context for conversations, memory,
artifacts, agents, and provider calls.

This is rejected. Context composition is product and policy behavior. The
kernel may provide primitives and policy gates, but it must not own the
conversation-stage algorithm.

### Option E: Memory/Search Context Now

Add memory retrieval, summaries, embeddings, semantic search, or compaction as
part of the first context slice.

This is rejected. Those are later derived projections and algorithms. The
first boundary should prove the local graph, content reveal, and bounded
selection discipline before adding retrieval.

## Decision

Use Option C.

branespace accepts a bounded conversation context composition boundary:

> A trusted local operation may compose a metadata-first context packet from a
> physically bounded latest window of an existing conversation. The first
> packet may include only valid `core.message.content.v1` text blocks selected
> under explicit message-count and text-budget limits. It is read-only,
> plugin-shaped, and not a provider call. It must not become a kernel-owned
> context composer or a hidden extension of `conversations model-turn`.

This ADR does not require implementation. A later implementation may use a
narrow app-service and CLI bridge while the runtime conversation-stage plugin
surface is still maturing, but that bridge must be explicitly temporary and
must preserve the plugin-owned shape accepted by ADR-095.

## Context Packet

The first context packet is an ephemeral read result. It is not durable truth
and does not append events.

The packet should contain metadata such as:

- conversation id;
- selection mode;
- requested message limit;
- effective message limit;
- requested text budget;
- effective text budget;
- fetched message count;
- included message count;
- omitted message count;
- oldest and newest relation cursors among included messages;
- whether older messages exist;
- per-message selection state;
- optional text blocks only when explicit reveal is requested.

The packet does not define:

- a final prompt string;
- model-specific token accounting;
- message roles;
- assistant identity;
- authorship;
- system prompts;
- memory scope;
- conversation summary;
- semantic retrieval;
- provider routing;
- provider request schema changes.

## Selection Source

The first source is an existing `core.conversation` brane.

Selection uses the generic relation-adjacency latest-window shape:

```text
WHERE anchor_target_type = 'brane'
  AND anchor_target_id = <conversation-id>
  AND relation_type = 'core.conversation.has_message'
ORDER BY source_event_sequence DESC, relation_id DESC
LIMIT <message_limit + 1>
```

The extra row determines whether older messages exist. Selected messages are
reported oldest to newest after budget selection.

This ADR does not require using the local-main designation. The local main
conversation can be a caller-selected conversation id or a later plugin-stage
default. Context composition must not infer current UI state.

## Budget Discipline

The first slice should use deterministic structural budgets, not provider
token estimates:

```text
message_limit
text_character_budget
```

Rules:

1. Both budgets must be positive and capped.
2. The database read must be bounded by `message_limit + 1`.
3. Content bytes may be decoded only for the bounded candidate messages.
4. Only valid `core.message.content.v1` text blocks may enter the packet.
5. Message content should be included as whole messages in the first slice.
6. If adding a message would exceed the text budget, omit that message and
   record a bounded omission reason.
7. If the newest candidate message alone exceeds the budget, omit it and
   report that no text fit rather than silently truncating it.
8. Truncation, summarization, compression, and tokenization are deferred.

Whole-message selection is intentionally conservative. It avoids fabricating
partial messages and keeps provenance understandable.

## Ordering Rule

The context selector should preserve append/ingestion recency while returning
readable append order.

Implementation guidance:

1. Fetch the latest-ingested candidates first through relation adjacency.
2. Apply the text budget from later to earlier ingestion so recently appended
   context wins.
3. Return included messages from earlier to later append sequence.

This is context-selection policy, not a final conversation ordering contract.
It does not define occurrence chronology, edits, deletions, branches, or role
ordering.

## Content Reveal

Context composition necessarily inspects message content internally. Returning
that content to a surface is separate.

Default output should be metadata-first. It may include content object ids,
schema states, text lengths, and inclusion/omission reasons. It must not reveal
message text by default.

An explicit trusted local reveal flag may return the selected text blocks so
operators can verify what a future model call would see. Errors and omission
reasons must not echo message text or raw object bytes.

Sending a composed context packet to a model provider is not accepted here. A
future context-backed model-turn ADR must define provider egress authority and
durable provenance for all context that entered the request.

## Provenance Boundary

ADR-092 links submitted and generated messages to a terminal model invocation
event. That is not enough for context-backed requests.

This ADR therefore does not modify model-turn execution.

A future context-backed model-turn boundary must decide how to represent
context provenance, for example by:

- relating every included context message to the terminal model invocation
  event;
- creating a context packet object or brane and relating it to included
  messages and the invocation;
- recording a bounded context digest plus explicit selected message ids.

ADR-096 chooses none of those. It only establishes that hidden prior-message
context must not be sent to providers without accepted provenance.

## Plugin-Shaped Ownership

The first implementation may be a trusted local app-service bridge only
because the runtime conversation-stage plugin command surface does not yet
exist.

The bridge must be shaped as future plugin behavior:

- no kernel imports of app, data layer, surfaces, shell, or plugins;
- no direct imports from top-level `plugins/`;
- no runtime import of `ai.branespace.core.conversations`;
- no provider calls;
- no model defaults;
- no Web Shell state;
- no source-discovery side effects.

A future first-party conversation stage plugin may own the final context
composition policy. Third-party plugins may later contribute alternate context
selection, summarization, memory, retrieval, or rendering strategies through
accepted contracts.

## Non-Goals

ADR-096 does not add or accept:

- implementation code;
- plugin manifests;
- a final conversation-stage plugin id;
- runtime entrypoints;
- capability names;
- projection contracts;
- provider calls;
- changes to `conversations model-turn`;
- context-backed model execution;
- prompt templates;
- system prompts;
- assistant identity;
- message roles;
- authorship;
- memory retrieval;
- summaries or compaction;
- embeddings or semantic search;
- token estimation;
- truncation;
- message deletion or edit semantics;
- inbox behavior;
- autonomous agent posting;
- HTTP routes;
- Web Shell behavior;
- provider/model defaults;
- migrations;
- background workers.

## Consequences

The project gains a narrow, reviewable boundary for the first context
composition work without turning the kernel, Web Shell, or existing model-turn
command into a chat runtime.

The next implementation plan should start with a read-only trusted local
context preview. A later ADR should define context-backed model turns and
durable context provenance before any selected prior messages are sent to a
provider.
