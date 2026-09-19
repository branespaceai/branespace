# Operational failures and recovery

Date: 2026-09-17, revised after the owner's simplicity and global-envelope review.
Status: **Design accepted by the owner on 2026-09-17.**
Architecture authority is [ADR-167](../adr/decisions/substrate/ADR-167-kernel-owned-operational-failures-and-capability-mediated-recovery.md);
this supporting proposal and its implementation sequence remain non-authoritative.
Mode: R&D; acceptance authorizes implementation, not release qualification.

## Recommendation

Add a **kernel-owned global operational envelope**: one failure contract, one
service maintaining the active list, and Normal/Alternate derived from that list.
Both explicit plugin failure reports and unexpected failures caught by the host
feed the same service. This is a kernel responsibility, not a relevance feature
or an aggregation policy owned by the Shell.

The user-facing model can be as simple as an array of active failures. Its durable
backing uses existing events, branes and relations. A process-local array alone
would lose history on restart and could not fence two concurrent recovery clicks.
No state-machine framework, new job platform, health scanner or automatic retry
loop is needed.

The operating order is: **preserve unaffected work; constrain the failed operation;
communicate its limitation and options**. Recovery is a later explicit action,
resolved through current capabilities and policy. A required dependency remains
unavailable; continuing never means pretending its operation succeeded.

Host-local relevance maintenance and uncertain OAuth/MCP operations demonstrate
the same shared need, with different resolution evidence. The generic plugin
invocation fallback also feeds the envelope; plugins need not implement recovery
metadata before their unexpected failures become visible.

**Normal means no unresolved observed operational failures.** It certifies
neither proactive testing nor readiness of every installed plugin. An unknown
external outcome remains unresolved even when later independent work succeeds.

## Inspected baseline and reusable mechanisms

Core is clean at `1e387a5c`; Agentic Engine, OpenAI, Memory and local vector
relevance are clean at `792dd23`, `2163f8d`, `0b23e0d` and `2e1ee20` respectively.
The port inspection reported no listeners on 8774/5173. No server was started
or stopped and the testing home was not modified.

| Existing mechanism | Reuse and actual gap |
| --- | --- |
| [Closed provider signals](../../branespace/kernel/domain/capabilities/provider_failures.py) and [validated session diagnostics](../../branespace/app/services/agent_sessions/provider_failures.py) | Preserve the exact ADR-139 code and provenance. They provide diagnosis, not health or recovery authority. |
| [Generic invocation gateway](../../branespace/app/services/capabilities/invocations/queries.py) and [return validation](../../branespace/app/services/capabilities/invocations/results.py) | Already normalize ordinary provider exceptions and invalid returns. Feed these safe results into the kernel envelope; add no competing exception taxonomy. |
| [Runtime loading](../../branespace/app/services/plugin_runtime/runtime_loading.py) and [lifecycle hooks](../../branespace/app/services/plugin_runtime/lifecycle.py) | Already reject a failed plugin contribution or normalize a failed hook. Report that limitation through the same envelope while preserving independent plugin startup. |
| [Host maintenance](../../branespace/app/services/relevance/host_projection_maintenance.py) and [coordination store](../../branespace/data_layer/sqlite/relevance_projections/store.py) | Reuse Jobs, target generations, acquisition/checkpoint fences, receipts, promotion and frozen unknown outcomes. Some failures are returned as attempt results; there is no shared event-backed active-failure lifecycle. |
| [Indexing attention tests](../../tests/integration/relevance/test_indexing_attention_http.py) | Existing coverage distinguishes frozen indexing (423), pending work and missing coverage, rejects an older index behind a frozen successor, and checks query inspection performs no recovery writes. It does not test the requested global lifecycle or recovery dialog. |
| [Remote tool executor](../../branespace/app/services/connections/remote_tool_execution.py) | Reuse reservation, dispatch and settlement facts. Its cleanup can close proved credential custody without settling the tool effect. |
| [OAuth reconciliation](../../branespace/app/services/authorizations/reconciliation.py) | Reuse local publication of an already validated candidate and existing no-replay rules. Historical tool-custody recovery requires witnessed stopped-owner proof; it is not an ordinary live Shell action. |
| [Branes and relations](../../branespace/kernel/domain/substrate/branes.py) | Existing relation targets include events, Jobs, Runs, Moves, plugins and capabilities. No separate incident object store is needed. |
| [Shell host](../../shell/web/src/host/SurfaceHost.tsx) and [spatial module](../../shell/web/src/modules/spatial/module.ts) | Add a small host component next to the existing top-right controls. Spatial currently renders local failure notices and a query-refresh button; that button is not indexing recovery. |

