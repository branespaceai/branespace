# Trusted Local Conversation Model Turn Boundary Design

Date: 2026-07-05

## Status

Draft for review. Intended companion to proposed ADR-092.

## Target ADR

ADR-092: Trusted Local Conversation Model Turn Boundary

## Goal

Define the first boundary that composes the accepted conversation graph with
the accepted model inference capability path.

The design answers one question:

```text
How can branespace run one trusted local human-to-model conversation turn
without turning the kernel into chat behavior or bypassing plugin/capability
authority?
```

The answer is:

```text
trusted local command
-> existing conversation/message graph append
-> existing model.infer capability-backed invocation
-> existing conversation/message graph append for model output
-> explicit message/invocation provenance relations
```

## Current State

The repository currently has:

- source-only `ai.branespace.core.conversations` declaring
  `core.conversation`, `core.message`,
  `core.conversation.has_message`, and
  `core.message.has_content_object`;
- canonical `core.message.content.v1` object bytes with text blocks only;
- trusted local creation of a conversation with one text message;
- trusted local append of a text message to an existing conversation;
- bounded conversation windows over a generic relation-adjacency projection;
- trusted local model invocation through `model.infer`;
- explicit caller, provider, and model selection;
- exact provider/model scoped authority;
- metadata-only model invocation lifecycle events;
- generic capability invocation traces;
- real provider runtime paths for OpenAI and local Ollama.

The repository does not have:

- a command that appends user input and model output in one conversation turn;
- durable relation provenance between submitted/generated messages and model
  invocation terminal events;
- assistant identity;
- message roles;
- conversation history assembly into prompts;
- streaming;
- tool calls;
- memory;
- HTTP or Web Shell conversation turns.

## Recommended Design

Accept a trusted local model-turn boundary as app-service composition, not as
new kernel behavior.

The future operation should target an existing conversation and require:

```text
conversation id
input text
caller plugin id
provider id
model id
trusted local command origin
optional actor id
```

It should perform local command, graph, content, model request, routing, and
authority admission before appending the user message. If admission fails, no
conversation mutation occurs.

After admission, it should append the user message as normal conversation
graph truth. It should then invoke the selected model only through the
existing `model.infer` path. If the model call succeeds with a valid
`model.infer.response.v1` response and required tracing succeeds, the service
should append one model-output message using `core.message.content.v1`.

The submitted message should be linked to the model invocation terminal event
when one is available:

```text
core.message.used_as_model_invocation_input
```

The model-output message should be linked to the successful model invocation
terminal event by a second declared relation:

```text
core.message.generated_by_model_invocation
```

These relations are provenance. They are not authorship, assistant identity,
conversation ordering, current-version behavior, retry behavior, or proof that
the model invocation event stores prompt or output text.

## Design Options

### Option A: Direct Provider Call From Conversation Service

Rejected. It would bypass `model.infer`, scoped authority, runtime provider
selection, durable model invocation facts, connection/vault resolution, and
provider contract validation.

### Option B: Atomic Chat Turn

Rejected. SQLite cannot roll back an external provider side effect. An atomic
shape would lie about the failure boundary and would make retry behavior
dangerous.

### Option C: Compose Existing Services Without Provenance

Rejected as the serious boundary. It would append a model-produced message
but leave no durable graph connection to the model/provider authority fact
that produced it.

### Option D: Compose Existing Services With Event-Linked Messages

Recommended. It keeps the model provider path and conversation graph path
separate, then joins them through declared relations to the model invocation
terminal event.

## Data Flow

Conceptual successful flow:

```text
1. Validate trusted local command origin.
2. Validate initialized home and existing core.conversation brane.
3. Validate input text as core.message.content.v1-compatible content.
4. Build model.infer.request.v1 from the submitted text and selected model id.
5. Pre-admit capability route, caller activation, provider selection, and
   scoped model authority.
6. Append user message graph facts.
7. Invoke model.infer through the existing model inference app service.
8. Require valid successful model.infer.response.v1 output and successful
   required tracing.
9. Append model-output message graph facts.
10. Create core.message.used_as_model_invocation_input relation from the
    submitted message to the model invocation terminal event when one is
    available.
11. Create core.message.generated_by_model_invocation relation from the output
    message to the completed model invocation terminal event.
12. Return metadata-first result.
```

