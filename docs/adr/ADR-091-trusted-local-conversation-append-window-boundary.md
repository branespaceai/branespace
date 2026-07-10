# ADR-091: Trusted Local Conversation Append And Window Boundary

Date: 2026-07-05

## Status

Accepted

Order clarification, 2026-07-10: relation source-event sequence is
append/ingestion order only. It is a traversal cursor, not semantic occurrence
time or a final conversation chronology.

## Context

ADR-088 accepted conversation and message source vocabulary:

```text
core.conversation
core.message
core.conversation.has_message
core.message.has_content_object
```

ADR-089 accepted the first closed message content object envelope:

```text
core.message.content.v1
```

ADR-090 accepted trusted local read queries for existing conversation and
message graph facts. Those reads are metadata-first and reveal message text
only under explicit trusted local authority.

The repository now has a narrow conversation graph creation path and a narrow
readback path. The next product pressure is the real interaction stage:
conversations may be long-lived, may receive many user and assistant messages,
and may eventually act as inboxes or main/infinite conversations. Before any
model turn execution or Web Shell conversation UI depends on this graph,
branespace needs a scalable append and fetch boundary.

Scale must be treated seriously now. A local node may eventually contain:

- thousands of conversations;
- thousands of messages in one conversation;
- millions of messages across the node;
- many subsystems appending to the event ledger;
- many local read surfaces traversing high-degree brane neighborhoods.

The event ledger remains canonical truth, but it must not become the
high-volume read path for conversation windows.

## Problem Statement

The current trusted local command creates a new conversation with one message.
That is useful for proving vocabulary and object references, but it is not the
shape of a real conversation plane. branespace needs to append a message to an
existing conversation and fetch bounded windows from that conversation.

The unsafe shortcut is:

```text
conversation id
-> scan all relation/event facts
-> sort everything
-> return a full transcript
```

That shortcut would fail the long-conversation requirement and would put
unnecessary pressure on the event ledger. Another unsafe shortcut is adding a
conversation transcript table that treats messages as ordered text rows. That
would smuggle chat UI semantics, authorship, edits, deletion, compaction, and
timeline behavior into a boundary that only needs graph traversal.

The required shape is:

```text
durable brane/relation truth
-> trusted local append of message graph facts
-> derived generic relation-adjacency cursor index
-> bounded conversation message windows
```

## Options Considered

### Option A: Generic Relation Reads With Event Cursor Only

Append messages to existing conversations and add cursor-window reads by
joining generic relation participant rows to relations and events.

This is rejected as the serious first direction. It keeps code small, and it
may be acceptable as a proof path, but it risks normalizing event-ledger joins
as the high-volume conversation read path.

### Option B: Generic Relation-Adjacency Projection

Append durable truth through events, branes, and relations, then maintain a
small derived adjacency projection for relation traversal.

This is the chosen option. It keeps the optimization graph-shaped and generic
while making conversation message windows efficient. The projection is not a
conversation table, not a transcript table, and not semantic truth.

### Option C: Conversation Timeline Projection

Add a conversation-specific projection such as:

```text
conversation_messages(conversation_id, message_id, position, ...)
```

This is rejected for this ADR. A conversation-specific projection may become
useful later, but it would make unresolved timeline, authorship, deletion,
edit, compaction, and UI semantics look accepted.

### Option D: Model Turn Execution Now

Create a user message, invoke a model, persist an assistant message, and add
windowed reads in one slice.

This is rejected for this ADR. It would combine append semantics, read
scaling, model invocation, assistant-output persistence, provenance, and
partial-failure behavior before the append/window boundary is explicit.

## Decision

Use Option B.

branespace accepts a trusted local conversation append and window boundary:

> Messages may be appended to existing conversation branes through durable
> brane, relation, and object-store truth. Conversation windows are fetched by
> bounded cursor traversal over a derived generic relation-adjacency projection.
> The event ledger remains canonical truth, but it is not the high-volume
> conversation window read path.

ADR-091 accepts the relation-adjacency projection as a small derived substrate
projection. It does not add model turn execution, assistant response
persistence, HTTP routes, Web Shell behavior, memory, semantic search, message
authorship, deletion, edits, compaction, or main/infinite conversation
semantics.

## Relation Adjacency Projection

The projection is generic. It should support high-degree brane neighborhood
reads, not only conversations.

Conceptual fields:

```text
anchor_target_type
anchor_target_id
relation_type
source_event_sequence
relation_id
peer_role
peer_target_type
peer_target_id
relation_created_at
source_event_id
```

For a conversation membership relation:

```text
anchor_target_type = brane
anchor_target_id = <conversation-id>
relation_type = core.conversation.has_message
source_event_sequence = <sequence of relation source event>
peer_role = message
peer_target_type = brane
peer_target_id = <message-id>
```

The intended indexed query shape is:

```text
WHERE anchor_target_type = 'brane'
  AND anchor_target_id = <conversation-id>
  AND relation_type = 'core.conversation.has_message'
  AND source_event_sequence > <cursor>
ORDER BY source_event_sequence
LIMIT <n>
```

The expected index shape is:

```text
anchor_target_type,
anchor_target_id,
relation_type,
source_event_sequence,
relation_id
```