ADR-161's worker facet is explicitly not a generic capability and is restricted
to its worker caller. A recovery button cannot directly call that facet. A narrow
registered host recovery entry must delegate to the existing maintenance owner
under an explicitly accepted caller amendment, preserving every inner fence.

## Minimum shared contract and ownership

Provisional names below describe semantics, not allocated public identities.

- A `operational_failure` brane represents one episode of one observed problem.
  Core appends closed observation, recovery-request, recovery-result and
  resolution events, with typed relations to the original evidence.
- The kernel service owns reporting, deduplication, active-list membership,
  conditional resolution and aggregate mode, using persistence ports. Its small
  conceptual API is `observe_failure`, `list_active_failures`,
  `request_recovery`, and `resolve_failure`. Revision checks protect changes.
  The service never imports plugin code or calls a provider-specific repair.
- Application composition translates the explicit source boundaries and invokes
  registered recovery capabilities. Plugins retain their specific recovery
  implementation. Core-owned operations retain their existing Core service owner.
- Data-layer transactions write events, branes, relations and rebuildable
  projections. HTTP supplies narrow commands and no-store projections. Shell
  renders them and grants no authority.

One active item needs only: identity/key, affected plugin/operation/scope,
safe diagnostic code, evidence references, first/last-observed times, revision,
optional recovery-action references, and the latest recovery reference/status.
The host supplies identity and provenance; plugins cannot impersonate another
plugin or resolve another operation. The UI receives a bounded array/page of
these items. History comes from events, not an ever-growing nested array.

### Explicit reports and unexpected failures

A responsible plugin returns the existing closed failure signal or its exact
operation contract's failure outcome. Optional declarative recovery metadata
names an admitted action contract; it is a suggestion, never a guarantee or
permission. Keep ADR-139 v1 unchanged: associate action declarations separately
rather than adding fields or changing the meaning of that exact value.

The host's plugin-call boundary is the fallback. An ordinary uncaught provider
exception becomes a fixed safe failure such as “This plugin could not complete
the operation.” Invalid output is also a failure. Both reach the same kernel
service without exposing exception text or inventing a repair action. Host
provenance, dispatch evidence and operation policy determine affected scope and
effect uncertainty even when the plugin fails to cooperate.

Reuse the existing invocation, runtime-loading/lifecycle and worker boundaries;
each must preserve the operation's known or unknown outcome before reporting.
Avoid duplicate rows where an inner failure propagates to an outer boundary by
linking the same original invocation evidence. Optional work cannot abort an
unrelated operation, and failure-reporting failure cannot mask its original result.
If the durable reporter itself is unavailable, show Status unavailable, not Normal.

This is a global fallback policy applied where plugin identity and operation
context are still known. A top-level exception hook alone cannot undo a partial
operation, identify its effects or safely continue arbitrary damaged control flow.
Do not swallow Core integrity/transaction errors, reinterpret cancellation as
success, or change the event bus's fail-fast semantics incidentally.

The current trusted, in-process runtime can contain ordinary call exceptions and
reject invalid output. It cannot guarantee availability against process exit,
native crashes, unbounded synchronous execution or shared-memory corruption.
That stronger guarantee requires an execution-isolation change, not more catch
clauses. It is outside this small slice and must not be advertised as achieved.

There is no new execution ledger. Recovery request/result events record the
user's request and references to existing execution facts, not duplicate Job,
Run, Move, checkpoint, credential or remote-job states. For local inspection
with no existing execution record, the request/result event pair is sufficient;
do not create a Job solely for the status system.

### Identity and scope

An admitted operation adapter derives a key from the contract-defined problem
kind, exact logical scope and affected dependency identity. It cannot use error
text, time buckets, a provider-wide key or an arbitrary plugin grouping string.
At most one unresolved episode exists per key, enforced transactionally.

