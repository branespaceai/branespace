# ADR-020: Pre-Execution Profile Routing, Plugin Schedules, and Response Construction Gates

Date: 2026-12-09

## Status

Accepted

Consolidates plugin-owned pre-execution Profile routing (`profile.route.v1`), plugin-owned calendar
schedule arithmetic (`schedule.next.v1`) paired with Core-owned durable occurrence dispatch, and
pre-disclosure sequential agent response construction gates
(`agent.run.sequential.response.transform.public_text.v1`). Cross-references refer to the
consolidated `ADR-001` through `ADR-020` decision corpus.

## Context

Surrounding the core `agent.run` execution loop (`ADR-013`), users need three outer orchestration
boundaries: (1) optional pre-execution routing that selects among saved Profiles for a conversation
turn without inheriting destination permissions or re-routing on failure; (2) recurring scheduled
tasks where replaceable plugins evaluate calendar rules while Core owns wall-clock admission,
backup/restore non-replay fences, and deferred Web Shell consent rendezvous; and (3) upfront-reviewed
post-execution response construction gates that transform or withhold an agent's completed text
output prior to public disclosure without mutating `Run` completion truth. Stuffing these three
pre-/post-execution subsystems into `ADR-013` or hardcoding routers, cron parsers, or output filters
in Core would blur capability risk boundaries and bloat the kernel.

## Decision

### 1. Pre-Execution Profile Routing (`profile.route.v1`) and Routing Saved Profiles

Inert steward `ai.branespace.core.tools` (`entrypoints: {}`) owns `HIGH`-risk `profile.route`
(`profile.route.v1`), which is rejected by every generic CLI/HTTP/plugin capability invocation,
preflight, and trace surface (`ADR-002`, `ADR-004`). Conversations work normally when zero router
plugins are installed, and Core hardcodes no router plugin ID.

- **Routing Saved Profiles (`profile.routing.preset.v1`):** Event-backed (`source =
  "kernel.profile.routing_presets"`), CAS-revisioned tables `routing_profiles` (carrying router
  plugin/artifact/settings revisions plus compaction, `context_strategy` in `compact | recent`,
  `recent_context_tokens`, and `preparation_timeout_seconds` `1..3600`; `ADR-010`),
  `routing_profile_candidates` (`1..32` aliased candidates), `routing_profile_fallbacks` (`0..1`
  declared candidate alias), `captured_routing_profile_revisions`, and `routing_profile_heads` have
  **no** global default table. Candidates must reference exact `(family, preset_id,
  preset_revision)` snapshots from the closed 3-family set:
  `agent.run.composition_preset.model_only.v1`,
  `agent.run.composition_preset.sequential_trusted_host.v5`, or
  `agent.run.composition_preset.sequential_function_tools_trusted_host.v1` (`ADR-013`, `ADR-014`);
  legacy `v1..v4` sequential presets and nested Routing Profiles are forbidden (**no
  router-to-router chaining**).
- **Conjunctive grants, bounded disclosure, and single classifier callback:** Routing requires an
  active `profile.routing.disclosure_authority_scope.v1` grant held by caller principal
  `ai.branespace.core.conversations` (routers cannot self-grant; Save-and-Authorize reviews router
  disclosure and compaction grants together without implying destination tool or computer grants)
  **and**, when `classifier_available = true`, the router's own `model.infer.structured.v1` grant
  (`ADR-009`). Routing **never** inherits, widens, or synthesizes grants for or from destination
  Profiles (routing an image-bearing turn to a text-only destination hands off text-only cleanly).
  Routers receive bounded task/history handles (`<= 262,144` UTF-8 bytes, model-budgeted), closed
  `{alias, label, description}` candidate descriptors (`label` indicates whether Memory is saved and
  recalled without exposing recalled Memory text; `ADR-011`), `{media_type, size_bytes}` attachment
  metadata only (zero filenames, paths, or bytes), `previous_alias`, and immutable plugin settings.
  `invoke_bound_classifier` permits **at most one** `model.infer.structured.v1` attempt (`<= 2,048`
  result bytes); any invalid argument or failed call poisons the callback even if caught by plugin
  code. Responses carry `{schema_version, outcome, target_alias}` (`outcome` in `selected |
  uncertain`); only a valid `outcome = "uncertain"` response may select the configured fallback,
  whereas errors, denials, timeouts, or `outcome_unknown` never fall back or reroute. Explicit
  initial router setup with zero stored settings and a single required `model.infer` selector seeds
  via `saved settings > plugin schema defaults > active Basic Inference global default` (never
  substituting at runtime).
