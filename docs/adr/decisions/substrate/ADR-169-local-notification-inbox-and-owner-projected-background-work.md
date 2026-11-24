# ADR-169: Local Notification Inbox And Owner-Projected Background Work

Date: 2026-09-25

## Status

Accepted

Amended in place on 2026-11-23 at the owner's request. The conversation itself
shows a successful reply. Successful Agent turns therefore produce neither a
durable inbox notice nor a browser desktop alert.

Clarified 2026-11-04 under the approved operation-owned storage plan: a Core
completion adapter observes the exact committed owner evidence and publishes
its notice in one independent selected-storage writer. It does not open a
separate proof reader. This writer remains outside the completed operation;
failed notice publication cannot change that operation or authorize replay.
Plugin lifecycle publication retains its original callback-lifetime checks.

Amended in place on 2026-10-04 at the owner's request to admit opt-in,
browser-local desktop alerts from observed conversation state. The durable
inbox and plugin publication boundary remain unchanged.

The owner requested a durable kernel-governed notification facility for Core
and plugins and a global Notification Center for background-work awareness.

Amends: ADR-004, ADR-016

Builds on ADR-001, ADR-002, ADR-040, ADR-121, ADR-134, ADR-161, ADR-162,
and ADR-167. Existing execution, disclosure, and failure semantics are unchanged.

## Context

Agent turns and index maintenance already have different durable owners, but
their completion and ongoing work are difficult to find outside one view.
Plugins also need a governed way to address the local operator. Transient
toasts and raw events are not an inbox; an operational failure is not an
informational message, and dismissing one cannot resolve the other.

These concrete consumers require shared durable message identity, provenance,
local-operator attention state, and a plugin contribution boundary. A process
array, per-plugin inboxes, and deferral have materially different persistence
and authority properties. Neither ADR-167's unresolved/resolved failure state
nor ADR-168's numeric observations can honestly own this lifecycle. The choice
is independent of a menu, provider, endpoint, or rollout. Kernel notification
semantics use persistence ports; existing operation owners retain execution.
This satisfies all six admission questions in the register.

## Decision

### Durable Local Notices

Core owns bounded, immutable, plain-text notifications with stable brane
identity, origin, host-recorded time, and optional typed evidence links.
The first delivery scope is this installation's single local operator, shared
by its authorized browser profiles. Browser identity is not a new recipient.
Multi-user delivery, synchronization, remote push, email, and remote delivery
are not admitted by this decision. The browser-local presentation exception
below does not extend durable delivery scope.

Published, read, and dismissed facts are canonical events. Notification rows
and separate local attention rows are rebuildable projections with indexed,
deterministic pagination. Read and dismissal are monotonic, idempotent local
attention changes. Dismissal removes an item from the inbox and unread count;
history remains inspectable. Opening the center does not mark anything read.
An older read or another browser cannot restore unread state or resurrect a
dismissed notice. Missing or corrupt projection evidence is unavailable, not
an empty inbox. Migration remains forward-only and transactional.

The host fixes source kind and identity. A bounded deduplication key is scoped
to that source; identical repeated publication returns the same notice.
Reusing its identity with different content or provenance is rejected. Notices
are immutable; a later meaningful fact uses a new key. Publication and its
brane/evidence/attention projections commit atomically. No provider call occurs
inside that transaction. Rebuilding executes no producer and grants no authority.

Presentation includes a title, body, and information/success/warning/error
tone. Tone conveys the sender's message, not kernel health, risk, authority or
proof of an operation outcome. Text is inert: no HTML, scripts, arbitrary action
URLs, executable callbacks, approval packets, prompts, credentials, raw
exception dumps, or copied model/Memory output. Host-authored completion
messages refer to exact durable owner facts and disclose no request contents.
Notification retention is not a secret vault or an additional model output
channel. Dismissal never acknowledges a permission, cancels or retries work,
resolves an operational failure, or settles an uncertain external effect.

### Governed Producers

Core operation owners may publish through a kernel service and the application's
transaction composition. The service owns validation, source-scoped identity,
attention lifecycle and repository ports; it knows no plugin algorithms.
Concrete completion wording and the decision that an owner fact warrants a
notice stay with its owner adapter. No generic event fan-out or scheduler is
introduced. A missed best-effort notice cannot rewrite a completed operation
or cause its effect to be repeated.
The completion adapter's own writer validates current history, local-operator
scope, private ownership and exact terminal evidence before publishing. Core
notification writes use the selected adapter's existing admitted generic writer
entry, without a preliminary admission read. Commit and confirmed cleanup precede
returning a publication result; uncertain delivery never implies owner failure.

