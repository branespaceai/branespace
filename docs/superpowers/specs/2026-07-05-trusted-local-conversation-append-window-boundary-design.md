# Trusted Local Conversation Append And Window Boundary Design

Date: 2026-07-05

## Status

Draft for review.

## Target ADR

Future ADR-091: Trusted Local Conversation Append, Relation Adjacency Cursor,
And Window Boundary

## Goal

Define the next conversation substrate boundary before model turn execution,
Web Shell conversation views, HTTP conversation reads, memory projection,
semantic search, or main/infinite conversation semantics.

The design answers one question:

```text
How can branespace append messages to an existing conversation and fetch
bounded conversation windows when one local node may eventually contain
thousands of conversations and millions of messages?
```

The answer is:

```text
durable brane/relation truth
-> trusted local append of message graph facts
-> derived generic relation-adjacency cursor index
-> bounded conversation message windows
```

The event ledger remains canonical truth. The event ledger must not become
the high-volume conversation window read path.

## Current State

The repository currently has:

- source-only `ai.branespace.core.conversations` manifest data;
- `core.conversation` and `core.message` brane type declarations;
- `core.conversation.has_message` and `core.message.has_content_object`
  relation type declarations;
- a closed canonical `core.message.content.v1` object envelope with text
  blocks only;
- a trusted local CLI command that creates one conversation, one message, one
  text content object, and the accepted relations;
- trusted local read queries for listing conversations, inspecting a
  conversation, and inspecting a message;
- default metadata-only message reads with explicit content reveal;
- generic SQLite tables for events, branes, relations, and relation
  participants;
- an append-only event sequence column;
- generic relation participant indexes.

The repository does not have:

- appending a message to an existing conversation;
- bounded conversation message windows;
- cursor pagination for conversation messages;
- relation-adjacency projections;
- conversation-specific timeline tables;
- message ordering, authorship, threading, deletion, or edit semantics;
- model-response-to-message behavior;
- main, infinite, active, current, inbox, or project conversation semantics;
- HTTP or Web Shell conversation behavior.

## Scale Assumptions

ADR-091 should treat the following as normal future local-node pressure, not
as exceptional scale:

- thousands of conversations;
- thousands of messages in one conversation;
- millions of messages across the local node;
- ongoing writes to the event ledger from many subsystems;
- many read surfaces needing bounded graph neighborhoods;
- high-degree branes whose relation neighborhoods must be traversed without
  full-table scans or offset pagination.

The first implementation may remain small, but it must not choose a shape that
is known to become structurally wrong at this scale.

## Recommended Design

Accept a trusted local append and window boundary with a generic derived
relation-adjacency projection.

The append path creates the same truth facts already accepted by ADR-088 and
ADR-089:

```text
existing core.conversation brane
-> new core.message brane
-> new core.message.content.v1 object
-> new core.conversation.has_message relation
-> new core.message.has_content_object relation
```

The window path fetches bounded message memberships for one conversation using
an adjacency cursor:

```text
conversation brane id
relation type: core.conversation.has_message
after cursor: relation source event sequence
limit: bounded positive integer
```

The relation source event sequence is a durable cursor for append traversal.
It is not final message ordering semantics, chat timeline semantics, author
ordering, thread position, edit order, or UI sort policy.

The first serious read path should not page by scanning the event ledger. It
should page by a derived relation-adjacency projection keyed by target,
relation type, and relation source event sequence.

## Design Options

### Option A: Generic Relation Reads With Event Cursor Only

Append messages to existing conversations and add cursor-window reads by
joining generic relation participant rows to relations and events.

This keeps code small, but it risks making the event ledger and generic joins
the default high-volume read path. It may be acceptable as a proof path, but
it is not the right serious direction for millions of messages.

### Option B: Generic Relation-Adjacency Projection

Append durable truth through events, branes, and relations, then maintain a
small derived adjacency projection for relation traversal.

Recommended. This keeps the projection generic and graph-shaped while making
conversation windows efficient. The projection is not a conversation table,
not a transcript table, and not semantic truth.

