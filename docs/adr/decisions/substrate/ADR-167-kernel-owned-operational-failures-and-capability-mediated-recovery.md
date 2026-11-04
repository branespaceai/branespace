# ADR-167: Kernel-Owned Operational Failures And Capability-Mediated Recovery

Date: 2026-09-17

## Status

Accepted

Clarified 2026-11-04 with ADR-175: an exact invocation's already captured Core
history identifies its reporting destination; constructing a reporter grants no
effect authority and needs no fresh read when no prior episode can be resolved.
Each later failure write admits that exact history. Recovery still captures the
prior episode before execution and compares its revision when resolving it.

Accepted on 2026-09-17 after the owner approved the revised global kernel
envelope and explicitly authorized implementation.

In-place amended on 2026-09-22, with ADR-161, after the owner authorized explicit
retirement and rebuilding of an unfinished index while preserving failed-attempt
history and disclosing possible repeated embedding calls.

In-place amended with owner approval on 2026-09-25 for contract-owned recovery,
and on 2026-09-28 to separate restored host-local read-only query availability
from historical uncertainty. ADR-156 records the query boundary; uncertain
operation receipts retain their original meaning and grant no replay authority.

Clarified on 2026-09-27: incomplete reporting may recover from exact operation
custody and atomic owner reconciliation; anonymous evidence of lost reporting
cannot be cleared by an unrelated successful receipt.

Clarified with ADR-161's owner-approved 2026-09-27 amendment: exact current
non-dispatch closure may preserve proved earlier completed effects. Missing proof
or any unresolved effect still forbids automatic successors and replay.

Clarified on 2026-09-27 with owner approval: provider-independent Normal/Alternate
status and contract-owned recovery are mandatory boundaries for the kernel,
operational-status backend, and every presentation surface.

Amends: ADR-004, ADR-156, ADR-161

Builds on ADR-001, ADR-002, ADR-010, ADR-016, ADR-023, ADR-034, ADR-040,
ADR-118, ADR-139, ADR-156, ADR-159, and ADR-160.

## Context

Failed relevance maintenance and uncertain OAuth/MCP operations need the same
durable, inspectable account of what limits the node. A plugin can report a
known failure, throw an ordinary exception, or return invalid data. Separate
feature notices cannot provide one reliable active list across restarts, while
a universal repair engine would duplicate execution and settlement ownership.

The admission gate is met. These independent consumers require shared identity,
canonical observation/resolution facts, recovery references, and concurrency
rules. Federating existing views, adding this small shared lifecycle, and
deferring it have materially different persistence and authority semantics.
ADR-139 owns diagnostic meaning and ADR-161 owns relevance maintenance; neither
can honestly be expanded into this cross-domain lifecycle as a clarification.
The choice is independent of a provider, endpoint, surface, or rollout. The
kernel owns the common lifecycle; existing operation owners retain execution.

## Decision

The kernel owns one operational-failure service over existing branes, events,
and typed relations. Its public model is a bounded list of active failures.
The shared problem lifecycle is only **unresolved -> resolved**. Recovery
progress and uncertainty refer to existing operation evidence; they are not a
second execution state machine, scheduler, retry loop, or operation ledger.

Preserve unaffected work first, constrain the affected operation, then explain
its limitation and available choices. A required dependency remains unavailable;
continuation never substitutes success or bypasses integrity or policy checks.

### Facts, Identity, And Observation

One failure brane represents one continuing problem in an exact admitted scope.
The host derives identity and provenance from the operation contract, affected
dependency, and original evidence. Error prose, time buckets, arbitrary plugin
grouping strings, and provider-wide keys cannot define identity. Independent
uncertain invocations remain independent. Duplicate observations of the same
source fact are idempotent; a new observation updates the unresolved episode.
After proved resolution, a new occurrence creates a new episode.

Closed events record observations, explicit recovery requests and their bounded
results, and resolution, with relations to original invocation, event, Job,
Run, Move, plugin, or capability evidence. They contain only admitted opaque
identities and safe diagnostic codes, never private content, provider prose,
exception details, paths, credentials, or private Memory identifiers. The
active-key index, revisions, list, and count are rebuildable projections.
An incomplete, unavailable, or corrupt projection must not appear healthy-empty.

Existing exact operation outcomes and ADR-139's unchanged
`capability.provider_failure.v1` supply declared failure observations. At the
host's existing invocation, runtime-loading, lifecycle, and worker boundaries,
ordinary exceptions and invalid output also feed this service using safe
host-authored diagnosis. The host supplies provenance and preserves known or
unknown outcome even when a plugin does not cooperate. A propagated failure
must not create duplicate episodes for the same original evidence.

Reporting failure cannot mask the original result or block unrelated work.
Missing observation publication or incomplete reconciliation withholds Normal.
Narrow startup reconciliation may observe admitted existing failure facts
idempotently; status reads never execute it or invoke a provider. This introduces
no generic event subscriber, private-ledger importer, or health scanner.

