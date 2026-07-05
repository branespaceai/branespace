# Message Content Object Envelope Boundary Design

Date: 2026-07-05

## Status

Accepted as design. Companion to ADR-089.

## Target ADR

ADR-089: Message Content Object Envelope Boundary

## Goal

Define the smallest canonical payload shape for an object referenced by:

```text
core.message.has_content_object
```

The design answers one question:

```text
What exact bytes shape can the first trusted local text message creation path
write without turning messages into transcript rows or accepting premature
multimodal behavior?
```

The answer is a closed, canonical JSON envelope:

```text
core.message.content.v1
```

with text blocks only.

## Current State

The repository currently has:

- generic object-store support;
- generic branes with durable creation events;
- generic relations with durable creation events;
- relation target type `object`;
- `core.conversation` and `core.message` source-only contract declarations;
- `core.conversation.has_message` and `core.message.has_content_object`
  source-only relation declarations;
- text-first `model.infer.request.v1` and `model.infer.response.v1`
  contracts;
- durable model invocation facts that do not persist prompt or output text.

The repository does not have:

- a canonical message content object payload;
- message content validators;
- trusted local message creation;
- object writes for message content;
- authorship;
- message ordering;
- chat UI, HTTP routes, or Web Shell mutation behavior;
- multimodal content blocks;
- artifact, memory, provider, or rendering semantics for message content.

## Recommended Design

Accept a docs-only payload boundary:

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

This shape is semantic JSON. Stored object bytes should be canonical UTF-8
JSON using the existing branespace convention: finite JSON values, compact
separators, no insignificant whitespace, and sorted object keys. The canonical
byte text for the example is:

```json
{"blocks":[{"text":"Hello","type":"text"}],"schema_id":"core.message.content.v1"}
```

ADR-089 does not add code or manifest fields. It only accepts the boundary a
later implementation plan can use.

## Design Options

### Option A: Raw UTF-8 Text

Store only text bytes.

Rejected. This is too close to a transcript body and gives no schema/version
foothold for future multimodal message content.

### Option B: Closed JSON Envelope With Text Blocks Only

Store `schema_id` plus a non-empty ordered `blocks` array. Accept only text
blocks in v1.

Recommended. It is minimal, deterministic, and leaves future block types as
separate explicit decisions.

### Option C: Full Multimodal Envelope Now

Define image, audio, video, file, URL, artifact, object, generated app, and
device blocks immediately.

Rejected. Those blocks would need import, upload, rendering, safety, MIME,
object reference, provider, and capability semantics that are outside this
slice.

### Option D: Reuse Model Inference Payloads

Use `model.infer.request.v1` or `model.infer.response.v1` as message content.

Rejected. Model inference contracts are provider-operation payloads. Message
content is durable communicative content and must not be coupled to model
providers.

## Contract Shape

### Top-Level Envelope

The JSON value must be an object with exactly:

```text
schema_id
blocks
```

`schema_id` must equal:

```text
core.message.content.v1
```

`blocks` must be a non-empty array.

Unsupported top-level fields are rejected.

### Text Blocks

Each block must be an object with exactly:

```text
type
text
```

`type` must be:

```text
text
```

`text` must be a non-empty string.

Whitespace is content. The first validator must not trim text, reject padded
text, or normalize Unicode.

Validation errors must not echo the text value.

### Ordering

Block order is meaningful inside a single content object.

It does not define:

- conversation message order;
- relation order;
- ordering across multiple content objects;
- token stream order;
- message timeline position.

## Boundary Rules

1. `core.message.content.v1` is a payload contract for object bytes, not a
   plugin manifest declaration family.
2. The object store remains a byte substrate.
3. The envelope is only message content when referenced by
   `core.message.has_content_object`.
4. Text is accepted now; every non-text block type is invalid.
5. Future block names are reserved vocabulary pressure only.
6. Message content is not an artifact, memory item, provider payload,
   renderable UI, executable app, attachment, or embedding source contract.
7. Multiple content objects for one message remain unordered unless a later
   relation or envelope contract defines ordering.
8. No runtime behavior follows from this design.

## Future Implementation Expectations

A later implementation plan may add:

- a small `core.message.content.v1` domain validator;
- canonical JSON byte serialization;
- tests proving closed top-level fields;
- tests proving only non-empty text blocks are accepted;
- tests proving validators do not trim or normalize text;
- tests proving validation errors do not include content text;
- a trusted local graph creation command that writes one canonical content
  object and creates the brane/relation graph.

That later plan should not add:

- HTTP mutation routes;
- Web Shell mutation behavior;
- message authorship;
- ordering or threading;
- model invocation coupling;
- provider routing;
- memory extraction;
- artifacts;
- generated apps;
- multimodal blocks;
- MIME/rendering behavior;
- plugin manifest schema declarations.

## Likely Next Slice

The next likely ADR or implementation plan is trusted local conversation graph
creation for one text message:

```text
input text
-> canonical core.message.content.v1 object bytes
-> core.conversation brane
-> core.message brane
-> core.conversation.has_message relation
-> core.message.has_content_object relation
```

The first version can choose one text block per message. Multiple text blocks
are valid in the envelope, but the first creation command does not need a
multipart user interface.

## Verification Expectations For A Later Implementation

Focused tests should prove:

- accepted semantic payloads validate;
- canonical bytes are deterministic;
- unsupported top-level fields fail;
- missing `schema_id` fails;
- unsupported `schema_id` fails;
- empty `blocks` fails;
- unsupported block type fails;
- extra block fields fail;
- empty text fails;
- padded text is preserved;
- validation errors are content-redacted.

Architecture guards should prove no HTTP, Web Shell, provider, memory,
artifact, or runtime plugin behavior was added by the message content envelope
slice.
