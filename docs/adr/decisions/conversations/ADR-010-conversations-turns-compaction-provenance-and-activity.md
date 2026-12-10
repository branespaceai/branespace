# ADR-010: Conversations, Durable Turns, Context Compaction, Provenance, and Live Activity

Date: 2026-12-09

## Status

Accepted

Consolidates conversation and message branes, transactional structured message content, authorship
and invocation causality relations, durable session turns and pending `queue`/`steer` operator
inputs, transient live activity streaming with rolling secret holdback, conjunctive conversation
context-egress grants, replaceable `context.compact.v1` model-budget compaction with 32-record
delta checkpoints, and irreversible archived conversation deletion. Cross-references refer to the
consolidated `ADR-001` through `ADR-020` decision corpus.

## Context

Conversations are Branespace's primary interactive work surface across CLI, Web Shell (`ADR-017`),
paired remote channels (`ADR-016`), and managed HTTP services (`ADR-016`). Storing raw transcripts
in canonical event payloads or separate mutable message tables would bloat the event ledger and
create competing truth outside branes and relations (`ADR-001`). At the same time, long-running
agentic turns (`ADR-013`, `ADR-014`) must survive browser reloads, accept bounded follow-up or
steering inputs without corrupting prior history, stream live progress without leaking vault
secrets or fabricating tokens, compact arbitrarily long histories to exact model token budgets
(`ADR-009`), and support permanent deletion of archived sessions without false forensic-erasure
claims.

## Decision

### 1. Conversation and Message Graph, Transactional Content, Authorship, and Causality

- **Branes and transactional content (`ai.branespace.core.conversations`):** Conversations
  (`core.conversation`) and messages (`core.message`) are branes linked by 2-participant
  `core.conversation.has_message` (`conversation`, `message`); canonical transcript order is the
  ascending creation `events.sequence` of `core.conversation.has_message` (tie-broken by
  `relation_id` then `message_id`). Validated `core.message.content.v1` JSON payloads are
  content-addressed by unprefixed 64-hex SHA-256 `ObjectId` and stored transactionally inside the
  selected database (`structured_content_objects` and `structured_content_references`, pruned on
  last reference by database triggers—`structured_content_reference_prune` on SQLite/PostgreSQL and
  `structured_content_prune` on MySQL/Oracle/SQL Server; `ADR-001`), linked via 2-participant
  `core.message.has_content_object` (`message`, `content` `OBJECT`). Message prose never enters
  `events.payload_json`. Readers verify schema and SHA-256 equality fail-closed; within a single
  prompt, verified prior bodies may be reused across intermediate compaction passes under valid
  storage change proof and must be re-read and re-verified when building the released model request
  (`ADR-001`). Personal CLI default conversation lookup uses relation
  `core.conversations.local_main_conversation` (personal-only, absent on `managed.http`).
- **Session metadata, ownership, and workspace-app history protection:** Every `core.conversation`
  commits a 3-participant `kernel.identity.owns_resource.v1` relation (`resource_ownerships`;
  `ADR-004`). Table `conversation_agent_sessions` (`title_override` `1..160` UTF-8 bytes,
  `archived`, `revision`) projects `kernel.conversation.session.{renamed,archived,restored,deleted}`
  events under `source = "kernel.conversation.runtime"`. Workspace-app document conversations
  (`ADR-019`) bind via `core.conversation.app_window` (`opened.v1`, `closed.v1`); because they are
  ordinary owned `core.conversation` records visible in general session listings, admitting live app
  data marks the conversation with sticky `core.conversation.app_history` (`protected.v1`,
  `recipient_allowed.v1`) requiring explicit recipient consent on all subsequent history disclosures
  across every surface.
- **Authorship and invocation provenance:** `event.actor_id` records the runtime writer principal
  only, never speaker role (`core.message.authored_by` is reserved as an inert manifest declaration
  with zero runtime implementation in `branespace/`). Causal provenance is recorded explicitly
  through `core.message.used_as_model_invocation_input` (required before input-lineage exposure),
  `core.message.generated_by_model_invocation`, `core.message.generated_by_capability_invocation`,
  and `core.model_invocation.requested_capability_invocation` (validating terminal event existence,
  types, sources, and schemas without timestamp guessing, while keeping direct message provenance
  distinct from summary lineage).

### 2. Durable `core.conversation.turn` Lifecycle and Pending `queue` / `steer` Inputs

