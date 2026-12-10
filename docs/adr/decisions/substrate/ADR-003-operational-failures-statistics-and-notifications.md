# ADR-003: Operational Observability: Failures, Native Statistics, and Notifications

Date: 2026-12-09

## Status

Accepted

Consolidates kernel-owned operational failures and capability-mediated recovery, native numeric
usage statistics, and the operator notification inbox with read-only ongoing-work projection.
Cross-references refer to the consolidated `ADR-001` through `ADR-020` decision corpus.

## Context

Long-running indexing and Memory maintenance, remote OAuth and MCP operations, model inference
and embedding calls, and durable conversation turns require inspectable operational health,
usage accounting, and operator attention cues that survive UI refreshes and process restarts
across all five supported SQL engines (`ADR-001`). Without shared kernel primitives, surfaces
either invent process-local warnings that vanish on restart, couple shared status code to
concrete provider identities, coerce missing metrics to zero, or create competing background-job
tables and blind retry loops over uncertain external effects.

## Decision

### 1. Three Orthogonal Event-Backed Observability Primitives

Core provides three distinct, non-competing observability primitives persisted through engine-
neutral kernel ports in the selected Core database (`ADR-001`):

1. **Operational failures:** durable problem episodes (`unresolved -> resolved`) and bounded,
   capability-mediated recovery requests.
2. **Native statistics:** an immutable Core metric catalog with optional per-invocation numeric
   observations.
3. **Operator notification inbox and ongoing-work view:** immutable plain-text notices with
   monotonic `unread -> read -> dismissed` attention state alongside a read-only projection of
   active owner records.

None of these primitives introduces a second execution state machine, scheduler, retry loop, or
durable store competing with canonical events, branes, and typed relations. Dismissing or reading
a notification never alters `Normal` or `Alternate` operational status or resolves an active
failure, and recorded usage statistics never gate provider eligibility or act as billing or quota
authority.

Across all three primitives, **incomplete, unavailable, or corrupt projections fail closed**:
read failures surface explicit unavailability (**Status unavailable**, unavailable inbox or
background-work errors, or unreported metric coverage) and must never appear as healthy-empty, an
empty inbox, "all work complete", or zero usage.

### 2. Provider-Independent Operational Failures and Capability-Mediated Recovery

The kernel owns `OperationalFailureService` over `core.operational_failure` branes, canonical
`core.operational_failure.{observed,recovery_requested,recovery_result,resolved,recovery_options_updated}`
events, and `core.operational_failure.evidence` relations:

- **Strict provider independence:** plugins report typed facts through their contracts (`ADR-002`);
  contract owners validate affected scope, current dependencies, and failure or recovery proof;
  and the kernel applies generic identity, revision, and lifecycle rules. The operational kernel,
  status backend, and UI surfaces **must never branch on concrete plugin IDs, model names, native
  protocols, or provider details** to observe, verify, or clear failures. Normal owner workflows
  publish available recovery proof automatically; missing recovery reporting must be fixed at the
  contract boundary, never replaced by plugin-specific dismissal in shared status code. This
  service adds no `branespace.plugin_api` leaf (`ADR-002`).
- **Scoped episode identity and safe diagnostics:** one failure brane represents one continuing
  problem in an exact host-derived `(problem_key, plugin_id, operation, scope_id)` scope (never
  grouped by error prose, timestamps, or provider-wide keys). Independent `outcome_unknown`
  invocations remain independent episodes and sticky-preserve `outcome_unknown` across updates.
  Duplicate observations of the same receipt digest are idempotent (allowing metadata updates to
  recovery options without changing `observation_revision` or `outcome`), and a recurrence after
  resolution opens a new episode linked to its predecessor. Events record only opaque identities
  and closed host-authored diagnostic codes (`ADR-002`)—never raw exception text, prompts, file
  paths, or secrets. Constructing an invocation reporter captures the admitted Core history as an
  inert destination without opening storage when no prior episode requires lookup; reporting
  errors never mask the original operation result or block unrelated work.
