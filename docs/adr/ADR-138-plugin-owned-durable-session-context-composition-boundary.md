# ADR-138: Plugin-Owned Durable Session Context Composition Boundary

Date: 2026-08-24

## Status

Accepted

Accepted on 2026-08-24 after the owner required ordinary durable Agentic sessions to include earlier successful turns as model context by default while preserving exact plugin ownership, bounded model egress, durable lineage, and fail-closed recovery.

Amends: ADR-040, ADR-079, ADR-116, ADR-134, ADR-136

Builds on ADR-088, ADR-095, ADR-097, ADR-103, ADR-105, ADR-127, and ADR-137.

Amended by ADR-144 on 2026-08-26. Ordinary sessions now use artifact-authoring history profiles while preserving bounded prior-text selection, history authority, current-turn attachment rules, and lineage.

Amended by ADR-145 on 2026-08-26. The trusted Shell now proposes bounded eligible
completed input and generated output artifacts as default next-turn contextual
inputs; Core still seals exact accepted selectors and independently revalidates
context authority. Its 2026-08-27 amendment reserves composer chips for unsent files
and places disposable next-turn controls on transcript cards.

Amended by ADR-147 on 2026-08-27. Plugin-owned conversation composition may now occur
inside the standard sequential profile; Core still owns bounded durable context selection.

Amended by ADR-159 on 2026-09-06: only function-tool conversations use separate context-egress v3 committing the additive model scope and finite definition set; v2 context scope and existing conversation profiles remain immutable.

## Context

ADR-134 deliberately kept durable conversation history out of model input because
no accepted production profile defined its selection, custody, egress, or lineage.
The Shell can therefore recover prior turns after refresh, but a new Run remains
isolated from them. That violates the ordinary expectation that one durable session
is one coherent conversation.

The exact agent provider already bound under ADR-095 owns goal interpretation,
prompt construction, and conversation-stage policy. Making Core or the Shell
assemble an ambient transcript would take that policy away from the plugin. Adding
a universal context capability, third provider role, or separate saved context-preset
family would add an unnecessary boundary: the same bound agent provider is the
concrete owner and session execution is the concrete consumer.

The admission gate is met. Durable Shell and CLI sessions are concrete consumers;
context ownership, local-data disclosure, deterministic bounds, durable selection,
and lineage are long-lived cross-boundary choices; implicit transcripts, agent-owned
composition, a third provider, and continued deferral have materially different
trust and compatibility effects; and the session, agent, model, policy, message,
artifact, and provenance owners are known.

## Decision

Branespace admits two additive, session-scoped Agent Run profiles:

```text
agent.run.single_move.conversation_history.model_only.v1
agent.run.single_move.conversation_history.contextual.v1
```

The first gives the exact bound agent provider earlier completed text-turn pairs plus
the current text goal before its one `model.infer` callback. The second adds the exact
ADR-136 attachment selection to that history and goal before its one
`model.infer.contextual.v1` callback.

Both retain ADR-116's one Job, one Run, one Move, and at most one leaf-model attempt.
Their distinct request and binding identities seal the exact conversation, current
turn, submitted message, goal, agent provider/plugin, model provider/plugin/model,
and only the contextual variant's current attachment selectors and confirmation.
The existing model-only and contextual profiles, ADR-127 preset documents and
defaults, and their compatibility identities remain unchanged.

Ordinary ADR-134 session turns select the history text profile when no current
attachment is present and the history contextual profile when at least one current
attachment is present. The session-owned execution-profile selection and expanded
exact agent/model identities are sealed in the accepted turn. ADR-127 continues to
supply only agent and model intent; it gains no context role or preset family.
Existing profiles remain explicit compatibility and diagnostic choices, never silent fallbacks.

### Exact Conversation-Context Egress Authority

The two history profiles require a second exact, durable, revocable scoped
grant in addition to the unchanged leaf-model grant:

```text
schema id: agent.run.conversation_context_egress_authority_scope.v2
schema_version: 2
execution_profile
agent_provider: {provider_id, provider_plugin_id}
model_authority_scope: {model.infer.authority_scope.v1, canonical scope, digest}
agent_run_binding_digest
history_disclosure: {class: completed_conversation_text_and_selected_artifacts}
selection_contract: {schema_id: conversation.turn.context_selection.v1, digest}
artifact_selection_contract: {schema_id: conversation.turn.artifact_context_selection.v1, digest}
```

The selection-contract digests are Core-derived from the exact closed text and artifact
selection algorithms and numeric hard limits. The client, agent provider, preset,
session, and model provider cannot supply or weaken any scope field, classification, or
digest. Unknown fields and unsupported values are invalid. A binding, provider, owner,
model, profile, selection contract, or runtime-requirement change requires a new grant.

