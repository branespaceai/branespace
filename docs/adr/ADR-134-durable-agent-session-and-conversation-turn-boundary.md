# ADR-134: Durable Agent Session And Conversation Turn Boundary

Date: 2026-08-22

## Status

Accepted

Amended by ADR-175 on 2026-10-18 for owner-approved personal recovery: historical turns and pending inputs remain inspectable but cannot resume; new personal work belongs to the admitted current history without managed enrollment or a managed Resume arm.

Amended by ADR-174 on 2026-10-05 for exact origin-node/attempt ownership in managed mode with separate retained evidence authority; another client startup is not interruption evidence and uncertainty is never replayed or silently rewritten. Its owner-confirmed pending-input clarification requires an exact human-session Resume arm and fresh human/enrolled-origin proof for new promotion after sign-out, expiry or restart; accepted attempts retain their custody. Recognized restoration preserves historical facts while current-history cohorts bound new admission and controls.

Amended in place on 2026-10-04 on the owner’s request for queued prompts and
explicit steering. Pending operator inputs are event-backed branes owned by the
conversation boundary, separate from accepted turns. ADR-159 defines their
optional model-boundary delivery. No additional execution authority is granted.

Amended by ADR-171 on 2026-10-01 for one idempotent routing decision before
ordinary turn acceptance. A routing reservation shares the conversation busy
fence; the selected routing Profile and actual executable Profile remain
distinct. Durable handoff reuses an exact decision/receipt, never reroutes or
replays uncertain dispatch. Existing turn and Agent lifecycles are unchanged.
ADR-171's 2026-10-15 destination amendment also admits current workspace-v5
Agents through ordinary sequential submission, retaining exact presenter,
captured Run limits, busy fence and atomic routing receipt linkage.

Amended by ADR-170 on 2026-09-25 for a locally paired remote channel route and
host-owned, route-bound single-use approval presenter. Existing grants remain
conjunctive; remote access and outbound disclosure require separate local
authorization. Local CLI and Web authority are not inherited or impersonated.

Amended in place on 2026-09-25: independent conversations use bounded concurrent
Core-owned consumers instead of one global consumer. The owner requires usable
parallel sessions; slow work in one conversation must not prevent another from
dispatching. The per-conversation nonterminal-turn fence, atomic claims, exact
authority, cancellation, and uncertain-outcome rules are unchanged.

Clarified on 2026-09-20: acceptance recovery uses the exact original command
receipt, and failed conversation publication preserves successful Run truth.
This adds no execution, retry, grant, or durable identity authority.

Amended by ADR-147 on 2026-08-27 so an ordinary durable turn may seal and run
the current standard sequential preset, retain server-owned custody across
browser refresh, pause for exact computer-operation approval, and publish
bounded workspace outputs as durable artifacts.

Accepted on 2026-08-22 after the owner required the product Shell and CLI to
provide reload-safe, Core-owned Agentic sessions rather than transient browser
invocations.

Amended in place on 2026-08-22. The old rule stopped the first contract at
polling and omitted durable display metadata and cancellation. The amended
rule admits event-backed session rename/archive metadata, a reconnectable
lifecycle projection stream, and conservative queued/running cancellation.
The reason is concrete product pressure from the same Shell and CLI consumers;
these are bounded corrections to the already-admitted durable session rather
than a second session identity or execution profile.

Amended in place on 2026-08-25 to clarify the existing reversible-archive
presentation boundary. An archived session may appear in a bounded inventory
solely so the user can invoke Restore for that exact Core session identity. It
remains unavailable as a view, conversation or history selector, and
model-context source while archived. This narrows the existing metadata and
view rule; it creates no new session identity, content-selection path, or
execution profile.

Amends: ADR-040, ADR-088, ADR-103, ADR-105, ADR-116

Builds on ADR-042, ADR-095, ADR-126, and ADR-127.

Amended by ADR-136 on 2026-08-23 to let a distinct contextual turn retain exact
artifact-version selectors and invoke the new attachment-aware profile without
reinterpreting the original model-only turn.