### Option C: Conversation Timeline Projection

Add a conversation-specific table such as:

```text
conversation_messages(conversation_id, message_id, position, ...)
```

Rejected for this step. It would make unresolved conversation timeline,
authorship, deletion, edit, compaction, and UI semantics look accepted. A
conversation-specific projection may become useful later, but ADR-091 only
needs efficient traversal of accepted relation facts.

### Option D: Model Turn Execution Now

Create a user message, invoke a model, persist an assistant message, and add
windowed reads in one slice.

Rejected for this step. It combines append, read scaling, model invocation,
assistant output persistence, provenance, and partial failure behavior before
the append/window boundary is explicit.

## Relation Adjacency Projection

The projection should be generic enough to serve future high-degree brane
neighborhood reads, not only conversations.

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

The optimized query shape is:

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

The projection may be maintained synchronously in the same transaction as
relation creation for the first implementation. A later projection repair or
rebuild path can be designed separately if needed.

The first implementation may expose only conversation membership windows as a
consumer of the projection, but the projection shape should not encode
conversation-specific table or column names. It should remain a generic
relation traversal aid.

## Projection Discipline

The relation-adjacency projection is derived and rebuildable.

It must not:

- own semantic truth;
- replace relation events;
- replace the `relations` table;
- become a chat transcript table;
- store message content text;
- store object bytes;
- store provider request or response payloads;
- grant authority;
- define authorship, ordering, threading, deletion, edits, compaction, or
  current conversation state.

It may store enough relation-derived metadata to avoid repeated high-volume
joins and ledger scans.

If a projection row is missing or corrupt, the durable truth remains the event,
brane, relation, and relation participant graph. Repair and rebuild behavior
is outside this ADR unless the first implementation needs a minimal test-only
helper.

## Cursor Contract

The first cursor should be an integer event sequence from the relation source
event.

Rules:

1. `after_cursor` means strictly greater than the supplied sequence.
2. Missing cursor means start from the beginning of the append traversal.
3. `next_cursor` is the largest returned relation source event sequence.
4. If fewer than `limit` entries are returned, `has_more` is false.
5. Offset pagination is rejected.
6. Cursor values are traversal cursors only. They are not user-visible message
   positions and not final timeline semantics.

Reverse windows, before cursors, centered windows, and timeline jumps are
deferred until the first forward cursor path is proven.

## Trusted Local Append

The first append path should accept:

```text
conversation id
text content
optional actor id
trusted local command origin
```

It should validate:

- the command origin is trusted local CLI;
- the database already exists and is initialized;
- the core conversations source contract is available;
- the target brane exists;
- the target brane type is `core.conversation`;
- the text is valid for `core.message.content.v1`.

It should write:

- one content-addressed object with canonical `core.message.content.v1` bytes;
- one `core.message` brane;
- one `core.conversation.has_message` relation;
- one `core.message.has_content_object` relation;
- derived relation-adjacency rows needed for window traversal.

It should not create a new conversation unless a separate command explicitly
does that. The existing create-one-conversation-and-message command may remain
as a diagnostic bootstrap command or may later be reshaped, but ADR-091 should
not make single-message conversation creation the only path.

Because object-store writes are outside the SQLite transaction, a graph or
projection failure after the content-addressed object write may leave an
unreferenced object. That residual object is not conversation truth and should
be ignored by conversation reads unless a valid graph relation references it.
Cleanup behavior is outside ADR-091.

## Window Query

The first window query should accept:

```text
conversation id
limit
after cursor
include content flag
```

Default output is metadata-only:

- app home;
- database diagnostic state;
- conversation id;
- conversation brane metadata;
- limit;
- after cursor;
- returned count;
- next cursor;
- has more;
- message ids;
- membership relation ids;
- membership relation source event ids;
- membership relation source event sequences;
- content object ids and bounded content states.

With explicit content reveal, the query may include text blocks from valid
`core.message.content.v1` objects. Invalid objects, invalid envelopes, and
unsupported schemas must not echo raw bytes or message text.

## Data Flow

Append flow:

