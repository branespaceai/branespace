# ADR-164: Supervisor-Owned Controlled Runtime Generation Rollover

Date: 2026-09-05

## Status

Accepted

Amended by ADR-175 on 2026-10-25 for a separate pending native record-preparation
handoff before activation success; ordinary post-success rollover remains unchanged.
Amended with ADR-175 on 2026-11-27 to admit measured progress, a cooperative stop and explicit recovery through the original supervised preparation.
Amended by ADR-174 on 2026-10-05 for separate managed namespace/maintenance authority; local supervisor rollover cannot elect a service or run enterprise DDL.

Accepted on 2026-09-05 to remove manual restarts after plugin replacement.
Owner-approved amendment, 2026-09-06: durable Shell holds across reloads/tabs,
supervisor-lifetime restart proof, and nullable artifact identity for non-Python plugins.

Owner-directed amendment, 2026-09-25: explicit fixed-origin development launches
reuse controlled Core replacement; exact activated-but-unmounted repair may request it.

Owner-directed amendment, 2026-10-04: admit a fixed, explicitly confirmed
operator restart from the System menu. A settled operator restart begins a new
runtime lifetime on the retained listeners; automatic plugin rollovers do not.

Clarified by ADR-040's 2026-09-24 amendment: lifecycle commands refuse before
effects during agent activity; the refusal releases the Shell hold without rollover.

Amends: ADR-016, ADR-040, ADR-162

Builds on ADR-008, ADR-123, ADR-126, ADR-147, and ADR-162.

## Context

ADR-008 owns durable lifecycle; ADR-016 freezes generations. ADR-162 owns listeners
and renewal; ADR-123/147 own effect settlement. Valid Profiles and operator recovery
need controlled replacement, changing supervisor ownership, exit meaning and Shell trust.

## Decision

### Explicit operator restart (2026-10-04 amendment)

The fixed `shell.runtime.restart` command requires confirmation, ADR-040
authority and admission, and an exact expected generation. Process, signal,
plugin, executable, and force selectors are forbidden. Its private requester
is unavailable to agents; it grants no provider capability or data repair.

Operator restart intentionally interrupts work using the existing admission
fence, bounded graceful drain, and settlement. Queued prompts pause; unknown
effects stay unknown and are never replayed. Failed shutdown cannot authorize
planned replacement. Unresponsive or unsupervised Core reports unavailability.

The generation precondition and single-flight latch suppress duplicates. The
response finalizer arms restart even after delivery failure. The Shell never
retries that mutation: bounded authenticated renewal must prove a different
generation and lifetime before page reload. Unsent browser text may be lost;
timeout remains explicitly unverified. A confirmed restart may upgrade a
pending plugin rollover, but cannot restart or bypass its settlement sequence.

A distinct private Core exit status permits a new supervisor-owned runtime
lifetime after old-child settlement, retaining listeners and durable data.
Installed launches replace Core/Shell; development replaces only Core.
`supervisor_lifetime_id` changes on explicit restart or a new outer launch,
never plugin rollover or crash recovery. This supersedes the outer-process-only
rule while preserving listener custody and excluding generic process control.

During a managed-runtime hold, fresh binding authority may be obtained solely
for restart and replacement verification, without exposing ordinary commands
or erasing the hold. Normal bootstrap then applies exact hold retirement and
the durable unverified recovery notice. There is no database repair or replay.

### Durable Success May Request Reconciliation
The existing lifecycle command remains the sole owner of install, enable,
disable, uninstall, activation, migration, artifact staging, event append, and strict
readback. An ordinary runtime rollover is eligible only after that command returns a
durably proven successful projection whose closed result says that the current
process generation requires reconciliation.

Authentication, request validation, exact source and lifecycle identity, and
ADR-008 transition semantics remain unchanged. Neither the lifecycle command
nor the new HTTP contract accepts a plugin, manifest, request-body, query,
provider, or runtime-contribution value as rollover input. No supported plugin
or runtime contract exposes the requester, shutdown mechanism, exit status, or
supervisor handle. This is contractual authority reduction, not containment of
already-trusted in-process plugin code.
The lifecycle response distinguishes:

- no runtime reconciliation required;
- supervised-runtime managed reconnection; and
- manual development-runtime restart required.

