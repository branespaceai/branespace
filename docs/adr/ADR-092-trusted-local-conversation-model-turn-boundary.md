# ADR-092: Trusted Local Conversation Model Turn Boundary

Date: 2026-07-05

## Status

Proposed

## Context

ADR-073 accepted the text-first `model.infer.request.v1` and
`model.infer.response.v1` contracts. ADR-079 accepted exact provider/model
scoped invocation authority. ADR-080 accepted metadata-only durable model
invocation facts. ADR-082 through ADR-087 then proved trusted local model
invocation through explicit caller, provider, model, authority, connection,
vault, official OpenAI, and local Ollama boundaries.

ADR-088 through ADR-091 accepted the first conversation/message graph:

```text
core.conversation
core.message
core.conversation.has_message
core.message.has_content_object
core.message.content.v1
```

and added trusted local creation, append, read, and bounded window behavior.
The repository can now persist conversation message content and can invoke a
real model provider, but those two paths are still separate.

The next product pressure is the first real human/AI interaction loop:

```text
trusted local user input
-> durable conversation message
-> capability-backed model inference
-> durable model-output message
-> bounded conversation window readback
```

This must still be a substrate slice, not a chat application. It must not
introduce assistant identity, message roles, conversation history assembly,
memory, agents, tool calls, streaming, HTTP/Web Shell behavior, main/infinite
conversation semantics, or provider defaults.

## Problem Statement

branespace needs a first trusted local conversation model turn boundary before
any Web Shell conversation plane, agentic harness, memory projection, or
interactive visualization plane can depend on model output appearing as a
durable message.

The unsafe shortcut is:

```text
conversation_id + prompt
-> direct provider call
-> append response text into a transcript row
```

That shortcut would bypass capability authority, collapse message content into
text rows, hide model invocation provenance, and make provider output look
like chat UI state instead of graph facts.

The opposite danger is implementing the full chat runtime now: context window
assembly, role labels, participant models, main conversation, streaming,
memory retrieval, tool use, agentic orchestration, and UI behavior. Those
decisions need separate ADRs.

The required first shape is a narrow app-service composition over accepted
contracts:

```text
existing conversation graph append
+ accepted model.infer invocation
+ model-output message append
+ explicit message/invocation provenance relations
```

## Options Considered

### Option A: Direct Provider Call From Conversation Service

Have a conversation command call OpenAI, Ollama, Anthropic, Gemini, or another
provider adapter directly.

This is rejected. It bypasses the plugin/capability/permission/runtime
substrate and would make conversation behavior know concrete providers.

### Option B: Atomic Chat Turn Transaction

Wrap user message append, provider invocation, and model-output append in one
all-or-nothing operation.

This is rejected. A provider call is an external side effect and cannot be
rolled back by SQLite. Pretending the turn is atomic would obscure crash and
failure truth.

### Option C: Model Turn Without Durable Provenance

Append the user message, invoke the model through `model.infer`, and append
the model output as another message without linking the output to the model
invocation fact.

This is rejected as the serious boundary. It is small, but it loses the exact
durable connection between a model-produced message and the provider/model
authority fact that produced it.

### Option D: Trusted Local Model Turn With Event-Linked Messages

Compose existing trusted local conversation append and model invocation
services. Append a user message only after local command, graph, and model
admission checks pass. Invoke the model through `model.infer`. Link the user
message to the model invocation terminal event when one is available. Append a
model output message only after a validated successful model response and
successful required tracing. Link the output message to the successful model
invocation terminal event through an explicit relation contract.

This is the chosen direction for the proposed boundary.

## Decision

Use Option D.

branespace adopts this proposed boundary:

> A trusted local conversation model turn is a transport-neutral app-service
> composition that appends a user text message to an existing conversation,
> invokes `model.infer` through the existing capability-backed path, and
> appends a model-output text message only after a validated successful model
> response. The model-output message is durable conversation content. Model
> invocation events remain metadata-only. Provenance is represented by an
> explicit input relation from the submitted message to the model invocation
> terminal event and, on success, an explicit output relation from the
> generated message to the successful model invocation terminal event.

