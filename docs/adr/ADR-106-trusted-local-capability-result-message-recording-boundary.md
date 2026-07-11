# ADR-106: Trusted Local Capability Result Message Recording Boundary

Date: 2026-07-07

## Status

Accepted

Implementation status: implemented as a trusted local app-service and CLI
recording operation with focused provenance, CLI, and architecture tests. The
operation records caller-supplied bounded text as a message representation of
an existing capability trace; it does not recover or persist the raw provider
response. No model-requested tool-call parsing, provider tool API, autonomous
capability invocation, agentic runtime behavior, jobs/runs/moves orchestration,
streaming, multimodal content schema, HTTP route, or Web Shell behavior is
accepted by this ADR.

## Context

ADR-034 accepted the first local capability provider invocation path. ADR-035
accepted `kernel.capability.invocation.traced` as a metadata-only durable
trace event for capability invocations.

ADR-088 through ADR-104 then accepted the first source-only conversation and
message graph vocabulary:

```text
core.conversation
core.message
core.conversation.has_message
core.message.has_content_object
core.message.used_as_model_invocation_input
core.message.generated_by_model_invocation
core.conversations.local_main_conversation
core.message.authored_by
```

ADR-105 accepted one additional source relation:

```text
core.message.generated_by_capability_invocation
```

That relation says that a message is a durable conversation/message
representation of the result of a capability invocation trace. ADR-105 did
not accept runtime creation of those messages.

The repository can now invoke capabilities, trace invocations, create
conversation messages, run model turns, and link messages to model invocation
events. The next pressure is tool-style output. A model or agent may need to
see the result of a capability invocation as conversation context, but
branespace must not jump directly to provider-specific tool APIs or a full
agentic harness.

The smallest useful runtime bridge is:

```text
existing capability invocation trace event
+ explicit trusted local result representation
-> durable conversation message
-> provenance relation to the trace event
```

## Problem Statement

branespace needs a way to dogfood capability-result messages without
pretending to have accepted tool-call semantics.

The unsafe shortcut is:

```text
capability invocation returns data
-> append that raw response as message text
```

That would turn capability responses into prompt-visible transcript content
without deciding what should be revealed, summarized, redacted, or stored
behind references.

Another unsafe shortcut is:

```text
trace event payload
-> reconstruct tool output
-> append result message
```

Trace events are metadata-only. They do not contain raw result data and must
not grow into a payload store.

Another unsafe shortcut is:

```text
model output contains provider-specific tool call
-> execute tool
-> append tool result message
```

That requires provider-specific tool-call schemas, argument validation,
policy, execution routing, causality, streaming, and agent/run grouping. Those
decisions are larger than recording a result representation for an already
traced capability invocation.

The required first implementation boundary is smaller:

```text
trusted local caller supplies result text blocks
trusted local operation verifies existing conversation and trace event
operation records message graph facts and one provenance relation
operation returns ids and bounded metadata only
```

## Options Considered

### Option A: Keep ADR-105 Source-Only Until Tool Runtime Exists

Wait until model-requested tools, provider mappings, agentic runs, and context
assembly are accepted.

This is rejected as the next code-producing step. It would leave the newly
accepted relation unexercised and would delay practical feedback on whether
capability-result messages fit the conversation graph.

### Option B: Trusted Local Result Message Recording

Add a trusted local app-service and CLI operation that records a
caller-supplied text representation of an existing capability invocation trace
as a conversation message and links the message to the trace event through
`core.message.generated_by_capability_invocation`.

This is the chosen option.

### Option C: Auto-Append Every Capability Response

Make capability invocation automatically append a message whenever a provider
returns a successful result.

This is rejected. Many capability invocations are operational diagnostics,
preflights, background maintenance, indexing, permission checks, or internal
runtime actions. They should not become conversation messages automatically.

### Option D: Persist Raw Capability Responses And Derive Messages Later

Store raw capability responses durably, then generate messages from those
payloads.

This is rejected for this boundary. Raw capability response persistence is a
separate object, artifact, projection, retention, privacy, and schema problem.
ADR-035 remains metadata-only.

### Option E: Implement Model-Requested Tool Calling

Extend model provider adapters and `model.infer` contracts with tool-call and
tool-result blocks, execute tools, and feed results back into a model loop.

This is rejected for this slice. It is likely necessary later, but it requires
causality, policy, provider mapping, argument schemas, run/move grouping, and
streaming boundaries that are not accepted yet.

