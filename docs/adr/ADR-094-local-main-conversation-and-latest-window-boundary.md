# ADR-094: Local Main Conversation And Latest Window Boundary

Date: 2026-07-06

## Status

Accepted

Order clarification, 2026-07-10: `latest`, `older`, `oldest`, and `newest` in
this ADR refer only to relation append/ingestion sequence. They do not assert
semantic occurrence chronology, which remains deferred.

## Context

ADR-088 accepted the first conversation and message vocabulary:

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

ADR-090 and ADR-091 accepted trusted local conversation reads, append, and
bounded cursor windows over the generic `relation_adjacency` projection.
ADR-092 and ADR-093 then connected trusted local conversation messages to
capability-backed model turns and metadata-only provenance inspection.

The repository can now create normal conversations, append messages, fetch
bounded forward windows, run a real local model turn, and inspect provenance.
It still has no accepted concept for the founder's main or infinite
conversation: the long-lived standing interaction stage that users can return
to by default and that may eventually serve as a primary AI operating space.

The product must support both:

- traditional conversations that users can create ad hoc and later manage;
- one local main or infinite conversation that grows over time and is not
  removed by ordinary future conversation deletion.

The hard scaling requirement is physical bounded reads. Opening the infinite
conversation must fetch only the latest `N` message membership edges from the
database. It must not fetch all messages and trim in application code.

## Problem Statement

branespace needs a durable way to identify the local node's standing main
conversation and a physically bounded way to open and scroll it before any
Web Shell conversation plane depends on it.

The unsafe shortcut is treating the "main conversation" as frontend state:

```text
current_conversation_id = ...
```

That would confuse durable product identity with UI selection. The main
conversation is not merely the currently open tab or route.

Another unsafe shortcut is adding a transcript or main-conversation table:

```text
main_conversation_messages(...)
conversation_messages(...)
```

That would duplicate graph truth and make chat timeline semantics look more
accepted than they are. It would also put the pressure back onto a
conversation-specific projection before deletion, edit, compaction, roles,
and context semantics are designed.

The required shape is:

```text
normal core.conversation brane
-> durable local-main designation relation
-> latest and older-before windows over relation_adjacency
```

## Options Considered

### Option A: Setting Pointer

Store the main conversation id as a setting such as:

```text
core.conversations.main_conversation_id
```

This is rejected. It is simple, but it hides a meaningful semantic relation
outside the brane graph. The local main conversation is part of the shared
semantic space and should be inspectable as graph truth.

### Option B: Special Brane Type

Add a separate brane type such as:

```text
core.main_conversation
```

This is rejected. The main conversation is still a conversation. A separate
brane type would make lifecycle and query behavior diverge before the project
has evidence that it needs a different object identity.

### Option C: Dedicated Relation Type

Represent the designation with a source-contract relation type owned by
`ai.branespace.core.conversations`:

```text
core.conversations.local_main_conversation
```

This is the chosen option. It keeps the main conversation graph-native,
minimal, and compatible with ordinary conversation behavior.

### Option D: Create Main Conversation During Init

Create the main conversation automatically during `branespace init`.

This is rejected for this ADR. Initialization should remain a blank local-node
bootstrap path. Feature-level graph facts should be created lazily by an
explicit trusted local conversation command.

## Decision

Use Option C with lazy trusted local creation.

branespace accepts a local main conversation boundary:

> A local main conversation is a normal `core.conversation` brane designated
> by a durable `core.conversations.local_main_conversation` relation. It is
> the local node's standing primary interaction stage. It is not the current
> UI selection, not a global identity, not an inbox, not a default model
> context, not a sync object, and not a special brane type.

The first implementation should expose trusted local app-service and CLI
behavior only. It must not add HTTP routes, Web Shell behavior, context
composition, message deletion, conversation deletion, agent inbox behavior,
provider/model defaults, sync, memory, compaction, or background workers.

## Designation Relation

The relation type is:

```text
core.conversations.local_main_conversation
```

Expected participants:

```text
role=scope,        target_type=plugin, target_id=ai.branespace.core.conversations
role=conversation, target_type=brane,  target_id=<core.conversation-id>
```

The relation means:

```text
this core.conversation is the local node's standing main conversation
```

It does not mean:

- the conversation is currently open in a UI;
- the conversation is the selected tab or active route;
- all model calls should use it as context;
- agents may post to it;
- it is an inbox;
- it is synchronized across devices;
- it has a global braneID;
- it is the only conversation;
- it owns deletion, compaction, memory, summary, or search semantics.

The relation type should be declared by the source-only
`ai.branespace.core.conversations` manifest before runtime creates it.

## Lazy Ensure Command

The first trusted local command boundary may be:

```text
branespace conversations main ensure
```

The operation requires:

- trusted local command origin;
- initialized local database;
- available source-only `ai.branespace.core.conversations` contract declaring
  `core.conversation` and `core.conversations.local_main_conversation`;
- no HTTP or Web Shell authority.

Behavior:

1. If no local main designation exists, create one `core.conversation` brane
   and one `core.conversations.local_main_conversation` relation in one SQLite
   transaction.
