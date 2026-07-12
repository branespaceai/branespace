# ADR-102: Trusted Local Context-Bound Conversation Model Turn Boundary

Date: 2026-07-07

## Status

Accepted

Clarified on 2026-07-10: this host composer is frozen as a trusted-local
diagnostic bridge. It must not become a product-authoritative conversation path
or gain HTTP/Web Shell/default-stage exposure before deterministic plugin
context/stage binding exists.

Implementation status: implemented as a separate trusted local app-service
and CLI command. No HTTP route, Web Shell behavior, runtime context assembly
provider, profile brane, binding plan table, resolver, `ContextPacket`,
`ContextTrace`, memory, search, compaction, tool use, agent runtime, prompt
template, system prompt, assistant identity, message role model, or provider
default is accepted by this ADR.

## Context

ADR-092 accepted the first trusted local conversation model turn. That command
intentionally sends only the submitted text to `model.infer` and links the
submitted and generated messages to a terminal model invocation event.

ADR-093 accepted read-only provenance inspection for those message/invocation
relations. ADR-094 accepted local-main/latest-window conversation mechanics.
ADR-095 accepted that conversation-stage behavior should be plugin-owned or
plugin-shaped, not kernel business logic. ADR-096 then accepted a bounded
read-only context preview that can select recent valid text message content
under explicit structural budgets, but it explicitly deferred sending that
context to a model provider.

ADR-097 through ADR-101 accepted the broader context assembly stop line:

```text
plugin activation is availability, not selection
context assembly roles are source contracts, not runtime participation
profiles are intended configuration, not execution
binding plans are operation-scoped
authoritative context assembly requires deterministic binding
```

The repository now has enough substrate to run real model turns and preview
bounded recent context, but not enough accepted machinery for full runtime
context assembly. The accepted implemented step is therefore a narrow trusted
local bridge that can dogfood real context-bound model turns without
pretending to be the final plugin context assembly runtime.

## Problem Statement

branespace needs to test the practical value and risk of including recent
conversation messages in model requests. The existing submitted-text-only
model turn is not enough for a usable conversational loop, but jumping
directly to a context resolver, profile store, Web Shell chat UI, memory
retrieval, or agentic harness would add too many moving parts at once.

The unsafe shortcut is:

```text
latest conversation window
-> concatenate hidden history
-> call provider
-> append output
```

That collapses readback into prompt policy, hides external egress, and creates
model request content that is not represented by durable provenance.

Another unsafe shortcut is:

```text
one source context.composer exists
-> use it automatically
```

That violates ADR-097 through ADR-101. Source declarations do not select
runtime participants, and a single available participant is still only
available.

The required first shape is smaller:

```text
explicit trusted local command
-> bounded preview-style prior-message selection
-> submitted text appended as the new user message
-> model.infer request with selected prior text blocks plus submitted text
-> durable provenance for every message that entered the request
-> output message only after validated successful model response
```

## Options Considered

### Option A: Modify Existing `conversations model-turn`

Extend the existing command so it automatically includes recent prior
messages.

This is rejected. The existing command is a useful submitted-text-only
baseline. Changing it would make context inclusion ambient and would break the
clear ADR-092 invariant that only the submitted text enters the request.

### Option B: Add A Separate Trusted Local Context-Bound Command

Add a separate app-service and CLI operation that explicitly selects bounded
prior context before appending the submitted message, sends selected prior text
blocks plus the submitted text through `model.infer.request.v1`, and records
input provenance for every message included in the model request.

This is the chosen option.

### Option C: Implement Profile And Binding Runtime First

Implement context assembly profiles, operation binding plans, resolver
behavior, and context runtime providers before allowing any context-bound
model turn.

This is rejected for this step. It is likely the right long-term direction,
but it is too much machinery before the project has real feedback from a
minimal context-bound model turn.

### Option D: Web Shell Conversation UX First

Expose a conversation UI that sends recent history to providers.

This is rejected. UI behavior should sit on top of already inspectable
substrate. The accepted app-service and CLI slice proves durable selection and
provenance before adding Web Shell workflows.

## Decision

Use Option B.

branespace accepts a trusted local context-bound conversation model turn
boundary:

> A trusted local operation may explicitly compose a bounded set of prior
> conversation text messages using ADR-096-style selection, append the new
> submitted text as a durable message, invoke `model.infer` with selected
> prior text blocks followed by the submitted text block, and record durable
> input provenance relations from every message used as model input to the
> terminal model invocation event. This operation is a temporary app-service
> bridge, not the final context assembly runtime.

