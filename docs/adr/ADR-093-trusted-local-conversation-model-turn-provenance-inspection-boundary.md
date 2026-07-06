# ADR-093: Trusted Local Conversation Model Turn Provenance Inspection Boundary

Date: 2026-07-06

## Status

Proposed

## Context

ADR-080 accepted metadata-only durable model invocation facts. Model
invocation events record provider/model/authority lifecycle metadata, but they
must not store prompt text, output text, raw provider requests, raw provider
responses, headers, secret refs, secret values, or object bytes.

ADR-088 through ADR-091 accepted the first durable conversation/message graph:

```text
core.conversation
core.message
core.conversation.has_message
core.message.has_content_object
core.message.content.v1
```

ADR-092 accepted the first trusted local conversation model turn. That turn
links submitted and generated messages to the terminal model invocation event
through explicit relation contracts:

```text
core.message.used_as_model_invocation_input
core.message.generated_by_model_invocation
```

The repository can now create a real local loop:

```text
trusted local input
-> durable user message
-> capability-backed model.infer invocation
-> durable output message
-> provenance relations to the terminal model invocation event
```

The next product pressure is not broader chat behavior. The immediate need is
to inspect the facts created by this loop during dogfood and early substrate
debugging. Operators need to answer:

```text
Which model invocation was this message used as input for?
Which model invocation generated this output message?
Which messages are linked to this terminal model invocation event?
```

without reading prompt/output content by default and without adding another
mutation surface.

## Problem Statement

ADR-092 result metadata exposes relation ids for one command result, but that
metadata is not a durable read model. After the CLI output is gone, a trusted
local operator currently has to inspect raw SQLite tables or stitch together
separate message, relation, and model-event reads manually.

The unsafe shortcut is adding a chat-turn table or transcript projection such
as:

```text
conversation_turns(input_message_id, output_message_id, provider, model, text)
```

That would duplicate graph truth, imply turn semantics not yet accepted, and
put message content or provider results too close to operational metadata.

The opposite danger is jumping straight to HTTP/Web Shell conversation
inspection. That would make a diagnostic read path look like product UI
behavior before roles, authorship, current conversation, history assembly,
content reveal, and shell authority are designed.

The required first shape is a narrow trusted local read-only inspection
boundary over existing durable truth:

```text
message brane or terminal model event
-> provenance relations
-> terminal model invocation metadata
-> linked message ids
```

## Options Considered

### Option A: Manual SQLite Dogfood Only

Do not add any read service. Validate ADR-092 by manually querying SQLite
tables during local dogfood.

This is rejected as the main direction. Manual SQLite inspection is useful for
development, but it is too brittle to become the first operational diagnostic
path.

### Option B: Trusted Local Provenance Inspection Service And CLI

Add a read-only app-service and trusted local CLI output that inspect existing
message/model-invocation provenance relations. Support inspection from either
a message id or a terminal model invocation event id. Return metadata only.

This is the chosen option.

### Option C: Conversation Turn Projection

Add a durable projection table that pre-joins input message, output message,
terminal event, provider, model, and status.

This is rejected for this ADR. A projection may become useful later, but the
first readback should prove the relation graph before accepting a turn-level
read model.

### Option D: HTTP Or Web Shell Provenance UI

Expose model-turn provenance through the local HTTP surface or temporary Web
Shell.

This is rejected for this ADR. The next slice is diagnostic and trusted local.
HTTP/Web Shell behavior needs a separate ADR because it changes authority,
idempotency, UX, content reveal, and onboarding boundaries.

## Decision

Use Option B.

branespace accepts a trusted local conversation model-turn provenance
inspection boundary:

> A trusted local read-only operation may inspect existing provenance
> relations between `core.message` branes and terminal
> `kernel.model.invocation.*` events. It may return linked message ids,
> relation ids, relation types, event ids, terminal event types, event
> sequence numbers, terminal states, selected provider ids, selected provider
> plugin ids, selected model ids, caller plugin ids, and bounded sanitized
> terminal metadata. It must not return message content, prompt text, model
> output text, raw provider payloads, secrets, settings values, or object
> bytes.