Replacing an installed release is reconciliation-eligible when the command's
durable result says `release_replaced`, even though replacement deliberately
returns that plugin to the installed phase. A plain first install and an exact already-installed result require no rollover.
An exact successful `already_activated` result may request rollover only when
canonical activated release identity differs from the mounted generation; a
coherent already-mounted identity remains a no-op. This repairs out-of-band
lifecycle changes without generic restart authority.

Only a Core child launched by the installed Web Shell supervisor or explicit
fixed-origin `serve --shell-url` coordinator receives the host-owned rollover
requester. Development retains the requested Core listener, the pinned Vite
Origin and one supervisor lifetime while replacing only Core. Vite remains
externally owned. Each exact planned exit permits one replacement attempt;
unexpected exit or failed replacement stops development without replay. Plain
unsupervised `serve` reports manual development-runtime restart required.
The lifecycle mutation and the rollover request are not one transaction. The
successful durable lifecycle fact remains canonical if response delivery,
shutdown, or replacement startup later fails. Core does not roll it back,
repeat the lifecycle command, restore an old release, or reinterpret a missing
response as failure.

### Native record preparation before activation (2026-10-25 amendment)

An authenticated exact Web activation may admit one pending native preparation handoff when ADR-013/175 require record-schema maintenance; this is not activation success.
Before responding, it reserves idle admission, exempting only the initiating HTTP response; all other finite HTTP work, workers and agents must settle. The native owner captures the exact request. After response handling it proves graceful shutdown and releases shared
storage custody, then acquires exclusive maintenance and revalidates exact instance/history, plugin source/artifact/declarations and preserved HTTP actor/Origin authority. It invokes shared adapter preparation and activation rules once, never substituting CLI authority.
Only supported installed or fixed-origin development supervisors with proven custody transition may own this handoff; unsupported or unsupervised hosts refuse actionably before effects.
Only durable activation outcome and verified new-runtime correspondence prove success. Lost or cancelled responses and ambiguous settlement never authorize automatic replay.

For an admitted preparation the native owner has no elapsed-time deadline. It serves measured steps or the current phase on the reserved loopback listener, including while ordinary Core is offline. The initiating Shell binds a random operation-only credential to its protected browser hold before dispatch. The
native owner keeps only the verifier and exact intent in owner-private recovery storage. Only the exact Shell origin with that credential can inspect progress, request a stop, or explicitly resume this operation. No command credential, SQL, selector, plugin content or general runtime control crosses that channel.
If the browser has lost its operation credential, a local desktop Open action may issue a short-lived, one-use recovery handoff for the retained operation and original Shell origin. The first-party recovery page scrubs the launch fragment before any request and exchanges it for update-only access. It
requires an explicit decision to act. The host retains only verifiers and protects issuance with the native same-user launch boundary. Neither opening a page nor restarting a host resumes database work. An interrupted preparation keeps its committed steps and offers guided recovery.
An explicit resume requires renewed exclusive custody and reconciliation of the original actor, decision, source, storage and journal. Activation that already settled goes directly to verification. A conflicting identity remains closed. Ordinary rollover and individual transport attempts retain their existing bounds.

### One-Shot Post-Response Rollover

For ordinary reconciliation, the HTTP surface marks the request only after durable lifecycle success.
The outer response finalizer invokes the host requester after response handling returns or raises,
after the final body-send attempt when one occurs. Delivery failure cannot hold a proven transition
indefinitely; responses do not await replacement and browser acknowledgment is not durable truth.
Once synchronous dispatch begins, cancellation waits for settlement. Eligible durable success arms
rollover before cancellation returns; rejected or failed commands do not arm it or replay dispatch.
The process-local, host-owned requester is one-shot for that Core generation. Concurrent responses
coalesce atomically. Only the winner sets one internal graceful-exit latch; duplicates cannot restart
or escalate shutdown. The supervised Uvicorn adapter consumes the latch on its event loop and
sets both `request_drain_signal` and `should_exit`, using the existing shutdown path. HTTP admission
drains; application lifespan fences new sequential/computer work, closes presenter/binding custody,
settles live execution under existing deadlines, and stops workers/runtime. No second shutdown
coordinator or plugin process-control hook follows.
Known outcomes retain durable terminal facts. Unproved dispatch, provider custody, external effect,
worker settlement, terminal commit or readback preserves `outcome_unknown` or its exact nonterminal
state. Rollover never retries an Agent Run, Move, provider call, computer operation, migration,
lifecycle command or other possibly performed effect.