The durable grant key uses the exact bound agent-provider plugin as
`caller_plugin_id`, capability `model.infer`, the selected model provider's
registered risk, this new schema id, and its canonical digest. This authorizes
only that agent provider to disclose the closed completed-conversation text and
the exact artifact selectors accepted for a turn under the prepared profile and
model destination. It creates no ambient history-read or artifact-read
capability and lets no plugin grant itself authority.

The existing `model.infer.authority_scope.v1` grant and this context-egress
grant are conjunctive. Neither can substitute for the other. The new grant is
required for both local and external model destinations and for both direct
and plugin-delegated use of either history profile. Legacy model-only and
contextual profiles continue to require only their existing authority and
must not acquire history meaning from an active history grant.

Core reads both exact grant records from one current permission snapshot and
re-derives the prepared binding before any history materialization or handle
issuance, then does the same immediately before accepting the bound model
callback. Missing, revoked, stale, unreadable, or mismatched authority at
either point releases operation-local material and fails before the next
custody boundary. It does not omit history, switch profile, submit a
context-free request, or retry.

The trusted direct-profile authority projection is a required-set inspection:
legacy model-only reports its one leaf grant; either history profile reports
the leaf and history grants separately plus their conjunction. One explicit
history-profile grant action atomically activates both exact records, treating
an already active leaf grant as an idempotent no-op. A history-profile revoke
revokes only the history grant; the independently reusable leaf grant remains
active until its existing exact revoke operation is requested. An omitted
execution profile retains only the legacy model-only operation; selecting,
loading, onboarding, or submitting a profile never grants either record.
Inspection and mutation derive all identities from current runtime state,
disclose no history, and never submit a Run. After an uncertain mutation the
client may inspect once but must not retry automatically.

### Exact Agent Ownership And Restricted Source

The exact already-bound agent provider is the ADR-095 conversation-stage and
context-composition owner. Core supplies that operation only a distinct,
restricted host context source. This is not a capability, active provider,
binding role, reusable service, or runtime registry entry.

The source is fixed to the exact conversation, current turn, submitted
message, execution profile, agent/model binding, and hard limits. It exposes
exactly one operation:

```python
context.read_bounded_conversation_history()
```

That one call returns one already hard-bounded and materialized immutable
snapshot of the complete closed selection, with opaque handles for its ordered
whole-text blocks. There is no candidate-selection callback, second
materialization call, database, object-store handle, secret resolver, event
stream, relation mutator, runtime registry, service locator, generic capability
invoker, arbitrary conversation selector, or current provider callback. The
source is bound to the operation thread, cannot be retained, and is revoked
when the operation settles.

Core owns candidate acquisition, the deterministic newest-whole-pair closed
selection, every hard bound, validation, policy and authority enforcement,
bounds-before-decode materialization, restricted custody, the durable
selection fact, and exact lineage. The agent provider owns only
operation-local submitted/generated-to-model-role mapping, framing, and layout.
It must pass the full issued ordered handle tuple exactly once to the bound
model callback. Core validates exact equality with the handles issued by this
snapshot; the complete selected history may not be omitted, substituted,
reordered, summarized, truncated, or transformed. An empty tuple is valid only
for the proved empty selection.

Before reading or decoding any selected object, Core revalidates the exact message-to-content
relation and metadata, reserves per-object and aggregate byte budgets, and rechecks policy
and both exact grants for the exact model destination. The source contributes no system
prompt, Memory, tool result, search result, computer output, attachment, or hidden Shell state.

### Closed Whole-Turn Selection

The first profile fixes these hard maxima:

```text
candidate earlier turns             20
selected earlier turns              10
selected earlier messages           20
one content object                  4 MiB
aggregate selected object bytes     8 MiB
aggregate decoded prior text        12,000 characters
```

Candidate acquisition may request only the newest 20 eligible turns plus one
older-presence sentinel. Fetch-all then trim is forbidden. Selection is closed:

1. Scope is the exact conversation and accepted current turn.
2. Candidates have a lower accepted-event sequence than the current turn and
   durable state exactly `completed`.
3. Candidates are inspected newest to oldest. Each is an indivisible submitted
   and generated message pair; each message has exactly one valid
   `core.message.content.v1` object and non-empty whole text.
4. The newest whole pairs that fit all limits are selected. Selection stops at
   the first cumulative overflow; it never splits, truncates, summarizes, or
   skips a newer pair to substitute an older one.
5. Model order is oldest selected pair to newest, submitted then generated,
   followed exactly once by the current submitted goal.