Amended by ADR-137 on 2026-08-23 to add a bounded Core-owned transient activity
projection alongside durable lifecycle snapshots. Activity loss never changes
turn state, and only the validated terminal message is durable public content.

Amended by ADR-138 on 2026-08-24 to replace the display-only-history stop line
for ordinary durable turns with two explicit, agent-owned conversation-history
profiles and their separate exact history-egress grant. Session identity,
state, browser independence, and conservative recovery remain unchanged.

Amended by ADR-139 on 2026-08-24 to let a failed turn projection expose one
optional closed `provider_failure_code` derived only from its exact linked
child model-terminal provenance. The session state machine, outer Agent Run
closure, content exclusion, and no-automatic-retry rule remain unchanged.

Amended by ADR-140 on 2026-08-24. The old one-session-per-Agentic-view rule
still owns the transcript and execution context, while the new exact
`spatial.semantic_neighborhood.rank` projection may return bounded read-only
links to completed canonical messages in other non-archived sessions. It does
not merge sessions, append messages or relations, alter lifecycle, or add any
neighbor to model context.

Amended by ADR-143 on 2026-08-26. Archive remains reversible and closing a view
remains non-mutating, but the archived inventory now also admits a separately
confirmed permanent deletion from the current home. ADR-143 owns its event,
projection-removal, shared-content, cleanup, and honest-erasure stop lines.

Amended by ADR-144 on 2026-08-26 to make ordinary durable turns select a
distinct artifact-authoring history profile and publish its bounded exact
output artifacts with the generated message at completion. The older profiles
remain compatibility choices and artifacts never become ambient later context.

Amended by ADR-145 on 2026-08-26. The trusted Shell now proposes bounded exact
inputs and outputs from completed turns by default, while Core continues to
seal and revalidate accepted turn attachments as durable input truth.

Amended by ADR-159 on 2026-09-06: function-tool turns add event-derived metadata receipts and an orthogonal completed_with_tool_limitations presentation; possible unconfirmed tool effects terminalize only the turn as outcome_unknown with running Job/Run/Move preserved.

ADR-159's 2026-09-07 clarification binds a function-tool turn to its exact
Job/Run at initial consent consumption through one canonical, content-free
event. The turn remains running and no Move-bearing relation is fabricated
before a Move exists. Its lifecycle states and no-retry rule are unchanged.

Amended by ADR-172 on 2026-10-04 for plugin-owned calendar calculation,
canonical scheduled occurrence admission and its explicit, finite deferred
local presentation authority. Only ADR-172's named scheduling boundary changes;
ordinary execution, browser authority and per-effect permissions remain exact.

## Context

Branespace already has durable conversations, messages, objects, Agent Run
Job/Run/Move facts, exact model-only composition presets, and a separately
served Web Shell. The current Shell nevertheless invokes the model-only Agent
Run synchronously and retains its goal and output only in browser memory. A
refresh, closed browser, or lost HTTP response therefore destroys the product
view even though Core has durable execution metadata.

ADR-103 explicitly deferred canonical turn identity. ADR-116 explicitly made
request and result content transient and did not admit a background session.
Changing either behavior as an implementation detail would silently alter
durable truth, crash semantics, provenance, and HTTP idempotency.

The architecture admission gate is met. The trusted Web Shell and local CLI
are concrete consumers of one transport-neutral application service; browser
custody and Core custody have materially different failure behavior; the
existing conversation graph and Agent Run runtime are insufficient without a
durable grouping and recovery contract; and the first supported execution
profile, states, inputs, outputs, and restart outcomes are closed.

## Decision

Branespace admits one Core-owned **durable agent session** projection over an
existing `core.conversation` brane. The public session id is exactly the
conversation brane id. There is no second durable session object, transcript
table, browser session identity, or Shell-owned source of truth.