The first implementation should expose this as an app-service plus trusted
local CLI command only. It must not add HTTP routes, Web Shell behavior,
mutation, transcript tables, turn projections, context assembly, memory,
agents, tools, streaming, retries, or provider defaults.

## Boundary Rules

### 1. Read-Only Diagnostic Boundary

The inspection operation must not append events, create branes, create
relations, write objects, update projections, initialize homes, activate
plugins, grant permissions, load plugin runtime code, call providers, or
resolve secrets.

It reads already persisted durable facts only.

### 2. Two Inspection Anchors

The first read path may support exactly these anchors:

```text
message_id
terminal_event_id
```

`message_id` inspection reads provenance relations where the message brane is
the `message` participant.

`terminal_event_id` inspection reads provenance relations where the model
invocation terminal event is the `model_invocation_event` participant.

The operation does not inspect arbitrary relation types, arbitrary brane
neighborhoods, non-terminal model events, capability traces, provider-specific
events, or conversation windows.

### 3. Accepted Relation Types

The accepted relation types are:

```text
core.message.used_as_model_invocation_input
core.message.generated_by_model_invocation
```

The read path must treat malformed relation participants as diagnostic
errors, not as exceptions that leak raw data.

### 4. Terminal Event Metadata Is Bounded

When a linked terminal model invocation event is found and valid, the
inspection result may expose safe metadata already accepted by ADR-080:

```text
event id
event type
event sequence
terminal state
caller plugin id
selected provider id
selected provider plugin id
selected model id
request schema id
response schema id
provider class
data egress class
connection type id
authority scope schema id
authority scope digest
terminal reason
```

Provider usage summaries and provider trace summaries should remain omitted
from the first CLI surface unless a later design accepts their exact bounded
display shape.

Invalid or malformed terminal event payloads must produce a bounded state such
as `terminal_event_invalid`. Errors must not echo payload JSON.

### 5. Message Content Is Out Of Scope

The provenance inspection result must not reveal message content, even with an
`--include-content` flag. Content reveal already belongs to the accepted
message inspection and conversation window read paths.

Operators who need content during local debugging can explicitly call the
existing message/content read commands separately. This keeps provenance
inspection metadata-only by construction.

### 6. No Source Manifest Requirement For Reads

Inspection of already persisted graph facts must not require plugin source
roots or active source catalog discovery.

The implementation may use first-party relation type constants in source code,
but it must not read `plugins/` directly, import from top-level `plugins/`, or
runtime-load `ai.branespace.core.conversations`.

### 7. Dogfood Procedure Is Validation, Not Product Behavior

ADR-093 expects a real local dogfood pass after implementation, preferably
against an isolated temporary home first:

```text
init local home
install/enable/activate required source plugins
configure a provider connection
grant exact provider/model authority
create a conversation
run conversations model-turn
inspect provenance from the user message, output message, and terminal event
```

This dogfood is verification of the substrate. It does not accept a final
onboarding flow, Web Shell interaction model, default provider, default model,
assistant identity, or main conversation.

## Non-Goals

ADR-093 does not add or accept:

- implementation code;
- HTTP routes;
- Web Shell behavior;
- mutation commands;
- source plugin discovery changes;
- runtime plugin loading changes;
- transcript tables;
- conversation-turn projection tables;
- message roles;
- durable authorship;
- participant model;
- context-window assembly;
- message ordering beyond existing window cursors;
- main, infinite, current, active, inbox, or project conversation semantics;
- memory, embeddings, semantic search, tools, agents, or streaming;
- model retries, cancellation, recovery, or background workers;
- provider defaults, model defaults, model catalogs, or model routing changes;
- content reveal inside provenance inspection;
- persistence of prompt text or model output inside model invocation events.

## Consequences

branespace gains a small operational readback path for the first real
conversation/model loop. This makes ADR-092 dogfoodable without adding product
UI or new behavior.

The next implementation plan should add focused tests for message-anchored and
terminal-event-anchored provenance inspection, a small read-only app-service,
CLI JSON output, architecture guards against HTTP/Web Shell/mutation drift,
and a bounded manual dogfood checklist.