The first implementation, if accepted later, should expose this as a trusted
local CLI/app-service operation only. It must not add HTTP routes, Web Shell
behavior, streaming, context assembly from prior messages, memory, agents,
tool calls, provider defaults, model defaults, or assistant identity.

## Boundary Rules

### 1. Existing Conversation Only

The first model-turn operation targets an existing `core.conversation` brane.

It must not create a conversation implicitly, choose a current conversation,
create a main/infinite conversation, create projects, define inbox semantics,
or select an active thread.

### 2. Explicit Caller, Provider, And Model

The operation must require the same explicit model invocation inputs accepted
by ADR-082 and ADR-083:

```text
caller plugin id
provider id
model id
```

It must not introduce a hidden assistant caller, CLI caller, default provider,
default model, provider router, model catalog, or automatic authority grant.

The caller may be `ai.branespace.core.local_model_caller`, but only when the
trusted local operator supplies that caller id explicitly and the existing
plugin lifecycle, capability requirement, connection, and scoped authority
rules admit the call.

### 3. Admission Before User Message Append

The operation should perform local validation and model admission before
appending the user message:

- trusted local command origin is allowed;
- the database exists and is initialized;
- the core conversations source contract is available;
- the target conversation exists and has type `core.conversation`;
- the submitted text is valid `core.message.content.v1` text content;
- the model request can be built as `model.infer.request.v1`;
- capability routing, caller activation, provider selection, and scoped model
  authority admit the operation.

If these checks fail before provider execution is possible, the command should
append no conversation message.

### 4. User Message Is Durable Before Provider Execution

After admission succeeds, the user input becomes a durable message graph fact:

```text
core.message brane
core.message.content.v1 object
core.conversation.has_message relation
core.message.has_content_object relation
```

This happens before provider execution. If provider execution later fails,
the user message remains because it is real local user intent that entered the
conversation.

The user message actor may use the trusted local actor id when supplied. This
does not define message authorship, participants, roles, or UI labels.

### 5. Model Invocation Uses Existing Capability Path

The model call must delegate to the existing model inference app-service path
that enforces:

- `model.infer.request.v1` validation;
- caller plugin requirement;
- provider routing;
- scoped provider/model authority;
- operation-scoped connection secret resolution;
- metadata-only `kernel.model.invocation.*` events;
- generic capability invocation tracing;
- `model.infer.response.v1` validation.

The conversation turn service must not duplicate provider routing, permission
logic, secret resolution, provider HTTP calls, or response-contract
validation.

### 6. First Request Uses Only The Submitted Text

The first model-turn request sends only the submitted text as the model input.

It must not assemble prior conversation messages, read conversation windows as
prompt context, add hidden system prompts, use memory, perform compaction,
attach files, send objects, include artifacts, call tools, or execute an
agentic harness.

Conversation context assembly requires later accepted semantics for ordering,
authorship, roles, context policy, compaction, and content reveal.

### 7. Output Message Only On Valid Successful Model Result

A model-output message may be appended only when:

- provider execution succeeds;
- the response conforms to `model.infer.response.v1`;
- required durable model invocation facts were recorded;
- required generic tracing completed successfully;
- every text output block selected for persistence is valid
  `core.message.content.v1` text content.

The output is persisted as a new `core.message` with a canonical
`core.message.content.v1` object and normal conversation/message/content
relations. Multiple model response text output blocks may be represented as
multiple text blocks inside the single message content object when all blocks
are valid for `core.message.content.v1`.

If provider execution fails, response validation fails, started/terminal model
events cannot be recorded, tracing fails, or output graph recording fails, the
operation must return a sanitized failure summary. It must not append a fake,
empty, partial, or error-looking model-output message.

The model-output message actor should be the caller plugin id. This is
provenance metadata, not an accepted assistant identity or message role.

### 8. Message/Invocation Provenance Uses Relations To Terminal Events

The first durable input provenance relation should be:

