# ADR-164: Supervisor-Owned Controlled Runtime Generation Rollover

Date: 2026-09-05

## Status

Accepted

Accepted on 2026-09-05 to remove manual restarts after plugin replacement.
Owner-approved amendment, 2026-09-06: durable Shell holds across reloads/tabs,
supervisor-lifetime restart proof, and nullable artifact identity for non-Python plugins.

Owner-directed amendment, 2026-09-25: explicit fixed-origin development launches
reuse controlled Core replacement; exact activated-but-unmounted repair may request it.

Clarified by ADR-040's 2026-09-24 amendment: lifecycle commands refuse before
effects during agent activity; the refusal releases the Shell hold without rollover.

Amends: ADR-016, ADR-040, ADR-162

Builds on ADR-008, ADR-123, ADR-126, ADR-147, and ADR-162.

## Context

ADR-008 deliberately separates durable plugin lifecycle state from
process-local runtime availability. ADR-016 gives one running Core generation
one immutable mounted provider and handler snapshot, so replacing executable
plugin bytes cannot mutate that generation. ADR-040 exposes the exact plugin
lifecycle commands to the trusted local Shell but excludes runtime restart
from that command family.

That separation is correct, but its current product consequence is not. After
an operator explicitly replaces, enables, disables, or activates executable
plugin state that requires process reconciliation, the Shell can report that
the command succeeded while the mounted generation still exposes the old
runtime. Asking the user to understand and manually restart Core makes a
durable, valid Profile appear arbitrarily unavailable.

ADR-162 now supplies the missing installed-runtime foundation: one per-home
supervisor, retained Shell and Core listeners, a stable Shell Origin, durable
browser-profile binding, bearer-free authority renewal, and composition locking
during transient process loss. ADR-123 and ADR-147 already define how host and
worker loss must fence in-flight Agentic work and preserve uncertain effects.
The architecture admission gate is met. The defect is present in the installed
product; a controlled rollover changes supervisor ownership, the lifecycle
response contract, process-exit meaning, crash accounting, and Shell authority
state; manual restart, hot reload, and whole-generation replacement have
materially different safety properties; and the decision applies independently
of one plugin, provider, or route implementation.

## Decision

### Durable Success May Request Reconciliation
The existing lifecycle command remains the sole owner of install, enable,
disable, activation, migration, artifact staging, event append, and strict
readback. A runtime rollover is eligible only after that command returns a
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

### One-Shot Post-Response Rollover

For an eligible managed response, the HTTP surface marks the request only after
durable lifecycle success. The outer response finalizer invokes the host
requester after response handling returns or raises, and therefore after the
final body-send attempt when one occurs. A response-construction failure or
client disconnect cannot leave a proven lifecycle transition indefinitely
dependent on delivery of its success response. No response is delayed until
replacement startup, and no browser acknowledgment is treated as durable truth.
Once synchronous lifecycle dispatch begins, route cancellation is recorded
while that command settles. An eligible durable success arms rollover before
the cancellation is restored to the request task; a rejected or failed command
does not arm rollover. Cancellation never causes the lifecycle command to be
replayed.
The requester is process-local, host-owned, and one-shot for that Core
generation. Concurrent eligible responses coalesce at one atomic arm. Only the
winner sets one internal graceful-exit latch. A later caller observes that
rollover is already armed and does not change the requested transition. This
prevents duplicate responses from escalating or restarting orderly shutdown.
The supervised Uvicorn adapter consumes that latch through its event-loop-owned
shutdown path, sets both `request_drain_signal` and `should_exit`, and enters
the existing Core shutdown path. HTTP admission drains, the application
lifespan fences new sequential and computer work, presenter and binding custody
closes, live sequential and computer execution settles under their existing
deadlines, workers stop, and the mounted runtime stops. This decision creates
no second shutdown coordinator and no plugin lifecycle hook for process
control.

Known outcomes retain their existing durable terminal facts. If dispatch,
provider custody, external effect, worker settlement, terminal commit, or
readback cannot be proved, the owning contract preserves `outcome_unknown` or
its exact nonterminal uncertainty state. Rollover never retries an Agent Run,
Move, provider call, computer operation, migration, lifecycle command, or other
possibly performed effect.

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
is required.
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
The same v2 authority result also carries a non-secret `supervisor_lifetime_id`, minted once
by the outer supervisor and held constant across every controlled rollover it owns.
A new outer supervisor launch mints a different value. For a validated current authority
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
An activated plugin with no Python runtime entrypoint is coherent
only when its exact activated manifest identity and exact activation
runtime-artifact revision, whether null or non-null, match inspection and the
runtime result is `skipped_no_runtime_entrypoint`. A non-null revision may bind
activated non-Python assets such as a view bundle; it neither claims a loaded
Python runtime nor turns the skip into a failed load. Any absence proof requires
non-truncated identity evidence.

Enable reconciliation follows the fresh lifecycle/runtime projection, never the
pre-command activation flag. A freshly activated plugin requires one exact
activated identity and coherent loaded-or-no-entrypoint readiness. A fresh
non-activated discovered-source projection requires omission-complete `skipped_not_activated`;
absent-source enable/disable follows the companion's exact null-or-skipped rule.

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

If authority renewal, replacement readiness, or exact runtime verification cannot complete, the Shell presents an actionable fail-closed state.
It must not report the plugin, Profile, or provider as ready merely because durable lifecycle state changed or one response appeared successful.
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

- **Keep the manual Core restart.** Rejected because it leaks process topology
  into ordinary product use and leaves proven durable configuration apparently
  unavailable until an undocumented operator action.
- **Hot-load or unload the changed plugin in place.** Rejected because old
  callbacks, workers, resources, and operations may retain the mounted snapshot;
  Python module replacement is not atomic unload or effect settlement.
- **Add a generic Core-to-supervisor restart command.** Rejected because the
  one-shot child requester, internal graceful-exit latch, and exact exit status
  use the existing supervised process boundary without exposing a reusable
  control protocol.
- **Run old and new Core generations concurrently.** Rejected because both
  could claim one home, listener, worker set, and process-local authority while
  external-effect settlement remains unresolved.
- **Automatically roll back activation when replacement startup fails.**
  Rejected because activation is already durable truth, migration or effects
  may have occurred, and failure does not prove that restoring the prior
  executable release is safe.

## Consequences

Users of installed or supervised development Branespace can replace or activate
plugins through managed Shell reconnection without manually restarting Core.
The old mounted generation remains immutable, browser binding and Origin survive,
and exact replacement readiness is verified before the UI claims success.

The cost is a private one-shot requester, one reserved child-exit meaning,
planned-versus-crash restart accounting, and a Shell reconciliation state that
can outlive the original HTTP response. Replacement startup can still fail and
powerful same-user plugin effects remain uncontained; this decision improves
lifecycle coherence without claiming hot reload, rollback, uninterrupted
availability, or recovery of uncertain effects.