### Exact Exit Classification And Whole-Pair Replacement

After the latched graceful Core server returns normally, the supervised child
emits one reserved private exit status only if its one-shot requester was
armed. The supervisor recognizes a planned generation rollover only from the
conjunction of:

```text
exited child role = Core
and
exit status = exact reserved rollover status
```

Exit zero, another status, an external signal without the armed requester,
Shell exit, parent loss, and malformed or absent status remain ordinary
shutdown or crash semantics. The reserved status is a supervised-runtime process contract. It is not a public HTTP value, plugin API, durable event,
setting, or caller-selectable input. No new child-to-supervisor control message
is required for ordinary rollover.
The installed supervisor reuses ADR-162's retained Core and Shell listeners and
replaces the complete child pair. The development coordinator retains the Core
listener and replaces Core only. Neither mounts the new executable release beside the
old one, transfers callable objects between generations, mutates the old
registry, or runs two authoritative Core generations concurrently. Ordinary
startup reconstructs the replacement mounted snapshot from current durable
lifecycle and exact activated artifact truth.
The first replacement attempt caused by an exact planned rollover does not
consume the ordinary crash-restart budget. Several legitimate lifecycle
changes must not exhaust crash recovery merely because they occur close
together. If the replacement Core or Shell cannot become ready, every later
attempt uses the existing bounded restart accounting and the installed runtime
eventually fails closed. A failed replacement does not silently revive or
reactivate the old plugin release.

### Stable Shell Reconnection And Verification

Before a supervised Shell submits a lifecycle mutation that can require runtime
replacement, it atomically arms one Origin-scoped, IndexedDB-backed,
single-flight reconciliation hold bound to the active browser binding,
installation, Shell Origin, supervisor lifetime, Core generation, random hold
owner, exact operation, and submitted source/lifecycle identity. The arm commits
before dispatch. A sibling page cannot overwrite, adopt, or clear its owner's
hold and dispatches no competing mutation. This does not predict success or
authorize a rollover. A coherent no-change response or a definite command
rejection releases the exact owner hold. Ambiguous storage settlement remains
locked. Page disposal never clears the hold. Stable public lifecycle facades
reject direct calls; the controller publishes `RECONNECTING`, rechecks the
captured generation, and dispatches exactly the named operation through its raw
session. No general protected-command facade remains open. Invalidation before
the exact call is a definite pre-command result, and ordinary same-generation
renewal may then restore the facade. A managed-reconnect response keeps the
hold armed. An installed response claiming manual development restart is a
deployment mismatch, not permission to resume the old generation. Network
failure, cancellation, malformed response, deployment mismatch, or server
failure after possible commit is success-unknown: the Shell keeps the hold,
never repeats the mutation, and attempts only fresh-authority renewal and
read-only durable reconciliation.

While held, the initiating page's reconciliation controller moves trusted authority to
`RECONNECTING`, composition to `LOCKED`, and locks every protected stable facade against
new commands. Sibling lifecycle arms are atomically excluded. After invalidation,
custody-aware renewal keeps a sibling in `RECONNECTING` with commands locked for one finite
recovery-attempt budget. Exhaustion preserves `RECONNECTING` and the command lock and publishes a persistent explicit
`Reload page` action without unlocking. A sibling non-lifecycle request admitted before Core
begins shutdown stays bound to the immutable old mounted generation and settles under its
existing contract. This is not an Origin-global admission cutoff. Open views and disposable layout remain preserved.

ADR-162's existing `shell.browser_authority_generation.v2.generation_id` is the
issuing Core's non-secret host-generation UUID. It is stable across renewals
served by one Core generation and changes on whole-Core replacement. An early
renewal from the command-accepting Core is therefore insufficient and is
retired. The Shell accepts only an authority generation different from the
held pre-command generation.
The same v2 authority result also carries a non-secret `supervisor_lifetime_id`, minted
by the supervisor for one runtime lifetime and retained across plugin rollovers.
An operator restart or new outer supervisor launch mints a different value. For a validated current authority
result, `supervisor_lifetime_id`, not Core `generation_id`, is the exact discriminator between
a same-supervisor child-pair rollover and a full Branespace restart. A same-lifetime re-pair
or sibling tab cannot retire the durable hold. Page reload is not acknowledgment and cannot
discharge the held operation. A different supervisor lifetime may atomically replace only
the exact persisted hold with a durable pending recovery notice as an explicit full
Branespace restart barrier. The transition requires current active binding custody, the same
exact Origin, and the exact hold, held-lifetime, and held-generation identities; it preserves
a prior binding and installation as immutable evidence after explicit re-pairing. Authority
may restore, but the neutral unverified notice survives reload and navigation until explicit
exact UI dismissal. This recovery never claims that the earlier lifecycle command or requested runtime state was verified.