- **Durable routing-attempt receipt:** `core.conversation.routing_attempt.v1`
  (`conversation_routing_attempts`, `source = "kernel.profile_routing"`, event
  `kernel.profile_routing.attempt.updated`, revision `1..12`; inheriting ownership transitively from
  its parent `core.conversation` without writing its own `owns_resource.v1` row) transitions through
  active `reserved | classifying | selected | dispatching` (sharing the conversation's nonterminal
  turn and queued-promotion fence; `ADR-010`) into terminal `submitted | failed | outcome_unknown |
  cancelled`. Core commits `selected` durably **before** target handoff under deterministic key
  `"routed-turn-" + attempt_id` (reusing destination tool-catalog preflight under existing catalog
  grants within the routing deadline; `ADR-014`); retries read the committed receipt without
  reclassifying, and `kernel.storage.history_transitioned.v1` (`ADR-001`) fences pre-restore
  attempts.

### 2. Plugin-Owned Schedule Arithmetic (`schedule.next.v1`) and Core-Owned Occurrences

Inert steward `ai.branespace.core.tools` owns `LOW`-risk `schedule.next` (`schedule.next.v1`),
excluded from generic capability invocation. Scheduler plugins perform pure, stateless calendar
arithmetic (`{schema_version: 1, rule, after}` -> `{schema_version: 1, next_at}` over 20-character
UTC ISO-8601 timestamps, or `""` when exhausted, with zero hardcoded scheduler plugin IDs in Core),
while Core owns the host clock (`1s` daemon loop, `<= 4` concurrent executions, `MAX_SCHEDULES =
100`) and durable occurrence admission:

- **Canonical schedule graph and `0.1.0` definition constraints:** Under `source =
  "kernel.scheduling"` (events `kernel.scheduling.{definition,schedule,occurrence}`, branes
  `core.scheduled.{schedule,occurrence}.v1` committing 3-participant `owns_resource.v1` ownership in
  `resource_ownerships`, and 2-participant `source -> role` relations
  `core.scheduled.{content,schedule,session,turn}`), Core projects `scheduled_tasks` (`active |
  paused | completed | missed | deleted`), `scheduled_task_definitions`
  (`core.scheduled.definition_content.v1`, `<= 65,536` canonical bytes),
  `scheduled_definition_metadata`, `scheduled_occurrences` (`claimed | running | completed |
  failed | cancelled | outcome_unknown | skipped`, `UNIQUE(definition_id, due_at)`),
  `scheduled_conversation_refs`, `scheduled_turn_refs`, and `scheduled_current_events`. In `0.1.0`,
  schedule definitions require text-only instructions (`1..16,384` UTF-8 bytes, zero file
  attachments) and admit direct selection of **Basic Inference**, **function-tool Agent**, or
  **Routing** Profiles only (direct workspace `sequential_preset_id` selection is rejected). Active
  occurrences block both schedule edits and permanent conversation deletion
  (`ScheduledConversationBusy`; `ADR-010`), deleting an archived `reuse` conversation pauses
  referencing tasks until edited and saved, non-`completed` occurrences auto-pause their parent
  schedule, and process restart settles orphaned active occurrences to `outcome_unknown`.