One submitted supported single-move operation creates a durable
`core.conversation.turn` brane. The turn groups one submitted message, at most
one generated message, and the exact Agent Run Job/Run/Move that executed it.
It does not infer authorship, participation, reply structure, or provider
roles.

The inert `ai.branespace.core.conversations` manifest declares:

```text
brane type
  core.conversation.turn

relations
  core.conversation.has_turn
  core.conversation.turn.submitted_message
  core.conversation.turn.generated_message
  core.conversation.turn.executed_as_agent_run
  core.message.generated_by_agent_run

events
  kernel.conversation.session.renamed
  kernel.conversation.session.archived
  kernel.conversation.session.restored
  kernel.conversation.session.deleted
  kernel.conversation.turn.accepted
  kernel.conversation.turn.dispatch_started
  kernel.conversation.turn.context_selected
  kernel.conversation.turn.cancellation_requested
  kernel.conversation.turn.cancelled
  kernel.conversation.turn.completed
  kernel.conversation.turn.failed
  kernel.conversation.turn.outcome_unknown
```

### Graph Meaning

The participant shapes are:

```text
core.conversation.has_turn
  conversation -> core.conversation brane
  turn         -> core.conversation.turn brane

core.conversation.turn.submitted_message
  turn    -> core.conversation.turn brane
  message -> core.message brane

core.conversation.turn.generated_message
  turn    -> core.conversation.turn brane
  message -> core.message brane

core.conversation.turn.executed_as_agent_run
  turn -> core.conversation.turn brane
  job  -> Job
  run  -> Run
  move -> Move

core.message.generated_by_agent_run
  message -> core.message brane
  job     -> Job
  run     -> Run
  move    -> Move
```

The first three relations define grouping only. The execution relation links
the episode to exact lifecycle truth. The message provenance relation means
that the message stores the validated public output of that exact completed
Agent Run. It does not claim direct model production, assistant authorship,
truth, contextual use, or authority.

### Turn State Machine

The accepted states are:

```text
queued  -> running -> completed
  |          |     -> failed
  |          |     -> outcome_unknown
  |          -> cancellation_requested -> cancelled
  -> cancelled
```

`accepted` creates the turn, submitted message, exact selected composition,
and `queued` projection in one database transaction after the message object
has been stored. Acceptance returns before provider execution. At most one
turn per conversation may be non-terminal in this first contract.

`dispatch_started` is durably committed before calling `agent.run`. The
process-generation claim that owns dispatch is stored only in the rebuildable
turn projection. Browser disconnection, navigation, refresh, presenter-token
rotation, or HTTP response loss never changes turn state or cancels work.

`completed` requires a successful exact Agent Run, validated response blocks,
an object-backed output message, conversation membership, generated-message
grouping, exact Job/Run/Move linkage, and Agent Run output provenance in one
transaction. Known rejection or failure records `failed` without fabricating
an output message. Once dispatch may have crossed an effect boundary but its
outcome cannot be proven, Core records `outcome_unknown`; it never
automatically redispatches that turn.

For a known ADR-139 provider failure, the failed turn projection may expose
`provider_failure_code` only when Core derives it from the exact validated
child model-terminal fact linked through that turn's Agent Run provenance. It
does not create another event or diagnosis authority. Missing, legacy,
malformed, contradictory, foreign, or unlinked child facts retain the generic
failed diagnosis; the Shell must not infer a code from text, timing, provider
identity, or browser state.

Queued turns that were never claimed may be claimed after process restart.
Turns left `running` or `cancellation_requested` by a lost process generation
become `outcome_unknown` on startup.

Cancellation is a separate idempotent command. A queued turn may become
`cancelled` before dispatch. A running turn first becomes
`cancellation_requested`; this fences successful output publication but does
not claim that a provider request, payment, remote computation, or other
already-dispatched effect was stopped. The owning worker continues to settle
the bounded provider call. A known settled result then closes the turn as
`cancelled` without a generated message; an uncertain provider outcome closes
as `outcome_unknown`, never `cancelled`. Cancellation does not redispatch,
retry, detach, or transfer provider custody.

