# ADR-104: Message Authorship Source Contract Boundary

Date: 2026-07-07

## Status

Accepted

Implementation status: the `core.message.authored_by` source relation is
implemented in the inert `ai.branespace.core.conversations` manifest with
source-catalog and architecture guards. No runtime authorship creation, author
identity model, participant model, turn model, payload schema change,
migration, command, route, Web Shell behavior, context assembly behavior, or
provider-role mapping is accepted by this ADR.

## Context

ADR-088 accepted `core.message` as a durable communication-unit brane and
deliberately deferred authorship. ADR-089 kept message content payloads
authorless. ADR-091 accepted efficient conversation window traversal without
speaker or transcript semantics. ADR-092 and ADR-102 accepted model-turn
bridges whose message/model relations are provenance, not assistant identity.

ADR-103 then accepted the authorship boundary:

```text
message content = payload reference
message authorship = future durable semantic relation
model invocation links = provenance
turn = future operation/episode grouping, not transcript adjacency
UI/provider roles = derived views or adapter mappings
```

The current source-only `ai.branespace.core.conversations` manifest already
stewards base message and conversation vocabulary:

```text
core.conversation
core.message
core.conversation.has_message
core.message.has_content_object
core.message.used_as_model_invocation_input
core.message.generated_by_model_invocation
core.conversations.local_main_conversation
```

The next pressure is naming the smallest authorship contract that future UI,
context assembly, memory, channel, and agentic runtime work can depend on
without inferring authorship from incidental metadata.

## Problem Statement

branespace needs a source-contract name for durable message authorship before
runtime code or shell code starts inventing private conventions.

The unsafe shortcut is:

```text
event actor id
-> message author
```

That confuses operational provenance with semantic identity.

Another unsafe shortcut is:

```text
model-generated message
-> assistant role
```

That confuses model production provenance with user-facing authorship.

Another unsafe shortcut is:

```text
add user, assistant, agent, contact, channel, and tool brane types now
```

That names too much before the identity and participant model has real
implementation pressure.

The required first shape is smaller:

```text
source-only relation type
-> links a core.message brane to an author brane
-> does not define the author brane type
-> does not create or infer authorship at runtime
```

## Options Considered

### Option A: Keep Authorship Names Out Of Source Catalog

Continue with ADR-103 only and leave authorship unnamed.

This is rejected as the next step. ADR-103 stopped implicit inference. Without
a source name, the first UI, context, memory, or channel slice will be tempted
to invent local labels or private metadata.

### Option B: Add Only A Message Authorship Relation Contract

Define one future source-only relation type:

```text
core.message.authored_by
```

The relation links a message brane to a future author brane. It does not
define author brane types, identity verification, participant semantics,
runtime creation, or UI labels.

This is the chosen option.

### Option C: Add Author Identity Brane Types Now

Define brane types such as local user, assistant, agent, human contact, tool,
device, or channel participant now.

This is rejected for this boundary. Those identities need separate semantics:
profile ownership, delegation, external identity verification, channel
mapping, authority, impersonation risk, and UI projection. Naming them now
would make weak assumptions look stable.

### Option D: Add Authorship Runtime Creation Now

Add commands or app services that create author identities and attach
authorship relations to new messages.

This is rejected. The immediate need is vocabulary, not behavior. Runtime
authorship creation must decide identity sources, trust, user choice,
backfill, update/delete semantics, and inspection surfaces.

### Option E: Add Turn Vocabulary Alongside Authorship

Define conversation turns or interaction episodes together with message
authorship.

This is rejected for this slice. ADR-103 separated authorship from turns
because turn shape is broader than one message author. A turn may group model
invocations, context, tool calls, agent moves, retries, and autonomous
activity. That needs its own boundary.

## Decision

Use Option B.

branespace accepts this future source relation type:

```text
core.message.authored_by
```

The relation means:

```text
this message is attributed to this semantic author identity
```

The first source-catalog implementation, if later accepted, should add this
relation type to `plugins/core.conversations/plugin.json` only. It should not
add runtime behavior, source packages, migrations, commands, routes, tests
outside source-catalog guards, or author identity brane types unless a later
ADR accepts them.

## Relation Shape

The expected participants are:

```text
role=message, target_type=brane, target_id=<message-brane-id>
role=author,  target_type=brane, target_id=<author-brane-id>
```

The `message` participant should target a `core.message` brane.

The `author` participant should target a future durable semantic author brane.
This ADR does not define which brane types may be authors. Possible future
author branes may represent local user profiles, assistant personas, agents,
external human contacts, channel participants, tools, devices, generated apps,
organizations, or protected system identities.

The relation should not target raw strings, plugin ids, provider ids, model
ids, object ids, event ids, connection ids, or settings values as authors. If
one of those things needs to become an author, a future ADR should define the
semantic brane that represents it.

## Boundary Rules

### 1. Source Contract Only

`core.message.authored_by` is source vocabulary. Declaring it in a manifest
would not create authorship relations, grant write authority, create author
branes, activate plugins, or make any UI label canonical.

