# Platform operation-owned database work: R&D execution

Started 2026-10-31 after explicit owner approval of the
[expanded plan](oauth-operation-db-plan.md) and [inventory](platform-db-access-inventory.md).
Status: **In progress. No platform completion or release qualification claimed.**

## Scope and initial source

Preserve unrelated work in the existing dirty tree. Use disposable homes and
native fixtures; no live-home reset, deployed package replacement or qualification.
The frozen pre-change source is `/private/tmp/brane-platform-baseline-1u6rb6rw/source`:
8,129 files; source-manifest SHA-256
`2c9eda7fa80756744687f8437416a6b10a77e30129c5a199c044f99564041beb`.
The baseline owner checked copy hashes against the unchanged workspace before
product edits. Later measurements must identify their own source coordinates.

## First baseline observations

These are actual Python driver calls from the frozen source, not the earlier
SQLite trace-count labels. Baseline artifacts and exact harness commands are
being consolidated before the first shared-contract proof closes.

| Scenario | execute | executemany | Read executions | Qualification |
| --- | ---: | ---: | ---: | --- |
| Protected document including refresh | 588 | 4 | 193 | Exact prior scenario reproduced; 22 fixture execute calls including 17 reads excluded |
| Protected document with current token | 402 | 0 | 166 | Same frozen source and driver meter |
| One-message indexing | 1,101 | 12 | 570 | 20 commits; scenario includes its existing durable/effect stages |
| Memory observe | 1,318 | 3 | 583 | Actual installed fixture path; baseline owner is recording the exact boundaries |
| Memory remounted recall | 654 | 0 | 273 | Distinct from a cold process or whole Agent turn |
| Record page limit 1 / 10 / 50 | 71 / 332 / 1,492 | 0 | 65 / 326 / 1,486 | Warm selected owner, 51 simple records, pagination witness included; setup/cleanup excluded |
| Idle scheduler | 20 | 0 | 10 | Does not establish populated list or dispatch cost |
| Scheduler list 1 / 8 | 78 / 554 | 0 | 73 / 549 | Collection read fan-out; actual dispatch remains separately scoped |
| Agent model/tool/model owner fixture | 1,173 | 6 | 658 | 15 commits; outer Run/egress fixture-owned, not whole-turn cost |
| Onboarding empty / both defaults configured | 131 / 157 | 0 | 61 / 77 | Status service; no mounted providers, not an entire Shell reload |
| Fresh CLI conversation list 0 / 1 / 8 | 33 / 35 / 42 | 0 | 20 / 22 / 29 | Actual process startup/admission included; two physical opens and closes |

The record page adds 29 executions per additional validated row. It already
shares one selected snapshot, so this is a page-wide set acquisition problem,
not a connection-pooling defect. No numerical reduction is claimed yet.

## Active slices and gates

- Bounded ADR-175/160 amendments and the existing OAuth companion: preserve
  callback custody, complete currentness, canonical writes and uncertain outcomes.
- SQLite/PostgreSQL committed-change evidence; preserve native rollback witnesses.
- Native structural-generation coverage before retaining expensive profile audits.
- Closed OAuth acquisition and multi-event reservation proof across five adapters.
- Page-wide record integrity evidence and non-OAuth onboarding observation proof.
- Baselines for remaining owners and actual user-facing composition, then the
  approved owner migrations; no OAuth-only closeout.

Each slice records focused commands/results and any changed physical-budget
assumptions. Native batches disclose their constituent statements. Existing
SQL Server ordered-event insertion and MySQL/Oracle readback/plan constraints
must be proved, not hidden by counting one procedure submission as one SQL.

## Initial prototype results

These are R&D candidates, not the final routed platform result. The source is
changing; each native or driver-meter artifact records the captured source.

| Candidate | Observed result | Evidence / limit |
| --- | --- | --- |
| Onboarding complete readiness observation | SQLite empty 25 execute / 20 reads; inference default 27 / 22; both defaults 32 / 27 | Same status DTO and configured-source validation; candidate not yet routed. `/private/tmp/brane-onboarding-candidate-t6wi0e8y`; mounted-runtime currentness callbacks remain separate boundaries. |
| Record page-wide integrity acquisition | SQLite limits 1 / 10 / 50: 32 / 32 / 36 execute | Same 2 / 11 / 51 rows including limit+1 witness; test-only substitution into existing query. `/private/tmp/brane-record-page-prototype-second`; production routing still gated. |
| Closed OAuth resource facts | SQLite first 3 execute, unchanged repeat 1; PostgreSQL first 4, repeat 1 | SQLite first use includes two connection initialization PRAGMAs; PostgreSQL includes namespace inspection and two initialization SETs. Exact ordinary permissions and selected admission join the payload. Private fixed-read profiles retain generic callback controls elsewhere. |
| Fixed refresh reservation | SQLite 7 DML execute + 2 executemany | Five canonical events and complete graph retained; final projection coalescing removes intermediate writes. Not the full OAuth operation count. |

The original native early-proof matrix is now closed on all five engines. Oracle's
initial mutating-table error for the relation `INSERT ALL` batch was corrected by
a single-target set insert and the native rerun passed. SQL Server's current guard
still requires five ordered event inserts; native statement counts disclose this.
New acquisition and command shapes below have separate focused proof gates.

The adversarial prerequisite review found that an unrelated completed record
preparation or grant refresh could republish global readiness while an earlier
record preparation remained incomplete. Completion now checks outstanding record
work; native interrupted-A / unrelated-B and grant-refresh tests passed.
No expensive structural audit has been removed on the strength of an incomplete
coverage claim. MySQL's private read profile uses its proven independent committed
clock/context confirmation instead of assuming shared named-lock behavior.

PostgreSQL grant provisioning now invalidates the structural profile before
dispatch, commits grants, verifies the actual runtime principal's independent
view, then publishes the new generation under the original maintenance custody.
It refuses an active caller transaction. Bootstrap, ordinary maintenance, managed
setup, and restore call sites use the same fixed routine; focused native tests
cover dispatch failure, excess runtime authority, generation visibility and
caller-transaction preservation. All four PostgreSQL native grant tests passed;
onboarding parity and both record-page graph/historical-reference proofs passed.

The full native PostgreSQL restore rehearsal exposed an existing code-only
recovery defect: the session retained the backup's provider revision after
publishing the target history. The exact target revision is now checked after
publication, matching SQLite's existing behavior; the same missing assignment was
corrected in MySQL/Oracle. PostgreSQL normal restore and lost-native-acknowledgement
recovery both pass (2 tests, 20.232s). Evidence:
`/private/tmp/brane-pg-grants-frozen-4gttrxnl/restore-tests-v2.log`, frozen source
manifest SHA-256 `43511cde770a615a8825c6a6cac958003c61dc743a219adbb272f1cdbfb2b8b1`.
MySQL and Oracle's matching corrections now pass both exact native restore
regressions: MySQL 2 tests in 59.579s and Oracle 2 tests in 332.973s, including
real dump/import utilities and lost-acknowledgement reconciliation without replay.
Evidence: `/private/tmp/brane-profile-focused-kw0iwdaa/mysql-restore-tests.log`
and `oracle-restore-tests.log`, frozen manifest
`445f0ab3f328da6532a2849d4e3a09b7c083d8850c28535e375040bc2ae09004`.
The first test wrapper failed on duplicate `environment` arguments; the next run
hit concurrent source-artifact mutation. Both failures are retained; the final
native run used an immutable private source capture and actual 17.11 tools.

Explicit record-maintenance retry now derives typed lifecycle/activity inputs
through existing operator custody, with full canonical admission; it never
falls back from an ordinary runtime refusal. SQLite and PostgreSQL native retry,
stale-input rejection and ordinary-refusal checks passed. ADR-175 records the
bounded recovery seam; all adapters implement it. Broader native proofs continue.

## Actual Shell and CLI baseline

The frozen-source browser rehearsal found 3,209 driver execute calls (2,041 reads)
in 35.006 seconds of visible idle on the empty disposable workspace:

| Attributed owner | execute calls |
| --- | ---: |
| Pending-input worker | 1,134 |
| Scheduler | 660 |
| Claim-next-turn worker | 495 |
| Relevance worker | 140 |
| Corpus-revision HTTP long poll | 644 |
| Operational status | 72 |
| Notifications | 34 |
| Index/settings and other requests | 30 |

Evidence: `/private/tmp/brane-inspection-baseline-pc4rn6ru/shell-connected`.
All 13 physical handles closed; the driver meter is valid. The fixture's incomplete
profiles caused recorded input/routing 503 responses, so this is an attributed
empty-workspace baseline, not configured-product qualification. Its 51.814-second
warm window includes ordinary polls and is not presented as a single reload cost.
The initial failed browser-binding fixture is retained separately.

Fresh CLI help uses no SQL. Plugin list and plugin-settings list each used 26
execute calls / 13 reads; CLI onboarding status used 148 / 70. Repeated windows
matched. Evidence: `.../cli-valid`; startup/admission is included. Worker and
long-poll empty-path acquisitions now take priority alongside the populated
semantic owners; reducing request frequency without preserving behavior is not
the proposed remedy.

## Direct transport and response preparation

The shared typed transport now has explicit host-continuation hooks. Defaults
retain Agent/MCP currentness behavior. Only the direct owner may use its exact
acknowledgement or immediately preceding admission for nested local checks;
DNS/TLS/vault/send/receive and public provider entries retain their real boundaries.
The new pure normalized-response ticket contains comparison evidence only,
retains its original raw handle, rejects changed binding/owner/thread/reuse and
invokes no invalidation writer. The direct settlement owner must consume it only
after fresh authority or exact reflection-rejection validation. Production direct
routing remains gated while that integration is completed.

`python -m unittest tests.unit.connections.test_oauth_resource_http
tests.unit.app.services.secrets.test_mcp_bearer_response -q` passed 31 tests.
Existing callback-bearing response admission remains covered by the same suite.
No final OAuth count or platform completion is claimed from these unit results.

## Whole-operation candidates and remaining work

The first frozen direct OAuth candidate uses **132 execute** for a current token,
and **273 execute + 2 executemany** for refresh, compared with 402 and 588 + 4.
The refresh candidate has 88 read executions. Fixture activity (22 execute) is
excluded, the native meter is valid, and all handles close. Evidence:
`/private/tmp/brane-direct-candidate-53lzgkdi`, manifest prefix `4c350015`.
These are intermediate results, above the plan's budget; they are not completion.
The breakdown identifies remaining direct journal readbacks/projection audits and
fixed refresh transaction/profile controls. Subsequent reductions must retain
canonical replay, exact independent receipts and native contention deadlines.

The scheduler set-read candidate measures **32 / 32 / 34 execute** for one
schedule, eight schedules, and eight schedules with retained occurrences, versus
78 / 554 / 898. Evidence: `/private/tmp/brane-scheduler-set-candidate-first`.
Its claim path is still unchanged at 1,576 execute + 32 batches (four claimed,
four capacity-skipped); collection savings must not be attributed to dispatch.
Ten pinned SQLite empty-work observations use ten execute calls in total, with
no physical opens during the action and no live handles after cleanup. The
endpoint has not yet been routed through that conservative availability check.

Corpus long-poll candidate: a 15-second unchanged wait uses **110 execute / 38
reads**, versus 280 / 180. Two initialization PRAGMAs are included. Mounted plugin
list uses **9 execute / 4 reads**, versus 18 / 8. Initial/final full authority,
changed-frontier revalidation and final HTTP authority remain. Evidence:
`/private/tmp/brane-corpus-candidate-5ro0_g9a`. Native followups precede routing.

SQL Server historical record-page verification exposed an existing nested-reference
DDL defect before query execution: nested IDs used `NVARCHAR(max)` while their
foreign-key targets use `NVARCHAR(512)`. The exact-table compiler correction and
focused DDL regression passed; the failed native selector is being rerun. Other
engines passed both simple and historical-reference page cases. The failed native
evidence is retained under `brane-stage2-sqlserver-capture-lq3zpit8/evidence`.

## Shared Agent and runtime authority reads

`RunStorage.read` now uses the existing generic admitted read phase, retaining
the callback gate, exact selected history, participant affinity and independent
release confirmation. It exposes no closed-reader exemption. The same frozen
model/tool/model fixture uses 1,119 execute versus 1,173; this modest saving does
not establish an efficient whole Agent turn. Evidence:
`/private/tmp/brane-agent-phase-prototype-1u_zfbit` (manifest
`9fd7860e2422755e7d463ca6375c598a413797f59c1c92d30cb8259035b6c876`).
That fixture's fallback model preparation repeatedly invokes metadata resolution;
production's configured Profile already retains that metadata. A separate actual
public-launch baseline is therefore required before further owner changes.

Runtime authority snapshots used by inference, routing and scheduler planning now
share their admitted phase's history instead of rereading it separately. A frozen
same-fixture helper comparison measures warm **15 → 11 execute**, **10 → 5 reads**;
the first candidate call uses 13 execute including two confirmation-connection
initialization PRAGMAs. Evidence: `/private/tmp/brane-runtime-authority-cost`.
This is a helper measurement, not a whole inference claim.

Focused Run storage/model/Memory/artifact regression checks passed 49 tests in
35.540s. A new independent-confirmation-failure test proves phase/getter retirement;
the combined authority/Run test selection passed 27 tests in 10.570s. Actual grant
revocation remains visible between reads. Tests that assumed a reader retained a
physical connection were corrected to observe its explicit borrower. Two fixture
runtime owners missing cleanup were also corrected; production provider ownership
is unchanged. Native PostgreSQL authority parity is queued. No release gate ran.


## Native structural-profile retention

MySQL, Oracle and SQL Server selected runtime owners now retain one private
structural profile. Its key includes the selected revision/history, the fresh
native principal/context, and the complete protected schema head. Supported
runtime grants and declared-record preparation commit nonready evidence before
native changes, verify the result, then publish a new generation under existing
maintenance custody. Any pending record preparation or layout prevents unrelated
preparation or static grant refresh from publishing ready. Scoped online vector
preparation retains its independent object-set custody and availability rules.

The profile is published only after acknowledged borrower cleanup and discarded
on failure. Oracle and SQL Server fixed reads hold the existing shared maintenance
barriers. MySQL preserves its native read-only witness and performs one fresh
schema-head/context SELECT after acknowledged snapshot rollback, on the same
physical connection; mismatched or nonready evidence withholds the read. The
MySQL test includes a complete maintenance interval returning to equivalent
grants, so equality of old MVCC data cannot hide the generation change. Oracle
keeps permitted enabled roles: role-free witnesses need no additional query,
while role-bearing witnesses read the exact enabled-role set.

Focused R&D evidence, with fixture work outside the assertions:

- MySQL generation6, retention5 and actual personal maintenance retry1 passed
  (12 tests, 133.422s; source manifest
  `6ec241d2c725a15291ab618e6f7fd18b9b2ace1f39c848e19e125f382c96ce22`).
  Evidence: `/private/tmp/brane-profile-focused-ktyuoijr/mysql-profile-evidence`
  and `mysql-profile-tests.log`. A later real lost-rollback-acknowledgement case
  also passed in `/private/tmp/brane-memory-candidate-h2d8ltcx`.
- Oracle generation6 and actual personal maintenance retry1 passed in
  `/private/tmp/brane-profile-focused-ikjbwb80`, manifest
  `7a53814c5a8cf3f5370719472e9ec799493f7b4dd0a95fe91edbe8bca4c58e79`.
  The first retention4 failed because the old exact clock audit rejected a
  second valid guard spelling in thirteen existing vector-artifact tables.
  It now recognizes the two complete installed bodies, with no SQL normalization
  or guard changes. Installed-source, changed/missing-guard and excess-authority
  unit cases pass. Corrected native retention4 passes in
  `/private/tmp/brane-profile-focused-4_4xxrbn`, manifest
  `82994eba91efb240c42423953c0ef2d09275a1f539d9aff1a238fc4d24675914`.
- SQL Server generation6 and retention2 passed in
  `/private/tmp/brane-stage2-sqlserver-capture-lq3zpit8/evidence`, manifest
  `ec9dff7262a3703be95bc2e87209f0e84019b07974f0f3ad0e7f8ec59a599d4e`.
  Separate follow-ups also passed: personal maintenance retry in
  `/private/tmp/brane-stage2-sqlserver-capture-xcjhrpl7/evidence/mutations-native-result.json`
  (source `aeae0b88720bb0cd16dde26f59b470723654e14b055b39ce318fc8bba660958a`),
  and caught fixed-read failure in
  `/private/tmp/brane-stage2-sqlserver-capture-q6rqgaaq/evidence/observations-native-result.json`
  (source `1be85b0e08c63e76d61fe9ac046a83872d0fb6f5930666e33d2783853dbabb32`).

Each engine proved one cold eligibility audit, zero on a clean warm reuse, and
one after supported grant-generation change. These numbers count audit function
invocations, **not Python SQL calls**; the full operation driver measurements
remain the performance evidence. Existing rollback-sensitive transaction and
mutation witnesses are preserved.

The three native adapters also expose private composed-clock query parts and a
pure decoder, bracketed by the original native witness. Ineligibility disables
retention; a replaced witness withholds the result. Native tuple parity passed
on MySQL and Oracle in `/private/tmp/brane-profile-focused-h71w1_ob` (manifest
`ae0782f751f289e2318ef04b5f61d1b2de295befc20ac7c5d254a63f0c02a02e`), and
on SQL Server's clock case in
`/private/tmp/brane-stage2-sqlserver-capture-pvz6v26i/evidence/memory_cost-native-result.json`
(manifest `a9dddfc11e946d57be3bb29fa7c8ee5c61bfce8e776fb190c112bfea6bc08419`).
The SQL Server group's separate Memory cases failed and are not claimed as
passing evidence. These clock checks do not assert a whole-operation call budget.

Clock coverage is bounded by the retained facts' dependencies. The Agent bundle
reads tracked fixed Core tables; it excludes dynamic record values and native
ANN payloads. Oracle's dynamic record insert guard does not independently advance
the global clock, and native ANN tables retain their scoped publication and
custody proofs. The global clock alone must therefore not authorize reuse of
those payloads across acquisitions. This is distinct from structural-profile
currentness, which covers declared-record preparation and its maintenance head.

Oracle's normal OAuth check exposed a cleanup distinction: temporary CLOB
creation intentionally discards its transport, but a settled transaction and
acknowledged native close still certify cleanup. The owner now reports that
receipt while retaining neither the connection nor its structural profile.
Failed close, uncertain transaction and explicit premature borrower close remain
unconfirmed. The owner/profile unit checks pass (24 tests); the active Oracle
OAuth invocation passes in `/private/tmp/brane-profile-focused-kw0iwdaa`, source
`445f0ab3f328da6532a2849d4e3a09b7c083d8850c28535e375040bc2ae09004`.
This verifies cleanup correctness; CLOB-related transport disposal remains part
of the measured operation cost.

A later refresh cancellation check also exposed an exception-context error:
Oracle's pooled cleanup inspected `sys.exception()`, which may describe an
already handled caller error rather than this borrower's execution. It now
tracks completion of its own yield. Successful new reads inside a handled error
confirm cleanup; actual borrower failures remain unconfirmed. The failing unit
reproduction is preserved, 26 owner/profile units pass, and the five native
refresh receipt cases pass within the six-case Oracle group at
`/private/tmp/brane-profile-focused-5zkgl6za/oracle/test-result.json`
(source `b78f0c03fcb601284f92aa649ba06a503af53dd586e2de6e6f72f8d67c1df7ee`).

SQL Server non-retaining owners likewise distinguish disposal from failed
cleanup. A receipt now requires an idle native transaction/context check and the
exact acknowledged physical close; it never publishes a retained profile. This
adds one existing native control SELECT for a receipt-bearing disposable lease.
Connection and outcome unit checks pass (34 tests). The native successful-close
and lost-close-acknowledgement case passed in 22.22s, within the passing four-case
history group at
`/private/tmp/brane-stage2-sqlserver-capture-85blylwn/evidence/history-native-result.json`
(source `9bbb087787f75c932856cc6969c8c120735ddd3a175e46abe5f177a0055bbb5a`,
verified after the run with no temporary resources remaining).

Restore coverage depends on the existing external history boundary, not on a
claim that an imported database counter is rollback-proof. Supported restore
requires prior anchor enrollment, retires the prior selected owner, holds
exclusive external-history custody, and durably closes admission before native
replacement. Anchored sessions and closed resource acquisitions hold shared
external custody through native cleanup. An imported historical ready schema
head cannot reopen that external record; unknown replacement remains closed.
The existing history-admission and history-anchor focused suites passed 19 tests
in 0.161s, including refusal before native acquisition and retained logical-owner
reentry. Direct operator adapters retain their explicit host-custody precondition;
arbitrary DBA mutation is not a supported cache invalidation path. These history
boundary checks are focused conformance evidence; the separate native restore
regressions are recorded above. Neither constitutes release qualification.

The six-case MySQL refresh-receipt rehearsal exposed a separate operational
memory limit: its disposable 4 GiB container was OOM-killed after two passing
cases. All remaining cases passed in smaller fresh groups, but a single fresh
schema also approached the cap. Native counters attributed the largest growth
to `memory/sql/sp_head::main_mem_root` and `memory/sql/TABLE`; much occurred during
Core/OAuth fixture preparation, before refresh. Two native client threads were
created, which is not a count of Python connection opens. Schema teardown released
the reported table/program allocations while process memory remained resident.
Repeated fresh schemas may amplify the rehearsal pressure; they do not explain
away the single-schema observation.

A controlled **disposable fixture configuration** experiment set only
`table_open_cache_instances=1`, retaining the same source, guards and 4 GiB cap.
The same positive case passed with a peak of 954,822,656 bytes instead of reaching
the cap. The original six-case batch then passed in 112.280s, peak 1,412,521,984
bytes. MySQL documents this setting for large-trigger memory pressure under its
default cache partitioning ([MySQL 8.4 system variables](https://dev.mysql.com/doc/refman/8.4/en/server-system-variables.html#sysvar_table_open_cache_instances)).
Evidence, including the original failure and both comparisons, remains under
`/private/tmp/brane-profile-focused-_u5k13gm` (source `5384c04f…`). Subsequent
disposable MySQL gates explicitly record this setting. Product/server defaults
were not changed; this closes that rehearsal OOM, not a production memory budget
for default-configured or highly concurrent MySQL deployments. Operators still
need a cache/memory configuration appropriate to this trigger-heavy schema.

The steering corruption checks exposed a MySQL cursor-lifetime defect: closing
an iterator delegated `close()` to its leased cursor before the enclosing cursor
context exited, masking the intended `PendingInputConflict` with a scope error.
Explicit iteration leaves closure with the existing context owner; shared lease
guards remain unchanged. Oracle already iterates explicitly, and SQL Server
yields detached rows. Three real buffered-driver regressions reproduced the
failure; all 18 iterator and lease-handle checks pass after correction. The exact
two native steering cases then passed in 41.152s (43.656s including worker setup),
with source `6f07cbe8891f792f4c55a08480b2e96e2f3c7d8e8b70e120429d1d7af1d8f9ee`
under `/private/tmp/brane-profile-focused-r09fyq63/mysql-steering-frozen`.

That rerun also corrected a fixture provenance gap. Python workers launched with
`-I` resolved the live editable checkout despite the parent importing a frozen
copy. An intervening live-source edit caused a separate worker-handshake setup
failure, preserved alongside the original cursor failure. New worker gates use
a disposable interpreter whose parent and isolated child both resolve the exact
frozen package and worker module; source and interpreter path configuration are
verified. Earlier parent-manifest checks alone do not attest child source.
Their scope must be assessed against the relevant child bytes before treating
them as exact-source worker evidence; this is not a product admission change.

### Native driver accounting scope

The native gates above and the later installed-plugin workflows principally
prove behavior, authority, cleanup and source provenance. Passing them does not
establish a complete native operation call budget. SQLite totals must not be
presented as MySQL, Oracle or SQL Server totals. The later same-source native
Memory measurements below explicitly distinguish their driver and process scope.

The existing portable driver observer does provide these historical, real
Python `execute()` entry counts for the narrower Memory participant owner:

| Engine | Observe preparation | Recall preparation | Warm Observe parent read | Warm Recall parent read |
| --- | ---: | ---: | ---: | ---: |
| MySQL | 235 | 218 | 34 | 32 |
| Oracle | 193 | 178 | 26 | 24 |
| SQL Server | 148 | 136 | 33 | 31 |

These windows exclude installation, fixture grants/materialization and the
actual Observe used to seed Recall. Preparation is owner preparation after
fixture setup, not a cold process start. Both warm repetitions match; adding
the exact child embedding grant costs one additional execute per engine.
The measurements predate the final participant/application changes. Their
source coordinates and receiver-separated records are inventoried in
`/private/tmp/brane-memory-native-driver-inventory.md` and the adjacent JSON:
MySQL `90b855f6…`, Oracle `82994eba…`, SQL Server `9bbb0877…`.

Explicit driver methods remain separate from execute counts. MySQL and Oracle
each perform 15/14 `Connection.rollback()` calls in these Observe/Recall
preparation windows, and two per warm read. Oracle preparation also records two
`Connection.close()` calls; its warm reads record none. SQL Server's recorded
close calls are **cursor** closes. Internal driver delegation and cursor
iteration are not additional application SQL executions. This observer does
not instrument connect functions, so it cannot establish physical open totals,
wire round trips or database-internal work.

Native control costs also differ by owner. MySQL retained fixed reads require
the fresh post-rollback schema/context SELECT described above. Oracle preserves
its staged admission and original snapshot/role witnesses. SQL Server fixed
confirmation uses separate begin and validated-rollback command batches, and
receipt-bearing non-retaining leases require their idle/context check. The
bounded OAuth event sets use genuine multirow statements on SQLite/PostgreSQL; grouped
Oracle/SQL Server event commands still contain ordered individual event DML.
One Python execute of such a batch is not one constituent DML statement. These
source-backed distinctions explain why an adapter's payload-query count cannot
stand in for its complete execute/control budget.

### Whole Memory native driver measurements

The installed Memory workflow was measured on exact source
`db5a1ed77b8bb054d9f3a82702e0819039300821350ee08b278c95987f6fdb35`
(8,251 files), using the same fixed plugin and fixture-excluded action windows.
The observer records parent-process and thread driver entries, not connection
opens, wire round trips, or uninstrumented subprocess activity. Both native
workflow reports are complete and valid with no observer errors. Result,
receipt, remount, Recall and forget assertions passed.

| Action | SQLite Core executes | MySQL native executes | Oracle native executes | Local SQLite coordination, each engine |
| --- | ---: | ---: | ---: | ---: |
| Observe | 389 | 1,723 | 1,379 | 100 |
| Recall, both repetitions | 231 | 1,162 | 903 | 0 |
| Manager query | 25 | 129 | 97 | 0 |
| First forget | 55 | 174 | 134 | 0 |
| Replayed forget | 42 | 161 | 122 | 0 |

Observe additionally performs three executemany calls on each engine. The
native Observe windows record 11 explicit driver commits and 86 rollbacks;
the two local coordination commits bring the total to 13. Recall records five
commits and 62 rollbacks. These are separate units from execute entries.
Oracle also records ten physical `Connection.close()` calls during Observe
and six during each Recall; the observer does not establish corresponding open
counts. MySQL cursor closures are not connection closures.

The native multiplier is a remaining implementation cost, not a justified
payload budget. MySQL restores seven session settings on each reusable borrow:
658 SET executes across 94 reset sequences during Observe, and 469 across 67
resets during Recall. A fixed participant read executes 15 statements around
one payload; 16 Observe checks cost 240 executes versus 16 on SQLite, while
four Recall checks cost 60 versus four. Oracle prepares each borrow with four
ALTER SESSION statements and two SELECTs; one SELECT rereads ALL_TABLES. These
repeat 94/67 times. Its participant read costs 16 executes because the original
admission and payload remain three native SELECTs inside one snapshot.

The complete native artifacts are under
`/private/tmp/brane-native-memory-meter-efpmkjtg/{mysql,oracle}`; receiver/phase
analysis and the source-backed comparison are in `mysql/sqlite-comparison.md`
and its JSON. MySQL's runner passed. Oracle's actual workflow passed, but its
launcher also supplied an accidental `--method` selector, creating a separate
loader ImportError and a nonzero overall test exit; this preserved harness
failure does not change the completed workflow report. Both exact disposable
containers and the Oracle seed were independently confirmed absent.

The first correction folds MySQL's seven assignments into one SET while
preserving protocol reset, database, charset, autocommit and every assigned
value. Twenty-three owner unit tests and two real MySQL state/reuse and rejected
assignment/disposal tests pass on source `24caac9c…` at
`/private/tmp/brane-mysql-reset-fold-35vspdrh` (21.771 seconds). It is active in
the working tree. The final whole operation has not yet been remeasured after
that change; arithmetic savings are not reported as measured totals. Oracle's
four session assignments are also folded into one ALTER SESSION, retaining the
namespace and ALL_TABLES checks. Native state/reuse and rejected-setting/disposal
cases pass on `942d686c…` at `/private/tmp/brane-oracle-reset-fold-laclxfna`
(30.318 seconds). This correction is active; neither engine's whole workflow
has been remeasured after the folds. Closed reader and Oracle catalog corrections
remain separate work requiring their original authority, maintenance and cleanup
guarantees.

## Routed paths and actual public Agent launch

The original cross-adapter early gate is closed. SQL Server's final historical
record-reference case passed in 74.07 seconds after correcting nested reference
column width; the other 21 original cases had already passed. The three targeted
SQL Server mutation follow-ups passed with source `aeae0b887…`; exact fixture
cleanup and unchanged source were verified. This is focused R&D evidence.

Record paging is now routed: limits 1 / 10 / 50 use **31 / 31 / 35 execute**,
compared with 71 / 332 / 1,492. The same pagination witness and canonical graph,
references, authority and catalog checks remain. Evidence:
`/private/tmp/brane-scheduler-candidate-source-dmffsdtk/record-routed`, source
manifest `afa411430c99a256924587360603c2da32e4c0939f22ddc4951240b0ac16febd`.
This does not close semantic-record snapshot or record-change paths.

Onboarding, plugin-list and corpus-wait routes are active. Actual CLI onboarding
uses **42 execute / 29 SELECT**, compared with 148 / 70; two repetitions match.
CLI plugins/settings remain 26 / 13 and help remains SQL-free. Evidence:
`/private/tmp/brane-public-launch-routed-cli-6sjimz_d/cli-valid`. The combined
browser idle measurement is recorded below; the remaining polling owners are still under investigation.

The actual public Agent launch exposed a substantially larger cost than the
limited model/tool/model fixture. The corrected fixture retains the real worker's
conversation-history handles and selects the actual context compactor and model
request preparer through their existing contracts. Both the frozen baseline and
current captures use isolated Python workers pinned to immutable source.

| One completed public model Move | execute | SELECT | COMMIT |
| --- | ---: | ---: | ---: |
| Frozen baseline | 16,499 | 13,314 | 48 |
| Generic Run read admission | 16,231 | 13,030 | 48 |
| Model authority checks use read phases | 12,811 | 10,402 | 12 |
| Same-phase detached turn facts | 9,082 | 6,673 | 12 |
| Composed context and pure Profile observation | 6,333 | 4,668 | 12 |

All five executions have one actual model request and one completed Move.
Preparation/consent falls from 2,037 to 1,885 execute + 11 batches; execution uses
12 batches. Neither action window opens a new physical connection. The first four
captures used four already-live handles; correcting the fixture's independent
selected-owner lifetimes makes that seven in the last capture. All 57 total
fixture/verification handles close. This remaining defect is repeated SQL, not
action-time connection creation.

Evidence: `/private/tmp/brane-public-launch-baseline-bf8wo2we/context-provider`,
`/private/tmp/brane-public-launch-current-qiknkl6n`,
`/private/tmp/brane-public-launch-read-current-kmoeg4m6`, and
`/private/tmp/brane-public-launch-turn-read-sharing-r4dylaje`.
The detached-turn capture verifies all 8,187 source files unchanged; manifest SHA-256
`6dc4aef6ac15d7a2a045d6f88d45f142d2ba3d7e930aff10fbd75634136bd1b3`.
The composed-context capture is
`/private/tmp/brane-public-launch-composed-context-opllb4w2`, with all 8,196 files
unchanged and manifest SHA-256
`1ad8588385a381899d223a735b4abf3281538fa033297b57752ad28ff2cc752a`.

The turn change uses the existing adapter-owned immutable read-phase records on
all five engines. It retains no permission verdict, writes never use this cache,
and later phases reacquire their facts. SQLite and PostgreSQL each passed three
focused tests covering detached same-phase zero-SQL reads, cancellation in the
next phase, changed history and foreign participant rejection. An additional
portable adapter contract now passes all five engines, including exact-type
selector validation before cache access. The 6,333 figure is intermediate, not
an acceptable final budget. The next closed operation acquires complete detached
currentness facts, releases native custody, and validates policy outside it.

The earlier enabled direct OAuth route measured **101 execute** with a current token and
**194 execute + 2 batches** with refresh, versus 402 and 588 + 4. Fixture activity
(22 execute) is excluded; eight refresh-path commits remain, handles close and
source is unchanged. Evidence: `/private/tmp/brane-oauth-routed-gmicsxeu`, source
`0afcd8d7…`. MySQL, Oracle and SQL Server have passed the active ordinary route.
The following stages completed the fixed commands and remaining refresh controls.

The later, **unrouted** combined candidate measures **56 execute / 21 reads**
with a current token and **131 execute + 2 batches / 45 reads** with refresh.
It combines fixed direct commands, projection witnesses, five exact independent
refresh receipts, and the shared ordinary permission acquisition. Evidence:
`/private/tmp/brane-permission-admission-7fr04xw2`, manifest
`8ce84d7e90c7fd219f14258d7b71f0bf326bf4a650cd4868796b49d57252fb4f`;
the explicit routing overlays and driver hashes are in `routing-candidate.json`.
Both measurements exclude fixture activity, report no observer errors, preserve
their frozen source, and close their handles. The refresh path retains eight
commits, 33 mutation executions, two batches, and all 17 canonical event rows.

Those intermediate results did not meet the approved 41/107-submission estimates. The fresh
path's 15-submission difference is four reads, six nested savepoint controls,
and five cold connection-profile commands. The refresh path's 26-submission
difference is five reads, 16 nested savepoint controls, and those same five cold
profile commands. The five configuration commands are two readonly-profile
startup PRAGMAs and three writer-profile startup PRAGMAs; they are counted
separately from the six/16 required writer timeout adjustments. The savepoint
controls were unfinished implementation under the approved whole-command design,
not an accepted increase to the budget. The remaining read difference came
from the separate invocation-entry, initial-authorization, and pre/post-refresh
acquisitions; the final reconciliation follows below.
Native-engine physical controls are measured separately; this SQLite result
does not establish identical physical call counts on other engines.

The next isolated candidate removes the six/16 fragment savepoint commands
only for exact whole-command owners. It measures **50 execute / 21 reads**
with a current token and **115 execute + 2 batches / 45 reads** with refresh;
the remaining differences are four/five reads and five cold profile commands.
Evidence: `/private/tmp/brane-permission-admission-99d_fdjd`, manifest
`67ac60c6dba5e54dc3bc821e0a222e1d1afaefaf98397a6d1e7bf776f5c94558`,
with the same explicit Direct overlay. Partial canonical/graph/projection
failures abort the whole command, including a caught fragment failure; generic
callback/autocommit owners retain their savepoints. Focused positive/partial-failure
checks subsequently passed on all five engines. This was an isolated candidate;
the final enabled-route result follows below.

Final private entry-sharing candidate: **47 execute** for a current token and
**112 execute + 2 batches** for refresh, including 18/42 read executions.
It retains three/eight commits and 12/33 mutation executions. Evidence:
`/private/tmp/brane-direct-entry-final-ytu8gu89`, 8,242 unchanged files, manifest
`148323f18f387e484a34d6c58e8a97e16a4a3f4afbc76641e9e65b87c114fbce`;
`routing-candidate.json` records both application overlays and the explicit
refresh/permission routing. `oauth-budget.md` and each `breakdown.json` give
the phase and normalized statement breakdown. Both scenarios are complete and
valid, with no observer errors and no remaining handles after fixture cleanup.

The final combined fresh/refresh application checks passed on all five engines.
PostgreSQL's two-case immutable capture is
`/private/tmp/brane-pg-final-direct-ww5x5k9k`, manifest
`58636d8bba6cf7be73dcd1fdf027e04e4ee1e27a1e779dfa25923d13fb239c73`,
with both application overlays recorded explicitly. MySQL and Oracle used
`/private/tmp/brane-profile-focused-kq_x3ar8`, manifest
`833f9bbc3cb7a72edbaead3aefefbe69432c37dae2e333b1cca8dbedb493f15a`.
SQL Server's same-source final application result is
`/private/tmp/brane-stage2-sqlserver-capture-ibrnz37w/evidence/direct_final-native-result.json`.
Its exact receipt, permission admission and whole-command partial-failure gates
also passed before activation. Each native capture records its source and any
application overlays explicitly; these prove behavior and custody, not identical
physical call counts across engines.

The six/seven-submission differences from the approved 41/107 estimates are
explicit: five first-use profile commands, one initial typed-entry observation
that resolves whether credential maintenance is needed, and one refresh-only
observation of the exact new metadata/source state before Direct reservation.
The latter follows the separate refresh operation and rebuilds the sealed
expectations that the reservation writer independently checks. No retained
permission verdict substitutes for these observations. The successful path has
no fragment savepoint commands. Runtime/source/history failure before entry may
perform an additional fresh generic classification read to preserve the original
denial result; it cannot retry a failed OAuth read or admit an effect. A losing
concurrent entry cannot inspect or settle the winning invocation.

The common OAuth and ordinary permission routes are now enabled. The final
measurement uses their actual application entrypoints, with no routing overlays
or forcing helpers: `/private/tmp/brane-oauth-final-active-3u3xj1xj`, 8,269 files,
manifest `280a3c6d9b94541977d5389e1c2743ca3695faebfe2d130129865a22d48f81f7`.
Both operations are complete and valid; the entire frozen source is unchanged,
observer errors are empty, and all handles close. `final-meter-summary.json`
records the totals and connection accounting; each scenario's `breakdown.json`
contains the phase and normalized-statement detail.

| Enabled SQLite operation | execute | executemany | Reads | DML execute | BEGIN / COMMIT | Timeout PRAGMAs | First-use profile PRAGMAs | Commits |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Fresh token | 47 | 0 | 18 | 12 | 6 | 6 | 5 | 3 |
| Including refresh | 112 | 2 | 42 | 33 | 16 | 16 | 5 | 8 |

The shared SQLite connection-profile reuse correction is included. Both product
actions open two pooled transports and reuse them thereafter, starting with three
fixture-owned live handles and ending with five retained handles. Refresh's
network assertion separately opens and closes one fixture handle and executes
22 excluded statements, including 17 reads. Whole-fixture lifecycle totals are
54/54 and 55/55 opened/closed respectively, with zero open/close failures and no
live handles after cleanup. These lifecycle totals include setup and verification;
they are not connection counts per product operation. No warm-repeat total is
inferred by subtracting startup commands from the measured first-use result.

| Product phase | Fresh execute / reads | Refresh execute / reads |
| --- | ---: | ---: |
| Capability preparation | 3 / 1 | 3 / 1 |
| Initial typed entry and authorization | 1 / 1 | 1 / 1 |
| Token refresh | 0 / 0 | 67 / 23, plus two batches |
| Adopt current post-refresh facts | 0 / 0 | 1 / 1 |
| Resource reservation and exact receipt | 13 / 2 | 10 / 2 |
| Resource protocol currentness | 10 / 10 | 10 / 10 |
| Resource dispatch record and exact receipt | 10 / 2 | 10 / 2 |
| Response settlement and exact receipt | 10 / 2 | 10 / 2 |

The ten protocol observations remain at actual custody, vault, DNS, transport and
response boundaries; they do not reread a shared snapshot for nested consumers.
The first writer opens its profile in resource reservation for the fresh case and
inside token refresh for the refresh case. There are no fragment savepoint pairs
on either successful fixed route.

Enabled-route verification passed 17 focused tests covering exact one-use entry,
concurrent losers, denial/nonconsumption, expiry, custom callback revocation,
cleanup refusal and independently supplied runtime/storage owners. Meter tests
passed 15 checks, including explicit fixture connection exclusion. Independently
supplied same-history providers retain their existing generic admission route;
eligibility is decided before acquisition, and failed fixed admission never
retries through another owner. The initial supplied-provider regression and its
preactivation comparison are preserved in `/private/tmp/brane-oauth-active-checks.log`
and `/private/tmp/brane-oauth-supplied-runtime-preactivation.log`; the corrected
17-test result is `/private/tmp/brane-oauth-active-checks-v2.log`.
These are focused R&D results for this OAuth slice, not release qualification or
completion of the wider platform inventory.

Scheduler claims are routed after focused checks on all five adapters. The final
ordinary path measures **442 execute + 32 batches**, versus 1,576 + 32, for four
claimed and four capacity-skipped occurrences. Eight individual commits remain.
The earlier 439 candidate lacked three explicit original-history handoff reads.
Evidence: `/private/tmp/brane-scheduler-routed-source-65i3p21e/ordinary`, 8,214 files,
manifest `22dcefa15b77c726f017a9147498da9b025dd82b4802a3a6d6729ee0cb116c36`.
A newly caught lost-commit-acknowledgement path now withholds dispatchable claims;
its durable uncertain outcome remains inspectable and is not replayed.

The routed installed-plugin Memory workflow remains too costly. The original
baseline is **1,318 execute + 3 batches** for Observe and **654 execute** for
Recall. The facet/cold-input and host-authority joins previously measured
1,026/518 and then 999/491. With the subsequently activated canonical model/event
changes, a fresh complete-operation measurement is **774 + 3 / 362 SELECT** for
Observe and **403 / 198 SELECT** for Recall, with 13/5 commits. Evidence:
`/private/tmp/brane-memory-current-huqjefpt`, source `44bd539d…`.

Controlled variants isolate two further corrections. Removing duplicate
coordination-file validation before its existing locked validation reduces
Observe to **750 + 3 / 354 SELECT**; Recall is unchanged. Selecting only the exact
Memory provider's activation facts narrows the data acquired but saves no Python
calls in this fixture. The audit owner then uses an admitted writer and separate
exact receipt read, reducing the complete operations to **728 + 3 / 340 SELECT**
and **381 / 184 SELECT**. Commits remain 13/5, and all 12 opened handles close.
The original history handoff, canonical uniqueness checks, and postcommit
`outcome_unknown` behavior remain. Controlled evidence:
`/private/tmp/brane-memory-audit-phase-2qsnwemb`, source `796222fc…`; its only change
from the combined filter/fence capture is the audit composition file.

SQLite's existing 16 audit tests and the new committed-writer-release failure
test pass. PostgreSQL passes the actual installed Observe/remount/Recall/forget
workflow at source `7c7f8675…`, with source and frozen plugin manifests unchanged:
`/private/tmp/brane-pg-memory-write-si_vny2v`. MySQL's latest installed workflow
also passes at source `6f07cbe8…`; Oracle passes the same product source with
corrected native fixtures at `a562eff7…`. The latest SQL Server workflow is pending.
Separately, the earlier Memory authority and full
workflow gate now passes on all five adapters, including SQL Server's corrected
Windows fixture at `9bbb0877…`; its small participant-window measurements are
not whole-operation costs. No Memory budget closure is claimed.

A further **unrouted** participant-inspection candidate measures **592 + 3 /
252 SELECT** for Observe and **355 / 170 SELECT** for Recall against same-source
728/381 controls. It converts only 16/4 callback-free inspections; the six joined
provider/embedding reads retain their original scopes. Fresh bounded facts prove
the exact publication/metadata frontiers and current grants/settings/activation.
A changed or unproved frontier returns no payload and uses the existing complete
reader, preserving unrelated-plugin acceptance and sticky invalidation. All pure
route, source, schema and authority predicates still run. Evidence:
`/private/tmp/brane-memory-closed-profile-setbvv9q`, 8,251 files, source `a773ae91…`.
Both variants retain 13/5 commits and close all 11 handles, peak six. The first
candidate exposed excess opens from splitting identical native read settings by
confirmation role; SQLite now shares idle compatible transports while preserving
separate confirmation reservations and distinct simultaneously leased transports.
The original 40-open failure is preserved at `dd86c75c…`, not reported as success.
Six application adversaries and 65 pool/lifetime checks pass. The fixed acquisition
passes SQLite/PostgreSQL/MySQL/Oracle three-case contracts. The exact `a773ae91…`
installed application candidate passes PostgreSQL, MySQL and Oracle with frozen
source/plugin inputs; the latter two use a separately pinned isolated interpreter
at `/private/tmp/brane-memory-app-native-th8ja2lf`. SQL Server remains pending.

The same facts query also supports the six **existing guarded read sessions**,
without replacing their native callback witnesses or independent confirmation.
An unrouted joined-read candidate measures **574 + 3 / 234 SELECT** for Observe
and **343 / 158 SELECT** for both Recall repetitions, versus same-source 592/355
controls. Commits stay 13/5; both variants open and close 11 handles, peak six.
Evidence: `/private/tmp/brane-memory-joined-qwomr1ol`, 8,251 files,
`2d424738ce3df43fb4796b121fc57d0fb67302070cb3476084a82e6e75884c40`.
The capture carries only the exact Memory additions to shared session contracts;
it excludes in-flight Agent/managed methods. Source/plugin hashes and driver
reconciliation pass. Nine application tests cover original-session lifetime,
revocation, transaction replacement, changed-frontier fallback and the previous
closed-read adversaries (`BRANESPACE_MEMORY_PLUGIN_SOURCE` points to the frozen
actual plugin). Native joined-read checks remain separate from the closed-reader
gate. The Observe fixture includes first-use coordination-file initialization;
these totals are not a measured warm Observe budget or platform closure.

The configuration owner then replaces its discarded ordinary admission/snapshot
with the existing admitted read pinned to the captured runtime's original history.
Its filtered activation query, post-cleanup runtime identity check and subsequent
source discovery retain their ordering; the in-callback branch is unchanged.
This removes **21 execute / 7 SELECT** per complete operation: **553 + 3 /
227 SELECT** for Observe and **322 / 151 SELECT** for both Recall repetitions,
with unchanged commits and 11/11 closed handles. Exact controlled source:
`/private/tmp/brane-memory-configuration-delw76pa`, `59a9ca3…`; only `queries.py`
differs from the preceding joined capture. PostgreSQL passes this combined actual
Observe/remount/Recall/forget workflow in 6.253 seconds at
`/private/tmp/brane-pg-memory-final-app-r6s6fyuc`. Native three remain pending.
Six focused configuration/callback tests pass; the permanent-test candidate plus
catalog-growth instrumentation passes eight tests in 8.386 seconds at
`/private/tmp/brane-memory-configuration-tests-_u90tn43`, `576e9228…`, with unchanged
product bytes. An earlier 55-test run had one obsolete instrumentation hook
failure and 17 declared skips; the corrected test measures the same selected
activation query and keeps its unrelated-catalog growth assertion.

The audit owner also removes its discarded preliminary history-read session.
The two entry callers now capture only the publication's exact provider/history
expectations; the immediately following admitted writer proves those original
pins before any append. Independent committed receipts remain unchanged. This
removes another **14 execute / 9 SELECT** per operation: **539 + 3 / 218 SELECT**
for Observe and **308 / 142 SELECT** for both Recall repetitions, with the same
13/5 commits and 11/11 closed handles (peak six). Exact controlled evidence:
`/private/tmp/brane-memory-audit-binding-s9mnrk3h`, 8,251 files,
`c5d270069a6e8eebe10d119ef784f00805ea76dfd3ccb69a459deac38c6ac84b`;
only `invocation_events.py` differs from the configuration capture. All twelve
existing attempt-event tests pass in 9.585 seconds, including committed-release
failure, mismatched append rollback, and lost/mismatched independent receipts.
Stale-history/provider-withdrawal regression and the final combined native
application gates remain in progress. This candidate is not yet the ordinary
Memory route and does not close the remaining-cost audit.

The closed participant acquisition, joined existing-session acquisition,
configuration composition and audit expectation capture are now the **ordinary
Memory path** after their five-database primitive and installed-workflow gates.
The last SQL Server custody proof passed after correcting only its native
rollback test injector (`d11a199c…`); the separate actual installed workflow and
other joined case had already passed on `43d20f12…`. Activation removes the two
private alternate route entry points, preserves the full-read miss path, and
adds explicit false-cleanup checks to both audit phases. Thirty focused ordinary
route tests pass in 32.015 seconds. Exact seven-file activation provenance is at
`/private/tmp/brane-memory-activation-prepared/activation.json` and
`activation.patch`. The embedding preparation owner is also implemented on the
ordinary composition path; its combined native verification remains pending.
The subsequent combined measurement below executes these ordinary entry points
directly; its totals are measured, not inferred by summing candidate savings.

A further, initially **inactive**, corpus-read candidate reuses the existing admitted-read
owner for exact host-authorized readonly callbacks. It captures the original
runtime/publication/history, performs the in-session authority check, and checks
fresh release authority after native phase and session cleanup. Generic hooks and
writers retain their precommit checks. The common corpus store reuses only raw
generation/high-water rows inside that immutable phase, re-running decoders;
writer reads and subsequent callbacks remain fresh. No new port or SQL shape is
introduced. Actual Observe remains **539 + 3 / 218 SELECT**; both Recall repeats
fall **308 → 275 execute / 142 → 124 SELECT**. Manager query falls **34 → 25**;
forget remains 55 first / 42 repeat. Commits and 11/11 closed transports are
unchanged. Exact source `/private/tmp/brane-memory-corpus-read-2c0yuuqj`,
`55abfe9e152f35c3664de39ce91222427e989a455d2fce5b8fbe7efa042de52d`.
Thirteen exact-owner tests pass in 13.428 seconds; four generic cleanup/interrupt
regressions pass in 1.185 seconds. The preceding corpus variant also passes all
33 existing controller/store tests in 8.014 seconds. Native corpus checks remain
pending; the test-only derivative is `612900cc…` at
`/private/tmp/brane-memory-corpus-native-1mbu2lh0`.

This work reproduced a preexisting correctness defect: generic corpus callbacks
returned successful results when their session manager raised during physical
release. Both read and committed-write failures are preserved in
`release-before.log` under the earlier `4n1pdru9` capture. Successful callbacks
now require strict session cleanup before result release; a lost completion is
`outcome_unknown`, without retry or a false rollback claim. Cleanup on a failing
body preserves the original exception and records uncertainty separately. A
later review also adds explicit false-cleanup-receipt checks to the Memory audit
writer and its independent acknowledgement; those do not alter SQL counts and
are being verified before the combined application route is activated.

The completed combined capture also uses the embedding preparation owner's
separate admitted reads for capture and seal. Actual provider callbacks remain
outside both leases, with the original checks on each side. It measures
**527 execute + 3 batches / 218 SELECT** for Observe and **263 execute / 124
SELECT** for both Recall repetitions. Manager query is 25 calls; forget remains
55/42. Observe/Recall commits remain 13/5, with 11 physical connections opened
and closed, zero live after cleanup and a peak of six. These are the complete
measured operation windows, including control statements, not table-access or
transaction counts.

Exact source: `/private/tmp/brane-memory-combined-5ks_q2ir`, 8,251 files,
`527d47d0d701350f93a4d2af8e63d0bd8424663254fd675e84ce9e39007b87ad`.
Its runner performs no route substitutions. The source includes the still-private
corpus candidate described above; these totals therefore do not claim that the
entire combined change is already active in the main worktree. All 37 focused
participant, corpus and audit tests pass in 36.675 seconds, and the eight
embedding-owner cases pass in 5.359 seconds. The actual PostgreSQL installed
workflow passes in 6.384 seconds on the same unchanged source at
`/private/tmp/brane-pg-memory-final-combined-wi1v_dwb`. MySQL, Oracle and SQL
Server combined checks remain separately tracked before corpus activation.

The final corpus regressions include a committed revocation after read cleanup,
before response release, and publication withdrawal in that same interval.
The former deliberately uses an interleaving supported by every adapter;
SQLite's default journal mode is unchanged. Explicit cleanup receipts are
checked after physical release in both corpus reads and audit writes/readbacks.
Failed release preserves uncertainty rather than returning a successful result.

The corpus path is now **ordinary routing** after its five-adapter gate closed.
SQL Server passes the three corpus cases plus the actual installed workflow in
237.822 seconds on exact `527d47d0…`, with no route substitutions; evidence is
`/private/tmp/brane-stage2-sqlserver-capture-znria5qu/evidence/memory_corpus-native-result.json`.
The paired runner verifies source identity, zero remaining temporary entries and
removal of all six task-owned database/login fixtures. Earlier MySQL/Oracle
combined groups pass in 63.755/45.043 seconds on the same source.

The five-file activation is recorded at
`/private/tmp/brane-memory-corpus-activation/activation.json`, with the complete
patch and before-file hashes. Ordinary controller tests execute 26 cases in
8.525 seconds; the fourteen owned-session cases initially skip because the plugin
source is absent from that test environment, then all pass in 13.667 seconds when
run with the frozen real Memory plugin explicitly supplied. Scoped Ruff passes.
The later facet and small-owner candidates retain their separate measurements
and native gates; their lower totals are not attributed to this activation.

A separate warm-scope experiment on **the preceding `2d424738…` source** measures
Observe **574 + 3 / 234 SELECT / 13 commits** first, then **531 + 3 / 223 SELECT /
11 commits**, using fresh nonces, receipts and retained items in one mounted scope.
Each exact participant grant is fixture setup. Core commits stay eleven; the cold
operation additionally initializes two coordination files. All six action-time
opens are coordination-fence handles, not Core pooled connections. Core pool
occupancy stays four; entire-scenario cleanup closes all seventeen handles.
Evidence: `/private/tmp/brane-memory-warm-observe-zjbkd11d`. The initial ungranted
second-operation setup failure is preserved separately and is not a warm result.
These warm numbers must not be extrapolated to the later configuration candidate.

### Closed Agent facts and model inventory — R&D continuation

The callback-free Agent acquisition is implemented behind the common provider
port on all five adapters, but is not yet routed into ordinary model currentness.
It carries the original history and exact request, canonical turn/private-owner
facts, Profile, grants with event revisions, and configuration observations.
Job/Run/delegation/full ordered Move prefix are one bounded query; an extra Move
is returned as contradictory evidence rather than filtered away. Grant sets use
bounded statement chunks with the existing canonical native decoders; an
18-selector test reads all selectors in two statements. No fixed overall prefix
or grant-set cap is introduced, and no callback or object-store access runs under
the lease. Missing facts, cleanup failure and authority denial cannot release an
allow decision.

Focused real selected-worker facts tests pass SQLite and PostgreSQL: detached
results, next-acquisition revocation, foreign-principal rejection and unexpected
Move-tail detection. Commands:
`python -m unittest tests.integration.agents.function_tools.storage.test_currentness_facts.SQLiteCurrentnessFactsTests`
and the corresponding `PostgreSQLCurrentnessFactsTests` through the disposable
fixture runner. The initial SQLite run exposed a request-copy incompatibility
with frozen mapping payloads; the corrected implementation uses the existing
detached-value copier. PostgreSQL 3/3 passed in 30.363s; the later grant-set
regression passed SQLite in 4.482s and PostgreSQL in 12.034s. Native MySQL, Oracle
and SQL Server full acquisitions are queued, with fixture setup reported
separately from operation execution.

The real profile-router inventory measures **4,667 execute + 12 batches →
2,484 + 12 → 2,415 + 12**, equal on first and repeated invocation, with the actual
classifier, context preparation and selected target. This stops at the selected
Profile; it is not a full destination Run or public CLI/Web Shell operation.
Fixture, verification and injected revocation writes are excluded. The identical
120-second routing deadline only accommodates profiling overhead; no deadline
check is disabled. Both measured versions close all nine native handles.

The mounted/presealed bound-model invocation measures **176/177 → 107/106
execute**, with **85/89 → 32/34 SELECT**, for first/repeated invocation. Three
canonical INSERTs and three commits remain. The changes remove the immediate
repeated grant read, reuse admitted event commands, join runtime-currentness and
exact grant acquisition without advancing the original publication frontier,
and join sealed history with optional prior-failure evidence. All callback
boundaries, exact event readback and unknown-outcome handling remain. The final
first invocation attributes 31 calls to three grant boundaries, 24 to started
fact, 21 each to terminal and optional trace, and 10 to failure capture.
These generic event phases still have avoidable admission overhead; the approved
fixed single-event prototype is subsequent work, not a claimed result here.

Immutable initial evidence: `/private/tmp/brane-model-routing-inventory-bw3v8ka6`.
Final evidence and complete statement/phase breakdown:
`/private/tmp/brane-model-routing-inventory-lv8ap7f6/inventory-report.md`; source
manifest SHA-256 `eaa16734f0f1f3bb04c81bf0766d6a3bad1699231875fe19e2f5d20db4457259`.
Imported source hashes match the captures; descendant-process auditing found no
unmetered worker database opens. Current mounted/bare fixtures close all 62/70
native handles respectively.

The bare compatibility fixture measures **304 → 288 → 223** calls and includes
runtime loading absent ordinary mounted construction. Its initial baseline is
observer-valid but retains one handle after fixture cleanup (70 opened/69
closed). A separate initial *mounted* baseline attempt failed observer disarm;
its candidate 192/193 counts are excluded from valid comparisons, and both
failure attempts remain preserved. These distinct limitations are not treated
as clean lifecycle evidence.

Focused regressions pass for original-frontier retention, runtime changeback,
current grant regrant semantics, closure during acquisition, callback revocation,
unowned-write rollback, committed readback/cleanup uncertainty and scoped failure
revision handling. PostgreSQL TLS actual execution/durable facts and unowned-write
rollback pass (2 tests, 11.599s, no skips); frozen source manifest
`3efaf532fa19cce34078a31a77f9e4b5ebf1051588da9ee9263957748b43e4c3` under
`/private/tmp/brane-model-fixed-pg-1793488574780695000`. This is focused R&D evidence.


### Closed canonical event path — controlled comparison

The subsequent model/embedding path uses one fixed canonical
event command with original-writer admission and an independently acquired exact
receipt. It preserves each meaningful commit, rejects unowned writes, and keeps
lost receipt or writer-cleanup outcomes uncertain. The same 8,224-file source
with only the two application event routes changed gives:

| Scenario, first / repeat | Generic route execute | Pooled closed candidate execute | SELECT before → after |
| --- | ---: | ---: | ---: |
| Mounted bound inference | 79 / 76 | 76 / 73 | 32 / 34 → 26 / 28 |
| Routing to selected Profile | 1,946 / 1,946 | 1,943 / 1,943 | 1,511 → 1,505 |

Routing keeps 12 batches. Inference keeps three INSERTs and commits; routing
keeps 27 INSERTs and eight commits. Each fact removes two repeated SELECTs and
adds one timeout PRAGMA for its separate receipt owner. The earlier 107/106
and 2,415 results also predate shared phase improvements; they do not isolate
this command's contribution.

An initial private candidate measured 68/62 mounted calls, but its extra SQLite
writer profiles exceeded the bounded owner's useful profile capacity and caused
two warm routing connection reopens. That variant is rejected. The corrected
closed command reuses the ordinary writer profile, without increasing the pool
cap. First and repeated routing open no connections; repeated mounted inference
also opens none. Whole-fixture lifecycle matches the control: mounted 63 opened
and closed, routing 10 opened and closed, zero live. The revocation checkpoint
still denies before another provider invocation; fixture activity is excluded.

Evidence: `/private/tmp/brane-model-routing-inventory-z0bi9jpm/candidate-report.md`.
The pooled candidate manifest is
`734203d1786625dfc888377c24a95b924ee06953e6cdf9238088a5e4ee72b61d`.
All seven comparison runs have verified source/import hashes, valid observers,
zero unmetered descendant database opens, and complete cleanup. Twenty focused
candidate tests pass; eight targeted tests pass after the pooling correction.
Existing test-fixture ResourceWarnings remain in the logs. The exact canonical
command contract now passes on all five engines, including SQL Server's
27.18-second individual case. Other Agent fixture cases in that SQL Server group
failed setup; the whole group is not claimed as passing. The managed-history
wrapper's exact pin, held lifetime and closed-history rejection test also passes.

The pooled model and embedding routes are now active. Twenty ordinary-route
focused tests pass in 14.483s; model uncertainty suppression plus two package
boundary checks pass in 6.360s. Fresh active measurements reproduce mounted
**76/73 execute**, **26/28 SELECT**, and routing **1,943 + 12 batches**,
**1,505 SELECT**. The bare compatibility fixture measures **192 execute** and
**99 SELECT**; it rebuilds runtime custody and opens/closes five connections per
call. All observed handles close: mounted 63, bare 73, routing 10. Repeated
mounted inference and first/repeated routing open no connections. The exact
revocation, durable-event and source/import checks pass in all three runs.

Active evidence:
`/private/tmp/brane-model-routing-inventory-kd8oy7z1/inventory-report.md`;
8,237 immutable files, source manifest
`e39d16295873d931f22c283b6c72cc8f5b07091738566c29012a2ba99c0c65c0`.
These remain fixture-excluded service-interface measurements and focused R&D
evidence, not full public workflow or release qualification claims.

### Actual Shell idle and controlled Agent candidate comparison

The actual connected Web Shell idle interval is **35.00654 seconds**, with
**770 execute / 437 SELECT**, compared with 3,209 / 2,041 over the same baseline
interval. Evidence: `/private/tmp/brane-public-launch-shell-final-idle-k8dnlwz7/shell-connected`,
8,213 files, source manifest
`4ccd1420a365f01d1f34ecbb572405bb98815ed319b352662c33938434ec8f55`.
The remaining idle execution groups are pending inputs 69, queued turns 34,
scheduler 34, relevance 140, corpus 272, operational status 110, notifications 51,
presets 22, settings 18, and relevance indexes 20. Idle opens/closes two corpus
request transports; all 17 lifecycle handles close, with peak six and zero live
at completion. First-load and reload durations differ from baseline, so their
aggregate call totals do not establish equivalent-window improvements. The same
blank-profile fixture limitation remains disclosed.

The first closed Agent candidate was compared against the generic path on the
**same frozen source**, not against an earlier mixed-change result:

| Public launch on identical source | execute | SELECT | COMMIT |
| --- | ---: | ---: | ---: |
| Generic route | 5,428 | 3,763 | 12 |
| Unrouted closed-facts candidate | 5,248 | 4,015 | 12 |

Both use 12 batches and complete one model request and one Move, with no
operation-time connection opens and all 57 fixture/verification handles closed.
Preparation is identical at 1,780 execute + 11 batches / 1,191 SELECT. The candidate
saves only 180 executions while adding 252 SELECTs; it is **not activated as a
performance improvement**. Instrumented single-run elapsed time was 22.833 versus
31.988 seconds; this is diagnostic evidence, not a latency benchmark. The next
work removes repeated raw-fact materialization and redundant pure-helper checks.
Evidence: `/private/tmp/brane-public-launch-closed-current-candidate-me0igz_v`
and its `generic-control` directory; 8,219 unchanged files, manifest
`7520ccf9b1721cae9f703769ff37b137c47d66aea3eb08107ea27d63594ea165`.

### Retained Agent facts — identical-source public comparison

The next **unrouted R&D candidate** retains only detached raw facts in the
existing bounded selected-storage owner. Each reuse performs fresh admission
and a complete protected committed-change probe, releases native custody, and
reruns host authority validation. Projection-only writes invalidate the facts;
an unchanged clock with a contradictory event head discards them and denies.
The generic control and candidate use the same 8,224-file immutable source:

| Public launch on identical source | execute | SELECT | COMMIT |
| --- | ---: | ---: | ---: |
| Generic route | 4,690 | 3,427 | 12 |
| Unrouted retained-facts candidate | 2,865 | 2,227 | 12 |

Both execute 12 batches, one model request and one Move and return a completed
Run. Preparation/initial consent is identical: 1,774 execute + 11 batches /
1,191 SELECT. Fixture creation, verification and cleanup are excluded. The
candidate reduces launch executions by 1,825 (38.9%) and SELECTs by 1,200
(35.0%). It preserves 31 model-currentness boundaries and 62 explicit fact
acquisitions: 53 steady probes cost one execute, the first fixed probe costs
three, and eight full acquisitions cost 28–31 each. These fact acquisitions
total 291 execute / 265 SELECT; the surrounding runtime callbacks add 132 / 39.

The candidate opens one private fixed-read transport during the action and
reuses it; the generic route opens none during that window. All 60 candidate
handles and 59 control handles close, with no worker database opens. Single
instrumented elapsed times are 24.929 seconds (candidate) and 20.597 (control),
so these measurements establish a call reduction, not a latency improvement.

Two additional unmetered repetitions per route, alternating generic/candidate
on that exact source, complete successfully. Execute-only times are
4.0356/3.8153 seconds for the generic route and 3.3773/3.5049 seconds for the
candidate (means 3.9255 and 3.4411 seconds). These small focused checks do not
show the instrumented slowdown, but do not establish a general latency claim.
Their separate fixture/preparation/action timings are in the capture's
`unmetered` directory; no SQL instrumentation is enabled in these repetitions.

The largest remaining groups are compactor currentness (675 execute / 594
SELECT across 27 checks), steering inputs (276 / 227), model Move start
(197 / 154), context journal ownership (147 / 147), current-turn source
validation (126 / 126), terminal commit (120 / 82) and terminal readback
(108 / 78). They remain separate from the retained-facts improvement.

Evidence: `/private/tmp/brane-public-launch-retained-current-candidate-l06o4yg7`
and its `generic-control` directory; both source proofs report no changed files
and manifest `283dc4637bdc0908a24e88ec033ff15bf488e9d6b20bf5d99871de9e6527d52b`.
The candidate stays inactive pending native parity. Focused contextual CLI
adversaries also deny before model/tool disclosure when a runtime callback
removes the exact attachment or substitutes the model worker binding. These
are focused R&D checks, not release qualification.

### Closed context facts — public Agent comparison

The next inactive candidate acquires the existing Conversation or Routing
context owner's private facts with settings, runtime cursors and exact grants
in one closed read. The common authority reader supplies raw facts; each host
owner retains its distinct state, source and permission rules. Custom authority
callbacks keep the generic guarded path. No source body or policy verdict is
retained, and writer/source transactions retain their own validation.

An identical-source comparison selects the retained Agent candidate in **both**
variants and changes only the context-currentness route:

| Public launch on identical source | execute | SELECT | COMMIT |
| --- | ---: | ---: | ---: |
| Retained Agent; generic context | 2,865 | 2,227 | 12 |
| Retained Agent; closed context candidate | 2,308 | 1,739 | 12 |

The reduction is 557 executions (19.4%) and 488 SELECTs (21.9%). All 27 context
checks remain: four full acquisitions cost 23/24/24/24 executions and 23 warm
probes cost one each, totaling 118 execute / 106 SELECT instead of 675 / 594.
The Agent fact group remains 291 / 265. Both variants complete one model
request and one Move, use 12 batches and 12 commits, and have identical
preparation/consent at 1,774 execute + 11 batches / 1,191 SELECT. Each opens one
fixed-read transport during the action, reuses it, and closes all 60 handles.
Instrumented elapsed times are 25.668 seconds (control) and 24.904 (candidate);
these are diagnostic timings, not a latency benchmark.

Two unmetered repetitions with the same isolated source and Agent route give
3.3444/3.6172 seconds for generic context and 3.3397/3.4207 for the candidate
(means 3.4808 and 3.3802). They show no regression in this small fixture. The
registered Basic three-turn context workflow and admitted remote-channel private
generation also pass with the candidate selected; their original callbacks and
separate private source authority remain in force.

Evidence: `/private/tmp/brane-public-launch-closed-context-candidate-v2-68d8jq6u`
and its `generic-control`; 8,238 unchanged files and manifest
`877ee5fe30ea6e90358a57cba76bdc42fe84f4fda088889721573273168926e0`.
Following this capture, pure host checks additionally require exact returned
turn/conversation/Profile IDs; the focused malformed-result test passes and no
request shape or query changes. SQLite tests cover both actual application
paths, independent grant revocation, callback-time revocation, custom-callback
denial, raw-value isolation, foreign principals, projection-only deletion and
failed cleanup. Native parity is still a routing gate; no release qualification
is implied.

### Steering inventory candidate and focused boundary review

The model's empty steering phase still used a writer and repeated full Run
authority. A target-only absence shortcut was rejected: the existing operation
also validates the conversation's other input records and its broader canonical
Run-to-turn join. The candidate instead optionally acquires the original complete
private input inventory in the existing closed Run facts. It retains only the
bounded active records, with full selector identity and fresh committed-change
evidence; terminal histories still pass their original canonical validation.
An actual pending/applied steering update continues through the original atomic
writer and model-context receipt. This candidate is not active yet.

SQLite's two new portable tests pass in 9.067 seconds, covering independent
enqueue, detached retained values, projection-only deletion with an unchanged
event head, malformed unrelated queue input and a contradictory canonical
Run-to-turn record. The fixed-table clock audit covers the 14 existing Core
tables consumed by these readers on all five adapters. Evidence:
`/private/tmp/brane-steering-facts-sqlite.log` and
`/private/tmp/brane-steering-clock-audit.json`. The composed Agent measurement
below now establishes the whole-operation saving; native parity remains a gate.

The focused import/Core/storage and plugin-catalog architecture run executed 55
tests in 37.456 seconds. It reported four failures: three pre-existing catalog
version expectations and the provider.mcp fixture's pre-existing SOURCE hash
mismatch. Every implicated test, manifest and fixture file is byte-identical to
the initial frozen source. Those unrelated files were preserved. The actual SQL
and package-boundary checks pass; no checker was relaxed. Command:
`python -m unittest tests.architecture.repository.test_import_and_core_boundaries
tests.architecture.governance.test_storage_baseline_adr
tests.architecture.plugins.test_source_catalog_boundaries -q`; evidence:
`/private/tmp/brane-platform-focused-architecture-v3.log`.

### Complete Agent launch with optional steering facts

An identical-source comparison keeps the retained Agent and closed Context
candidates selected in both variants. The control retains the original steering
writer; the candidate requests the complete steering inventory only at the
post-transcript authority boundary and skips that writer when no exact-turn
pending/applied steering input needs its work. Generic callback custody returns
no optional facts and keeps the original writer without an extra pre-read.

| Public launch on identical source | execute | SELECT | COMMIT |
| --- | ---: | ---: | ---: |
| Closed Agent/Context; original steering writer | 2,308 | 1,739 | 12 |
| Closed Agent/Context; optional steering facts | 2,074 | 1,548 | 11 |

This removes 234 executions (10.1%) and 191 SELECTs (11.0%). The old empty writer
cost 276 calls; its replacement costs 42, including a full 37-call acquisition,
four runtime-callback calls and one fresh ordinary fact probe. All 31 ordinary
Agent and 27 Context checks remain, with one explicit steering boundary added.
Both variants use 12 batches, have identical INSERT/UPDATE counts, perform one
model call and one Move, and close custody. Preparation/consent remains 1,774
execute + 11 batches / 1,191 SELECT. Both open one reused fixed-read transport
during execution, close all 60 handles, and have no worker-side opens.

Two unmetered executions are 4.0326/3.3877 seconds for the control and
3.3692/3.2948 for the candidate. These small diagnostic runs show no regression;
the instrumented 24.262/25.249-second timings are not a latency benchmark.
Focused actual-public tests prove the empty path avoids the writer and an
independently enqueued input retains the original writer, private text and exact
model-context receipt. The closed Agent/Context public test also passes (three
tests, 19.083 seconds); generic steering/public regression passes two tests in
10.447 seconds. Three application-boundary checks and targeted Ruff pass.

Evidence: `/private/tmp/brane-public-launch-steering-closed-candidate-z4j6atrp`
and `generic-control`; 8,238 unchanged files, manifest
`6fa9ad6d6d0b30cbec6586d82e5fccb01aa66f9101435608e747a665492debf2`.
Only a return-type annotation/import was added after capture. Both optimization
routes remain candidates pending their native gates. No release qualification
or closure of the remaining 2,074 calls is claimed.

### Empty settled-tool retention candidate

The public launch has no settled tool exchange on its first model round.
Nevertheless, `RetainedToolContext.units` opened a writer, reread the private
turn four times and checked disclosure provenance while publishing no source.
The candidate returns no units for an inert, exactly empty tuple/JSON array only
when the original compactor callback and exact Conversation owner/provider are
bound together. Pure worker-thread, known Run, runtime and capability checks
remain. Composition still checks model/owner/grant authority before and after
retention. Custom callbacks, iterable subclasses and all nonempty exchanges
retain the original guarded transaction.

On identical source, with the same Agent/Context/steering candidates selected,
the original retention path uses 2,074 execute / 1,548 SELECT / 11 COMMIT; the
empty candidate uses **1,912 / 1,400 / 10**. The 162 removed executions comprise
148 SELECTs, three BEGINs, eight PRAGMAs, two ROLLBACKs and one empty COMMIT.
All 27 Context and 31 ordinary Agent currentness checks remain. Both sides use
12 batches with identical INSERT/UPDATE counts, perform one model call/Move,
retain identical preparation at 1,774 execute + 11 batches, and close all 60
handles with no worker-side opens. Instrumented times of 24.892/24.289 seconds
are diagnostic, not a latency benchmark.

Focused public tests preserve substituted-callback denial and a custom empty
iterable's transaction. Actual nonempty tool compaction and callback-induced
retention rollback pass unchanged. Targeted Ruff and three application-boundary
checks pass. Evidence: `/private/tmp/brane-public-launch-empty-retention-candidate-pqnyhr_n`
and `generic-control`, 8,239 unchanged files, manifest
`e083a5f56ab72f92f4af7eddea7f3a441ea4d8d4e47daa723bb14acc1369f3e6`.
The route remains inactive pending coordinated activation; the remaining calls
are still under investigation.

### Reuse canonical ownership type evidence

Every native ownership reader already joins and validates the owned Brane and
its creation Event. Context was fetching both again to check the resource type.
The existing `get_owned` port now accepts an optional exact `brane_type`, checked
against that validated Brane. Typed and untyped reads share the same detached
raw `(ownership, Brane)` within one immutable phase; the requested type is
checked on every call. Writers still read fresh data. No SQL statement or
provenance check is removed from the ownership reader itself.

With all other candidates identical, the complete public launch changes from
1,912 execute / 1,400 SELECT to **1,886 / 1,374**: two avoided reads for each of
13 Context ownership checks. Commits remain 10, batches 12, and all mutations,
model/Move counts, preparation and connection lifetimes are unchanged. This is
a modest 26-call reduction, not a latency claim (instrumented runs 24.258/24.338
seconds). The helper-specific measurement confirms exactly two fewer executions.

SQLite and PostgreSQL focused tests prove zero-call typed-after-untyped reuse,
type mismatch denial, malformed selector rejection, canonical creation checks
despite matching tampered projection data, and fresh behavior after rollback.
Four application tests preserve publish/reopen lineage, foreign-private-scope
denial, deletion cleanup and actual public launch. Targeted Ruff and three
application-boundary checks pass. Other native engines remain activation gates.
The Context helper candidate is still inactive.

Evidence: `/private/tmp/brane-public-launch-ownership-type-candidate-nh9q8o3u`
and `generic-control`, 8,240 unchanged files, manifest
`95681452629c6b090ea358bfc2f4590f51cb8ec26fbedd16822225fa484cea96`.

### Channel and managed-service inventory — bounded owner corrections

Fixture-excluded SQLite Python execute / SELECT counts use actual registered channel
host paths and managed ASGI, namespace, membership, private ownership and JWT
verification. The channel provider is synthetic; receive is a control receipt,
not full Agent/presenter/iMessage interoperability. Managed queue publication is
a fixed fixture contract without Engine dispatch. No external messages are sent.

| Action | Original | Active correction |
| --- | ---: | ---: |
| Channel idle readiness | 25 / 11 | 11 / 6 |
| Receive control receipt | 163 / 66 | 93 / 41 |
| Duplicate receive | 152 / 68 | 80 / 41 |
| Send and settlement | 152 / 59 | 79 / 31 |
| Duplicate send | 60 / 25 | 29 / 12 |
| Uncertain send | 196 / 80 | 123 / 52 |
| Managed metadata repeat | 55 / 39 | 14 / 6 |
| Metadata receipt repeat | 60 / 43 | 57 / 43 |
| One pending input list | 197 / 181 | 69 / 56 |
| Pending input detail | 157 / 141 | 98 / 85 |
| Duplicate pending enqueue | 166 / 150 | 107 / 94 |
| Fresh pending enqueue | 167 / 133 | 136 / 102 |

Batches remain separate: receive 6, send 4, uncertain-send 8 and fresh enqueue 6;
other rows use none. Channel actions open no handles. Managed admission formerly
replaced an already guarded selected SQLite authorizer, forcing physical discard.
An exact private runtime facade now attests the stronger existing guard; expired,
foreign-thread and escaped leases deny. Raw connections keep their original
runtime authorizer. Successful repeated managed requests now open/close zero
handles instead of one each; denial still discards. Metadata fixture lifecycle
initially changed to 13/13 from 19/19, and queue to 13/13 from 20/20; no live
handles remained. Final fixture lifetimes are recorded with their scopes below.

The active queue path reuses validated list facts and actual reconciliation
update results, preserving completed filtering and new held revisions. Its list
progression is 197→194→160→125 execute and 181→181→147→112 SELECT. The active
channel path reuses the exact provider across builtin-text validation; string
subclasses retain their original fresh check because methods can run code.
Invocation checks, revocation, intent acknowledgement and no-replay stay intact.

The final active queue contract returns `PendingInputInspection` containing the
existing input and validated origin together, with original scope, history
filtering and complete validation. The active channel path shares the fixed
permission acquisition, bracketed by pure mounted identity/lifetime checks and
exact provider/publication pairing. Original publication cursor and exact grants
are fresh each time, with no frontier adoption or cached verdict. Helper-only
channel idle/send/duplicate/receive costs 15/97/35/113 executions; the bracket
uses 11/79/29/93. The ordinary route now passes the same meter without a routing
patch after the shared permission gate passed on all five engines. Final channel
fixture handles are 8/8 closed, peak three, with zero opens during each action.
Post-read owner closure, substituted provider, revocation, custom string
validation and uncertain-send no-replay checks pass. Queue inspection and entry
have now passed their separate five-adapter gates; the final application proof
is recorded below.

The composed queue owner also replaces repeated initial admission
reads. Its entry uses **21 execute / 8 SELECT**, down from 52 / 39; the 13
transaction/profile controls remain. It retains the ordinary provider session,
generic writer and savepoints across application callbacks. Fixed acquisition
checks the native namespace before writer acquisition and again afterward,
samples trusted time after waiting, and validates current membership and the
complete private conversation graph before releasing the scoped participants.
Node, preset, file-custody, idempotency and promotion logic remain in their
existing application owners. Custom clocks and subclasses keep the generic path.

The prior candidate combining that entry with typed pending-input inspection
measured 69/98/107/136 execute calls. These were actual ASGI list/detail/duplicate/fresh
enqueue calls on `/private/tmp/brane-managed-entry-cleanup-4_yl8uwa`
(`5bafe5f6…`, 7,090 unchanged files), compared with a same-source generic-route
control (`d03f3450…`). Successful actions open no transports; all 13 fixture
transports close, peak three, with zero live before garbage collection. Both
driver counters reconcile. The command/reconciliation bodies retain additional
canonical reads; these totals are not a claim that every residual read is minimal.

Review caught a namespace-release exception after an acknowledged commit being
classified as ordinary failure. The corrected owner marks the commit before
namespace release and retains the original transaction exception during failed
abort cleanup. A real queued mutation plus release failure now returns uncertainty
and independently reads back exactly one canonical update. The composed six-case
SQLite proof passes (9.469 seconds); the final cleanup and actual HTTP pair passes
(2.437 seconds). Initial PostgreSQL entry two-case proof passes (2.303 seconds).
The later native proofs are recorded separately. Test-only derivative `31ea0064…` at
`/private/tmp/brane-managed-entry-platform-0r65w61s` creates an absent child home
for the strict Windows fixture, retaining identical product bytes. The prior SQL
Server metadata startup failure is preserved and retried separately from the
already-passed material cases.
The final PostgreSQL cleanup case passes, but its first actual enqueue initially
returned 503 before writer acquisition: that HTTP fixture constructed a bare
provider without its original history or identity. The failure is preserved in
`brane-pg-managed-entry-final-535gsa1k`. Test-only derivative `226bc1a4…`
captures the initial history during fixture setup and pins the runtime provider;
product bytes remain identical to `5bafe5f6…`. Its actual PostgreSQL HTTP retry
passes (3.870 seconds), with all 7,090 frozen files unchanged. The final native
Oracle three-case proof also passes (54.691 seconds): queued writer/uncertain
cleanup, acquisition witness/post-wait authority, and the actual four-action
HTTP workflow. It uses unchanged `27108322…` in
`/private/tmp/brane-managed-entry-native-2iy66t34`, with pinned source, worker and
plugin inputs. Its exact container and seed are independently confirmed absent.
MySQL's same three cases pass in 32.343 seconds with unchanged source and exact
fixture cleanup. SQL Server's first attempt stops before provisioning because
the shared HTTP fixture imported SQLite's POSIX-only namespace. The test-only
`509bbb5c…` derivative moves SQLite setup into its own fixture method and
initializes the operator through the selected native store's existing canonical
initializer. Actual SQLite queue/metadata checks and operator readback pass;
the fresh SQL Server packet first requires a no-connect import check and then
the three original cases, with an audit counter requiring zero SQLite opens.
SQL Server's three cases now pass (43.01, 28.70 and 50.60 seconds), with zero
SQLite opens, unchanged source and no temporary files. All three exact database,
login and credential cleanup receipts pass; the remote stage and archive are
also removed. Evidence is in `brane-stage2-sqlserver-capture-uowtif4_`.

The exact four application methods and their imports are now active, with
pre/post hashes and unrelated-method AST preservation recorded in
`/private/tmp/brane-managed-queue-activation-ql28hn5q`. Ordinary queue, privacy
and metadata tests pass (three tests, 8.668 seconds); scoped Ruff passes.
The final combined ordinary HTTP measurement at
`/private/tmp/brane-managed-queue-active-ap1z698w` (`e1db8bf3…`, 7,090 files)
directly measures the table's **69/98/107/136** counts with no runtime routing
patch. Foreign and revoked requests use 20/7 and 16/4 execute/SELECT calls.
Successful actions commit once and open no transports. All 10 fixture handles
close, peak three, with zero live before garbage collection. The change from
13 fixture handles to 10 follows the selected-operator fixture correction and
is not claimed as a product connection reduction. Both counters reconcile;
source, plugins and actual imports verify unchanged, and 18 frozen child
processes open no SQLite handles. This is a scoped managed-source checkpoint,
not a capture of every concurrently edited platform component.

The
separate SQL Server pending-inspection primitive passes in 38.681 seconds on
`d99427e4…`; that pass does not substitute for the new entry owner.

The metadata owner acquires namespace admission before and after writer waiting,
then reads exact membership, initial-history exclusions, metadata candidates and
their canonical ownership/title/archive proof: six SELECTs plus eight native
controls, including one commit. Actual first/repeat HTTP requests both use 14
execute calls and open no connections; the fixture closes all 12 opened handles.
Evidence `1cc9h52a` (manifest `5bfe3041…`) records all six query owners and verified
source/imports. Custom clocks remain generic. SQLite three focused cases and
PostgreSQL two native cases pass; the corrected PG source is `445b19e4…`.
MySQL and Oracle two-case proofs also pass on corrected `af1bba04…`; native
collation and Oracle latest-event join failures remain preserved. The additional
Oracle warm-selector proof passes: small JSON selectors
reuse the same native transport without temporary LOBs. Explicit false-cleanup
receipt checks also pass on SQLite, PostgreSQL, MySQL and Oracle (`235052f5…`).
SQL Server's corrected fixture-only retry passes both cases (56.090 and 28.018
seconds), closing the five-engine primitive gate. The private app
candidate passes all nine managed ASGI tests (16.469 seconds, 21 fixed
acquisitions). A separate drain fault enters the fixed path exactly once and
denies before membership disclosure (1.329 seconds); custom clocks remain generic.
Final candidate `/private/tmp/brane-managed-metadata-final-7v2cbg5q` (`781d0ba6…`,
7,089 unchanged files) retains 14/6 per first/repeated read, zero action opens and
12/12 fixture handles closed after explicit cleanup/input validation. Both
counters reconcile; 16 pinned child processes open no database handles. The prior
`ay1q7jjn` run is preserved as an instrumentation-induced generic-path control:
wrapping app `_execute` changed eligibility. Final phase labels wrap the native
fixed entry without changing the app hook; no product change separates these runs.

Metadata profile/list/get are now active behind the exact ordinary class, clock
and original execution-hook guards. The existing error handlers are extracted
without AST changes and reused by both paths. Actual HTTP privacy, revocation,
expiry, target, namespace-drain and error-category checks pass (nine tests,
16.422 seconds). Scoped active checkpoint
`/private/tmp/brane-managed-metadata-active-wkj3qpnh` (`27108322…`, 7,090 files)
contains the completed managed source plus this exact app delta, with no routing
patch. It repeats 14/6 first/repeat, 13/5 foreign and 11/3 revoked calls; all
12 handles close, peak three, and zero remain live before garbage collection.
Both counters, source/plugin/import hashes and 16 child origins verify; those
children open no SQLite handles. Queue-entry activation remains a separate gate.

Evidence under `/private/tmp/brane-channel-managed-inventory-`: `brhuc_va` holds
original/initial current; `gm62b8fo` pool-only; `oa0z6cu9` first queue reuse;
`grckpvfn` final active queue/report (manifest `cbc54ff7…`); `vsaqlxpa` final
active channel (`61bd7ada…`); `ny3nqfz_` explicit queue overlay (`8e983162…`);
`g5z8z9xc` identical-source channel comparison (`95681452…`). Final active channel
evidence is `/private/tmp/brane-channel-final-active-fe0nrt84` (`27510d13…`, 8,269
files), derived from completed OAuth source plus two declared final channel files;
there is no routing patch. Both counters reconcile and source/import hashes are
unchanged. Earlier captures observed zero child DB opens by PPID ancestry; the
final channel run observed no child processes and makes no worker coverage claim.
Invalid leaked-fixture and denied-bind attempts are preserved; corrected fixtures
explicitly own selected storage.

Checks: SQLite namespace/owner 32 pass 8.407s; HTTP privacy/revision/revoke/unknown
4 pass 10.642s; completed+surviving/updated-held 2 pass 4.950s. Channel related 4
pass 2.002s; string-validation and post-intent revocation 2 pass 1.190s. Inspection
scope 2 pass 0.984s; private HTTP candidate 4 pass 10.197s; port architecture 2
pass 0.379s. Channel candidate 5 pass 1.558s; post-read mounted-owner closure
passes 0.767s. SQLite, PostgreSQL and MySQL inspection proofs pass; remaining
native gates are pending. Scoped Ruff/diff checks pass. This is R&D evidence,
not release qualification.

### Fixed indexing Job and receipt writers — active guarded route

The exact one-message installed LocalVector worker, composed with the existing
post-receipt planning candidate, changes from **935 to 899 execute calls** and
uses 498 SELECTs, 12 batches and 20 commits. All five worker states remain
applied/finalized/promotion_reserved/promoted/idle. All 11 opened handles close;
peak live handles is four. This is the full operation count, including controls.

Four Job acquisitions change from 64 to 40 calls: the first uses 13, and each
later acquisition uses nine. The initial command retains the canonical queued
Job transition and its existing reads. Each of the two receipt writers changes
from 15 to nine calls. One joined acquisition validates current storage/private
identity, canonical Job, exact coordination and maintenance scope inside the
original writer; existing reducers retain their CAS and final row validation.
Four acquisition commits and two independent receipt commits remain. Provider
callbacks and post-receipt currentness remain outside these fixed commands.

Measurement source `/private/tmp/brane-indexing-fixed-command-etxuukxr` is
`032a638f…`, 8,257 unchanged files, with declared fixed-routing test context and
exact frozen plugin input. The 36-call reduction is isolated from the separate
16-call post-receipt planning improvement. It is not an active-route result.

SQLite/PostgreSQL/MySQL/Oracle native fixed-command cases pass on the recorded
source shapes. Independent review then found an explicit false cleanup receipt
could escape after a normally exiting provider. The corrected owner checks
physical cleanup after context exit and reports unknown committed outcome without
retry; metadata withholds its result. Original native acquisition contention
classification is also preserved. Corrected source `235052f5…` passes focused
SQLite, PostgreSQL, MySQL and Oracle checks. The same corrected SQL Server
fixed-command case passes (39.479 seconds) on `235052f5…`; this completes the
five-engine primitive gate, separately from application activation.

Existing application custody coverage exposed four exception-category mismatches
under private fixed routing. A typed neutral permission failure now maps to the
existing application permission category, while acquisition validation/CAS
failures retain the existing maintenance category. All 14 custody tests then
pass in 5.533 seconds, including concurrency, revocation, recovery and rollback.
This later pure exception-mapping delta has no SQL changes. Original host writer
method identities preserve class-level custom writers as well as instance
overrides. Four installed-worker success/lost-acknowledgement/revocation checks
pass in 8.733 seconds under the candidate. The class-write lost-acknowledgement
case exercises generic compatibility. A separate actual-worker fixed-path test
forces a false native cleanup receipt after one committed fixed receipt command,
then finishes with one embedding call total (2.945 seconds). The final coherent
candidate `/private/tmp/brane-indexing-fixed-final-nl1efkld` (`6dce8635…`, 8,257
unchanged files) repeats the same 899/498 count and 11/11 handle lifecycle after
these corrections; its 15 focused app/custody checks pass in 8.055 seconds.
These captures precede ordinary application activation.

The subsequent immutable static application candidate
`/private/tmp/brane-indexing-static-route-8osq8kpf` (`e6825259…`) removes runtime
routing patches and produces the same 899/498 count, 12 batches, 20 commits and
11/11 closed handles. Its 15 focused tests pass in 8.002 seconds, including the
actual fixed receipt cleanup-loss path. The fixed receipt factory now shares
the existing custody module; the service remains below its source-size limit.
Fixture `ResourceWarning` messages in these focused tests remain recorded;
the separate measured workflow leaves zero live handles. This is still a
private static candidate, not ordinary worktree activation.

The guarded Job and receipt dispatches are now active in the worktree. The
approved post-receipt helper is active too; its two functions are AST-identical
to the reviewed SQLite/PostgreSQL proof and reuse the already-proved five-engine
planning/material components. This adds no SQL or new native owner contract;
it is not a claim of a fresh four-case post-receipt run on every database.
Ordinary custody and worker checks pass (18 tests, 14.293 seconds), including
fixed-path false cleanup, generic custom-writer compatibility and revocation.
The four post-receipt checks pass on the active path (9.684 seconds), retaining
fresh receipt/source evidence, callback boundaries and committed-receipt denial.

Pre/post hashes and the exact four-file activation delta are retained in
`/private/tmp/brane-indexing-activation-9jv5t3p9`. A coherent checkpoint built
from completed `e6825259…` plus those exact active files, without runtime routing
patches, verifies **899 execute / 498 SELECT + 12 batches**, the same 20 commits,
11/11 closed handles, peak four and zero live. Its 8,257 files remain unchanged:
`/private/tmp/brane-indexing-active-checkpoint-r6r0nx9k` (`b052f51d…`). The isolated
writer-only activation checkpoint records 915 calls before the approved
16-call post-receipt reduction. This is the bounded indexing activation proof;
a final combined whole-tree measurement remains separate.

### Query audit commands — active bounded route

The same-source actual HTTP comparison retains the three distinct create,
authority-bind and nonce-consume commits and all canonical events. These owners
change from **50/51/51 to 15/14/14 execute calls** (152 to 43 total). Each performs
one complete writer acquisition and one independent exact committed-event
receipt read. Their DML is unchanged; nested command savepoints disappear.
The complete query changes from 978 to 869 cold, 944 to 835 warm and 1,419 to
1,310 for the first neighborhood request. Settlement is unchanged in this slice.
Both runs close all 12 handles, peak five, and verify unchanged source/plugins.

Control `/private/tmp/brane-query-commands-control-mqi40aoj` is `d0e561a1…`;
static candidate `/private/tmp/brane-query-commands-candidate-b8yb_l9t` is
`aba9b968…`. Custom clocks and service subclasses retain the generic route.
These initial counts describe the isolated candidate. Native returning/readback
controls remain engine-specific; no SQLite budget is claimed for another engine.

Independent review found that valid repeated authority bindings can exceed the
generic 4,096-row fact bound. Corrected source
`/private/tmp/brane-query-commands-final-796ka3j8` (`419bfcc8…`) uses an explicit
overflow exception to retain the original streaming journal validator inside
the same writer or receipt snapshot. It adds acquisitions only on overflow;
it neither enlarges the cap nor catches corruption/authority errors.
Frozen SQLite lifecycle and forced-overflow tests pass in 1.907 seconds with
inert-input, corruption, original-witness, rollback, duplicate nonce, missing
acknowledgement and false cleanup checks. Initial PostgreSQL shape proof passes;
the later native gates and composed measurement are recorded separately below.

The actual PostgreSQL restore scenario then exposed a SQLite-only ownership
method call in the restored-history branch. This is preserved as a failure of
`419bfcc8…`; its normal-history and overflow passes do not establish restored
eligibility. The three-file derivative
`/private/tmp/brane-query-restored-final-hk2yhh42` (`a4680e04…`) calls each
adapter's existing canonical exclusion validator with the original connection
and transaction owner. Its portable transition test requires validation even
for an empty restored inventory and refuses an exclusion-validation failure.
Frozen SQLite lifecycle, overflow and restored-transition tests pass (2.261
seconds). PostgreSQL's restored-transition check passes (1.166 seconds), and its
actual backup replacement/history workflow passes (6.054 seconds) on the exact
corrected source. This physical restore proof is separate from the ordinary
current-history checks.

The composed D5 native run subsequently exposed two distinct problems. MySQL
rejected an oversized timestamp used only to corrupt a test projection; a
24-character ISO timestamp preserves the intended canonical mismatch. Oracle
reported `DPY-4008` because receipt and overflow queries retained parameters
belonging to omitted statement parts. Final derivative
`/private/tmp/brane-query-exact-binds-ytr3cduu` (`d68dc8c1…`, 8,263 files) assigns
those parameters to their owning parts. All 20 compiled shapes across five
adapters retain identical SQL and used values, with no missing or unused binds.
Frozen SQLite three-case proof passes (2.295 seconds), PostgreSQL's exact-bind
contract passes (1.350 seconds), and Oracle's three command cases plus actual
query pass (77.788 seconds including fixtures). Oracle's earlier settlement
three-case and composed-adversary passes remain separate evidence. Original
failures and the content-free driver diagnostic are retained. MySQL's corrected
long-prefix retry passes on the final source; its seven unaffected D5 cases
remain separate evidence. SQL Server's final three command cases pass in
118.574 seconds and its two ordinary query cases pass in 117.091 seconds, with
unchanged source and no temporary files left by those groups. The earlier D5
settlement three-case pass is not repeated or relabeled.

The guarded application routes are now active after those five-adapter gates.
The activation merges only 11 application files' selected methods and three
focused test files; it preserves current-only writer methods and the root-owned
source-read helper. The pre/post hashes, exact patch and method AST checks are
in `/private/tmp/brane-query-precise-activation-_9xzdr9j`. Ordinary-route focused
verification passes **22 tests in 23.743 seconds**, including an actual indexed
private-target query, revocation, source lifetime, command receipts and
same-store settlement failures. Scoped Ruff passes. The separate completed
ordinary-route composition at `/private/tmp/brane-query-composed-active-og0bojxd`
(`447340f7…`) includes the root-owned grant, connection-authority and pool changes:
warm N1/N50 queries use **513/516 execute calls**, cold queries **547/550**,
neighborhood requests **840/861**, and continuation **345**. Warm queries and
initial neighborhoods retain four commits, cold queries five, and continuation
zero; all 12 fixture handles close. Source and plugins verify unchanged,
with no runtime routing patches and no record-caller candidates included.

### Computer operation metadata — measured bounded owner

Actual `AppComputerExecutionEndpoint` HTTP inspection, excluding canonical fixture
setup, uses the same count on first and repeated reads: absent **9 execute / 4
SELECT**, unresolved **17 / 12**, terminal **19 / 14**. Each action commits zero
transactions and opens/closes zero connections. The complete disposable fixture
opens and closes seven connections, with zero left live and a peak of two.

Three SELECTs establish admission; populated inspections read challenge and
authority twice while validating projection and canonical intent/terminal
evidence. Two read snapshots account for two BEGIN and two ROLLBACK executions;
one profile PRAGMA completes the control cost. This is a bounded metadata owner,
not evidence of an execution-path fanout. It remains unchanged: a new framework
or broad computer rewrite is not justified by these measurements. T1/T2,
physical reservations, quarantine and uncertain-effect handling are untouched.

The fixture prepares a synthetic canonical approval/intent and launch-failed
terminal outside action windows. No process, model or computer command runs.
The existing HTTP verifier is used; browser-binding startup and resource catalog
listing are not measured. “Cold” means the first inspection of that state, using
the real provider retained from setup, without an artificial transport reset.

Evidence: `/private/tmp/brane-computer-metadata-baseline-7lmmxllq/metadata/`
contains raw Python calls, statement breakdown and reconciled summary. All 8,241
source files verify unchanged, manifest
`6b810677f111be0240b627c5a9e4311a7d08cdebf29daff3c7756c0e487b8274`.
Harness `/private/tmp/brane-computer-metadata-cost.py` has SHA-256
`5c3df8adabe219fa26159e6db93b349a59f0c54f6fd7afb7ded9950e6e4d4771`.
This is focused SQLite R&D evidence, not native parity or release qualification.

### Local primitive settings — measured bounded owner

Actual settings HTTP using the retained selected configuration owner measures
**41 execute / 16 SELECT** for first save and **38 / 16** for a current-CAS
update, each with one commit. First save opens one writer transport; subsequent
actions open none. Missing inspection is **9 / 4**, immediate post-save inspection
**10 / 5**, repeat **9 / 4**, and stale-CAS rejection **10 / 5** with no commit.
Final inspection remains **9 / 4** and confirms the rejected document was not
stored. Complete fixture cleanup closes all 16 opened transports (peak two).

The save has three deliberate stages: initial CAS check (9 calls), activation
and inert schema acquisition (9), then the fresh writer (23 first / 20 warm).
Current CAS is checked before source discovery or provider metadata; schema and
CAS are checked again by the writer. Keep this bounded owner unchanged rather
than extend transaction custody across those boundaries merely to merge reads.
The fixture uses a primitive local schema; model-selector metadata/network and
authority-transition settings remain separate measurement scopes.

Evidence: `/private/tmp/brane-settings-baseline-nh5kfsqu/first-attempt/`, an
unchanged 8,241-file copy of manifest
`6b810677f111be0240b627c5a9e4311a7d08cdebf29daff3c7756c0e487b8274`.
Harness `/private/tmp/brane-settings-cost.py` SHA-256
`b1a6b5371f8101239381b66ad6c98c817a4cb7f8192a511135ca0a7a6a9399af`.
Install/activation/runtime setup and the existing HTTP verifier are explicit
fixture boundaries. This is SQLite R&D evidence, not native parity or release
qualification; no settings product changes were made.


### Additive public preparation and Move-start boundary

The latest controlled public launch measurement uses two disjoint action windows:
preparation/initial consent is 1,774 `execute()` calls + 11 `executemany()` calls;
turn execution is 1,886 + 12. They are additive: **3,660 execute + 23 batches**
for the complete measured workflow, excluding fixture setup, verification and
cleanup. The turn-only figure must not be presented as the whole launch cost.

Within the turn, the original model Move start costs 197 execute / 154 SELECT,
plus 12 calls for its separate committed receipt. Of the 197, 108 occur inside
the bound currentness callback and 41 inside the delegation currentness callback.
The original create/transition/selection/intent tail accounts for 11 calls.

A diagnostic on that same immutable source repeats the entire unchanged
preflight in the existing admitted readonly owner, then runs the original
writer unchanged. That preflight costs **63 execute / 48 SELECT**; the workflow
therefore rises by exactly 63 to 1,949 during this diagnostic. This is not an
optimized result. All original writes, 10 commits and 12 batches remain; the
Run succeeds with one model call/Move. Evidence:
`/private/tmp/brane-move-start-preflight-probe-w027aw3_`, using 8,240 unchanged
files from `brane-public-launch-ownership-type-candidate-nh9q8o3u`, manifest
`95681452629c6b090ea358bfc2f4590f51cb8ec26fbedd16822225fa484cea96`.

The next inactive candidate preserves that preflight, compares complete fixed
Core change evidence after acquiring ordinary writer serialization, pins the
exact parents/delegation/full prefix and captured/current policies, performs
only the original canonical writes, and retains independent committed readback.
The provisional target is at most 100 calls for the old 209-call start/receipt;
this remains a target until the complete command is measured. Mismatch denies;
commit uncertainty never retries. Focused public tests cover successful receipt,
a policy change between phases, lost commit acknowledgement, and an owned
fragment failure caught internally that must still force the whole rollback.

### Conditional Move start — complete writer measured

The final inactive candidate uses an admitted writer with the original generic
host-guard window after writer acquisition, followed by one fixed session apply.
Local worker/scope/route liveness is rechecked after queuing; remote presenter
variants retain the original path. The complete Core digest proves only durable
facts and is not used as evidence of presenter expiry or process liveness.

On one immutable source, the actual public launch control is **1,886 execute /
1,374 SELECT**, and the candidate is **1,784 / 1,287**. Both perform 12 batches,
10 commits, one model call and one Move, finish successfully and close custody.
Preparation is identically **1,774 execute / 1,191 SELECT + 11 batches** in each.
The additive measured workflow is therefore **3,660 → 3,558 execute**, with 23
batches unchanged. Fixture setup, verification and cleanup remain excluded.

The old 209-call Move start/receipt becomes **107 calls**: 65 readonly preflight,
30 for the entire admitted writer through native cleanup, and 12 independent
committed readback. The fixed apply itself is 21 of those 30 writer calls;
reporting only it would omit nine controls/confirmation calls. The provisional
100-call target is missed by seven; the reduction is measured without removing
an authority check or hiding transaction controls. Instrumented turn elapsed
times are 24.31 s control and 24.74 s candidate; no latency improvement is claimed.

Evidence: `/private/tmp/brane-public-launch-move-start-session-candidate-bcgoz9ly`
and its `generic-control`, 8,261 unchanged source files, manifest
`d01d5d6614e0a61b50f97405b3f9dede4005673fcc119dfecbd06605a71b069a`.
Each run opens/closes 58 fixture-wide connections, leaves zero live, and records
zero worker SQLite opens. Focused SQLite tests cover public success, changed
policy, lost reply, caught owned-fragment failure, unowned mutation during fact
acquisition, outer-caught apply failure, false cleanup receipt, worker death
after writer admission, and caller scalar hooks rejected before writer entry.
All nine pass; focused import/accepted-custody architecture checks pass 45 tests.
Native adapter gates are queued. Production routing remains unchanged.

### Agent retained-fact misses — exact returned-head reuse

A trace-only run of the preceding immutable source retains exactly 1,784 turn
executions. Its 64 Agent acquisitions (31 ordinary paired boundaries and one
paired steering boundary) contain 55 hits and nine full reads. Four misses are
caused only by advancing the request's Profile cursor to the immediately prior
returned head; all raw materialized facts are identical. Three other reloads
follow context journal begin, progress and publication writes: only change/event
heads differ. Context has 27 acquisitions, 23 hits and four full reads, with the
same three journal writes causing its reloads. Evidence, including content-free
changed-field names and intervening statements, is in
`/private/tmp/brane-public-currentness-misses-_2ynegep`. Per-table clocks alone
would not solve the journal begin/publication cases: they mutate shared branes,
relations and ownership tables, even though these selected authority rows stay
unchanged. Those invalidations remain conservative.

The bounded correction publishes one additional exact selector in the existing
retained owner: only `profile_cursor` changes to that acquisition's own returned
head, with an empty head-to-itself change interval. Runtime cursors stay intact;
both entries share the original complete native clock and post-cleanup
publication/budget. Every later acquisition still probes current history,
revision, native profile, clock and exact event head; host policy and arbitrary
callback boundaries remain unchanged. This removes the four redundant full
reads without weakening committed projection-mutation detection.

The exact same-source public comparison is **1,784 → 1,676 execute** and
**1,287 → 1,191 SELECT**, with 12 batches, 10 commits and one model/Move unchanged.
Preparation remains 1,774 + 11 batches, so the additive measured workflow is
**3,558 → 3,450 execute + 23 batches**. Evidence:
`/private/tmp/brane-public-launch-returned-profile-head-8np88kix` and its
`generic-control`, 8,266 unchanged files, manifest
`e6ad706d6279a61668191958342a548e5e404fa95c7ba35abd82ab1a2a94e370`.
Instrumented turn times are 24.08 s control and 24.22 s candidate; no latency gain
is claimed. Focused SQLite tests prove one-call steady reuse, wrong-sequence and
same-sequence/different-event-ID invalidation, independent grant revocation,
callback mutation, and no original/derived entry after unconfirmed cleanup:
four tests pass. Native followups are queued; the public candidate is inactive.

### Profile preparation — compose every existing reader import

The existing Profile read owner is also imported by initial consent, sequential
authority, personal turn preparation, Web-turn failure inspection and native
tool selection/currentness. All eight module imports were reviewed: their
bodies read exact policy/history/settings/Profile/connection/idempotency/grant
facts; source discovery and provider callbacks remain outside this owner. The
candidate uses the mounted publication's original history for an admitted read,
retains the runtime-change check, and checks cleanup/publication identity before
returning the acquired result. It introduces no port, cache or SQL routine.

The complete same-source public comparison reduces preparation from **1,774 /
1,191 SELECT to 1,698 / 1,147** Python executions. Turn execution remains exactly
**1,676 / 1,191 SELECT**. Sixteen complete Profile reader contexts fall from
204 to 128 calls, including their bodies and native cleanup. The reduction is
44 SELECT + 16 BEGIN + 16 ROLLBACK; every other statement kind and 23 workflow
batches remain identical. The measured whole workflow is **3,450 → 3,374
execute**, with 21 commits across the two action windows unchanged.

Evidence: `/private/tmp/brane-public-profile-all-imports-7_cyfkh3` and its
`generic-control`, sharing 8,268 unchanged files from
`/private/tmp/brane-public-launch-profile-read-owner-2eaw_ryh/source`, manifest
`1c511395fb24cdd19d8367afc02436d359c4020f68aaec8d49aa751af5775e11`.
An earlier partial-import harness at that latter capture patched only two
module aliases and saved 20 calls; it is preserved and superseded by the
complete-import measurement. Neither partial attribution nor fixture activity
is used to claim the complete reduction. Both complete runs open/close 58
fixture-wide connections, leave zero live and show no worker SQLite opens.

Focused SQLite public launch, settings invalidation and false-cleanup tests
pass (three in 10.522 s). The relevant Profile regression module passes 11
tests, with 13 PostgreSQL cases skipped locally. Native public followups remain
pending. The candidate is not yet the production route.

### Core-local record command owner — ordinary routing verified

Actual HTTP commands now have a separate baseline from page reads. The fixture
installs one synthetic declared plugin, injects the selected provider, and uses
the existing exact HTTP authority verifier. Setup, final read verification and
cleanup are excluded; no model, network or external record authority is invoked.

| Command | Baseline execute / SELECT | Candidate execute / SELECT | Batches | Commits |
| --- | ---: | ---: | ---: | ---: |
| Create, first owner use | 138 / 79 | 129 / 72 | 6 | 1 |
| Exact create retry | 66 / 43 | 57 / 36 | 0 | 1 |
| Replace | 114 / 73 | 105 / 66 | 4 | 1 |
| Stale revision replace | 65 / 41 | 56 / 34 | 0 | 1 |
| Tombstone | 82 / 54 | 73 / 47 | 0 | 1 |

The candidate removes only a discarded read snapshot before the ordinary
writer. Private stores bind after that writer's existing fresh history and
principal check. Byte publication, canonical graph and reference writes, audit,
idempotency and CAS retain their order. Known-commit owner cleanup failure is
reported as outcome unknown; no automatic retry occurs. Exact retry and stale
revision results still commit their durable idempotency result.

The complete command owner, including session acquisition and cleanup, changes
from 109/100/68 to 100/91/59 calls for create/replace/tombstone. Every command saves
seven SELECTs and one BEGIN/ROLLBACK pair. Writes, batches, commits and physical
opens are unchanged: two action opens on first create, then zero. Both entire
fixture lifetimes open/close 26 connections and leave zero live, peak three.

Evidence: `/private/tmp/brane-record-command-baseline-ndjw94a8/first-attempt`,
8,261 unchanged source files, manifest
`d01d5d6614e0a61b50f97405b3f9dede4005673fcc119dfecbd06605a71b069a`;
candidate `/private/tmp/brane-record-command-candidate-g72l8zz3/candidate`,
four explicit source overlays, manifest
`eb84a661696d1bba356fad6c25b2fc3026cce60cabce3237c890fdb7c0005698`.
That candidate harness explicitly selected the private owner implementation.
After the all-five native gate closed, ordinary routing now uses the same owner
and the private prototype was removed. The exact ordinary HTTP rerun reproduces
every count and result above without a route override:
`/private/tmp/brane-record-command-routed-1psvm25g/ordinary`, manifest
`7b986b05ddff8c8be12edf4e4cfb4be4a70049efce6bfb5a16188d6216d79749`,
8,262 unchanged files; fixture connections remain 26/26, zero live.

A rejected admitted-writer prototype and its exact source are preserved under
the baseline's `admitted-prototype`. Legacy canonical mutation stores do not all
acknowledge owned fragments, so that prototype correctly refused commit. No
blanket acknowledgement, callback exemption or new public port was introduced.
SQLite passes the existing four lifecycle/rollback/history/lost-reply cases and
two new portable cases covering native lifecycle, post-insert rollback, wrong
history and post-commit cleanup uncertainty. The same two cases passed on
PostgreSQL, MySQL, Oracle and SQL Server. MySQL/Oracle use the completed
`/private/tmp/brane-record-terminal-native-z23xqcg9` source, manifest
`ddaa1dbf3f8cff6a8c5fd10bd545cb5de02edbff0c483fa05ee81b58e5c6e5cf`.
The final SQL Server gate passed in 142.141 seconds with source-after verification
and exact fixture/stage cleanup:
`/private/tmp/brane-stage2-sqlserver-capture-nbvtx0qw/evidence/record_commands-native-result.json`.
PostgreSQL initially exposed the separately corrected strict-close receipt
defect; its successful retry is retained at
`/private/tmp/brane-pg-record-disposal-0ok9zsdz`. After routing, the two ordinary
SQLite cases pass in 2.200 seconds. These command proofs do not claim to cover
the later separate read-owner false-receipt guard.

Residual cost is **not** classified as optimal: within the writer, the same bound
principal facts repeat 9/7/6 times, full header/identity/history heads repeat
4/5/5 times each, and ownership graphs repeat three times. Four event reads use
four distinct IDs. Record row reads span preconditions and mutation results;
they cannot be blindly retained. `writer-select-repeats.json` records exact bound
statement equality ordinals. Further reduction needs owned mutation-fragment or
whole-command evidence, rather than caching across untracked writer changes.

### Actual native Web execution — corrected baseline and ordinary current

The actual selected worker revealed two pre-existing phase-contract failures:
the native callback omitted the mandatory delegation-read phase, and selected
callback admission named its writer parameter differently from the lifecycle
caller's `storage_phase`. The first frozen run stopped before provider dispatch;
its 850 partial execution calls are not a successful baseline. Evidence remains
at `/private/tmp/brane-native-web-inventory-h31ke7fz/baseline`.

The corrected baseline overlays only those two application fixes on the original
frozen source. Delegation inspection uses the existing admitted `RunStorage.read`
owner; writer admission retains its exact original scope. No TypeError fallback,
authority bypass or provider callback under a read lease was introduced. The
successful comparison uses a real worker, registered selected Web capability and
synthetic provider, with no network/model call. Both executions prove one provider
call, one completed Move, canonical intent/terminal facts and closed custody.

| Action window | Corrected baseline execute / SELECT | Ordinary current execute / SELECT | Batches | Commits |
| --- | ---: | ---: | ---: | ---: |
| Initial preparation and consent | 1,959 / 1,285 | 1,696 / 1,142 | 11 | 11 |
| Actual Web execution and result | 1,894 / 1,504 | 1,036 / 741 | 2 | 4 |
| Additive complete workflow | 3,853 / 2,789 | 2,732 / 1,883 | 13 | 15 |

Evidence is `/private/tmp/brane-native-web-phase-inventory-bpqnxtl6`, with exact
`declared-corrections.json` and independent source/import verification. Corrected
baseline: 8,129 unchanged files, manifest `c6e902af767a2c20e6fb7534a8453d21d871c7c5c356294a90acfef0ae3b7066`.
Current: 8,269 unchanged files, manifest `baff6dbec21a9b6a32360b83e11d23bbf17239c8a2b1219702221daf421fa5c2`.
No inactive model-currentness/Move/Profile candidate was activated for this
ordinary-current comparison. Fixture-wide physical opens/closes are 57/57 and
61/61 respectively, with zero live connections and zero worker SQLite opens.
These fixture totals are not request-time opening counts or a reduction claim.
Both preparation windows open zero connections. The corrected-baseline turn
opens zero and the current turn opens one lazily retained owner transport;
`action-connection-lifetimes.json` records these separate action windows. That
transport closes with the fixture owner, and is not an independent per-query
connection.

Five focused SQLite actual-worker tests pass, including explicit read/writer
phase provenance, pre-provider revocation, post-settlement revocation and unknown
effect handling. The late-revocation fixture now mutates before the final delivery
read instead of attempting an independent writer from inside an existing readonly
lease. PostgreSQL passes the two portable owner/revocation cases in 22.883 s;
other native followups remain queued. This is R&D evidence, not qualification.

The current residual remains open: Move intent 189, terminal commit/readback
121/109, repeated native currentness 119, admission 50, Move delivery 50 and
callback delivery 45 calls. The model-only closed-fact contract cannot be applied
blindly to native callbacks: native role, exact tail, T1 reservation and final
delivery predicates must remain explicit in the next bounded owner correction.

### Native effect currentness — shared raw acquisition candidate

The native candidate adds an exact Web/Image request variant to the existing
selected Run fact owner. It supplies the original callback's Move ID, ordinal,
type and Running state instead of an invented model policy. The existing parent
query reads the entire ordered prefix plus one row; host validation rejects a
missing, noncontiguous, foreign or additional tail. Canonical graph/grant readers,
complete committed clock, bounded raw retention and physical-cleanup gates are
shared with the model owner. There is no new provider method, cache or decoder.

Each native effect check acquires fresh facts, runs the existing Memory/Computer
and metadata callbacks outside native custody, then acquires fresh facts again.
Every authority predicate reruns. The two checks around provider execution remain;
T1, delivery, cancellation and remote-presenter paths retain their existing owners.
Ordinary routing is still generic while the distinct native candidate gate runs.

The exact same-source Web comparison is **1,036 → 983 execute** and **741 → 703
SELECT** for the full turn. The complete two effect checks fall **96 → 43 calls**,
meeting the provisional maximum of 50. Preparation is unchanged at 1,696, giving
**2,732 → 2,679 execute + 13 batches** for the additive workflow. All 15 commits,
writes, one provider/Move, zero model calls and physical opening counts remain
identical. The reduction is 38 SELECT and five each BEGIN, ROLLBACK and PRAGMA.
The separate 23-call cancellation inspection remains unchanged.

Evidence: `/private/tmp/brane-native-currentness-candidate-5011arqc`, candidate
and generic control share 8,269 unchanged files, manifest
`b292fd9673de3be28569424ff4dffc4b5964181edcca97afb9acbdb04bd7d9aa`.
Nine declared overlays include only native type edits in shared owner files;
the preceding `zumx_7ds` capture failed before import because a full shared-port
copy referenced unrelated newer contracts, and is not measurement evidence.
Later source changes add an explicit non-Web/Image fallback and test formatting,
without changing this measured role's query or validation path.

Focused SQLite evidence covers the actual worker, native and model grant
revocation inside the Computer callback, cancellation, and a changed current tail.
The latter completes the old Move before inserting the next, respecting the
native sequential constraint, and proves that the next acquisition returns both
rows under the original ordinal rather than truncating/adopting the new tail.
Cross-kind request/receipt and retention-key tests reject model/native confusion.
The existing full model-launch candidate also passes after shared host-helper
extraction. Native followups remain pending; no qualification claim is made.

### Terminal readback — admitted owner with writer exclusion

The actual model turn's terminal readback performs no mutations but must retain
writer exclusion while its currentness callbacks open independent readers. A
normal readonly snapshot is therefore not an equivalent replacement. The narrow
candidate composes that existing body through the admitted writer owner and
compares the original native admission witness across the entire readback.
Acknowledged repository writes, raw writes and writes rolled back to a savepoint
are all forbidden. The terminal commit body and its mutation order are unchanged.

The complete readback owner falls from **108 to 76 Python execute calls**,
including acquisition, callbacks, confirmation, commit and cleanup. The exact
reduction is 18 SELECTs, 12 PRAGMAs and one BEGIN/ROLLBACK pair. On the complete
public model launch, preparation stays **1,698 / 1,147 SELECT**, while turn
execution changes from **1,676 / 1,191 SELECT to 1,644 / 1,173**. Terminal commit
remains 120 calls. The additive workflow is **3,374 to 3,342 execute**; 23 batches
and 21 commits remain unchanged. One model request, one Move and closed custody
are observed. Fixture-wide connections remain 58 opened/58 closed, zero live,
peak nine; no worker SQLite open is observed. No latency reduction is claimed.

Valid measurement: `/private/tmp/brane-public-terminal-readback-measure-k009oyqq`.
Its immutable source is
`/private/tmp/brane-public-terminal-readback-p9xyeuba/source`, 8,268 unchanged
files, manifest
`8a67ab6ddde01ad6a427a5312ffba12f2fee80a903991931bf221be34c9ae7ae`.
It overlays exactly the terminal owner, common readback phase, four port
documentation lines and terminal tests on the full Profile candidate source
`1c511395fb24cdd19d8367afc02436d359c4020f68aaec8d49aa751af5775e11`.
The comparison is that source's complete-import public measurement at
`/private/tmp/brane-public-profile-all-imports-7_cyfkh3`; unrelated later Web and
Relevance changes are excluded explicitly.

Six actual public-launch SQLite cases pass in 49.013 seconds: a waiting writer
does not block the independent reader; raw, acknowledged and rolled-back writes
deny response publication; callback failure and unconfirmed cleanup preserve
the committed terminal result while returning outcome unknown. A separate
custody review found no material issue in the inspected seam. PostgreSQL passes
the exact writer-exclusion, acknowledged-write and rolled-back-savepoint cases
in 47.428 seconds on the same unchanged `8a67ab6d` source, with no overlay:
`/private/tmp/brane-pg-terminal-readback-z4m35ax3`. MySQL, Oracle and SQL Server
gates are queued separately; ordinary routing remains unchanged until they pass.

Preserved failures are not performance evidence: the earlier `ufxtr8z3` test
capture called a nonexistent event helper and failed its reached-write check;
the corrected capture uses the existing `append_in_current_transaction` API.
The first meter attempt in `p9xyeuba` reused focused-test audit output after a
runner preparation error and was interrupted. Its incomplete result remains
there; only the fresh `k009oyqq` output has complete, valid instrumentation and
unchanged-source proof. An earlier workspace-only run stopped before terminal
readback at model-steering currentness; the frozen six-case proof does not claim
to resolve that separate failure. This is focused R&D evidence, not release
qualification.

### Composed operational, personal and feedback read cleanup

The bounded operational-status HTTP capture records **36/40 → 8/10 execute**
for empty/populated responses, identically cold and warm. It combines the
existing admitted owner, same-phase raw readiness rows and request-local
lifecycle observations; it retains every status validator and scoped action
binding check. Evidence:
`/private/tmp/brane-operational-status-bounded-6diou4g0/retained-status`, manifest
`e5b39434a018f8859b51953c0a897d152cd58df9d9a8e5ba305e246f3065b619`.
The original native status composition and readiness contracts passed on all
five adapters. SQL Server's final raw-row case is preserved at
`/private/tmp/brane-stage2-sqlserver-capture-1a1cdyyl/evidence/readiness-native-result.json`
(33.129 s); its original personal read case also passed in 30.698 s at
`/private/tmp/brane-stage2-sqlserver-capture-sd4uq7r3/evidence/personal-native-result.json`.

A later cleanup audit found that these three application read owners relied on
the provider raising during release. An optional native cleanup receipt may
instead explicitly remain false. Operational status, personal reads and
feedback reads now inspect that receipt after the provider exits and withhold
their result if cleanup was not confirmed. Original body exceptions retain
their original category; no SQL or polling cadence changes.

The new portable case exercises all three real owners, injects a false receipt
after actual native release, and verifies that a separate body exception is not
reclassified. SQLite passes in 0.903 s and PostgreSQL in 2.096 s. The exact
coherent source is `/private/tmp/brane-composed-read-cleanup-44mtuvgd`, manifest
`5a28bf5ef9e1d23a92e0768464e8f90b0dd3fb2984145bbf1a3c818b12c7233c`,
8,268 files: only ten application guard lines and the new portable test overlay
the completed terminal-readback source. PostgreSQL evidence is
`/private/tmp/brane-pg-composed-read-cleanup-a6it6y7w`. The original native
positive proofs do not claim to cover these later guards; other native
false-receipt followups remain separate.

### Selected Computer workflow and native candidate timing

The selected Computer fixture exercises initial consent, the isolated worker and
one registered deterministic Computer provider operation. It does not execute an
OS process or invoke a model. Fixture construction and verification remain outside
the two measured action windows. Preparation and turn execution are additive.

The corrected frozen baseline performs **1,945 preparation + 1,814 turn = 3,759
execute calls**; ordinary current routing performs **1,682 + 1,017 = 2,699**.
SELECT counts are **1,276 / 1,436 → 1,133 / 730** respectively. All 13 batches,
15 commits, one Move and one Computer provider call remain unchanged. Fixture-wide
physical connections are 47/47 opened/closed in the baseline and 51/51 currently,
with zero live connections after cleanup and no worker SQLite opening. This is
call-count evidence, not a connection-count or latency improvement claim.

Evidence is `/private/tmp/brane-selected-computer-inventory-e6l6ygmf`. Its successful
baseline uses the frozen original source plus only the two previously documented
native phase/signature corrections (`c6e902af…`, 8,129 verified files). Current
source is the unchanged `5011arqc` capture (`b292fd96…`, 8,269 files), with ordinary
routing. The untouched original stops before the effect at the existing admission
signature defect; its 1,160 partial turn calls are not a successful baseline. A
separate older unified fixture failed initial consent before its effect and is
preserved separately; it was not used for this comparison.

The shared native Web currentness candidate deliberately excludes Computer's
reservation and active-operation semantics. The largest remaining ordinary
Computer turn phases are Move intent (195), terminal commit/readback (119/107),
currentness (69), Move terminal (52), admission/delivery (49/49), and callback
delivery (44). Those are measured owners for subsequent work, not justification
for removing their authority checks.

A separate unmetered, alternating two-control/two-candidate run on the exact
`5011arqc` Web source succeeded in all four cases. Turn durations were control
1.404/1.738 seconds and candidate 1.418/1.366 seconds, recorded in
`5011arqc/unmetered/result.json`. This small sample shows no consistent regression;
it is insufficient for a strong latency claim. The final native gate source is
`/private/tmp/brane-native-currentness-candidate-4kn8ujta/source`, 8,269 unchanged
files, manifest `38751880226d2053ff6373d779885ee2466c0ff4f4664ff8996a490285a1b5ed`.
It includes the explicit non-Web/Image fallback and selected PostgreSQL fixture
pin; its actual SQLite worker positive passes in 4.845 seconds. The new three-case
native gate remains separate from the previously passed phase-correction tests.

### Query route and projection read composition — private combined candidate

Route discovery and projection-authority checks still opened a generic session
and then reconstructed its admission in nested snapshots. The candidate composes
each complete observation through the existing admitted-read owner. Every route,
identity, permission and callback check remains; only consumers within that same
native phase share its raw facts. A supplied projection reader with an overridden
`open`, `read`, binder or phase factory retains its original open/snapshot path.
The exact production reader rejects provider, history or principal substitution
before publishing completion, and both new compositions explicitly reject a
false cleanup receipt after physical release. No new storage contract or SQL
shape is introduced by this application change.

On the completed Focus candidate, this composition changes the one-result warm
query from **944 execute / 661 SELECT to 727 / 492**. Source
`a2f444c1e6638f95667404e4d39ace3afaeeacbeaa527045fa3c8bba9d552083`
at `/private/tmp/brane-query-composition-c0m6qpxv` contains the five product files
and the focused tests. Four real-interface SQLite tests pass in 11.902 seconds:
false cleanup and owner substitution; a supplied reader override; fresh sessions
and release before provider dispatch; and committed maintenance revocation
between callbacks. Independent review found and resolved the supplied-reader and
mutable-owner edges before this measurement.

Combining that source with the separately tested single-snapshot source-page
continuation produces **696/699 execute and 468/471 SELECT for 1/50 warm results**.
Cold queries measure 730/733 execute; first neighborhood pages 1,023/1,044;
the 50-result continuation measures 345. All successful query audit facts and
four warm commits remain unchanged. Both complete fixtures open and close twelve
connections, with peak five and zero live afterward; they open no additional
action-time transport. Exact combined source:
`/private/tmp/brane-query-composition-3kdf03h0`, 8,259 unchanged files,
`6eebf38bb57a4bbe8f0f7aeb4230bd3997c6f9ecab6303de005bc28a823e1a5b`.
Both cardinalities pass the complete HTTP result, audit and cleanup assertions,
using the unchanged real-plugin harness. These are private candidate totals;
native verification and ordinary-path activation remain separately tracked.

### Fixed terminal command candidate

The terminal commit remains one serialized owner. All existing authority and
callback checks precede a bounded, callback-free tail: the terminal event,
delegation CAS, Run transition and Job transition perform the same six writes
and emit the same canonical events. The fixed session command rechecks exact
current Job, Run and delegation facts, brackets their acquisition with the
original native witness, and permanently poisons the owner if any fragment
fails, including when an outer helper catches that failure. Generic transaction
exit, cleanup confirmation and independent terminal readback remain intact.
There is no new clock, cache, callback protocol or split durable transaction.
Model and native-tool terminalization are concrete consumers of the existing
shared terminalizer; the actual SQLite Web worker also passes with this private
candidate. Ordinary routing remains unchanged pending native conformance.

The same-source complete public model workflow records **120 → 85 execute** for
terminal commit, including **82 → 63 SELECT**. The other eliminated calls are
14 PRAGMAs and one BEGIN/ROLLBACK pair. All six terminal DML statements, its one
commit, the workflow's 23 batches and 21 commits, and the 76-call independent
readback are unchanged. Turn execution is **1,644 → 1,609**, and preparation
remains 1,698, giving **3,342 → 3,307** additive calls. One model call, one Move
and closed launch custody are verified. Fixture-wide physical opens/closes
remain 58/58, with zero live connections and peak nine; worker SQLite opens
remain zero. This does not establish a latency or connection-count improvement.

The valid control/candidate capture is
`/private/tmp/brane-public-terminal-command-jcpg_ac4` (control in
`generic-control`), 8,270 unchanged files, manifest
`266684bb0f43ed846632a6b6357329e4783f3cc60540c22e43baa20c415bbe98`.
The earlier `0h3oyttk` harness hit Python's static nesting limit before fixture
setup and is preserved as failed instrumentation, not performance evidence.
After tightening inert input custody, a fresh whole-flow candidate at
`/private/tmp/brane-public-terminal-command-inert-wxnxtxos`, manifest
`f3df020a4c874433dab477c3c6ad922b251e28e247d860af8d8a14d3ef6ea1d3`,
reproduces exactly 85 commit / 1,609 turn / 1,698 preparation executions.

The first final-guard source is a declared derivative at
`/private/tmp/brane-terminal-command-final-ns4kxs_c`, manifest
`a337354ff1078101856af6fab0430af29e89c6f5a72ef1d58a907961bd818b5f`,
8,270 files verified unchanged. Its later pure changes use a type-sensitive
history comparison and single-pass exact-node copies for both terminal and
Model-start inputs. Native apply rejects mapping proxies or frozen-array
wrappers without traversing caller-controlled backing. Native writes consume
owned copied data, while provisional results retain the original command
identity. The terminal tests moved into an existing test mixin to keep source
files below 1,000 lines; public test selectors did not change.

Six focused tests on that final source pass in 31.853 seconds: actual public
terminal success and canonical event order, caught partial-write rollback,
acknowledged callback-write denial, terminal wrapper-backing denial, and
Model-start wrapper-backing and caught-fragment denial. The wrapper cases
verify zero caller callbacks. The terminal-only candidate footprint recorded against the completed readback
source is 264 net lines across 15 files, excluding the later adjacent
Model-start input-copy correction; the fixed terminal adapter command itself
is 76 lines. A subsequent exact relation guard binds the replacement delegation ID to the
already-validated expected delegation; the existing CAS selects by replacement
ID, so its own immutable-field validation does not prove this relation. The
new substituted-delegation case reaches no write fragment, releases its owner
and leaves the original Job running. It and the public positive case pass in
8.118 seconds on the final native-gate source
`/private/tmp/brane-terminal-command-relation-peuncas4`, manifest
`6a8ebffcec80b535128f9b46fbfcff6c734ee91185d6c49e3dc31c882ea01635`,
8,270 unchanged files. Only this pure guard and its focused test overlay the
preceding source; the measured SQL shape is unchanged. Native final-command
gates are separate from the already completed readback gates. PostgreSQL
passes the three terminal cases plus the two changed Model-start cases in
68.066 seconds on that exact unchanged source, with no overlay:
`/private/tmp/brane-pg-terminal-command-f4a1uuz9/native-tests.log`. The other
native final-command gates remain pending. This is focused R&D, not release qualification.

### Preparation change observations — fresh exact-head candidate

The existing five change readers already return an empty interval when the exact
store/history and event sequence, ID, type and source equal their freshly admitted
head. That branch performs no suffix or payload work. The inactive candidate uses
each adapter's existing fixed `observe_current(cursor=None)` owner to prove that
same branch, releasing native custody before returning the empty DTO. Passing the
old cursor to this probe would incorrectly impose runtime-fence semantics; the
candidate deliberately does not do that. A changed head uses the original complete
reader in a new coherent snapshot. Failed admission/cleanup never falls back.
SQLite path replacement keeps its original mapping; ownerless SQLite/PostgreSQL
readers keep their original read because their generic probe adds overhead.

The exact same-source selected Web workflow changes from **1,696 to 1,543 execute
calls for preparation**, and **1,036 to 975 for the turn**. The additive result is
**2,732 to 2,518 execute + 13 batches**, with all 15 commits and one provider/Move
unchanged. This is specifically a reduction of transaction controls: **228
BEGIN/ROLLBACK/PRAGMA executions are removed, while 14 SELECT probes are added on
changed heads**. SELECT counts therefore rise from 1,883 to 1,897. The complete
preparation-reader phases fall from 252 to 99 calls during preparation and from
142 to 81 during execution. There is no retained authority or change snapshot.
Fixture physical connections remain 61 opened/61 closed, zero live; latency was
not evaluated in this instrumented comparison.

Measurement is `/private/tmp/brane-preparation-head-candidate-gpvdy6cx`, 8,269
unchanged files, manifest
`f2529079c36da2d3a4b2b4b355315bc26d97f8f09b9caed13aca1bd6785b7ab7`.
Only five existing native reader files and their existing test module overlay the
prior final Web source; other inactive candidates remain inactive. A preceding
`sfke1vzr` source-only capture predates the ownerless-path restriction and is not
measurement evidence.

SQLite focused evidence covers exact empty and changed runtime intervals,
rollback, boolean/invalid sequences, foreign namespace/history/event identity,
commit between probe and full fallback, failed cleanup without fallback, a missing
selected file, and a real restored-history rejection. Six focused cases and 17
existing change-reader scenarios pass. The initial 17-case trial exposed a test
expectation tied to the old first snapshot: a concurrent commit moved between the
new probe and full fallback and was correctly included in the latter snapshot.
A dedicated candidate test proves both changes are returned without skipping a
cursor; legacy ownerless readers now retain their original behavior and all 17
original scenarios pass unchanged.

Native followup source is `/private/tmp/brane-preparation-head-native-o7lprnxe`,
manifest `6504e376ad0018864ff1e694db501db2864fec58c38c4876242e9642964bab39`.
It differs from the measurement only by the two additional SQLite tests and import
formatting. Four exact portable cases are queued; ordinary routing remains on the
original reader until those gates close. This is focused R&D evidence.


### Actual Web Shell first load, reload and read-owner correction — 2026-11-01

The actual Chrome workflow now has a finite page-load cohort, separate from
ongoing polling and background workers. Completed ordinary source `390cabac`
(`/private/tmp/brane-shell-owner-inventory-ye9xjs1q`) is the before control;
`0957f0e1eb16f8619cc5e7683e695d74570b5227606a51c833872cdb085ce7fd`
(`/private/tmp/brane-shell-owner-final-g8o7eu3b`) is the declared correction.
Both frozen manifests contain 8,277 files and remain unchanged after execution.
There are no routing overlays or UI polling changes.

| Exact finite cohort | Before execute | After execute | Before SELECT | After SELECT |
| --- | ---: | ---: | ---: | ---: |
| First load, 41 requests | 643 + 2 batches | 504 + 2 batches | 420 | 294 |
| Ordinary page reload, 36 requests | 545 | 417 | 364 | 249 |

The 128-call reload reduction is fully attributed: binding renewal challenge and
renewal together save 112 calls (182 to 70), the corpus watermark saves seven
(14 to 7), and notifications save nine (17 to 8). Cold registration/challenge
save another 11 first-load calls. A complete unchanged 15-second corpus longpoll
falls from 48 to 34 calls; its 20 independent pulse SELECTs remain. Operational
status remains eight calls. The finite cohorts exclude longpolls and old-page
periodic requests preceding the new renewal challenge. Full request IDs and
physical statement attribution are in `inventory-summary.json` and
`shell-connected/request-costs.json`; observed elapsed spans are not latency
benchmarks.

The binding coordinator reuses only its immediately acquired canonical record
through the exact canonical `is_active` implementation and unchanged gate
method. Custom gate/store denials retain their original calls; gate subclasses
remain ineligible as before. All five adapters compact selected admission and
reuse identical query results only for the exact same selector; collision
queries, canonical replay, restored-history refusal and physical cleanup checks
remain. Presenter issuance/use and checks before/after signature validation stay
fresh. No raw record or allow decision survives the call. Corpus watermarks and
notification reads use existing admitted-read owners with original captured
history; the notification callback route retains its original boundary.

The final 35.008-second idle window has 370 execute / 291 SELECT, compared with
494 / 372 over 35.003 seconds in the new control and the previously recorded
770 / 437 and original 3,209 / 2,041. The raw 494-to-370 difference is **not wholly
an implementation saving**: polling alignment gives the final window fewer
periodic requests and full watermark acquisitions. Both windows contain 47
independent corpus pulse SELECTs. The causal comparison is the matched per-request
and finite page-load work above. Final idle is 134 HTTP and 236 background calls,
with zero physical opens/closes; all 14 fixture handles close, peak six, zero live,
and no observer errors. Remaining idle owners include relevance 98, pending inputs
68, queued claims 35 and scheduler 35; these are concurrent service work, not
repeated page refreshes.

Focused SQLite checks passed: 19 coordinator cases including custom denials and
revocation during signature validation; 35 selected identity/owner cases; nine
corpus/notification cases; and the corrected exact lost-commit-ack case. The
original stale lost-ack fixture patch failure is preserved. Native compact-read
and false-cleanup followups are pending separately; no all-five behavior claim is
made for this newest composition yet. The intermediate `8c925207` measurement is
preserved and predates custom-method eligibility and notification history
forwarding.

After measurement, transport dependency helpers moved unchanged into existing
`application/local_transport.py`, with the CLI importing the actual error owner.
This restores readable formatting and keeps `application/main.py` at 990 lines.
Derivative `7838af40b7300cd3366539171fc38aeb49d64486de4637c07cea7b8fc13f96b3`
(`/private/tmp/brane-shell-owner-structured-kz68iia5`) records only that three-file
relocation; identical function/class AST and import/positive/denial checks are
recorded in `/private/tmp/brane-shell-transport-extraction-proof.json`. It adds no
SQL or authority behavior. The complete measured explanation is
`/private/tmp/brane-shell-owner-final-g8o7eu3b/owner-correction-report.md`.

This remains focused R&D using an empty disposable home and repository plugin
roots. Required model profiles are unavailable and related input/routing reads
return 503, as in the earlier comparison. It does not qualify a fully configured
installation or release. Browser, frontend and Core were stopped after the run.

### Personal-turn inventory — one raw ownership acquisition per call

Inside each personal-turn inventory, the existing native reader validates the
conversation's canonical private ownership before selecting candidates. It then
reads that same ownership again for every candidate, with no callback or write
between those reads. The inactive five-adapter candidate passes the first raw
`ResourceOwnership` through its private helpers. Every record still proves its
canonical lifecycle, exact resource/principal/private-space match, historical
admission and projection. Standalone getters retain their original acquisition;
no fact survives the inventory call and no public port or SQL statement changes.

On the same public Web workflow with the preceding head-observation candidate
active in both variants, preparation falls **1,543 → 1,487 execute/1,148 → 1,092
SELECT**, and the turn falls **975 → 933 execute/749 → 707 SELECT**. The additive
result is **2,518 → 2,420 execute + 13 batches**. All 98 removed calls are repeated
SELECTs; all 15 commits, writes and eight preparation authority checks remain.
One provider operation, one Move, zero model requests and 61/61 physical opens/
closes remain identical. There is no latency claim.

Evidence is `/private/tmp/brane-personal-owned-candidate-l33bikf6`, 8,269 unchanged
files, manifest `3550ea75c56f2fcd922f73f03c8159c6c7d9f104486ff752d2de68c89fb34dc9`.
Five native files receive only this helper change on the prior frozen source;
unrelated later edits are excluded. The same-source control retains the duplicate
read. The two head/ownership candidates remain inactive in ordinary routing.

Focused SQLite tests prove one canonical ownership acquisition, unchanged
standalone getters, exact wrong-owner rejection, foreign-session participant
rejection and denial after a callback independently removes ownership. Five
additional existing lifecycle/history/cursor cases pass with the candidate.
An older sixth fixture attempts two simultaneous default writer sessions and now
fails before the tested participant substitution under the existing connection
owner rule; its failure is preserved and is not candidate evidence. The new
foreign-session case uses the admitted additional readonly resource and reaches
the intended participant guard. The exact PostgreSQL case also passes in 1.096
seconds on frozen manifest
`b9958954d638b95b56edcf6bae4f79322b4b395e061f6a91890937431dba5989`,
with all 8,269 files unchanged; evidence is
`/private/tmp/brane-pg-personal-owned-p95a_ox1/native-tests.log`. The four
preparation-head cases separately pass on PostgreSQL in 3.719 seconds using
the preceding frozen `6504e376` source, at
`/private/tmp/brane-pg-preparation-head-jfmubcgv/native-tests.log`. Other native
followups remain pending; neither candidate is active in ordinary routing.

### Native Web/Image intent — one fixed tail in the original writer

The inactive candidate retains the original host admission callbacks after the
writer wait. It then applies only the fixed create-Move, RUNNING transition and
native intent event under that writer's immutable native checkpoint. It reuses
the model-start fragment owner and existing bounded parents/prefix query, with
one extra prefix row to expose a contradictory tail. Exact inert command data
is copied and validated before use; caught fragment failures permanently poison
the owner. Generic exit guards, commit, native cleanup and independent intent
readback remain separate. Exact RunStorage and ledger-factory matching restrict
this path to the known Web/Image composition; substituted callbacks and Computer
approval/resource reservation retain the original path.

On the same complete public Web workload, the whole intent boundary falls
**159 → 98 execute**, including its nested preparation observation. Its independent
readback stays **10**, so the complete intent-plus-receipt schedule falls
**169 → 108**. The change removes 39 SELECT, 20 PRAGMA and one BEGIN/ROLLBACK pair;
canonical writes, event order and commit count are unchanged. The full turn falls
**933 → 872 execute**, while preparation stays **1,487**. These windows are additive:
**2,420 → 2,359 execute + 13 batches**, with all 15 commits preserved. One mounted
worker, one Web provider execution, one Move and zero model requests are verified.
Physical opens/closes remain 61/61, with zero live resources. There is no latency
claim and this does not close the remaining preparation/currentness work.

The final same-source comparison is
`/private/tmp/brane-native-intent-final-tbt9cequ`, manifest
`84963b8f8fbe33e3b77ee04ca43d0e42298aa66830905cbf27616f7b42ab8c52`,
8,271 files verified unchanged. Both variants include the preceding preparation
head and personal inventory candidates; other inactive candidates remain off.
The previous successful `9nfvruni` comparison produced identical counts before
the final pure schema and cleanup guards. Earlier `shu73_ae`, `gg_xsm9z` and
`ign8q8dd` attempts preserve frozen assembly/import failures and partial calls;
they are not successful workflow measurements.

Eight focused SQLite Web cases cover actual worker success, caught owned-fragment
rollback, original-witness mutation, uncertain writer/readback cleanup, custom
ledger fallback, post-wait revocation and hostile wrapper/boolean substitution.
Actual Image publication/private download and two existing model-start adversaries
also pass. Review found a shared RunStorage.read cleanup omission: the owner now
checks an optional false completion receipt only after physical release. Its
actual committed-intent test proves that uncertain readback withholds the provider
call and preserves the committed Move as unknown. PostgreSQL's five Web cases
and actual Image publication/download pass in 50.291 seconds on this exact
source, with all 8,271 files unchanged; evidence is
`/private/tmp/brane-pg-native-intent-424_y7dc/native-tests.log`. The other native
gates remain queued; ordinary routing remains unchanged.

### Query settlement deferred binding candidate

The settlement owner retains the same leased native connection and query-store
object from availability-revision capture, through the local availability
callback, into the existing serialized writer. Its selected provider, original
history and private principal are captured before the callback. The candidate
constructs the scoped storage facade inside that writer, eliminating its
otherwise discarded prewriter snapshot. It retains the fresh private/history
check, exact durable operation check, connection-local revision comparison,
terminal CAS, canonical journal and atomic operational reporting. An optional
unconfirmed cleanup receipt withholds settlement acknowledgement after release.
The availability callback remains outside the writer; there is no new port,
cache, generic writer exemption or reporting-state redesign.

The actual one-result HTTP workload measures **108 → 100 execute** for the
complete settlement owner, with **71 → 65 SELECT** and one fewer BEGIN/ROLLBACK
pair. The writer itself remains **40 execute / 25 SELECT**, and its UPDATE,
canonical INSERT, savepoint and commit are unchanged. Full request counts are
**978 → 970** for cold federation, **944 → 936** warm, and **1,419 → 1,411** for
the first neighborhood page. These remain broader request costs; this bounded
slice makes no claim that their remaining work is optimal. Each response,
result count and four canonical query facts per action is preserved. Physical
fixture opens/closes stay 12/12, peak five, with zero live connections.

The same-source control and candidate are preserved at
`/private/tmp/brane-query-settlement-_e4qsae5`, manifest
`24fc026c84958568f83f73a5e8b931d225b657097446793ffa1cae77d86a822b`.
Both source and frozen plugin manifests remained unchanged, with no observer
errors. The final source additionally captures original host pins before the
callback and tests their preservation under callback substitution. Its exact
HTTP remeasurement reproduces all candidate counts above:
`/private/tmp/brane-query-settlement-pins-nshjeqs3`, manifest
`3e7dfc0f00897c688edbec1ee25534cde04fce1b1674474c783b96d3911cac76`,
8,258 unchanged files. Only the settlement owner and its focused tests differ
from the completed query-focus source; the separate create/bind/consume command
candidate is not included.

Three portable cases pass on final frozen SQLite source in 1.613 seconds: the
same-store revision is compared under the writer and rejects a concurrent
canonical commit without changing the successful query result; a false cleanup
receipt withholds completion; and a lost commit acknowledgement retains only a
local receipt continuation, whose retry produces no additional status/event or
provider execution. The initial availability test attempted a same-thread
reentrant lease, correctly refused by the connection owner before its intended
foreign write. The corrected fixture performs that write on another worker
thread and waits for it before settlement takes its writer; no product guard
was relaxed. PostgreSQL passes the same three cases in 3.971 seconds on the
exact final source, with source and 37 frozen plugin files unchanged:
`/private/tmp/brane-pg-query-settlement-b0m0gtsv/native-tests.log`. Other native
followups remain queued, and ordinary settlement routing is unchanged. This is focused R&D evidence.

### Core record semantic path: measured remaining gap

A separate actual Core record workflow exposes scaling that HTTP record CRUD,
bounded pages and message-only Relevance measurements do not cover. Capture
`/private/tmp/brane-record-semantic-measure-zskbui23` uses completed source
`b2df48422c9f7a2a3b7b1a56decf85eca4b61fd114fb039cc05ca404a1b535d3`
(8,259 unchanged files), the same 37 frozen Local Vector plugin files, and a
private interpreter that pins host and worker imports. There are no subsequent
query-command or settlement overlays. Canonical HTTP record creation,
installation, authorization, verification and cleanup are fixture activity.
The actual registered deterministic embedding provider and installed Local
Vector run through their normal interfaces; no external model API is used.

| Action | 1 record execute / SELECT | 32 records execute / SELECT |
|---|---:|---:|
| Global semantic snapshot, full | 38 / 35 | 937 / 934 |
| Production index reconcile | 98 / 61 | 191 / 154 |
| Index worker through its idle result | 981 / 594 | 5,011 / 4,252 |
| HTTP relevance query, first | 911 / 555 | 1,655 / 1,299 |
| HTTP relevance query, second | 877 / 538 | 1,621 / 1,282 |

At 32 records, snapshot limits one/eight return the exact requested window in
38/241 calls. Cold and warm snapshot counts match. Index reconciliation and
completion retain 20 commits and 12 execute-many batches at either cardinality;
INSERT, UPDATE and savepoint counts also remain equal. Each index invokes the
registered embedding provider once; each record query separately embeds its
sealed focus because the record index has no stored focus-message embedding.
Each query returns the requested complete set and writes four canonical query
facts ending in `succeeded`. Both fixtures close all 16 handles, with zero live
and peak five; first query opens one retained handle and the second opens none.

The repeated reads are concrete: global snapshot adds 29 calls per record,
including repeated schema/preparation/layout and canonical graph reads. Indexing
performs 24 ownership checks per record: ten declaration-count scans, twelve
material callback checks, one change-feed check and one document read. Its
individual document owner costs 39 calls per record. Query final claim validation
rereads three references to each record (21 calls per result), and vector-page
ownership adds three. The callback boundaries remain necessary; each owner can
acquire its exact bounded set within those boundaries. This is an unresolved
required Core record path, not a completed optimization or a new authority cache.
The shared interface plan is under review; no product change is included here.
`findings.md`, both raw executions, summaries and statement breakdowns preserve
the evidence and source attribution. The global snapshot and per-plugin index
are distinct operations; independent external-record authorities are outside
this capture. This is focused SQLite R&D, not all-five or release qualification.

### Core record shared acquisition candidate

The approved follow-up reuses the existing native page graph/field acquisition
for exact record sets and adds bounded ownership/current-row selectors on the
existing ports. No result retains permission. Exact request, private scope,
connection, original native observation, historical reference positions and
canonical source events remain checked. A distinct acquisition-budget error
allows smaller chunks, then the original scalar validator for a large singleton,
inside the same owner; corruption never selects that fallback. There is no new
aggregate valid-corpus cap.

A separate immutable candidate, `/private/tmp/brane-record-shared-candidate-y4hhim86`,
manifest `ac9846f8878be799e036e20327b4ccea2c792e4347700037f5bed6666f08cd21`
(8,261 unchanged files), applies only explicit private routes for native
list/count batches, grouped semantic validation and one existing Core snapshot
per DB-only materialization batch. The retained provider/history/principal and
fresh authorization/corpus proof after release remain mandatory. Provider and
file callbacks stay outside that snapshot. Ordinary application routes are not
activated by this capture.

| Same real workflow | 1 record execute / SELECT | 32 records execute / SELECT |
|---|---:|---:|
| Full global semantic snapshot | 31 / 28 | 32 / 29 |
| Index reconcile | 98 / 61 | 98 / 61 |
| Index worker through idle | 968 / 587 | 2,116 / 1,735 |
| HTTP query, first / second execute | 911 / 877 | 1,655 / 1,621 |

At 32 records, limits one/eight both cost 31 execute calls. Whole indexing falls
from 5,202 to 2,214 calls; the remaining 1,148-call growth over one record is
exactly 37 per additional record and belongs to the separately owned material
and vector authority callers. Its control/write cost is now identical at both
cardinalities: index worker 79 BEGIN, 60 ROLLBACK, 155 PRAGMA, 19 commits,
12 execute-many batches, 20 INSERT and 22 UPDATE. Reconcile adds one commit.
The actual registered provider, complete returned record IDs, five worker states,
canonical query facts and all 16 opens/closes remain verified. No query caller
optimization is included here.

Primitive source `/private/tmp/brane-record-set-primitive-final-_0da1hfc`,
manifest `3987798267bf528ddbafa5b8596ab5acc34d84ff7e38d837e1fdae8163d043cf`,
passes 15 SQLite focused tests in 4.155 seconds and three PostgreSQL native
cases in 5.171 seconds (`/private/tmp/brane-pg-record-set-tk08n8fq`). These cover
missing/foreign rows, tombstones, historical positions, original-owner mutation
rollback, foreign connections, wrong requests, typed fallback and native hashed
coordinate corruption. Native3 gates remain distinct and pending.

Actual generic SQLite callback testing then identified a compatibility issue:
that existing owner deliberately has no trustworthy transaction identity.
The corrected pre-acquisition branch preserves its original fresh scalar
getters, without caching, accepting a failed guard or opening another phase.
Only admitted observations use the new batch path. This separate correction is
`/private/tmp/brane-record-set-compatible-7rd9sxps`, manifest
`d683a740b0c5823c52926b1951e51b2c9de82223a012530cbb9f668b4d95e44a`;
its focused generic/owned regression passes in 1.155 seconds. The complete
caller composition, native materialization gates and ordinary routing remain
open. This is focused R&D evidence, not completion or release qualification.

The subsequent shared candidate is
`/private/tmp/brane-record-shared-final-iup60r5g`, manifest
`0a7e8c64088003831cb190c7d5d504efe0cc371954cd4afd41c6c616005b06f9`
(8,261 files verified unchanged). It passes 21 focused SQLite tests in 16.407
seconds, including the actual installed index/query, replacement/tombstone,
foreign-history and committed source-change-after-capture cases. The last case
withholds model dispatch after the original snapshot has physically closed.
Review also found that the private native3 semantic-page route could hide a
corrupt selected storage key by refetching its coordinates. The final candidate
checks that original key before refetch and preserves the original scalar
behavior for unbound Core stores. A bounded counterexample fails on the prior
candidate for all three native adapters and passes with the correction; this is
a decoder/selection proof, not a live native database gate. Neither correction
adds SQL to the valid private batch path. The combined caller measurement and
native application gates still remain separate from this source freeze.

Independent caller review then required the batch helper to compare each
returned current-row coordinate with its original requested coordinate before
deriving set evidence. A valid record B returned for requested A reproduced the
gap; the corrected helper rejects it. The explicit derivative
`/private/tmp/brane-record-shared-guard-j0f0o4x1`, manifest
`203fd052a98e352d71eec890f746ff2d57987d8684e0d9e5714cab4d9dba8cbb`,
adds this pure check and its regression, with no native query change. Four
focused tests pass in 9.077 seconds, including real index/query and source/grant
changes after capture. The grant test verifies the committed revoked grant in
a fresh owner before asserting that embedding was withheld. All 8,261 source
files remain unchanged after testing.

### Core record combined snapshot/index/query candidate

The measured composition is `/private/tmp/brane-record-combined-3s3uvnni`,
manifest `2cf9debeee97cdd0be8b5689606afbc31d63d78bdfbe8f7a9a8efbfd80cb549b`
(8,265 unchanged files). It combines the completed query owner with the shared
record acquisition and guarded call-local record/ownership selectors. Its 37
changed files exactly match the declared overlay; the common fact reader is
unchanged except for the new ownership-set function. The matched control is
`/private/tmp/brane-record-callers-control-z5c_ygm5` (`572dac88`); earlier b2df
query totals are a different source coordinate.

| Actual action | Control: 1 / 32 records | Combined: 1 / 32 records |
|---|---:|---:|
| Global semantic snapshot | 38 / 937 | 31 / 32 |
| Whole index reconcile and worker | 1,079 / 5,202 | 1,066 / 1,067 |
| First HTTP query | 794 / 1,538 | 754 / 754 |
| Warm HTTP query | 760 / 1,504 | 720 / 720 |

The single added indexing SELECT is in the bounded canonical event acquisition
(`page_graph.events` through `PageNative.by_ids`); there is no remaining
per-record call slope in these measured workflows. Both cardinalities retain
the five worker states, actual embedding dispatch, all record/vector results,
20 indexing commits, 12 execute-many batches and the four canonical query facts.
All 16 physical handles close, peak live handles remain five, and final live
handles are zero. Eight composed focused tests pass in 21.464 seconds.

The declared changed files and their 26 containing directories pass the physical
1,000-line, 15-entry and mixed-content checks without exceptions. Two public
startup package admission tests pass in 19.340 seconds with exact API digest
`180c87ea8e459e525cadf6c3e5ff3d0227b0ddbaa4edc8efd59ef32e71803c34`.
They admit the current personal/managed contract and reject stale API,
dependency and artifact identities before importing package code. Ordinary CLI
children use the frozen source directory. A prior mixed-cwd attempt is preserved
and excluded from this frozen proof. This API result is specific to this source;
later port changes require the final ordinary-source check after they settle.

Native installed-workflow evidence uses the product-identical derivative
`/private/tmp/brane-record-combined-native-q9fi_ddy`, manifest
`c50a636a88e217042bf6f819204cfb453dc81075ec4ea5bdb392990d325b1620`.
Its only change expands the existing source-release test to verify global
semantic limits one/257, per-plugin order and exact count with two canonical
records before the release fault. That changed SQLite test passes in 2.730
seconds. The native two-case workflow gate and ordinary routing remain pending;
the completed lower-level primitive gates do not substitute for it.

The first PostgreSQL attempt stopped before the action because the native test
class lacked the existing record-schema preparation alias. The corrected
test-only derivative uses the established native restore/namespace fixtures and
selects their initialized identity, history and revision before mounting the
consumer. It verifies the same pins on the physical owner and admitted session;
it does not adopt a revision during a product read. Product bytes remain identical
to the measured `2cf9debe` source. The corrected source is
`/private/tmp/brane-record-native-fixture-e1jj0m7z`, manifest
`c4b8efa1cb6a29e68dff1780165a566c9211d14f33182d55caa8a48788b5f148`.
Its actual SQLite two-case workflow passes in 5.825 seconds and PostgreSQL in
12.479 seconds, with all 8,265 source files unchanged. PostgreSQL evidence is
`/private/tmp/brane-pg-record-selected-final-16t8yjwu`. MySQL then passes the same
two cases in 38.097 seconds and Oracle in 161.091 seconds, using
`/private/tmp/brane-record-workflow-native-jy8t4m7a`; source, plugin inputs and
isolated worker origins verify, and both disposable containers are independently
absent afterward. SQL Server's installed workflow remains queued on the same
corrected fixture. Its separate corrected record-set primitive three-case gate
passes in 188.49 seconds on exact `0a7e8c64`, with 8,261 source files verified
after execution and no temporary entries:
`/private/tmp/brane-stage2-sqlserver-capture-bdv5vjv3/evidence/record_set-native-result.json`.
This completes the primitive assertions on all five adapters; ordinary record
activation still awaits the SQL Server installed-workflow gate.

After the shared writer-observation public contract settled, the ordinary
startup API checks pass once in 20.334 seconds: current personal/managed package
lifecycle and API/dependency/artifact mismatch rejection before package code.
Evidence is `/private/tmp/brane-final-storage-api-17b9iaib`, source manifest
`68f0924bee2304ae53fe392b3a14e4e6058278b5a94893c8ee89fa38346049d2`,
API digest `bad476d4aee0d88954093a3867802d81f2b2a2e2f0f3c6e3ee98964c804cd3c3`.
All 7,895 frozen files remain unchanged, and all 615 ordinary kernel/plugin API
files still match after execution. CLI children use the frozen interpreter and
working directory. Subsequent app/DAL-only routing does not change this API
proof; no package repin, compatibility-lock generation or release build occurs.
A subsequently approved MCP parent/turn reader changes the public contract
again. The `bad476d4` result remains valid for its captured API; the final
current/stale check awaits that additional port's completion.

### Admitted record read cleanup

The admitted record-read owner has a separate later cleanup correction. Its
optional native receipt is checked after the provider exits; a false receipt
withholds the page/read result as unavailable, while an original body exception
is preserved. Three product lines add no SQL. The portable case first verifies
clean release, then false release and original-body-error behavior. It passes
on frozen SQLite in 0.918 seconds:
`/private/tmp/brane-record-read-cleanup-b82o3zzn`, manifest
`7ea7373788a1f0a38373cbbe3dc070ba20ebc24ec738f0260d2c819168874ea3`,
8,269 unchanged files, derived from completed `ddaa1dbf` with only the ordinary
record command route and this pure read guard/test. PostgreSQL passes the exact
case in 1.611 seconds on the same source, with all 8,269 files unchanged:
`/private/tmp/brane-pg-record-read-cleanup-n86plj_d/native-tests.log`. This case
injects a false receipt through a wrapper after native release; it proves the
caller withholds its result, not a native driver-close failure. Other native
followups are queued separately; the earlier all-five record command proof is
preserved.


### Memory audit and embedding raw-fact followup — 2026-11-01

The bounded review of final facet source 5601 found two further SELECT duplicates
within existing owners: the outcome writer reread an intent also present in its
canonical operation-facts batch, and embedding runtime/metadata observers fetched
the same original cursor row within one read phase. The former now reuses the
batch's exact Event through the unchanged validator. The latter uses only existing
`read_observed_record` for the raw four-field cursor row on all five adapters;
expected cursor validation and distinct suffix queries remain. There is no new
cache/port or reuse across phases, writes or callbacks.

Actual installed Memory measurement, derived from test-corrected ca0a1759, is
**Observe: 491 → 489 execute calls plus 3 batches, 200 → 198 SELECTs;
both Recall runs: 233 → 231 execute calls, 109 → 107 SELECTs**.
Commits remain 13/5; all 11 handles close, peak 6, zero live and no observer errors.
Measured source `e7c60e3ea54e275408e326c8dd2ede4f63e44ab88f37fd723ed620507656fd08`
at `/private/tmp/brane-memory-small-owners-6717zgh9` and its plugin remain unchanged.
The remaining audit owner uses 34 calls per operation, the embedding child 66,
and model-options callback brackets 20. Their exact boundary/statement reasons are recorded in
`residual-review.md`; no further safe same-boundary omission was established by
this scoped pass. This does not claim the whole system has reached a minimum.

Inspection also found optional physical-cleanup results not consumed by three
reader owners and the authority writer. Final derivative
`aa44bc519c15811d65ec3b36684ce98702908a67da996ff4a8fd5a6fca38a03d`
at `/private/tmp/brane-memory-owner-guards-final-b6qz62hx` adds zero-SQL-change
checks after provider exit: permission read, exact scoped-authority snapshot,
standalone embedding grant read, and runtime authority transaction. Read results
are withheld; acknowledged writer commit with false cleanup remains
TransactionOutcomeUnknownError without retry. Borrowed embedding sessions remain
the enclosing owner's responsibility, and existing body exceptions survive.
The bounded permissions/storage.py and kernel scoped-grants entrypoint audit is
complete; kernel helpers own no physical provider factory.

Eighteen focused Memory/owner tests and 24 existing preparation/native-poison cases
passed. The final portable guard test proves all three reads and an actual
committed canonical event followed by false writer release; it passes in 0.396s.
PostgreSQL's earlier exact e7 two-case proof passed in 1.563s. The final aa44 guard
case passed in 1.077s with 8,251 source files unchanged:
`/private/tmp/brane-pg-memory-owner-guards-zprrxisw/native-tests.log`.
Native3 followups remain separate pending evidence. This is focused R&D, not qualification.

The preceding facet composition is now on the ordinary path: eight exact files
(five product, three tests) were activated from product `5601bba6` and test
derivative `b916982d`, after all five installed-workflow gates passed. Provenance
is `/private/tmp/brane-memory-facet-activation/activation.json`. The first focused
42-test run had 41 passes and one stale test hook: it patched a configuration
reader removed from the old facade. The test now patches the real lifecycle
configuration reader and still asserts that foreign-session rejection occurs
before that read. The exact test passes (1.158s), the related 42 tests pass
(42.494s), and scoped Ruff passes. `focused.log` preserves the original error;
`test-hook.patch` and the two followup logs record this test-only correction.
This activation does not retroactively change the source coordinates or scope
of the earlier 489/231 measurement.

### Actual Context compaction, prior-summary reuse and history growth

The real Agent context fixture now has fixture-excluded Python-call measurements
for five sequential public turns, using its registered deterministic local
compactor and model provider. The unchanged two-turn test first passed on the
base source (13.604s) and on the statically activated private candidate (11.258s).
The subsequent five-turn measurement completed within its 300-second watchdog.
Turn four only seeds the larger history and is excluded from action counts.
Preparation/consent and public turn execution are separate, additive windows:

| Prior completed turns | Preparation execute | Turn execute | Total execute | Total batches |
| --- | ---: | ---: | ---: | ---: |
| 0 | 1,492 | 1,922 | 3,414 | 39 |
| 1 | 1,656 | 3,423 | 5,079 | 53 |
| 2 | 2,001 | 3,931 | 5,932 | 63 |
| 4 | 2,691 | 4,809 | 7,500 | 79 |

The first turn publishes no summary. Each later turn invokes the actual summary
model once, records its completed child invocation, publishes one summary and
uses that exact published generation. Turns three through five retain a prior
summary's canonical parent lineage: four and eight original source units become
three compactor input units (prior summary plus the newly completed user/assistant
pair). This is prior-summary reuse with a new summary effect for appended input,
not a claim that an entire generation is reused without a new effect. Each turn
has one model Move and one main-model request. No prepared context or summary is
injected by the meter.

SQL growth remains substantial despite bounded compactor input. Between one and
four prior turns, summary publication grows **453 → 1,301 execute**, reusable
history inspection **73 → 476**, and preparation **1,656 → 2,691**. Preparation's
additional 1,035 calls include repeated historical event/graph checks and reverse
relation-uniqueness reads. Publication repeatedly reads the same current-turn
authority (120 → 360 calls attributed to its getter), raw ownership and source
links while validating increasing lineage. These are measured remaining owner
workloads; this entry does not classify all their reads as removable or authorize
skipping source validation. The concrete next boundaries are existing history
materialization and Context publication/readback. Preparation still commits eight
times and execution sixteen times on each noninitial turn; execute counts are
not transaction counts.

The same immutable source also passes the original actual multi-Move and
cancellation scenarios. The model–tool–model workflow executes three Moves, two
main-model requests, one completed summary child and one retained tool source,
without replaying the tool. Its preparation is **1,492 execute + 11 batches**;
execution is **5,296 execute + 60 batches** (4,156 SELECT). The original
cancellation interleaving returns cancelled after **1,085 execution calls**
(842 SELECT), with the same preparation and no main-model/summary dispatch or
published generation. These are distinct complete workflows, not deltas against
the earlier one-Move fixture.

Evidence is `/private/tmp/brane-context-history-clqhiy7m`, source manifest
`f46f6bbef50d03bec5784be358d165f0b2d78af796a2efa578f2d4798e5607ea`;
all 8,271 files were verified unchanged after all three measurements. The
`measured`, `multimove` and `cancellation` directories contain exact runners,
execution calls, phase summaries and imported-source hashes; `attribution.json`
records the growth callsites. All meters are valid with no observer errors.
Each mounted worker imports that frozen source and attempts zero SQLite opens.
All handles close: 66/66 across the history exercise, 60/60 for multi-Move and
57/57 for cancellation, with zero remaining live handles.

This is a private combined candidate, not ordinary-route or all-database
qualification. `private-activations.json` explicitly records static activation
of the existing model-start/currentness, Context currentness, empty retention,
typed ownership, Profile read, preparation-head and personal-inventory candidates
over the final native-intent source. Native intent and terminal candidates remain
off. Authority callback identities are unchanged by activation; only composition,
publication, effects and owner contexts are instrumented. No product source was
changed for this measurement, and no latency improvement is claimed.

### Selected HTTP connection lifecycle, excluding fixtures

The existing selected connection HTTP contract was run as a measured scenario
with the production selected owner's pooled conversation provider injected before
HTTP service construction. Fixture plugin activation, selected-store startup,
canonical verification and cleanup are excluded. No external provider request is
made; the registered connection declaration, HTTP commands, policy/idempotency
owners and canonical connection events are real.

| Operation | Python execute | SELECT | PRAGMA | Commits |
| --- | ---: | ---: | ---: | ---: |
| Create | 51 | 13 | 21 | 3 |
| Exact create retry | 17 | 4 | 7 | 1 |
| Update | 56 | 16 | 23 | 3 |
| Set global default | 51 | 13 | 21 | 3 |
| List with default | 20 | 10 | 2 | 0 |
| Disable | 51 | 13 | 21 | 3 |
| Delete | 79 | 22 | 30 | 4 |

All action windows open **zero new physical connections**. Including startup and
independent fixture verification, nine handles open and close, peak three and
zero remain live. The meter has no observer errors, and all 8,259 source files
remain unchanged. Canonical verification finds the expected five connection
events and deleted final record; the exact retry reports duplicate completion.

Three mutation commits are separate idempotency reservation, the connection
command and receipt completion. Delete additionally checks/settles OAuth custody
before tombstoning and preserves secret-cleanup custody. The measured synthetic
connection has no stored secret; this does not measure actual vault deletion.
The generic callback-bearing command boundaries remain intact. The principal
remaining overhead is native transaction/settings validation rather than hundreds
of repeated connection-table reads. This bounded lifecycle is measured/preserved;
no further connection-command rewrite is inferred from these totals. The one-type
list is not a many-plugin catalog scaling proof.

Evidence: `/private/tmp/brane-connection-lifecycle-measure-bb64xhqd/pooled` contains
`execution.json`, `summary.json`, `attribution.json` and the exact runner. It uses
frozen source `b2df48422c9f7a2a3b7b1a56decf85eca4b61fd114fb039cc05ca404a1b535d3`.
An earlier unpooled test-provider control is preserved in the parent directory;
its 30 handles and additional PRAGMAs are **not** the production pooled budget.
This is focused SQLite R&D evidence, not a new all-engine functional qualification.

### Non-refresh OAuth lifecycle and SQLite replay eligibility — 2026-11-01

The exact selected pooled HTTP sign-in/disconnect workflow now has a complete
measurement at `/private/tmp/brane-connection-lifecycle-measure-bb64xhqd/oauth-validated`,
on unchanged `b2df4842`. Selection/open/resource discovery/issuer discovery/approval/
browser launch/callback/retry/status/disconnect execute counts are respectively
129/125/161/162/43/177/451/20/12/688; remount is a separate 45-call window.
Canonical verification proves ready publication, callback idempotency, disconnected
lifecycle, retired binding/pointer and complete credential deletion custody. Local
disconnect leaves historical scoped-grant rows intact; they are not independently
sufficient for current credential use. The earlier harness assertion that those
rows must disappear is preserved as failed evidence in the adjacent `oauth` directory.

Disconnect's 530 SELECTs include 333 graph/participant/adjacency reads, 72 effect
reservation uniqueness reads, 29 original operation reservations, 27 connection
identity reads, 18 full-history reads, 18 connection-creation parents, 25 storage
admissions and eight projection/idle reads. Four vault currentness boundaries
remain separate. Full custody inventory must not be replaced by the bounded
ordinary resource dependency closure.

Inspection found SQLite's ordinary-journal eligibility still required field
layouts preceding `_projection` and EventStore's `_transactions=None`. It therefore
disabled existing reuse even inside pristine `coherent_reads`. The correction
accepts the exact current layout only with the existing `ordinary_projection`
validator; no new cache or authority reuse is introduced. The native adapters
already apply the equivalent projection validator. A real ordinary-store test
fails before and passes after; five selected-store tests pass, covering reuse,
foreign/custom/active projection owners, raw graph mutation, rolled-back savepoints
and schema changes. Scoped Ruff passes. Three additional legacy memo tests retain
stale snapshot/current-facts or clone-internal assertions; their failures are
preserved separately, not reported as passes.

The byte-identical validated lifecycle runner on the declared two-file derivative
`88a03a19285271ace74b24ba139e87898208a0b411457ad95cb3e8f6728e422e`
at `/private/tmp/brane-disconnect-memo-fixed-lm9wuxab` is valid: disconnect
**688 → 665 execute, 530 → 507 SELECT**, unchanged four batches and nine commits.
Callback changes 451→450, retry 20→17, and issuer discovery 162→163 because of
fresh dependency renewal; other actions are unchanged. Nine handles open and
close, peak three, zero live; no observer errors or source changes. The original
failure, bounded patch, provenance and phase attribution remain available.
This small correction does not close the substantial remaining full-inventory
lifecycle replay cost, and it is not new all-engine physical-count evidence.

### Plugin lifecycle and exact construction coverage

Two additional existing interfaces were measured on frozen source `b2df4842…`,
with fixture creation, activation prerequisites, canonical assertions and cleanup
excluded. The plugin HTTP services receive the selected pooled provider before
construction. The data-only fixture declaration follows ordinary install,
enable, activate and disable commands; this does not claim runtime loading of
its inert declared entrypoint.

| Operation | Python execute | SELECT | Commits |
| --- | ---: | ---: | ---: |
| Plugin catalog, each lifecycle stage | 9 | 4 | 0 |
| Install | 41 | 17 | 1 |
| Enable | 33 | 15 | 1 |
| Activate | 45 | 20 | 1 |
| Disable | 33 | 15 | 1 |
| Exact construction, two operator ordinals | 0 | 0 | 0 |
| Exact construction, 32 operator ordinals | 0 | 0 | 0 |

The first install opens one pooled writer transport; subsequent lifecycle actions
open none. Canonical inspection verifies exactly the four expected plugin events.
Activation remains its existing maintenance-owned process. These measurements do
not justify merging distinct lifecycle transitions or removing their receipts.

Construction uses the existing plugin-authored exact-subject operation, with a
mounted real fixture metadata operator and the normal request/contract/admission
path. Both outputs are released; the provider executes exactly two and then 32
ordinals, while the durable snapshot is unchanged. Both action windows have zero
native DB calls and zero opens. Its already admitted runtime/subject custody is
therefore preserved without a new persistence abstraction; this is not an Agent
response-construction production/recovery measurement.

The combined meter is valid with no observer errors, all 8,259 source files
unchanged, and all 52 fixture/action handles closed (peak two, zero remaining).
Evidence and exact runner are in
`/private/tmp/brane-connection-lifecycle-measure-bb64xhqd/plugin-construction`.
Construction's zero-call windows are present in `execution.json.windows`; they
produce no entries in the per-call statement list. This is focused SQLite R&D,
not release qualification or an all-engine timing claim.

### Bounded canonical history and Context graph acquisition — 2026-11-01

A private candidate batches exact relation matches/windows and canonical Event
IDs inside the existing history and Context owners. Results retain selector
alignment, missing entries, complete ordered participants, earliest matching
relation and the extra contradictory row. The caller still owns its original
snapshot or writer. Evidence is acquired separately on each side of content or
provider callbacks; this adds no cache, connection owner or authority decision.
Native statement chunks bound translated parameter occurrences without imposing
a new total history or participant limit. An oversized selector pages exact
indexed candidates in the same snapshot and applies the original complete match.

The first query was rejected before promotion: its correlated target predicate
scanned unrelated relation kinds, reaching 170,200 SQLite VM steps at 10,000
unrelated rows. A separate compile counterexample exceeded SQL Server's parameter
limit because repeated placeholders were not charged. Both findings remain in
`/private/tmp/brane-graph-set-query-plan-review.json` and
`/private/tmp/brane-graph-set-bind-counterexample.json`. The corrected query starts
from the indexed participant target; measured work is 400 VM steps with both zero
and 10,000 unrelated relations. The previously failing 16 × 32-participant case
is split into at most 693 actual bindings per statement. A 230-participant match
and 1,001-type window retain exact results through the bounded fallback.

The same real five-turn workflow above was rerun with the corrected candidate.
Turn four remains an excluded history seed; preparation/consent and execution
are separate additive windows. Actual nonempty compaction, prior-summary lineage,
registered model dispatch, canonical publication and final release are asserted.

| Prior completed turns | Preparation before → candidate | Execution before → candidate | Additive total before → candidate |
| ---: | ---: | ---: | ---: |
| 0 | 1,492 → 1,478 | 1,922 → 1,922 | 3,414 → 3,400 |
| 1 | 1,656 → 1,442 | 3,423 → 3,344 | 5,079 → 4,786 |
| 2 | 2,001 → 1,587 | 3,931 → 3,781 | 5,932 → 5,368 |
| 4 | 2,691 → 1,877 | 4,809 → 4,501 | 7,500 → 6,378 |

These are Python `execute` calls including transaction controls. Batches and
commits are unchanged: later preparation has nine batches/eight commits, and
later execution has 16 commits with 44/54/70 batches at one/two/four prior turns.
The preparation slope falls from 345 to 145 calls per added prior turn. All
five turns complete, all 66 handles close, peak live remains 13, no handle remains
live, and isolated Agent workers make zero database opens. The meter has no
observer errors. This instrumented run is not a latency claim.

Evidence is `/private/tmp/brane-history-graph-corrected-k5jaa660`: `comparison.json`,
`candidate/execution.json`, `candidate/summary.json`, source/import manifests and
explicit overlays. All 8,273 files remain unchanged. Inactive contract source is
`73b0916c48af16fdc6298a6c452f13d30e2293a8110d8dc2750403b074ada85f`;
private three-route activation is
`a0de85e63632fb23682eb41f93949cd3bc171ccc848d117bcd7252960ff456c6`.
The preserved point control at
`/private/tmp/brane-history-graph-sets-ec9s8v0o/control` reproduces the earlier
counts. Corrective overlays change only the otherwise-unused batch path, its
imports, contract documentation and tests; the ordinary point action path is
unchanged. The earlier rejected candidate's measurements remain evidence, not
eligible implementation proof.

Focused corrected SQLite six cases pass (5.114 s); corrected PostgreSQL five
cases pass (4.857 s), including wide selectors, contradiction/ordering and fresh
evidence after a source callback. MySQL, Oracle and SQL Server followups remain
pending; ordinary application routes remain inactive. Existing actual two-turn
compaction, publication revocation and four history-coverage cases also pass.
This is focused R&D evidence, not release qualification.

The remaining cost is not closed: at four prior turns Context publication still
uses 1,187 executes, reusable-history validation 414 and Context preparation
1,250. Repeated current-turn source authority and canonical publication work
remain separate measured owners; the reduction above does not justify removing
fresh callback guards or declaring the growing-history workflow complete.


### Scheduled destination admission: complete workflow, bounded observer scope

The real scheduled MCP consent fixture now installs/selects its actual context
compactor before Profile grants are captured, closes its fixture-owned Agent
session service, and uses the saved routing Profile returned by the existing
fixture helper. The previous router stub omitted the preparation timeout; the
safe diagnostic established `AttributeError.preparation_timeout_seconds`.
No product deadline or context/consent guard changed. The corrected actual
routed test passes (18.669s); the unrouted and update/pause variants passed in
the earlier three-case run, whose routed failure is preserved.

The immutable `b2df4842…` selected scheduler measurement uses those declared
fixture corrections and passes the complete unattended consent/one-durable-turn
workflow. `/private/tmp/brane-connection-lifecycle-measure-bb64xhqd/scheduler-thread-driver`
contains the exact runner, source hash, calls, parity and summary. Initialization
executes36 statements; synchronous dispatch executes262 plus4 batches, and its
nested acceptance executes68:366 executions overall,4 commits. Acceptance is
an exclusive window and must not be added twice to an inclusive dispatch total.
The submitted SELECT/WITH counts are29/4,171/36,49/7 respectively; WITH is a
submission verb, not an inferred read or transaction. Physical opens are not
instrumented in this capture.

Only the synchronous ScheduledExecution owner thread is profiled during each
explicit window. Setup, polling, assertions and downstream asynchronous Agent
execution are excluded. This is destination admission evidence, not a whole
Agent Run count. The observer matches NativeCallMeter on a real SQLite fixture:
11 executes,1 batch,1 script, explicit commit/rollback, one excluded fixture
execute, native callback reentry, a trigger, failed SQL and a leased handle.
No SQL values or parameters are retained. Source hashes remain unchanged and
observer errors are empty. Earlier global-profiler attempts slowed asynchronous
settlement past the existing deadline; those failed captures remain visible and
are not accepted performance measurements. This narrower observer required no
product change or deadline increase.

Focused commands: `.venv/bin/python -B -m unittest
 tests.integration.agents.pending_inputs.test_scheduled_approval.ScheduledApprovalTests.test_routed_occurrence_links_acceptance_atomically_and_preserves_mcp_consent`
passed1; scoped Ruff over both modified fixture files and the shared connection
owner passed. These are focused R&D results, not release qualification.

### Shared-pool dependent confirmation reservation — 2026-11-01

A four-route run without the SQL observer reproduced two failed dependent
confirmations: standalone preparation readers consumed the reserved confirmation
slot and waiter while two ordinary root chains were active. Preserved diagnostic:
`/private/tmp/brane-route-reservations-no-meter-3ppl7w4k/report.json`. This was a
capacity-allocation defect, not an authority denial or a reason to increase the
physical pool.

The shared DAL owner now puts a confirmation request with no live same-owner
parent in the ordinary two-root/eighteen-outstanding FIFO. It remains read-only
and cannot borrow recursively. A genuine confirmation of an active root or its
nested reader retains the independent reserved slot and bounded waiter. The
five-transport cap, native witnesses, cleanup and exact binding remain unchanged.

Focused 148 pool/adapter tests pass in 5.725 s, including two roots plus two
nested readers, an already queued standalone reader and two completing dependent
confirmations at peak five transports. FIFO, timeout, nonblocking admission,
shutdown, stale/cross-thread context, opener failure and correct-slot release
are covered. The real SQLite eighteen-request fixture still drains sixteen
queued requests and verifies eight canonical writes. Ruff and diff checks pass.
Evidence: `/private/tmp/brane-pool-role-focused-tests.log`; stale pre-correction
fixture expectations and one mistaken nonexistent test-module selector remain
separately recorded. This is focused R&D, not release qualification.


### Shared connection reservation correction and external connection read

A four-provider actual query exposed a shared-pool reservation error: standalone
preparation readers consumed the single confirmation slot and its one waiter,
while two live root chains needed fresh confirmation to finish. Without SQL
instrumentation, the original query returned only two of four targets. The safe
reservation trace records queue-full at two roots, one active confirmation and
one waiting confirmation; neither a SQL timeout nor ANN failure caused it.

The common ConnectionOwner now puts a standalone confirmation reader in the
ordinary root FIFO (18 outstanding). It stays read-only and cannot borrow
recursively. Only a reader inside an existing live root/nested chain uses the
reserved confirmation lane. The five-transport limit, native settings, snapshot
and authority witnesses are unchanged for all adapters. Focused148 tests pass
(5.725s), including two roots/two nested reads, queued standalone work and both
fresh confirmations, stale/foreign-thread context, failure and actual SQLite
burst custody. Tests now place dependent confirmations inside actual parents.

Exact d5 plus the one common-owner file is frozen as `d186ff0b…` at
`/private/tmp/brane-query-pool-corrected-z_itdj4n`. Cold and warm four-provider
queries both return all four exact targets and four successful durable outcomes.
The full warm measurement is3,047 execute/1,776 SELECT,24 total commits (including
model/capability facts beyond the16 query facts),69 handles all closed,peak5 and
no observer errors. This is the first valid four-provider budget; the earlier
partial results are failures, not a cheaper comparison.

Separately, `bind_relevance_connection` now uses the existing admitted source
read owner for initial identity capture and each later exact connection/default
validation. Each authority callback stays outside that lease; vault/RPC checks
remain separate and fresh. Nine actual external-query behavior/adversary cases
pass on `brane-query-external-owner-sm7s6wwx`; two ordinary-worktree cases pass
(5.593s) with the frozen plugin fixture explicitly supplied. The initial ordinary
run skipped both because that fixture root was absent; it is not passing proof.
The test fixture now delegates its already-existing record-schema preparation
helper correctly.

On exact d5 plus only connection_authority.py, cold/warm execute counts fall
1,369/1,335 to1,153/1,119; warm SELECT falls873→705. Warm12 commits, three controlled
RPCs, three vault reads and exact audit records are unchanged. All14 handles
close. The source-read helper is AST-identical to the independently reviewed
query candidate and is now ordinary; activation hashes and focused logs are in
that capture's activation.json. This app composition adds no SQL/native contract;
it relies on the existing all-five admitted owner. Native physical costs are
not inferred from these SQLite numbers. Remaining standalone query-grant owner
repetition is being handled separately, and is not included in these totals.

### Context reuse/readback uses the existing admitted read owner — 2026-11-01

`reusable_context` and generation readback now share the selected provider's
existing admitted-read composition. The same history/identity pin and every
source/ownership predicate remain; callbacks stay inside their original coherent
read and no raw facts survive it. Physical cleanup must finish before return;
an optional false cleanup receipt withholds the result. Publication writers are
unchanged. This is application composition over the already proved five-adapter
read owner, with no new SQL, public port or retention mechanism.

A declared two-product-file derivative of the corrected graph candidate reran
the actual five-turn workflow. Preparation is unchanged. Execution at zero/one/
two/four prior turns changes 1,922/3,344/3,781/4,501 to
**1,922/3,308/3,667/4,267**. The entire delta is the reusable-history phase:
72→36, 210→96 and 414→180. At four prior turns the additive total is
**6,378→6,144**, with the same 16 execution commits, 70 execution batches, actual
summary call, prior-summary lineage and released generation. All 66 handles
close, peak live remains 13, none remain live, and workers open no DB handles.
There are no observer errors. This is not a latency claim.

The immutable evidence is `/private/tmp/brane-context-read-owner-ra405qfs`,
manifest `bc2ea0709832882c1c93e4a738587328543e957eca4838d17c5a071421ba5d22`;
all 8,273 files remain unchanged. `comparison.json` compares the preceding
`a0de85e6…` candidate, and `overlays.json` declares the two product and two test
files. These cumulative numbers include private graph activation; they are not
claimed as a final ordinary-route budget. Only the read-owner composition is
activated in the worktree; graph set routing retains its separate native gate.

The frozen preflight passes five cases (13.582 s), including actual two-turn
compaction, lineage/source removal, foreign owner, exact selected storage identity
and false physical cleanup for both read owners. Seven additional existing
corruption/duplicate-start/null-binding/paging cases pass (2.661 s), and actual
late grant revocation still withholds publication. The coherence test now checks
that initial ownership, every source callback and summary read use the same
session, rather than coupling the assertion to the old provider entrypoint.


### Standalone query grant observations use the same closed acquisition

The external trace contained24 fresh grant checks:10 used the existing fixed
reader at one execute each, while14 called the generic standalone owner at25
each. `query_grant_revision` now selects that same fixed reader when its original
history and private principal are fully pinned; explicit-session callers remain
on their supplied session. Unpinned compatibility is selected before acquisition,
never after a denial or failed read. A fresh one-use logical scope fences each
standalone observation. No permission result is retained across calls.

Adversarial review also identified and fixed a return-time owner-substitution
gap in the existing fixed reader: provider, history and principal are checked
again after decoding the returned facts. A changed owner withholds the result
and poisons an active worker scope. Three substitution cases and revoke/regrant,
thread/reentry and false-cleanup coverage pass.

The coherent source `3195db81…` at
`/private/tmp/brane-query-external-grants-th0l7d6b` includes the prior connection
owner correction plus these exact methods. Seven authority tests and nine
external behavior/adversary tests pass; four ordinary active-route tests pass
(10.903s), scoped Ruff and diff checks pass. The activation manifest records
method AST parity and a test-only explicit loop-variable binding correction.

Cold/warm external queries measure817/783 execute (baseline1,369/1,335), with
warm467 SELECT. All24 grant checks are now separately fresh one-execute
observations. Warm12 commits, three controlled remote requests, three vault
reads, all12 durable query facts,14 closed handles and zero live handles are
unchanged. The complete remaining phase table is in query-attribution.json;
these counts are not a native-engine or network-roundtrip budget. The change
uses the existing all-five fixed authority contract and adds no SQL shape.

### Complete OAuth disconnect history uses bounded graph and dependency reads

The pooled HTTP sign-in/disconnect scenario exposed repeated complete journal
reconstruction, separately from the previously optimized token-refresh route.
The shared replay/audit owner now reads the complete canonical history with
bounded graph and dependency batches. It retains every custody generation,
foreign effect-collision checks, historical grants and connection identity
checks. Physical chunks have limits; the logical inventory has no total-history
cap and does not revert to point queries for healthy large histories. A repair
invalidates the entire raw graph batch before its first mutation and resumes
ordinary native validation. Custom store implementations retain their original
path.

The exact original pooled workflow, with fixture activity excluded, measured
disconnect **688 execute / 530 SELECT → 366 / 208**, with four executemany and
nine commits unchanged. The intermediate SQLite memo correction measured
665 / 507. The same final full workflow measures selection123, ceremony-open123,
resource metadata161, issuer metadata162, approval43, browser launch177,
callback447, callback retry17 and status12 execute; runtime remount45 is a
separate window. All nine physical handles close, peak live is three, none remain
live, and the observer reports no errors. Final canonical assertions retain the
historical scoped-grant row while retiring the credential pointer/binding and
proving deletion of the complete custody inventory.

Completed immutable evidence is
`/private/tmp/brane-oauth-full-journal-po2v91qy`, manifest
`21c460bd4c228d08dcdefb4d1e6e0fec4ab5fdcfc75a97f3fe3b24717a36d465`.
Its runner is byte-identical to the validated pooled baseline; 24 declared source
overlays and `bounded.patch` identify this slice. The prior full-history capture
`5b0e6197…` passed three PostgreSQL native cases (22.544s): foreign effect collision,
cross-chunk full history and actual disconnect followed by connection deletion.
MySQL, Oracle and SQL Server correctness gates are queued against exact5b0e
product plus three test-only native wrappers (`1f23eb6a…`); their outcomes are
not inferred from SQLite counts. Later SQLite prefix-recording and test-only
corrections are separately identified by the final capture.

Focused proof includes caught repair failure, complete foreign touching-relation
inventory, physical chunk boundaries and graph/canonical preservation. A bounded
10,000-unrelated-event SQLite VM/query-plan check confirms the new operation
selector uses the subject index with constant operation work. The combined
three dependency queries use107,987 VM steps versus182,225 for seven former point
queries in that fixture; tiny-fixture fixed overhead is3230 versus2261. Existing
JSON effect/connection selectors still scan their event-type index ranges; no
new broad scan or index is claimed. This is query-shape evidence, not latency
or database-internal ANN accounting.

This does not close the remaining disconnect owner work. The208 reads still
include repeated complete acquisitions within request/reservation/settlement.
The next bounded review is reuse inside the existing private mutation entry,
with independent post-callback evidence retained wherever raw writes through
another connection can commit under READ COMMITTED. The nine writer/commit and
vault boundaries remain distinct; a local native mutation witness is not a
proof against independent committed mutation.

#### Narrow disconnect consolidation and historical custody tail correction

The initial proposal to remove five complete acquisitions was not established
safe. The private candidate removes only the two duplicate append-upgrade audits
in reservation and settlement. Their existing full initial acquisition seeds the
same transaction-owned reducer; callback DTOs are separately detached. The final
complete canonical/graph replay remains and must equal the private reducer. It
does not repair corruption introduced during a callback. Original request,
explicit repair and custom-store paths remain unchanged. MySQL retains its
original REPEATABLE READ visibility; the tests compare the original and candidate
at the same boundary rather than assuming READ COMMITTED behavior.

A new actual disconnect after four refresh rotations exposed an existing bounded
lookup defect on both paths: the canonical tail could refer to historical custody
outside the selected current roots. The correction selects that exact custody
subject through the indexed tail event ID, same authorization and custody event
type. It does not enumerate history or weaken canonical/graph validation. The
staged native closure has a derived upper bound of 33 custody rows (20 owned,
10 prior, current, explicit and tail), with a 34th-row overflow sentinel. Focused
tests cover foreign authorization/type/ID, 33/34 staging boundaries and both actual
original/candidate disconnects with all six custody records and physical chunks 2.

The same pooled HTTP workflow completed valid with the tail correction alone at
`/private/tmp/brane-disconnect-tail-fix-40o2gwcu` (`e62c6d85…`): 366 execute and 208
SELECT. Its separate static candidate at
`/private/tmp/brane-disconnect-tail-measured-isulp3mn` (`966e3d43…`) measured 352/190.
The net 14 reduction is 18 fewer reads minus 4 SQLite original-checkpoint PRAGMAs.
Every other action count is identical; four batches, nine commits and nine
opened/closed handles (peak3, live0) are unchanged. Both sources and the observer
passed validation. These captures precede only the staged 33/34 bound correction,
which is separately frozen with the focused boundary test in `e3f42009…` at
`/private/tmp/brane-disconnect-tail-final-r1irysrn`.

The final complete source, including that derived bound, was then measured again
with the same unchanged pooled runner: `7d2b975a…` at
`/private/tmp/brane-disconnect-final-meter-gpa1am7a` completed valid with 352/190,
four batches and nine commits. Other action counts and all connection counts
match the correction-only baseline exactly; no counts are inferred from the
earlier capture.

The earlier full-history three-case gate passed PostgreSQL and Oracle. MySQL's
first two cases passed; its actual HTTP case initially failed because the test's
global DNS denial also blocked the selected database connection. The preserved
test-only derivative `d43f6f78…` permits only the exact captured database host/port,
requires observed MySQL database resolution, and passed that one failed case.
All other DNS remains denied. SQL Server full-history proof and the final
original/candidate native comparisons remain pending; the two-audit optimization
is not the ordinary worktree route yet.

The final PG comparison passed both multi-version disconnects and the candidate
concurrent-corruption case. The original case initially overasserted that an
append must be attempted: the preserved cause trace shows the original READ
COMMITTED path refuses earlier, in `require_identity → current → _entry → graph`
validation. The corrected test preserves identical rollback, retirement and vault
assertions while the candidate must still exercise its final replay after an
attempted append. SQL Server's older three-case gate completed the actual HTTP
disconnect, but two batching assertions exposed an exact eligibility mismatch:
the runtime supplies `LeaseConnection` while this adapter accepted only its raw
`SQLServerConnection`. The bounded correction admits both exact host-owned
shapes, as Oracle already does; all original store/UOW/graph/projection checks
remain, and custom reader overrides still take their original path. The local
test reproduces the failure before correction and passes afterward. The exact
new derivative is `8909fdda…` at
`/private/tmp/brane-disconnect-proof-final-evwe6m21`; native reproof is pending.

PostgreSQL's corrected original-only case then passed7.355s on `8909fdda…`, with
unchanged source and independently verified fixture cleanup. Together with the
three prior `e3f42009…` passes this closes that four-case scope; no PostgreSQL
product bytes changed between those coordinates. Final MySQL/Oracle four-case
and SQL Server batching2 plus comparison4 packets use the same `8909fdda…` source
and remain queued. Earlier failures and the cause-only trace are retained.


### Focused structure check after fixture ownership changes — 2026-11-01

The expanded model-Move fixture reached 1,004 physical lines. Its existing
optional-attachment contract test now lives with the existing contextual model
input tests in `test_model_move_limits.py`; no behavior or product route changed.
The two source files are 964 and 333 lines, with no new directory entry. The moved
test passes (one test, 2.142s), scoped Ruff passes, and diff whitespace is clean.
Historical investigation commands naming the prior test location remain historical.

The repository structure guard still fails on pre-existing time-expired policy:
five exact mixed metadata layouts and two provenance-bound fixture file exceptions
expired on 2026-10-31. Those files/layout policies were not renewed or reorganized
by this check. The current log is
`/private/tmp/brane-platform-architecture-structure-fix.log`; no newly oversized
model fixture remains. This is focused R&D evidence, not a claim of a clean
repository-wide architecture gate or release qualification.


### Actual CLI permission grant/revoke lifecycle — 2026-11-01

The explicit grant-revoke inventory gap is now measured through ordinary CLI
`main`, with initialized fixture, canonical readback and cleanup excluded. Source
`447340f7d127b404a1579c434b4a19f9f3f1e2e6f4ab63cbbc25898aafaf206e` is unchanged;
there are no product patches, subprocesses or external effects in this capture.

| Action | execute | SELECT | commits |
| --- | ---: | ---: | ---: |
| Grant / repeated grant | 42 / 38 | 17 / 15 | 1 / 1 |
| Revoke / repeated revoke | 40 / 37 | 15 / 14 | 1 / 1 |
| Regrant | 44 | 19 | 1 |
| List / audit | 25 / 26 | 12 / 13 | 0 / 0 |

No batches occur. Each actual CLI command opens/closes three transports while
constructing and closing its selected runtime; this is a cold command owner, not
a warm mounted server call. The whole fixture closes all 32 handles, with a peak
of two and none left live; 21 opens belong to the seven actions and the rest to
setup/readback. Exactly three canonical permission Events survive the lifecycle;
repeats add none. Revoke's 40 calls comprise 15 SELECT, 15 PRAGMA, four BEGIN,
three ROLLBACK, one COMMIT, one UPDATE and one INSERT. The bounded result does not
establish a need for another permission-owner refactor. It also does not establish
40 transactions or a native-engine physical budget.

Detailed statement/site/phase and fixture attribution, outcome checks and runner:
`/private/tmp/brane-cli-permission-cost-rusk2vpv/{execution,summary}.json`,
`report.md`, `run.py`. All accepted windows pass with zero observer errors.


### History and Context graph set reads activated — 2026-11-01

Ordinary history materialization now acquires each selected turn's complete
relation selectors as one bounded set, and Context readback acquires relation
and canonical creation-Event sets inside its original owner. Exact aligned
missing results, ordering, participant multisets, contradiction limits and
source-callback boundaries remain unchanged. Oversized selectors use indexed
bounded paging without imposing a new valid-history limit. No fact crosses a
source callback or later publication write.

The corrected query proof is PostgreSQL5 on `73b0916c…`; MySQL7 on `76d6d494…`
passed 69.778s, and Oracle six semantic cases on `f9250a20…` plus its corrected
accounting case on `76d6d494…` passed. Oracle's original count assertion failed
because it omitted one real native witness execute: the exact diagnostic is
three total calls, two payload queries and one witness. The guard and true total
were retained. SQL Server's four history/Context cases passed on the same product
source; its alignment case passed 37.49s on `4a0fb287…` after only normalizing
Windows path separators in test call-site classification. Original failures and
integer-only diagnostics remain preserved. This closes the five-engine graph
set gate. The separate selected-turn target-query gate also closed: SQL Server's
positive case passed 38.94s on `850a…`, after its test used permitted DELETE to
leave a noncontiguous participant set instead of attempting a guarded key UPDATE.
No native guard or product query changed for either SQL Server fixture correction.

The ordinary routes retain the previously measured history-growth reductions
recorded above; activation does not claim a new measurement. Focused ordinary
public two-turn compaction, late grant revocation, canonical lineage and callback
mutation/rollback tests pass (four tests, 26.836s), plus 11 focused history coverage
and authority tests (0.022s); scoped Ruff passes. An initial module-wide history
test selector unintentionally collected 23 imported Oracle fixtures without
their environment and failed at setup; the four local tests in that invocation
passed. The corrected exact local classes are the 11-test result. No native
fixture failure is relabeled as a product pass.

The newer original-writer Context source-loop observation remains a private
candidate. Its interim 2/4/8-span publication measurement reduced 432/711/1,187
execute calls to 404/549/757, including all four native observations (32 calls).
The final selection/owner-dispatch guards and MySQL actual-isolation evidence
must be frozen and verified before that candidate can be activated; these
interim counts are not ordinary-route results.


### Context publication shares only one original-writer read interval — 2026-11-01

The final private candidate shares the common conversation/turn/Profile proof
only within each actual local-message source loop. Each source still validates
its canonical parent, links, creation Events, body and span. Full original
owner/selection/implementation pins, complete fixed-Core change evidence and the
rollback-sensitive native checkpoint bracket that loop. Every publication write,
deferred-text callback and separate authority callback remains outside it. A
single-source loop, unknown wrapper or substituted validator keeps the original
path; a failed proof denies rather than selecting a fallback.

The existing source observation became `CoreWriterReadObservation` on the
existing transaction port when the actual MCP binding-reader became a second
consumer. It is equality evidence, not permission or a new owner/cache. The
issuer binds the original session, connection, UOW, scope, thread, selected pins
and native isolation. A pristine admitted writer must additionally retain its
exact initial phase/admission witness. Consumers separately prove callback and
non-DB lifetime boundaries. MySQL's session default was insufficient to attest
a prior one-shot transaction override; its writer now explicitly selects the
already-declared REPEATABLE READ immediately before START. Native actual-mode
and selected-pool RU/RC/RR override tests pass, retaining original snapshot
visibility rather than claiming independently fresh reads inside that snapshot.

The matched immutable sources differ only in the static publication route:
`/private/tmp/brane-context-source-loops-fz3yu6eo/control-source`
(`e0f3b9e10661eac11d079284f1b0641a68adc2b8250048c447dd6196d526aa59`)
and `candidate-source`
(`ec2de9e99f0663350e982fcd398f5b9296fc99e79d816f0eebb9fbcd98c35c27`).
All 8,274 files and actual imported-source hashes verify after both runs.

| Prior completed turns / source spans | Preparation execute, unchanged | Turn execute, control → candidate | Publication execute, control → candidate |
| --- | ---: | ---: | ---: |
| 0 / 0 | 1,478 | 1,922 → 1,922 | 122 → 122 |
| 1 / 2 | 1,442 | 3,308 → 3,280 | 432 → 404 |
| 2 / 4 | 1,587 | 3,667 → 3,505 | 711 → 549 |
| 4 / 8 | 1,877 | 4,267 → 3,837 | 1,187 → 757 |

Preparation and execution are additive: the largest measured action is
6,144 → 5,714 calls. Turn four is an excluded real history-seeding turn, producing
the four-prior-turn case; setup, verification and cleanup are also excluded.
The four fresh writer observations cost 32 execute calls per nonempty publication
and are included. The common proof falls from 6/10/18 to four executions across
the three nonempty cases; source-specific validators and both authority callbacks
remain. All commits, batches, inserts, updates and savepoint operations match.
Both runs complete actual nonempty summary inference, exact earlier-summary
reuse, canonical lineage and model-use checks; both close all 66 fixture-wide
handles, with peak 13, zero live and zero worker database opens. Instrumented
whole-fixture times are 216.231s and 204.481s; this is not a latency claim.

Connection windows distinguish product activity from that fixture-wide total.
Both runs open 55 handles during setup and close 48 before the first action.
All four measured preparations open zero handles. The first actual turn opens
one additional physical connection; every later actual turn opens zero. Each
excluded verification calls the fixture's `reopen()`/`select_core_storage`,
opening two handles, closing one, and retaining a separate selected
`SQLiteConnectionOwner` until fixture cleanup. Those five verification owners
account for the growth from eight to thirteen live handles; peak thirteen occurs
only in the final excluded verification. Later action-window absolute peaks
include those already-idle verification handles. The measured actions therefore
open one physical handle in total, not 66. The retained lifecycle data does not
identify the individual owner instances behind the seven setup-live handles, so
no finer allocation is claimed. Exact windows are preserved in each run's
`connection-windows.json`; cleanup closes all thirteen remaining handles.

Frozen preflight passes ten cases (13.849s): the nine SQLite owner/proof cases
plus the actual two-turn compaction workflow. A two-derivation/two-final-unit
case proves four independent loops/eight observations and deferred callbacks
between them. Raw savepoint-write/rollback denial, owner substitution, missing
source, unpinned-revision and custom-validator fallback, changed original phase
and admission, and false custody are covered by focused tests. PostgreSQL's
eight applicable portable cases pass 8.800s on exact `ec2…`, with no skips and
unchanged source. Other native gates remain pending; ordinary publication stays
on the original path. A later one-method protocol-docstring clarification is
preserved separately at `brane-context-writer-contract-v89_z6wd` (`d85eb10f…`),
with identical executable method AST; it does not alter the measured source.

`comparison.json` reconciles both complete raw executions and their imported
source, phase, statement and connection evidence. The older interim capture
`umk0h2ki` is preserved: its reused preflight audit directory incorrectly counted
61 preflight-host opens as worker activity. Process ancestry proved those were
outside the measured run. The final capture uses separate preflight interpreters
and audit directories and directly observes zero worker opens. The remaining
757 publication calls include 256 source-specific reads; their repeated-selector
classification is the next bounded investigation, not presumed necessary cost.

### Selected-runtime native whole Memory budgets — 2026-11-01

The calibrated contents-free observer now measures the complete installed Memory
Observe, remount, repeated Recall and forget workflow on native adapters. Fixture
setup and receipt assertions are excluded. Counts cover the parent process and
its profiled threads; no subprocess or physical-open total is inferred. Driver
commit/rollback methods, SQL control submissions and batches remain separate.

The selected fixture validates the initialized canonical revision with the
existing full adapter validator, captures its original history, and constructs
the same exact provider/connection-owner revision and history pins as selected
composition. This is a test-only correction. The previous MySQL fixture omitted
that pin, so its passing 1,259/760 count remains compatibility-path evidence.

| Completed frozen source | Observe execute | Observe batches | Recall execute, each repetition | Scope |
| --- | ---: | ---: | ---: | --- |
| SQLite `db5a…` | 489 | 3 | 231 | Existing complete actual workflow |
| MySQL `14fa4b46…` | 1,112 | 3 | 697 | 1,012 native +100 local SQLite coordination calls during Observe |
| PostgreSQL `a037b0ab…` | 735 | 3 | 432 | 635 native +100 local SQLite coordination calls during Observe |

MySQL includes the measured reset fold, exact selected fresh-facts single-program
route and shared-pool correction. Native Observe submissions are208 SET,
76 START,376 SELECT,227 SHOW,84 WITH,20 CALL,17 INSERT/UPDATE and4 savepoint
controls. Recall submits153 SET,58 START,243 SELECT,167 SHOW,61 WITH,10 CALL
and5 INSERT. Explicit driver commits are11/5 and rollbacks65/53. The local
SQLite coordination window separately submits2 COMMIT and6 ROLLBACK; its six
unclassified dynamic submissions remain unclassified. PostgreSQL submits13 SQL
commits during Observe (11 native +2 coordination),5 per Recall, with no
explicit driver commit method count. Neither adapter's physical-open count is
measured by this observer.

Evidence: `/private/tmp/brane-selected-memory-meter-6tdv_08x` (8,252 files,
138.446s test; `mysql/engine-action-analysis.json`) and
`/private/tmp/brane-pg-memory-receipt-ulwmsk85` (8,252 files,84.430s test).
Source, frozen plugin and unchanged observer hashes pass before/after; actual
results pass, and exact disposable resources are removed. PostgreSQL includes
one declared previously proved disposal-receipt correction over the common
product base; its earlier stale-receipt failure is preserved. Oracle's earlier
1,479/903 whole measurement predates the final reset/profile decision and is not
a composed final count. SQL Server's historical148/136 participant-only counts
are not whole-operation budgets; its final representative measurement is pending.
These are focused R&D results, not release qualification or platform budget
closure.

### Context graph batching activated — 2026-11-01

This supersedes the pending activation status of the source-loop candidate above.
The eight portable original-writer observation cases now pass on all five engines.
SQL Server's phase four and source four passed in 128.757s and 140.481s on exact
`ec2de9e9…`, with source-after verification, no skipped cases, zero temporary
homes and confirmed database/login/credential/stage/archive cleanup. MySQL's
actual transaction mode, including prior one-shot overrides, remains explicitly
checked; no independently fresh read is inferred inside a retained snapshot.

The final source loop also batches each message's parent/content graph selectors
and canonical creation Events. It preserves input positions, exact cardinality,
principal and identity validation, relation ordering/provenance, bounded body
reads and span checks. Ambiguous, missing, reordered, foreign and malformed sets
fail before body publication. Deferred callbacks and every write remain outside
the retained read interval. Custom and single-source paths retain their previous
behavior.

Frozen `84786236…` in `/private/tmp/brane-context-source-graphs-uhbpntm_` differs
from the completed `ec2…` measurement only in that graph batching implementation
and its focused regression tests. The same harness, fixtures, authority checks,
summary inference and canonical lineage assertions pass; source and imported
module hashes verify after the run. The matched result is:

| Prior turns / source spans | Preparation execute, unchanged | Turn execute, ec2 → graph batching | Publication execute, ec2 → graph batching |
| --- | ---: | ---: | ---: |
| 0 / 0 | 1,478 | 1,922 → 1,922 | 122 → 122 |
| 1 / 2 | 1,442 | 3,280 → 3,220 | 404 → 344 |
| 2 / 4 | 1,587 | 3,505 → 3,381 | 549 → 425 |
| 4 / 8 | 1,877 | 3,837 → 3,585 | 757 → 505 |

The largest complete preparation-plus-turn action is 5,462 executes. This is
still a substantial whole-action cost; the table does not classify all remaining
calls as necessary. Commits, batches, inserts, updates and savepoint operations
match the control. All 66 fixture-wide handles close, worker database opens are
zero, and the measured action windows open one physical handle in total. The
fixture-wide peak of thirteen includes excluded verification owners, as explained
above. The ordinary source validator and publication route are now active;
13 focused ordinary tests pass in 4.328s. This is R&D conformance, not release
qualification.

### Final MySQL Memory measurement after isolation correction — 2026-11-01

The actual selected-runtime rerun on `facf8f04…` in
`/private/tmp/brane-mysql-memory-final-4_u6_n6e` includes the explicit writer
REPEATABLE READ selection. Observe measures 1,123 Python executes plus three
executemany calls; each Recall measures 702 executes. Manager inspection measures
81, and the two forget actions measure 121 and 108. These replace the earlier
1,112/697 selected-MySQL values for this final source; they are measured totals,
not an arithmetic adjustment. Explicit driver commits remain 11/5 for
Observe/Recall, with 65/53 rollbacks. Local SQLite coordination is included in
the overall totals and remains separately attributable in the raw evidence.
The actual installed workflow passes in 144.494s, with zero skips, unchanged
source and plugin inputs, and confirmed exact disposable container removal.

### Combined MCP invocation candidate — 2026-11-01

Private `cb389c55…` in `/private/tmp/brane-mcp-combined-d2vh1car` combines the
original readback correction, call-local parent facts and binding revalidation.
The actual hosted model → MCP → model action passes with 1,497 Python executes,
two executemany calls and six SQL COMMIT submissions, compared with 1,887 after
the previous correction and 2,064 originally. Canonical success, original
currentness, owner closure, five cleanup receipts and unchanged imported source
are checked. The observer covers the invoking Agent thread; it does not establish
whole-server, subprocess or physical-connection totals.

Five parent-fact and nine binding adversaries pass. The new exact-session
invocation contract's two native cases now pass on SQLite (7.198s), MySQL
(36.057s test / 39.458s worker), Oracle (44.035s test / 48.310s worker), and
PostgreSQL (18.944s worker). PostgreSQL's test-only derivative selects the
initialized canonical revision once through the existing complete validator,
matching selected composition. Product source is unchanged. Each case checks
the existing writer, absence of provider reopening, original scope lifetime,
foreign turn rejection and mutation during acquisition. SQL Server and the
remaining binding/native integration checks are pending; the combined route
remains private.

### Core record batching activated and measured on ordinary source — 2026-11-01

The selected installed record workflow and post-capture mutation checks now pass
on all five adapters. SQL Server's final `e72291ef…` fixture-only ACL correction
passes both cases (171.938s and 118.258s, 300.621s worker), with all source/plugin
files verified after execution, no skips and zero temporary entries. Both exact
databases, logins and credentials were removed, followed by the guarded source
stage/archive cleanup. The earlier cleanup failures remain failed evidence.

The reviewed method/import changes are now in ordinary composition. Semantic
snapshot validation, current-record acquisition, ownership validation and vector
source validation use bounded sets in their existing caller-owned observation.
Exact selector, principal, cardinality, graph/provenance and post-capture source
checks remain. Malformed ownership results (empty, short or another valid private
record in the wrong position) are refused before materialization or embedding
dispatch. This regression failed before the correction and passes afterward.
No plugin receives a connection or another plugin's mutable state.

Four focused ordinary workflow/authority tests pass in 13.748s. Scoped Ruff and
diff checks pass after removing one extra EOF blank line. The activation is
recorded at `/private/tmp/brane-record-ordinary-activation-1pcaohms` and preserves
unrelated methods in the working tree.

The unchanged real-record measurement harness was rerun on all 8,294 ordinary
source files, manifest `ed4b20a8…`, at
`/private/tmp/brane-record-ordinary-meter-ralq_922`. Fixture construction, grants,
canonical verification and cleanup are outside these product windows:

| Actual ordinary operation | One record | 32 records | SQL commits |
| --- | ---: | ---: | ---: |
| Full semantic snapshot, warm | 31 executes | 32 executes | 0 |
| Reconcile the indexing job | 98 executes | 98 executes | 1 |
| Drive indexing through promotion and idle | 927 executes +12 batches | 928 executes +12 batches | 19 |
| HTTP query, cold | 734 executes | 734 executes | 8 |
| HTTP query, warm | 702 executes | 702 executes | 7 |

Reconcile plus complete indexing is therefore 1,025/1,026 executes, rather than
the previous private combined candidate's 1,066/1,067. The original measured
whole-index baseline was 1,079/5,202. The final ordinary source includes other
already activated shared-owner corrections; its extra reduction is not assigned
solely to record batching. The scaling defect is removed for this bounded
one-versus-32-record workload, while the fixed whole-workflow cost remains
substantial and visible.

Each run verifies all requested records, actual registered embedding calls,
canonical successful query facts, unchanged source/plugin hashes and full handle
closure. Fifteen fixture-wide connections open and close, peak four and zero
live; product actions open one connection in indexing and none in snapshot or
query windows. These SQLite driver totals are not inferred native-engine costs.

### Remaining Agent native contract checks — 2026-11-01

The coherent private source `c6668978…` now passes all 24 remaining MySQL and
all 24 remaining Oracle checks, without skips. The bounded groups cover actual
Profile preparation/model launch, terminal commit and readback, returned Profile
heads, preparation-head changes, Personal ownership, and native Web/Image
currentness and intent. They preserve policy mutation, failed-fragment rollback,
lost acknowledgement and false-cleanup refusal assertions. The last Oracle
five-case group passes in 223.393s including verification. Frozen source and
plugin inputs were checked after each group, and each disposable container was
removed. Evidence: `/private/tmp/brane-older-native-wjqrwkzw/groups`.

SQL Server checks for this coherent packet remain pending. These results do not
activate its ordinary application routes or replace the final composed run.

### Oracle preparation enabled and complete Memory rerun — 2026-11-01

The selected Oracle owner now reuses table-presence validation only for its exact
selected revision, history, principal/schema, enabled roles and complete protected
schema head. Every lease still reads fresh context and head under the existing
initialization and maintenance exclusions. A cold or changed key passes the
complete canonical decoder. Ordinary admission and authorization remain fresh.
Fixed read scopes join only that exact lease's custody and independently confirm
the locks; they never silently reacquire lost custody. Raw and unselected callers
retain their complete preparation. Failed release or physical return cannot
publish reusable evidence.

Five focused native behaviors pass on identical product bytes: warm reuse and
fallback, changed/malformed head refusal, writer-commit exclusion and exact join
lifetime, missing-table/unconfirmed-release refusal, and lost-lock refusal. The
first run at `/private/tmp/brane-oracle-preparation-integrated-23rf78k1` preserved
two fixture errors. Its corrected derivative
`/private/tmp/brane-oracle-preparation-integrated-4o7a0p4t` reruns only those two
cases, passing in 28.653s. It uses a fresh fallback owner and an existing unrelated
event so the source-head adversary reaches validation past the native foreign
key. Product bytes and outcome assertions are unchanged.

The unchanged actual installed Memory measurement passes in 122.300s on
`eca67b7b…`, at `/private/tmp/brane-oracle-memory-preparation-x53ytrj0`:

| Operation | Python executes | Executemany | Explicit driver commits |
| --- | ---: | ---: | ---: |
| Observe | 1,153 | 3 | 11 |
| Recall, first | 677 | 0 | 5 |
| Recall, second | 684 | 0 | 5 |
| Manager query | 65 | 0 | 0 |
| Forget, first / repeated | 98 / 86 | 0 | 1 / 1 |

Fixture work is excluded; the normal local coordination traffic remains in the
measured action windows. Actual retained proposition, remount, both recalls,
forget, no Memory sidecar and source/plugin integrity pass. The two Recall
measurements are reported separately rather than treated as identical. These
counts do not establish physical connection totals or native routine internals.
The disposable Oracle container was removed.

The two adapter files and their focused tests are now active in ordinary source;
their before hashes matched the captured base exactly. Scoped Ruff and diff
checks pass. Activation evidence is
`/private/tmp/brane-oracle-preparation-activation-b8t1bgr0`. SQL Server's final
Memory rerun and the composed platform rehearsal remain pending.

### Disconnect enabled and measured on ordinary source — 2026-11-01

The complete disconnect inventory now serves both public reserve and settle
commands. The final native concurrency cases pass across all five adapters.
SQL Server's initial failure was in the fixture: it called `commit()` on the
adapter's deliberately autocommitting independent connection after its update
had already succeeded. The corrected fixture checks that native autocommit mode;
it retains the independent writer and all original outcome assertions. Both
cases pass in 66.821s and 58.303s (135.436s worker), on source `23f21e8d…` at
`/private/tmp/brane-stage2-sqlserver-capture-gorhzikr`. Source verification and
exact database, login, credential, stage and archive cleanup pass.

The ordinary tests preserve an explicit original-path control after activation.
Four concurrency, callback-mutation and failed-fragment cases pass in 21.752s;
both original/complete rotation-history cases pass in 34.713s. Scoped Ruff passes.

The unchanged selected HTTP lifecycle harness now runs against a fresh working
tree capture at `/private/tmp/brane-disconnect-ordinary-measured-6uko5g23`.
Disconnect confirms **352 Python executes, four executemany calls, 190 SELECTs
and nine SQL COMMITs**, excluding fixture work. The complete lifecycle verifies
ready/callback replay, final disconnected state, cleared credential references,
proven vault deletion and retained grant history. All eight observed native
connections close, peak three and zero live; these are fixture-wide connection
totals. Source integrity and observer checks pass. This is ordinary-route
measurement, not an inferred sum of private candidates.

### MCP composition and SQL Server fixture diagnosis — 2026-11-01

The MCP changes were composed by method into the newer ordinary source, keeping
the native-tool, model, Memory and terminal routines intact. The 23 focused
binding, parent-fact, readback and SQLite-port checks pass in 25.396s. The unchanged
actual hosted model–MCP–model harness also passes on this composition: 1,497
executes, two batches, successful settlement and complete cleanup. Evidence is
`/private/tmp/brane-mcp-ordinary-composed-szjmgmjs`; this remains a private
candidate until the last native contract checks pass. Its counter covers the
invoking thread, not all server threads or worker processes, and does not count
physical opens.

The Linux SQL Server client runs as the actual non-root host user. This fixes the
earlier fixture's root-principal mismatch without changing the product's host
admission or any permission. The first invocation-port case nevertheless exceeds
its unchanged 410-second child deadline. A content-free diagnostic at
`/private/tmp/brane-posix-native-case-7_h7bspj` shows continued native progress:
5,800 submissions by 398.751s, with 263.620s spent in those native submissions.
At 404.198s the test is still constructing initial-consent/worker-launch custody;
the new invocation-read assertions have not begun. Simple SELECT round trips
through this remote client are approximately 37–40ms. This establishes fixture
work and transport latency, not a failing invocation contract or a deadlock.
The original and diagnostic runs remain failed evidence; both cleanup receipts
confirm removal of their private fixture and tunnel resources. The preparation
prerequisites are being verified separately before another composed native run.

### Structural MCP correction — 2026-11-01

The owner redirected this work to the excessive product SQL count. Native test
queues and the SQL Server fixture deadline are deferred. This section supersedes
the preceding paragraph's proposed next step. Work remains in R&D mode, with no
platform completion or release qualification claimed.

The same real hosted model → MCP → model workflow now passes with **363 Python
`execute` calls and two `executemany` calls inside the MCP invocation**, versus
1,497 executes and two batches before these corrections. That removes 1,134
execute calls (75.8%). The count is still excessive; it is progress evidence,
not an accepted final budget or a claim that every remaining call is necessary.

The final capture is `/private/tmp/brane-mcp-structural-2aklma0b`. Its source
manifest SHA-256 is
`8c9d121d92f2912e190f67fd8939222835bba819b397aaa02e157916e85b59c1`.
`summary.json` reports `valid`, `completed`, and `source_unchanged` as true;
the invocation succeeds with original production currentness hooks, closes its
owner, and all five cleanup receipts pass. The command was:

```sh
PYTHONPATH=/Users/ivansivak/dev/projects/branespace .venv/bin/python /private/tmp/brane-mcp-structural-2aklma0b/run.py
```

The fixture and model calls outside `RemoteFunctionToolExecutor.invoke` are not
part of this counter. It observes the invoking Python thread, not other threads
or worker processes. Physical connections and latency are not measured. SQL
transaction-control submissions are included in execute counts; these are not
363 transactions. The submitted statement verbs are 287 reads (`SELECT`/`WITH`),
16 individual mutations, and 60 control/configuration statements, including four
explicit SQL `COMMIT` submissions. The two batches are reported separately.

| Measured top-level phase | Execute calls |
| --- | ---: |
| Reserve invocation, including its authority checks | 114 |
| Revalidate before provider preparation | 70 |
| Independent remote binding observation | 21 |
| Mark dispatch, including its authority checks | 71 |
| Settle and confirm the result | 87 |
| Total | 363 |

The active corrections address data acquisition and command ownership:

- Invocation reservation, dispatch and settlement use the same typed fixed
  commands on all five adapters. The complete writer aborts on failure, including
  a failure caught by an enclosing caller. Independent committed receipt reads
  remain. Nested approval/invocation fragments and registered canonical event
  appenders borrow this command's abort behavior; ordinary callbacks and event
  appends retain fragment savepoints.
- A receipt reads its canonical invocation lineage and its complete dependency
  graph in two queries, including approval history/projection, branes, causal
  participants and Move. Corrupt, ambiguous or missing dependencies still deny.
  Custom readers retain their original execution path.
- Run-to-turn identity sources are acquired together. A private-turn join reuses
  the ownership facts it just acquired rather than reading the same ownership
  again. The original canonical, private-scope and history checks remain.
- Catalog metadata now acquires its bounded journal and complete graph inputs in
  two queries on all adapters, replacing five native reads or six SQLite reads.
  All related relations are validated, including other relation types. Oversized
  graphs use the original complete reader; they are never silently truncated.
  Saved client selections stream connection-parent facts beside their history
  events and acquire their graph as a set, removing the per-event parent query.
- Original consumers inside one live storage phase share detached raw graph
  records. Mutations, rollback-sensitive native witnesses, changed participants
  and phase closure prevent inappropriate reuse. A nested metadata consumer also
  borrows its operation's live published-source inputs; independent source checks
  before and after that operation remain.
- Resource-custody projection maintenance now uses the existing combined input
  query for catalog and tool events as well as direct OAuth events. Marker,
  global frontier, canonical lineage, current projection and binding aggregate
  are still checked before acknowledgement. SQLite EXPLAIN confirms indexed
  lineage, frontier and binding lookups, rather than a full event-table scan.
- The executor removes duplicate currentness calls only around original pure
  staging code. Custom staging keeps the checks on both sides. Authority denial
  before settlement and failure after staging preserve their distinct existing
  outcome classifications. Unknown outcomes are neither released nor retried.

No feature behavior moved into the kernel. Application consumers still use the
selected storage ports; native SQL remains in the data layer. No plugin receives
a connection, cached permission decision, or an expanded authority boundary.

Focused verification recorded during this correction:

| Check | Outcome / local log |
| --- | --- |
| Actual production MCP invocation and workflow assertions | Pass, `brane-mcp-structural-2aklma0b/summary.json` |
| Selected receipt dependencies and swallowed projection-failure rollback | 5 pass, `/private/tmp/brane-mcp-event-poison-tests.log` |
| Invocation command rollback plus resource-custody regressions | 20 pass, `/private/tmp/brane-mcp-event-fragment-tests.log` |
| Direct OAuth projection and fixed-command regressions | 27 pass before event-boundary refactoring, `/private/tmp/brane-mcp-projection-set-tests.log` |
| Direct command witness and caught-failure checks after event-boundary refactoring | 2 pass, `/private/tmp/brane-mcp-direct-fragment-regressions.log` |
| Catalog/client-selection set-read, mutation, corruption and custom-reader checks | Focused passes recorded in `/private/tmp/brane-mcp-catalog-set-regressions.log`, `/private/tmp/brane-mcp-catalog-bounded-tests.log`, and the earlier structural selection logs |
| Revocation at dispatch, revocation after response, lost acknowledgement, invalidation during staging | 4 pass, `/private/tmp/brane-mcp-final-authority-tests.log` |
| Original source-observation ownership and lifetime checks | 9 pass plus the added lifetime case, `/private/tmp/brane-mcp-structural-source-fence-tests.log` and `/private/tmp/brane-mcp-structural-source-custody-test.log` |
| Selected storage boundaries and final caught-failure regressions | 6 pass, `/private/tmp/brane-mcp-final-boundary-tests-v2.log` |
| Ruff over the 72 changed Python files in the measured composition | Pass, `brane-mcp-structural-2aklma0b/ruff.log` |
| PostgreSQL/MySQL/Oracle/SQL Server event, catalog, invocation and turn adapter imports | Pass; not native execution evidence |

Exact commands and outcomes for this final verification are recorded in
`/private/tmp/brane-mcp-structural-2aklma0b/verification.json`. Two initially
misnamed architecture test selectors were corrected before the six-case pass.
Only documentation and test-context formatting changed after the final capture;
the measured product source is unchanged. Scoped `git diff --check` passes.

The catalog regression module ran 25 cases: 24 pass; the oversized-lineage case
fails while its fixture appends a deliberately invalid catalog reservation,
before reaching the changed reader. Its failure is preserved in
`/private/tmp/brane-mcp-catalog-set-regressions.log`. The separate constant-query
and oversized-graph fallback checks pass. Older invocation/turn fixtures with
retired construction arguments or missing conversation metadata also remain
fixture work; they are not counted as successful regressions.

The repository-wide architecture guard was run once. It still reports the
existing mixed-directory policy failures and two fixture exceptions that expired
on October 31; these were not waived or changed. The affected source files stay
within 1,000 lines and their immediate directories pass the entry/shape limits.
The full log is `/private/tmp/brane-mcp-final-structure.log`.

The shared implementation is wired into all five adapters, but the new complete
MCP measurement is SQLite evidence. Live native contract reruns and the final
mixed-workflow rehearsal remain pending. They do not replace the primary next
work: complete the operation-level read composition. In this capture, parent and
turn checks still consume 72 executes, profile configuration 26, and separate
grant checks 24. Catalog/binding acquisition and command preconditions also
remain fragmented. These are the next structural reductions to make; no claim
is made that the remaining 363 calls are justified.

### Invocation graph acquisition — 2026-11-01

Status: **R&D; structural correction verified on the hosted SQLite workflow;
the platform reduction remains in progress.** No timeout was changed.

The next defect was a chain of point reads inside one admitted authority
boundary. The invocation already supplied the Job, Run, delegation and exact
turn selectors, but their repositories independently acquired the turn
projection, Run-to-turn identity sources, lifecycle, graph, initial challenge
and local identity. Private-turn validation then reread the identity and
history evidence already available in that same acquisition.

`agent_custody/currentness/invocation_graph.py` and `invocation_parts.py` now
acquire that graph in one bounded statement. SQLite, PostgreSQL, MySQL, Oracle
and SQL Server composition all select the same implementation, with their
native query parts and canonical decoders. No application, kernel port or
plugin contract changed. The original admitted connection and transaction are
passed through; this acquisition opens neither a session nor a connection.

The acquisition retains all four Run-to-turn identity sources, conflicting and
overflow evidence, the complete canonical lifecycle and graph, challenge
validation, canonical identity, history membership and the projected history
cohort. The private inventory and canonical ownership readers remain active.
The original writer admission and before/after mutation checks still surround
the complete acquisition. Each of the four authority boundaries obtains fresh
facts; no allow decision is retained. Private and function-turn DTOs remain
independent copies. Restored histories, attachments, changed native readers and
unexpected private candidates use the original complete path.

The native personal-turn readers and the new acquisition now share the same
pure ownership predicate. Exact connection/UOW participation and nested reader
substitution checks prevent the combined path from bypassing another owner.
Query-plan inspection also caught and removed an initial challenge-table scan:
the final query selects bounded canonical challenge IDs and uses indexed
challenge lookups. The scalar attachment/history witness is a separate query
owner, rather than an EXISTS expression repeated for every output row.

The identical hosted model → MCP → model measurement, excluding fixtures and
counting only the original synchronous `RemoteFunctionToolExecutor.invoke`
window, passed on the final source:

| Inclusive phase | Previous executes | Current executes |
| --- | ---: | ---: |
| Reserve | 114 | 104 |
| Revalidate | 70 | 60 |
| Remote binding observation | 21 | 21 |
| Dispatch marker | 71 | 61 |
| Settlement | 87 | 77 |
| **Total Python execute calls** | **363** | **323** |
| **Python executemany calls, counted separately** | **2** | **2** |

The parent/turn group fell from 72 to 32 executes. Each boundary now has one
complete graph query, three canonical ownership/exclusion reads, one private
candidate-inventory read and three mutation/clock observations. The total 323
comprises 247 SELECT/WITH reads, 16 INSERT/UPDATE submissions and 60 transaction
or connection-control statements. It is not a count of 323 transactions or
internal table accesses. Physical connection opens and latency were not
measured in this capture.

Evidence is in `/private/tmp/brane-mcp-structural-2csissku/`: `execution.json`,
`summary.json`, `source-manifest.json`, `capture.json` and `verification.json`.
The source manifest SHA-256 is
`9518991621c3e6d8a1efd9ecd7893e3daa8ecc2e9dd562678817ceb7fe7e67ff`.
The capture is valid and complete, its source matched before and after the
window, production currentness was active, settlement succeeded, invocation
custody closed and all five cleanup receipts succeeded.

Focused verification: five acquisition/currentness tests pass, including the
one-query acquisition, independent copies, substituted readers, foreign UOWs,
conflicting canonical identity, callback writes and private-turn behavior.
Four MCP authority/recovery regressions pass: marker revocation, post-response
model revocation, lost settlement acknowledgement without replay/disclosure,
and recipient invalidation during custom result staging. Four selected package
boundary checks pass. Changed Python lint, scoped diff whitespace and affected
file/directory structural limits pass. Exact commands and logs are recorded in
the capture's `verification.json`. The first sandboxed authority run could not
bind its disposable loopback servers; the same tests passed with loopback
access. Initial development failures and their logs were retained.

The four native adapters' decoders produce the same complete facts as SQLite
from the acquired fixture rows, and their complete queries compose successfully.
That is decoder/query-construction evidence, **not live native SQL execution**.
Live server-engine contract reruns, the mixed-workflow rehearsal and release
qualification remain unrun for this correction.

**323 is still excessive and is not accepted as the final design.** The
remaining configuration checks (26), separate grant checks (24), repeated live
parent checks (8), catalog/binding acquisition and command preconditions need
further operation-level composition. Configuration observations straddle live
runtime callbacks; removing them requires preserving their committed-change
and callback-boundary checks, not simply sharing a cached positive result.

### Configuration frontiers and canonical connection reads — 2026-11-01

Status: **R&D; the same hosted workflow now measures 277 executes and two
batches. The platform reduction remains in progress.** No timeout was changed.

This pass corrected two acquisition defects behind the existing storage ports:

- A new ordinary Run event advanced the global event head and forced the
  preparation reader to reopen a full configuration snapshot, even when no
  configuration dependency had changed. The reader now proves the original
  cursor coordinates and an empty relevant event suffix together with fresh
  storage admission. A relevant change, different history, invalid cursor or
  overflow still uses the original complete reader and invalidation behavior.
  SQLite, PostgreSQL, MySQL and SQL Server compose that proof into the native
  admission query. Oracle retains its bounded native admission acquisition and
  checks a changed suffix within the same owned snapshot; an identical complete
  head needs no additional suffix query.
- The configured-connection getter separately selected its projection and
  latest canonical lifecycle event. Each native adapter now joins those two
  reads in the existing snapshot. It still requires an active projection, the
  latest create/update event, the complete matching snapshot and the original
  event-sequence revision. A later disable/delete event remains blocking.
  This is a configured service connection record, not a physical database
  connection. Substituted getters retain their original execution path.

The selected native owner still obtains independent committed evidence and
confirms cleanup before returning configuration facts. Neither correction
stores a positive authorization decision or moves feature behavior into the
kernel. Plugin access and the engine-neutral interfaces are unchanged.

The identical production model → MCP → model invocation was measured with the
original currentness coordinator, excluding fixtures and retaining the original
workflow assertions:

| Inclusive phase | Previous executes | Current executes |
| --- | ---: | ---: |
| Reserve | 104 | 90 |
| Revalidate | 60 | 46 |
| Remote binding observation | 21 | 19 |
| Dispatch marker | 61 | 59 |
| Settlement | 77 | 63 |
| **Total Python execute calls** | **323** | **277** |
| **Python executemany calls, counted separately** | **2** | **2** |

An intermediate capture isolated 36 removed calls and six redundant snapshot
cycles from the configuration correction (323 → 287). The joined connection
read removed another ten calls (287 → 277). The final count consists of 219
SELECT/WITH reads, 16 INSERT/UPDATE submissions and 42 transaction or connection
control statements. These are Python driver calls, not engine-internal table
visits or 277 independent transactions. The window covers the synchronous
`RemoteFunctionToolExecutor.invoke` call; it does not measure an idle page
refresh, physical connection opens, other threads or latency.

Final capture: `/private/tmp/brane-mcp-structural-jq7jpgvy/`, with
`execution.json`, `summary.json`, `capture.json`, `source-manifest.json` and
`verification.json`. Its frozen manifest SHA-256 is
`dcc179aab8625491da09fe6c18be005f13d665900dff6c2cc2d2c94cfb16238e`.
The capture was valid and complete; the source matched before and after the
window, production currentness remained active, settlement succeeded, invocation
custody closed and all five workflow cleanup receipts passed. This report was
appended after capture; the verification ledger records that documentation-only
manifest difference separately.

Focused verification passed: 12 SQLite connection tests, 13 SQLite preparation
tests, eight live PostgreSQL tests, four MCP authority/recovery regressions,
four plugin/storage boundary checks and two configuration-change/rollback
regressions. The configuration counter remains one query after both one and 64
unrelated committed events, and actual configuration changes take the complete
reader. Coverage includes concurrent updates, foreign-history invalidation,
overflow, projection drift, later revocation, substituted readers, A→B→A
configuration changes, lost settlement acknowledgement and recipient
invalidation. Exact commands, logs and earlier diagnostic failures are retained
in the verification ledger. Changed-file Ruff and diff checks and all 18
affected-directory structural checks pass.

The five adapters implement these corrections, but this pass executed native
SQL only on SQLite and PostgreSQL. MySQL, Oracle and SQL Server live execution
remains unverified for this slice; no release qualification is claimed.
The remaining 277 calls are not a completed minimal-call design. Further work
must consolidate repeated grant and admission acquisitions and journal
readbacks while retaining the fresh checks at each actual authority boundary.

### Joined receipts and exact grant sets — 2026-11-01

Status: **R&D; the same hosted workflow now measures 250 executes and two
batches, down from 277 and two. The platform reduction remains in progress.**
No timeout was changed.

This pass removes three forms of fragmented acquisition in SQLite, PostgreSQL,
MySQL, Oracle and SQL Server:

- Invocation reads acquire their bounded canonical lifecycle, approval,
  approval/receipt branes, complete relation participants and Move together.
  Participant IDs only locate rows: the decoder still compares them against
  the canonical reservation before accepting the receipt. Missing, extra or
  foreign participants, projection drift and invalid lifecycle order fail.
  The original native lineage selectors and overflow bounds remain in use.
- Related grant keys are acquired together at each existing check point:
  model/context grants in currentness, model/context grants in admission, and
  agent-use/leaf grants after leaf callbacks. These are separate fresh reads;
  facts are not carried across the intervening callbacks. Every key retains
  its protected revision/invalidation heads and canonical projection check.
  Unchanged payloads can be reused only after that fresh proof. Native batches
  contain at most eight keys; larger requests remain complete and ordered
  within the same snapshot. Empty requests perform no database work.
- Direct approval reads acquire their lifecycle, projection and brane in one
  query. Canonical replay and delegated/remembered checks still run. Standalone
  SQLite approval reads now own a snapshot, matching the coherence required
  by the other adapters; calls inside the original writer retain that writer.

The grant-set port is optional and returns raw records/revisions, including
revoked or absent records. Existing providers retain their single-key path.
Policy remains with the original authority owners. Substituted native readers
and policy checkers retain their original dispatch. No feature logic, SQL,
provider identity branch or positive permission cache was added to the kernel.

The identical production model → MCP → model invocation retained its original
currentness coordinator and assertions. Fixture activity was outside the window:

| Inclusive phase | Previous executes | Current executes |
| --- | ---: | ---: |
| Reserve | 90 | 79 |
| Revalidate | 46 | 42 |
| Remote binding observation | 19 | 19 |
| Dispatch marker | 59 | 53 |
| Settlement | 63 | 57 |
| **Total Python execute calls** | **277** | **250** |
| **Python executemany calls, counted separately** | **2** | **2** |

Joined invocation reads remove nine calls, paired grants remove twelve, and
joined direct approvals remove six. An intermediate capture measured 256
executes before the direct approval change. The final 250 consist of 192
SELECT/WITH reads, 16 INSERT/UPDATE submissions and 42 transaction or connection
control statements. They are driver calls, not 250 independent transactions.
The window remains the synchronous `RemoteFunctionToolExecutor.invoke` call;
it does not measure page refresh, other threads, physical opens or latency.

Final capture: `/private/tmp/brane-mcp-structural-xsbi77bd/`. Its frozen source
manifest SHA-256 is
`b1e160ee553e5f716db940f1fe94773326c99e65f7b6760125fea713cf91d56f`.
The capture is valid and complete, source matched before and after measurement,
settlement succeeded, invocation custody closed, and all five cleanup receipts
passed. `verification.json` records exact commands, results and logs. This
report was appended afterward; its documentation-only hash difference is
recorded separately. The intermediate capture is
`/private/tmp/brane-mcp-structural-axt5g3s9/`.

Focused verification passed: 21 SQLite/composition tests, four further SQLite
grant-set tests, 17 live PostgreSQL tests, four MCP authority/recovery tests and
four architecture-boundary tests. Coverage includes complete 17-key batching,
fresh revocation, retained payload invalidation after a projection-only write,
missing canonical evidence, wrong receipt targets, substituted readers,
independent records, rollback, uncertain settlement and result withholding.
The joined SQLite receipt uses both canonical identity indexes; PostgreSQL's
native lineage index checks also pass. Changed-file Ruff/diff checks and all
18 affected-directory structural checks pass.

One older `ModelReleaseCurrentnessTests` module still calls
`require_model_release` without its required `phase`: its four tests produced
13 subtest errors before exercising the new reads. That fixture was not
migrated in this pass; the current invocation authority tests above pass.
Earlier failed diagnostics and their corrections remain in the R&D ledger.
Live MySQL, Oracle and SQL Server execution was not run for this slice. Their
adapters share the acquisition/decoding logic while retaining native selectors
and snapshot ownership, but this is not live conformance or release qualification
for those three engines.

The remaining 250 calls have not been justified as a minimum. The next large
read groups are catalog observation (42 exclusive calls), client selection (15),
and currentness/session rows (32). Each still mixes necessary fresh authority
evidence with opportunities to combine acquisitions. Those groups require
further structural work without moving reads across callback or effect fences.

### Joined catalog history and canonical graph — 2026-11-01

Status: **R&D; the same hosted workflow now measures 235 executes and two
batches, down from 250 and two. Further structural reduction remains open.**
No timeout was changed.

SQLite, PostgreSQL, MySQL, Oracle and SQL Server now acquire catalog lineage,
canonical connection/grant parents and the complete required projection graph
in one statement. An exact historical observation includes its requested event
in that same acquisition. Previously its first read needed three statements:
the observation event, the lifecycle, and the graph. A second lookup of that
revision in the same unchanged owned phase also fetched the event again.

The existing causal relation supplies parent event IDs as row locators. The
original validators still compare the fetched canonical revisions, sources,
types and complete payloads with the reservation, replay every transition, and
validate the brane, relation, participants and SQLite adjacency. Missing or
foreign locators fail. Other related relations remain visible to validation.
Oversized graphs fall back to the complete original reader; overflow does not
produce a partial valid result.

Historical facts reuse the existing native observation mechanism only within
the same unchanged owned phase. Each new phase reacquires them. Current
connection, catalog publication/conflict, recipient and credential checks
remain at their original boundaries. Substituted readers retain their original
dispatch, and SQLite reconstruction still invalidates on schema changes.
The changes remain behind the existing storage contracts: no kernel, plugin
contract, capability authority or feature ownership was changed.

SQLite's parameterized catalog event-type predicate also prevented the planner
from using its existing partial lineage index. The query now uses the fixed
contract event types, so historical and 1/8/64-operation batch reads use
`agent_tool_catalog_operation_lineage`. Focused tests inspect the actual query
plans as well as checking the call count.

The original hosted model → MCP → model workflow retained its production
currentness coordinator, assertions and fixture exclusion:

| Inclusive phase | Previous executes | Current executes |
| --- | ---: | ---: |
| Reserve | 79 | 76 |
| Revalidate | 42 | 39 |
| Remote binding observation | 19 | 16 |
| Dispatch marker | 53 | 50 |
| Settlement | 57 | 54 |
| **Total Python execute calls** | **250** | **235** |
| **Python executemany calls, counted separately** | **2** | **2** |

All fifteen removed calls were catalog reads. The exclusive catalog observation
group falls from 42 to 27: five combined historical acquisitions replace twenty
separate event/lifecycle/graph reads. The five current-connection reads, five
observation-revision reads, five later-conflict reads, four admission reads and
three connection/transaction control statements remain. The full window now
contains 177 SELECT/WITH calls, 16 INSERT/UPDATE calls and 42 connection or
transaction control submissions. These are Python driver calls, not 235 separate
transactions. The measurement excludes fixture activity, other threads,
physical connection opens and latency.

Capture: `/private/tmp/brane-mcp-structural-u4lykdhw/`. Frozen source manifest
SHA-256:
`16d189f7ee423056bc620af160aa2129835634333f35d4d6589ba924bc1bf938`.
The capture is valid and complete; source matched before and after measurement,
settlement succeeded, custody closed, and all five cleanup receipts passed.
`verification.json` records exact commands, outcomes, logs and remaining gaps.
This report was appended after capture; its sole documentation hash difference
is recorded separately.

Focused verification passed: 50 SQLite catalog tests, 19 live PostgreSQL catalog
tests, four MCP authority/recovery tests and four architecture-boundary tests.
Coverage includes invalid parent locators, canonical/projection corruption,
oversized histories and complete fallback, schema invalidation, substituted
readers, detached results, snapshot isolation, rollback, catalog mismatch
history, revocation and uncertain settlement. PostgreSQL directly counts one
execute for both the native batch and historical read. Ruff, changed-file diff
checks and all eight affected-directory structural checks pass.

The separate PostgreSQL catalog lost-commit-acknowledgement test reports
`TransactionOutcomeUnknownError` at provider cleanup. The same failure
reproduces with the pre-change catalog acquisition and original historical
fallback, so it remains a recorded fixture/cleanup issue rather than being
hidden by this pass. Older corruption fixtures were adjusted to inject damaged
rows directly because normal event appends already refuse those invalid
transitions. Live MySQL, Oracle and SQL Server tests were not run: those native
containers were unavailable. Their implementations share the acquisition and
validation logic, but this pass supplies no new live conformance evidence for
those three engines and no release qualification.

The remaining 235 calls are not established as a minimum. Client selection
still performs separate lineage, graph and SQLite adjacency reads (15 calls
across five observations). Session currentness still accounts for 32 calls,
including separately acquired ownership and turn facts. Those are the next
concrete acquisition groups to consolidate while preserving every fresh
authority boundary.

## 2026-11-01 private invocation authority acquisition

This R&D pass joins conversation ownership, its canonical brane/relation/event
evidence, and the private-turn inventory into the existing invocation graph.
The same private acquisition and inventory builder serve SQLite, PostgreSQL,
MySQL, Oracle and SQL Server. No kernel port, plugin capability, provider
admission contract or connection ownership rule changes.

The ordinary ownership validator still checks the canonical facts. Projection
coordinates only locate those facts. Candidate selection uses the ordinary
personal reader's canonical/projection union, cursor ordering and malformed-ID
handling; it does not substitute an expected-turn lookup. The root-history
fast path also rejects orphan restored-deletion evidence. Restored histories,
attachments and replaced readers retain their ordinary paths. Replacement
ownership and personal readers are explicitly covered by the dispatch checks.

Native checks exposed a second redundancy on SQL Server: the private graph
helper entered another coherent-read guard inside the public operation's
already admitted writer. Native custody now stays with
`read_invocation_currentness`, which checks participants, takes the original
checkpoint, performs the callback-free acquisition and rechecks participants
and the checkpoint before releasing detached facts. Unexpected native commit,
callback writes and foreign selectors still fail closed on all five engines.

The identical hosted model–MCP–model test, with the original production
currentness coordinator and assertions, now measures:

| Actual Python submission calls | Previous | Current |
| --- | ---: | ---: |
| `execute` | 235 | **219** |
| `executemany` | 2 | **2** |
| `execute` attributed to invocation parent/private currentness | 32 | **16** |

All 16 removed executes belong to separately acquired ownership and private
inventory facts. The remaining currentness group contains four complete graph
reads and 12 committed-change observations used by its existing retention
protocol. The complete 219-call window contains 161 `SELECT`/`WITH`
submissions, 16 data-write submissions and 42 connection/transaction-control
submissions. These are Python driver calls, not 219 independent transactions.

| Inclusive phase, each call counted once | Current executes |
| --- | ---: |
| Reserve | 72 |
| Revalidate | 35 |
| Remote binding observation | 16 |
| Dispatch marker | 46 |
| Settlement | 50 |
| Total | **219** |

Capture: `/private/tmp/brane-mcp-structural-yhbruv86/`. Source manifest SHA-256:
`1b5661c5b2a1d8298961138bdd07f35ae48738508566658ab2052167e52b6cda`.
All 8,310 captured files matched before and after measurement. The capture is
valid and complete; settlement succeeded, invocation custody closed, and all
five cleanup receipts passed. Fixtures remain outside the measured invocation
window. Other threads/processes, physical connection creation and latency are
not measured. The 219 total is a SQLite workflow measurement; it is not a claim
of identical whole-workflow totals on other engines.

Focused evidence is recorded with exact commands and logs in
`verification.json`, with supporting checks in
`/private/tmp/brane-private-checks-hd70tvel/`:

- The final SQLite run passed six invocation tests, four authority/recovery
  tests and four architecture-boundary tests.
- PostgreSQL passed all six invocation cases and three history-pagination
  regressions. The joined-query and native-writer-change cases were rerun after
  consolidating the helper guard. Its fixture now supplies an explicit initial
  revision/history pin, matching selected-provider requirements; production
  admission checks were retained. The earlier unpinned admission failure also
  reproduced against the saved pre-change source.
- Live MySQL, Oracle and SQL Server each passed the same three final tests:
  joined facts and replaced readers, ownership tampering, and callback/native
  writer changes. Two fresh graph acquisitions produce exactly two Python
  executes on every engine. Oracle used the cached 26ai Free server; SQL Server
  used the cached 2025 server with strict TLS and an ordinary-user ODBC client.
- The additional SQLite personal-turn run passed 28 of 30 cases. Both failures
  reproduce with the saved pre-change source: an old cursor test expects the
  driver's exception instead of the ended-lease exception, and another opens
  two writer sessions despite the bounded-owner contract. They remain recorded
  failures, not claimed passes. Separately, 576 old/new SQLite inventory-query
  comparisons produced identical results.
- Changed-file Ruff and diff checks pass. All 13 affected-directory structural
  checks pass. No product timeout was changed and no release qualification was
  run.

Docker's local disk was full during native setup. The disposable MySQL, Oracle
and SQL Server checks used new host-backed fixture data; existing Docker data
was not pruned. Their owned containers and temporary fixture data were removed.
SQL Server client setup also needed an ordinary principal and an import path
available to isolated child processes; neither correction replaces a product
authority check.

The 219 calls are still not established as a minimum or platform closure.
Client selection still accounts for 15 separate lineage/graph/adjacency reads
across five observations. The currentness retention protocol also needs a fresh
cost review now that its complete graph is one query: compare its three clock
observations plus one acquisition with fresh acquisitions at both original
checks, preserving the public operation's native mutation fences. Other
scenarios and full native workflow measurements remain part of the active
platform work.

### Fresh invocation reads without a reuse clock — 2026-11-01

R&D continuation under the approved structural plan. The same real hosted
model → MCP → model invocation now measures **211 Python `execute` calls and two
`executemany` calls**, down from 219 executes and two batches. The targeted
currentness rows account for eight calls instead of sixteen. This is incremental
progress, not an accepted final budget or platform completion.

The old callback interval acquired a complete fact graph once and queried a
committed-change clock three times to decide whether to reuse it. Once the complete
graph became one statement, that retention cost more calls than reading again.
The interval now acquires fresh, detached facts at both existing authority
boundaries. Four intervals therefore perform eight graph reads; the twelve
clock reads and four retained graph results disappear. No positive permission
result is cached, and no callback or authority boundary is removed.

The typed facts carry the exact admitted storage revision. All five adapters use
the same reader, which rejects revision/history, participant, thread, admission,
and native transaction changes. The caller keeps its original mutation checkpoint
across the entire callback interval and compares storage revisions without another
query. Original ownership, canonical turn and parent validators still run. A
substituted or unsupported reader retains ordinary dispatch.

This applies ADR-175's Accepted exact-revision and fresh-acquisition decisions.
It moves already-required revision provenance from the separate clock result to
the existing fact result; it establishes no new authority or durable owner.
The ADR register's field-schema exclusion applies, so no new ADR or companion is
created. The existing exact kernel/plugin API digest covers the revised field;
stale packaged storage providers are still rejected before import. Feature-plugin
activation, capability grants and plugin-owned storage remain separate.

The final capture is `/private/tmp/brane-mcp-structural-bocymth5`, with 8,310 source
files and manifest SHA-256
`8dbab69dff214263578f23204b1f7aafe67fdf686e40e2109a50710d6aefc109`.
The original production currentness hooks and test assertions remain in use.
`valid`, `completed`, and `source_unchanged` are true; settlement succeeds,
invocation custody closes, and all five cleanup receipts pass. Command:

```sh
PYTHONPATH=/Users/ivansivak/dev/projects/branespace .venv/bin/python /private/tmp/brane-mcp-structural-bocymth5/run.py
```

| Measured top-level phase | Previous executes | Current executes |
| --- | ---: | ---: |
| Reserve | 72 | 70 |
| Revalidate | 35 | 33 |
| Remote binding observation | 16 | 16 |
| Mark dispatch | 46 | 44 |
| Settle | 50 | 48 |
| Total | 219 | 211 |

These are 153 read submissions, sixteen individual data writes and 42 connection/
transaction-control submissions, with two batches reported separately. They are
not 211 transactions. This counter covers the invoking Python thread within
`RemoteFunctionToolExecutor.invoke`; fixture activity, other threads/processes,
physical connection openings and latency are outside its scope. The complete
workflow count is SQLite evidence, not a claim that every engine executes 211 calls.

Focused native coverage comprises five distinct cases per engine: fresh writer/
readback facts without provider reopening or clock reads; same-history revision
rebase rejection; revision replacement during acquisition; callback writes,
foreign selectors and an ended native writer; and revision replacement by the
final participant guard. SQLite, PostgreSQL, MySQL, Oracle and SQL Server pass.
After adversarial review restored the owner check after the final participant
validation, SQLite reran all five cases and PostgreSQL/SQL Server reran both
revision-acquisition cases. The extra guard case would otherwise allow a changed
owner to escape after validation. No permission or native guard was relaxed.

Eleven additional SQLite/canonical-authority/settlement/boundary checks and the
exact storage API-admission architecture check pass: 37 distinct focused cases
in total, plus the measured MCP workflow. Ruff, scoped diff checks and all five
affected directory structure checks pass. Exact test commands, outcomes, scoped
patch and logs are in `/private/tmp/brane-invocation-fresh-d1nqf5ej` and indexed by
the capture's `verification.json`. This report section is the only post-capture source-tree
change and its hash difference is recorded there.

The existing two personal-turn fixture failures documented above remain outside
this increment. Exhaustive suites, release qualification, full native workflow
counts, and the complete cross-scenario closeout were not run. Remaining call
concentrations include catalog lineage/client selection and repeated admission
facts; those require continued work before calling the architecture finished.

### Streamed client-selection acquisition — 2026-11-02

R&D continuation of the approved structural work. The same hosted model → MCP →
model invocation measures **201 Python `execute` calls and two `executemany`
calls**, down from 211 executes and two batches. Five client-selection
observations now execute one statement each, replacing fifteen separate lineage,
graph and SQLite adjacency reads. All five observations still occur at their
original boundaries; no successful authority decision is retained between them.

The shared data-layer reader acquires selection events, their canonical connection
parents, the selection brane, complete related relations and participants, and
SQLite adjacency rows together. It streams history in canonical order and runs
the existing native replay, parent and graph validators. It also removes the
512-row graph overflow path, which previously abandoned the combined read and
returned to per-record acquisition. Histories and graphs are neither truncated
nor filtered to hide unrelated malformed relations. Native-reader substitution
still uses ordinary dispatch. No kernel port, plugin API, permission rule,
schema, connection owner or durable authority changes in this increment.

One statement does not mean constant database work: history replay still scales
with history length, and graph decoding retains the complete related graph.
This removes extra submissions and the overflow-driven N+1 path; it is not a
latency, constant-memory or constant-engine-work claim.

SQLite, PostgreSQL, MySQL, Oracle and SQL Server each pass the same two focused
cases. They verify one execute per acquisition for small and large graphs,
complete history replay, fresh detached results, replacement-reader behavior,
and rejection of damaged branes, relations, participants, weights, competing
relations, unrelated malformed relations, actors and canonical connection
parents. SQLite additionally checks adjacency corruption and a 520-event history;
the other native cases use sixteen events. Every engine crosses the old graph
limit. A read after each rejected decode checks that its cursor has been released.

MySQL's initial shared-CTE/self-join form caused the disposable MySQL 8.4.11 server
to exit with a segmentation fault; the crash and query logs were preserved. Its
final query reads independent component branches with `UNION ALL`. Both native
cases pass with that form, and the server remains healthy. The other engines keep
their tested native query forms. No timeout or resource limit was raised to
obtain a pass.

The final capture is `/private/tmp/brane-mcp-structural-z6mouli5`, with 8,310 files
and manifest SHA-256
`27273e056c04dea72e2f7f2b2b0aec39004d5eb95fdb0dd01656b107cb13953d`.
Command:

```sh
PYTHONPATH=/Users/ivansivak/dev/projects/branespace .venv/bin/python /private/tmp/brane-mcp-structural-z6mouli5/run.py
```

| Measured top-level phase | Previous executes | Current executes |
| --- | ---: | ---: |
| Reserve | 70 | 68 |
| Revalidate | 33 | 31 |
| Remote binding observation | 16 | 14 |
| Mark dispatch | 44 | 42 |
| Settle | 48 | 46 |
| Total | 211 | 201 |

The 201 executes comprise 143 read submissions, sixteen individual data writes
and 42 connection/transaction-control submissions; two batches are counted
separately. These are driver calls, not 201 transactions. The counter covers only
the invoking Python thread inside `RemoteFunctionToolExecutor.invoke`. Fixtures,
other threads/processes, physical connection openings and latency are outside
the measurement. The full workflow count is SQLite evidence; native equivalence
here establishes the selection routine's one-statement behavior and correctness,
not identical whole-workflow totals on every engine.

The final capture is valid, complete and source-unchanged during execution. It
retains production currentness hooks and original test assertions. Settlement
succeeds, invocation custody closes, and all five cleanup receipts pass. The
report append is the only post-capture source-tree difference; its hash delta is
recorded in `verification.json` beside the capture.

Exact commands, logs, scoped patch, static checks and structural checks are in
`/private/tmp/brane-selection-acquisition-mx92qjfd`, indexed by that verification
record. Ten new native cases and thirteen SQLite regression/authority/boundary
cases pass, plus the measured MCP workflow. Ruff, scoped whitespace checks and
all five affected-directory structural checks pass. The owned MySQL, Oracle and
SQL Server containers and temporary fixture data were cleaned up; the existing
PostgreSQL fixture was preserved.

An additional legacy two-case run passes its direct-reader case but fails the
second case during shared-fixture setup because its retained storage owner has
closed. The saved pre-change reader and test reproduce the same failure; the
failure is preserved in `legacy-baseline-final.log`. It is not counted as a
passing suite. The earlier personal-turn fixture failures remain recorded above.
No exhaustive suite, release qualification or full native workflow measurement
was run. The remaining 201 calls are not established as a minimum: repeated
admission facts and catalog currentness, along with the other platform scenarios,
still require structural review and measurement.

### Connection-owned writer settings — 2026-11-02

R&D continuation. The same measured MCP invocation now performs **193 Python
`execute` calls and two `executemany` calls**, down from 201 executes and two
batches. Eight repeated SQLite writer-setup reads disappear. The change applies
to ordinary selected SQLite writers, independently of the OAuth or MCP feature.

Each writer previously rediscovered its database filename and busy timeout with
two PRAGMAs, although its physical connection owner had already established both.
The owner now hands those inert values through the exact live lease to its
transaction guard once. A setting change before that handoff invalidates the
offer and keeps the ordinary query path. Changes after handoff invalidate the
guard's known settings, including changes subsequently restored to their original
value. Escaped or ended leases cannot supply usable settings. Loss of an adopted
settings proof or failed restoration prevents physical reuse.

The original FIFO writer queue and total admission deadline remain. Waiting
writers still adjust SQLite's remaining lock budget and restore it before the
body. A zero-timeout writer needs no redundant timeout setters. The focused
regression demonstrates four setup executes becoming zero for a nonblocking
writer, and four becoming two for a waiting writer. Timeout values, retry
behavior, native transaction permits, authority checkpoints and uncertain commit/
rollback semantics are unchanged. This is the existing connection owner's
responsibility under ADR-175, not a new cache of permissions or a plugin API.

The correction is specific to SQLite's PRAGMA-based setup; PostgreSQL, MySQL,
Oracle and SQL Server have no code changes in this increment. Their native
mutation witnesses were not removed or replaced with assumptions. Extending
writer grant retention mechanically would add native witness queries on those
engines, so that approach was not implemented. Repeated admission facts still
need consolidation at their existing authority boundaries.

| Measured top-level phase | Previous executes | Current executes |
| --- | ---: | ---: |
| Reserve | 68 | 66 |
| Revalidate | 31 | 29 |
| Remote binding observation | 14 | 14 |
| Mark dispatch | 42 | 40 |
| Settle | 46 | 44 |
| Total | 201 | 193 |

The total comprises 143 read submissions, sixteen individual data writes and
34 connection/transaction-control submissions; two batches remain separate.
It is not a transaction count. The same invoking-thread window excludes fixture
activity, other threads/processes, physical connection opens and latency. Full
native workflow counts remain unverified; 193 describes this SQLite invocation.

Final capture: `/private/tmp/brane-mcp-structural-98td6953`. All 8,310 manifest files
match during execution; manifest SHA-256:
`12d5aa2117a737bb03f331bc74f3403c5835c9608921bd7346b1e2f8e9ab4a27`.
Command:

```sh
PYTHONPATH=/Users/ivansivak/dev/projects/branespace .venv/bin/python /private/tmp/brane-mcp-structural-98td6953/run.py
```

The capture is valid, complete and source-unchanged. Production currentness and
the original test assertions remain enabled. Settlement succeeds, invocation
custody closes, and all five cleanup receipts pass. The report append is the
only subsequent source-tree delta and is recorded in `verification.json`.

The focused verification passes 58 owner/queue cases, including six new cases
for call counts, settings invalidation, queue-budget restoration, restoration
failure, pre-handoff mutation and interleaved changes during an owner update.
Eight further authority/settlement/plugin-boundary cases pass: 66 distinct
passing checks plus the measured workflow. Ruff, scoped diff checks and all
three affected-directory structure checks pass. Exact commands, logs, patch and
baseline diagnostics are in `/private/tmp/brane-writer-settings-86_elvsu`, indexed
by the capture's verification record.

Two existing owner tests fail both before and after this change: one expects a
single retained transport although two are owned, and one instruments an older
reader path and indexes an empty observation list. The saved pre-change modules
reproduce both failures; they are preserved in `baseline-owner-failures.log` and
explicitly excluded from the 58 passing-case rerun, not treated as passing tests.
No exhaustive suite, release qualification or other-engine workflow rerun was
performed. Remaining admission/catalog repetitions and the cross-scenario/native
measurement gaps still prevent platform closeout.

### Ordinary model currentness routing — 2026-11-02

R&D continuation. The public Agent execution path was still selecting the
generic model-currentness implementation, despite the existing bounded selected
storage acquisition. This left separate helpers repeatedly acquiring Run, Job,
turn, Profile and grant evidence. Ordinary routing now uses that acquisition.
It returns detached raw facts for the existing host validators, acquires again
after participant callbacks, and retains the generic path for unsupported
compositions. No permission decision is cached. The selected storage contract,
plugin callbacks, registered capability policy, durable writes and independent
settlement remain in their original owners.

The comparison uses
`SelectedLaunchContract.test_public_launch_returns_only_a_committed_selected_run`
through the actual worker and synthetic model provider. The measured window is
`execute_function_tool_cli_launch`, **after initial consent**. Fixture setup,
preparation/initial consent, verification, cleanup and worker-process SQL are
outside this window. It is broader than the MCP invocation window below, but
is not the complete submission/preparation/execution total.

| Agent execution after initial consent | Previous executes | Current executes | Removed |
| --- | ---: | ---: | ---: |
| SQLite, one model call and one Move | 3,641 | 2,196 | 1,445 |
| PostgreSQL, one model call and one Move | 4,792 | 2,786 | 2,006 |

Both original-source comparisons first selected only the bounded model route
in the private harness. The final ordinary-source runs reproduce those exact
counts without route substitution. SQLite retains twelve batches. Individual
INSERT/UPDATE submissions are unchanged on both engines. One empty steering
transaction disappears: the same closed observation supplies fresh steering
facts, and the existing nonempty-input path retains its writer and atomic
receipt. These are driver submissions, not transaction counts. Cursor closes,
physical connection opens, wire round trips and engine-internal work are not
interchangeable; this capture does not measure physical opens or establish
latency improvement.

The original hosted model–MCP–model workflow also passes on ordinary source.
Its same invoking-thread MCP window remains **193 executes and two batches**.
This correction changes model-currentness work outside that smaller window.
Production currentness hooks and original assertions remain enabled; settlement
succeeds, invocation custody closes, and all five cleanup receipts pass.

All five databases pass four focused cases each: ordinary launch actually uses
paired detached observations; revocation from a participant callback prevents
model dispatch; a fresh retained-fact probe rejects projection-only deletion;
and unconfirmed cleanup publishes neither returned nor retained facts. Callback
execution is checked outside database acquisition custody. The MySQL, Oracle
and SQL Server fixtures use their real native drivers and are cleaned up after
the checks. Full workflow execute totals for those three engines remain unmeasured.

Seven additional generic-authority/uncertain-outcome/package-boundary checks
and two steering cases pass: **29 distinct focused passing cases**, plus the
three final measured workflow runs. Three broader SQLite composition tests
(Memory publication, accepted-attachment disclosure and unified native-tool
selection) fail with both the previous generic routing and the new routing,
with identical redacted diagnostics. The original-route comparison is preserved;
these failures are not counted as passes, and their causes remain unresolved.
Ruff, scoped whitespace checks and affected-directory structure checks pass.
No exhaustive suite or release qualification was run.

Evidence directory: `/private/tmp/brane-native-guard-mzbvaazx`. It contains the
before-files and scoped patch, six launch captures, native commands/logs,
`test-results.json`, structure checks and `verification.json`. The before and
candidate captures share 8,310 files with manifest SHA-256
`fd81cc3ce774ba73ef747df09b90abff41e1c290c567b52fda8f653ff4c09a7f`.
The final ordinary-source launch captures use
`f1660727f0cd95f89b1a56d6bb7c5cff34a5a91f363915c5531c4a151b18e1a4`.
The final MCP capture is `/private/tmp/brane-mcp-structural-_kdortmq`, with the
same final source manifest. Sources remain unchanged during every successful
capture. This report append is the only subsequent tree delta, recorded in the
verification index.

The user's objection to repeated native guard SQL is a design constraint for
the next structural work. Atomicity comes from the database transaction. The
extra witnesses currently detect callback mutation or transaction replacement;
that purpose does not justify repeated native queries in nested internal helpers.
Exact ownership and fixed callback-free acquisitions should enforce that path,
with native verification confined to real transaction/callback boundaries.
Fresh authority across separate operations remains necessary. The remaining
2,196/2,786 calls, repeated guard observations, inactive Context/Move-start
routes, broader scenario failures and native measurement gaps prevent closeout.

### Consolidated writer acquisition guards — 2026-11-02

R&D continuation responding to the repeated-guard design objection. Database
transactions already supply atomicity; the existing writer serialization supplies
concurrency exclusion. Native mutation witnesses serve a different purpose:
detecting writes or transaction replacement through participating code, including
writes rolled back to savepoints. That purpose does not justify repeating the
same native observation in every nested helper.

One fixed-Core clock acquisition previously performed six native observations.
Its operation now owns one before/after pair. Admission helpers validate local
owner, thread, scope and admission pins; the freshly acquired initial checkpoint
must still match the original admitted phase. The clock reader no longer opens
another guard interval inside that interval. Its other consumer, serialized
model-start observation, explicitly owns its original before/after checks.
The invocation-facts reader shared the admission helper; its admitted path now
likewise owns two observations instead of four. No permission decision is cached,
no mutation is acknowledged by a reader, and no plugin callback or capability
authority check is removed.

The same native test measures actual Python driver `execute()` submissions only
inside `observe_core_writer_reads`, within an **already admitted writer**.
Admission, fixtures, transaction entry/exit and cleanup are outside this window.
Two successive successful acquisitions reproduce each count:

| Database | Before | After | Remaining work inside the acquisition |
| --- | ---: | ---: | --- |
| SQLite | 1 | 1 | One clock query; mutation witnesses are in memory. |
| PostgreSQL | 7 | 3 | One clock query and two native observations. |
| MySQL | 15 | 7 | One clock query, two two-query observations, and the original two-query repeatable-writer check. |
| Oracle | 12 | 8 | One clock query, two native observations, and five namespace/profile eligibility queries. |
| SQL Server | 8 | 3 | One clock query and two native observations; the redundant active-writer query also disappears. |

The unchanged native eligibility checks above remain visible work, not claimed
irreducible lower bounds. These are acquisition counts, not complete requests,
physical connection counts, wire round trips, or transaction counts.

The same ordinary public Agent execution after initial consent passes with
**2,196 SQLite executes and twelve batches**, and **2,786 PostgreSQL executes**,
unchanged from the preceding increment. Each completes one model call and one
Move. Preparation/initial consent, fixtures, worker-process activity and cleanup
remain outside that measured execution window. The final hosted model–MCP–model
workflow also passes at **193 executes and two batches** in its invoking-thread
MCP window. Production hooks and original assertions remain enabled, settlement
succeeds, invocation custody closes, and all five cleanup receipts pass. This
increment does not reduce those complete measured windows. The corresponding
full-workflow totals for MySQL, Oracle and SQL Server remain unmeasured.

Focused verification passes 43 clock/source cases, sixteen invocation cases and
five callback/package-boundary regressions: **64 distinct cases**, plus the three
final measured workflows. All five native engines cover original admission,
acquisition mutation, owner/pin replacement, rolled-back acquisition writes and
serialized model-start mutation. The rollback case verifies that both the event
head and committed clock return to their earlier values while the native witness
still rejects the read. Invocation cases retain original facts and reject callback
writes, foreign turns and native transaction termination. Additional SQLite and
PostgreSQL checks cover revision replacement; callback/thread/reentry and custom
reader fallback checks also pass. Owned native fixture containers are removed.

The first composed attempts exposed a missed internal import during the helper
rename; its invocation consumer was corrected before the successful reruns.
Initial counter-test instrumentation also assumed every writer had an admitted
phase; the assertion now applies to the admitted case, while the ordinary writer
keeps its original behavioral assertions. These failures and their corrected
reruns are preserved, and failed workflow counts are excluded. Ruff, scoped
whitespace checks and all five affected-directory structure checks pass.
No timeout tuning, exhaustive suite or release qualification was performed.

Evidence: `/private/tmp/brane-writer-boundary-e5bhd2cb`, including before-files,
`change.patch`, exact `commands.json`, native before/after captures, failed and
successful workflow captures, diagnostics, structure checks and `verification.json`.
Final ordinary launch and MCP captures share the 8,310-file source manifest
SHA-256 `ab05b6aba2c76702625c89a2cc969390c4b4f1bbd16dedd300b5a9fd916bc900`.
Sources remain unchanged during those captures; this report append is the only
subsequent source-manifest delta.

This is a correction to redundant acquisition guards, not performance closeout.
The unchanged whole-workflow counts, remaining nested/generic acquisition paths,
inactive Context/Move-start routes and earlier unresolved composition failures
still require structural work. The three earlier failing Memory/contextual/unified
composition cases were not rerun in this increment.

### Shared Context acquisition on ordinary production paths — 2026-11-02

R&D continuation, prioritizing the larger shared source of repeated reads.
Isolated measurements on the same source showed that enabling only the existing
Move-start candidate removed 37 SQLite executes and 30 PostgreSQL executes;
enabling the three Context candidates removed 745 SQLite executes. This increment
therefore activates Context after adversarial correction. Move-start remains on
its original production route.

The ordinary compactor now uses the existing engine-neutral Context fact
acquisition for the known conversation and routing owners. Their validators
share the acquired settings, grants, ownership and selected Profile facts.
Private ownership checks use the existing typed canonical ownership graph;
they no longer reread the brane and creation event that graph already proves.
An inert empty host tool exchange opens no retention writer and publishes no
source or provenance. Nonempty exchanges retain their atomic retention path.
All five storage implementations use the same application-level routing.

An adversarial public-launch probe found that the inactive Context candidate
could bypass a replaced session-authority method. The generic route denied both
substituted compactor and conversation-owner callbacks, while the candidate
incorrectly reached the synthetic model. Before activation, eligibility was
restricted to the original host authority methods and exact owner bindings.
Eligibility is checked **after** the outer callback, which can replace a callback
as well as mutate durable state. Custom or replaced authority methods execute
through the original coherent read scope, without repeating the outer callback.
Regressions prove denial before model dispatch, including replacement performed
by the outer callback itself. No plugin permission decision is cached across
operations, and no capability or provider contract changes in this increment.

The final measurements use ordinary source, original test assertions and no
candidate route substitutions:

| Measured execution window | Before executes | After executes | Batches after |
| --- | ---: | ---: | ---: |
| SQLite public Agent launch after initial consent | 2,196 | 1,451 | 12 |
| PostgreSQL public Agent launch after initial consent | 2,786 | 1,884 | 0 |
| SQLite hosted model–MCP–model, MCP invocation window | 193 | 193 | 2 |

These are actual product Python driver `execute()` submissions. PostgreSQL's
1,882 nested driver-internal executes are excluded from its product total.
The launch window excludes initial preparation/consent, fixtures, worker-process
activity and cleanup. Each launch completes one model call and one Move.
The MCP capture keeps production currentness hooks, succeeds, closes invocation
custody and passes all five cleanup receipts. Its smaller window does not include
the Context savings. These counters do not measure physical connections, wire
round trips, transaction counts or latency. Complete corresponding launch totals
for MySQL, Oracle and SQL Server remain unmeasured.

Focused verification passes **41 distinct cases**: five per native engine,
nine additional Context application cases, five journal cases and two package
boundary cases. The native cases cover ordinary production acquisition with no
empty retention writer, compaction revocation between observations, rejection
after projection mutation or failed cleanup, independent routing/classifier
authority, and canonical typed ownership. The first SQL Server group skipped
the routing case because the disposable client lacked its plugin source mount;
the same case passes with the actual routing and compaction sources mounted
read-only. That skipped run remains separate evidence. The owned native fixture
containers are removed. Three final measured workflows also pass.

The three previously failing SQLite Memory/contextual/unified composition cases
were rerun and still fail, with the same recorded redacted diagnostics as the
earlier baseline comparison. Their causes remain unresolved; they are not counted
as passing verification. Ruff, all four affected-directory structure checks and
scoped whitespace checks pass. No timeout tuning, exhaustive suite, dependency
repinning or release qualification was performed.

Evidence: `/private/tmp/brane-move-start-activation-043r600l`, including isolated
candidate captures, the callback probe, before-files, `change.patch`, exact
`commands.json`, native results, composition failure comparison and
`verification.json`. All three final captures share the 8,310-file manifest
SHA-256 `83b5084817807d75091e1784ce2a70a31cea777b1fbba053b8823eb11611c376`.
Sources remain unchanged during those captures; this report append is their only
subsequent manifest delta.

This removes 745 SQLite and 902 PostgreSQL executes from the measured launch,
but is not performance closeout. The remaining totals are still excessive.
Repeated generic acquisition and guard paths, the inactive Move-start route,
the broader composition failures and native whole-workflow measurement gaps
remain open. Atomicity belongs to database transactions; a fresh permission
boundary does not justify repeated SQL inside each nested validator.

### Compaction checks owned by callback boundaries — 2026-11-02

R&D continuation of the same goal. A contents-free call-site trace reproduces
the 1,451-execute SQLite launch and identifies 27 compactor currentness calls.
Those calls include 80 nested currentness-probe statements for Context and its
parent model/Run authority. This is application repetition, not engine-internal
table access. The trace also identifies independent history/admission reads;
it does not establish that every remaining probe is necessary.

The shared compaction coordinator now separates local lifetime/handle validation
from authority acquisition. After its provider returns, it checks authority once,
validates plain result handles and coverage locally, then measures the resolved
units. Measurement completion still revalidates authority before publication.
The application measurement/summary adapters no longer repeat the coordinator's
entry check. Native request preparation retains its immediate model-disclosure
checks, and the journal retains its transactional publication authority checks.
No caller permission decision is retained between operations or plugin callbacks.

Provider result extraction is not assumed pure for arbitrary mappings: custom
mapping code and dictionaries with non-string keys retain the post-extraction
authority check. A regression revokes authority during result lookup and proves
that no final measurement or publication follows. Another revokes after final
measurement and proves no publication. Existing summary uncertainty, callback
lifetime, protected content, source coverage and no-retry checks remain enabled.
These are shared kernel/application changes; no concrete database, feature-plugin
identity or revised plugin contract is introduced.

The final ordinary public Agent launch has **21 compactor currentness calls**,
six fewer than the baseline, and preserves one model call and one completed Move:

| Measured execution window | Before executes | After executes | Batches after |
| --- | ---: | ---: | ---: |
| SQLite public Agent launch after initial consent | 1,451 | 1,427 | 12 |
| PostgreSQL public Agent launch after initial consent | 1,884 | 1,860 | 0 |
| SQLite hosted model–MCP–model, MCP invocation window | 193 | 193 | 2 |

Each launch reduction is 24 actual Python driver submissions. PostgreSQL's
1,858 nested driver-internal executes are excluded. The launch and MCP windows,
fixture exclusions, worker-process exclusions and original assertions are the
same as the preceding measurement. MCP completes with production currentness,
settled invocation custody and all five cleanup receipts. No physical connection,
latency or transaction-count claim follows from these counters.

Focused verification passes **36 distinct cases**: 26 compaction, native-request
preparation and durable preparation cases, plus ordinary launch and pre-dispatch
revocation on each of SQLite, PostgreSQL, MySQL, Oracle and SQL Server. The initial
unit run exposed an old fixture that constructed an incomplete compactor and
provided the former session interface; it now supplies the existing phase-session
contract and explicitly has no specialized Context owner. Its original snapshot
and revocation assertions pass. Failed diagnostics are retained. All owned native
fixture containers are removed. Three final measured workflows pass. Ruff, three
affected-directory structure checks and scoped whitespace checks pass.

Evidence: `/private/tmp/brane-admission-owners-pxmclj7a`, with the initial call-site
and driver traces, before-files, exact `commands.json`, focused/native logs,
`change.patch` and `verification.json`. The SQLite baseline manifest is
`6a7036d2db67275956ed3d0090032c1a93beaf6863b2c77eac271a48356d67dc`.
All three final captures share 8,310 files and manifest SHA-256
`42360e2e6f1a59ffdcdb59abd9cfd9c4630d1ea698bffeb8e897749ec3eacdeb`.
Sources stay unchanged during capture; this report append is the only subsequent
manifest delta.

The reduction is modest and does not resolve the excessive overall counts.
The larger remaining acquisition paths, generic Move-start route, three earlier
broader composition failures and whole-launch native measurement gaps remain
open. Those three composition failures were not rerun in this increment. No
timeout tuning, exhaustive suite or release qualification was performed.

### Ordinary SQLite sessions own their native transactions — 2026-11-02

R&D continuation of the same structural goal. Transaction atomicity comes from
the database. SQL polling does not establish it. The remaining native witnesses
protect a different property: whether a callback changed or replaced the
transaction whose facts are being reused. Their cost must not be confused with
necessary domain reads, and pure helpers should share their owner's evidence.

Ordinary SQLite conversation sessions owned the connection but did not install
the existing native transaction guard. Their transaction witnesses consequently
queried `PRAGMA main.schema_version`, and their transaction-local history cache
could not retain facts. A focused reproduction made nine SQL submissions for
three reads of the same history inside one transaction.

The provider now creates one transaction owner before admission, installs its
existing guard on an uncached native connection, and injects that same owner into
the session and repository snapshot helpers. Both pooled and standalone provider
sessions follow this path. Generic caller-owned connections keep their original
behavior. Repository methods can still acquire a snapshot when their caller has
not supplied one; those boundaries now go through the injected owner as well.
This is adapter wiring, with no kernel rule or feature-plugin contract change.

Repeated history reads and transaction checks now use local native state with
zero SQL while the owned transaction remains unchanged. Writes invalidate reuse,
including writes rolled back to a savepoint. Unowned COMMIT/ROLLBACK, DDL and
schema mutation attempts remain denied and invalidate the callback checkpoint.
Escaping a pooled native profile prevents retained-fact reuse. Uncached statements
preserve the existing one-use transaction permits. The guard retires before the
connection returns to the pool; a later transaction acquires fresh facts. No
permission decision is cached and no external effect crosses a DB transaction.

The same final measurement windows, fixture exclusions and original assertions
produce:

| Measured execution window | Before executes | After executes | Batches after |
| --- | ---: | ---: | ---: |
| SQLite public Agent launch after initial consent | 1,427 | 1,250 | 12 |
| PostgreSQL public Agent launch after initial consent | 1,860 | 1,860 | 0 |
| SQLite hosted model–MCP–model, MCP invocation window | 193 | 193 | 2 |

The SQLite difference is exactly 177 Python execute submissions: 85 schema-version
checks, 72 history-read statements, and 20 database-list/busy-timeout reads. Each
of the three canonical history statement shapes falls from 46 to 22 executions.
The existing guarded handoff of writer settings removes the two settings reads
per writer. No other statement count changes. PostgreSQL's 1,858 nested
driver-internal calls remain excluded. Executes are statements, not a count of
transactions, physical connections, wire round trips or engine table accesses.
No latency or connection-count improvement is claimed.

Both measured launches succeed with one completed Move. The MCP flow retains
production currentness, succeeds, closes invocation custody and confirms all
five cleanup receipts. The shared history-owner and atomic event/brane/relation
contracts pass on native SQLite, PostgreSQL, MySQL, Oracle and SQL Server.

Focused verification has 76 passing cases: 59 owner/session unit cases, two SQLite
launch/revocation cases, seven SQLite history/ownership cases, and the two native
contracts on each of the other four engines. Five new regression cases cover
SQL-free repeated reads/checkpoints, fresh subsequent transactions, rolled-back
writes, denied transaction/schema changes, escaped profiles and public repository
reads without an outer snapshot. The original owner/session run also has two
unresolved existing failures: a preparation-reader connection-profile count and
an instrumentation hook that no longer observes its acquisition. Both reproduce
with the pre-change provider session method restored. They are not silently
skipped or weakened. The additional public-reader fixture initially used invalid
routing/registry IDs; valid typed IDs pass. Failure logs are retained.

Evidence: `/private/tmp/brane-session-custody-etbu83b7`, including before-files,
`reproduction.log`, `statement-deltas.json`, exact `commands.json`, focused/native
logs, `change.patch` and `verification.json`. All three measurements share 8,310
files and manifest SHA-256
`62f0aa17b1db347ba299d5b7c9c9555230a8446a3aebc4bb48074aa0d1a9b4a9`.
Sources remain unchanged during each capture. Only the additional public-reader
regression and this report are added afterward; product sources still match the
capture. Ruff, 19 affected-directory structure checks and scoped whitespace checks
pass. All owned disposable native fixture containers are removed.

The overall counts remain excessive. This increment corrects an SQLite ownership
gap; it does not claim a new reduction on the other adapters. Whole-operation
acquisition consolidation, the generic Move-start route, the earlier three
Memory/contextual/unified composition failures, the two owner-test failures and
full-launch measurement on MySQL/Oracle/SQL Server remain open. The three earlier
composition failures were not rerun. No timeout changes, exhaustive suite or
release qualification was performed.

### Invocation acquisitions own their native checks — 2026-11-02

R&D continuation of the same structural goal. This implements ADR-175's existing
separation between a fixed acquisition and its pure host validators. Callback
intervals retain their original native checkpoint and authority checks. This is
neither a new permission cache nor a replacement for database atomicity.

Two overlapping paths were causing avoidable submissions. Host invocation reads
checked their native checkpoint before and after calling an acquisition that
already made both checks. Separately, the combined canonical Run/Job/delegation,
turn, identity and ownership query rejected read phases, forcing those phases
through individual repositories.

The existing storage operation now accepts the caller's opaque checkpoint and
validates that same checkpoint before and after acquisition. Host validators
retain local owner/selector checks and consume the detached facts without
repeating the native queries. The callback interval still captures its original
checkpoint and checks it at exit. It cannot adopt a new checkpoint after a
callback writes. Ordinary writers retain this protection even when they have no
admitted observation phase.

All five adapters also admit this acquisition inside an existing owned read
phase. A null writer scope alone is insufficient: the exact live read owner,
session, connection, admission, history and revision must match. Foreign owners,
expired checkpoints and previous read phases cannot be reused; read phases
cannot acknowledge writes. Canonical validation, custom-reader dispatch and
attachment/Memory fallbacks remain. No new connection, snapshot or transaction
is opened by the acquisition, and no feature-plugin SQL access is introduced.
The unreleased existing storage contract is updated in place.

The same final measurement windows, fixture exclusions and original assertions
produce:

| Measured execution window | Before executes | After executes | Batches after |
| --- | ---: | ---: | ---: |
| SQLite public Agent launch after initial consent | 1,250 | 1,170 | 12 |
| PostgreSQL public Agent launch after initial consent | 1,860 | 1,744 | 0 |
| SQLite hosted model–MCP–model, MCP invocation window | 193 | 193 | 2 |

SQLite's exact difference is 88 removed repository-read submissions and eight
additional combined acquisitions, saving 80 executes. Seventeen old statement
shapes decline; all other shapes retain their counts. PostgreSQL saves 116
executes overall. Its current meter reports statement shapes as unknown, so
this increment does not claim a per-statement PostgreSQL attribution. Its 1,742
nested driver-internal calls are excluded from the 1,744 product submissions.
These are Python execute counts, not transaction counts, physical connections,
wire round trips or database table accesses. No latency improvement is claimed.

Both measured launches succeed with one completed Move. The MCP flow retains
production currentness, succeeds, closes invocation custody and confirms all
five cleanup receipts. The unchanged MCP count is not presented as a reduction.

Focused verification has 133 passing cases: 107 native-owner/phase unit cases,
11 SQLite invocation contracts, three host callback/dispatch cases and three
contracts on each of PostgreSQL, MySQL, Oracle and SQL Server. The shared native
contracts cover equivalent facts in writer/readback/read phases, exactly two
native observations per acquisition, foreign/expired checkpoint rejection and
rejection of a callback write against the original checkpoint. Additional SQLite
coverage retains savepoint rollback, reentry/thread affinity, malformed facts,
custom readers, attachments, canonical ownership and revision protections.

One unit failure remains: the Oracle ordinary-facet fixture supplies a fake
connection without `cursor()`. It also fails with this increment's Oracle
checkpoint methods restored to their before versions. The complete 108-case
unit run and that reproduction are retained. The unowned-COMMIT integration
check now accepts SQLite's immediate native denial through the public storage
error and explicitly proves rollback and an unchanged event head.

One SQL Server rerun failed during disposable plugin-artifact staging, before
the database case, with a missing stage directory. The isolated rerun passes;
the original failure is retained and its filesystem cause is unresolved. The
first MCP attempt could not bind its loopback fixture in the sandbox; the run
with local-network permission passes. Neither failure was hidden by a skip or
timeout change.

Evidence: `/private/tmp/brane-operation-acquisitions-9od8_dc0`, including
before-files, exact `commands.json`, `statement-deltas.json`, focused/native logs,
`change.patch` and `verification.json`. All three final captures share 8,310
files and manifest SHA-256
`602f7f5742f5b72e5c81cdd45ce168f2913a8f78803d8a4c6de3a636684295ed`.
Sources remain unchanged during capture; only this report is appended afterward.
Ruff, 16 affected-directory structure checks, four package/import boundary
checks and scoped whitespace checks pass. All five disposable native containers
created for this increment are removed.

The full counts remain excessive. Whole-operation acquisition consolidation,
generic Move-start execution, the unchanged MCP path and whole-launch cost
measurement on MySQL/Oracle/SQL Server remain open. The earlier three
Memory/contextual/unified composition failures and two owner/session failures
were not rerun or closed here. This is focused conformance evidence, not release
qualification or completion of the platform-wide reduction.

### Model Move-start command and delegation acquisition — 2026-11-02

R&D continuation under ADR-175's existing operation-custody decision. Database
atomicity does not need application polling. The native witnesses in generic
callback paths detect transaction replacement or participant mutation; repeated
witness queries between known internal helpers remain structural overhead.
This increment activates the existing fixed model Move-start command for the
known host path. It introduces no new storage contract or architecture choice.

The host performs its original authorization in a read preflight. The command
then enters the selected adapter's serialized writer, validates complete
fixed-Core change evidence, exact parents, delegation, full Move prefix and both
policies, and applies the canonical Move/start/selection/intent writes. Private
inert command values replace application callbacks during those writes. Native
commit, cleanup, independent acknowledgement and subsequent effect authorization
remain. The model call occurs after the transaction ends. All five adapters use
the existing shared command implementation.

An adversarial probe found that the dormant candidate could bypass a customized
writer-specific authority callback by calling it in a read phase. The ordinary
path denied that probe; the candidate dispatched the model. Eligibility now
requires original host implementations and original bound authority callbacks.
Custom callbacks retain their writer invocation. Memory-bound and remote-presenter
paths also retain their original route. Three public-launch regressions cover
custom delegation, model and admission authority; all deny before model dispatch.
The original failed probe and its corrected result are retained.

The first activation measurement exposed a cost regression on SQLite:
1,170 to 1,174 executes. Its delegation-revision check still rebuilt the Run,
turn and private-ownership graph through individual readers. That check now
uses the existing complete invocation acquisition in the same owned phase, with
the original checkpoint and pure validators. The focused writer regression
reproduces 21 executes before the correction and passes at one afterward.
Custom readers and unsupported fact shapes keep their existing dispatch.

Final captures retain the same windows, fixture exclusions and original outcome
assertions:

| Measured execution window | Previous checkpoint executes | Final executes | Batches |
| --- | ---: | ---: | ---: |
| SQLite public Agent launch after initial consent | 1,170 | 1,156 | 12 |
| PostgreSQL public Agent launch after initial consent | 1,744 | 1,692 | 0 |
| SQLite hosted model–MCP–model, MCP invocation window | 193 | 193 | 2 |

SQLite's net reduction is 15 fewer SELECT/WITH submissions and one additional
PRAGMA submission; mutation and transaction-control counts do not change.
PostgreSQL saves 52 product executes. Its 1,690 nested driver-internal executes
are excluded, and its statement shapes remain unknown to this meter. These are
Python driver-entry counts, separate from transactions, physical connections,
wire round trips and engine table accesses. No latency claim follows.

Both measured launches succeed with one completed Move. The MCP invocation
succeeds with production currentness, closed invocation custody and five
successful cleanup receipts. All three final captures share 8,310 source files
and manifest SHA-256
`c00c9797cced0b9479e680fcd2b543847347d1e21c81ed946fd8fc7f7a988e48`.
Sources are unchanged during capture; this report is appended afterward.

Final focused verification passes 32 cases: 14 SQLite launch/authority/rollback
cases, two original model-path cases and four cases on each of PostgreSQL,
MySQL, Oracle and SQL Server. Each native adapter covers public launch with
exact committed events, policy change between preflight and writer, lost commit
reply without dispatch/retry, and caught-fragment failure with rollback. Four
package/import checks, Ruff, scoped whitespace checks and four affected-source
directory structure checks also pass. No timeouts were changed. All ten
disposable containers created across the initial and corrected checks are gone.

Evidence: `/private/tmp/brane-model-start-b9ey1e0i`; final captures and logs are
under `corrected/`. `commands.json`, `verification.json`, `change.patch`,
`statement-deltas.json`, before-files, the authority probe and the initial cost
regression preserve the sequence and exact scope. Only four product files, the
focused launch test file and this report differ from the preceding checkpoint.

The total counts remain excessive. Memory/remote/custom callback paths and
other whole-operation acquisitions remain open; MCP has no reduction here.
Whole-launch cost measurements on MySQL, Oracle and SQL Server remain absent.
Earlier Memory/contextual/unified, owner/session and Oracle fake-connection
failures were not rerun or closed. This is focused R&D conformance evidence,
with no exhaustive suite or release qualification.

### Complete Run graph acquisition — 2026-11-02

R&D continuation under ADR-175's existing operation-custody decision. Atomicity
belongs to the database transaction. Repeated queries between pure validators
are not an atomicity mechanism. Fresh authority after a callback or external
effect remains a separate obligation; this change preserves those boundaries.

The contents-free launch trace reproduced 1,156 SQLite executes and identified
197 inside full Run/model currentness acquisition. That supposedly closed
acquisition still fetched parents, turn history, private ownership and identity
through separate readers. It now uses the existing native invocation graph to
read the Job, Run, delegation, complete bounded Move prefix, canonical turn,
identity and private ownership in one statement. Profile, grant and preparation
facts retain their existing acquisition and validation. This is one graph query,
not a claim that the entire currentness operation uses one SQL statement.

All five selected adapters use the shared implementation. No kernel or plugin
contract changes. The original native decoders, canonical ownership validation,
history checks, candidate selection, additional contradictory Move row and
cleanup remain. Custom readers, attachments and unsupported history shapes
retain the original acquisition path; no authority decision is cached here.

| Same measured execution window | Previous executes | Final executes | Batches |
| --- | ---: | ---: | ---: |
| SQLite public Agent launch after initial consent | 1,156 | 1,095 | 12 |
| PostgreSQL public Agent launch after initial consent | 1,692 | 1,570 | 0 |
| SQLite hosted model–MCP–model, MCP invocation window | 193 | 193 | 2 |

Fixture activity is excluded. SQLite removes 23 WITH and 38 SELECT submissions;
PostgreSQL removes 23 WITH and 99 SELECT submissions. Mutation and transaction-
control counts are unchanged. PostgreSQL's 1,568 nested driver-internal executes
are excluded from its product total. These are Python driver-entry counts, not
transaction counts, connection counts, wire round trips or engine table accesses.
No latency claim follows.

Both launches succeed with one completed Move. MCP succeeds through the original
production currentness coordinator, releases invocation custody and confirms all
five cleanup receipts. All three final captures share 8,310 source files and
manifest SHA-256
`0e2f81e809d8f2b7d484482c5ec92d8e5c1fc6ffc4cf2e4aaae0e9d78a970b6f`.
Sources remain unchanged during capture; only this report is appended afterward.

Focused verification covers 30 SQLite currentness cases and five cases each on
PostgreSQL, MySQL, Oracle and SQL Server: 50 distinct passing cases. The new
cross-engine comparison proves equality with the original readers, one graph
execute, preservation and rejection of an extra Move, and custom-reader fallback.
Revocation, foreign principal and callback authority checks also pass. Six SQLite
retention cases initially failed eight assertions that watched the replaced
parent reader. Their corrected observation points retain the behavioral checks
for clock regression, projection deletion, selector changes, independent grant
revocation and failed cleanup. The first correction still watched a grant read
after ownership rejection; the final deletion test observes the fresh cold
snapshot and passes. Original failure logs are preserved.

Four package/import checks, Ruff, seven affected-directory structure checks and
scoped whitespace checks pass. All five disposable containers created here are
removed. Evidence, exact commands, source comparisons, initial failures and final
measurements are in `/private/tmp/brane-whole-acquisition-md7wosic`.

The totals remain excessive. Context ownership/turn acquisition, generic and
custom callback paths and remaining fixed-command work are still open. MCP has
no reduction in this increment. Whole-launch measurements on MySQL, Oracle and
SQL Server remain absent, and the earlier unresolved failures are not closed by
this focused work. No timeout tuning, exhaustive suite or release qualification
was performed.

### Shared scalar ownership acquisition — 2026-11-02

R&D continuation. Tracing Context preparation exposed a common substrate cost:
each scalar ownership lookup separately read its projection and canonical graph.
All five adapters now acquire both in one bounded statement through the existing
`get_owned` contract. The original canonical validator, private-principal filter,
deletion-exclusion reader, native observation guards and transaction boundaries
remain. A missing canonical brane remains an integrity failure, not an absent
ownership projection. No kernel/plugin API, authority cache or connection owner
changes. The shared SQL uses only fixed adapter columns and bound values.

The focused SQLite regression reproduces three executes before the change and
passes with two afterward: one existing exclusion query and one ownership query.
Canonical relation ambiguity, missing participants, mismatched events, missing
branes, foreign principals and callback mutation all retain refusal behavior.

| Same fixture-excluded execution window | Previous executes | Final executes | Batches |
| --- | ---: | ---: | ---: |
| SQLite public Agent launch after initial consent | 1,095 | 1,069 | 12 |
| PostgreSQL public Agent launch after initial consent | 1,570 | 1,544 | 0 |
| SQLite hosted model–MCP–model, MCP invocation window | 193 | 193 | 2 |

Each launch removes 26 SELECT submissions; mutation and transaction-control
counts are unchanged. Both succeed with one completed Move. MCP succeeds through
production currentness, releases its invocation owner and confirms five cleanup
receipts. PostgreSQL's 1,542 nested driver-internal executes are excluded. These
are Python driver calls, not transactions, connections or engine table accesses.

Focused checks pass 53 distinct cases: six ownership cases on every engine,
four Context cases each on SQLite/PostgreSQL, two Context cases each on the other
three engines, and nine SQLite application-authority cases. The final missing-
brane refinement is covered by the scalar test on every engine. Initial corrupt-
fixture attempts violated uniqueness and minimum relation-cardinality constraints;
corrected fixtures exercise the intended canonical mismatches. Their failure logs
and the original three-versus-two regression remain in the evidence directory.

Four package/import checks, Ruff, seven affected-directory structure checks and
scoped whitespace checks pass. All five disposable containers are removed. Final
captures share 8,310 source files and manifest SHA-256
`1a33c4f8ca574f0cb42ae3d1e4efac0e5dd38a2e827ed6ccd89748230f68322d`;
only this report is appended afterward. Exact commands, diffs, source comparisons
and results: `/private/tmp/brane-context-acquisition-h7mzv8xk`.

This improves a shared primitive; it does not finish whole-operation Context
acquisition or justify the remaining high totals. MCP has no reduction here.
Whole-launch costs on MySQL/Oracle/SQL Server and the earlier unresolved failures
remain unverified. No timeout tuning, exhaustive suite or release qualification.

### Shared Context conversation graph — 2026-11-02

R&D continuation. Context's fixed read previously reconstructed conversation
ownership and local turn custody through several independent readers inside the
same admitted snapshot. The five native adapters now share one bounded graph
acquisition. It reuses the identity already read by runtime authority and returns
conversation ownership, the conversation and its creation event, and the local
turn projection with its complete bounded lifecycle. Canonical ownership and
turn validators remain authoritative. The query retains ambiguity, lifecycle
overflow, attachment, history and exclusion evidence; its maximum is 17 rows.

This is an internal data-layer acquisition, with no kernel/plugin contract or
transaction-owner change. The existing native entry/exit checks bracket the
operation; pure validation does not add guard queries between helpers. Local
Basic and Agent turns use their original profile predicates. Routing retains its
independent attempt/profile and classifier/compactor authority. Remote-channel
turns still use the original function-tool canonical join, then reuse those rows
for private custody instead of loading them again. Custom readers, attachments
and restored histories retain the ordinary path. Runtime authority and Profile
acquisition remain separate, so the whole Context operation is not one execute.

| Same fixture-excluded execution window | Previous executes | Final executes | Batches |
| --- | ---: | ---: | ---: |
| SQLite public Agent launch after initial consent | 1,069 | 1,029 | 12 |
| PostgreSQL public Agent launch after initial consent | 1,544 | 1,500 | 0 |
| SQLite hosted model–MCP–model, MCP invocation window | 193 | 193 | 2 |

SQLite removes 36 SELECT and four WITH submissions; PostgreSQL removes 40 SELECT
and four WITH submissions. All mutation, transaction-control and batch counts
are unchanged. The measured Context currentness portion, including its nested
calls, falls from 216 to 176 on SQLite and 283 to 239 on PostgreSQL. These portions
are included in the launch totals, not additional calls. Both launches succeed
with one completed Move. MCP succeeds through production currentness, releases
its owner and confirms five cleanup receipts. PostgreSQL's 1,498 nested driver-
internal execute entries are excluded. No connection-count or latency claim is
made from these driver-call measurements.

Focused verification passes 49 distinct cases: seven Context cases on each of
SQLite, PostgreSQL, MySQL, Oracle and SQL Server; two shared Run/invocation graph
regressions on SQLite; nine SQLite application-authority cases; one real Basic
three-turn compaction workflow; and two real remote-channel Context workflows.
The new graph comparison returns exactly the original readers' facts in one
execute on every engine. Custom-reader dispatch, unexpected canonical lifecycle
facts, foreign principals, revocation, projection-only changes, failed cleanup
and independent routing grants retain their original denial behavior.

Four package/import checks, Ruff, eight affected-directory structure checks and
scoped whitespace checks pass. Disposable native fixtures are cleaned up. The
three final captures share 8,312 source files and manifest SHA-256
`de5976c8314ecdd4e11290dbccdc3c65be410c04f9973dcd165006540f61bfbc`;
only this report is appended afterward. Exact commands, scoped patch, statement
deltas and source comparisons: `/private/tmp/brane-context-graph-p7cswb0f`.

This increment does not justify the remaining high launch totals. Context
publication and other fixed-command acquisitions, remaining generic callback
paths and broader phase composition remain open. Whole-launch costs on MySQL,
Oracle and SQL Server are not measured here; earlier unresolved broad failures
are not reverified. No timeout tuning, exhaustive suite or release qualification.

### Context completion uses its committed result — 2026-11-02

R&D continuation. Context publication already commits the generation and terminal
completion event atomically. Preparation nevertheless called the progress writer
after publication, opening a storage-admission read and another writer merely to
reread that terminal event. Publication now returns the exact committed completion
record, including its canonical event sequence. Preparation uses that historical
result for the live completion notification. Publication authority, source
validation and final model-dispatch authority retain their existing boundaries;
the result grants no permission for a later effect. This is private application
composition shared by all selected adapters, with no kernel or plugin API change.

The journal also distinguishes a completed commit from subsequent session-cleanup
failure. A raised cleanup error or explicit unconfirmed cleanup receipt now
preserves an unknown outcome instead of returning success or an ordinary failure.
The already-committed completion remains durable. The original source reproduces
both defects under the new regressions: the completion notification disappears
when the redundant reopen is forbidden, and post-commit cleanup failures are
misclassified or ignored.

| Same fixture-excluded execution window | Previous executes | Final executes | Batches |
| --- | ---: | ---: | ---: |
| SQLite public Agent launch after initial consent | 1,029 | 1,006 | 12 |
| PostgreSQL public Agent launch after initial consent | 1,500 | 1,476 | 0 |
| SQLite hosted model–MCP–model, MCP invocation window | 193 | 193 | 2 |

Each launch removes two BEGIN submissions, one COMMIT and one ROLLBACK. SQLite
also removes eight SELECT, eight WITH and three PRAGMA submissions. PostgreSQL
removes ten SELECT, seven WITH, one DISCARD, one SAVEPOINT and one statement whose
leading verb is unclassified by the meter. INSERT, UPDATE and batch counts are
unchanged. Both launches succeed with one completed Move. MCP succeeds through
production currentness, releases its owner and confirms five cleanup receipts.
PostgreSQL's 1,474 nested driver-internal execute entries are excluded. These are
Python driver submissions, not transaction counts or database-internal table
accesses; no connection-count or latency claim follows.

Focused verification passes 38 distinct cases: four publication/rollback/cleanup
cases on each of SQLite, PostgreSQL, MySQL, Oracle and SQL Server; five SQLite
preparation cases; nine SQLite application-authority cases; a real Basic three-turn
workflow; two real remote-channel Context workflows; and the SQLite deferred-source
publication regression. The PostgreSQL fixture now captures the selected history
identity through its normal reader, correcting the two fixture-admission errors
exposed by the first native run. Four package/import checks, Ruff, two affected-
directory structure checks and scoped whitespace checks pass. The three newly
created MySQL, Oracle and SQL Server fixtures were removed; the existing PostgreSQL
fixture was reused.

The three captures share 8,312 files and manifest SHA-256
`0acfa3de61ef36959a3f852be82d37ead5f6deb084eaedff33473f0f28307f87`.
After capture, one test-only tuple unpack was updated for the private publication
result and its focused regression passed; this report was then appended. No product
source changed after capture. Commands, source comparisons, scoped patch and
statement deltas are in `/private/tmp/brane-phase-composition-vw7c5puu`.

The remaining high totals are not justified by calling repeated queries guards.
Native transaction-identity/local-mutation observations protect the existing
generic borrowed-callback contract; they do not supply database atomicity. Ordinary
fixed commands should have one transaction owner and share acquired facts between
pure helpers. Remaining guard placements need a concrete callback, authority or
commit-boundary justification. Eliminating redundant helper boundaries must retain
the admitted plugin callback protections, isolation and conditional-write rules.
This increment does not complete that wider correction. Whole-launch costs on
MySQL, Oracle and SQL Server and earlier unresolved broad integration failures
remain unverified. No timeout tuning, exhaustive suite or release qualification.

### Compaction callback authority has one owner — 2026-11-02

R&D continuation. The provider callback wrapper and `CompactionOperation` both
executed the same fresh authority guard before entering the operation. The wrapper
now delegates that check only when the original operation owns the exact same
guard. It continues to own callback lifetime, thread confinement and in-flight
cleanup. Different wrapper authority remains additional, ordinary callbacks retain
their wrapper guard, and customized operations retain ordinary dispatch. Replacing
the operation implementation or its guard after delegation fails before dispatch;
checking implementation identity does not invoke replacement descriptors.

The existing operation now requires the guard to return explicit `True`, matching
the wrapper's admission rule. Previously, its standalone path ignored false or
non-boolean results. This correction is necessary for the handoff to preserve
denial. No permission result is retained, and the original checks after measurement
and summarization remain. Summarization also reuses its already-admitted units
between pure helpers instead of repeating the same entry check. The plugin-facing
methods and selected storage interfaces are unchanged; no kernel abstraction or
database-specific exception was introduced.

| Same fixture-excluded execution window | Previous executes | Final executes | Batches |
| --- | ---: | ---: | ---: |
| SQLite public Agent launch after initial consent | 1,006 | 998 | 12 |
| PostgreSQL public Agent launch after initial consent | 1,476 | 1,468 | 0 |
| SQLite hosted model–MCP–model, MCP invocation window | 193 | 193 | 2 |

Each launch removes eight WITH submissions. Other statement categories, native
transaction boundaries and batch counts are unchanged. The launch exercises two
affected compaction callbacks; it does not need summarization, so the separate
summary-helper correction contributes no reduction in this window. Both launches
succeed with one completed Move. MCP uses production currentness, releases its
owner and confirms five cleanup receipts. PostgreSQL's 1,466 nested driver-internal
execute entries are excluded. No connection-count or latency claim follows.

Focused verification passes 64 distinct cases: 44 callback-authority, compaction,
preparation and connection cases; 15 application and connection integration cases,
including real Basic, Agent, routing and remote-channel workflows; and the native
routing/compaction callback case on SQLite, PostgreSQL, MySQL, Oracle and SQL Server.
The native case performs two callbacks with exactly two authority passes and then
revokes classifier authority; measurement remains denied before its callback runs.
Adversarial cases cover guard replacement, replacement descriptors, customized
callbacks, different authority owners, non-boolean results, revocation during
measurement, expired scopes, wrong threads and unrelated connection callbacks.
The original source reproduces duplicate entry checks and the ignored false-return
defect. Initial native counter failures included selection construction; the
corrected counter starts after construction and passes on all five engines.

Four package/import checks, Ruff, four affected-directory structure checks and
scoped whitespace checks pass. Created native fixture containers were removed;
the existing PostgreSQL fixture was reused. The three captures share 8,313 files
and manifest SHA-256
`71adef5f6ee6ecfec3fa48c7ea197b772ed4d5aa927e892078d81d4ffeeabc65`.
After capture, a test-only fixture import was changed to avoid duplicate unittest
discovery; that module's 12 cases pass. No product source changed after capture.
Commands, scoped patch, statement deltas and source comparisons:
`/private/tmp/brane-compaction-guard-ds6bhuy5`.

This removes a demonstrated ownership defect, not the larger remaining execution
cost. The modest measured reduction leaves whole-command transaction composition,
repeated command acquisitions and the wider scenario inventory open. Native
whole-launch costs on MySQL, Oracle and SQL Server and earlier unresolved broad
integration failures are not reverified. No timeout tuning, exhaustive suite or
release qualification.

### Context progress uses one writer command — 2026-11-02

R&D continuation, not release qualification or closure of the execution-cost goal.
The user's challenge to SQL-based transaction guards is valid: atomicity belongs
to the database transaction. PostgreSQL's existing native guard reads the native
transaction ID and transaction-local DML counters; it detects replacement or
unexpected mutation of a borrowed transaction, rather than polling for other
writers' commits. That explains its purpose at a callback boundary, but does not
establish that repeated probes inside trusted storage code are necessary.

`ContextJournal.record_progress` now uses one typed selected-storage command.
Previously it opened a general session, acquired read admission, and only then
started the writer and repeated admission. All five bundled adapters implement
the same command. The command acquires writer exclusion before current storage
admission, validates the original private owner, resource types, canonical
conversation-operation relation and status transition, appends the event, and
returns after native cleanup. No caller callback or session escapes. The original
status replay and transition rules now have one pure domain implementation shared
with the remaining journal operations. Repeated identical terminal reporting
remains idempotent; standalone completion still cannot replace atomic publication.

The external-history wrapper also exposes the command. Its original history
binding remains held through native cleanup, rejects a foreign requested history,
and reports an uncertain outcome if external custody cleanup fails after commit.
The native provider's original selection cannot be rebased by the optional history
expectation. Context progress does not acquire a new model permission: it must
still be able to persist cancellation or authority-denied status. Publication and
effect admission retain their separate current-authority rules and plugin boundaries.

| Same fixture-excluded execution window | Previous executes | Final executes | Batches |
| --- | ---: | ---: | ---: |
| SQLite public Agent launch after initial consent | 998 | 994 | 12 |
| PostgreSQL public Agent launch after initial consent | 1,468 | 1,466 | 0 |
| SQLite hosted model–MCP–model, MCP invocation window | 193 | 193 | 2 |

Both launches succeed with one completed Move. MCP retains production currentness,
closes its owner and confirms five cleanup receipts. PostgreSQL excludes 1,464
nested driver-internal execute entries. Each launch removes one BEGIN, one ROLLBACK
and two WITH submissions; PostgreSQL also adds two SELECT submissions. Those added
SELECTs are acquisition mutation checks: its fixed progress path currently makes
three callback-witness reads instead of the previous one. This is a net reduction
in admission work, **not closure of native guard overhead**, and must not be cited
as evidence that the remaining guard design is optimal.

A separate one-progress-append comparison, with fixtures outside both windows,
measures SQLite 30 → 25 and PostgreSQL 27 → 24 executes. These unpooled test providers
include connection configuration; they are not the pooled whole-launch scenario.
The before call uses the saved original journal method, and both variants verify
the exact committed result through independent readback. These measurements make
no connection-count, latency, per-page-refresh or other-engine cost claim.

Focused verification passes 81 distinct cases: 35 SQLite journal/preparation cases,
eight shared native cases each on PostgreSQL/MySQL/Oracle/SQL Server, and 14 external
history-admission cases. The additional SQLite history-pin run overlaps those 35.
Coverage includes no general-session acquisition during progress, forward/terminal
transition rules, foreign ownership and wrong conversation binding, original
history pins, rejection of caller-defined values before native entry, unexpected
read-side mutation rollback, failure after append, and native/external cleanup
failure after commit. The original journal method fails the new no-general-session
regression as expected. Four package/import checks, Ruff, four scoped structure
checks, changed-source line/parent inventory and scoped whitespace checks pass.

Two existing test problems remain explicit. The typed-ownership counter test
compares a cold and warm getter in one snapshot and fails 7 versus 4 with both the
original and current journal helpers; it was excluded from the final focused run.
The inherited storage-identity readback test supplies SQLite's `expected_identity`
field to PostgreSQL and SQL Server providers, raising TypeError before exercising
storage. The final shared native selection instead includes the new explicit
history-pin contract. Neither test was weakened or timeout-adjusted. The initial
implementation also exposed an observation-owner mismatch in generic read helpers;
acquisition now finishes before the fixed append phase, and the corrected path
passes the focused cases.

The three final captures share 8,317 files and manifest SHA-256
`039cc5eb583ba390193752e23fa2465e1f8f36b380e41034aeb3318a4e792429`.
All created native fixture containers were removed; the existing PostgreSQL fixture
was reused. Only this report changes after final capture. Commands, logs, exact
statement-category deltas, original-source reproductions and scoped patch:
`/private/tmp/brane-context-command-kag730vx`.

Remaining work includes the other Context journal writers, complete command fact
acquisition, and elimination or consolidation of unjustified internal guard probes.
The high whole-launch counts remain unacceptable as a completed architectural
result. Whole-launch costs on MySQL/Oracle/SQL Server, the wider scenario inventory
and earlier broad integration failures remain unverified in this increment.

### Local participant checks no longer reacquire admission — 2026-11-02

R&D continuation; the execution-cost objective remains open. The user's concern
about SQL guards exposed an ownership error in `RunStoragePhase.require`: its
helper-lifetime check also called full storage admission. After a legitimate
write, pristine-writer reuse stopped, and subsequent ledger getters repeatedly
queried admission. Transaction atomicity did not require those queries.

The existing session port now distinguishes `require_participant_lifetime` from
full `require_participants`. The former checks the exact local scope, thread,
transaction owner and same-session repositories without SQL. All five adapters
implement it; Run helpers use it. Run entry/exit validation and native transaction
boundaries retain full admission and the original history pin. Native callback
mutation/transaction-identity guards, current permission checks and effect/plugin
boundaries remain unchanged. No cached allow decision or cross-phase authority is
introduced. This implements ADR-175's existing operation-owned custody decision;
it creates no new durable owner or architecture decision.

The focused regression performs 60 helper lifetime checks after a real write and
observes zero driver calls on SQLite, PostgreSQL, MySQL, Oracle and SQL Server.
Restoring the saved original Run helper in that test produces 40 execute calls
and fails the regression. Foreign repositories, managers, scopes and threads and
retired phases still fail. A valid but foreign history pin is rejected at the
writer boundary and the event is rolled back; callback mutation witnesses also
continue to reject and roll back writes.

| Same fixture-excluded execution window | Before executes | After executes | Batches |
| --- | ---: | ---: | ---: |
| SQLite public Agent launch after initial consent | 994 | 984 | 12 |
| PostgreSQL public Agent launch after initial consent | 1,466 | 1,414 | 0 |
| SQLite hosted model–MCP–model, MCP invocation window | 193 | 193 | 2 |

Both launches succeed with one completed Move. MCP retains production currentness,
closes its owner and confirms five cleanup receipts. SQLite removes ten admission
WITH submissions. PostgreSQL removes 26 WITH and 26 SELECT submissions; its 1,412
nested driver-internal execute entries are excluded. Transaction control, writes
and batches are unchanged. In particular, each complete launch still submits 54
BEGINs, nine COMMITs and 45 ROLLBACKs. These are Python driver-entry measurements,
not table accesses, round trips, connection counts or page-refresh costs.

Verification: 53 distinct focused cases pass, including four shared real-store
cases on each engine, existing Run storage/callback/currentness/uncertainty checks
and participant-boundary tests. Four import/package checks, Ruff, eight scoped
structure checks and scoped whitespace checks pass. Review caught a regression
test that initially constructed invalid history inside its expected-error block;
it now constructs valid foreign history beforehand and proves the body reaches
exit. That corrected case passes on all five engines. The three measurements
precede this test-only correction; every measured product source file remains
unchanged. No product code changed after measurement. Native fixtures were removed;
the existing PostgreSQL fixture was reused. No timeout or release gate changed.

Commands, logs, source manifests, statement deltas, the original-method regression
and the scoped patch are in `/private/tmp/brane-guard-ownership-h1o1zbqd`. The measured
8,318-file manifest is
`db607e45aefab603aebd316885b1d4cf56a1ae9184cc71febabb4ec1a57bf074`.
This report is updated after verification. Whole-launch costs on the other three
engines and the broader preexisting integration failures were not rerun. Remaining
primary work includes the fragmented operation boundaries, repeated currentness
acquisition and other internal guards. These still-high counts are not an acceptable
completed architectural result.

### Generic writers acquire admission inside their transaction — 2026-11-02

R&D only. The same complete Agent launch trace exposed seven writers that first
opened an admission-only read transaction, then separately started and admitted
their writer. Run storage and Context journal writes now use the shared deferred
owner's generic transaction entry. Admission occurs under the native writer's
exclusion, with the original session's entry/exit checks. This installs no cached
authorization or fixed-command exemption. All five adapters already supply this
shared owner; plugin callback guards and captured storage/history pins remain.

Run storage also preserves a confirmed commit when subsequent owner cleanup
raises or returns an unconfirmed receipt: callers receive an unknown outcome,
never a false rollback receipt. Restricted OAuth owners reject this generic
entry before exposing a native session. Closing or reentering an active owner
cannot commit its pending write.

| Same fixture-excluded execution window | Previous executes | Final executes | Batches |
| --- | ---: | ---: | ---: |
| SQLite public Agent launch after initial consent | 984 | 966 | 12 |
| PostgreSQL public Agent launch after initial consent | 1,414 | 1,405 | 0 |
| SQLite hosted model–MCP–model, MCP invocation window | 193 | 193 | 2 |

Each Agent launch succeeds with one Move. BEGIN submissions decrease from 54 to
47 and ROLLBACK submissions from 45 to 38; all nine COMMITs remain. SQLite also
removes four WITH submissions. PostgreSQL removes one WITH but adds six SELECTs:
Context now enters the session's generic transaction, including its entry/exit
participant checks, instead of the transaction manager directly. This remains
guard overhead to examine, not proof that those checks are optimally implemented.
PostgreSQL's 1,403 nested driver-internal execute entries are excluded. MCP retains
production currentness, closes its owner and confirms all five cleanup receipts.
These are Python execute submissions, not table accesses or page-refresh counts.

Verification passes 93 distinct focused cases: 53 SQLite journal, Run storage and
restricted-owner cases; 12 currentness/model/uncertainty cases; and seven shared
native ownership cases on each of PostgreSQL, MySQL, Oracle and SQL Server. The
same seven native cases are included in the SQLite selection. Coverage includes
SQL-free repeated helper checks after real writes, foreign participants and
history, callback mutation rollback, reentry, owner closure and cleanup after
commit. Four package/import checks, Ruff, eight scoped structure checks and scoped
whitespace checks pass. The initial 54-case run also reproduces the already
documented cold-versus-warm typed-ownership counter failure (7 versus 4); the final
53-case selection explicitly excludes it without changing its assertion.

Commands, source manifests, content-free traces, native diagnostics and the scoped
patch are in `/private/tmp/brane-operation-boundaries-8it9rqmh`. All three measured
windows confirm unchanged source during capture. Disposable native containers
were removed; the preexisting PostgreSQL fixture remains. No timeout was tuned,
and no exhaustive suite or release qualification ran. Whole-launch measurements
for MySQL, Oracle and SQL Server remain outstanding.

The owner's guard-design challenge is valid: database atomicity and isolation
must carry transaction correctness. Repeated SQL probes at trusted helper/cache
accesses are not an acceptable substitute for clear ownership and invalidation.
The SQL Server generic active check and native cache witnesses still expose this
cost. Boundary checks detecting callback misuse serve a different purpose and
cannot undo a commit already performed by that callback. This slice removes
redundant transaction entry; it does not close that broader structural defect or
justify the remaining execute counts.

### The native writer owns admission; Run wrappers check their binding locally — 2026-11-02

R&D only. The Run wrapper repeated participant admission and canonical history
reads immediately inside a native session that already owns entry/exit admission.
It now checks its live scope and exact captured history locally. The generic
native writer retains full admission before yielding and before commit, plus the
existing callback mutation and transaction-identity guards. No permission result
is cached and no feature-plugin interface changes.

The deferred owner also captures its session and storage/history coordinates at
construction. It rejects changed coordinates before a writer starts and before
commit; a failed write cannot let a later transaction adopt a different binding.
This is local comparison, not a database probe. Native tests prove both changed
binding rejection and rollback of an invalid canonical history transition.

| Same fixture-excluded execution window | Previous executes | Final executes | Batches |
| --- | ---: | ---: | ---: |
| SQLite public Agent launch after initial consent | 966 | 948 | 12 |
| PostgreSQL public Agent launch after initial consent | 1,405 | 1,379 | 0 |
| SQLite hosted model–MCP–model, MCP invocation window | 193 | 193 | 2 |

Each launch still succeeds with one Move and submits 47 BEGINs, nine COMMITs and
38 ROLLBACKs. SQLite removes ten SELECT and eight WITH submissions; PostgreSQL
removes eighteen SELECT and eight WITH submissions. PostgreSQL excludes 1,377
nested driver-internal execute entries. MCP retains production currentness,
retires its owner and confirms five cleanup receipts. These are Python execute
counts; no connection, latency or page-refresh improvement is inferred.

Focused verification passes 112 distinct cases: 68 SQLite/context/Run/restriction
and consumer cases; ten shared native cases on each of PostgreSQL, MySQL, Oracle
and SQL Server; and model/compaction revocation scenarios on SQLite and PostgreSQL.
Reinstating the exact saved original methods fails both new duplicate-admission
and changed-binding regressions. Four package/import checks, Ruff, four scoped
structure checks and scoped whitespace checks pass. The previously documented
cold/warm typed-ownership counter test remains explicitly excluded and unchanged.
No exhaustive suite, release qualification or timeout tuning ran.

Commands, manifests, statement deltas, negative controls and the scoped patch are
in `/private/tmp/brane-writer-boundaries-hw9i0039`. All three measurement windows
confirm unchanged source during capture. Disposable native fixtures were removed;
the existing PostgreSQL fixture was retained. Whole-launch measurements on MySQL,
Oracle and SQL Server remain outstanding.

The preliminary trace in `/private/tmp/brane-read-cache-alb90buc` ruled out changing
the admitted read cache for this launch: its cache witnesses already use local
phase checks. No cache change was made. Remaining primary defects include repeated
storage checks in generic helper paths and fragmented read/currentness acquisition.
The execute counts remain excessive; this is verified progress, not completion of
the cross-scenario architectural correction.

### Session helpers reuse their writer's storage admission — 2026-11-02

R&D scope: remove repeated storage/history admission from the generic session's
active-scope helpers after a write, consistently across all five adapters. One
session-owned native transaction now retains its admission through a shared,
explicit local binding. Entry and successful exit still validate full storage
admission; helpers validate the exact session, scope, connection, transaction
manager, thread, participants and captured storage coordinates. Bare transaction
manager callers retain full admission. Explicit participant validation, callback
checkpoints, authorization, commit/rollback and unknown-outcome handling remain.
No kernel port, plugin capability or persistent schema changed.

The user correctly challenged repeated native transaction queries as a design
problem. Atomicity belongs to the database transaction; isolation and concurrency
invariants require the appropriate database mechanisms. A query detecting a
premature commit cannot undo it. Repeated checks must not substitute for exclusive
transaction ownership. This correction removes duplicate storage admission, but
does not claim to finish that ownership review or justify the remaining guards.

The common real-engine regression appends an event, invokes the session helper
twenty times, commits and reads the event back. It observes exactly two full
admission calls, at entry and exit. The twenty helpers issue zero Python execute
calls on SQLite, PostgreSQL, MySQL and Oracle. SQL Server retains twenty native
transaction-identity queries: its generic callback path still verifies native
ownership on each access. This is recorded remaining overhead, not the target
architecture. Removing those queries alone would leave the existing callback
and native-failure contracts unprotected. Ordinary plugin ports do not thereby
gain access to native transaction control.

The same fixture-excluded public measurements, with ordinary production routing:

| Scenario | Previous executes | Current executes | Current executemany |
| --- | ---: | ---: | ---: |
| SQLite public Agent launch, one completed Move | 948 | 946 | 12 |
| PostgreSQL public Agent launch, one completed Move | 1,379 | 1,371 | 0 |
| SQLite composed MCP invocation | 193 | 193 | 2 |

SQLite removes two WITH submissions; PostgreSQL removes four WITH and four SELECT
submissions. Both launch scenarios retain 47 BEGINs, nine COMMITs and 38 ROLLBACKs.
PostgreSQL separately records 1,369 nested driver-internal execute entries, which
are excluded from the product count. MCP succeeds with production currentness,
its invocation owner retired and all five cleanup receipts confirmed. All three
captures verify unchanged source. These are Python execute counts, not transaction
counts, and establish no page-refresh, connection-count or latency claim.

Focused verification passes 137 distinct cases: thirteen common contracts on
each of the five engines; ten session-participant boundary cases; 58 Run,
context, restricted-owner and consumer cases; and four public model/compaction
revocation cases on SQLite and PostgreSQL. Reinstating the exact saved original
SQLite helper fails the new duplicate-admission regression. Four import/package
checks, Ruff, seven scoped structure checks and scoped whitespace checks pass.
The previously documented cold/warm typed-ownership count test remains excluded
and unchanged. No exhaustive suite, release qualification or timeout tuning ran.

Exact commands, source manifests, safe diagnostics, statement deltas, the negative
control and scoped patch are retained in
`/private/tmp/brane-admitted-helpers-cs8ttrkt`. The disposable MySQL, Oracle and SQL
Server fixtures were removed; the existing PostgreSQL fixture was retained.
Whole-launch measurements on MySQL, Oracle and SQL Server remain outstanding.
Fragmented read/currentness acquisition and repeated native guards remain open
structural work. The small launch reduction is not evidence that these totals
are justified or that the overall correction is complete.

### Saved Agent profile reads acquire bounded sets — 2026-11-02

R&D scope: canonical saved Agent profile lookups previously fetched the current
event tail, mutable projection and ordered tool bindings separately. Listings
repeated those reads per profile. All five adapters now share one bounded set
query, using each adapter's original event-matching semantics and existing
projection, binding and canonical-event validators. One batch selects at most
sixteen profiles, two canonical events per profile and thirty-three binding rows
including the overflow witness. Validation stays in requested order: corrupt
later candidates do not invalidate an earlier requested page, and requesting
the corrupt record still fails. No authorization result is cached, and kernel
ports, plugin boundaries, transactions and persistent schemas are unchanged.

The shared real-engine contract verifies one execute for an exact lookup and
two for a three-profile page inside an admitted read (identity page plus one
fact batch). Forcing a two-profile batch yields three executes for that page.
These counts exclude fixture setup and outer transaction admission. The tests
also preserve Unicode values, complete binding records, order and canonical
tail rejection across SQLite, PostgreSQL, MySQL, Oracle and SQL Server.

The challenge pass rejected the first query's full-history window ranking. An
indexed SQLite diagnostic with 5,000 matching versions required 445,611 VM steps
for that candidate versus 63 for the original top-two event lookup. The final
query keeps an explicit native top-two selection for each member of the batch
inside the single statement. A focused scaling regression compares twenty with
5,000 versions; reinstalling the rejected query fails it. Reinstalling the exact
saved original reader also fails the new execute-count regression. This is a
bounded query correction, not a claim about all native query-plan costs.

The same production-route, fixture-excluded measurements now report:

| Scenario | Previous executes | Current executes | Current executemany |
| --- | ---: | ---: | ---: |
| SQLite public Agent launch, one completed Move | 946 | 920 | 12 |
| PostgreSQL public Agent launch, one completed Move | 1,371 | 1,345 | 0 |
| SQLite composed MCP invocation | 193 | 193 | 2 |

Each launch replaces thirty-nine scalar SELECT submissions with thirteen set
queries: twenty-six fewer executes. Both retain 47 BEGINs, nine COMMITs and
38 ROLLBACKs. PostgreSQL separately records 1,343 nested driver-internal execute
entries, excluded from the product total. MCP retains production currentness,
succeeds, retires its invocation owner and confirms all five cleanup receipts.
All three final captures verify unchanged source.

Focused final verification passes 36 cases: 24 SQLite profile/canonical/storage
cases, two shared profile contracts on each of the other four engines, and four
public model/compaction revocation cases on SQLite and PostgreSQL. Four package
checks, Ruff, seven scoped structure checks and whitespace checks pass. An earlier
broader historical-family selection produced eleven errors and three skips;
the saved original reader reproduced them, including missing selected-storage
metadata and missing canonical fixture facts. These tests were not repaired or
counted as passing. No exhaustive suite, release qualification or timeout tuning
ran. Whole-launch measurements on MySQL, Oracle and SQL Server remain unrun.

Commands, source manifests, final and initial measurements, safe native logs,
the history-work diagnostic, both negative controls and the scoped patch are in
`/private/tmp/brane-profile-sets-d81gdb06`. Disposable native fixtures were removed;
the existing PostgreSQL fixture was retained. Remaining primary work includes
fragmented fact acquisition and excessive generic native guards. The whole
cross-scenario architectural correction remains unfinished.

### Ordinary writer scope checks use local custody — 2026-11-02

R&D continuation. SQL Server's generic writer guard previously queried native
transaction identity on every ordinary scope check. Its exact adapter-owned
connection now records statement failures; the transaction owner retains the
last validated failure generation. Ordinary checks validate local scope,
connection, thread and lifetime without SQL. A reported failure requires native
revalidation before further work. Raw-handle exposure and unowned native handles
retain the conservative path. Callback mutation witnesses and original-owner
validation at commit/rollback remain explicit. No kernel port, plugin authority,
schema, connection-opening policy or accepted transaction semantics changed.

The owned cursor also consumes all result-set completions before reporting
success. Otherwise a native error after the first result could escape failure
tracking. Real-engine cases cover a recoverable error, an aborted transaction,
an abort reported after an initial row, and raw transaction replacement. The
aborted cases reject a following write before it can run in autocommit mode.
The existing unknown-outcome classification remains intact. SQL Server can
abort either a statement or its enclosing transaction depending on the error
and session policy; these outcomes must remain distinct
([Microsoft: XACT_ABORT](https://learn.microsoft.com/en-us/sql/t-sql/statements/set-xact-abort-transact-sql)).

The same shared test now requires zero executes for twenty session helper calls
after a real write on **SQLite, PostgreSQL, MySQL, Oracle and SQL Server**. SQL
Server previously issued twenty. Full session admission still occurs at entry
and successful exit; bare transaction-manager callers retain their existing
admission contract. The correction does not remove generic read-snapshot guards
or claim that all remaining native checks are necessary.

| Fixture-excluded execution window | Comparison executes | Current executes | Current executemany |
| --- | ---: | ---: | ---: |
| SQLite public Agent launch, one completed Move | 920 | 920 | 12 |
| PostgreSQL public Agent launch, one completed Move | 1,345 | 1,345 | 0 |
| SQLite composed MCP invocation | 193 | 193 | 2 |
| SQL Server public Agent launch, one completed Move | 4,190 | 3,903 | 0 |

The SQL Server comparison restores the exact saved original `require_active`
and `require_readable` methods **only inside the measured action**, using the
same current public test and fixture construction. It isolates this guard
correction, rather than claiming a whole-version historical baseline. Exactly
one SQL shape changes: the ordinary writer identity query falls from 295 to
eight submissions, removing 287 executes. Other statement counts are identical.
Both variants succeed with one completed Move. No latency or physical connection
count claim follows. PostgreSQL excludes 1,343 nested driver-internal execute
entries. MCP uses production currentness, retires its owner and confirms all five
cleanup receipts. All five captures verify unchanged source while running.

Final focused verification passes 151 distinct cases: 82 native control-flow,
connection ownership/outcome and statement cases; thirteen shared contracts on
each of the five engines; and four additional SQL Server failure cases. Four
package/import checks, Ruff, four affected-directory structure checks and scoped
whitespace checks pass. Restoring the original guard fails the zero-query test;
removing failure revalidation fails the caught-abort test. Review also tightened
failure assertions so a later unknown cleanup outcome cannot mask a missed
access-boundary rejection. The revised unit tests and affected native case pass.

The first native pass exposed a test-fixture assumption: the conversion error
chosen as a recoverable error actually ended its transaction. The corrected
case raises a non-aborting native error; separate early/late abort cases retain
their original failure behavior. Initial evidence is preserved. Earlier
documented broad integration failures were not rerun or resolved in this pass.
No exhaustive suite, release qualification or timeout tuning ran.

Captures share 8,319 source files and manifest SHA-256
`cee443a8e9d297f7a7c6345971dcce318b8c095f78b02213fd7d416217a6fb59`.
Only assertion strengthening in two test files and this report changed afterward;
product source is unchanged. Exact commands, manifests, before copies, scoped
patch, initial/final native diagnostics, negative controls and the SQL Server
statement breakdown are retained in `/private/tmp/brane-native-owner-5r52l4ck`.
All created native fixtures were removed; the existing PostgreSQL fixture remains.

**The remaining 3,903 SQL Server calls are excessive.** The capture includes
564 snapshot identity/mutation-witness queries, repeated read admission and
connection reset work. Closed fact acquisitions still compose generic snapshot
and confirmation machinery; these and repeated currentness acquisition are the
next structural targets. Whole-launch measurements on MySQL and Oracle remain
unrun. This is verified progress, not completion of the cross-scenario goal.

### Fixed model/context reads share one snapshot owner — 2026-11-02

R&D continuation of the transaction-polling correction. Cold function-tool and
context fact acquisitions previously composed a general callback-capable read
phase, a separate committed-clock read, and independent confirmation. The two
fixed readers now use one private acquisition owner. Admission and the complete
committed clock are read at the same snapshot cut. Nested pure validators use
local scope, connection, thread and history checks instead of native SQL polling.
The enclosing owner still validates its original native snapshot and completes
cleanup before returning facts or publishing retained candidates.

This helper is private to the data layer and has two concrete consumers shared
by all five adapters. Public kernel ports, plugin boundaries, canonical facts,
revocation decisions and callback-capable phases are unchanged. Generic callbacks
keep their original native mutation witnesses and independent confirmation.
Retention still requires a fresh complete-clock observation at each acquisition;
no allow decision, TTL, driver handle or callback is cached.

| Fixture-excluded execution window | Previous executes | Current executes | Current executemany |
| --- | ---: | ---: | ---: |
| SQLite public Agent launch, one completed Move | 920 | 902 | 12 |
| PostgreSQL public Agent launch, one completed Move | 1,345 | 1,300 | 0 |
| SQLite composed MCP invocation | 193 | 193 | 2 |
| SQL Server public Agent launch, one completed Move | 3,903 | 3,813 | 0 |

All four captures use ordinary production routing and verify unchanged source
while running. Fixtures are outside the measured windows. PostgreSQL excludes
1,298 nested driver-internal executes. MCP uses production currentness, retires
its owner and confirms all five cleanup receipts. These counts are application
execute submissions, not database-internal reads, transaction counts, physical
connections or latency measurements.

SQLite removes eighteen executions: nine cold acquisitions each replace separate
admission, clock and confirmation reads with one combined admission/clock read.
The native adapters also avoid repeated snapshot-witness checks in nested pure
validators. SQL Server removes ninety executes: snapshot-witness submissions
fall by thirty-six, seven other statement shapes fall by nine submissions each,
and combined admission/clock submissions increase by nine. The full normalized
statement delta is preserved; other statement counts are unchanged.

Focused verification passes 49 distinct cases: fifteen each on SQLite and
PostgreSQL, six each on MySQL and Oracle, and seven on SQL Server. All five
engines pass the same zero-driver-call assertion for twenty repetitions of
nested checkpoint/coherent-read/unchanged validation. Coverage also exercises
single ownership without independent confirmation, changed history pins,
revocation, failed cleanup and withholding retention. Additional SQLite and
PostgreSQL cases cover projection-only changes, customized readers, changed
canonical lifecycle and revocation between public model/context observations.
SQL Server rejects runtime-permitted DML rolled back to a savepoint before any
facts escape. Four package/import checks, Ruff, six affected-directory structure
checks and scoped whitespace checks pass.

Three negative controls fail at the intended assertions: restoring either old
cold reader calls the forbidden generic read path; restoring nested native
witness polling fails the zero-driver-call check on PostgreSQL. The first SQL
Server injection targeted a protected table and failed before exercising the
exit guard. Its evidence is preserved; the corrected test uses an existing
runtime-updatable table and passes without weakening the expected rejection.
The first MCP capture attempt was denied its localhost fixture socket by the
sandbox before the measured invocation; the authorized rerun succeeds.

Exact commands, executed cases, source manifests, before copies, scoped patch,
initial/final diagnostics, statement deltas and negative controls are in
`/private/tmp/brane-fixed-facts-gfwj35ui`. The captures cover 8,319 source files;
only the corrected SQL Server test injection and this report differ from the
earlier captures. Product source is identical across all final captures. All
created native fixtures were removed; the existing PostgreSQL fixture remains.
No exhaustive suite, release qualification or timeout tuning ran. Previously
documented broad integration failures remain unresolved and were not rerun.

**The remaining totals are still excessive.** This closes the repeated native
checks inside these two fixed fact acquisitions, not the cross-scenario goal.
The SQL Server capture still contains 528 snapshot identity/mutation-witness
queries. In particular, sixty-four retained-fact freshness probes account for
1,536 executes, or twenty-four per probe. Reducing their transaction/session
setup and composing overlapping model/context authority acquisitions are the
next structural targets; their remaining cost is not declared necessary.
Whole-launch measurements on MySQL and Oracle remain unrun.

### Fixed freshness probes stop polling transaction witnesses — 2026-11-02

R&D continuation prompted by the transaction-polling design challenge. Database
atomicity and isolation govern an owned transaction. Repeated native queries
between private, fixed SELECTs do not improve that contract. Freshness of raw
facts retained from an earlier transaction is a separate obligation: the next
acquisition still reads complete protected change evidence before reusing them.

The selected MySQL, Oracle and SQL Server adapters now run that small freshness
probe as a private fixed program. It acquires native context and structural
generation together, reuses an audited structural profile only under the same
existing owner and generation, reads canonical admission and the complete clock,
and returns only after acknowledged cleanup. The shared generation decoder is
unchanged validation extracted from the existing maintenance reader. SQLite and
PostgreSQL retain their existing fixed-statement path. No kernel or plugin port,
authority decision, schema, generic callback guard or connection budget changed.

SQL Server acquires its two shared maintenance locks before starting the
snapshot. Entry and cleanup controls each use one driver submission; an
unconfirmed entry retires the transport without guessing whether to roll back.
Partial lock acquisition is released by discarding that private transport.
Oracle retains the existing shared maintenance locks and exact enabled-role
identity. MySQL retains one fresh post-rollback generation read because its
user locks have no shared mode: a completed maintenance interval must not hide
behind an older repeatable-read snapshot. None of these programs polls in a loop
or accepts an application callback.

| Fixture-excluded execution window | Previous executes | Current executes | Current executemany |
| --- | ---: | ---: | ---: |
| SQLite public Agent launch, one completed Move | 902 | 902 | 12 |
| PostgreSQL public Agent launch, one completed Move | 1,300 | 1,300 | 0 |
| SQLite composed MCP invocation | 193 | 193 | 2 |
| SQL Server public Agent launch, one completed Move | 3,813 | 2,661 | 0 |

The SQL Server launch still makes sixty-four freshness acquisitions. Their
combined cost falls from 1,536 to 384 executes, exactly twenty-four to six per
probe, accounting for the whole 1,152-call reduction. Warm focused probes also
measure six executes on MySQL and twelve on Oracle with no enabled roles;
Oracle reads the exact role set when roles are enabled. Those native counts
include borrower cleanup and exclude fixture setup. MySQL and Oracle also call
the driver's rollback method once; that is recorded separately from execute.
Their whole-launch totals have not been measured in this pass.

This reduction includes both eliminated queries and batched controls. The 320
generic SQL Server transaction identity/mutation-witness queries disappear.
The 192 standalone transaction-state queries disappear while entry/exit state
assertions remain inside the control batches. Lock acquisition, release and
custody checks are composed into those batches; they are not claimed to have
vanished from the database. Separate structural-head and maintenance-phase reads
become one query. The normalized statement delta is retained. Other statement
counts are unchanged. These are Python execute submissions, not counts of
transactions, internal database work, physical connections or elapsed time.

Focused verification passes 51 distinct cases: seven each on SQLite and
PostgreSQL, ten each on MySQL and Oracle, and seventeen on SQL Server. All five
exercise grant revocation between callbacks, independent revocation, raw-fact
detachment, projection-only deletion, complete selectors and failed cleanup.
The native probes additionally re-audit changed structural generations and
withhold results after a lost rollback acknowledgement. SQL Server exercises
foreign transactions, implicit transaction mode, lost BEGIN replies, both
maintenance conflicts, partial lock acquisition, lost maintenance custody and
delayed native errors. MySQL detects maintenance completed inside the old
snapshot interval; Oracle preserves enabled-role identity. Four package/import
checks, Ruff, five affected-directory structure checks and scoped whitespace
checks pass. Initial SQLite and PostgreSQL probe-fixture setup mistakes were
corrected and their failure diagnostics retained; they were not product failures.

All four workflow captures pass with ordinary production routing and unchanged
source during capture. PostgreSQL excludes 1,298 nested driver-internal executes.
MCP retires its owner and confirms all five cleanup receipts. Exact commands,
case lists, before copies, source manifests, scoped patch, native diagnostics,
per-probe counts and statement deltas are in
`/private/tmp/brane-fresh-probe-_kh1p6lt`. The 8,319-file capture manifest differs
from the final source only by this report addition. Created native fixtures were
removed; the existing PostgreSQL fixture remains. No exhaustive suite, release
qualification or timeout tuning ran. Previously recorded broader integration
failures remain unresolved.

**The remaining total is still excessive.** Model currentness acquires facts on
both sides of participant callbacks, and context currentness then acquires
overlapping facts separately. The next structural work is to compose those
acquisitions while preserving actual plugin callback boundaries and fresh
authority at each effect. The built-in computer inspection itself enters a
plugin callback gate and inspects mounted resources; its method name alone
does not justify treating it as a pure no-op. This pass reduces each probe's
cost; it does not claim that all sixty-four probes, or the remaining 2,661
executes, are necessary.

### Model and context share the post-callback acquisition — 2026-11-02

R&D continuation of the transaction-guard design challenge. Native transaction
atomicity, isolation and authority freshness have different responsibilities.
Queries between private, controlled statements do not strengthen atomicity. A
query after a callback has committed cannot restore the original transaction.
Transaction control belongs to the owner; the existing generic callback guards
are not, by themselves, a justification for their cost. Fresh committed change
evidence for facts retained from an earlier transaction remains a distinct
requirement. This pass removes an overlapping acquisition, without claiming that
every remaining callback boundary or native witness query is necessary.

The existing model currentness request can now include the exact conversation
context selectors. All five selected adapters acquire those raw fact sets under
one private read and cleanup boundary. The model guard still validates before
and after its actual participant callbacks; only its final acquisition includes
context. Both application consumers run their own authority checks after cleanup.
No permission verdict, callback or live database handle is shared or retained.
Routing context and customized authority callbacks keep their existing paths.

Composition requires the same selected provider, history, principal,
conversation, accepted turn identity, selected Profile and process generation.
Context retains the original claim while model execution has a later revision
bound to the Run. An initial candidate incorrectly required those whole records
to be equal and failed the real launch. The corrected request compares their
stable acceptance coordinates; the existing model and context validators still
validate their respective current canonical records. A callback that replaces
context authority causes the original authority dispatch to run and deny when
appropriate. Nested context selectors participate in retained-key equality;
acquisition UUIDs are rebound without changing their authority selectors.

The first passing candidate removed freshness probes but unnecessarily reloaded
the model subset whenever the combined cache entry was absent. SQLite improved
only from 902 to 900 executes. The final reader checks any retained model subset
against the complete clock already acquired by the private combined read, then
loads only the missing context facts. That comparison performs no additional
SQL. Model and combined candidates remain bounded by the existing owner and
publish only after successful cleanup. The failed launch and intermediate
900-call capture are retained as failure/design evidence.

| Fixture-excluded execution window | Previous executes | Current executes | Current executemany |
| --- | ---: | ---: | ---: |
| SQLite public Agent launch, one completed Move | 902 | 880 | 12 |
| PostgreSQL public Agent launch, one completed Move | 1,300 | 1,278 | 0 |
| SQL Server public Agent launch, one completed Move | 2,661 | 2,529 | 0 |
| SQLite composed MCP invocation | 193 | 193 | 2 |

Freshness probes fall from 64 to 42. SQLite and PostgreSQL each eliminate 22
submissions of the same probe statement; every other statement count is
unchanged. SQL Server eliminates 22 six-submission probes, accounting for all
132 removed executes. This is acquisition reuse, with no new batching and no
change to the native transaction guards in this pass. These are Python execute
submissions, not transaction counts or internal engine reads. PostgreSQL's 1,276
nested driver-internal executes remain excluded. All three Agent captures finish
one Move successfully. The production MCP capture retains its original
assertions, retires its owner and confirms all five cleanup receipts.

Focused verification passes 25 storage cases, five on each supported database:
composed versus separate facts, complete selectors/private scope, failed probe
result and projection-only invalidation, revocation during a participant
callback, and independent grant revocation. Six application cases cover real
launch without a standalone context acquisition, compaction revocation before
the model effect, custom callbacks, replacement before and during the combined
callback, and substituted session authority. Six architecture/ADR checks, Ruff,
15 affected-directory structure checks and scoped whitespace checks pass.
Native MySQL and Oracle whole-launch totals remain unmeasured in this pass.
No exhaustive suite, release qualification, timeout tuning or source repinning
ran. Previously recorded broader integration failures remain unresolved.

The four workflow captures use ordinary production routing and unchanged source
during capture. Exact commands, case lists, before copies, manifests, the scoped
patch, statement deltas, diagnostics and cleanup results are in
`/private/tmp/brane-composed-context-z_s02xh7`. The capture manifest differs from
final source only by this report addition. Created native fixtures were removed;
the existing PostgreSQL fixture remains.

**The system-wide objective is still open.** The reduction is narrow and the
remaining totals are excessive. The next architectural review must classify
remaining transaction guards by actual connection exposure and callback
authority. A private transaction should use database guarantees and local
ownership checks; any additional SQL must name the state that can change, the
boundary at which it can change, and why ownership cannot prevent it. Existing
tests or the label "transaction guard" do not establish that a query is needed.

### Supplied compaction metadata does not reauthorize each getter — 2026-11-02

R&D continuation. The transaction audit reproduced the unchanged SQL Server
2,529-execute launch. Its native read-state helper submitted 314 queries, 276
through read-snapshot validation and 38 at snapshot entry. Those counts identify
work for ownership review; they do not establish that every query is redundant
or necessary. Transaction observations already disable reuse after an invalid
witness, so adding another invalidation latch would duplicate existing behavior.
No native transaction guard was removed in this pass.

The compaction strategy has a separate per-input scaling defect: inspecting
byte counts and compactable/splittable flags called full currentness for each
input, although these values describe the original bounded input already
supplied to that invocation. The host now supplies immutable metadata alongside
the admitted compaction context. Its three metadata callbacks reuse those values
locally, retaining lifetime, thread, reentry and live-handle validation. The
snapshot contains no source text, source identifiers or permission verdict.
Initial disclosure follows compaction admission. Previously disclosed immutable
values cannot be recalled; they grant no subsequent source or effect authority.

The original operation and authority identities remain checked. New handles and
customized callbacks retain their ordinary checks, and a distinct scope guard
still runs. Source loading, measurement, summarization and publication keep
their authority boundaries. The source-reading callback is not evaluated while
preparing metadata. The change is in the shared host/plugin facade and applies
to every database without engine branches. ADR-095 and its register entry clarify
this existing value-versus-authority distinction; the capability identity and
closed request/response schema are unchanged.

The focused routing/compaction fixture inspects 32 original inputs with 97
metadata requests, then revokes its classifier model grant and attempts a model
operation. All five selected databases pass: zero Python driver calls for the
metadata requests, followed by denial before the model effect. In a SQLite
negative control substituting only the saved pre-change facade, those same 97
requests issue 110 Python `execute()` calls and correctly fail the zero-call
assertion. This is a callback fixture using real selected storage and grants,
not a whole-launch claim. Its first private capture omitted the meter result;
that harness error and the corrected negative control are preserved.

| Fixture-excluded execution window | Before executes | After executes | After executemany |
| --- | ---: | ---: | ---: |
| SQLite public Agent launch, one completed Move | 880 | 880 | 12 |
| PostgreSQL public Agent launch, one completed Move | 1,278 | 1,278 | 0 |
| SQL Server public Agent launch, one completed Move | 2,529 | 2,529 | 0 |
| SQLite composed MCP invocation | 193 | 193 | 2 |
| SQLite 97 original-input metadata requests | 110 | 0 | 0 |

The existing workflow totals are unchanged: this fix removes a separate
context-size scaling defect. All four captures use ordinary production routing
and unchanged source during capture; the Agent runs complete one Move and MCP
retires its owner with five successful cleanup receipts. PostgreSQL excludes
1,276 nested driver-internal executes. Counts are Python submissions, not native
table accesses, wire round trips or transaction counts.

Verification passes 32 unit cases, five selected-storage cases and two application
revocation/custom-callback cases. Six of seven architecture checks pass. The
corpus-wide required-section check fails because unchanged ADR-175 lacks a
`Context` heading; the same check restricted to changed ADR-095 passes. Ruff,
four affected-directory structure checks and scoped whitespace checks pass.
No exhaustive suite, release qualification, timeout tuning or repinning ran.
Native MySQL/Oracle whole-launch totals and previously recorded broader failures
remain outside this verification.

Evidence, exact commands, before copies, scoped diff, source manifests, negative
control, native diagnostics and cleanup results are in
`/private/tmp/brane-transaction-ownership-_uv3jfmn`. After captures, only this
report and an ADR-095 wording clarification changed. Created native fixtures
were removed; the pre-existing PostgreSQL fixture remains.

**The high workflow totals and native guard design remain unresolved.** The
next ownership review must distinguish fresh authority at a real callback/effect
boundary from repeated validation of the same private transaction. Database
atomicity cannot be repaired by a query after a callback has committed. Ordinary
getters should consume owned transaction facts; additional SQL needs a concrete
state-change reason and must not substitute for controlling transaction access.

### Native transaction observations follow owned cursor activity — 2026-11-02

R&D continuation of the native-guard audit. SQL Server repeatedly submitted the
same transaction-state query even when no native operation had occurred since
the last observation. The adapter already owns cursor creation, drains delayed
batch results, records execution/cleanup failures and marks raw-handle exposure.
Those existing custody facts can establish that an observation is unchanged
without another SQL query. This does not infer transaction atomicity from polling.

The owned transport now advances a local activity generation when a cursor is
opened and when its cleanup finishes. Failed cursor creation also advances it.
The read-state owner reuses its last successful native observation only for the
same physical connection, thread, activity generation, execution-failure count
and maintenance-exclusion keys, with no open cursor, raw-handle exposure or cursor
cleanup failure. Every cursor can issue multiple commands; no observation is
reused while one remains open. Any intervening activity requires another native
observation. No SQL classification, parsing, permission cache, external counter
or driver replacement is introduced.

The observation still includes native transaction identity, nesting, isolation,
principal/schema, the non-rollback mutation counter and applicable lock modes.
Transaction replacement, writes rolled back to savepoints, delayed errors and
failed cleanup remain checked. A leaked raw handle disables reuse. This is
adapter-private bookkeeping under existing transaction ownership; plugin ports,
authority boundaries and canonical state are unchanged. Other adapters retain
their implementations of the same storage contracts.

| Fixture-excluded execution window | Before executes | After executes | After executemany |
| --- | ---: | ---: | ---: |
| SQLite public Agent launch, one completed Move | 880 | 880 | 12 |
| PostgreSQL public Agent launch, one completed Move | 1,278 | 1,278 | 0 |
| SQL Server public Agent launch, one completed Move | 2,529 | 2,428 | 0 |
| SQLite composed MCP invocation | 193 | 193 | 2 |

All 101 removed submissions are native read-state queries: the form including
maintenance lock modes falls from 208 to 148, and the other form from 106 to 65.
Every other normalized statement count is unchanged. No calls are hidden inside
a new batch. All four ordinary-production captures pass with unchanged source
during capture; Agent completes one Move, MCP retires its owner and confirms five
cleanup receipts. PostgreSQL excludes 1,276 nested driver-internal executes.

Focused verification passes 49 unit cases and 20 real selected-storage cases:
three shared ownership/mutation cases on each of SQLite, PostgreSQL, MySQL and
Oracle, plus eight SQL Server cases. The SQL Server additions prove zero SQL for
20 unchanged read-state checks, exactly one new query for 20 checks after native
activity, and rejection of raw transaction replacement. Existing cases retain
savepoint mutation detection and caught/delayed abort handling. Unit coverage
also exercises open cursors, raw exposure, failed execution/cleanup and physical
connection replacement. Ruff, four affected source-directory structure checks
and scoped whitespace checks pass.

Four package/policy import-boundary checks pass. Test-inventory validation exposed
nine pre-existing unregistered modules. This change registers its new unit module
and the existing participant-lifetime module it extends; eight unrelated omissions
remain, so the corpus inventory check is not green. The earlier ADR-175 required-
heading failure and broader integration failures remain unresolved. No exhaustive
suite, release qualification, timeout tuning or repinning ran. MySQL/Oracle
whole-launch execute totals remain unmeasured.

Exact commands, source manifests, before copies, native diagnostics, normalized
statement deltas, scoped review and cleanup results are in
`/private/tmp/brane-native-observation-mybrtvz2`. After workflow captures, only
test-module registration ordering/coverage and this report changed; runtime
source is identical. Created native fixtures were removed and the existing
PostgreSQL fixture was retained.

**The system-wide objective remains open.** This removes repeated polling with
no intervening native activity. It does not establish that the remaining 213
native read-state queries, 2,428 total SQL Server executes, or the other workflow
totals are necessary. Further work must reduce redundant acquisition/transaction
boundaries and keep private reads under their actual owner, while retaining
authority checks at real disclosure and effect boundaries.

### Fixed Context startup preserves atomic graph ownership — 2026-11-02

R&D continuation of the shared transaction-ownership work. An additional phase
capture of the unchanged SQLite Agent launch attributed 36 executes to Context
startup and 91 to publication. Startup reread five graph participants, repeated
private-identity proof, reconstructed the ownership relation it had just created,
and opened fragment savepoints inside its already atomic writer.

The existing conversation-storage port now exposes a typed, callback-free
`begin_context_operation` command. All five selected adapters use the same fixed
implementation. The application retains its current-authority callback before
entry; the command validates detached primitive inputs, original store/history
admission, current private scope and the conversation's canonical ownership.
It then appends the same four ordered events and persists the operation brane,
two relations, five participants and ownership projection without rereading new
intermediate records. SQLite's existing eight adjacency rows are materialized
in one statement. Each projection statement checks its affected row count.

This implements ADR-175's existing fixed-command allowance and preserves
ADR-095's Context lineage. There is no new authority, canonical object model,
policy owner or plugin access route. The neutral port contains only the typed
command; SQL remains in the data layer. Startup-provider API digest admission
covers the changed port, and the external-history wrapper retains custody through
native cleanup. No package repinning or release qualification was performed.

The database transaction supplies atomicity. The private writer exposes no
caller/plugin callback or native handle; any failed fragment aborts the complete
command. Acquisition mutation detection and final native-owner cleanup remain.
A proven commit followed by failed cleanup is still reported as an unknown
outcome, with no automatic retry. This removes intermediate reconstruction and
fragment savepoints; it does not justify the remaining transaction-state queries.

| Fixture-excluded execution window | Before executes | After executes | Before / after executemany |
| --- | ---: | ---: | ---: |
| SQLite public Agent launch, one completed Move | 880 | 868 | 12 / 8 |
| PostgreSQL public Agent launch, one completed Move | 1,278 | 1,263 | 0 / 0 |
| SQL Server public Agent launch, one completed Move | 2,428 | 2,412 | 0 / 0 |
| SQLite composed MCP invocation | 193 | 193 | 2 / 2 |

SQLite Context startup falls from 36 to 24 executes. Its five participant rereads,
two repeated identity proofs, reconstructed ownership proof, one redundant
admission and four savepoint-control submissions disappear. Set projection writes
replace the individual graph writes and four executemany calls; the four canonical
event appends remain explicit. SQL Server's small `OUTPUT` batches capture exact
affected rows; the report counts driver submissions, not batch constituents or
database-internal table visits. PostgreSQL excludes 1,261 nested driver-internal
executes. All four captures are valid with unchanged source during their capture;
Agent completes one Move, and MCP retires its owner with five confirmed cleanup
receipts. After SQLite capture, provider-import formatting and test-hook scope
changed; runtime behavior did not. Later captures used the formatted providers.

Forty selected-storage behavior cases pass, eight per engine, plus two external-
history custody/cleanup cases. Coverage includes canonical graph readback for
turn and routing parents, absent/foreign/wrong-type ownership, original history,
failure after each projection stage, acquisition mutation, caller-owned values,
authority denial before native entry, postcommit cleanup uncertainty, progress
transitions and reopened source/summary lineage. One initial test hook also
blocked legitimate pre-write identity reads on MySQL/Oracle; narrowing it to the
fixed write phase made the intended assertion pass without changing production
checks. Four package/policy boundary checks, Ruff, 13 affected-directory checks,
source-size bounds and scoped whitespace checks pass.

Commands, scoped before copies/diff, source manifests, phase/statement deltas,
failure evidence, verified cases and cleanup results are retained in
`/private/tmp/brane-context-begin-hgziqrr9`. Ten created containers, including seed
and client containers, are confirmed absent; the existing PostgreSQL fixture is
retained. No exhaustive suite, timeout tuning, release evidence or compatibility
repinning ran. The previously recorded inventory omissions, ADR heading failure
and unrelated integration failures remain outside this slice. MySQL/Oracle
whole-launch execute totals remain unmeasured.

**The system-wide objective remains open.** Publication still uses 91 executes
on SQLite, 90 on PostgreSQL and 161 on SQL Server in this scenario. Its repeated
identity/history/profile acquisition and graph construction need the next
ownership review, preserving actual source-validation and authority callbacks.
The current workflow totals are not accepted as necessary or as architectural
closure.

### Context publication uses one prepared atomic write — 2026-11-02

R&D continuation. Publication previously interleaved source callbacks with graph
writes, reconstructed new summaries from SQL, reread graph participants, and
repeated identity/history admission between fragments. The conversation-storage
port now separates acquisition of existing canonical ownership/status from a
fixed publication command. All five adapters delegate to the same persistence
implementation. Source and existing-summary validation runs before the first
write; newly prepared summaries are checked against their captured content and
coverage in memory. The original final authority callback still sees the complete
graph and can abort the whole transaction.

The fixed command consumes its original private acquisition once, accepts no
callback or deferred reader, preserves ordered canonical events, and batches
relation, participant and ownership projections in bounded groups. It checks
distinct additional parent IDs together instead of rereading each participant.
SQLite adjacency is projected with set statements. Exact affected-row checks
remain, including SQL Server's existing `OUTPUT` mechanism. The database supplies
atomicity; caught projection failures poison the complete writer. Native mutation
checks remain at the acquisition/callback/write boundaries, and final owner
confirmation and cleanup remain. These checks do not justify polling each
unchanged intermediate graph operation.

This is an implementation of ADR-175's existing fixed-command allowance and
ADR-095's Context lineage. Policy and source validation remain with their owners;
SQL remains in the data layer. There is no new plugin access route, callback
authority, durable object model, or permission cache. Deferred original content
is not eagerly materialized by the persistence DTOs.

| Fixture-excluded execution window | Before executes | After executes | Before / after executemany |
| --- | ---: | ---: | ---: |
| SQLite public Agent launch, one completed Move | 868 | 841 | 8 / 4 |
| PostgreSQL public Agent launch, one completed Move | 1,263 | 1,243 | 0 / 0 |
| SQL Server public Agent launch, one completed Move | 2,412 | 2,349 | 0 / 0 |
| SQLite composed MCP invocation | 193 | 193 | 2 / 2 |

The publication phase falls from 91 to 64 executes on SQLite, 90 to 72 on
PostgreSQL, and 161 to 98 on SQL Server. PostgreSQL cleanup now falls inside the
publication phase, so its phase reduction differs from the whole-workflow delta.
All captures are valid, source remained unchanged during each capture, and each
Agent run completes one Move. MCP retains production currentness, succeeds,
retires its owner and confirms all five cleanup receipts. PostgreSQL excludes
1,241 nested driver-internal executes. Its composable statement strings remain
opaque to this capture's shape recorder; aggregate and phase counts are observed,
but its statement-shape comparison cannot identify individual SQL statements.

A separate SQLite comparison executes the saved previous publisher and current
publisher against equivalent disposable fixtures with two chained summaries.
Actual publication calls fall from 207 executes plus 22 executemany calls to
64 executes and no executemany calls. Reopened lineage and completion agree;
the same 21 brane, relation and Context events retain their order and payloads
after generated-ID normalization. This is a focused publication comparison,
not another whole-Agent measurement or a claim of constant cost at every size.

Fifty-five focused storage cases pass, eleven per engine, plus five Context
preparation cases and four package/policy boundary checks. Coverage includes
chained summaries, reopened lineage, source writes and rolled-back writes,
changed caller metadata and callback inputs, final authority denial after graph
completion, missing/changed/repeated acquisition, caught projection failure and
postcommit cleanup uncertainty. Testing caught and corrected a summary-variable
shadowing error. A later adversarial reproduction also showed that a callback
could alter its borrowed coverage without changing the original; the publisher
now validates the borrowed copy after callback return and rejects changes.
Corrected cases pass on all five engines. Ruff, twelve affected-directory
checks, source-size bounds and scoped whitespace checks pass.

Commands, scoped before copies/diff, source manifests, statement/phase deltas,
failure evidence, verified cases and cleanup results are retained in
`/private/tmp/brane-context-publication-p4ya77q2`. Thirteen created containers,
including seed/client containers, are confirmed absent; the existing PostgreSQL
fixture is retained. No timeout changes, exhaustive suite, release qualification,
repinning or canonical release evidence ran. Previously recorded unrelated
failures remain outside this slice; MySQL/Oracle whole-launch totals remain
unmeasured.

**The system-wide objective remains open.** Repeated transaction admission,
current-authority acquisition and generic graph writers still contribute to the
workflow totals. This change removes one demonstrated structural defect; it does
not establish that the remaining executes are necessary. The next review must
continue at transaction/operation ownership boundaries, retaining fresh authority
checks where an actual callback or effect boundary requires them.

### Fixed native read cleanup stays with its connection owner — 2026-11-02

R&D continuation. The SQL Server Agent capture contained 158 native idle queries
and 158 complete session-profile resets at pool return. Of those borrows, 116
were private callback-free read programs whose final native command already
acknowledged rollback and maintenance-lock release. Requerying that settled
state and reapplying every session option added two executes per borrow.

The SQL Server adapter now carries that exact cleanup result to its pool. A
private read qualifies only if it starts at the original borrow's activity and
failure counters, with no raw exposure, open cursor or session lock. Its existing
cleanup command also restores the isolation setting changed by the read. Pool
return requires every logical owner to retire, all cursors and locks to settle,
and unchanged native activity/failure counters after cleanup. The result is
consumed and cleared at that return; it cannot authorize another borrow. Earlier
or later SQL uses ordinary reset, raw exposure discards the transport, and failed
cleanup retains the existing unknown-outcome behavior. Nonretaining owners still
wait for acknowledged physical close.

This is private transport bookkeeping under ADR-175's existing custody and
cleaned-reuse contract. No public port, policy owner, plugin boundary, permission
decision or canonical data changes. Other adapters retain their native cleanup
mechanisms; the same currentness contract was exercised on all five engines.

| Fixture-excluded execution window | Before executes | After executes | Before / after executemany |
| --- | ---: | ---: | ---: |
| SQL Server public Agent launch, one completed Move | 2,349 | 2,117 | 0 / 0 |
| SQLite public Agent launch, one completed Move | 841 | 841 | 4 / 4 |
| PostgreSQL public Agent launch, one completed Move | 1,243 | 1,243 | 0 / 0 |
| SQLite composed MCP invocation | 193 | 193 | 2 / 2 |

The 232-execute reduction is exactly 116 removed idle queries and 116 removed
profile resets. The 74 ordinary and 42 maintenance-protected private cleanup
submissions remain, now restoring isolation in the same command. Data and
authority statement counts are unchanged. The focused SQL Server currentness
probe falls from six executes to four. All four workflow captures are valid,
exclude fixtures and retain unchanged source during capture. Agent outcomes are
one completed Move; MCP succeeds with its owner retired and all five cleanup
receipts confirmed. PostgreSQL excludes 1,241 nested driver-internal executes.

Ninety-nine focused unit cases, twelve selected-storage contract cases across
the five engines, and four package/policy boundary checks pass. Native SQL Server
checks verify reuse of the same physical transport, restored isolation/timeout/
row-count behavior, original transaction ownership, maintenance exclusion,
lost cleanup acknowledgement and exact physical disposal. Adversarial unit
cases reject activity before/after the fixed program, cross-borrow reuse and raw
exposure. The new no-requery regression failed against the saved earlier code
and passes after the correction. Ruff, five affected-directory checks, source
size bounds and scoped whitespace checks pass.

Commands, scoped before copies/diff, manifests, measurements, failure evidence,
review and cleanup verification are retained in
`/private/tmp/brane-fixed-read-return-jvo7zggt`. Seven created containers,
including seed/client containers, are confirmed absent; the existing PostgreSQL
fixture remains. Two private MCP harness starts failed before measurement
(capture configuration, then sandbox-denied loopback binding); the corrected
authorized run passes. No product timeout, exhaustive suite, compatibility
repinning or release qualification changed or ran.

**The system-wide objective remains open.** The same capture records nineteen
Context currentness calls; thirty-four of its forty-two retained-fact probes
occur beneath those calls. Their relationship to actual callback/effect
boundaries is the next owner-level investigation. MySQL/Oracle whole-Agent
totals and previously recorded unrelated failures remain unverified here;
the remaining execute counts are not accepted as necessary.

### One authority owner at compaction dispatch — 2026-11-02

R&D continuation prompted by the transaction-guard design concern. Atomicity
belongs to the database and transaction owner; repeated helper observations do
not create it. Fresh authorization across a callback/effect boundary is a
separate obligation. This slice removes demonstrated duplication at that boundary,
without accepting the remaining native transaction-state queries as necessary.

The unchanged public Agent scenario traced nineteen Context currentness calls.
`CompactionOperation.run` and `BoundCompactionProvider.invoke` both checked the
same provider entry and return. The operation now owns those checks. Its entry
check runs immediately before provider dispatch, after request preparation and
its measurement/progress callbacks. A regression demonstrates why that ordering
matters: a progress callback can revoke authority before provider entry. The
adapter constructs the admitted envelope and decodes its response; provider
callbacks retain their fresh authority checks. No allow decision is retained.

The Agent's native-request callback also called model currentness immediately
before the combined model/Context check, which already calls that exact model
owner. It now uses the combined check once. Requests without prepared Context
keep their original model check. Both model and compaction grant revocation
after model entry prevent native request consumption in the real launch path.
This is shared application/kernel composition: no engine branch, storage port,
plugin contract, durable state machine or authority policy changes.

| Fixture-excluded execution window | Before executes | After executes | Before / after executemany |
| --- | ---: | ---: | ---: |
| SQLite public Agent launch, one completed Move | 841 | 832 | 4 / 4 |
| PostgreSQL public Agent launch, one completed Move | 1,243 | 1,234 | 0 / 0 |
| SQL Server public Agent launch, one completed Move | 2,117 | 2,084 | 0 / 0 |
| SQLite composed MCP invocation | 193 | 193 | 2 / 2 |

Context currentness calls fall from nineteen to seventeen. SQLite removes six
currentness-probe submissions and three runtime-fact submissions. SQL Server
also removes their associated private transaction/profile/cleanup work, for
thirty-three fewer executes. PostgreSQL's total excludes 1,232 nested
driver-internal executes; its captured SQL shapes remain unidentified, so no
statement-level attribution is claimed for that engine. All four captures are
valid and source-stable during measurement. MCP succeeds with the owner retired
and all five cleanup receipts confirmed. Only unit-test import formatting and
this report changed after those captures; production source did not.

Forty-three focused unit cases, seventeen application/preparation cases, ten
currentness/revocation contract cases across all five engines, and four
package/policy boundary checks pass. Two new regressions reject the saved old
implementation: dispatch after a revoking preparation callback and duplicate
provider-entry/return checks. Further cases cover provider-return revocation,
uncertain provider outcomes, substituted callbacks and operation lifetime.
Ruff, five affected-directory checks and source-size bounds pass.

Evidence, scoped before copies, source manifests, statement deltas and command
records are in `/private/tmp/brane-context-boundaries-szrtd5ei`. Private harness
starts encountered a missing MCP import path and a missing SQL Server capture
manifest before measurement; corrected runs pass. Nine created containers,
including clients and the Oracle seed, are confirmed absent. The retained
PostgreSQL fixture remains. No timeout tuning, exhaustive suite, release
qualification, compatibility repinning or canonical release evidence ran.

**The system-wide objective remains open.** The SQL Server capture still has
213 native read-state queries and 122 transaction-state reads, unchanged by this
slice. Their generic transaction/callback owners are a primary follow-up; their
presence is not a justification. MySQL/Oracle whole-Agent totals remain
unmeasured, and previously documented unrelated failures remain unresolved.

### Native completion belongs to the transaction owner — 2026-11-02

R&D continuation. A fresh SQL Server trace reproduced 2,084 executes and mapped
all 122 `SELECT @@TRANCOUNT AS nesting,XACT_STATE() AS state` submissions.
Seventy-five checked entry; thirty-eight followed acknowledged rollback and
nine followed acknowledged commit. Twenty-eight of the entry checks duplicated
another check around the same private read-snapshot lock acquisition.

The SQL Server UOW now relies on acknowledged completion while its exact
runtime-owned transport remains exclusively borrowed, with no raw exposure,
open cursor or failed cursor cleanup. The owned cursor drains every native
completion and closes before returning. The final writer witness still proves
the original transaction at depth one before commit. A full rollback ends
nesting, while commit decrements it once, as documented by
[Microsoft's transaction-count contract](https://learn.microsoft.com/en-us/sql/t-sql/functions/trancount-transact-sql).
No callback runs between command acknowledgement and local settlement.

Observed reads perform local admission before their private lock acquisition
and retain one fresh native idle check immediately before `BEGIN`. Unowned,
exposed or outstanding-cursor paths retain the previous native verification.
Lost completion acknowledgements remain unknown, and rollback of a replacement
transaction still cannot prove the original outcome. Pool reset, fresh callback
mutation/identity witnesses, authority policy and plugin boundaries are unchanged.
This is private SQL Server transport bookkeeping under ADR-175; other adapters
retain their driver-specific mechanics and the same shared outcome contract.

| Fixture-excluded execution window | Before executes | After executes | Before / after executemany |
| --- | ---: | ---: | ---: |
| SQL Server public Agent launch, one completed Move | 2,084 | 2,009 | 0 / 0 |
| SQLite public Agent launch, one completed Move | 832 | 832 | 4 / 4 |
| PostgreSQL public Agent launch, one completed Move | 1,234 | 1,234 | 0 / 0 |
| SQLite composed MCP invocation | 193 | 193 | 2 / 2 |

The complete statement-shape delta is seventy-five fewer transaction-status
queries: 122 becomes 47. Every remaining call comes from native idle admission;
none follow owned commit/rollback. No data or authority statement changes.
All four captures are valid and source-stable during measurement. PostgreSQL
excludes 1,232 nested driver-internal executes. MCP succeeds, its owner retires,
and all five cleanup receipts confirm settlement.

Eighty-five focused unit cases, eighteen native contract cases across all five
engines, and four package/policy boundary checks pass. Ten SQL Server native
cases include real event commit/rollback, lost completion with independently
observed durable state, raw transaction replacement and caught native abort.
Three new unit regressions fail against the saved old methods and pass after
the correction. Ruff, three affected-directory checks and source bounds pass.

Evidence and scoped before copies are retained in
`/private/tmp/brane-native-phase-guards-x4tddl0t`. One successful SQL Server
workflow could not save its measurement after an output-directory rename; the
failure is retained, and a fresh output directory produced the valid capture.
The immutable root baseline manifest preserves the before-source reference.
Eleven created containers, including clients and the Oracle seed, are confirmed
absent; the existing PostgreSQL fixture remains. No timeout tuning, exhaustive
suite, release qualification, repinning or canonical release evidence ran.

**The system-wide objective remains open.** The 213 native read-state queries
remain. Their trace identifies repeated checks during private metadata/profile
acquisition as well as actual callback boundaries. The next review concerns
ownership of that admission work, preserving witnesses around real callbacks.
MySQL/Oracle whole-Agent totals and previously documented unrelated failures
remain unverified or unresolved.

### One native owner for observed snapshot admission and cleanup — 2026-11-02

R&D continuation responding to the transaction-guard design concern. Database
atomicity does not need repeated Python status queries. The relevant separate
obligation is to preserve the original transaction and read-only behavior across
admitted participant callbacks. Private lock acquisition and cleanup have no
such intervening callback and should have one native owner.

SQL Server observed snapshots previously composed two independent session-lock
managers with a transaction manager. Each lock manager queried its state before
acquisition and release; the transaction manager separately queried idle state,
set isolation, began and rolled back. Twenty-eight observed snapshots repeated
that composition in the measured Agent launch.

The adapter now reuses its existing fixed native entry/exit commands to acquire
both maintenance locks and begin the snapshot, then roll back and release both
locks. Native idle admission occurs inside the entry command. The ordinary UOW
identity, principal, mutation-counter and lock-mode witnesses remain around the
callback interval. This does not grant generic callbacks the callback-free
reader's exemption or permit an authority decision to survive its scope.
An ordinary snapshot, a substituted snapshot factory, an exposed transport or
an unowned transport retains its original path. Generic pool cleanup remains.

Lost entry acknowledgement retires the transport without speculative rollback;
a refused foreign transaction is unchanged before transport disposal. Lost exit
acknowledgement withholds release and records uncertainty. A normal body exception
with confirmed cleanup permits the same logical owner to begin another snapshot.
Raw transaction replacement and writes rolled back to a savepoint are still
rejected. This changes private adapter control under Accepted ADR-175, with no
kernel, public storage-port, policy or plugin-boundary changes.

| Fixture-excluded execution window | Before executes | After executes | Before / after executemany |
| --- | ---: | ---: | ---: |
| SQL Server public Agent launch, one completed Move | 2,009 | 1,729 | 0 / 0 |
| SQLite public Agent launch, one completed Move | 832 | 832 | 4 / 4 |
| PostgreSQL public Agent launch, one completed Move | 1,234 | 1,234 | 0 / 0 |
| SQLite composed MCP invocation | 193 | 193 | 2 / 2 |

The complete SQL Server statement delta is 336 removed submissions and 56
additional uses of the existing combined entry/exit commands: **280 fewer
Python executes**. Per snapshot, twelve control submissions become two. The
removed submissions are 112 separate lock-state reads, 56 lock acquisitions,
56 lock releases, 28 idle-state reads, 28 isolation commands, 28 begins and 28
rollbacks. Required lock/native preconditions still execute inside the commands;
this is not a claim that 280 database-internal operations disappeared. Data and
authority statement shapes and counts are unchanged. Standalone native
transaction-status reads decrease from 47 to 19; native read-state queries remain
213 and are not justified merely by being present.

All four captures are valid and source-stable. Agent launch succeeds with one
completed Move. PostgreSQL excludes 1,232 nested driver-internal executes. The
MCP invocation uses production currentness, succeeds, retires its owner and
confirms all five cleanup receipts.

Eighty-seven focused unit tests, eighteen selected native contract cases across
all five engines, and four package/policy boundary checks pass. SQL Server's
ten cases cover mutation rejection, committed outcome preservation, admission,
lost entry/exit replies, foreign transaction refusal, normal exception reuse and
raw transaction replacement. The initial admission-count test mistakenly used
the ordinary snapshot path; its failure is preserved, and the corrected test
passes for both ordinary and observed paths. Ruff, three affected-directory
checks and source-size bounds pass.

Scoped before copies, source manifests, exact commands, redacted statement
deltas and failure evidence are in
`/private/tmp/brane-native-read-entry-7br5et8k`. Nine created containers, including
clients and the Oracle seed, are confirmed absent; the retained PostgreSQL
fixture remains. No timeout tuning, exhaustive suite, release qualification,
repinning or canonical release evidence ran.

**The system-wide objective remains open.** Repeated native verification during
private metadata/profile acquisition is the next primary ownership question.
Actual callback mutation checks and fresh authority admission must remain.
MySQL/Oracle whole-Agent totals and the previously documented unrelated failures
remain unverified or unresolved.

### Unified runtime read admission and complete native Agent measurements — 2026-11-02

R&D continuation. A fresh instrumented run reproduced 1,729 SQL Server executes.
All 28 protected read snapshots and 36 fixed probes matched the same retained
structural profile. Ordinary snapshots nevertheless performed 22 full profile
audits; seven further audits belonged to writers. The retained profile was
working, but ordinary read admission bypassed its protected owner.

Owned SQL Server runtime snapshots now use one admission path. The snapshot
owner acquires both maintenance barriers and reads native transaction identity,
principal, isolation, mutation counter, lock modes, schema generation and
maintenance readiness in one bounded SELECT. The same native decoder serves
entry and later callback checks. Pure validators consume those entry facts
without separately fetching the schema head or polling native state after each
private metadata read.

Exact retained-profile equality permits reuse; an unknown or changed generation
still performs the complete privilege/trigger audit. Structural candidates
publish only after the existing successful borrower cleanup. Callback mutation,
transaction replacement, raw exposure, failed cursor cleanup and ambiguous
outcomes retain their guards. Unowned or substituted snapshot implementations
retain the conservative path. This is private storage implementation under
Accepted ADR-175; no feature behavior or authority rule moves into Core, and no
plugin or public storage interface changes.

| Fixture-excluded execution window | Before executes | After executes | After executemany |
| --- | ---: | ---: | ---: |
| SQL Server public Agent launch, one completed Move | 1,729 | 1,540 | 0 |
| SQLite public Agent launch, one completed Move | 832 | 832 | 4 |
| PostgreSQL public Agent launch, one completed Move | 1,234 | 1,234 | 0 |
| MySQL public Agent launch, one completed Move | Not previously measured | 3,701 | 0 |
| Oracle public Agent launch, one completed Move | Not previously measured | 2,285 | 0 |
| SQLite composed MCP invocation | 193 | 193 | 2 |

All six captures are valid, source-stable and successful. MySQL and Oracle are
new whole-Agent observations, not reduction claims. PostgreSQL excludes 1,232
nested driver-internal executes; MySQL excludes 146. MCP uses production
currentness, retires its invocation owner and confirms all five cleanup receipts.

The exact SQL Server delta is **189 fewer Python executes**:

- 44 privilege/trigger audit queries removed: each audit query decreases 29 to 7;
- 56 separate schema-head/readiness queries replaced by combined admission facts;
- 69 fewer native read-state acquisitions: 213 becomes 144, including all 38
  combined admission queries as well as 106 standalone checks;
- 20 fewer transaction-control submissions as ten ordinary snapshots use the
  same native entry/exit owner.

Data and authority statement shapes and counts are unchanged. Writer-state
checks remain 72. The 1,729-call inventory contains 124 normalized groups and
1,250 SELECT-classified calls; the updated 1,540-call inventory contains 121
groups. Complete redacted SQL, counts, call sites and instrumented phases are
retained in `sqlserver-statement-inventory.md` and `.json` in each corresponding
private evidence directory. Bound-input equality was not captured, so equal
shapes do not prove equal requests. Forty-two static session-reset statements
are explicitly labelled as source reconstructions from their recorded call site.

Ninety focused unit tests, twenty selected native contract cases across all five
engines, and four package/policy boundary checks pass. New cases cover one entry
acquisition serving repeated pure checks without SQL; malformed native/schema
facts; cold, changed and ineligible profiles; ordinary snapshot reuse; and actual
maintenance invalidation. The native generation test was strengthened after
measurement to exclude maintenance itself from its audit counter and rerun
successfully. Product source did not change. Ruff, three affected-directory
checks, source-size limits and scoped whitespace checks pass.

Evidence, before copies, exact commands and manifests are in
`/private/tmp/brane-native-profile-entry-suf0op2v`. Eleven created containers,
including clients and the Oracle seed, are confirmed absent; the existing
PostgreSQL fixture remains. No timeout tuning, exhaustive suite, release
qualification, repinning or canonical release evidence ran.

**The system-wide objective remains open.** The first complete MySQL/Oracle
measurements expose the next cross-adapter priorities. MySQL submits 1,107 SET
and 580 SHOW commands in this window; Oracle submits 149 ALTER commands alongside
its native read/write work. These are measured leading verbs, not yet complete
statement attribution. The current private text observer captured these drivers'
Python execute counts but not their SQL shapes. Native witness ownership and
session-profile reset ownership require further tracing and correction. The
remaining SQL Server witnesses, shared operation boundaries and previously
documented unrelated failures also remain open.

### Shared immutable event facts and exact identity tracing — 2026-11-02

R&D continuation, prompted by the repeated `SELECT * FROM events WHERE id = ?`
example. The unchanged SQL Server launch reproduced 1,540 Python executes. A
profiler grouped event requests by run-local identity ordinals without retaining
bindings, event IDs or payloads. **48 point requests covered 13 distinct events**:
one accepted attachment-provenance event was fetched 15 times across nine native
transaction owners; the storage-initialization event was fetched 13 times across
nine owners. This was a demonstrated reuse defect, not 48 distinct event reads.

All five event adapters now share bounded positive event facts through the
existing selected runtime owner. Point, sequence and batch selectors participate
in the same retention mechanism. Admission supplies its already acquired
committed prefix; a hit performs no new SQL freshness query. Exact owner,
store/history, selected revision, installed schema, native scope and prefix
visibility still apply. Mutable authority projections and permission decisions
are not replaced by immutable event contents. Ordinary authority validators,
callback mutation witnesses and post-effect outcome handling remain in place.

Only events at or below the original admitted committed prefix can be retained.
A writer's later admission cannot certify its own new appends as committed.
Absence and uncommitted events are not retained; older snapshots cannot consume
newer events. Candidates publish after successful native scope and physical
lease cleanup. Failed cleanup, rollback, retired scopes, changed namespaces and
contradictory immutable identities reject or discard candidates. Both selector
aliases are charged to the existing 64-entry / 16-MiB shared retention budget;
there is no process-global or unbounded event cache.

The investigation also corrected two ownership omissions: SQLite's captured
policy reader now passes its transaction owner to its event reader, and deferred
initial-history sessions attach to retained facts using the exact initial-history
rule already enforced by their observation contract. Fixed Context progress
acquisition preserves its existing committed-prefix observation for its readers.
Session retention lifecycle code now lives with the retention owner; its ten
adapter import sites were updated. No kernel, public plugin/storage contract or
feature-policy behavior was moved across a boundary. These are private adapter
changes under Accepted ADR-175.

| Fixture-excluded workflow | Previous executes | Current executes | Current executemany |
| --- | ---: | ---: | ---: |
| SQLite public Agent launch, one completed Move | 832 | 817 | 4 |
| PostgreSQL public Agent launch, one completed Move | 1,234 | 1,206 | 0 |
| SQL Server public Agent launch, one completed Move | 1,540 | 1,500 | 0 |
| Oracle public Agent launch, one completed Move | 2,285 | 2,241 | 0 |
| MySQL public Agent launch with selected runtime owner | Not comparable; see correction below | 2,084 | 0 |
| SQLite composed MCP invocation | 193 | 193 | 2 |

**MySQL measurement correction:** the preceding 3,701-call measurement used the
low-level restore fixture's bare provider, without production's retained runtime
connection owner. The same bare fixture reproduced 3,701 after this change and
bypassed retained facts entirely. `MySQLLaunchTests.reopen()` now retains the
selected owner, history and revision, as production composition already does.
Its 2,084 executes are the first corrected selected-owner baseline. The difference
from 3,701 must not be attributed to this event-cache change. The historical
leading-verb totals above describe that bare fixture, not the intended selected
runtime. No production connection fallback was added to hide the fixture defect.

| Current event getter window | Logical point requests | Distinct requested IDs | SQL point queries | Distinct queried IDs |
| --- | ---: | ---: | ---: | ---: |
| SQLite | 26 | 13 | 11 | 9 |
| PostgreSQL | 35 | 12 | 7 | 7 |
| SQL Server | 48 | 13 | 8 | 8 |
| Oracle | 48 | 13 | 8 | 8 |
| MySQL, corrected selected owner | 72 | 30 | 32 | 25 |

SQL Server still executes all 48 logical validations, with the same ordinal
request pattern. Its eight SQL event lookups each address a different ID. Some
events were already loaded during fixture preparation and are reused within the
measured action; fixture SQL itself remains excluded. Fresh selected-owner tests
also prove cold acquisition followed by zero-SQL warm point, sequence and batch
reads within and across native owners. Total execute counts are driver method
submissions, not transaction counts, connection counts, wire round trips or
latency measurements.

Two duplicate SQLite event reads remain in the private `MoveStartPhase`, which
the new reader conservatively does not yet recognize. MySQL's seven repeated-ID
pairs consist of the adapter's read immediately after an uncommitted append and
its first committed read later. These are distinct visibility phases; they are
not evidence that repeated committed lookups are necessary. Reusing the append
result after a confirmed commit remains an explicit follow-up, with uncertain
commit and rollback handling preserved. No claim of complete event-path closure
or optimal total SQL cost follows from this slice.

Verification: 40 focused retention, turn, captured-policy and Context tests pass;
three selected native contract cases each pass on PostgreSQL, SQL Server, MySQL
and Oracle. SQLite's callback-mutation check and public Agent grant-revocation
scenario also pass, as do four package/policy boundary checks. All five final
Agent captures succeed with one Move; MCP succeeds with production currentness,
a retired invocation owner and five confirmed cleanup receipts. Captures are
fixture-excluded and source-stable. The MySQL-only fixture correction followed
the other captures; their product source is identical. Host and container source
manifests agree. Ruff, affected-directory structure, source-size and scoped
whitespace checks pass. No timeout tuning, exhaustive suite, release qualification,
repinning or canonical release evidence ran.

Evidence, before copies, source manifests, identity traces and statement deltas
are in `/private/tmp/brane-event-read-ownership-q4tnb0ux`. The full SQL Server
identity comparison is `sqlserver-event-identities-after.md`; `results.json`
locates each final capture. Fourteen owned disposable containers, including
clients and Oracle seeds, are confirmed absent; the retained PostgreSQL fixture
was left intact. Two private SQL runner failures occurred outside a completed
product measurement (a script-read failure and an unmounted test-list path);
separate final contracts passed. An Oracle invocation missing explicit selectors
stopped before testing and was rerun successfully. Two local fixture listener
sandbox errors in the first focused test run were resolved by the authorized
loopback run. None is reported as a product success or hidden as a timeout change.

**The system-wide objective remains open.** Shared event ownership now removes
the demonstrated repeated committed point fetches in the native Agent workflows,
with the SQLite fixed-phase exception above. Total executes are still excessive.
The next work remains the closed writer/event handoff, native witness and session
reset ownership, and repeated mutable fact acquisition across the remaining
approved scenarios. Previously documented unrelated failures remain unresolved.

### Operation ownership and host-cost investigation — 2026-11-02

This R&D investigation changes no product behavior. The existing SQL Server
Agent capture contains 1,500 fixture-excluded Python driver executes: 290 are
fixed snapshot entry/exit commands (74 protected pairs and 71 ordinary pairs),
and 178 are standalone native transaction-state reads (106 read-state and 72
writer-state queries). These 468 calls identify a large ownership cost; they
are **not** a claim that every such command or witness can be removed. The
capture also records 36 currentness probes and 17 compactor currentness checks.
Some checks bracket real participant callbacks and must remain fresh.

A separate, fixture-excluded `cProfile` run through the same public SQL Server
Agent launch succeeded with one completed Move and reproduced exactly 1,500
`pyodbc.Cursor.execute` calls. The operation took 11.829 seconds under profiling,
used 5.753 process CPU seconds, and spent 4.186 seconds inside driver `execute`
calls. All explicitly recorded pyodbc methods together took 4.326 seconds.
Other native work, including cursor iteration, is not necessarily included in
that method subtotal. The profile recorded 28,953,059 Python/C calls, 113
`load_migrations` invocations, and 4,829 file-open calls. These are diagnostic
counts, not proof that every call is redundant.

Profiling perturbs execution and CPU time overlaps elapsed time: these numbers
must not be added or treated as an uninstrumented latency benchmark. Time
outside `execute` includes host computation, result processing, filesystem I/O,
process communication and waiting; it is not all Python CPU. The evidence shows
material cost on both the database and host sides, without establishing that
remaining latency is predominantly Python. The source manifest matched all
8,326 recorded files before and after the run. Fixture setup and teardown were
outside the profile. The disposable server and client were removed normally.

The next primary implementation target is shared operation acquisition and
scope ownership, rather than independent getter reductions. In particular,
`acquire_function_tool_currentness` currently closes a warm probe before opening
a second acquisition when retained facts are stale; nested consumers also
retain separate admission/currentness paths. The intended outcome is one owner
for each coherent acquisition, facts shared by its pure consumers, and fresh
checks at actual callback/effect/release boundaries. A refactor must preserve
MVCC visibility, revocation, mutation detection, cleanup and plugin isolation;
an autocommit probe cannot simply authorize later multi-query reads. Repeated
compiled migration/schema work is a separate measured host-cost opportunity.

No calendar completion estimate or system-wide closure follows from this run.
Shared owner consolidation, migration of the remaining consumers, and focused
cross-database/scenario verification remain substantial work. The first central
change needs before/after evidence on more than one workflow before its expected
benefit can be extrapolated.

Private evidence and the exact runner are in
`/var/folders/wk/6xxrr_7n3d9523zqxkz9trdr0000gn/T/brane-operation-ownership-8u6iu2y2`:
`sqlserver-timing.json`, `sqlserver-timing.prof`, `sqlserver-outcomes.json`,
`sqlserver-tests.log`, `baseline-manifest.json` and `timing_run.py`. The host
command was `.venv/bin/python <evidence-directory>/sqlserver-launch.py`; the
selected test was
`tests.integration.agents.function_tools.storage.test_launch.SQLServerLaunchTests.test_public_launch_returns_only_a_committed_selected_run`.
No exhaustive suite, timeout tuning, release qualification or other product
tests ran in this investigation.

### Shared currentness acquisition: native results and remaining composition gap — 2026-11-02

R&D implementation now gives the Agent and Context fact readers one physical
borrower for the retained-fact probe and any required replacement facts. MySQL,
Oracle and SQL Server keep the probe's native snapshot for a cold payload.
SQLite and PostgreSQL keep their single-statement warm probe; a miss starts a
new coherent snapshot on the same borrower and reacquires admission and the
clock. The completed autocommit statement never authorizes a later multi-query
snapshot. Native cleanup precedes returned or retained facts. Public ports,
plugin callbacks, grant predicates and callback freshness requirements are
unchanged.

The same fixture-excluded public Agent launch completed with one Move on all
five adapters. These are Python driver submissions, not table accesses or
transaction counts. The measurements use ordinary production routing.

| Adapter | Before execute | After execute | After executemany |
| --- | ---: | ---: | ---: |
| SQLite | 817 | 808 | 4 |
| PostgreSQL | 1,206 | 1,197 | 0 |
| SQL Server | 1,500 | 1,479 | 0 |
| Oracle | 2,241 | 2,178 | 0 |
| MySQL, selected connection owner | 2,084 | 2,012 | 0 |

MySQL's comparison uses the already corrected selected-owner fixture, not the
older bare-provider 3,701-call capture. PostgreSQL's nested driver-internal
execute entries are excluded. The composed model/MCP/model workflow also
passed; its fixture-excluded MCP invocation remains **193 executes and two
batches**. Its production currentness path, retired invocation owner and all
five cleanup receipts were confirmed.

This is a modest reduction, not closure of the operation-ownership problem.
The preceding SQL Server timing trace identifies 21 combined model-currentness
observations, including 17 reached through Context preparation: eight from the
compaction owner, six from model measurement/dispatch and three from composition
and journal boundaries. Each combined observation acquires facts on both sides
of participant callbacks; nested participants can still open their own storage
observations. Some boundaries protect actual provider calls or effects, so the
counts alone do not establish that all of these checks are avoidable. The next
primary target is this application composition: assign each actual boundary
one authority owner, pass its raw facts to pure validators, and preserve fresh
checks after callbacks and before effects. Further getter-specific reductions
alone cannot close that gap. The profiling limits in the preceding section
continue to apply; there is no new unprofiled latency result or completion ETA.

Focused verification passed: 40 local unit/integration/architecture checks;
four selected PostgreSQL contracts (the interleaving case passed after its
independent-writer fixture was corrected); seven SQL Server contracts; and six
each on MySQL and Oracle, in addition to the five Agent launches and composed
MCP workflow. Coverage includes one borrower, coherent visibility across a
concurrent commit, zero SQL from nested pure validators, changed history/revision
pins, projection-only deletion, failed cleanup, callback revocation, composed
model/Context facts and SQL Server DML rolled back to a savepoint. The SQLite
interleaving case commits between its warm statement and cold snapshot; the
native MVCC cases commit while the original snapshot remains held. Ruff passed
on the twelve changed source/test files, and the twelve affected parent
directories passed the scoped structure checker. No exhaustive or qualification
suite ran and no timeout was changed.

Private evidence is in `/private/tmp/brane-shared-acquisition-kr1girai`:
`baseline-manifest.json`, `native/capture-manifest.json`, `candidate.patch`,
`focused.log`, `structure.json`, native test results and per-engine
`native/*-events-after/execution.json`, plus `mcp/execution.json`. The capture
manifest covers 8,326 files; all six captures reported unchanged source, and
the final pre-report comparison found no drift from that manifest or edits
outside the twelve scoped source/test files. Native commands use
`native/measure.py --final`, `native/sqlserver-launch.py`,
`native/mysql-hostdata-launch.py` and `native/oracle-launch.py`; each selected
native contract list is retained in `native/*-cases.json`. The MCP command is
`PYTHONPATH=/Users/ivansivak/dev/projects/branespace .venv/bin/python /private/tmp/brane-shared-acquisition-kr1girai/mcp/run.py`.
All disposable SQL Server, MySQL and Oracle containers from these runs were
confirmed removed; the pre-existing PostgreSQL fixture was retained.

The Agent counts remain excessive, the approved scenario inventory remains
open, and the earlier event handoff, generic observation and host-side metadata
costs remain unresolved. Passing these focused checks establishes this slice's
behavior under the exercised conditions, not platform completion.


### Personal-turn acquisition: five-engine result and remaining boundary work — 2026-11-02

R&D evidence, not release qualification or completion of the approved plan.
The next slice replaces per-getter reconstruction of a personal turn with one
bounded native acquisition of its projection, lifecycle, attachments, ownership
and history witnesses. The existing personal storage interface, snapshot owner,
profile predicates and native canonical validators remain in place. This is a
shared persistence implementation across all five bundled adapters; no kernel,
plugin API, schema or authority contract changed.

The fast caller-stack capture reproduced the preceding 808 SQLite executes in
the same public one-Move Agent launch. Combined model currentness accounted for
145 calls, which falsifies the idea that changing that chain alone would remove
the entire total. Personal turn reads separately reconstructed overlapping facts.
The first composed-reader candidate reached 778; including normally admitted
initial-history providers reached 752. An absent history pin does not skip
admission: the surrounding reader still requires the current initial history
and refuses unpinned enrolled history.

| Same fixture-excluded Agent launch | Before this slice | After | Fewer executes |
| --- | ---: | ---: | ---: |
| SQLite | 808 | 752 | 56 |
| PostgreSQL | 1,197 | 1,130 | 67 |
| SQL Server | 1,479 | 1,412 | 67 |
| MySQL, selected resource owner | 2,012 | 1,942 | 70 |
| Oracle | 2,178 | 2,110 | 68 |

These are Python product `execute()` entries, including transaction-control SQL,
not engine table accesses or transaction counts. SQLite also issued four
`executemany()` calls, unchanged. PostgreSQL's 1,128 nested driver-internal
execute entries are reported separately and excluded from the 1,130 product
entries. All five runs returned one succeeded Move, with valid measurements and
unchanged source during each capture. The same production MCP invocation remains
193 executes plus two batches; settlement succeeded, its owner was retired, and
all five cleanup receipts were confirmed. No latency improvement is claimed.

The acquisition is bounded to 25 rows, including overflow witnesses. It retains
canonical duplicate detection, ownership and profile checks, history intervals,
projection presence and attachment provenance. Substituted native readers retain
their original dispatch; restored histories retain their original reader. Native
nonempty attachments still use their existing relation/source validator after
their projection is acquired. Standalone stores without the composed adapter
also retain their original behavior. This is not cross-operation authority
memoization or a claim that every turn read now costs one execute in total.

One challenge check found that inventory must validate managed turns before
excluding their execution profiles. Equating their owner with the local caller
was too strict. The candidate was corrected to retain the original private-scope
validation for a different managed owner; the actual managed-admission test then
passed. The common local turn's graph acquisition itself is one execute on every
engine, verified for both initial and explicitly pinned history, with the outer
admission and policy work intentionally measured separately.

Validation and limits:

- Eight turn-observation contracts passed on SQLite and PostgreSQL; six focused
  contracts passed on each of SQL Server, MySQL and Oracle. They cover one
  complete acquisition, original/substituted readers, missing projection and
  ownership, duplicate canonical facts, inventory ownership reuse, detachment
  and visibility of a later write. The managed-admission regression passed.
- Attachment confirmation, exact retry selectors and readback passed on SQLite
  and PostgreSQL. A broader contextual attachment worker test fails with both
  the candidate and the original reader; its Run failure remains open. Another
  attachment callback test references the already removed
  `_require_model_callbacks` method. Neither is recorded as a passing gate.
- The wider SQLite personal/recovery invocation initially ran 43 tests with
  three errors. The candidate's managed-owner regression was fixed and retested.
  Two remaining legacy tests also fail with composition disabled: one expects
  a driver error from an ended cursor lease; the other opens a second writer
  that the selected owner disallows. They were preserved, not weakened. That
  broader invocation was not rerun after the focused correction. Existing
  unclosed-connection ResourceWarnings in its fixtures were also retained.
- Four focused import/port boundary checks passed, Ruff passed for all twelve
  changed Python files, and the structure checker passed all eleven affected
  source/test parent directories. No timeout was increased. This is not an
  exhaustive suite or qualification run.

The remaining counts are excessive. In the SQL Server capture, each of two
fixed read-snapshot entry programs occurs 71 times, and the native
transaction-state statement occurs 96 times. Those are separate Python-issued
statements, not 71 total transactions. The larger unresolved target is the
repeated storage/currentness/preparation boundary work and which owner supplies
facts to its downstream consumers. Reducing those boundaries must preserve
fresh checks at actual callback/effect boundaries. Repeated installed migration
loading remains a separate host-cost target; this slice does not resolve it.
The earlier contextual attachment failure also requires diagnosis. The next
slice should address those operation owners rather than treating these modest
per-getter gains as sufficient progress toward closure.

Disposable evidence: `/private/tmp/brane-authority-boundaries-fa61aadr/`.
`results.json` contains the six workflow summaries; `native/*-events-after/`
contains statement/phase captures; `sqlite-caller-stacks-baseline.json` and
`sqlite-caller-stacks-candidate.json` contain the fast no-parameter caller traces.
`remaining-statements.json`, `candidate.patch`, `review.json`, `structure.json`
and the focused logs preserve the review and unresolved failures. Native capture
manifest SHA-256:
`4ff623f9281d64a7f7bbd1db42693d0721c53aa2d800ca8975236a189e1fe8aa`.

Exact runner commands are retained in `commands.txt` in that directory. They use
`.venv/bin/python`, the unchanged fixture-excluded `native/measure.py --final`,
the bounded native launchers and the original `mcp/run.py` measurement. Native
contract selectors are retained in `native/*-cases.json`. All disposable SQL
Server, MySQL and Oracle containers created by these runs were confirmed removed;
the pre-existing PostgreSQL fixture remains available. The full platform
objective remains open.

### Runtime facts cross the immediate computer validation boundary — 2026-11-02

R&D continuation; the remaining totals still do not close the platform plan.
The combined model/native currentness acquisition already contains the runtime
publication frontier. Its first computer participant was immediately acquiring
that frontier again. The host now passes those raw facts to that immediate
consumer. The actual computer preparation callback still runs, and the second
fresh combined acquisition still observes mutations made during that callback.

The handoff belongs to the exact mounted generation, home, roots, thread and
active borrow. It is consumed once before provider code executes, preserves
strict namespace eligibility and sticky invalidations, and never advances the
shared reader's cursor. Memory or remote callbacks preceding computer inspection,
and substituted inspection implementations, retain their ordinary fresh path.
No database lease crosses a provider callback. No kernel/plugin contract, stored
authority, policy predicate or native adapter semantics changed.

| Same fixture-excluded Agent launch | Before | After | Fewer executes |
| --- | ---: | ---: | ---: |
| SQLite | 752 | 731 | 21 |
| PostgreSQL | 1,130 | 1,109 | 21 |
| SQL Server | 1,412 | 1,349 | 63 |
| MySQL, selected resource owner | 1,942 | 1,858 | 84 |
| Oracle | 2,110 | 1,980 | 130 |

All five measurements are valid, retain unchanged source during capture and
return one succeeded Move. SQLite also has four `executemany()` calls, unchanged.
PostgreSQL's 1,107 nested driver-internal executes are separate from its 1,109
product executes. The same production MCP invocation remains 193 executes and
two batches, with successful settlement, retired owner and five cleanup receipts.
These are Python submissions, including controls, not transaction counts or
latency results. The fast SQLite caller capture independently matched 731.

Validation: the two new actual-worker contracts pass on every engine. They prove
zero SQL when consuming the supplied runtime facts, continued execution of the
real computer preparation callback outside native custody, and denial before
model execution when that callback revokes the model grant. The existing
substituted-callback/custody contract also passes on every engine; SQLite's
additional substituted-callback revocation contract passed. Four new runtime
tests cover single consumption, expiry, foreign thread/owner, observed
invalidation and strict incomplete-namespace fallback. Four import/port boundary
checks, Ruff on the six changed Python files and structure checks for their five
parent directories passed.

The broader SQLite runtime invocation was not green: seven pre-existing failures
were reproduced with the exact pre-change runtime implementation loaded in a
separate process. Six refer to the reader's removed private `_connection` field;
one expects a different exception after database-inode changeback. They remain
recorded in `original-runtime-check.log`, alongside the initial run and focused
successful reruns. Previously recorded contextual-attachment failures are also
still open. No exhaustive suite, release qualification or timeout tuning ran.

This is a bounded reduction, not the broad structural gain still needed. SQL
Server now has 50 ordinary and 71 protected fixed snapshot entry/exit pairs,
plus two native transaction-state statement shapes occurring 96 and 70 times.
Those 408 submissions identify substantial scope-management cost, without
establishing that every one is removable. The next primary target remains the
model/context operation's acquisition schedule and its pure consumers; repeating
small per-getter reductions is insufficient. Repeated compiled migration loading
is a separately measured host-cost opportunity. No completion date or percentage
is inferred from this slice.

Evidence and exact commands: `/private/tmp/brane-runtime-fact-handoff-tn24jb2j/`.
`results.json`, `native/*-events-after/execution.json`, the focused logs,
`remaining-sqlserver-statements.json`, `candidate.patch`, `review.json` and
`structure.json` retain the results and limits. Capture manifest SHA-256:
`a519354ac01bed017977685992e72c1da31161d9470447010577456fc2ba1328`.
The disposable SQL Server, MySQL, Oracle and Oracle seed containers were confirmed
removed; the pre-existing PostgreSQL fixture remains. Only this report changed
after the completed captures.

### Product-only latency and decoder attribution — 2026-11-02

R&D investigation following the owner's supplied external critique. No product
code changed in this investigation. The same public SQLite Agent action returned
one succeeded Move in three unprofiled samples: **2.213, 2.131 and 2.123 seconds**.
Fixture construction and teardown are outside each timed action. These are local
diagnostic samples, not Shell latency, cold process startup, percentiles or a
before/after improvement claim. They include the action's worker communication.

A fourth action, profiled only within that same boundary, took 4.704 wall seconds
and 4.295 host-process CPU seconds. It reproduced **731 SQLite executes plus four
batches** and recorded 27,288,711 Python/C calls. The profiler observes the calling
thread. Its substantial overhead is why unprofiled samples are reported separately.

| Function in the profiled product action | Calls | Inclusive seconds |
| --- | ---: | ---: |
| SQLite admission decoder | 146 | 0.179 |
| `FactComponents` construction | 29 | 0.048 |
| Migration loading | 97 | 0.132 |
| Event construction validation | 1,052 | 0.073 |
| `canonical_json_bytes` | 9,312 | 0.566 |
| SQLite `execute` | 731 | 0.323 |

Inclusive times overlap and must not be added. The external profile explicitly
includes 6,313 fixture-inclusive executes; its 599 admission decodes, 113 component
constructions and predicted one-fifth action saving cannot be applied directly to
this product-only window. Different source coordinates or profiling boundaries
may also contribute; its raw profile was not supplied. This does not invalidate
the broader findings about repeated validation, complexity and missing latency.

The current product trace attributes all 29 `FactComponents` constructions to
`read_current_preparation_frontier`. The selected owner already has a component
cache, but this reader bypasses it. Another 68 admission reads load migrations
through the ordinary history path. Those two paths explain the 97 migration loads.
The admission decoder's inclusive cost itself includes migration work, so a
separate decoder-cache estimate must not count that saving twice.

Canonical processing remains significant, but it is not synonymous with event
decoding. Leading callers reconstruct capability declarations, normalize contract
schemas, and derive tool/computer/Run binding digests. Runtime publication getters
reparse their captured manifest JSON on materialization. The next investigation
must address reuse of already validated, generation-bound metadata and the actual
operation boundaries, rather than globally trusting every newly read database
payload. The 64-entry / 16-MiB retention limit is a production selected-owner bound;
its suitability and eviction behavior still need an active/idle Shell workload.

Evidence: `/private/tmp/brane-admission-cpu-gy0w28vf/measure_action.py`,
`timing.json`, `action.prof`, `baseline.log` and `baseline-manifest.json`.
Command: `.venv/bin/python /private/tmp/brane-admission-cpu-gy0w28vf/measure_action.py`.
All four scenario executions passed and the recorded source remained unchanged.
No native-engine suite or product modification was needed for this attribution
question. The platform objective and previously recorded failures remain open.

### Loaded publication owns parsed manifests — 2026-11-02

R&D correction from the product-only profile above. Each loaded runtime
publication now retains its two parsed manifest snapshots, with separate source
and activation validation. Ordinary materialization lends detached copies of
those already validated graphs. Concurrent first readers parse once; a failed
parse publishes nothing. Changed captured inputs are parsed again, and a new
publication owns a new cache. Retention ends with that publication and is bounded
by its captured catalog, independently of the selected storage fact cache.

This is one application composition path shared by every storage backend. It
does not retain permission verdicts, change plugin contracts, skip lifecycle
checks, or trust newly read database payloads. ADR-118's accepted loaded-release
identity rule remains unchanged. Copies include nested frozen-JSON backing
arrays so callers cannot mutate the publication's retained manifests.

The exact same public one-Move SQLite action passed three unprofiled samples
and a fourth profiled sample, with fixtures and teardown excluded:

| Product action measurement | Before | After |
| --- | ---: | ---: |
| Unprofiled wall seconds, three samples | 2.213 / 2.131 / 2.123 | 1.747 / 1.714 / 1.652 |
| Median unprofiled wall seconds | 2.131 | 1.714 |
| Profiled Python/C function calls | 27,288,711 | 11,844,946 |
| Python SQLite `execute` calls | 731 | 731 |
| Python SQLite `executemany` calls | 4 | 4 |

The local median decreased about 20%. This is a warm mounted-runtime diagnostic,
not a Shell, cold-start, native-engine or production-percentile latency claim.
The SQL count is unchanged: eliminating redundant storage acquisitions remains
necessary, and this CPU correction does not close that objective.

Five focused publication tests passed, covering concurrent parsing, detached
mutation, changed/failed inputs, plugin disablement and disable/enable changeback.
All 13 bundled source manifests also passed a detached-copy shape check. A wider
22-test onboarding/publication consumer check passed 20 tests; two onboarding
mock expectations omit the existing `memory_native_vector_layouts=None` argument.
Both failures reproduce when importing the saved original publication module.
They remain open; no product or test expectation was changed to conceal them.
Four package-boundary checks, Ruff on the two changed Python files, and structure
checks on both affected parent directories passed. No exhaustive or five-engine
suite was run for this engine-independent metadata slice.

Evidence: `/private/tmp/brane-runtime-metadata-b2alcw6m/`, including
`baseline-timing.json`, `timing.json`, both profiles, `publication-tests.log`,
`publication-consumers.log`, `original-consumers.log`, `commands.txt`,
`candidate.patch` and `review.json`. All four timed actions returned one succeeded
Move; source hashes were unchanged during capture. The report was appended after
capture. These are focused R&D results, not release qualification.

### One atomic model start and complete occurrence readback — 2026-11-02

R&D change to the shared model operation. The Move, input selection, inference
intent and exact child invocation-started event now commit together in canonical
order. Previously the child started event opened another writer and another
independent readback, with no provider effect between those bookkeeping phases.
Both the closed command and existing generic callback path now use the same
atomic boundary. The separate `_record_started` implementation was removed.

One independent post-commit snapshot proves the complete start before provider
execution. Its occurrence queries return complete canonical events, compare the
full records and retain an extra row to detect duplicates. Selection and intent
share a bounded query; the child started occurrence retains its own selector.
Settlement similarly uses its complete occurrence results once instead of
repeating those queries and then fetching the same events by ID. Existing
authority callbacks, delegation checks and terminal relation checks remain.

ADR-123, its exact companion, ADR-175 and the register clarify this composition
within the approved operation-owned command work. A known precommit failure
rolls back the whole start. Uncertain commit or missing/contradictory readback
allows neither provider dispatch nor retry. Provider execution and terminal
provenance remain outside the start transaction. No schema, provider identity or
plugin capability boundary changes, and no optimized/fallback branch was added.

The same ordinary public one-Move Agent launch passed on every engine. Counts
exclude fixture setup and teardown; no candidate routing override was used:

| Engine | Previous product executes | Current product executes | Change |
| --- | ---: | ---: | ---: |
| SQLite | 731 | 712 | -19 |
| PostgreSQL | 1,109 | 1,079 | -30 |
| SQL Server | 1,349 | 1,316 | -33 |
| MySQL selected owner | 1,858 | 1,816 | -42 |
| Oracle | 1,980 | 1,943 | -37 |

SQLite retains four `executemany` calls. PostgreSQL's 1,077 nested driver-internal
executes are reported separately from the 1,079 product submissions. Baselines
are the preceding five-engine handoff capture; the intervening parsed-publication
metadata change left SQLite SQL counts unchanged and contains no database calls.
Every current capture returned one succeeded Move with unchanged source hashes
during its measurement window. These are Python submission counts, not counts
of full transactions or internal database table accesses.

Three unprofiled, fixture-excluded SQLite action samples were **1.779, 1.761 and
1.680 seconds**. The preceding metadata slice's median was 1.714 seconds; this
slice's median is 1.761 seconds. No additional latency improvement is established.
An earlier contended intermediate capture is retained but excluded from the
timing comparison. These warm local samples do not establish Shell latency,
cold-start behavior or production percentiles.

Focused SQLite tests passed for the actual public launch, whole-start rollback
after child append, caught command failure, commit/cleanup uncertainty, exact
child identity, changed policy, two sequential Moves and missing/duplicate
receipts. Duplicate receipt cases append real canonical contradictions before
the independent readback. The caught-child-append and lost-commit-reply contracts
also passed on PostgreSQL, SQL Server, MySQL and Oracle. The four package boundary
checks passed. An initial ADR length check failed at 400 lines; the clarification
was consolidated without removing the implementation/qualification distinction,
and all three focused ADR checks then passed. Ruff and all five affected parent
directory structure checks passed.

The remaining profile still has **21 model-authority observations and 42 closed
storage acquisitions** for one Move. Eliminating duplicate observation ownership
across model and context preparation remains the primary unresolved work. The
production 64-entry retention budget still needs a Shell workload measurement;
private implementation fingerprints and parallel generic/closed paths elsewhere
remain consolidation work. The fixture-inclusive external critique identifies
these valid structural concerns, but its predicted CPU savings cannot be
substituted for the product-only measurements above.

Evidence: `/private/tmp/brane-model-start-phase-zi0ezp0x/`, including `results.json`,
`timing.json`, `action.prof`, `remaining-boundaries.json`, `native/*-events-after/`,
focused test logs, `commands.txt`, `candidate.patch` and `review.json`. Product
source is identical across the completed captures. Test strengthening and ADR
wording adjustments after the first timing capture, and this later report append,
are recorded separately in the review. The disposable SQL Server, MySQL, Oracle
and Oracle seed containers are removed; the pre-existing PostgreSQL fixture is
retained. Previously recorded unrelated failures remain open. MCP was not rerun
for this model-start slice; no exhaustive suite, release qualification or timeout
tuning ran.

### Explicit context ownership and product latency — 2026-11-03

R&D continuation of the ordinary public one-Move Agent scenario. Native model
measurement now owns its disclosure and result checks; the surrounding compaction
service retains local custody checks without acquiring model authority again.
Returning an already prepared request checks its identity and budget. Actual
model dispatch still requires fresh authority.

Initial Profile selection and compactor admission share one admitted read phase.
`BoundCompactionProvider` now has one currentness policy over explicit detached
facts. Its separate generic/closed implementations and private method fingerprints
were removed. The model owner can supply the requested Context facts from its
own final acquisition; otherwise the Context owner acquires them after the model
callback. Both routes apply the same current Context policy. A model callback
cannot turn a missing fact result into permission or bypass that policy.

An empty host-validated tool exchange returns without a retention callback or
writer. Nonempty retention uses the existing phase transaction owner and retains
its source, Run and exact grant checks, rollback and uncertain-outcome handling.
Custom iterables are outside this internal value contract. No plugin capability
contract or concrete database dependency was introduced.

The shared writer observation also accepts an optional caller history pin when
the same admitted writer already captured the history and revision. This fixes a
reproduced two-turn Agent failure without weakening phase, scope, revision or
rollback-sensitive witness checks. The Basic Inference fixture now uses the
selected storage owner, matching application composition.

| Same fixture-excluded SQLite action | Before this slice | Current |
| --- | ---: | ---: |
| Python `execute` submissions | 712 | 685 |
| `executemany` submissions | 4 | 4 |
| Three-sample median wall seconds | 1.761 | 1.391 |
| Model-authority observations in the profile | 21 | 13 |
| Closed storage acquisitions in the profile | 42 | 26 |

Current unprofiled samples are 1.530, 1.391 and 1.381 seconds. A fourth profiled
action and the independent statement/phase meter both reproduce 685 executes and
four batches. All actions return one succeeded Move. Captured source hashes are
unchanged during measurement. These are warm local diagnostic samples, not Shell
latency, cold-start results or production percentiles. SQL submissions include
transaction-control statements; they are not 685 independent transactions.

The seven changed product files have 123 added and 171 removed lines, a net
reduction of 48. The 78-test focused suite passes, including actual Basic
Inference, two-turn Agent, routing, cancellation, revocation and callback policy
cases. After the final nonempty-retention transaction change, its three focused
cases pass again. Four package boundary checks, three focused ADR checks, Ruff
and seven affected directory structure checks pass. The three shared writer
observation contracts also pass on PostgreSQL. An intermediate SQL Server public
action passed; its optional-history fixture exposed a contradictory selected-owner
pin and was corrected. That intermediate capture is not final-code evidence.

Final-code public action measurement in this entry is SQLite only. PostgreSQL,
SQL Server, MySQL and Oracle public action reruns remain pending for the next
coherent cross-engine checkpoint. MCP and the Shell were not rerun. No exhaustive
suite, qualification or timeout tuning ran. Previously recorded unrelated failures
remain open; the reproduced two-turn Agent and Basic fixture failures above are
resolved by the focused cases.

The remaining 685 calls are excessive. The current product profile still has
124 admission decodes, 29 `FactComponents` constructions and 91 migration loads.
Decoded admission reuse, immutable adapter metadata reuse, remaining independent
phase ownership and private fingerprints elsewhere remain work. The 64-entry
production retention bound still needs an actual Shell working-set and eviction
measurement. These results do not establish platform completion.

Evidence: `/private/tmp/brane-context-effect-ownership-h6raihts/`, especially
`timing.json`, `action.prof`, `remaining-boundaries.json`,
`native/sqlite-events-after/execution.json`, `explicit-context-focused-final.log`,
`explicit-context-retention-final.log`, `results.json` and `review.json`.

### Reuse installed storage code and complete the native checkpoint — 2026-11-03

R&D continuation. The five bundled adapters now reuse their loaded migration
values, compiled schema manifest and fixed fact-reader programs within the
process. These contain no database connection, runtime fact or permission.
Explicit migration inputs and maintenance loaders remain fresh; changing installed
storage code requires a process restart. Independent selected storage owners
share only these programs, and closing one owner does not invalidate another.

The same fixture-excluded SQLite Agent action still submits **685 executes and
four batches**. Its profile now contains **zero migration loads and zero
`FactComponents` constructions**, compared with 91 and 29 in the preceding
profile. Admission decoding still runs 124 times; its inclusive profiled time
fell from 0.154 to 0.060 seconds. Canonical JSON encoding remains at 6,238 calls.
Three unprofiled action samples are 1.448, 1.297 and 1.308 seconds, with median
**1.308 seconds**, compared with 1.391 seconds in the preceding slice. This is a
small local diagnostic improvement, not a Shell or production percentile result.

The accumulated context ownership changes now have final-product native captures:

| Public one-Move Agent action | Before context ownership changes | Current executes |
| --- | ---: | ---: |
| SQLite | 712 | 685 |
| PostgreSQL | 1,079 | 1,046 |
| SQL Server | 1,316 | 1,236 |
| MySQL | 1,816 | 1,696 |
| Oracle | 1,943 | 1,729 |

All five actions succeed with one Move. The current metadata reuse itself does
not explain these SQL reductions: the preceding context changes removed calls,
while metadata reuse removes Python and filesystem work. Counts exclude fixture
activity and, for PostgreSQL, 1,044 nested driver-internal executions. They include
SQL transaction-control submissions and are not counts of independent transactions.
Product source is identical across all final native captures.

The composed model/MCP/model workflow passes; its measured MCP invocation remains
**193 executes and two batches**, with production currentness, successful
settlement, retired owner and five confirmed cleanup receipts. The original
typed OAuth document-read scenario also passes at **112 product executes and two
batches**, including 42 read executes; its 18 in-flight fixture executes are
excluded. Neither measurement establishes end-user latency.

The 29-test initial check and overlapping 50-test focused check pass, including
all-adapter code reuse, failed-load recovery and fresh maintenance inputs. Three
writer observation contracts pass on MySQL and Oracle. SQL Server passes two
initially; the optional-history fixture incorrectly removed a required connection
owner. A separate owner fixes that fixture and the isolated third case passes.
PostgreSQL's three writer contracts passed in the preceding slice and were not
rerun here. Four package-boundary tests, Ruff and structural checks over 17
affected source directories pass. The review found no production mutation of the
shared component values after construction. No plugin contract or authority
decision changed, and no new product file or dependency was added.

Evidence: `/private/tmp/brane-installed-storage-code-xpema4ld/`, including
`timing.json`, `action.prof`, `native/*-events-after/execution.json`,
`mcp/summary.json`, `oauth/breakdown.json`, focused logs, `commands.txt`,
`candidate.patch`, `results.json` and `review.json`. The owned SQL Server, MySQL
and Oracle fixtures were removed; the existing PostgreSQL fixture remains.

The remaining boundary count, repeated canonical value validation, private
implementation fingerprints, and the actual Shell working set and phase latency
remain unresolved. In particular, the 64-entry retention budget is not justified
by a Shell measurement. No exhaustive suite, release qualification or timeout
tuning ran. Previously recorded unrelated failures remain open. This checkpoint
does not establish platform completion.

### Validate fixed Run lineage once per owner — 2026-11-03

R&D continuation of the same public Agent action. The ordinary sequential and
function-tool Run owners now capture one validated, content-free lineage value.
It contains owned canonical bytes for the original Job metadata, binding,
authority scope, delegation scope and fixed identities. Subsequent comparisons
still inspect both current records and captured DTOs, including nested mutable
array backing. They cannot rebase the expected lineage. Current lifecycle state,
delegation revision, grants, runtime callbacks and effect admission remain outside
this value and retain their existing checks. No database-specific path, plugin
contract, durable schema or digest protocol changed.

The existing strict kernel validators run when the owner captures the value;
they remain unchanged for new or arbitrary inputs. Repeated lineage checks no
longer rebuild the nested tool bindings and argument schemas. This is one shared
implementation for both Run owners, with no generic/optimized policy pair.

| Same fixture-excluded SQLite action | Before | Current |
| --- | ---: | ---: |
| Python executes / batches | 685 / 4 | 685 / 4 |
| Job-metadata validations in profile | 43 | 4 |
| Run-binding validations in profile | 101 | 24 |
| Run-binding digest derivations in profile | 95 | 17 |
| Canonical JSON encoding calls in profile | 6,238 | 3,931 |
| Three-sample median wall seconds | 1.308 | 1.297 |

Current unprofiled samples are 1.414, 1.297 and 1.271 seconds. No meaningful
wall-clock improvement is established at this sample size. Profiled function
calls fell from 9,172,073 to 7,803,463; inclusive lineage comparison time fell
from 0.279 seconds to approximately 0.050 seconds for its canonical comparisons.
These diagnostic profiles include instrumentation overhead, and their inclusive
times must not be added together. All four public actions succeed with one Move
and unchanged source hashes during measurement.

Seven initial checks pass. The regression batch has 18 passing checks plus one
test-loader error from an incorrect class name; the corrected worker-currentness
class then passes all 17 checks. Coverage includes mutable binding/metadata
rejection, inconsistent initial lineage, fixed captured values, ordinary callback
delivery, running-Move checks, cancellation, worker replacement and revoked grants.
These groups overlap. The composed MCP workflow also passes at 193 executes and
two batches, with successful settlement, retired owner and five cleanup receipts.
Its first attempt could not bind the local fixture socket inside the sandbox;
the authorized local-server rerun passed. Four package-boundary checks, Ruff and
all three affected source-directory structural checks pass.

Evidence: `/private/tmp/brane-run-lineage-values-_kk9i04t/`, including `timing.json`,
`action.prof`, preserved initial failures, focused logs, `mcp/summary.json`,
`commands.txt`, `candidate.patch`, `results.json` and `review.json`. Native databases,
OAuth and the Shell were not rerun for this shared Python change; their prior
results are not final-source evidence for it. No exhaustive suite or qualification
ran. The remaining SQL boundary count is unchanged and remains primary work.

### Shell cache working set and unprofiled HTTP timing — 2026-11-03

R&D investigation following the boundary-ownership review. No product source,
authority rule, callback boundary, polling interval or retention budget changed.
The existing actual-Chrome rehearsal ran against the current source and a fresh
disposable SQLite home. A separate pass disabled SQL tracing, profiling and
retention instrumentation to measure HTTP wall time. Both passes preserved the
same 8,327-file source manifest throughout their measurements.

| Finite HTTP cohort | Requests | Python execute | Batches |
| --- | ---: | ---: | ---: |
| First load | 41 | 494 | 2 |
| Ordinary page reload | 36 | 412 | 0 |

The cohorts begin with browser-authority bootstrap/renewal and end with the
initial conversation stream response. They exclude corpus longpolls and later
periodic requests. The earlier Shell checkpoint had 504/417 executes; this
remeasurement does not attribute the difference to any single intervening slice.
It does establish that the Agent-only reductions have not closed the Shell's
request-composition gap.

The unprofiled first-load HTTP cohort spans 0.600 seconds. Three reload samples
span **0.356, 0.336 and 0.336 seconds**, median **0.336 seconds**. Reload phase spans
are approximately 0.018–0.021 seconds for browser authority, 0.300–0.324 seconds
for catalog/status requests and 0.252–0.270 seconds for conversation requests.
Those phases overlap; their spans must not be summed. Browser asset loading,
rendering and user interaction are outside this timing. The SQL-instrumented
reload spans 1.228 seconds and is not used as an unprofiled latency result.

The same empty fixture has no configured executable/routing Profiles: each
finite cohort includes the two existing inputs/routing 503 responses. This is
an empty-workspace diagnostic, not configured-product or release qualification.
No model, OAuth or other external provider effect was invoked.

The selected retention owner publishes at most **two entries**, with a measured
peak of **4,427 retained bytes**, and records **zero evictions**. Warm reload and
idle reuse the retained identity/settings facts. Lookup counters describe the
selected owner's lookup, not a guarantee that every miss causes SQL; scope-local
candidates have their own lookup. This rules out retention thrashing as the
cause of this fixture's idle SQL. It neither validates the production 64-entry
limit nor proves thrashing in a configured 61-plugin workspace. That larger
working set still needs measurement before sizing the cache.

Over **35.004 seconds** of visible idle, the meter records **425 executes**:
191 HTTP and **234 background**. The background contribution is 68 pending-input,
34 queued-turn, 34 scheduler and 98 relevance submissions. Periodic alignment
differs from previous idle windows, so their raw totals are not a matched
regression comparison. Idle opens/closes no physical connections. All 14 handles
close during the complete rehearsal, peak six, zero live, and no observer errors.
Repeated worker observations and independent request owners remain structural
targets; increasing retention capacity alone cannot remove this measured work.

The Run trace also retains 13 model-currentness observations and 26 acquisitions
in the latest Agent profile. Generic Profile and mounted-publication readers
still acquire independently inside operation composition. Collapsing them must
preserve fresh observations around actual provider callbacks: another process's
revocation is not visible in an already-open snapshot merely because that
snapshot is atomic. No such boundary was removed in this investigation.

Evidence: `/private/tmp/brane-shell-retention-llzlxgkv/`, including the two
disposable launch scripts, `shell-connected/execution.json`, content-free
`shell-connected/retention.json`, `analysis.json`, `shell-timing/execution.json`,
`timing-analysis.json`, `source-manifest.json` and `review.json`. Both Core
processes, frontend processes and browser tabs are closed. Native engines,
Agent/MCP/OAuth regressions and exhaustive suites were not rerun for this
measurement-only change; the report diff and source scope were checked instead.


## R&D checkpoint — one server worker observation clock (2026-11-03)

The actual empty-Shell baseline above identified three independent Agent
availability observations: pending inputs, queued turns, and scheduled work.
The server now composes their four presence facts into one selected-storage
acquisition per polling cycle. All five adapters use the same data-layer program;
Oracle retains its native admission/read mechanics. This implements ADR-175's
existing bounded fact-composition decision, not a new authority or permission cache.

The application owns the clock and its three subscriptions. A subscriber consumes
an observation at most once. Failed observations replace old hints with failure.
Native custody closes before publication. The clock joins ordinary update pause
and shutdown: pause prevents new acquisitions, an in-flight acquisition must
settle, and failed closure keeps storage open. Startup rollback also releases
subscribers if their clock has not started. Standalone consumers retain their
explicit standalone composition; the server does not recognize private structural
fingerprints or silently switch to an adapter-specific path.

Positive hints still enter the existing fresh claim, reconciliation and authority
paths. Queue draining does not wait for a new presence observation per turn, and
HTTP notification still wakes the worker immediately. Pending and scheduled
executions retain settlement custody. A scheduler clock jump takes full missed-work
reconciliation, since a shared hint could predate the jump. Discovery of independent
writers remains periodic; these hints are neither event delivery nor effect authority.
Plugin contracts, feature ownership and database-only callback protections remain.

### Same actual Chrome/Shell measurement

The same disposable empty-home fixture, frontend and request cohorts were used.
Startup and fixture work are excluded. The two expected 503 responses per cohort
come from missing configured input/routing providers; this is not a configured
product or a measurement of the user's live home.

| Observable | Before | After |
| --- | ---: | ---: |
| First-load finite cohort, 41 requests | 494 executes + 2 batches | 494 executes + 2 batches |
| Warm-reload finite cohort, 36 requests | 412 executes | 412 executes |
| Visible idle, approximately 35 seconds | 425 executes | 356 executes |
| Idle HTTP work | 191 executes | 191 executes |
| Idle Agent availability work | 136 executes | 67 executes |
| Other idle background work | 98 executes | 98 executes |

The new idle window was 35.0069 seconds. The meter reports valid attribution,
no observer errors, 14 physical opens and 14 closes over the full fixture,
peak six live handles and zero remaining live handles. No timeout was increased.

A separate pass disabled SQL instrumentation, retention instrumentation and
profiling. First-load Core HTTP cohort time was 0.6230 seconds. Three reloads were
0.331710, 0.332695 and 0.320626 seconds: median **0.331710 seconds**, against the
previous **0.335958 seconds**. This small difference does not establish a
meaningful latency improvement. These are overlapping Core HTTP cohort spans,
not browser rendering/asset time. Foreground ownership remains the next target.
The empty fixture still does not establish retention capacity for a configured Shell.

### Verification, complexity and remaining work

- The focused SQLite/lifecycle/update/scheduler batch passed 51 tests. Subsequent
  focused checks passed 13 worker/clock-jump checks, three real submission/due-work
  checks, and 12 lifecycle/architecture checks. Counts describe commands and overlap.
- The same three changed availability contracts passed on each native engine:
  PostgreSQL (3.29 seconds), SQL Server (38.24), MySQL (28.36), Oracle (41.45).
  These are runner times including each test's setup/cleanup, not action latency.
  The uniquely owned SQL Server, MySQL and Oracle fixtures were removed; the
  pre-existing disposable PostgreSQL fixture was left running.
- Coverage includes new canonical work, malformed presence evidence, unconfirmed
  native cleanup, shared observation consumption, failed-read replacement, pause
  during acquisition, clock jumps, fresh claims after notification, startup failure,
  and closure failure/retry before storage teardown. Ruff and the four package
  boundary checks pass. Fifteen affected source directories pass the structure check.
- The first composed attempt found an internal polling owner incorrectly included
  in HTTP service arguments; it was corrected by returning that owner separately.
  Three initial contract failures used an invalid millisecond timestamp in the
  fixture; the fixture now uses the existing second-precision contract. Failure
  evidence and exact commands are retained with the disposable artifacts.
- This slice changes 16 product paths: 255 added lines and 14 removed, including
  one 115-line polling owner. It is **not** a complexity-reduction claim or closure
  of the wider performance goal. No new durable object, dependency, plugin import,
  global connection cache or permission cache was introduced.
- The 412 foreground reload executes, other background observations, configured
  Shell retention sizing, and remaining Agent/MCP/OAuth operation boundaries are
  still open. This slice did not rerun those full workflows on every engine and
  does not claim new reductions for them. No exhaustive suite or release
  qualification was run.

Evidence: `/private/tmp/brane-shared-worker-poll-dx6xmvjq/`, including
`analysis.json`, `shell-connected/`, `shell-timing/`, `native/`,
`source-manifest.json`, `measurement-manifest.json`, `candidate.patch`,
`commands.txt`, `review.json` and the focused test logs.
## R&D checkpoint — one runtime catalog acquisition (2026-11-03)

Runtime loading, plugin-view catalogs and activated-contract catalogs now consume
one closed selected-storage acquisition. It reads current admission/publication
coordinates and the complete activation inventory in one native snapshot, then
releases storage before returning typed facts. The existing canonical activation
decoders and kernel policy remain unchanged. Fetching inventory rows in batches
does not add SQL per plugin or impose a new plugin-count limit. Generic callback
sessions and caller-owned writer reads retain their existing contracts.

All five providers delegate to the same data-layer program. The selected
configuration facet borrows its existing connection owner. External history
custody spans the call. A shared acquisition lifetime also replaces the worker
availability reader's duplicate snapshot/cleanup handling. The closed port
requires captured selection coordinates; it does not discover a database or
silently fall back to a generic session. Runtime/catalog fixtures now capture
those coordinates explicitly.

### Matched actual Chrome/Shell measurement

The same disposable empty-home fixture, frontend and finite request cohorts were
used. Fixture/startup SQL is excluded. Each cohort still has the same two 503
responses for missing configured input/routing providers. No live home or model
provider was used.

| Observable | Previous | Current |
| --- | ---: | ---: |
| First-load cohort, 41 requests | 494 executes + 2 batches | 460 executes + 2 batches |
| Warm-reload cohort, 36 requests | 412 executes | 376 executes |
| Three plugin-view catalog requests per reload | 39 executes | 15 executes |
| Three activated-contract requests per reload | 27 executes | 15 executes |
| Unprofiled reload median, three samples | 0.331710 seconds | 0.320575 seconds |

Each changed SQLite catalog request now issues five Python executes: connection
busy-timeout configuration, transaction begin, one admission read, one inventory read, and
transaction rollback. First-load reduction is 34 rather than 36 because two cold
connection-setup statements land inside the domain-record request in this sample.
The full rehearsal still opens and closes 14 physical connections, peaks at six
and leaves none live. Native statement counts were not measured in this slice;
native verification below establishes focused behavior, not equal engine costs.

Unprofiled reload samples are 0.330271, 0.320575 and 0.297751 seconds; first load is
0.606096 seconds. SQL tracing, retention tracing and profiling were disabled for
these samples. This small sample does not establish a reliable latency gain.
The spans cover Core HTTP cohorts, excluding browser assets and rendering.

The 35.0049-second idle window contains 298 executes: 133 HTTP and 165 background.
The previous window had 356: 191 HTTP and the same 165 background. Fewer periodic
HTTP requests landed in the new window; this difference is **not attributed to
the catalog change**. Retention still peaks at two entries/4,427 bytes without
evictions in this empty fixture. Capacity for a configured Shell remains unproven.

### Verification and limits

- The focused SQLite catalog/availability/custody batch passes 19 tests. Two
  actual selected runtime-loading/history checks pass. A subsequent configuration
  facet check and four package-boundary checks pass. Commands are recorded in
  the private evidence directory; counts describe separate runs, not qualification.
- PostgreSQL passes 16 focused checks, including actual activation/catalog/runtime
  consumers. SQL Server, MySQL and Oracle each pass the same six catalog/worker
  contracts. No native checks were skipped. Runner wall times including fixture
  work are 17.77, 74.47, 54.97 and 79.88 seconds respectively.
- Coverage includes new lifecycle state, complete inventory across fetch batches,
  foreign history/participants, unconfirmed cleanup, caller-owned writer reuse,
  disabled or changed-source plugins, runtime import and external history custody.
  Ruff and all 18 affected source/test directory structure checks pass.
- Initial failures are preserved: the first implementation assumed a nonexistent
  SQLite private identity attribute; it now uses captured provider coordinates.
  New synthetic IDs were corrected to valid dotted identifiers. Existing failure
  doubles now exercise the new port rather than passing merely because it is
  missing. Raw runtime fixtures were updated to use captured selection.
- Broader legacy runtime-loading tests still fail before this acquisition because
  their homes lack initialized binding custody. Ten existing view-operation cases
  fail during fixture activation because native record schemas are unprepared.
  These are not claimed as passing or used to weaken admission. The selected real
  runtime/catalog consumers above pass; the broader fixture repairs remain open.
- This slice adds a typed fact result and one adapter port/program, and consolidates
  acquisition lifetime handling. Across 17 product paths it adds 232 lines and
  removes 80, a net increase of 152. It does not close the wider complexity problem.
  Agent/MCP/OAuth measurements, configured-Shell capacity and exhaustive suites
  were not rerun. No release qualification, timeout tuning or dependency repinning
  occurred.

Evidence: `/private/tmp/brane-runtime-catalog-j78u36ha/`, including the unchanged
product manifest used for both Shell passes, `sql-analysis.json`,
`timing-analysis.json`, native diagnostics, focused logs, `commands.txt`,
`candidate.patch` and final review. Both local servers/frontends and both browser
tabs are closed. The three newly owned native fixtures were removed; the
pre-existing PostgreSQL fixture was left running. Only tests and this report
changed after measurement. The remaining 376 reload executes, repeated Python
admission decoding, request composition and configured-workspace latency remain
unfinished primary work.

## R&D checkpoint — complete model receipts in one acquisition (2026-11-03)

Model start and settlement now obtain their committed receipt through one closed
selected-storage port. The shared adapter program reads the Job, Run, complete
Move prefix, bounded canonical event occurrences and reverse-relation evidence
together. The previous application-side sequence of separate repository reads
is removed. Every bundled adapter implements the same port; no native session,
permission decision or plugin callback escapes it. This applies ADR-175's
existing fact-composition decision and preserves ADR-123's independent readback.

The acquisition retains an extra occurrence/Move/relation witness so truncation
cannot hide a duplicate or unexpected tail. Settlement checks all five reverse
targets of a successful model relation. A missing target inventory, conflicting
relation, changed parent, foreign history or unconfirmed cleanup withholds the
receipt. Failed readback after commit remains outcome unknown and grants neither
provider dispatch nor automatic retry. The model's subsequent authority checks
are unchanged.

### Same public one-Move Agent action

The portable meter surrounds only `execute_function_tool_cli_launch`; fixture
construction, canonical verification and teardown are excluded. Every action
succeeds with one completed Move. PostgreSQL's nested driver executions are
reported separately and excluded from the application counts.

| Adapter | Previous recorded executes | Current executes |
| --- | ---: | ---: |
| SQLite | 685 | 652 |
| PostgreSQL | 1,046 | 993 |
| SQL Server | 1,236 | 1,203 |
| MySQL | 1,696 | 1,651 |
| Oracle | 1,729 | 1,696 |

SQLite also submits four `executemany` batches in both captures. Its immediate
matched baseline attributes **35 → 2 executes** to the two receipt acquisitions:
start **10 → 1**, settlement readback **25 → 1**. The complete settlement phase,
including its unchanged writer, moves from 50 to 26. The native previous totals
come from the earlier installed-storage-code checkpoint, so their deltas are not
attributed exclusively to this receipt change. These are Python submissions,
including transaction controls, not counts of independent SQL transactions.

Each current receipt acquisition uses one execute on SQLite/PostgreSQL, seven on
SQL Server, nine on MySQL and thirteen on Oracle. The latter counts expose
remaining native transaction/lease controls around the payload acquisition. For
example, SQL Server still performs an initial observation, an exit witness and
idle/reset work; Oracle's measured owner-principal fixture also prepares its
session and checks table presence on each lease. This checkpoint does not claim
that those remaining costs are necessary or that a low global budget is met.

The separate unprofiled SQLite action samples are **1.191892, 1.193287 and
1.188767 seconds**, median **1.191892**, against the immediate baseline median
**1.272729**. This is a small local diagnostic sample, not a Shell or production
percentile result. The calling-thread profile records 652 executes, 122 admission
decodes (0.0521 seconds inclusive), and 3,931 canonical encodings (0.2400 seconds
inclusive). Inclusive times overlap. The manifest confirms unchanged product
source across these measurements and the final native checkpoint.

### Verification and remaining structural work

- All six SQLite receipt contracts pass. Final PostgreSQL positive/completeness
  and conflicting-relation cases pass; its earlier six-case run predates the
  final query-shape adjustment and is not presented as identical-source evidence.
  SQL Server, MySQL and Oracle each pass the final positive, reverse-conflict,
  and foreign-history/cleanup contracts, with no skips.
- Nine focused authority, custom-writer, worker-revocation and unknown-outcome
  regressions pass. They precede the final receipt query-shape adjustment; the
  final all-adapter receipt checks cover that adjustment. Four package-boundary
  tests, Ruff and all thirteen affected source/test directory structure checks pass.
- Review found a missing reverse-inventory acceptance gap in the new application
  wrapper; it now rejects an incomplete inventory and has a focused regression.
  Initial test-fixture identifier and duplicate-participant mistakes were fixed;
  the failure logs remain available. No timeout was increased.
- The slice adds 382 and removes 96 product lines across twelve paths, a net
  increase of 286. It removes the old model receipt read sequence, but does not
  resolve the wider duplication and private-implementation recognition problem.
- The existing inactive terminal command/readback candidate was measured on this
  source using explicit test substitutions. It passes at 650 executes versus
  ordinary routing's 652. It was not activated or taken through another native
  cycle: its historical larger benefit is not reproduced on current code.
- The remaining model path still performs thirteen authority observations and
  twenty-six acquisitions, accounting for 103 executes. They bracket real
  computer/Memory/remote participant callbacks as well as outer model/context
  boundaries. Consolidation must distinguish pure fact consumers from those
  callbacks. The terminal owner still accounts for 113 executes. These and
  repeated native lease/guard work remain primary structural targets.
- Configured-Shell latency and retention capacity, the remaining Shell request
  composition, and the other platform scenarios are unfinished. MCP/OAuth and
  the Shell were not remeasured in this slice. No exhaustive suite, release
  qualification, dependency repinning or packaged-adapter qualification ran.

Evidence: `/private/tmp/brane-model-boundary-zn5c_6hh/`, including
`baseline-calls.json`, `candidate-calls.json`, `receipt-checkpoint.json`,
`baseline-timing.json`, `timing.json`, the profiles, `native/`, focused logs,
`remaining-operation-owners.json`, `terminal-candidate-calls.json`,
`candidate.patch`, `diffstat.json`, `commands.txt` and `review.json`.
The newly owned SQL Server, MySQL and Oracle fixtures were removed. The wider
performance objective remains active.

## R&D checkpoint — shared native closed-read ownership (2026-11-03)

Runtime catalogs, worker availability and model receipts now let their common
adapter program acquire the selected lease and own its native snapshot cleanup.
SQL Server, MySQL and Oracle no longer route these callback-free programs through
generic callback-observation snapshots. SQL Server's acknowledged control batch
also supplies its existing clean pool-return proof. Oracle and SQL Server retain
both maintenance barriers. MySQL retains fresh structural-generation/context
observations before and after its snapshot; supported maintenance still withholds
the result. The currentness readers reuse the same native lifetime. Generic
callback sessions, authority decisions, independent receipts and plugin ports are
unchanged. This applies ADR-175's accepted closed-acquisition semantics.

The same fixture-excluded public one-Move Agent action succeeds on every adapter:

| Adapter | Previous executes | Current executes | Each model receipt, previous → current |
| --- | ---: | ---: | ---: |
| SQLite | 652 | 652 | 1 → 1 |
| PostgreSQL | 993 | 993 | 1 → 1 |
| SQL Server | 1,203 | 1,195 | 7 → 3 |
| MySQL | 1,651 | 1,645 | 9 → 6 |
| Oracle | 1,696 | 1,692 | 13 → 11 |

SQLite still has four `executemany` submissions. Native transaction-control
statements are included; these totals do not count independent transactions.
The Agent savings are small because only its two model receipts use the changed
lifetime. Catalog and worker readers use it too, but their native workload totals
were not remeasured here. No broad performance closure is claimed.

Separate unprofiled SQLite action samples are 1.256254, 1.185123 and 1.184093
seconds (median 1.185123), versus the previous three-sample median 1.191892.
This does not establish a latency improvement. The profile still records 3,931
canonical encodings and 122 admission decodes. Native action latency, configured
Shell capacity/latency, MCP and OAuth were not remeasured in this slice.

Focused verification and review:

- SQLite passes six receipt checks, seven catalog checks, six worker checks and
  nineteen SQL Server native-control unit checks. Four package-boundary checks,
  Ruff and all nine affected source/test directory structure checks pass.
- PostgreSQL passes seven catalog/receipt checks and three worker checks.
  SQL Server and Oracle each pass seven catalog/receipt checks; MySQL passes
  eight, including changed maintenance-generation rejection. No native case was
  skipped. All runs use the same product source. MySQL's concurrency check ran
  before the subsequent SQLite-specific writer-wait adjustment to that test.
- Concurrent catalog tests retain the admission snapshot when another request
  commits before inventory acquisition. SQLite's required DELETE journal instead
  permits that writer to commit after reader cleanup. Partial payload failure,
  foreign participants/history and unconfirmed cleanup withhold facts; a later
  fresh acquisition succeeds. Initial test failures from same-root nested writes
  and SQLite writer blocking are preserved, and the test now uses an independent
  thread with the correct journal semantics. No timeout was increased.
- The worker cleanup regression now injects failure at the shared phase owner
  after removal of its former private availability helper. Native worker cases
  on MySQL, Oracle and SQL Server were not rerun separately in this slice.
- Review found no additional product defect in the changed lifetime. Seven
  product paths add 58 and remove 33 lines, net +25. Generic callback guards and
  the remaining private-method recognition machinery are not claimed resolved.
- The inactive terminal-writer experiment on PostgreSQL passes at 992 executes
  versus ordinary routing's 993. Alongside the prior SQLite result of two saved
  executes, this rules it out as a substantial shortcut on these engines. It
  remains inactive; no SQL Server/MySQL/Oracle candidate test was run.

Evidence: `/private/tmp/brane-closed-read-owner-e0npoxw8/`, including the scoped
before files, source manifests, `counts.json`, `receipt-counts.json`, `timing.json`,
`native/`, focused logs, `candidate.patch`, `commands.txt` and `review.json`.
All newly owned native containers were removed; the pre-existing PostgreSQL
fixture remains running. No exhaustive suite, release qualification, repinning
or timeout tuning occurred. The broader structural performance goal remains open.

## R&D checkpoint — model preparation owns its initial observation (2026-11-03)

The shared model preparation flow now acquires release authority and local
steering facts together. Artifact materialization retains its checked writer and
precedes that observation. Selecting a context compactor no longer invokes model
authority callbacks: selection only reads registered configuration and its exact
compaction grant. The actual request preparer, compactor, context publication,
provider entry and native request release retain their fresh authority checks.
Generic participants still use their guarded path; remote turns do not acquire
the local steering queue. The two product files add 14 and remove 19 lines.

The same fixture-excluded public one-Move SQLite Agent action succeeds:

| Measurement | Before | After |
| --- | ---: | ---: |
| Python `execute()` calls | 652 | 648 |
| Python `executemany()` submissions | 4 | 4 |
| Model authority observations | 13 | 11 |
| Closed currentness acquisitions | 26 | 22 |
| Executes attributed to those acquisitions | 103 | 99 |
| Profiled canonical encodings | 3,931 | 3,699 |
| Profiled admission decodes | 122 | 118 |

Three unprofiled action samples have median wall time 1.204099 seconds before and
1.223169 seconds after; median process CPU time is 0.828509 and 0.817872 seconds.
This establishes no latency improvement. The small SQL reduction and fewer
Python calls do not close the structural performance gap. Both measurements use
the same fixture and exclude setup/cleanup; product source hashes were checked.

Twenty-three focused behavior tests and four package-boundary tests pass. They
include revocation after compactor selection and after transcript release,
cancellation, context publication rollback, real computer callback revocation,
local steering isolation, remote context use, and artifact owner/disclosure loss
at provider entry. The remote test exposed two unclosed fixture-owned SQLite
connections. Closing its AgentSessionService in cleanup removes both warnings;
the repeated remote test passes with allocation tracing and ResourceWarning
enabled. This was a fixture lifetime omission, not a new product pool defect.

Native adapters, MCP, OAuth and configured Shell were not remeasured here. The
product change is shared application composition with no dialect branches; this
does not constitute new native conformance evidence. No container cycle,
exhaustive suite, release qualification or timeout tuning was performed.

Evidence: `/private/tmp/brane-model-preparation-owner-9x1rjlyv/`, including source
manifests, before/after calls and profiles, timing samples, focused test logs,
allocation traces and the scoped patch. Remaining priorities are complete
operation acquisition/command ownership, reuse of validated representations,
removal of private implementation fingerprints, and configured Shell latency and
retention capacity. Further small getter reductions alone cannot meet the goal.

## R&D checkpoint — compose the complete Run metadata read (2026-11-03)

The selected model/native-effect fact operation now composes saved Profile,
scoped grants and both configuration frontiers as one bounded metadata query,
beside its Run graph query. Standalone Profile and grant readers use the same
query parts and decoders. Grant sets still span as many 16-selector chunks as
needed. Changed or invalid frontiers retain the original bounded invalidation
reader in the same snapshot. Authority policy, plugin ports, native admission,
cleanup, attachment and steering checks are unchanged; no cache was added.

The exact fixture-excluded SQLite Agent action goes from 648 to 625 executes,
with four `executemany` submissions in both. Five cold model fact acquisitions
go from 40 to 17 executes: ten graph/metadata queries plus seven steering reads.
All currentness acquisitions together go from 99 to 76 executes. Their count
remains 22, so this does not resolve the excessive number of operation phases.

| Adapter | Last recorded Agent executes | Current executes |
| --- | ---: | ---: |
| SQLite | 648 | 625 |
| PostgreSQL | 993 | 966 |
| SQL Server | 1,195 | 1,156 |
| MySQL | 1,645 | 1,598 |
| Oracle | 1,692 | 1,601 |

All five actions succeed with valid observers and no fixture activity inside
the measurement. Native previous values precede the preceding model-preparation
slice as well, so those deltas must not be attributed solely to this query
change. Counts include native transaction-control statements and exclude
driver-internal delegation; they are not transaction counts.

An initial single wider graph/metadata query reached 620 SQLite executes but
did not establish a latency gain. Its extra graph plumbing was removed. In eight
alternating unprofiled runs of baseline and final split plan, median action wall
times are 1.264797 and 1.265220 seconds; CPU medians are 0.867005 and 0.864554.
Baseline modules came from the captured pre-change files, checked against their
hashes. There is no demonstrated latency improvement.

The final split passes eight focused SQLite checks, the two new chunking and
invalidation contracts on each native engine, and four package-boundary checks.
The earlier wider plan also passed 30 Run-currentness checks. Review corrected
two test issues: PostgreSQL's payload counter included driver-internal calls;
the routing revocation test used a bare callback instead of the real native
measurement owner. The latter failed on the captured baseline too, and now
checks revocation through ModelMeasurementSession without weakening its no-effect
assertion. Both failures and the corrected runs are preserved. Ruff, scoped
diff checks and all seven affected directory structure checks pass.

Evidence: `/private/tmp/brane-complete-currentness-m2oo1mlf/`, including the scoped
before files, source manifests, `wide-query/`, `paired-timing.json`, final calls,
native results and failure diagnostics. Native measurements use the same product
source. All newly created native containers were removed; the pre-existing
PostgreSQL fixture remains. MCP, OAuth and configured Shell were not remeasured.
No exhaustive suite, qualification or timeout change occurred. Whole-command
mutation/phase ownership and repeated Python validation remain primary work.

## R&D checkpoint — terminal fact ownership and row materialization (2026-11-03)

The terminal trace changed the next target: authority/integrity inspections
accounted for 73 of its 113 SQLite executes; terminal persistence itself used
11. Enabling the existing fragment writer alone would miss most of that work.
The terminal authority owner now acquires parents and the private turn together
through the existing typed invocation-facts port, and passes those same rows
to the turn validator. Commit and independent post-commit readback each acquire
fresh facts. Parent equality, lineage, private ownership, attachments, current
composition/grants and native transaction custody remain checked. No permission,
schema, plugin contract or authority boundary changed.

Counting SQL alone initially concealed a regression. The composed acquisition
reduced the same Agent action from 625 to 591 executes, but paired terminal
authority timing rose from 43.1 to 49.0 ms. A focused profile located 8.77 ms
inside conversion of wide SQLite rows with `dict(row)`. The shared bounded row
reader now pairs cursor column names with sequence values directly; mapping
rows retain their mapping conversion. Duplicate column names fail closed.
Canonical payload validators, row limits and overflow evidence remain unchanged.
Three existing reader families use this helper: currentness graphs/parents,
turn graphs and fixed identity/authority facts. The complete production diff is
six existing files and net 33 lines; it adds no new alternate authority path.

Final fixture-excluded measurements:

| Scenario | Before | Current executes | Batches |
| --- | ---: | ---: | ---: |
| SQLite public one-Move Agent | 625 | 591 | 4 |
| PostgreSQL public one-Move Agent | 966 | 910 | 0 |
| SQLite typed OAuth refresh/document read | 112 | 112 | 2 |
| SQLite composed MCP invocation | 193 | 193 | 2 |

The PostgreSQL prior capture has exactly the same product hashes as this slice's
captured baseline. Its 908 nested driver-internal executes are excluded. OAuth
excludes 18 in-flight fixture executes and retains 42 product read executes.
MCP retains the real currentness owner, successful settlement, retired invocation
owner and five confirmed cleanup receipts. These are driver submissions, not
counts of independent transactions. The SQLite terminal subtree falls from
113 to 79 executes; its two lifecycle-currentness inspections fall from 44 to 10.

Eight separate, alternating, unprofiled processes ran the same SQLite Agent
action, with four baseline and four final samples. No other tests ran during
that timing sequence. Baseline wall samples are 1.209, 1.269, 1.275 and 1.252 s;
final samples are 1.119, 1.140, 1.126 and 1.130 s. Median action wall time is
**1.261 → 1.128 s (10.5% lower)**; median process CPU time is **0.852 → 0.768 s**.
Summed terminal authority medians are **42.8 → 39.0 ms**, and complete terminal
commit/readback medians are **73.4 → 69.4 ms**. These are local fixture samples,
not Shell latency, production percentiles or native-engine latency evidence.

Final-source verification passes 16 focused SQLite/unit tests, five additional
adversarial storage tests, three new terminal contracts on PostgreSQL, both
Agent measurements, OAuth and MCP, four package-boundary tests, Ruff and six
affected-directory structure checks. The contracts require one acquisition per
terminal inspection, fresh facts after commit, refusal of a foreign private
owner and withholding of a response when pre-commit facts replace readback.
Caught owned writes, savepoint rollback mutations and substituted guard revisions
still fail closed. Earlier test-selector mistakes and their corrected runs are
preserved rather than counted as successful checks.

The broader cancellation checks are not green: both candidate cases returned
`unavailable` during revocation; one of those failures also reproduced with the
captured pre-change product modules, while the other baseline case passed.
Their cause remains unresolved; this slice does not certify cancellation.
Oracle, MySQL, SQL Server and the configured Shell were not rerun here. No
exhaustive suite, release qualification, timeout tuning or new database fixture
was introduced; the existing PostgreSQL fixture remains available.

Evidence: `/private/tmp/brane-terminal-acquisition-a38ibi0h/`, including before
files, source manifests, `query-only/` with the slower first candidate,
`paired-timing.json`, final caller captures, native contracts, OAuth/MCP reports,
failure logs, `candidate.patch`, `commands.txt` and `review.json`. The final
action profile still has 3,598 canonical JSON encodings and substantial repeated
runtime-metadata copying. The operation boundaries, repeated validation, other
native checkpoints and full platform objective remain open.

## R&D checkpoint — request only consumed runtime metadata (2026-11-03)

The model/native currentness owner consumes a loaded publication's history,
cursor and plugin namespace, but was also materializing detached copies of its
complete source and activation declarations on every inspection. The private
borrow now explicitly distinguishes consumers that need those declarations.
The active model reader and existing native-reader candidate request coordinates
only. Existing source consumers retain detached declarations; fresh database facts, local runtime
generation, callback bracketing and namespace invalidation are unchanged.

The same fixture-excluded public one-Move SQLite Agent action passes at **591
executes and four batches**, unchanged. Its action profile has zero publication
source/activation materializations, versus eleven of each before this change.
The former 60,775 recursive metadata-copy calls are absent. Canonical encodings
remain at 3,598 and admission decodes at 116; this does not close either gap.

Eight alternating unprofiled subprocesses, four per version, used the same
fixture with captured-before modules verified against their hashes. Baseline
wall samples are 1.197, 1.148, 1.129 and 1.175 seconds; candidate samples are
1.186, 1.072, 1.105 and 1.101 seconds. Median wall time is **1.162 → 1.103 s
(5.1% lower)**, and CPU medians are **0.778 → 0.707 s**. Summed model-currentness
time has median **332.6 → 258.8 ms**. These are small local diagnostic samples,
not configured Shell latency or native-engine performance evidence.

Fourteen focused tests pass: seven initial publication/model checks, six
additional publication lifetime and invalidation checks, and one actual worker
Computer operation. They cover missing fresh facts, stale namespace evidence,
revocation between acquisitions, wrong thread/owner, replacement at confirmation
and scope exit, and detached metadata mutation. Ruff, scoped diff and directory
structure checks pass. No native container cycle was needed for this shared
metadata-only change; native databases, OAuth, MCP and the configured Shell were
not remeasured here. The previously recorded cancellation failures remain open.

The preserved caller trace attributes the eleven model-currentness observations
to preparation, request-measurement callbacks, Context begin/publication,
compactor entry/return, provider entry and native request release. Several are
real plugin/effect boundaries. Removing them indiscriminately would weaken
authority; repeated work within their acquisitions remains a primary target.

Evidence: `/private/tmp/brane-runtime-borrow-0jre2qgf/`, including before files,
source manifests, `paired-timing.json`, `action-final.prof`, the execute capture,
`model-observation-callers.json`, focused logs, scoped patch and review. No
exhaustive suite, qualification, timeout change or new dependency was introduced.
The full platform goal remains open.

## R&D correction — live cancellation consumes the lifecycle fact result (2026-11-03)

The outstanding cancellation failure exposed a missed caller in the preceding
terminal fact-sharing change. `SelectedFunctionToolCurrentness.lifecycle` now
returns `(status, turn facts)`. The terminal caller consumed that pair, but live
cancellation still compared the entire pair with a status enum. A valid
inspection consequently became unavailable. Live cancellation now consumes the
pair and passes its acquired private turn rows to the existing turn validator,
preserving cancellation state, revision, attachment, grant and runtime checks.
This corrects the shared application implementation, with no dialect branch,
new contract, permission change or additional product abstraction.

The second original failure had a separate fixture cause: the test omitted the
required storage-phase argument while checking disallowed phases and threads.
It now explicitly supplies no phase, so the intended absence-of-custody check
is exercised. Four other tests still referenced repositories/transactions on
the former storage facade. They now operate on the actual owned phase. The
rollback test had been passing after an earlier attribute error without
injecting its intended fault; it now asserts that the real delegation CAS ran
before failure and that a fresh cancellation succeeds after rollback. The
lost-acknowledgement case now loses the acknowledgement after the real writer
commits, and checks durable revocation, no signal and no retry.

Nine distinct SQLite cancellation cases pass across the focused runs, including
one-use signaling, exact acquired-turn reuse, invalid phase/thread refusal,
missing durable request, stale revision, real rollback, lost acknowledgement,
unknown provider outcome/quarantine, and pending-approval invalidation. The new
acquired-turn test fails with the captured pre-correction product module and
passes with the corrected consumer; source hashes confirm the baseline import.
The initial failures and false-positive rollback run are preserved and are not
treated as conformance evidence for their intended behavior.

PostgreSQL passes three focused contracts in 53.1 seconds with zero skips:
acquired-turn reuse, refusal of a foreign runtime participant in the live phase,
and reading grants through the cancellation owner's own session. The same
fixture-excluded public SQLite Agent measurement passes at **591 executes and
four batches**, unchanged. Ruff and both affected directory structure checks
pass; final review finds only the expected two-line product correction and the
focused test changes. All production source remains unchanged during these
measurements.

Evidence: `/private/tmp/brane-cancellation-facts-yi0vvyco/`, including the captured
before module, source manifests, baseline failure, focused/fault-injection logs,
PostgreSQL diagnostics, execute capture, scoped patch, commands and review.
The existing PostgreSQL fixture was reused; no new native containers were
created. Oracle/MySQL/SQL Server, OAuth/MCP and configured Shell were not rerun
for this correction. No timeout was raised. The two previously reported
cancellation failures are resolved; the broader operation-boundary, repeated
validation, native checkpoint and platform performance work remains open.

## R&D checkpoint — one owned Run initialization phase (2026-11-03)

Run initialization now supplies one explicit read phase to currentness capture,
admission requirements, initial model policy, private conversation lookup and
the installed skill catalog. The currentness and model constructors require
that phase; neither opens a hidden replacement. Skill resources consume the
captured catalog. The separate sequential coordinator supplies its catalog
explicitly and retains its existing acquisition behavior. This changes five
existing production files, with a net addition of 14 lines and no new production
module, cache, alternate implementation or dialect branch.

The prelaunch `run.setup` phase remains separate. Presenter callbacks and model
execution begin after initialization's native lease closes. Later policy,
revocation, grant, worker, lifecycle and result-release checks remain in place.
Review traced profile currentness through host-service, OAuth readiness and
remote-route inspection: these inspect authority without invoking the feature
provider. The phase remains the existing generic guarded read contract. No
permission, plugin contract or Accepted ADR changed.

Paired measurements use the same public Agent launch and one completed Move,
excluding fixtures and nested driver delegation. All five actions pass:

| Database | Before executes | Current executes | Batches, both versions |
| --- | ---: | ---: | ---: |
| SQLite | 591 | 560 | 4 |
| PostgreSQL | 910 | 856 | 0 |
| MySQL | 1,510 | 1,414 | 0 |
| SQL Server | 1,080 | 1,012 | 0 |
| Oracle | 1,525 | 1,430 | 0 |

These are Python driver submissions, including native transaction-control SQL,
not independent transaction counts. The SQLite initialization consumers above
fall from 72 to 41 executes; execution remains at 453. The baseline imports use
captured original product and fixture modules, checked against their hashes.
Production source is unchanged throughout the final measurements.

Eight alternating, unprofiled SQLite processes provide four samples per version.
Median action wall time is **1.123 → 1.082 seconds**, CPU **0.724 → 0.700 seconds**,
and the common initialization span **88.1 → 75.2 ms**. The span starts after
computer-proof construction and ends before host construction in both versions.
No other tests ran during timing. These small local samples show a modest gain;
they do not establish configured Shell latency or native-engine latency.

The same typed OAuth action passes at **112 executes and two batches**, including
42 read executes; 18 fixture executes are excluded. The composed model/MCP/model
workflow passes with **193 executes and two batches** in its MCP invocation,
production currentness, successful settlement, retired owner and five confirmed
cleanup receipts. Both totals are unchanged.

Fifteen distinct focused SQLite cases pass across overlapping runs, including
phase ownership/expiry, exact history, fresh revocation, custom writer checks,
captured skills, two real model Moves and cancellation's acquired-turn reuse.
The new initialization test also verifies that the phase is retired before the
presenter runs; it fails with the captured original implementation. Four package
boundary checks, scoped Ruff, whitespace and affected-directory structure checks
pass. Four broader cases remain failing: two initial-consent fixtures, a standalone
worker/model fixture and a selected-server fixture missing its configuration
storage method. All four reproduce with the captured original product and tests;
they are not counted as passing or treated as conformance evidence.

Earlier selector, baseline-import and test-expectation mistakes remain in the
diagnostic logs. An incidental indentation change in an unrelated artifact test
was restored byte-for-byte to its earlier capture; it is excluded from this patch.
All newly created native fixtures were removed; the existing PostgreSQL fixture
was preserved. No exhaustive suite, release qualification or product timeout
change occurred.

Evidence: `/private/tmp/brane-run-initialization-167_6vlo/`, including captured
before files, source manifests, paired timing, per-engine before/after captures,
OAuth/MCP reports, focused and baseline failure logs, scoped patch and review.
Repeated runtime validation, private implementation fingerprints, duplicated
storage paths, configured Shell latency/capacity and the full platform objective
remain open. This initialization change does not address the execution subtree.

## R&D checkpoint — callback staging consumes acknowledgements (2026-11-03)

The worker host reread the completed Move history after every semantic callback,
then reread it again inside the delivery window. The model, tool journal and
native-role owners already retain their acknowledged records. Internal staging
now composes those records without a database acquisition. The original delivery
window still checks fresh authority and compares the complete durable prefix
before materializing and sending the frame. Terminal and worker-loss readback
remain independent. The shared record composition is also used by terminal
readback; it adds no cache, alternate path, database-specific branch or kernel
contract. Two existing production files change, with a net addition of 20 lines.

This also prevents a later database read from adopting a completed Move whose
acknowledgement record is missing. A real-worker regression injects that loss
after settlement: the current host withholds the frame and preserves uncertainty.
The captured original host attempted frame materialization in that case. The
no-staging-readback regression also fails against the captured original code;
both pass with the change. Revocation after staging still withholds disclosure
without erasing the completed Move. Unified-result staging only retains private
in-memory custody; it performs no provider invocation or database write.

Same fixture-excluded public Agent action, one completed Move:

| Database | Before executes | Current executes | Batches, both versions |
| --- | ---: | ---: | ---: |
| SQLite | 560 | 548 | 4 |
| PostgreSQL | 856 | 830 | 0 |
| MySQL | 1,414 | 1,374 | 0 |
| SQL Server | 1,012 | 988 | 0 |
| Oracle | 1,430 | 1,394 | 0 |

All five measured actions pass. These are Python driver submissions, including
transaction controls, not independent transactions. Baseline product hashes
match the preceding checkpoint; all 3,688 product Python files remain unchanged
during the current captures. The broader capture was corrected to include five
files already present in that complete product manifest, whose unchanged hashes
were independently checked.

Four alternating unprofiled samples per version give median SQLite action wall
time **1.016 → 1.010 seconds**, CPU **0.638 → 0.631 seconds**. This is effectively
flat, not a demonstrated material latency improvement. The initial action-only
profile identifies larger remaining work: eleven model-currentness observations,
22 acquisitions, 64 complete Profile metadata comparisons and 3,701 canonical
encodings. This staging change does not resolve those costs.

The composed model/MCP/model workflow passes; its measured MCP invocation remains
**193 executes and two batches**, with successful settlement, retired owner and
five confirmed cleanup receipts. Typed OAuth refresh/document read remains
**112 executes and two batches**, including 42 read executes, excluding 18 fixture
executes. Neither total is a latency claim.

Seven distinct focused SQLite cases pass, covering staging, lost acknowledgement,
revocation, skill reads/uncertain writes and a real image-to-model workflow.
Four package-boundary tests, scoped Ruff, whitespace and both affected-directory
structure checks pass. Computer-to-model and Memory workflows fail on both the
captured original and current implementations; their causes remain unresolved.
An attempted older host-fixture group failed before the changed behavior because
it still supplies the former storage facade. Its incidental migration attempt was
removed; the new regressions use the working public launch fixture. These failures
are preserved, not counted as passing or hidden by weaker assertions.

Evidence: `/private/tmp/brane-shared-currentness-d98o3l4b/`, including the initial
action profile, before files, regression failures, paired timing, per-engine
captures, OAuth/MCP reports, mixed-role baseline comparisons, scoped patch and
review. The native checkpoint ran serially in about three minutes; all newly
created fixtures were removed and the pre-existing PostgreSQL fixture remains.
No timeout tuning, exhaustive suite or release qualification ran. The broader
execution ownership, repeated validation, private fingerprints, configured Shell
measurement and platform completion remain open.

## R&D checkpoint — shared callback phases and paired Memory authority (2026-11-03)

The failed mixed-role workflows from the preceding checkpoint exposed two
different problems. The shared callback revision contract used `phase` on the
Function Tool Run and `storage_phase` on the sequential Run. Memory also called
that contract without opening its required read phase. The shared signature now
uses `storage_phase`, and Memory owns a named delegation read phase that closes
before provider invocation. Computer and Memory test workers separately omitted
the conversation-history handle required by their model context. Their fixtures
now use the existing context preparation and forward that handle; product context
validation was not weakened. Both mixed workflows complete on SQLite.

The completed Memory workflow then exposed repeated grant acquisition. The
authority reader now uses the existing complete grant-set port and the history
already observed by its admitted phase. Recall and Observe acquire their union
once for each pair inspection, then evaluate each lane's exact scopes and grant
status separately. Canonical grant evidence, missing/revoked grant handling,
capsule identity, runtime refresh and post-callback checks remain. No permission
decision is retained. The authority-session protocol names the set-reader
capability already implemented by all five adapters. There is no new production
module, cache, database branch or timeout change. Nine production files change,
with 72 added and 59 removed lines.

The new comparison measures the completed Memory → model → Observe conversation
inside `execute_function_tool_cli_turn`, after custody preparation. Fixture work,
that preparation and readback assertions are excluded. This is a larger workflow
than the one-Move Agent scenario and is not a Shell/request latency measurement.
Both versions include the callback-phase and worker-fixture repairs above;
the baseline imports the captured original three authority modules, with hashes
verified. Only the grant acquisition changes differ in this comparison.

| Database | Before executes | Current executes | Batches, both versions |
| --- | ---: | ---: | ---: |
| SQLite | 2,556 | 2,322 | 22 |
| PostgreSQL | 3,956 | 3,540 | 0 |
| MySQL | 7,283 | 6,685 | 0 |
| SQL Server | 5,307 | 4,917 | 0 |
| Oracle | Not completed | Not completed | Not established |

Each native total includes **44 unchanged local SQLite coordination executes**
from the existing plugin active-generation file fence. They are not canonical
Core data falling back to SQLite. Selected-store executes alone are
3,912 → 3,496 for PostgreSQL, 7,239 → 6,641 for MySQL and 5,263 → 4,873 for SQL
Server. The measurements count Python driver submissions, including transaction
control, rather than independent transactions. No SQL parameters or private
content were captured.

Four alternating unprofiled SQLite samples per version give median action wall
time **2.382 → 2.387 seconds**, CPU **1.971 → 1.982 seconds**. This is effectively
flat: the grant reduction demonstrates no material latency improvement. The new
action-only profile still has **541 mounted-runtime currentness checks**, **122
lane-runtime validations**, **131 embedding-route validations** and **6,121
canonical JSON encodings**. Pair inspection occurs 26 times. These are nested,
overlapping costs, not additive timing categories. Grant batching leaves the
larger ownership/reconstruction problem intact.

The existing one-Move Agent action passes on all five engines with unchanged
counts: SQLite 548 executes/four batches, PostgreSQL 830, MySQL 1,374, SQL Server
988 and Oracle 1,394. Oracle's combined command expired after that successful
action and before the new Memory comparison completed. Its diagnostics were
preserved; its own container and seed were removed. No timeout was raised and
no Oracle Memory success or comparative count is claimed. The other newly
created native fixtures were removed; the pre-existing PostgreSQL fixture remains.

The PostgreSQL Memory fixture initially omitted the reusable selected connection
owner used by public Agent launch. Its unpooled results are preserved separately
and excluded from the table; fixture alignment is not a product optimization.
An initial added MySQL fixture invoked the worker setup twice and replaced the
Memory worker with the base worker, failing the context-history requirement.
That fixture defect was corrected; its failed partial measurements are also
preserved and excluded. Successful native rows use the same corrected fixture
for baseline and candidate.

The composed model/MCP/model test passes, with **193 measured executes/two
batches**, successful settlement, retired owner and five cleanup receipts.
Typed OAuth refresh/document read passes with **112 executes/two batches**,
including 42 read executes and excluding 18 fixture executes. Source manifests
verify the measured product files remained unchanged throughout these captures.

Focused checks pass for callback-phase ownership, closure before the provider,
writer denial, mixed-role completion, grant-set acquisition, paired acquisition,
revocation, canonical grant evidence and package boundaries. The paired-acquisition
regression fails against the captured original authority code, which reads twice.
Twelve older authority-check tests still produce thirteen setup/cleanup errors
because their fixture cannot find its activated provider; the same failures were
reproduced with the original production imports. They are unresolved, not passes.
SQLite resource warnings in other fixtures also remain unresolved. Scoped Ruff,
whitespace review and the twelve affected source/test directory checks pass.

The next structural target is shared runtime evidence for a whole immediate
validation phase, including the Memory and embedding participants that currently
reconstruct the same metadata. Existing ADR-175 permits pure validators to share
fresh typed facts after native cleanup; real callbacks, reentry and effects still
require their own freshness boundaries. Development should use the SQLite action
and unprofiled latency first, followed by one coherent native checkpoint. A falling
SQL count alone is not a latency result. Private-field fingerprints, duplicate
storage paths, configured Shell measurement and the 64-entry retention capacity
remain open; no platform completion or release qualification is claimed.

Evidence: `/private/tmp/brane-mixed-role-ownership-g35udw9e/`, including captured
originals, source manifests, driver counts, excluded/failed experiments, paired
timings, the action profile, focused regression logs, OAuth/MCP reports, scoped
patch and review. The measurement entry points are `measure.py`,
`measure_memory.py counts`, `measure_memory.py time-N [--baseline]`, the existing
`tests.integration.extensions.authorization.costs.scenario` module and the copied
`mcp/run.py` harness. Native wrappers supply only their disposable fixture settings.


## 2026-11-03 — One runtime observation per immediate validation phase

R&D work now shares one fresh runtime observation across Memory lane and
embedding validators within the same callback-free phase. The selected adapter
reads from the oldest participant cursor and closes native custody before the
validators consume the result. Participants must belong to the same publication
generation. Relevant lifecycle changes, uncertain evidence, foreign ownership,
thread escape and reuse after closure reject the phase. All participants pass
validation before their cursors advance. Real provider calls occur after closure;
existing effect, route and permission checks remain. This applies ADR-175's
existing immediate pure-fact composition rule without changing a kernel port,
plugin contract, durable schema or database adapter.

Embedding declarations also reuse their initially validated package and digest
results. A typed immutable witness compares source and retained result graphs,
including mutable backing arrays and exact container types. This removes schema
reconstruction and hashing from warm declaration validation. Missing or changed
prepared definitions reject admission; published routes cannot silently downgrade
to cold reconstruction. Initial validation, unpublished artifact verification and
live provider, resolver, binding and grant checks remain. Kernel-wide canonical
JSON validation has not been removed.

The same completed Memory → model → Observe action is measured inside
`execute_function_tool_cli_turn`, after custody preparation. Fixtures, preparation
and verification reads are excluded. It is larger than the one-Move Agent action
and is not a Shell request or page-refresh measurement.

| Database | Before executes | Current executes | Batches |
| --- | ---: | ---: | ---: |
| SQLite | 2,322 | 2,017 | 22, unchanged |
| PostgreSQL | 3,540 | 3,235 | 0 |
| MySQL | 6,685 | 5,465 | 0 |
| SQL Server | 4,917 | 4,002 | 0 |
| Oracle | Not established | Not completed | Not established |

Native totals include 44 unchanged local SQLite coordination executes from the
existing plugin active-generation file fence; they are not selected Core data
falling back to SQLite. PostgreSQL selected-store calls are 3,496 → 3,191; MySQL
6,641 → 5,421; SQL Server 4,873 → 3,958. These count Python driver submissions,
including native transaction control, rather than independent transactions.
The Oracle-only attempt reached its existing 175-second test alarm without a
completed measurement. No Oracle Memory count or improvement is claimed; its
owned container and seed were removed. Native verification remains open.

Four alternating unprofiled SQLite samples per version give median action wall
time **2.379 → 1.992 seconds**, about **16% lower**, and CPU **1.969 → 1.580
seconds**, about **20% lower**. Counts and profiling ran separately from these
timings. The previous checkpoint's source matches this captured baseline. Its
541 mounted-runtime currentness acquisitions become 114; embedding package
integrity reconstructions fall from 134 to 3; canonical JSON encodings fall from
6,121 to 5,204. These counts identify individual profiled functions; their
cumulative timings overlap and must not be added. The new profile still contains
25 Memory pair-currentness inspections and 532 current-admission decodes.

The existing SQLite one-Move Agent action remains 548 executes/four batches.
Typed OAuth refresh/document read passes with 112 executes/two batches, including
42 read executes and excluding 18 fixture executes. The composed model/MCP/model
workflow passes with 193 measured executes/two batches, successful settlement,
retired owner and five cleanup receipts. Those smaller scenarios are unchanged.

Focused workflow and authority checks pass: the 19-case run covers real Memory
execution, provider-call observation lifetime, revocation and paired currentness.
New phase checks cover shared acquisition, differing cursors, unrelated changes,
change-back, malformed evidence, generation identity and thread/lifetime misuse.
Warm embedding checks prove no package rebuild or manifest digest recomputation,
while nested metadata, exact-type, provider and resolver mutation still reject.
Eleven older fixture tests remain failing and reproduce with captured original
production and affected test modules: ten access the removed reader `_connection`
attribute; one omits `corpus_binding`. SQLite ResourceWarnings also remain. These
are unresolved failures, not passes. Scoped Ruff and seven affected directory
structure checks pass; measured production source hashes remain unchanged.

The first PostgreSQL wrapper omitted its fixture port and stopped before action.
The first SQL Server baseline failed during plugin fixture staging on the host
bind mount. Its replacement puts temporary plugin homes on the client's native
filesystem, retaining every artifact integrity check; both versions then pass.
These failed attempts are preserved separately and excluded from results.
No timeout was increased. Owned native fixtures were removed; the pre-existing
PostgreSQL fixture was preserved.

This is a useful latency improvement, not platform completion. The six production
files add 249 lines and remove 107: complexity reduction remains unfinished.
Private-field fingerprints, parallel storage paths and repeated pair/admission
validation still need operation-level ownership work. The 64-entry retention cap
has not been sized against a configured Shell working set. Shell cold/warm
request latency, cache eviction behavior and full phase budgets remain open.
Further progress should be judged by necessary semantic boundaries, eliminated
reconstruction, simpler ownership and measured latency, not getter-by-getter
reductions. Native checks belong at coherent checkpoints after the SQLite loop.

Evidence: `/private/tmp/brane-runtime-phase-s3ljp6or/`, including captured originals,
source manifests, paired timings, separate profiles, driver-call reports, failed
experiments, focused regression logs, scoped patch and `final-review.md`. The
entry points are `measure_memory.py counts [--baseline]`,
`measure_memory.py time-N [--baseline]`, `measure_memory.py profile`, `measure.py`,
the existing OAuth scenario module and copied `mcp/run.py`. Native wrappers run
the same Memory measurement with disposable fixture settings. This is focused
R&D conformance evidence, not production or release qualification.