The contract still has no automatic retry, resumable provider checkpoint,
parallel turn in one conversation, or fallback transition. A future contract
may add those only with exact provider and external-effect semantics.

### Durable Session Display Metadata

Session display metadata is an event-backed projection over the same
`core.conversation` identity. A bounded explicit title may override the
derived first-message title. Archiving is a reversible tombstone for ordinary
session listing; it does not delete graph facts, messages, objects, Run facts,
or events, and it never cancels active work. Rename, archive, and restore are
separate idempotent commands. Their projection may be rebuilt from the durable
events above.

An Agentic Shell view binds one-to-one to one session id. The Shell restores
non-archived sessions as views after reattachment, and creating an Agentic view
first creates its Core session. Browser view ids, selected-tab state, DOM,
menus, scroll position, and theme remain disposable presentation state. A
closed tab may disappear from the current projection without changing the
session. Archive is the reversible product action; ADR-143's separately named
Delete permanently action exists only inside the archived inventory and does
not claim physical or forensic erasure.

An archived session may appear in one bounded inventory with its exact Core
session identity and bounded display metadata. The actions admitted from that
inventory are Restore and ADR-143's separately confirmed Delete permanently
for that exact identity. The inventory row is not an Agentic view, transcript,
active session, conversation selector, history selector, or alternate
model-context selector; opening the inventory must not bind or disclose the
archived conversation. Only a successful exact Restore returns the session to
the non-archived listing and makes it eligible for an ordinary one-to-one
Agentic view. Delete permanently removes it under ADR-143 and never opens it as
history. The inventory is therefore not a historical-session selector. No
historical-session selector or second browser session identity is admitted.

### Content And Selection

Submitted and generated text use the existing
`core.message.content.v1` object envelope. Events and the turn projection
contain no prompt or output bytes. The accepted event records only bounded
identity, lifecycle, selection, and reason metadata.

The turn seals one current ADR-127 composition selection: preset id and
revision, exact agent provider and plugin, exact model provider and plugin, and
model id. It also seals the session-owned execution profile and, where
applicable, ADR-136's exact attachment selection submitted for that turn and
confirmation. ADR-145 permits that selection to name a newly imported version
or an exact version from an earlier completed turn.
The saved preset remains independently mutable; the turn retains the accepted
operation intent. It stores no secret, bearer, grant, connection credential,
runtime callable, or context-preset identity.

Every dispatch revalidates the current provider/runtime binding and exact
profile-required authority through ADR-116. A legacy profile requires its
unchanged leaf-model grant. Either ADR-138 history profile requires both that
grant and its exact
`agent.run.conversation_context_egress_authority_scope.v2` grant. Core checks
the pair from one current permission snapshot before history materialization
and again immediately before model custody. Session acceptance is neither
grant and does not reserve a provider effect. A later model override affects
only the newly accepted turn and does not mutate the preset.

Ordinary durable turns select ADR-138's history model-only profile when they
have no current attachment and its history contextual profile when they do.
The exact bound agent provider owns prior completed-text composition through
the restricted host source; Core records the closed selection and ADR-105
message-level input lineage. Zero earlier history is valid. Core discovers no
ambient prior attachment; only ADR-145's exact Shell-submitted completed input
or output selectors may enter the contextual turn. Failed output, Memory, and
hidden Shell transcript remain excluded. Older profiles remain explicit
compatibility choices, never implicit fallback.

A leaf-model grant created for an older turn or compatibility profile never
authorizes the history-bearing dispatch. Missing, revoked, unreadable, or
stale history authority fails the claimed turn before the next custody
boundary; the worker neither drops history nor resubmits under a legacy
profile. Restart and reconnect re-derive the same required set instead of
trusting a browser projection or an earlier inspection result.

### Application And Surface Semantics

One transport-neutral application service owns session creation, bounded
listing and inspection, turn acceptance, claiming, terminalization, and
startup reconciliation. CLI and authority-verified local HTTP are consumers of
that service. HTTP transport schemas, status codes, polling, and Shell view
state do not own domain rules or durable facts.