Source discovery remains inert. Runtime use requires separate accepted
behavior.

### 2. Authorship Is Semantic Attribution

The relation is about semantic authorship of a message.

It is not operational write provenance, model production provenance, provider
role metadata, UI display state, or command authority.

### 3. Unknown Authorship Remains Valid

A `core.message` may have no `core.message.authored_by` relation.

Unknown authorship must remain valid for old messages, imported data, system
diagnostics, model-output messages, channel messages, and early trusted local
commands. Read paths must not fabricate authorship from actor ids, caller
plugin ids, provider ids, or model invocation relations.

### 4. Relation Instances Are Not A Full Conflict Model

One relation instance has one message participant and one author participant.

This ADR does not define global cardinality. Multiple authorship relations for
one message may be possible as raw graph facts, but no primary-author,
co-author, confidence, conflict, supersession, verification, or correction
semantics are accepted here.

Future runtime or projection work must explicitly decide how to handle absent
or multiple author attributions.

### 5. Event Actors Stay Operational

Event actor fields, command origins, trusted local actor ids, caller plugin
ids, and plugin ids remain operational provenance.

They may explain who caused a write or operation. They must not be treated as
the message author unless a future operation creates an accepted semantic
author brane and attaches `core.message.authored_by`.

### 6. Model Provenance Stays Separate

`core.message.generated_by_model_invocation` remains production provenance.

It may explain which provider, model, authority scope, and terminal model
event produced a message. It does not make the provider, model, caller plugin,
or local model caller the message author.

### 7. Provider Roles Stay Adapter-Scoped

Provider roles such as user, assistant, system, developer, or tool are
adapter-scoped request/response semantics.

A future context composer or provider adapter may map durable authorship facts
into provider roles for one operation. That mapping must be operation-scoped
and traceable. It must not mutate authorship truth.

### 8. UI Labels Stay Derived

Shells may eventually render labels such as `Me`, `Assistant`, `Agent`,
`Tool`, `System`, or channel-specific names.

Those labels are derived views unless they are backed by accepted author
identity and authorship facts. ADR-104 does not accept a speaker model,
display-name model, avatar model, participant list, or assistant persona.

### 9. Authorship Does Not Grant Authority

An author relation must not be used as permission to act as that author.

If a plugin, agent, tool, channel bridge, or generated app writes a message on
behalf of another author, that delegation or impersonation boundary requires
separate policy. Promptability, plugin activation, or relation creation is not
author authority.

### 10. No Backfill Or Inference

The first source-contract slice must not backfill old messages, infer
authorship for trusted local messages, infer assistant authorship for model
outputs, or rewrite existing events.

Backfill and inference are behavioral decisions. They require a later ADR with
trust, ambiguity, audit, and failure semantics.

## Future Manifest Shape

A later source-catalog implementation may add the relation type to
`plugins/core.conversations/plugin.json`:

```json
{
  "relation_types": [
    "core.conversation.has_message",
    "core.message.has_content_object",
    "core.message.used_as_model_invocation_input",
    "core.message.generated_by_model_invocation",
    "core.conversations.local_main_conversation",
    "core.message.authored_by"
  ]
}
```

That manifest change should remain source-only. The plugin directory should
remain manifest-only unless another ADR accepts runtime behavior.

## Relationship To Existing ADRs

ADR-064 remains the vocabulary rule: a relation type declaration is inert,
inspectable contract data.

ADR-088 remains valid: authorship was deferred from the first
message-content-reference boundary.

ADR-089 remains valid: message content remains authorless payload bytes.

ADR-091 remains valid: relation-adjacency cursor traversal is not speaker or
turn semantics.

ADR-092, ADR-093, and ADR-102 remain valid: model-turn provenance relations
are not author relations.

ADR-103 remains valid: this ADR names only the smallest source relation; it
does not define turns, participants, speakers, assistants, agents, or author
identity branes.

## Non-Goals

ADR-104 does not add or accept:

- implementation code;
- source manifest changes;
- runtime authorship creation;
- author identity brane types;
- local user profile branes;
- assistant persona branes;
- agent identity branes;
- human contact branes;
- channel participant branes;
- tool or device author branes;
- participant model;
- speaker model;
- turn or interaction episode identity;
- backfill, inference, correction, supersession, confidence, or verification
  semantics;
- provider-role mapping;
- UI labels, avatars, or display names;
- context assembly behavior;
- memory extraction behavior;
- commands;
- HTTP routes;
- Web Shell behavior;
- migrations, tables, or projections;
- plugin impersonation or delegation policy.

## Consequences

The project gains a narrow source-contract name for message authorship without
committing to user profiles, assistants, agents, participants, turns, or UI
roles.

The tradeoff is that messages remain practically authorless until a later
runtime slice creates author branes and relations. That is intentional. The
source name lets future designs refer to authorship precisely while preserving
the ADR-103 rule that existing actor and provider metadata must not be treated
as authorship.