| Consumer | Continuing problem key | Proven resolution |
| --- | --- | --- |
| Host indexing availability | Exact source authority/corpus/source plugin, selected relevance provider and compatible maintenance scope | Valid current promotion plus complete coverage through the recovery target and no outstanding blocking operation; resolution rechecks current source coverage. Ordinary newly queued work is not itself failure. |
| Unknown indexing effect | Exact existing indexing operation, related to its availability episode | The existing owner's accepted terminal proof; a replacement generation alone cannot resolve it. |
| Unknown MCP request | Exact invocation identity, with original Job/Run/Move and connection relations | An accepted operation-specific settlement proof. Current generic MCP contracts do not provide a universal post-hoc settlement mechanism. |
| OAuth publication interruption | Exact authorization operation identity | Existing reconciliation proves publication or an admissible no-effect closure; connection availability is a separate condition. |

Release/runtime digests, target generation and exact operation references are
observation/action fences, not reasons to discard an older unresolved episode.
Materially different dependencies or privacy/tenant scopes get separate keys.
Changing diagnostic code on the same problem updates that item. Independent
unknown invocations always remain separate. Do not automatically create both an
availability episode and an uncertainty episode for a single failure. Keep one
row with its exact original evidence when they describe the same problem;
split only independently scoped problems. If availability later returns while
that operation remains unknown, update the wording and retain the active row.

Deduplicate the same source evidence id/revision. A new canonical failed attempt
adds history to the same episode; polling does not add observations. After proven
resolution, a genuinely new occurrence creates a new linked episode, preserving
the old resolved one. Scope references use admitted opaque identities; do not
copy private Memory item/scope ids or derive public ids from sensitive content.

## Lifecycle and concurrency

The only shared problem lifecycle is **unresolved → resolved**. Recovering and
unknown are views of the linked operation/attempt evidence, not a second execution
state machine. The diagram describes the UI; existing owners retain dispatch,
settlement and quiescence rules. A recovery failure updates the original row.

```mermaid
stateDiagram-v2
    [*] --> Unresolved: admitted failure observation
    Unresolved --> Recovering: explicit authorized request / atomic claim
    Recovering --> Unresolved: known failure or check still inconclusive
    Recovering --> Unknown: recovery effect cannot be confirmed
    Recovering --> Resolved: current resolution proof
    Unresolved --> Resolved: independently observed current resolution proof
    Unknown --> Recovering: explicit admitted reconciliation of same attempt
    Unknown --> Resolved: accepted proof resolves attempt and problem
    Unknown --> Unresolved: attempt settled / original problem remains
    Resolved --> [*]
```

All states except Resolved count toward Alternate. A new observation during a
pending/unknown attempt advances the problem's observation revision without
releasing that attempt's dispatch fence. An unknown original request remains
visibly unconfirmed even when a read-only check finishes normally.

Recovery admission atomically compares episode, observation revision, current
action binding and absence of competing attempts; it records one request id and
the existing owner's operation reference before dispatch. Duplicate clicks with
the same request id return the existing attempt; another id conflicts. Existing
Job/credential/operation fences also serialize competing entry points. A generic
per-failure lock never substitutes for the underlying resource fence.

No transaction spans external execution. The delegate uses its durable dispatch
marker. A crash between request and dispatch leaves a pending claim requiring
inspection; missing dispatch is safe only when the owner proves it cannot still
dispatch. A crash after dispatch preserves uncertainty. Neither refresh, restart,
lease expiry nor HTTP timeout resubmits an attempt. The existing owner supplies
quiescence and settlement evidence, including across processes.

A result is appended to its exact attempt even if obsolete. Resolution additionally
compares the captured observation revision, dependency binding and target to the
current episode. A newer failure prevents clearing; a fresh explicit observation
may subsequently validate whether the old result also cures the new condition.
Closing a dialog or dismissing a toast changes no problem state. No resolve,
ignore or mark-success button is included.

### Persistence and restart

New observations join their underlying canonical facts in the same Core
transaction where possible. At boundaries with private provider storage, record
only an admitted observation of the bounded owner result, not its private work.
Keep original operation facts canonical; failed observation publication cannot
convert an operation outcome or block unrelated conversation storage.

Close the crash gap using existing event replay and narrow startup reconciliation
for the admitted source boundaries, outside status GETs. Do not create a general
subscriber, importer or background processing platform. Existing indexing
coordination rows that lack a canonical failure event require a one-time explicit
adapter observation; do not pretend their entire private state replays from
Core events. Historical event-backed unknown operations can be imported by exact
provenance, idempotently. Import only recognized unresolved conditions, not every
historical failed attempt. An incomplete scan or publication gap withholds Normal.

