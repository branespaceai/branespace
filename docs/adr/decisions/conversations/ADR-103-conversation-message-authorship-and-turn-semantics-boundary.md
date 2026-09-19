# ADR-103: Conversation Message Authorship And Turn Semantics Boundary

Date: 2026-07-07

## Status

Accepted

Amended by ADR-134 on 2026-08-22 to admit the first explicit conversation-turn
brane, grouping relations, and closed lifecycle state machine. Authorship,
provider role, and UI labels remain separate and are not inferred.

## Context

ADR-088 makes messages durable communication-unit branes with authorless
content objects. Operational actor fields explain who caused a write, while
ADR-105 provenance explains which invocations used or produced a message.
Neither fact identifies the semantic person, agent, persona, tool, device, or
other identity represented as the message's author.

Provider request roles and shell labels also cannot become canonical message
truth. They are operation-specific mappings and derived views that will vary
across model providers, channels, agents, and interfaces.

## Decision

Message authorship is a durable semantic relation, separate from content,
operational actors, production provenance, provider roles, UI labels,
participation, and authority.

The inert `ai.branespace.core.conversations` source manifest declares:

```text
core.message.authored_by
```

with this shape:

```text
relation_type=core.message.authored_by
role=message, target_type=brane, target_id=<core.message-id>
role=author,  target_type=brane, target_id=<semantic-author-brane-id>
```

The relation means:

```text
this message is attributed to this durable semantic author identity
```

The declaration is source vocabulary only. No runtime authorship command,
author identity type, participant model, backfill, correction model, or shell
role is accepted here.

## Semantic Separation

The following facts answer different questions and must not be collapsed:

- **Content:** what payload objects the message references.
- **Operational actor:** who or what caused the write or operation.
- **Production/input provenance:** which model or capability invocation used
  or produced the message, as governed by ADR-105.
- **Authorship:** which semantic identity the message represents as author.
- **Provider role:** how an adapter maps facts into one provider request.
- **UI label:** how a surface renders the message for one view.
- **Participation:** membership, presence, subscription, read state, or other
  conversation involvement.
- **Authority:** permission or delegation to act as an identity.

An identity may occupy more than one category in a simple flow, but that
coincidence is not a shared invariant.

## Authorship Rules

1. `core.message.content.v1` remains authorless. Author, role, provider,
   model, participant, and display fields do not belong in message payload
   bytes.
2. The `message` participant targets a `core.message` brane.
3. The `author` participant targets a durable semantic brane, not a raw name,
   plugin id, provider id, model id, event id, object id, setting, or secret.
4. This ADR does not prescribe author brane types. Future types may represent
   local people, assistant personas, agents, contacts, channel identities,
   tools, devices, generated apps, organizations, or protected system
   identities only after their own contracts are accepted.
5. Missing authorship is valid. Reads must not fabricate it from event actors,
   command origins, caller plugins, model provenance, provider ids, adjacency,
   or content.
6. One relation instance names one author. Multiple raw authorship relations
   may exist, but this ADR defines no primary author, co-author, confidence,
   verification, conflict, supersession, or correction semantics. Consumers
   must surface ambiguity rather than silently select one.
7. No old message is backfilled or inferred under this boundary.
8. Authorship does not grant permission to act as, speak for, or impersonate
   the author. Delegation and protected identity use require explicit policy
   and authority.

Model production provenance never implies assistant authorship. A model,
provider, caller plugin, and user-facing assistant persona are distinct
identities. Likewise, a channel bridge or agent engine may write a message on
behalf of another semantic author without becoming that author.

Provider roles such as `user`, `assistant`, `system`, `developer`, or `tool`
are adapter-scoped. A bound context or provider adapter may derive such a role
for one operation, but the mapping must be explicit and traceable and must not
mutate message truth. Shell labels such as `Me`, `Assistant`, `Agent`, or
`Tool` remain derived unless backed by accepted semantic facts.

## Turn Semantics

A conversation turn is not a pair of adjacent transcript messages. It is a
possible future operation or interaction episode over durable graph facts.

A future turn may group submitted messages, selected inputs, model
invocations, capability invocations, capability results, agent moves, retries,
generated messages, external deliveries, and diagnostics. It may contain many
messages or no directly preceding user message.

The following do not define a turn:

- relation-adjacency or ingestion order;
- one user-looking message followed by one model output;
- provider role order;
- a model invocation alone;
- a provenance chain alone;
- shell row grouping.

No turn brane, relation, table, projection, state machine, or grouping
algorithm is accepted by this ADR. Existing chains remain evidence of what
happened, not a canonical turn identity.

## Consequences

Conversation messages remain valid across humans, agents, channels, tools,
devices, and multimodal workflows without adopting a chatbot role model.
Consumers must tolerate unknown or ambiguous authorship and must keep turns as
a separate future contract. This prevents incidental actor, provider, or UI
metadata from becoming durable identity or authority.
