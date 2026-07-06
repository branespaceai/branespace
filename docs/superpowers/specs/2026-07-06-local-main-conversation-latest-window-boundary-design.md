# Local Main Conversation And Latest Window Boundary Design

Date: 2026-07-06

## Status

Draft for review. Intended companion to proposed ADR-094.

## Target ADR

ADR-094: Local Main Conversation And Latest Window Boundary

## Goal

Define the first substrate boundary for the local main or infinite
conversation.

The design answers:

```text
How can branespace identify the local node's standing conversation and open it
efficiently without turning it into UI state, a transcript table, or prompt
context policy?
```

The answer is:

```text
normal core.conversation brane
-> durable local-main designation relation
-> trusted local lazy ensure
-> bounded latest and older-before windows over relation_adjacency
```

## Current State

The repository currently has:

- `core.conversation` and `core.message` branes;
- `core.conversation.has_message`;
- `core.message.has_content_object`;
- `core.message.content.v1`;
- trusted local conversation create and append commands;
- read-only conversation and message inspection;
- bounded forward conversation windows through `relation_adjacency`;
- trusted local conversation model turns;
- metadata-only model turn provenance inspection.

The repository does not have:

- a designated main or infinite conversation;
- a latest-window read for opening a long conversation;
- older-before scrollback windows;
- conversation deletion;
- message deletion;
- context composition;
- current UI selection;
- agent inbox behavior;
- HTTP or Web Shell conversation behavior.

## Recommended Design

Use a dedicated source-contract relation type:

```text
core.conversations.local_main_conversation
```

with participants:

```text
role=scope,        target_type=plugin, target_id=ai.branespace.core.conversations
role=conversation, target_type=brane,  target_id=<core.conversation-id>
```

The designated target remains a normal `core.conversation` brane. The
designation means the conversation is the local node's standing primary
interaction stage. It does not mean current UI selection, default model
context, global identity, inbox, sync object, or only conversation.

The first behavior should be trusted local only:

```text
ensure local main conversation
inspect local main conversation
fetch latest N messages
fetch older N messages before a cursor
```

The first implementation plan can choose the exact CLI shape, but the
behavior should remain small and transport-neutral in app services.

## Design Options

### Option A: Setting Pointer

Rejected. A setting such as `main_conversation_id` is easy, but it hides a
semantic relation outside the brane graph.

### Option B: Special Brane Type

Rejected. `core.main_conversation` or similar would split conversation
identity before there is evidence that the main conversation needs a different
brane type.

### Option C: Dedicated Relation Type

Recommended. It is graph-native and keeps the main conversation a normal
conversation with an additional durable designation.

### Option D: Create During Init

Rejected. `branespace init` should remain feature-neutral. The main
conversation should be created lazily by an explicit trusted local command.

## Trusted Local Ensure

The future command may be named:

```text
branespace conversations main ensure
```

It should:

- require trusted local command origin;
- require an initialized database;
- require the source-only core conversations contract;
- require the new local-main relation type declaration;
- create no graph facts when a valid main designation already exists;
- create one conversation and one designation relation when none exists;
- return bounded diagnostics for malformed, missing-target, wrong-type, or
  duplicate designations.

The operation should not:

- run during `branespace init`;
- auto-repair graph drift;
- auto-select among duplicates;
- delete or rewrite relations;
- add a uniqueness table;
- create messages.

The first implementation can use one SQLite write transaction for normal
trusted local ensure behavior. It should not pretend this creates a permanent
schema-level singleton. If duplicates exist anyway, the operation reports
`ambiguous_main_conversation`.

## Drift States

The first implementation should report explicit states:

```text
missing
created
found
designation_invalid
designation_target_missing
designation_target_wrong_type
ambiguous_main_conversation
database_missing
source_contract_unavailable
```

Exact DTO names can differ, but the states should be bounded and should not
include raw SQL errors, stack traces, payloads, message text, or object bytes.

## Latest Window

The latest window opens the local main conversation by physically fetching
only the newest bounded message membership rows.

Conceptual query shape:

```text
WHERE anchor_target_type = 'brane'
  AND anchor_target_id = <main-conversation-id>
  AND relation_type = 'core.conversation.has_message'
ORDER BY source_event_sequence DESC, relation_id DESC
LIMIT <limit + 1>
```

The extra row determines whether older messages exist. The returned result
should be sorted oldest to newest for display and downstream callers.

Default output is metadata-only. Explicit content reveal may reuse the
existing `core.message.content.v1` read behavior.

## Older-Before Window