Turn submission is a dedicated ADR-040 command. It requires exactly one
trusted local command authority and one bounded caller idempotency key. The
idempotency reservation, accepted event, graph facts, and queued projection
commit together. A matching duplicate returns the original turn identity;
reuse for different content or selection conflicts. The background dispatch
uses a separate deterministic idempotency key derived from the turn identity
for the unchanged Agent Run command.

After a lost response, an authority-verified read may recover the accepted turn
identity from the original authority scope, provider scope, and idempotency
key. The read creates no reservation and dispatches no work. An absent receipt
does not prove rejection. The Shell retains its draft until this exact receipt
and canonical turn are known; a turn count or another page's submission is
never acceptance evidence for that draft.

When a successful Run cannot publish its conversation output, the worker
settles the turn using the existing failed or outcome-unknown state. It
preserves the completed Run and validated input lineage, does not fabricate an
output, and never repeats inference. Canonical completion already committed
before an acknowledgement was lost takes precedence over failure settlement.

Session reads that reveal message content require trusted local authority and
`Cache-Control: no-store`. List and inspection results are bounded. The Shell
may poll or reconstruct its entire visible state after reload; it cannot alter
or complete work by rendering it.

The server owns a bounded set of consumers for supported durable turns. Each
consumer atomically claims at most one turn and retains its execution and
settlement custody until completion. Independent conversations may run
concurrently; at most one turn per conversation may remain nonterminal. The
host fixes a finite concurrency bound, and excess accepted turns remain in the
durable queue rather than spawning unbounded tasks or provider calls. This is
bounded dispatch over the existing turn ledger, not a second scheduler, queue,
or retry authority. Graceful shutdown fences new claims and settles every
already-admitted claim before unloading its runtime generation. A failed
consumer fences new claims while other admitted claims retain settlement
custody. Hard process loss follows the
`running|cancellation_requested -> outcome_unknown` rule above.

An authority-verified HTTP client may subscribe to a bounded Server-Sent
Events lifecycle projection for one session. Each item is a validated current
session snapshot or keepalive cursor derived from Core state; the connection
is not canonical truth, does not own execution, and disconnect never cancels
work. Reconnection rereads Core and can resume from durable turn event
sequences. This lifecycle stream must not be described as provider-token
streaming: under the current `model.infer.v1` contract, provider output becomes
available only as the validated terminal message. True token streaming
requires a separately admitted provider contract and may not be simulated by
replaying a completed response as fake live deltas.

## Alternatives Rejected

### Keep The Transcript In Browser Storage

Browser storage cannot own Agent Run lifecycle, prove output provenance, or
survive another client, profile, or cleared browser state. It would make a
projection canonical.

### Infer Turns From Adjacent Messages Or Events

Adjacency cannot distinguish retries, tools, multiple outputs, missing output,
or an uncertain execution. ADR-103 already rejects that inference.

### Automatically Retry Every Running Turn After Restart

Dispatch may already have reached a paid model or another external effect.
Blind replay would convert an uncertain outcome into an unproved second effect.

### Change The Existing Agent Run Profiles To Become Sessions

Agent Run profiles define execution semantics; a session groups durable human
interaction around an exact execution. Collapsing them would reinterpret
ADR-116 and ADR-123, and would make conversation concerns part of the agent
provider contract.

### Persist Prior Messages As Ambient Prompt Context

History visibility does not prove relevance, policy admission, physical
bounds, or exact lineage. Reusing display history directly remains rejected;
ADR-138 later admits only its explicit bounded, agent-owned profiles.

## Consequences

Users can submit a turn, navigate elsewhere, close or refresh the Shell, and
later reopen the same conversation to see queued, running, completed, failed,
or uncertain state and retained text. Core remains the sole lifecycle owner;
the Shell is disposable.