- **Turn state machine and crash recovery:** `core.conversation.turn` (`conversation_agent_turns`,
  `conversation_turn_heads`, `conversation_agent_turn_attachments`, linked via
  `core.conversation.has_turn` and `core.conversation.turn.submitted_message`) projects seven
  states—nonterminal `queued | running | cancellation_requested` and terminal `cancelled |
  completed | failed | outcome_unknown`—driven by **eight** state-transition event types
  `kernel.conversation.turn.{accepted,dispatch_started,agent_run_bound,cancellation_requested,
  cancelled,completed,failed,outcome_unknown}` (`source = "kernel.conversation.runtime"`, up to `5`
  state events per valid lifecycle, validator cap `<= 8`; `kernel.conversation.turn.context_selected`
  records context selection without advancing turn state or revision). Allowed transitions are
  `queued -> {running, cancelled}`, `running -> {running [via agent_run_bound],
  cancellation_requested, cancelled, completed, failed, outcome_unknown}`, and
  `cancellation_requested -> {cancelled, failed, outcome_unknown}` (never `completed`).
  `agent_run_bound` binds `(agent_run_invocation_id, job_id, run_id)` with `move_id = null`;
  4-participant `core.conversation.turn.executed_as_agent_run` (`turn`, `job`, `run`, `move`)
  commits on **any** terminal state when `(job_id, run_id, move_id)` are known, whereas
  `core.message.generated_by_agent_run` and `core.conversation.turn.generated_message` (plus
  3-participant artifact relations; `ADR-007`, `ADR-014`) commit on `completed` only. At most one
  nonterminal turn may exist per `(conversation_id, history_cohort)` across all five engines
  (`COALESCE(history_transition_id, 'initial')` on SQLite; non-null `(conversation_id, history_id)`
  on PostgreSQL/MySQL/Oracle/SQL Server). Browser reload or SSE disconnect never cancels a turn; on
  process startup recovery, `queued` turns remain claimable while orphaned `running` or
  `cancellation_requested` turns settle to `outcome_unknown` (`process_generation_lost`) without
  retry.
- **Pending operator inputs (`queue` vs. `steer`), restart, and restore cohorts:** Up to `16`
  unresolved current-cohort `core.conversation.pending_input.v1` items per conversation
  (`conversation_pending_inputs`, `conversation_input_controls`, `conversation_intake_heads`,
  `managed_pending_input_origins`, events `kernel.conversation_inputs.{updated,origin.captured,
  control.updated}`, relation `core.conversation.pending_input.origin`, command payload `<=
  2,000,000` bytes and steering text `<= 16,384` UTF-8 bytes) follow `pending -> {pending,
  dispatching, applied, removed, held}`, `dispatching -> {running, held}`, `running -> {completed,
  held}`, `applied -> {completed, held}`, and `held -> {removed}` without creating premature
  `core.message` or `core.conversation.turn` branes. `mode = "steer"` applies only to an active
  `running` personal function-tool turn (`ADR-014`), delivers `"User update submitted during this
  job:\n..."` user content at safe model boundaries, and settles to `held` if undelivered. `mode =
  "queue"` promotes FIFO when idle and unpaused, revalidating captured selection/grants and pausing
  the queue (`held`) on failure. Ordinary process restart (`PendingInputs.recover()`) pauses
  current-cohort personal queues; `managed.http` queues start `paused = true` and require a
  memory-only human-session `Resume` arm (revoked on sign-out or restart). After
  `kernel.storage.history_transitioned.v1` (`ADR-001`), pre-restore nonterminal turns and queued
  inputs remain **permanently historical** (invisible to active listing, excluded from the `16`-item
  cap, and un-resumable), while personal queue controls start unpaused for fresh current-history
  submissions.

### 3. Transient Live Activity Stream and Rolling Cross-Chunk Secret Holdback

`AgentSessionActivityHub` is a transient, process-local ring buffer (`<= 512` items per turn,
`<= 16,384` bytes per item—omitting oversized items whole—and `<= 1,048,576` bytes per turn across
`<= 128` tracked turns) writing zero events, branes, relations, or SQL rows. It admits nine closed
`kind` values (`status`, `output_text_delta`, `output_text_snapshot`, `reasoning_summary`,
`tool_started`, `tool_progress`, `tool_completed`, `tool_failed`, `context_compaction`) across
`source_class` in `core | agent | model | tool`:

- Non-streaming providers never emit synthetic token deltas; raw chain-of-thought is forbidden; and
  Core-only `output_text_snapshot` is suppressed unless requested via
  `X-Branespace-Activity-Features: output_text_snapshot` and is suppressed whenever response
  construction (`ADR-020`, even an empty `[]` stack) or turn cancellation is active.
- `_ProviderActivitySecretGuard` performs rolling KMP prefix-suffix holdback across a
  `16,384`-character window against up to `64` revealed connection secrets (`ADR-005`), blocking
  secret leakage before emission.
- Read-only SSE (`GET /api/v1/agent-sessions/{session_id}/stream` with query cursor
  `activity_after=<turn_id>:<sequence>`) emits `session`, `activity`, `unavailable`, and
  `: keepalive` frames without owning turn execution.

### 4. Conjunctive Context-Egress Grants and Replaceable `context.compact.v1` Compaction