The active-key index, count, list and attempt views rebuild from the new validated
events/relations with a replay watermark. A missing, corrupt or rebuilding
projection is unavailable until caught up; never healthy-empty. Rebuilding this
projection needs no plugin code, provider database, credential or network access.
It does not claim to reconstruct ADR-161's lost private receipts after rollback.

## Declarative recovery actions

Persist a bounded action descriptor containing a stable action id, registered
capability contract identity, exact provider/plugin binding where applicable,
opaque target/evidence references, expected revisions and a host-owned label key.
Suggested initial bounds: 4 actions per observation, 8 evidence references and
an 8 KiB metadata envelope; enumerate fields and reject unknown fields.

Separate navigation (`Open settings`, `View request history`) from capability
commands (`Retry indexing`, `Check request outcome`, `Finish connection setup`).
Plugins may supply only validated inert declarations for admitted contracts;
they cannot supply executable callbacks, arbitrary URLs, free-form instructions,
request bodies, credentials, reusable grants or proof of retry safety.

At invocation, resolve the current mounted capability and recheck exact release,
runtime, target, source revision, permission, effect contract and preconditions.
Use existing valid grants; prompt only when existing policy actually requires
new approval. Failure/action metadata never grants authority. Loaded releases
remain authoritative until explicit lifecycle replacement; do not rescan source
trees or reconstruct all providers on status reads or each prompt.

Replacement invalidates old executable bindings. An explicit contract-defined
rebind may create a new action after fresh validation; similarity of plugin name
or capability is insufficient. Removed/disabled plugins leave the row and history
readable with “Recovery unavailable: this plugin is disabled” or “The plugin
changed. Review its settings before recovery.” No stale code executes.

Retry requires the existing contract AND evidence permitting a fresh attempt.
An ADR-139 timeout, a retryable boolean, read-only tool name or successful later
request is insufficient. Unknown effects offer inspection/reconciliation only.
Receipt reconciliation retains the original operation id; a permitted fresh
attempt has its own new id. Recovering local availability never rewrites an old
uncertain outcome. New global infrastructure adds no background retry loop.

## Aggregate status, diagnostics and Shell

Read a transactionally consistent count and bounded page from the operational
projection. Start with pages of 50 items and separately paginated history. Do not
derive the count from the first page. Reads use projection watermarks and mounted
lifecycle facts; they do no discovery, provider readiness calls or recovery.
Use existing invalidation signals where available, plus explicit refresh/window
focus reads. A refresh is a local projection read, not a health test.

- Top right: check icon + **Normal**, or warning icon + **Alternate · 2**.
  Accessible names include state and count. Loading reads “Checking status”.
- Read failure: **Status unavailable**. Preserve any last-known list with its
  timestamp and a stale label; do not show a green Normal badge. This is a view
  condition, not a recursive durable failure in the unavailable subsystem.
- Dialog title: **Operational status**. Normal copy: “No unresolved observed
  failures. Installed plugins have not all been tested.” Alternate copy:
  “Some operations need attention. Unaffected features remain available.”
- Each row shows limitation, plugin/module, operation, safe scope label,
  first-observed/last-changed time, local diagnostic copy, specific next action
  and **View history**. Use accessible focus management and restore button focus.
- **Continue** closes the dialog and returns to unaffected work. It does not
  acknowledge success, clear the row, retry the operation or bypass a required
  dependency. Alternate remains visible.
- **Disable plugin…** opens the existing host-owned plugin lifecycle flow for
  the exact plugin, with its currentness/policy checks and dependency impact.
  Reuse the existing command; add no second disable mechanism. Clearly disclose
  when the current runtime requires a restart. Disablement does not prove an
  in-flight call stopped or its outcome became known, and it does not erase the
  failure history. Essential dependencies can therefore remain unavailable.
- Successful resolution removes only its row and shows one toast keyed to the
  resolution event: “Related-item indexing restored.” Opening/reloading history
  never replays old toasts. A settings visit or accepted recovery request is not
  success. Failed recovery updates the same row and shows its latest safe detail;
  polling causes no repeated toast.