The initial plugin entry is an optional `publish_notification` on the existing
admitted app-lifecycle hook context. The host fixes the exact loaded plugin,
release, hook, and signal attribution; source-only releases without an exact
runtime artifact revision have no publisher. The plugin supplies only the bounded
deduplication key and plain presentation fields. The dispatcher revokes the
publisher on success, failure, timeout, and cancellation. Retained references
and spawned background work cannot publish after the hook ends. Publication
is bounded per callback and provides no database, event writer, service locator,
generic invoker, other-plugin identity, or attention-state mutation access.
Old hooks remain compatible. No notification is emitted by discovery or
runtime registration alone.

This extends ADR-004's membrane and ADR-016's app-lifecycle context only.
It deliberately does not add a free-text reporter to model, Memory,
construction, computer, or tool invocation contexts: such a channel could
bypass their disclosure contracts. Arbitrary long-running plugin threads,
recurring schedules and messaging receivers have no general background context
today. Future admitted handlers may use the same notification service, but need
their own lifetime and authority boundary; this decision does not invent one.

### Ongoing Work Is An Owner Projection

The Notification Center also reads ongoing work using existing durable Job and
conversation-turn identities. It creates no second execution state machine,
task table, scheduler, retry loop, heartbeat truth, or fabricated Job for
provider-private work. An exact linked conversation turn is one item even when
it also has a Job. Owner uncertainty takes precedence over a generic running
Job; waiting for approval requires affirmative evidence from its existing owner.
Terminal turns with unfinished owner work remain inspectable as such.

Membership is filtered before bounded keyset pagination. Old completed Jobs
must not consume the active page. Each page declares its observation time and
whether more items exist; live pages are not a frozen all-task snapshot. A
missing row on a later page is not proof of completion. Progress is shown only
when supplied by the existing owner, with its real unit. Source-revision
coverage is not percentage, elapsed time, vectors, tokens, or a completion ETA.
Work with no disclosed progress stays indeterminate.

Host-local relevance coordination remains under ADR-161. Authority-local and
Memory-private ledgers remain with their providers; the center must not read
their private tables, invoke planning, acquire maintenance, or infer liveness
from a saved running state. Reads and refreshes perform no effects. Existing
specialized views continue to own controls and recovery. Incomplete or failed
reads retain clearly stale information rather than claiming all work is done.

### Surfaces

The trusted Shell may offer opt-in desktop alerts through the browser's local
Notifications API while the page is running. Enabling requires an explicit
user gesture and browser permission. A browser-local preference is disposable
presentation state, never an authority grant. Alerts use fixed host-authored
text for confirmed approval waits and observed conversation turn failure,
cancellation or uncertain outcome; no conversation titles, prompts, output, tool
arguments, plugin text, credentials, or approval packets reach OS surfaces.
Only a transition observed by the current Shell produces an alert; loading
historical terminal state does not replay it. Repeated observations are
coalesced, resolved approval alerts are closed, and unavailable reads do not
manufacture success or an approval request. Clicking only focuses the local
view; it never decides an approval, changes inbox attention, or repeats work.
Closing a view or retiring its Shell drops that disposable alert's navigation.
Browser suspension, shutdown, unsupported APIs, denied permission, and OS
notification settings can prevent or delay delivery. No delivery guarantee,
service worker, push subscription, remote relay, or new durable queue is added.
The durable inbox and in-app badges remain the inspectable fallback.

Authenticated local HTTP exposes bounded inbox/work pages and explicit
idempotent read/dismiss commands through the existing Shell authority. There
is no unauthenticated publication or arbitrary caller-supplied plugin identity.
The Shell uses the shared menu, dialog, status, and progress controls. It
preserves open-panel identity across refresh, has bounded cancellable reads,
and does not poll each historical job independently. Unread notification counts
remain distinct from unresolved operational failures and do not change Normal
or Alternate law.

## Consequences

A transient array is small but loses notices and attention state on restart.
Separate plugin inboxes fragment identity and user awareness. Reusing failures
would conflate dismissal with recovery. A universal task/notification engine
would duplicate execution and invite unsafe retry semantics. Deferral preserves
the current scattered experience.

The selected design adds a small durable local inbox and a read-only common
work view. It deliberately exposes current gaps: provider-private progress may
be unknown, delivery can fail independently of execution, and future background
plugin handlers require explicit admission. Local notice text persists in
canonical history; producers must keep it appropriate for that retention.