- **Conjunctive context-egress authority and turn eligibility:** Ordinary `model.infer` grants
  never disclose prior conversation history. Every context-bearing turn requires a conjunctive,
  profile/binding-scoped grant (`agent.run.conversation_context_egress_authority_scope.v2` for
  non-function-tool profiles or `.v3`/`.v4`/`.v5` for function-tool profiles; `.v1` and per-scope
  `conversation_id` fields are absent), failing closed with zero empty-history fallback and
  revoking asymmetrically without revoking leaf `model.infer` grants. Under
  `conversation.turn.context_selection.v3`, verified earlier turns contribute `[submitted,
  generated]` when `completed`, `[submitted]` when `failed` or `cancelled` without generated message
  links, and `0` messages when nonterminal or `outcome_unknown`.
- **Model-budget compaction and 32-record delta checkpoints:** Inert steward
  `ai.branespace.core.context_assembly` owns `context.compact` (`context.compact.v1`, authorized by
  `context.compact.authority_scope.v1`), supporting `compact` and `recent` strategies within
  `ResolvedContextBudget` (`ADR-009`). Protected units (system instructions, tool schemas, active
  tool exchanges, current user prompt) are never dropped, reordered, or summarized. Non-recursive
  summary inference runs as a tool-disabled plain `model.infer` child under
  `model.infer.authority_scope.v1`. Compaction journals `core.context.{operation,summary,generation,
  tool_source}` (`source = "kernel.context"`, events `kernel.context.operation.{started,status}`,
  `kernel.context.summary.{requested,input_recorded}`, `kernel.context.{input,coverage,unit,
  tool_source}.recorded`, `kernel.context.generation.{published,used}`, plus SQLite candidate cache
  `context_summary_candidates`), verifying complete `ContextSourceSpan` coverage and propagating
  `CompactionOutcomeUnknown` fail-closed. Both `kernel.context.generation.published` and
  `kernel.conversation.turn.context_selected` encode `context.ordered_changes.v1` with
  `CHECKPOINT_INTERVAL = 32` (`depth` `0..31`, emitting a full checkpoint at `depth == 32` and
  resetting kept items on any reordering), bounding active chain replay to **at most `32` chain
  records**.

### 5. Irreversible Archived Deletion, Digest Rules, and `0.1.0` Personal vs. Managed Matrix

- **Archived inventory and permanent deletion:** Archived sessions reject new turns, pending
  inputs, and duplicate archive while permitting rename; the archived inventory exposes `Restore`
  and separately confirmed `Delete permanently` without binding archived context. Permanent deletion
  requires exact `PrincipalScope` ownership, `archived == true`, zero nonterminal turns, zero
  `dispatching | running` pending inputs, zero active routing attempts (`ADR-020`), zero active
  scheduled occurrences (`ADR-020`), and (on `managed.http`) zero `prior_attempt_authorities` rows
  in `unresolved` custody. One atomic transaction appends `kernel.conversation.session.deleted`,
  records a content-free scope-indexed tombstone in `private_conversation_deletions` (with
  anti-enumeration idempotency), pauses referencing `reuse` schedules, queues ref-counted
  `ObjectStore` blobs in `conversation_agent_session_content_deletions` (enforcing post-restore
  `cleanup_cutoff`), and purges session/turn/message/input/context projections (`pending | held |
  applied` inputs included) and `structured_content_references`. Restoring an older backup records
  `core_history_deletion_exclusions` (`kernel.conversation.deletion_excluded_after_restore.v1`) so
  deleted transcripts never revive (`ADR-001`). Deletion claims no forensic erasure of content-free
  `events`, external provider copies, or prior backups.
- **Digest canonicalizers:** `context.compact.v1`, `PreparedNativeModelRequest`, summary/tool-source
  bytes, and pending-input commands use `branespace.canonical_json.v1` (`ADR-002`);
  context-egress (`.v2..v5`) and `context.compact.authority_scope.v1` grants use
  `scoped_authority_scope_digest` (`ADR-004`); `core.message.content.v1` `ObjectId`s and selection
  contract digests use sorted ASCII `json.dumps`; and `context.ordered_changes.v1` hashes sequential
  NDJSON rows (`sha256:`).
- **`0.1.0` surface scope:** Both personal Core (`local.cli`, `local.http`, paired
  `remote.channel`) and `managed.http` enforce per-`PrincipalScope` `owns_resource.v1` isolation on
  conversation CRUD, archive, restore, and permanent deletion. In `0.1.0`, domain/application
  validators across all five engines (plus an explicit SQL `CHECK` in SQLite) restrict
  `managed.http` to current-turn-only `agent.run.single_move.{model_only,contextual}.v1`
  (`web_presenter_session_id IS NULL`) and paused-by-default `mode = "queue"` pending inputs—prior
  conversation history (`context_selection.v3`), `context.compact.v1`, `mode = "steer"`, SSE live
  activity (`/stream`), `local_main_conversation`, and workspace-app conversations remain
  personal-node only in `0.1.0` and represent explicit future multi-tenant cloud seams.

## Consequences

Conversations remain minimalist brane graphs backed by transactional content addressing, explicit
turn and pending-input state machines, bounded 32-record model-budget compaction, secret-guarded
transient activity streams, and tombstone-fenced archival deletion across all five SQL engines.