Fresh runtime inspection also exposes its host-generation UUID. The Shell unlocks
only when that UUID equals the accepted authority-generation UUID and complete inspection
proves the command's exact lifecycle and owner-confirmed canonical-to-mounted correspondence.
Null or omitted correspondence remains unknown and locked for activated readiness.
An activated plugin with no Python entrypoint is ready when its manifest identity and exact activation
runtime-artifact revision, whether null or non-null, match inspection and the result is
`skipped_no_runtime_entrypoint`. A non-null revision may identify non-Python assets such as a view bundle.
Any absence proof requires non-truncated identity evidence.

Enable reconciliation follows the fresh lifecycle/runtime projection, never the
pre-command activation flag. A freshly activated plugin requires one exact
activated identity and coherent loaded-or-no-entrypoint readiness. A fresh
non-activated discovered-source projection requires omission-complete `skipped_not_activated`;
absent-source enable/disable follows the companion's exact null-or-skipped rule.

Under the 2026-11-22 ADR-008 uninstall amendment, complete inventories must prove the installation
and mounted identity are gone and the submitted source still matches. An inactive release requires
no rollover when its mounted absence is confirmed.
Known responses bind verification to the exact returned manifest and runtime
artifact identities as well as the submitted source identity. When the
response was lost, verification instead binds the submitted operation and
source identity to current durable lifecycle and mounted-runtime readback; it
does not invent a success response. Stale or temporarily incomplete readback
remains locked and receives only bounded read-only retries with increasing
delay. Every renewal and inventory attempt has its own deadline. A
transport-unknown renewal retains its exact request identity for ADR-162's
bounded response-loss readback; an explicit protocol result releases that
identity before any later attempt. Once a different runtime generation exists,
a later explicit UI retry may repeat that verification under the same bounds,
never the lifecycle mutation. If bounded renewal continues to return only the
original generation after an ambiguous response, verification cannot establish
runtime replacement. The Shell does not offer an endlessly ineffective
verification retry. It remains locked and requires a full Branespace process
restart before protected work can continue; a page reload alone cannot discharge
an unknown commit against the same mounted runtime.

Amended 2026-09-25: supervised development uses the same durable hold, fresh
authority renewal and exact new-generation verification as installed operation.
First-party Shell composition distinguishes development from installed runtime independently of credential version.
Only unsupervised development may release its exact hold for a definite manual-development result; this never claims runtime readiness.
Ambiguous results or failed hold cleanup remain locked in both modes. Installed manual replies remain deployment mismatches.

### Boundary

This is one supervised whole-generation replacement mechanism. It adds
no generic runtime load, unload, reload, restart, signal, process, source-root,
or plugin command. It gives plugins no supervisor handle and does not extend
ADR-133's bounded monotonic onboarding expansion. It creates no automatic
package acquisition, update policy, activation, permission grant, model
selection, Profile mutation, daemon management, or release rollback.

## Alternatives Considered

- **Manual restart only.** Leaks process topology into ordinary use and leaves
  valid configuration unavailable; it remains necessary if Core cannot respond.
- **Hot-load plugins.** Old callbacks, workers, and operations retain the mounted
  snapshot; module replacement cannot provide atomic unload or settlement.
- **Generic supervisor control.** A reusable process-control protocol is
  unnecessary: fixed host requesters and private exit statuses suffice.
- **Overlapping Core generations.** Both could own the home before effect settlement.
- **Automatic activation rollback.** Durable migrations and effects may already
  have happened; failed startup does not prove rollback safe.

## Consequences

Managed lifecycle changes and operator recovery preserve immutable generations,
binding, and Origin. Private requesters, exit meanings, crash accounting, and
durable holds are the cost. Startup may fail; no hot reload, rollback, continuous
availability, plugin containment, or uncertain-effect recovery is guaranteed.