- Move persistent recovery instructions out of the prompt composer. Retain a
  concise limitation at the affected results view: “Related items unavailable”.
  Never display missing coverage as “No matches”. Required model, Memory,
  permission and integrity failures still block their dependent operation.

Only closed codes and admitted metadata enter history or UI. ADR-139's signal
remains byte/meaning compatible and diagnostic-only. Local copy maps codes to
explanations; never persist provider prose, prompts, request/response content,
stack traces, paths, secrets, token material or private Memory identifiers.
History links are authenticated local inspections; unresolved foreign/malformed
evidence receives a conservative diagnosis and cannot authorize resolution.

## Worked examples

**Indexing:** a known pre-dispatch maintenance failure is observed for the message
source. The row says “Related items unavailable — Local vector relevance —
Message indexing. Indexing could not start. You can continue chatting.” The
authorized **Retry indexing** action asks the existing owner for one fenced
attempt on that exact source, not `run_once()` on whichever Job happens to be next.
Failure updates the same episode. A current complete promotion resolves it,
records history and produces the success toast. Chat submission and reading
remain independent throughout. If embedding dispatch instead became uncertain,
show **Check indexing outcome**; do not offer the retry path or unfreeze the Job.

**Uncertain MCP request:** dispatch was recorded and no valid settlement arrived.
The row says “Request outcome unconfirmed — OpenAI provider / MCP tool —
The request may have reached the service. It will not be repeated.”
**Check request outcome** inspects exact existing evidence. In the initial slice,
generic MCP absence of settlement remains “No confirmed outcome is available.
Review the request with the service.” **View request history** is always available.
Proved credential closure can separately restore future connection use, but this
row remains active, the original Run/Move stays unknown, and no new tool call occurs.
The stopped-owner recovery command is never automatically called from a live UI.

For a positive independent reconciliation case, an interrupted OAuth publication
with an already validated eligible candidate exposes **Finish connection setup**.
Existing reconciliation may finish only local publication under current original
preconditions, without repeating token exchange. The test must also cover a
dispatched operation lacking that proof: it remains unknown. This demonstrates
both successful reconciliation and honest inability to settle, not fabricated
universal remote recovery.

## Accepted architecture decision

Accepted as ADR-167: **Kernel-owned operational failures and capability-mediated
recovery**. The admission analysis below records the proposal's reasoning.

Admission-gate answers:

1. Concrete pressure: indexing failures and uncertain OAuth/MCP operations need
   the same restart-safe global UX now.
2. Durability: introduces shared brane identity, observation/resolution truth,
   cross-boundary action references and concurrency rules.
3. Alternatives: (a) federate existing status views only, cheaper but unable to
   provide common durable episode/attempt history; (b) the proposed small shared
   lifecycle; (c) defer the common lifecycle and retain separate local UIs.
4. Novelty: ADR-139 explicitly defers recovery authority and forbids deriving it
   from diagnostic codes; ADR-161 owns only relevance. Expanding either to own
   a cross-domain lifecycle is not an honest bounded amendment.
5. Stability: decision is independent of an endpoint, provider, fixture or Shell.
6. Ownership: Core owns observations and generic fences; operation owners retain
   execution/settlement under ADR-159/160/161 and diagnostic limits under ADR-139.

The new decision builds on substrate truth and ADR-139/156/159/160. Its exact
amendments must admit the shared contract under ADR-004 and the narrow explicit
host-maintenance recovery entry under ADR-161; the worker facet remains private
to its owner. It must not widen MCP settlement, OAuth custody proof, remote-job
ownership or diagnostic disclosure. No normative companion is proposed.
On acceptance, update the register/spine, reciprocal metadata and architectural
invariants/checks together. No retired identities means no legacy-map remapping.

## Bounded implementation and verification after acceptance

1. Add closed values/transitions, typed evidence relations, atomic writers and
   data-layer projection/migration. Verify event replay, active-key uniqueness,
   malformed evidence, bounds and projection-unavailable behavior.
2. Feed existing safe generic invocation, runtime-load and lifecycle failure
   results into the same envelope; feed special workers at their existing owner
   boundaries. Wire the two detailed operation families and narrow startup
   reconciliation. Add exact-target indexing recovery admission through a
   registered capability and existing owner.
   Admit only observed operational failures: normal indexing progress, deliberate
   unconfigured optional features and a dismissed notification are not failures.