- **Status modes and audited coverage-gap acknowledgement:** status projects **Normal** (complete
  verified projection with zero active failures), **Alternate** (`>= 1` active failure), **Status
  unavailable** (read/audit failure or unsettled reporting), or **Report incomplete** (an
  unacknowledged historical reporting gap tracked in host-local negative marker custody alongside
  the still-readable verified active list, avoiding silent fallback to a new SQLite database;
  `ADR-001`). Narrow startup reconciliation may persist conservative retained owner outcomes and
  missed observations or resolutions from durable receipts without invoking providers. After
  canonical store audit and owner reconciliation, the bound operator principal (`ADR-004`) may
  explicitly acknowledge an exact `(history_digest, gap_id)` coverage gap by recording a
  `core.operational_reporting.acknowledgement` brane (`core.operational_reporting.gap_acknowledged`)
  without deleting the `<home>/operational-status-unavailable` marker—retaining the historical
  limitation without fabricating missing facts or settling `outcome_unknown` effects, restoring
  **Normal** only when the verified active list is empty, and rotating `gap_id` back to
  unacknowledged **Report incomplete** if any fresh reporting loss occurs.
- **Inert recovery references and hard `outcome_unknown` fences:** a failure may advertise
  bounded inert `RecoveryAction` references (`retry`, `reconcile`, or `abandon`) bound to a
  registered capability, binding, target, and `expected_revision` (invalidated on plugin
  disablement, replacement, revocation, or binding drift while preserving readable history). An
  explicit recovery command validates `expected_revision`, atomically claims at most one pending
  request (`request_id` idempotent; no database transaction spans execution; `ADR-001`), and
  dispatches through `ADR-004` capability policy and the owning subsystem's fences (`ADR-005`,
  `ADR-011`, `ADR-012`, `ADR-014`). **`outcome_unknown` episodes strictly forbid `retry` mode**,
  admitting only `reconcile` or owner-defined `abandon` (such as retiring an unfinished local
  index under `ADR-012` while retaining uncertain effect history). Known result-availability
  failures—where execution and child effects provably completed, or proved non-dispatch
  tombstones and connectionless host-local read-only availability incidents—may be resolved by
  their contract owner from durable receipts captured before a later independently authorized
  execution for the exact same scope without rewriting historical receipts. By contrast, later
  independent success, credential renewal, plugin disablement, or UI actions never settle or
  downgrade an older `outcome_unknown` effect, and resolution compares captured
  `observation_revision` and current target fences so late results never clear newer
  observations.

### 3. Kernel-Owned Native Statistics and Coverage-Aware Projections

Core owns an immutable, versioned catalog of `NativeMetricDefinition` descriptors (`metric_id`,
`label`, `unit`, `numeric_kind`, admitted `capabilities`) projected into normalized 3NF tables
(`native_stat_metrics`, `native_stat_observations`, `native_stat_values`) across all five SQL
engines (`ADR-001`) so future Core-admitted metrics require no per-metric column migrations and
providers cannot invent metric IDs, prices, or arbitrary telemetry payloads.

The initial catalog defines non-negative integer token counters `ai.tokens.input` and
`ai.tokens.output` for `model.infer` and `model.embed` (`ADR-009`), with each value and per-
observation sum bounded by `2^53 - 1` (`model.embed` rejects any nonzero `ai.tokens.output`, and
cached or reasoning tokens already included in provider totals are never double-counted). Missing
metrics remain absent: Core never estimates token counts from text or coerces unreported calls to
`0`.

Admitted invocation contexts (`ADR-005`) may expose an optional, operation-scoped
`record_native_stats` callback closed on handler exit (granting zero storage or registry
authority; non-reporting providers remain fully eligible). Within one invocation, the first valid
value per metric wins without summing duplicates, invalid entries are ignored, and exit appends
at most one `kernel.native_stats.recorded` event carrying host-supplied invocation, caller,
capability, and provider provenance—retaining valid observations recorded before a subsequent
response-translation failure and suppressing write failures without retry so statistics never
fail or replay a model call. Daily overview summaries aggregate all `model.infer` (including
routing) and `model.embed` calls, whereas per-turn Agent Run summaries join canonical child
`model.infer` calls at most once per Run (excluding separate routing or embedding Jobs); both
report explicit call coverage (`reported_calls` vs. `incomplete_calls` / `unreported_calls`) as
non-billing lower bounds.

