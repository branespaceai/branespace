# ADR-089: Message Content Object Envelope Boundary

Date: 2026-07-05

## Status

Accepted

## Context

ADR-067 accepted object-store content references for artifact versions while
keeping object storage a byte/payload substrate rather than artifact truth.
ADR-073 accepted text-first model inference request and response contracts,
but those contracts are model invocation payloads, not durable conversation
content. ADR-080 made durable model invocation facts metadata-only, explicitly
excluding prompt and output text from the event ledger. ADR-088 then accepted
conversation and message source vocabulary:

```text
core.conversation
core.message
core.conversation.has_message
core.message.has_content_object
```

ADR-088 deliberately left the referenced object bytes undefined. That was the
right boundary for the first conversation source contract, but a trusted local
message creation slice now needs one minimal payload shape for objects
referenced by `core.message.has_content_object`.

The founder product direction requires messages to remain open to future
multimodal content: text, images, audio, video, files, URLs, generated apps,
artifacts, structured data, device references, and future embodied interfaces.
At the same time, the first real slice should not invent a broad multimodal
runtime, MIME model, renderer, upload path, or provider payload abstraction.

## Problem Statement

branespace needs a canonical first message content object envelope before a
trusted local command can safely create:

```text
conversation brane
-> message brane
-> content object bytes
-> conversation/message/content relations
```

The dangerous shortcut is storing a raw text string as the object payload.
That would work for the first command, but it would make the object look like
a transcript body instead of a versioned content envelope. It would also leave
no stable place to add future block types.

The opposite danger is defining a full multimodal message body now. That would
drag upload, import, rendering, MIME, security, provider-sendability,
generated app, artifact, and object-reference semantics into a boundary whose
only immediate need is trusted local text message creation.

The required shape is a tiny versioned envelope that can hold text now and can
reject every non-text block until a later ADR accepts those semantics.

## Options Considered

### Option A: Plain UTF-8 Text Object

Store message content objects as raw UTF-8 text bytes.

This is rejected. It is simple, but it has no schema identity, no block
structure, and no clean upgrade path for future multimodal content. It also
encourages treating a message as a text transcript row.

### Option B: Closed JSON Envelope With Text Blocks Only

Store message content as a canonical JSON object with a schema id and an
ordered array of text blocks.

This is the chosen option. It is small enough for the first trusted local
message creation path while preserving a versioned, block-shaped foothold for
future multimodal extensions.

### Option C: Full Multimodal Envelope Now

Define text, image, audio, video, file, artifact, object, URL, generated app,
and device reference blocks immediately.

This is rejected. Those block types need their own object-reference,
rendering, safety, MIME, capability, and provider semantics. Naming them as
accepted fields now would create false authority.

### Option D: Reuse `model.infer.request.v1` Or `model.infer.response.v1`

Store message content objects using the existing model inference request or
response contracts.

This is rejected. Model inference payloads are operation contracts for provider
calls. Message content is durable communicative content. A message may later
be derived from a model response or sent to a model provider, but it is not
itself a model request or response.

## Decision

Use Option B.

branespace adopts the first canonical message content object envelope:

```text
core.message.content.v1
```

The semantic JSON shape is:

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

The canonical object bytes are UTF-8 encoded canonical JSON. The future
implementation should use the existing project convention for canonical JSON:
finite JSON values, no insignificant whitespace, compact separators, and
sorted object keys. For the example above, canonical bytes are the UTF-8
encoding of:

```json
{"blocks":[{"text":"Hello","type":"text"}],"schema_id":"core.message.content.v1"}
```

The envelope is a payload contract for object bytes referenced by
`core.message.has_content_object`. It is not a plugin manifest contract family,
not a runtime entrypoint, and not a schema declaration mechanism for arbitrary
plugins.

## Boundary Rules

### 1. Top-Level Envelope Is Closed

The top-level JSON value must be an object with exactly these fields:

```text
schema_id
blocks
```

`schema_id` must equal:

```text
core.message.content.v1
```

`blocks` must be a non-empty array.

No top-level metadata, MIME fields, filenames, provider ids, author ids,
timestamps, rendering hints, model provenance, or attachment fields are
accepted in v1.

### 2. Text Block Is The Only Accepted Block

Each v1 block must be an object with exactly these fields:

```text
type
text
```

`type` must equal:

```text
text
```

`text` must be a string and must be non-empty.

Leading and trailing whitespace are content. Validators must not trim text,
reject padded text, or normalize Unicode in v1.

Validation errors must not echo the text content.

### 3. Block Order Is Internal Content Order Only

The `blocks` array is ordered inside one content object.

That order is not:

- conversation message order;
- relation creation order;
- message timeline order;
- multipart object ordering across multiple content objects;
- stream chunk order.

ADR-089 does not define how multiple `core.message.has_content_object`
relations for the same message are ordered or interpreted.

### 4. Future Block Types Are Reserved But Invalid

Future non-text block types may include images, audio, video, files, URLs,
artifact references, object references, generated apps, structured data,
device references, or world references.

Those names are vocabulary pressure only. They are invalid in
`core.message.content.v1` until separate ADRs accept their exact semantics.

### 5. Message Content Object Is Not An Artifact

A `core.message.content.v1` object is durable communicative content for a
message.

It is not:

- an artifact;
- an artifact version;
- an attachment;
- a memory item;
- a provider request;
- a provider response;
- a renderable UI contract;
- an executable generated app;
- a MIME declaration;
- a search or embedding projection.

A later contract may relate messages to artifacts, artifact versions, memory
items, generated apps, or model invocations. ADR-089 does not define those
relations.

### 6. Object Store Remains Byte Substrate

The object store stores bytes and object locations. It does not own message
semantics.

The `core.message.content.v1` envelope gives one recognized interpretation to
specific object bytes when a message relation explicitly references that
object. It does not make every object a message content object.

### 7. No Manifest Extension Yet

ADR-089 does not add `content_schemas`, `payload_schemas`, or any similar
plugin manifest field.

If plugin-authored content schema declarations are needed later, they need a
separate extension-contract ADR. This boundary is an accepted first-party
payload contract, not a general schema registry.

## Non-Goals

ADR-089 does not add:

- source code;
- validators;
- object writes;
- object-store changes;
- content ids or digest behavior;
- message creation behavior;
- conversation creation behavior;
- authorship;
- message ordering or threading;
- multiple content object ordering;
- MIME, filenames, previews, extraction, chunking, or rendering rules;
- artifact, memory, generated app, or attachment semantics;
- model inference coupling;
- provider-sendability rules;
- prompt or response persistence;
- CLI commands;
- HTTP endpoints;
- Web Shell behavior;
- plugin manifest fields;
- runtime plugin entrypoints;
- migrations;
- tests.

## Consequences

The project gains one narrow, durable payload shape for the first trusted local
text message creation path without turning conversations into chat transcript
rows.

The next likely implementation slice can create canonical
`core.message.content.v1` object bytes and then create the conversation,
message, and relation graph accepted by ADR-088. That slice should remain
trusted-local only unless a separate ADR accepts HTTP or Web Shell mutation
behavior.

Multimodal blocks, object references inside envelopes, provider-specific
payloads, rendering, memory, artifacts, generated apps, and main/infinite
conversation behavior remain separate future decisions.