The older-before window supports Slack-like scrollback without offsets.

Conceptual query shape:

```text
WHERE anchor_target_type = 'brane'
  AND anchor_target_id = <main-conversation-id>
  AND relation_type = 'core.conversation.has_message'
  AND source_event_sequence < <before_cursor>
ORDER BY source_event_sequence DESC, relation_id DESC
LIMIT <limit + 1>
```

`before_cursor` is exclusive and represents the oldest currently loaded
message membership cursor. The returned rows should be sorted oldest to
newest before returning to the caller.

Offset pagination is rejected.

## Cursor Shape

Use relation source event sequence as the first cursor. It is already the
cursor used by ADR-091 forward windows.

Results should expose enough bounded metadata for future UI scrollback:

```text
conversation_id
mode
limit
returned_count
oldest_cursor
newest_cursor
has_older
include_content
messages[]
```

`messages[]` should preserve the existing metadata-first message window shape:

```text
membership relation id
membership source event id
membership source event sequence
message id
content object metadata
optional text blocks only when explicitly revealed
```

## Performance Requirements

The future implementation must prove:

- latest reads do not fetch all messages;
- older-before reads do not fetch all messages;
- all windows use bounded positive limits with a maximum cap;
- no offset pagination is added;
- no event-ledger scan is used for normal windows;
- no conversation-specific transcript table is added;
- default reads do not decode content object bytes;
- query plans use an appropriate `relation_adjacency` index.

If SQLite needs an additional descending-friendly index, it should be a
generic relation-adjacency index. It should not be named or shaped as a
conversation transcript projection.

## Traditional Conversations

Traditional conversations remain ordinary `core.conversation` branes. The
system must continue to support ad-hoc conversations alongside the local main
conversation.

ADR-094 does not implement deletion. It establishes only this future policy:

```text
ordinary conversation deletion must not delete the designated local main
conversation through the ordinary deletion path
```

Messages inside the local main conversation may later be deleted or tombstoned
if a separate message lifecycle ADR accepts those semantics.

## Context Composition

Context composition is intentionally out of scope.

The local main conversation may eventually need context built from:

- latest messages;
- key historical facts;
- memory projections;
- semantic retrieval;
- summaries;
- compacted state;
- provider-specific context windows;
- agentic planning context.

ADR-094 accepts none of that. Latest and older-before windows are readback and
future UI substrate, not prompt assembly policy.

## App-Service Shape

A later implementation should prefer a small conversation app-service module,
for example:

```text
branespace/app/services/conversations/main_conversation.py
```

Potential operations:

```text
ensure_local_main_conversation(...)
inspect_local_main_conversation(...)
read_local_main_conversation_latest_window(...)
read_local_main_conversation_older_window(...)
```

The module may compose generic brane, relation, event, and relation-adjacency
data-layer reads/writes through existing service patterns. It must not put
main conversation behavior into the kernel.

## CLI Shape

Exact names can be finalized in the plan. A reasonable first shape:

```text
branespace conversations main ensure
branespace conversations main inspect
branespace conversations main window --latest
branespace conversations main window --older-before <cursor>
```

The commands should output compact metadata JSON and should not expose message
content unless an explicit existing-style content reveal flag is supplied.

## Architecture Guards

Tests should guard that ADR-094 adds no:

- HTTP routes;
- Web Shell behavior;
- conversation transcript table;
- context composition;
- memory, embeddings, or search;
- provider/model defaults;
- deletion behavior;
- background worker;
- top-level plugin imports;
- plugin runtime loading.

The source-only `plugins/core.conversations/plugin.json` manifest should
remain inert and should add only the new relation type declaration.

## Non-Goals

This design does not add:

- implementation code;
- HTTP or Web Shell behavior;
- current UI selection;
- ordinary conversation deletion;
- message deletion;
- edits or redactions;
- roles, authorship, participants, or unread state;
- model context composition;
- prompt assembly;
- memory extraction;
- semantic search or embeddings;
- summaries or compaction;
- agent inbox behavior;
- autonomous agent posting;
- project grouping;
- sync, device mesh, or global braneID;
- marketplace or cloud behavior.

## Implementation Notes For Later Plan

The likely implementation sequence is:

1. Add the source-only relation type declaration and constants.
2. Add generic relation-adjacency descending/before read support with tests and
   query-plan checks.
3. Add app-service DTOs and ensure/inspect/window operations.
4. Add trusted local CLI JSON commands.
5. Add architecture guards and long-conversation synthetic tests.

The implementation should use TDD and remain Subagent-Driven if requested.
