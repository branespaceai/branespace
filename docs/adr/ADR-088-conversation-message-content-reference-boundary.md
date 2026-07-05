# ADR-088: Conversation Message Content Reference Boundary

Date: 2026-07-05

## Status

Accepted

## Context

ADR-063 accepted the inter-plugin composition membrane:

```text
plugin -> kernel-mediated contract -> shared brane space -> plugin
```

ADR-064 defined plugin contract declarations as inert, inspectable,
plugin-authored data. ADR-067 through ADR-070 accepted the first artifact
vocabulary while keeping artifact behavior out of runtime. ADR-071 through
ADR-087 accepted the first model inference capability, provider, authority,
connection, and local smoke boundaries while explicitly leaving conversation
and message ownership for later contracts.

The project can now call real local model inference through a plugin-mediated
path, but it still has no durable conversation or message vocabulary. That
absence remains correct until the semantic boundary is explicit.

The founder product direction requires a conversation plane as the primary
human/AI interaction stage and a future visualization plane that can project
related conversations, messages, files, images, generated artifacts, generated
apps, devices, and other branes. Long term, a message may carry text, images,
audio, video, files, URLs, structured data, tool output, generated mini-apps,
or future physical-world/device references. A message therefore must not be
modeled as a text column.

The current substrate already has the required primitives:

- generic branes with durable creation events;
- generic relations with durable creation events;
- relation participants that can target branes and object-store objects;
- local object-store objects addressed by content id;
- source-only plugin manifests that can declare brane and relation type names
  without adding behavior.

## Problem Statement

branespace needs conversation and message vocabulary before any trusted local
conversation creation, chat UI, agentic response loop, memory projection, or
visualization layer can safely depend on it.

The dangerous shortcut is:

```text
conversation row -> messages table with text body -> model call -> response text
```

That shape would smuggle a chatbot transcript into the substrate and make
later multimodal content, generated artifacts, agentic runs, external
channels, device references, and visualization projections secondary
attachments.

The required shape is:

```text
conversation brane
-> relation to message brane
-> relation from message brane to content object
-> future projections, authorship, ordering, memory, artifacts, and UI
```

The boundary must define conversation/message identity and content references
without defining chat behavior, message body schemas, authorship, ordering,
provider coupling, memory, or shell behavior.

## Options Considered

### Option A: Source-Only Conversation And Message Vocabulary

Declare only the inert brane and relation contract vocabulary for
conversations, messages, conversation membership, and message content
references.

This is the chosen option. It mirrors the artifact vocabulary discipline and
keeps behavior out of the first boundary.

### Option B: Trusted Local Conversation Graph Creation Now

Add services or commands that create conversation branes, message branes, and
message content references.

This is rejected for this ADR. Creation behavior is plausible soon, but it
should follow an accepted vocabulary boundary. Otherwise content encoding,
authorship, ordering, and object-write decisions would land inside the first
implementation path.

### Option C: Chat Transcript Behavior First

Add a prompt/response transcript flow and treat messages as rows or JSON
records with inline text content.

This is rejected. It would make branespace look like a chatbot with plugins
attached instead of a brane-centered operating substrate. It would also fight
the long-term requirement that messages may reference arbitrary content.

### Option D: Reuse Artifact Vocabulary For Messages

Represent every message body as an artifact or artifact version.

This is rejected. A message is a communicative unit in an interaction stage.
An artifact is a material semantic object. A message may later reference or
produce artifacts, but the two identities are not interchangeable.

## Decision

Use Option A.

branespace adopts this boundary:

> Conversations and messages are source-contract brane types. Message content
> is reference-based. A message has communicative identity in a conversation;
> its payload lives behind object references or later semantic relations, not
> inline message fields.

The preferred future source contract names are:

```text
core.conversation
core.message
core.conversation.has_message
core.message.has_content_object
```

These names should be declared by a future source-only first-party manifest:

```text
ai.branespace.core.conversations
```

ADR-088 does not add that manifest, runtime behavior, commands, routes,
projections, events, migrations, or tests. It only accepts the boundary that a
later implementation plan may use.

## Boundary Rules

### 1. Conversation Is An Interaction-Stage Identity

`core.conversation` represents a stable interaction-stage or thread identity.

It may later represent ordinary conversations, project conversations,
long-lived main conversations, channel-backed conversations, agent inbox
views, or other interaction stages.

It does not define:

- a singleton main or infinite conversation;
- a current active conversation;
- a project grouping model;
- an inbox;
- participants;
- unread state;
- memory scope;
- model selection;
- shell layout;
- HTTP or Web Shell behavior.

### 2. Message Is A Communication-Unit Identity

`core.message` represents a stable communication unit.

A message may later be created by a human, assistant, agent, tool, channel,
device, model provider, generated app, system process, or future physical-world
interface.

