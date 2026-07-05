# Trusted Local Conversation Read Query Boundary Design

Date: 2026-07-05

## Status

Accepted as design. Intended companion to a future ADR.

## Target ADR

Future ADR-090: Trusted Local Conversation Read Query Boundary

## Goal

Define the smallest trusted local read boundary for existing conversation and
message graphs before any conversation turn execution, Web Shell conversation
plane, HTTP read surface, message ordering contract, memory projection, or
conversation timeline projection.

The design answers one question:

```text
How can branespace inspect the first durable conversation/message graph without
turning reads into chat transcript behavior or accidentally revealing message
content?
```

The answer is a metadata-first trusted local query path over the existing
generic brane, relation, and object-store substrate. Message text is revealed
only when explicitly requested by trusted local authority.

## Current State

The repository currently has:

- source-only `ai.branespace.core.conversations` manifest data;
- `core.conversation` and `core.message` brane type declarations;
- `core.conversation.has_message` and `core.message.has_content_object`
  relation type declarations;
- a closed canonical `core.message.content.v1` object envelope with text
  blocks only;
- a trusted local CLI command that creates one conversation brane, one message
  brane, one message content object, and the two accepted relations;
- generic brane and relation durable creation events;
- generic read-only brane, relation, event, and object inspection helpers;
- architecture guards that keep conversation graph creation out of HTTP, Web
  Shell, plugin runtime imports, providers, memory, artifacts, and migrations.

The repository does not have:

- trusted local conversation read commands;
- conversation-specific projection tables;
- conversation-specific migrations;
- HTTP or Web Shell conversation reads;
- message ordering, threading, pagination, deletion, or edit semantics;
- message authorship or participant identity relations;
- main or infinite conversation bootstrapping;
- model-response-to-message behavior;
- memory extraction, embeddings, semantic search, or artifact attachment
  behavior.

## Recommended Design

Accept a trusted local read/query boundary only.

The first query path should inspect existing graph facts shaped by:

```text
core.conversation
core.message
core.conversation.has_message
core.message.has_content_object
core.message.content.v1
```

It should not create new facts. Reads must not append events, create branes,
create relations, write objects, initialize homes, run providers, load plugin
runtime code, or call HTTP/Web Shell behavior.

Default output is metadata only:

- application home;
- query name or query kind;
- conversation id;
- message id;
- brane type;
- brane source event id;
- brane creation timestamp;
- relation ids;
- relation source event ids;
- content object ids;
- content object sizes when inspectable;
- bounded content diagnostic state.

Message text is returned only when an explicit trusted local read asks for it,
for example through a CLI flag such as:

```text
--include-content
```

This keeps content disclosure deliberate while still making local inspection
usable.

## Design Options

### Option A: Metadata-First Trusted Local Reads

Add only app-service and CLI read queries for existing conversation graphs.
Return graph metadata by default and reveal text only with an explicit trusted
local flag.

Recommended. This matches the previous creation-output discipline, gives
developers a real inspection path, and avoids turning branespace into a
transcript renderer before ordering, authorship, and shell behavior are
accepted.

### Option B: Conversation Timeline Projection Now

Add a derived projection for listing conversations and messages as a timeline.

Rejected for this step. A projection will probably be useful later, but the
project has not accepted message ordering, main/infinite conversation behavior,
pagination windows, deletion, edits, or compaction. Adding a projection now
would make those unresolved rules look real.

### Option C: Local Conversation Turn Execution Now

Create a user message, invoke a model provider, persist an assistant message,
and add readback behavior in one slice.

Rejected for this step. The product loop matters, but it would combine graph
creation, model invocation, assistant-message persistence, provenance, content
readback, and error handling before the read boundary is explicit.

## Query Shape

The first implementation plan may choose exact command names, but the intended
surface is:

```text
branespace conversations list
branespace conversations inspect <conversation-id>
branespace conversations messages inspect <message-id>
branespace conversations messages inspect <message-id> --include-content
```

These names are not HTTP routes and not Web Shell contracts. They are trusted
local command-line affordances over transport-neutral app-service queries.

### Conversation List

Lists known `core.conversation` branes with metadata only.

The first version may use deterministic database ordering by brane creation
timestamp and id. That ordering is a diagnostic listing order, not durable
conversation message ordering.

### Conversation Inspect

Inspects one `core.conversation` brane and its
`core.conversation.has_message` relations.

The result may include message ids discovered through membership relations, but
it must not imply message timeline position, authorship, parentage, unread
state, current view, or deletion state.

### Message Inspect

Inspects one `core.message` brane and its
`core.message.has_content_object` relations.

