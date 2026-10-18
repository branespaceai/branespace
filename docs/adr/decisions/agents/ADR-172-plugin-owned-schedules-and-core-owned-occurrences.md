# ADR-172: Plugin-Owned Schedules and Core-Owned Occurrences

Date: 2026-10-04

## Status

Accepted

The owner requested replaceable scheduling plugins, a first-party onboarding
default, skipped missed runs, and configurable conversation reuse with a new
conversation per occurrence as the default. Implementation and release
qualification remain separate evidence.

Amends: ADR-004, ADR-123, ADR-133, ADR-134, ADR-143, ADR-159, ADR-162, ADR-171, ADR-173

Amended in place on 2026-10-17 with owner approval: permanent conversation
deletion retains content-free occurrence references and pauses reuse tasks.
ADR-143/173 permit those exact deletion facts to validate retained scheduling
history; they confer no conversation access, restoration or execution authority.

Amended by ADR-175 (personal same-instance recovery, clarified 2026-10-18):
restored schedule definitions and occurrence receipts grant no current dispatch.

## Context

Users need recurring and future Agent submissions without keeping a conversation
tab open. Calendar calculation is replaceable behavior, while Core must retain
canonical occurrence claims, existing execution authority and uncertainty across
browser refreshes and runtime interruption.

## Admission Gate

- **Concrete pressure:** a locally configured task must start at a future time,
  including when no conversation tab is mounted.
- **Durability:** recurring intent, occurrence admission, restart recovery and
  deferred local authority outlive the creating browser request.
- **Alternatives:** browser timers lose work when the browser closes; arbitrary
  plugin background loops couple scheduling to execution and effect authority;
  deferral leaves the requested workflow absent.
- **Novelty:** neither a pending conversation input nor a remote channel route is
  authority for recurring, unattended local admission. This choice spans both
  executable Profile families and the routing boundary.
- **Stability:** ownership does not depend on a calendar algorithm, UI, provider,
  process supervisor or individual task.
- **Ownership:** a registered provider computes calendar occurrences; Core owns
  durable intent, finite admission, execution custody and approval routing.

## Decision

### A replaceable calendar provider

`schedule.next`, contract `schedule.next.v1`, is a pure, local, low-risk
capability stewarded by `ai.branespace.core.tools`. It accepts a bounded
recurrence definition and an exclusive UTC lower bound, and returns the next
UTC occurrence or an exhausted result. It receives no prompt, Profile,
credential, conversation history, storage handle or execution callback.
Generic capability invocation and payload tracing reject `schedule.next`; only
the closed calendar owner admits it. Core validates the exact registered contract, risk and future result before
using it. Selecting a scheduling provider grants no model or tool authority.

Calendar policy belongs to the provider. The first-party local implementation
supports once, hourly, daily, weekly and monthly rules with an explicit IANA
time zone. Invalid calendar dates and nonexistent local times are skipped;
an ambiguous local time produces one occurrence, on its first fold. This is
an implementation policy, not a mandate for every future scheduling provider.
Providers may be replaced without changing the ordinary turn executor.

`ai.branespace.scheduler.local` is an ordinary registration-only plugin in the
closed onboarding addition set. Onboarding installs, enables and activates it.
It has no lifecycle loop, network access requirement or storage implementation.

### Durable recurring intent and occurrence admission

A schedule is a revisioned brane backed by canonical events. Its definition
captures instructions, selected scheduling provider, recurrence and an exact
saved execution or routing Profile revision. Mutable tables are rebuildable
projections. Occurrences are separate branes, related to the schedule and,
when admitted, its ordinary conversation and turn. No plugin settings array,
browser storage or private plugin database is canonical scheduling truth.

Only an authenticated local operator can create, activate, edit, pause or
delete a schedule. Saving an active schedule explicitly delegates repeated
submission of those instructions using that exact Profile. It grants no new
model disclosure, tool, computer, artifact or external-effect permissions.
Existing permissions, currentness and policy are checked on every admission.
Changed or unavailable executable Profile bindings, or an unavailable scheduling
provider, pause the schedule for local review; Core
does not silently select a new Profile or scheduling provider.

The host ticks only while Core is running. It does not install an OS daemon,
wake a sleeping machine, or promise execution while Core is stopped. Startup
and detected sleep gaps advance to the next future occurrence. Missed times
are not replayed. An overdue one-shot task becomes visibly missed.

Admission atomically reserves a unique schedule revision and due time before
starting work. Only one occurrence of a schedule may be active. A due time
while its previous occurrence is still active is skipped, not queued.
The host admits at most four simultaneous scheduled runs; due occurrences
exceeding that capacity are visibly skipped rather than accumulated. A
failed, cancelled or uncertain occurrence pauses future scheduling for review.
Restart never retries an occurrence whose admission or effects are uncertain.