3. Add no-store status/list/history commands and action invocation. Exercise
   known failure, promotion, unknown dispatch and eligible OAuth publication using
   disposable fixtures; assert underlying effect counts and canonical histories.
4. Add the small SolidJS status component/dialog and local copy. Use existing
   transport, dialog and toast facilities; reduce the spatial change to linking
   its limitation to the dialog. Do not enlarge its already oversized module.
5. Rehearse with isolated Core/Shell ports and disposable home. Through the real
   browser interface, fail optional indexing, send/read chat, open the dialog,
   refresh/restart, recover, inspect history and exercise unknown reconciliation.
   Never stop/restart the user's testing stack. Activation in that stack is a
   separate explicit lifecycle action, not implied by source edits.

Focused tests must cover: declared failure and undeclared exception reach the same
list; one failed plugin load/hook does not stop independent plugins; optional
failure does not stop chat; Continue performs no effect; Disable uses existing
lifecycle semantics without claiming cancellation; required capability stays
unavailable; duplicate source
facts coalesce; failed recovery retains history; only the right row resolves;
double-click and cross-process contenders dispatch once; crashes before/after
dispatch never replay; unknown recovery blocks a fresh attempt; replacement,
removal and revocation invalidate actions; newer observations defeat late success;
source capture gaps/replay lag prevent false Normal; secret canaries and malformed
  codes do not escape; status/history reads produce no recovery effects; and success
toasts occur once on actual resolution. Observe authority-local degradation
without creating Core Jobs or inspecting the provider's private ledger.

Inspect affected directory/file structure before growth. Existing exceptions are
path-specific, not permission to exceed limits in new operational modules. Use
focused unittest, Ruff, architecture checks and Shell tests for changed paths,
then one disposable integrated rehearsal; no performance requalification or
release bundles. Exact commands and outcomes belong to the implementation report.

Proposal-stage evidence: this section originally recorded source/authority inspection, not runtime verification.
An independent read-only challenge confirmed the existing normalization boundaries
and the absence of hard process isolation. Implementation evidence follows below; the proposal itself did not constitute runtime verification. Generic unknown
MCP operations may remain active indefinitely because no accepted proof can settle
them. Changing that requires an operation-specific settlement decision, not a
generic resolve button. Approval of this proposal must not imply such a change.


## Implementation and R&D evidence — 2026-09-18

Implemented the ADR-167 envelope in kernel domain/service code, with canonical
brane/event/relation facts and a SQLite projection. Transport-neutral application
composition observes normalized plugin invocation, typed model result, loading,
lifecycle, relevance maintenance and uncertain MCP outcomes. The HTTP surface
and SolidJS status control expose the bounded active list and per-failure history.
No new runtime dependency, scheduler, plugin API package or exception framework
was added.

Recovery uses the existing operation owners. It checks exact registered action,
plugin publication, target and existing authority, atomically admits the request,
and conditionally records its result. A repeated pending or uncertain request
only inspects its original owner's evidence. Promotion resolution also checks the
local source watermark and exact Job under the final writer transaction. Neither
a newer observation nor a source commit between inspection and resolution can be
silently cleared. Typed model observations occur after contract validation.

### Checks performed

Commands ran from the repository root unless a Shell directory is specified:

- `.venv/bin/python -m unittest tests.integration.substrate.status.test_operational_failures tests.integration.operational_failures.test_relevance`
  passed (25 tests against the final recovery implementation).
- `.venv/bin/python -m unittest tests.integration.operational_failures.test_tool_uncertainty`
  passed (8 tests). After the final recovery changes, the four pending/unknown
  proof/no-proof cases passed again. These tests used only a disposable local MCP
  server; sandbox loopback restrictions required an escalated test invocation.
- `.venv/bin/python -m unittest tests.integration.operational_failures.test_status tests.integration.operational.test_http_operational tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_generic_permission_broker_decision_stays_in_permission_service`
  passed (21 tests). The final HTTP/guard run, including malformed-cursor coverage,
  passed separately (34 tests).
- `.venv/bin/python -m unittest tests.integration.substrate.status.test_operational_fallback`
  passed (10 tests). Selected original model and generic invocation regressions
  also passed (6 model and 5 generic cases).
- `npm run test:interaction -- src/bridge/operational src/host/operational` in
  `shell/web` passed (31 tests), as did `npm run typecheck`. Two focused existing
  spatial tests passed for the neutral limitation notice.
