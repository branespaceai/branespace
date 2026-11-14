# ADR-138: Plugin-Owned Durable Session Context Composition Boundary

Date: 2026-08-24

## Status

Accepted

Amended in place 2026-11-14 with ADR-095/105/175, owner approved: verified
selection changes replace repeated per-turn records without changing eligibility.

Owner-approved in-place amendment, 2026-10-25: shared model-aware compaction;
see the dated amendment below and coordinated ADR-071/095 ownership.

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

In-place amendment, 2026-09-24 (owner approved): text selection v2 retains
submitted requests from earlier `failed` and `cancelled` turns, alongside whole
completed pairs. Text selection v1 and its grants retain their original meaning.
The versioned selection contract and disclosure class inside existing scope
envelopes distinguish the new policy; no envelope or execution-profile shape
changes. Current preparation requires a fresh exact context grant. ADR-147 and
ADR-159 conversation lanes inherit this selection correction, including the
stable v4 authority envelope; artifact selection and uncertain-effect rules do
not change. This corrects loss of the task behind a later “try again” request.

## Context

ADR-134 kept durable history out of model input because no accepted profile
defined selection, custody, egress, or lineage. Restoring a transcript without
its context violates the expectation of one coherent durable conversation.

The bound ADR-095 agent provider owns interpretation and prompt construction.
Core-owned framing, a browser transcript, or another context provider would
misplace that policy. Core instead enforces bounded disclosure and exact lineage
through the existing binding. Durable Shell and CLI sessions are the concrete
consumers; ownership, authority, deterministic bounds and recovery are the
cross-boundary choices governed here.

## Decision

Branespace admits two additive, session-scoped Agent Run profiles:

```text
agent.run.single_move.conversation_history.model_only.v1
agent.run.single_move.conversation_history.contextual.v1
```

The first gives the exact bound agent provider earlier completed text-turn pairs,
submitted text from failed/cancelled turns under selection v2, plus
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
history_disclosure: {class: terminal_submitted_text_completed_outputs_and_selected_artifacts}
selection_contract: {schema_id: conversation.turn.context_selection.v2, digest}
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
only that agent provider to disclose the closed selected conversation text and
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

Core owns candidate acquisition, the deterministic newest-whole-turn closed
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
   durable state `completed`, `failed`, or `cancelled`.
3. Candidates are inspected newest to oldest. A completed turn contributes an
   indivisible submitted/generated pair. A failed or cancelled turn contributes
   only its submitted request, with no generated message or invented assistant
   response. Each selected message has exactly one valid
   `core.message.content.v1` object and non-empty whole text.
4. The newest whole turns that fit all limits are selected. Selection stops at
   the first cumulative overflow; it never splits, truncates, summarizes, or
   skips a newer turn to substitute an older one.
5. Model order is oldest selected turn to newest, submitted then any eligible generated text,
   followed exactly once by the current submitted goal.
6. Zero prior context is valid when no earlier eligible turn exists.
7. `queued`, `running`, `cancellation_requested`, and `outcome_unknown` turns
   are excluded entirely, including their submitted
   messages, partial output, and live activity.

Remembering a request grants no permission to repeat an effect. Cancellation
does not prove rollback; partial output, tool activity, and uncertain-effect
evidence never become successful assistant context or retry authority. Exact
effect approvals and durable recovery state remain independently authoritative.

A malformed newest candidate, content or relation mismatch, digest mismatch,
over-budget newest turn, partial read, changed binding, forged/stale/duplicate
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
  payload schema: conversation.turn.context_selection.v2
```

Historical `conversation.turn.context_selection.v1` events remain readable as
completed pairs. V2 records `selected_turns`, each with its terminal `state`,
submitted identities, nullable output identities, and whole-turn byte/text counts.
Only completed turns may have output identities. Neither version stores text.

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

- **Core or Shell prompt assembly.** Rejected: the bound agent owns framing;
  the browser cannot prove durable lineage or own provider custody.
- **Another context capability, provider, or preset family.** Rejected: the
  existing session and exact agent/model binding already identify the owners.
- **Silent widening or reuse of leaf/outer Run grants.** Rejected: these do not
  seal the broader history disclosure and exact selection contract.
- **Per-turn history confirmation.** Rejected: the exact profile grant is
  revocable, while artifact selectors remain sealed per turn.
- **Unbounded, summarized, or fetch-then-trim history.** Rejected: this weakens
  selection evidence and permits unbounded local-data access.
- **Keep omitting failed/cancelled requests.** Rejected by the 2026-09-24
  amendment: it loses the referent of ordinary follow-up requests.

## Consequences

Ordinary sessions gain bounded prior context through the exact agent plugin,
with enforced egress and durable lineage independent of browser presence.
The cost is explicit profiles, a restricted source, an exact context grant,
selection evidence and fail-closed recovery. Summarization, ambient attachments,
failed output, partial activity and cross-session context remain unadmitted.

### Pre-public model-aware replacement (2026-10-25)

The owner approved fresh environments with no backward compatibility for this
cutover. ADR-095's shared compaction amendment replaces this document's fixed
candidate/turn/character selection and prohibition of derived context. ADR-071
owns effective model-budget facts and configured fallback precedence. New live
selection uses bounded incremental coverage and source-linked summaries rather
than the old fixed window. Submitted failed/cancelled intent, exact disclosure
and source authority, and uncertain-effect rules remain required. No old grant
implicitly authorizes a new compaction provider or summarizer destination.

The current selection identity is `conversation.turn.context_selection.v3`.
The previous representation normalized complete ordered coverage into per-source
events and a final count/digest commitment. Storage page sizes remain I/O
batching, never history selection policy. The old bounded selection identities cannot authorize this
disclosure after the pre-public cutover.

### Canonical selection changes (2026-11-14)

Each selection now appends one metadata-only event naming the previous selection
of that conversation, turns added and dropped, and the count and digest of the
complete ordered set. Full checkpoints follow ADR-095's 32-record interval and
are mandatory without a parent. Readers reconstruct the complete selection and
verify its count, digest, conversation, chronology and exact turn identities
before applying the unchanged v3 validator. Missing or conflicting ancestry,
invalid changes and digest mismatches are rejected. Existing full records stay
readable; nothing already written is rewritten. This eliminates writes per
earlier turn while retaining exact provenance under ADR-105. The representation
version is not a new context grant or a new disclosure policy.