2. If exactly one valid designation exists and points at an existing
   `core.conversation`, return that conversation.
3. If a designation points at a missing brane or a non-`core.conversation`
   brane, return a bounded diagnostic and do not create another main
   conversation.
4. If more than one valid designation exists, return
   `ambiguous_main_conversation` and do not choose one automatically.

The operation should be idempotent in the normal valid state. It is not a
repair command.

## Concurrency Boundary

The first implementation may perform the read-and-create sequence inside one
SQLite write transaction. That is sufficient for the trusted local command
slice, but ADR-094 does not require a dedicated uniqueness table or permanent
singleton projection.

If future concurrency or manual graph edits produce duplicate valid
designations, that state is handled by the strict drift diagnostics above:
return `ambiguous_main_conversation` and require explicit repair later.

## Strict Drift Diagnostics

Malformed or duplicated local-main graph facts are graph drift. The first
slice must not silently repair them.

The implementation must not:

- choose the earliest main relation;
- choose the latest main relation;
- create a replacement when a malformed designation already exists;
- delete, tombstone, or rewrite existing relations;
- add a dedicated uniqueness table just for main conversation selection.

Explicit repair can be designed later after relation lifecycle or recovery
semantics exist.

## Latest And Older-Before Windows

The local main conversation must be physically openable without scanning all
messages.

The first read boundary may support:

```text
branespace conversations main window --mode latest
branespace conversations main window --mode older-before --before-cursor <sequence>
```

Exact CLI names can change in the implementation plan, but the semantics are:

### Latest Window

Fetch the latest `N` membership edges for the local main conversation:

```text
WHERE anchor_target_type = 'brane'
  AND anchor_target_id = <main-conversation-id>
  AND relation_type = 'core.conversation.has_message'
ORDER BY source_event_sequence DESC, relation_id DESC
LIMIT <N + 1>
```

The extra row determines whether earlier-ingested membership edges exist.
Returned messages should be presented in append/ingestion display order,
earliest appended to latest appended. This is not a semantic chronology.

### Older-Before Window

Fetch the previous `N` membership edges earlier in append/ingestion order than
the caller's earliest loaded cursor:

```text
WHERE anchor_target_type = 'brane'
  AND anchor_target_id = <main-conversation-id>
  AND relation_type = 'core.conversation.has_message'
  AND source_event_sequence < <before_cursor>
ORDER BY source_event_sequence DESC, relation_id DESC
LIMIT <N + 1>
```

Returned messages should again be presented from earlier to later
append/ingestion sequence.

Cursor values are relation source event sequences. `before_cursor` is
exclusive. Offset pagination is rejected.

## Performance Rules

1. Latest and older-before reads must use bounded positive limits with a
   maximum cap.
2. Reads must physically fetch a bounded row set from SQLite. Fetch-all then
   trim is rejected.
3. Event ledger scans are rejected for normal main-conversation windows.
4. Full transcript materialization is rejected.
5. Offset pagination is rejected.
6. Default output remains metadata-first.
7. Content bytes are read only when explicit trusted local content reveal is
   requested.
8. Implementation should include synthetic long-conversation tests large
   enough to catch unbounded latest or older-before reads.
9. Query-plan tests or review should verify that the relation adjacency index
   shape supports the descending latest and older-before queries. If an extra
   index is needed, it should remain generic to `relation_adjacency`, not a
   conversation transcript table.

## Traditional Conversation Lifecycle

ADR-094 does not define ordinary conversation deletion. It only establishes a
future lifecycle rule:

> Ordinary future conversation-delete behavior must not delete the designated
> local main conversation through the same path used for ad hoc
> conversations.

Message deletion or tombstoning inside the local main conversation is allowed
as a future design direction, but it requires a separate message lifecycle
ADR.

## Context Composition Is Deferred

The hardest part of an infinite conversation is model context composition.
ADR-094 intentionally does not define it.

Future context composition may combine:

- latest `N` messages;
- key historical facts;
- compacted summaries;
- memory projections;
- semantic retrieval;
- model/provider-specific limits;
- agentic compaction.

None of that is accepted here. Latest and older-before windows are readback
and UI substrate, not prompt assembly policy.

## Non-Goals

ADR-094 does not add or accept:

- implementation code;
- HTTP routes;
- Web Shell behavior;
- current active conversation state;
- selected tab or route semantics;
- default provider or model selection;
- provider routing changes;
- model context composition;
- memory extraction;
- embeddings or semantic search;
- compaction or summarization;
- agent inbox behavior;
- autonomous agent posting;
- ordinary conversation deletion;
- message deletion, edits, tombstones, or redactions;
- project conversation grouping;
- sync, device mesh, global braneID, or organization identity;
- background workers;
- relation repair or recovery commands;
- conversation-specific transcript tables.

## Consequences

The project gains a precise substrate boundary for the founder's main or
infinite conversation idea without turning it into UI state or chat transcript
storage.

The next implementation plan should add the source contract relation type,
trusted local ensure behavior, read-only latest and older-before main windows,
architecture guards against HTTP/Web Shell/context drift, and performance
tests proving bounded relation-adjacency reads.