The existing `conversations model-turn` command remains unchanged and
submitted-text-only.

This acceptance permits diagnostic dogfood only. It does not authorize a
product conversation stage to treat host-selected context as authoritative.
Product use remains blocked until a runtime context/stage provider contract is
accepted and the operation deterministically binds the responsible plugin.

## Boundary Rules

### 1. Separate Explicit Operation

The context-bound model turn must be a separate operation from the existing
submitted-text-only model turn.

It must not silently alter existing `conversations model-turn` behavior, and
it must not run merely because a source context assembly plugin is installed,
enabled, or activated.

The first surface may be a trusted local CLI/app-service operation only.

### 2. Existing Conversation Only

The operation targets an existing `core.conversation` brane.

It must not create a conversation implicitly, choose a current conversation,
create or select the local main conversation, create projects, define inbox
semantics, or infer UI stage state.

### 3. Explicit Caller, Provider, Model, And Budgets

The operation must require the same explicit model invocation inputs as
ADR-092:

```text
caller plugin id
provider id
model id
```

It must also require explicit or defaulted structural context budgets:

```text
message_limit
text_character_budget
```

Defaults may match ADR-096 context preview defaults, but they must remain
visible in result metadata. The operation must not introduce provider
defaults, model defaults, hidden caller defaults, model catalogs, automatic
authority grants, or provider routing expansion.

### 4. Context Selection Before Submitted Message Append

Prior context selection must happen before the submitted text is appended as a
new message.

This prevents the newly submitted message from appearing twice: once as prior
context and once as current input.

Selection should reuse the ADR-096 latest-window discipline:

```text
fetch at most message_limit + 1 relation-adjacency rows
decode content only for bounded candidates
include only valid core.message.content.v1 text blocks
apply whole-message text budget newest-first
return selected messages oldest-to-newest
```

The submitted text is not selected from the prior context preview. It is
validated separately and becomes the final input block.

### 5. Empty Context Fails Cleanly

If bounded prior context selection includes zero prior messages, the
context-bound operation should fail cleanly before appending the submitted
message or calling the provider.

The existing submitted-text-only model turn already covers the no-context
case. A context-bound command should not silently degrade into that command,
because doing so would hide that no prior context entered the request.

A later ADR may accept an explicit fallback flag, but there is no implicit
fallback in this boundary.

### 6. Model Request Shape

The model request must stay within the existing `model.infer.request.v1`
contract.

The first request shape is:

```text
input = [
  selected prior context text block 1,
  selected prior context text block 2,
  ...,
  submitted text block
]
```

No final prompt string is accepted. No role labels, authorship labels, system
messages, developer messages, memory blocks, tool results, artifacts,
multimodal objects, or provider-specific chat message schemas are accepted by
this ADR.

The implemented slice adds a small typed model-inference request builder that
accepts multiple text input blocks while preserving the existing
`model.infer.request.v1` schema. That builder does not add provider-specific
request semantics.

### 7. Durable Submitted Message Before Provider Execution

After pre-admission and non-empty context selection succeed, the submitted
text becomes a durable message graph fact before provider execution:

```text
core.message brane
core.message.content.v1 object
core.conversation.has_message relation
core.message.has_content_object relation
```

If provider execution later fails, the submitted message remains because it is
real local user intent.

### 8. Input Provenance For Every Included Message

Every message whose text entered the model request must be linked to the
terminal model invocation event through:

```text
core.message.used_as_model_invocation_input
```

This includes:

- each selected prior context message;
- the newly submitted message.

The relation means only:

```text
this message was used as input to the model invocation represented by this
terminal event
```

It does not define roles, authorship, current message, assistant identity,
turn grouping, prompt formatting, context packet identity, ranking,
supersession, edit, deletion, or retry semantics.

The first implementation should record all required input provenance
relations before appending the model-output message. If provenance recording
fails after provider execution, the operation must return a sanitized failure
and must not append the output message.

### 9. Output Message Semantics Stay ADR-092-Compatible

The model-output message may be appended only after:

- provider execution succeeds;
- the response conforms to `model.infer.response.v1`;
- required model invocation terminal facts were recorded;
- required tracing completed successfully;
- required input provenance relations were recorded;
- every selected output text block is valid for `core.message.content.v1`.

Output provenance continues to use:

```text
core.message.generated_by_model_invocation
```

The output message actor may remain the caller plugin id. This is provenance
metadata, not an accepted assistant identity or role model.

### 10. Metadata-First Result