The first model request uses only the submitted text. It must not read prior
conversation windows, construct hidden history, add system prompts, perform
memory lookup, attach files, or invoke tools.

## Output And Reveal Policy

Default result data should be metadata-first:

```text
conversation_id
user_message_id
user_content_object_id
model_invocation_id
selected_provider_id
selected_provider_plugin_id
selected_model_id
model_output_message_id
output_content_object_id
input_provenance_relation_id
output_provenance_relation_id
state
reason
```

The command may reveal model output text only with an explicit trusted local
flag. Errors must not echo user input or model output.

This mirrors the existing conversation read discipline: content reveal is
explicit, while graph inspection is safe by default.

## Failure Semantics

Pre-admission failures append no message. Examples:

- command origin denied;
- conversation missing or wrong brane type;
- core conversations source contract unavailable;
- input text invalid;
- model request invalid;
- caller inactive or not requiring `model.infer`;
- provider missing;
- scoped authority missing.

After admission, the user message is durable before provider execution. If the
model cannot complete, the user message remains and no output message is
created.

Output message creation requires:

- provider execution succeeded;
- response validates as `model.infer.response.v1`;
- required model invocation facts are recorded;
- required generic trace recording succeeds;
- every text output block selected for persistence is valid
  `core.message.content.v1` text content;
- output message graph and output provenance relation are recorded.

The first slice does not retry provider calls and does not create synthetic
error messages.

## Provenance Contract

The input relation:

```text
core.message.used_as_model_invocation_input
```

should use participants:

```text
role=message,                target_type=brane, target_id=<user-message-id>
role=model_invocation_event, target_type=event, target_id=<terminal-event-id>
```

It means the submitted message was used as input to the model invocation
represented by that terminal event.

The output relation:

```text
core.message.generated_by_model_invocation
```

should use participants:

```text
role=message,                target_type=brane, target_id=<output-message-id>
role=model_invocation_event, target_type=event, target_id=<completed-terminal-event-id>
```

It means the output message was generated by the model invocation represented
by that successful terminal event.

Both relations should be declared by `ai.branespace.core.conversations`
because they extend `core.message` provenance vocabulary. Runtime code must
not create undeclared relation names.

## Architecture Boundaries

Kernel:

- no new chat service;
- no provider-specific behavior;
- no conversation model-turn orchestration;
- existing abstract branes, relations, events, and command policy remain the
  substrate.

Data layer:

- only generic SQLite persistence and migrations if the implementation needs
  relation or event read support;
- no transcript table;
- no conversation-specific model-output table.

App services:

- own the transport-neutral orchestration;
- compose existing conversation append and model inference operations;
- expose DTOs with sanitized metadata.

CLI:

- may expose a trusted local command after ADR/spec acceptance and plan
  approval;
- should default to metadata-first output;
- may reveal model output only with an explicit flag.

HTTP and Web Shell:

- out of scope for this boundary.

Plugins:

- caller remains explicit;
- providers remain plugin-mediated;
- source contract declaration stays inert;
- no direct imports from top-level `plugins/`.

## Testing Strategy

The later implementation plan should include tests that prove:

- pre-admission failures append no conversation message;
- provider execution is not attempted if user message append fails;
- user message remains when provider execution fails after admission;
- response-invalid and trace-failure paths append no model-output message;
- successful turns append exactly two messages: user input and model output;
- output message content is stored as `core.message.content.v1`;
- model invocation events remain metadata-only and do not contain prompt or
  output text;
- input provenance relation targets a model invocation terminal event when
  available;
- output provenance relation targets a completed model invocation terminal
  event;
- CLI output omits content by default and reveals output only under explicit
  local authority;
- no HTTP routes or Web Shell behavior are added;
- architecture guards still prevent transcript tables and direct plugin
  imports.

## Deferred Decisions

The following need later ADRs:

- message roles and participant/authorship vocabulary;
- conversation history assembly into model context;
- main/infinite/current conversation semantics;
- assistant identity;
- streaming model output;
- cancellation and retries;
- context compaction;
- memory retrieval;
- artifact references in messages;
- multimodal message content blocks;
- agentic harness integration;
- HTTP/Web Shell conversation turn surfaces;
- projection repair for provenance queries if needed.

## Next Step

Review and accept or revise ADR-092. Only after acceptance should we write an
implementation plan.