6. Zero prior context is valid when no earlier completed turn exists.
7. `queued`, `running`, `cancellation_requested`, `cancelled`, `failed`, and
   `outcome_unknown` turns are excluded entirely, including their submitted
   messages, partial output, and live activity.

A malformed newest candidate, content or relation mismatch, digest mismatch,
over-budget newest pair, partial read, changed binding, forged/stale/duplicate
or out-of-order handle, or provider attempt to change the closed selection
fails before model custody. Core does not skip corruption, substitute a
profile, or execute a context-free fallback. Operation-local role mapping does
not amend ADR-103 authorship, participation, reply, or assistant semantics.

### Exact Attachments Submitted For The Current Turn

The history contextual profile preserves ADR-136's exact attachment contract:
at most eight exact versions and 16 MiB aggregate, explicit turn submission,
provider/model compatibility, digest and graph revalidation,
operation-scoped materialization, and unchanged egress and failure rules.
ADR-145 permits the trusted Shell's current command to select a newly imported
version or an exact accepted-input/generated-output version from an earlier
completed turn. Core does not discover ambient prior material; it validates and
seals only the submitted selectors. Unsupported material fails before model
custody; it is never silently omitted or converted to the text profile.

### Durable Selection And Exact Lineage

Every accepted history selection appends one metadata-only event before model
custody:

```text
kernel.conversation.turn.context_selected
  payload schema: conversation.turn.context_selection.v1
```

The payload contains the exact conversation, turn, execution profile, agent
provider/plugin, hard-limit digest, candidate watermark, and ordered prior
turn/message/content-object identities and positions. It contains no text,
attachment selector or bytes, prompt, secret, provider payload, or protocol
role. A proved first-turn empty selection is recorded explicitly.

When a valid terminal child-model event exists, Core records one all-or-none
ADR-105 input-lineage batch from every selected prior message and the current
submitted message to that exact terminal event. This remains required when
provider execution fails after receiving the request. No generated output
message may be published before the complete batch exists.

The selection event proves intended selection; ADR-105 relations prove actual
message-level input. If no valid terminal model event exists, Core invents no
lineage. It never infers use from chronology, matching text, adjacency, or the
selection event. ADR-134's `outcome_unknown` rule and prohibition on automatic
redispatch remain unchanged.

### Recovery And Surfaces

Queued turns durably retain conversation scope, sealed composition, goal
reference, and any current-turn attachment selection. A restarted worker
recomposes context under the same rules before a first dispatch. Once provider
custody may have begun, Core neither recomposes for retry nor redispatches.

CLI and authority-verified HTTP consume the same transport-neutral service.
The Shell may display context-selection metadata and current lifecycle state,
but receives no hidden context and never assembles the request. Refresh,
navigation, closed views, reconnect, or transient activity loss cannot alter
the queued/running operation or its durable selection and lineage.

## Alternatives Considered

- **Core-owned transcript assembly.** Rejected because selection and prompt
  construction are plugin-owned disclosure policy under ADR-095.
- **Shell-assembled history.** Rejected because the browser is disposable,
  cannot prove durable lineage, and must not own provider custody.
- **A universal context capability and third provider.** Rejected because the
  exact bound agent provider is already the concrete composition owner; another
  role would add binding, authority, availability, and fallback ambiguity.
- **A separate saved context preset family.** Rejected because the execution
  profile is session-owned and the existing preset already supplies exact
  agent/model intent.
- **Widen existing profiles in place.** Rejected because it would silently
  change accepted provider claims, request schemas, authority, and egress.
- **Reuse the leaf-model grant.** Rejected because it seals no history profile,
  disclosure class, binding, or selection contract.
- **Reuse outer `agent.run` authority for direct sessions.** Rejected because
  `direct_command` deliberately has no caller-plugin Agent Run grant.
- **Require per-turn history confirmation.** Rejected because this exact stable
  profile authorization is durably revocable; exact attachment selectors
  remain sealed per turn and disposable exclusions remain Shell state.
- **Send all history, summarize it, or fetch then trim.** Rejected because each
  hides selection, weakens lineage, or permits unbounded local-data access.
- **Continue isolated ordinary session turns.** Rejected because coherent
  durable conversation is an immediate product requirement.

## Consequences

Ordinary durable Agentic sessions now have deterministic prior-turn context by default,
owned by the exact bound agent plugin and independent of browser presence. Core exposes
only a restricted operation source and retains hard bounds, exact egress enforcement,
durable selection, and message-level lineage.

The cost is two distinct Agent Run profile identities, a closed host-source contract, one
additional exact grant, one metadata event, and strict fail-closed states. Long-history
compaction, summarization, Core-discovered ambient attachments, Memory, tools, search,
failed outputs, partial activity, and cross-session context remain unadmitted.
