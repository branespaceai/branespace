# Storage performance execution record

Date: 2026-10-30. Mode: R&D. The owner approved the
[correction plan](storage-performance-plan-2026-10-30.md). This record contains
measurement evidence and bounded implementation contracts, not architecture
authority or release qualification.

## Preserved starting state

The original worktree remains in place. Its starting HEAD, branch, status and
7,925 source-file content hashes are recorded in
`/private/tmp/branespace-performance-start-2026-10-30.json`. No production source
changed during baseline construction. The disposable relevance plugin capture
matches the current sibling repository's 17 runtime Python/JSON files, with
aggregate SHA-256
`e22891fd74c06fcd6e408fa6e350a3a31a61bf78e1b44f420d9b1065f87a74e4`.

## Reproduced initial indexing workflow

Both runs use real selected-storage composition: reconcile/create work, apply
one synthetic embedding, finalize, reserve promotion, promote, and observe idle.
Setup, action, verification and cleanup are separate windows. No live home,
installed plugin, real model or user OAuth connection participates.

| Action metric | SQLite | SQL Server |
| --- | ---: | ---: |
| SELECT/WITH observations | 606 | 1,749 |
| Actual native connections opened | 58 | 58 |
| Actual native connections closed | 58 | 58 |
| Peak live handles, including the setup-retained handle | 7 | 7 |
| COMMIT observations | 20 | 20 |
| Cursor execute calls | Not collected | 2,608 |
| Cursor executemany calls | Not collected | 3 |
| Instrumented action seconds | 2.590 | 35.334 |

These are reproduced defects and regression references, not acceptable final
budgets or production latency guarantees. SQLite observed approximately 741,500
VM instructions. SQL Server's statement hook covers adapter-dispatched SQL;
native command counts separately include direct commands. Neither collector
claims wire round trips, server-internal work, returned payload volume or process
memory from a statement count. Instrumentation overhead differs between engines.

SQLite observed 42 read phases, 19 write phases and 28 primary borrower contexts.
Separate diagnostic attribution found 61 independent confirmations. At the
embedding handler boundary, two primary borrower contexts remained retained,
although no observed read/write phase remained active. This demonstrates why
attempt-long transport retention must be removed with pooling.

The SQLite lifecycle totals were 208 opens and 208 closes; SQL Server's were
205 and 205. Both ended with zero live handles and no observer errors. The
native disposable database, both logins and its private credential file were
removed and absence verified; the existing SQL Server service was unchanged.

Evidence:

- SQLite: `/private/tmp/brane-indexing-stage1-sqlite-observation.json`.
- Boundary attribution:
  `/private/tmp/brane-operation-inputs-full-indexing-approved_boundary_ledger.json`.
- SQL Server: `/private/tmp/brane-stage1-sqlserver-capture-x02f9usk/evidence/summary.json`
  and the adjacent `native-result.json` and source manifests.
- Native capture manifest:
  `0cb30fb00435a0b181472eb8a542ba50609858681fc0d0f46e3d84b178fadb0a`.
  Native versions: Python 3.14.8, pyodbc 5.3.0, ODBC 18.06.0001, SQL Server
  17.0.1000.7 Express. Driver pooling was disabled before the first connection.

The checked-in collectors observe retained connections across independent
windows without wrapping native handles. They invalidate evidence on missed
opens, replaced callbacks/profilers, unsupported thread use, observer failure or
tracking overflow. Tests include pre-existing handles, prebound connect aliases,
cross-window reuse, cross-thread use, close failures and original-error
preservation. The native collector deliberately admits only one execution
thread; future concurrent native measurements require additional coverage.

## Initial ownership slice: frozen acceptance contract

This contract is fixed before production ownership changes. It applies to the
existing one-message indexing path, a repeated healthy warm path, and a small
two-workflow contention fixture. It does not qualify the later full-product
concurrency or corpus envelope.

| Concern | Required result and rationale |
| --- | --- |
| Serial physical resources | At most three retained runtime handles for distinct primary read, primary write and independent confirmation profiles; at most two simultaneously borrowed in the serial path |
| Warm reuse | Zero new opens once the required profiles are warm, with unchanged bindings and healthy connections |
| Two-workflow contention | At most five ordinary-runtime handles: two root reservations, one additional readonly reservation for each root, and one confirmation reservation; root work cannot consume reserved nested/confirmation capacity |
| Waiting | At most two queued root requests and one queued confirmation request in this fixture; nonblocking acquisition never waits; the focused pool-wait limit is two seconds, separate from native lock limits |
| Nesting | Additional nesting is rejected before waiting or justified as a changed resource requirement; a nested writer cannot wait on its own writer admission |
| Effect boundary | Zero borrowed runtime transports and zero active database transactions at model/provider effect dispatch; idle pooled handles are permitted |
| Closure | Zero owned handles after successful shutdown; active or failed closure cannot be reported as successful; no new admission after closure starts |
| Facts | At most one acquisition of each unchanged exact dependency within a real boundary; returned mutation facts serve subsequent pure computation; helper boundaries alone justify no reacquisition |
| Retained reconstruction | An unchanged admitted dependency revision performs zero payload reconstruction; unrelated plugin mutations cannot force it; current head/authority checks remain explicit |
| Idle | One bounded work observation, zero writers/commits, zero provider/model calls, and zero full catalog/corpus reconstruction |
| Existing state/effects | Exactly one embedding; retain current vector representation and durable transition semantics during the ownership comparison; no uncertain-effect replay |

The five-handle profile reserves capacity for demonstrated nested reads and
confirmation before a writer exits. It is an initial conformance profile, not a
claim that five is optimal for every deployment. Idle handles count against the
cap. Operator/probe/maintenance authority is separate and separately accounted.

The initial SQL/native regression ceilings are the matched counts above, while
the stronger acceptance conditions reject redundant acquisition and unjustified
boundaries even below those ceilings. Passing the ceilings alone cannot close
the slice. Each remaining read/guard needs its purpose in the boundary ledger;
20 commits and the current 42/19 phase split are not justified minima. Any later
numeric ceiling must follow that ledger and be recorded before the corresponding
acquisition change, rather than selected from its favorable output.

Timing evidence is still instrumented. Before claiming an end-to-end latency
improvement, use matched uninstrumented controls and fixed workload/resource
settings; record uncertainty. The immediate numeric timing contract is bounded
pool admission and nonblocking behavior. Whole-product latency, backlog and
scale budgets remain gates for their later consumer groups.

## Concrete implementation decisions

One lazy adapter resource owner will be supplied to every ordinary facet of the
selected services instance. Managed selection must retain that instance instead
of recomposing it on each accessor. Logical confirmation readers borrow only
during an observation. Repositories, transaction guards and callback views are
fresh per lease; history custody remains independent of transport lifetime.

Mandatory services closure will use the existing exact-API-digest admission
mechanism, documented through the ADR workflow. Stale packaged adapters must
fail before import; incomplete factory results must fail before readiness. No
optional no-op closure is introduced. The current contract identifier is part
of immutable initial-binding identity, so it must not be rewritten incidentally
to obtain a lifecycle method. Feature-plugin contracts remain unchanged.

Raw retained facts belong to the shared data-layer owner. Compiled provider
plans remain with their existing semantic owner. The first demonstrable retained
fact is eligible message cardinality, acquired together with its actual corpus
revision. Private domain-record cardinality remains boundary-local until its
ownership and all-writer dependency coverage are established.

## First integrated ownership observation

The initial SQLite rerun at
`/private/tmp/brane-indexing-stage2-ownership-first.json` completed the same
one-message workflow and reported valid instrumentation. Its action opened and
closed zero connections, retained at most three physical handles, and observed
no primary borrower or read/write phase at embedding dispatch. The full fixture
opened and closed 12 handles and ended with zero live resources. Setup had
already warmed the three ordinary runtime profiles.

The action still executed 606 SELECT/WITH statements and 20 commits. This is
evidence for physical reuse and shorter logical ownership, not completion of
the acquisition correction. Its 2.534-second instrumented duration is not an
uninstrumented latency claim. The initial lease facade hid repository call-site
attribution behind its forwarding frame; the meter now skips that exact frame,
with a real SQLite repository regression test. Statement and native connection
counts in the initial rerun remain valid.

The corresponding 24 SQLite custody/planner checks and 17 meter checks passed.
All native adapters still require native reuse/reset verification before the
ownership slice can close. Cleanup-after-success and additional lifecycle edits
are in progress, so this first run is not evidence for the final source state.

The first duplicate-coordination acquisition correction was then remeasured at
`/private/tmp/brane-indexing-stage2-acquisition-first.json`. It completed with
596 reads, zero action opens, three peak handles and zero borrowed contexts at
embedding dispatch. All 12 fixture handles closed. The ten removed reads match
the targeted coordination getter's fall from 58 to 48; other leading acquisition
sites remain: admission 135, identity 84, grants 72, Job 34 and source-build 21.
This is incremental evidence, not a justified final read budget. The newly
pooled SQLite vector, journal, generation and worker-context fixtures also passed
48 focused tests.

## Parallel feasibility and remaining work

The [SQLite representation screen](vector-feasibility-2026-10-30.md) rejected
the isolated-copy baseline and a fixed four-segment merge policy. Shared
append-only membership passed that narrow screen. Replacement/tombstone
membership, native ANN filtering, retrieval tolerances and native resource
envelopes remain required before selecting production storage.

PostgreSQL, Oracle and MySQL have not been remeasured in this execution record.
Runtime ownership is implemented across the five adapters and undergoing native
verification. Acquisition, invalidation, remaining consumer migration, plugin
conformance and full integration remain open. The first integrated SQLite result
does not establish a completed production correction or release qualification.

## Application selected-owner lifetime inventory

The first application audit found 95 direct `select_core_storage` calls (AST
count, 2026-10-30, before consumer migration), plus 32 calls to runtime loading.
This is an initial call-site inventory, not a count of independent owners or evidence
that every site executes in the indexing path. The detailed initial locations
are retained in `/private/tmp/brane-app-storage-owner-inventory.txt`.

| Consumer group | Initial direct selections | Lifetime migration status |
| --- | ---: | --- |
| CLI entrypoints and commands | 14 | Migrated: bounded standalone commands, retained dispatcher injection, mounted loader facets, Agent Session and sequential approval chains. Seventy focused CLI tests pass; the integrated function-tool path exposed a retained Run session and is under the explicit-phase migration below |
| Runtime custody/update/restore workflows | 25 | Migrated: six owned selection scopes, 23 inert-binding reads with bounded admission, six raw-service scopes; publication and restart wait for proof-owner closure |
| Agent services | 16 | Personal execution/session owners retain and close their own selection; session metadata/read/deletion fallbacks are bounded. Sequential initial challenge fallback spans transaction plus exact readback; fixture-only initialization now requires the published provider because its returned claim retains it; direct and indirect fixture callers now inject that provider. The separate approved-challenge fixture helper still needs its fallback ownership closed; production preparation already requires the published provider. Preset factories migrated; returned preparation/admission runtimes transfer to final command/HTTP/CLI consumers and close after exact outcome classification |
| Extension services | 9 | Runtime-loader fallback owner retained and mounted shutdown wired; configuration/lifecycle/tracker/registry acquisition group passed focused checks. Record preparation/handoff/activity and domain-record authority consumers now own bounded fallbacks or borrow injected roots, with focused lifecycle/late-close proof |
| Governance services | 7 | Permission reads/writes/recovery and capability binding/route inspection bounded; identity joins, node custody, managed sends and async session/endpoint owners migrated. Policy standalone commands scoped. All ten permission aliases and the model-options alias are removed; returned-runtime ownership reaches final consumers |
| Substrate inspection services | 4 | Migrated event/brane/relation/runtime reads; injected providers stay borrowed and selected-target identity guards remain enforced |
| Runtime storage/inspection/desktop/setup/web-shell | 11 | Initialization, maintenance, setup probes/readiness, inspection, desktop handoff and supervisor rebind now own/close resources. Initialization and maintenance close proof owners before publication |
| Server composition/features | 3 | Main owner closure implemented; policy fallback retains actual selected owner with explicit close; notifications scope standalone calls. Both production endpoints borrow the existing server provider |
| Artifact/onboarding/model/memory/computer/relevance services | 6 | Preset/onboarding factories migrated; artifact receipt/graph and session mutations preserve acknowledged results on later cleanup failure. Computer preparation borrows mounted runtime storage; spatial foreground closes after runtime stop and injects all facets. Both model child runtime fallbacks retain explicit invocation scopes; Memory intent/outcome audit borrows the mounted publication provider and rejects missing publication instead of selecting an independent owner |

Completed narrow lifetimes include optional standalone statistics capture,
which pins before effect entry and closes after reporting, and runtime loading
that selects its own storage. The loading result retains its actual owner;
mounted shutdown keeps that owner across generation expansion and closes only
after operation scopes, preparation readers and computer resources settle.
Injected providers and statistics repositories remain borrowed and are never
closed by the feature consumer. Failed loading/mounting closes its owned
selection. Pure runtime inspection bounds its temporary loading result.

Inference and embedding child inspection without publication evidence now retain
fresh fallback runtimes in an explicit invocation-owned scope through repeated
validation, provider execution and final trace. Replaced current-child objects do
not prematurely close a runtime still held by prepared operations. The exact typed
terminal result controls cleanup preservation; mounted/publication runtimes stay
borrowed. Sequential runtime currentness bounds its temporary legacy loading
result after capturing detached observation facts.

A separate managed-profile inventory found both `open_managed_operator` and
`compose_managed_service` retaining a selected owner while closing only its
namespace handle. Both now nest the selected lifetime inside process runtime
exclusion: namespace shutdown precedes selected closure, which precedes releasing
exclusion. Failure during namespace admission also closes the selected owner.

Correct closure and performance injection are distinct checks. A standalone
closed operation may own a temporary selection. A server/runtime consumer must
reuse its composed selection instead of selecting and closing a new owner for
each call. Acknowledged writes preserve their result if later resource closure
fails; only an actual settled transaction or explicit acknowledged command
outcome establishes that distinction, and failed cleanup is reported without
native details. Shared runtime closure failures still prevent clean shutdown.

Focused evidence so far: 41 preparation index/change tests passed after replacing
private retained-handle assertions with per-observation borrowing and physical
closure observations; 35 lifecycle/statistics/runtime-stop unit tests passed.
Seven selected-statistics integration cases passed before the SQLite optional
open-time lock fix; the remaining busy-writer case passed on its exact rerun.
Additional focused slices passed: real SQLite initialization after a synthetic
owner-close failure leaves the binding staged and resumes exactly; both setup
profile probes close their services; managed maintenance closes both old/new
proof owners before publication and withholds publication on close failure.
Sequential approval retains one selection through strict readback and preserves
its acknowledged receipt when subsequent owner closure fails. Policy HTTP reuse
and standalone notification read/attention/reopen scenarios pass. Eight focused
identity/storage-command tests and three selected managed-send tests pass.
Artifact import coverage passed eight cases, with one prior subclass-based lost-ack
fixture corrected to patch the real transaction method and passing on exact rerun;
the exact transaction identity guard remains unchanged. Four additional cases
cover artifact close-after-receipt, session close-after-commit, metadata reopen,
and computer resource borrowing/revocation. Four spatial foreground unit cases
verify injected facets and runtime-stop-before-selected-close ordering.
The cohesive `tests.unit.app.server.test_storage_lifecycle` module passes all
35 cases after the common cleanup helper and managed-operator changes. Its
managed operator regression proves namespace-close, selected-close, exclusion
release ordering and cleanup on namespace admission failure. The exact selected
production initialization/readback-failure scenarios pass after moving the
no-reselection assertion to the central selection entry point.

The common app-only `conversation_storage_scope` accepts optional caller proof
for result preservation solely when owned closure fails after normal body exit.
It never invokes that proof for a body/transaction exception and never closes
an injected provider. Actual transaction/session settlement or an explicit
closed-command receipt establishes the proof; generic callback return does not.
Permission ownership checks passed 19 lifecycle/terminalization/helper cases,
nine corrected scope/error cases and three real agent ownership scenarios plus
an embedding late-close case. Bound-child ownership checks passed 13 architecture
cases, 31 existing inference cases, three new lifetime cases, and eight embedding
context cases; unrelated artifact-fixture admission errors remain recorded by
that group. Memory audit ownership passed the complete eleven-case attempt-event
module, scoped grant/history currentness, and a real two-provider Observe/Recall
workflow (13 cases). The integrated fixtures still emit existing unclosed SQLite
handle warnings; the new ownership regression closes its published runtime and
proves the borrowed provider remains usable. Root record-activity, handoff and domain-record ownership passed 17 focused
lifetime/handoff cases plus four actual create/late-close cases. Two synthetic
external fixtures still fail authority preparation before the changed path; real
external scenarios remain pending. Root-level configuration and other agent-owned
results are tracked by their respective owners; no broad release qualification or native remote adapter execution was
performed for this app inventory.

The supplemental production caller audit on 2026-10-31 distinguished an owned
fallback that closes correctly from a fallback unnecessarily reached beneath an
already selected root. The CLI dispatcher now forwards its conversation facet
through capability inspections/permission commands, the three preset families,
artifact import, onboarding status, origin managed-context/node commands, and
model-only agent invocation. Registry acquisition borrows the configuration
facet. Model options/account-catalog foregrounds borrow conversation and
statistics facets; spatial foreground borrows the selected owner. Standalone
entrypoints retain their bounded ownership. The model-only agent statistics
argument reaches the existing loader after command validation, preserving the
previous reporting behavior without opening another owner.

The remaining dispatcher fallthroughs were classified against their actual
callers. Managed-service, maintenance, backup and native-launcher commands own
their existing lifecycle scopes; inert schema/probe commands have no home
selection. Pure onboarding planning now retains runtime exclusion without an
unused selected owner. Shell open/pair/status/shutdown issue control messages to
the running owner and do not acquire database admission. Two focused tests prove
that status/shutdown still reach the existing control checks when DB admission
is unavailable, reject a denied control response, and that pure planning retains
its exclusion without selecting storage.

Eleven real command paths, each run through the dispatcher and directly, proved
one SQLite connection owner, one selected close, zero owned resources afterward,
and matching output/status. The cases include the three preset reads, capability
and permission inspections, onboarding, managed-context inspection, model
catalogs, and agent admission. Dispatcher spies cover every newly injected
handler, and the actual composition/embedding preset mutation cycles, sequential
preset administration, grant/revoke event suffixes, and capability admission and
preflight cases passed. The two old probe tests now point to their existing
conformance catalog; event tests compare the complete post-initialization suffix
instead of ignoring unrelated new events. These are focused CLI results, not
native-engine or network-effect qualification.

The bounded server caller audit found two further concrete gaps. Consumed
sequential HTTP execution retained a reader around the foreground worker; it now
captures history briefly and passes the existing per-call selected event reader.
Actual worker and model entry observed zero active leases. Four Memory-aware
prefix/terminal/readback paths omitted the mounted publication provider; they
now borrow it, and actual success/failure scenarios reduced extra selections
from 15/3 to zero. The separate direct OAuth invocation lease issue is tracked by
its implementation owner. AST searches of native session contexts and
`ExitStack.enter_context` were used to find candidates, followed by actual
caller tracing; an empty search is not evidence that every indirect effect path
is qualified. Fixture-owned selections remain a separate cleanup inventory.

Classic sequential execution now retains one logical Run storage owner instead
of a session around the worker. Model, native-tool, Memory, computer, currentness,
terminalization and cancellation composition use explicit phases. Five focused
real-worker cases pass: no callback, two model callbacks, bound Recall/model/
Observe, delegated computer T1/T2, and cancellation during a model effect. The
two-model regression samples actual connection-owner leases at worker execution
and both unwrapped model handler bodies; all three samples are zero. A real
SQLite native-factory test confirms phase-local facts and no held session at its
deterministic image effect. Nine function-tool terminal scenarios are covered
(eight passed together, the historical-corruption injection case passed after
adapting it to the new append guard); two worker uncertainty/readback cases pass.
These are focused R&D observations, not exhaustive workflow or release evidence.

## Provider callback coordination acquisition: frozen local budget

This contract was recorded before changing the controller/worker acquisition.
The ordinary worker's `SelectedProjectionStateController` checks one exact
coordination record at provider callback entry and again before release. Each
check currently calls the coordination store twice: once in the controller and
once in the host maintenance-authority callback, within the same selected read
or writer and without an intervening provider callback. A focused disposable
SQLite worker fixture observed four `get(job_id)` acquisitions around each
no-op `with_snapshot` and `with_transaction` callback before this correction.

The ceiling is two coordination-record acquisitions per successful callback
pair: one at entry and one at exit, with exactly one per boundary. The host
authority acquisition returns its just-read record for the controller's full
record equality check. This is local fact sharing, not retention across provider
work. The provider callback can mutate allowed state, fail, catch participant
errors or trigger revocation; the exit acquisition remains independent. A denied
entry performs no provider work, and a denied exit cannot release a result or
commit provider writes. Missing/malformed records, changed acquisition/checkpoint
or operation, and full-record drift remain failures.

Current history, native participant integrity, frozen-source state, Job state,
maintenance grant and source/material authority remain explicit checks under
their existing contracts. The budget counts coordination-record acquisitions,
not total SQL, and is shared host behavior across all adapters. This fixture
proves SQLite execution only; native workflow evidence remains separate. Public
plugin `with_snapshot`/`with_transaction` contracts do not change.

Focused R&D result: the same worker fixture now observes two acquisitions for
each callback pair. The full generation-currentness module and SQLite message/
record provider-state classes pass 33 tests, including late authority revocation,
missing/malformed/full-record drift at entry and exit, rollback after failed exit
observation, caught participant uncertainty, and committed competing acquisition
before a provider database callback. No native-server run belongs to this result.

That run also repaired pre-existing fixture drift from the ownership refactor:
recovery tests no longer supply an attempt-retained `storage` argument, and
planner assertions name dispatch/model/release boundaries instead of expecting
a removed extra construction-time read. The former drift-after-construction
case now commits a competing acquisition during actual worker execution, then
proves the next provider database callback does not run or alter that state.

## PostgreSQL native ownership evidence

The selected PostgreSQL factory now supplies one lazy physical owner to ordinary
conversation, configuration, statistics, browser-binding, preparation, and closed
refresh consumers. Logical preparation readers release each borrow. Operator,
probe, schema maintenance, and explicit standalone utility paths remain separate
one-shot transports; they do not silently construct per-consumer pools.

Focused synthetic checks pass 43 tests across the PostgreSQL owner, composition,
outcome, and existing history-reuse modules. They cover fresh credential/trust
resolution, binding rotation, stale derived repositories/cursors, caught uncertain
outcomes, failed opening/closure accounting, read-result withholding after cleanup
failure, and preservation of acknowledged writes and original operation errors.

Disposable native evidence used PostgreSQL **17.11**, psycopg **3.3.6**, one CPU,
512 MiB memory and a 512 MiB temporary data filesystem, with synthetic credentials
and a random loopback port. Six native ownership/history tests passed in
`/private/var/folders/wk/6xxrr_7n3d9523zqxkz9trdr0000gn/T/brane-stage2-postgresql-evidence-vyuiq7jk`;
its planner test was explicitly skipped because the plugin fixture was absent.
After supplying the hash-verified real relevance plugin fixture, a subsequent
run exposed **SQLSTATE 26000** during warm planner admission: repeated
`DISCARD ALL` could leave psycopg's automatic prepared-name cache inconsistent
with the server. The failure is preserved in `brane-stage2-postgresql-evidence-zigttl_w`
under the same temporary-directory parent. The diagnostic recorded only native
error class, SQLSTATE and code locations, never SQL, values or credentials.

Ordinary pooled connections now use the supported
[`prepare_threshold=None` connection option](https://www.psycopg.org/psycopg3/docs/advanced/prepare.html).
No private driver cache internals are touched. Native return still requires known
idle state, revoked logical/cursor lifetime, PostgreSQL's
[`DISCARD ALL` session reset](https://www.postgresql.org/docs/17/sql-discard.html),
and restoration of the adapter's fixed settings. This deliberately forgoes
automatic prepared-plan reuse: reset/parse/plan work and two reset dispatches per
clean return remain costs to measure, not zero-overhead claims. One-shot operator
connections keep their previous preparation defaults.

The exact failed planner scenario and all four native owner regressions then
passed (five tests, no skips) in `brane-stage2-postgresql-evidence-xskg3zgl` under
the same parent. The new regression repeats twelve short warm scopes; other
checks prove the same backend survives clean reuse while application settings,
session advisory locks, temporary objects, explicit prepared statements and
row factories are reset, and an uncertain rollback cannot reuse its transport.
Source/plugin capture hashes, versions, test output and cleanup are retained in
each evidence directory. Both completed runs confirmed container and credential
file removal. This is focused R&D conformance evidence, not a whole-indexing
PostgreSQL cost measurement or release qualification.

## Closed projection-operation acquisition: frozen implementation contract

This R&D slice changes acquisition shape for two concrete host consumers:
provider database callbacks for a sealed operation, and current revalidation of
an already prepared operation. It does not change public plugin callbacks,
maintenance authorization, durable ownership or transaction boundaries.
ADR-175's coherent selected-session and serialized-writer rules and ADR-161's
exact current maintenance/recovery rules remain the governing Accepted decisions.
The internal typed request/result expresses these existing facts; it introduces
no new decision identity, normative companion, generic query API or SQL in Core.

Before implementation, the ceiling is **one combined statement per true entry,
exit reacquisition and independent confirmation**, replacing the six ordinary
fact queries (storage admission, full local identity, exact coordination, frozen
source, Job and exact grant), or seven when abandonment evidence is required.
Transaction controls and mandatory native integrity witnesses are separately
counted and retained. This is a per-boundary ceiling, not a predicted whole-run
percentage. Actual query plans, returned rows and full-workflow counts still
need measurement. No result favorable to this change may redefine this budget.

Before the exit implementation, the boundary review narrows that maximum:
unchanged immutable reads and no-write callbacks require **two** combined reads
(entry and independent confirmation). Their exit must take a fresh native
integrity/mutation witness, but the same owned snapshot and unchanged original
witness cannot yield new dependency facts. Repeating its SQL would be redundant.
A writer whose native witness changed requires a third combined read at exit;
compare against the original acquisition witness, never the later acknowledged
write baseline. This relies on the existing database-enforced writer gate and
the native witness that survives callback/savepoint changes. A missing or
untrustworthy witness fails; it cannot permit reuse.
Pure writer consumers compare the already-materialized accepted-write witness
against the witness from the last actual bundle acquisition, without SQL. An
owned write invalidates those facts; the next consumer reacquires once. The fact
witness advances only after that acquisition. Actual callback entry/exit still
perform their mandatory fresh native checks. Unowned writes never update the
accepted baseline and remain failures at the mandatory exit boundary. Native
witness commands are counted separately from bundle acquisitions and must not
multiply with the number of DTO getters.

The request has only exact job/source coordinates and an exact scoped-grant key
or a fixed recovery/retirement mode. The selected owner supplies its previously
captured store, schema, namespace and history pins; returned facts cannot adopt
new pins. The result contains detached canonical local-identity evidence,
coordination, frozen-source, Job, grant plus canonical event sequence, and
abandonment facts. Existing pure domain validators still decide admissibility.
Each owner retains its decoder and ambiguity/missing/corrupt-evidence checks.
The bounded SQL has no caller-supplied fragments or object names, no cross-owner
Cartesian expansion, and fails on overflow rather than releasing partial facts.

| Boundary | Acquisition and preserved checks |
| --- | --- |
| Provider callback entry | Acquire admission and exact operation dependencies together before releasing any session-backed callback view; validate history, native owner, identity, coordination, frozen state, Job and required grant |
| Provider callback exit | Take a fresh native witness and reuse initial facts only if the original acquisition witness is unchanged; otherwise reacquire the exact bundle once. Preserve full record equality, source/material authority and participant integrity |
| Read release | End the owned snapshot, independently reacquire exact dependencies through the reserved confirmation role, and withhold success until confirmation and transport cleanup both succeed |
| Writer precommit | Keep SQLite's native write lock or the server adapter's database writer gate through commit; independently confirm exact committed dependency facts before commit and retain native guards against unowned local writes |
| Prepared-operation revalidation | Supply the same typed facts to the existing planner observation; keep runtime/artifact, settings, source, material, model and capability checks with their semantic owners |
| External/model effect | Release all borrowed database transports first; perform existing dispatch authority checks and never retain an approval as a later permission decision |

Storage confirmation alone is insufficient: the generic observation contract
permits a newer committed event prefix. This acquisition's confirmation therefore
also compares exact identity and operation dependencies, including the canonical
grant event sequence so revoke/regrant is visible even with equal timestamps.
The writer gate excludes supported competing Core writers, but does not excuse
same-transaction callback mutation checks or replace independent storage/history
confirmation. Provider journal/vector writes do not authorize changing the host
coordination, Job, identity or grant. If such dependencies change, exit fails and
the transaction rolls back; acknowledged/unknown outcome semantics remain exact.

Facts live only inside their owned phase. Reads may share a detached fact with
another consumer in that phase under the native immutability witness. Writers
must observe their own changes and cannot use a read cache. No cross-phase
permission approval, speculative invalidation exception or application cache is
introduced. Initial planning before a Job exists, source contents and cardinality,
and authority-local plugin storage remain outside this first acquisition.

Focused acceptance requires actual SQLite statement-count evidence, unchanged
denial on missing/corrupt/foreign facts, concurrent revocation and revoke/regrant,
Job cancellation, changed/frozen coordination, history replacement, callback
writes, cleanup failure, retained handles and uncertain outcomes. The same
request, bounded owner facts and pure validation must be supplied by all five
adapters; native-server qualification remains separately reported evidence.

### Focused SQLite result and remaining acquisition cost

The exact callback fixture executes two native SELECT/WITH statements for an
unchanged read or no-write callback. A real provider journal mutation requires
three combined acquisitions: entry, the changed writer's exit, and independent
confirmation. Pure fact consumers do not obtain another native checkpoint merely
by reading the DTO; changed acknowledged writes invalidate it through the
already-materialized native witness. Full operation equality, maintenance and
material authority checks remain at their existing semantic boundaries.

Focused tests cover exact canonical grant/identity/Job parity, retained-observation
rejection, committed cancellation between read release and confirmation, a real
revoke/regrant with an identical grant record and a newer canonical event
sequence, changed writer dependency rollback, cleanup failure, and an unrelated
advanced event prefix. The last case may release unchanged exact operation facts
but must not claim that the entire committed-prefix observation stayed unchanged.
The real plugin worker still embeds one message and promotes its durable Job.
Query-composition regression tests preserve the existing closed OAuth behavior.

The matched one-message run is preserved at
`/private/tmp/brane-indexing-stage2-closed-current-ledger.json`. Its action has
**509** SELECT/WITH observations, zero opens/closes after warming, peak three
handles, 20 commits, one embedding, and no borrowed context at provider dispatch.
Full lifecycle opens/closes are 10/10 with zero live handles. The observer now
counts closed projection phases explicitly: 37 ordinary read phases, 14 ordinary
writer phases and ten closed-operation phases still total 61. This slice did not
eliminate semantic boundaries. Returned rows, bytes and wire round trips remain
unmeasured; statement count is not a proxy for those costs.

This is **not a demonstrated SQLite latency improvement**. Compared with the
preceding acquisition run's 596 reads and approximately 443,000 VM steps, the
combined run uses approximately 656,900 VM steps; instrumented action time was
2.837 seconds versus 2.481 seconds. The wider sparse result carries many unused
columns. A disposable exact-snapshot diagnostic found 11,000 VM steps for one
combined bundle versus 3,400 for its six separate fact queries. Independent
UNION branches increased that diagnostic to 13,200; packing the scalar operation
roles into one row only reduced it to 10,400. Neither diagnostic shape was landed.
The read-count reduction alone cannot close the performance plan. Repeated full
proof acquisition and its materialization/invalidation coverage still require
the planned architectural work and matched uninstrumented validation.

## Message cardinality projection: frozen implementation contract

This contract is recorded before its forward migrations or runtime reader change.
The preceding phase-local correction bounds repeated message head/count getters
to one acquisition each per admitted immutable phase, on all five adapters;
writers and ordinary unadmitted reads still acquire current values. Seven focused
tests and the disposable SQLite indexing scenario pass for that correction.

Cross-phase retention keyed only by the canonical message head is rejected.
Ordinary runtime roles can update message eligibility without changing its
`changed_event_sequence`; the existing change-feed triggers do not advance the
canonical head for that update. A fresh disposable Oracle probe confirmed count
changing from one to zero while that head stayed equal. The independent global
mutation clock advances, which protects the existing immutable phase, but it is
too broad a dependency for retained message data.

The approved replacement is one derived `conversation_relevance_state` row per
selected store, containing an eligible-message count and a private monotonic
projection revision. Forward migrations backfill the count once, then source
INSERT/UPDATE/DELETE triggers maintain count deltas in the source transaction.
Canonical events, corpus revision, source-event sequence, private authority and
history admission keep their existing meanings. No RAM cardinality cache,
singleflight queue, public port or new infrastructure dependency is introduced.

Architecture classification: the ADR register and current Accepted ADR-175/161
anchors were reviewed. This implements the existing selected adapter's derived
message projection and preserves the meaning of its existing `count()` and
`current_revision()` ports. It creates no independent authority, canonical truth,
public identity, capability or ownership boundary. It therefore needs forward
schema migrations and executable integrity checks, not a numbered ADR or new
normative companion. This execution record remains non-authoritative. A change
to those semantics or a broader trust grant must return to the governing owner.

The acceptance budget is fixed before implementation:

- After migration, runtime cardinality performs zero full source COUNT scans.
  A missing or malformed singleton fails closed; no runtime scan fallback exists.
- One fixed facts read acquires the canonical head, projected count and private
  projection revision in one snapshot. Both getters share it within an admitted
  immutable phase: at most one facts SELECT total, including their repeated use.
- Fresh boundaries still read their current facts. Unrelated plugin writes do
  not reconstruct cardinality. Old snapshots return their own count/head pair.
- Migration performs one backfill COUNT under maintenance. Counter validation
  during deliberate maintenance/recovery is separately accounted, never hidden
  in ordinary query, planner, idle or indexing work.
- Source mutations update the singleton atomically, including eligibility-only
  changes, bulk statements and permitted deletions. Rollback and savepoint
  rollback restore source and counter together. The projection revision is a
  monotonic mutation witness, not a canonical event count or cross-engine metric.
- Runtime direct singleton INSERT/UPDATE/DELETE is denied; only the installed
  source triggers may maintain it. Missing singleton state aborts source writes.
  Migration checksums prove schema identity, not the correctness of counter data.
- Imports, backups and restores include a consistent source/counter snapshot or
  rebuild the counter under maintenance before readmission. History admission
  remains independently required. Existing recovery approval lists are unchanged.

All five adapters require fresh disposable native evidence for backfill, trigger
deltas, direct-state tamper denial, missing-state failure, snapshots, rollback,
concurrent writers and relevant recovery integration. Fingerprint profiles must
come from actual disposable catalogs. Existing baseline migration bytes stay
unchanged. Bulk lifecycle write overhead is measured before claiming a net
performance improvement. This is R&D work, not release qualification.

### PostgreSQL projection and composite-current native evidence

The PostgreSQL and MySQL canonical identity queries now expose composable query
parts without changing their existing standalone SQL bytes. Their native
`projection_records.py` modules own the operation bundle query and retain the
existing coordination, Job, scoped grant, event and abandonment decoders. MySQL
also retains its exact hashed permission indexes and full index validation.
Confirmation readers capture the supplied history and borrow from the selected
owner. Six identity tests and five operation-decoder/delegate tests passed;
these portable tests alone make no native SQL execution claim.

Fresh PostgreSQL 17.11 / psycopg 3.3.6 fixtures supplied the following additional
evidence. Each run froze source and task files before provisioning, used only
synthetic credentials and a bounded local container, and verified container and
credential removal. Artifact directories are below
`/private/var/folders/wk/6xxrr_7n3d9523zqxkz9trdr0000gn/T/`:

| Artifact directory | Focused result |
| --- | --- |
| `brane-stage2-postgresql-evidence-ddq7m95t` | Two independently initialized personal/managed catalogs matched exactly; `fingerprint_profile.json` is copied from that actual result. |
| `brane-stage2-postgresql-evidence-hm5cb97z` | Native source deltas, bulk changes, savepoint/transaction rollback, missing-state and overflow failure, direct-state DML denial, column-only grant and function EXECUTE widening rejection, prior-schema backfill, catalog reproduction and composite execute parity passed. Its revocation assertion expected the wrong existing typed exception; that fixture mismatch is retained in this artifact. |
| `brane-stage2-postgresql-evidence-_jxnv_ca` | Two independent native archive rosters matched; old snapshots retained their count while two writers committed an exact final count/revision; composite execute parity and independent committed-revocation denial passed. |
| `brane-stage2-postgresql-evidence-jtvj8uym` | Production native export/replacement restored count and revision exactly; runtime admission and a subsequent source-trigger write passed. Packaged native archive roster reproduction passed. |
| `brane-stage2-postgresql-evidence-k7wnq4dn` | The extended single native parity test passed execute, receipt-recovery and abandonment query branches. |

The actual archive profile contains 1,326 managed / 1,314 personal objects,
five more in each profile. Because native archives intentionally omit ACLs,
restoration now explicitly reapplies the protected trigger function's EXECUTE
revocations at the existing maintenance grant boundary. Runtime admission checks
the configured function's effective authority, including inherited/PUBLIC grants.
This does not add an ordinary runtime query or weaken the independent history
check. The restore test verifies the resulting authority and trigger behavior.

The bounded launcher was
`/private/tmp/brane-stage2-pg-counter/run.py`; each artifact `result.json` records
the exact unittest selectors. Checked-in scenarios are
`tests/integration/substrate/restore/postgresql/test_message_cardinality.py` and
`tests/integration/relevance/performance/test_native_operation_current.py`.
An intervening source-capture mismatch aborted before container/native entry;
no unknown native action was replayed. No whole-workload PostgreSQL performance
number, production qualification, MySQL native execution, or release claim follows
from these focused results. Bulk-write cost comparison remains separately due.

## Function-tool Run storage lifetime: frozen callback contract

The corrected disposable CLI fixture exposed a separate ownership defect:
`execution/persistence.py` entered the selected provider's ordinary session into
the Run's `ExitStack`. That physical lease therefore survived worker launch,
model/tool execution and delivery. `RetainedToolContext.units()` then attempted
an independent writer on the same owner. The bounded pool correctly rejected it.
The content-free exception trace is `/private/tmp/brane-cli-worker-boundary.trace`.
The first attempted model effect had not dispatched; no successful-workflow SQL
budget can be inferred from this failing fixture.

The implementation remains inside application composition and existing storage
ports. A private logical `RunStorage` retains the exact selected provider and
captured history, thread and lifecycle. Explicit read/write contexts acquire a
fresh actual session and return a thread/lifetime-fenced phase containing that
session and its real transaction scope. Callers pass the phase through the
coherent operation. They never acquire storage by repository getter or method,
retain a physical participant between phases, change provider selection, or
transfer database authority through an invocation seal. Existing immutable Run
facts and seals retain their logical owner identity. Existing native UOWs own
commit acknowledgement and unknown-outcome behavior.

| Operation boundary | Storage lease rule |
| --- | --- |
| Initial selected-history check, delegation publication, Run lineage/admission | One actual session per explicit coherent read/write callback; close before worker launch or callback construction finishes. |
| Model Move start, invocation-start journal and their required readbacks | Explicit write/read phases; share participants inside each phase, preserve existing acknowledgement/readback semantics. |
| Model authority/currentness and result delivery | Fresh explicit phase with the captured pins; no authority reuse across effects. |
| Tool reserve, dispatch mark, revalidation, settlement and required readbacks | One session per explicit operation phase; only immutable reservation/result facts survive the boundary. |
| Context retention, context-journal operations and compaction progress | Their own bounded operations run while no outer Run session is retained. |
| Worker launch and actual model, tool, context-compaction, native-provider or computer dispatch | **Zero active Run/storage leases and transactions at dispatch.** Pre-handler revalidation must finish and release its phase first. |
| Native-role/Memory lifecycle and terminal readback | Adopt the same phase contract where retained participant dependencies require it; do not add a second owner or bypass the cap. |

The capacity contract is unchanged: one root chain may use its one additional
readonly borrower and reserved independent confirmation (observed peak three),
with five global idle-plus-active transports. There is no universal SQL count
per callback: necessary post-commit readbacks stay explicit and their costs are
recorded by operation. No extra checkout may be introduced per getter within a
callback. Measurements must distinguish logical callbacks, physical reuse and
actual dispatch; an unexecuted dispatch assertion is not evidence.

The first complete slice is the existing disposable CLI scenario with two model
responses, one loopback MCP effect, durable completion and duplicate inspection.
Its synthetic worker now includes the existing required history handle and
uses the existing real context-provider fixture setup; production authority and
context requirements remain intact. Acceptance includes passive observations at
actual handler dispatch, rejected stale/wrong-thread phases, unchanged captured
history, meaningful failure/unknown-outcome behavior, and all leases returned on
completion or failure. This is R&D conformance, not release qualification.

The first CLI slice passed after replacing the Run-long session with explicit
phases: `CliFunctionToolSessionTests.test_public_cli_runs_mcp_and_duplicate_only_inspects_the_same_turn`
completed in 52.977 seconds. It observed two actual `model.infer` handler entries,
one actual `mcp.tool.invoke` entry and one worker launch, with zero active leases
across every observed shared connection owner at each dispatch. Durable completion
and duplicate inspection passed without another effect. The exact CLI SIGINT
case also passed in 25.995 seconds: one model call, no MCP effect, durable cancellation
and original signal-handler restoration. The observer preserves
only capability labels and integer lease counts, never request or result data.
Nine actual SQLite `RunStorage` tests also pass: fresh logical phases over reused
native transport, retired participant rejection, foreign history/participant and
thread/scope rejection, rollback receipt, preserved unknown outcome and closure.

Per-use checks still validate exact adapter participants; entry/exit checks alone
were rejected by an adversarial temporary foreign-repository substitution test.
History admission is checked at phase boundaries rather than every helper call.
The detached rollback receipt is captured from the actual UOW after transaction
exit and before session return; an exception alone never proves rollback. Three
focused summary-model lifetime tests verify that a newly created fallback runtime
stays alive through its final grant check and closes, while an injected runtime is
borrowed. These are focused R&D results. This CLI run does not establish all-engine
CLI conformance or a new SQL/latency ceiling; per-operation costs still need the
planned measurement before performance closeout.

### Retained fact materialization audit — proposal awaiting review

The closed current-operation acquisition is not the end of the performance
work. At the observed checkpoint it reduced whole-action reads to 509 from 606,
but SQLite VM work rose to about 656,900 from the ownership-only checkpoint's
443,000. A wide sparse result can cost more than separate narrow reads. The
current reader still reconstructs local identity and canonical scoped-grant
facts at successive real boundaries; transaction-local memoization does not
provide the planned cross-boundary retention.

Two measured fact classes are suitable for bounded selected-owner retention:
validated `LocalIdentity`, and the exact scoped-grant record with its canonical
event occurrence. These are immutable input facts, never cached authority
decisions. Every use would first read exact dependency heads inside the current
admitted snapshot. The key must include selected owner, store/history/schema,
the exact selector and its revision. Cold misses retain the existing full
canonical decoders; publication occurs only after successful observation
closure. Old snapshots may use only their exact version, concurrent late fills
must not replace newer facts, and unknown outcomes publish nothing. Independent
confirmation still reads current heads and mutable operation facts. Runtime,
clock, vault, policy and effect-boundary checks remain live.

Existing canonical cursors alone do not prove complete mutation coverage.
`postgresql/governance/permissions/scoped.py` exposes projection grant/revoke
commands separately from canonical event append; settings upsert and plugin
lifecycle commands have the same split. Even if current service callers pair
them, an event-only cache would hide projection mismatches rejected by today's
uncached canonical reads. Identity additionally detects a second private-owner
candidate: watching only the originally referenced rows misses that phantom.
A global mutation clock is conservative but would invalidate every retained
fact during ordinary indexing or unrelated plugin activity.

The proposed smallest durable additions are two protected derived revision
heads, subject to architecture review before implementation:

- A local-identity revision covers binding changes, local-identity event
  insertion, referenced principal/space changes, and changes that can create,
  remove or alter the exact private-owner relation and its participants.
  Ordinary resource-ownership edges at position 3 are not dependencies.
- An exact five-field scoped-grant head covers both projection changes and
  matching canonical grant/revoke events. Old and new coordinates invalidate
  on key changes; deletion retains a tombstone. Malformed event keys need a
  conservative invalid marker rather than an omitted invalidation.

Every admitted source mutation must update its head in the same transaction,
including direct runtime DML where allowed. Runtime cannot edit the heads.
Restore/history replacement, migration and overflow behavior require explicit
native proof. The heads remain derived projections; durable events retain their
canonical ownership. No such head or retained authority cache has been added.

Provider planning already has `PlannerConfigurationInputs`,
`ProjectionEmbeddingPlanBindings` and the mounted `ProfilePreparationIndex`.
Extend these existing owners rather than add another generic cache. Currently
any `plugin_runtime` change reloads the entire lifecycle/status inventory.
Sealed-route consumers can use existing `current_activation_facts(plugin_ids=)`
and exact plugin dependencies; retain an inventory membership dependency only
where selection actually depends on that inventory. Settings retention needs
the same source-mutation proof, via an enforced canonical writer boundary or a
per-plugin derived revision. The preparation feed also performs one payload
query per changed event; bounded batch acquisition can remove that N+1.

Before implementation, freeze acceptance around zero identity/full-grant
payload acquisitions on unchanged warm boundaries, one rebuild for a relevant
change, and no rebuild for unrelated plugin B activity. Cover second-process
changes, projection-only mismatch, duplicate ownership, same-timestamp
revoke/regrant, absence/delete/recreate, old snapshots, rollback/savepoint,
uncertain commit, late fill and restore. Measure rows, bytes, native VM/CPU and
trigger write overhead alongside SQL counts, with the same observable contract
on all five engines. This proposal is non-authoritative review material.

The additional canonical frozen-operation and abandonment parity case passed
on disposable PostgreSQL 17.11 / psycopg 3.3.6: one test in 1.926 seconds, with
source/plugin/task hashes unchanged and container/credential cleanup confirmed.
Evidence: `/private/var/folders/wk/6xxrr_7n3d9523zqxkz9trdr0000gn/T/brane-stage2-postgresql-evidence-d5f97c3v`.

### Shared Move and live cancellation phase ownership

`SequentialAgentMoveLifecycleOwner` now accepts the logical `RunStorage` used
by function-tool composition. Intent and terminal mutations each borrow one
write phase; initial/prefix, strict intent/terminal readback and delivery checks
each borrow a read phase. The active `storage_phase` is passed explicitly to
participating fact/predicate callbacks. Effects receive only detached Move and
intent values after both intent commit and strict readback have released their
sessions. The existing plain sequential participant path preserves its prior
signatures and transaction semantics.

The cancellation coordinator has the same explicit logical mode, with a
phase-local integrity-fence factory. Revocation and strict readback release
their sessions before callback revocation and worker termination. A revision
loser classifies durable state in a new snapshot. Foreign-thread live
cancellation creates a short logical owner over the same captured provider and
history; it cannot select another store or borrow the Run thread's active phase.
Run-thread terminalization is injected through its existing methods; foreign
cancellation returns the original one-use revocation custody for that owner.

Focused checks:

- Existing Move lifecycle and shared-prefix modules: 16 tests passed.
- `test_shared_move_prefix.LogicalMoveStorageTests`: 4 tests passed in 1.502 s.
  Real SQLite connections are closed before effect dispatch; all four fact
  callbacks have distinct retired phases. Proved rollback suppresses effects;
  missing rollback proof or strict readback failure preserves uncertainty.
- `test_cancellation_race_classification.LogicalCancellationStorageTests`:
  3 tests passed in 2.895 s. Worker signals observe zero active sessions; CAS
  losers do not signal; failed readback after committed revocation remains
  unknown and does not signal or replay.
- Existing cancellation race and currentness cases: 11 tests passed in 8.809 s.
- Scoped Ruff and diff checks passed. A separate read-only adversarial pass
  found no material defect in the Move lifecycle migration.

The cancellation fixture initially failed before the behavior under test:
its fake runtime lacked publication metadata, and fixture initialization
returned custody after closing the selected provider it retained. The focused
harness now retains an explicit selected owner and injects that provider into
fixture initialization. Other default fixture callers still require lifetime
migration. These are focused R&D results; the full function-tool dispatcher
rehearsal remains coordinated with the other callback and terminal migrations.

### Frozen retained identity/grant slice — 2026-10-30 R&D

The architecture review classifies this as private adapter implementation under
Accepted ADR-175 (coherent persistence, explicit derived projections, selected
resource custody) and ADR-161 (fresh exact maintenance authority at each true
boundary). Canonical ownership, plugin contracts, effect admission and all native
storage/history/schema checks remain unchanged. No new ADR or public port follows.
The earlier audit is evidence of the need, not proof of all writer coverage.

The first implementation retains only validated `LocalIdentity` and an exact
`(ScopedPermissionGrantRecord, canonical_event_sequence)` pair. The selected
physical owner owns a bounded private cache; logical scopes and raw handles are
never entries. Published entries and all pending read-scope candidates share one
64-entry, 16 MiB owner budget. Reservation never blocks: it evicts published
entries or declines a fill when other pending scopes exhaust capacity. Closing,
replacing or publishing a candidate releases its exact reservation, including
failed publication. This bounds retained DTO storage, not whole-process RSS or
caller-owned detached return values. Ordinary eviction causes a cold read.
Entries include exact
selected store/history/artifact/schema coordinates and full selector bytes.
Only completed physically read-only sessions or independent confirmation reads
publish candidates, after successful snapshot and transport cleanup. Writers may
consume matching committed entries after fresh same-snapshot head acquisition,
but never publish fills. This deliberately avoids transactional revision ABA
through writer rollback, savepoint rollback or an uncertain commit. Older snapshot
fills cannot replace a newer head for the same exact selector. Cache closure fences
publication and erases entries. Standalone unowned utilities remain uncached.
Installed native query functions and the compiled migration manifest are captured
once by the selected owner. A new logical session or closed acquisition reuses
those exact installed-artifact coordinates; it does not reread and checksum
migration files. This is owner-local immutable code metadata, not a global cache.

Ordinary session construction pins the actual already-admitted entry history for
that session. Its existing subsequent read/write admission checks therefore reject
a history replacement inside the session. The next new session may admit a new
history when its provider is intentionally unpinned. Ordinary identity/grant reuse
requires the session's successful snapshot, admitted writer, or owned phase marker;
an unguarded autocommit getter retains its original uncached single-statement read.
Settings uses the same eligibility proof and otherwise opens the session's admitted
read snapshot. No new SQL is introduced merely to check a local reuse marker.


The frozen derived schema is:

| Projection | Key | Value and protection |
| --- | --- | --- |
| `local_identity_fact_state` | singleton integer 1 | `revision`, integer 0 through 2^63-1; exactly one row, initialized by migration; runtime direct DML forbidden |
| `scoped_grant_fact_state` | exact caller_plugin_id, capability_name, risk_class, authority_scope_schema_id, authority_scope_digest | `revision` with the same integer bound; adapter-private fixed SHA-256 coordinate index where native key-size limits require it, plus exact full-coordinate comparison; retain deletion tombstones |
| `scoped_grant_invalid_state` | singleton integer 1 | `revision` with the same bound; increments on granted/revoked event insertion whose selector fields cannot be faithfully represented as five strings; runtime direct DML forbidden |

The head's native `coordinate_key` is an internal index, independent of the
existing grant-projection JSON hash. Use an unambiguous length-framed native
encoding of all five complete strings and the same SHA-256 expression for
trigger, backfill and lookup. PostgreSQL may use framed UTF-8; SQL Server may
use framed UTF-16LE; Oracle/MySQL retain their proven complete native string
encoding. These opaque hashes never cross a storage contract. The query validates
the five full exact strings and rejects collisions. No truncation, new selector
length rejection, or replication of Python JSON escaping follows. Compute the
head coordinate from the source fields even when the source projection's own
index digest is corrupt. Prefer a fixed expression; a required pure native hash
routine may be executable for lookup, without exposing mutating head routines.

All heads update transactionally with their source mutation. Overflow or a missing
required singleton aborts the mutation. Mutating trigger functions execute only with their
exact maintenance-owned authority; runtime cannot call them directly, widen table
or column grants, disable triggers or change schema. Existing schema/catalog
admission and forward-migration history cover these exact objects. Backfill creates
one grant head for each representable exact key in either the projection or its
canonical granted/revoked event history, without blessing inconsistent payloads.
Cold canonical decoders still reject projection/event disagreement. A source
UPDATE/DELETE requires the old exact grant head. On a new-key insertion, a missing
head plus prior matching projection/canonical history fails rather than recreating
a revision (ABA). The additional prior-history query runs only on an absent-head
branch, excluding the source row/event currently being inserted. An absent grant
head is never a warm negative-cache hit: the full reader must prove absence; any
existing source fact without its derived head fails closed. Missing/ambiguous head
rows cannot be interpreted as revision zero.

Identity dependencies are the actual canonical reader's complete candidate set:
all binding insert/update/delete; insertion of any local-identity event regardless
of source; old/new referenced principal and private-space branes; old/new bound
ownership relation or candidate private-owner relation; and every participant of
that bound/candidate relation, including changes that introduce/remove the exact
position-2 `space`/`brane` participant for the selected private space. Cover both
relation-first and participant-first insertion, relation type/key changes, old
values during deletion, and the phantom second owner. Referenced canonical event
rows are append-only; their insertion cannot change a previously valid positive
fact unless it is a local-identity event or a referenced mutable source changed.
Ordinary resource-ownership space participants at position 3 and unrelated plugin
records/settings do not invalidate this identity. Native set/compound triggers
must preserve this predicate for bulk operations, not only single-row services.

Grant dependencies include every projection insert/update/delete on both old and
new exact keys, and every matching canonical granted/revoked event insertion,
including wrong-source or malformed-payload facts that the full decoder rejects.
Valid five-string selectors update only their exact head. Other selector shapes
advance the protected invalid-event head rather than silently skip invalidation;
its value participates in every retained grant key. No ordinary unrelated plugin
or other exact grant key changes a cached grant's head.

Native query helpers expose fixed provider-owned parts:
`fact_revision_query_parts(*, identity=False, grant=None)` returns the existing
five-part closed SQL shape. Its fixed CTE names are `retention_identity_head`,
`retention_grant_head` and `retention_invalid_head`; roles are
`retention_identity` and `retention_grant`, with key `1` and no position. Output
aliases are `retention_identity_revision`, `retention_grant_revision`,
`retention_invalid_revision` and `retention_grant_<key>` for each full selector.
Grant bindings use the same `retention_grant_<key>` names. Identity is included
only when requested; grant state may be absent, but its invalid singleton cannot.
Each provider's `governance/permissions/fact_revisions.py` owns its static SQL.
`current_identity_query_parts` and native scoped-grant parts accept only bounded
known revision values from the private cache. Their SQL suppresses full canonical
payload branches exactly when the current protected heads match those values.
Missing heads still emit evidence that fails validation. The shared reader validates
head cardinality, integer bounds and full selectors before using any retained DTO;
a cold branch uses the existing canonical decoder. Current admission and mutable
operation/Job/frozen/retirement facts remain in the same actual snapshot. Closed
relevance and ordinary selected identity/grant readers use this same mechanism;
there is no second application cache or generic query language.

Acceptance is per observed scenario, not a guessed whole-run percentage: unchanged
warm boundaries select and decode zero identity/full-grant payloads; a relevant
committed change makes the next eligible read cold; unrelated plugin B mutations
cause zero rebuilds of A. Independently confirm exact grant/identity heads at the
existing effect/release boundaries. Cover second-process direct admitted DML,
projection-only mismatch, duplicate owners, same-timestamp revoke/regrant,
absence/delete/recreate, old snapshots and late fills, transaction/savepoint
rollback, uncertain commit, failed read cleanup, missing/duplicate heads, revision
overflow, restore and native ACL/catalog drift. Measure statement counts, returned
rows/bytes, native VM/CPU and trigger write overhead in the exact exercised
workflow. A read-only publication limit may leave cold writer-only paths; report
that fact rather than claim universal zero reconstruction. Planner/settings and
preparation-feed batching are separate subsequent slices.

### Additional callback and terminal phase evidence

The model execution and legacy model-Move fixtures passed 36 focused cases. A
forced collection trace identified an unclosed selected owner in the shared
SQLite profile test helper's `reopen`; registering that exact owner for test
cleanup removes the warning in the actual selected model scenario. The affected
production owner remains explicitly borrowed from the mounted generation.

Terminal commit, strict readback and compare-and-set classification now use
separate logical RunStorage phases. Five new real SQLite tests and the twelve
existing aggregate-terminal tests passed together (17 cases, 7.820 seconds).
They cover confirmed rollback after phase retirement, an uncertain rollback
witness before the phase factory yields, lost commit acknowledgement and lost
readback after a genuinely committed terminal transition. No uncertain result
is converted into a terminal success or a retry.

The older sequential model callback now accepts the same explicit storage and
phase-local ledger factory. Three new actual SQLite/model-provider cases, eight
existing callback cases and one selected-model case passed (12 cases, 17.069
seconds). At provider dispatch the logical owner had no phase and its selected
physical owner had zero active leases. All four intent/terminal fact phases
retired their repositories; a stale ledger cannot bind to a later native phase.
A committed model Move with missing terminal readback stays durably completed
but the callback reports uncertainty and refuses replay. This proves the model
slice, not the still-integrating complete classic sequential coordinator.

The remote-tool regression class passed eleven cases in its first run and its
two adapted acknowledgement-fault cases passed separately (6.677 seconds). The
OAuth credential-to-tool-to-model happy scenario also passed (16.876 seconds);
its broader failure and refresh cases remain under focused fixture/integration
review. These are disposable R&D checks, not all-engine application conformance
or release qualification.

PostgreSQL retained-head native proof passed on PostgreSQL 17.11 / psycopg 3.3.6:
seven focused cases cover exact grant keys/tombstones, long Unicode event keys,
identity candidate dependencies and ordinary position-3 isolation, missing heads,
hash collision, overflow, direct DML/routine denial, effective grant drift,
savepoint/full rollback, old snapshots, two independent writers, actual prior-schema
backfill and production native archive replacement with restored trigger authority.
The first five cases took 9.071 seconds and the two recovery cases 6.607 seconds.
Actual personal/managed catalog and archive profiles were independently derived
twice (two tests 6.731 seconds), with no normalization or guessed digests. All 22
preexisting PostgreSQL migration files remain byte-identical.

Evidence directories under `/private/var/folders/wk/6xxrr_7n3d9523zqxkz9trdr0000gn/T/`:
`brane-stage2-postgresql-evidence-viv_bxfu` (profiles),
`brane-stage2-postgresql-evidence-tbf5kvty` (writer/dependency cases), and
`brane-stage2-postgresql-evidence-59c5qx_8` (backfill/replacement). Each confirms
immutable captured source and removal of its disposable container/credentials.
The fixed PostgreSQL revision-query parts and selected-owner cache reference
are available; conditional canonical acquisition/cache publication are not yet
wired by this proof. These results establish native derived-head behavior, not
warm-cache performance or release qualification.

### Settings fact retention — frozen R&D contract

A disposable SQLite probe reproduced the existing planner bypass: cold settings
payload reads = 1, unchanged warm reads = 0, and reads after a committed
projection-only `PluginSettingsStore.upsert` = 0. The retained revision then
differed from the ordinary uncached reader. Typed upsert and admitted runtime
DML are independent of the canonical settings event; watching events alone does
not cover every source mutation. Generic settings APIs reject the reserved
plugin-settings coordinate, but that does not close the typed/raw writer paths.

The approved bounded correction uses the existing selected fact owner and new
forward migrations, preserving the verified identity/grant migration bytes.
No public port method, cache framework or new authority decision is introduced.

- `settings_fact_state` retains a revision in `0..2^63-1` for each physical
  settings lookup coordinate. SQLite/PostgreSQL use exact text
  `(scope_type, scope_id, setting_key)`; MySQL/Oracle/SQL Server use the existing
  `coordinate_key` domain/collation. The fixed plugin lookup is scope `plugin`,
  document `kernel.plugin_settings.document.v1`, and validated plugin ID.
- Backfill records every existing settings row at revision 0. Source INSERT,
  UPDATE and DELETE advance the corresponding head transactionally. UPDATE
  invalidates both OLD and NEW actual lookup keys; duplicate same-key bumps are
  conservative and need not have equal numeric deltas across engines. DELETE
  preserves a tombstone. Runtime cannot write head rows directly. Missing
  required state or overflow rejects the source mutation, never wraps a head.
- Cover every physical settings coordinate, including malformed/inconsistent
  raw rows. On hashed-coordinate engines a row aimed at plugin B's physical key
  can claim plugin A in its decoded fields; watching only the decoded ID would
  hide the decoder error behind B's retained absence. The physical key owns
  invalidation. No global settings epoch invalidates unrelated coordinates.
- Each current admitted snapshot acquires a narrow head plus source-presence
  proof. Head and source both absent denotes revision 0/absent. A present source
  with missing head is unavailable, not a cache hit or read-time repair. Existing
  tombstones retain their revision. No head is created by a read.
- Common private key `PluginSettingsFactKey(plugin_id)` retains exactly
  `PluginSettingsSnapshot | None` with a one-element revision tuple. It uses the
  existing selected owner, exact store/history/schema namespace, 64-entry/16 MiB
  envelope, detached values, readonly completion publication and late-fill
  rules. Changed or missing heads use the original decoder. Writable and failed
  observations publish nothing. Existing settings decoders remain authoritative
  for row structure; this change does not invent canonical settings-history
  validation that the current `get` does not perform.
- `PlannerConfigurationInputs` must stop bypassing the storage reader with
  cross-observation settings payloads. Within one coherent observation it may
  share the already-read setting. Every later boundary reaches the storage
  head check. Canonical events continue to drive schema/lifecycle dependencies;
  an event without a changed projection does not alter current `get` semantics.

Focused proof must cover warm payload-read elimination, an independent committed
writer, unrelated plugin B, absence/delete/recreate, key relocation/malformed
coordinates, rollback/savepoint, unknown completion, late fill and old snapshots.
Each native adapter also proves fresh/backfilled catalogs, runtime head-write
rejection and history/schema replacement or restore. Measure narrow-query rows,
bytes and relevant trigger work with counts. These are focused R&D checks; no
canonical release qualification or broad unchanged-head replay is authorized.

### Preparation-feed payload batching — focused R&D

The five preparation-change readers previously selected bounded event headers and
then selected each payload separately. A disposable actual SQLite measurement of
the suffix routine (current admission supplied; prior nonzero cursor verification
included) observed 3/34/514 reads for 1/32/512 relevant events. The same scenario
now observes 3/3/3 reads: cursor verification, bounded metadata, bounded payloads.
This is a suffix cost contract, not a new whole-operation or latency budget.

The payload query repeats the exact snapshot-bound range, event/source filter,
ordering and `max_events + 1` bound used by metadata. Its count and exact integer
sequences must match the metadata before decoding. It avoids an expanding `IN`
parameter list, including SQL Server's parameter limit at the admitted 4,096-event
maximum. Empty suffixes and metadata/count overflow issue no payload query;
cursor/history validation, strict JSON decoding and reset reasons are preserved.
SQLite/PostgreSQL preflight exact payload bytes. MySQL/Oracle/SQL Server retain
the existing character preflight and exact UTF-8 byte acceptance check: at most
4 Mi characters are fetched (at most 16 MiB UTF-8), and accepted payloads remain
bounded by 4 MiB UTF-8. This does not claim measured network transfer or native
buffer memory. Returned rows remain bounded by two rows per relevant event plus
the fixed cursor/admission work; payload contents are fetched once.

`tests.unit.substrate.storage.resources.test_preparation_reader` passed 7 tests
in 1.123s, including actual SQLite 1/32/512-event query counts and a public provider
scenario, plus all-five-reader synthetic bounds, sequence mismatch, strict JSON
and exact Unicode-byte boundary cases. Ruff and scoped `git diff --check` passed.
The separate historical SQLite preparation contract suite was attempted but all
12 cases stopped during fixture selection with `Selected storage artifact
changed`, before exercising the readers, while concurrent source edits were in
progress; this is not counted as conformance evidence. No selection check was
weakened. The four native owners have the shared portable actual-provider helper
`verify_native_preparation_batch` queued in their next already-required disposable
fixtures. Native SQL execution for the changed readers remains pending those runs.

The initial-challenge boundary fixtures now target the retained native owner:
the actual UOW `BEGIN IMMEDIATE` on the warmed handle waits behind a real writer,
and a lost close acknowledgement after native commit fences the owner while the
required strict readback returns the existing typed unknown outcome. A separately
owned reader proves the durable approval without replay. The faulted closer's
unconfirmed state stays asserted, while the injected native handle is actually
closed. `tests.integration.agents.runs.sequential.admission.test_challenge_transaction_boundaries`
passed all 5 cases in 1.872s. `tests.unit.agents.function_tools.test_run_storage`
passed all 10 cases in 1.763s, including an actual cross-thread callback-gate proof:
read checkout opens no resource while another thread holds the gate, same-thread
callback re-entry succeeds, and native cleanup finishes before gate exit. Scoped
Ruff and diff checks passed. These are focused R&D checks, not qualification.


### Shared retained acquisition review — focused R&D

Oracle and SQL Server now expose conditional identity and exact scoped-grant
query parts to the same selected-owner fact reader used by the other adapters.
The cold decoder still validates projection indexes, complete canonical event
payload, source, exact selector, and positive occurrence sequence. A matching
same-snapshot protected head suppresses payload roles; supplying both retained
facts and a payload is rejected. Revoked records retain their canonical status;
selector validation no longer calls the active-only `to_grant()` conversion.
Ordinary identity/grant readers use these helpers inside their existing coherent
read boundary. Session wrappers publish pending facts only after native cleanup.
Their entry admission now pins the constructed session to that admitted history,
including an otherwise unpinned ordinary provider. SQL Server configuration uses
the same owner and cleanup receipt, with settings as its only retained participant.

`python -m unittest tests.integration.relevance.performance.test_native_operation_parts -q`
passed **8 tests / 3.454 s** on all four installed native adapter decoders, using
actual canonical SQLite fixture rows. This includes active and revoked retained
facts, foreign selectors, invalid occurrence revisions, duplicate payloads,
recovery, frozen coordination and abandonment evidence. Log:
`/private/tmp/brane-native-operation-parts-retention.log`. Ruff passed the scoped
Oracle/SQL Server source files. These are decoder/composition checks; they do not
claim native SQL execution or a complete workflow performance result.

The common-reader review also corrected a recovery call that supplied a grant
head despite having no grant selector. Native selected-owner warm, mutation,
cleanup and history-switch checks are required separately. Adapter-owned
configuration and conversation participants share the same retained owner;
external authorities retain independent storage custody.


### PostgreSQL settings heads and retained readers: focused native result

The selected PostgreSQL owner now shares validated immutable identity, exact
grant and plugin-settings facts across ordinary conversation/configuration
sessions and closed phases. Every new observation still reads its protected
head; only a completed readonly native lifetime publishes detached candidates.
Ordinary sessions capture the actual admitted history, and configuration writers
mark their successfully checked transaction scope. The shared settings reader
owns an exact session snapshot when no guarded boundary already exists.

Forward `0024_settings_fact_state` protects each exact physical settings key,
backfills existing rows at zero, advances OLD/NEW keys transactionally and retains
delete tombstones. Runtime cannot mutate the head or invoke its security-definer
trigger function. Missing required heads and overflow reject source writes.
Forward `0025_exact_grant_fact_selectors` separately corrects duplicate raw JSON
selector handling before jsonb collapse. All preceding 23 migration files remain
byte-identical; the already verified 0024 file also remains unchanged.

On PostgreSQL 17.11 / psycopg 3.3.6, 14 disposable native cases passed with no
skips in 29.073 seconds: settings physical-key/absence/relocation/malformed-input
cases, privilege widening and direct-write denial, rollback/savepoint/old snapshot
and two independent writers, actual prior-schema backfill, native archive
replacement preserving heads/tombstones and trigger authority, preparation-feed
batching, selected retained-value lifecycle, duplicate grant selectors, and the
three existing exact current-operation/revocation/frozen-abandonment cases.
Conversation-to-configuration reads shared one owner: cold settings performed one
payload query plus one head query; unchanged warm settings performed zero payload
queries plus one head query. An unrelated plugin write preserved that warm result;
an independent projection write required decoding the new value. Distinct old
snapshots and late fills preserved current cache state. Ordinary identity/grant
reads likewise returned canonical payload rows cold and only head rows warm.

Commands were the disposable `run.py` launcher with
`test_settings_facts.PostgreSQLSettingsFactTests`,
`test_retained_values.PostgreSQLRetainedValueTests`, the exact duplicate-selector
method in `test_fact_revisions.PostgreSQLFactRevisionTests`, and
`test_native_operation_current.PostgreSQLCurrentOperationTests` (full module
prefixes are recorded in the artifact). Evidence:
`/private/var/folders/wk/6xxrr_7n3d9523zqxkz9trdr0000gn/T/brane-stage2-postgresql-evidence-1pwmbh8i`.
Actual personal/managed catalog and archive profiles were derived twice in two
independent fixtures (two tests, 6.489 seconds), then copied without normalization:
`brane-stage2-postgresql-evidence-lf0ptrp4` under the same evidence parent.
Both runs verified immutable captured source and deletion of the disposable
container and credentials. Current owned production files still match that native
capture. Scoped Ruff and whitespace checks pass. These are focused R&D facts,
not whole-indexing cost acceptance, all-engine qualification or release evidence.


### Retained fact implementation checkpoint — focused R&D

The common owner now shares typed retained facts across its ordinary facets, with
fresh native head acquisition on every new observation. Ordinary identity/grant
reads use one statement containing heads and conditional canonical payload parts.
The closed projection-operation acquisition includes those same parts beside its
existing current storage, Job, coordination and recovery facts. A matching head
suppresses the canonical payload query branches and decoder. A revoked grant is
still a valid typed fact; its permission meaning remains with the semantic owner.
Recovery acquisitions request no grant facts.

SQLite focused evidence at this checkpoint:

- The selected runtime path returns zero identity/grant payload rows and performs
  zero payload decodes on warm closed and ordinary reads. It also performs zero
  new immutable component/manifest constructions after the owner is warm.
- A mutation to exact grant B rebuilds neither retained grant A nor local identity.
  A second Python process directly updating A's projection advances its protected
  head and forces A's full canonical validation.
- Rolled-back writer observations publish no entries. Failed read cleanup leaves
  no pending publication. Independent confirmation and native read completion
  fences remain in force.
- Phantom private-owner insertion invalidates the identity; parent deletion and
  actual foreign-key cascade advance its head before a valid identity is reused.
  Ordinary resource ownership at participant position three does not invalidate it.
- Missing required heads, invalid-selector singleton loss, duplicate selector
  names, revision overflow, projection key moves, deletion tombstones, and actual
  prior-schema migration backfill have focused native SQLite coverage. A missing
  head with existing canonical history cannot restart at an earlier revision.
- Cache tests cover namespace changes, detached values, late old-snapshot fills,
  equal-head conflicts, shared candidate entry/byte limits, replacement, successful
  publication, failed publication and exact reservation release.

Commands run (R&D, not release qualification):

```text
.venv/bin/python -m unittest tests.integration.relevance.performance.test_operation_current.SQLiteProjectionCurrentTests tests.unit.substrate.storage.resources.test_fact_retention.FactRetentionTests tests.unit.substrate.storage.resources.test_sqlite_owner -q
```

This run passed 47 tests in 8.657 seconds. Two additional exact tests added after
that run passed in 1.169 seconds: `test_projection_key_move_and_delete_preserve_both_tombstone_heads`
and `test_real_prior_schema_backfill_and_missing_head_cannot_reset_revision`.
Ruff passed for the changed shared/SQLite production modules and operation tests.
The initial warm-test failure usefully exposed that the older fixture was an
explicit unowned SQLite utility; the retention tests now exercise actual
`select_core_storage` ownership and captured revision pins.

Other native adapters have their own disposable head, conditional-query and
selected-facet proofs, recorded by their owners. This checkpoint does not claim a
whole-workflow latency improvement, final trigger cost, complete integrated
rehearsal, or production/release qualification. Those measurements remain after
all native/settings/preparation slices settle.

### Settings and exact planner dependencies — focused SQLite result

The shared settings reader now retains typed snapshots through the selected
owner and the physical-coordinate head. A bare bound getter opens the exact
session's admitted read snapshot; an existing admitted phase, session snapshot
or checked writer is joined. A coherent native transaction alone is insufficient
because admission history must also be current. Same-phase reads use the
existing observation store, so two identical getters issue one head/presence
query; the next phase reacquires the head. Writers and failed snapshot closure
cannot publish a candidate. Configuration and conversation facets share the
same selected owner and retained namespace.

The SQLite forward migration is `0027_settings_fact_state.sql`. Focused real
SQLite checks cover cross-facet warm payload reuse, independent and unrelated
writers, absent rows, deletion/recreation, physical-key relocation, rollback and
savepoint rollback, older delayed publication, failed read closure, protected
runtime writes, missing state, forward backfill and overflow. An actual anchor
enrollment between session entry and a bare warm getter is rejected before the
settings head is read. Earlier unchanged snapshots do not authorize later
history. These are R&D checks, not release qualification.

Runtime permissions deny direct mutation of protected heads. A source row with
missing state fails closed. Arbitrary operator removal of an absent tombstone
cannot be distinguished from a never-created key without independent evidence;
that operation is outside the admitted runtime writer contract. Legitimate
maintenance and restoration change selected revision/history and retire the
owner/cache. Ordinary source deletion preserves the tombstone, and recreation
advances it.

The planner's former cross-observation `PlannerConfigurationInputs` payload
bypass has been removed. Its existing planning observation now shares exact
settings and activation inputs only during its live snapshot. Escaped or
foreign-thread reader callbacks fail before storage access. Sealed-provider and
embedding-provider readers request exact plugin IDs. Source/catalog validation
requests every discovered semantic-facet or domain-record declaring plugin,
because global record identity/role uniqueness and aggregate bounds are real
shared dependencies. Nondeclaring ordinary plugins are excluded; existing
cross-plugin catalog validation is preserved.

Actual Local Vector regressions prove unchanged selection uses one current
snapshot, exact plugin activation reads, no settings payload decode and no
repeat planner/model invocation. A projection-only typed settings update now
changes the next planner observation even without an invalidation event.

The final focused SQLite settings class ran 9 tests in 2.154 seconds, all passing.
The actual Local Vector planner group ran 7 tests in 12.420 seconds, all passing;
the separate projection-only mutation regression passed in 1.133 seconds.
The planner group also proves repeated catalog requests in one observation
share one exact activation read, ordinary nondeclaring plugin churn leaves the
catalog unchanged, and disabling a declaring plugin changes the next result.
Scoped Ruff and diff checks passed. All affected source files remain at or below
1,000 lines, and affected directories remain at or below 15 tracked entries.
The indexing measurement and complete disposable workflow remain separate
coordinated checks; this slice does not claim release qualification.


### SQLite history receipt lookup — unrelated-event work correction

The generic two-app diagnostic isolated repeated `SQLiteHistoryStore._heads`
work growing from 9,600 to 22,400 approximate VM instructions across 16 calls
when unrelated plugin writes increased. Actual SQLite 3.50.4 `EXPLAIN QUERY PLAN`
showed the latest-receipt join walking `events` in sequence order and probing the
receipt index for every event. An empty receipt set still scanned all events.

The lookup now starts from history receipts and resolves each source event's
sequence through its existing unique event-ID index. The cutoff, latest source
selection, anchor/transition duplicate checks, canonical initialization and
projection validation are unchanged. This adds no cache, index or migration.
Work can still depend on actual history receipts; it no longer depends on
unrelated events. The lookup intentionally does not filter a receipt's source
to a canonical event type, which would conceal an inconsistent projection.

The disposable actual-schema comparison warmed both statements and counted
every SQLite VM instruction through completion. With 0, 32 and then 4,096
additional unrelated events, the old statement used 488, 584 and 12,872 steps;
the corrected statement used 447 in every case. The original and corrected
plans and counts are retained in `/private/tmp/brane-sqlite-history-plan.log`.
A checked-in regression adds 4,096 unrelated events to both an initial store
and an enrolled/transitioned store, verifies current and historical-cutoff
results, and allows only 64 extra indexed-lookup instructions. The existing
projection corruption regression now also rejects a newer receipt whose source
is an unrelated event.

`.venv/bin/python -B -m unittest
tests.integration.substrate.restore.native.test_history.SQLiteStorageHistoryTests
tests.unit.substrate.storage.schema.test_current_maintenance -q` passed all
52 tests in 12.428 seconds. Scoped Ruff, formatting and diff checks passed.
The exact generic-app probe also passed: SQL counts were 117/119/119/119 and
approximate VM work 39,900/40,400/40,400/40,400 across 0/1/8/32 unrelated writes.
Its extra two statements are the bounded preparation-feed check. Concurrent
reuse changes removed `_heads` from that composed path, so the overall reduction
is not attributed solely to this query correction. That separate result is saved
in `/private/tmp/brane-generic-app-history-fixed.json`. This is focused R&D
evidence, not release qualification or a bound on arbitrary restore-history size.

Independent read-only review confirmed equivalence under unique event-ID and
sequence constraints: a missing source event produces NULL and is excluded just
as with the former inner join; cutoff/order and exact projection comparison are
preserved. It found no semantic counterexample. The measurement regression also
requires a positive VM callback count, so missing observation cannot pass as zero.

### Closed-query work audit — independent growth dimensions

Returned-row limits and warm payload suppression do not bound work inside a
joined statement. Oracle's first measured unrelated-event case exposed three
full event scans in storage admission despite zero warm identity/grant payload
rows. Indexed initialization/head selection and unique-ID payload probes reduced
acquisition buffers from the failing 103→271 to 93→103 after 512 unrelated
events, and confirmation from 106→274 to 98→109. That result addresses the
event dimension only.

The next frozen-source gate holds source A, its request, grant and selected
history fixed while adding 0, 32 and 512 canonical unresolved jobs for source B.
B keeps A's authority/corpus strings and differs in source plugin, so the test
requires the entire source coordinate. Each step observes both isolated
operation facts and the complete acquisition/confirmation statement after warmup:
semantic result, payload roles/bytes, native logical reads or SQLite VM steps,
and actual plan row-source work. B must not change A's frozen-source result;
A's own unresolved/abandonment transition must still change it. A bounded output
count or unchanged number of statements cannot pass the gate when B rows are
scanned.

Oracle's first actual gate failed: isolated operation buffers were 23/170/2,494;
complete acquisition 93/227/1,519 and confirmation 98/245/2,569. The plan showed
two frozen-source scans plus full coordination/job payload scans. Adding 512
unrelated branes and relations separately exposed full storage brane, relation
and participant scans. Evidence is the disposable
`/private/tmp/brane-frozen-oracle-work-r1.log` and its recorded plan artifact.
Correction and remeasurement remain with the native implementation owner.

SQLite and PostgreSQL already have an exact source-coordinate prefix in their
source/provider/generation index. The other three adapters currently have only
a lifecycle/job recovery index for this lookup; their unbounded native string
coordinates preclude a truncated scalar key. Where a plan confirms growth, the
minimal proposed adapter correction is a private full-coordinate key/index plus
the unchanged full comparisons, followed by unique-key payload probes. The
authorization digest includes additional fields and cannot replace source
equivalence. This introduces neither an application cache nor a global epoch.
Engine-specific plan/work proof is still required; Oracle evidence is not a
claim that every adapter has the same optimizer behavior. Receipt cardinality is
another independent dimension and is not covered by these unrelated-row gates.

### Intermediate indexing observation and reconciliation consolidation — R&D

The first complete SQLite indexing observation after retained facts is preserved
at `/private/tmp/brane-indexing-stage2-retained-facts.json`. It completed with a
valid meter, ten physical opens and ten closes over setup/action/teardown, zero
live connections at completion, and no open/close in the action window (peak
three). The observed embedding effect had no active storage context.

This was an intermediate result, not the performance closeout: action reads were
572 versus 509 in the earlier closed-acquisition observation. Approximate SQLite
VM work fell from 656,900 to 502,600. The additional observer makes elapsed time
unsuitable for a direct latency comparison. All 132 retained-fact acquisitions
returned zero identity/grant payload rows; component/manifest construction was
two during setup and zero during action. The sampled shared retained/candidate
peak was nine entries and 57,837 bytes, excluding caller-owned copies. Lifecycle
facts, settings heads, current admission and helper-created read scopes remained
material costs. The 61 observed semantic scopes were evidence for further
inspection, not a claim that all 61 were necessary consistency boundaries.

A separate warm SQLite query-work probe exposed a hidden scan: after adding 512
unrelated grant events, ordinary grant work grew from 629 to 4,213 VM instructions
and closed entry/confirmation work from 13,065 to 20,218 despite zero payload
rows. The failed artifact remains
`/private/tmp/brane-retained-sqlite-growth.json`. An adapter-local materialized
cold gate now drives the grant event branch through a fixed-order cross join;
an unchanged exact head prevents opening the event scan. The repeated probe
recorded ordinary grant 536→536, identity 528→528, current admission 2,062→2,057,
and closed entry/confirmation 12,779→12,764. The corrected artifact is
`/private/tmp/brane-retained-sqlite-growth-parts-after.json`. The regression uses
the real SQLite driver and counts VM instructions, not only returned rows.

The boundary review also found a correctness gap: generic storage read completion
does not confirm every semantic dependency read inside it. A second connection
changing a grant projection during storage confirmation was correctly invisible
to the generic storage-only receipt. Maintenance authorization now skips its
fresh release read only when the closed operation explicitly confirms the exact
same grant. Generic reads retain the semantic owner's fresh grant check. Actual
mutation, exact-versus-foreign grant confirmation and repeated same-phase getter
tests passed (three tests, 1.731 seconds). Repeated exact grant getters also share
the existing immutable phase observation; the next phase acquires a fresh head,
and writer reads do not use that memo.

Reconciliation now acquires active scopes, source/record catalogs, route identity,
coverage and initial authorization inputs in one coherent host read. The bounded
route predicate uses already captured typed values. That read closes before
provider metadata or planner code executes. Post-provider authorization and job
state remain fresh, and writer admission is unchanged. Existing callback-based
planning retains its callback boundary and subsequent drift check. Pure value
comparisons moved into the existing maintenance contracts module to keep the
planner within its structural limit.

Focused verification used an immutable disposable copy, avoiding concurrent
working-tree edits changing the selected artifact during fixture initialization:
`/private/tmp/brane-reconcile-rd-ngo811qp`, 6,840 source/fixture/plugin files,
manifest SHA-256 `714884dbe9845649654f1fe8e9a8ab9203ae7e2d50168103a9acddc8743abc68`.
The command used the repository virtualenv with that copy as working directory
and `PYTHONPATH`, and its captured plugin root:

```text
python -m unittest tests.integration.relevance.custody.test_selected_maintenance_planning.SQLiteSelectedMaintenancePlanningTests tests.integration.relevance.maintenance.test_service tests.integration.relevance.runtime.test_selected_planner.SQLiteSelectedPlannerTests.test_reconcile_reads_host_inputs_once_and_releases_native_leases_before_providers -q
```

All 27 tests passed in 14.334 seconds, with no skips. The new real selected-runtime
case proves one initial host phase, the same durable route/job, and zero active
physical leases at both actual metadata and planner handler entries. The other
cases preserve source mutation, history mismatch, permission, recovery and
maintenance transition behavior. Scoped Ruff passed. Evidence is
`/private/tmp/brane-reconcile-prefix-captured-final.log`. The earlier mutable-tree
artifact-admission failure and two stale fixture assumptions were preserved in
separate logs; no admission guard was weakened. A complete indexing remeasurement
after these corrections remains outstanding, as do the independent native work
gates recorded above. None of these results is release qualification.

### SQLite closed-query growth gates and anchor lookup — R&D

The same immutable SQLite source was probed through isolated operation facts,
actual warm closed entry and independent confirmation. Source B used the same
authority/corpus as A and differed only in plugin identity; all 512 B jobs were
created, acquired, opened and frozen through the real typed stores. At 0/32/512 B
jobs the three VM counts were `(1069,5924,6833)`, `(1070,5925,6834)` and
`(1070,5925,6834)`. Adding 32 and then 512 canonical unrelated brane/relation pairs
produced `(1070,5920,6824)` at both sizes. A's exact facts remained unchanged and
its frozen result remained absent. SQLite used the existing exact source-prefix
index and unique job/coordination payload lookups. No query change was justified
for those dimensions. Evidence: `/private/tmp/brane-sqlite-closed-work-before.json`
and its adjacent log. This is physical-work evidence for these dimensions, not a
general complexity proof from the names of available indexes.

An independent fixture then published real canonical history transitions using
its operator writer and admitted each new exact history. At 32→512 transitions,
current admission grew 4,163→5,603 VM instructions, closed entry 8,880→10,320,
and confirmation 9,826→11,266. The bounded anchor cardinality check had no index
on its `kind='anchor'` predicate, so proving there was no second anchor visited
all prior history receipts. The earlier zero-transition result has fewer required
history graph roles and is not the steady-shape comparison.

Forward SQLite migration `0028_history_anchor_lookup.sql` adds only a partial
index of receipt IDs where `kind='anchor'`. The same bounded count and ambiguity
validation remain. No previous migration, canonical record, cache or public
contract changes. After applying the real migration, 32→512 transitions stayed
constant at 4,065 / 8,783 / 9,729 VM instructions for admission / entry /
confirmation. The failed and corrected artifacts are
`/private/tmp/brane-sqlite-receipt-work-before.json` and
`/private/tmp/brane-sqlite-receipt-work-after.json`.

The new actual-history VM regression plus existing anchor provenance, exact
transition projection and orphan receipt cases passed: four tests in 4.026 seconds.
Ruff and scoped diff checks passed. This used the previous passing disposable
source plus the exact new migration/test files, at
`/private/tmp/brane-sqlite-receipt-rd-n_hao5pd`, manifest SHA-256
`e26911355909ab8a5af4363e052035676a569b66d8ef7b6fdac1afa5230e3f1d` (6,841 files).
The command selected `SQLiteAdmissionWorkTests` from
`tests.integration.relevance.performance.test_operation_current` and the three
named SQLite history cases; its log is
`/private/tmp/brane-sqlite-receipt-regression.log`. Full operator/historical receipt
enumeration remains proportional to actual retained history and is outside this
ordinary-current-read result. Whole-index remeasurement remains deferred until
the other meaningful slices settle.

### Direct OAuth invocation lifetime and uncertain writer — R&D

The ordinary typed OAuth invocation previously retained its native session for
the whole attempt, including refresh, plugin execution and protected HTTP. It now
retains only the selected provider and admitted history. Each journal read or
atomic command opens and closes its own short session. Exact participants,
current history, authority checks, acknowledged dispatch and response admission
remain required. An uncertain writer latches the attempt unavailable for further
commands; closing or reopening storage is not evidence for replay or settlement.

Nine exact integration cases passed in 108.361 seconds using immutable source
`/private/tmp/brane-oauth-lifetime-evidence-9qjkfsc0`, manifest SHA-256
`e8b0d0653c61a45694d460e3a241dd4402b49e3fd4b353f36177bc07af99c9c8`.
The seven `TypedOAuthSourceTests` cases cover ordinary invocation, refresh, raw
and normalized credential reflection, missing raw response admission, lost
dispatch acknowledgement, and uncertain-writer retirement. The two
`PluginMcpOAuthTests` cases cover explicit registration choice and the complete
plugin ceremony. Instrumentation observes the real plugin handler, vault and
socket-send entry points: ordinary invocation and refresh have zero active
physical leases at every observed effect. The uncertain-writer case performs the
real durable dispatch marker before injecting acknowledgement uncertainty,
proves no credential read/request/recovery settlement, and rejects use of the
retired logical owner before checkout.

The fixture now closes replaced runtimes and creates a fresh admitted runtime
after each disposable database template restoration. Reusing a mounted runtime
whose prior test stopped and closed its selected owner was invalid. The final
captured run emitted zero ResourceWarnings after forced collection; the source
manifest was unchanged. Exact selectors and outcomes are in `test.log` and
`result.json` beside that capture. Scoped Ruff and diff checks passed. Native
OAuth transports and release qualification were not run.

### Retained-fact publication budget — R&D

A competing-thread regression exposed a gap between releasing the pending
candidate budget and acquiring the cache publication lock. Another reader could
reserve the entire budget while the first candidate still awaited publication.
Pending-to-cache accounting now transfers under one owner lock, and the cache
takes the already detached candidate without cloning its payload again. The
existing 64-entry / 16 MiB cache-plus-pending budget is unchanged.

The new test fails against the prior implementation and passes after correction.
`.venv/bin/python -m unittest
tests.unit.substrate.storage.resources.test_fact_retention -q` passed all 16 cases
in 2.712 seconds; after removing the redundant transfer copy, the seven
`FactRetentionTests` passed again in 0.002 seconds. These include close/late fill,
old snapshot ordering, conflicting same-revision values, writer exclusion and
exact budget release. This corrects shared owner accounting; it changes no
adapter query, plugin contract or invalidation dependency.

The independent transfer review also identified interruption before acquiring the
publication lock. Candidate reservation ownership now remains with the scope
until that lock is acquired; an interrupted wait releases it through scope
cleanup. The final 17-case module passed in 2.108 seconds, including the new
interruption regression. Independent review found no further issue in the
transfer's lock, budget, conflict and closure paths.

### Scheduler observation contract and reproduced cost — R&D

Before scheduler changes, the actual `ScheduledTasks` service was measured with
one current future task, zero active occurrences and 0/32/512 earlier revisions
of that same task. Every revision was published through its real canonical
writer. An idle `reconcile` plus `claim_due` executes 46 reads and commits two
empty writer transactions at each size; SQLite work grows from 10,500 through
12,000 to 33,600 VM instructions. No calendar callback is allowed in this idle
scenario. Instrumentation is valid, with 10 actual opens/10 closes and zero live
handles across the complete disposable fixture. Evidence is
`/private/tmp/brane-scheduler-cost-before.json` and its adjacent log, using the
immutable OAuth capture identified above. No scheduler optimization is claimed.

The frozen correction contract is: idle work uses zero writer transactions and
zero calendar/provider calls; one current future task with increasing old
revisions or terminal occurrences has bounded native work; only due tasks and
current active occurrences require full typed reconstruction. Candidate
enumeration must still detect missing or rewound projections. Every claim and
settlement retains its exact writer comparison, captured history, current
definition, capacity, restart/no-replay and conversation-deletion checks.
Inspection pages remain bounded by the existing 100-task/occurrence limits and
must share or batch unchanged facts within their one coherent observation.
Any protected current-state index requires complete canonical writer, rollback,
backfill and native recovery coverage across the five adapters before acceptance.

### Conversation worker polling ownership — R&D

The actual three-turn contextual fixture could not admit its foreground turn:
four independent idle worker consumers occupied both selected root slots and
both FIFO waiters. Captured call sites identified only
`claim_next_turn` consumers, with no leaked lease or confirmation failure.
Increasing the resource cap would conceal redundant observations.

The existing worker now owns one serialized queue observation and its idle wait.
It releases that polling lock before executing a claimed turn, retaining four
independent execution consumers. A coalesced wake or the existing poll deadline
admits another observation; stop/update holds are checked again after lock
acquisition. Idle waiting owns no native lease and is not an active claim.
The new idle sharing test and six existing update-pause/shutdown/cancellation
tests pass: `WorkerUpdatePauseTests`, seven cases in 0.171 seconds. Real
concurrency and three-turn context verification remain pending at this entry.

Exact receipt-index regression selection (repository virtualenv, captured source
as working directory and `PYTHONPATH`):

```text
python -m unittest tests.integration.relevance.performance.test_operation_current.SQLiteAdmissionWorkTests tests.integration.substrate.restore.native.test_history.SQLiteStorageHistoryTests.test_enrollment_requires_complete_canonical_provenance tests.integration.substrate.restore.native.test_history.SQLiteStorageHistoryTests.test_transition_requires_exact_backup_and_current_projection tests.integration.substrate.restore.native.test_history.SQLiteStorageHistoryTests.test_orphan_projection_cannot_be_treated_as_initial_history -q
```

### Context consumer cost slice — frozen R&D question

Governing Accepted ADR-095's 2026-10-25 amendment, ADR-097's exact Profile-bound
compaction selection, ADR-138's current selection amendments, and ADR-175 keep
strategy with the selected plugin, source custody/publication with Core, and
persistence in the selected store. This slice changes neither coverage meaning,
summary disclosure, source-deletion invalidation nor model/compactor authority.
No authority outcome may be retained between actual callback/effect boundaries.

The initial observations are deliberately separate:

1. Run the existing real Basic conversation worker's three-turn registered-provider
   compaction scenario. Count physical/logical leases, SQL/native work, exact
   original body reads and bytes, generation lookup reads, and consumer-currentness
   acquisitions inside each context preparation. Record zero active host leases at
   actual model/compactor handler entry where no callback-owned read is active.
   Existing output, summary count, inherited lineage and effect counts must match.
2. Hold one valid reusable generation and its exact source/target/compactor/Profile
   bindings constant while adding 0/32/512 canonical noneligible operations in the
   same conversation. Measure lookup work and maximum simultaneously active leases;
   a bounded adjacency page is not evidence of bounded total history work.
3. Distinguish necessary source validation/byte consumption from duplicate reads:
   deferred history currently computes metadata by reading original bytes, while
   later rendering reopens the same exact body. Measure those reads separately
   before choosing a metadata or operation-local loading correction.

The first implementation ceiling is explicit session injection and bounded
source acquisition within an existing semantic read/publication boundary:
no nested reconstruction session, no per-getter independent owner, no provider
callback under a retained database lease. Any current-generation projection must
first demonstrate its exact canonical writer/invalidation coverage and query
shape; an arbitrary latest-row shortcut cannot replace coverage compatibility.
Numerical statement/VM budgets will use the measured scenario, not a guessed
percentage. Scheduler is a separate owner workstream. These context observations
and any resulting corrections are not yet completed or qualified.

The frozen internal acquisition is
`ConversationMetadataStore.read_context_operation_candidates(conversation_id,
model_target, compaction_provider_id, compaction_revision, profile_revision,
before_sequence=None, limit=100)`. Basic and Agent/Router preparation are its
existing consumers. It returns canonical started-event DTOs, with exact complete
model/config/Profile coordinates selected before a descending 1..100 event page.
Source and actor are never filters. A matching candidate still requires one
unambiguous started fact, canonical operation ownership and relation, publication,
unit/coverage evidence and current original bodies. Older compatible generations
remain eligible through strict sequence paging. Nonmatching historical graphs are
outside this acquisition's dependency set; ordinary reuse is not a global
conversation-corruption audit. This follows ADR-095's selected source custody and
coverage requirement, without a new authority or public plugin contract.

SQLite's private forward 0029 index covers all eight exact binding components and
sequence on started events. The acceptance budget for 0/32/512 nonmatching
operations is one candidate page and unchanged selected-proof read count/native
work, one simultaneous logical lease, and one summary-body load per selected
summary within the coherent generation read. All five adapters must implement the
same acquisition and prove native indexed work before this slice is complete.

R&D results for that bounded slice:

- The original warm lookup at 0/32/512 nonmatching operations executed
  111/239/2,164 reads, approximately 37,500/95,400/14,909,400 VM instructions,
  and two simultaneous logical leases. Injecting the already-owned snapshot
  removed the nested lease but left the historical read expansion intact.
- Exact candidate selection, operation-ID graph lookup, and reuse of the summary
  body already validated in that snapshot now execute 92 reads at every size,
  with one simultaneous logical lease. The final native work observation is
  29,450 VM for the initial cold observation and 23,920/23,920 at 32/512; its
  progress interval is 10. Four physical opens/four closes, zero final live
  connections. This fixture's source callback validates a deterministic supplied
  source; it does not replace the separate real-provider rehearsal.
- A second physical-work defect remained after SQL count became constant:
  ownership candidates scanned all participants targeting the conversation before
  filtering the `resource` role, adding 4,800 VM at 512 versus 32. A target-first
  join alone did not fix it. The partial resource-role participant index in new
  SQLite 0029 plus that exact access path removes this growth while retaining
  candidate ambiguity and full canonical graph validation. Existing migration
  bytes were not changed.
- Final work capture: `/private/tmp/brane-context-candidates-r4-8_q7lbad`,
  source-manifest SHA-256
  `46050e785d65e9947d8e7ef40205d2f631b44bff161484ab010f8019b8a323a2`;
  `/private/tmp/brane-context-candidate-r4-work.json` is the valid observation.
  The 13 journal scenarios in the preceding exact source capture passed in
  4.168 s; an additional missing-nullable-field candidate regression passed, and
  the 64-operation SQLite read/VM bound regression passed in 1.945 s. They cover
  selected versus unrelated corrupt graphs, wrong source, a competing start
  outside the selected bindings, nullable coordinates/cursors, older compatible
  coverage paging, rollback, deletion and inherited summary lineage.
- The actual registered Basic three-turn compaction flow passed after the worker
  idle-claim correction and again after the candidate/readback changes (40.546 s),
  preserving its five provider calls and three published/used generations.
  This is not whole-product queue-capacity qualification. All four remote adapter
  methods and private exact-coordinate indexes exist. PostgreSQL and MySQL now
  pass the focused native gate below; SQL Server remains pending.

Native candidate acquisition R&D, separately from whole-context cost:

- PostgreSQL 17.11: two independently created catalogs agree; six exact native
  cases pass in 15.877 s, including nullable/cursor bindings, matching malformed
  or wrong-source candidates, unrelated versus matching corrupt graphs, older
  compatible paging, and 0/32/512 unrelated canonical operations. Candidate work
  is 2/12/4 shared buffers. At 0 and 512, the actual plan uses
  `events_context_operation_binding` and removes no rows by residual filters.
  At 32, the planner chooses an existing event-type index and filters 32 rows;
  the evidence therefore demonstrates bounded work at the larger sample, not an
  invariant plan or identical work at every size. Receipt
  `/private/tmp/brane-context-pg-evidence-g15h0jm7/result.json` records unchanged
  source/task hashes, container and credential removal, and successful tests.
- MySQL 8.4: six equivalent native cases pass in 65.458 s with no skips;
  two independent actual catalogs agree. The actual candidate query uses exactly
  2 session handler reads at each size, returning the same one candidate. The
  first native catalog attempt correctly rejected the unlisted generated column;
  the correction admits only `events.context_operation_key` as a stored generated
  column. Failure evidence is retained at
  `/private/tmp/brane-context-mysql-r1-catalog-failure.log`; success is
  `/private/tmp/brane-context-mysql-native.log`. Both task containers were verified
  absent after cleanup. Frozen source manifest SHA-256 is
  `27611c8b468652b1efef691b30b7f77832dcfc580c157cc48b5ea5b4f6ee4df6`.
- Oracle 26: five focused context cases pass, including the additional full
  long-Unicode and positive-nullable binding case. The first parse costs 1,809
  logical reads; subsequent observations cost 2 at 0/32 unrelated operations and
  3–4 at 512, returning one candidate. Two fresh native catalogs through 0028
  agree. Adding the context column invalidated the `scoped_fact_touch` dependent
  grant trigger; its exact recompile now belongs to that same DDL unit. Evidence:
  `/private/tmp/brane-source-context-work-r5.log` and immutable source
  `/private/tmp/brane-heads-oracle-source-3ugvayf7`. All five context selectors
  pass; the separate source route/writer work case in the same eight-case batch
  fails its cost bound and is owned separately. No whole-batch pass is claimed.
  Native fixture cleanup completed. PostgreSQL/MySQL's six proved cases predate
  the new long-key edge case; that one case is queued in their next fixtures.
- `test_native_journal.NativeContextWorkContract.test_native_candidate_work`
  retains the exercised work probe; its function AST matches the temporary
  observer. It measures the exact candidate statement, while still checking
  the complete selected generation result. It does not claim bounded physical
  work for every remaining native selected-proof query. SQL and bind contents
  are not emitted. SQL Server gates and new-schema restore evidence remain
  open; no release qualification or compatibility-lock regeneration occurred.

The separate body observer still found 12 original-body reads of two unique
objects in the second preparation, and 18 reads of four objects in the third.
The preceding deferred source selections read those same 2/4 bodies once each
to derive their text metadata. The observation stores counts/byte totals only:
`/private/tmp/brane-context-body-observation.json`. Rendering, summary-fit checks,
summary execution and publication must be separated from fresh authority/source
currentness before removing this work.

An operation-local cache keyed only by object ID/history is not yet justified.
All five object schemas reject UPDATE, but reference pruning can DELETE an object
and a later INSERT can reuse the ID. The native SQLite adversary committed a
different same-length JSON payload under that ID after pruning: reference
metadata stayed equal, while the existing full body read correctly rejected the
hash mismatch. `/private/tmp/brane-context-body-immutability.json` records that
content-free result. Reuse across fresh snapshots therefore requires a protected
object-incarnation/head proof, or another demonstrated equivalent; source
existence, deletion and release authority checks must remain fresh. No body cache
was introduced by this slice.

### Ordinary typed OAuth — measured boundary ledger and frozen first correction

R&D measurement uses the actual ordinary typed capability entry point and the
same entry point with an expired, refreshable credential. Setup/sign-in and final
verification are separate windows. DNS/TLS/vault effects use the existing
controlled fixture; this is not remote-provider latency evidence. The immutable
source capture is `/private/tmp/brane-oauth-lifetime-evidence-9qjkfsc0/source`,
with manifest SHA-256
`e8b0d0653c61a45694d460e3a241dd4402b49e3fd4b353f36177bc07af99c9c8`.
The capture's `oauth-cost.json`, `oauth-cost.log` and
`oauth-cost-verification.json` record the result and unchanged source check.

The SQLite observer was installed before fixture construction and tracked live
handles across windows. It reports no observer error and a valid complete run;
the full fixture opened and closed 66 native handles, ending at zero. It records
statement categories and code callsites, never SQL text, parameters, credentials
or response data. SELECT/WITH counts are executed statement observations, not
physical disk reads. VM steps are approximate; timing includes instrumentation.
Returned rows/bytes and physical I/O were not measured by this probe. Independent
correctness tests already check zero active leases at actual effects; that
separate Python profile observer was not combined with this profiler.

| Action window | Ordinary | Refresh before ordinary dispatch |
| --- | ---: | ---: |
| SELECT + WITH | 3,676 | 3,783 |
| Logical lease acquisitions | 258 | 284 |
| Actual opens / closes | 0 / 0 | 1 / 1 |
| Native live start / end / peak | 3 / 3 / 3 | 3 / 3 / 4 |
| BEGIN / COMMIT / ROLLBACK | 373 / 3 / 370 | 402 / 8 / 394 |
| Approximate VM steps | 4,221,000 | 7,973,400 |

Both actions invoke direct-resource `require_current` exactly 35 times. The
following entries are callsite counts, not permission to remove a boundary:

| Existing entry family | Calls per action | Meaning to preserve |
| --- | ---: | --- |
| Before/after refresh eligibility | 2 | Initial authority and post-refresh currency |
| Reserve, dispatch, settlement writer callbacks | 3 | Actual writer/CAS authority |
| Private resource-context construction | 1 | Live owner/context admission |
| Provider endpoint/dispatch calls and nested endpoint property | 3 | Provider entry and local endpoint guards |
| Initial DNS before/after, address digest, post-dispatch check | 4 | DNS and acknowledged marker custody |
| Send entry, immediately before wire send, after response | 3 | Exact one-use dispatch and response boundaries |
| Two DNS pin rechecks, each before/after | 4 | DNS drift around connection acquisition |
| Address consumption | 1 | Exact acknowledged one-use address |
| Token/bearer helpers and vault before/after | 6 | Credential release and vault currentness |
| Response receipt and raw bearer admission | 3 | Raw response custody/reflection guard |
| Provider raw-response admission | 1 | Exact captured response identity |
| Host normalized admission and bearer helper | 3 | Normalized response/reflection guard |
| Successful-settlement precheck | 1 | Current success evidence before the writer |

The dominant defect is already inside each check. Ordinary authorization is
materialized 36 times (37 with refresh), costing 2,346 reads and 144 leases
(2,413/148 with refresh). One materialization repeats five four-query graph
batches, six activation reads, three connection gets, and overlapping
registration/selection publication and historical-parent joins. Across ordinary
dispatch, graph batches alone account for 1,000 reads. These are bounded current
graph acquisitions, not complete authorization-history replay. The already
closed refresh operation itself adds 40 reads and 22 acquisitions; the remaining
67-read difference is one additional ordinary authorization materialization.
Nested phase totals are inclusive and must not be added together.

The first correction retains all 35 freshness entries. One closed ordinary
resource acquisition will read the exact selected storage/history, ceremony,
source/registration/choice, activation, ordinary grant and resource-invocation
facts. Existing pure decoders and application joins consume that same typed
observation; nested helpers must not independently reopen storage or reacquire
unchanged facts. Writers consume facts from their exact native writer and retain
precommit confirmation and uncertain-outcome behavior. Only immutable selectors
may survive the phase. Independent read completion remains distinct from the
owning acquisition, and no physical lease may cross provider, DNS, vault or wire
effects. Public plugin context signatures and provider-independent authority
semantics remain unchanged.

Acceptance for this slice is structural before a percentage: each dependency
family is acquired once per coherent boundary (plus its justified independent
confirmation), with a separately recorded cold selector lookup. Native adapters
may use existing bounded stages where their query planner requires it; stages
must not duplicate getter-driven acquisition or expand with unrelated history.
Whole ordinary/refresh measurements must report statement, acquisition, native
work and actual effect-entry lease counts, preserving all original outcomes.
Focused adversarial cases cover revocation/selection/default drift, malformed or
missing canonical/projection evidence, changed history, writer uncertainty and
cleanup. An unrelated-history growth probe must distinguish bounded returned
rows from bounded native work. Pure nested guard consolidation is a subsequent
measured step, not an assumed source of savings in this first correction.

Cross-boundary raw-fact retention is explicitly not admitted by this slice.
Current ceremony and registration revisions do not cover all mutable graph and
source witnesses. Existing `InputRecordDecoder` requires freshly acquired,
byte-identical rows; an event ID, ceremony revision or global mutation clock is
not a complete replacement. A later retained OAuth fact requires its own exact
physical dependency matrix, missing/overflow/rollback behavior and all-five
writer coverage before production use. Completion of this first acquisition
slice alone does not close that remaining retention question.

### Notification attention batch — focused R&D correction

The actual selected SQLite endpoint, with one retained selected owner, exposed
52 full notification-readiness validations for one 50-item attention batch.
At 50 and 512 total notices it issued 216 reads in either case, but approximate
VM work grew from 95,500 to 232,300. The fixed 50-row inbox page issued 13 reads
and grew from 11,900 to 14,700 VM steps. Each operation used one logical lease;
the disposable workflow ended with zero live handles. This is repeated
acquisition and history work, not a physical-connection leak.

ADR-169 already assigns attention lifecycle to `NotificationService`. Its
bounded batch operation now obtains and validates its own page, applies existing
canonical per-item projection checks, and validates the final page/counts before
returning. The application still validates request shape before opening storage.
No caller supplies a trusted page, disables validation, or retains the witness
across transactions. Both read and dismiss use this same existing owner. The
public HTTP result and monotonic cutoff/cursor behavior are unchanged.

The exact two readiness validations replace the 50 duplicate single-item checks;
the already validated page replaces 50 duplicate item lookups. The same selected
workflow now issues 116 reads at both sizes, with 82,200 and 87,600 approximate
VM steps respectively. The page itself is unchanged. Full readiness scans are
still present at entry/final validation, so bounded historical work is **not**
claimed. Removing them requires an exact writer-derived witness and corruption
coverage, not trusting projection counters without proof.

The post-change full meter artifact is
`/private/tmp/brane-notification-cost-after.json`. The original tool output and
`/private/tmp/brane-notification-cost-before-summary.json` preserve the initial
numeric evidence; the initial full meter file was inadvertently overwritten by
the first post-change run and is not available. The latter summary is explicitly
labelled as transcribed tool evidence, not a preserved full acquisition ledger.

Focused verification: all 19 `SQLiteInboxTests` in
`tests.integration.substrate.status.test_selected_notifications` passed in
9.534 seconds, including exact entry/final validation for both commands and
rollback of the entire batch after final validation fails. The direct kernel
scope/actor case and the HTTP bounded-cutoff/cursor case passed together in
0.307 seconds. Existing missing identity, corrupt projection, foreign history,
pagination and mid-batch failure checks remain active. Scoped Ruff passes.
No native-engine execution or release qualification was run for this batch.

### Consumer cost inventory — remaining proof, 2026-10-31

The ownership inventory above is not the plan's full consumer-performance exit
gate. This audit found the following concrete remaining work:

| Consumer | Current evidence | Remaining cost proof or correction |
| --- | --- | --- |
| OAuth | Actual handler dispatch releases leases; full ordinary/refresh ledger is a separate active investigation | Source/current graph acquisition, successive rotations and uncertain-effect recovery must be measured; identity/grant/settings heads do not prove arbitrary OAuth graph bytes |
| Conversation list/history/submit/queue | Selected lifetimes and complete real CLI/HTTP effect scenarios pass | Active queue/history growth and foreground/background shared-capacity budget remain separate from zero-lease dispatch; four idle pollers exposed root/waiter saturation |
| Context/compaction | Explicit phase ownership is implemented | The frozen context slice above measures reusable-generation history scans, repeated original body reads and nested reconstruction |
| Memory | Mounted-provider injection removes demonstrated extra selections; real two-lane workflow closes all fixture owners | Recall/materialization, forgetting/tombstones and revectorization growth still need complete cost ledgers |
| Scheduler | Shared selected owner exists | Idle writer acquisition and whole-history schedule/occurrence reconstruction were found; a separate measured correction is active |
| MCP/Profile preparation | Saved tool groups share exact catalog/readiness observations; existing two-tool tests retain expiry and revocation fences | Measure complete options/resolve/preparation at 1/32 tools from one catalog and two catalogs. `_binding_observation` currently repeats the canonical observation read already done by `observation` |
| Notifications/status | Attention batch correction above; producer failure remains independent | Index completion still loads all Job-correlated events to find one terminal fact; inbox readiness still scans historical counts; status and background-work complete cost rows remain open |
| Relevance | Selected worker, retained facts and independent native-work dimensions have focused evidence | Finish native source/job/object/history axes and the chosen query/index strategy; statement counts alone do not close this row |
| Plugin apps/providers | Public unfamiliar-app and replacement-provider conformance are separate active fixtures | Preserve workflow cost and cross-owner isolation results per engine; shared helper conformance does not establish all app workloads |
| Startup/configuration/inspection/recovery | Ownership/teardown and focused native lifecycle proofs exist | Separate cold/recovery budgets and affected Shell request-ownership audit remain unverified by this inventory |

At this checkpoint the **complete consumer-cost row** is unverified for each of
SQLite, PostgreSQL, MySQL, Oracle and SQL Server unless a later exact workflow
ledger closes it. This does not erase the narrower passing conformance results
elsewhere in this document. The notification baseline and SQL Server warm grant
branch are demonstrated cost failures with bounded corrections under test;
neither an unavailable native fixture nor another engine's result is a pass.
The final workflow-by-engine matrix must distinguish those narrower proofs from
complete workflow closure and the later disposable concurrent rehearsal.

### SQL Server warm grant branch — actual plan correction

The retained disposable fixture held 512 unrelated canonical grant events.
Although warm returned payload roles were empty, the actual closed query plan
scanned 519 event rows and evaluated the grant JSON predicate before a late
head filter discarded the result. Acquisition/confirmation cost was 333/350
logical reads and 63/47 ms session CPU in that sample. A first correlated
dynamic `TOP (0)` candidate failed: SQL Server still initialized its blocking
sort and scanned those events. That candidate was removed.

The current candidate correlates `OUTER APPLY TOP (1)` directly with the
operation-grant semantic key and the same fresh head predicate. In the actual
warm plans the canonical event index scan and RID lookup both executed zero
times, returning/reading zero rows. Closed acquisition/confirmation measured
241/258 logical reads and 0/15 ms CPU. Cold canonical payload and detached-result
parity passed. This preserves exact field comparisons and latest canonical
sequence; it changes no authority decision or cache invalidation rule.

Evidence is in the existing immutable capture
`/private/tmp/brane-stage2-sqlserver-capture-p47bj2c6/evidence/`:
`closed-query-plan.json`, failed `closed-query-plan-overlay1.json`, and passing
`closed-query-plan-overlay2.json`. The overlay identity and replaced function
bindings are explicit in each diagnostic. Runtime SQL and values stayed in
memory; saved plans contain operator identities and numeric counters only.
Temporary SHOWPLAN permission was revoked and verified before normal admitted
reads were retried. This is diagnostic overlay evidence; the fresh-source
retained 0/512 regression and new source-B frozen Job/object growth gate remain
pending. The old disposable fixtures can be retired after evidence preservation.

Oracle's separate optimizer limit is also explicit. Six correlated payload
APPLY families made first admission fail after 20.046 seconds with DPY-4011;
the prior single-event-APPLY control completed in 0.141 seconds with eight
rows. Before its next implementation the owner froze a two-statement ordinary
admission budget and three-statement closed acquisition/confirmation budgets:
two storage statements plus one for the other owners, in the same existing
coherent snapshot. The scalar locator set is capped at 64 role/key/position
records; one UNION ALL payload statement performs exact family PK lookups.
No per-row query, extra physical lease, larger memory allowance, or warm
identity/grant payload is admitted. The Oracle implementation and native proof
are separately owned and not yet recorded as passing here.

### Outstanding request accounting — frozen bounded correction

The bounded correction is implemented and independently reviewed. The original
one-vacant-root scenario failed before the change; all 31 focused connection
owner tests then passed in 0.035 seconds. Five new deterministic tests hold older
FIFO tickets after wakeup without holding the condition lock, covering one and
two vacant roots, a vacant confirmation slot, no overtaking, the total request
limit, expiry, and shutdown cleanup. Ruff passed. This is focused R&D evidence;
it does not qualify the larger foreground/background concurrency profile.

Before implementation, the owner approved changing the initial literal waiting
queue bounds into equivalent total outstanding-request bounds: at most four
ordinary root chains, of which at most two are active, and at most two independent
confirmation requests, of which at most one is active. Physical ownership stays
at five, the two-second deadline stays fixed, nested-read reservations are
unchanged, and nonblocking callers cannot pass an older FIFO ticket.

The motivating handoff has one active root and two older queued roots while the
second root slot is vacant. A new fourth total request should be allowed to wait
behind those tickets. Under the original strict two-waiter bound it was rejected
despite the vacant slot. The correction permits a transient third waiter offset
by that free active slot; it does not admit a fifth total ordinary request or
increase physical capacity. Confirmation uses the same accounting principle.
If both root slots become vacant before queued threads reacquire, all four
outstanding requests may transiently be queued; likewise two confirmation
requests may be queued while its single active slot is vacant. The total bound,
not another literal waiter bound, governs every handoff.
This is a declared change to transient queue accounting, not a claim that the
old implementation violated its original literal waiter limit.

Required focused evidence is a deterministic vacant-slot/older-ticket handoff,
FIFO and nonblocking ordering, timeout/cancellation cleanup, unchanged nested
and confirmation reservations, and actual four-caller progress. A larger
whole-product concurrency envelope remains a separate measured decision:
four Agent Session workers, four pending-input lanes, four scheduler lanes,
their polling owners, relevance maintenance, hardware-sized HTTP lanes and
optional channel hosts cannot be reduced to the initial two-workflow scenario.
Excess request admission must remain explicit pre-effect backpressure; this
correction does not authorize retrying uncertain or acknowledged effects.

### Product concurrency profile — frozen before capacity experiment

The original four-outstanding limit is insufficient for the supported four
Agent Session worker chains plus one foreground inspection. An immutable
two-case replay reproduced 14 immediate admission-busy results and HTTP 503:
two active roots were a foreground token-usage read and a turn-completion
writer; two queued roots were best-effort notification read/publication. A
fifth completion, its failure-report attempt, subsequent polling and a
foreground read were rejected. The longest observed held lease was 360 ms;
all controlled model waits had zero same-thread leases and every owner drained.
This is genuine bounded-queue saturation, separate from the earlier vacancy
accounting fix and from the test's 10-second deadline. Evidence remains in
`/private/tmp/brane-queue-consumers-rd-gcnj3756/worker-diagnostic-prefix.json`
and its companion log; the source manifest was verified unchanged before and
after the diagnostic. The isolated overlap case passed with zero busy results,
which does not erase the reproduced burst failure.

Before changing production code, freeze a representative ordinary outstanding
limit of **18**: four Agent Session workers, four pending-input lanes, four
scheduler lanes, one relevance maintenance lane, three foreground HTTP lanes,
and the pending-input/scheduler polling owners. This is a bounded representative
product profile, not a promise to admit arbitrary HTTP/plugin fan-out. Keep at
most two active ordinary roots, one reserved readonly nested lease per root,
one active confirmation and at most two outstanding confirmation requests:
the physical cap remains five. Ordinary waiting is normally at most 16 when
both roots are active, transiently 17 or 18 when one or both slots are vacant.
The two-second deadline, FIFO order, no overtaking by nonblocking calls,
thread affinity, cancellation and exact shutdown accounting remain unchanged.

First replay the same frozen failing pair with only this numeric capacity
overlay and retain both results. Production adoption requires successful
progress with observed admission tails below two seconds, focused queue and
cleanup regressions, and a coordinated 18-request burst proving physical and
outstanding caps. Excess demand remains explicit pre-effect backpressure;
this change never authorizes replay of acknowledged or uncertain effects.

The capacity-only frozen replay passed both cases in 7.866 seconds with zero
admission-busy results, a 169.7 ms maximum reservation wait, zero same-thread
leases at every controlled model wait, and all owners drained. The source
manifest remained `8c0590e432edb065fc8c633197a8c75bf49aa390c47bcee348082f804e8edb26`;
the sole `_reserve` overlay is
`682f4ba8fd85f946c61194d4166c3e63f9b7f64bedd0a560bb7a53ded0ab5249`.
Evidence is `worker-diagnostic-capacity18.json` and its log beside the preserved
failing replay. The adopted production method matches that overlay byte for
byte. All 31 focused connection-owner tests passed in 0.038 seconds with the
new default, including 17/18 queued vacancy cases, FIFO/nonblocking, expiry,
cancellation, confirmation and close behavior.

A coordinated actual composed SQLite burst then held two roots with their
nested readers and a confirmation (five native connections), queued 16 ordinary
requests, and rejected the nineteenth. After release, all 18 completed; the
queued work mixed eight coherent reads with eight canonical event writes.
Every write was read back, the measured tail was 116.9 ms, native handles never
exceeded five, and shutdown retained zero handles. This one focused case passed
in 0.341 seconds; `/private/tmp/brane-capacity18-sqlite-mixed-burst.json` preserves
its numeric result. Ruff and scoped diff checks passed. This establishes the
bounded resource mechanism and the reproduced worker workload; it does not
qualify all 18 real product services running together on every native engine.

### OAuth supplied permission facts — app admission seam, 2026-10-31 R&D

The existing revalidation → envelope → preflight → admission chain now accepts
one explicit private `PermissionAdmissionObservation`. It only lends raw active
ordinary-grant records from reader-issued `ResourcePhaseFacts` in the exact
readonly storage observation. The wrapper verifies the selected provider,
runtime publication, home, history, publication cursor, caller and capability,
and validates the original acquisition witness both when constructed and used.
It cannot establish a new witness after an intervening write, outlive the phase,
or trigger fallback selection when its required runtime/provider is absent.
Routing and `PermissionBroker` still make their ordinary decisions from those
records; no permission outcome is cached.

Two new rejection/forwarding cases and four existing prepared-invocation cases
passed (6 tests, 2.435 seconds). The final readonly/original-witness tightening
passed the two rejection cases again. The pure typed-default connection join
also preserves active type/plugin/digest, complete settings-schema and required
and allowed secret-reference validation from the existing default resolver;
four direct-admission/pure-validator tests passed in 0.002 seconds, including
seven invalid default variants. Ruff and scoped diff checks passed. These
isolated checks do not yet establish positive reader issuance, expired/foreign
phase behavior, or complete OAuth workflow cost: the actual acquired SQLite
ordinary-flow integration remains with the OAuth acquisition owner.

The subsequent actual typed OAuth action supplied reader-issued facts and
completed with one resource send and zero leases at observed effect boundaries.
Its wrapper rejected another provider, home, runtime, caller, capability and
thread, and every captured wrapper rejected use after its phase closed. The
ordinary broker was observed making decisions after supplied-fact construction.
A separate actual callback caught the native rejection of a mutable-PRAGMA
attempt; constructing a wrapper afterward still rejected the changed original
witness, with zero resource sends. This preserves the existing `provider_failed`
classification rather than inventing a new public outcome. The positive case
passed in the initial two-case run; the final denied-attempt case passed alone
in 5.287 seconds. Initial failures were test assumptions (the native guard
already blocks the mutation, and the existing result is `provider_failed`), not
a justification to bypass that guard. Complete OAuth cost is still separate.

### Index completion event loading — bounded R&D correction

The completed-index notice previously loaded every event correlated to its Job
or Run, then selected the one terminal Job transition in Python. A real promoted
Job with 0/32/512 additional same-Job progress events decoded 3/35/515 event
payloads. The failing baseline and full numeric meter report are preserved at
`/private/tmp/brane-index-notification-before.json`.

The same application owner now uses the existing exact-type/Job event reader
with a limit of three. The Job state machine allows at most two transitions;
observing a third fails closed. The original source, Job identity,
RUNNING-to-COMPLETED and unique-terminal checks remain. No receipt contract,
notification authority, effect retry or database-specific application query was
added. The corrected scenario decodes 2/2/2 payloads and preserves the exact
notice source key. Duplicate terminal evidence suppresses publication while the
already completed Job remains completed.

All four index-completion tests passed in 3.039 seconds. The corrected full
report is `/private/tmp/brane-index-notification-after.json`; both meter reports
are valid with zero final live handles. Each observed completion still executes
13 read statements. Approximate SQLite VM work at 512 progress events fell from
26,800 to 10,500; the cold zero-progress sample was 11,200 in both runs. This
proves bounded event materialization, not complete history-independent native
query work or all-engine qualification. Full notification readiness scans,
other completion receipt reuse and whole-workflow cost remain separate gaps.

### PostgreSQL public behavior and bounded query work — 2026-10-31 R&D

Actual PostgreSQL 17.11 / psycopg 3.3.6 disposable runs used the cached image
`sha256:b0f9560a2de083e2cc7382e75f808c7381a32852a7ec49117deedb300e552b24`,
one CPU, 512 MiB memory and data tmpfs, a 300-second test deadline, immutable
source captures, and temporary private credentials. Each named artifact is under
`/private/var/folders/wk/6xxrr_7n3d9523zqxkz9trdr0000gn/T/` and includes its exact
source hashes, selectors, output and cleanup result. These are focused R&D
receipts, not release qualification or whole-project completion.

- `brane-pg-generic-apps-evidence-p85ni3ox`: all six actual public generic
  application cases passed in 22.079 seconds. The added PostgreSQL routing class
  uses one explicitly retained selected owner, actual installation/schema
  preparation, and the unchanged common behavioral contract. It covers the two
  unfamiliar applications, colliding declarations, foreign scopes and retired
  views, raw mutation, absence/settings authority, concurrency and CRUD/version
  behavior. Command: `.venv/bin/python -B /private/tmp/brane-pg-generic-apps/run.py
  tests.integration.domain_records.test_selected_tool_service.PostgreSQLGenericApplicationTests`.
- `brane-pg-memory-current-evidence-u3rmvlid`: the two installed Memory cases
  passed. The capture contains exactly the external Memory `plugin.json` and its
  nine declared runtime artifacts, with hashes verified, and uses
  `BRANESPACE_MEMORY_PLUGIN_SOURCE` pointing only to that capture. Actual retain,
  recall, remount, forget and authority refusal were exercised. The same run's
  separate new work test failed, so its aggregate receipt correctly remains
  failed. Command: `.venv/bin/python -B /private/tmp/brane-pg-memory-current/run.py
  tests.integration.memory.provider_database.test_selected_actual_plugin.PostgreSQLInstalledMemoryTests
  tests.integration.substrate.restore.postgresql.test_retained_values.PostgreSQLCurrentWorkTests`.
- `brane-pg-current-callbacks-evidence-g27r9_t5`: all four public Memory callback
  cases and four public Relevance callback cases passed. These verify transaction
  composition, rollback, retained-view/thread/lifetime fencing, late authority
  loss, and disable/runtime-stop behavior. The separate work test still failed;
  the combined nine-test run lasted 28.928 seconds. Exact selectors are retained
  in its `result.json` and the launcher command is recorded in
  `/private/tmp/brane-pg-current-callbacks-native.log`.

The work test measures the real closed acquisition and independent confirmation.
An additional `EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)` executes the exact read in
the same snapshot; that instrumentation is separate from application dispatch
counts. Artifacts retain numeric counters and whitelisted plan node/index names,
not SQL, parameters or payloads. Executed tuple visits sum visited/filtered rows
over plan nodes and loops; they are not unique database rows. The frozen growth
allowances remain 32 logical buffers and 64 executed tuple visits per read, with
zero spill, at unrelated source rows 0/32/512 and real canonical history
transitions 32/512. This is a bounded-prefix comparison, not a constant-work claim
for an arbitrarily large genuinely new suffix.

Three distinct query defects were measured and corrected without adding a cache,
index, migration, or new query port:

1. Source predicates used `->>` while the existing expression indexes use `#>>`.
   Aligning the equivalent expression removed JSON filtering of unrelated source
   coordination rows. At 32 other-source rows, acquisition/confirmation buffers
   fell from 201/204 to 99/102.
2. Hydration still hashed every coordination row before selecting the requested
   Job. Exact-ID CTEs now restrict durable Job and abandonment hydration before
   the role joins. The independent same-source frozen search remains complete,
   including its ambiguity bound. The shared canonical decoders are unchanged.
3. Confirmation's runtime-change existence probe scanned the entire event prefix
   even when its cursor equalled the current head. One same-statement head now
   supplies both the existing head evidence and the exact `(cursor, head]`
   interval; equality proves the interval empty. Cursor/history validation and
   the runtime predicate are unchanged. The test also commits an unrelated event
   between acquisition and confirmation at both history sizes.

The preserved failures are `u3rmvlid`, `g27r9_t5`,
`brane-pg-current-work-final-evidence-mhqfp6vr` (history confirmation 99→250
buffers; 618→1,578 tuple visits), and
`brane-pg-current-work-final-evidence-ca3g7sw_` (a missing `actor_id` in the new
test event setup, plus the independently diagnosed retrieval failure below).
Every native failure retained successful frozen-source and container/credential
cleanup checks; none was labelled a passing receipt.

Final artifact `brane-pg-current-work-final-evidence-ig8fll6s` passed all three
selected cases in 66.988 seconds, no skips, with all hash/cleanup checks true:

| Axis | Acquisition buffers / tuple visits | Confirmation buffers / tuple visits |
| --- | --- | --- |
| Other-source rows 0 | 68 / 511 | 70 / 513 |
| Other-source rows 32 | 68 / 511 | 70 / 513 |
| Other-source rows 512 | 71 / 511 | 73 / 513 |
| History transitions 32 | 88 / 544 | 90 / 546 |
| History transitions 512 | 115 / 545 | 118 / 547 |

The intervening-event cases also remain within the frozen allowances and spill
zero. Exact final command:

```sh
.venv/bin/python -B /private/tmp/brane-pg-current-work-final/run.py \
  tests.integration.substrate.restore.postgresql.test_retained_values.PostgreSQLCurrentWorkTests \
  tests.integration.relevance.runtime.test_selected_retrieval.PostgreSQLSelectedRetrievalTests.test_query_uses_fresh_sessions_reuses_transport_and_releases_leases_before_dispatch \
  tests.integration.relevance.runtime.test_selected_retrieval.PostgreSQLSelectedRetrievalTests.test_maintenance_revocation_between_transactions_blocks_further_reads
```

### Relevance query logical custody correction — same R&D slice

The real canonical-revocation test initially returned unavailable before its
first provider database callback. Content-free exception-site tracing found the
concrete composition defect: `query/invocations.py` entered both query-grant and
local-maintenance read scopes around the whole provider invocation, while
`persistence/query_reads.py` retained a physical session in each scope. Those
occupied the root and its child across dispatch; constructing the query source
reader requested a third ordinary lease. The resource owner correctly refused
it. The earlier static inventory had missed this live path.

`RelevanceQueryStorageReads.scope()` now retains only logical single-use,
thread and failure custody. Every coherent observation opens and closes an
actual selected session; native transport reuse stays with `ConnectionOwner`.
There is no retained authorization answer. Failed observations poison the active
invocation, wrong-thread and nested observations fail before another borrow, and
later explicitly requested recovery still opens its own independent observation.

The replacement actual-retrieval test verifies fresh session identities, reuse
of actual native objects, revoked old connection facades, and zero active
reservations immediately after successful membrane pre-handler validation and
before handler dispatch. The final PostgreSQL case also reaches the first real
query callback, revokes the canonical maintenance grant, then returns 503 with
no second successful callback or results. Six focused SQLite cases passed in
9.935 seconds. Fixing the test fixture's discarded selected-owner reference then
gave a clean four-custody-case rerun in 1.927 seconds. The PostgreSQL three-case
result above includes the actual retrieval/lifetime and revocation cases; other
engine routing remains a separate gate owned by the common-contract runner.

Independent read-only reviews found no semantic counterexample in either
PostgreSQL predicate rewrite or the logical read-scope lifecycle. The native
operation parts suite passed eight tests in 3.429 seconds. Ruff, formatting and
scoped diff checks passed; no directory or source-file size limit was raised.

#### First ordinary OAuth closed-read correction: measured result, not completion

The first slice replaces ordinary readonly helper acquisition with one selected
observation of storage admission, current ceremony/graph, exact source parents,
activation facts, default connection, direct invocation, recipient denial, and
ordinary permission records. Policy and source joins consume those facts inside
the phase; the exact captured provider performs a separate fresh confirmation.
Only immutable selectors survive. All 35 currentness calls remain. The three
writer callbacks still use their existing fresh checks, and disconnect completion
still uses its existing exact dispatch/intention proof. These are recorded
remaining work, not a second intended permanent path.

Frozen R&D source: `/private/tmp/brane-oauth-closed-evidence-qlo561e0/source`,
8,054 files, manifest SHA-256
`c3c4c612a146df87615abb3f01a37d89fc5e74cfaaba355b5149a16fbb9063e5`.
The action-separated `oauth-cost.json` is valid, has no observer errors, and its
source verification passed. Both real SQLite typed actions succeeded, dispatched
once, and retained their expected binding/pointer behavior. Complete fixture
lifetime: 68 native opens, 68 closes, zero remaining live handles. No private
payloads, SQL text, bind values, credentials, or provider responses were logged.

| Action | Baseline reads → first slice | Lease acquisitions | Approximate SQLite VM steps | Instrumented elapsed |
| --- | --- | --- | --- | --- |
| Ordinary typed OAuth | 3,676 → 679 | 258 → 96 | 4,221,000 → 6,543,600 | 25.071s → 23.499s |
| Typed OAuth with refresh | 3,783 → 727 | 284 → 120 | 7,973,400 → 11,041,900 | 33.463s → 32.343s |

The ordinary action lazily opened one additional retained confirmation handle
and closed none during the action (peak 4); refresh opened two and closed one
(peak 5). All were retired during fixture cleanup. Independent effect-entry
observations in the ordinary correctness scenario still found zero active
leases. The cost collector and effect-entry profiler were deliberately separate
observations, because both own profiling instrumentation.

This is **not a passing performance result**: native VM work increased and elapsed
cost barely changed. A further content-free component diagnostic on the same
source found 66 closed acquisitions in the ordinary action: ceremony decoding and
graph validation consumed 11.786s, source input decoding 0.813s, activation decoding
0.034s, and all 95 projection reads 3.959s with approximately 6,323,100 VM steps.
Query composition itself took 0.006s. These nested costs must not be summed as
independent totals. The dominant repeated materialization is now directly
attributed; reducing SQL count alone is insufficient.

Remaining scoped obligations are explicit:

- The three ordinary writers still account for 334 reads and 21 lease acquisitions
  in total. Their fixed append/readback and supplied authority must be bound to
  the same actual phase without legitimizing intervening callback writes.
- The existing exact ordinary permission inventory executes once per acquisition
  but still contributes three reads per selected active key in this fixture, and
  its canonical candidate query still needs a measured unrelated-history gate.
- Complete ceremony/graph reconstruction is repeated across acquisition and
  independent confirmation. None of the existing identity, grant, or settings
  heads proves arbitrary OAuth graph/canonical bytes. A retained decoded result
  cannot be justified by ceremony revision alone.
- Real native execution and work evidence for the new query composition remain
  pending on PostgreSQL, Oracle, MySQL, and SQL Server. Portable composition and
  selector tests establish neither native planner behavior nor native budgets.

Focused correctness evidence: the ordinary actual-effect scenario passed;
`failure-regressions.py` in this capture passed five reflection/missing-admission/
lost-acknowledgement/unknown-writer cases in 41.322s with zero ResourceWarnings.
The query/decoder tests and PostgreSQL owned-snapshot uncertainty tests passed
20 cases locally. The latter now exercise propagation of the actual owning UOW
into the fixed PostgreSQL read snapshot, so a caught rollback-unknown cannot
leave the handle eligible for reuse. Subsequent source adds an explicit combined
cold-acquisition row cap; it does not change successful fixture results or the
reported frozen measurements.

#### Ordinary OAuth exact-row materialization reuse and native-clock follow-up

The next bounded slice retains one pure ceremony materialization, at most 4MiB,
owned by the direct invocation. Every acquisition still supplies fresh raw SQL
rows. The key includes all consumed columns, exact scalar types, row order and
multiplicity; unsupported/oversized values take the ordinary decoder. Returned
DTO backing is detached and receives the new storage observation. No permission,
runtime, deadline, credential or dispatch decision is retained.

Frozen source `/private/tmp/brane-oauth-closed-evidence-eulwk13g/source` contains
8,065 files; manifest SHA-256
`9901ca8fc0f39e53ce017507e9343faaade03d45aa59b8d7ac49949ad1363030`.
The action-separated collector is valid, with no observer errors and unchanged
captured source. Complete lifetime remains 68 opens / 68 closes / live 0.

| Action | Reads / acquisitions | Approximate SQLite VM steps | Instrumented elapsed, previous → memo |
| --- | --- | --- | --- |
| Ordinary typed OAuth | 679 / 96 | 6,543,800 | 23.499s → 12.701s |
| Typed OAuth with refresh | 727 / 120 | 11,042,200 | 32.343s → 22.228s |

Ordinary 66 resource acquisitions perform one ceremony materialization (0.174s);
refresh 68 resource acquisitions perform two (0.334s). The refresh owner's other
23 materializations remain separate work. SQL/native work has not decreased in
this slice; its benefit is measured pure decoding, not a payload-read reduction.
An actual SQLite regression mutates the authorization brane type through a
separate native writer after the first warmed gate, without appending an event.
The next acquisition decodes again and rejects before any resource send (5.402s).
The bounded independent code review found no material B-slice defect; it does
not establish native query parity or completion of remaining writer work.
The same frozen B source subsequently passed seven supplied-permission,
reflection, missing-admission, lost-acknowledgement and unknown-writer regressions
in 56.985s, with zero skips and zero ResourceWarnings. Its source manifest remained
unchanged after the run.

A subsequent native-only candidate uses the existing protected global mutation
clocks on MySQL, Oracle and SQL Server. Static inspection found all 28 consumed
table families covered, and exact generated guard definitions matched the final
migration inventory. The candidate audits the current restricted runtime profile
inside each readonly snapshot, captures its clock (plus Oracle commit SCN), and
detaches the candidate before exposing DTOs and retains at most one 4MiB
full-resource entry only after successful phase completion. That entry replaces
the raw-row memo rather than adding another
retention budget. Every warm boundary still acquires fresh storage admission,
captured-history/schema/runtime-cursor evidence and an independent confirmation;
local native mutation witnesses remain unchanged. Global-clock changes trigger
ordinary full acquisition. Conservative invalidation by unrelated writes remains
a cost concern, not grounds to retain an authorization decision.

SQLite's connection-local `data_version` cannot key owner-wide reuse across
released handles, and PostgreSQL's existing witness is transaction-local. Both
retain the exact-fresh-row fallback. No new writer protocol or persisted head is
introduced. The native candidate is implemented but **not yet verified across all
three native adapters**.
Its one inherited test is
`SelectedRefreshContract.test_resource_facts_warm_clock_committed_change_and_raw_graph`:
aborted phase cannot publish and consumer DTO mutation cannot alter its private
candidate; cold entry/confirmation read payload twice;
unchanged native clock reads payload zero times; a committed ordinary grant
revocation invalidates; raw graph corruption without a new event rejects.
The final actual SQLite fallback version passed in 5.865s; thirteen focused
query/decoder/native-clock helper tests passed locally. Native catalog audit
overhead and native work remain measured
obligations even when OAuth payload reads disappear.

The first native attempts are preserved as failures, not counted as conformance.
MySQL capture `1793407126844735000` and its code-only diagnostic isolated
error 1267 to the new direct-resource JSON selector; its JSON type/value
expressions now use the adapter's explicit binary collation. The next MySQL
attempt passed that statement and exposed the same zero-permission result as
Oracle capture `3p8axk8e`. Both revealed an existing ordinary-filter defect:
the MySQL/Oracle/SQLServer permission readers assigned the return of the void
`require_non_empty` validator into their filter, replacing valid selectors with
`None`. All three now validate and retain the original value. A focused portable
regression checks full Unicode selectors and invalid-before-native rejection;
the real native case remains the required positive proof. The expected aborted
phase now uses its exact private exception, preventing an unrelated storage
failure from satisfying that assertion. The independent C review found no
concrete stale-fact or publication defect.

Oracle's corrected native C case subsequently passed in frozen source
`iyjgvec5`, alongside one installed-Memory lifecycle case (2 tests / 74.829s).
The strict aborted-phase, returned-DTO mutation, first active permission,
cold 2 / warm 0 payload acquisition, revocation 2 / warm 0 and raw-graph rejection
assertions all passed. Source verification and fixture/container cleanup
completed; that launcher did not separately capture a Docker OOM flag.
This establishes the Oracle storage reuse semantics, not a complete ordinary
OAuth latency/native-work budget.

MySQL's corrected replay `1793407865547638000` reached the body assertions but
failed cleanup: DROP DATABASE lost its connection with error 2013 and the owned
4GiB container exited 137 with OOMKilled=true. It already reused the previously
twice-derived exact schema profile and performed one fixture initialization,
with no catalog-profile derivations in this run. It is not a passing resource
gate. One authorized diagnostic preserves that source and envelope, adding only
content-free phase/row-count timestamps and owned-container RSS/cgroup evidence;
there is no memory increase or broad repeat. The authorized diagnostic in
`brane-oauth-mysql-resource-1793408396889085000` passed the exact case and fixture
cleanup in 29.088s, with no phase-observer error and unchanged frozen source.
The owned cgroup peak was 3,334,258,688 bytes under the fixed 4GiB limit; the final
pre-removal inspect reported Running=true, OOMKilled=false, ExitCode=0. This is
not a post-stop exit-code observation. The streaming RSS parser failed, so
per-phase server RSS and the earlier OOM cause remain unknown. No further replay
was performed. In this small fixture, cold full resource acquisitions took
83–86ms and warm clock/admission acquisitions took 11–13ms, including instrumentation;
these are not full typed-action latency or native-I/O budgets. SQLServer's
one-case proof remains pending after a Windows fixture-import correction moved
the unchanged native SQL helper out of the unrelated HTTP application test module.

### Scheduler idle observation and current-event projection (2026-10-31, R&D)

The real idle `reconcile()` + `claim_due()` baseline performed46reads and2commits
at0/32/512 prior schedule revisions; approximate SQLite VM work was
10,500/12,000/33,600. The corrected SQLite observation performs10reads and
zero commits at all three sizes, with12,200approximate VM steps at each size.
The private current-event projection is maintained by native event-insert
triggers, indexed by selection coordinates, and protected from ordinary direct
DML. It records the latest canonical sequence, not payload revision, and is
joined with mutable projections before due/active selection and limits. Existing
canonical payload, brane, reference, definition and ownership checks still run
for selected work. Missing current heads cannot silently recreate prior history.

Idle polling now selects due tasks before expensive reconstruction. It does not
perform a global integrity audit of future tasks: explicit inspection/edit still
validates them, and due admission rejects foreign or stale facts before effects.
This bounded read behavior was reviewed against ADR-172. Both prior tests that
expected immediate rejection of unrelated future tasks now assert idle no-op,
inspection rejection and rejection once the task becomes due. Historical active
occurrence references remain validated before exclusion. Empty startup recovery
also observes first and opens a writer only for actual outstanding occurrences.

Evidence: `/private/tmp/brane-scheduler-heads-rd-betbtag4/cost.json`, source
manifest`f8dc172675d30f5b890542e89c8396725d9a86823907930dceef1e26c392a9fe`.
The final three SQLite scheduling classes passed40tests in16.232s, zero skips,
from immutable`/private/tmp/brane-scheduler-heads-rd-ikldvjk2/source`, manifest
`25718f961dc26ffe5cb494be8713a73bea86858526e0538c801090f9a5a97992`, verified
unchanged. Command: `.venv/bin/python /private/tmp/brane-scheduler-focused.py`.
Seven native schema adversaries passed in0.016s with
`.venv/bin/python -m unittest -v tests.unit.substrate.storage.schema.test_schedule_current`.
They cover sequence-based backfill, wrong-authority candidate retention,
rollback/savepoints, out-of-order imports, runtime protection, missing heads,
malformed key values and indexed active selection with terminal history.
Ruff passed the affected source/test files. Four native adapter signatures have
the same due-selection contract; their private head implementations and native
proof remain in progress. This is not all-adapter or release qualification.

### Oracle native ANN quality and bounded updates — user-directed v7

The user's direction replaced the optional internal journal/checkpoint gate
with an ordinary native VECTOR/ANN check. The earlier v6 outcome remains
incomplete observation before quality; it is not evidence that Oracle lacks ANN.
No internal observer, private journal requirement, manual refresh, or recipe
tuning was used in v7.

The frozen task contract is captured in
`/private/tmp/brane-oracle-slots-v7-zdm0v5k1/frozen-contract.md`, SHA-256
`8e5c34d5eb1f1876c0535899f21b2a955224850a5fe9084a14079078d3f6b9f6`.
That artifact also retains the exact launcher, source hashes and native result.
Command: `.venv/bin/python -B /private/tmp/brane-oracle-slots-v6/run.py`.
The task-directory name is historical; the captured launcher label and output
identify v7. Native Oracle 23.26.3.0.0 / python-oracledb 26.0.1 ran in one fresh
cached-image container with 4 GiB memory, two CPUs, 1 GiB shared memory and an
explicitly verified 128 MiB native vector pool. The original five-second query,
120-second index-build and 300-second ready-fixture deadlines remained unchanged.

Two HNSW indexes were built once per size using neighbors 16, efConstruction 64,
target 95, parallel 1 and ONLINE. Native approximate queries used efSearch 64
and top 20. At each of N = 256 and N = 4,096, the fixture checked initial quality,
then a 32-source replacement, tombstone and restoration. Before every promotion,
the active slot still returned its original eligible identities and bytes while
the private standby held the exact changed page. Ordinary committed native DML
maintained the indexes; the initial corpus was not rebuilt per page. Historical
32,768 and unpublished 192 artifacts remained outside serving tables.

Both cases passed: 168 queries each, all individual and repetition-mean recall
1.0, 20 unique eligible results and exact returned payload bytes (at most 1,280).
Maximum inclusive query time was 0.0902 seconds at N = 256 and 0.0107 seconds at
N = 4,096. Both-index build time was 2.687 / 1.935 seconds; exact native object
retirement took 0.320 / 0.334 seconds. Private row counts were N, N−32 and N for
the three mutations, while active counts remained unchanged until promotion.
All original and added immutable bytes were verified: 33,280 / 37,120 artifact
rows. Total native workload elapsed 8.635 seconds. Source hashes, native close,
own-container removal and private credential deletion all passed;
`fixture-result.json` has `receipt_valid=true` and `native-result.json` has
`status=passed_bounded_quality_and_updates`.

The first v7 capture, `/private/tmp/brane-oracle-slots-v7-3w1zdok9`, is preserved:
both indexes built, but the first ANN read returned ORA-01466 before quality.
The correction explicitly settled prior validation SELECTs before beginning
each fresh read-only transaction, and settled the build boundary. It added no
quality retry loop or recipe substitution. Five local cleanup/deadline tests
and Ruff passed before the corrected capture.

This establishes native approximate-query quality, ordinary DML visibility,
slot isolation and custody for the specified bounded cases. It does not claim
full-corpus churn, internal graph-work bounds, all-scale performance, production
callback integration, migration/restore conformance, or release qualification.


### Direct v1 inheritance and bounded APPLY completion foundation

R&D, 2026-10-31. The owner-approved ADR-161/175 amendment now governs direct
replacement of unreleased v1 `seed_vectors` with `inherit_base`; no compatibility
alias or new public version is retained. `ProjectionBaseInheritance` is an inert,
validated exact target/operation/base/count receipt. The controller checks its
captured coordinates once and delegates live journal/base/source custody to the
adapter, avoiding a second identical SQL fact acquisition in the controller.
The public generation flag is `base_inheritance_complete`; existing private SQL
column spelling remains temporarily in the codec until coordinated adapter
schema updates. This is an implementation intermediate, not a legacy API layer.

The representation review exposed a concrete old gap: the provider's positive
`publish_vectors` path did not explicitly apply tombstones. Current-source query
filtering alone cannot maintain current-only native ANN slots or logical counts.
The host now captures typed `ProjectionSourceTombstone` values from its exact
sealed batch and invokes internal generation-store `complete_batch` before APPLY
progress in that same writer, including empty/tombstone-only batches. The hook
receives all expected positive references and at most 256 exact tombstones;
adapters must verify the completed journal/current source versions, reject
missing positive outputs and close only stable source/facet membership. Record
keys use stable record ID plus facet digest; message image tombstones cannot
remove text membership. No plugin-selected deletion API is introduced.

Focused boundary proof: 11 cases in
`tests.unit.relevance.test_projection_inheritance` pass, including malformed and
foreign receipts, poisoned callback/uncertainty, completion-before-progress,
empty batches, stable record keys and message facet isolation. Six accepted-ADR
structural cases pass; Ruff is clean. The prior 32 real SQLite generation and
provider-state cases passed before adding the required concrete `complete_batch`
hook; they do not prove the pending new adapter implementation.

The exact two-file LocalVector patch is prepared in
`/var/folders/wk/6xxrr_7n3d9523zqxkz9trdr0000gn/T/brane-local-vector-v1-ivroktyn/change.patch`,
with before/after hashes in `receipt.json`. Its disposable-copy 27 provider
checkpoint tests pass, including one logical inheritance call, no base payload
copy or model dispatch, and refusal to complete foreign/count-invalid receipts.
This entry does not claim the sibling repository patch has been applied.
Concrete all-five artifact/membership implementations, native serving/callback
custody and full actual-provider indexing remain required.

### MCP catalog observations — same-boundary reuse and current connection closure

R&D slice, 2026-10-31. The frozen scenario uses the real staged gateway,
canonical discovery, saved Profile and mounted selected storage provider. It
compares one selected remote tool, 32 tools on one catalog, and 32 tools split
between two distinct connections/catalogs. Setup and synthetic loopback discovery
precede three measured actions: live binding choices, full saved Profile
preparation, and retained Profile revalidation. The latter two include their
existing non-MCP Profile checks; they are not catalog-only SQL counts.

The original `RemoteCatalogDiscovery._binding_observation` called `observation`
and then immediately acquired another snapshot to reread the same canonical
catalog revision. Both consumers now receive the item and revision from the
same completed observation. Saved observation first reads its historical
coordinates and saved client selection in one snapshot. Its exact selection
comparison consumes those acquired facts rather than opening another reader.
Runtime materialization still finishes before the final fresh snapshot; final
journal, readiness, recipient and saved-selection checks remain. No observation
or decision is cached across these boundaries, and the existing grouping by
catalog revision/snapshot continues to check every selected tool.

An adversarial committed disable after runtime materialization exposed a
pre-existing gap: the final non-OAuth snapshot checked the journal and saved
choice without checking the current connection again. It now requires the
active connection's exact canonical revision and binding, and the exact active
dynamic-source binding when applicable. Those necessary reads are included in
the final counts. Discovery grants retain ADR-159's separate meaning: revoking
one neither erases saved definitions nor creates invocation authority, and a
new discovery still fails before network bytes.

| Selected tools / catalogs | Live binding reads | Full preparation reads | Revalidation reads | Lease acquisitions, before → final |
| --- | ---: | ---: | ---: | --- |
| 1 / 1 | 59 → 45 | 176 → 163 | 91 → 78 | 10/33/15 → 9/31/13 |
| 32 / 1 | 59 → 45 | 176 → 163 | 91 → 78 | 10/33/15 → 9/31/13 |
| 32 / 2 | 116 → 88 | 275 → 249 | 178 → 152 | 20/44/26 → 18/40/22 |

Reads are actual `SELECT` plus `WITH` executions, not logical helper calls.
Approximate SQLite VM work for the one-tool actions changes from
40,100/137,900/55,000 to 32,900/126,700/43,800; 32 tools on one catalog remain
32,900/127,900/43,800. Two catalogs change from 79,900/188,800/103,000 to
65,500/166,200/80,400. Every measured action opens/closes zero connections;
all reports are valid and every fixture ends with zero active leases and zero
live connections. The count is independent of tools within one catalog; actual
definition validation still performs work per selected tool.

Full content-free ledgers are `/private/tmp/brane-mcp-catalog-before-selected.json`
and `/private/tmp/brane-mcp-catalog-final-selected.json`, with reproducible
scenario `/private/tmp/brane-mcp-catalog-ledger.py`. The earlier
`brane-mcp-catalog-before.json` used an unpooled fixture provider and is not the
baseline in this table. The intermediate `after-selected.json` deliberately
predates the additional necessary connection check and is not the final result.

Focused proof: six final real-interface cases pass in 12.299s: saved-choice
reuse, committed disconnect and dynamic-source disable after materialization,
discovery-grant separation, later catalog mismatch, and fixed expiry/custody
loss. The preceding exact live-binding revision and actual catalog HTTP
dispatch cases pass, including zero active selected leases at dispatch. The
existing static-bearer saved-recipient case also passes. The two OAuth saved-read
cases now pass after a demonstrated fixture correction: each test mounts a new
runtime, so its loopback transport must patch that exact gateway module rather
than the class-level module. The original failure reproduced on immutable
pre-slice source `brane-queue-consumers-rd-gcnj3756/source`, whose manifest was
verified unchanged before and after. Content-free observation proved the
modules differed, the provider returned `failed/catalog_invalid`, and normalized
admission correctly rejected absent raw custody (`finished=False`,
`raw_absent=True`). The reproduction blocked non-loopback socket connections.
No production custody or one-use invariant changed. The join regression now
observes the actual `get_for_binding_digest` reader and selected sessions,
requiring exactly two canonical joins and four retired read sessions. Its final
exact run passes in 8.983s; the connection-change case passed in the preceding
two-case run. Three existing raw-handle substitution, repeated raw admission,
and lost-currentness unit cases pass in 0.002s. Diagnostic evidence remains in
`/private/tmp/brane-mcp-oauth-custody-trace.log`,
`/private/tmp/brane-mcp-oauth-frozen-trace.log`, and
`/private/tmp/brane-mcp-oauth-saved-join-final.log`.

Remaining scope: this removes the measured application-level duplicate
acquisitions, not every catalog reconstruction. Native catalog readers still
validate canonical graph/lineage inputs and can reread an operation within one
saved-read call; no protected cross-boundary shortcut was introduced. Complete
MCP invocation cost, unrelated-history growth and all-five native physical-work
qualification remain outside this focused proof. Source checks are database
independent through existing ports; only actual SQLite cost is measured here.

### Oracle artifact and serving-slot vertical — frozen R&D slice

Accepted ADR-161/175's 2026-10-31 in-place v1 amendment governs this slice. Oracle
0030 requires empty old host-local vector/generation/layout state; it is not a
legacy importer. Memory remains on its existing representation and IVF recipe.
The host-local representation uses shared immutable artifact identity/payload,
source/facet interval membership, private per-Job changes and exact bounded batch
completion. Only the existing atomic Core promotion closes/opens published
intervals. Inheritance records exact base membership without payload copying.

At most two protected `(scope, slot)` origins retain original DDL journal identity
and origin-Job-derived physical names. A logical Job binds one serving revision;
a slot's four native fields are scope, message ID, artifact digest and vector,
with exact scope and payload/source foreign keys. The exercised HNSW v7 recipe
is the candidate host-local recipe. Ordinary publication changes only a private
successor through bounded DML. Initial construction and exclusive reuse remain
with separately admitted maintenance; no per-Job table/index or third-slot escape.

The provider acquires shared selected-database slot custody before its coherent
snapshot and checks the exact binding again inside it. Custody remains through
callback, rollback, cursor retirement and native cleanup; known clean pooled
cleanup releases it last, otherwise physical disposal retains the conservative
outcome. Retirement revokes only the abandoned Job's private binding, preserving
shared slot/index and original uncertain DDL receipts. Recovery enumerates each
origin once and validates the new exact native recipe, slots and payload FKs.

Smallest real proof: initial exact source publication/query; compatible successor
inheritance with zero base-payload reconstruction; bounded replacement and
source deletion; promoted-slot isolation; a reader held across attempted reuse;
cleanup failure and uncertain operation refusal; and native backup/restore of
shared origin objects. Candidate counts, physical table/index counts, explicit
DDL, changed-row work, callback custody and exact durable state are measured.
The v7 engine feasibility result is reused; internal ANN algorithm inspection is
not a prerequisite. No release-qualification evidence is claimed by this plan.


The query callback boundary is now explicit on the selected provider:
`projection_query_session(generation, authorization_digest, vector_space,
expected_history)` owns a coherent session. App binding routes only the actual
projection callback through this boundary, preserving logical worker thread,
failure and nesting checks; authority observations remain independent. Exact-only
SQLite/MySQL/SQLServer delegate to an admitted read without allocating mutable
ANN objects. PostgreSQL/Oracle own pre-snapshot shared native serving custody
through physical cleanup. No missing-method fallback is allowed. A real SQLite
callback/retirement case passes, and focused logical tests prove native cleanup
failure poisons the observation instead of reopening it.

Native retirement now names its actual proof: `retire_message_binding` and
`NativeVectorRetirementInspection.binding_present`, with no aliases. A receipt
proves the exact abandoned Job's private binding retired, not that a reusable
shared native table/index disappeared. The application reconciliation logic no
longer treats shared object existence as permanent pending cleanup. Native
adapters must implement this meaning; renaming alone is not native proof.
Current promoted membership, unfinished Jobs and their exact captured bases,
and live callback snapshots/guards are the existing payload custody owners.
No production generic historical-payload pin service was found or introduced.
Explicit retirement may reclaim its unshared private payloads while preserving
content-free membership and uncertain-effect evidence; source privacy deletion
still erases payloads. Automatic cross-route historical reclamation is not
inferred from age or missing callbacks.

The actual provider's first two-file v1 patch was applied by the parent after
hash verification. Two additional scoped patches were prepared against exact
coordinates: `atomic-seed.patch` combines reservation, inheritance and completed
receipt in one callback writer; `query-flag.patch` fixes actual query-header
consumption of `base_inheritance_complete`. Their receipts declare application
order and hashes. The combined disposable provider has 28 passing focused tests,
including one SEED writer and rollback of all seed state on an invalid receipt.
Application of those follow-up patches is tracked by the parent separately.

## In-place vector v1: first real SQLite integration (2026-10-31)

The provider source changes were applied only to the unreleased sibling Local
Vector source. The final query-flag receipt hashes match the two affected files;
no installed plugin, live home or release artifact was changed.

The first selected SQLite integration found and corrected two implementation
errors: nested tuple values were not accepted by the canonical JSON encoder,
and the nullable membership interval CHECK rejected an open interval. Failure
captures are retained under `brane-scheduler-heads-rd-q3sehrup` and
`brane-scheduler-heads-rd-x7xof79a` in `/private/tmp`. Tests now reserve an actual
APPLY before vector publication and call the actual batch completion participant
before publishing progress. Native constraint tests target immutable artifact,
payload and term tables, rather than treating a write to a readonly view as an
equivalent constraint check.

The frozen capture `/private/tmp/brane-scheduler-heads-rd-pcr5r99k`
(manifest `c01adf3fb1aa97c0ed67de9ebd408afeea04c5435fd993b3af742b440714ef95`)
ran 47 message-vector, generation and journal cases in 11.096 seconds: 46 passed;
the new tombstone case exposed a test helper that marked an inherited watermark
COMPLETE before its target. The helper now uses the actual operation watermark
and LAGGING when appropriate. The corrected tombstone case and all 15 provider
state and seven candidate-read cases passed together (23 cases, 5.923 seconds)
in `/private/tmp/brane-scheduler-heads-rd-om7jb5pk`, source manifest
`cc85f06c007992e90acd1c0b93eefa3e47b3be99a5a8edd93c7469bf4a8bac05`.
These cover private-before-promotion membership, retained historical membership,
source payload erasure, rollback, source/currentness fencing and uncertain commits.

Actual plugin flows also passed from independent immutable Core and Local Vector
source captures:

- `/private/tmp/brane-vector-rd-5bvid0z3`: record indexing/query and replacement
  followed by tombstone removal; two cases, 11.542 seconds. Core manifest
  `773517737f3abe3fabb3373b32c166d8764c1dfc2844bd0466f96d54229efb81`.
- `/private/tmp/brane-vector-rd-20wr9cik`: message indexing/promotion, incremental
  inheritance embedding only the new message, lost-reply recovery, and atomic
  publication rollback; four cases, 12.501 seconds. Core manifest
  `b164314da931f1b6666f06ce807270b4628167de7e230b3f51c57466b5289813`.

Both Core and plugin source manifests were rechecked unchanged after each run.
Commands used `python -m unittest -v` with the named methods in
`SQLiteSelectedRecordRetrievalTests` and `SQLiteSelectedWorkerTests`; full selector
names and output are preserved in each capture's `focused.log`. These are focused
R&D results. Native adapters, final whole-workflow cost comparison, and integrated
rehearsal remain open; these SQLite results are not release qualification.


## SQL Server vector artifact port: native verification pending (2026-10-31)

The exact-only SQL Server adapter now uses the shared artifact identity and
batch/inheritance checks. Forward migration 0035 introduces nine physical
artifact/membership tables and five SELECT-only compatibility views; 0034 remains
the preceding scheduler migration. Inheritance captures the published base epoch
and count without copying payloads. Bounded new outputs and tombstones stay
private until the existing canonical Core promotion transaction publishes their
membership intervals. Retirement removes private payloads only when no published
interval or unfinished Job still references them. Source deletion can erase
payloads while content-free metadata and uncertain-operation evidence remain.

The adapter validates expected positive outputs by operation identity, immutable
metadata and payload existence before issuing batch completion. Eligible missing
payloads fail closed when counted. New source/immutability guards use SQL Server's
atomic AFTER-trigger behavior, and every new physical table has the exact admitted
mutation-clock definition. Catalog admission includes exactly the five views;
runtime grants allow SELECT on those views and preserve ordinary admitted writer
DML on the physical vector projections.

`python -B -m unittest tests.unit.substrate.storage.native.test_sqlserver_catalog
 tests.unit.substrate.storage.native.test_sqlserver_privileges -q` passed all 16
cases in 0.010 seconds after the 0034/0035 migration inventory was coherent.
Scoped Ruff and diff-whitespace checks passed. The intermediate rerun during
0034 creation had two migration-inventory errors, not a completed native result.
Actual SQL Server bootstrap/catalog derivation, inheritance, private tombstones,
retirement, source erasure and rollback are assigned to the controlled native
fixture lane and remain pending. No native, product or release completion is
claimed by these local checks.

### OAuth native-fact retention: bounded adversarial review

A separate read-only review traced the three native clock helpers, resource
retention and the actual application phase lifetime. No concrete stale-fact or
premature-publication defect was found in that scope. A hit still obtains fresh
storage/history/runtime-cursor admission and independent confirmation. Writer
scopes cannot issue reuse keys; native read witnesses validate the original
snapshot and local mutation state. Detached candidates are captured before
consumer exposure, copied on reuse, and published only after the owning phase,
provider scope and runtime-source observation complete successfully. SQLite and
PostgreSQL retain their fresh-row fallback. This is code-review evidence only;
the separate native MySQL, Oracle and SQL Server C-retention gates remain pending.


### MySQL exact-only vector artifacts — first native R&D slice (2026-10-31)

Migration0029 replaces per-Job vector/lexical payload copies with immutable artifact metadata, separately erasable exact-byte payloads, private keyed deltas and published interval membership. Exact-only MySQL has no native ANN serving object. The selected adapter implements logical inheritance and bounded positive/tombstone completion; Core promotion alone publishes the intervals. Explicit retirement deletes only private payloads unreferenced by any published interval or nonretired Job delta, retaining metadata and uncertain journal history.

The first actual schema run rejected reserved identifier `empty`; the second rejected a cross-column column-level CHECK. Both failed before tests and their disposable fixtures were removed; source/failure evidence remains in `/private/tmp/brane-vector-mysql-1793407309915504000` and `/private/tmp/brane-vector-mysql-1793407408102511000`. The corrected source `/private/tmp/brane-vector-mysql-1793407537155805000` initialized two independent schemas with identical actual catalog profiles (migration `19da72dc59fd4e7605ec363aa67bb1faeb59ff250311e5d8b8fb1361dcb431ba`, catalog `acf2bf4427cc29fc90cc59c6cc3945b5a4bb39eba6ea94daf23df9f530bf01cc`). Its three native artifact tests passed with no skips in34.357s: source-content erasure preserves content-free metadata, missing eligible payload fails count/page/lexical reads, and canonical private retirement releases bytes while preserving unknown operation custody. The actual profile was copied; no digest was guessed. The TLS fixture used the existing fixed 4GiB/2CPU container envelope and300s workload bound, then removed its owned container/volume and temporary credentials.

Shared message/record adapter adversaries now target actual artifact/payload/term tables and the private stage mutation seam. SQLite passed20message+8record cases in7.062s, including exact foreign scope, byte/dimension/token constraints and rollback. These are focused R&D results; MySQL inheritance/tombstone/archive and integrated provider workflow checks remain separate pending evidence.

### Memory rebuild: remove per-candidate reads (2026-10-31)

Review of the approved consumer inventory found an actual `2N` read path in
`MemoryCorpusRebuild.commit_rebuild_page`: each candidate separately fetched its
current item and prior target vector. Native PostgreSQL/Oracle publication also
repeated layout preparation for each candidate. This was independent of the
message/relevance vector representation change.

The same existing owner lock, writer transaction and savepoint now acquire the
bounded page's current items and exact target vectors in one joined statement.
Validation still rejects conflicting bytes and malformed/out-of-order pages,
skips revisions changed or forgotten during embedding, and advances only the
sealed page cursor. New vectors are sent in one bounded publication batch. The
PostgreSQL/Oracle native mirror prepares once and checks the exact returned set
in one query; Oracle mirrors the batch with one INSERT SELECT. No Memory recipe,
representation, public plugin contract, schema or database authority changed.

Frozen SQLite before/after acquisition results (not engine-internal cost):

| Candidates | Before read statements | After read statements | Before/after publication batches |
| --- | ---: | ---: | ---: |
| 1 | 11 | 10 | 1 / 1 |
| 8 | 25 | 10 | 8 / 1 |
| 32 | 73 | 10 | 32 / 1 |

The observer wraps the actual store `_rows` execution path; `_row` delegates to
it in SQLite and is not counted twice. These counts cover the entire page commit,
including unchanged owner/checkpoint/generation/fence reads. They do not claim
that writing 32 vectors has the same native work as writing one.
Before source is the immutable `brane-vector-rd-20wr9cik/source` capture; after
source is `/private/tmp/brane-scheduler-heads-rd-unwnbuuy/source`, manifest
`5e21cd5f53aabef13dbc0de8e98a95d1e377d102995e82a27f47e19ba3c7948f`.
Measurements are `/private/tmp/brane-memory-rebuild-batch-before.json` and
`/private/tmp/brane-memory-rebuild-batch-after.json`; exact observer is
`/private/tmp/brane-memory-rebuild-measure.py`.

All eight existing `SQLiteMemoryRebuildTests` passed in 2.052 seconds from that
unchanged capture, covering stale/bad batches, changed source, tombstones,
rollback, owner isolation, reopen and atomic promotion. A new shared 1/8/32
regression is being exercised through each native adapter; native behavior and
whole Memory workflow cost remain separately pending at this checkpoint.

#### MySQL artifact representation — focused native completion (2026-10-31)

The next frozen nine-case capture (`/private/tmp/brane-vector-mysql-1793407840670864000`) passed six cases: actual message artifact/payload/term native constraints, actual message publication rollback, record constraints/source erasure, record publication rollback, and the production archive replacement retaining exact message vector bytes. Three inheritance cases exposed a missing call from the concrete MySQL `relevance.projections.promote` writer to the private artifact promotion helper. The failed capture predates that hook; no success is inferred from the earlier decorator-only module inspection.

The corrected concrete promotion writer and exact tombstone facet-descriptor validation were frozen into `/private/tmp/brane-vector-mysql-1793408091525616000`. Only the three affected cases were rerun: exact base inheritance, rollback/idempotence/source erasure with honest logical count, and private tombstone visibility until canonical promotion with historical membership retained. All three passed in 48.801 seconds, with zero skips and source hashes unchanged. The disposable TLS container and temporary credential directory were removed. Combined with the earlier three artifact cases and six unaffected cases, this is focused MySQL interface, native-constraint, transaction, and archive evidence; it is not a full indexing rehearsal or release qualification.

#### Binding-retirement test contract alignment (2026-10-31)

The shared native cleanup tests now exercise atomic binding cleanup, not per-generation `DROP TABLE`. They preserve shared physical table/index manifests and origin DDL journals, test rollback after clearing private rows but before the completion event, dispatch a real native COMMIT and lose only its acknowledgement, reconcile its exact durable receipt, and reject unauthorized or foreign cleanup. A real same-scope successor reuses the retired slot before the old cleanup request is replayed, so successor rows and readiness must remain unchanged. Unknown original index preparation remains unknown even after independent binding retirement. The application tests distinguish proved rollback (explicit cleanup may be requested again) from lost commit acknowledgement (read-only reconciliation). Pure successor/seed fixture helpers were moved from the PostgreSQL-only slot test to the shared native fixture; no production behavior changed in that extraction. Imports and Ruff pass; actual PostgreSQL/Oracle cleanup runs are still pending at this entry.

MySQL Memory rebuild batching also passed its single current native regression, `tests.integration.memory.provider_database.test_selected_rebuild.MySQLMemoryRebuildTests.test_rebuild_page_reads_and_publication_batches_do_not_grow_per_candidate`, in 11.035 seconds with zero skips. The test compares 1/8/32 candidates, requires unchanged read-call counts and exactly one native publication batch per page, and validates progress through READY. Frozen source: `/private/tmp/brane-vector-mysql-1793408639562037000` (6841 unchanged files); own disposable TLS container and credentials removed. This checks the bounded rebuild-page correction, not the separate installed Memory observation workflow.


### Indexing: fuse adjacent host reads without crossing effects (2026-10-31)

The actual one-message worker ledger exposed a text batch read immediately
followed by final host-plan revalidation. Text changes, ownership and content now
join the planner's existing `require_current_facts` callback inside that exact
closed observation. No provider or file decoder runs with that observation open.
The existing independent grant confirmation also checks the captured source
revision before releasing the batch. This extra narrow source check is required:
an adversarial archive after the merged snapshot otherwise reached the later
operation fence and left avoidable recovery custody. A cold planner recapture is
independently confirmed too. Image and plugin-record materializers retain their
existing separate boundaries.

A second redundant standalone grant read immediately before finalization was
removed. Native layout/build already validates its grant before and after its
effect; the actual operation writer independently validates the exact grant
before reserving the finalization operation. No authority check was removed from
those effect or writer boundaries.

| Actual application window | Original | Text fusion | Plus finalization cleanup |
| --- | ---: | ---: | ---: |
| SQL reads | 597 | 589 | 585 |
| BEGIN statements | 137 | 133 | 131 |
| Approximate SQLite VM steps | 496100 | 485700 | 480400 |
| New physical opens/closes | 0 / 0 | 0 / 0 | 0 / 0 |
| Peak physical connections | 3 | 3 | 3 |

All three observations reached `applied`, `finalized`, `promotion_reserved`,
`promoted`, `idle`, with no active observed context at model dispatch and all ten
setup/lifetime handles closed. Instrumented elapsed times were 2.915s, 3.053s and
2.876s; this small sample does not establish a timing speedup. The baseline is
`/private/tmp/brane-vector-rd-20wr9cik/indexing.json`. The first final overlay is
`/private/tmp/brane-indexing-fusion-final-nhs_lxl2` (source manifest
`0acc527f4fbfa2340bf56d238e60a1643fce2d81ff251b09c3ec2ddecf8dda9a`);
the combined overlay is `/private/tmp/brane-indexing-finalize-final-hh09of7p`
(manifest `8ced64ee90a9472cb5443efa39d62db54d07317b3e97c630dd4695c004e38d6c`).
Every captured source file was verified unchanged after each run. Each uses the
same frozen relevance plugin source from the baseline capture.

Focused validation: five actual selected-worker cases passed in 10.314s (joined
observation, independent revocation/source-archive before release, standalone
material release, and one-versus-many message authorization count); four further
cases passed in 5.424s (apply/finalize revocation at the writer, lost finalization
receipt, unavailable finalization receipt). The existing fourteen-case service
module passed in 6.307s. Its three complete pure receipt-fixture helpers moved to
the existing `_fixtures.py`, bringing `test_service.py` below the 1,000-line limit
without relaxing that guard. Scoped Ruff checks and formatting pass. These are
focused SQLite R&D results, not native-adapter or release qualification.

The remaining repeated parent-input/pre-handler reads include real callback
boundaries: the plugin's `before_dispatch` writes its durable operation journal,
and the host checks both before and after it. They were deliberately retained.
The warm initial plan and final plan could potentially share additional inputs,
but that needs an explicit planner-owned capture seam and proof of the cold
provider-ranking path; it is not justified by deleting a freshness check.

The first PostgreSQL cleanup capture (`brane-pg-vector-artifacts-evidence-77hfleg7`) passed writer rollback but exposed two test-fixture mistakes: replacing the UOW connection invalidated its exact native participant before COMMIT, and a replacement Job reused an already-abandoned generation number. The fault now intercepts only the exact native handle's actual commit dispatch, executes it, then loses its reply; it does not replace the participant. The replacement Job uses the next canonical generation while retaining the published base. The three affected cases passed in `brane-pg-vector-artifacts-evidence-6al7cyi_` (5.778 seconds): lost commit acknowledgement with receipt reconciliation, stale retirement after legitimate slot reassignment, and successful rebuild despite cleanup acknowledgement loss.

A further fixture challenge made rollback evidence substantive: default cleanup now abandons a successor inheriting published base artifacts, ensuring its native rows survive logical retirement and are nonempty before binding cleanup. The strengthened rollback case, normal binding cleanup with unchanged shared objects/origin journal, and independent logical retirement with actual unshared payload erasure/native-row cascade passed in `brane-pg-vector-artifacts-evidence-dnijfq5t` (part of a six-case 6.749-second capture). All three captures preserved source/cleanup evidence; failed fixture captures were retained rather than relabeled successful. Other adapted authority/workflow cases still require their focused native execution; Oracle cleanup execution remains pending.

Oracle implementation checkpoint (R&D, not native conformance): the logical
artifact/interval store, exact float32 BLOB custody, two-slot provisioner,
transactional publication/promotion, binding-only retirement and pre-snapshot
query hook now import. A bounded independent source review found no material
slot-custody or reuse difference from the exercised PostgreSQL implementation.
Three focused Oracle cleanup tests passed: clean release precedes reuse,
unsettled reads retain custody for physical disposal, and unconfirmed release
fences without rewriting an acknowledged body. The exact command was
`.venv/bin/python -B -m unittest tests.unit.substrate.storage.native.test_lock_cleanup.OracleVectorQueryCleanupTests`.
The native Oracle catalog/DDL metadata, full two-slot lifecycle and restore
remain unverified. The three-generation scenario reuses the shared successor and
inheritance fixture; it has not yet run on Oracle. Inherited output is deliberately
replaceable by a later APPLY; only the same current operation's private output
is an immutable retry receipt. No inherited byte-comparison shortcut may reject
a new valid artifact or authorize an old provider result.


### Independent vector outputs and empty-base inheritance (2026-10-31)

Publication now distinguishes a new operation from an exact retry. A later APPLY
may replace an inherited or earlier private embedding for the same source and
vector space; separate model invocations do not promise bit-identical floats.
The current operation's private output remains immutable. All five adapters use
the same output-identity check, while current source/version/content/facet checks
remain mandatory. Record publication shares this rule instead of comparing the
new output to the inherited read view. Internal artifact failures are translated
to the existing message/record publication error contract inside the same atomic
write boundary; journal/generation methods retain their own error type.

The shared successor regression publishes different vector and lexical values,
repeats them successfully, rejects a conflicting retry, and verifies that the
base remains unchanged before and after canonical successor promotion. SQLite
passed from frozen source `brane-scheduler-heads-rd-wjgncaxv` (21 tests, one
separate lexical-corruption error-type failure). That error was corrected and
its exact case passed in `brane-scheduler-heads-rd-b08qu75r`. This second capture
also passed seven record cases and exposed a legacy raw-adapter fixture that
reused one operation for two distinct source versions. The fixture now explicitly
settles its first synthetic APPLY and opens the next before the source mutation.
The affected record case and successor case both passed in 0.682 seconds from
`/private/tmp/brane-scheduler-heads-rd-1pcnop61`, manifest
`74dfc6c979dae0a7838e03bde22972ef43160d645026501c56c0d8d02dbf03a2`.
Failed captures remain preserved; no production immutability check was weakened
to accommodate the old fixture.

A separate empty-base regression passed in 0.849 seconds from
`/private/tmp/brane-scheduler-heads-rd-2f9vo1mr`, manifest
`18905b55472d27b1fb2f353c7de75788a29068059b73f8971ca26c9a6478e019`.
An empty published artifact generation can be inherited with an exact zero-count
receipt, creates no payload, and its child returns an empty page. The ordinary
LocalVector exact-query consumer checks count before requesting pages, so no
empty exact-query failure was inferred merely from missing unused full-space
rows. Native empty-layout descriptor custody remains a distinct adapter check.

`tools/repository/architecture_guard.py --check` passed at this checkpoint:
7,579 source files, 1,357 owned directories, 984 legacy Python packages. It
reported 539 existing warning-threshold observations and no hard policy failure.
The new PostgreSQL serving-slot test module is registered in the integration
manifest. These are focused R&D checks, not release qualification or complete
workflow acceptance.

### PostgreSQL artifact/interval and two-slot vertical — focused native evidence (2026-10-31)

PostgreSQL now uses the shared immutable artifact headers, source-cascading exact
BYTEA payloads and lexical terms, private per-Job changes, and published interval
membership. Base inheritance records metadata and a frozen logical count. The
existing canonical promotion writer publishes intervals and the prepared slot
atomically; READY alone does not select the public generation. Physical HNSW
objects retain their original operator DDL identity and are mapped to at most two
slots per exact scope. A shared session advisory lock starts before the callback
snapshot and survives until native cleanup/reset; exact-only or independent
currentness reads do not acquire an ANN slot. Empty prepared native generations
retain the complete vector-space descriptor, so their query and later inheritance
work without requiring a first positive payload.

Migration `0028_vector_artifacts.sql` refuses populated old vector/publication/
prepared-layout relations before applying the unreleased-v1 cutover. It does not
erase, import or automatically rebuild old vectors. The five closed read views
are admitted by exact names, definitions and columns, and ordinary runtime DML
against them remains denied. Selective payload retirement has a reverse
`(artifact_digest, job_id)` changes index. Compatible catch-up uses the existing
`(lineage_id, epoch)` index; the native CHECK proving `published_epoch = epoch`
when non-null makes the indexed epoch predicate equivalent.

A final adversarial pass found two application-owned cost/lifetime issues and
corrected them before closeout. Replacing an earlier private APPLY output now
collects only the replaced page's unreferenced payloads; published memberships and
other nonretired private Jobs still retain custody. Retiring a native binding now
removes only that Job's private changed keys and preserves its captured base
frontier. A compatible successor restores those keys plus later published deltas
from the exact active slot **inside the assignment writer before the new binding
commits**. This avoids an unconditional corpus copy after a one-row abandonment
and remains restart-safe without a new dirty marker. A retry of an already-bound
Job does not overwrite its newer private output. A genuinely different lineage
still requires its explicit cold slot initialization.

All captures below used the task-only launcher
`/private/tmp/brane-pg-vector-artifacts/run.py`, immutable copied source and exact
manifest-declared Relevance/Memory plugin files, a fresh loopback database,
1 CPU, 512 MiB memory, 512 MiB data tmpfs, a 300-second test limit and mandatory
container/credential cleanup. The qualified catalog/archive derivation used
PostgreSQL 17.11; native vector cases used PostgreSQL 17.11 with pgvector 0.8.7 and
psycopg 3.3.6. These are disposable R&D observations, not release receipts.
Artifacts are under
`/private/var/folders/wk/6xxrr_7n3d9523zqxkz9trdr0000gn/T/brane-pg-vector-artifacts-evidence-<suffix>`;
each result retains exact selectors, source manifests, tool/image identity and
cleanup state.

| Evidence suffix | Focused result |
| --- | --- |
| `sq1c9_mi` | Four cases passed: atomic publication/source cascade, an actually executed native HNSW plan, generation retirement state, and private tombstone/history preservation. |
| `y4z2arf9` | Three promoted generations used two physical slots and two retained payloads. Callback custody blocked reuse until cleanup; expired readers and stale bindings were refused. |
| `io2i8s44` | Both changed actual Memory rebuild regressions passed: native prepare/embed/index/promote and 1/8/32-candidate constant read/publication batch counts. |
| `1a4uge4p` | Three current installed Relevance-plugin cases passed: public indexing/query, lost index acknowledgement without repeating DDL/embedding, and incompatible model denial before effect. |
| `5lohor6b` | Two independently derived managed/personal catalogs and archive rosters agreed after the reverse-custody index; their actual JSON profiles were copied into the adapter. Two tests passed in 6.549 seconds. |
| `eeq_emaj`, `s_t4736l` | All eight record-vector cases, inherited-output replacement with immutable same-operation retry, and the indexed two-slot catch-up case passed across the captures. The first capture exposed an ineffective fault seam: record publication constructed a second stateless artifact helper. It now uses its existing exact descriptor helper; the corrected rollback case and five remaining cleanup authority cases passed in 12.516 seconds. |
| `nr6kcods` | The six remaining changed HTTP/recovery workflow cases passed in 15.209 seconds. Together with earlier targeted captures this exercised all nine binding-cleanup and seven recovery-workflow methods before the final bounded-repair refinement. |
| `0tc0_uqa` | Four cases passed in 8.752 seconds: empty native query/inheritance; bounded abandoned-delta repair; Memory canonical revocation committed during a readonly snapshot and rejected by fresh post-callback authority; and actual mixed Memory/Relevance archive replacement under the current schema/profile. |

The bounded repair case starts with 16 inherited native rows and one abandoned
private key. It preserves the other 15 rows, injects failure after binding INSERT
but before COMMIT, proves rollback restores both rows and binding state, then
reopens a provisioner and retries. Every observed serving-table DML affects at
most one row. It also proves repeated preparation preserves a newly published
private replacement and replaying the older retirement receipt leaves the
successor unchanged. This is a concrete changed-key result, not a claim that
arbitrary full rebuilds or all future graph maintenance have constant cost.

Actual current schema coordinates after the reverse index are migration digest
`0768f28e02f17c20ab4f686e8f356b6dc322873c8e54a3538e017db7e4d83a84`,
managed catalog `da2b0dbb522e35327c70eec37a2fab99d0b8b2fd1fb1a0bded11e859349cd768`,
and personal catalog `3f836aa9b6c59e546c8e8cee41bb5ca2933423e179370d1308667e2be8ee5a36`.
The catalog includes 187 tables and the five admitted views. The current native
archive replacement verifies exact artifact, payload, interval, private-change,
slot and binding rows as well as the two independent Memory native families.
Earlier failed captures remain intact: an old shared `_insert` fixture signature,
an ineffective record fault seam, a test attempting concurrent index creation
while retaining an old snapshot, and the original cleanup fault/generation
fixture mistakes were not relabeled passes. Captured partial passes are reported
separately from a successful overall result.

No exhaustive suite, dependent-repository repin, compatibility rebuild or
canonical qualification was performed. Scoped Ruff and diff-whitespace checks
pass. The PostgreSQL models directory remains at 15 entries, and every affected
source/test file remains below 1,000 lines. Final changed orphan-custody and
bounded-retirement regressions are recorded in the following incremental result
when their current capture completes.

### Direct-intake cost reproduction handed to its correction owner (2026-10-31)

A disposable actual SQLite direct-submission guard with no active routing work
cost 18 / 359 / 5,639 reads after 1 / 32 / 512 completed reserve-to-cancel routing
histories in the same conversation. Approximate VM work was 2,600 / 86,200 /
4,324,300; instrumented elapsed time was 7 ms / 115 ms / 2.06 seconds. Setup and
transaction admission were outside the measured guard window; instrumentation
was installed before fixture construction, remained valid, and all handles
closed. The content-free result is
`/private/tmp/brane-intake-history-baseline-2026-10-31.json`, generated by
`PYTHONPATH=. .venv/bin/python -B /private/tmp/brane-intake-history-baseline.py`.
The fixture creates exact canonical reservation events, branes and relations,
then uses the real `advance()` validation for cancellation. It does not fabricate
512 revisions of one routing attempt, whose contract caps revisions at twelve.
The obsolete shared terminal-insert helper was rejected by existing native
reservation guards before measurement. The demonstrated per-terminal-route
validation and repeated ranked-history reads were handed to the all-five-adapter
intake correction owner; no intake production change is claimed by this entry.

PostgreSQL incremental closeout: `brane-pg-vector-artifacts-evidence-z0l59icf`
passed seven current cases in 12.335 seconds with zero skips. Both new
`PostgreSQLArtifactPayloadCustodyTests` methods prove atomic collection of
superseded private output and continued custody by another nonretired Job. The
five affected binding/recovery cases re-prove bounded retirement's shared-row
preservation, actual lost-COMMIT receipt reconciliation, writer rollback, old
receipt replay after legitimate reassignment, and rebuild success despite lost
cleanup acknowledgement. The exact invocation is retained in
`/private/tmp/brane-pg-vector-artifacts-custody-final.log` and the capture receipt;
it selected that two-method class plus the five named methods, not an exhaustive
suite. Source, task, Relevance and Memory hashes were unchanged, native server
health remained good, and the own container and credentials were removed.
Current scoped Ruff and diff-whitespace checks pass. No PostgreSQL vector source
change is expected from this scoped vertical; later unrelated forward migrations
will require their own actual catalog coordinates.

#### Exact-operation output replacement and bounded private payload reclamation (2026-10-31)

The shared artifact rule now distinguishes immutable retries of the same exact operation from a later operation replacing inherited/private output. MySQL uses its bounded private change lookup and the shared pure checker; its message source check no longer reconstructs inherited payload/terms solely to forbid a legal replacement. The frozen four-case MySQL capture `/private/tmp/brane-vector-mysql-1793409493345368000` passed in 59.518 seconds: inherited reembedding plus same-operation immutability, atomic byte conflict, atomic lexical conflict, and record-version/plugin isolation. All 6844 captured files remained unchanged and the fixture/credentials were removed.

A later APPLY could overwrite the only private delta reference to an earlier artifact, causing retirement of the Job to miss that older payload. All five adapters now retain artifact IDs in the existing bounded previous-member read, stage the exact new delta/count, and collect only replaced page IDs absent from every published membership interval and every nonretired private change. Content-free headers and operation journals remain. No global sweep, per-Job artifact-history table, new service, or schema change was introduced. The reverse private-custody lookup uses `(artifact_digest,job_id)`; MySQL already had that index in its twice-derived 0029 catalog.

The two actual-port regressions are `tests.integration.relevance.storage.test_vector_candidates.{Engine}ArtifactPayloadCustodyTests`: `test_replaced_private_payload_is_collected_atomically_before_retirement` covers two distinct APPLY operations, rollback restoring original bytes, collection before retirement, final private cleanup and unchanged unknown journal/header facts; `test_replacement_and_retirement_preserve_another_jobs_private_payload` covers a real same-scope next Job while an earlier invalidated but nonretired Job still owns the shared bytes. SQLite passed both plus the published-base replacement preservation case (three tests, 1.085 seconds). A collector-disabled control reproduced the orphan payload count failure without editing production source. MySQL passed both native cases in 31.148 seconds, zero skips, from `/private/tmp/brane-vector-mysql-1793410065784781000` with 6844 unchanged source files and verified disposable cleanup. PostgreSQL, Oracle and SQL Server exact native cases were handed to their active fixture owners and remain pending at this entry.

First Oracle production-vector native gate: both exact native cosine/dimensions
and promoted candidate hydration passed (2/2, 36.295 seconds) in a fresh capped
fixture; two independently initialized 0030 catalogs agreed. Source capture
`/private/tmp/brane-heads-oracle-source-dbg1piaw` has manifest SHA-256
`15f9a572d8d2ec2fed47eb14a94a6b07693d9f4676589e5fb2f8af3ef9ce297d`.
The fixture was removed. Its bounded observer confirmed that actual HNSW
GET_DDL matches the declared recipe. Strict auxiliary-object admission, slot
reuse/recovery and native restore are separate pending gates. The first two
attempts preserved concrete initialization/catalog failures (an Oracle inline
cross-column CHECK, then the new read-only views' BLOB coordinates); neither
attempt reached a test body. Corrections retain a table-level nullable interval
constraint and admit only the three exact expected BLOB coordinates.

The subsequent source corrects a recovery cost gap: binding retirement removes
only the abandoned Job's private delta keys, preserving its published base
frontier. Reuse repairs those keys and commits the successor binding in the same
writer; a lost process cannot drop an in-memory repair worklist, and repeated
prepare cannot overwrite current private output. New-lineage initial population
remains the explicit cold-copy boundary. Native prepare also records the exact
space descriptor so an empty native base can be read and inherited. These later
changes are not covered by the initial two-case result.

The next Oracle capture, `/private/tmp/brane-heads-oracle-source-xj3xmrbn`
(manifest SHA-256
`22ca799ec1e3692d8c85e7adc31583d45315a9cc8c61631fbf5c7d9e89d6a546`),
passed the real three-generation/two-slot case: a held callback blocks reuse,
cleanup permits bounded delta reuse without third-slot DDL, old cold payloads
remain readable, and the old serving binding is refused. The second, empty-base
case failed during index construction; the public error was the normalized
Oracle storage-unavailable error. The run took 35.081 seconds, reported no OOM,
and removed its fixture. Evidence is
`/private/tmp/brane-oracle-vector-slots-r15.log`. An exact replay will observe
only native error codes and statement kinds before any empty-index design
change. The successful slot case does not establish empty-generation support,
bounded abandoned-delta recovery, populated catalog admission, or native restore.

The exact empty-case replay passed unchanged in capture
`/private/tmp/brane-heads-oracle-source-0mi3mwwj` (manifest SHA-256
`a0d19d97094fa5cfe8757b6962726c37fc2e7a7920cecb40c3b8eb73ceecaa44`).
The following populated-catalog case was refused at projection creation with
ORA-20030: the class-shared test schema still contained the empty test's active
successor. The slot tests now use the existing per-case isolated Oracle fixture;
no production guard, index recipe, or empty-generation representation changed.
The earlier normalized index-build failure remains preserved without an inferred
native cause. The isolated empty/catalog rerun is still pending at this entry.

The isolated rerun passed both empty-base preparation/query/inheritance and
populated HNSW catalog admission followed by actual candidate search (2/2,
44.595 seconds). Capture `/private/tmp/brane-heads-oracle-source-ek2ygh6_` has
manifest SHA-256
`16fdde3f37f7a4c1ccea4f86c5e434df28f56af93c48de28efc1de6ee58a7722`;
the log is `/private/tmp/brane-oracle-vector-isolated-catalog-r17.log`.
The fixture was removed and reported no OOM. Actual catalog admission covers
the three HNSW auxiliary tables, their exact columns/indexes/constraints,
XML-bound object identities, SYS catalog FK target, and table/column grant
absence. A read-only review identified auxiliary partition-definition metadata
as a remaining structural check; its bounded observation is attached to the
already-required recovery/custody run before the native restore gate.

Oracle's six focused recovery/custody cases passed in 142.710 seconds from
`/private/tmp/brane-heads-oracle-source-6kxhyyhw` (manifest SHA-256
`e147d880bc187971a21e9d3b9b54b98068fb6c06e3dd78921720b50be7d18d13`):
bounded atomic abandoned-delta repair and prepare retry; two private-payload
custody/reclamation cases; rollback of a failed binding-retirement writer;
reconciliation after an acknowledged commit whose reply is lost; and preservation
of original uncertain index construction after binding retirement. The repair
case observes at most one physical row per repair DML for one changed key over
sixteen inherited members, including rollback before successor binding commit.
It is not a whole-query or all-scale work bound. Source hashes were unchanged,
the fixture was removed, and OOM was false. Evidence is
`/private/tmp/brane-oracle-vector-recovery-r18.log`.

The same required run observed auxiliary partition definitions without reading
internal data: Oracle's HNSW journal uses REFERENCE partitioning with no
subpartitioning, keys `(USN,SLOT,SEQ)`, a local prefixed normal index, and a local
non-prefixed LOB index. The catalog owner will validate this exact observed
structure before the single populated native-replacement test.

A source-level cost observation, not a demonstrated new defect: each native
query snapshot's `lexical_revision()` obtains an exact eligible-vector count,
memoized within that callback. The warm lexical cache therefore avoids rereading
the lexical corpus but does not eliminate the callback's COUNT/eligibility and
missing-payload checks. The actual LocalVector native FINALIZE branch admits at
most 4,096 items; ordinary native text-query flow has lexical-load, nomination,
and hydration revision boundaries, while conversation-reference flow depends
on its focus nominations. These few semantic-boundary checks are distinct from
the earlier repeated helper acquisitions. The existing mounted cold/warm HTTP
test will provide an application-call ledger if its observer is available; no
engine-internal work gate, schema expansion, or unproved `member_count` reuse is
introduced. Source/ref/payload invalidation would all be necessary before such
reuse could preserve the current semantics.

The first populated Oracle replacement attempt stopped before index creation or
export: the old archive test used a managed namespace, while this native workflow
is admitted only for personal Core. The preserved refusal is
`/private/tmp/brane-oracle-vector-pump-r19.log`, capture
`/private/tmp/brane-heads-oracle-source-zs1dqogm` (manifest SHA-256
`5a37dc864fb760fd73909c2e460a736dd543bc52461f480319e5af467937fc6b`).
The fixture now uses the existing selected-personal backup and restore workflow;
the production personal-namespace guard remains unchanged. It retains exact
historical bytes/terms for three dimensions and requires only the latest
promoted generation to nominate native candidates.

That mapping exposed a real composition omission: `HistoryBoundStorage` lacked
the new projection-query delegate. It now holds external admitted-history custody
around the native query hook, including its cleanup. The existing history-custody
module passed nine tests in 0.053 seconds, including successful query cleanup,
body failure, native cleanup failure, and refusal before native opening after
history closure. Command:
`.venv/bin/python -B -m unittest tests.integration.substrate.restore.custody.test_history_admission`.
This restores the existing boundary; it does not bypass the wrapper through its
concrete provider or add a public plugin API.

Oracle's mounted native HTTP and plugin batch passed four cases in 127.125
seconds: cold/warm lexical reuse without whole-corpus vector loading, configured
model preparation/publication/native retrieval, the positive provider database
publication callback, and maintenance revocation at the HTTP boundary. The actual
Relevance and Memory plugin sources were captured and hash-checked. Source
`/private/tmp/brane-heads-oracle-source-3qyzd18s` has manifest SHA-256
`39e8e6994124161885f9a189b1988fd54eebb9e784a666114a7d9fcba724bed7`;
evidence is `/private/tmp/brane-oracle-native-plugin-r20.log`. The fixture was
removed and reported no OOM.

The application COUNT observer recorded five calls for the cold HTTP query,
five for its warm repeat, and five for the configured-model query. Each invoked
one count SQL through the callback-local `provider_query.py` memo. Three calls
belonged to setup/publication and one to a test assertion, for nineteen overall.
This two-item fixture establishes actual query-call cardinality, not an
all-corpus physical-work claim. The observed five boundary checks do not justify
a new counter schema, an engine-internal work gate, or weakening exact eligibility
and missing-payload checks; the admitted native corpus limit remains 4,096.

The personal replacement fixture then reached real HNSW construction at 3 and
1,536 dimensions, but the third 8,192-dimensional index failed with ORA-51906
before export or import. The original error and unchanged capture are retained
at `/private/tmp/brane-oracle-vector-personal-pump-r21.log` and
`/private/tmp/brane-heads-oracle-source-_ylid_x5` (manifest SHA-256
`e8e5cc5b11c7092127739b292efa24ba07a344ea55ddc0b462fe6c7f4704fd03`).
ORA-51906 reports auxiliary-table creation failure, not a demonstrated dimension
limit; [Oracle's diagnostic guidance](https://docs.oracle.com/en/cloud/paas/autonomous-database/vcapi/troubleshooting.html)
calls for checking resources before changing valid index parameters. The fixture
gives its owner a 64 MiB tablespace quota; the next required
native run will inspect that quota and nested error codes to distinguish resource
exhaustion from a shape defect. No quota, recipe, or advertised dimension bound
has been changed on this evidence. The failed fixture was removed and reported
no OOM.

The nested native error established the cause: ORA-01536 (schema quota exhausted)
under ORA-51906. Before the third index, the schema used 61,210,624 of 67,108,864
bytes; each prior HNSW index added 17,039,360 bytes in this fixture. The required
current-source Memory tests both passed in the same three-case diagnostic batch
(70.828 seconds overall); the archive case retained its failure. Evidence is
`/private/tmp/brane-oracle-memory-pump-quota-r22.log` and capture
`/private/tmp/brane-heads-oracle-source-7iko_onn/native-profile/hnsw-schema-quota.json`.
Only the exact three-scope archive test now provisions its disposable owner with
a 128 MiB tablespace quota. The runtime account, global fixture default, native
Vector Pool, container limits, dimension capability and index recipe are unchanged.
These allocation measurements diagnose this fixture failure; they are not an
engine-internal performance gate or a universal deployment sizing rule.

### Notification pagination and physical evidence — bounded correction (2026-10-31)

The existing empty-inbox observation with 0/32/512 dismissed notices required
3 SELECTs and approximately 0/400/5,700 SQLite VM steps. A counter-only prototype
still required roughly 5,600 steps at 512: ordering the notice table before
checking attention was the principal scan. Both observations are preserved in
`/private/tmp/brane-notification-history-before.json` and the task-only prototype.

The accepted ADR-169 semantics remain unchanged. Native triggers maintain only
four protected physical cardinalities, independently of the application-owned
projection marker. Existing indexed canonical-source and attention MAX checks
remain fresh. Attention stores its exact publication coordinate, guarded against
source mismatch, with generated inbox/unread membership and ordered indexes.
Pagination first selects at most `limit+1` attention identities, then performs
unchanged canonical event/brane/evidence validation, including the extra witness.
The already validated marker supplies the response counts and revision. Missing
older projection rows still disagree with the independent physical counters;
rollback and rebuild use the same native source triggers. No cache, additional
canonical head, public port or kernel mechanism was introduced.

SQLite0033 and its repository now produce 2 SELECTs and approximately 0/0/100 VM
steps for the same 0/32/512 scenario; the 100-step sampling granularity must not
be interpreted as zero native work. `/private/tmp/brane-notification-history-after.json`
records the observation. Nineteen focused notification cases passed in 1.973s,
including the exact workload slope, immutable publication ordering, runtime
counter protection, old-row loss, content/evidence corruption, rollback and
rebuild. A shared actual-port native helper covers the same behavior. PostgreSQL0030,
MySQL0031, Oracle0032 and SQL Server0037 mirrors and actual native evidence remain
pending; these SQLite results are focused R&D, not all-engine completion.

### Conversation title page acquisition — bounded R&D slice (2026-10-31)

The immutable baseline `/private/tmp/brane-session-title-source-1793408057997825000`
and `/private/tmp/brane-session-title-before.json` reproduced 14/42/138 SELECTs
for pages containing 1/8/32 conversations (10 + 4 per item), with zero warm
connection opens. The repeated reads came from full turn reconstruction,
attachment acquisition, content acquisition and canonical ownership validation.

The existing conversation metadata port now exposes a bounded first-submission
content read (at most 101 requested identities, including the existing pagination
witness). All five adapters acquire source facts in batches under the selected
owner's admitted snapshot. Private ownership, the exact first canonical
acceptance, conversation/turn/message membership, canonical graph facts, history
lineage and the exact content reference/hash/size remain prerequisites. Missing
or corrupt individual submissions retain the existing title fallback. Title
formatting remains in the application. Under ADR-134, unrelated later execution
and attachment state are not dependencies of the first submitted text; this
explicitly narrows the old full-turn audit to the facts actually disclosed.

The first batched SQLite page had 13 reads at all three page sizes and no warm
opens. Sharing the raw bounded ownership rows through the existing admitted
readonly phase reduces this to 12. Every consumer still runs the unchanged
ownership validator; no successful authorization decision is cached. The exact
immutable key includes principal, private space, resource, relation and event,
and the existing phase supplies its live session/history witness. Writer paths
retain fresh reads. A focused case proves one acquisition and four validations
for two conversations, then a new acquisition in the next phase; it and the two
canonical graph/ambiguity regressions passed in 1.145 seconds.
The graph query is bounded by the selected page rather than all relations.
An actual EXPLAIN additionally exposed an existing active-turn lookup choosing
the history-only index for every conversation. Selecting its existing exact
conversation index removes the observed quadratic component. One-item metadata
inventory work remains linear in owned conversations: approximately
1,200/9,100/32,400 VM steps at 0/32/128 unrelated sessions. This is not a claim
that total page work is independent of all owned conversations.

Nine focused cases passed in 3.707 seconds: the seven
`BatchedSessionTitleTests` plus existing rename/archive/reopen and acknowledged
creation/cleanup cases. Coverage includes ordering, override and empty titles,
corrupt selected acceptance, unrelated later state, missing content, changed
membership, foreign ownership, byte limits and exact content hash/size. The
shared actual-provider scenario also rejects a second exact acceptance while
preserving long Unicode suffix and non-string selector distinctions. Ruff passed
for the changed source and focused test files. The five-adapter ownership batch
has separate focused evidence; synthetic native query shapes are not native
execution evidence.

Two exact accepted-event access paths (conversation and turn) accompany the
intake forward migrations. They retain full typed comparisons
and duplicate detection; bounded native keys only select candidates. Native
title cases are queued for those coherent captures. Native execution and plans
for the complete current change remain pending. No release
qualification or complete page-work bound is claimed.

The final lineage challenge reproduced a local conversation created after a
canonical history transition: submission succeeded, but the new title reader
incorrectly associated its acceptance with the immutable initialization history.
The batch now reads the existing source cohort (`history_id` in native adapters;
SQLite's transition reference joined to its canonical event) and retains the
existing canonical cohort proof. It does not infer or adopt history. The exact
post-transition scenario and eight title regressions passed together (9 tests,
4.019 seconds). PostgreSQL's current-history native title scenario also passed
in a two-test 13.408-second batch, after correcting the fixture's captured
history and using its existing snapshot helper. That frozen native capture
predates the cohort correction and does not establish the new history scenario.

The SQLite0032 source indexes are now exercised. EXPLAIN initially still chose
the event-type index and scanned unrelated acceptances; explicit selection of
the exact two new partial expression indexes produces expression-key searches.
The actual one-item source probe at 0/32/128 unrelated conversations now measures
approximately 200/200/200 VM steps for first-source selection, below one
100-step sample for duplicate detection, and 1,100/1,100/1,100 for selected graph
validation. The current-inventory ordering cost above is unchanged. The final
focused title/history group passed 9 tests in 4.262 seconds. These are SQLite
R&D observations, not native-plan evidence for the other four adapters.

The independently packaged startup-provider composition gate also passed:
`NativeStoragePackageTests.test_admitted_packaged_provider_composes_batched_conversation_titles`
in `tests/integration/substrate/runtime/test_core_storage_maintenance.py`
(1 test, 7.141 seconds). It copies the adapter and shared implementation into a
separate package, performs real inert inspection/admission and CLI initialization,
then runs the same title scenario through that selected provider. It also proves
the application service borrows the selected owner, creates no bundled default
database, and cannot reopen its retained provider after the selected owner closes.
The first attempt failed only because the test observer tried to re-import the
intentionally retired private package namespace; observation now uses the actual
loaded function objects. No loader visibility or product contract was relaxed.
The direct SQLite helper passed again after this observer correction.


### Shell request ownership review (2026-10-31)

Read-only review followed the two session-catalog owners through actual Shell
composition. Restoration stops and aborts the corpus observer, reads its baseline
revision and archived-inclusive catalog, publishes that baseline, and starts the
observer only after restoration completes. The observer refreshes catalog facts
on an actual non-feedback corpus advance or recovery from unavailable state; it
does not reload them for an unchanged observation or feedback-only ranking
change. Explicit archive/restore/creation reconciliation retains separate reads
for uncertain outcomes. No duplicate-query defect was established from merely
finding multiple `listAgentSessions` call sites, so no speculative frontend
cache or request-sharing layer was added.

Focused existing interaction verification ran from `shell/web`:
`node_modules/.bin/vitest run --environment jsdom
src/host/workspace/runtime/sessionCorpusObserver.test.ts
src/host/workspace/composition/WorkspaceChrome.interaction.test.tsx
src/host/workspace/composition/WorkspaceHistory.interaction.test.tsx`.
All 29 tests in three files passed in 2.94 seconds. The DOM emulator reported its
existing unimplemented `window.scrollTo` warnings; no test failed. Coverage
includes cancellation and stale catalog rejection, feedback-only observation,
actual tab switches without reloading model/tool configuration, onboarding
recovery, and explicit history lifecycle behavior. This is frontend ownership
and interaction evidence, not a claim that every backend catalog query has a
constant native execution cost.


### SQL Server historical prepared-record archive gate (2026-10-31)

The focused actual native case `SQLServerHistoricalRecordGuardRecoveryTests.test_old_native_archive_restores_forward_with_original_receipts_and_data` passed in 179.165 seconds on disposable capture `0u5yv_q0`. It created the predecessor OFF-guard prepared records and native backup, restored through the explicitly declared 0031+0032 workspace transformation, preserved original canonical receipts, records and references, published the authorized history/schema transition atomically before ordinary target-session admission, and proved a subsequent write. This also exercised the workspace-bound initialization lock and original operator backup custody corrections.

The source manifest `668f89a419a4539b3d131a0bd5a085830a485447cc593872c52978178b638394` was verified before and after. This was a frozen 0032 source with declared narrow overlays; it does not qualify later 0033–0035 migrations or their vector/query work. Native versions were SQL Server Express 17.0.1000.7, ODBC 18.06.0001, pyodbc 5.3.0 and Python 3.14.8; ODBC pooling was disabled before first connect. Sanitized evidence and artifact hashes are in `/private/tmp/brane-stage2-sqlserver-capture-0u5yv_q0/`. Exact cleanup confirmed the database, recovery workspace, disposable logins and private fixture file were removed. Prior failure evidence remains intact; no uncertain operation was replayed.


### Installed Memory pure-fact phase consolidation (2026-10-31)

The unchanged installed Memory workflow was measured separately from fixture
construction: observe with a canonical receipt, remount, recall, query, forget,
repeat forget, and empty recall. The initial content-free stack observation is
`/private/tmp/brane-memory-cost-0tdfxq7j/observation.json`. The six SQLite opens in
observe are cross-process generation-fence databases, not additional Core owner
connections; they remain in the observations and were not removed.

The original graph repeatedly opened a settings schema read, a settings value
read, and an exact Memory grant read beside the existing model-option resolver
phases. Facet preparation additionally acquired provider configuration separately
from participant revalidation. These pure consumers now use the exact selected
provider/history read already owned by each side of the actual resolver. Settings
schema and value share its before phase; Memory authority uses fresh raw grants
from its after phase and reruns the original exact predicate after successful
phase completion. Facet configuration uses the before phase, or the after phase
when initially preparing the database binding. Only detached raw facts and
immutable prepared bindings leave these phases. No dynamic model-option result,
permission decision, or storage session is cached across callbacks.

The corpus controller separately joins its before-callback configuration check
to the exact callback transaction. Its independent after-callback authority check
and fresh post-commit check remain. A diagnostic candidate that also reused the
callback snapshot after work was rejected: a repeatable snapshot can hide an
independent committed revocation. The accepted correction was proved on actual
PostgreSQL by committing plugin disable from another thread while the original
read snapshot still accepted its old configuration, then requiring the fresh
post-callback authority to reject and classify the operation as rolled back.
That focused case passed in native capture `0tc0_uqa` (the four-case batch took
8.752 seconds); source/plugin hashes and disposable cleanup were verified.

| Measured whole invocation | Reads before / after | Current-admission reads before / after | BEGIN before / after | Approximate SQLite VM steps before / after | Elapsed seconds before / after |
| --- | ---: | ---: | ---: | ---: | ---: |
| Observe | 833 / 583 | 465 / 232 | 381 / 205 | 1,010,000 / 545,800 | 5.238 / 3.801 |
| Recall after remount | 336 / 273 | 199 / 144 | 168 / 124 | 437,800 / 325,000 | 2.612 / 2.372 |

Final source is `/private/tmp/brane-memory-entry-source-_6l5hwg5/source`, with
manifest SHA-256 `9e7c115b57097b7dbd9a9a5d90fcba79513827d802091152d4f88ca9754cb225`.
The report is `/private/tmp/brane-memory-cost-9_rypa_6/observation.json`.
Source and plugin hashes were unchanged after execution; the meter was valid
with no observer errors. VM work is sampled at 100 instructions. These elapsed
times are individual local observations, not a latency guarantee.

Focused checks retain the real metadata callbacks (25 in observe, 12 in recall),
with separate before/after phases and independent confirmations. They assert
exactly two phases for facet participant revalidation, no independent
configuration/grant helper acquisition there, zero active Core leases at the
actual resolver, canonical revocation during the resolver being denied, and no
use of a grant acquired before failed phase completion. The existing child-gate
revocation, contract drift, controller rollback/outcome accounting and private
facet tests also pass. A fixture-only dropped selected owner in
`memory_observe_invocation_runtime._grant_authorities` was corrected by using the
already published provider for embedding authority; no production fallback was
introduced.

Remaining invocation costs are explicit, not a completion claim: the actual
metadata callbacks still account for 100/48 admission reads in observe/recall;
independent provider configuration checks around real database callbacks account
for another 30 in each. The final narrow correction removes the second full
participant rederivation around controlled database-owner construction: entry
derives once, while each of the three actual observe database callbacks still
derives separately. The apparent adjacent outer/facet pair remains: the outer
check surrounds an actual caller revalidation callback, and the facet acquires
a generation fence before its own check. That fence may wait; a pure local
comparison or unchanged database facts cannot establish that dynamic provider
metadata stayed current during the wait. This slice keeps both checks and their
ordering, without treating their metadata results as a cache. The 25/12 total
does not prove every other consumer cost irreducible. Bound model dispatch,
canonical model/Memory journaling, operational status and their currentness
checks remain separate consumers. No all-engine native performance result or
release qualification is inferred from this shared application-port change or
the one PostgreSQL revocation proof.

A final actual-selected no-child regression also passes (0.893 seconds): a valid
model-free recall participant and canonical grant use exactly one selected read
phase, invoke no metadata resolver, and leave no active lease. Valid dependency
constructors prohibit both query and document embedding children in one Memory
operation. Three older attempted fixture selectors failed before this code at
provider activation lookup; they are not included in the passing evidence.

The final source passed 10 `SelectedActualPluginTests` in 12.816 seconds and
27 controller/SQLite callback/child-gate checks in 8.228 seconds, with
`-W error::ResourceWarning`; 15 `MemoryProviderDatabaseFacetTests` also passed
in 6.179 seconds under the same warning policy (52 distinct tests in total).
The installed-plugin run sets
`BRANESPACE_MEMORY_PLUGIN_SOURCE=/private/tmp/brane-memory-cost-u0kjeg_7/memory`;
without this fixture input the actual-plugin class would skip. The new entry
regression asserts one entry derivation and three separate callback derivations
through the real successful observe operation. The preceding 595/283-read
observation remains in `/private/tmp/brane-memory-cost-g2gm6tzb/observation.json`
as evidence of the additional 12/10-read reduction, not the final measurement.

The independent notification review found an additional SQLite `UPDATE OR REPLACE`
edge: relocating an older attention identity onto a newer one could skip the
implicit deletion trigger and leave counters falsely complete. SQLite0033 now
rejects attention identity relocation and changes to notice unique coordinates;
ordinary read/dismiss updates remain unchanged. The exact two-notice runtime
regression passes. The MySQL decoder also explicitly checks the duplicated
publication coordinate. The final focused SQLite run passed 21 cases in 2.249s,
including a genuine previous-schema forward backfill; this supersedes the earlier
19-case count without expanding its native-engine claim.


### SQLite canonical insertion and source-cardinality integrity (2026-10-31)

An actual admitted SQLite runtime reproduced two replacement cases before the
new guards: `INSERT OR REPLACE` could replace a canonical event despite the
existing update/delete guards, and replacement of an existing message source
incremented its maintained count without a corresponding delete decrement.
Evidence remains in `/private/tmp/brane-event-replace-probe.json` and
`/private/tmp/brane-message-source-replace-probe.json`. A second exact predecessor
case proved that `UPDATE OR REPLACE` could relocate a source identity and remove
another source while leaving the count too high after its changefeed had been
cleared for rebuilding. That diagnostic transaction was rolled back.

Forward SQLite0034 rejects duplicate canonical event identities or sequences,
duplicate message-source insertion, and source identity relocation before SQLite
can perform an implicit replacement deletion. It repairs a preexisting physical
source-count mismatch once at migration and advances the revision witness.
Ordinary canonical append, eligibility updates, explicit projection rebuild, and
transaction rollback retain their existing paths. No connection-wide trigger
setting or new public contract was introduced.

All ten `SQLiteMessageCardinalityTests` and the existing vector publication
rollback and successor-replacement cases passed together in 2.734 seconds using
`/private/tmp/brane-scheduler-focused.py` on frozen source
`/private/tmp/brane-scheduler-heads-rd-d1nwgd9r/source`, manifest SHA-256
`ab3ad26666507bfef6588562eb88ea4d275811608c795dd5b5061572950b224f`.
The capture verified unchanged source hashes. Scoped Ruff passed. The earlier
failed capture `qmk94nji` is retained: its `INSERT OR IGNORE` test selected generated
columns without naming the seven insertable event columns; the corrected test
now reaches and verifies the intended native guard. This is SQLite integrity
regression evidence, not a new native-engine or release qualification claim.

### PostgreSQL intake and notification projections — native R&D closeout (2026-10-31)

Forward PostgreSQL0029 mirrors the protected structural intake locator contract:
all three canonical intake families, sticky structural/source/actor/scope defects,
exact explicit claims, missing-head refusal, and a one-time predecessor backfill.
Full domain validation remains with each selected owner. Bounded hash coordinates
retain full identity comparisons; the event lookup uses an immutable native hash
prefilter and never treats the hash as authority. The two accepted-title prefix
indexes retain the reader's full exact comparison. PostgreSQL0030 adds independent
physical notification counts, exact publication coordinates, generated attention
flags and ordered indexes. Page selection limits keys before hydration; readiness
compares physical counts with the separate application marker and indexed canonical
and attention frontiers. Both routines have fixed native namespaces and trigger-only
execution authority, including restoration of ACLs after native archive replacement.

Two independent fresh managed/personal catalog and archive derivations agreed in
`/private/var/folders/wk/6xxrr_7n3d9523zqxkz9trdr0000gn/T/brane-pg-vector-artifacts-evidence-ikh7lr0l`.
The actual profiles were copied without digest normalization: 189 tables;
migration digest `e9bed2ed8b0487ac1d956b97a7d0fa83e69d282c3c496b6049512d5ad0a8a458`;
catalog digest `39d0c6b1b7fc62cc82ece49c0b6853d3844e43e5e398fb05ee857930fd0bbe4e`.
The managed/personal native archive rosters contain 1461/1449 objects. Source and
cleanup receipts are retained beside each result. All runs used PostgreSQL17.11,
psycopg3.3.6, one CPU, 512 MiB memory and temporary data, and a 300-second test cap.
No live database, release qualification or dependent repository repin was involved.

The exact command prefix was
`BRANE_PG_PROFILE_ONLY=1 .venv/bin/python -B /private/tmp/brane-pg-vector-artifacts/run.py`.
Its arguments and content-free results are recorded in each artifact's report:

- `ikh7lr0l`: `native_schema_diagnostic.SchemaDiagnostic`,
  `native_catalog_capture.CatalogCapture`, `native_archive_capture.ArchiveCapture`;
  three cases passed in 7.371 seconds.
- `xlt3chjb`: the three structural/rollback/privilege/backfill cases in
  `test_intake_heads.PostgreSQLIntakeHeadTests` and notification production archive
  replacement passed. This nine-case run also preserved five failures, not a passing
  whole-run receipt: three reached a nonexistent PG graph-helper read method, one
  used a SQLite-only fixture column, and the title fixture lacked its captured pin.
- `5nwh1o1b`: the three corrected notification actual-port, page-work and forward
  backfill cases passed. The remaining title helper used a nonexistent PG UOW method,
  and the intake experiment's provisional native-buffer ceiling failed. Neither
  failure is relabeled as a successful gate.
- `21ls2c85`: notification empty inbox/unread and full one-item hydration after
  0/32/512 dismissed notices passed, with two application SELECTs per page and at
  most 32 native buffers per statement. The intake plan diagnostic retained its
  failed provisional buffer assertion and full content-free executed plan tree.
- `3rmle_zs`: `PostgreSQLIntakeHeadTests.test_actual_guard_uses_five_reads_across_terminal_histories`
  and the corrected `PostgreSQLSessionTitlePageTests.test_first_submission_page_preserves_native_content_and_bounds`
  passed in 13.408 seconds. The title result covers the captured current-history
  scenario, not the later separately changed historical-cohort scenario.
- `br7x0830`: `PostgreSQLIntakeHeadTests.test_current_canonical_owner_and_explicit_terminal_claim_remain_visible`
  and `test_native_archive_restores_heads_and_trigger_only_authority` passed in
  5.515 seconds. The former uses an actual valid routing owner, removes its physical
  projection inside a rolled-back savepoint, then verifies ordinary terminal
  exclusion and explicit claim inclusion. The latter restores actual head contents
  and proves the runtime trigger still operates without direct head DML authority.

These captures establish all six new PostgreSQL intake cases and all four new
notification cases through their focused native scenarios. They are not an
exhaustive or single frozen integrated qualification run. Both new modules are
registered in the test manifest; scoped Ruff and format checks pass.

The intake experiment retained the exact valid reserve/cancel baseline at
1/32/512 terminal owners. Application reads remain **5/5/5**, replacing the SQLite
baseline's 18/359/5639 history reconstruction calls through the shared reader design.
Fresh PostgreSQL routing-query work was 13/68/213 buffers. Actual plans showed
partial-index dead versions from the immediately preceding real mutations, not a
canonical event-history scan. A single explicitly recorded `VACUUM ANALYZE` of the
two affected projections took 11 ms, after which the same 512-owner query used
7 buffers; all five application reads and canonical results were unchanged.
Following the user's instruction to rely on the native engine's implementation,
this normal MVCC maintenance is reported separately, not hidden in setup or turned
into another application counter/cache. The provisional 64-buffer architecture gate
was retired explicitly; fixed application acquisition counts, current-result
correctness, corruption detection and custody remain required. No claim of constant
native internal work at arbitrary scale is made. The original failures, raw
pre/post measurements and source coordinates remain available for review.


### Bounded parallel query regression and test inventory (2026-10-31)

The existing four-reader query case synchronized inside all four borrowed
snapshots while holding a writer. That demanded five simultaneous root leases,
contradicting the approved two-active-root profile, and the exact frozen replay
failed at its three-second barrier (`rlop12sr`). The test now synchronizes the
four callers before acquisition; all four must read the promoted generation
while the writer remains open, using the owner's bounded queue. No production
capacity, deadline, or query guard was changed. All four query-concurrency cases
passed, including deadline expiry and result withholding after revocation.

The new current-intake module moved into the existing Agent Session execution
test package after the structure check found sixteen entries in the persistence
package. The seven unchanged intake cases and four query cases passed together
in 13.029 seconds from frozen capture `kleaxbnu`, manifest SHA-256
`8492396e67cf2df4be3d0af03c17c5adebc19c5610421bf481da3a555eb0d23a`,
with source hashes unchanged. Scoped Ruff passed. New PostgreSQL intake and
notification, Oracle serving-slot, vector-inheritance and current-intake test
modules are explicitly registered; module-assignment validation passed before
the final location adjustment and is repeated at closeout.


### SQL Server current-schema admission and notification slice (2026-10-31)

The separate current 0035 schema gate reached actual native catalog admission on capture `lgi88tzr` (source manifest `5f4a6e70832320cd3d3bdbad9ab8947827b685090b2d40e6700f89d78bc1710c`). The native catalog contained all 178 expected tables; catalog digest was `6f010866667f53bdf4d10539df63279e4738c549f144c5e6ec46cff888172573` and migration digest `ca2f10543a8feb96f4125b751ee75ee45847bb9dba6db040ef8774b5c2c1ae28`. This followed two preserved native failures: 0035's cross-column inline CHECK was moved to table scope without changing interval semantics, and 0034's private kind column changed from VARCHAR to the adapter's existing admitted NVARCHAR profile. Neither failure was replayed in its old fixture.

The subsequent OAuth scenario did not reach the resource-facts behavior: its test copy operation created the temporary home with inherited Windows ACLs before native private-home setup, which correctly refused admission. A fixture-only setup-order correction is queued. A temporary-directory cleanup PermissionError was also recorded; the old harness did not retain that generated leaf's identity, so no unknown Windows Temp directory was deleted. The SQL database, disposable logins and private fixture credentials were cleaned. Future native child temporary files are confined to each uniquely owned source stage. These results do not establish OAuth cache conformance, vector correctness or bounded query work.

The SQL Server 0037 notification candidate is implemented with protected physical counters, set-based atomic deltas, exact duplicated publication coordinates and ordered indexes. Its repository validates the completion marker once and selects the bounded attention-key page before payload hydration. The public API and canonical-event/evidence validation remain unchanged. A bounded peer review found no source blocker; 16 focused catalog/privilege unit tests passed. Three actual native selectors are authored for the public contract, native work at 0/32/512 dismissed rows, and populated predecessor backfill with caught missing-state/overflow failures. They are locally discoverable but skipped without the explicit Windows fixture. Native 0036/0037 initialization, these three cases, catalog/ACL proof and archive coverage remain pending. No final fingerprint profile or release evidence was regenerated.


### Explicit adapter components and contract inventory (2026-10-31)

The architectural check identified dynamic imports in the two new shared data
readers. Their choices were already restricted to five bundled adapters, but
module-name construction obscured that dependency. `FactComponents` and
`CurrentComponents` now use explicit lazy imports of exactly those existing
modules. No driver is imported merely by choosing a different adapter, no
plugin loader is added, and native SQL/decoder behavior is unchanged. All five
component pairs constructed successfully, preserve the supplied shared fact
components, and reject an unadmitted dialect.

The finite publication-port architectural test now includes the approved
`inherit_base` and `complete_batch` methods and verifies all five concrete
signatures. Its Python3.14 inspection requests string annotations because this
check validates callable arguments, including forward-declared port types.
That case passed in0.051s; scoped Ruff passed. The broader acquisition regression
first exposed a synthetic maintenance planner that lacked the new optional
warm-batch consumer argument; its owner corrected the fixture to explicitly
decline fusion. The original failed capture `ihio_ffv` remains preserved, and
the full affected acquisition replay is pending at this entry.

The corrected acquisition replay above passed all30 cases in12.975s from
`/private/tmp/brane-scheduler-heads-rd-p9zau5xx/source`, manifest SHA-256
`6ddaeef1762ef564398c636f0728c3886b2a3b2a6fca1fc62b6116e49af8e7d1`.
This includes actual SQLite cold/warm acquisition, deletion/recreation, competing
commit, rollback, cleanup failure and independent confirmation, plus native
decoder/query-part parity (which is explicitly not native SQL execution).
Source hashes stayed unchanged. The expected injected recovery warnings did not
fail their assertions.

### Warm batch observation review and matched measurement (2026-10-31)

The final warm-message path consumes already retained, exactly matching ranking
facts inside the existing host observation and materializes its bounded text
batch there. A cold ranking lookup, image or plugin-record materialization,
initial native preparation, and base inheritance retain their required separate
boundaries. The batch is released only after independent grant and source-revision
confirmation. This removes one adjacent observation without retaining a database
lease through a provider or model call.

Root reviewed the seven-file change against its immediately preceding source,
the production call paths, and the five warm/cold/native-boundary and concurrent
mutation regressions. No additional material issue was found. The preserved
`15izrlrv/focused.log` records the two final adversarial cases passing in3.815s:
source mutation and grant revocation after capture both prevent embedding dispatch.

The same frozen scenario with the prior preparation path restored as its control
used586 reads and131 BEGINs; the candidate used570 reads and127 BEGINs. Both used
20 commits, opened zero additional physical connections, and peaked at three
live connections. Approximate SQLite VM work changed from481,300 to470,500; single
instrumented runtimes were2.722s and2.634s, respectively. These times are observations,
not statistical latency claims. Exact reports are
`/private/tmp/brane-scheduler-heads-rd-15izrlrv/control-indexing.json` and
`candidate-indexing.json`. The whole approved correction remains open pending
the remaining native and integrated workflow checks.


### Oracle notification forward slice — resumed R&D checkpoint (2026-10-31)

The preserved Oracle0032 draft is now installed as the forward migration
`substrate/0032_notification_projection_state.sql`, registered in the immutable
migration inventory, and declared in the exact fixed-table and runtime-protected
inventories. The native adapter already uses the protected physical counts and
bounded attention-key selection before hydration. The migration adds the same
independent physical-count evidence and publication-coordinate constraints as the
other adapters; it does not change canonical notification ownership or expose
write authority on the new state table to runtime users. Its final fingerprint
will be derived from actual native catalogs, not inferred from another engine.

Four focused Oracle cases are authored: real notification ports and runtime
protection, current inbox work after dismissed history, populated predecessor
backfill, and actual Data Pump replacement preserving state, trigger authority,
new publication and refusal of the prior history. These native cases remain
pending at this checkpoint. Local validation ran
`.venv/bin/python -B -m unittest tests.unit.substrate.storage.schema.test_oracle_setup_privileges tests.unit.substrate.storage.recovery.test_oracle_native_archive tests.unit.substrate.storage.recovery.test_oracle_archive_vectors`: 35 tests passed in0.229s,
with scoped Ruff and formatting checks passing. The initial local run preserved
five failures from a synthetic setup fixture that omitted the already-required
owner-only DBMS_CRYPTO probe. The fixture now represents that query and verifies
that missing owner authority and excess runtime authority remain rejected.
The runtime notification-state grant and column-grant rejection also have focused
coverage. No production privilege guard was weakened.

The resumed MySQL native batch preserved an infrastructure failure before
producing candidate intake evidence: native1114 (table full), server exit2 and
OOMKilled=false. The owned disposable container was removed. Oracle subsequently
reported the same Docker storage exhaustion; native work is paused while the
fixture owner diagnoses that shared resource. No engine capability or query
correctness conclusion is inferred from this failure.


### Resumed plugin boundary and title verification (2026-10-31)

The exact packaged startup adapter/title gate passed again on current frozen
source: `NativeStoragePackageTests.test_admitted_packaged_provider_composes_batched_conversation_titles`,
1 test in 10.827 seconds, capture `brane-scheduler-heads-rd-6hhg681s`, source
manifest `3b18954c3eff5a7afaccd45e3899c52a7086f440783fc0f71f40871dfddb674b`.
It exercises inert package inspection/admission, actual CLI initialization,
the independently loaded adapter, batched titles, borrowed service closure,
absence of a bundled fallback database, and refusal of the retained provider
after its selected owner closes. Captured source hashes remained unchanged.

PostgreSQL's initial-current-history title case passed on the current cohort
reader in 3.839 seconds, capture `brane-pg-vector-artifacts-evidence-z_9gttt7`.
The existing disposable harness ran the exact
`PostgreSQLSessionTitlePageTests.test_first_submission_page_preserves_native_content_and_bounds`
selector with `BRANE_PG_PROFILE_ONLY=1`. Core, harness and captured plugin hashes
remained unchanged; container and credential cleanup succeeded. PostgreSQL17.11
and psycopg3.3.6 used the existing 512MiB/one-CPU/tmpfs fixture. The preceding
sandbox Docker refusal did not create a fixture. A subsequent startup timeout
also did not enter tests: explicit inspection confirmed its exact generated
container name did not exist. Those failures remain preserved. This passing
case has initial history; it does not prove the newly authored explicit
PostgreSQL post-transition title case, which remains pending native execution.

The older generic-app and synthetic external-route failures were replayed
against current source before claiming plugin preservation. The false-valued
provider already delegates `phase_session`; the external protocol fixture
already captures actual selected storage while supplying its synthetic catalog.
No further product or fixture change was needed. An initial frozen replay lacked
its explicitly required sibling CRM/ERP sources and stopped at fixture setup;
the corrected R&D runner captures the current declared plugin bytes and verifies
their hashes before and after execution.

`/private/tmp/brane-plugin-focused-current.py` ran three focused cases in
5.920 seconds (capture `brane-scheduler-heads-rd-1t_0e5pq`, source manifest
`4b7785a70b295b538df1b5a79875ea37d42bb478b523209c4929993d84c27957`):
false-valued provider/history retention, synthetic external query/read/create,
and the installed CRM external query with exact selected connection and grant.
Nine additional cases passed in 10.026 seconds (capture
`brane-scheduler-heads-rd-33j0f8oh`, source manifest
`f5a0e0d064a620271f3a25c519eecd9a7e660c6185c5d848e734b39f7ef295ca`).
They prove return-to-local preserves its private dataset, external uncertainty
is neither replayed nor mirrored, unavailable external authority does not
fall back locally, connection drift prevents dispatch, the runtime retains its
selected storage, vault/provider entry holds zero selected native leases,
post-RPC history drift withholds the response, and a replacement connection
cannot retarget identical record IDs. The exact selector names and results are
in each preserved `focused.log`; Core and CRM/ERP hashes remained unchanged.

These are actual installed plugin/host and selected SQLite lifecycle scenarios
with controlled remote transport, not evidence from a live external database,
an all-engine plugin cost matrix, or release qualification. The unavailable
remote outcome remains unavailable and an uncertain mutation remains unknown.

The PostgreSQL current schema profiles are installed in implementation source,
not only in a test overlay. A read-only comparison found the on-disk
`fingerprint_profile.json` equal to both independently derived `catalog-1.json`
and `catalog-2.json`, and `archive_profile.json` equal to both native archive
captures from successful capture `ikh7lr0l`. All 30 current PostgreSQL migration
SQL hashes still match that capture. Its native receipt is valid (three tests,
zero errors/failures/skips). The machine-readable comparison is preserved in
`/private/tmp/brane-pg-current-profile-source-proof.json`; no profile rewrite or
release-qualification operation was necessary.


### Same-owner concurrent workflow rehearsal (2026-10-31)

A new focused integration case uses one disposable SQLite home and one selected
physical resource owner for four independent HTTP-submitted Agent Session turns,
actual installed Local Vector reconciliation/index publication/HTTP retrieval,
and four concurrent `ScheduledTasks.claim_due` callers. The Agent Run lifecycle,
conversation history and terminal messages are canonical; the external model
response is a controlled wait, as in the existing concurrent-worker fixture.
The scheduler uses its existing deterministic calendar fixture and proves one
exact durable reservation. Scheduled execution and OAuth are outside this mixed
case and retain their separate verification lanes.

The initial composition correctly failed worker recovery because the standalone
vector fixture seeds source facts without complete Agent Session turn projections
(`cuowuiv7`). The combined fixture now creates its seed messages through actual
session submission and worker completion; no production validator was relaxed.
A full SQL profiler then exceeded the controlled model wait in `ph07qxd2`.
The concurrent case now observes physical opens, selected-owner leases and effect
boundaries directly, leaving SQL/VM measurements to the existing isolated workflow
experiments. A later assertion mistakenly applied the five-live-handle ceiling to
seven distinct transports used over the complete run (`lot7g89o`); it was corrected
to the actual simultaneously owned count. Healthy native profile replacement is
not an additional live connection.

The final case proves that every physical SQLite open becomes a transport borrowed
from the one selected owner, including attempts to open a one-shot connection
inside an existing lease. It checks absence of a lease in each effect's execution
context while allowing unrelated workers to borrow concurrently. All four turns
remain running through indexing/query completion and then settle successfully;
the projection Job completes and its published result contains the target message;
exactly one scheduler occurrence is reserved. The owner ends with no active
leases, admission waiters, cleanup failures or failed closures. After consumer-first
shutdown, every retained native connection rejects access as closed and the owner
holds zero transports.

The mixed case and all three existing worker-concurrency regressions passed in
20.595 seconds from frozen capture `/private/tmp/brane-vector-rd-t1iq33o2`, source
manifest SHA-256 `ab28acd5c002ba6eb4bcfd8bfe916f2840919249ae3fe25a71f4d12bcf270942`.
After strengthening the physical-open membership assertion and formatting, the
exact mixed case passed again in 8.392 seconds from
`/private/tmp/brane-vector-rd-h3y7on0a`, source manifest SHA-256
`e668c4a8dfaff2d81c77f607a9ce43a3d7f50fe36bfbfec1560a284881d5a447`.
Both Core and sibling plugin source hashes remained unchanged during each run.
The final mixed production window took 5.4615 seconds and observed **one owner,
five simultaneously owned connections, seven distinct transports over the run,
four controlled model waits and six effect boundaries without a current-context
lease**. These elapsed times are individual diagnostic observations, not a latency
benchmark or release qualification.

The exact runner commands were `.venv/bin/python
/private/tmp/brane-vector-integration.py
 tests.integration.agents.session_execution.test_mixed_storage_workloads
 tests.integration.agents.session_execution.test_concurrent_worker` and the same
command with only `test_mixed_storage_workloads` for the final strengthened replay.
Scoped Ruff, formatting and whitespace checks passed. The optional selected-provider
parameter in the canonical Run test helper ensures setup and settlement reuse the
injected owner; existing callers preserve their prior behavior. No production
code or runtime capacity was changed for this rehearsal.


### SQL Server immutable-refusal replay (2026-10-31)

The two remaining vector-port failures were test lifetime errors: the test
swallowed the native trigger refusal inside the transaction even though SQL
Server XACT_ABORT had already ended it. The shared test helper now observes the
whole SQL Server transaction, requires the preserved rollback-unknown outcome,
and verifies its original SQLSTATE 42000 plus exact native 50024 or 50026 refusal.
Other adapters retain their existing native-error assertion placement. Every
refused mutation is followed by a new selected read proving that the vector or
retirement receipt remains unchanged. No production transaction behavior was
changed or uncertain outcome reclassified.

The two SQLite cases passed in 0.585 seconds; scoped Ruff passed. The actual
SQL Server replay passed both cases, zero skips, in 68.968 seconds from capture
`/private/tmp/brane-stage2-sqlserver-capture-jms_a8hb`, source manifest
`1a4c0edf8ec3eef8fe1183859a699ccf0d3fa686c1b6cf6f6ac2c2795c5f1010`.
Two independently initialized native catalogs matched, all 6743 captured source
and plugin files remained unchanged, and the child left zero temporary entries.
The exact databases, disposable logins and private fixture files were removed.
Together with the six passing cases in 014q9swm, this closes that eight-case
vector scope across two explicit frozen captures; it is not a single current
release-qualification result. The earlier failing native evidence is retained.

### Combined concurrent workflow including OAuth (2026-10-31)

The final combined scenario was then extended to include an actual OAuth refresh
on the **same home and same selected resource owner**; this supersedes the
no-OAuth scope of the captures above. It reuses the existing selected OAuth fixture
for real plugin registration, metadata discovery, user-review approval, callback
exchange and private credential custody. Socket responses and the private vault
are deterministic test substitutes. After both plugin families are activated,
the OAuth mount uses the final release inventory. No capability, grant,
recipient, callback or refresh-currentness validation is bypassed.

The refresh runs as a sixth concurrent lane beside the four scheduler contenders
and Local Vector work, while all four Agent model responses remain controlled.
It proves exactly one token HTTP dispatch, successful durable operation,
unchanged authorization binding, pointer revision increment by one, cleared
operation lease and agreement with independent canonical history replay. Actual
OAuth token transport and credential read/write entry join the effect-boundary
lease checks. The four Agent turns subsequently complete and the selected owner
still drains and closes all native handles.

Command `.venv/bin/python /private/tmp/brane-vector-integration.py
tests.integration.agents.session_execution.test_mixed_storage_workloads` passed
one test in **18.629 seconds**, including setup and cleanup, from frozen capture
`/private/tmp/brane-vector-rd-16np2rkr`, source manifest SHA-256
`8769ef86afe6a12f51f900bfe953d66ea72f201323e053e3e2d0a0ed46263148`.
Core and sibling plugin source hashes were unchanged. The combined production
window, including submission/startup/settlement, took **9.9249 seconds** and used
**one owner, five simultaneously owned connections, seven distinct transports,
four controlled model waits and nine effect boundaries with no current-context
lease**. The existing ten-second controlled model-wait ceiling was unchanged.
Scheduled dispatch remains outside this particular test; its concurrency result
covers exact durable occurrence reservation. This is focused disposable R&D,
not release qualification or a statistical latency result.

### Architecture, inventory and review checkpoint (2026-10-31)

The final review found a stale native recovery test importing the retired
physical-DROP fault helper. Its two scenarios now exercise atomic binding
retirement across actual replacement: shared indexes and the other generation's
rows survive, exact completion evidence survives, and lost acknowledgement does
not authorize replay. The four engine-specific cases import and discover;
their focused PostgreSQL/Oracle native execution remains separately recorded.

The expanded ADR-175 text also exceeded its executable review-length check.
Editorial consolidation reduced it from449 to399 lines and4324 to3811 words,
preserving the accepted decisions, reciprocal metadata and exact native/setup
authority clauses. The register no longer needs its temporary length exception.
No threshold or architecture boundary was relaxed. The59 relevant identity,
storage-composition, setup, forward-recovery and baseline governance tests passed
in1.390s (`/private/tmp/brane-adr175-editorial-check-final.log`).

`tools/repository/architecture_guard.py --check` passed over7598 source files and
1357 Git-owned directories, with540 advisory warnings and no hard violations.
Discovery and exact test-inventory validation passed for1949 modules and25176
tests; this loads tests but does not execute the product suite. The ordinary test
manifest counts/digests were updated, with no release compatibility-lock change.
Inventory digest: `4bc245e3acf802d6916f944c2170360f9d10e76bb328076cb40ebc795dbb53fa`.

Ruff passed on all885 Python files changed or added relative to the captured
start-of-task content manifest; `git diff --check` passed. Root reviewed the
same-snapshot MCP acquisition correction and the complete OAuth-inclusive mixed
test, and checked remaining application-layer selection sites for explicit
standalone ownership versus injected borrowing. These are scoped R&D checks;
the remaining native migration/admission/restoration results are still required.

Three additional installed-CRM revocation checks passed in 4.155 seconds from
capture `brane-scheduler-heads-rd-wo5pguj3`, source manifest
`2f91f5ba454cd4345cdcb257214637e1f19dd753ae2cb0c493380185b68ccf14`:
a revoked grant prevents secret read and dispatch, revocation during a remote
read withholds its response, and regrant cannot resurrect that in-flight read.
Core and captured plugin hashes remained unchanged.

The first authored PostgreSQL post-transition title test attempted a *new
personal submission* after the transition and failed before reading titles
(capture `ajfqwrt4`, one error in 3.371 seconds; exact cleanup and unchanged
source hashes). This expectation exceeded the existing native personal profile.
The HEAD implementation already rejects non-initial personal execution and
queue admission, and the explicit regression
`PostgreSQLPersonalPendingTests.test_restored_history_cannot_reinterpret_personal_queue_control`
requires that refusal. The prior structured-content R&D record also explicitly
states that restored data remains inspectable while replacement-history personal
execution remains fenced. ADR-175 does not turn recovery evidence into completion
of that execution profile. No production guard was removed or weakened.

The new test was corrected to create accepted title data under its supported
initial personal profile, publish a canonical transition, then read the old
titles through the freshly pinned batch interface. Its current name is
`PostgreSQLStorageHistoryTests.test_first_submission_titles_remain_readable_after_history_transition`.
The existing queue refusal will be rerun alongside it. This correction verifies
read-only historical data access; it does not add new-history personal execution.


### Saved catalog currentness: remove one same-snapshot replay (2026-10-31)

The final source review found a concrete residual duplicate behind the public
MCP/Profile path. `observation_at` and
`saved_observation_with_readiness_and_authorization` loaded the exact canonical
operation through `historical_observation_at`, then `_require_observation_current`
called `get` for that same operation again inside the unchanged read snapshot.
No provider callback or effect separated those reads. PostgreSQL's `get` performs
five set reads; the analogous path existed in all five adapters.

An actual SQLite regression in frozen `1t3s1vit` reproduced two operation
acquisitions and 21/22/21 SELECT/WITH executions for ordinary observation,
saved/latest readiness and saved/pinned readiness respectively. The five stores
now use a private helper for currentness of a canonical operation already loaded
in the caller's snapshot. Public currentness still reacquires detached expected
facts. Recipient/authorization checks, exact observation identity and permanent
later-mismatch quarantine remain unchanged; no permission result, snapshot,
engine branch, migration, public port or cache was added. Every SQL literal in
the five stores is byte-identical before and after this slice.

The same actual scenario now performs one operation acquisition and 12/13/12
reads. Its content-free report is `/private/tmp/brane-catalog-current-after.json`,
generated by `/private/tmp/brane-catalog-current-observe.py` against immutable
`/private/tmp/brane-scheduler-heads-rd-zx5toue0/source`. The regression also proves
that public currentness independently reloads, and rejects graph corruption
committed after the earlier observation. These counts establish SQLite execution;
no new native SQL or all-engine timing claim follows from the shared control flow.

The focused replay ran the catalog parent-read and persistence modules plus
`SavedCatalogConjunctiveReadTests`: twenty of twenty-two cases passed in capture
`zx5toue0`, manifest `2196d05660f4c82871df6c98694c3e9ca81173b72a12a4b0221cdac883882410`.
The two failures reproduced on the preserved pre-change source in 10.135s:
one old corruption fixture was stopped by the now-present current-state append
projector, and one cleanup fixture replaced a new-connection factory even though
the selected owner reused an existing handle. The corruption fixture now explicitly
bypasses only that application projector to inject its intended invalid history.
The cleanup fixture now loses completion after the real selected snapshot rolls
back, and separately delays selected lease completion beyond the fixed deadline;
it no longer requires physical closure of every borrowed connection. Both exact
cases passed in 10.260s from `vww92o4h`, manifest
`231a00fb4e37fdd5b4e6dba5de6f6ac5ae72cc5697233ca34e99d6c7b7dedd05`.
Thus all22 distinct focused cases pass across the captures, including actual
OAuth selection/connection mutation during provider materialization, failed read
completion, expiry, corruption and unchanged journal semantics. No failed batch
is relabeled a complete passing batch.

The earlier replay also exposed a class-shared fixture retaining its loading
result after the first mounted runtime had correctly closed that owner. The
fixture now stages once and loads a fresh runtime per case; no production
closure guard changed. The sandbox's initial loopback-bind refusal is preserved;
the authorized replay uses only the existing temporary 127.0.0.1 HTTP fixture.
Exact command prefix: `.venv/bin/python /private/tmp/brane-scheduler-focused.py`.
Selectors, output and unchanged-source receipts are in the captures' `focused.log`.
Scoped Ruff, test formatting, SQL-literal equality, syntax, source-size and
whitespace checks pass. Review diff: `/private/tmp/brane-catalog-current-review.patch`.

The corrected PostgreSQL historical-title read and the existing personal-queue
refusal passed with the two updated native vector-retirement restore cases in
one four-case run: 12.566 seconds, capture `lgvselld`, source manifest
`bf588ed30b2ff00fc73974367120085731b82eeb1f54afd5f49ebf9abde3e2a3`. The command was
`.venv/bin/python -B /private/tmp/brane-pg-vector-artifacts/run.py` with these
exact selectors:

- `tests.integration.substrate.restore.native.test_history.PostgreSQLStorageHistoryTests.test_first_submission_titles_remain_readable_after_history_transition`
- `tests.integration.agents.pending_inputs.test_queue.PostgreSQLPersonalPendingTests.test_restored_history_cannot_reinterpret_personal_queue_control`
- `tests.integration.substrate.restore.native_vectors.test_cleanup.PostgreSQLNativeCleanupRecoveryTests.test_retired_binding_and_shared_objects_survive_actual_replacement`
- `tests.integration.substrate.restore.native_vectors.test_cleanup.PostgreSQLNativeCleanupRecoveryTests.test_lost_retirement_reply_keeps_durable_completion_across_actual_replacement`

The current installed catalog/archive profiles admitted directly. The vector
cases use actual native archive replacement and preserve shared physical
objects, unaffected base binding/rows, logical retirement and its durable
completion after a lost reply. The PostgreSQL17.11 vector fixture retained its
512MiB/one-CPU/tmpfs bounds and 300-second test cap. Source, harness and captured
plugin hashes stayed unchanged; exact container and credential cleanup succeeded;
no OOM or disk-full condition was observed. The native lane was serialized with
the other engine operators. Full log:
`/private/tmp/brane-pg-historical-title-cleanup-final.log`.


### MySQL current-intake indexes and notification admission completion (2026-10-31)

The retained native intake diagnostic showed a concrete query-plan defect: at
512 settled routing owners, the two current-head branches selected the primary
key by kind and visited historical rows. The instrumented guard recorded 1,075
row reads, of which 1,033 belonged to the routing candidate query. The shared
reader now names MySQL's already declared current-session, current-origin and
projection indexes and uses the projection's exact generated candidate predicate
without the redundant state expression. Other engines' SQL is unchanged. The
projection column remains invisible to typed row consumers; current canonical
owners, malformed candidates, explicit terminal claims and independent owner
audits retain their existing checks.

The corrected actual MySQL case recorded 175/51/51 row reads at 1/32/512 settled
owners, including the cold first observation and existing guard/diagnostic work.
The routing candidate query used 9 reads at 512 owners; its native plans selected
the declared current indexes. The four current-intake SQL calls stayed fixed.
The second intake adversary also passed, including deleted projections, moved
scopes and unknown states. The actual notification archive replacement preserved
state and trigger-only routine permissions, and the current-history session title
page passed. These four cases passed within the five-case 97.556-second run; its
remaining failure was a new predecessor-backfill fixture opening an uninitialized
namespace through ordinary admission. That fixture now uses the existing
`namespace_required=False` initialization path. Its exact isolated rerun passed
in 20.848 seconds. No production admission check was weakened.

The first fresh fixture had stopped with MySQL error 1114 and an unconfirmed
rollback after the server exited. Oracle independently reported ENOSPC; read-only
diagnostics found Docker's VM disk full while the host had 4.4 TiB free. The
failed run is retained in `/private/tmp/brane-mysql-finish-native.log`. Subsequent
fixtures used exact private host-backed data directories, the same cached MySQL
8.4 image, TLS and 2-CPU/4-GiB caps. Only owned containers and host directories
were removed. No unknown Docker volume was pruned. This fixture storage change
means elapsed times are not a matched performance comparison; row counts,
correctness and source hashes remain directly observed.

The twice-derived actual 0031 profile is now installed in the adapter. Its
migration digest is
`e69ec5bdf2828c6ea0975f33346414d867515cd3a8fc6d6ea38c50ca8dbaeec6`,
its catalog digest is
`5841f1af69b59d8ffd27d3c93fe1166fdf5c66361c942b843e3b22126468f618`,
and its exact inventory contains 181 tables. Before installation, the current
migration digest and inventory matched the measured profile. The only concurrent
MySQL source difference was the separately reviewed canonical-observation reuse
in `tools/catalog_operations.py`; migrations, catalog definitions and privileges
were unchanged. A fresh capture then passed two cases in 21.025 seconds using
normal resource lookup without a profile override: actual selected-provider
notification behavior and rejection of an extra native table.

Evidence is retained in `/private/tmp/brane-mysql-finish-1793446725627560000`
(with the successful partial replay log `/private/tmp/brane-mysql-finish-r2-native.log`),
`/private/tmp/brane-mysql-backfill-1793447298767902000`, and
`/private/tmp/brane-mysql-admission-1793447642993064000`. Each native replay
reported zero skips and unchanged source hashes; the final capture manifest is
`2043bc2c7fa14588a2f6d84b83fd23ab7c09e32f7c6e7417793225e1cfcd32ae`.
The exact commands were `.venv/bin/python -B` followed by the corresponding
`/private/tmp/brane-mysql-finish-r2-launch.py`,
`/private/tmp/brane-mysql-backfill-launch.py` and
`/private/tmp/brane-mysql-admission-launch.py`. Seven SQLite current-intake
regressions also passed in 12.209 seconds. Scoped Ruff, formatting and diff checks
passed. This is focused R&D conformance evidence, not release qualification.


Oracle r28 initialized and compiled the current migrations, then correctly stopped
at the closed catalog admission boundary: the new `NOTIFICATION_ATTENTION`
`INBOX_STATE` and `UNREAD_STATE` virtual NUMBER columns were not yet declared in
that reader's exact allowlist. The content-free evidence is retained at
`/private/tmp/brane-heads-oracle-source-1og71yh3/native-profile/catalog-failure-metadata.json`;
no behavioral case ran and no native success is inferred. The reader now admits
only those two exact table/column pairs, with NUMBER type and virtual flag YES.
Generated expressions remain in the complete catalog fingerprint. Two focused
unit cases verify their admission, rejection of another table/name/type/virtual
flag, and rejection of a changed expression against the admitted fingerprint.
The three local Oracle setup/archive/catalog modules passed all37 tests in0.221s;
scoped Ruff, formatting and diff checks passed. The native owner has the stable
source for the next independently captured catalog replay.


### SQL Server payload custody and remaining native diagnostics (2026-10-31)

Capture `007rerhu` passed the four exact native record replacement, bounded
Memory rebuild, replaced-private-payload collection and cross-Job payload custody
cases in 120.989 seconds, zero skips. Its source manifest is
`1a418678405b56e0a9d5a150580c70d2debeb06977570f5cc620c8c0b2684b4a`.
All 6743 captured source/plugin files stayed unchanged, four independent schema
profiles agreed and the child left no temporary entries. Exact database/login/
credential cleanup succeeded for all four fixtures.

The separate `vxsty0iq` work/context batch completed in 230.868 seconds and is
retained as a mixed result: four current context-selection semantics passed;
two observation cases failed because the mutation-profile comparator did not
recognize the native `CREATE   TRIGGER` rendering of `CREATE OR ALTER TRIGGER`.
All 177 actual trigger definitions had that same prefix difference and no other
body or flag difference. The native work diagnostic also mixed compile and warm
reads: at zero unrelated operations the two samples were 209/3 logical reads;
at 32 they were 35/35; at 512 they were 200/16. This does not establish history
scanning or justify an engine-internal performance gate. The corrected diagnostic
separates warmup and inspects the final indexed path; its replay is pending.
The original failures and full content-free captures remain available.

The first current 0036/0037 gate (`j3zfnezv`) stopped during DDL with native
SQLSTATE 22003 / error 220, before catalog admission or application behavior.
A one-case diagnostic capture will identify the exact migration and numeric
overflow. Both task-owned fixture databases and credentials were removed.
These entries make no current-schema or complete-workflow success claim.

The follow-up diagnostic `zmxbshus` identified the exact failed statement as
`0036.0010`, SHA-256
`8a73828fc467383638aabf68584d063347e23791877f7e2459e79d1a6e5ecb83`.
Its negative missing-type sentinel was being coerced to native `tinyint`, which
cannot represent -1. The three intake families now explicitly widen JSON type
values to int before selecting that sentinel, in both backfill and live trigger
paths. No candidate membership or validation rule changes. The failed fixture
was cleaned, and corrected native replay is pending.


#### Portable saved-catalog hydration contract (2026-10-31)

The same final control-flow correction now has one inherited actual-provider
regression in `SelectedCatalogJournalContract`:
`test_saved_currentness_hydrates_once_and_public_currentness_reloads`.
It prepares and observes a real canonical catalog, opens three separate selected
snapshots for ordinary, saved/latest and saved/pinned observation, requires one
canonical `get` in each, and checks identical operation/readiness output. A fourth
new snapshot passes the detached operation to public currentness and requires
its fresh canonical load. The test performs no native SQL rewriting or per-engine
instrumentation; the separate SQLite corruption and callback-authority cases above
remain intact. No new test module or production change was added in this follow-up.

| Actual selected engine | Focused result and frozen evidence |
| --- | --- |
| SQLite | 1 passed in1.335s; `fn_sczu8`, manifest `5c934d3bc50135fbbe5829321acdd9993d22ee4f2c4303cc819abd3d78914b6e`; unchanged source. |
| PostgreSQL | 1 passed in3.408s; `brane-pg-vector-artifacts-evidence-ltpfd1f_`; normal installed profile, unchanged Core/task/plugin hashes, exact container/credential cleanup, no OOM or disk-full report. |
| MySQL | 1 passed in12.887s; `brane-mysql-mcp-close-1793448397002882000`, manifest `dd731add0a7afd32768d6546320ca3a5bbee9a06c56e96c2f7a37733042f261e`; normal installed profile with no override,6,864 unchanged source files, exact container/private host data/credential cleanup and OOMfalse. |
| Oracle | Exact inherited case passed in normal-profile capture `6_f848qw`, manifest `dc652d14c6e4cd4a619f7571d6a2772ded1a9af4fbe83dd08773029f837ae550`; source hashes unchanged, exact container/private host data cleanup, OOMfalse. Individual elapsed was not recorded. The four-case177.292s batch had three passes and a separate native notification-import error; it is not a whole-batch pass. |
| SQL Server | Exact inherited case queued in the final normal-profile native batch after coherent0036/0037 admission; no pass is inferred yet. |

Logs are `/private/tmp/brane-catalog-native-contract-sqlite.log`,
`/private/tmp/brane-pg-mcp-currentness-final.log` and
`/private/tmp/brane-mysql-mcp-close-native.log`. The native launchers were
`.venv/bin/python -B /private/tmp/brane-pg-vector-artifacts/run.py` with the one
`PostgreSQLCatalogJournalTests` selector and
`.venv/bin/python -B /private/tmp/brane-mysql-mcp-close-launch.py` respectively.
These are focused R&D control-flow/interface results, not whole remote-invocation
performance qualification. Scoped Ruff and formatting passed the shared test.


Oracle's exact MCP result above is retained in
`/private/tmp/brane-oracle-installed-profile-archive-r30-tests.log`; its launcher
log has the corresponding `-launch.log` suffix. The separate notification IMPORT
returned ORA-39083 and retained `outcome_unknown`. That failure remains under its
own native diagnostic; it neither invalidates the completed MCP assertion nor
establishes a passing restore gate. No individual MCP duration is inferred from
the aggregate batch duration.

SQL Server current-schema diagnostic and profile derivation (2026-10-31):
all 41 new 0036/0037 statements compiled on the actual engine in a single
explicit transaction in `0zgaq8q_`; rollback was acknowledged, the 0035 catalog
was unchanged, and immutable source hashes remained exact (20.227s). Normal
migration then exposed two accepted-turn computed prefixes inheriting the
installation collation. The three intake prefixes and both accepted-turn
prefixes now explicitly use the existing required binary UTF8 collation;
strict catalog admission was not relaxed. Both task-owned fixtures were removed.

The corrected normal-migration capture `znx3_8jr`, source manifest
`0b33f7f57f3b7a2ca524dce30548c44baa6b9daea0ea6e64ab9882692024ab6c`,
produced two independently equal strict current catalogs (180 tables). The actual
profile is now the repository admission profile: catalog digest
`67c731d5ef7ac6eb71cdb45e65ac71e91abadd9300da4f60392b6a26c2535258`,
migration digest
`66d887c024b781bfe66b1a97d4e19411c67589ef52983259c9ea1c32a0f4d9ab`.
The intake structural/actor/scope/duplicate/rollback case passed in 25.193s.
The notification case failed only when its fixture reread through the same
invalidated session after deliberate native refusal; its corrected fixture now
uses a fresh selected session for each refusal and durable reread. Production
rollback uncertainty is unchanged. The mixed batch took 70.245s, verified all
6,748 captured source/plugin files unchanged, left zero temporary entries, and
both exact databases/logins/credential files were removed. Full-current source
and default-profile replay of the remaining seven current cases is pending;
this mixed capture is not reported as a passing whole batch.

### Final mixed-capture applicability and portable test import (2026-10-31)

Read-only reconciliation of `brane-vector-rd-16np2rkr` found zero mismatches
between its preserved files and `source-manifest.json` (manifest SHA-256
`8769ef86afe6a12f51f900bfe953d66ea72f201323e053e3e2d0a0ed46263148`).
All five production MCP catalog adapters and the mixed workload test already
match the current working files exactly. The 21 subsequent source/test changes
are native MySQL/Oracle/SQL Server profile or migration corrections and separate
fixtures, including the test import correction below. No SQLite production or
mixed-workflow helper changed. The MCP correction therefore does not invalidate
the recorded 18.629-second mixed result; no mixed rerun was needed. This is an
applicability review, not a claim that the entire current tree was that capture.

The final SQL Server harness exposed an unrelated portable-test import defect:
`test_application_contracts` imports the managed HTTP contract, which imported
`test_managed_turn_admission`, which eagerly loaded SQLite's POSIX `fcntl` lock
implementation. The single `SQLiteManagedNamespace` import now lives inside
`SQLiteManagedTurnAdmissionTests.prepare_storage`, its sole consumer. No locking
implementation, production behavior or native profile changed; no platform stub
was introduced. An import probe that explicitly raises `ModuleNotFoundError`
for `fcntl` reproduced the old failure and then imported the SQL Server module
and its inherited MCP selector successfully after the correction. The exact
probe body was run with `.venv/bin/python -B -`:

```python
import builtins
import importlib
original_import = builtins.__import__
def without_posix_locks(name, *args, **kwargs):
    if name == "fcntl":
        raise ModuleNotFoundError("No module named 'fcntl' (Windows import-boundary probe)")
    return original_import(name, *args, **kwargs)
builtins.__import__ = without_posix_locks
module = importlib.import_module(
    "tests.integration.substrate.restore.sqlserver.test_application_contracts"
)
assert hasattr(
    module.SQLServerCatalogJournalContractTests,
    "test_saved_currentness_hydrates_once_and_public_currentness_reloads",
)
```

Local verification passed both exact cases in 1.842 seconds:

```sh
.venv/bin/python -B -m unittest -v \
  tests.integration.extensions.catalogs.test_selected_catalog_journal.SQLiteCatalogJournalTests.test_saved_currentness_hydrates_once_and_public_currentness_reloads \
  tests.integration.agents.runs.lifecycle.test_managed_turn_admission.SQLiteManagedTurnAdmissionTests.test_atomic_claim_has_canonical_managed_parent_and_duplicate_never_reexecutes
.venv/bin/ruff check tests/integration/agents/runs/lifecycle/test_managed_turn_admission.py
.venv/bin/ruff format --check tests/integration/agents/runs/lifecycle/test_managed_turn_admission.py
```

Ruff and formatting passed. The native SQL Server owner received the stable
source for an actual Windows replay; the local import probe is not substituted
for that pending engine result.

The first full-current default-profile replay (`67eqgag_`) exited during a
Windows test-module import before any test or database initialization; no native
behavior pass is claimed. The newly selected MCP contract imported an unrelated
SQLite fixture's module-level `fcntl` dependency. The SQLite-only namespace
import now occurs inside that fixture's own setup; the portable contract import
was checked with `fcntl` unavailable, and the exact SQLite MCP plus managed
atomic-admission cases passed (2 tests, 1.842s). Native runners and preflight now
import only their exact selected contract classes. All seven provisioned empty
fixtures were removed. Fresh full-current captures use source manifest
`cde32980bb671e08779f0a2490a28c92d594e71fdb3462909a8b5b96b30297d0`;
preflight forbids native database connections. No platform stub, schema admission
exception, or production import workaround was introduced.

Full-current/default-profile SQL Server capture `73li40h2` completed seven cases
in 406.969s: notification contract, missing-head commit refusal, both populated
backfills, and notification work passed. The five initialized current catalogs
matched; all 6,767 captured source/plugin files were unchanged, with zero task
temporary entries. The title case completed normal title/current-history behavior
then hit strict admission at its deliberately duplicate-JSON fixture commit.
The intake case proved fixed application SQL count, but its cold logical-read
spread assertion failed before the remaining active/corruption semantics.
These two fixture concerns are retained as failures, not a whole-batch pass.

One bounded read-only diagnostic reused the exact intake fixture with 512
terminal owners. It executed four application SQL statements and returned zero
candidates in every sample. The first sample had 2,023 logical reads; the next
four had 77 each. Actual plans used only index seeks, with zero rows read, on the
history boundary, current-session/origin, and routing/pending/occurrence indexes.
No historical scan or production defect was observed. The intake test now records
two warmups and three warm samples separately, retains fixed application SQL
count, and does not gate on compilation-cost spread. Its later semantic assertions
remain unchanged and require exact replay. This follows the user's direction to
trust native indexed execution rather than impose opaque engine-cost targets.

SQL Server source-coordinate correction (2026-10-31, focused R&D): the
`5g7cs9n5` observation batch reached its unchanged 480s watchdog during canonical
512-frozen-job setup; later cases never began and no whole-batch receipt exists.
Its retained-owner diagnostic mixed compilation after mutation with warm samples,
so it is not a passing work result. The frozen-source samples were materially
different: stable reads grew from `[39,256,274]` at zero unrelated frozen sources
to `[727,944,962]` at 32. Source inspection confirmed an absent indexed source
selector: binary casts and JSON scalar evaluation filtered unrelated coordination
rows in both reads and source guards. This is a concrete adapter predicate gap,
not missing native cost accounting.

Forward migration 0038 adds a persisted, full-value framed source hash and source
index using an already admitted native function. Exact full-key residuals,
lineage/lifecycle checks and uncertain-outcome rules remain intact. The source
coordinate only bounds candidate selection. Removing the new coordinate plumbing
from the replacement source triggers reproduces their 0032 bodies byte for byte.
The affected exact-source reads and correlated frozen-source predicates use the
same index. No kernel/port/plugin contract changed.

Before reusing the exact disposable retained database for one bounded diagnostic,
a separate administrator read established zero prior task sessions and zero user
transactions. The four 0038 statements then compiled and populated keys on all
33 existing coordination rows in 3.858s. Explicit rollback was acknowledged,
the original strict 0037 catalog was exact, and captured source hashes were
unchanged. Evidence: `5g7cs9n5/evidence/source-ddl-result-528042e0b3ac.json`,
candidate SHA-256
`528042e0b3ac4bdee469818c712da3fa89b75852f03559c60f0889d3650fac5d`.
The exact database/logins/credential files were removed afterward. Fresh actual
0038 typed-source and populated-0037 forward-backfill catalog comparison is now
pending; no final0038 admission-profile or behavior pass is inferred yet.

### SQLite and PostgreSQL plugin-only latest lookup (2026-10-31, focused R&D)

The actual inspection/configuration caller selects the latest coordination by
plugin without requiring an authority or corpus. The existing full-source index
cannot bound this partial selector. SQLite forward migration 0035 adds the exact
JSON plugin expression index; its implicit rowid suffix supplies the existing
latest order. PostgreSQL 0031 adds a bounded native MD5 candidate key and descending
coordination sequence. Its reader retains the original full C-collated plugin
comparison and optional authority/corpus filters. The hash selects candidates;
it does not establish identity. No public port, kernel/service, cache or plugin
ownership contract changed.

The shared exact-selector contract uses 13 canonical create/invalidate records,
including eight unrelated plugins, multiple own generations, a plugin ID longer
than 4 KiB, prefix/case misses and case-distinct Unicode corpus filters. SQLite's
contract and a disposable actual-adapter query diagnostic passed two tests in
4.583s, with frozen source unchanged. At 0/32/512 unrelated generations, the old
latest lookup used 88/216/2136 SQLite VM steps without the new index and 92/92/92
with it; an absent plugin used 18/146/2066 before and 15/15/15 after. Each lookup
issued one application SELECT, and every indexed plan selected
`relevance_projection_plugin_latest`. This measures only that lookup, not total
session admission. Evidence: `/private/tmp/brane-scheduler-heads-rd-t04p73zn`,
source manifest `f28eaf9fda8b379b7b489056e765fa01a1082c7849fd812efabce5da5c57d947`.

PostgreSQL 17.11 independently initialized two current catalogs and captured two
current native archive rosters; both managed/personal pairs agreed (two tests,
6.125s). Those exact captured bytes are now the implementation's fingerprint and
archive profiles, for migration digest
`8bfe251d4edfc3078ec4c6be228c9211333135fdbd1bb12121141f27ba02775a`.
The archive contains 1,462 managed or 1,450 personal objects. Capture:
`brane-pg-vector-artifacts-evidence-094g8_c0`; installation proof:
`/private/tmp/brane-pg-plugin-latest-profile-install.json`.

A fresh normal-profile run, with no profile overlay, passed the exact shared
selector body and 14 EXPLAINs of its actual adapter queries. Every plan was
`Limit → Index Scan` using `relevance_projection_plugin_latest`, with the normal
planner and no forced index setting. The same batch passed
`PostgreSQLNativeToolsTests.test_real_native_replacement_exact_fingerprint_new_history_and_cohost_survival`:
current native export, actual replacement, exact fingerprint comparison, new
history and preserved cohosted sentinel. Two tests passed in 5.864s, zero skips.
Capture: `brane-pg-vector-artifacts-evidence-1p6dn9mm`; log:
`/private/tmp/brane-pg-plugin-latest-final.log`. Both native batches verified exact
container/credential cleanup and unchanged captured Core/task/plugin source;
neither reported OOM or disk exhaustion. Scoped Ruff, formatting and diff checks
passed. These are focused R&D conformance results, not release qualification or
a replay of unrelated previously passing workflows.


SQL Server 0038 actual typed-source and populated-forward verification passed
in disposable capture `lu70n14p` (source manifest
`89773e7b28147821d5ac9b11ea6373083731a6f100c5022283515431438e83eb`).
The full typed-selector case passed in 26.092s and existing-0037 forward-backfill
case in 19.062s. Both independently derived catalogs matched; 6,768 captured
source/plugin files remained exact and no temporary entries remained. Whole
elapsed time was 62.864s. Both exact databases, logins and private fixture files
were removed. This is focused R&D evidence, not release qualification.

The final caller audit found a separate plugin-only latest-generation lookup
without an indexed selector. Migration 0039 supplies the plugin hash and
latest-order index while retaining full-string residual checks and optional
scope filters. A bounded transactional compile on the exact owned 0038 fixture
compiled both statements, populated its existing row and acknowledged rollback
in 3.414s. Original catalog and source remained exact; no prior fixture sessions
or user transactions were active. Candidate SHA-256:
`6d60a7c89153fba305c24bf76851f03fc4e00ed8942d52ee91209be8bc201ea8`.
The final profile therefore remains pending fresh/current and populated-forward
0039 catalog comparison; the passing 0038 profile was not installed as current.


### MySQL plugin-only latest-generation lookup (2026-10-31)

The final caller audit found the plugin-only latest-generation lookup used by
maintenance inspection and plugin-update setup inventory could inspect unrelated
projection generations. Migration `0032_projection_plugin_latest` adds an invisible
virtual `BINARY(32)` key for the full string-valued source plugin ID and an index
on that key plus descending coordination sequence. The existing adapter lookup
uses that index while retaining its complete binary-collated string/type check
and optional authority/corpus filters. Hash matches only select candidates; they
do not establish identity. No kernel, service, public port, cache, table owner,
or plugin permission boundary changed.

The shared exact-selector contract passed on MySQL 8.4 with 13 canonical
create/invalidate records: eight unrelated plugins, older and latest own
generations, absent/prefix/case misses, a valid plugin ID longer than 4 KiB,
and authority-only, corpus-only and combined filters with case-distinct Unicode
corpora. All 14 actual-query EXPLAINs, including five misses, used
`relevance_projection_plugin_latest` with `ref` access and no filesort. The
focused case passed in 9.861s, zero skips. Two independently initialized actual
catalog profiles agreed before the case ran. Capture:
`/private/tmp/brane-mysql-plugin-latest-1793453758016937000`; manifest SHA-256
`a689518f4c24bce6cf4fb771a35da99eec70f4afa2ca520c4c89b9dcdf042876`;
plans: `latest-query-plans.json`; log:
`/private/tmp/brane-mysql-plugin-latest-native.log`.

The measured profile was installed only after checking every captured MySQL
source file, the current migration digest and the exact 181-table inventory.
Its migration digest is
`5fccbccdb6aaea04e73ba26229dbf6d204ff960293f6d9781604aceeca5541e7`,
catalog digest is
`22db3b4e40df2c5304adb87eccc792a759037abf7edf79ed76401ba659b5591e`,
and profile file SHA-256 is
`562ecce5864a0e84413d1d6be4fcf039c9ccfbbba578c56763c6630aaed62be1`.

A fresh final capture passed the shared selector and
`MySQLNotificationProjectionTests.test_native_archive_restores_notification_state_and_trigger_only_routine`
in 29.483s, two tests, zero skips. This run used the installed profile without a
resource override. The native archive fixture's usual temporary-profile hook
was replaced only with an unpatched `require_catalog(runtime=...)` call; its
actual container `mysqldump`/`mysql` transport remained intact. The archive test
exported and restored the current schema, compared the exact fingerprint and
notification state, and checked routine/runtime protections. Capture:
`/private/tmp/brane-mysql-plugin-final-1793454669031454000`; manifest SHA-256
`07cc76a7aeacab8c460d1b2683d21b0ce5ab5aaf2ee85dd93c188235c0287811`;
log: `/private/tmp/brane-mysql-plugin-final-native.log`.

Both batches confirmed unchanged frozen source (6,870 and 6,867 files), no OOM,
and removal of their exact containers, private host data, TLS material and
credentials. The previously approved host-backed disposable data directory
avoids the full Docker VM disk; these durations are test timings, not matched
production latency measurements. The two focused migration inventory tests,
scoped Ruff, formatting and diff checks passed. The owned production delta is
`/private/tmp/brane-mysql-plugin-latest-owned.patch`. This is focused R&D
conformance evidence, not release qualification or a replay of unrelated gates.


SQL Server final 0039 profile verification passed in disposable `bosni9sl`
(source `54a26dcc870ac5bb0cd3d6395e828c47000f7a319edb50bfa3746013180ec0d8`).
The full typed-source case passed in 26.981s and populated-0037→0038+0039 case
in 19.386s. Both actual catalogs match exactly across 180 tables. The installed
schema-admission profile now records catalog
`de8a74f2e75cc2c792ec022d3396dc8b40c4557ac507577f4b8028b931f39939`
and migration digest
`0fb0e0d816bb13cb9d460d1d457eebd46f73e5e0453bda8df8572240aff85358`.
All 6,773 source/plugin files remained exact, temporary entries were zero, and
whole elapsed time was 64.123s. Both exact database/login/private-file cleanup
receipts passed. Remaining correctness/plugin/archive batches use this ordinary
installed profile, without an actual-derived temporary profile replacement.


### Root final source review and checks after inspection indexes (2026-10-31)

Root reviewed the five adapter index/selector changes and the shared semantic
regression. Full-value comparisons remain authoritative; derived hashes only
select candidates. SQLite preserves the existing rowid order, and PostgreSQL
retains its original C-collated selector alongside the bounded hash. SQL Server
retains its complete-source branch and every optional partial filter. Oracle
and MySQL admit only the exact new generated column; catalog fingerprints remain
strict. No additional material finding was identified in this slice.

The kernel port's existing `get_latest_for_source` declaration now marks authority
and corpus optional, matching all five implementations and the existing production
inspection callers. This is a declaration correction, not a new runtime API.
`inspect.signature(...).bind(..., source_plugin_id='fixture.source')` and scoped
Ruff passed. Shared metadata fixture defaults remain unchanged.

The read-only command
`.venv/bin/python /private/tmp/brane-verify-sqlserver-source-guards.py`
confirmed that removing exactly two new declarations, two cursor fields, four
FETCH fields and seven coordinate predicates from 0038 recovers the two complete
0032 guard bodies byte for byte. The original and recovered guard digest is
`38f518060911db053aad2d0e71b93a1d57482913d1577876015de098f2527675`.
Existing lifecycle, serialization, lineage and uncertain-outcome conditions were
not removed.

Current-source focused verification:

- `.venv/bin/python -B -m unittest -q tests.architecture.governance.test_policy_storage_composition tests.unit.substrate.storage.schema.test_migration_baselines`
  passed 44 tests in 1.517 seconds. Log:
  `/private/tmp/brane-performance-final-storage-checks.log`.
- `.venv/bin/python tools/repository/architecture_guard.py --check`
  passed across 7,604 source files and 1,357 Git-owned directories. Its 540
  advisory warnings remain visible; there are no hard policy violations. Log:
  `/private/tmp/brane-performance-architecture-closeout.log`.
- Ruff passed on all 893 task-changed Python files, determined against the saved
  initial dirty-worktree hashes rather than treating all preexisting changes as
  task-owned. Exact scope and empty diagnostic output are retained in
  `/private/tmp/brane-performance-owned-current.json` and
  `/private/tmp/brane-performance-ruff-current.json`. `git diff --check` passed.
- Ordinary test inventory was reconciled and validated: 25,198 test IDs across
  1,949 modules, digest
  `9ee65cd23fc59627aaca0b510e882ccaac310ab0b6c5cbe12a415a3189bfc6fc`.
  This loads/discovers tests; it does not execute the exhaustive product suite.
  No release compatibility lock or dependent repository was repinned.

These are focused R&D checks. SQL Server's final native batches and the final
current-source combined rehearsal remain pending at this entry.


Final-profile SQL Server correctness capture `lxe9o22x` preserved the native
altered/disabled-guard case PASS (27.512s). OAuth then reported a stdlib cleanup
PermissionError; no OAuth pass is claimed. Progress-file replacement also failed,
so saved-catalog, retained-owner and context cases did not run. Whole elapsed
133.632s; all 6,773 source/plugin files remained exact. All five exact databases,
logins and private fixture files were cleaned, while the synthetic home remained
for diagnosis.

A postprocess cleanup reproduced errno 13 / winerror 5 at that exact generated
runtime-artifact directory. Its protected descriptor gave owner/administrators
execute `0x1200a9`, and the artifact file read `0x120089`, without delete rights;
there were no readonly attributes. This is the intended native artifact seal,
which generic tempfile cleanup cannot remove. A test-only correction reuses the
existing owner-verified fixture ACL restoration pattern; production custody is
unchanged. Progress files had delete authority; concurrent reader sharing was a
plausible separate replacement conflict. The disposable harness now writes
unique immutable per-case checkpoint filenames, records reporting errors without
aborting later cases, and includes bounded errno/winerror/relative-path metadata.
A forced two-error harness probe confirmed independent caller flow continues.

### Final current-source combined rehearsal (2026-10-31)

After all five inspection-index source corrections and the final MCP change,
root reran the exact mixed scenario:

`.venv/bin/python -B /private/tmp/brane-vector-integration.py tests.integration.agents.session_execution.test_mixed_storage_workloads.MixedStorageWorkloadTests.test_shared_owner_serves_work_while_four_model_calls_wait`

Result: **1 test passed in 14.531 seconds**, zero skips. The measured overlapping
window was 7.911 seconds, with four controlled model waits, one selected owner,
five simultaneous physical connections, seven distinct transports over the run,
and nine checked effect boundaries without a current-context lease. All four
Agent turns completed; LocalVector indexing/query found the target; exactly one
scheduler occurrence was reserved; actual OAuth refresh against synthetic
socket/vault fixtures committed once; shutdown drained handles, leases and
waiters. Scheduler reservation is covered, not scheduled Run dispatch. Controlled
providers do not establish live-provider latency or release qualification.

Capture: `/private/tmp/brane-vector-rd-u3b5ilbh`; Core manifest SHA-256:
`a0ab1654b0b87a61ad86c6f0e3095eadb324cc741057c1b25285ec4517e14961`.
The harness verified frozen Core and LocalVector source hashes unchanged. The
remaining SQL Server native checks are independent of this completed rehearsal.


### Oracle native closure through migration 0033 (2026-10-31)

This consolidates the missing Oracle receipts after the earlier r28 catalog
checkpoint. The r28 refusal and r30 individual MCP pass already recorded above
remain intact; they are not counted again as passing batches. All requested
Oracle slices below now have passing focused R&D evidence. This is not release
qualification, an exhaustive product-suite result or a certification of native
ANN internals. No live home, compatibility lock or unknown Docker volume was
changed.

The native fixture used Oracle AI Database 26ai Free 23.26.3.0.0 from the same
cached image `f988b0c04c4c`, with 4 GiB RAM, two CPUs, 1 GiB shared memory and
128 MiB root/PDB vector memory. After Docker VM ENOSPC, the already-approved
fixture copied the immutable image's prebuilt database into a private host-backed
directory; Pump media used that same private fixture. The parent directory was
mode 0700 and removed after the exact container. These test durations are not
matched production latency measurements. Missing internal ANN counters were not
an admission gate.

#### Frozen captures and results

Each capture suffix below expands to
`/private/tmp/brane-heads-oracle-source-<suffix>`. SHA-256 values identify its
`source-manifest.json`, not a release artifact. Whole passing batches had zero
skips. Individual passes in failed or timed-out batches remain explicitly separate.

| Run | Capture and manifest SHA-256 | Observed result |
| --- | --- | --- |
| r26/r27 | `8w21huzw`; `90903ad69b7fe29aa212740fbfd05791b1d1e7f7d0b55d10dd3de6d073480089` | r26 personal vector archive passed individually: two EXPORTs and two IMPORTs; exact float32 bits, negative zero/subnormal values at 3/1536/8192 dimensions, lexical terms, restored/current query, superseded-query and old-provider refusal. Its 240-second batch also had a skipped plan case and an unfinished missing-index case, so the batch did not pass. r27 replayed only those two adversaries: **2 passed in 70.105s**. |
| r29 | `y9wgvwgw`; `bf42057639603a36b85cfb0ed37a57cc11e750e1513e976afc448c7262ebfc59` | **8 passed in 168.301s**: four intake cases, first-submission title page, notification ports/runtime protection, bounded page and predecessor backfill. This did not yet prove native archive replacement. |
| r38 | `m2su4ljs`; `7335c66e126965d434224f1690ebf4689725b55fcfb351adef5725a75b20d6b3` | **5 intake cases passed in 97.408s**, including the new exact index-DDL roundtrip and 27 independent typed/full-key hash checks. |
| r39–r41 | `_cf_ilha`; `1d836c759d6383dfc86ef6f111b5836244d83156b953368796b081d3add847be` | r39 initialization and deliberate-drift refusal passed, but archive fingerprint comparison failed: **3-case batch, 154.481s, one error**. r41's recompiled direct-DDL catalog comparison passed in 19.755s; its archive failed in 110.874s on the exact two-column metadata difference described below. |
| r42 | `uzosk1qe`; `50d12c145623a931fb5fe24e943f05e4d41052a673273689698a4329711c2de6` | **4 passed in 87.133s**: strengthened full-catalog index roundtrip and notification ports/counts/runtime authority, bounded page and predecessor backfill. |
| r43/r44 | `2nkl_7hb`; `35eac0235d0a52a3d7de4a5a833eea3c8179821e4a9a15b6b6df8d52fe82efb8` | r43 normal installed-profile initialization, deliberate drift refusal and actual notification archive: **3 passed in 169.186s**. r44 retirement cases reached EXPORT but both exceeded the disposable schema quota: **2-case batch, 95.449s, two errors**. |
| r45 | `7m2lfuqo`; `97407966a3d4696490f5f961aadaa0dc6b6c7287ac2bf1b810c8bc30f86b146c` | Ordinary retirement plus actual replacement **passed individually**. Lost-reply reconciliation/export completed, then the fixture snapshot expired. The **235.539s two-case batch did not pass**; no individual ordinary-case duration was recorded. |
| r46 | `p_03soxc`; `44c336cd0ae46b10c0499e61c21bfbffe07c7ba9325d9ee3cc2d157e346887d3` | Only the failed lost-reply retirement/archive case replayed: **1 passed in 153.792s**. Normal installed-profile equality, receipt preservation and exactly two shared native objects remained required. |
| r48 | `v83gsyut`; `30d6af0d70918e83cd2b450c0af11b9f0418543ff006599c32d09a07abf0d40f` | Shared plugin-only latest/partial-selector case: **1 passed in 14.367s**. All three actual child plans used the new index range scan and stop-key. |
| r49 | `eivnms17`; `58c62166b707ffbbc24981e3dbe45aaf4f7b52c5326155e7b71a5aef0acbae53` | Current migration-0033 archive/replacement under the installed profile: **1 passed in 114.581s**. |

For r26, the post-timeout check independently verified all 6,862 captured source
files and both frozen plugin manifests/files; its receipt is
`8w21huzw/native-profile/r26-post-timeout-source-verification.json`. Other completed
runners verified frozen hashes after execution. All reported fixture cleanups
removed the exact owned container/private host data with `OOMKilled=false`.
Final inventories filtered by `branespace.task=heads-oracle` were empty. Five
owned production files matched the final r49 capture. Oracle vector model and
relevance implementation files were unchanged between r26/r27 and the later
pre-0033 capture; previously passed vector work was not broadly replayed after
unrelated metadata or fixture corrections.

The r27 cases were
`tests.integration.relevance.storage.test_native_vector_query.OracleNativeVectorQueryTests.test_typed_runtime_query_uses_hnsw_and_source_deletion_is_transactional`
and
`tests.integration.relevance.runtime.test_selected_retrieval.OracleNativeSelectedRetrievalTests.test_missing_promoted_index_does_not_trigger_ddl_embedding_or_exact_fallback`.
The explicit `BRANESPACE_TEST_ORACLE_INSPECT_PLANS=1` run observed HNSW SCAN
PRE-FILTER and transactional deletion. Missing promoted storage returned HTTP503
without DDL, embedding or exact-search fallback. The r26 individual archive was
`tests.integration.substrate.restore.oracle.test_vector_archive.OracleVectorArchiveTests.test_exact_vectors_and_lexical_terms_survive_native_replacement`.

Intake acquisition remained four application reads at 1/32/512 settled owners.
Two empty notification page reads remained four SELECTs at 0/32/512 dismissed
rows. r42 observed logical reads 2746/750/28 and 54 for an occupied page; cold
compilation affects those values, so they are diagnostic observations rather
than a matched steady-state comparison.

#### Native failures resolved without weakening admission

The preserved r23 run (`reqmo1_6`, 111.076s) completed EXPORT after creating all
three HNSW scopes, then correctly refused synthetic content without canonical
private ownership. The fixture now creates that ownership and refreshes history
pins after enrollment and during cleanup. r24/r25 failed before product tests
with Docker VM ENOSPC. A read-only probe reported 2.0 TiB total/1.9 TiB used/
1.1 GiB free in the VM versus 4.4 TiB free on the host; no unknown volume was
removed. These failures establish neither a native feature defect nor a pass.

The r30 import error was traced in r31–r37 to three newly added intake indexes.
Even with both helper routines VALID, Oracle's emitted schema-qualified index
DDL failed same-schema recreation with ORA-00904. r36 disproved inner-helper
inlining: either qualified function inside CAST still failed, while seven native
full-CLOB key comparisons agreed. r37 showed direct/CASE expressions without the
redundant CAST round-tripped unchanged; its diagnostic test passed in 19.754s.
An exploratory virtual-column variant hit the existing five-second call timeout
and was not adopted or claimed passed. The correction removed exactly six
redundant CAST wrappers from three indexes and their matching lookup predicates.
Helpers, 32-byte hash framing, full-key collision checks and authority stayed
unchanged. Permanent coverage replays all three GET_DDL results byte-for-byte,
checks nine typed/missing/long-Unicode samples per family, recompiles dependencies
and requires the complete catalog to remain admitted. r35 stopped before database
work during bounded seed creation/copy; it supplied no product result.

After index recreation succeeded, r39 still refused the restored catalog. r40's
cheap direct-DDL comparison first encountered invalidated dependencies; the
existing import recompilation step resolved those and r41 proved complete
normalized catalogs equal after direct recreation. Actual Pump replacement then
showed only two differences: `NOTIFICATION_ATTENTION.INBOX_STATE` and
`UNREAD_STATE` had inferred NUMBER `data_length=2` before export and 22 after
import. Their definitions and every other catalog fact agreed. Declaring both
virtual columns explicitly `NUMBER(1)` fixed this; strict fingerprint comparison
was retained. Full synthetic evidence is in
`_cf_ilha/native-profile/synthetic-catalog-source-r41.json`,
`synthetic-catalog-restored-r41-1.json` and `synthetic-catalog-diff-r41-1.json`.
The r33 emitted-DDL/error files remain under
`6_f848qw/native-profile/synthetic-source-index-ddl-r33.json` and
`pump-error-details-r33.jsonl`.

r44's ORA-01536/ORA-06512/ORA-39126 identified the basic fixture's 64 MiB owner
quota as insufficient for native objects plus Data Pump staging. The archive
fixture now uses the existing bounded 128 MiB quota only after verifying that
operator belongs to its own created-user list. r45 then exposed its implicit
60-second snapshot window during the final fingerprint scan. The fixture now
requests the existing 300-second archive snapshot budget; replacement already
passes its remaining budget to confirmation and fingerprinting. Process/vector
caps and production behavior did not change. Its obsolete derived-profile
substitution was removed: populated fixed-catalog equality with the installed
profile is asserted before native recovery. r46 proves lost-reply reconciliation
without mutation replay, preserved completion receipt, retired binding/base
payload state and exactly two shared native objects through actual replacement.

#### Actual profiles and final plugin-only selector

Each new profile below was derived from two independently initialized native
schemas and installed only after its migration digest matched the working
migration bytes. Earlier profiles are historical receipts, not additional
currently admitted defaults.

| Capture | Migration digest | Catalog digest |
| --- | --- | --- |
| r29 | `b0951dc54ebe1a1c7c2bd8fc6ef21d51b74d16fc954127396b96bc3473710be2` | `8ed74f40ee70755dcbce122c34dd2ee7c467dff274d5e6009dddeae06745f56e` |
| r38 | `e70d95d9eca2e74cd253e5c56c26ce8f932c3c4a6e3f5e4c70415ec7a2be0c36` | `6631e640ff8b9e44a015a0c4f2052973f3958fa9adf247082f96073cec46e545` |
| r42 | `555b9e8f431df5cf1fd251961cd3a6e51ef97d2d27fdd9edf01fcc118bbb8c3d` | `a67f76c58db40c20c69bf912741dc55b59767ead2d8ed8e15d628735a1fb46a7` |
| r48 — final 0033 | `8a58c10d8899a85928473e079b621cc7d0c93f9d6e80c80c896aa2d552fe28c5` | `6268c2481edb5db2c83c64e89b3e571ac6642d0ad4ace9f1a3218888bbeef5a1` |

The r26/r27 replay instead reused its already independently verified 0030 profile
only for unchanged migration bytes: migration
`feaad2e42f35da9199941d9e941e12ee6f8f1fba72c8f6affa8ae0f630148931`,
catalog `d9dc3448de48399d59befdc442ee6de2ecf4b212f3ca0bec4fe1ac80a123f972`.

The final actual-caller audit found that plugin-only inspection lacks the
complete authority/corpus tuple required by the existing source index. Migration
`relevance/0033_projection_plugin_latest.sql` adds explicit virtual RAW(32)
`SOURCE_PLUGIN_KEY`, reusing the existing full-CLOB source hash with fixed domain
tags, and `RELEVANCE_PROJECTION_PLUGIN_IDX(source_plugin_key, coordination_sequence DESC)`.
The adapter retains full CLOB equality and optional authority/corpus filters;
complete-source lookup retains its existing index. No new routine, grant, cache,
service or authority rule was added. All 19 dependent trigger recompilations are
inside the same DDL receipt, and catalog admission accepts only the exact generated
RAW(32) column.

r48's shared contract used 13 canonical create/invalidate records, including
no history, older/latest own generations behind eight unrelated plugins, absent,
prefix/case-distinct and over-4-KiB plugin IDs, plus Unicode/case-distinct partial
corpus filters. All three actual executed child cursors showed INDEX RANGE SCAN
on the new index, TABLE ACCESS BY INDEX ROWID and COUNT STOPKEY, without a full
table scan or sorting operator. Metadata is retained in
`v83gsyut/native-profile/executed-plugin-latest-plans.json`. No large native seed
or opaque cost threshold was added. r47 had stopped at the 15-second seed-create
bound before tests; the cached image declares `Config.Volumes=null`, later owned
inventories were empty, and no unknown volume was pruned. Exact seed/container
names are now logged before creation. r49 proves the current 0033 DDL through
actual replacement under the normal installed profile.

#### Commands and retained logs

The following are the closing harness/test invocations; line wrapping is only
for readability. `brane-oracle-vector-host-launch.py` derives the two actual
profiles for the changed schema before its focused cases. The installed/recovery
launchers use the installed profile normally; the final recovery fixture asserts
that equality instead of substituting an observed profile.

```sh
# r38
BRANESPACE_ORACLE_EXPECT_HNSW_METADATA=0 .venv/bin/python -B /private/tmp/brane-oracle-vector-host-launch.py \
  tests.integration.substrate.restore.oracle.test_application_contracts.OracleIntakeProjectionTests

# r42
BRANESPACE_ORACLE_EXPECT_HNSW_METADATA=0 .venv/bin/python -B /private/tmp/brane-oracle-vector-host-launch.py \
  tests.integration.substrate.restore.oracle.test_application_contracts.OracleIntakeProjectionTests.test_identity_indexes_roundtrip_native_ddl_and_preserve_full_typed_hashes \
  tests.integration.substrate.restore.oracle.test_core_storage.OracleNotificationProjectionTests.test_actual_ports_physical_counts_and_runtime_protection \
  tests.integration.substrate.restore.oracle.test_core_storage.OracleNotificationProjectionTests.test_dismissed_history_does_not_expand_current_page_work \
  tests.integration.substrate.restore.oracle.test_core_storage.OracleNotificationProjectionTests.test_prior_schema_backfill_preserves_exact_order

# r43
.venv/bin/python -B /private/tmp/brane-oracle-installed-host-launch.py \
  tests.integration.substrate.restore.oracle.test_startup.OracleFreshStartupTests.test_personal_initialization_is_immediately_readable_and_idempotent \
  tests.integration.substrate.restore.oracle.test_core_storage.OracleNativeRecoveryTests.test_schema_drift_is_refused_without_adopting_a_new_profile \
  tests.integration.substrate.restore.oracle.test_core_storage.OracleNotificationProjectionTests.test_native_archive_restores_state_and_trigger_only_authority

# r45 (individual ordinary pass; mixed batch) and r46 (only the failed sibling)
.venv/bin/python -B /private/tmp/brane-oracle-recovery-host-launch.py \
  tests.integration.substrate.restore.native_vectors.test_cleanup.OracleNativeCleanupRecoveryTests
.venv/bin/python -B /private/tmp/brane-oracle-recovery-host-launch.py \
  tests.integration.substrate.restore.native_vectors.test_cleanup.OracleNativeCleanupRecoveryTests.test_lost_retirement_reply_keeps_durable_completion_across_actual_replacement

# r48: same two-profile derivation plus actual executed-plan observation
BRANESPACE_ORACLE_EXPECT_HNSW_METADATA=0 .venv/bin/python -B /private/tmp/brane-oracle-plugin-host-launch.py \
  tests.integration.relevance.storage.test_projection_journal.OracleProjectionJournalTests.test_plugin_latest_generation_preserves_exact_partial_selectors

# r49
.venv/bin/python -B /private/tmp/brane-oracle-installed-host-launch.py \
  tests.integration.substrate.restore.oracle.test_core_storage.OracleNotificationProjectionTests.test_native_archive_restores_state_and_trigger_only_authority
```

Each log stem below expands to `/private/tmp/<stem>-launch.log` and
`/private/tmp/<stem>-tests.log`:

| Runs | Log stem |
| --- | --- |
| r26 | `brane-oracle-pump-adversaries-r26` |
| r27 | `brane-oracle-query-adversaries-r27` |
| r29 | `brane-oracle-current-projections-r29` |
| r38 | `brane-oracle-intake-cast-fix-r38` |
| r39 | `brane-oracle-current-admission-archive-r39` |
| r41 | `brane-oracle-catalog-diagnostic-r41` |
| r42 | `brane-oracle-final-projections-r42` |
| r43 | `brane-oracle-final-admission-archive-r43` |
| r44/r45 | `brane-oracle-final-binding-recovery-r44` / `brane-oracle-final-binding-recovery-r45` |
| r46 | `brane-oracle-final-lost-reply-recovery-r46` |
| r48 | `brane-oracle-plugin-latest-r48` |
| r49 | `brane-oracle-plugin-latest-archive-r49` |

Earlier synthetic diagnostics remain in
`/private/tmp/brane-oracle-vector-personal-pump-r23.log`,
`/private/tmp/brane-oracle-index-ddl-roundtrip-r34-launch.log`,
`/private/tmp/brane-oracle-index-variants-r36-launch.log` and
`/private/tmp/brane-oracle-index-forms-r37-launch.log`.

Focused local checks also passed: 31 Oracle migration/archive tests in 0.357s
after the CAST correction; 15 notification/catalog tests in 0.481s after explicit
NUMBER(1); and 34 schema/catalog/archive tests in 0.326s for 0033. The last command
was:

```sh
.venv/bin/python -m unittest \
  tests.unit.substrate.storage.schema.test_migration_baselines.FreshBaselineTests.test_oracle_event_projection_ddl_recompiles_exact_dependent_guards_in_its_receipt \
  tests.unit.substrate.storage.schema.test_migration_baselines.FreshBaselineTests.test_oracle_plugin_lookup_ddl_recompiles_coordination_guards_in_its_receipt \
  tests.unit.substrate.storage.recovery.test_oracle_native_archive \
  tests.unit.substrate.storage.recovery.test_oracle_archive_vectors -q
```

Scoped Ruff, formatting and diff checks passed. No native test was replayed while
reconciling this documentation. Oracle has no remaining gate in this authorized
scope; the native lane was handed to PostgreSQL and then MySQL after exact cleanup.

### Windows disposable artifact cleanup review and inventory (2026-10-31)

The final OAuth fixture failure was a cleanup mismatch with the intentionally
sealed Windows plugin-artifact ACL. A test-only helper now restores deletability
inside that exact disposable home's runtime_artifacts tree after mounted runtimes
close and before TemporaryDirectory cleanup. Existing native primitives reject
reparses, nonregular/multilink files, changed entry identities and foreign or
nonprivate ACLs before mutation. It neither visits plugin source trees nor changes
production artifact permissions. Root reviewed the helper, registration order,
new regression and existing native validation primitives; no material finding.
The owner ran all 13 WindowsArtifactProtocolTests successfully in 0.005 seconds,
including the new rejection case. Actual Windows OAuth/generic replay remains
with the SQL Server native owner at this entry.

Ruff was rerun on the final 895 task-changed Python files: zero diagnostics.
Ordinary inventory refresh/validation with
`PYTHONPATH=. .venv/bin/python -B /private/tmp/brane-fixed-inventory.py`
passed: 25,199 test IDs, 1,949 modules, digest
`996328c59a76e772724e03cae1f217f61f8c6a5a68db7a39f9cbfa38b7907c3d`.
This adds one test method and no module. The first script invocation without
PYTHONPATH stopped at import before discovery or file mutation; the corrected
invocation above passed. Exact validation output is retained in
`/private/tmp/brane-performance-test-inventory-final.log`. This was discovery,
not execution of the exhaustive suite or release qualification.


Current-profile selector capture `_4r08_8a` preserved immutable checkpoints:
SQL Server title contract PASS in 32.955s, and the complete intake semantic/work
case PASS in 142.010s. Intake used four application SQL statements at 1, 32 and
512 terminal owners; warm native reads were 16, 22 and 78 respectively. Cold
samples are retained separately and are not acceptance thresholds.

The plugin-only case completed the shared 13-row semantic assertions but failed
its additional forced physical-plan expectation. Actual unhinted present/absent
plans were heap table scans of 13 rows, which alone is not a defect at this size.
A diagnostic-only forced seek then returned native 8622; predicate seekability
therefore remains open pending the bounded scalar-expression discriminator.
No production hint was added and no plugin-index pass is claimed.

The same capture reached its original 480s bound during canonical construction
of 512 unrelated frozen jobs, after completed 0/32 samples. These samples were
`[54,271,289]` and `[742,959,977]` respectively, each stable over three warm reads.
No 512-frozen or unrelated-object result is claimed. After the process exited,
an administrator read found zero task sessions and zero user transactions, with
33 committed coordination rows; the larger seed transaction did not supply a
completed sample. Title, intake and frozen exact DB/login/private-file cleanup
passed; only the 13-row plugin fixture was retained for diagnosis. Captured
source hashes were independently verified unchanged by the read-only diagnostic.


The exact failed OAuth synthetic home was subsequently cleaned successfully by
the existing owner-verified artifact fixture helper: all four sealed stages were
restored for test teardown, with no source-directory or production ACL change.
The same bounded behavior is registered in the selected SQL Server and generic
plugin-app fixtures after temporary-home ownership is established, so later
mounted runtime cleanup precedes seal restoration and temporary removal.
Current capture `llpcgi6j` then completed the full OAuth resource-retention case
PASS in 70.426s, recorded in its immutable case checkpoint; remaining batch cases
and final source verification were still running at this checkpoint.

The plugin seekability discriminator established all seven required computed-index
session options were correct. The index-only diagnostic could scan the new index
(13 rows plus 13 RID lookups), but even replacing the scalar-function RHS with the
independently framed exact binary32 value still gave a 13-row heap scan and native
8622 under a diagnostic forced seek. No production hint was added. This excludes
RHS scalar evaluation alone and retains the computed-column/predicate question as
open; the new index is not claimed verified merely because it exists.

### SQL Server plan-observer correction (2026-10-31)

The final plugin inspection diagnostic exposed that the metadata-only plan reader
included IndexScan XML nodes but omitted TableScan nodes. It now retains both
kinds of direct table-access operator. The same existing regression asserts table
scan counters and continued exclusion of private statement text, bindings,
database and schema data. All 16 NativeMeterTests passed in 0.033 seconds; Ruff,
format and diff checks passed. Root reviewed the two-file diagnostic-only change;
no production behavior, test count or module count changed.

Actual plugin plans at 13 rows scanned the heap. A diagnostic-only request to
seek the new index failed with SQLSTATE42000/native8622, even with the independently
validated binary digest bound directly. Correct session SET options and actual
index metadata were confirmed. This is retained as an open SQL Server expression
issue, not closed by the shared semantic pass. Bounded key-only versus full-value
comparison probes will select a correction; no production index hint or global
optimizer option has been added at this entry. The attempted 512-row canonical
history fixture exceeded its original time bound during setup; it is not a pass,
and no 512-row work result is claimed or repeated unchanged.


SQL Server `llpcgi6j` completed all four remaining correctness cases under normal
0039 admission: OAuth resource retention 70.426s; saved catalog currentness
35.925s; retained ordinary/closed facts 51.267s; indexed context work 99.932s.
Whole elapsed time was 276.218s, with four matching actual catalogs, all 6,773
captured source/plugin files unchanged, zero progress errors and zero temporary
entries. All four exact database/login/private-file cleanup receipts passed.
Source manifest:
`b466ad58a5b05beb6a70fb44d96105f08e1115552b5e4a45aa972441ba7cc464`.
Native retained/context plans and cold/warm samples remain in the content-free
stdout receipt; semantic assertions were not replaced by timing assumptions.


The ordinary-key representation was proven on the retained SQL Server 13-row
plugin fixture without changing canonical guards. A transactional `SELECT INTO`
copy preserved all copied keys exactly; an ordinary `BINARY(32)` column plus the
same key/latest-order index made the original full-residual query choose an
unhinted Index Seek: present lookup read/returned one row; absent lookup returned
zero. A diagnostic forced seek also succeeded. Explicit rollback was acknowledged,
transaction counters were zero, original strict 0039 catalog was restored exactly,
and captured source remained unchanged. Receipt:
`_4r08_8a/plugin-physical-table-committed-probe.json`.
Earlier setup failures (missing snapshot catalog scope, then snapshot-isolation
DDL refusal) are retained separately; neither was interpreted as product evidence.
The final probe explicitly used READ COMMITTED for DDL after snapshot admission.

SQL Server public-plugin capture `uzgc75m1` preserved five actual passing cases:
cross-owner declaration collision (39.261s), settings/shared-authority refresh
(98.068s), concurrent app-local action IDs (87.809s), foreign/retired record
snapshots (65.172s), and raw mutation/foreign-scope validation (66.401s).
The final unfamiliar-app public CRUD/reference/version/isolation case was still
running at the unchanged whole-batch 480s bound and is not claimed passed.
All 6,773 source/plugin files were subsequently verified unchanged; all six exact
database/login/private-file cleanup receipts passed. The one unfinished synthetic
home was removed using the reviewed owner-verified test artifact cleanup, leaving
zero temporary entries. Source manifest:
`f9aa8fa0539765e5f97984d406e02577c46c9e82ee838a9503598ffc37cee97d`.
Only the unfinished case is selected for a fresh isolated replay, using that exact
immutable source while the separate key migration is developed.

### SQL Server materialized selector correction and root review (2026-10-31)

The final diagnostic-only request still could not seek the computed key, even
with an explicitly typed binary parameter, no full-value residual and scalar
function inlining disabled. Required session options and deterministic/precise
function and column metadata were correct. No speculative optimizer option was
installed. The decisive disposable probe copied 13 exact keys into an ordinary
BINARY(32) column and applied the same original full-value predicate. SQL Server
chose an unhinted index seek: one candidate read for a match and zero for a miss.
Forced diagnostic seeking also succeeded. ROLLBACK was acknowledged, transaction
state returned to zero, the original 0039 catalog matched exactly, and frozen
source stayed unchanged. The earlier snapshot/DDL diagnostic setup failures are
retained separately; they are not product outcomes.

Forward resources 0040 and 0041 now replace the two computed selectors with
ordinary derived binary columns and preserve the same indexes. Existing database
INSTEAD OF INSERT custody derives both values in its one physical insert. Supplied
non-null keys and all explicit key updates are refused. No application/plugin API,
new table, extra read, extra write or recursive trigger mechanism was introduced.
Existing complete comparisons and AFTER source guards remain unchanged. Backfill
bypasses only the old fixed-assignment update guard inside a transaction, restores
it before commit, and restores the caller's transaction options on success/error.
Partial or uncertain migration receipts retain the existing explicit refusal and
repair behavior; runtime admission requires the complete current schema.

Root reviewed the full 0040 statements, both 0041 additions, the migration runner,
fixture changes and source authority under Accepted ADR-175. The read-only command
`.venv/bin/python -B /private/tmp/brane-verify-sqlserver-selector-custody.py`
passed: removing two refusal checks and two derived INSERT fields/expressions
recovers the complete original 0010 guard bodies byte for byte, SHA-256
`6b580ba7baa523fba2048035c231cc7b299d3c3524985becce38a5e83e3363fd`.
The 44-line and 982-line resources preserve the source limit without reformatting
the original guards. The migration directory has six entries. Review patch:
`/private/tmp/brane-sqlserver-0040-overlay-p_hsuczu/0040-0041-review.patch`.

The two existing native tests now cover both derived keys, supplied-key refusal,
null/same/changed update refusal, allowed unrelated updates, and exact populated
0039-to-0041 backfill through nine migration statements. No test IDs were added.
Thirty focused source tests passed in 0.194 seconds. Root reran
`.venv/bin/python -B -m unittest -q tests.architecture.governance.test_policy_storage_composition tests.unit.substrate.storage.schema.test_migration_baselines`:
44 tests passed in 2.008 seconds. Scoped Ruff and whitespace checks passed.
Architecture policy passed on 7,606 source files and 1,357 Git-owned directories,
with 541 advisory warnings and no hard violation; the added guard resource is
within the 1,000-line hard limit. Final native migration/profile, bounded 0/32
source lookup, archive and scheduler checks remain pending at this entry.


The isolated unfinished public CRUD case passed in `w808swvy` in 152.082s
(169.553s whole fixture). It exercised unfamiliar plugin apps through public CRUD,
references, versions and owner isolation. The ordinary 0039 profile matched;
all 6,773 captured source/plugin files remained exact, temporary entries and
progress errors were zero. Source is exactly the preceding five-case capture:
`f9aa8fa0539765e5f97984d406e02577c46c9e82ee838a9503598ffc37cee97d`.
Together with the five explicit `uzgc75m1` checkpoints, all six required SQL Server
independent plugin-app cases are now passed without replaying the finished cases.


Final SQL Server 0041 native schema verification passed in `cuq2sg3r` (source
`da7f37df9cb9e39a01e7b823bb585e9bfb299717d0e63b0debfabf004fb4ae2d`).
Fresh typed-source/native key-custody assertions passed in 27.018s; populated 0039
forward migration through 0040/0041 passed in 19.785s, preserving both key bytes
and typed lookups. Two independently derived 180-table catalogs matched exactly.
Whole elapsed 64.729s, all 6,775 source/plugin files unchanged, zero temporary entries
and progress errors. The installed actual profile now records catalog
`2dfc684e4ad737d5bb05f98bef355cfa52541f8776042390333b64ac55a9b2f6`
and migration
`1bf27bf655b1b657ec28b88937a390436b44065a5f417bfe4865dc0c4bd216e9`.
Final normal-profile source/index and archive/scheduler cases follow this profile;
no release qualification or dependent-repository repin is implied.


Final normal-profile SQL Server scheduler/archive capture `7vo8aegf` passed both
cases on source `49e202d6e3740019aa79a5aeffe29b623e7c7404d3e479f8e4bc2149affd348a`.
The current-head append/savepoint/rollback/protection/corruption case passed in
28.030s; actual native backup/replacement preserving intake and typed notifications
passed in 67.924s. Whole elapsed 113.840s, two matching catalogs, all 6,775 captured
files unchanged, zero temporary entries and progress errors. This scheduler case
does not claim populated predecessor backfill or a large-history work benchmark.
Both exact fixture databases/logins, archive workspace/media and private files
were cleaned; the two exact completed source stages/archives were retired after
manifest checks, retaining local receipts.

The preceding `hultqa0y` capture preserved two failed chosen-plan assertions. Full
plugin selector semantics completed; the bounded 0/32 currentness samples preserved
all read/confirmation semantics and exactly three application fact queries, but
its owner-bound assertions followed the failed plan check and were not reached.
Natural plans during that capture scanned the tiny fixtures. A subsequent read-only
diagnostic on the same 13/33 rows confirmed both materialized keys are ordinary
32-byte columns, then showed natural plugin/latest seeks (present one row, absent
zero), source-coordinate seeks (zero), and durable/job primary-key seeks (one each).
Diagnostic-only forced-index versions also succeeded, unlike the earlier computed
representation. No production hints or source changes were needed. Raw plans and
failures remain in `hultqa0y/final0041-plans.json` and its original native result.
The test-only plugin override now reports natural plans independently and asserts
seekability on the unchanged captured predicate using a diagnostic-only hint.
A matching disposable bounded-harness correction retains all semantic, three-query
and owner-bound assertions. Both corrections received read-only peer review with
no finding; final exact two-case replay follows. The 512-row scenario remains
unmeasured at final source and is not implied by this bounded evidence.


Final focused SQL Server replay `kygjfrfn` passed both corrected cases on source
`995e6ebe80cc9df5d9a42d1e232675ef76830358d92f69534015e0b57c057071`.
The only captured source difference from the successful current archive is the
reviewed test-only plan assertion in `test_projection_journal.py`; production and
profile bytes are identical. Plugin exact partial-selector semantics and diagnostic
index seekability passed in 33.075s. The disposable bounded 0/32 source replay passed
in 37.535s, including unchanged durable/frozen facts, full acquisition/confirmation,
exactly three application fact queries per sample, zero active connections and at
most five owned connections. Whole elapsed 80.850s; two normal 0041 catalogs matched,
all 6,775 captured files remained exact, temporary entries and progress errors zero.

Natural tiny-fixture plans and their read figures remain preserved independently:
plugin natural plans read 2/13 rows for present/absent and the bounded current query
selected scans at 0/32 unrelated rows. Diagnostic-only seeks on the identical query
predicates read one/zero plugin candidates, zero frozen-source candidates and one
durable/job row each. The preceding retained-fixture diagnostic also demonstrated
unhinted seeks with those bounds. No production query hint, opaque-cost threshold,
or 512-row pass is implied. These native results close the focused SQL Server
plugin/currentness gate without claiming native plan choice is fixed across tiny
fixture compilations.

Final local checks: the exact shared SQLite partial-selector case passed in 0.483s;
scoped Ruff, format and whitespace checks passed. This evidence is focused R&D,
not release qualification or exhaustive native-suite execution.

Final `kygjfrfn` cleanup passed for both exact databases/logins and private fixture
files. Its exact stage and hash-matched archive were retired after manifest and
no-reparse/private-file checks; local immutable receipts remain. The installed
0041 profile exactly equals the final native-derived profile. No native execution
or owned disposable fixture cleanup remains for this SQL Server workstream.

### Root R&D closeout (2026-10-31)

The final SQL Server owner reports no remaining native execution or owned fixture
cleanup after the passing 0041 migration/profile, archive/scheduler, public-app and
corrected bounded selector captures above. Root independently confirmed that the
installed migration digest equals the current migration sources:
`1bf27bf655b1b657ec28b88937a390436b44065a5f417bfe4865dc0c4bd216e9`;
actual catalog `2dfc684e4ad737d5bb05f98bef355cfa52541f8776042390333b64ac55a9b2f6`,
180 tables. Final native receipts preserve initial failures, warm natural scans,
separate successful unhinted/diagnostic seeks and the final 0/32 scope. No 512-row
result or universal native cost bound is inferred.

A comparison against the final combined capture u3b5ilbh confirmed that later
production changes consist only of SQL Server's migration registration/profile
and new 0040/0041 resources. The combined Core paths and every LocalVector source
file remain byte-identical to that passing rehearsal; another SQLite replay is
not justified by these SQL Server-only changes.

Final verification:

- Ruff passed on all 895 task-changed Python files; zero diagnostics. Ownership
  scope is measured against initial dirty-worktree hashes: 195 additions,
  775 changed files and six intentional prior vector-module removals. Unrelated
  preexisting edits were preserved. Scope and output remain in
  `/private/tmp/brane-performance-owned-current.json` and
  `/private/tmp/brane-performance-ruff-current.json`.
- `.venv/bin/python -B -m tools.repository.test_tiers validate` passed on final
  source: 25,199 test IDs in 1,949 modules, digest
  `996328c59a76e772724e03cae1f217f61f8c6a5a68db7a39f9cbfa38b7907c3d`.
  This is exact discovery/inventory validation, not execution of 25,199 tests.
- Current 44 focused storage/governance tests, architecture policy and both
  mechanical SQL Server guard-preservation proofs passed as recorded above.
- Final whitespace, source scope and results/plan link checks passed.

The approved implementation and focused R&D verification are complete. The compact
results document records all workflow/engine scopes and limits. No exhaustive
suite, release qualification, dependency repin, release artifact publication,
live-home reset or installed-plugin activation was performed. The native 512-row
work scenario remains unmeasured at final source; the completed 0/32 semantic,
query-count, indexability and ownership proof is stated at its actual scope.


OAuth follow-up native validation started from the explicitly frozen candidate
manifest `b1973cc2b6226de321198d7ab4f3bde3bfc0c31d92e9fc7de028611146ecbbad`
(selected native source manifest
`8821800ceb55232a96edab3873d030abf58e1e09cd9e8a7d61233c3cabf968a3`).
No DDL or admitted-profile change was made. Initial SQL Server capture `6hk1oo1j`
passed ordinary typed protected-resource invocation/replay (117.314s) and exact
writer facts, foreign session/scope/checkpoint/thread refusal and observation
retirement (95.906s). Automatic refresh failed its final expected-success assertion
after 108.548s; no refresh success is claimed. Whole batch 340.585s, three matching
normal 0041 catalogs, all 6,786 source/plugin files unchanged, zero temporary
entries and progress errors. Exact cleanup and source-stage retirement passed.
The failure is preserved for an isolated phase/exception diagnostic without
changing product deadlines, fixture expiry or the 480-second runner bound.

SQL Server frozen OAuth capture `bgf5pd7_` passed all three remaining writer
mutation adversaries: post-acquisition write refusal (78.682s), savepoint-rolled-back
write refusal (72.625s), and transaction replacement refusal/uncertainty (65.652s).
Whole elapsed 235.860s, three matching normal profiles, all 6,786 captured files
unchanged, zero temporary entries/progress errors. Exact three-fixture cleanup
passed. These results preserve five passing direct OAuth cases while the separate
automatic-refresh failure remains under diagnosis.

Correction to the preceding OAuth savepoint claim: subsequent root review showed
the shared nested-transaction fixture was refused before its probe write. Its
72.625s SQL Server pass proves nested-writer refusal, not a completed write followed
by rollback. An explicit native savepoint/rollback fixture with asserted completion
is required and pending; the other direct results remain as recorded.


### MySQL direct OAuth writer facts and vector-view profile alignment (2026-10-31)

The nine focused native permission-batch cases passed: exact Unicode keys,
revoked provenance, one batched acquisition without per-candidate `get`, malformed
canonical candidates and limits, and the four projection/canonical contradiction
cases. They ran through the existing raw MySQL stores and transaction manager
with a test-only composition of `_CurrentPermissionReaderContract`. The original
15-case batch passed those nine cases but all six direct OAuth cases stopped in
initial ceremony setup; it did not prove direct invocation. That failed batch is
preserved at `/private/tmp/brane-mysql-oauth-closure-1793470296270230000`, manifest
`cf09a71b66f9548f3958dbd6faf5632e9561967e854d9428d332ccd051deea55`,
log `/private/tmp/brane-mysql-oauth-closure-native.log` (166.859s, zero skips).

A single unchanged ordinary-case diagnostic exposed the suppressed cause without
printing exception arguments or locals: the first native writer phase had no
mutation-profile witness, before source acquisition. Capture:
`/private/tmp/brane-mysql-oauth-diagnostic-1793470630177699000`; manifest
`87d442ecad08984e42c77e3dca60fdf51124a5e6d9b9a5e62246f3807e72ae3b`;
log `/private/tmp/brane-mysql-oauth-diagnostic-native.log` (11.565s).
The runtime grant policy already admitted `SELECT` on the five vector views
introduced by migration 0029, while `capture_mutation_profile` rejected every
view target. The correction admits that same exact view set with `SELECT` only.
Unknown views, foreign schemas, view mutation/DDL rights and missing physical
mutation guards still fail closed. No DDL, catalog profile, public port or plugin
permission changed. The profile audit continues to be retained only within its
original serialized writer.

The positive unit reproducer failed before the correction; its log is
`/private/tmp/brane-mysql-view-profile-before.log`. The existing module command
`.venv/bin/python -B -m unittest tests.unit.substrate.storage.authorization.test_history_reuse`
then passed eight tests in 0.258s, including three new view/profile regressions.
Scoped Ruff, formatting and diff checks passed. Two independent reviewers
confirmed the exact SELECT-only alignment. Owned delta:
`/private/tmp/brane-mysql-view-profile-owned.patch`.

Final native runs used the final product candidate whose parent manifest is
`2fad65fa4648e23b6b9d25cf31e3f3306ab300dfc18ee9107f255599eb3d9531`,
plus four explicit overlays recorded as before/after hashes and a patch in each
capture: the MySQL profile correction, its unit regressions, the shared
transport-local DNS fixture, and the corrected native savepoint fixture. The
savepoint fixture SHA-256 is
`d9d39291afff63a61c1cc24efd92477fb24dd1781eecfea5e31015b717a47de6`;
it proves an actual successful write and `ROLLBACK TO SAVEPOINT` before asserting
that the original writer facts cannot be reused.

The command
`.venv/bin/python -B /private/tmp/brane-mysql-oauth-view-fix-1793471279341707000/native-launch.py`
passed the existing once-per-writer/across-COMMIT mutation-profile guard and the
ordinary complete direct OAuth invocation/replay case: two tests, 36.468s, zero
skips. Capture manifest:
`9239576489472294a643ec1e3245582b723ed7f343a7f63ff3a3e992b5268330`;
log `/private/tmp/brane-mysql-oauth-view-fix-native.log`.

The command
`.venv/bin/python -B /private/tmp/brane-mysql-oauth-direct-finish-1793471421260019000/native-launch.py`
passed the remaining five direct cases in 116.063s, zero skips: automatic refresh
followed by actual protected resource dispatch, exact live writer facts and
retirement, rejection after a local write, rejection after actual savepoint
rollback, and native transaction replacement preserving uncertain outcomes.
Capture manifest:
`a515eddb23d87fdb8a9e1b0469db5dbedb456c36d9392224754d3f059cff4c94`;
log `/private/tmp/brane-mysql-oauth-direct-finish-native.log`.
All six direct cases therefore reached and verified the intended direct API
path; the nine passing permission cases were not repeated.

Both final batches used the normal installed catalog profile and verified all
8,133 captured files unchanged. Every batch removed its exact container and
private host data, TLS material and credentials, with no OOM. The approved
host-backed data directory still avoids the full Docker VM disk; elapsed times
are fixture test durations, not matched production benchmarks. Summary/result
coordinates: `/private/tmp/brane-mysql-oauth-completion.json`. These are focused
R&D results; no release qualification or broad suite was run.

SQL Server capture `bbz00da1` passed nine permission batching/mismatch contracts
and the corrected explicit native savepoint case: 10/10 passed in 406.742s. The
savepoint case completed the probe write and native rollback before asserting
writer-fact refusal (100.022s), closing the earlier test gap. The permission count
proof observed four native `iter_rows` acquisitions for four list calls; each
executes one statement, and no per-candidate `get()` was allowed. Long Unicode
coordinates, exact filters, revoked provenance, malformed candidates/limits and
projection/canonical disagreement all passed. Ten normal 0041 catalogs matched,
all 6,786 files stayed exact, temporary entries and progress errors were zero.
Production remained frozen `b1973cc2…`; the sole test delta was approved
`test_direct_resource.py` SHA `d9d39291afff63a61c1cc24efd92477fb24dd1781eecfea5e31015b717a47de6`.
Selected source was `c558ff7179b9af36a25e21f22df87e3f318dd7f2dc530d891ffe55660a8f5182`.
All ten exact database/login/private-file cleanups passed.

The isolated automatic-refresh diagnostic `ytl7poah` reproduced publication
failure at 33.662s inside the existing 30-second refresh window. The outer Direct
deadline still had 12.960s, and credential lifetime at refresh entry was 76.038s.
Thus the initial interpretation excluding all deadlines was incorrect: only
outer deadline/credential expiry were excluded. The original capture likewise
reported publication at 33.900s with the inner deadline expired. No product limit
was extended. Coordinator/acquisition/query files were byte-identical to the prior
main-workstream source; this newly added native workflow exposed an existing
execution path. Failure evidence, phase timings and native cleanup were preserved.
The approved disjoint idle-query composition is being tested in one fresh scenario
with actual native execute counts/times and explicit recovery-work separation.

SQL Server count diagnostic `_dw_jgq7` preserved a failed automatic-refresh run
on the two-file split-idle-query source. The native call meter reconciled 3,742
execute calls over the whole test body, including setup/sign-in; the refresh call
contained 632, of which 392 occurred after explicit failure-recovery entry. Thus
240 refresh execute calls preceded recovery. Native execute time was 7.120s
within 53.593s refresh wall time, excluding fetch/nextset. The global Python
profiler measurably increased wall time (sign-in/grants 65.950s versus 25.639s in
the phase-only capture) and moved the failure to effect-trace recording at
34.647s. These are count diagnostics, not valid uninstrumented deadline or
performance proof. No deadline was extended and no uncertain operation retried.
The exact normal 0041 catalog matched; all 6,786 files stayed unchanged, and
temporary entries/progress errors were zero. Selected source:
`af5d8cb635d82f6f55c09f94da02f9e22f08e031029e357fe7103507100a5915`.
Raw receipts and reconciled counts remain in the disposable local capture.
The exact database, login, private fixture file, remote source stage and
hash-verified archive were removed after receipt retrieval. The final fresh
refresh replay awaits the reviewed local-code-only lease observer and redundant
currentness-guard corrections; this failed diagnostic is not a pass claim.

The first lighter-observer SQL Server capture `tohh554i` stopped during fixture
arrangement with `TypeError`: the new Direct helper supplied `risk_class`, while
the frozen `TypedSelectionFixture.arrange_typed_provider` lacked that optional
argument. No OAuth invocation began, so this is a fixture-composition failure,
not a refresh result. The normal catalog matched and all files remained exact;
setup was 27.727s, whole run 45.893s, with no temporary entries or progress errors.
All exact database/login/private-file cleanup and source/archive retirement
completed. The next immutable capture includes the exact companion test helper
and all seven product Python deltas from the original b1973 base; all 3,546
product Python paths and hashes match the current workspace, and the changed
helper call/signature dependency was checked before staging.

## Oracle OAuth correction: focused native follow-through, 2026-10-31

This is R&D evidence. No live home, released installation, native schema,
installed catalog profile, ANN behavior, native call deadline, or production
resource envelope changed. The isolated cached Oracle 26ai Free 23.26.3 fixture
remained limited to 4 GiB, two CPUs, 1 GiB shared memory and a 128 MiB vector
pool. Its task-owned host data directory avoids the previously full Docker VM;
these durations are not matched production benchmarks. Each worker was capped
at 240 seconds. No prior vector, archive, intake or notification gate was rerun.

The initial 16-case attempt at
`/private/tmp/brane-oauth-oracle-validation-1i_h7qov` used the exact candidate
manifest `b1973cc2b6226de321198d7ab4f3bde3bfc0c31d92e9fc7de028611146ecbbad`
(8,126 files). Ten permission tests individually passed: the nine selected
shared corruption/provenance/exact-filter contracts and a three-candidate
one-native-acquisition check. The exact selector list, launcher, native worker,
and temporary contract composition are retained in that capture's
`selectors.json`, `launch.py`, `native.py`, and
`brane_oauth_oracle_permissions.py`. The 240-second aggregate attempt then
expired during Direct tests: two had reported failure, one was incomplete,
and three were unstarted. It is not a passing 16-case batch. Immediate logs and
`post-timeout-verification.json` preserve the individual passes, unchanged
source/harness, OOM=false, and exact container/data cleanup. The ten permission
passes were not repeated.

The ordinary Direct diagnostic at
`/private/tmp/brane-oauth-oracle-direct-v4xhpsxx` used the final product freeze
`2fad65fa4648e23b6b9d25cf31e3f3306ab300dfc18ee9107f255599eb3d9531` plus only
the scoped test DNS correction; derived source manifest
`f0281234131e071fc437f36140606f70365ee5833925c9826de030d117e83325` contains
8,127 files. The actual call, response, single Bearer send, released leases,
replay rejection and canonical reserved/dispatch/succeeded traces completed.
The case nevertheless failed at its final custody assertion: the original
`current_idle_facts` statement exceeded the existing 5-second native call
budget, followed by lost connection/uncertain rollback. This was **not** an
ordinary-case pass. One test took 89.938 seconds and reported two errors,
including ORA-01940 during schema cleanup; the entire exact disposable container
and its private host data were then removed. `diagnostics.jsonl`, `tests.log`
and `test-result.json` retain the failure. No uncertain outcome was relabeled.

The first isolated query comparison,
`/private/tmp/brane-oauth-oracle-idle-ltxch30g`, seeded only three valid synthetic
Direct trace events through the actual event port and its projections. It
changed only the two locator CTE projections from all columns to `id,sequence`.
Both that narrowed statement and the original statement still exceeded the
unchanged 5-second budget, on independent selected connection owners: 10.066
and 10.373 seconds respectively including failed rollback. This disproved an
extra-columns-only resolution. The test failed; source manifest
`ff70ccc128ccfb5243efbea84cea4997453c5c3184fbd19cd62bad34c653ba63` remained
exact. Failed schema cleanup did not prevent exact container/data removal.

The next diagnostic,
`/private/tmp/brane-oauth-oracle-idle-branches-_6oozp3n`, reused that exact source
and the same normal admission/resource limits. Seven bounded locators each
completed in 1.4–9.0 ms. The state-only evidence branch completed in 0.223 s,
the event-only branch in 0.039 s, and one SQL statement combining those disjoint
branches in 0.177 s. The unchanged decoder accepted all five expected evidence
rows and both idle predicates. One diagnostic test passed in 15.055 seconds;
`branch-results.jsonl` preserves each query result and duration. There was no
CPU-versus-wait attribution or internal ANN-cost claim. Source/harness
verification and exact fixture cleanup passed, OOM=false.

The resulting product correction is limited to
`authorization_journal/resource/current_query.py` and
`authorization_journal/phase/acquisition.py`: return state/event query parts
separately and flatten the two existing callers. The existing native composer
keeps their join plans separate inside one bounded SQL acquisition. Keys,
predicates, complete canonical payload validation, overflow handling and the
pure decoder are unchanged. A source comparison showed byte-identical generated
SQL and binds for SQLite/PostgreSQL/MySQL relative to the narrowed pre-split
shape; Oracle/SQL Server use the two branches. Receipt:
`/private/tmp/brane-oauth-idle-query-parity.json`.

Focused local validation after this correction:

- `.venv/bin/python -B -m unittest tests.unit.substrate.storage.authorization.test_resource_current -v`: existing 12 tests passed in 28.893 s; log `/private/tmp/brane-oauth-idle-disjoint-branches-unit.log`.
- `.venv/bin/python -B -m unittest tests.unit.substrate.storage.authorization.test_query_planning tests.unit.substrate.storage.authorization.test_identity_query_parts -v`: 13 tests passed in 15.722 s; log `/private/tmp/brane-oauth-idle-composition-unit.log`.
- `ResourceCurrentTests.test_current_idle_rejects_missing_or_malformed_canonical_prefix`: one new focused regression passed in 0.015 s. Missing reservation, missing dispatch, and a malformed reservation deadline all fail despite unchanged current projections; restored history succeeds. Log `/private/tmp/brane-oauth-idle-canonical-prefix-unit.log`.
- Scoped Ruff and formatting checks passed. The two product files have 250 and 634 lines, and repository search found exactly the two updated call sites.

The three Direct pairs used the same 8,127-file final source manifest
`c6d65f3d802b46f098a3b3b3816200b9f688f8f6c3fcd69e23452e0bfe5d8d13`.
Each capture derives from `2fad65fa...` plus only the two query files, the scoped
DNS fixture correction, and the corrected real-savepoint shared test. Exact
four-file deltas and before/after hashes are in `source-delta.patch` and
`source-lineage.json`. The selected class in all three is
`tests.integration.extensions.authorization.phases.test_direct_resource.OracleDirectResourceTests`.
Each exact launch was `.venv/bin/python -B <capture>/launch.py` followed by the
two fully qualified selectors recorded in `<capture>/selectors.json`; worker,
launcher and selector hashes are recorded in `<capture>/harness-manifest.json`.

| Capture under `/private/tmp/` | Methods, with `test_` prefix | Native result |
| --- | --- | --- |
| `brane-oauth-oracle-direct-final-s_58dgen` | `ordinary_capability_call_uses_its_exact_oauth_context`; `direct_invocation_refreshes_before_resource_dispatch_without_changing_authority` | Ordinary passed, including the previously failing custody query; refresh failed after response receipt. Aggregate 2 tests, 1 failure, 0 errors, 168.769 s. |
| `brane-oauth-oracle-direct-final-81tt9cym` | `writer_permission_facts_are_exact_and_retire_before_journal_mutation`; `write_after_resource_facts_cannot_rebaseline_writer_authority` | 2 passed, 114.067 s. |
| `brane-oauth-oracle-direct-final-l6f4yf9q` | `savepoint_rollback_after_resource_facts_cannot_rebaseline_writer_authority`; `transaction_replacement_after_resource_facts_cannot_reuse_writer_authority` | 2 passed, 81.901 s. |

The rollback case explicitly observed successful savepoint creation, a real
write, and rollback. The replacement case preserved `outcome_unknown` after a
native commit returned, while refusing credential access, resource send and
reservation publication. These are stronger than the earlier rejected nested
transaction fixture, which did not prove that a write or rollback occurred.
All three batches had zero skips, normal installed-profile admission,
unchanged captured source/harness, OOM=false and exact container/private-data
cleanup; the final task-label container inventory was empty.

The remaining refresh failure occurred in the **second** local-lifetime check
around a currentness acquisition at response receipt:
`_DirectOAuthContext._require_current` -> `_require_local` ->
`ProtectedResourceOAuthContext`'s open/thread/deadline guard. The Direct owner
sets a 60-second budget before initial acquisition and refresh. This trace alone
does not prove which local predicate failed. Read-only inspection identified an
adjacent duplicate: the transport's fresh post-response `_current()` was
immediately followed by `_receive_response()` performing another full
currentness check, with no intervening provider callback or external effect.
A corresponding duplicate exists after the transport's post-DNS check. The
bounded correction and final refresh replay are recorded separately below;
the failed refresh above remains a failed result.

The next refresh replay at
`/private/tmp/brane-oauth-oracle-refresh-final-gr0ku55n` derived manifest
`be270b5290b0314d2c069e59b9b6ee991be357afc2d494b4f2c4b7e7060b48f1` from
`c6d65f3...` by changing only the reviewed two private callback guards and the
successful-settlement preliminary read. The transport's fresh checks and final
writer validation remained, as did all deadlines. A temporary per-method
diagnostic recorded no credential, payload, exception message or SQL text.
Its first launch stopped before any test at the existing 15-second Docker
seed-create cap. Two bounded exact-name inspections found the seed absent,
the task-label inventory empty, and the cached image's declared volumes null.
The unchanged retry created its seed in 0.056 seconds. Failed startup logs and
both reconciliation JSON files are retained separately.

That replay failed one refresh test in 92.260 seconds. It proved that the local
guard failed because of the deadline: open=true, same-thread=true, remaining
budget -0.256 seconds after the public response-admission currentness read.
The container and private data were removed; OOM=false, 8,127 captured files and
runner hashes verified. This globally instrumented fixture is **not** evidence
of product latency. Follow-up inspection found that its lease assertion used
`sys.setprofile` on every Python call, and the temporary worker also installed
a global trace for caught exceptions. Both observations are recorded rather
than hidden by increasing deadlines. A subsequent replay uses targeted
per-code lease observations and only bounded method diagnostics.

The targeted-observer capture
`/private/tmp/brane-oauth-oracle-refresh-targeted-_08m1bwe` used manifest
`830fa186e84c29f88e29b818f7a4940d3e0d469422398b3f319c2c514d900cee` and no
worker global trace/profile. A second pre-DB seed-create timeout was preserved
and reconciled by two exact-name absence checks and bounded healthy daemon/image
inspection before the unchanged retry. The subsequent test stopped in fixture
setup with `TypeError` (one error, 15.411 s): the Direct helper's new optional
risk-class call had been captured without its matching typed-selection helper.
No OAuth invocation ran. This was a capture dependency omission, not a product
failure or a passing refresh. Exact cleanup and source verification completed.

The coherent successor,
`/private/tmp/brane-oauth-oracle-refresh-coherent-v0_9gv79`, adds only
`tests/integration/extensions/authorization/registration_storage/typed_selection_fixture.py`
with SHA-256
`67ad2d6d1dd41f3b3ede863aaf5f5856bf988148cbe63b9d0b617640c1195ff6`.
Its source manifest is
`3b69665ba0edfcca5fdfef0ed2b5c1fec92879177dbcba24e28584d2b76c829a`.
Preflight imported both classes from the frozen source, checked the optional
`risk_class='low'` signature and unchanged native LOW default, and verified no
global trace/profile. The actual Direct lease observer, SHA-256
`06753fe2e33c9075ee77036eeb97acf8cc7c04fc146493a57e2ecefac06d75c6`, uses
per-code `sys.monitoring.PY_START` for the same handler, send and four vault
methods, preserving the same active-lease assertions and cleanup.

The coherent replay **passed one automatic-refresh test in 74.931 seconds**,
with zero failures, errors or skips. The actual response, rotated credential,
unchanged authorization binding, canonical trace sequence and zero active
storage leases at observed effects were all checked by the original shared
contract. The final writer currentness check retained 12.669 seconds of the
unchanged 60-second Direct budget. The worker asserted no global trace/profile
on entry and exit. All 8,127 captured source files and runner hashes were
verified unchanged; no admission profile override was used. Exact container,
private database files and credentials were removed, OOM=false. A final
read-only task-label inventory was empty; no unrelated Docker resources were
modified. Receipt: `<capture>/final-cleanup-verification.json`.

**Oracle focused closure:** ten permission contracts and all six Direct
contracts now have native passing evidence. These are staggered source
captures, not one uniform final-freeze suite. The failures and setup-only
attempts above remain explicit. Machine-readable selector/source/result and
cleanup summary:
`/private/tmp/brane-oracle-oauth-completion-20261031.json`. No broader gate,
production latency claim, deadline/resource increase or release qualification
is implied.

SQL Server final automatic-refresh gate is closed by capture `rukh4ufz`. The
exact shared Direct selector
`test_direct_invocation_refreshes_before_resource_dispatch_without_changing_authority`
passed in 85.894s (104.602s including native harness setup), with no skips. The
phase-only diagnostic measured refresh at 11.570s and complete invocation at
27.536s; the last observed outer deadline still had 32.918s. Fixture setup
(30.465s) and sign-in/grants/default connection (26.592s) are separate. The
unchanged test verified successful protected-resource dispatch/response, durable
traces and zero active storage leases at the same six observed effect functions.
The observer used code-local Python monitoring; no global profiler or trace was
installed, no product deadline was extended, and no failed uncertain invocation
was retried. These timings describe this focused correctness run, not a matched
benchmark or release qualification.

The command was
`.venv/bin/python /private/tmp/brane-sqlserver-counter-transport.py /private/tmp/brane-stage2-sqlserver-capture-rukh4ufz run`
with the existing 480-second native cap. The normal installed 0041 catalog
matched, all 6,786 captured source/plugin files remained unchanged, and temporary
entries/progress errors were zero. Root-composed manifest:
`d510c949ca15e739478f506f11c6a9425201e77e5967b760c8b503e46bb1232f`;
selected source:
`0cbe686e773435e9edabf38063018578952b0bf9eb57eb05d258c727afb98272`.
All seven current product Python deltas from the original b1973 candidate were
included, along with the explicit Direct observer/companion fixture deltas and
the already frozen corrected native test module. Every one of 3,546 product
Python files matched the current workspace again after completion.

All exact fixture database/login/private-file cleanup and hash-checked remote
source/archive retirement passed; final free space was 2.56 GiB. No SQL Server
native gates remain for this OAuth follow-up. The machine-readable map
`/private/tmp/brane-sqlserver-oauth-completion.json` lists nine permission and six
distinct Direct cases with each passing capture, selector, duration and source
coordinate. It preserves all earlier failure corrections and explicitly avoids
claiming that the unaffected earlier cases were rerun on the final source.
