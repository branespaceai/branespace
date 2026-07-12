# ADR-095: Conversation Stage Ownership Boundary

Date: 2026-07-06

## Status

Accepted

Clarified on 2026-07-10: the existing host context preview/composer is frozen as
a temporary trusted-local diagnostic bridge. It is not a product-authoritative
conversation stage, and no product conversation path may depend on it until a
deterministically bound plugin runtime owns context/stage policy.

## Context

ADR-063 accepted the inter-plugin composition membrane:

```text
plugin -> kernel-mediated contract -> shared brane space -> plugin
```

ADR-088 through ADR-094 then accepted the first durable conversation substrate:

```text
core.conversation
core.message
core.conversation.has_message
core.message.has_content_object
core.message.content.v1
core.message.used_as_model_invocation_input
core.message.generated_by_model_invocation
core.conversations.local_main_conversation
```

The repository can now create and inspect conversation/message graph facts,
append text messages, read bounded windows, run trusted local model turns, and
designate one local main conversation with latest and older-before windows.

Those slices intentionally stayed narrow. They are still substrate work. They
do not define a chat application, an assistant identity, a UI route, a default
provider, a memory system, a context composer, an inbox, or a final infinite
conversation algorithm.

The founder product direction now creates a sharper ownership question:

```text
Should the local main or infinite conversation be kernel business logic, or a
plugin-owned application of the generic brane/relation/capability substrate?
```

The answer matters before context composition is designed. Context composition
will eventually mix latest messages, summaries, memory projections, semantic
retrieval, provider limits, user preferences, agentic planning state, and UI
state. That is algorithmic product behavior. If it lands in the kernel or in
permanent host app services, the microkernel will start becoming a chat
runtime.

## Problem Statement

branespace needs a clear ownership boundary for the conversation stage before
the next wave of development adds context assembly, interactive conversation
UX, inbox behavior, or agentic participation.

The dangerous shortcut is:

```text
kernel.conversations
-> main conversation selection
-> prompt context assembly
-> memory and compaction policy
-> model turn orchestration
-> shell behavior
```

That would make the kernel own a concrete product feature. It would also make
future conversation, agentic, memory, and shell plugins subordinate to one
hard-coded feature path.

Another dangerous shortcut is:

```text
shell current conversation state
-> fetch transcript
-> decide context
-> call model provider
```

That would make the human-facing shell the owner of durable conversation
semantics and model authority.

The required shape is:

```text
kernel substrate
-> source conversation contracts
-> plugin-owned conversation stage behavior
-> shell renders projections and invokes admitted commands
```

## Options Considered

### Option A: Kernel Owns Infinite Conversation Behavior

Put main/infinite conversation selection, prompt-context assembly, memory
retrieval, and long-conversation policy into kernel services.

This is rejected. The kernel should define stable primitives and policies, not
one concrete interaction-stage algorithm.

### Option B: `core.conversations` Owns Runtime Conversation Behavior

Turn `ai.branespace.core.conversations` into the privileged runtime owner of
conversation creation, main conversation behavior, context composition, inbox
delivery, and UI mounting.

This is rejected as the general rule. `ai.branespace.core.conversations` is a
good steward for shared source-contract vocabulary, but contract stewardship is
not monopoly over runtime behavior. Other plugins must be able to create,
relate, project, render, and operate on conversation branes through accepted
contracts and policy.

### Option C: First-Party Conversation Stage Plugin Owns Product Algorithms

Keep the kernel generic. Keep `ai.branespace.core.conversations` as source
contract stewardship for base conversation vocabulary. Put concrete
conversation-stage product behavior into a first-party plugin that dogfoods the
same plugin/capability/projection boundaries as third-party plugins.

This is the chosen option.

### Option D: Web Shell Owns Conversation Stage Behavior

Let the Web Shell choose the main conversation, maintain the active transcript,
compose prompt context, and drive model calls directly.

This is rejected. The shell is a surface. It may render and invoke admitted
operations, but it must not own durable truth, policy, provider routing, or
context-composition authority.

### Option E: Permanent Host App-Service Feature

Continue growing `branespace.app.services.conversations` until it becomes the
default conversation runtime.

This is rejected as the long-term owner. App services may remain narrow
transport-neutral host bridges while the plugin runtime command/projection
surface matures. They must not become the place where conversation-stage
algorithms accumulate.

## Decision

Use Option C.

branespace adopts this ownership rule:

> The conversation stage is plugin-owned product behavior over shared
> brane-space contracts. The kernel owns generic primitives and policy. Source
> conversation manifests own vocabulary stewardship. Shells render and invoke.
> No layer other than a plugin-owned stage should accumulate infinite
> conversation algorithms.

This ADR does not create a plugin, choose a final plugin id, add a manifest,
add runtime loading, or move existing code. It defines the boundary that future
context composition and conversation-stage work must follow.

## Ownership Split

### Kernel

The kernel owns only generic primitives and policy:

- events;
- branes;
- relations;
- capabilities;
- permission policy;
- object references;
- jobs/runs/moves when needed;
- generic state machines and validation that are not feature-specific.

The kernel must not own:

- "main conversation" algorithms;
- prompt context assembly;
- transcript semantics;
- assistant identity;
- message roles;
- memory retrieval;
- summarization or compaction;
- conversation UI state;
- inbox rules;
- provider/model defaults;
- conversation-specific tables or projections.

### Data Layer

The data layer owns SQLite persistence, migrations, and generic projections
such as relation adjacency.