### 4. Operator Notification Inbox, Ongoing-Work Projection, and Optional Browser Alerts

Core owns bounded, immutable plain-text notifications (`core.notification` branes, canonical
`core.notification.{published,read,dismissed}` events, and `core.notification.evidence`
relations). In `0.1.0`, operational status, notifications (`NOTIFICATION_SCOPE =
"local.operator"`), and ongoing-work routes operate on `local.http` for the personal node's single
bound operator `PrincipalScope` (`ADR-004`, rejecting managed or foreign principals; per-
`PrincipalScope` user notification/work views and separate administrator health views remain
future enterprise cloud-VM surface extensions). Host-fixed `(source_kind, source_id, source_key)`
coordinates deterministically derive `notification_id` (`uuid5`) so identical republication is
idempotent while conflicting payloads fail closed. `severity` (`info`, `success`, `warning`,
`error`) expresses sender tone only, and text validation fails closed on leading/trailing padding,
Unicode `C*` control characters (allowing only `\n` in multiline bodies), or raw secrets
(`ADR-005`)—admitting zero HTML, scripts, URLs, callbacks, approval packets, prompts, or copied
model/Memory output.

Attention state transitions monotonically (`unread -> read -> dismissed`) via single-item or
revision-fenced batch commands (`through_revision <= page.revision`); dismissal implies `read`,
hides notices from active unread badges while preserving history, and never occurs implicitly on
view open or substitutes for approvals, cancellation, or failure resolution.

Notice producers are strictly bounded:

- **Core completion writers** run in an independent selected-storage transaction after committing
  terminal work and verifying current history, `PrincipalScope` ownership, and terminal event
  evidence (notice failure never alters completed work or replays effects). Because the
  conversation transcript already renders replies, **successful Agent turns (`COMPLETED`) emit
  neither inbox notices nor browser alerts**; turn completion notices cover only `failed`,
  `cancelled`, and `outcome_unknown` (`ADR-010`, `ADR-013`).
- **Plugin publication** is admitted solely through `publish_notification` on `ADR-002`'s
  `app.lifecycle.ready` context for artifact-pinned releases (`ADR-006`), bounded per callback
  and unconditionally revoked on hook exit—never exposed on model, Memory, construction,
  computer, or tool contexts.

Ongoing background work is a read-only projection over existing durable conversation turns
(`ADR-010`), `Job` records (`ADR-013`), host-local relevance indexing (`ADR-012`), and Memory
revectorization (`ADR-011`) for the bound operator principal—collapsing linked turn and `Job`
records into one `agent_turn` item (where owner uncertainty overrides generic running `Job`
state), filtering active work before bounded keyset pagination, reporting `observed_at` and real
owner progress units without fabricated percentages or ETAs, and never inspecting provider-
private remote ledgers. Where an authorized Web Shell (`ADR-017`) runs in a client browser
supporting the Notifications API (optional and non-blocking for headless or cloud-VM access,
using zero service workers, push subscriptions, or remote relays), explicit user gesture and
browser permission may enable disposable, content-free alerts fired solely on live transitions
observed by the running Shell (never replaying historical state on load) for confirmed approval
waits and `failed`, `cancelled`, or `outcome_unknown` turns whose click action only focuses the
view.

## Consequences

Operational health, token statistics, notifications, and active-work inspection remain durable,
rebuildable, secret-safe, and uniform across all five SQL engines without provider-ID branching
or hidden retry engines. Consequently, incomplete coverage and `outcome_unknown` episodes remain
explicitly visible until reconciled or audited by their contract owners rather than disappearing
behind UI dismissals.