```text
core.message.used_as_model_invocation_input
```

Expected participants:

```text
role=message,                 target_type=brane, target_id=<user-message-id>
role=model_invocation_event,  target_type=event, target_id=<terminal-event-id>
```

The relation means:

```text
this message was used as input to the model invocation represented by this
terminal event
```

The first durable output provenance relation should be:

```text
core.message.generated_by_model_invocation
```

Expected participants:

```text
role=message,                 target_type=brane, target_id=<output-message-id>
role=model_invocation_event,  target_type=event, target_id=<completed-terminal-event-id>
```

The relation means:

```text
this message was generated by the model invocation represented by this
successful terminal event
```

It does not mean:

- the message is an assistant;
- the message is current;
- the model invocation event stores output text;
- the output is the only possible response to the input;
- the input message was the only possible context forever;
- retry, supersession, edit, deletion, or ranking semantics;
- conversation history or context semantics.

Both relations should be declared as inert source contract data before runtime
creates them. Both relation types should be declared by
`ai.branespace.core.conversations` because they extend `core.message`
provenance vocabulary. Runtime code must not create undeclared magic relation
names.

### 9. Model Invocation Events Stay Metadata-Only

ADR-080 remains intact. Model invocation events must not store prompt text,
model output text, raw provider request bodies, raw provider response bodies,
headers, secret refs, secret values, or object bytes.

The existing model invocation payload flags remain about model-invocation
event payload persistence. Persisting a model response as message content is
represented by the message graph and provenance relations, not by putting
response data into the model invocation event.

### 10. Default Output Is Metadata-First

The first command should return graph and invocation metadata by default:

- conversation id;
- user message id;
- user content object id;
- model invocation id;
- selected provider id;
- selected provider plugin id;
- selected model id;
- model-output message id when created;
- output content object id when created;
- input provenance relation id when created;
- output provenance relation id when created;
- sanitized failure reason when applicable.

It may reveal model output text only under an explicit trusted local reveal
flag. It must not echo user input or model output in errors.

## Failure Semantics

The operation has three phases:

```text
pre-admission
post-admission user-message append
provider execution and output append
```

Rules:

1. If pre-admission fails, append no message.
2. If user message append fails, do not call the provider.
3. If the model started event cannot be recorded, do not call the provider;
   keep the already appended user message and return a sanitized failure.
4. If the provider fails after the started event, keep the user message and
   append no output message.
5. If the provider succeeds but the response is invalid, keep the user message
   and append no output message.
6. If required tracing fails after a valid model response, keep the user
   message and append no output message in the first slice. If a model
   terminal event was recorded, the implementation may still record the input
   provenance relation.
7. If output message append or output provenance relation creation fails after
   a valid model response, keep the user message and return a sanitized
   failure.
8. The first slice does not retry provider calls automatically.

These rules intentionally reject all-or-nothing turn semantics because the
external provider side effect cannot be rolled back.

## Non-Goals

ADR-092 does not add or accept:

- implementation code;
- HTTP routes;
- Web Shell conversation controls;
- streaming tokens;
- assistant identity;
- message roles;
- participant model;
- message ordering beyond ADR-091 traversal cursor behavior;
- prior-message context assembly;
- memory retrieval;
- semantic search or embeddings;
- artifacts or generated apps;
- tool calls;
- agentic engine behavior;
- background workers;
- retries, cancellation, or recovery;
- main, infinite, current, active, inbox, or project conversation semantics;
- provider defaults, model defaults, or model catalogs;
- provider-specific conversation APIs;
- object upload/import paths;
- hidden prompt templates or system prompts.

## Consequences

The project gains a clean proposed bridge between the real model-provider
loop and the durable conversation graph without turning branespace into a
chat transcript app.

The next step after accepting this ADR is a focused implementation plan. That
plan should first make any required model invocation terminal event ids
available to the app-service result, add or update the source relation
contract, then implement the trusted local model-turn app-service and CLI with
tests that prove failure boundaries and metadata-only event discipline.
