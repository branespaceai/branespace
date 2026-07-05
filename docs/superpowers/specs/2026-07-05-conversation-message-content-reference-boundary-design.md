# Conversation Message Content Reference Boundary Design

Date: 2026-07-05

## Status

Accepted as design. Intended companion to ADR-088.

## Target ADR

ADR-088: Conversation Message Content Reference Boundary

## Goal

Define the smallest conversation/message source-contract boundary before any
conversation creation, chat UI, model-response persistence, memory projection,
or visualization behavior.

The design answers one question:

```text
How should conversations and messages be named in the brane space if messages
may carry arbitrary future content?
```

The answer is:

```text
conversation = interaction-stage brane
message      = communication-unit brane
membership   = relation from conversation brane to message brane
content      = relation from message brane to object-store object
```

## Current State

The repository currently has:

- generic branes with durable creation events;
- generic relations with durable creation events;
- relation target type `brane`;
- relation target type `object`;
- local object-store objects;
- source-only plugin contract declarations for artifacts and models;
- model inference invocation that deliberately does not persist prompt or
  response text as conversation/message truth.

The repository does not have:

- `core.conversation`;
- `core.message`;
- conversation or message source contracts;
- conversation or message creation commands;
- message content object writes;
- message authorship;
- message ordering or threading;
- conversation projections;
- chat UI, HTTP routes, or Web Shell behavior;
- memory, embedding, search, or artifact attachment behavior.

## Recommended Design

Add a source-contract boundary only.

The preferred future contract names are:

```text
core.conversation
core.message
core.conversation.has_message
core.message.has_content_object
```

The preferred future declaring plugin id is:

```text
ai.branespace.core.conversations
```

ADR-088 accepts the semantic boundary without adding the manifest. A later
implementation plan can add the manifest as inert source data and verify it
with focused architecture guards.

## Design Options

### Option A: Source-Only Vocabulary First

Define brane and relation contract names only.

Recommended. This follows ADR-064 and the artifact vocabulary pattern. It
does not force unresolved decisions about authorship, ordering, object writes,
chat UI, memory, or provider coupling into code.

### Option B: Trusted Local Conversation Graph Creation Now

Immediately add commands or services for creating conversations, messages, and
message content references.

Rejected for this step. This behavior is likely useful soon, but it needs the
vocabulary boundary first.

### Option C: Chat Transcript First

Add a normal prompt/response transcript model and store text directly.

Rejected. This would bias the substrate toward chatbot behavior and make
multimodal content, generated apps, artifacts, and device references feel like
attachments rather than first-class brane-space objects.

### Option D: Treat Messages As Artifacts

Use artifact branes or artifact versions as message bodies.

Rejected. Messages and artifacts have different semantic identities. A message
may point at an artifact, produce an artifact, or reference the same content
object as an artifact version, but it is not itself an artifact by default.

## Boundary Model

### Conversation

`core.conversation` is an interaction-stage identity.

It can later support:

- ordinary conversation threads;
- project conversations;
- long-lived main or infinite conversations;
- channel-backed conversations;
- inbox-style agent messages;
- visualization projections around active context.

It does not yet define those behaviors.

### Message

`core.message` is a communication-unit identity.

It can later represent communication from:

- a human;
- an assistant;
- an agentic engine;
- a tool;
- a model invocation;
- an external channel;
- a generated app;
- a device or future embodied interface;
- a system process.

It is not a text row and is not inherently an assistant response.

### Conversation Membership

`core.conversation.has_message` relates a conversation brane to a message
brane.

Expected participant roles:

```text
conversation -> target_type=brane
message      -> target_type=brane
```

This relation only means that the conversation includes the message. It does
not define order, parentage, authorship, unread state, deletion, exclusivity,
or provider provenance.

### Message Content Reference

`core.message.has_content_object` relates a message brane to an object target.

Expected participant roles:

```text
message -> target_type=brane
content -> target_type=object
```

This relation only means that the message references exact payload bytes. It
does not define MIME type, text encoding, multipart order, renderability,
safety, artifact identity, memory truth, or provider-sendability.

Multiple content objects can be represented by multiple relation instances,
but ADR-088 should not define ordering or roles among them.

## Design Rules

1. Messages are reference-based, not inline-body records.
2. Object storage remains payload substrate, not message semantics.
3. Conversation membership is a relation, not a private list field.
4. Authorship is deferred until actor/identity branes are designed.
5. Ordering and threading are deferred until long-lived conversation behavior
   is designed.
6. Main or infinite conversation behavior is deferred.
7. Message and artifact identities remain separate.
8. Generic brane and relation creation events are enough for source-only
   vocabulary.
9. No behavior follows from source declarations.

## Future Manifest Shape

A later implementation plan may add:

```text
plugins/core.conversations/plugin.json
```

with source-only content shaped as:

```json
{
  "id": "ai.branespace.core.conversations",
  "name": "Core Conversations",
  "version": "0.1.0",
  "type": "feature",
  "entrypoints": {},
  "capabilities": {
    "provides": [],
    "requires": []
  },
  "brane_types": [
    "core.conversation",
    "core.message"
  ],
  "relation_types": [
    "core.conversation.has_message",
    "core.message.has_content_object"
  ],
  "event_types": [],
  "projections": [],
  "streams": [],
  "migrations": [],
  "settings_schema": {}
}
```

The implementation must not add runtime entrypoints, capabilities, event
types, projections, streams, migrations, settings schema, HTTP routes, Web
Shell behavior, object-write behavior, provider coupling, or conversation
tables.

## Verification Expectations For A Later Implementation

A later source-only implementation plan should prove:

- `core.conversations` remains manifest-only;
- source discovery reads `plugin.json` as data only;
- the contract catalog lists `core.conversation` and `core.message` as brane
  type declarations;
- the contract catalog lists `core.conversation.has_message` and
  `core.message.has_content_object` as relation type declarations;
- no direct imports from top-level `plugins/` are introduced;
- no runtime imports of `core.conversations` are introduced;
- no event, projection, stream, capability, migration, settings schema, HTTP,
  Web Shell, object-write, model provider, memory, embedding, or search
  behavior is added.

Likely focused verification:

```text
.venv/bin/python -m unittest tests.test_plugin_source_catalog tests.test_plugin_contract_catalog tests.test_architecture
.venv/bin/python -m ruff check tests/test_plugin_source_catalog.py tests/test_plugin_contract_catalog.py tests/test_architecture.py
.venv/bin/python -m ruff format --check tests/test_plugin_source_catalog.py tests/test_plugin_contract_catalog.py tests/test_architecture.py
git diff --check
```

## Non-Goals

This design does not add:

- code changes;
- manifest declarations;
- conversation or message creation;
- object writes;
- message body schema;
- authorship, participants, ordering, threading, editing, deletion, or
  compaction;
- main or infinite conversation bootstrapping;
- model response persistence;
- chat UI, HTTP, CLI, or Web Shell behavior;
- memory, artifact attachment, generated app, embedding, search, or stream
  behavior.

## Next Step

The next likely implementation step is a source-only `core.conversations`
manifest with focused tests and architecture guards.