By default, the result includes content object ids, object availability, object
size, object integrity state, and bounded diagnostics. It does not include text
or parsed envelope fields.

With explicit content reveal, the result may include text block values from a
valid `core.message.content.v1` object, along with the content schema id. It
must not reveal raw bytes from an invalid object.

## Data Flow

The read path should use the existing substrate:

```text
home
-> SQLite database path
-> generic brane and relation reads
-> object-store inspect for content object metadata
-> object-store get only when explicit content reveal is requested
-> core.message.content.v1 validation when object bytes are read
-> bounded DTO result
-> CLI JSON output
```

Object bytes should not be decoded or parsed for metadata-only output.
Object-store `inspect` is enough for size, existence, and content-address
integrity diagnostics. Envelope validation belongs to explicit content reveal.

The query service may treat a missing content object, corrupt object,
unsupported content envelope, or invalid content envelope as an inspectable
diagnostic state. Those states are data-quality observations about the local
graph and object substrate, not reasons to mutate or repair data during read.

## Content Disclosure Rules

1. Metadata-only is the default.
2. Message text is returned only when explicit trusted local authority asks for
   content.
3. Invalid content bytes are never echoed.
4. Validation errors must not include message text or raw bytes.
5. CLI parse errors for content-revealing commands must not echo sensitive
   arguments.
6. Content reveal is limited to accepted `core.message.content.v1` text blocks.
7. Non-text future blocks remain invalid until a later ADR accepts them.

## Boundary Rules

1. Reads are diagnostic and local. They do not grant runtime authority.
2. Reads append no events and create no branes, relations, objects,
   connections, permissions, or projections.
3. Reads do not initialize missing homes or databases.
4. Reads do not require a source plugin manifest check to inspect already
   persisted graph facts, but they may report unknown or unexpected graph
   shapes as diagnostics.
5. Reads do not load plugin runtime code or import from top-level `plugins/`.
6. Reads do not call model providers or capability providers.
7. Reads do not add HTTP routes or Web Shell behavior.
8. Reads do not define message ordering, authorship, threading, deletion,
   edits, compaction, current conversation, or main/infinite conversation
   behavior.
9. Residual unreferenced content-addressed objects are ignored by conversation
   graph reads because no graph relation points to them.

## Error Handling

Read errors should be bounded and deterministic:

- missing database: report `database missing`;
- unreadable database: report a database error without traceback;
- missing conversation brane: report not found;
- wrong brane type for conversation inspect: report type mismatch;
- missing message brane: report not found;
- wrong brane type for message inspect: report type mismatch;
- missing content object: report content unavailable;
- corrupt content-addressed object: report content integrity error;
- invalid JSON or invalid envelope during explicit content reveal: report
  content invalid;
- unsupported schema id during explicit content reveal: report unsupported
  schema.

No diagnostic should include raw message text, raw object bytes, local stack
traces, provider error text, or secret values.

## Testing Expectations

A later implementation plan should cover:

- metadata-only conversation listing after trusted local graph creation;
- conversation inspection returns the membership relation and message id;
- message inspection returns content object metadata without text by default;
- explicit content reveal returns the schema id and valid text blocks;
- missing object relation target reports a bounded diagnostic;
- invalid object bytes do not echo raw bytes;
- read queries append no events and create no rows;
- read queries do not initialize missing homes or databases;
- CLI JSON output is deterministic;
- sensitive CLI parse errors do not echo content arguments;
- architecture guards continue to exclude HTTP, Web Shell, provider, memory,
  artifact, migration, and plugin runtime behavior.

## Future Implementation Expectations

A later implementation plan may add:

- `branespace.app.services.conversations.queries`;
- read DTOs under `branespace.app.services.conversations.dtos`;
- narrowly scoped read helpers in `branespace.data_layer.sqlite` if existing
  generic helpers are insufficient;
- trusted local CLI read commands;
- focused tests and architecture guards.

That later plan should not add:

- HTTP routes;
- Web Shell behavior;
- provider invocation;
- model-response persistence;
- memory, embedding, search, or artifact behavior;
- conversation-specific migrations;
- timeline projections;
- message ordering, authorship, deletion, edits, or compaction;
- current, active, main, or infinite conversation behavior.

## Likely Next Slice

The next likely implementation slice is a trusted local read-only app-service
query layer plus CLI commands for inspecting the graph created by the current
trusted local text-message creation command.

After that succeeds, the project can evaluate a separate local conversation
turn boundary:

```text
user input
-> create user message graph
-> invoke selected model provider
-> create assistant message graph
-> record model invocation facts
-> inspect the resulting conversation graph
```

That future slice should remain separate because it crosses from inspection
into behavior.