An owner retaining an observed result may retry only its local atomic receipt
and observation write. Pending settlement withholds complete reporting; ordinary
running work does not. The original durable operation retains its reporting
identity before dispatch. After custody is lost, startup reconciliation must
atomically preserve the operation's conservative outcome and publish any required
observation before reporting can be complete. It cannot recover a lost result by
repeating execution. A status snapshot spanning a reporting transition cannot
claim completeness from an earlier view. Anonymous evidence of missing reports
remains incomplete unless its original missing facts can be proved recovered.

### Recovery References And Authority

A failure may contain bounded inert recovery-action references to an admitted
registered capability, exact current binding, target, and evidence/revision
fences. The declaration is a suggestion, not a callback, arbitrary request body,
URL, grant, retry guarantee, or proof of success. Plugins cannot impersonate
another plugin, supply free-form instructions, or resolve another owner's
operation. This decision adds no plugin API leaf and does not change ADR-139's
closed signal or any existing exact public package.

An explicit command validates the current action and expected observation
revision, claims one recovery request atomically, and dispatches through existing
capability contracts and policy. Repeated use of the same request identity
returns that request; competing requests cannot dispatch twice. Existing
resource, operation, permission, runtime, and dependency fences remain required.
The kernel owns generic admission and conditional resolution through ports;
application composition binds the existing execution owner. Concrete repair
behavior stays with its plugin or existing Core operation owner.

Request/result events refer to existing execution evidence rather than copying
its state. Local inspection needs no new Job solely for status. No transaction
spans external execution. A pending request or uncertain dispatch is retained
across timeout, restart, or lease expiry; none authorizes automatic replay.
Disablement, replacement, revocation, or binding drift invalidates executable
action references while retaining readable history.

Only accepted operation-specific proof can resolve an exact failure. Resolution
compares the captured observation revision and current dependency/target fences;
a late result cannot clear a newer observation. A failed recovery updates the
same episode. Later independent success, restored availability, credential
closure, or a replacement index cannot settle an older unknown external effect.
Unknown effects permit only admitted inspection or reconciliation, never blind
retry. Generic MCP may have no available settlement proof and remain unresolved.
ADR-159/160's Run, Move, custody, token, and no-replay rules remain unchanged.

ADR-161's exact non-dispatch proof may close an unstarted current operation only
when all earlier dispatches have exact completed receipts, no unresolved operation
or effect remains, and an atomic terminal tombstone excludes late entry. This
preserves completed history and the checkpoint; it neither settles an unrelated
failure nor authorizes a successor without current grants. Missing evidence is
not non-dispatch proof. This owner-specific rule adds no generic retry authority.
A fresh authorized generation may recompute confirmed embedding work; it cannot
replay the exact closed operation or an uncertain effect.

For host-local relevance only, the explicit abandonment proof defined by ADR-161
may resolve the exact indexing-availability incident. It records the operator's
decision and confirmed retirement of the unfinished generation; it does not
settle or rewrite the historical model-effect outcome. Resolution retains that
history and is conditional on the captured failure revision. A replacement
index's success alone remains insufficient. Rebuilding uses a separately admitted
successor and current grants, never replay of the old operation.

An owner implementation may update the recovery options of the same active
failure through a canonical metadata event. This changes neither its original
evidence nor its observation revision or uncertain outcome. Repeated unchanged
options are idempotent, and stale options cannot supply execution authority.

### Contract-Owned Recovery Evidence

Normal and Alternate are consequences of the shared failure projection. The
kernel does not recognize particular plugin IDs, algorithms, model names, or
repair actions as proof. Existing contract owners validate completion, current
dependencies and exact affected scope, then submit evidence through the same
conditional resolution port. Plugins supply facts through their admitted
contracts; they receive no ambient operational-status writer. This rule applies
equally to unrelated owners and requires no generic dependency scanner.

This is a strict dependency boundary. The operational kernel, status backend and
dialog must not branch on concrete plugin IDs, native protocols or provider
implementation details to observe, verify or clear failures. Identifiers may be
opaque provenance and scope keys or presentation labels; they do not select
provider-specific lifecycle behavior. Adding a provider for an existing contract
must not require changes to shared operational-status code.

Plugins report typed facts through their contracts. The existing contract owner
interprets those facts, validates the affected scope and supplies admitted failure
or recovery evidence. The shared kernel algorithm compares that evidence with the
failure identity and captured revision and applies the generic lifecycle. It does
not interpret arbitrary plugin events or infer provider health. Surfaces project
the resulting state and admitted action references; they do not decide recovery.

Normal owner workflows must publish available recovery proof for known failures
without requiring a separate status-dialog action. An omitted recovery integration
must be fixed at the contract boundary, never replaced by plugin-specific clearing,
dismissal or retirement behavior in the shared status stack. Owner-defined recovery
actions still require the exact proof and authority admitted by their contracts;
an operator's wish to remove a warning is not proof.