## Decision

Use Option B.

branespace accepts a trusted local capability result message recording
operation:

> A trusted local caller may record an explicit text representation of an
> existing `kernel.capability.invocation.traced` event as a new
> `core.message` in an existing `core.conversation`, then link that message
> to the trace event through
> `core.message.generated_by_capability_invocation`.

The operation is a recording bridge. It does not invoke a capability, parse a
model tool request, fetch raw provider results, infer what text to show, or
send anything to a model.

## Operation Shape

The first operation should require:

```text
conversation_id
capability_invocation_trace_event_id
text blocks
trusted local command origin
optional actor id
```

The operation should return:

```text
conversation_id
message_id
content_object_id
content_size_bytes
conversation_message_relation_id
message_content_relation_id
capability_result_provenance_relation_id
trace_event_id
trace_event_type
trace_invocation_id
trace_invocation_state
trace_capability_name
trace_selected_provider_id
trace_selected_provider_plugin_id
```

The result must not include the submitted text blocks by default. A future
diagnostic reveal flag may be accepted separately, but this boundary does not
need one because ordinary message inspection can already reveal content under
trusted local read authority.

## Boundary Rules

### 1. Trusted Local Only

The first operation may be a transport-neutral app-service plus CLI command
under existing trusted local command authority.

It must not add HTTP routes, Web Shell behavior, browser UI, remote API
access, background jobs, or autonomous triggers.

### 2. Existing Conversation Only

The operation targets an existing `core.conversation` brane.

It must not create a conversation implicitly, choose the local main
conversation implicitly, create projects, infer UI stage state, or define
inbox behavior.

### 3. Existing Trace Event Only

The operation links to an existing event of type:

```text
kernel.capability.invocation.traced
```

The trace event must be read from the local event ledger. A missing event, an
event of another type, or a malformed trace payload must fail before creating
any message or relation.

The first slice may allow any recorded capability invocation terminal state
represented by a valid trace payload. A failed provider invocation may still
need a human-readable result message such as "search failed." The message text
is an explicit representation supplied by the trusted local caller, not data
derived from the trace event.

### 4. Explicit Representation, Not Raw Response

The caller supplies the text blocks to record.

The operation must not:

- read raw provider response data;
- reconstruct response content from the trace event;
- serialize provider JSON into message text;
- persist binary output;
- create artifact or object references beyond the normal
  `core.message.content.v1` content object;
- decide that a capability response is safe, accurate, or complete.

The caller is responsible for choosing a bounded, sanitized representation
under trusted local authority.

### 5. Source Contract Must Be Present

The operation must require the core conversations source contract to declare:

```text
core.conversation
core.message
core.conversation.has_message
core.message.has_content_object
core.message.generated_by_capability_invocation
```

If the source contract is missing or stale, the operation must fail before
writing message content.

### 6. Graph Facts Recorded Together

On success, the operation should record these facts as one local graph write:

```text
core.message brane
core.message.content.v1 object
core.conversation.has_message relation
core.message.has_content_object relation
core.message.generated_by_capability_invocation relation
```

The `core.message.generated_by_capability_invocation` relation participants
should be:

```text
role=message,                       target_type=brane, target_id=<message-brane-id>
role=capability_invocation_event,   target_type=event, target_id=<trace-event-id>
```

If any graph fact cannot be recorded, the command should fail cleanly. The
implementation should avoid appending a message without its provenance
relation when the trace event was already validated.

### 7. No Model Provenance

The result message must not be linked with:

```text
core.message.generated_by_model_invocation
```

unless a separate future operation proves that the message was generated by a
model invocation. A capability result message is not model-generated merely
because a model or agent may have caused the capability invocation.

### 8. Authorship Remains Separate

The operation does not define authorship, assistant identity, tool identity,
speaker roles, transcript roles, or UI labels.

The optional actor id remains operational provenance for the write. It is not
durable message authorship. A future `core.message.authored_by` runtime
boundary may add semantic authorship separately.

### 9. Context Inclusion Is Not Changed

ADR-106 must not change context selection, context assembly, or model request
behavior.

Once recorded, the capability result is an ordinary `core.message` with valid
text content. Existing trusted local context-window behavior may see it only
because it is a conversation message and only when an explicit context-window
or context-bound model-turn operation selects recent text messages under its
own accepted rules.