The scheduler module's conversation policy defaults to a new conversation per
run. A user may choose one conversation per schedule. That choice is captured
for an occurrence before admission. Existing conversation busy fences apply;
the scheduler cannot steer a manually running turn or bypass its input queue.

### Deleted conversations and retained occurrence history

The owner-approved 2026-10-17 amendment replaces the assumption that an admitted
occurrence always has live conversation/turn relations. Permanent deletion keeps
its terminal outcome and content-free identity references, validated against the
exact canonical submission and deletion facts. Database-enforced relationships
resolve each target to its live projection or the existing conversation-deletion
tombstone; missing graph relations alone never prove deletion. Turn references
must belong to the same conversation. These are projections in the selected
ADR-175 database, not another durable identity universe.

The authorized deletion transaction retires those references before removing live
projections. Active occurrence custody blocks deletion, including a claimed reuse
occurrence that has not yet bound its conversation. A task whose current definition
reuses the deleted conversation pauses for review. An explicit subsequent save can
start a new conversation series with the same selected Profile and grants; Resume
alone cannot substitute context. Tasks selecting a new conversation per occurrence
continue under their existing state. Deleted or completed tasks never reactivate.
Deletion neither edits a terminal outcome nor replays work, including uncertain
work. Rebuild and current-version restoration must preserve these distinctions.

Retaining every live conversation brane would broaden deletion, cascading away
history would hide outcomes, and permanently forbidding deletion would strand the
user's data. Content-free retired references preserve history while allowing
ordinary deletion; reuse requires a deliberate review before future admission.
This is a bounded amendment to the existing scheduling and deletion owners, with
no new ADR identity, normative companion, or permission grant.

### Personal recovery and explicit resumption

ADR-175's approved same-instance recovery preserves prior-history definitions and
occurrence receipts for inspection. They confer no current admission, conversation
exclusion or active-run capacity; recovery does not rewrite their outcomes. A restored
task visibly requires review. Explicit Resume captures a new current-history definition
of the reviewed instructions and selects its next future time; missed runs stay skipped.
An explicit edit may do the same. Pause or delete remains available without granting
execution. Existing Profile, permission, conversation-deletion and uncertainty checks
remain binding. Native storage validates historical references before excluding them
from current admission; inspection and projection rebuild confer no new authority.

### Deferred local submission and later human presentation

A host-owned, generation-bound scheduled admission binds one canonical
occurrence, its exact revision, Profile, finite run limits and local operator
creation provenance. No browser bearer, browser binding key, page instance or
presenter secret is persisted or borrowed for background execution. A local
HTTP creation remains the initiating command provenance of its explicitly
deferred local submission; it is never relabelled as a controlling terminal or
remote channel.

The existing local Web execution pipeline may use a separate, ephemeral
per-occurrence presentation rendezvous. It is identified as scheduled custody,
not browser liveness. Its private creation path requires the canonical claimed
occurrence; ordinary HTTP submission cannot use it as a browser session.
It can start only the occurrence's one admitted turn. It cannot sign approval
decisions or confer run-delegated effects.

A currently authenticated trusted Shell may claim presentation of that exact
scheduled turn. The claim provides only finite, occurrence-scoped signing
material, never a browser key or reusable scheduling authority. Every decision
still binds the exact current challenge, rendering, nonce and deadline through
the normal approval owner. Closing the browser does not approve a request.
Core restart invalidates all process-local presentation custody. Existing
uncertain outcome and no-replay rules remain binding.

Scheduling uses ordinary durable conversations, activity projections and
approval controls. Routing remains a single separately admitted pre-execution
selection, bounded by the saved routing Profile. A scheduler never calls a
concrete engine, model or remote tool directly.

## Precedence and consequences

- ADR-004 admits the closed, pure scheduling contract, without a plugin-owned
  invoker or storage context.
- ADR-133 adds the one named registration-only onboarding runtime.
- ADR-134 admits recurring intent and occurrence branes outside the ordinary
  pending-input ledger. Its turn idempotency and busy fences remain unchanged.
- ADR-123/159/162 admit the explicit scheduled presentation rendezvous described
  above; ordinary Web sessions still require their actual browser authority.
- ADR-171 admits the same exact routing Profile through a claimed scheduled
  local submission, preserving selection grants and target authority.

This adds a small durable admission mechanism and a dedicated authority path.
It deliberately does not generalize a job orchestrator, add a distributed
queue, promise exactly-once external effects, or permit plugin-owned timers.
Selected-database transactions provide occurrence deduplication, not proof of
remote non-execution after a crash.