A completed operation whose result was withheld is distinct from an operation
with an uncertain effect. Completion requires owner evidence for the invocation
and every admitted child effect; a returned envelope alone is insufficient.
Known result-availability failures may be resolved by a later independently
authorized, fully validated result for the same affected scope, captured before
that execution. A different conversation, authority, release or permission scope
cannot prove that recovery. Unknown operations retain independent evidence and cannot
be downgraded by a later success. The bounded query-availability exception below
changes active availability membership only. Missing historical proof is never inferred.

For continuing operations, the contract owner may prove availability from a
completed, durably admitted unit of work under that contract. This proves only
that unit's availability scope, not termination of the surrounding lifetime or
success of downstream operations. Queueing or liveness alone is insufficient.

Normal owner workflows may publish resolution without an additional repair
command. If publication was interrupted after durable completion, owner startup
reconciliation may verify the same proof and append the missed resolution.
Reconciliation performs no provider call or effect. Reindex promotion proves
index availability under ADR-161; it does not independently prove query recovery.
Neither replay nor reconciliation may clear a newer observed failure revision.

### Exact Amendments

**ADR-004:** its kernel-mediated durable-facts and capability rules now include
the shared operational-failure lifecycle above. The kernel owns observation,
identity, active membership, and conditional resolution; existing providers own
operation-specific repair. No direct plugin calls, ambient writer, private
service imports, generic invoker, or new public facade are admitted.

**ADR-161:** the rule that Shell traffic cannot start or acquire maintenance
gains one explicit exception: an authorized registered recovery command may ask
the existing host-local maintenance owner to recover the exact failure's source
and target under its existing grants, Job, generation, acquisition, checkpoint,
dispatch, receipt, and promotion fences. It cannot select whichever Job is next
or call the private worker facet directly. The worker remains its sole caller.
Status/query reads and ordinary Shell traffic never acquire work. Frozen unknown
generations remain frozen unless the existing owner obtains accepted terminal
proof. Authority-local work remains provider-owned; Core observes bounded failure
and readiness without creating a Job or inspecting its private ledger.

**ADR-156:** a host-local read-only query with a typed returned response, closed
execution context and proved child-call completion may settle as
`response_rejected` when release validation fails. It remains unavailable to the
caller, with a closed host-authored diagnostic for the failed validation stage.
Unproved child calls, opaque authority-local effects, lost responses and timeout
remain conservative unknown outcomes. The query owner may restore availability
from a later complete/current accepted query for the same exact route,
conversation and authority scope; it never reruns a query to obtain that proof.
For host-local read-only queries without connection custody, that proof may
resolve captured availability incidents even when their old attempts remain
uncertain. Exact durable owner records must bind each incident to that same
route, provider release, conversation, caller, purpose and permission scope.
Capture precedes the new execution; resolution compares each captured revision.
Old receipts and observation outcomes are unchanged; resolution evidence names
the new query. This grants neither replay nor authority to settle a child effect.
Authority-local or opaque routes and missing legacy scope evidence are excluded.
The invocation retains its exact focus digest, while the continuing availability
scope names the conversation. Current focus advancement can restore availability
without declaring an old withheld response valid. Local source, generation and
grant currentness are rechecked with settlement; missing legacy conversation
identity supplies no recovery proof.

### Status And User Choices

**Normal** means no unresolved observed operational failures, with a complete
current projection. It is not a certification of every installed plugin or an
assertion of proactive health testing. **Alternate** means at least one such
failure remains active. A failed or incomplete status read shows **Status
unavailable**, never Normal. Ordinary queued work or deliberately unconfigured
optional functionality is not by itself an operational failure.

Surfaces show safe host-authored explanations and specific admitted actions.
**Continue** returns to unaffected work and changes no failure state. **Disable
plugin** uses the existing lifecycle and communicates its restart requirements;
it neither settles unknown effects nor promises cancellation. Reads, opening or
closing a dialog, and dismissing a notification perform no recovery. Successful
resolution may produce one notification; it cannot be inferred from a click.

Ordinary call exceptions can be contained by current host boundaries. Trusted
in-process plugins can still hang, exit, crash native code, or corrupt shared
memory. This decision introduces no process sandbox or general availability
guarantee, and does not change event-bus fail-fast or Core integrity semantics.

## Alternatives

- Federate feature status views: fewer shared facts, but no common durable
  episode identity, recovery history, or revision fence across independent
  consumers.
- Keep a process-local array: simple until restart or competing commands lose
  unresolved truth and dispatch ownership.
- Add a universal recovery engine: duplicates existing execution state and
  risks treating diagnostic labels as authority to retry uncertain effects.
- Defer: preserves separate notices and leaves uncooperative plugin failures
  without the requested common inspectable envelope.

## Consequences

The user sees one small list while operation owners keep their specialized
proof, execution, and uncertainty rules. Events preserve history and projection
replay without a competing durable object store. Incomplete observation remains
visible rather than producing false assurance. Some failures can remain active
indefinitely when their owner cannot prove resolution; neither dismissal nor
plugin disablement fabricates that proof.
