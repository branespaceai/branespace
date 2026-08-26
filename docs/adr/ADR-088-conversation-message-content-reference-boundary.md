# ADR-088: Conversation, Message, Content, And Window Boundary

Date: 2026-07-05

## Status

Accepted

Amended by ADR-134 on 2026-08-22 to reuse `core.conversation` as the public
durable agent-session identity and to group object-backed messages through a
separate canonical turn brane without creating a transcript table.

Amended by ADR-140 on 2026-08-24. The old bounded-window rule admitted only
ordinary traversal inside one conversation. The new rule lets the exact
`spatial.semantic_neighborhood.rank` provider observe a host-sealed bounded
set of completed canonical text messages and return a transient read-only
cross-session ranking. Message, content-object, membership, and event truth;
explicit content reveal; and per-conversation window semantics remain
unchanged.

## Context

branespace needs durable conversations without turning the substrate into a
text transcript database. A message may carry text now and later refer to
images, audio, video, files, artifacts, generated apps, devices, or other
semantic objects. Conversation reads must also remain physically bounded when
one conversation contains a very large number of messages.

The event ledger, branes, relations, object store, and generic projections are
already sufficient. Conversation truth therefore stays in those primitives;
conversation-specific feature behavior does not move into the kernel.

## Decision

Conversations and messages are branes. Membership, content, and local-main
designation are relations. Message payloads are content-addressed objects, not
inline brane or relation fields. The event and relation ledgers remain
canonical; bounded reads use a generic, rebuildable relation-adjacency
projection.

The inert source manifest `ai.branespace.core.conversations` stewards this
base vocabulary:

```text
core.conversation
core.message
core.conversation.has_message
core.message.has_content_object
core.conversations.local_main_conversation
```

The manifest declares vocabulary only. It has no runtime entrypoint or
capability provider and does not monopolize conversation behavior.

## Graph Contracts

`core.conversation` is a stable interaction-stage identity.
`core.message` is a stable communication-unit identity. Neither type implies
a chat application, text-only content, author, provider role, current UI
selection, memory scope, or model choice.

Conversation membership uses:

```text
relation_type=core.conversation.has_message
role=conversation, target_type=brane, target_id=<conversation-id>
role=message,      target_type=brane, target_id=<message-id>
```

The relation means only that the conversation includes the message. Relation
append order is not semantic occurrence chronology, authorship, reply
threading, edit order, or a turn boundary.

Message content uses:

```text
relation_type=core.message.has_content_object
role=message, target_type=brane,  target_id=<message-id>
role=content, target_type=object, target_id=<object-id>
```

The relation identifies exact payload bytes. It does not make the object an
artifact, attachment, model input, memory item, executable surface, or trusted
content. A message may reference more than one content object, but no semantic
order or role exists across those objects until another accepted contract
defines it.

## Text Content Envelope

The first canonical message payload is the closed JSON envelope:

```json
{
  "schema_id": "core.message.content.v1",
  "blocks": [
    {
      "type": "text",
      "text": "Hello"
    }
  ]
}
```

Its rules are:

1. The top-level object has exactly `schema_id` and `blocks`.
2. `schema_id` is exactly `core.message.content.v1`.
3. `blocks` is a non-empty ordered array.
4. Every block has exactly `type` and `text`.
5. `type` is exactly `text`; `text` is a non-empty string.
6. Whitespace and Unicode are content and are not trimmed or normalized.
7. Validation failures never echo content.

Stored bytes are UTF-8 canonical JSON using finite JSON values, compact
separators, sorted object keys, and no insignificant whitespace. Block order
is meaningful inside one envelope. It does not order messages or multiple
content objects.

Multiple text blocks, including multiple validated model output blocks, may
be preserved in one envelope. Non-text block types remain invalid in v1;
future multimodal payloads require separately accepted schemas or relations.
The object store remains a byte substrate and does not interpret every object
as message content.

## Writes

A trusted operation that appends a text message to an existing conversation
records:

```text
one canonical content object
one core.message brane
one core.conversation.has_message relation
one core.message.has_content_object relation
```

The target must already exist as `core.conversation`, the source vocabulary
must be available, and the text must validate before graph mutation. Generic
brane and relation events are sufficient; this ADR adds no transcript table
or message-specific truth ledger.

An object write that is not followed by a successful graph write may leave an
unreferenced content-addressed object. It is not conversation truth and normal
conversation reads ignore it.

## Bounded Windows

Normal conversation traversal uses a generic `relation_adjacency` projection
indexed by anchor, relation type, source-event sequence, and relation id. The
projection is derived and rebuildable; it does not store content or own
conversation semantics.

The supported window shapes are:

- forward after an exclusive source-event cursor;
- latest bounded membership edges;
- older than an exclusive before cursor.

Each query uses a positive capped limit and may fetch at most one extra row to
determine whether more edges exist. Latest and older results may be presented
from earlier to later local append sequence after the bounded descending read.
Offset pagination, event-ledger scans, fetch-all-then-trim, full transcript
materialization, and application-side full sorting are rejected for normal
windows.

The cursor is the membership relation's local source-event sequence. It
orders local append or ingestion only. It does not assert when represented
content occurred elsewhere or establish final timeline semantics.

Reads are metadata-first. Content bytes are decoded only under explicit
content-reveal authority. Missing objects, malformed envelopes, unsupported
schemas, and oversized content return bounded states without raw-byte or text
leakage.

## Local Main Conversation

One normal conversation may be designated as the local node's standing main
conversation through:

```text
relation_type=core.conversations.local_main_conversation
role=scope,        target_type=plugin, target_id=ai.branespace.core.conversations
role=conversation, target_type=brane,  target_id=<conversation-id>
```

Creation is lazy and explicit, not part of blank-node initialization. A
trusted local ensure operation is idempotent when exactly one valid
designation exists. It creates one conversation and designation when none
exists, but it does not repair, replace, or choose among malformed, dangling,
wrong-type, or duplicate designations. Drift fails closed with bounded
diagnostics.

The designation is not current shell state, a selected tab, an inbox, a
default model context, a global identity, or permission for autonomous
posting. Latest and older windows are read substrate, not context-selection
policy. Ordinary future deletion behavior must not remove the designated main
conversation through the same path as ad hoc conversations.

## Ownership Boundaries

- Conversation-stage and context policy are governed by ADR-095.
- Message authorship and turn semantics are governed by ADR-103.
- Durable input, output, capability-result, and causality provenance are
  governed by ADR-105.
- Artifacts remain separate semantic identities even when messages reference
  related bytes or future artifact relations.

No event actor, provider id, cursor position, adjacency, or content block
implicitly supplies authorship, role, turn, context eligibility, or authority.

## Consequences

branespace gains durable, multimodal-ready message identity and scalable
conversation traversal without a transcript table. The cost is deliberate:
ordering beyond local ingestion, authorship, turns, context assembly,
multimodal schemas, edits, deletion, compaction, synchronization, and UI
behavior remain separate contracts rather than hidden properties of the base
conversation graph.
