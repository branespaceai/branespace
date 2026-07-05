# ADR-090: Trusted Local Conversation Read Query Boundary

Date: 2026-07-05

## Status

Accepted

## Context

ADR-088 accepted the source-only conversation and message vocabulary:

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

The repository now has a trusted local command that creates one conversation
brane, one message brane, one canonical text content object, and the accepted
conversation/message/content relations. The command deliberately returns graph
metadata only and does not echo message text.

The next behavior needed is read-only inspection of that graph. The boundary
must let trusted local users verify what exists without introducing chat
transcript semantics, ordering, authorship, HTTP/Web Shell behavior, model
provider coupling, memory, search, projections, or mutation.

## Decision

branespace accepts a trusted local conversation read/query boundary.

The first read path may inspect existing facts shaped by:

```text
core.conversation
core.message
core.conversation.has_message
core.message.has_content_object
core.message.content.v1
```

Reads are metadata-first. Message text is returned only when explicit trusted
local authority requests content reveal, such as through a CLI flag named
`--include-content`.

Reads do not append events, create branes, create relations, write objects,
initialize homes, run providers, load plugin runtime code, import from the
top-level plugin source catalog, or add HTTP/Web Shell behavior.

## Boundary Rules

1. Default conversation and message reads return graph metadata only.
2. Explicit content reveal may return text blocks from a valid
   `core.message.content.v1` object.
3. Invalid object bytes, invalid envelopes, unsupported schemas, and validation
   errors must not echo raw bytes or message text.
4. Metadata-only message inspection may inspect object existence, size, and
   content-address integrity, but it must not parse or decode content envelopes.
5. Reads are diagnostics, not authority grants.
6. Reads do not define message ordering, authorship, threading, deletion,
   edits, compaction, current conversation, or main/infinite conversation
   behavior.
7. Reads do not require source plugin manifest discovery to inspect already
   persisted graph facts.
8. Residual unreferenced content-addressed objects are ignored because no
   graph relation points at them.

## Non-Goals

ADR-090 does not add:

- HTTP routes;
- Web Shell behavior;
- provider invocation;
- model-response persistence;
- memory extraction;
- embeddings or semantic search;
- artifact attachment behavior;
- conversation-specific migrations;
- timeline projections;
- message ordering;
- authorship;
- deletion or edit behavior;
- current, active, main, or infinite conversation semantics.

## Consequences

The project gains a narrow readback path for the first durable conversation
graph. This makes the trusted local graph creation slice inspectable while
preserving the broader conversation plane decisions for later ADRs.

The next implementation slice can add app-service queries and CLI JSON output
without crossing into shell behavior or model turn execution.