The first implementation may maintain the projection synchronously in the same
SQLite transaction as relation creation. Projection repair and rebuild
behavior can be designed later if needed.

## Projection Discipline

The relation-adjacency projection is derived and rebuildable.

It must not:

- own semantic truth;
- replace relation events;
- replace the `relations` table;
- become a chat transcript table;
- store message text;
- store object bytes;
- store provider request or response payloads;
- grant authority;
- define authorship, message ordering, threading, deletion, edits,
  compaction, current conversation state, or UI layout.

Durable truth remains:

```text
events
branes
relations
relation_participants
object-store objects
```

If a projection row is missing or corrupt, the durable graph remains
authoritative.

## Cursor Contract

The first cursor is the integer event sequence of the relation source event.
That sequence records when the relation entered this ledger. Imported,
backfilled, or repaired facts therefore sort by local ingestion, not by when
their represented message may have occurred elsewhere.

Rules:

1. `after_cursor` means strictly greater than the supplied sequence.
2. Missing cursor means start from the beginning of append traversal.
3. `next_cursor` is the largest returned relation source event sequence.
4. If fewer than `limit` entries are returned, `has_more` is false.
5. Offset pagination is rejected.
6. Cursor values are traversal cursors only.

The append/ingestion cursor does not define final message order semantics, chat timeline
semantics, author ordering, thread position, edit order, or UI sort policy.

Reverse windows, before cursors, centered windows, and timeline jumps are
deferred.

## Trusted Local Append

The first append path may accept:

```text
conversation id
text content
optional actor id
trusted local command origin
```

It should validate:

- command origin is trusted local CLI;
- database already exists and is initialized;
- core conversations source contract is available;
- target brane exists;
- target brane type is `core.conversation`;
- text is valid for `core.message.content.v1`.

It writes:

- one content-addressed object with canonical `core.message.content.v1` bytes;
- one `core.message` brane;
- one `core.conversation.has_message` relation;
- one `core.message.has_content_object` relation;
- derived relation-adjacency rows needed for window traversal.

Because object-store writes are outside the SQLite transaction, a graph or
projection failure after the content-addressed object write may leave an
unreferenced object. That object is not conversation truth and is ignored by
conversation reads unless a valid graph relation references it.

ADR-091 does not require creating a new conversation as part of append.
Creating conversations and appending messages may remain separate trusted
local operations.

## Window Query

The first window query may accept:

```text
conversation id
limit
after cursor
include content flag
```

Default output is metadata-only:

- conversation id;
- conversation brane metadata;
- limit;
- after cursor;
- returned count;
- next cursor;
- has more;
- message ids;
- membership relation ids;
- membership relation source event ids and sequences;
- content object ids and bounded content states.

With explicit content reveal, the query may include text blocks from valid
`core.message.content.v1` objects. Invalid objects, invalid envelopes, and
unsupported schemas must not echo raw bytes or message text.

## Performance Rules

1. Conversation windows must be bounded by a validated positive limit.
2. The default limit should be modest.
3. The maximum limit must be capped.
4. Offset pagination is rejected.
5. Event ledger scans are rejected for high-volume conversation windows.
6. Full conversation sorting is rejected for normal window reads.
7. Content bytes are not read unless explicit content reveal is requested.
8. Implementation should include a synthetic long-conversation test large
   enough to catch accidental unbounded reads or full-window decoding.
9. Query code should be written so `EXPLAIN QUERY PLAN` can be inspected
   during review if performance is in doubt.

## Boundary Rules

1. Append and window behavior remain trusted local only in this ADR.
2. Window reads are diagnostic and do not grant authority.
3. Window reads do not call model providers or capability providers.
4. Message append does not define authorship beyond optional event actor id.
5. Cursor traversal order does not define final message order semantics.
6. The projection remains generic and must not use conversation-specific
   transcript semantics.
7. No HTTP routes or Web Shell behavior are added.
8. No model-response persistence is added.
9. No assistant, agent, memory, embedding, search, artifact attachment,
   channel, inbox, main conversation, infinite conversation, or project
   conversation behavior is added.

## Non-Goals

ADR-091 does not add:

- model turn execution;
- assistant response persistence;
- model invocation provenance relations;
- prompt context selection;
- memory extraction;
- semantic search;
- vector indexes;
- embeddings;
- message authorship branes;
- message ordering beyond traversal cursor;
- edits;
- deletion;
- compaction;
- summarization;
- streaming;
- tool calls;
- file, image, audio, or video message blocks;
- main or infinite conversation bootstrapping;
- inbox behavior;
- project conversation grouping;
- HTTP routes;
- Web Shell conversation UI;
- background workers;
- projection repair UI;
- distributed sync behavior.

## Consequences

The project can add append-to-existing-conversation and bounded message-window
behavior without forcing transcript semantics into the substrate.

The accepted projection introduces one new derived index family, but it does
so for a generic graph traversal need rather than for conversation-specific
UI behavior. This keeps the event ledger canonical while protecting it from
high-volume window reads.

The next implementation plan should start with tests for append-to-existing
conversation and cursor-window reads, then add the relation-adjacency
projection required to make those reads scale.