- Operational ADR governance tests and HTTP hygiene/guard checks passed.
  Ruff check/format and `git diff --check` passed for changed Python sources.

A disposable browser rehearsal used the actual status components, bridge
validation, HTTP operational routes, SQLite, recovery service and plugin
publication/currentness. A controlled indexing exception produced Alternate.
Three status/history reads changed no events and dispatched no work. A durable
HTTP conversation completed while Alternate remained visible. Continue closed
the dialog without changing the failure. Retry indexing promoted the exact Job,
removed its active failure, displayed one success toast and returned Normal.
Restart with the same disposable database retained the resolution/history and
executed no indexing work. The test processes were stopped afterward.

The rehearsal substituted deterministic indexing receipts, source planning,
maintenance grants and model output. A projection-only relevance facet supplied
fixture metadata; command admission retained the actual mounted runtime. It did
not exercise full Shell onboarding, plugin-disable navigation, a real relevance
provider/grant or a remote model. The user's testing home and servers were never
modified or restarted. No release qualification, repins or release artifacts ran.

### Remaining limits

- In-process plugin exceptions are contained at existing host boundaries; hangs,
  process exits, native crashes and shared-memory corruption are not isolated.
- Unknown external effects remain unresolved when no accepted operation-specific
  proof exists. Reconnection, disabling a plugin, refresh and restart do not
  resolve or repeat them.
- A failed durable observation writes content-free negative completeness metadata.
  It withholds Normal across restarts. Rebuilding recorded events cannot prove
  recovery of an unrecorded observation, so this slice deliberately provides no
  automatic marker-clearing action. Clearing requires quiesced evidence
  reconciliation. If both the ledger and marker are unwritable, durability cannot
  be promised. A projection-audit failure instead requires rebuild and restart.
- The broad architecture run is not green: baseline SQL-boundary findings occur
  in unchanged OAuth-registration/Agent-tool files; baseline service-layout
  assertions omit existing Memory, Agent-tool, authorization and runtime modules.
  ADR-148's baseline file exceeds its existing test's line cap. The wider Shell
  suite also retains a baseline Profiles assertion mismatch. These unrelated
  changes were not made part of this feature.
- The owner-approved structural budgets are recorded below. The global
  structural guard also reports numerous unrelated baseline violations. Fresh
  operational modules are below 1,000 lines and new packages below 15 entries.

### Bounded structural review

The owner approved the following bounded exceptions on 2026-09-18, and
`architecture-exceptions.toml` records them. The allowance covers only the new
sibling packages and small integration hooks;
this does not authorize unrelated baseline cleanup or relaxed global limits.
The existing exception ledger uses exact counts, including when a file shrinks.

| Source | Baseline lines | Current lines | Existing recorded count |
| --- | ---: | ---: | ---: |
| `branespace/app/server/application/main.py` | 1012 | 1023 | none |
| `branespace/app/services/models/inference/bound_invocations.py` | 1005 | 1011 | 1040 |
| `branespace/app/services/models/inference/commands.py` | 1058 | 1052 | 1058 |
| `shell/web/src/host/SystemPluginsPanel.tsx` | 1178 | 1189 | 1178 |
| `shell/web/src/modules/spatial/module.interaction.test.ts` | 3824 | 3826 | 3757 |
| `shell/web/src/modules/spatial/module.ts` | 4304 | 4308 | 4304 |
| `shell/web/src/modules/spatial/spatial.css` | 1502 | 1509 | 1468 |

These are existing large files; the new behavior mostly lives in small dedicated
operational modules. The approved scope is only the final counts for touched
paths and affected sibling-package namespaces, owned by ADR-167 with the existing
2026-10-31 review horizon. It does not claim the whole repository passes the
structural guard.

| Namespace | Baseline entries | Current entries |
| --- | ---: | ---: |
| `branespace/app/server/features` | 25 | 26 |
| `branespace/app/services` | 32 | 33 |
| `branespace/data_layer/sqlite` | 33 | 34 |
| `branespace/surfaces/http/features` | 26 | 27 |
| `tests/architecture/repository` | 19 | 20 |
| `tests/integration` | 16 | 18 |

The obsolete line exception for capability invocation queries was removed: that
affected module is already below the hard limit. The existing mixed shapes in
server features and SQLite remain existing debt;
this feature introduces no new mixed package.