The first result should be metadata-first and safe by default.

It may report:

- conversation id;
- selected prior context message ids;
- submitted message id;
- selected provider id;
- selected provider plugin id;
- selected model id;
- model invocation id;
- terminal event id and type;
- trace state and trace event id;
- output message id when created;
- context budget inputs and effective usage;
- included and omitted context counts;
- input provenance relation ids;
- output provenance relation id;
- sanitized failure reason.

It must not reveal submitted text, prior context text, output text, raw object
bytes, raw provider requests, raw provider responses, settings, secret refs,
or secret values by default.

An explicit trusted local reveal flag may reveal model output text if it
matches ADR-092 behavior. This ADR does not accept revealing prior context
text from the model-turn result; operators can use the existing context
preview command with explicit reveal for that diagnostic.

## Failure Semantics

The operation has these phases:

```text
pre-admission and context selection
submitted-message append
provider execution
input provenance recording
output-message append
output provenance recording
```

Rules:

1. If command authority, database validation, source contract validation,
   conversation validation, request validation, explicit provider selection,
   model admission, or context selection fails before provider execution, no
   submitted message is appended.
2. If zero prior context messages are selected, no submitted message is
   appended and no provider is called.
3. If submitted-message append fails, no provider is called.
4. If provider execution fails, keep the submitted message and append no
   output message.
5. If provider execution succeeds but response validation fails, keep the
   submitted message and append no output message.
6. If terminal event lookup fails, tracing fails, or required input
   provenance recording fails, keep the submitted message and append no output
   message.
7. If output-message append or output provenance recording fails, return a
   sanitized failure. The first implementation should avoid partial output
   provenance where possible by using the existing graph write transaction
   pattern.
8. The operation does not retry provider calls automatically.

These rules intentionally reject all-or-nothing turn semantics because a
provider call is an external side effect and cannot be rolled back by SQLite.

## Relationship To ADR-096

ADR-096 remains the read-only context preview boundary.

This ADR may reuse ADR-096 selection logic as a temporary host bridge, but it
does not promote ADR-096 preview output into a durable `ContextPacket` or a
final context assembly protocol.

If the selected context differs from a separately run preview because new
messages were appended between operations, the context-bound model turn result
must reflect what it actually selected for that operation.

## Relationship To ADR-097 Through ADR-101

This ADR does not implement the final context assembly runtime.

It does not add:

- runtime `context.*` providers;
- context assembly profile storage;
- binding plan storage;
- resolver services;
- manifest `claims`;
- structured role metadata;
- `ContextPacket` persistence;
- `ContextTrace` persistence.

The accepted bridge is justified only because it is explicit, trusted local,
bounded, metadata-first, and provenance-backed. It must not infer
participation from source context assembly declarations.

## Non-Goals

ADR-102 does not add or accept:

- implementation outside the accepted app-service and CLI slice;
- mutation of existing `conversations model-turn` behavior;
- HTTP routes;
- Web Shell behavior;
- runtime context assembly;
- context contributors, filters, scorers, rankers, packers, compactors,
  composers, or auditors;
- profile branes;
- binding plan branes or tables;
- resolver services;
- `ContextPacket` or `ContextTrace` persistence;
- memory retrieval;
- semantic search;
- embeddings;
- summaries or compaction;
- token estimation;
- prompt templates;
- system prompts;
- assistant identity;
- message roles;
- authorship;
- participant model;
- artifacts or generated apps;
- tool calls;
- agentic engine behavior;
- streaming tokens;
- provider-specific chat APIs;
- provider defaults;
- model defaults;
- model catalogs;
- retries, cancellation, recovery, or background workers;
- direct imports from top-level `plugins/`.

## Consequences

The project gains a narrow path to dogfood real context-bound model turns
without accepting the final context assembly system.

The tradeoff is that context-bound turns remain intentionally primitive:
bounded recent text only, no hidden fallback, no role semantics, no memory, no
compaction, and no resolver. That constraint is valuable. It lets branespace
test whether the existing graph, object store, model invocation facts, and
provenance relations are strong enough before adding profile and plugin
runtime complexity.

The implemented slice remains small and TDD-backed:

1. extends model inference request construction to support multiple text input
   blocks inside `model.infer.request.v1`;
2. adds a separate trusted local context-bound conversation model-turn
   app-service and CLI command;
3. reuses bounded context preview selection before submitted-message append;
4. records input provenance for every included message;
5. adds guards proving no HTTP/Web Shell/runtime context assembly/profile
   behavior was introduced.