The provenance relation does not itself make the result eligible for model
context, force inclusion, or bypass future context assembly binding. Future
context assembly may treat capability-result provenance specially, but that
requires a later ADR.

### 10. No Tool-Call Request Semantics

This ADR does not define how a model requests a capability invocation.

It does not add:

- model tool-call output blocks;
- tool argument schemas;
- provider-specific tool-call adapters;
- MCP semantics;
- a relation from a model invocation to a capability invocation;
- turn, episode, run, or move grouping for tool loops.

Those are separate causality and orchestration boundaries.

### 11. Multimodal Results Remain Deferred

The first operation records only `core.message.content.v1` text blocks.

Capability results may later be represented as images, audio, video, files,
objects, artifacts, URLs, generated apps, device state, or future world
references. Those content schemas and relations are not accepted here.

### 12. Readback Remains Existing Message Readback

The first slice does not need a new dedicated result-message query.

Existing message inspection and relation inspection primitives can prove the
message graph. A later read-only provenance query may be useful, but it
should not be required for the initial recording operation.

## Expected CLI Shape

A later implementation may expose a trusted local CLI command such as:

```text
branespace conversations append-capability-result-message \
  <conversation-id> \
  --trace-event-id <event-id> \
  --text <sanitized-result-text>
```

The command name is illustrative. The implementation should follow existing
conversation command naming and output style.

The CLI should print ids and bounded metadata, not the result text.

## Validation Order

The operation should validate before writing:

1. trusted local command origin is allowed;
2. home is initialized;
3. core conversations source contract contains required contracts;
4. conversation exists and has type `core.conversation`;
5. trace event exists and has type `kernel.capability.invocation.traced`;
6. trace payload is a valid capability invocation trace payload;
7. text blocks are valid `core.message.content.v1` content;
8. object write and graph transaction can complete.

Validation order matters because missing authority, stale source contracts,
wrong trace ids, or invalid content should not create partial conversation
messages.

## Testing Requirements

The first implementation should prove:

1. a successful command appends one message and records the
   `core.message.generated_by_capability_invocation` relation;
2. the relation uses `message` and `capability_invocation_event` participant
   roles;
3. missing, wrong-type, or malformed trace events create no message;
4. a stale core conversations source contract creates no message;
5. invalid text content creates no message;
6. result DTOs and CLI output do not leak submitted text by default;
7. no HTTP route, Web Shell behavior, provider tool API, context assembly
   runtime, model tool-call vocabulary, migration, table, or projection is
   added.

## Relationship To Existing ADRs

ADR-034 remains valid: capability invocation is a generic provider execution
path, not a tool runtime.

ADR-035 remains valid: capability invocation traces are metadata-only.

ADR-073 remains valid: `model.infer` remains text-first and has no tool-call
blocks.

ADR-088 through ADR-091 remain valid: messages are branes with content
references, not transcript rows.

ADR-092 and ADR-102 remain valid: model-turn operations record model
invocation provenance separately.

ADR-098 through ADR-101 remain valid: context assembly roles, profiles, and
binding remain future boundaries.

ADR-103 and ADR-104 remain valid: authorship is separate from operational and
production provenance.

ADR-105 remains valid: this ADR implements only the narrow trusted local
runtime use of the accepted capability-result message provenance relation.

## Non-Goals

ADR-106 does not add or accept:

- provider-specific tool-call APIs;
- model tool-call or tool-result blocks;
- automatic capability invocation;
- automatic result-message creation from capability responses;
- raw capability response persistence;
- artifact creation;
- object writes beyond normal message content storage;
- multimodal result content;
- HTTP routes;
- Web Shell behavior;
- context assembly behavior;
- automatic model-context inclusion;
- memory extraction;
- semantic search;
- embeddings;
- agentic runtime behavior;
- jobs/runs/moves orchestration;
- turn or episode grouping;
- model-requested capability causality;
- streaming or partial outputs;
- trust, verification, confidence, or fact-check semantics;
- new brane types;
- new event types;
- migrations, tables, or projections.

## Consequences

The project gains a minimal way to represent capability results as durable
conversation messages while preserving source, event, and graph provenance.

The tradeoff is that the system still cannot execute a model-requested tool
loop. That is intentional. After this slice, branespace can record the result
side of a capability invocation, but it still needs separate ADRs for:

- model-requested capability invocation causality;
- provider-specific tool-call mapping;
- agentic run/move grouping;
- context assembly treatment of capability-result messages;
- multimodal or artifact-backed result content.