It must not grow:

- `conversation_messages`;
- `main_conversation_messages`;
- transcript tables;
- context cache tables;
- inbox tables;
- plugin-private conversation truth tables masquerading as shared truth.

Feature-specific projections may be accepted later, but they must remain
derived, owned, inspectable, and explicitly non-canonical.

### Source Conversation Contracts

`ai.branespace.core.conversations` owns source vocabulary stewardship for base
conversation contracts:

- brane type names;
- relation type names;
- compatibility notes;
- examples and test fixtures;
- deprecation responsibility.

It does not own:

- exclusive runtime behavior;
- exclusive UI;
- exclusive model-turn orchestration;
- exclusive context composition;
- exclusive ability to create or relate conversation branes.

### Conversation Stage Plugin

A future conversation stage plugin owns concrete interaction-stage behavior,
for example:

- default local-main opening behavior;
- latest and older-before UI policy;
- context composition strategy;
- model-turn orchestration beyond the first trusted local slice;
- memory and summary use when those contracts exist;
- inbox semantics when accepted;
- shell projection contracts;
- user-facing conversation preferences;
- plugin-provided conversation controls.

The plugin may be first-party by default, but it must not become a privileged
exception to the membrane. It must use kernel-mediated contracts, capability
requests, durable graph facts, projections, settings, and policy gates.

The exact plugin id is deferred until a later ADR accepts the first runtime
conversation-stage plugin. Candidate names must be plugin-qualified and must
not require importing from the top-level `plugins/` source catalog.

### App Services And CLI

Existing trusted local conversation app-service and CLI commands remain valid
as narrow host-mediated substrate exercises:

- create;
- append;
- inspect;
- window;
- model-turn;
- provenance;
- local-main ensure/inspect/window.

The later host context preview and context-bound model-turn composer are also
only temporary trusted-local diagnostics. They may be maintained for bounded
inspection and substrate proof, but must not gain HTTP, Web Shell, default
conversation, or product-authoritative routing. A product conversation path
requires an accepted runtime context/stage provider contract and deterministic
plugin binding first.

They are not the long-term owner of conversation-stage algorithms. Future ADRs
that add prompt context composition, inbox delivery, agentic posting, UI
mounting, or conversation defaults should either:

1. place behavior behind a plugin-owned runtime/capability/projection
   boundary; or
2. explicitly justify why a temporary trusted local host bridge is still the
   smallest correct slice.

### Shells

The Web Shell and future spatial shells render projections, display branes,
collect user intent, and invoke admitted operations.

They must not own:

- durable conversation selection truth;
- provider/model authority;
- prompt context composition policy;
- message graph mutation without accepted command authority;
- memory, summary, or retrieval truth.

## Effect On ADR-094

ADR-094 remains valid.

The local-main designation relation is a shared graph fact:

```text
core.conversations.local_main_conversation
```

That relation identifies a normal `core.conversation` brane as the local node's
standing conversation. It does not make infinite conversation behavior kernel
logic. The accepted latest and older-before windows are bounded read substrate,
not prompt assembly, inbox behavior, or final UI policy.

The existing ADR-094 implementation should be treated as a narrow trusted
local bridge that proves the graph and performance boundary. It should not be
expanded into full conversation-stage behavior without a new ADR.

## Future Context Composition Rule

The next context-composition ADR should target plugin-owned behavior.

It may define a narrow host bridge only if the bridge is explicitly temporary
and uses the same contracts a future plugin would use. It must not introduce a
kernel-owned context composer.

ADR-096 and ADR-102 subsequently used that temporary-host-bridge allowance.
The 2026-07-10 amendment freezes those bridges as diagnostics; their existence
does not satisfy the plugin ownership or deterministic binding requirement.

Context composition should be considered a policy-bearing operation because it
may decide which user data is revealed to a model provider. It therefore needs
clear authority, provenance, bounded reads, content reveal rules, and provider
locality/egress awareness.

## Design Constraints For Future Work

Future conversation-stage work must preserve these constraints:

1. Conversation truth remains brane/relation/event truth.
2. Projections and UI views are derived and replaceable.
3. Multiple plugins may validly contribute to conversation behavior.
4. Provider selection remains capability/policy mediated.
5. Context assembly remains bounded and auditable.
6. Content reveal remains explicit and policy-aware.
7. Source plugin discovery remains inert.
8. Runtime plugin loading remains confined to the accepted app-service path.
9. The Web Shell remains replaceable.
10. The kernel does not import app, surfaces, data layer, bootstrap, shell, or
    plugins.

## Non-Goals

ADR-095 does not add or accept:

- implementation code;
- plugin manifests;
- a final conversation-stage plugin id;
- runtime entrypoints;
- activation changes;
- capability names for conversation-stage commands;
- projection contracts;
- context composition;
- prompt templates;
- memory retrieval;
- summaries or compaction;
- semantic search;
- message deletion or conversation deletion;
- inbox semantics;
- autonomous agent posting;
- Web Shell behavior;
- HTTP routes;
- provider/model defaults;
- migrations;
- background workers;
- direct imports from top-level `plugins/`.

## Consequences

The project gains a boundary that prevents the local main conversation from
turning into kernel or host-app feature logic.

The next ADR should define bounded conversation context composition as
plugin-owned or plugin-shaped behavior. If the first implementation still uses
a trusted local app-service bridge, it must remain small, explicit, and
architecturally disposable.