It does not mean:

- text message;
- assistant response;
- model output;
- chat transcript row;
- memory item;
- artifact;
- file attachment;
- notification;
- stream chunk;
- provider request or response.

### 3. Conversation Membership Is A Relation

`core.conversation.has_message` is the preferred future relation from a
conversation brane to a message brane.

Expected participant roles:

```text
role=conversation, target_type=brane, target_id=<conversation-brane-id>
role=message,      target_type=brane, target_id=<message-brane-id>
```

The relation means:

```text
this conversation includes this message
```

It does not mean:

- message order;
- thread or branch position;
- parent/child reply;
- authorship;
- read/unread state;
- pinning;
- current visible range;
- exclusivity;
- deletion or tombstone semantics;
- model invocation provenance.

### 4. Message Content References Are Relations To Objects

`core.message.has_content_object` is the preferred future relation from a
message brane to an object-store object.

Expected participant roles:

```text
role=message, target_type=brane,  target_id=<message-brane-id>
role=content, target_type=object, target_id=<object-id>
```

The relation means:

```text
this message references these exact payload bytes
```

It does not mean:

- the message is text;
- the object is an attachment;
- the object is an artifact;
- the object is current;
- the object is renderable;
- the object is safe to execute;
- the object is embeddable;
- the object has MIME, filename, preview, extraction, or chunking semantics;
- the object should be sent to a model provider;
- the object is memory truth.

Multiple content objects may be referenced by multiple relation instances, but
ADR-088 does not define their order, roles inside a multipart body, MIME
types, or rendering rules. A future content envelope or relation contract must
define those semantics explicitly.

### 5. Authorship Is Deferred

ADR-088 does not define `core.message.authored_by` or a participant model.

The source event actor or command origin can record operational provenance,
but it is not durable message authorship. Durable authorship may later require
person, local profile, agent, device, channel, organization, or external
identity branes and relations.

Provider identity is also not message authorship. A provider invocation may
later be related to a message as provenance, but a message authored by an AI
assistant is not simply authored by OpenAI, Anthropic, Gemini, Ollama, or any
other provider.

### 6. Ordering And Threading Are Deferred

ADR-088 does not define message ordering, parent/child replies, branches,
supersession, edits, compaction, hidden ranges, pagination, or current view.

An early append-only projection may later use relation creation facts to build
a simple timeline, but that projection must not be mistaken for the durable
semantic ordering contract. Long-lived and infinite conversations need a
separate ordering and windowing decision.

### 7. Main Or Infinite Conversation Is Deferred

`core.conversation` is broad enough to represent a future main or infinite
conversation, but ADR-088 does not create one and does not define singleton
selection, default bootstrapping, inbox delivery, autonomous agent posting, or
cross-device synchronization.

Those are behavior and policy boundaries for later ADRs.

### 8. Message And Artifact Remain Separate

A message is a communicative object. An artifact is a material semantic object.

A message may later:

- reference an artifact;
- reference an artifact version;
- be generated from an artifact;
- produce an artifact;
- carry a content object that later becomes an artifact.

ADR-088 does not define those relation names.

### 9. No Conversation Events Yet

ADR-088 does not introduce message-specific or conversation-specific event
types.

Generic `kernel.brane.created` and `kernel.relation.created` events are
sufficient for the future source-only vocabulary. Dedicated conversation or
message events should be added only when a concrete behavior needs a durable
fact shape that generic brane/relation events cannot express.

## Future Manifest Shape

A later source-only implementation plan may add:

```text
plugins/core.conversations/plugin.json
```

with conceptually equivalent manifest content:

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

That manifest must remain source-only and inert unless a later ADR explicitly
accepts runtime behavior.

## Non-Goals

ADR-088 does not add:

- a plugin manifest;
- conversation or message creation behavior;
- object writes for message content;
- text body columns or inline payload fields;
- canonical message content block schema;
- message authorship or participant relations;
- message ordering, threading, branching, editing, deletion, or compaction;
- main or infinite conversation bootstrapping;
- chat UI;
- Web Shell behavior;
- HTTP endpoints;
- CLI conversation commands;
- model inference coupling;
- agentic response loops;
- memory extraction or retrieval;
- embeddings, vector indexes, semantic search, or summaries;
- artifact attachment or generated-app semantics;
- streaming tokens, audio, video, or realtime channels;
- provider routing, model defaults, or prompt persistence;
- migrations or conversation-specific tables.

## Consequences

The project gains a precise next vocabulary boundary for the conversation
plane while preserving the small-kernel and plugin-first architecture.

The next likely implementation slice is a source-only `core.conversations`
manifest and focused guards proving that it adds only inert brane and relation
type declarations.

Trusted local conversation/message creation, message content object writes,
conversation timeline projections, and model-response-to-message behavior
remain separate future decisions.