```text
trusted local command
-> command policy
-> initialized database check
-> source contract check
-> target conversation brane check
-> content object write
-> brane and relation transaction
-> relation-adjacency projection write
-> bounded JSON result
```

Window flow:

```text
trusted local query
-> initialized database check
-> conversation brane check
-> relation-adjacency cursor query
-> optional message/content object metadata inspection
-> optional explicit content reveal
-> bounded JSON result
```

The read path must not initialize a missing home or database. The append path
must not write objects until command, database, source contract, and target
conversation checks pass.

## Performance Rules

1. Conversation windows must be bounded by a validated positive limit.
2. The default limit should be modest.
3. The maximum limit should be capped.
4. Offset pagination is rejected.
5. Event ledger scans are rejected for high-volume conversation windows.
6. Full conversation sorting is rejected for normal window reads.
7. Content bytes are not read unless explicit content reveal is requested.
8. The implementation should include a synthetic long-conversation test large
   enough to catch accidental unbounded reads or full-window decoding.
9. Query code should be written so `EXPLAIN QUERY PLAN` can be inspected
   during review if performance is in doubt.

## Boundary Rules

1. Durable truth remains events, branes, relations, relation participants, and
   object-store objects.
2. The relation-adjacency projection is derived, generic, and non-authoritative.
3. Message append does not define authorship beyond optional event actor id.
4. Cursor traversal order does not define final message order semantics.
5. Window reads do not grant authority.
6. Window reads do not call model providers or capability providers.
7. Append and window behavior remain trusted local only in this ADR.
8. No HTTP routes or Web Shell behavior are added.
9. No model-response persistence is added.
10. No assistant, agent, memory, embedding, search, artifact attachment,
    channel, inbox, main conversation, infinite conversation, or project
    conversation behavior is added.

## Error Handling

Errors should be bounded and deterministic:

- missing database: report initialized-home requirement or `database missing`
  depending on command/query context;
- missing source contract during append: report source contract unavailable;
- missing conversation brane: report conversation not found;
- wrong brane type: report type mismatch;
- invalid cursor: report cursor invalid;
- invalid limit: report limit invalid;
- malformed relation-adjacency row: report relation invalid without raw row
  payload;
- missing content object: report content unavailable;
- corrupt object: report content integrity error;
- invalid content envelope during explicit reveal: report content invalid.

No error should include message text, object bytes, provider text, stack
traces, secret refs, secret values, or local credential paths.

## Testing Expectations

A later implementation plan should cover:

- append rejects missing database before object writes;
- append rejects missing or wrong-type conversation brane;
- append writes one message brane, one content object, and the accepted
  relations for an existing conversation;
- append maintains relation-adjacency projection rows in the same transaction
  as relation truth;
- projection rows are generic and relation-derived;
- window query returns the first bounded page by cursor;
- window query returns the next bounded page by `after_cursor`;
- cursor pagination uses strict greater-than semantics;
- offset pagination is absent;
- metadata-only windows do not read or decode object bytes;
- explicit content reveal returns valid text blocks only;
- invalid content reveal errors do not echo raw bytes or text;
- synthetic long-conversation window tests do not fetch all messages;
- architecture guards keep append/window behavior out of HTTP, Web Shell,
  model provider runtime, plugin runtime imports, memory, search, and
  artifact behavior;
- architecture guards prevent conversation-specific transcript tables unless
  a later ADR accepts them.

Likely verification:

```text
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python -m ruff check .
.venv/bin/python -m ruff format --check .
git diff --check
```

## Non-Goals

ADR-091 should not add:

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
- file/image/audio/video message blocks;
- main or infinite conversation bootstrapping;
- inbox behavior;
- project conversation grouping;
- HTTP routes;
- Web Shell conversation UI;
- background workers;
- projection repair UI;
- distributed sync behavior.

## Recommended Next Step After Approval

After this design is reviewed and accepted, draft ADR-091 with the same
boundary. Then write a focused implementation plan that starts with tests for
append-to-existing-conversation and cursor-window reads before adding the
relation-adjacency projection implementation.