- **Missed-window, restore non-replay, and deferred local presentation:** Host sleep, downtime, or
  wall-clock jumps (`not 0 <= now - previous <= 15s`) advance overdue tasks (`advance_missed`,
  transitioning one-shot/exhausted tasks to `missed` without emitting `skipped` occurrences;
  `skipped` emits only on `busy` / `full` due-claim collisions). After backup restoration
  (`kernel.storage.history_transitioned.v1`; `ADR-001`), `definition_is_current` evaluates `false`
  (`requires_review = true`), excluding pre-restore occurrences and pausing on due claim so restore
  never revives automatic dispatch until an explicit operator `Resume` writes a fresh
  current-history definition. Each occurrence mints an isolated `InMemoryWebShellPresenterRegistry`
  (`"schedule-session-" + occurrence_id`, `"scheduled-" + occurrence_id`) without storing browser
  keys; when a scheduled function-tool turn pauses for approval, an authenticated local Web Shell
  operator attaches via `claim_presentation(session_id, turn_id)` (`ADR-014`, `ADR-017`).

### 3. Pre-Disclosure Response Construction Gates (`response.transform.public_text.v1`)

Inert steward `ai.branespace.core.agent_runtime` owns construction-only
`agent.run.sequential.response.transform` (`agent.run.sequential.response.transform.public_text.v1`),
which is distinct from `ADR-004`'s `construction.transform` (admitting any manifest-declared
`RiskClass` sealed in upfront review rather than a fixed `HIGH` floor, executing `local_same_process`
with `containment = "none"`) and is rejected by generic capability invocation, preflight, and trace
endpoints:

- **Post-Run, pre-disclosure ordering:** The gate executes **after** the agent worker returns `X0`
  (`0..4,096` text blocks, `<= 1,048,576` UTF-8 bytes), **after** durable `Run` terminalization and
  readback (`ADR-013`), and **after** post-terminal Memory observation (`ADR-011`), **before** any
  text reaches CLI stdout, HTTP responses, or `ADR-007`/`ADR-010` assistant message publication.
  When selected on a conversation turn (even with an empty `[]` operator tuple), intermediate
  live-activity text previews and snapshots are suppressed until gate release (`ADR-010`). Three
  non-interchangeable host-role suites isolate direct CLI/HTTP sequential Runs, Web Shell workspace
  conversation turns, and function-tool conversation turns.
- **Fail-closed withholding (`no raw X0 fallback`):** Upfront-reviewed
  `agent.run.sequential.response_construction_selection.v1` commits an ordered tuple of `0..32`
  exact operator `provider_id`s (preserving order and repetition; `[]` selects a zero-stage gate,
  distinct from unselected `null`). An atomic `accepting -> stopping` fence and shared lock/CAS
  coordinate revocation against release (where terminal idempotency-row CAS is the one-use release
  claim on direct v2 `local.http`), keeping `disclosure_failed`, `disclosure_withheld`, and
  `outcome_unknown` distinct **without** altering the already-completed `Run` state and with
  **zero** fallback to raw `X0` or partial stage text `Xi`. Neither `X0` nor `Xi` enters Core
  events, traces, or errors prior to final release.

### 4. Digest Canonicalizers and `0.1.0` Personal-Node vs. Enterprise Cloud Scope

`profile.routing.disclosure_authority_scope.v1` and `candidate_set_digest` use
`scoped_authority_scope_digest` (sorted ASCII `json.dumps` with `sha256:`; `ADR-004`), whereas
captured `routing_digest`, schedule definition sizing, and response-construction commitments use
`branespace.canonical_json.v1` (`ADR-002`). In `0.1.0`, `profile.route` and `schedule.next` /
`AppSchedulerEndpoint` are **`local.http`-only** (zero CLI or `managed.http` surface, and
`routing_profiles` is instance-global), while `agent.run.sequential.response.transform` runs on
personal `local.cli` and `local.http`. Because `scheduled_tasks` and `scheduled_occurrences` commit
`owns_resource.v1` `PrincipalScope` ownership and `conversation_routing_attempts` bind owned
conversations (`ADR-004`, `ADR-010`), future multi-tenant cloud deployments can extend routing and
scheduling by tenant-scoping `routing_profiles`/grants and replacing `local.node.operator` presenter
custody without changing the three plugin contracts.

## Consequences

Pre-execution routing, recurring schedule arithmetic, and pre-disclosure response filtering remain
cleanly separated from Core `Job`/`Run`/`Move` mechanics (`ADR-013`), preserving zero grant
inheritance, non-replay across backup restores, fail-closed output withholding, and `1,076` fewer
lines of companion golden-vector prose.