The amended slice supports the admitted single-move compositions, one active
turn per conversation, retained text, ADR-136 exact turn attachments,
ADR-138's bounded earlier completed-text context, polling or reconnectable
lifecycle snapshots, event-backed rename/archive metadata, conservative
cancellation, and conservative crash recovery. Sequential resumable agents,
ambient or summarized context, Core-discovered attachments, provider-token deltas,
retry, semantic authors, and background scheduling beyond the bounded worker
remain unadmitted here.

### Pending operator inputs (2026-10-04 amendment)

A conversation may retain a bounded ordered list of pending operator inputs.
These are intent, not accepted turns or tool observations. Content and captured
submission selections live in local content-addressed objects; canonical events
retain only identities, revisions, object references and lifecycle facts.
Projection tables are rebuildable and normalized. Enqueue is idempotent; edits,
removal and ordering use exact revisions. The Shell is only a projection.
Permanent conversation deletion includes all pending-input content revisions in
the existing resumable object cleanup; replay respects conversation tombstones.

Core promotes one queued input through the existing ordinary, function-tool or
routing submission owner, preserving the one-nonterminal-turn fence. Promotion
revalidates exact captured Profile revisions, grants, presenter and Run controls;
no current-default substitution or new approval inheritance is allowed. A receipt
links the pending input to the accepted turn. Shutdown drains claimed admission
before retiring its worker/runtime generation. A dispatch with uncertain admission
is held for review, never automatically retried. Process loss similarly holds any
unacknowledged handoff; queued inputs survive. Browser visibility is irrelevant.
After Core restarts, unclaimed inputs pause;
explicit Resume may refresh only their authenticated presenter liveness metadata,
within the same authority scope and Shell origin. Profiles, controls and held
handoffs are unchanged.

For managed conversations, ADR-174 additionally binds promotion to the recorded
enrolled origin, exact memory-only human session and explicit Resume. Sign-out,
session expiry/replacement or origin restart closes new promotion admission;
fresh sign-in alone cannot resume it. Service acceptance requires fresh human and
enrolled-origin proof, and atomically links the exact current queue head to its
accepted turn and receipt. An already claimed/on-wire promotion may still commit;
it retains its attempt custody and grants no authority for the next input. This
does not change personal queue behavior or turn accepted work into a new login
requirement.

After ADR-175 recognized restoration, new managed intake, active-turn exclusion
and pending-input capacity select only the canonically proved current-history
cohort. Its control starts paused; old Resume and terminal-failure review facts
cannot authorize it. Prior-history inputs, captures, admission and turn states
remain unchanged and inspectable; excluding them from new-work capacity is not
cancellation, settlement or replay. Historical reads require current membership,
private ownership and verified history lineage, never an old proof or Resume arm.
The existing one-active-turn fence remains exact within the current history;
restoration cannot retarget an old input, invent a removed/held/terminal fact or
make another node recover its attempt. Under ADR-175's owner-approved personal
recovery extension, the same history separation applies to personal work: current
worker selection, active-turn exclusion and pending-input capacity exclude historical
work without altering its facts. Historical reads retain private ownership and verified
lineage; mutation and dispatch require the admitted current history. New personal
controls retain their ordinary initial defaults, without managed enrollment or a
managed Resume arm. Initial-history behavior and ordinary permission checks are unchanged.

Failure, cancellation and outcome_unknown pause remaining inputs until explicit
operator review, including routing attempts that end before a turn exists.
Pause stops future handoffs, not an already claimed dispatch.
Only pending inputs can be edited or reordered. Started cards remain visible until
their turn ends; terminal receipts remain inspectable even when cards disappear.
Steering targets one exact running turn, remains distinct from later-turn queueing,
and is consumed only through an explicitly supported execution boundary. Late
unconsumed steering is held for review, never silently turned into a new turn.

A browser-only queue was rejected because closing a view would lose execution
intent; accepting all queued inputs as turns was rejected because it would change
the existing turn admission and runtime custody rules. This bounded intent ledger
adds durable state without adding a broker, queue service or provider dependency.
