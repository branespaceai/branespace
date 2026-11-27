# Persistence and request amplification audit

Updated: 2026-10-30. Mode: R&D. Status: bounded current-state reads implemented;
the complete native read budget and broader corrections remain open.
This is not release qualification. This document is non-authoritative;
Accepted ADRs remain the architecture authority.

**Measurement terminology:** the SQLite figures (including the earlier 778)
count executed SQL statements classified as `SELECT` or `WITH` by the database
trace. A routine returning a value already held in application memory contributes
zero to this counter. A SQL query against a stored materialized projection still
counts, even if the database serves every page from its own buffer cache. A query
returning many rows or containing multiple joins/SELECT branches counts once.
`BEGIN`, `COMMIT`, writes and connection openings are separate counters. This is
not a count of transactions, physical page reads or network round trips; SQLite
has no network transport. Native adapter reports separately identify driver
commands, observation RPCs and physical round trips where actually measured.
Driver command counts must not be relabeled as physical round trips.

**Current shared connection ownership (checkpoint 59, R&D):** composition now
passes the resolver's selected storage owner to the maintenance planner, worker,
authorization planner and Job coordinator. The shared owner is accepted only
when its home, provider object and pinned history match independently supplied
admission. Missing/substituted pins are refused. Each observation still owns a
fresh transaction; only idle connections are reused within the existing attempt
scope. Nested attempts, overlapping reads and foreign threads retain isolation;
failed reads and uncertain commits discard their connection before reuse.

The full SQLite workflow still executes **606 SQL read statements**, **133
BEGINs** and **20 commits**, while opened connections decrease **76 → 58**.
This is connection reuse, not a SQLite query reduction. The comparable SQL Server
workflow decreases **1,785 → 1,749 SQL read statements**, **2,662 → 2,608 driver
execute calls**, and **76 → 58 connections**, all closed. Three executemany calls
and 20 commits remain unchanged. Its 28.9073 instrumented stage seconds are not a
production latency estimate. The removed 36 SQL Server reads were connection
admission, two per eliminated connection; the remaining repeated reads are open
work and neither count meets the overall target.

Connection-open attribution reproduces the same 606 SQL statements and 58 opens:
**16 primary readers, 14 primary writers and 28 confirmation-reader connections**.
These are opens across the six-stage workflow, not 58 simultaneously open handles.
The phase factory creates a primary connection and each deferred owner lazily
creates its own independent confirmation reader. Confirmation readers reuse their
handle while their owner lives, but helpers own short, separate lifetimes. Sharing
the provider/factory object therefore does not share its opened connections.
Fresh transaction/snapshot ownership was coupled to connection construction; the
freshness requirement itself does not require a newly opened connection. Reuse
remains incomplete across helpers and attempts. Evidence:
`/private/tmp/brane-operation-inputs-full-indexing-connection_origins.json`, from
`.venv/bin/python -B /private/tmp/brane-connection-origin-meter.py /Users/ivansivak/dev/projects/branespace connection_origins indexing`.
The added instrumentation records code stacks only, never SQL text or parameters.

Evidence and focused verification:

- SQLite full-workflow trace:
  `/private/tmp/brane-operation-inputs-full-indexing-shared_projection_owner.json`,
  from `.venv/bin/python -B /private/tmp/brane-operation-inputs-full-meter.py /Users/ivansivak/dev/projects/branespace shared_projection_owner indexing`.
- `BRANESPACE_RELEVANCE_PLUGIN_ROOT=/private/tmp/brane-planner-inputs-plugins .venv/bin/python -B -m unittest tests.integration.relevance.runtime.test_selected_planner.SQLiteSelectedPlannerTests tests.integration.relevance.runtime.test_selected_worker.SQLiteSelectedWorkerTests`
  ran 68 tests: 67 passed and one had an obsolete failure-presentation expectation.
  With a shared owner, substituting its history now rejects the whole authorization
  inventory with 503 before individual routes are projected; it still never calls
  a model. The corrected `test_planner_owner_cannot_adopt_different_history` passes
  separately. Logs: `/private/tmp/brane-shared-projection-owner-sqlite.log` and
  `/private/tmp/brane-shared-projection-owner-history-fixed.log`.
- All 23 `SQLiteSelectedProjectionTests` pass, including missing/substituted
  admission, fresh observations after a shared writer, nested/thread isolation,
  stale copied contexts, failed reads and unknown commits. The initial combined
  25-case run in `/private/tmp/brane-shared-projection-owner-guards.log` also
  exposed a counter expecting only six projection writes. The shared observer now
  sees five existing Job writes too; the corrected 11-phase check passes in the
  subsequent worker run. No writes were added to the workflow.
- Five focused cases pass without skips on PostgreSQL (15.152 s), Oracle
  (62.288 s) and MySQL (47.436 s): production connection reuse with distinct
  observations, missing/substituted admission, fresh reads after shared writes,
  nested/thread isolation, and uncertain-commit discard. Exact test names and
  results are in `/private/tmp/brane-shared-projection-owner-{postgresql,oracle,mysql}.log`;
  commands use the existing `brane-binding-inputs-<engine>-launch.py` runners
  with their `planner.` and `projection.` case names. All disposable containers
  were removed; no MySQL OOM occurred.
- SQL Server's full `test_coordination_writes_own_inputs_without_a_legacy_session`
  passes in `/private/tmp/brane-sqlserver-windows-9rxiz58h/`, launched with
  `.venv/bin/python -B /private/tmp/brane-sqlserver-one-case.py test_coordination_writes_own_inputs_without_a_legacy_session`.
  The database `brane_t_380b910f03b7` and both fixture logins were removed.
  The native captures verified 6,886 source and 36 fixture-plugin files from
  `/private/tmp/brane-signin-inputs-source-k_eeewh5`; the final history-test
  expectation was corrected locally afterward, without production-code changes.
- Ruff, affected-file `git diff --check` and
  `.venv/bin/python -B -m tools.repository.architecture_guard --check` pass
  (7,422 source files, 1,344 Git-owned directories, 518 advisory warnings).
  No structural exception, release artifacts or dependent pins were introduced.

The complete read reduction, native transaction-check consolidation and wider
system audit remain unfinished. These results are focused R&D evidence only.

**Previous shared stage preparation (checkpoint 58, R&D):** warm indexing
stages now read source/route facts, retained model inputs, exact grants and source
cardinality in one coherent observation. The resolver may consume an explicitly
supplied observation only for already prepared inputs; cold metadata and provider
callbacks remain outside the transaction. If source growth changes the ranking
request, the existing observation supplies its fresh count, then the planner runs
after successful release rather than repeating the host reads. Missing or
incompatible prepared inputs retain ordinary preparation. Changed maintenance
scope is rejected before source counting or requesting replacement authority.

The complete SQLite workflow moves **634 → 606 SQL read statements** and
**149 → 133 BEGINs**, with 20 commits and 76 opened connections unchanged. The
28 removed statements are 16 admission reads, eight identity reads and four
activation reads. This is the same six-stage workflow, one synthetic embedding,
durable promotion and final idle observation. Evidence:
`/private/tmp/brane-operation-inputs-full-indexing-stage_preparation_final.json`;
command: `.venv/bin/python -B /private/tmp/brane-operation-inputs-full-meter.py /Users/ivansivak/dev/projects/branespace stage_preparation_final indexing`.

SQL Server's same full workflow moves **1,909 → 1,785 SQL read statements** and
**2,890 → 2,662 driver execute calls**, with three executemany calls, 20 commits
and 76 connections (all closed). Its measured stages take 31.944 instrumented
seconds, not a production latency estimate. Evidence:
`/private/tmp/brane-stage-preparation-sqlserver-meter.log` and
`/private/tmp/brane-sqlserver-windows-knt_t473/`. The disposable database
`brane_t_56a9ff3aaf46` and both test logins were removed. The separate SQL Server
source-growth case, `planner.test_stage_preparation_recounts_growth_without_reopening_its_read`,
also passes: `/private/tmp/brane-stage-preparation-sqlserver-growth.log` and
`/private/tmp/brane-sqlserver-windows-hy_c1qp4/`. Its fixture database
`brane_t_ba0b158c2a8c` and both logins were removed. No disposable local containers
or VM fixture cleanup remain pending.

All **67 SQLite planner/worker tests pass** in
`/private/tmp/brane-stage-preparation-sqlite.log`, using the two
`SQLiteSelectedPlannerTests` and `SQLiteSelectedWorkerTests` classes with
`BRANESPACE_RELEVANCE_PLUGIN_ROOT=/private/tmp/brane-planner-inputs-plugins`.
Six new shared cases pass on PostgreSQL, Oracle and MySQL: warm one-observation
preparation, recounting source growth without rereading, revocation before count,
cold callbacks outside snapshots, settings invalidation, and substituted-scope
refusal. Native logs are `/private/tmp/brane-stage-preparation-{postgresql,oracle,mysql}.log`.
They contain the exact test names; the corresponding
`brane-binding-inputs-<engine>-launch.py` runners use their `planner.`-prefixed
names. The initial same-value-settings test incorrectly expected a new permission
scope; it was corrected to verify input invalidation without inventing a consent
change. Its failure remains in `/private/tmp/brane-stage-preparation-guards.log`.
The substituted-scope case separately verifies early refusal.

The tested source capture is `/private/tmp/brane-signin-inputs-source-kgkk6sno`
(6,886 verified source files and 36 plugin-fixture files). Ruff, affected diff
whitespace checks and the architecture guard pass (7,422 source files,
1,344 Git-owned directories, 518 advisory warnings). Changed source files remain
within the 1,000-line limit; no structural exception or release qualification was
introduced. The broader reduction and system audit remain unfinished.

Remaining SQLite read leaders are admission (135), identity (84), grants (72),
coordination records (58) and Jobs (34). SQL Server's largest native sites are
`_native_read_state` (296), `in_transaction` (186), connection admission (152),
`_native_step` (152) and `require_active` (147). The next native-owner review has
identified consecutive idle checks in `observed_read_snapshot`/`read_snapshot`,
and a final read-witness check repeated after the observation owner has already
validated that same snapshot at release. These are investigation targets, not
accepted removals; native replacement, rollback, privilege and mutation rejection
must continue to hold. The 76 connections also show that transport reuse remains
incomplete independently of statement reduction.

**Previous indexing read-release correction (checkpoint 57, R&D):** one
canonical maintenance grant observation now survives exactly to its read's
independently confirmed release. The adapter already reads the canonical event
head at acquisition and after snapshot cleanup. When the complete observations
match, a second transaction to read that same grant adds no new information.
If the head advanced, the ordinary fresh grant check still runs. No grant is
cached across stages or supplied as later effect authority. This uses ADR-175's
existing coherent snapshots, atomic projections/events and committed-prefix
semantics; effect admission and ADR-161's revocation boundaries are unchanged.

The complete SQLite workflow moves **686 → 634 SQL read statements** and
**175 → 149 BEGINs**, retaining 20 commits and 76 opened connections. The removed
52 statements are exactly 26 admission reads, 13 personal-identity reads and
13 grant reads. All six stages succeed with one synthetic embedding, durable
promotion and a final idle result. The full trace is
`/private/tmp/brane-operation-inputs-full-indexing-read_completion.json`;
the command was `.venv/bin/python -B /private/tmp/brane-operation-inputs-full-meter.py /Users/ivansivak/dev/projects/branespace read_completion indexing`.

The same full SQL Server workflow moves **2,117 → 1,909 SQL read statements**
and **3,267 → 2,890 driver execute calls**, retaining three executemany calls,
20 commits and 76 connections, all closed. The six measured stages take 33.927
instrumented seconds; this remains a single synthetic R&D trace, not a production
latency estimate. Evidence: `/private/tmp/brane-read-completion-sqlserver-meter.log`
and `/private/tmp/brane-sqlserver-windows-fevx4b9c/`. Its disposable database
`brane_t_05082bdb2729` and both fixture logins were removed.

The completion is unavailable while the read is open or if confirmation/native
cleanup fails. Application-owner cleanup must also finish before the result can
be used. The canonical grant observation is bound to that exact storage session
and consumed once. Generic/custom authorization callbacks and observations from
another read retain their normal release callback. Adversarial cases cover a
grant revoked after counting, runtime shutdown, foreign/stale read observations,
failed owner cleanup and repeated consumption. Both the ordinary planner and
worker currentness path preserve concurrent-revocation refusal.

Focused verification:

- `BRANESPACE_RELEVANCE_PLUGIN_ROOT=/private/tmp/brane-planner-inputs-plugins .venv/bin/python -B -m unittest tests.integration.relevance.runtime.test_selected_planner.SQLiteSelectedPlannerTests tests.integration.relevance.runtime.test_selected_worker.SQLiteSelectedWorkerTests`
  exercised 61 cases. Sixty passed; the sole failure expected the deliberately
  removed second transaction. Its count assertion was updated to one coherent
  observation with independent confirmation. The corrected case and adjacent
  worker revocation case both pass in `/private/tmp/brane-read-completion-worker.log`.
  The initial full run is `/private/tmp/brane-read-completion-sqlite.log`.
- The 15 `SQLiteSelectedSettingsHistoryTests` cases pass, including the older
  storage-owner interface without optional completion evidence:
  `/private/tmp/brane-read-completion-storage-fallback.log`.
- PostgreSQL and Oracle each pass five planner cases and two worker cases;
  MySQL passes all seven together. Logs are
  `/private/tmp/brane-read-completion-{postgresql,oracle,mysql}.log` and
  `/private/tmp/brane-read-completion-{postgresql,oracle}-worker.log`.
  Each launcher uses `planner.test_canonical_authorization_uses_successful_read_release_once`,
  `planner.test_custom_authorizer_and_foreign_read_keep_release_callback`,
  `planner.test_failed_read_cleanup_withholds_authorization_completion`,
  `planner.test_completion_withholds_ranking_when_grant_changes_after_source_count`,
  `planner.test_retained_ranking_cannot_return_after_runtime_stop`,
  `test_worker_currentness_owns_one_shared_observation_and_release_check`, and
  `test_shared_currentness_withholds_result_if_counting_is_overtaken_by_revocation`.
- SQL Server's complete workflow passes using
  `.venv/bin/python -B /private/tmp/brane-sqlserver-one-case.py test_coordination_writes_own_inputs_without_a_legacy_session`.
  The isolated `test_shared_currentness_withholds_result_if_counting_is_overtaken_by_revocation`
  case also passes: `/private/tmp/brane-read-completion-sqlserver-revocation.log`
  and `/private/tmp/brane-sqlserver-windows-mxnk_sib/`. Its fixture
  `brane_t_4c5c34c47cb7` and both logins were removed. No disposable local
  database containers remain, and no VM fixture cleanup is pending.

All production changes were tested from source capture
`/private/tmp/brane-signin-inputs-source-m70d2d7y`. The final capture
`/private/tmp/brane-signin-inputs-source-qauouu2t` differs only in the corrected
worker-count assertion (6,886 verified source files; 36 plugin-fixture files).
Ruff and affected diff whitespace checks pass. The architecture guard passes
with 7,422 source files and 518 warnings; the additional advisory warning is
`transactions/phase.py` at 808 lines, still below the enforced 1,000-line limit.
No structural exceptions, release artifacts or dependent pins were added.

The broad goal remains open. Remaining SQLite leaders are admission (151),
personal identity (92), grants (72), projection coordination (58) and Jobs (34).
The next candidate is repeated reconstruction at the beginning of each indexing
stage: source/route inputs, embedding selection and plan completion still open
separate observations despite the retained pure plan inputs. SQL Server also
retains native-owner read amplification; its largest sites include
`_native_read_state` (344), `in_transaction` (210), connection admission (152),
`_native_step` (152) and `require_active` (147). These are measured remaining
costs, not accepted budgets or a completion claim.

**Previous indexing input-ownership work (checkpoint 56, R&D):** the complete
SQLite workflow now executes **686 SQL read statements**, with **175 BEGINs,
20 commits and 76 opened connections**. The comparable checkpoint-55 trace was
800 / 221 / 20 / 100. This remains far above the requested reduction; it is not
an accepted indexing budget or a completion claim.

Here, a read means a traced SQL `SELECT` or `WITH` statement execution, not a
routine call, returned row, cache lookup, physical disk read, transaction or
network round trip. Querying a persisted materialized projection still counts;
returning an already loaded value without SQL does not. SQLite has no network
round trips. Native driver commands and observation RPCs are recorded separately.

The guarded embedding handoff first reduced 800 to 780 statements. Sharing
resolver-owned activation/settings inputs through canonical configuration
invalidations reduced that to 726 (728 with the configuration cache explicitly
emptied before reconciliation). Finally, one bounded set of pure model/target/
ranking inputs survives maintenance-stage boundaries. Each new stage checks the
exact request, runtime, current provider dependencies and grants before reuse;
source cardinality and native index capabilities remain fresh observations.
This reduces 726 to 686 and removes another 28 transactions and 16 connections.
No grant decision, source content or transaction is retained between stages.
Failed scopes do not publish, and a compare-and-set prevents an older overlapping
scope from replacing newer published inputs.

Adversarial testing reproduced a settings change during metadata resolution
which previously allowed the stale result into the stage cache. The correction
captures the canonical configuration frontier in the existing observation before
resolution, then checks relevant changes before retaining its output. The
failing regression and corrected run are preserved as
`/private/tmp/brane-stage-plan-inputs-race-before.log` and
`/private/tmp/brane-stage-plan-inputs-race-after.log` (the latter also records an
intermediate extra-snapshot regression, subsequently corrected by sharing the
existing observation). The final planner run passes all 32 cases in
`/private/tmp/brane-stage-plan-inputs-planner-final.log`; the preceding combined
planner/worker run passed 57 cases. The complete final trace is
`/private/tmp/brane-operation-inputs-full-indexing-stage_plan_final.json`: six
successful stages, one synthetic embedding, durable promotion, then idle.

The configuration/handoff subset passed seven native cases each on PostgreSQL,
Oracle and MySQL. The first SQL Server case passed; subsequent cases exposed a
disposable runner incorrectly sharing one database between fresh-store tests.
That failed run is retained in `/private/tmp/brane-owned-inputs-sqlserver.log`;
its database and two fixture logins were removed. The corrected runner provisions
one database per case. Its isolated embedding-handoff regression passed and
cleaned up `brane_t_086b6cfbc18f`. The subsequent stage-sharing subset passed
seven cases each on PostgreSQL and Oracle before the metadata-race guard.
The final guard passes its two focused cases on PostgreSQL and Oracle, the full
eight-case stage/guard/handoff subset on MySQL, and the isolated SQL Server race
case. The latter removed `brane_t_26c7523b7314` and its two logins. Final SQLite
checks pass 32 planner cases and 26 worker cases. These are focused R&D results,
not an exhaustive adapter or release qualification.

The full SQL Server workflow on the final captured source measures **2,117 SQL
read statements**, **3,267 driver execute calls**, three executemany calls,
20 commits and 76 connections (each closed), versus checkpoint 55's
2,555 / 3,979 / 3 / 20 / 100. Its six measured stages took 35.745 instrumented
seconds; this is a single synthetic workflow, not a production latency estimate.
The read total includes native owner checks, so it is not directly interchangeable
with SQLite's data-statement total. The result and complete counter output are in
`/private/tmp/brane-sqlserver-windows-hca5864b/` and
`/private/tmp/brane-stage-plan-final-sqlserver-meter.log`.
The fixture `brane_t_eed1b10bacd2` and both logins were removed after this run.
The final source capture is `/private/tmp/brane-signin-inputs-source-b_v3z5wu`
(6,886 hashed source files; the separate fixture plugin capture verifies 36).

Focused final commands and logs:

- `BRANESPACE_RELEVANCE_PLUGIN_ROOT=/private/tmp/brane-planner-inputs-plugins .venv/bin/python -B -m unittest tests.integration.relevance.runtime.test_selected_planner.SQLiteSelectedPlannerTests`
  — 32 passed; `/private/tmp/brane-stage-plan-inputs-planner-final.log`.
- `BRANESPACE_RELEVANCE_PLUGIN_ROOT=/private/tmp/brane-planner-inputs-plugins .venv/bin/python -B -m unittest tests.integration.relevance.runtime.test_selected_worker.SQLiteSelectedWorkerTests`
  — 26 passed; `/private/tmp/brane-stage-plan-final-worker.log`.
- `.venv/bin/python -B /private/tmp/brane-operation-inputs-full-meter.py /Users/ivansivak/dev/projects/branespace stage_plan_final indexing`
  — all six stages passed, 686 read statements.
- `.venv/bin/python -B /private/tmp/brane-binding-inputs-postgresql-launch.py planner.test_metadata_change_during_resolution_cannot_publish_stage_inputs planner.test_cold_preplan_metadata_runs_after_host_snapshot_closes`
  — two passed; `/private/tmp/brane-stage-plan-final-postgresql.log`.
- The same two case arguments with `brane-binding-inputs-oracle-launch.py`
  — two passed; `/private/tmp/brane-stage-plan-final-oracle.log`.
- `.venv/bin/python -B /private/tmp/brane-binding-inputs-mysql-launch.py planner.test_stages_share_pure_plan_but_read_current_source_and_grants planner.test_later_stage_recounts_changed_corpus_before_reusing_ranking planner.test_stage_inputs_replan_after_selected_settings_change planner.test_stage_inputs_observe_revoked_model_access planner.test_stage_inputs_do_not_survive_provider_disable_or_runtime_stop planner.test_failed_or_older_stage_cannot_replace_published_inputs planner.test_metadata_change_during_resolution_cannot_publish_stage_inputs test_model_dispatch_does_not_hold_a_core_writer`
  — eight passed; `/private/tmp/brane-stage-plan-final-mysql.log`.
- `.venv/bin/python -B /private/tmp/brane-sqlserver-one-case.py test_coordination_writes_own_inputs_without_a_legacy_session`
  — passed; full workflow measurement above.
- `.venv/bin/python -B /private/tmp/brane-sqlserver-one-case.py planner.test_metadata_change_during_resolution_cannot_publish_stage_inputs`
  — passed; `/private/tmp/brane-stage-plan-final-sqlserver-race.log`.

Ruff and the affected diff whitespace checks pass. The architecture guard passes
with 7,422 source files, 1,344 Git-owned directories and 517 existing warnings.
The added planner-input contract module brings its directory to exactly 15
entries; affected source files remain within the 1,000-line limit. No release
artifacts, compatibility pins, live Core home or real provider calls were changed.

The largest remaining SQLite sites are storage admission (177), personal identity
(105), scoped grants (85), projection coordination records (58) and Jobs (34).
These repeated owner observations remain the next structural correction. Source
count caching alone would leave the dominant cost intact. ADR-161's fresh
cardinality and effect-boundary authority requirements have not been relaxed.

**Measurement correction (checkpoint 44):** earlier SQLite indexing totals from
the phase-local probe omitted reads on retained connections. Replaying the
checkpoint-43 source with tracing installed before setup and a dynamic interval
counter gives **1,351**, rather than **1,015**, SELECT/WITH statements. The current
checkpoint-44 changes reduce that complete count to **1,207**. Native SQL Server
counting observes every instrumented execute and is unaffected by this probe
defect: its same workflow moves **5,460 → 4,888**. Earlier SQLite indexing entries
remain historical records, but their totals must not be used as complete workflow
counts or direct adapter comparisons. The separate 23-read OAuth refresh result
was rechecked with tracing installed before fixture setup and still holds for
three rotations. The checked-in refresh counter now also covers retained handles.

**Latest indexing batch (checkpoint 55):** native input acquisition lends
its already checked read or writer owner to pure getters, while retaining fresh
native confirmation before acquired facts can be released. The writer extension
reduces SQL Server **2,574 → 2,555** SELECT/WITH statements and **3,998 → 3,979**
driver execute calls; all 19 removed reads are repeated native ownership checks.
The preceding read-only correction removed 79. SQLite remains
at **800 reads and 221 transactions**. Both retain **20 commits** and **100 opened
connections**. The same observation, deferred-admission and complete indexing
contracts pass across all five databases. Repeated shared validation phases
and the remaining native checks still exceed the overall performance goal.

**Indexing direction correction after checkpoint 55:** the 800 reads belong to
one complete disposable workflow (reconcile, apply, finalize, reserve promotion,
promote, idle), with one synthetic embedding call. They are not 800 embedding or
ANN operations. That workflow opens **221 transactions, makes 20 commits and
opens 100 connections**. The largest measured read sites are admission (223),
identity (109), exact scoped permissions (85), projection records (58), settings
(36), Jobs (34) and activation (28). These are observations of the current
implementation, not justified minimums or accepted performance budgets.

Two small experiments are deliberately not adopted. Deferring an eager model
publication check gives **795 reads / 216 transactions / 101 connections**;
the four candidate files were restored to their exact pre-experiment contents,
preserving earlier changes. A temporary single-thread probe retaining only pure
planner metadata across the same workflow gives **756 reads / 193 transactions /
84 connections**, still with 20 commits and one synthetic embedding. It changes
no production source and has no concurrency, adversarial or native conformance
claim. Neither experiment corrects ownership of the repeated reads. Their
measurements are retained at
`/private/tmp/brane-operation-inputs-full-indexing-model_preflight.json` and
`/private/tmp/brane-operation-inputs-full-indexing-retained_plan_probe.json`.

The remaining correction must move to the workflow owner: acquire the bounded
current inputs once for a meaningful phase, supply those same inputs to its
validators, and close the phase at an actual provider, write or release boundary.
An internal helper call is not by itself a reason for a new storage admission or
permission query. The number of phases and commits must also be challenged;
the existing 221 transactions are not a design requirement. Fresh grants and
uncertain-effect handling remain required by ADR-161, but repeated reconstruction
is an implementation choice. This is the next implementation direction, not a
completed refactor or a new architecture decision. Indexing acceptance remains
open on every adapter; MySQL query-shape experiments remain closed.

**Embedding-input ownership candidate (work in progress):** one bound text
embedding invocation now retains its resolved definition and joins its parent,
exact child grant and publication checks in the parent's current observation.
The initial candidate measures 778 reads / 203 BEGINs / 20 commits / 92 opened
connections. An adversarial review identified configuration changes as another
invalidation dependency; its pre-callback frontier and change-back guard bring
the current candidate to **780 reads**, with the same transaction/commit and
connection counts. This is not the completed workflow ownership correction.
The exact earlier 778-read trace is reconciled across all six stages, all 40 SQL
readers and 548 stage/caller-chain groups in
`/private/tmp/branespace-indexing-778-read-map.md` and its `.csv` counterpart.
The raw trace is
`/private/tmp/brane-operation-inputs-full-indexing-embedding_owned_inputs.json`;
the guarded candidate is
`/private/tmp/brane-operation-inputs-full-indexing-embedding_owned_guarded.json`.
Fifty bound-embedding/SQLite-worker tests passed before the configuration guard;
the extended shared-input/revocation worker test and twelve route-currentness
tests pass with it. Native-adapter checks and the final full focused rerun for
this candidate remain pending. No release or completion claim follows.

Current MySQL resource note: the 2 GiB and 4 GiB limits mentioned below are
explicit Docker limits on disposable R&D fixtures, not Branespace requirements
or recommended production sizing. The latest 4 GiB native metadata run passes
without an OOM kill. Its effective settings are `innodb_dedicated_server=OFF`,
`innodb_buffer_pool_size=134217728` (128 MiB), `temptable_max_ram=1073741824`
(a 1 GiB ceiling, not proof of allocation), and `table_open_cache=4000`.
Historical 2 GiB OOMs and timeouts remain recorded with their exact workloads;
they do not establish a memory leak, production sizing defect, or the cause of
MySQL's internal allocation. Database caching can legitimately use substantial
RAM. These focused checks continue at the bounded 4 GiB allowance.

## Conclusion

The original OAuth refresh baseline performed 7,999 SELECTs inside one synchronous
Core call. No browser, browser polling, model call, or second refresh caller was
needed to reproduce it. This exposed a composition and persistence design defect:
repeated guards reconstruct the same durable evidence, often through nested
history loops and new storage sessions.

The initial Web Shell audit also found duplicate OAuth reads and polling by
inactive conversation workspaces. Those two corrections are implemented:
OAuth reads share matching in-flight requests, inactive/hidden queues pause,
and empty active queues poll less frequently. The current source and 73 focused
interaction tests reconfirm this at checkpoint 53. Broader request ownership,
MCP inventory batching and live multi-view load remain to be checked. Shell
request frequency did not explain the 7,999 reads inside one refresh.

The same persistence pattern affects indexing, conversation operations, routing
profiles, notifications, and idle queues. Oracle makes round-trip costs more
visible, but the defect is not confined to Oracle. Replacing repeated queries
with bounded set-based reads is a necessary part of the correction.

**Acceptance target: at most 39 SQL read statements for the measured refresh,
at least a 99.5% reduction from the published 7,999 baseline. The SQLite
application path meets that count. PostgreSQL meets the application-call threshold
with ordered server-side admission; its retained internal lock operations are
reported separately. Native end-to-end acceptance remains open.**
Returned rows, history growth, transactions, and latency must also be bounded;
queries hidden inside procedures still count toward the database work.

The original measured refresh uses a public OAuth client with simulated transport
and credential vault. Confidential clients now have a separate measured workflow:
their secret-reference lookup uses fresh current inputs without a read-only writer
transaction. SQLite uses 25 reads instead of 28 and five commits instead of six.
PostgreSQL uses 40 application read calls for this path, so its public-client
38-call result must not be generalized to every supported client configuration.

## Current projection and phase checkpoint

The full disposable SQLite application refresh now executes **23 read-only WITH
statements, zero additional SELECTs, 5 commits and 26 PRAGMAs**. Three successive
rotations have identical counts. The checked-in whole-workflow regression enforces
the 23-read ceiling and constant counts across rotations. It uses the actual
coordinator, journal and database with simulated network and credential storage.

Measurement correction: the simulated network's dispatch assertion explicitly
audits complete sign-in history. That test-only work is now reported separately:
17, 24 and 31 SELECTs over the three rotations. The assertion still executes;
the production transport does not perform it. The original immutable baseline
and prior measurements are unchanged. The 99.71% comparison is relative to the
published baseline, whose fixture audit was not separately attributed; it is
not a native round-trip or latency claim. Instrumented SQLite durations include
profiling and query-template analysis and are not production benchmarks.

Implemented across all five adapters:

- Normalized current ceremony/operation projections with exact canonical
  witnesses, atomic incremental writes, explicit audit/rebuild and no ordinary
  read-triggered repair. Current operations no longer include all prior refreshes.
- Current activation, source/connection/registration/selection inputs, grant and
  recipient evidence. Current resource custody uses per-resource state and
  per-binding held counts with an independently checked canonical frontier;
  unknown effects and recipient reflection retain their original custody rules.
- An explicit phase owner acquires storage admission and current dependencies
  together. Existing validators consume those facts without nested getters.
  Each writer independently confirms committed dependencies before commit.
  Closed readonly checks acquire a fresh coherent snapshot at each effect
  boundary. Neither a transaction nor a reusable permission result spans vault
  or network work. Exact mounted-generation and runtime-event fences remain active.
- Native write-return facilities avoid write-then-read helpers where supported.
  MySQL retains server-generated metadata readback; SQL Server event writes keep
  canonical readback within the batch because its insertion trigger assigns the
  sequence. These differences must remain visible in native measurements.
- SQLite phase-owned connections permanently deny DDL and latch denied commands.
  Callback mutation checks use local counters, including writes rolled back to
  savepoints. Ordinary sessions retain their existing conservative checks.
- Three equality-only evidence callbacks use exact records issued and consumed
  within one observed writer context. Generic executable callbacks retain native
  mutation checks. Written custody and validation now commit together on the normal path;
  publication and settlement share the following commit. Validation remains separately durable for recovery without another token request.

Cold completed-resource checks at 1, 10, 100 and 1,000 tool operations use one
SQL statement, five rows and at most 1,400 measured SQLite VM steps. Source-input
and activation checks also remain bounded through 1,000 revisions. These tests
check database work as well as statement count.

Native rehearsal prevents a premature completion claim. The measured PostgreSQL
closed refresh passes three rotations and durable replay with **23 combined reads
and 15 SELECT calls**, or **38 application read calls**: a 99.52% reduction against
the published baseline. There are **171 native command dispatches, 159 public
driver calls and five commits**, with 1.811–1.967 seconds excluding fixture history
audit. Native command dispatches are not measured TCP round trips. The previous
checkpoint used 43 read calls, 176 dispatches and 1.658–1.744 seconds; these small
fixture durations do not establish a latency improvement.

The follow-up call-site trace accounts for the 23 public-client acquisitions:
two initial reads, five writer-entry reads and five independent precommit
confirmations, six network-boundary reads and five credential-vault checks.
The confidential-client correction removes a separate generic writer used only
to select its client-secret reference. Its current source, connection, registration,
selection, activation, recipient and grant are checked before and after the vault
read. No transaction spans that effect; no permission result is cached across it.
Both Basic and POST client authentication pass the real application workflow.
Reference replacement before or during the read and grant revocation during it
prevent network dispatch and retain a known no-effect outcome.

Three confidential-client rotations have constant counts on each measured engine:

| Engine | Application data reads / observations | Native transport accounting | Commits |
| --- | --- | --- | ---: |
| SQLite | 25 WITH | 26 separately counted PRAGMAs | 5 |
| PostgreSQL | 25 WITH + 15 SELECT | 177 native command dispatches | 5 |
| Oracle | 25 WITH + 11 SELECT + 15 transaction-identity/step RPCs | 231/232/232 physical round trips | 5 |
| MySQL | 75 WITH + 100 SELECT; additionally 28 SHOW and 10 CALL | 380 native command dispatches | 5 |
| SQL Server | 75 WITH + 81 SELECT | 284 native command dispatches | 5 |

These confidential-client cases use synthetic network/vault transport. PostgreSQL
takes 1.828–1.933 seconds, Oracle 6.751–6.879 and MySQL 2.129–2.459, excluding the
fixture-only canonical-history audit. These are separate fixture observations,
not a production latency comparison or achievement of the native performance
target. The PostgreSQL routine's internal lock operations remain as disclosed below.
The SQL Server row includes the later fixed-snapshot admission correction below.
Three measured rotations take 13.207–13.308 seconds including 0.821–0.832 seconds
of fixture-only replay. The preceding set-based permission checkpoint took
13.065–13.264 seconds; the later count reduction establishes no latency gain.

PostgreSQL and Oracle each pass the two-case native confidential-client contract.
MySQL passes revocation, but the next case in that same server times out during
initial metadata discovery, before the changed refresh path; its fixture cleanup
query also times out. The server remained running without an OOM-killed report.
A separately initialized server at the unchanged limits passes all three rotations
and durable replay. That isolates functional refresh evidence but does not resolve
or excuse the combined-run failure. SQL Server subsequently passes three public
rotations, three confidential rotations and revocation during client-secret access;
its native continuation and remaining costs are detailed below.
A later bounded trace of that combined MySQL workflow ended with the disposable
server reporting `OOMKilled=true` and exit 137 near the second case's first
refresh reservation. This is a separate observed failure, not proof of the cause
of the earlier metadata-discovery timeout. A query-local materialization-hint
experiment also failed and was discarded; no query hint, timeout increase,
memory-limit increase or automatic retry was retained. The failure traces are
preserved without bound values or credentials. Further memory attribution remains
deferred. The dependent-rotation test now stops on its first failed rotation
instead of continuing with an unavailable or older accepted result.
Seven focused SQLite confidential-client tests and ten affected regression tests
pass. The 25-read budget covers successive rotations; full history remains an
independent assertion. Test inventory validation discovers 23,553 tests, without
running that inventory. The scoped adversarial review found no further defect in
the new read path; broader audit and adapter performance work remain open.

The five-call reduction puts each writer's existing maintenance lock and row lock
in one invoker-privilege PostgreSQL routine, preserving their order and the
transaction identity result. **Both server-side lock operations remain**; this
is transport consolidation, not removal of their database work. Ten precommit
mutation witnesses also remain. Dynamic table resolution occurs only after the
maintenance gate admits the writer. Six native checks cover maintenance during
table replacement, serialization against ordinary writers, transaction identity,
namespace substitution and restored search path. Generic admission retains its
existing two-query path. The whole refresh includes the custody/validation merge,
closed namespace admission and duplicate transport-check removal.

Backup review found that the archive parser admitted only zero-argument functions;
it now preserves the writer's exact TEXT argument signature. Packaged schema and
archive fingerprints must be captured from both actual native ownership profiles.
A real restore also exposed an earlier routing constraint whose implicit VARCHAR
array casts deparse differently after pg_dump/restore. An additive migration uses
explicit scalar TEXT casts with the same allowed values; exact catalog checking
remains in place. This recovery correction is distinct from the read-call saving.
Five final native checks pass without a fingerprint override: packaged catalog,
archive roster, managed restore, personal restore and ordinary refresh. The
personal fixture uses the exact Alpine 17.11 tools through the production version
validator instead of its Debian-only fixture expectation; this is R&D utility
transport, not production tool admission. The final native capture includes the
backup corrections; the three-rotation performance capture predates them.

Oracle's cross-participant join graph made even EXPLAIN exceed its unchanged
five-second call budget. Independent participant SELECT branches combined with
UNION ALL remove that graph, including native CLOB payloads. The current closed
workflow passes three rotations and durable replay with **23 WITH, 11 SELECT
and 15 transaction-identity/step RPCs**: **49 read operations** when those RPCs
are counted. It also performs five lock-control RPCs and five commits. There
are **223, 218 and 218 physical round trips** after closing read ownership,
with application durations of **6.613, 5.031 and 5.159 seconds** using
simulated network and vault. The observer covers direct and pooled transports from creation;
fixture-only history audits are reported separately. The earlier incomplete
round-trip figures must not be compared as equivalent measurements.

The previous schema-current checkpoint used 83 read operations and 257/252/252
round trips. Fixed refresh reads now remove its 34 read-boundary witnesses;
five writer entry witnesses and ten precommit witnesses remain. The schema-current correction
reduces fetch round trips from 170–171 to **35, 33 and 33** by removing repeated
historical migration receipts from ordinary reads. These results still fail the
native performance target, despite successful correctness rehearsals. A separate
populated routing smoke exposed an Oracle-reserved bind name. After renaming the
bindings, a fresh native routing rehearsal passes create, replace, delete,
current pages, deleted filtering and exact historical reads. Its source capture
and evidence remain separate from the refresh measurement.

Earlier MySQL probes exposed query expansion and cumulative metadata pressure. A captured
ceremony query contains 16,536 SQL bytes, 117 SELECT keywords, 45 JOIN keywords
and 60 UNION keywords. A successful late execution returned 29 rows in 57 ms;
the next query timed out after five seconds with no result, despite identical
SQL having succeeded earlier. Global allocations at that point included about
648 MiB of stored-program metadata and 521 MiB of table metadata, with 2,645
open table handles. These are cumulative server observations, not one query's
result size or proven per-query allocations. A broader combined acquisition
also emitted 944 historical per-statement migration receipts on every phase.
Staged acquisition and bounded current schema evidence address separate costs.

MySQL now passes the complete initial sign-in, three refresh rotations and
independent durable replay at the existing two-GiB fixture limit. Strict ordinal
validation exposed native unsigned UNION coercion; casting the SQL ordinal to
signed integer fixes the representation without accepting arbitrary decimals.
Refreshes take **1.992, 2.164 and 2.290 seconds**, excluding fixture-only audit.
Each uses **167 SELECT/WITH statements**, plus **28 SHOW statements and 10 CALLs**,
363 driver calls, 366 native command dispatches and five commits. The 167 do not
include the separately disclosed metadata/control work. This is functional
evidence, not achievement of the 39-read target or release qualification.

The preceding checkpoint used 201 SELECT/WITH, 62 SHOW and 451 native command
dispatches. Closing the 17 fixed read snapshots removes 34 SELECT, 34 SHOW and
17 custody-initialization commands. No writer or generic callback check was removed.
The remaining MySQL work is classified: 23 fact acquisitions use four statements
each (92 reads); native identity guards use 20 SELECT and 20 SHOW statements;
write-result/graph readbacks use 19 reads. The remaining reads inspect writer
custody, connection admission and mutation-profile eligibility. Full history
reconstruction is no longer required by the refresh path, but native overhead
and repeated acquisition still need correction.

A subsequent attempt to reduce each acquisition from four queries to three
reached 144 SELECT/WITH calls but failed repeated native rotations. One candidate
timed out on its fourth rotation; an independently joined variant lost the
disposable server on its fourth rotation under the existing memory limit. Those
candidate changes were removed. The retained four-query source then passed five
successive rotations and durable replay at 167 reads per rotation. The harness's
final manifest check used a wrong filename after those successes; a separate
check verified all 6,860 captured source files. This is not a claim that the
original harness exited successfully, nor a reason to resume memory attribution.

The follow-up focused checks pass 41 phase/refresh tests, 27 schema/package checks
(one Windows-only long-path check skipped), five query-planning checks and
11 native PostgreSQL checks. Four obsolete adversarial observations were updated
to the fixed-owner interfaces and bounded current-fact representation. The policy
denial case now targets dispatch explicitly; separate selected-refresh cases keep
revocation and substituted-callback coverage. These sets overlap earlier evidence
and are not an exhaustive system test run.

A controlled allocation probe separates connection-only, trigger-inventory,
full mutation-profile eligibility, and staged-query cohorts, each using 16 fresh
connections. MySQL's current-allocation counters grew by only a few MiB for the
first three cohorts. Empty staged reads added about 517 MiB of stored-program
metadata and 667 MiB of table metadata, with 1,875 additional table handles.
The direct-table prototype reduces that retained metadata increase to about
455 MiB and 522 handles under the same limit. These server-wide before/after
counters show that query structure affects allocation. They do not measure
result-set bytes, prove a memory leak, or establish that retained reusable cache
is all waste. Further cache and memory-attribution experiments are deferred at
the user's direction. The immediate acceptance check is the complete MySQL
sign-in, repeated refresh and durable recovery workflow under the existing
fixture limits; allocation size alone is not a rejection criterion.

SQL Server startup under Mac emulation remained unreliable. The user-authorized
Windows Server 2025 host now passes the populated queue workflow on SQL Server
2025 Express, using a disposable database and separate owner/runtime principals.
Its native permission checker exposed a client query per object: 172 objects
were checked independently on each invocation. One set query now returns the
same effective permissions, including column grants and objects without rights.
Native permission checks and 12 transaction-integrity cases pass. This removes
860 reads from that queue action: **1,144 to 284**, including 12 WITH statements.
The engine still evaluates effective permissions for each object; those checks
are consolidated, not omitted or cached. Remaining repeated admission is open.

That queue rehearsal used Windows shared-memory transport through an exact-target
test adaptation; it did not qualify TCP/TLS. The user subsequently enabled TCP.
The follow-up below uses a Linux ODBC client and its actual POSIX writer lock,
with a loopback SSH tunnel to the native Windows engine. Full OAuth execution
remains unverified. No lock was bypassed and the agent did not change production
service configuration. Only disposable databases and fixture principals are used.

Adversarial review also corrected rollback uncertainty that could permit reuse
of a failed participant, a revision-zero disconnect nullability mismatch,
maintenance omissions of malformed canonical ceremony evidence, and static MCP
recipient invalidation being misclassified as OAuth custody. Known sign-in
failures still acquire current parents; uncertain settlement remains possible
after permission retirement. Fault injection after pointer publication rolls
the pointer back while retaining written custody and saved validation, and local
recovery then completes without a network request. The focused regressions are
not release qualification.

The implemented correction makes normal refresh transitions closed storage-owned
operations accepting exact data, while keeping executable generic participants
guarded. A distinct closed readonly acquisition may use one coherent snapshot
as its linearization point; the existing generic phase's independent-confirmation
contract has not changed. The host runtime/source check remains before
writer commit and keeps its native mutation witness. The SQLite measurement above
uses this path; PostgreSQL, Oracle and MySQL were also measured on it.
Oracle and MySQL now also own each fixed read's entire native transaction.
Dedicated owners cannot expose a generic participant before taking this path.
Issued confirmations retain immutable query coordinates instead of a mutable
live reader; copied/unissued confirmations and cross-thread owners are rejected.
Fresh current facts and independent committed confirmations remain required.
Cleanup failure withholds the result and retires/discards the connection.
The latest slice passes 50 focused phase/workflow tests, 18 native-owner unit
checks, 31 additional workflow/adversarial tests, nine native Oracle transaction
checks and eleven native MySQL transaction checks. Some focused sets overlap.
Both native engines also pass three complete refresh rotations and independent
durable replay. MySQL and SQL Server now register the same 15-case selected
refresh contract as SQLite, PostgreSQL and Oracle; registration is not evidence
that all native cases were run. SQL Server's complete-refresh gap remains open.
Sixteen source-currentness tests and five additional workflow regressions pass.
Native adversarial probes also exposed generic read-transaction
replacement and post-confirmation mutation gaps; those require fixes independently
of reducing database calls. SQLite's owned phase connections now disable prepared
statement caching and admit only one-use owner transaction commands. PostgreSQL
generic observations check native transaction identity, mode and mutation counts;
equivalent native ownership checks now pass 10 PostgreSQL, 8 Oracle and 7 MySQL
native regressions. Two affected MySQL tests also pass after an independent
retirement-gate correction. SQL Server local guard tests pass, but native
transaction execution now passes on Windows as recorded above.

The subsequent schema-current correction replaces ordinary migration-history
inventories with a protected current head and its exact terminal receipt. Only
explicit operator initialization, maintenance or restore may publish the head,
after full verification and with its canonical source event. Historical audits
remain full. The focused current-proof, operator, PostgreSQL and SQLite checks
pass. The current MySQL, Oracle and PostgreSQL complete refresh measurements above
include that correction. They do not substitute for separate action-level
measurements of the identity/queue consumers below.

Routing current get/page now uses derived heads and exact canonical witnesses
instead of replaying every profile revision. At 1/10/100/1,000 revisions, the
storage getter uses one query, 6–8 rows and approximately 1,700–2,200 SQLite VM
operations. A complete application measurement with production-shaped identity
and revision pins improves list reads from 16 to 4, review from 37 to 13, and an
absent terminal-model lookup from 19 to 7. The list count stays four at page sizes
1, 10 and 20. Earlier unpinned fixture counts are retained as separate evidence;
they are not interchangeable with these pinned measurements. Ordinary boundary
admission still checks opening, entry and exit; it now uses bounded current
evidence. An independent review found no new concrete admission defect; 18
focused ordinary-admission and schema-maintenance checks pass. Native interrupted
DDL and physical archive restore remain unverified by that review.

The empty relevance-source action initially performs 85 reads after the ordinary
admission correction, before any payload, embedding or HNSW query. Removing a
duplicate ownership check already guaranteed by `LocalIdentityStore.read`, and
placing the retained domain binding inside the admitted snapshot, reduces it to
61. Fresh identity and history checks remain at each entry and exit. Seven
focused checks cover graph/binding corruption, forged scopes, changed identity,
coherent snapshots, captured history and authority expiry during content reading.

The subsequent identity-fact acquisition reduces that same complete action to
**18 reads**. One local identity read and one standalone private-scope check each
use a fresh statement feeding the existing pure validators. Independent binding
and canonical-event cardinality, ambiguous ownership, exact participants and
canonical ordering remain checked. Initial joined-query drafts still scanned
the global participant table; scalar bounded locators correct that access path.
Complete SQLite local/scope queries now remain near 1,271/728 VM steps through
1,000 ordinary resources, rather than growing to 41,600/30,244. MySQL's exact
revised query uses one-row scope and two-row participant index lookups. Legitimate
unrelated relations using the same space role/position still require type
filtering: the bound is O(log N + k), not globally constant work for every graph.

Actual native plan checks now cover MySQL, PostgreSQL and Oracle. PostgreSQL
needed both a matching CASE expression index and a correlated exact relation-PK
lookup: its first revised plan still scanned the growing relation table. At
1/10/100/1,000 resources and other private spaces, the final complete local query
visits 70/70/71/65 row occurrences and the scope query 53/53/53/48, returning
10/8 rows. Wrong-kind candidates cannot hide a second valid owner. Oracle needed
an explicit nested-loop/index plan for the same relation lookup; the native
1,000-resource probe and permanent growth regression pass. These are focused
identity checks, not another full OAuth measurement. The new index's actual
catalog profiles were captured on those three native engines; SQL Server's new
native catalog/profile and plan verification remain unavailable.

A disposable idle-queue baseline confirmed broader repetition: an empty backend
tick used 48 reads and one empty writer commit; an empty UI queue snapshot used
274 reads. Exact duplicate SQL accounted for 33 and 242 respectively. Three
local identity acquisitions alone consumed 39 of the backend tick's reads. These
measurements run without a browser or polling and do not include a model call.
After identity batching and the bounded queue snapshot operation, the same UI
snapshot uses **66 reads**, including 42 exact duplicates. This is an improvement,
not completion: nested turn/history admission remains a demonstrated cost.

An empty backend tick now uses **13 reads and zero commits**. The identity-only
intermediate version used 12 reads and one writer commit; the additional read
proves that both canonical input events and their current projection are empty
before skipping the writer. Historical, foreign or orphaned evidence takes the
existing writer path. Negative results are not cached. Nonempty reconciliation
reacquires fresh facts inside its writer and after its own changes.

The fixed queue read obtains immutable control, watermark and exact selected
session/input/route/turn facts within one admitted observation. Existing pure
reconciliation rules consume those facts; generic writer getters retain their
original authority checks. The focused suite has 70 passing tests and 21 optional
native skips, and 9,800 pure decision combinations match the previous routine.
Three hosted steering tests also pass after correcting their synthetic context
fixture, without changing production context guards. Native adapter outcomes
are recorded separately: two MySQL and three PostgreSQL queue checks pass.
Oracle passes the nonblocking snapshot and empty-ledger checks; its reader
lifetime test exposed reuse of a deliberately retired participant in the test
fixture. The fresh-session fixture correction passes on SQLite and has not
been rerun on Oracle. These SQLite read counts are not native counts.

The next queue audit found a separate amplification source: the selected
conversation's busy check enumerated every conversation's turns and validated
each one before filtering in Python. All five adapters now select candidate
identities from canonical events and projections naming the requested conversation.
They still read every lifecycle fact for each selected identity, including facts
that name a different conversation. The global worker inventory remains global.
Missing or contradictory selected evidence is rejected; unrelated corruption no
longer prevents reading an otherwise valid conversation, while global worker
selection still detects it.

The same disposable SQLite database was measured with the prior and revised
candidate selector. Its other validators and snapshots were unchanged:

| Active conversations | Busy-check reads before / after | Complete queue snapshot reads before / after |
| ---: | ---: | ---: |
| 1 | 37 / 37 | 137 / 137 |
| 5 | 121 / 37 | 221 / 137 |
| 25 | 541 / 37 | 641 / 137 |
| 100 | 2,116 / 37 | 2,216 / 137 |

At 100 conversations the busy check validates one turn instead of 100. Measured
SQLite VM work falls from 751,292 to 16,497 steps for that check, and from 803,881
to 69,086 for the complete queue snapshot. This is not constant database work:
the revised complete snapshot grows from 42,546 to 69,086 steps over the tested
range. Canonical event lookups still need index/plan work, and the remaining
137 reads include repeated admission and repeated reads of the selected turn.
The 39-read OAuth target must not be presented as achieved for this other action.

The next correction reuses the selected active/latest turn within the same
snapshot, reducing its three full validations to one. SQLite now uses **87 reads**
at 1/5/25/100 conversations; VM work is 31,410/32,076/35,400/47,850 steps.
Fresh operations, reconciliation writers and post-mutation reads reacquire facts.
Reused turns retain the personal-origin/profile restriction; foreign owners fail.
Five focused and 49 related SQLite tests pass, and PostgreSQL, Oracle, MySQL and
SQL Server each pass the native populated-snapshot/freshness/foreign-scope case.

Focused SQLite tests cover selected candidate membership, projection-only and
canonical-only evidence, malformed identities, moved lifecycle facts, terminal
closure and the unchanged global worker. Disposable PostgreSQL, Oracle and MySQL
each pass the scoped selection and corruption scenario using the same captured
production source. SQL Server's new native evidence covers the later reuse case
above. No live home, plugin release, or running Core was changed.

## Initial sign-in correction — separate from the refresh budget

The same mounted public-client sign-in, through two metadata reads, browser
launch, callback and credential publication, measured **4,934 SQLite reads and
118 commits**. Source/registration validation accounted for 4,350 reads. This
was one synchronous ceremony, with simulated network and vault; fixture setup
and the network fixture's explicit full-history assertions are excluded.

The ceremony now loads exact current connection, source, registration and
selection evidence together through its existing persistence owner. Each call
reads anew, including after same-writer mutations; no authority cache spans a
callback or effect. The first options lookup still resolves unknown selectors.
Read-only checks no longer open writers. Protocol property access, request
encoding and result comparison use local runtime/owner/presenter/deadline
checks; vault access, browser/network dispatch and durable transitions retain
fresh database admission. The browser callback checks both sides of opening
its URL. No SQL transaction spans any network or vault operation.

Final SQLite measurement: **945 reads, 35 commits and 652 PRAGMAs**, versus
4,934/118/1,527. Approximate VM work falls from 6,972,000 to 3,364,700 steps
(100-instruction sampling). This is 80.8% fewer read statements and 51.7% less
measured database work, not achievement of the 99.5% refresh target. Instrumented
wall times are not production latency benchmarks.

| Native engine | Initial sign-in SELECT/WITH calls | Additional observation calls | Commits |
| --- | ---: | --- | ---: |
| PostgreSQL | 1,174 / 510 | 37 SHOW; 2,444 total native command dispatches | 35 |
| Oracle | 902 / 358 | 1,384 identity RPCs; 4,231 total physical round trips | 35 |
| MySQL | 1,999 / 438 | 898 SHOW, 69 CALL; 4,743 total native command dispatches | 35 |

These are new initial-sign-in measurements, not comparisons with the 7,999-read
refresh baseline. They expose remaining generic admission/transaction repetition.
All three native engines pass the complete ceremony, stale selection, local
expiry without storage, and selection replacement during DNS scenarios. SQLite
also checks own-write visibility, rollback and refusal to extend a closed phase.
PostgreSQL exposed an untyped-NULL union ordinal, corrected before the native
passes. A stale test comparing current facts to the complete historical object
now independently compares current fields and exact retained witnesses to replay.

The final focused checks cover 30 workflow cases and 34 source/architecture cases;
two failure-receipt expectations were corrected and rerun after observing normal
metadata-failure cleanup. Ruff, whitespace and structural checks pass. Inventory
validation discovers 23,593 tests; that inventory was not executed. Full SQL Server
OAuth remains pending the user-enabled TCP path; the Windows service configuration
and live Core/home were not changed. Checkpoint 12 retains exact scripts, source
hashes, measurements and failed diagnostics. This is R&D, not release qualification.

## SQL Server transport and shared participant correction

The native SQL Server current-ceremony query initially exceeded the five-second
statement budget before the full workflow could start. The existing bounded
MySQL acquisition now also serves SQL Server: root/head/tail, finite operation
projections, then exact canonical event and graph evidence, all in one coherent
snapshot. Intermediate rows are locators, not admitted authority. SQL Server
uses explicitly typed and collated locator values and native row bounds. A
populated current read passed in 1.014 seconds across three statements. This
isolated read does not establish the full sign-in or refresh result.

A later initial-sign-in trace issued 2,242 SELECT and 38 WITH calls before its
transport failed. Those counts include fixture work and are not a completed
workflow measurement. Of 1,742 native transaction-identity queries, 1,502 came
from one composition loop: the same connection was checked separately for each
repository in the conversation session. It is independent of browser polling.

Conversation, plugin-configuration and authority sessions now validate their
repository connections locally and check the shared native transaction once at
entry. Conversation sessions retain their post-admission check where it existed.
All five adapters use the same rule. All 83 conversation participants, seven
configuration participants and four authority participants retain local ownership
checks; authority stores also retain their transaction-owner checks. The change
does not cache native liveness across calls. PostgreSQL, MySQL and Oracle already
used local driver state for this particular check, so their SQL counts do not
fall merely because the loop was removed.

SQL Server now avoids a full native schema catalog when all four record-layout
projections and their canonical event source are empty. Any retained evidence
still takes the complete audit. Its runtime mutation-profile audit is retained
only inside one serialized writer, with native transaction and principal/context
checks still live; supported schema maintenance excludes that writer. Elevated
maintenance owners can read coherent snapshots without retaining runtime-only
observations. Missing proof still prevents phase reuse.

Native SQL Server checks cover empty and orphaned canonical preparation evidence,
writer-local profile lifetime, database-context replacement, maintenance
publication gates, uncached operator reads and the two existing availability
cases. Seven cases initially reported success; the maintenance case exposed the
operator-read defect and then passed with the added operator case (two cases,
38.898 seconds). A later isolated run invalidated one of those earlier successes:
the savepoint case had stopped at an already-drained namespace before reaching its
invalid UPDATE statement. The corrected case now proves that a real update advances
both counters, that rollback restores the durable counter but retains session
activity, and that the phase guard then rejects reuse. It passes alone on the native
engine in 9.817 seconds. These results must not be treated as one uninterrupted
nine-case run. All disposable databases and fixture accounts were removed.

After NetBird recovered, the full OAuth attempt reached the 60-second discovery
deadline with 1,846 SELECT and 108 WITH calls (including fixture setup). Its SSH
transport remained connected. This is an incomplete workflow, not a refresh
measurement. Subsequent SQL Server corrections batch the twelve existing session
SET commands into one dispatch and remove immediately repeated native queries
inside writer/phase guards. The SET statement count remains twelve. Every guard
still makes a fresh native identity/counter observation. Twenty-three focused
tests pass; native session-setting, writer-lifetime, context-replacement and
maintenance-gate checks also pass. Full OAuth and the 39-read target remain open.

The shared-query MySQL rehearsal passes initial sign-in, three rotations and
independent durable replay at the existing 167 data reads, 28 SHOW and 10 CALL
commands per rotation. Each of PostgreSQL, Oracle and MySQL also passes the four
initial-sign-in/failure-path cases after the conversation/configuration correction;
their initial read counts match the preceding table. The subsequent authority
composition correction passes local cross-adapter ownership checks and real SQLite
authority lifecycle/rollback/concurrency tests; its native workflow rerun is pending.
The final focused regression command passes 48 tests, and scoped Ruff passes.
Checkpoint 13 records these exact source coordinates and limits. The 39-read
target and broader audit remain open; no all-database completion is claimed.

## Sign-in observation ownership and native SQL Server continuation

The next R&D slice gives each short initial-sign-in phase one current acquisition
of storage admission, connection/source, client registration/selection and plugin
activation evidence. Parent validators reuse those acquired facts inside the
same owned transaction. An independent committed read checks the exact canonical
frontier before release. Only selector coordinates and adapter routines survive
between phases; neither authority nor an observed result does. Network, browser
and vault work still happen outside database transactions. Non-live cleanup
continues to work after a source or plugin becomes unavailable.

The shared journal now rejects unrelated writes before acknowledging a command's
own changes. A regression appends a real unrelated event, attempts a valid journal
transition, and verifies rejection, complete rollback and no external dispatch.
Stale selection and selection replacement during DNS also remain rejected. Lost
commit tests now inject failure after a real native COMMIT rather than replacing
SQLite's connection with a subclass that cannot supply the phase guard.

The direct complete sign-in fixture (synthetic network/vault; setup and explicit
fixture replay excluded) now measures:

| Engine | SELECT/WITH reads | Separate native observations/control | Commits |
| --- | ---: | --- | ---: |
| SQLite | 374 (previously 945) | 205 PRAGMAs | 35 |
| PostgreSQL | 1,094 (previously 1,684) | 37 SHOW; 1,790 native command dispatches | 35 |
| Oracle | 438 (previously 1,260) | 876 identity RPCs; 2,050 physical round trips | 35 |
| MySQL | 1,600 (previously 2,437) | 825 SHOW, 69 CALL; 3,369 native command dispatches | 35 |
| SQL Server | 3,802 (previously 4,003) | 5,285 native command dispatches | 35 |

PostgreSQL, MySQL, Oracle and native SQL Server each pass four shared cases: complete sign-in,
stale-selection rejection, protocol-lifetime checks without storage reads, and
selection replacement during DNS. Each also passes the unrelated-write rollback
case separately. The SQL Server cases ran sequentially on separate disposable
databases through native Windows/ODBC 18, rather than as one test invocation. These numbers
are still excessive; they are not the 99.5% refresh target. SQLite's separate
three-rotation refresh regression remains at 23 reads and five commits per cycle.

Native Windows testing also exposed POSIX-only OAuth writer custody. Windows now
uses the existing private-directory DACL and native file-lock implementation,
including contention, abandoned-process recovery and tamper checks. No database
lease or second durable authority was introduced. Native Windows owner checks
passed; the POSIX-only mode assertion is skipped there.

Two same-VM SQL Server attempts ruled out NetBird latency as the explanation for
the discovery timeout. The lower-overhead failed attempt reached 2,093 reads
before expiration; storage-admission queries alone took about 12 seconds. After
the shared phase change, the callback/remount rehearsal returned from sign-in
but the first refresh found no binding. That is **not a successful sign-in**.
The runner now asserts ready lifecycle, binding and pointer explicitly before
attempting refresh. Its initial phase includes fixture selection and remount
work, so its counts must not be compared to the direct-sign-in table above.

That failure trace identified 304 repeated native privilege/trigger audits. SQL
Server now retains this mutation profile only during an explicit read phase
holding the existing initialization and managed-maintenance barrier locks. Every
observation still checks native transaction identity, database, principal,
namespace, write counter and both lock modes in one fresh native read. Ordinary
snapshots keep their full audits, and no profile survives the phase. Supported
schema/privilege maintenance is excluded; ordinary writers remain concurrent.
Direct administrator changes outside the maintenance protocol are not contained.

The read-snapshot identity previously omitted database/principal coordinates;
an adversarial unit case reproduced acceptance after replacing each coordinate.
Those coordinates now travel in the existing native query. Native tests confirm
rejection after `USE master`, one profile audit per protected phase, maintenance
exclusion, lock release and concurrent ordinary writer admission (two tests,
25.620 seconds). A subsequent Windows run confirms successful initial sign-in
with a ready lifecycle, binding and credential pointer. At that checkpoint, refresh still missed its
30-second deadline during candidate validation: the failed attempt used 472 reads
(394 SELECT, 78 WITH), including recovery, and spent 26.7 seconds executing combined
evidence queries. This remains failure evidence, not a successful refresh sample.

The native diagnostic then isolated repeated ODBC parameter description for NULL
values. On the same native query and 28-row result, a newly created cursor took
about 0.97 seconds; reuse took about 0.0035 seconds, while SQL Server reported no
repeated compilation time. The adapter now emits SQL NULL for Python None on
single executions. Every non-null value remains parameter-bound, quoted SQL
literals remain untouched, and batch parameter shapes remain unchanged. A native
parity case checks nullable text, binary, integer, decimal and timestamp values,
Unicode/injection-like text, and result metadata against ordinary bindings.
Combined-evidence SQL time fell from 26.7 seconds in the failed attempt to about
3.5 seconds in the successful public-refresh fixture.

The first successful native SQL Server run made 266 reads per public rotation.
One fresh, set-based native permission inventory replaces eight separate metadata
queries. Its result is never retained across checks. The independent native
comparison covers identity and server/database/schema/object permissions, including
inherited and column grants; adversarial grants, role membership and an unexpected
view remain rejected. The native mutation-profile, altered-trigger, maintenance
exclusion and elevated-owner guards also pass. The first inventory test expected
the wrong rejection message for db_datawriter; the grant was correctly rejected.
That assertion was corrected and the native case rerun.

The resulting native public fixture completes three rotations at **231 reads and
five commits each** (162 SELECT, 69 WITH; 372 command dispatches). Three confidential
rotations complete at **247 reads and five commits each** (172 SELECT, 75 WITH;
394 dispatches). Public rotations take 14.49–14.84 seconds and the final confidential
run takes 15.09–15.22 seconds, including separately counted fixture replay. The
permission-inventory change saves 35 reads but does not establish a latency
improvement. A fourth confidential attempt revokes maintenance permission during
client-secret access: dispatch is prevented, the operation records no_effect,
the pointer remains unchanged, the lease clears, and independent replay agrees.
Its recovery work is not counted as a successful-rotation sample.

Removing the staged ceremony reader outright still times out in the native
planner, despite corrected NULL binding. That rejected experiment is preserved;
production still uses bounded stages. The 231/247 counts exceed the 39-read target.

Further isolated query experiments compare the complete multiset of 107 evidence
rows, including duplicates and typed values, against the staged result in the
same snapshot. They do not dispatch OAuth requests. Existing four-statement
acquisition takes 27–34 ms on the VM after setup. Temporary materialization of
two or four shared CTEs preserves all evidence but takes 1.75–2.35 seconds on its
first execution and 39–54 ms subsequently; the batch still contains three or five
data statements. Temporary tables must stay in that one parameterized execution
scope; a first multi-execution probe failed when its local table left scope.

A single-reference unpivot rewrite still times out. Supplying already observed
operation IDs as locators preserves evidence in one query, but takes 2.22 seconds
initially and 46–59 ms subsequently. Supplying all observed entity IDs takes
1.72 seconds initially and 34–35 ms subsequently; its SQL still contains 193
SELECT branches, 68 joins and 97 unions across 86,435 bytes. These are synthetic
same-snapshot locator experiments, not cross-phase reuse of current evidence.
None establishes an end-to-end latency improvement or a safe current-membership
projection. None was adopted. Fewer dispatches alone would not resolve the
remaining native admission work or these expanded query shapes.

Across all five adapters, an already active observation phase now checks its
transaction owner once per participant call instead of immediately repeating that
same check. No executable participant runs between the removed checks. The next
call still checks current ownership; unphased admission keeps its independent
before/after checks. Focused tests reject expired transactions, foreign phase
owners, substituted connections and scope mismatches. The PostgreSQL, MySQL and
Oracle initial-sign-in SQL totals are unchanged because their removed duplicate
checks primarily inspect local driver state. SQL Server direct sign-in measured
4,003 reads after that correction. Its callback delegation also repeated the
phase's own native-owner check immediately before entering that phase. Removing
that redundant check reduces initial sign-in by 201 reads, to **3,802 reads and
5,285 dispatches**. The phase's native identity and non-rollback mutation witness
remain fresh at every callback boundary. Eighteen focused control-flow tests and
native complete sign-in plus unrelated-write rollback pass after this change.
This does not affect the closed refresh's measured 231/247-read paths. No
all-database target or initial-sign-in performance acceptance is claimed.

The query composition correction preserves disjoint owner rows, duplicates,
typed values, NULL padding and the combined overflow bound. A locator-only
ceremony participant contributes CTEs to the seed without emitting an empty
evidence branch. The first native attempt exposed that empty-branch defect;
the focused regression and subsequent native SQL execution confirm its repair.

Earlier focused checks passed 26 sign-in/recovery/refresh cases, 17 SQL Server
control-flow cases and 70 import/connection-boundary cases. The final phase/query/
SQL Server unit command passes 64 tests. After the shared owner correction,
32 ownership/observation tests and 26 SQLite sign-in/recovery/refresh tests pass.
PostgreSQL, MySQL and Oracle each pass the four native cases plus the separate
rollback case above; native SQL Server evidence is itemized above rather than
represented as one uninterrupted suite. Scoped Ruff and whitespace checks pass.
Structural checking passes with the existing 510 warnings; final inventory validation
counts 23,645 tests but does not execute that inventory. All disposable native
databases and fixture accounts were removed after these completed checks. No
release qualification, production database, live Core home or service was changed.

The remaining measured causes are explicit. Initial sign-in still enters the
generic observed-writer path: its native trace contained 525 transaction reads
from the phase-lifetime predicate and 122 source acquisitions, including independent
committed confirmations. Its ordinary journal connection getter separately loaded
the same phase's connection 49 times. Those are candidates for extending explicit
fixed acquisition, not for retaining approvals across effects. Public SQL Server
refresh performs 23 acquisitions with four data statements apiece, plus native
transaction and eligibility observations; reducing only callback overhead cannot
meet its 39-read target. MySQL's staged acquisition and native writer observations,
Oracle's observation RPCs, PostgreSQL's confidential-client path, and the wider
conversation/vector/compaction/load audit remain open.

## Set-based SQL Server permission inspection — 2026-10-29 R&D continuation

The next measured cost was inside a nominally single native query. Its object
permission branch called `sys.fn_my_permissions` for every table/function and
expanded column permissions, although its consumer only needed permission sets.
The ordinary restricted runtime now reads the native grant relation as a set.
The resulting permissions must match the original native evaluator exactly.

This is a closed optimization of the provisioned positive-grant profile. Native
functions still inspect effective server, database and schema permissions. The
current token must be precisely the SQL user and `public`, with schema metadata
visibility, no additional roles, no explicit object ownership, no server/database
DENY or column REVOKE exceptions, and only the enumerated direct permissions.
Column grants, including those through `public`, remain visible. Every other
profile uses the complete native evaluator. Operators use it directly. No
permission result or eligibility decision is retained between checks.

The native prototype matched the original result for ordinary grants, object and
column grants, public column grants, schema rights, role membership, a denial and
an added view. Warm ordinary checks took 40–47 ms versus 344–375 ms for the prior
query; this isolated comparison is not a production latency guarantee. The final
implementation also checks server-level denials. A separate disposable-login
DENY test confirms that it takes the fallback and returns the native result.

On the final production source, the complete initial sign-in and three existing
source-replacement/uncertain-cleanup cases pass. Initial sign-in takes **28.460 s**,
including **2.924 s** of explicit fixture audit, versus the prior **41.130 s**,
including **5.296 s** of audit. The action excluding that audit improves by about
29% in this fixture. Its **1,482 SELECT/WITH reads, 2,113 dispatches and 25 commits
are unchanged**. This corrects repeated native permission work within those calls;
it does not claim a statement-count reduction.

Three confidential refreshes pass at **13.264, 13.108 and 13.065 s**, including
**0.786, 0.837 and 0.859 s** of explicit audit. Each still uses **175 reads,
303 dispatches and five commits**. Revocation during client-secret lookup still
prevents the token request, preserves the old pointer, clears the lease and
matches durable replay. The 39-read target remains unmet on SQL Server.

A separate query-shape experiment was rejected. It replaced repeated CTE branches
with correlated APPLY and VALUES expressions while retaining the same expected
107 typed evidence rows. The existing four staged reads took 28–29 ms on the same
snapshot; the candidate hit its native statement timeout before returning. The
failed comparison and cleanup receipt are preserved. No candidate query shape,
new projection table, timeout increase or automatic retry was adopted.

Verification: **100 focused unit tests** pass, as do two native permission/phase
checks (the phase check includes replacement and rolled-back-DML subcases), the
four initial sign-in/source/cleanup cases, the confidential rotations/revocation
workflow, and the separate server-denial check. Native permission comparisons
cover column REVOKE exceptions and changing authority, not just the initial grants.
Scoped Ruff, whitespace and architecture checks pass (510 existing warnings).
The inventory validates **23,766 tests in 1,890 modules**; it does not execute them.
No shared production code or other adapter changed in this slice, so their prior
native results stand rather than being represented as new runs. All disposable
SQL Server databases and fixture logins were removed. No live Core home, real
OAuth server, credential, model or release artifact was changed.

The guard follows the native distinction between effective permissions and stored
grants, including column exceptions and token membership: see Microsoft's
[effective-permission function](https://learn.microsoft.com/en-us/sql/relational-databases/system-functions/sys-fn-my-permissions-transact-sql),
[grant catalogue](https://learn.microsoft.com/en-us/sql/relational-databases/system-catalog-views/sys-database-permissions-transact-sql?view=sql-server-ver17)
and [user-token definition](https://learn.microsoft.com/en-us/sql/relational-databases/system-catalog-views/sys-user-token-transact-sql?view=sql-server-ver17).

## Local phase getters and native timing audit — 2026-10-29 R&D continuation

The generic observed phase mixed two distinct checks on SQL Server: pure getters
asked the native database whether their writer still existed, while the phase
also checked a complete native owner/mutation witness at acquisition, command,
callback and exit boundaries. Twenty pure getters reproduced twenty extra SQL
queries. They now check their exact local owner, thread and lifetime. The native
witnesses and final independent source confirmation remain in place; no fact or
result survives phase close. PostgreSQL, Oracle and MySQL supply their existing
local writer-lifetime checks to the same shared implementation.

The native initial-sign-in workflow falls from **1,762 to 1,482 SELECT/WITH reads**
and from **2,393 to 2,113 command dispatches**: exactly 280 redundant getter queries
are removed. It still uses 25 commits. The first measured run takes 41.488 seconds
including 5.312 seconds of explicit fixture audit, versus the preceding 41.617
seconds including 5.258 seconds of audit. This is a verified read-count reduction,
not a meaningful latency improvement.

A separate cProfile run identifies remaining work rather than providing a normal
latency benchmark. It includes 43 native privilege/mutation-profile inventories,
including eight in explicit fixture audit, and repeated decoding, digesting and
validation of current evidence. The whole sign-in call trace has 36 actual-effect
currentness checks and 25 storage phases: 61 source acquisitions plus 61 independent
confirmations. These boundaries are not browser polling. Their native implementation
and repeated pure work need further correction; deleting their authority or
uncertain-outcome checks is not a performance fix.

The SQL Server permission inventory now returns distinct object/permission pairs
instead of transferring repeated column rights that Python immediately collapsed
to sets. The complete final initial workflow returns 28,035 inventory rows across
35 production-path inventories (801 each). Effective column grants, inherited
rights, objects without visible permissions and unexpected objects retain their
existing interpretation. Native tests compare with the former per-object function
and challenge changed object/column grants, schema authority and role membership.
This change does not cache permissions between checks. Final initial sign-in is
41.130 seconds including 5.296 seconds of fixture audit; **no latency improvement
is claimed**. Native execute-only timing moves from about 0.71 to 11.98 seconds for
these inventory statements when their results are deduplicated before streaming;
execute timing alone does not measure their complete fetch cost or isolate server CPU.

The final native confidential workflow still uses **175 reads, 303 command
dispatches and five commits** for each of three successive refreshes. Their wall
times are 15.276, 15.043 and 15.329 seconds, with separately recorded fixture audit
of 1.435, 1.394 and 1.529 seconds. A fourth attempt revokes access during secret
lookup: no token request occurs and durable inspection confirms the refusal.
The remaining 100 current-fact reads and 75 native observations still exceed the
39-read target. Public-client native counts were not remeasured in this slice.

Verification: 96 focused unit cases and 23 shared observed-phase/public/confidential
integration cases pass. A broader pass first exposed an old test fixture still
using the previous observation-constructor argument; correcting that fixture
restored its existing mutation, rollback and phase-lifetime assertions. Four native
initial/source-replacement/uncertain-cleanup checks pass separately on PostgreSQL,
Oracle and MySQL; their read counts are unchanged as expected. The final SQL Server
source passes those four checks, the permission inventory check, and the new
three-case native phase test (ordinary exit, replaced transaction and DML rolled
back to a savepoint). Both fault cases withhold the phase result. The final
confidential workflow and revocation case also pass on that source.

Scoped Ruff, whitespace and architecture checks pass (510 existing warnings).
Inventory validation counts 23,762 tests in 1,890 modules; it is not execution of
that entire inventory. All disposable native fixtures are removed, including the
previous checkpoint's database whose cleanup was delayed by SSH failure. No live
home, Core process, profile, grant, real credential, OAuth server or model was
changed. This is focused R&D evidence, not release qualification or completion of
the native performance and wider audit goal.

## Writer acquisition ownership — 2026-10-30 R&D continuation

Checkpoint 55 applies the existing input-acquisition lifetime to writer getters
as well as read-only getters. The enclosing native owner already checks the
transaction, connection and mutation witness immediately before acquisition and
again before releasing acquired facts. Pure getters now use that exact local
owner between those checks. Admission/history and record caches remain unavailable
during acquisition; writes, explicit authority checks and callback boundaries keep
their native guards. This changes neither the projection schema nor a public port.

A focused SQL Server reproduction initially issues 40 redundant native identity
SELECTs for 20 getter pairs. It now issues none inside those getters, then one fresh
post-acquisition check. Expanded regression cases reject changed transaction,
database and principal identities and changed mutation evidence, and verify that
the acquisition owner is cleared on failure. Transaction replacement retains its
unknown rollback outcome; a mutation with confirmed rollback remains rejected.

The complete SQL Server indexing workflow passes with **2,555 reads, 3,979 driver
executes, three executemany calls, 20 commits and 100 connections** across the same
six stages. SQLite remains at **800 reads, 221 BEGINs, 20 commits and 100 connections**.
This is a small correction, not fulfillment of the remaining indexing budget.
The 75 focused transaction/authorization unit tests and 65 SQLite history/worker
tests pass. Three focused native observation, deferred-admission and indexing
contracts pass on each of PostgreSQL, Oracle, MySQL and SQL Server, with no skips.
The disposable native probe also checks that writes during acquisition cannot
release facts and are rolled back. Its production files match the final change;
the checked-in acquisition failure regression resides in the unit test module.

The native fixture source snapshot is
`/private/tmp/brane-signin-inputs-source-zcbqon_a` (6,885 verified source files).
Native logs are `/private/tmp/brane-writer-acquisition-{postgresql,oracle,mysql,sqlserver}.log`;
SQL Server's detailed results are in `/private/tmp/brane-sqlserver-windows-i_6cckuc`.
Database `brane_t_59808cc68222` and its two fixture logins were removed. Each local
runner removed its disposable database container. No live Core instance changed.
The larger remaining cost is repeated application validation phases; native
getter ownership alone cannot remove their separate reads and transactions.

Focused commands and outcomes for this slice:

```text
.venv/bin/python -B -m unittest tests.unit.substrate.storage.native.test_sqlserver_transactions tests.unit.substrate.storage.authorization.test_phase
# 75 passed
BRANESPACE_RELEVANCE_PLUGIN_ROOT=/private/tmp/brane-planner-inputs-plugins .venv/bin/python -B -m unittest tests.integration.substrate.restore.native.test_history.SQLiteStorageHistoryTests tests.integration.relevance.runtime.test_selected_worker.SQLiteSelectedWorkerTests
# 65 passed; temporary native acquisition-mutation probe included
.venv/bin/python -B /private/tmp/brane-operation-inputs-full-meter.py /Users/ivansivak/dev/projects/branespace writer_acquisition indexing
# Six complete stages; one synthetic embedding, durable promotion, then idle
.venv/bin/ruff check branespace/data_layer/common/transactions/phase/__init__.py tests/unit/substrate/storage/native/test_sqlserver_transactions.py
.venv/bin/ruff format --check branespace/data_layer/common/transactions/phase/__init__.py tests/unit/substrate/storage/native/test_sqlserver_transactions.py
# Both passed
.venv/bin/python -B -m tools.repository.architecture_guard --check
# Passed; 7,421 source files; 517 existing soft warnings
git diff --check -- branespace/data_layer/common/transactions/phase/__init__.py tests/unit/substrate/storage/native/test_sqlserver_transactions.py docs/design/performance/persistence-audit.md
# Passed
```

Each local native runner uses `/private/tmp/brane-binding-inputs-<engine>-launch.py`
with `history.test_current_observation_phase_owns_reads_and_acknowledges_only_owner_writes`,
`history.test_deferred_storage_owner_releases_only_admitted_phase_participants`, and
`test_coordination_writes_own_inputs_without_a_legacy_session`. The SQL Server
launcher `/private/tmp/brane-planner-inputs-sqlserver-launch.py` dispatches those
same three cases through its bounded watcher. Each reports three passes and zero
skips. No exhaustive suite, live-user workflow or release qualification was run.

## Native OAuth query-shape recheck — 2026-10-30 R&D continuation

Checkpoint 54 returns to the native OAuth gap rather than treating the latest
indexing totals as refresh evidence. No production source changed in this slice.
The captured source contains 6,885 verified source files. A fresh SQLite trace,
installed before fixture setup and covering retained connections, confirms three
public rotations at **23 WITH reads and five commits each**. Its first temporary
probe accidentally allowed the existing test tracer to replace its observer; that
zero-count probe failed and was corrected before recording these results.

The unchanged MySQL confidential contract passes its three successive rotations
and revocation-during-client-secret-read case. Each successful rotation uses
**175 SELECT/WITH reads, 380 native command dispatches and five commits**; measured
production intervals are **2.105, 2.308 and 2.524 seconds**, excluding the separately
counted synthetic transport's durable-history audit. SQL Server's same three
rotations and revocation scenario pass with **156 SELECT/WITH reads, 284 driver
executes and five commits** per successful rotation. The revocation recovery is
counted separately, not as a fourth successful rotation. These counts confirm the
remaining gap; they are not new reductions. PostgreSQL and Oracle were not rerun
in this source-unchanged slice.

Both native readers currently acquire one logical closed phase through **four
data statements**: three bounded ceremony stages and one statement for the other
participants. Therefore 25 acquisitions contribute 100 data statements. MySQL's
remaining 75 SELECTs and SQL Server's remaining 56 SELECTs are outside that data
acquisition. Reducing application callbacks and simplifying the adapter query
plan are separate remaining work; a physical SQL count is not a count of user
records or returned data bytes.

A disposable MySQL alternative executes the combined participant query directly.
The representative query is **42,685 bytes, 244 SELECT branches, 82 joins and 79
unions**. Disabling derived-table merging alone returns the same multiset of 107
typed rows in 3.034 seconds. Also limiting optimizer search depth to one returns
that same multiset in 0.117/0.077/0.068 seconds; another fixed comparison records
0.139/0.082/0.071 seconds, with no ignored-hint warnings. The staged comparison
is 0.049 seconds. A forced-join-order variation instead loses its connection;
that failed variation is retained and was not adopted. An owner-union variation
was prepared but not reached after that failure, so it has no measured result.
The per-statement mechanisms are described in MySQL's official
[optimizer-hint documentation](https://dev.mysql.com/doc/refman/8.4/en/optimizer-hints.html)
and [plan-search documentation](https://dev.mysql.com/doc/refman/8.4/en/controlling-query-plan-evaluation.html).

The complete candidate rehearsal is decisive: its first two confidential
rotations reach ready at **100 SELECT/WITH reads, 305 native dispatches and five
commits**, taking 3.398 and 3.602 seconds. During the third, the disposable MySQL
container is OOM-killed at its unchanged **4 GiB** cap; the revocation test cannot
then start. The unchanged implementation passes the same cases under that cap
without an OOM kill. The candidate is rejected and remains only in temporary
experiment code. This is not evidence that a normal Branespace action fetches
4 GiB, nor a general MySQL leak diagnosis; this experiment did not attribute
server allocations to individual internal subsystems. Its larger generated query
fails both the complete workflow and the intended cost improvement.

The unchanged four-statement implementation also passes **12 successive
confidential renewals** under the same 4 GiB cap. Each uses 175 reads, 380 native
commands and five commits. Measured production intervals increase from 2.117 to
3.316 seconds, excluding the synthetic history audit. Container memory readings
increase from 1.655 to 2.270 GiB; their growth slows, but this short run does not
establish a plateau or diagnose a leak. The memory observations include engine
caches and fixture work; they are not returned result-set sizes.

The user explicitly accepts several bounded SQL statements in place of this
expanded query. Keep the existing four-statement acquisition and stop the
single-query optimizer experiments. The next work targets repeated shared
validation phases and native ownership checks across adapters. A new membership
schema remains an unimplemented idea, not the next required MySQL task. No
larger memory allowance, new cache, weakened check or persistence contract was
introduced. The 12-renewal result is preserved in
`/private/tmp/brane-oauth-current-repeated-mysql-measurements.json`.

The restored admin SSH connection completed SQL Server verification. Database
`brane_t_3c75b9b54b96` and its two matching fixture logins were removed. Earlier
SSH resets happened before provisioning, with absence of the fixture file checked
through `winvm-user`. Every MySQL probe container was removed by its runner. No
live Core home, real OAuth server or credential, plugin artifact, compatibility
lock or release evidence was changed. This is focused R&D, not qualification or
completion of the overall 99.5% goal.

## Native acquisition shares its existing read owner — 2026-10-30 R&D continuation

Checkpoint 53 reproduces another repeated-guard boundary: twenty pairs of pure
getter entries inside native input acquisition issued forty SQL Server
transaction-state queries, despite the enclosing owner having just checked that
snapshot. The common native observation routine now lends only its live read
ownership during acquisition. Admission/history and record reuse remain
unavailable until the acquired observation is validated. The temporary owner is
closed and cleared on success and failure; ordinary snapshots and writer
authority checks keep their existing behavior.

The regression now performs zero native queries for those twenty getter pairs.
Fresh native confirmation still follows acquisition before the body receives
its facts. Transaction replacement, changed database or user identity, mutation
counter changes and a replaced local owner all prevent release. Phase/callback
checks, independent committed admission confirmation and native cleanup remain
in place. The implementation changes one shared data-layer module; there is no
new adapter-specific path, grant cache, database schema or public contract.

The complete indexing workflow performs one synthetic embedding, durable
promotion and idle. SQL Server falls **2,653 → 2,574 SELECT/WITH statements** and
**4,077 → 3,998 driver execute calls**. The entire reduction is attributable to
`_native_read_state` during acquisition (**653 → 574** calls); data-read sites
are unchanged. SQLite is remeasured at **800 reads, 221 transactions and 20
commits**. Both engines open 100 connections; SQL Server retains 20 commits and
three executemany calls. These instrumented statements are not physical round
trips or production latency measurements. The overall budget remains unmet.

Verification: **140 local backend tests**, **12 native executions**, and **73 UI
interaction tests** pass. The backend commands run
`tests.unit.substrate.storage.native.test_sqlserver_transactions` and
`tests.unit.substrate.storage.authorization.test_phase` (75), then
`tests.integration.substrate.restore.native.test_history.SQLiteStorageHistoryTests`
and `tests.integration.relevance.runtime.test_selected_worker.SQLiteSelectedWorkerTests`
(65). PostgreSQL, Oracle, MySQL and SQL Server each run the observation ownership,
deferred-admission and normal indexing contracts, with no skips. The native test
bodies take 23–133 seconds. Existing OAuth sharing and queue polling behavior is
rechecked with `vitest run --environment jsdom` for
`oauthConnectionClient.test.ts`, `OAuthConnectionSetup.interaction.test.tsx` and
`queue/controller.test.ts`; no Shell code changed in this checkpoint.

Ruff lint/format, scoped whitespace and the architecture guard pass. The latter
reports 517 warnings: the expanded SQL Server unit-test module is 802 lines,
adding one soft 800-line warning while remaining within the 1,000-line limit.
Inventory validation collects 24,150 unique test IDs in 1,891 modules; it does
not execute that inventory. No repository file, dependency or exception was
added. No exhaustive suite, release qualification, repin or release build ran.

R&D logs and measurements use `/private/tmp/brane-acquisition-owner-*` and
`/private/tmp/brane-operation-inputs-full-indexing-acquisition_owner.json`.
The native capture is `brane-signin-inputs-source-a_o7e36v` (6,885 source files
and 36 inert plugin files verified). SQL Server evidence is in
`brane-sqlserver-windows-f6huj1dd`. Admin SSH reset before cleanup; the bounded
follow-up verified removal of database `brane_t_b7fe46e7d8d7` and its fixture
logins/private credentials. All disposable Docker databases were also removed.
No live home, Core process, profile, grant, real OAuth service or model changed.

## Cold binding inputs share one observation — 2026-10-30 R&D continuation

Checkpoint 52 consolidates the cold planner's adjacent host dependency and exact
embedding-grant reads. Provider metadata still executes outside storage. The
owner subsequently acquires binding dependencies and the grant in one snapshot,
then publishes retained metadata only after successful snapshot confirmation.
Retention is scoped to one maintenance attempt; permissions are not retained.
A failed permission read, failed snapshot confirmation or changed dependency
cannot warm or replace that attempt's binding. Hot planning keeps its existing
fresh observation. No adapter implementation, schema or authority rule changed.

The complete synthetic indexing workflow still embeds once, promotes durably and
returns idle. SQLite falls **815 → 800 reads** and **231 → 221 transactions**:
ten storage-admission reads and five identity reads disappear. SQL Server falls
**2,733 → 2,653 reads** and **4,222 → 4,077 driver execute calls**. Its eighty-read
reduction comprises the same fifteen host reads and sixty-five native snapshot,
transaction-state and eligibility reads associated with the removed observations.
The exact grant-read count, twenty commits, one hundred opened connections and
SQL Server's three executemany calls are unchanged. Setup is excluded; retained
SQLite handles are traced from creation. These are instrumented counts, not
physical round trips or production latency measurements.

Verification covers **121 unique local tests**: fifteen binding-context tests,
twenty-five selected-planner tests, and eighty-one selected-worker, compatibility,
embedding-boundary and import-boundary cases. The mixed initial run exposed an
outdated synthetic phase owner and a new fault-test helper argument mismatch;
both fixtures were corrected. The twenty-five planner cases passed in that run,
the complete fifteen-case context module then passed, and the separate eighty-one
case command passed. Four native executions of the cold-plan snapshot contract
pass on PostgreSQL, Oracle, MySQL and SQL Server, with no skips. SQL Server also
passes the complete indexing workflow on the same captured source.

Ruff lint/format, scoped whitespace and the architecture guard pass; the latter
reports 516 unchanged legacy warnings. Inventory validation counts 24,147 tests
in 1,891 modules, not execution of that inventory. The four changed Python files
remain below 1,000 lines; no repository entry, dependency or exception was added.
No exhaustive suite, release qualification, repin or artifact construction ran.

R&D evidence uses `/private/tmp/brane-binding-inputs-*` and
`/private/tmp/brane-operation-inputs-full-indexing-binding_inputs.json`.
The native capture is `brane-signin-inputs-source-slyqb67o` (6,885 source files
and 36 inert plugin files verified). SQL Server results are in
`brane-sqlserver-windows-6ih5gjs3` and `brane-sqlserver-windows-mmiteqxk`.
Disposable databases `brane_t_8981c2103ceb` and `brane_t_d6c3b58bc63b`, their
fixture logins/private credentials and all disposable Docker fixtures were
removed. No live home, Core process, profile, grant, OAuth server or model changed.
The shared and native read budgets and wider audit remain open.

## Writer getter ownership and shared verification — 2026-10-30 R&D continuation

Checkpoint 51 reproduces an adapter amplification defect separately from shared
application work: twenty getter entries inside an admitted SQL Server writer
performed forty native transaction-identity queries. Those getters now consume
the existing phase's exact manager, connection, scope and thread checks through
the shared observation helper. The repeated-getter scenario performs zero extra
native queries. Generic `require_active`, repository writes, callback checkpoints
and phase exit retain their native checks. No record value is retained across
writes or phases. Ordinary read snapshots and their failure retirement are
unchanged. Transaction replacement is still rejected before releasing the phase
result; foreign connections cannot join the owner.

The complete indexing rehearsal still embeds once, promotes durably and returns
idle. SQL Server reads fall **2,826 → 2,733**, all 93 removed statements belonging
to `require_active`; driver execute calls fall **4,315 → 4,222**. Its three
executemany calls, 20 commits and 100 opened connections are unchanged. SQLite's
complete trace remains **815 reads, 231 transactions, 20 commits**. These are
instrumented statement counts, not physical round trips or production timings.

Verification: **137 local tests and 12 native executions pass, with no native
skips**. Local commands ran `tests.unit.substrate.storage.native.test_sqlserver_transactions`
and `tests.unit.substrate.storage.authorization.test_phase` (72), then
`tests.integration.substrate.restore.native.test_history.SQLiteStorageHistoryTests`
and `tests.integration.relevance.runtime.test_selected_worker.SQLiteSelectedWorkerTests`
(65). Each native engine ran the same normal indexing workflow, observed-phase
ownership and raw-DML/savepoint-rollback contract. The server test bodies took
23–133 seconds; independent local database fixtures ran concurrently. Ruff lint,
format and scoped whitespace checks pass. Changed source files remain below
1,000 lines; no directory entry, test identity, dependency or exception was added.
No exhaustive suite, qualification, repin or release artifact was run.

R&D logs and complete measurements use `/private/tmp/brane-writer-read-owner-*`;
the SQL Server result is under `/private/tmp/brane-sqlserver-windows-88bmd_ns`.
The captured native source is `brane-signin-inputs-source-njfcguzi` (6,885 source
files and 36 inert plugin files verified). Disposable Docker fixtures and SQL
Server database `brane_t_24fe970005e8`, fixture logins and private credentials
were removed. No live home, Core, profile or provider effect changed.

The work should be organized by shared operation, with one acquisition owner and
one cross-adapter contract, rather than separate business-logic implementations
for each database. The current SQLite trace attributes 233 reads to admission,
114 to identity and 85 to current permission facts: 432 of 815 reads. That is the
next shared consolidation target. Native state-check overhead is measured
separately so it does not obscure common application repetition. This slice
removes one demonstrated duplication; it does not close the overall budget or
wider system audit.

## Shared coordination inputs and terminal writes — 2026-10-30 R&D continuation

Checkpoint 50 consolidates adjacent host-owned work without changing provider
execution, authority, canonical event identities or uncertain-outcome handling.
The operation owner passes its selected session to Job custody. Promotion,
ordinary invalidation, terminal provider-proof invalidation and receipt-driven
invalidation now persist their coordination and terminal Job facts together.
Standalone Job terminalization remains available for older partial states.
No source materialization, provider callback or model call enters those writers.

The ordinary attempt acquires its Job, current maintenance grant and prior
operational-failure revision in one snapshot. If the optional failure lookup
throws, the entire snapshot closes and required inputs are read once more in a
new observation without that lookup. This is a bounded, read-only fallback before
acquisition or dispatch. It never retries a mutation, preserves reporting failure
as absence of resolution proof, and cannot reuse the first snapshot's permission.
A revocation between failed lookup and fallback prevents embedding.

| Complete synthetic indexing workflow | Before | After |
| --- | ---: | ---: |
| SQLite SELECT/WITH statements | 830 | 815 |
| SQLite transaction openings | 241 | 231 |
| SQLite commits | 21 | 20 |
| SQL Server SELECT/WITH statements | 2,913 | 2,826 |
| SQL Server driver execute calls | 4,463 | 4,315 |
| SQL Server executemany calls | 3 | 3 |
| Connections opened, each measured engine | 102 | 100 |

These measurements cover reconciliation through one synthetic embedding, durable
promotion and idle. Setup is outside the interval; all retained SQLite handles
are traced from creation. They are statement/driver counts, not physical network
round trips or a production latency claim. PostgreSQL, Oracle and MySQL passed
the workflow and failure contract; their full statement counts were not measured
in this slice.

Verification: 164 focused local tests and five native executions passed, with no
native skips. The shared native failure scenario ran once each on PostgreSQL,
Oracle, MySQL and SQL Server. It covers failed invalidation, optional reporting
failure, rollback after the terminal Job write, and a lost acknowledgement after
the combined promotion/Job commit. SQL Server also ran the unchanged normal
whole-workflow scenario for the count comparison. Local tests separately prove
that the reporting fallback closes its first phase and reacquires revoked grants.
The regression pass exposed an older synthetic state-machine fixture whose
override had not accepted the already-existing `storage` keyword; its signature
now matches the production method. Its authority bypass remains test-only.

The reviewed failure paths preserve atomic rollback, exact promotion, fresh
permissions and no second embedding after uncertain acknowledgement. Existing
recovery, operational-status and completion-notification tests pass. Lint,
formatting and scoped whitespace checks pass. Test-ID collection validates
24,145 tests in 1,891 modules; it does not run that inventory. Architecture guard
passes with 7,421 source files, 1,344 Git-owned directories, 976 legacy Python
packages and the same 516 warnings; no exception or limit was added.

All disposable containers were removed. SQL Server databases
`brane_t_256a00574404` and `brane_t_462844dabda8`, their fixture logins and private
credentials were removed. No live Core, home, permission, plugin or model changed.
Native tests used the hash-verified `brane-signin-inputs-source-2pmbk3ll` capture
(6,885 source files, 36 inert plugin fixture files).

The remaining SQL Server trace attributes 688 reads to `_native_read_state`,
340 to `in_transaction` and 259 to `require_active`. Each observed read starts
and ends a native snapshot and also brackets acquisition and participant work.
The next useful investigation is which adjacent checks can consume one exact
owner witness, while still checking transaction replacement, identity changes,
callback mutation and uncertain outcomes. It must cover all native adapters and
retain fresh authority checks. This checkpoint does not satisfy the native OAuth
budget, the indexing budget, the wider request audit or the overall goal.

## Connection lifetime within a maintenance attempt — 2026-10-30 R&D continuation

A diagnostic of exact grant reads found only five duplicates in identical read
snapshots across the rehearsal including setup. A grant cache would therefore
address little of the remaining work. The dominant repetition is acquisition of
new phases and transports, not repeated getters within an existing snapshot.

`RelevanceProjectionStorage` now has an explicit scope for one maintenance
attempt. It lazily retains separate read and write transports; each use still
opens a new admitted transaction/snapshot, reacquires current history and facts,
performs independent confirmation, and finishes that transaction before returning.
No grant, projection value or snapshot crosses phases. The production resolver
and maintenance owner use this scope; ordinary callers retain their previous
connection lifetime. No database-specific application workflow was added.

A failed phase removes and closes its transport before another phase can acquire
one. An uncertain commit still raises its original uncertainty and is not replayed.
Nested scopes, a currently borrowed owner, another thread, and a copied context
after scope expiry cannot borrow that owner. All retained transports close at
scope exit, including exceptional exits. The scope permits idle connections
between phases, never a transaction across provider or network work.

The full synthetic indexing workflow still embeds once, durably promotes its
job and returns idle. Both measured engines open **102 connections instead of
214**, while transactions (241) and commits (21) are unchanged. SQLite reads
remain 830. SQL Server reads fall **3,137 → 2,913**, and execute calls fall
**4,799 → 4,463**, plus three unchanged executemany calls. Per-callsite comparison
attributes every removed read to `open_connection`: 112 avoided openings remove
224 setup SELECTs. No other read site decreases. This does not solve the shared
830-read path or establish production latency improvement.

Verification: **103 focused local tests and 24 native tests pass**. The native
batch runs the complete workflow and five common lifetime/failure cases on each
of PostgreSQL, Oracle, MySQL and SQL Server with no skips. Those cases cover fresh
reads after writes, failed-read disposal, nested/thread/context isolation, cleanup
on failure and a simulated lost commit response without replay. The local worker
suite additionally exercises revocation, dispatch without a writer and recovery.
All engines used capture `6uqyt8x3` (6,885 Core files and 36 inert plugin files).
The shared source was not changed to accommodate any individual engine.

The challenge pass reviewed active-borrow reentrancy, cross-thread/context reuse,
failed acquisition and release, uncertain commits, retained session handles and
whether an authorization result could survive a phase. Scoped Ruff/format,
whitespace and architecture checks pass (516 warnings, no new exception).
Inventory collection validates 24,137 tests across 1,891 modules; it is not a full
suite execution. All disposable containers and SQL Server fixture database/logins
were removed. No live Core, home, profile, credential, plugin or model changed.
This remains R&D; shared validation-phase reduction, the native OAuth budget and
the broader system audit are unfinished.

## Shared embedding parent reads and event commands — 2026-10-30 R&D continuation

The indexing host's parent-operation check and the child's exact model grant
now consume one current, coherent read. The worker supplies the acquisition
directly; no provider callback runs inside it. It does not cache a permission
result across callbacks or effects. Arbitrary host callbacks retain their
separate before/after validation, and metadata resolution, dispatch bookkeeping
and the actual provider call run after the shared snapshot closes.

Embedding started/terminal facts and optional traces now use the existing
selected phase owner. A common event command validates and detaches its inputs,
checks its exact transaction scope, then acknowledges only its own successful
append. All five event stores use that implementation; their ordinary append
behavior remains unchanged for existing composed commands. A committed event
still requires a separate exact readback. Failed readback or cleanup after commit
remains uncertain and is not retried. Prior unowned writes, payload callbacks
that mutate storage, caught partial appends and retired scopes are rejected.

An earlier experiment merely shared route validation's snapshot. It did not
reduce reads and opened eight additional connections, so it was discarded.
The retained change removes duplicate acquisitions and legacy event admission
reads. The complete synthetic workflow still embeds once, durably promotes the
job and returns idle:

| Counter | SQLite before → after | SQL Server before → after |
| --- | --- | --- |
| SELECT/WITH statements | 893 → 830 | 3,457 → 3,137 |
| Transactions | 258 → 241 | 258 → 241 |
| Commits | 21 → 21 | 21 → 21 |
| Connection openings | 225 → 214 | 225 → 214 |

SQL Server driver execute calls fall 5,219 → 4,799; three executemany calls
remain. Its 241 transactions include 133 standalone BEGINs and 108 BEGINs inside
fixed confirmation-control batches. These are measured statement/driver counts,
not a claim about physical page reads or production latency. PostgreSQL, Oracle
and MySQL execute the same shared scenarios; their complete read counts were not
remeasured in this slice. No database-specific business workflow was added.

Verification: 155 focused local regressions and three SQLite worker checks pass.
The six shared native cases pass on each of PostgreSQL, Oracle, MySQL and SQL
Server (24 passes, no skips), using capture `xpb2mtu6` with 6,885 Core files and
36 inert plugin files. SQL Server's initial batch reused a database across three
worker scenarios; two correctly rejected existing fixture settings before their
assertions ran. Each passes when rerun in a fresh disposable database. The four
other cases were not rerun, and production code did not change. This harness
isolation failure and the successful reruns remain in the evidence packet.

The challenge pass covers revocation before acquisition, parent-read release
failure, no writer held at dispatch, mutation during payload conversion, caught
partial writes, retired scopes and uncertain event readback/cleanup. The event
fault fixture now intercepts the new phase path, preserving its original failure
assertions. Scoped Ruff/format, whitespace and architecture checks pass (516
warnings, no new exception). Inventory validation counts 24,112 tests in 1,891
modules; it does not execute that entire inventory. Disposable native containers,
SQL Server databases and fixture logins were removed. No live Core, home,
profile, plugin, credential or model was changed. Exhaustive suites and release
qualification were not run.

The next shared costs remain visible: SQLite still performs 243 admission reads,
119 identity reads, 85 exact-grant reads and 58 projection reads. SQL Server
additionally repeats native transaction-state checks. The remaining work is to
consolidate phase ownership and remove unjustified native guards, with fresh
checks at real mutation/effect boundaries. This is not completion of the 99.5%
target, the native OAuth budget or the broader system audit.

## Fixed current-admission confirmation owners — 2026-10-30 R&D continuation

Call-level attribution found 110 fixed admission confirmations wrapped in
550 SQL Server SELECTs for generic transaction-state guards. These confirmations
execute only adapter-owned SQL and decoding. They never yield their transport or
accept an application callback, but previously used the generic callback-capable
snapshot machinery.

The admitted phase now restricts its confirmation reader before first use.
Oracle, MySQL and SQL Server reuse their existing private snapshot controls for
this closed operation. A previously used, exposed, OAuth-restricted or closed
reader cannot acquire this mode. Its ordinary read and callback interfaces remain
disabled. The fixed query and decoder are unchanged; each call reads fresh
storage witnesses, checks the captured store/revision/history and cursor, and
releases its observation only after acknowledged cleanup. Failure discards the
transport without retrying. Generic callbacks and writers retain their native
identity and mutation guards. No schema, authority lifetime, driver or kernel
contract changed, and no facts are cached across observations.

The private snapshot controls were extracted from their OAuth-specific modules;
their function ASTs are identical to the previous implementation. SQL Server's
idle/state assertions remain inside the acknowledged BEGIN/ROLLBACK commands.
Thus the count reduction removes standalone round trips, not every internal
database state check. The independent driver counter includes those commands.

The same complete synthetic indexing workflow still embeds once, promotes its
durable job and returns idle. SQLite remains at **893 reads**. SQL Server falls
**4,007 → 3,457 reads**, exactly the 550 identified guard queries, and driver
executions fall **5,879 → 5,219**. Transactions (258), commits (21) and connection
openings (225) are unchanged. The statement-template meter reports only 148
standalone BEGIN statements on SQL Server; the other 110 BEGINs are inside the
fixed control batches and must still be counted as transactions. This slice
corrects native overhead; it does not consolidate the remaining application
phases or complete the 99.5% performance goal.

Verification: **111 local tests and 28 native tests passed**. The local run also
skipped 23 native cases without their database configuration; the separate native
batch ran the same seven scenarios on each of PostgreSQL, Oracle, MySQL and
SQL Server with no skips. They cover the whole indexing workflow, owned writes,
fresh admission across unrelated/runtime changes, committed revocation,
substituted participants and confirmation failure. Native test execution took
21, 96, 70 and 181 seconds respectively, excluding provisioning and transfer.
All used capture `8_b2t5dg` (6,884 Core files and 36 inert plugin files). A later
unit regression checks disposal after failed reader restriction; production code
did not change after the capture.

The challenge pass checked the inability to reuse an exposed transport, crossing
reader modes, repeated-read freshness, cleanup failure, and withholding results
before cleanup. The added restriction-failure test verifies that a reader is
closed without entering a phase or retaining it. Scoped lint/format and structural
checks pass. The structural check reports 516 warnings; a test import expansion
crossed the existing 800-line warning threshold (801 lines), below the 1,000-line
limit. No exception was added. Inventory validation counts 24,104 tests in 1,891
modules; this is collection, not execution of the entire inventory.

All disposable containers were removed, as were SQL Server database
`brane_t_dcf61753c322` and its two fixture logins. No live Core, home, credentials,
profile, plugin or model was changed. This is focused R&D evidence; the broader
shared-phase, native OAuth-budget, indexing and cross-system audit work remains
open.

## Shared embedding inputs and native read acquisition — 2026-10-30 R&D continuation

The embedding route's closed host validator now consumes the model-option read's
admitted storage history and runtime changes. Its publication lock is acquired
before the snapshot. Provider resolvers and the supplied host callback still run
after that snapshot and its independent confirmation have closed. The next phase
observes intervening runtime changes; no permission result or snapshot is retained
across callbacks. Generic callables keep the ordinary callback boundary.

All four native adapters already use the same observation-phase implementation.
That owner now supplies its just-verified read acquisition witness to the phase
constructor, eliminating a second adjacent query without an intervening callback.
Acquisition still compares before/after witnesses. Participant and exit checkpoints
still acquire fresh native evidence; direct constructors obtain their own initial
checkpoint. SQLite's local witness path remains unchanged.

The complete synthetic indexing workflow still embeds once, durably promotes and
returns idle. SQLite reads fall **909 → 893**, SQL Server reads **4,212 → 4,007**,
and SQL Server driver executions **6,132 → 5,879**. Both reduce transaction starts
**274 → 258**, retain 21 commits, and still open 225 connections. SQLite approximate
VM steps fall **1,980,600 → 1,951,300**. These are modest reductions, not completion
of the 99.5% target or evidence of production latency. SQL Server still spends
1,132 reads on native snapshot state, 609 on transaction presence, 450 on connection
initialization and 317 on active-writer checks. Complete operation ownership and
the number of separate read phases remain the principal unfinished work.

Verification: **132 local tests and 24 native tests passed, no skips**. The same
six native scenarios cover complete indexing, read/write ownership, committed
revocation at confirmation, next-phase changes, substituted participants and
confirmation failure. PostgreSQL, Oracle, MySQL and SQL Server executions took
34, 123, 104 and 172 seconds respectively, excluding provisioning and transfer.
They used the same 6,881-file captured source (`nw6gn_qo`) and 36 inert plugin files.
All disposable containers and SQL Server database `brane_t_773b8fc7a195` and its
two fixture logins were removed. MySQL passed under the existing 4 GiB cap without
an OOM kill. Later formatting of the phase and its unit test preserves their exact
Python AST; the inventory and audit updates do not change the tested behavior.

The challenge pass checked publication substitution, resolver changes during the
callback, confirmation failure, snapshot lifetime, mutation at acquisition/exit,
and preservation of direct-constructor checks. Scoped Ruff, formatting and the
embedding boundary checks pass. The structural check passes with 515 existing
warnings and no new exception. The separately validated inventory is 24,091 tests
in 1,891 modules; that inventory was not executed as a full suite. This remains
disposable R&D. No live Core, home, sign-in, profile, plugin or model was changed.

## Bounded runtime and exact grant reads on all adapters — 2026-10-30 R&D continuation

Standalone preparation readers now acquire the existing current admission,
schema witness and event head together, instead of replaying admission history.
Their scoped change suffix, cursor mismatch/reset rules, immutable phase sharing,
writer visibility and connection failure/replacement handling remain intact.
Exact scoped-grant readers fetch the projection and its latest canonical revision
in one relational read. The query preserves both missing-side mismatches, full
key comparison, native collision validation, revocation and regrant ordering.
No new schema, grant, authority lifetime or cross-transaction fact cache was added.

The same seven scenarios pass on PostgreSQL, Oracle, MySQL and SQL Server, from
one 6,880-file captured source (`hs59bdp7`) and 36 inert plugin files. They cover
the complete synthetic indexing lifecycle, changed runtime/cursor history, long
Unicode grant keys, case distinctions, revoke/regrant, missing canonical or
projection facts, wrong sources, substituted owners and failed confirmation.
Native test execution took 22, 99, 76 and 175 seconds respectively, excluding
provisioning and transfers. All disposable databases, logins and containers were
removed. MySQL passed under the existing 4 GiB cap without an OOM kill.

Matched whole-workflow counters give SQLite **1,207 → 909** reads and SQL Server
**4,888 → 4,212** reads; SQL Server driver executions fall **6,808 → 6,132**.
The scenarios still make one synthetic embedding, durably promote and return idle.
Transaction starts (274), commits (21) and connection openings (225) are unchanged.
SQLite approximate VM steps rise from 1,938,700 to 1,980,600; fewer statements do
not establish less engine work or a latency improvement. SQL Server still spends
1,289 reads on native snapshot state, 641 on transaction presence, 450 on
connection initialization and 317 on active-writer checks. Sharing complete
operation ownership remains the next structural correction, rather than a
separate business-logic rewrite for each adapter.

Verification: 116 unique local cases and 28 native cases pass without skips.
Two preexisting storage fixture failures were reproduced on checkpoint-44 source:
the synthetic schema projection did not follow each admission, and malformed
history was placed at the admission head instead of within history. Their fixtures
now represent the intended states. A preexisting mounted-currentness mock and
the event-only fixture's replaced admission seam were also updated; their original
assertions pass. Failure evidence is retained. The first SQL Server launch rejected
an incomplete source transfer before tests; its fixture was removed before the
verified transfer was tested. Later local fixture-only changes do not alter the
captured native implementation.

Scoped Ruff, formatting, whitespace and architecture checks pass (515 existing
warnings, no new exceptions). The separately validated inventory contains 24,086
tests in 1,891 modules; this is not execution of that full inventory. The adversarial
review checked missing-side joins, exact native keys, mutation visibility and
retained connection failure boundaries. This remains focused R&D, not release
qualification or completion of the native budget, image indexing, signal-driven
scheduling or wider audit. No live Core, home, profile, sign-in or model was changed.

## Shared Job commands, model inputs and corrected tracing — 2026-10-29 R&D continuation

This batch changes complete shared operations before one native adapter pass.
The selected session exposes one common data-layer Job command implementation;
the kernel's existing RuntimeService still owns Job rules. Creation, acquisition,
invalidation and terminalization keep the Job projection, canonical event and
indexing coordination under one admitted writer. Only successful fixed commands
acknowledge their own writes. Prior unowned mutations, caught partial failures,
foreign scopes and unknown outcomes are not accepted by a later command.
Acquisition retains safe deferral only when the adapter proves work never started.

Model-option currentness now supplies its storage history and dependency-scoped
runtime facts from the same owned read. All five preparation readers reuse that
read's admitted history and event head; writers and standalone readers retain
fresh queries. A closed host publication check can use those inputs; generic
revalidation callbacks and provider resolvers still run outside the snapshot.
The publication frontier is locked before snapshot acquisition so concurrent
checks cannot reverse its order. No permission result or SQL snapshot survives
its operation, and no new durable record, schema or authority was introduced.

The trace audit found a measurement defect: the previous SQLite probe installed
callbacks only while each action ran. Connections opened before an action could
be unobserved, while retained connections could keep a callback writing into an
earlier action's counter after its report was serialized. The replacement installs
one dynamic observer before setup and switches the active counter per action.
A control checks both preexisting and retained handles in successive intervals.
The checked-in OAuth budget counter has the same regression coverage. The prior
1,015 and interim 931 SQLite totals were incomplete; their corrected values are
1,351 and 1,207. Neither is an acceptable final indexing budget.

Matched disposable workflows on checkpoint-43 source `j763fa1c` and current
source `116d26ee` give:

| Observation | Before | After |
| --- | ---: | ---: |
| Complete SQLite indexing, SELECT/WITH | 1,351 | 1,207 |
| Complete SQL Server indexing, SELECT/WITH | 5,460 | 4,888 |
| SQL Server `Cursor.execute` calls | 7,422 | 6,808 |
| SQLite indexing transaction starts | 290 | 274 |
| SQLite indexing commits | 21 | 21 |
| SQLite connections opened during indexing | 219 | 225 |
| One mounted model currentness check, SQLite reads | 8 | 2 |

Both indexing workflows execute one synthetic embedding, durably promote the
generation and return idle. The common changes reduce SQLite reads by 10.66%
and SQL Server reads by 10.48%. SQLite approximate VM work moves from 1,980,600
to 1,938,700 steps. The added six connection openings are independent confirmation
transports for the new Job owners and remain a cost to address. Instrumented
timing is not a controlled latency result; these counts are not exact network
round-trip measurements. SQL Server still performs 1,415 native snapshot-state,
641 transaction-presence and 317 active-writer reads, among other adapter work.
Common repository counts agree, including 121 identity group reads and 88 exact
grant reads. Native protocol amplification and repeated application ownership
remain separate unfinished defects.

Verification covers 195 unique local cases and the same seven cases on each of
PostgreSQL, Oracle, MySQL and SQL Server: 223 focused cases, without skips.
Native cases include the complete indexing lifecycle, atomic Job/event writes,
caught partial failures, prior unowned writes, retired scopes, caller mapping
side effects, invalidation between phases, substituted participants/history and
failed independent confirmation. Local cases additionally cover concurrent model
checks, provider callbacks outside snapshots, actual revocation, contention,
unknown commits and fixed refresh budgets. Two fixture errors were corrected:
the lost-acknowledgement wrapper now forwards the writer's admission option,
and a foreign-history fixture now constructs a valid history for another store.
Failure evidence is retained; production failure rules were not weakened.

The separate full-lifetime OAuth cross-check confirms 23 production reads and
five commits in each of three rotations; the fake transport's explicit history
audit remains separately counted at 17, 24 and 31 reads. Native checks used one
6,880-file captured source and 36 inert plugin files, verified before and after
execution. The later counter-only test change passes locally and does not alter
the native implementation. All disposable databases, fixture logins and containers
were removed. MySQL passed under the existing 4 GiB cap without an OOM kill.

Scoped Ruff, formatting, whitespace and architecture checks pass; the architecture
guard reports 515 existing warnings with no new exception. The inventory is
validated separately from execution. This is R&D evidence, not qualification or
completion. The next work is shared ownership of runtime/publication inputs and
nested indexing read phases, then native guard overhead. Image indexing,
signal-driven scheduling and the wider audit still remain open. No live Core,
home, profile, sign-in or actual model call was changed.

## Native getters share their read owner — 2026-10-29 R&D continuation

SQL Server and Oracle authority getters now join the exact active read observation
with a local ownership/lifetime check. PostgreSQL authority getters use that same
owner instead of repeating an isolation query. Ordinary snapshots, writers and
specialized closed phases retain their existing guards. Callback checkpoints,
phase exit and native snapshot exit still take fresh native observations; foreign
owners, transaction replacement and mutation evidence cannot certify a result.
No authority result is retained between operations.

The initial SQL Server regression reproduced **40 native queries for 20 getter
pairs** within one owned snapshot. The same getters now require zero additional
native queries, while two explicit checkpoint boundaries still issue two fresh
queries. Oracle has the same focused ownership and exit checks. Tests cover
foreign owners, changed native transactions and mutation counters, including the
counter behavior needed to detect rolled-back changes.

The full Windows SQL Server indexing workflow falls from **5,693 to 5,460
SELECT/WITH statements** and **7,655 to 7,422 observed Cursor.execute calls**.
Its three executemany calls, 21 commits, one synthetic embedding and successful
promotion are unchanged. SQLite remains **1,015 SELECT/WITH, 238 BEGINs and 21
commits**. These are statement counts, not exact physical network-round-trip
counts. The new SQL Server run includes caller attribution and takes 70.9545
instrumented seconds; no latency improvement is claimed.

The adapter difference remains material. SQL Server's trace contains 1,557 read
transaction/snapshot checks, 673 transaction-presence queries, 419 active-writer
checks, 153 mutation-counter queries, 438 connection-identity/table queries, and
266 privilege/change-tracking queries: **3,506 of its 5,460 reads**. Another 1,954
reads include ordinary records and storage/history work; they are not all
unavoidable business reads. The application still opens 219 connections in this
disposable unpooled SQL Server run. In contrast, SQLite performs several native
owner checks through local connection state. Both traces contain 127 identity-group
reads, 59 projection reads, 36 settings reads and 28 activation reads. Semantic
agreement therefore does not establish comparable implementation cost. Repeated
application scopes and adapter validation amplification both require correction.
The target reduction is not met on either engine.

Verification: **96 unique local tests and 12 native tests pass**, with no skips.
The first local run passed 95 tests and exposed an invalid synthetic digest in the
new shared test; that fixture was corrected and the case passed. The three common
native checks cover shared getter ownership, independently committed revocation,
and complete indexing on PostgreSQL, Oracle, MySQL and Windows SQL Server. A
separate SQLite workflow measurement also completes successfully. The implementation
bytes are identical to the hash-verified native capture. Scoped Ruff, formatting
(six full files and the new method in the existing shared fixture), whitespace and
architecture checks pass. Inventory validation counts 24,066 tests across 1,891
modules; it does not execute that inventory. The architecture guard reports 515
advisory warnings and no new structural exception.

All disposable database containers, Windows databases and fixture logins were
removed. No live home, profile, grant, Core process, OAuth server or model was
changed. This is R&D evidence, not release qualification or completion of the
wider performance audit. Generic Job custody, duplicate model-option storage
validation and the broader operation ownership work remain open.

## Coordination writers own their observations — 2026-10-29 R&D continuation

Each short maintenance coordination write now opens one admitted storage owner,
shares its history and private-identity inputs, and checks the current grant in
that writer. A fixed repository operation acknowledges only its own successful
writes. An earlier unowned change or a failed command remains detectable even
when a savepoint rolls back. The same repository boundary serves the existing
vector/journal operations and all five coordination adapters. Provider work runs
after the coordination writer closes; commit uncertainty remains recoverable
from durable receipts.

The former long-lived maintenance session is removed from ordinary dispatch,
receipt settlement, recovery and promotion. The generic Job custody writer still
uses its older session and is a remaining target. This slice introduces neither
cross-operation caching nor a new durable authority record.

The one-source/one-message SQLite workflow falls from **1,085 to 1,015
SELECT/WITH reads**, with **238 BEGINs** (previously 240) and **21 commits**
unchanged. The six phase read counts are 96, 487, 212, 83, 133 and 4. It performs
one synthetic embedding, promotes its durable index and settles idle. Its
1,921,900 approximate VM steps and 2.1538 instrumented seconds are diagnostic
observations, not a controlled latency benchmark. The reduction from the original
4,738 reads is **78.58%**; the approximately 99.5% target remains unmet.

A direct Windows SQL Server comparison of the same workflow finds **5,993 to
5,693 SELECT/WITH statements**, and **7,965 to 7,655 observed driver execute
calls**, with three executemany calls and 21 commits unchanged. These counts
include the native adapter's transaction and storage checks. They are not an
exact physical wire-round-trip measurement. Instrumented action time is 67.6879
versus 68.5546 seconds: **no latency improvement is claimed**. This confirms a
read reduction on the native path while exposing substantial remaining adapter
amplification; the SQLite percentage must not be presented as a native result.

Adversarial review identified and reproduced a SQLite contention regression in
the new observation writer. Pre-BEGIN contention now retains its safe deferral
classification. The focused test first failed with a generic retry, then passed
with database-busy deferral, no provider dispatch, no in-flight operation and a
successful later promotion. Queue exhaustion is covered separately. A failure
after admission cannot be relabeled as safe deferral, even if its exception uses
a busy code. Independent final confirmation, revoked-grant refusal, rolled-back
mutation detection and unknown-commit recovery remain enforced.

Verification: **132 unique local cases and 16 native cases passed**, with no
skips. The four common ownership, rollback, lost-acknowledgement and revocation
cases passed on PostgreSQL, Oracle, MySQL and Windows SQL Server. The successful
SQL Server baseline is additional measurement evidence, excluded from that pass
count. PostgreSQL, Oracle and MySQL ran before the SQLite-only contention fix;
hash comparison confirms their production implementation remained unchanged.
SQLite's final 56-case workflow/recovery pass and its 31 transaction cases cover
that correction. The other local runs contain 40 observation cases and five
record-indexing cases. The contention test appears in two runs and is counted
once.

Scoped Ruff, formatting, whitespace and architecture checks pass. The architecture
guard reports 7,415 source files, 1,344 Git-owned directories, 976 legacy Python
packages and 515 advisory warnings, with no new structural exception. Inventory
validation counts 24,053 tests in 1,891 modules; it does not run that inventory.
All disposable database containers, Windows databases and fixture logins were
removed. No live home, Core process, profile, real credential, OAuth server or
model was changed.

Code-location tracing of the separate lost-acknowledgement SQL Server scenario
records 1,906 native read-state checks, 720 transaction-presence reads and 484
writer-state reads among 6,125 SELECT/WITH statements. That is a different
scenario from the normal workflow above; its counts must not be combined with
those totals. It identifies native snapshot-owner checks as another major target
for shared observation ownership, alongside the common business-input path.

The final trace still contains 266 current-admission reads, 90 legacy
header/identity/history reads, 127 private-identity reads and 176 scoped-grant and
canonical-event reads. The next ownership targets are generic Job custody and
nested model-option currentness: the latter opens a permission observation
before calling a dependency check that opens another reader. Wider workflow
coverage, selective background scheduling, image-indexing defects and native
performance budgets remain open. This is focused R&D evidence, not completion of
the overall goal or release qualification.

## Maintenance operations share their inputs — 2026-10-29 R&D continuation

The maintenance attempt now acquires its coordination record, generic Job and
maintenance permission in one read observation. Job acquisition still checks the
current grant and Job state inside its writer. The optional operational-failure
reporter keeps an independent read: a reporting failure must not abort indexing
or poison the indexing transaction. Redundant grant reads immediately before an
already-authorized coordination writer have been removed.

Text-message batches now share one immutable observation for the grant, change
feed, conversation ownership and content. They perform a separate current grant
check before releasing material. This keeps concurrent permission revocation
observable while eliminating per-message authorization scopes. Images and plugin
record materialization retain their existing file and provider boundaries. Worker
dispatch likewise captures its inputs inside the current-plan observation, then
constructs its host context and dispatches. Actual embedding, selected-database
writes, result release and uncertain-outcome recovery retain their own checks.

Controlled reproductions show four input/reporting observations falling to two,
eight-message batch authorization observations falling from twelve to two, and
two complete worker-dispatch currentness checks becoming one. These are different
measurements from SQL statement counts. The final one-source/one-message Local
Vector workflow uses **1,085 SELECT/WITH reads**, down from **1,202**, with
**240 BEGINs** (previously 284) and **21 commits** unchanged. Its six phase read
counts are 96, 508, 233, 97, 147 and 4. It performs exactly one synthetic embedding,
promotes the durable index and settles idle. Approximately 1,927,900 SQLite VM
steps and 2.0358 instrumented seconds are diagnostic observations, not a controlled
latency benchmark. Reduction from the original 4,738 reads is approximately
**77.10%**, still well short of the approximately 99.5% target.

Verification: **80 local tests and 20 native tests passed**, with no skips in these
runs. The same five ownership and revocation cases ran on PostgreSQL, Oracle,
MySQL and Windows SQL Server. Local coverage additionally exercises incremental
indexing, message/record ownership loss, worker context revocation and recovery of
a lost worker response without re-embedding. Controlled before-source runs fail
the three duplicate-observation assertions. The release-revocation test changes
authority at independent read confirmation and proves that material is withheld.
This is focused conformance evidence, not native physical-round-trip measurement
or release qualification.

Ruff, scoped whitespace checks and the architecture guard pass. The guard reports
515 advisory warnings; the shared worker test file crossed the advisory 800-line
threshold and remains below the 1,000-line source limit. Inventory validation
counts 24,040 tests in 1,891 modules and does not execute that inventory. All
disposable native containers, SQL Server databases and fixture logins were
removed. No live home, Core process, profile, real OAuth account or model was used.

The fresh trace still attributes 284 reads to current storage admission, 138 to
legacy header/identity/history inspection, 131 to local identity and 176 to scoped
permission records and their event evidence. The leading follow-up remains
operation-owned storage acquisition, including legacy writer custody and nested
model-option currentness checks. Per-message content and ownership reads also
still repeat. Full native indexing budgets, the broader workflow audit, selective
background scheduling and the previously recorded image-indexing defects remain
open. This slice does not establish completion of the system-wide goal.

## Identity facts share one read owner — 2026-10-29 R&D continuation

All five LocalIdentityStore adapters now load a validated identity once inside
an admitted immutable read observation. Consumers share the detached record
through its exact native owner, not a timer, process-global cache or a new source
of durable truth. This also retains an absent identity only within that same
observation. The existing bounded TransactionObservations container supplies
record detachment and its 64-record/16-MiB ceiling; the phase clears it on close.

Writer reads deliberately remain fresh, including after their own identity
creation. Ordinary unowned sessions retain their existing behavior. The reader
must match the registered native participant, connection and transaction manager;
foreign threads, connections and expired owners cannot borrow a fact. Native
mutation witnesses and committed-state confirmation remain at the existing
phase boundaries. A repeated pure getter does not add another native witness
RPC. This is phase-scoped reuse, not completion of cross-operation materialized
currentness or dependency-specific invalidation.

The real disposable Local Vector workflow falls from **1,294 to 1,202 reads**,
removing 92 duplicate identity queries. Against the start of these two owner
corrections, the change is **1,342 to 1,202 reads**. There are still **284 BEGINs
and 21 commits**. The six phase counts are 96, 566, 270, 108, 158 and 4; the
workflow performs exactly one synthetic embedding, promotes the durable index
and settles idle. SQLite VM work is approximately 2,285,100 steps, down from
2,395,500; the 2.2641-second instrumented run is not a latency benchmark.
The 4,738-read baseline is reduced by approximately 74.63%, still below the
approximately 99.5% target.

Verification ran 113 local cases: **105 passed and eight optional database cases
were skipped**. The new combined identity contract also passed independently on
PostgreSQL, Oracle, MySQL and Windows SQL Server, for **109 unique passing cases**
in this slice. It covers absent-to-present identity creation, own-write visibility,
one acquisition per read phase, fresh acquisition in the next phase, no repeated
native phase witness on cache hits, thread/connection mismatch and rejection of
a subsequently corrupted canonical identity graph. A controlled reproduction of
the previous direct reader fails the same assertion with four acquisitions.
History ownership, callback guards, phase lifetime and private ownership regression
cases remain in the focused local run.

Ruff and the architecture guard pass. There are 514 advisory warnings, one more
than before because the shared ownership test file crossed the advisory 800-line
threshold; it remains below the 1,000-line source limit. The inventory discovers
24,015 tests in 1,891 modules; this was not an exhaustive suite. All disposable
containers and SQL Server database/logins were cleaned up. No live home or profile
was changed, and no release qualification was run.

The next priority is the still-repeated operation-level acquisition: 92 separate
read observations were identified in the workflow. Permission evidence, plugin
configuration and job/projection state need the same explicit owner and shared
inputs, with fresh evidence at actual mutation and external-effect boundaries.
Adding caches at each leaf without consolidating those callers would leave most
of the admission and transaction overhead intact. Full native indexing round-trip
budgets, other workflows and the wider audit remain open.

## History reads share their admitted owner — 2026-10-29 R&D continuation

The domain trace found 328 current-admission queries returning one identical
identity/history/revision tuple while the event cursor advanced through eight
heads. It also found 16 legacy history inspections inside already-admitted
observations. The first correction is now shared by SQLite, PostgreSQL, Oracle,
MySQL and SQL Server: native history readers consume their transaction owner's
current observation, including auxiliary readers constructed by resource and
permanent-deletion repositories. Native exclusion readers use that same history
interface. Standalone readers and later transactions still obtain fresh evidence.
No observation survives its phase, and no permission decision or external-effect
result is cached. The exact connection, transaction manager, native reader type,
explicit scope, expected store, live phase and owning thread remain checked.
The existing mutation and independent committed-state checks still own release.

The disposable one-source/one-message Local Vector workflow uses **1,294 reads**,
down from **1,342**, with **284 BEGINs and 21 commits** unchanged. All 48 removed
reads were duplicate header/canonical-identity/history inspections in the apply
transition. SQLite VM work changes from about 2,408,500 to 2,395,500 steps; the
instrumented 2.3103 seconds is diagnostic timing, not a latency benchmark. The
scenario still performs exactly one synthetic embedding, publishes its durable
index generation and reaches idle. This is a 72.69% read reduction against 4,738,
not completion of the approximately 99.5% target.

Verification: 78 local history/phase tests and 26 additional ownership/history
reuse cases passed; seven optional PostgreSQL cases in the additional command
were skipped and are not counted as passes. Three shared scenarios passed on
PostgreSQL, Oracle and MySQL; the new combined ownership scenario passed on the
Windows SQL Server fixture. That is **114 unique passing cases**, excluding
reruns. The final combined test separately verifies the new canonical history
and accepts either exact-history rejection or the managed adapter's earlier
closed-maintenance rejection before an old owner can release facts. Two existing
phase tests failed identically in the preceding source capture because they
opened ordinary sessions; they now exercise the admitted owner interface while
preserving their mutation/rollback and concurrent-revocation assertions.

The challenge pass covered auxiliary same-owner readers, foreign connection and
scope, malformed/replayed closed phase, mismatched history, standalone reads,
restore/enrollment transitions and committed revocation. The first integrated
attempt exposed the auxiliary-reader path; it was corrected at the owner
boundary. MySQL completed within the existing 4 GiB fixture cap without OOM. All
disposable containers, the SQL Server database and its two fixture logins were
removed. Ruff and the architecture guard pass (513 pre-existing warnings); the
inventory now discovers 24,010 tests in 1,891 modules, not an exhaustive run.

The remaining structural work applies across the system, not just indexing:
identity and private-scope facts, exact permission records, plugin configuration,
and workflow/job/projection state must be acquired by their operation owner and
passed to consumers. The 92 separate indexing read observations are still the
larger source of repeated admission. Consolidation must preserve real writer,
callback and external-effect boundaries; a new cache that merely replaces these
with repeated native witness RPCs would not solve the round-trip cost. Full native
indexing round-trip measurements and the wider audit remain open. These are R&D
results; no live home or profile was changed and no release was qualified.

## Shared ownership of worker currentness — 2026-10-29 R&D continuation

The retained-plan worker path now reads its exact operation, source coordinate,
material ownership, route, activation, settings, model binding, source cardinality
and ranking inputs through one coherent host observation. Previously the same
check opened separate observations for operation authority, route preparation and
provider-plan inputs. The final maintenance-grant check remains a fresh read after
that observation closes. The tested stable worker check therefore uses two
observations instead of four. No provider callback receives the observation.

Only the existing attempt-scoped immutable model metadata and pure ranking result
are retained. Cold metadata, changed ranking/cardinality requests and source or
promoted-generation compatibility checks take the ordinary path after closing the
shared observation. Operation and material checks bracket that fallback. There is
no time-based permission cache, durable authority change, database schema change
or adapter-specific implementation.

The identical one-source, one-message Local Vector workflow performs one synthetic
embedding, durably promotes the generation and reaches idle. Ordinary measurement
and the independent caller trace agree on every phase count:

| Phase | Checkpoint 37 reads | Current SELECT/WITH statements |
| --- | ---: | ---: |
| Reconcile | 109 | 109 |
| Apply | 703 | 649 |
| Finalize | 327 | 291 |
| Reserve promotion | 119 | 119 |
| Promote | 169 | 169 |
| Idle | 5 | 5 |
| Total | 1,432 | 1,342 |

BEGIN statements fall from 324 to 284; commits remain 21. Approximate SQLite VM
instructions fall from 2,753,600 to 2,408,500. Ordinary instrumented duration was
2.221 seconds and caller-traced duration was 2.534 seconds; neither is a controlled
latency comparison. The incremental read reduction is 6.28%; the reduction from
4,738 reads is 71.68%, still far short of the requested 99.5% estimate.

| Read owner | Current statements |
| --- | ---: |
| Storage admission, identity and history | 514 |
| Personal identity graph | 246 |
| Scoped grants and canonical evidence | 205 |
| Plugin activation and settings | 70 |
| Remaining Job, source, receipt and vector reads | 307 |
| Total | 1,342 |

The first three categories still account for 71.9% of reads. In particular,
`RelevanceProjectionStorage.read` opens 92 separate observations in this workflow,
producing 184 admission queries, while personal-scope validation accounts for 228
identity reads. Many consumers still acquire their own observation and reconstruct
parent facts. This is synchronous host pipeline work; the fixture has no browser
or polling loop. The remaining correction must address that repeated ownership
and observation acquisition, rather than treating the current count as acceptable.

The new whole-worker test fails against the preceding implementation because it
observes four acquisitions instead of two. Focused fault cases revoke maintenance
access during source counting, change cardinality and require provider replanning
outside the host observation, and revoke model access before source counting.
Review also found that some older mocks did not invoke the operation-check
callback. Those fixtures now preserve the check; production refuses a planner
that returns without invoking it. The three earlier settings/grant tests now
explicitly assert that source counting was not called, avoiding a false pass if a
wrapped assertion looked like the expected domain failure.

Verification: 130 focused local cases pass in 277.873 seconds. The same four
currentness/revocation cases pass on PostgreSQL (35.519 seconds), Oracle (78.589
seconds), MySQL (65.195 seconds) and SQL Server (four separate disposable databases,
97.995–117.802 seconds per case). This is 146 unique passing cases.
The native source capture is `gp31xg3o`, with 6,879 source files and 36 inert plugin
files hash-verified before and after each test. All 11 changed Python files match
that capture. Test-inventory metadata and this audit were updated afterward.
All disposable native fixtures and fixture logins were removed; MySQL was not
OOM-killed with the existing 4 GiB cap. Native full-workflow query and physical
round-trip budgets were not remeasured in this slice.

Scoped Ruff, formatting, whitespace and architecture checks pass (513 existing
warnings). The largest changed source is 988 lines. Inventory validation counts
24,005 tests across 1,891 explicit modules; this is not exhaustive test execution.
Checkpoint 38 contains the scoped before/after source, trace, commands and native
results. No live Core, home, profile, sign-in, real credential or model was changed.
The broader audit, native budgets, signal-driven scheduling, image-indexing gaps
and overall goal remain open. This is focused R&D, not release qualification.

## Exact plan revalidation and remaining read ownership — 2026-10-29 R&D continuation

A full currentness check previously selected an embedding preplan and then
immediately revalidated that newly selected input. The prepared application plan
now retains the exact immutable preplan that was already admitted. Revalidation
checks that target and binding against fresh route, activation, settings, model
and grant facts, recounts the source, and checks the ranking descriptor. It does
not run target selection again. This is transient application state; no grant,
database observation or new durable authority is retained. Promoted-generation
and source compatibility proofs still use their existing preparation path.

The new real-planner regression failed on the preceding implementation when the
second target selection was forbidden. It now passes with both cold and retained
model metadata, and observes a new message between checks. Adversarial cases
revoke the model grant, revoke the maintenance grant, and change the settings
revision after initial validation. Each is rejected before source cardinality is
read. Existing compatible-upgrade, incremental reuse, recovery and lost-reply
cases also pass. The changed application contract applies to all five adapters;
there is no engine-specific exception or new schema.

The identical disposable one-source, one-message workflow still performs exactly
one synthetic embedding, durably promotes its generation and reaches idle.
Ordinary measurement and an independent caller trace agree:

| Phase | Checkpoint 36 reads | Current SELECT/WITH statements |
| --- | ---: | ---: |
| Reconcile | 109 | 109 |
| Apply | 757 | 703 |
| Finalize | 363 | 327 |
| Reserve promotion | 119 | 119 |
| Promote | 169 | 169 |
| Idle | 5 | 5 |
| Total | 1,522 | 1,432 |

This eliminates ten repeated preparation observations: 90 reads and 20 BEGINs.
BEGINs fall from 344 to 324; commits remain 21. Approximate SQLite VM instructions
fall from 2,928,200 to 2,753,600. The ordinary instrumented run took 2.601 seconds
and the caller trace 3.018 seconds; these are not controlled latency comparisons.
The reduction from the original 4,738 reads is 69.78%, still far short of 99.5%.

The full 1,432-read trace is partitioned below. These are statement counts,
not fetched rows or bytes. The permission category includes 102 exact grant reads,
102 canonical-evidence reads and one grant-list read.

| Read owner | Statements | Share |
| --- | ---: | ---: |
| Storage admission, identity and history | 554 | 38.7% |
| Personal identity graph | 286 | 20.0% |
| Scoped grants and canonical evidence | 205 | 14.3% |
| Plugin activation and settings | 80 | 5.6% |
| Remaining Job, source, receipt and vector reads | 307 | 21.4% |
| Total | 1,432 | 100% |

About 73% remains concentrated in shared storage, identity and permission checks.
The modest reduction is explained by removing one repeated stage while leaving
most phase acquisition and parent validation in place. The next priority is
coherent ownership of those shared observations across the participating services,
with fresh authority at dispatch/commit boundaries. A helper entry alone should
not reconstruct all of its parent's facts. These counts do not establish that
vector computation or HNSW is the bottleneck, and this slice does not finish the
algorithmic correction.

Verification: 75 focused local cases and the same four new cases on each native
engine, for 91 unique cases. PostgreSQL ran four in 34.818 seconds, Oracle in
82.124 seconds and MySQL in 69.603 seconds. SQL Server ran each in a separate fresh
database in approximately 98–103 seconds, excluding provisioning. Native tests
used capture `2mpwm0ef` (6,879 hash-verified files) and 36 inert plugin files.
All disposable databases, fixture logins and containers were removed. MySQL kept
the 4 GiB cap and was not OOM-killed. Full native indexing performance and physical
round trips were not remeasured.

Scoped Ruff, formatting, whitespace and architecture checks pass. The architecture
check retains 513 warnings; the largest changed source is 934 lines, below the
1,000-line limit. Test-inventory validation counts 23,989 tests in 1,891 modules;
those are inventory counts, not exhaustive execution. Detailed traces, exact
commands, hashes and native results are preserved in checkpoint 37. No live Core,
home, profile, sign-in or real model was changed. Broader performance budgets,
signal-driven scheduling, image indexing and the overall goal remain open. This
is focused R&D verification, not release qualification.

## Observed projection storage writes — 2026-10-29 R&D continuation

The operation-bound indexing storage facade now opens the selected adapter's
owned observation for both snapshots and transactions. Its entry and exit checks
use that phase's already validated history instead of inspecting storage history
again. The exact coordination record and current authority are still checked on
both sides of provider work. Independent committed-storage confirmation remains
mandatory before a writer commits or a read result returns. No authority decision
or database snapshot survives the phase.

The five adapters' fixed vector, journal, generation and retirement commands now
acknowledge only their own successful writes. The phase rejects unexpected DML,
including writes rolled back to a callback savepoint; a later legitimate command
cannot wash that evidence away. Failure, revocation, leaked facades, foreign
threads and uncertain commits retain their existing fences. The shared command
wrapper adds no second native owner query to ordinary repository writes. Review
caught that redundant check in the first candidate and removed it before final
verification. The shared contract and current observed-writer semantics already
permit this implementation; there is no new schema, authority rule or dependency.

The complete disposable Local Vector workflow performs one synthetic embedding,
promotes its generation durably and then becomes idle. Ordinary measurement and
a full caller trace agree:

| Phase | Checkpoint 35 reads | Current SELECT/WITH statements |
| --- | ---: | ---: |
| Reconcile | 109 | 109 |
| Apply | 796 | 757 |
| Finalize | 389 | 363 |
| Reserve promotion | 119 | 119 |
| Promote | 169 | 169 |
| Idle | 5 | 5 |
| Total | 1,587 | 1,522 |

BEGINs remain 344 and commits remain 21. Approximate SQLite VM instructions are
2,928,200 versus 2,927,000 before, essentially unchanged. The ordinary instrumented
run took 3.073 seconds; this is not a controlled latency comparison. The reduction
from the original 4,738 reads is 67.9%, far short of 99.5%. Native physical round
trips and the complete native worker were not remeasured in this slice.

The remaining full-workflow trace includes 388 current-admission queries,
306 private-identity queries and 112 scoped-grant lookups with 112 corresponding
canonical-witness reads. These are still repeated validation work, not vector
computation. The next correction must reduce the repeated parent validation and
phase acquisition itself; this checkpoint does not claim that defect is solved.

Verification covers 129 unique local cases and five shared cases on each native
engine, for 149 focused cases. Native checks cover admitted-history reuse, atomic
vector/receipt/progress publication, authority revocation rollback, scope/thread
and nesting fences, and record-vector cleanup. Local checks also cover unexpected
DML, caught participant uncertainty, lost commit acknowledgement, complete message
and record workflows, and the shared observation owner. Repeated runs are not
counted as additional cases.

One existing record constraint test failed identically on checkpoint 35: it tried
to remove content still referenced by the current-record foreign key. The fixture
now canonically replaces the record version before deleting the old content. It
checks physical vector and lexical-row deletion as well as the public query
result; the existing native constraint rejection assertions remain. No database
constraint was relaxed. The strengthened assertion passes on all five engines.

The final implementation checks use capture `tfcswxum`; the stronger cleanup test
uses `tkkq57fk`, whose only change is that test file. Each capture contains 6,879
hash-verified files, with 36 inert plugin fixture files verified separately.
Scoped Ruff, formatting, whitespace and architecture checks pass. There are 513
architecture warnings, including the touched test module's advisory 800-line
warning; it remains below the 1,000-line limit. No exception was added. Inventory
validation counts 23,969 tests in 1,891 modules; this is not exhaustive execution.
All disposable databases, fixture logins and containers were removed. MySQL kept
the existing 4 GiB cap and was not OOM-killed. Detailed results are in checkpoint 36.

The native performance budgets, broader audit, selective signal-driven scheduling
and previously identified image-indexing issues remain open. No live Core, home,
profile, sign-in or real model was changed. This is focused R&D verification,
not release qualification or completion of the overall goal.

## Shared plan-completion observation — 2026-10-29 R&D continuation

Completing a retained indexing preplan no longer opens a separate host snapshot
for model validation and then another for source cardinality and native index
capabilities. These facts, provider activation/settings and the exact model and
maintenance grants now share one coherent observation. Cold model discovery and
release-compatibility callbacks still run after their host snapshot closes.
The independent maintenance-grant read after source counting remains: a
revocation committed while the count was being read must withhold the result.

The pure ranking description is retained as one entry within the existing
thread-owned attempt. Reuse requires equality of the complete freshly constructed
request and planner facts. Source cardinality and native capabilities are still
read afresh; changed inputs invoke the planner again. A reused description still
requires active mounted-runtime custody. Attempt exit, exceptions and copied
contexts cannot extend its lifetime. This shares deterministic work, not a grant,
a database snapshot or permission to dispatch an embedding.

The complete disposable Local Vector scenario still performs exactly one
synthetic embedding, durably promotes the generation and returns idle:

| Phase | Previous reads | Current SELECT/WITH statements |
| --- | ---: | ---: |
| Reconcile | 113 | 109 |
| Apply | 824 | 796 |
| Finalize | 409 | 389 |
| Reserve promotion | 123 | 119 |
| Promote | 173 | 169 |
| Idle | 5 | 5 |
| Total | 1,647 | 1,587 |

Both the ordinary meter and full caller trace confirm the count. A separate
callback trace confirms one target selection and one ranking description per
active transition; the idle transition invokes neither. BEGINs fall
from 374 to 344; commits remain 21. Approximate SQLite VM instructions fall from
3,186,000 to 2,927,000 (8.1%). Instrumented duration is 2.941 seconds; this is not
a controlled latency benchmark. The total read reduction from the original
4,738 is 66.5%, still far from the requested 99.5%. Native physical round trips
and the full native worker workflow were not remeasured in this slice.

Verification covers 62 unique local cases and four shared cases on each of
PostgreSQL, Oracle, MySQL and SQL Server, for 78 focused cases. Native scenarios
exercise shared observation ownership, source-growth invalidation and scope exit,
revocation committed after source counting, and changed native capabilities.
Local regressions additionally cover stopped-runtime refusal, copied contexts,
exception cleanup, model dispatch and the complete worker. The first broader run
exposed an incorrect count expectation in the new multi-facet test fixture; the
explicit single-text-facet scenario and all affected cases subsequently pass.
No production invariant or existing failure assertion was weakened.

Native checks use source capture `icz6f9so` (6,878 hash-verified files plus 36
plugin files). Scoped Ruff, formatting, whitespace and architecture checks pass;
the existing 512 architecture warnings are unchanged. Inventory validation counts
23,963 tests in 1,891 modules; it is not exhaustive execution. The first SQL Server
connection reset before authentication; inspection confirmed no fixture existed,
then the connection and subsequent scenarios succeeded. All disposable databases,
containers and fixture logins were removed. MySQL used the unchanged 4 GiB cap
and did not encounter an OOM kill. Detailed results are in checkpoint 35.

The change uses the existing selected-storage observation and pure-planner
contracts on every adapter. It adds no schema, durable object, authority rule,
new dependency or structural exception. Further work must remove the repeated
parent validation and phase acquisition, rather than continuing to reduce only
queries inside individual helpers. The broader persistence audit, native
performance budgets, signal-driven scheduling and earlier image-indexing gaps
remain open. No live Core, home, profile, sign-in or real model was changed.
This is focused R&D evidence, not release qualification or overall completion.

## Shared read ownership for model validation — 2026-10-29 R&D continuation

Permission snapshots and exact embedding-grant reads now use the existing
adapter-owned admitted read. Model-option currentness compares its previously
captured history with that same snapshot's admitted history instead of opening
another history inspection. Each call still opens a fresh phase and closes it
before the caller's route/provider callback. Independent confirmation remains
mandatory before a successful return. Grants are read afresh and no permission
decision, runtime observation or database snapshot is cached across calls.

This uses the existing selected-storage contract on every adapter; it adds no
schema, permission rule, kernel abstraction or special Oracle path. Namespace-wide
runtime invalidation remains for uncaptured model queries. A captured route still
performs its dependency-scoped check after the host snapshot closes.

The complete disposable Local Vector workflow performs one synthetic embedding,
durably promotes its generation and returns idle:

| Phase | Previous checkpoint | Final SELECT/WITH statements |
| --- | ---: | ---: |
| Reconcile | 121 | 113 |
| Apply | 884 | 824 |
| Finalize | 417 | 409 |
| Reserve promotion | 131 | 123 |
| Promote | 181 | 173 |
| Idle | 5 | 5 |
| Total | 1,739 | 1,647 |

This is 65.2% below the original 4,738 reads, still far from 99.5%. Both the
ordinary meter and complete caller trace confirm the count. Approximate SQLite
VM work increases from 3,110,700 to 3,186,000 (2.4%), with 46 extra PRAGMAs and
92 fewer SELECT/WITH statements. Transaction counts remain unchanged: 374
BEGINs and 21 COMMITs. Instrumented duration is 2.797 seconds; this is not a
controlled latency result or a claim of net speed improvement. Native physical
round trips and latency were not remeasured in this slice.

Verification covers 128 unique local cases and six shared cases on each of
PostgreSQL, Oracle, MySQL and SQL Server, for 152 focused cases. The shared cases
exercise fresh acquisition, real scoped-grant revocation, exact history/home
rejection, failed confirmation, and namespace versus scoped runtime checks.
Local tests also cover provider dispatch, uncertain outcomes, settings/default
connection changes, permission inspection and the complete incremental worker.
Native checks use capture `wruu8o9t` (6,878 hash-verified files), matching the
locally tested executable sources. The complete worker is remeasured on SQLite;
the native checks cover the changed shared readers rather than another full
native indexing rehearsal.

Two regression fixtures failed on the preceding captured source as well. The
embedding fault test still patched the removed plural grant reader; it now
injects uncertainty into the actual exact reader. The malformed-audit-row test
left an invalid row at the committed head, preventing startup before audit
inspection; a valid later marker now permits the audit to inspect the malformed
interior row. Their original diagnostic, sanitization and no-provider-dispatch
assertions pass. No production failure rule was weakened to accommodate them.

Scoped Ruff, formatting, whitespace and architecture checks pass (512 existing
architecture warnings; no limit or exception changed). Inventory validation
counts 23,955 tests in 1,891 modules, not exhaustive execution. All disposable
database containers, SQL Server database and fixture logins were removed.
MySQL passes under the unchanged 4 GiB cap without an OOM kill.

Adversarial review confirms that an owned read cannot carry authority across a
callback or substitute another history. Failure at independent confirmation
withholds the result. The next structural work must reduce repeated parent/child
validation and phase acquisition themselves; reducing individual helper queries
does not resolve the 374 transaction openings in this workflow. The earlier image-indexing gaps,
signal-driven scheduler work, native performance budgets and wider audit remain
open. No live Core, home, profile, sign-in or real model was changed. This is R&D
evidence, not release qualification or completion of the overall goal.

## Reusing an identical pure embedding selection — 2026-10-29 R&D continuation

One apply transition still reconstructed its source/embedding/ranking plan seven
times. The embedding-target selection is a pure function of an immutable,
content-free planner request. It is now retained with the existing per-attempt
model metadata and reused only when the complete request is equal. Each reuse
acquires a fresh coherent snapshot for current planner settings, provider
activation, model settings/default connection and the exact model grant. It
compares current dependencies with the retained binding before returning the
selection. No successful permission decision or database snapshot is retained.

Only one selection is retained. A changed generation/request invokes the pure
planner again; attempt exit clears the value, and copied contexts cannot extend
its lifetime or use it on another thread. Cold provider/model-metadata callbacks
still run outside host snapshots. Promoted-generation compatibility keeps its
existing independent path. Ranking construction, maintenance-grant checks,
source ownership, actual embedding-dispatch validation, receipts and promotion
are unchanged. This is application-level reuse of a pure result, not a new
storage schema, authority boundary or plugin contract.

The complete disposable Local Vector workflow still performs one synthetic
embedding, durably promotes the generation, then returns idle:

| Phase | Previous checkpoint | Final SELECT/WITH statements |
| --- | ---: | ---: |
| Reconcile | 121 | 121 |
| Apply | 938 | 884 |
| Finalize | 453 | 417 |
| Reserve promotion | 131 | 131 |
| Promote | 181 | 181 |
| Idle | 5 | 5 |
| Total | 1,829 | 1,739 |

Approximate SQLite VM work falls from 3,455,900 to 3,110,700 (10.0%). The measured
instrumented duration is 2.799 seconds, not a controlled latency benchmark.
The 1,739-read result is **63.3% below the original 4,738** and remains far from
99.5%. It happens to equal the rejected earlier experiment's count, but preserves
the fresh post-count maintenance-grant check which that experiment removed.
No permission check is removed by this slice. Native performance was not
remeasured; counts here are the SQLite workflow only.

Verification: 94 unique local cases and five cases on each native adapter pass,
for 114 focused cases. Native scenarios exercise fresh acquisition during reuse,
changed generation and attempt expiry, actual model-grant revocation, resaved
settings, and a disabled embedding provider. Local coverage also exercises
copied-context/thread lifetime, incremental reuse, unknown-response recovery and
checkpoint uncertainty. Native tests use source capture `74ksplvq` (6,877
verified files), matching the locally tested executable sources, and the same
36-file Local Vector source. SQL Server uses one new disposable database per case. This slice runs
the complete worker on SQLite and the changed selection scenarios on native
adapters; it does not claim another complete native-workflow rehearsal.

Scoped Ruff, formatting, whitespace and architecture checks pass. There are
512 architecture warnings, including the expanded planner test crossing the
800-line warning threshold; no structural limit or exception was changed.
Inventory validation counts 23,943 tests in 1,890 modules, not exhaustive
execution. All disposable containers/databases and SQL Server fixture logins
were removed. MySQL passes at the unchanged 4 GiB cap without an OOM kill.

The next measured hotspot is the nested exact-child/model-option validation
inside embedding dispatch. Fresh effect-boundary checks remain necessary, but
its neighboring callbacks reacquire admission and reconstruct the same inputs.
The earlier full image-indexing gaps, native read budgets, scheduler/signal
work and overall structural-audit goal remain open. This is R&D evidence. No
live Core, home, grant, profile, sign-in or real model was changed.

## Shared inputs during relevance plan completion — 2026-10-29 R&D continuation

Plan completion now owns the snapshot used to check its maintenance grant, count
source items and acquire inert native-index capabilities. Those adjacent helpers
no longer each open an independent snapshot and reacquire the same storage
admission. Embedding metadata validation remains separate, because a cold lookup
can invoke provider code. The pure provider planner runs after all host snapshots
close. This is shared application composition across all five adapters; no SQL
schema, storage contract, authority rule or plugin interface changes in this slice.

A fresh maintenance-grant check remains **after** the source snapshot closes.
The adversarial test proved that generic admission confirmation checks storage
history/runtime, not scoped permissions. Removing that final check would allow
a grant revoked during the source count to escape detection before the planner
receives it. That intermediate candidate was rejected; its lower 1,739-read
measurement is not the final result. Final tests revoke access both before the
count and during snapshot confirmation and require that the planner is never
invoked. A later completion acquires new facts.

The same complete one-message Local Vector workflow, with one synthetic
embedding, durable promotion and subsequent idle, measures:

| Phase | Previous checkpoint | Final |
| --- | ---: | ---: |
| Reconcile | 131 | 121 |
| Apply | 1,008 | 938 |
| Finalize | 503 | 453 |
| Reserve promotion | 141 | 131 |
| Promote | 191 | 181 |
| Idle | 5 | 5 |
| Total SELECT/WITH statements | 1,979 | 1,829 |

Approximate SQLite VM steps fall from 3,976,900 to 3,455,900 (13.1%). The
instrumented duration is 2.997 seconds; this is not a controlled latency
benchmark. Against the original 4,738 reads, the reduction is **61.4%**, still
far from the 99.5% target. Repeated acquisitions remain an algorithmic defect.
The apply phase alone still takes 938 reads. Neither polling frequency nor the
indexing scheduler changed here. Native read budgets were not remeasured.

Verification: 79 unique local cases and three cases on each native adapter pass,
for 91 unique focused cases. The native checks cover snapshot sharing and both
revocation timings, using final capture `927mxa5l` (6,877 verified files) and the
same 36-file Local Vector fixture. The snapshot-sharing test supplies an inert
empty capability fact and checks that its reader belongs to the same session;
it does not claim native-index eligibility. An earlier Oracle run correctly
rejected forced native indexing in a managed-namespace fixture. That test-only
mistake was corrected, and the original failure and diagnostic are preserved.
SQL Server uses a fresh database for each case. The complete native worker was
last exercised in checkpoint 31; this slice reruns that workflow on SQLite and
the changed planning scenarios on all five databases.

The wider local checks also exposed an older reindex fixture which initialized
only tables, without canonical Core identity. The same failure reproduces on
checkpoints 30 and 31. Initializing Core through its existing interface repairs
the fixture; all 11 reindex cases pass. No production fallback was introduced.

Scoped Ruff, formatting, whitespace and architecture checks pass (511 existing
warnings). Inventory validation counts 23,932 tests in 1,890 modules; it is not
execution of the whole inventory. All disposable native databases, containers
and SQL Server fixture credentials were removed. MySQL passes under the same
4 GiB fixture cap without an OOM kill. The full image-indexing gaps below and
the broader performance goal remain open. No live Core/home, profile, permission,
sign-in or model was changed. This is focused R&D evidence, not qualification.

## Shared admission within relevance reads — 2026-10-29 R&D continuation

Relevance read owners now acquire current storage admission once inside their
owned snapshot. Source validators consume that observed history instead of
reconstructing the storage header, canonical initialization and history heads
again inside the same snapshot. Each new read reacquires current admission and
independently confirms it after snapshot exit. No observed fact is retained
between calls; ordinary sessions and writer boundaries retain their checks.

All five adapters supply this read owner through the existing phase interface.
An owner-captured history can strengthen an unpinned provider's initial-history
expectation, but cannot replace a configured pin or adopt enrollment or restore.
The storage constructor retains its original ordinary snapshot to capture that
initial history and personal identity. This preserves existing callers which
correctly construct an unpinned SQLite provider.

The same real Local Vector workflow, with one synthetic embedding, durable
promotion and subsequent idle, has these SQLite SELECT/WITH counts:

| Phase | Before | After |
| --- | ---: | ---: |
| Reconcile | 243 | 131 |
| Apply | 1,610 | 1,008 |
| Finalize | 895 | 503 |
| Reserve promotion | 239 | 141 |
| Promote | 289 | 191 |
| Idle | 12 | 5 |
| Total | 3,288 | 1,979 |

This is 58.2% below the original 4,738-read workflow, still far from 99.5%.
**The count improvement is not a completed performance correction:** approximate
SQLite VM steps increase from 3,539,600 to 3,976,900 (12.4%). Instrumented duration
changes from 3.260 to 3.600 seconds; these are profiling runs, not controlled
latency benchmarks. Replacing cheap repeated history queries with independently
confirmed current-admission queries still leaves excessive phase acquisition.
The apply phase contains 257 admission reads, 202 private-identity reads, 64
grant/current-event read pairs and 59 three-part historical inspections. Their
repetition and the increased database work remain explicit open defects.
Native behavior is verified here; native performance was not remeasured.

217 unique focused cases pass: 181 local relevance/transaction regressions and
nine cases on each of PostgreSQL, Oracle, MySQL and SQL Server. Adversarial cases
cover replaced native transactions, failed independent confirmation, changed
private identity, cross-thread or closed owners, OAuth-restricted owners,
replacement history pins, grant revocation and fresh acquisition in the next
phase. The native fixtures use final source capture `ntfjg94h` (6,877 verified
files) and the same 36-file Local Vector fixture. SQL Server runs its complete
worker case in a separate fresh database because that fixture commits settings.

The first prototype exposed a compatibility regression in unpinned SQLite
consumers; preserving initial capture fixes it. Early SQL Server test failures
also exposed two fixture defects: driver rollback was a no-op on its autocommit
transport, and two cases reused incompatible committed settings. The corrected
test issues native SQL ROLLBACK and isolates the settings-dependent worker case.
Failures and corrected results are preserved, not counted as passes or hidden.

All disposable databases, containers and SQL Server fixture credentials are
removed. MySQL passes under the unchanged 4 GiB fixture cap without an OOM kill.
Scoped lint, formatting, whitespace and architecture checks pass (511 warnings).
Inventory validation counts 23,926 tests in 1,890 modules, not execution of that
inventory. The two existing full image-indexing failures below remain open.
This is R&D evidence; no live Core/home was changed and the overall goal remains
incomplete.

## Conversation proof sharing within a material batch — 2026-10-29 R&D continuation

The next algorithmic correction groups distinct messages by their conversation
inside each already-owned validation snapshot. The conversation ownership proof
is acquired once per conversation. After deletion, a cleanup-only group shares
the deletion receipt and removal event, while every message still validates its
own canonical creation event, turn, content identity and ordering. Any live item
in that deleted group rejects the batch. The single-message caller delegates to
the same implementation; no decision is retained after the call.

Actual SQLite SELECT/WITH counts inside the material check, excluding snapshot
entry/exit, for messages from one conversation:

| Messages | Before | After |
| ---: | ---: | ---: |
| 1 | 8 | 8 |
| 4 | 32 | 11 |
| 8 | 64 | 15 |
| 32 | 256 | 39 |

The 32-message check uses 84.8% fewer reads. The remaining per-message metadata
reads are distinct inputs, while the repeated conversation proof is removed.
The complete one-message workflow is remeasured at 3,288 reads, with one synthetic
embedding, durable promotion and idle. This batch-size correction does not
improve that single-message total or meet the overall 99.5% target.

There are 56 unique passing focused cases: 36 SQLite source/worker/image-material/
record-workflow cases, plus five shared cases on each of PostgreSQL, Oracle,
MySQL and SQL Server. New checks require one conversation proof for 1, 4 and 8
messages and another proof in the next snapshot. Cleanup checks reject a forged
second message's origin and a live second message mixed with a cleanup item.
The SQL Server aggregate initially passed four cases and rejected the fifth
fixture's repeated deletion idempotency key. Changing that fixture to generate
a unique key makes all five pass together in a fresh database; the rejection
log remains evidence. Product authority checks were not relaxed. Production
files match both native-tested source captures byte for byte.

All disposable native fixtures and SQL Server fixture credentials were removed.
Scoped Ruff, formatting, whitespace and architecture checks pass (511 warnings).
Inventory validation counts 23,891 tests in 1,890 modules, not full-suite execution.
The two pre-existing full image-indexing failures below remain unresolved.

The remaining apply trace is dominated by 1,238 admission/history/private-identity
reads out of 1,610 total. For example, constructing source storage inside
`RelevanceProjectionStorage.read` repeats the three-part history inspection
86 times, in addition to selected-session admission and exit checks. The next
correction must consolidate these host fact acquisitions within their owned
phases, preserving fresh checks across actual provider/model boundaries. This
is an identified algorithmic target, not a completed optimization or accepted
fixed overhead. No live Core or home was changed; this is R&D evidence.

## Source setup and repeated material checks — 2026-10-29 R&D continuation

The source adapter now binds its private domain-record repository only when a
record consumer needs it. Message-only indexing no longer opens and validates an
unused record repository. This retains a repository handle, not record contents
or permission decisions; fresh source snapshots still validate history and the
personal owner. A first binding outside a coherent snapshot is rejected.

Material validation now groups the bounded workset by source record/message.
The measured one-message batch contains one text item and four absent-image
tombstones. Each of fourteen validation boundaries previously read the same
message and its conversation ownership five times. The grouped check reads them
once per boundary, eliminating 448 SQL reads. Every live image still receives its
own material/hash and artifact-ownership validation. Any live facet requires live
source authority: a cleanup-only tombstone cannot authorize it. No result is
reused at the next boundary or in another snapshot.

The same disposable one-message workflow and real Local Vector plugin yield
these SQLite SELECT/WITH execution counts, with one synthetic embedding and
durable promotion followed by idle:

| Phase | Planner snapshot slice | Lazy record binding | Grouped material checks |
| --- | ---: | ---: | ---: |
| Reconcile | 260 | 243 | 243 |
| Apply | 2,152 | 2,058 | 1,610 |
| Finalize | 957 | 895 | 895 |
| Reserve promotion | 255 | 239 | 239 |
| Promote | 306 | 289 | 289 |
| Idle | 13 | 12 | 12 |
| Total | 3,943 | 3,736 | 3,288 |

The latest total is 30.6% below the original 4,738-read workflow, still far from
the 99.5% target. Grouping preserves all fourteen material-validation boundaries
and nine apply-phase writer commits. The remaining apply trace contains 343
storage-admission queries, 231 reads each of the storage header, canonical
initialization and history heads, and 202 private-identity queries. Those repeated
host validations remain algorithmic correction work, not accepted overhead.

Three shared lazy-binding/identity cases and three shared grouped-material cases
pass separately on each of PostgreSQL, Oracle, MySQL and SQL Server, as well as
SQLite. The grouped cases check one acquisition for 1, 5 and 32 facets, a new
acquisition in the next snapshot, a foreign source mixed with an owned source,
and deletion cleanup mixed with a live facet. The actual SQLite worker suite
passes, as do three actual domain-record indexing/retrieval cases and the new
direct generated-image material validation case. All native fixtures and their
credentials were removed. MySQL passed under the disposable 4 GiB cap without an
OOM kill; this does not establish a product memory requirement.

The broader SQLite image pass exposed two existing failures: generated-image
indexing through selected storage, and the corresponding artifact-ownership-loss
test at embedding entry. Both fail identically on the captured pre-grouping
source. The current selected vector-source capture and Local Vector worker accept
text facets only, so these tests stop before the intended image embedding
boundary. The new direct material test independently rejects a forged image hash
and removed artifact ownership, but does not establish working image indexing.
This correctness gap remains open; the two failures are not counted as passes or
hidden by skips.

Scoped lint, formatting and whitespace checks pass. Architecture checking passes
with 511 warnings, including the source-contract test module newly exceeding the
800-line warning threshold while remaining below the 1,000-line limit. Inventory
validation counts 23,881 tests in 1,890 modules; it is not full-suite execution.
These are focused R&D results, not release qualification or completion of the
performance and wider structural audit.

## Planner validation snapshots — 2026-10-29 R&D continuation

Retained embedding-plan validation now acquires planner configuration, provider
state and the exact embedding grant in one selected snapshot. Query recovery
checks acquire those facts and the maintenance grant together. The configuration
reader shares its activation facts within that snapshot instead of reconstructing
them independently. This retains no permission decision between snapshots.

A separate retained-only lookup cannot invoke model metadata. On a cold lookup,
the host snapshot closes before provider metadata runs. Compatible promoted
generations still use their existing historical compatibility and fresh grant
checks. The worker also checks the durable operation and source-material
ownership in one snapshot around embedding boundaries.

The same disposable one-message workflow, real Local Vector plugin and one
synthetic embedding give these SQLite SELECT/WITH execution counts:

| Phase | Before | After |
| --- | ---: | ---: |
| Reconcile | 285 | 260 |
| Apply | 2,387 | 2,152 |
| Finalize | 1,082 | 957 |
| Reserve promotion | 280 | 255 |
| Promote | 331 | 306 |
| Idle | 13 | 13 |
| Total | 4,378 | 3,943 |

This removes 435 reads, not the remaining algorithmic amplification. Apply uses
38 fewer read snapshots, retains nine writer commits, and reduces approximate
SQLite VM work from 2,134,600 to 1,839,300 instructions. These instrumented fixture
results are not native latency or production performance claims. The remaining
apply trace includes 343 current storage-admission queries, 352 private-identity
queries and 287 reads each of the storage header, canonical initialization and
history heads. Repeated full-plan validation and unnecessary source-store setup
remain concrete correction targets.

There are 55 unique passing focused tests: 24 SQLite planner/binding cases,
11 actual worker cases, four compatible/rebuild cases, and four shared cases on
each of PostgreSQL, Oracle, MySQL and SQL Server. They cover one coherent
acquisition, cold metadata outside the host snapshot, settings changed between
snapshots, revoked model authority, copied/expired attempt contexts, incremental
embedding, deletion cleanup, retained uncertainty and compatible generations.
The first two SQL Server attempts failed during setup because the isolated VM
environment lacked the plugin's pinned NumPy/USearch dependencies. Exact pinned
Windows wheels were added only to that fixture directory, their one-vector
runtime preflight passed, and all four cases then passed in separate databases.
The earlier failure logs remain evidence; they are not counted as passing tests.

All disposable databases, containers and SQL Server fixture logins were removed.
Scoped lint, formatting, whitespace and architecture checks pass (510 existing
architecture warnings). Inventory validation counts 23,859 tests in 1,890 modules;
that is not execution of the full suite. No live Core, home, permission, OAuth
exchange or model was changed. This is focused R&D evidence, not qualification
or completion of the 99.5% and broader structural-audit goal.

## Private conversation metadata reads — 2026-10-29 R&D continuation

All five adapters now join the exact ownership projection into the scoped
conversation metadata query. The reader validates private scope and the canonical
deletion-exclusion set once in its coherent snapshot, then validates the complete
canonical ownership graph for every returned conversation. It no longer reloads
the same ownership projection, history and exclusions through a nested getter.
SQLite and PostgreSQL also acquire that snapshot for direct repository callers;
existing caller-owned snapshots and writers are reused. No permission result is
cached across reads or callbacks, and independent ownership readers remain intact.

The shared native cases exposed a pre-existing sort ambiguity on PostgreSQL and
MySQL: `ORDER BY updated_at COLLATE ...` could resolve the input metadata column
instead of the computed activity timestamp. All five private list queries now
sort explicit columns of the projected result. Scope, exclusion and archive
filters precede pagination; ties retain the exact conversation-ID ordering.

Measured SQLite reads inside one already-open snapshot:

| Read | Before | After |
| --- | ---: | ---: |
| Get one private conversation | 12 | 7 |
| List one conversation | 12 | 7 |
| List twenty conversations | 126 | 26 |

The twenty-row list's approximate SQLite VM work falls from 30,500 to 11,000
instructions. This is a 79.4% statement reduction for that read, not the overall
99.5% target. Per-row canonical graph proofs remain; full set-level proof
acquisition and the larger repeated validation pipeline remain audit work.

The indexing measurement is the complete maintenance workflow for **one source
and one synthetic conversation message**, using the real Local Vector plugin and
one synthetic embedding invocation. It reconciles a Job, applies the message,
finalizes the generation, reserves promotion, promotes durably and reaches idle.
It does not measure an ANN similarity query or thousands of source messages.
“Reads” means observed SQL SELECT/WITH statement executions, not returned rows,
vector comparisons, disk reads, or the number of SELECT branches inside one SQL
statement. Transaction controls, PRAGMAs and writes are reported separately.

The checkpoint-25 total of 4,738 comprised 285 reconciliation reads, 2,747 apply
reads, 1,082 finalization reads, 280 promotion-reservation reads, 331 promotion
reads and 13 idle reads. This correction removes 360 reads from apply (2,387)
and brings the total to **4,378**. Apply still commits nine writers and embeds
once. Most remaining reads reconstruct storage admission, history, identity,
ownership, permissions and plugin state; these are structural validation costs,
not an explanation based on HNSW mathematics. Approximate apply VM work falls
from 2,199,400 to 2,134,600 instructions; no production latency claim follows.

There are 69 unique passing focused tests: 52 SQLite conversation/metadata/source
and HTTP cases, three shared cases on each of the four server engines, three
SQLite deletion-recovery cases and two PostgreSQL restored-exclusion cases.
The native shared cases cover exact pagination, fresh ownership and rollback,
four projection/graph corruptions through both get and list, and exclusion before
pagination/materialization. The real restored-exclusion cases preserve denial
even when old rows reappear or exclusion evidence is missing. Earlier failure
logs are retained: the initial test assumed ID-only ordering before correction;
PostgreSQL/MySQL then exposed the genuine sort defect; SQL Server's final case
needed a fresh fixture because the preceding cases shared its local principal.
That case passes independently. The two HTTP tests initially lacked sandbox
permission for their loopback fixture and pass with that permission.

All disposable databases, containers and SQL Server fixture logins are removed.
Scoped lint, formatting, whitespace and architecture checks pass. This remains
R&D, not release qualification or completion of the read-amplification goal.
No live home, Core process, permission, real OAuth exchange or model was changed.

## Coherent host planning inputs — 2026-10-29 R&D continuation

The two source catalogs now project one checked set of plugin activation facts.
Preparing or revalidating a saved indexing Job reads its catalogs, source authority,
coordinate, generation and promoted-source compatibility in one selected snapshot.
These host reads finish before the pure provider planner runs. Route-admission
callbacks also run outside the snapshot; a changed route or source coordinate
after that callback is rejected before provider planning. Complete plan validation,
grant checks and checks around provider effects remain in place.

The disposable Local Vector workflow still invokes one synthetic embedding and
publishes its index durably. Its SQLite SELECT/WITH counts are:

| Phase | Checkpoint 24 | Checkpoint 25 |
| --- | ---: | ---: |
| Reconcile one source | 297 | 285 |
| Apply one message | 2,922 | 2,747 |
| Finalize | 1,207 | 1,082 |
| Reserve promotion | 305 | 280 |
| Promote | 356 | 331 |
| Idle | 13 | 13 |

Apply uses 28 fewer read snapshots, with the same nine writer commits. Approximate
SQLite VM work falls from 2,417,900 to 2,199,400 instructions; these are instrumented
fixture measurements, not production latency. Total reads across these phases
fall from 5,100 to 4,738. This remains far from the overall target. The apply trace
still has 397 reads each of the storage header, its canonical initialization and
history heads, plus 400 current-admission queries and 409 private-identity queries.
Those repeated validations remain the next structural work, not HNSW computation.

Three shared regressions pass on all five native adapters: matching catalogs from
one activation observation, closing the host snapshot before a provider callback
that writes a new message, and rejecting a source change during route admission.
Five focused cases pass separately on PostgreSQL, Oracle and MySQL; the three new
cases pass on SQL Server, each using its own disposable database. SQLite coverage
includes 28 planning/compatibility cases and 58 selected worker, planner and unit
cases. Four unit fixtures were updated to the current read/preparation interface;
their grant, cardinality and obsolete-Job assertions remain intact. A further
record-catalog case passes after its old fixture was corrected to prepare the
declared schema under maintenance and omit an unrelated pending conversation turn.
The latter fixture correction was exercised on SQLite, not the four server engines.

There are 105 passing tests across the verified scope. The initial broader run's
failures and the successful targeted reruns are retained, not counted as separate
successful cases. All native fixtures and their SQL Server logins were removed.
Scoped Ruff, whitespace, architecture and inventory checks pass; the 23,836-test
inventory is not execution of that suite. No live home, permission, Core process,
credential or external model changed. This is R&D, not release qualification or
completion of the performance and wider audit goal.

## Bounded canonical resource ownership — 2026-10-29 R&D continuation

All five adapters now acquire a resource's complete canonical ownership evidence
in one bounded relational query, replacing six separate evidence queries. The
ownership projection lookup and current history/deletion-exclusion checks remain
separate and mandatory. The query retains two candidate relation IDs to detect
ambiguity and returns at most four participant rows; exactly three must validate
against both canonical events, the resource, relation and exact personal scope.
It does not retain an authorization result or alter transaction/effect boundaries.

The change also fixes an adapter discrepancy: PostgreSQL, Oracle, MySQL and SQL
Server previously filtered competing resource participants to position 1 before
checking ambiguity. A malformed competing relation at another position could
therefore go unnoticed. All five now reject it, matching SQLite's existing
ambiguity rule. Wrong-kind relations cannot hide a competing ownership fact.

The same four shared real-storage cases pass on every adapter: fresh exact reads
and rollback, eight projection/graph corruptions, competing resource positions,
and a 103-participant invalid relation whose query returns only four rows. A
SQLite read-budget check remains at six SELECT/WITH statements after adding 100
unrelated resources. This includes four current history/exclusion reads, the
ownership lookup and the joined evidence query. The old fixture was missing
canonical Core initialization; it now initializes through the existing bootstrap
before testing private storage. Its existing assertions are unchanged.

The actual Local Vector worker with one synthetic message and one synthetic
embedding now uses **2,922 reads for apply, down from 3,282**. Seventy-two ownership
proofs each save five SQL calls. Reconciliation, finalization and promotion counts
are unchanged. Approximate SQLite VM work for apply changes from 2,407,200 to
2,417,900 instructions; this slice reduces round trips, not the higher-level
number of validations or a claimed production CPU cost. Those repeated checks
remain the larger structural problem and the overall 99.5% target is not met.

Verification comprises 27 SQLite ownership/identity cases, 16 native ownership
cases on the four server engines, and 33 adjacent conversation/deletion/actual
vector-worker cases. Sixteen optional PostgreSQL cases in the adjacent suite were
skipped; its new ownership contract ran separately on real PostgreSQL. All
disposable databases and SQL Server fixture logins were removed. The previously
pending `brane_t_95ccdc7d5d98` and both of its logins were independently confirmed
absent after the user's NetBird update. No live home, Core process, permission,
credential or external model was changed. This remains focused R&D evidence.

## Owned relevance read scopes — 2026-10-29 R&D continuation

The shared relevance owner previously opened one snapshot to capture history and
personal ownership, closed it, then immediately opened a second snapshot to read
facts and repeat those checks. Its new `read()` context establishes the same
ownership inside the one selected snapshot used by the operation. Exit checks,
exact history/personal-owner pins and native snapshot cleanup remain in place.
No authority, currentness result or SQL result is cached across scopes.

A disposable SQLite probe with the actual Local Vector planner and one synthetic
message measures these SELECT/WITH counts (fixture creation is excluded):

| Operation | Before | After | Read snapshots before → after |
| --- | ---: | ---: | ---: |
| Inspect indexing permissions | 147 | 111 | 25 → 19 |
| Inspect already-authorized indexing | 149 | 107 | 25 → 18 |
| Complete indexing plan | 131 | 113 | 22 → 19 |
| Revalidate indexing plan | 52 | 40 | 10 → 8 |

These are focused read-count results, not production latency or evidence that
the broader target is met. The same three application-level ownership, coherent
snapshot and exception-cleanup cases pass on all five native adapters. The full
SQLite settings-history contract passes 15 tests; a further 50 focused tests cover
selected planning, custody, queries, actual vector publication and uncertain
receipt recovery. The latter use one synthetic embedding, no external model.
An outdated concurrency-test wrapper was corrected to forward the current review
arguments; the canonical single-grant assertion is unchanged. The Windows fixture
first exposed an unnecessary duplicate Job in the cleanup test; that test now
creates only its settings, and the native rerun passes. All disposable fixtures
and SQL Server fixture logins were removed.

The expanded actual-worker probe establishes an unresolved amplification hotspot:
applying one message uses 3,282 reads, followed by 1,207 to finalize, 305 to reserve
promotion, 356 to promote and 13 for the final idle check. Reconciliation uses 297.
This is database bookkeeping around one synthetic embedding, not HNSW or model
work. The apply trace includes six full plan revalidations, 125 projection-owner
bindings and 321 history-currentness calls. Its dominant read sites are admission,
identity and canonical history. This evidence requires a further structural slice;
the scope consolidation alone does not resolve that repetition.

## Repeated source decoding — 2026-10-29 R&D continuation

Initial sign-in now retains one bounded pure decode of its complete source-input
records. Every observation and independent confirmation still queries the database
and validates current storage, activation and policy facts. Reuse requires identical
consumed fields, exact scalar types, row multiplicity, selectors, event decoder and
SQL dialect. A revision number or canonical event head alone is insufficient.
Returned records are detached from the memo; a changed or invalid record clears it.
The raw key is capped at 2 MiB and total retained key/value storage at 4 MiB.

Six alternating synthetic SQLite initial-sign-in measurements keep **122 fresh
source acquisitions** each. Full input decoding falls from **122 to 2 calls**.
Median duration falls from **3.673 to 3.459 seconds** (about 0.214 seconds, 5.8%).
These include the same independent reopen assertions and synthetic network/vault;
they are not production latency or SQL-read reductions. No freshness or permission
result is retained across effects.

Adversarial tests reject missing/duplicate rows, changed projection data under the
same event heads, foreign/spoofed selectors and changed canonical selections.
They also exposed a pre-existing scalar-validation gap: boolean or fractional
pointer revisions compared equal to integer revisions. Both registration and
selection pointers now require an exact integer. Mutating a returned record cannot
poison later decoding, and oversized/invalid rows leave no reusable memo.

Sixteen focused input tests and seventeen closed-read/workflow tests pass.
Three focused real-storage cases pass on each of PostgreSQL, Oracle, MySQL and
native Windows SQL Server: complete sign-in, source replacement after policy
review and selection replacement during DNS. All disposable fixtures were removed.
The 1,000-history growth case was not rerun for this pure decoding change; its
query and acquisition path are unchanged. Full refresh budgets and the wider
conversation/context/indexing/compaction audit remain open.

## Fixed journal command boundaries — 2026-10-29 R&D continuation

Known initial-sign-in journal commands now share native ownership and mutation
observations inside their fixed repository bodies. A fresh observation precedes
entry, each application participant remains bracketed by independent native
checks, and another fresh observation precedes command return. The lifetime ends
before arbitrary caller work resumes; it cannot issue the complete-writer exit
receipt used by the separate closed refresh executor. SQLite keeps its existing
local witness because consolidating it would save no database call.

The final synthetic initial sign-in on source `na1vyntv` measures:

| Engine | SELECT/WITH reads | Other observed reads | Native dispatches / physical round trips | Commits | Production duration |
|---|---:|---|---|---:|---:|
| PostgreSQL | 694 | 11 SHOW | 1,300 native dispatches | 25 | 3.797 s |
| Oracle | 323 | 454 transaction-identity RPCs | 1,469 physical round trips | 25 | 7.885 s |
| MySQL | 1,047 | 446 SHOW; 49 CALL | 2,338 native commands | 25 | 4.575 s |
| SQL Server | 1,277 | Native control/lock batches counted separately | 1,908 native dispatches | 25 | 25.797 s |

Production duration excludes the separately measured fixture-only historical
audit (0.247, 0.312, 0.240 and 2.934 seconds respectively). PostgreSQL, Oracle and
MySQL use the browser-callback/exchange case; SQL Server uses the corresponding
initial sign-in with automatic refresh permission enabled. These cases and
engine-specific observation counters are not interchangeable throughput results.
SQL Server previously used 1,385 reads/2,016 dispatches. PostgreSQL and MySQL lose
27 reads each against their earlier 721/1,074 readings. No consistent latency
improvement or completed performance target follows from this bounded change.

Adversarial self-review found two issues in the first candidate. Its entry check
escaped the journal's established failure translation; it now runs inside that
boundary. Opaque legacy inputs can execute custom properties, so they retain
full generic checks rather than inheriting a fixed command lifetime. Only exact
validated protocol records and bounded plain data qualify. Supplied evidence
functions still execute through the callback boundary. Current phase, native
connection, scope, thread and lifetime checks remain mandatory.

Final verification passes five real-storage cases each on PostgreSQL, Oracle and
MySQL, and six on native Windows SQL Server. These include initial publication,
source changes, unrelated writes before/after a command, and callback DML rolled
back to a savepoint. The latter still invalidates the operation and leaves its
durable ceremony/connection unchanged. Final local focused commands pass 70 and
29 cases. Ruff, whitespace and architecture checks pass, with the existing 510
architecture warnings. Inventory validation counts 23,784 tests in 1,890 modules;
it is not execution of that inventory. Every disposable native fixture was removed.

A fourth SQL Server query prototype returns all 107 typed rows with exact duplicate
multiplicity using role-specific JSON payloads and a temporary membership table.
Its 57,495-byte query still contains 215 SELECT branches and takes 0.927 seconds
on first execution versus about 20 ms warm. The comparison excludes membership
construction, and does not prove incremental membership correctness. It was not
adopted. Earlier failed prototype runs and their cleanup receipts are retained.

A separate pure-code profile rules out DTO construction as the next useful fix:
351 reducer state copies, 220 finish checks and 156 current DTO constructions
consume about 10 ms combined in an 8.47-second instrumented sign-in. Rebuilding
and validating acquired protocol records, together with SQL acquisition, dominates.
The 61 source acquisitions plus 61 independent confirmations, native guards,
normalized ceremony acquisition and broader system audit remain open. No live
Core/home, OAuth sign-in, provider call, permission or release artifact changed.

## Fixed snapshot admission — 2026-10-29 R&D continuation

The dedicated SQL Server reader now checks native transaction nesting and
implicit-transaction mode in the same acknowledged batch that begins its private
snapshot. This removes a separate idle-state SELECT on each entry. Generic
callback readers and writers retain their native transaction observations.
No permission or acquired fact is retained across effects or phases.

Four native initial-sign-in/source-change/uncertain-cleanup cases pass. The public
initial sign-in falls from **1,482 to 1,385 SELECT/WITH reads**, and from 2,113 to
2,016 native dispatches, with 25 commits. It takes 28.761 seconds including
2.902 seconds of fixture-only audit, versus 28.460 including 2.924 previously.
This is a measured count reduction, not a demonstrated latency improvement.

Three complete confidential refreshes each use **156 SELECT/WITH reads,
284 dispatches and five commits**, down from 175/303/5. Their measured durations
are 13.308, 13.207 and 13.277 seconds including 0.821, 0.832 and 0.829 seconds of
fixture-only audit. A fourth attempt revokes permission during client-secret
access; no token request occurs, the durable outcome is no_effect, the pointer
does not change, and the lease clears. These results remain above the 39-read
target. Other database adapters are unchanged by this correction.

Adversarial review corrected the admission-failure path. If BEGIN is rejected or
its acknowledgement is lost, the reader cannot prove transaction custody. It
retires the owner without guessing a rollback and never releases facts. Native
tests preserve an existing transaction's identity and nesting with XACT_ABORT
both off and on. The refusal uses RAISERROR and an explicit batch RETURN because
THROW honors XACT_ABORT and could roll back that foreign transaction. A lost
BEGIN reply, cancellation, implicit-transaction mode, delayed native errors and
unconfirmed cleanup are covered. Seven native guard cases and 92 focused unit
tests pass; all disposable databases and fixture logins were removed.

Three query-composition experiments were rejected. Packing the complete owner
result as JSON still exceeded the native query timeout. Combining the final
canonical-evidence stage with the remaining phase owners returned exactly the
same multiset of 107 typed rows, but its first execution took 1.237 seconds;
warm executions took 26–33 ms, excluding its first two required reads. Replacing
literal UNION branches with VALUES produced the same rows, a 1.344-second first
execution and 24–25 ms warm executions. The existing four-stage acquisition took
25–31 ms in these already-warmed comparisons. These are not equally cold or
whole-action comparisons; no candidate was adopted, no timeout was increased,
and no additional materialization or authorization cache was introduced.

A renewed shared caller trace confirms 36 effect-boundary source reads and 25
writer source reads in initial sign-in, each with an independent confirmation.
Those are 122 source-fact queries and 97 private read entries; repeated native
guards and the ceremony reads are additional work. The external boundaries
include metadata/DNS/TLS, normalization, browser launch, pending-secret custody,
code exchange and candidate credential storage. This is synchronous composition,
not browser polling. Replacing repeated work inside an owned phase remains the
next structural task; this checkpoint does not close the broader audit.

## Fixed SQL Server snapshots and cleanup review — 2026-10-29 R&D continuation

Dedicated SQL Server OAuth readers now use the same fixed-operation boundary
already used by Oracle and MySQL. The adapter accepts inert issued selectors,
owns its private snapshot, and releases facts only after acknowledged cleanup.
It does not expose an application callback or generic connection. The native
begin/end batches consume every result, including delayed errors. Generic
readers and writers retain their independent ownership and mutation checks.

The native privilege inventory also stops loading record-preparation history
when every visible table is already a known Core table. Additional native tables
still require their existing custody audit and narrow permissions. Every call
still reads current native privileges; changed object/column grants, schema
authority, role membership and unexpected objects remain rejected. Record-schema
integrity remains the record owner's responsibility.

Three complete confidential refreshes now each use **175 SELECT/WITH reads,
303 native dispatches and five commits**, compared with 247 reads and 394
dispatches at the preceding checkpoint. The fixed reader accounts for 57 fewer
reads; avoiding irrelevant record preparation accounts for another 15. Timings
remain approximately 15 seconds, including separately recorded fixture audit.
A fourth attempt revokes permission during client-secret access: no token
request occurs, the operation settles as no_effect, the pointer is unchanged,
the lease clears, and independent durable replay agrees.

The remaining 175 reads are explicitly accounted for: 25 current-fact acquisitions
use four statements each; 75 other SELECTs inspect native storage, transaction,
privilege or mutation state. This is still above the 39-read target. The earlier
public-client count has not been remeasured for this slice.

The final complete initial sign-in uses **1,762 reads and 2,393 native dispatches**,
compared with 2,158 reads and 2,886 dispatches at the preceding checkpoint. It
retains 25 commits and takes 41.617 seconds including 5.258 seconds of fixture-only
historical audit. The complete workflow and three source-replacement/uncertain-
cleanup rejection cases pass on the final source. These results remain well above
the intended cost; they are not a claim that initial sign-in is finished.

Adversarial review found a cleanup defect in the candidate and an equivalent
existing defect in the generic SQL Server reader and MySQL/SQL Server session
locks. An ambient exception handled by the caller could be mistaken for a failure
inside the current context, suppressing a failed normal-exit check. Each context
now records its own outcome. Regressions reproduce the original failures and
verify that lost custody is rejected inside an outer handler, while a real body
failure retains its original exception and a content-free cleanup note.

The focused guard command passes 96 tests; the shared SQLite public/confidential
refresh command passes seven cases. Six native SQL Server ownership/privilege
checks and three native MySQL lock-lifetime cases pass. Scoped Ruff, whitespace,
and architecture checks pass with the existing 510 warnings. Test inventory
validation counts 23,758 tests in 1,890 modules; that inventory was not executed.

Three additional isolated SQL Server feasibility experiments materialize observed
operation roots, entity keys, or the complete evidence-key set in a temporary
table. Each candidate returns exactly the same multiset of 107 typed evidence
rows, including duplicate multiplicity, as the staged reader in the same snapshot.
First candidate executions take 2.39, 1.84 and 1.02 seconds; subsequent executions
take 20–37 ms. The already-warmed staged reader takes 28–31 ms. These are not
equally cold plan comparisons or whole-workflow benchmarks. Even the last query
still contains 100 SELECT branches across 77.8 KB of SQL. No candidate proves
incremental maintenance, corruption handling or an end-to-end latency improvement;
none was adopted. The experiments identify the remaining query-composition cost,
not a completed materialized projection.

The MySQL container and earlier SQL Server fixtures were removed. The final SQL
Server fixture passed its four tests, but admin SSH reset before cleanup at the
original evidence capture. A subsequent exact-name cleanup removed that database
and both fixture logins after SSH recovered; the original failure and a separate
cleanup-resolution record are retained. This slice changes no live home, Core
process, OAuth grant or credential.
It is focused R&D evidence, not release qualification or completion of the native
performance and wider audit goal.

## Fixed sign-in reads and composite witnesses — 2026-10-29 R&D continuation

Pre-effect sign-in validation now receives immutable current facts from one
private, fixed data-layer read. Its SQL snapshot ends before application policy
evaluation. A separate fresh source confirmation then detects changes during
that evaluation; runtime, presenter, exclusive-owner and deadline checks remain
live. The private owner cannot enter the generic callback/session interface or
be relabelled as a refresh owner. Oracle and MySQL reuse their existing private
fixed-read snapshot implementation. Generic callers retain their native checks.

Native observation checkpoints now acquire one composite owner/mutation witness.
They no longer query the active transaction immediately before querying the same
transaction as part of its mutation witness. Replaced managers, connections,
scopes, native transactions and threads still fail the check. Review also found
and corrected the new sign-in path's exception mapping: an unconfirmed snapshot
cleanup must preserve the uncertain attempt rather than permit cleanup/retry.
An empty supplied checkpoint cannot satisfy a missing native witness.

The complete synthetic initial sign-in, excluding fixture setup and explicit
historical audit, changed from the previous source-ownership checkpoint as follows:

| Engine | Previous SELECT/WITH reads | Current SELECT/WITH reads | Other current native work | Commits |
| --- | ---: | ---: | --- | ---: |
| SQLite | 272 | 272 | 146 PRAGMAs | 25 |
| PostgreSQL | 936 | 721 | 11 SHOW; 1,327 native dispatches | 25 |
| Oracle | 321 | 323 | 481 identity RPCs; 1,496 physical round trips | 25 |
| MySQL | 1,288 | 1,074 | 473 SHOW; 49 CALL; 2,392 native commands | 25 |
| SQL Server | 2,863 | 2,158 | 2,886 native dispatches | 25 |

Oracle's two extra SELECTs and SQLite's extra PRAGMA belong to opening the
separate private source-read owner; Oracle's identity RPCs fall from 697 to 481.
SQL Server's initial workflow falls from 56.416 to 42.929 seconds including
explicit fixture audit (5.245 and 5.497 seconds respectively). These are individual
R&D runs, not latency percentiles. PostgreSQL/MySQL dispatch counters are not
physical TCP round-trip measurements. Repeated native transaction checks and
staged current-fact acquisition remain substantial costs.

The complete initial sign-in and the source-change rejection cases pass on all
five engines. Native Oracle/MySQL additionally pass the injected snapshot-cleanup
failure path; shared SQLite and typed-consumer cases cover it too. The full
SQLite sign-in suite passed 34 cases before that new case, which passed in both
consumer variants afterward. The 17-case SQLite public/confidential refresh
regression and 122 focused phase, owner, native-transaction and confirmation
checks pass. Architecture policy and scoped Ruff checks pass without changing
limits or exceptions.

Three confidential rotations and revocation during client-secret access pass on
all five engines. Their refresh read counts remain unchanged: PostgreSQL 40,
Oracle 36 plus 15 identity RPCs, MySQL 175, SQL Server 247. SQLite's confidential
behavior was rerun but its prior 25-read measurement was not repeated. The
39-read acceptance target remains unmet across the complete native matrix.

The 2 GiB MySQL four-case run completed three cases, then timed out while setting
up the cleanup-failure case, before its intentional injection. Docker reported
the server still running and `OOMKilled=false`; the cause is not established.
All four cases passed with unchanged code and deadlines in the previously used
4 GiB fixture. Both results are retained. All generated databases, test logins
and local containers were removed; no live home or credentials were changed.

The companion checkpoint records exact source variants, the scoped diff, native
measurements and retained failures. The final empty-checkpoint rejection is
covered by the focused guard suite; native workflows used the immediately
preceding source. This is R&D evidence, not release qualification or completion
of the wider conversation/vector/compaction/load audit.

## Initial sign-in source ownership — 2026-10-29 R&D continuation

The initial-sign-in journal now consumes the exact connection already acquired
by its storage phase. A private issued source-confirmation request extends the
existing fixed native confirmation reader; arbitrary callbacks, copied facts,
foreign storage pins and a retired history admission remain rejected. Pure
issuer, callback and credential-custody inspections use read snapshots instead
of writer transactions. This removes ten commits from the complete sign-in.

The current-state projection also retains its decoded state within that same
snapshot. Journal transitions update that state, and the next phase acquires it
again. This is not a time-based cache or retained approval across external effects.
An initial implementation wrapped this reuse in another mutation context; native
measurement showed that the extra guards outweighed the saved data reads. That
version was rejected. The final implementation shares state under the existing
observation owner and keeps the existing command and callback boundaries.

Comparable direct-sign-in measurements, excluding fixture initialization and
explicit historical replay, are:

| Engine | Previous SELECT/WITH reads | Current SELECT/WITH reads | Other current native work | Commits |
| --- | ---: | ---: | --- | ---: |
| SQLite | 374 | 272 | 145 PRAGMAs | 25, previously 35 |
| PostgreSQL | 1,094 | 936 | 47 SHOW; 1,644 native dispatches | 25, previously 35 |
| Oracle | 438 | 321 | 697 identity RPCs; 1,699 physical round trips | 25, previously 35 |
| MySQL | 1,600 | 1,288 | 688 SHOW; 49 CALL; 2,849 native commands | 25, previously 35 |
| SQL Server | 3,802 | 2,863 | 3,878 native dispatches | 25, previously 35 |

These are complete synthetic sign-in workflows, not a single validation or the
separate refresh baseline. Statement executions, driver dispatches and physical
round trips are different measurements. The SQL Server counts include 791
transaction-identity checks, 502 read witnesses, 471 transaction-state checks
and 333 writer witnesses. Those repeated native checks remain excessive; this
slice does not meet the overall performance goal.

All five adapters pass the shared complete-sign-in, atomic refresh-permission
publication, same-phase state reuse/update, forbidden read-callback write and
late unrelated-write rollback cases. SQL Server ran each case in a separate
disposable Windows database with native ODBC 18. SQLite's broader 49-test
sign-in/refresh regression passed; the subsequently strengthened state-update
case also passed. Another 71 focused confirmation/history/phase guards passed.
Review found and corrected a shared refresh-recovery helper that still required
its writer inspection path, and made the permission grant an explicitly owned
part of credential publication. The latter is verified after independent reopen.

Three confidential credential rotations and revocation during client-secret
access also pass on every engine. Fresh server measurements remain 40 reads on
PostgreSQL, 36 reads plus 15 identity RPCs on Oracle, 175 reads on MySQL, and 247
reads on SQL Server. This initial-sign-in correction does not reduce those
refresh counts. MySQL's first combined two-case fixture timed out; an isolated
rotation case passed, and a diagnostic combined run then recorded Docker
`OOMKilled=true` at its 2 GiB cap. The same two-case workflow passed with a 4 GiB
disposable fixture and unchanged source, checks and command deadlines. Both
failures remain evidence; no claim is made about the cause of MySQL's internal
allocation. All disposable containers, SQL Server databases and fixture logins
were removed.

This continuation remains R&D. It does not establish the 99.5% target on every
engine, live Cloudflare behavior, TLS qualification, or completion of the wider
conversation/vector/compaction/load audit. The live home, running Core and user
credentials were not changed. Native refresh results and retained failure
evidence are recorded in the accompanying checkpoint.

## Previous structural checkpoint — target not met

The [current-state correction](current-state-correction.md) adopts atomically
maintained current records, explicit observation ownership and pure validation
of loaded facts. It fits ADR-002/160/175; no separate database, asynchronous
projection service or general cache is needed. The more extensive
[ceremony replacement](oauth-current-state.md) was designed at this checkpoint;
its implementation and current native limitations are recorded above.

The second disposable full-refresh measurement is **1,613 SQL reads** (1,548
SELECT + 65 WITH), a **79.8% reduction from 7,999**, with 8 commits and 295
PRAGMAs. Successive refreshes cost **1,613, 1,658 and 1,701 reads**. This still
fails both the 39-read target and the history-growth requirement. No completed
structural correction or release readiness is claimed.

Measured coordinator calls are 8 writer phases, 12 full current-fact observations,
11 local custody/protocol checks and 11 writer-parent callbacks. The original
57 parent callbacks belong to the 7,999-read baseline; the earlier read-only
observation change had already reduced them to 11. The new split removes 11
full acquisitions around pure protocol work, keeping the actual vault, HTTP,
dispatch and publication boundaries. It does not retain a grant across effects.

The implemented projection slices are:

- Registration and selection current reads use exact current slots, canonical
  heads and introducing events, with current graph and required parent evidence.
  Selection publication/clear updates its projection atomically. Exact historical
  lookup and explicit full audit/rebuild remain available. Current reads no
  longer reconstruct all previous choices. A missing pointer is not an empty
  authorization slot and does not silently trigger repair.
- Recipient-current checks use one indexed lookup of exact rejection evidence,
  maintained atomically with canonical event append. Full resource inspection
  remains with disconnect, custody and uncertain-effect recovery. Migration
  backfill and deletion guards preserve existing denial evidence.

The registration cold-read test covers 1, 10, 100 and 1,000 versions with reopened
connections. The final selection read uses **17 SELECTs**, 26–27 returned rows
and approximately 1,400 SQLite VM steps across those sizes. The registration
read uses **7 SELECTs**, 13–15 returned rows and approximately 400–500 VM steps.
Measured local times were 2.57–3.29 ms and 0.86–1.45 ms respectively; these are
disposable SQLite samples, not native or production latency claims.

The first candidate had constant output but linear database work because the
planner selected a broad event-type index for exact publication lookup. Removing
the redundant type predicate allows the selective generated-identity index to
serve that lookup; the decoded publication family and envelope are still checked.
Query-plan regressions reject the broad type index and full scans. A passing
statement-count assertion alone was insufficient evidence.

Adversarial review found and corrected missing current-registration-parent
validation and missing publication-envelope validation in the first current-read
candidate. Current evidence corruption still fails closed. Superseded graph
corruption is detected through exact historical inspection and explicit audit;
ordinary reads do not audit every superseded graph. Tail transition checks also
reject skipped revisions despite a matching projection pointer.

The SQLite existing-history migration rehearsal preserves both selected and
cleared slots, exact historical inspection and canonical events. Reapplying
migrations makes no changes. Fresh install alone is not the migration evidence.

Focused verification for this correction:

- Registration, selection, shared native wiring and migration checks: 52 passed,
  with 6 optional native cases skipped in that invocation. The separate
  1,000-version cold-read scenario passed. Later Oracle migration regressions
  also passed after the native findings below were corrected.
- Recipient projection and existing custody/disconnect/credential-reflection
  scenarios: 27 passed. Native wiring mocks are counted separately from actual
  database execution.
- Refresh coordinator, revocation, expiry, rollback and uncertain-outcome
  regressions: 40 passed. Import boundaries and accepted OAuth ADR checks:
  46 passed. The exact existing-history SQLite migration rehearsal passed.
- Disposable PostgreSQL: 31 native tests passed, with actual managed and personal
  catalog profiles captured and fresh profile admission checked.
- Disposable MySQL: 38 native tests passed initially; one fixture initialization
  encountered a migration checksum changed during concurrent schema editing.
  That exact test passed after source freeze. Fresh catalog admission passed.
- Disposable SQL Server: two existing native storage contracts passed, covering
  replacement/clear/historical ancestry and rollback after event append. The
  broader application suite was unavailable because its disposable client lacked
  `authlib`; no stub was used. Fresh catalog admission passed.
- Disposable Oracle: two existing native storage contracts passed after fixing
  trigger invalidation and a duplicate generated-expression migration. Catalog
  capture and fresh profile admission passed. Both exact registration lookup
  plans use `INDEX UNIQUE SCAN` on the existing registration identity index.
- Scoped Ruff, formatting and whitespace checks passed for 41 Python files.
  The 58 documentation links resolve. Owned paths and their immediate parents
  have no reported structural violations; the whole-tree scan remains incomplete
  on pre-existing cache, IDE, embedded-worktree and symlink content.

The Oracle correction recompiles the exact two cross-table triggers invalidated
by altering `events`, within each migration receipt. Its registration lookup
reuses the existing unique expression index instead of adding a duplicate
virtual column. MySQL's backfill needed explicit matching JSON collations.
These were native findings, not grounds to relax catalog or migration checks.
Runtime schema fingerprints come from actual disposable catalogs. No user
database or running Core was modified. Native full-refresh query budgets,
history growth and production latency remain unverified.

The immutable baseline is preserved. The new disposable measurements, exact
commands, native catalog evidence and source hashes are in the sibling
`corrections-02` directory of the original evidence packet.

Remaining full-refresh costs include ceremony-history replay, complete activation
history acquisition, and repeated storage/publication fences. The ceremony
design explicitly rejects serializing the old all-history snapshot: bounded
current/operation contracts and atomic incremental write-side maintenance must
replace it. Confidential-client secret-reference acquisition is another path
outside the public-client refresh fixture's measured budget.

## First correction checkpoint — target not met

The first correction pass removes repeated work within existing storage and
protocol boundaries. At this checkpoint the complete disposable refresh used **2,331 SQL reads
(2,233 SELECT + 98 WITH), down 70.9% from 7,999**, and 8 commits instead of 31.
This is not an acceptable final result against the 99.5% target.

| Measured operation | Original reads | Current reads |
| --- | ---: | ---: |
| Complete first OAuth refresh | 7,999 | 2,331 |
| Notification page, 50 of 100 | 105 | 4 |
| Registration selection, 10 saved versions | 1,051 | 91 |
| Registration record, 10 saved versions | 92 | 16 |
| Empty selected-storage transaction | 63 | 10 |
| Same transaction with 10 scope checks | 273 | 10 |
| List connections in an empty admitted home | 64 | 13 |
| List 20 routing profiles | 209 | 171 |

These are SQLite measurements, including the actual application coordinator for
the refresh. The transaction reuse also performs cheap SQLite metadata reads:
the refresh has 445 PRAGMA statements versus 309 originally; the empty transaction
has 11 PRAGMAs, rising to 21 with ten scope checks. These are reported separately,
not hidden as zero-cost work. Native adapters have their own round trips and
eligibility checks, so SQLite counts are not native-engine performance claims.

Implemented:

- Refresh currentness observations use read snapshots; the eight real mutations
  retain writer transactions and uncertain commit/dispatch handling.
- Storage admission no longer independently reconstructs the same identity and
  history through each overlapping helper. Exact scope, participant and expected
  identity comparisons remain mandatory.
- A bounded adapter-owned observation map shares validated immutable facts
  within one owned, unchanged transaction. It never spans transactions, clocks,
  effects or requests. Writes, savepoint rollback, repair, custom readers and
  failed witnesses invalidate reuse. Returned DTOs are detached. MySQL and SQL
  Server still require valid mutation-tracking programs and restricted runtime
  privileges; this work does not waive that prerequisite to claim lower counts.
- Registration selections share each registration lineage rather than nesting
  full registration reconstruction for every selection. Graph facts are read in
  bounded sets, including unexpected relations and historical evidence.
- Notification pages read their evidence relations in sets, including the extra
  pagination witness. The shared validator still checks every notice.
- Managed model event inspection uses exact operation/invocation selectors.
- Shell OAuth reads share only in-flight requests with the same connection,
  presenter and generation. Mutations invalidate sharing; individual cancellation
  does not cancel other subscribers. Focus/visibility wakeups coalesce. Inactive
  and hidden conversation queues stop polling; empty active queues back off.

These corrections are implemented across SQLite, Oracle, PostgreSQL, MySQL and
SQL Server where their persistence paths differ. Native wiring, graph decoding,
mutation invalidation and loss-of-proof behavior have disposable parity tests.
At this first checkpoint, configured native database tests were unavailable.
The later disposable native checks are recorded in the structural correction
section above; they do not establish native full-refresh performance.
No running Core was restarted, user database modified, credential read or real
OAuth/model request made during this implementation pass.

Remaining critical work:

1. Full refresh cycles still cost 2,331, 2,387 and 2,441 reads. Removing duplicate
   reads inside a transaction has **not** removed the dependence on accumulated
   history. Current authorization, registration and selection reads still need
   bounded event-backed current models; whole-history reconstruction belongs in
   inspection/rebuild, with exact current provenance checked at effect boundaries.
2. Source publication fences still read through separate admitted sessions around
   each phase. Their freshness guarantees must be preserved while consolidating
   ownership and the current evidence query.
3. Empty backend queue inspection still claims a writer. Routing page reads,
   indexing joins and conversation/context history paths remain above their
   intended budgets. Shell throttling reduces load but does not fix these owners.
4. Native round-trip budgets, cold/warm cases and histories of 100/1,000 revisions
   still need measurement after the bounded current models are implemented.

Focused verification (commands run from the repository root unless noted):

- `python -B -m unittest` with storage, history admission/anchor/personal-history,
  preparation-change, import-boundary and accepted-OAuth-ADR modules: 167 tests,
  118 passed and 49 optional tests skipped.
- Adapter parity, Oracle reconstruction, SQLite unit-of-work and selection
  journal modules: 48 passed, including writes/rollback, lost proof, repairs,
  custom participants, detached results and scope expiry.
- Refresh/parent/source-currentness, notifications, managed-model evidence,
  pending inputs, origin executor and selected worker modules: 133 tests, 31
  skipped; one stale fixture read the former inline context selection format.
  It now uses the existing normalized context reader; that exact two-turn,
  reopen-and-continue scenario passed on rerun. Its earlier model-call ordering
  and durable relation assertions remain intact.
- From `shell/web`: `npm run typecheck` and `npx vitest run
  src/bridge/connections/oauthConnectionClient.test.ts
  src/host/system/connections/OAuthConnectionSetup.interaction.test.tsx
  src/modules/agentic/queue/controller.test.ts`: typecheck and 73 tests passed.
- Scoped Ruff, formatting and whitespace checks passed. Changed source files and
  their immediate directories meet the structural limits. A whole on-disk tree
  scan also encounters pre-existing root, IDE, cache and embedded-worktree
  violations; it is not reported as a passing whole-repository structure gate.

The source work and focused tests do not constitute a complete integrated
rehearsal or release qualification. The performance acceptance remains open.

## Evidence and limits

The audited source is the working tree based on
a7f9e3c59948c92ddced2638f239ef2fb2f91a8c, including its existing uncommitted work.
The original audit added this report and disposable diagnostic artifacts without
implementing the structural corrections. Earlier optimizations are included in
the 7,999 baseline. The subsequent implementation pass is recorded below; the
original baseline packet remains unchanged.

Measurements use actual application services and persistence implementations on
disposable SQLite homes. OAuth uses the existing fixed-provider integration
fixture with simulated HTTP and credential storage. Conversation actions use
synthetic canonical run results, without calling a model. Indexing preparation
uses the actual Local Vector plugin and a fixture embedding provider; the probe
asserts that no embedding request occurs. Fixture construction is outside each
measured operation.

One admitted, read-only Oracle diagnostic measures the user's previously failed
authorization history. It does not read vault secrets, refresh credentials,
retry an effect, or modify permissions. Live PostgreSQL, MySQL and SQL Server
workflows were not run. Their affected implementations were inspected for the
same algorithms; SQLite counts must not be presented as their measured counts.

SQLite read counts include SELECT and read-only WITH statements. Other statement
types are retained separately. Instrumented elapsed times include trace overhead
and are not release benchmarks. Exact duplicate detection includes bound values
in memory; retained query templates omit literal values. A duplicate statement
across two transactions can be a necessary fresh observation, so duplicate count
alone is not a license to remove a check.

The static inventory parsed 3,418 Core Python modules, including 1,024 data-layer
modules, with no syntax errors. It generated candidates for manual tracing; this
is not a claim of line-by-line review or execution of every module. Targeted
Shell interaction probes reproduce the request patterns with mocked transports.

## 1. One refresh fans out through expensive guards

The call tree has these measured invocation counts:

    refresh_oauth_authorization — one invocation
      _RefreshAttempt._writer — 31 writer transactions
        _check_current — 23 full checks, each entering _writer
        AuthorizationMetadataEffectStore._admit — 26 invocations
          _require_live before policy callback
          _require_live after policy callback
            parents — 57 callbacks overall
              resolve source, registration selection, recipient, grant
              reconstruct authorization and source provenance

These counts overlap in the call tree; they are not additive stages. cProfile
reports equal primitive and total call counts for these functions: repeated
nested invocation, not self-recursion. The fixture has one refresh owner and one
simulated token request. The 31 commits are accompanied by 58 read snapshots
closed with ROLLBACK; those rollbacks are ordinary snapshot cleanup, not 58
failed refreshes.

Relevant owners:

- [Refresh coordination](../../../branespace/app/services/governance/authorizations/lifecycle/refresh.py), especially _writer, parents and _check_current.
- [Effect admission](../../../branespace/data_layer/common/authorization_journal/ceremony/commands/metadata_effects.py), especially _admit.
- [Live ceremony checks](../../../branespace/data_layer/common/authorization_journal/ceremony/commands/ceremonies.py), especially _require_live.
- [Token custody](../../../branespace/app/services/governance/authorizations/custody/token.py) and [HTTP transport](../../../branespace/app/runtime/oauth/metadata_http.py), which invoke currentness checks around custody, DNS and dispatch boundaries.

| Refresh phase | SELECTs |
| --- | ---: |
| Reservation | 312 |
| Provider call, including local custody and transport checks | 5,413 |
| Response validation | 269 |
| Effect trace | 483 |
| Candidate write | 897 |
| Candidate validation | 284 |
| Publication | 288 |
| Settlement | 53 |
| Total | 7,999 |

There are only 150 distinct exact SELECT statements including bound values;
7,849 executions repeat an earlier exact statement. Frequent leaf sites include
event lookup (1,235), brane lookup (943), storage-history head reads (876), relation
participant reads (653), storage-header reads (582), and canonical storage
identity reads (582). The final two are separate sites, not one combined count.

The problem is not the existence of a permission or dispatch check. Each caller
asks for a small current fact, but the implementation repeatedly pays for a much
larger historical proof. Some nominal reads enter writer transactions. Runtime
source publication is also read before and after writer scopes, contributing
additional sessions and admission work.

Adding 4 ms of simulated delay to each SELECT reproduces an unknown refresh
outcome after 6,394 reads and 31.914 seconds. The simulated token request occurs
once; the deadline expires during local effect-trace work. This demonstrates a
causal failure mechanism without claiming that the live Oracle incident had
exactly that timing. Increasing the timeout would leave the defect in place.

## 2. Current-state reads repeatedly traverse history

Selection history calls registration-history reconstruction for each historical
selection. Registration reconstruction in turn reads its event and graph facts.
The [SQLite selection store](../../../branespace/data_layer/sqlite/governance/connections/oauth_registration_selections.py)
demonstrates this through _lineage and _require_historical_parents. The four
server adapters implement the same nested algorithm under tools/registration_selections.py.

| Saved registration and selection versions | Current selection SELECTs | Current registration SELECTs |
| ---: | ---: | ---: |
| 1 | 25 | 11 |
| 2 | 67 | 20 |
| 5 | 301 | 47 |
| 10 | 1,051 | 92 |

In this fixture selection reads follow 9n² + 15n + 1, while registration reads
follow 9n + 2. More generally, selection history multiplies registration history.
Repeated setup attempts can therefore make subsequent setup progressively worse.

Refresh history also grows: twelve successful fixture refreshes cost 7,999,
8,055, 8,109, 8,163, 8,217, 8,271, 8,325, 8,379, 8,433, 8,487, 8,541 and 8,595
SELECTs. After the second cycle, each additional cycle adds 54 reads. All cycles
still commit 31 transactions.

The read-only Oracle diagnostic corroborates residual history work: a warm
authorization snapshot with 14 operations and 31 effects costs 64 SELECTs, twice
in succession. Of those, 31 look up effect reservations, 14 look up operation
reservations, and 13 recheck historical grants. Current selection costs 106
SELECTs on its saved history. These are sub-operation measurements, not a live
full-refresh count.

Existing reconstruction caches do not solve this: the
[SQLite dependency memo](../../../branespace/data_layer/sqlite/database/_dependency_memo.py)
renews cached proof by executing its captured SQL dependencies again. Native
authorization folds likewise retain per-historical-item database checks.
They can reduce Python reconstruction while retaining database amplification.

SQLite EXPLAIN QUERY PLAN for the one-version selection read shows 13 query
templates across 25 SELECTs. Primary-key and relation lookups use indexes. Several
event queries select an event type/source and then filter JSON fields, sometimes
sorting in a temporary B-tree. Better access paths matter as history grows, but
adding an index cannot eliminate the repeated calls or nested reconstruction.

## 3. Shared storage admission is expensive inside ordinary actions

On an admitted selected SQLite home:

| Operation | SQL reads | Commits |
| --- | ---: | ---: |
| List connections in an empty home | 64 | 0 |
| Empty transaction, no application work | 63 | 1 |
| Same transaction with one require_active call | 84 | 1 |
| Same transaction with ten require_active calls | 273 | 1 |

Every extra scope assertion adds 21 SELECTs in this fixture.
[Session composition](../../../branespace/data_layer/sqlite/agents/conversation_turns/composition.py)
rechecks selected storage, history, and canonical identity through overlapping
helpers. Server-adapter composition also rereads history during scope checks.
Participant identity and active-scope checks should remain cheap local checks;
admission evidence should be established coherently, with explicit invalidation
when the owning transaction changes relevant facts.

The server-engine writer exclusion in ADR-175 makes gratuitous writer scopes
especially consequential: they contend with unrelated actions. The audit has
not measured the share of live five-conversation latency due to that contention,
nor attributed slow OpenAI token delivery to it.

## 4. The pattern extends to other workflows

| Measured operation | SQL reads | Measurement boundary |
| --- | ---: | --- |
| Indexing permissions, one source and one message, authorized | 1,556 | Application HTTP endpoint with fixture authority |
| Complete that indexing plan | 1,354 | Application planner; no embedding |
| Revalidate that indexing plan | 547 | Application planner; no embedding |
| Submit one conversation prompt | 362 | Application service; one commit |
| Claim one of five queued conversation turns | 674 | Application service; one commit |
| Read first-turn history | 209 | Application service; one commit |
| Complete that turn | 635 | Application service; two commits; synthetic run result |
| Read the completed conversation | 332 | Application service |
| Read one empty pending-input queue | 409 | Application service; read-only snapshots |
| Scheduler finds no queued inputs | 119 | Application service; one writer commit |
| List twenty routing profiles | 209 | Application service; fixture destination bindings |
| List fifty of one hundred notifications | 105 | Repository/service; excludes selected-session and HTTP admission |
| List fifty of one hundred operational issues | 3 | Repository/service; same scope as notification comparison |

Indexing's dominant leaves are again event, brane, history, and storage-identity
reads. These observations precede vector search and do not identify HNSW or
cosine similarity as their cause.

Specific additional defects:

- Notification decoding validates graph evidence separately per row, including
  the extra pagination witness. Page sizes 1, 10 and 50 cost 7, 25 and 105 SELECTs.
  Its readiness query also counts whole projection tables on ordinary reads.
  All five adapters contain this per-row evidence pattern. See the
  [SQLite notification repository](../../../branespace/data_layer/sqlite/substrate/notifications/repository.py).
- Routing-profile lists fetch each record and reconstruct its canonical history
  individually. Page sizes 1, 10 and 20 cost 64, 136 and 209 SELECTs. See the
  [routing profile store](../../../branespace/data_layer/sqlite/agents/routing_presets/store.py).
- [PendingInputs.sessions](../../../branespace/app/services/agents/sessions/inputs/service.py)
  enters a writer even when there are no queued inputs. The
  [scheduler](../../../branespace/app/server/features/agents/agent_sessions/pending_inputs.py)
  checks every half-second after the previous iteration completes. This is
  independent of browser activity and independent of the measured OAuth call.
- [Managed model-result intake](../../../branespace/app/services/agents/runs/managed/model.py)
  reads all dispatch/terminal events of selected types before filtering one
  operation or invocation in Python. The event port already accepts exact
  operation/invocation selectors. This is a confirmed unbounded access path;
  its production latency was not measured.
- [Reusable context lookup](../../../branespace/app/services/models/context/cache.py)
  walks all prior context-operation pages on a miss, with per-operation event and
  relation checks and additional generation reads. Deferred source reads also
  reopen sessions and revalidate the context owner per source. This is a traced
  growth risk, not a measured full-compaction benchmark.

The operational-failure store is a useful counterexample: its ordinary page read
uses bounded queries and its full-count audit is a separate explicit operation.
The architecture already supports better read paths.

## 5. Initial Web Shell request-ownership findings

This section preserves the pre-correction probes. OAuth read sharing and
inactive/hidden queue polling have since been corrected and rechecked at
checkpoint 53 above; their original counts below are not current measurements.

The Shell has typed operation interfaces and shared implementations assembled by
[trustedShellSession](../../../shell/web/src/bridge/governance/authority/trustedShellSession.ts).
That provides a place to coordinate requests, but sharing a function alone does
not coalesce its calls.

Four isolated interaction probes pass and demonstrate existing behavior:

| Scenario | Observed requests |
| --- | ---: |
| Ten simultaneous identical OAuth status reads through one operations object | 10 GETs |
| One mounted OAuth view: initial read, then focus and visibility events together | 3 GETs total; the second is aborted when the third starts |
| Two mounted OAuth consumers sharing one operations object | 2 GETs |
| Five mounted empty queues, four marked inactive, four simulated seconds | 15 reads: 5 initial, 10 polls |

[OAuthConnectionSetup](../../../shell/web/src/host/system/connections/OAuthConnectionSetup.tsx)
sets its loading flag only while no status exists. Once a status is present,
focus and visibility handlers can restart a pending read. The
[OAuth bridge](../../../shell/web/src/bridge/connections/oauthConnectionClient.ts)
has no shared in-flight reader. Browser cancellation is not evidence that work
already dispatched into Core has stopped.

[PromptQueueController](../../../shell/web/src/modules/agentic/queue/controller.ts)
polls every two seconds after each response, even with no pending input.
[Workspace deactivation](../../../shell/web/src/modules/agentic/workspace/module.ts)
does not pause this controller. Combining the separate measurements gives 2,045
database reads per five-view empty-queue polling round, before HTTP admission.
This is an inferred composition cost, not a captured live browser SQL trace.

The [MCP picker](../../../shell/web/src/host/system/profiles/functionTools/FunctionToolCatalogPicker.tsx)
also makes per-row catalog and OAuth-status reads after inventory loading.
Concurrency is bounded to four rows, but it is still two reads per OAuth row and
can reread all accumulated rows when a new page is appended.

There are working coordination patterns to reuse:

- [Function-tool grant reads](../../../shell/web/src/bridge/functionTools/authority/functionToolGrantClient.ts)
  coalesce identical pending requests by presenter and exact selection.
- [Catalog readiness](../../../shell/web/src/bridge/functionTools/profiles/functionToolCatalogReadiness.ts)
  coalesces one exact profile preparation and serializes different profiles.
- The [notification controller](../../../shell/web/src/host/notifications/controller.ts)
  allows one read in flight, coalesces queued refresh demand, and pauses while
  the document is hidden. It polls every 5 seconds while open and 15 while closed.
- Operational status also avoids overlapping ordinary polls. These are bounded
  background requests, not an explanation for the single-refresh SQL count.

Catalog readiness constructs a separate remote-tool operations instance from the
one used by connection UI. Their local per-connection coordination is not shared.
Any consolidation must preserve each command's exact intent and unknown outcome;
a generic GET/POST cache or automatic mutation retry would be incorrect.

## Correction sequence

1. **Fix the shared persistence cost first.** Establish selected-store identity,
   history and revision evidence once per coherent snapshot/writer phase. Pass
   that admitted scope through its repositories. Repeated local scope checks
   must not rerun admission SQL. Own writes, savepoint rollback, history changes,
   participant substitution and scope expiry must invalidate the appropriate
   evidence. No process-wide time-based authority cache.
2. **Provide bounded current-state reads.** Use normalized, event-backed current
   registries/projections and set-based retrieval for the selected authorization,
   registration, grant and graph facts. Atomically maintain their event coordinates
   with transitions. Read only the exact historical fact when one is needed;
   full replay remains for inspection, reconstruction and repair. Preserve
   detection of missing, foreign, duplicate or inconsistent evidence.
3. **Make refresh a small number of explicit phases.** One coordinator owns the
   captured input facts and transition boundaries. Pure checks use the coherent
   phase inputs; changes across an external effect require fresh bounded reads.
   Durable intent, dispatch, candidate custody, publication and settlement keep
   their required fences. Remove writer transactions entered solely to perform
   repeated reads. Do not hold a SQL transaction across network or vault effects.
4. **Replace per-item access and history scans.** Batch graph/ownership checks for
   pages, apply exact event selectors in SQL, give context reuse an indexed
   current-generation lookup, and keep expensive full audits off normal polling
   paths. Make empty scheduler inspection read-only and cheap; retain atomic
   claiming and restart recovery when work actually exists.
5. **Consolidate Shell read ownership.** Scope shared in-flight readers to Core
   generation, presenter, connection and exact query. Multiple subscribers share
   one read; one subscriber cancelling does not cancel the others. Coalesce
   focus/visibility wakes. Stop or slow inactive/idle view polling and refresh
   when reactivated or invalidated. Batch connection status where the backend
   can return a bounded page. Short presentation freshness windows can reduce
   repeat reads; effect authorization still checks current Core facts.
6. **Enforce behavior and work budgets together on all adapters.** Add complete
   action read budgets, cold/warm cases, and histories of 1, 10, 100 and 1,000
   revisions. Current selection must not grow quadratically; normal refresh must
   not grow with all previous refreshes. Page checks must use bounded set reads,
   not a query per row. Include multiple views and concurrent callers without
   merging distinct commands or replaying uncertain effects.

Steps 1–3 are the critical path for the 39-read refresh target. Shell throttling
alone cannot meet it. A single well-designed SQL operation can replace thousands
of repeated calls where the facts belong to the same persistence owner. It must
not bypass ownership boundaries or turn a whole external protocol into one
long-lived database transaction.

[ADR-002](../../adr/decisions/substrate/ADR-002-event-ledger-truth.md) explicitly
allows rebuildable projections and current-state registries.
[ADR-175](../../adr/decisions/substrate/ADR-175-startup-selected-core-storage-adapters.md)
requires coherent snapshots, atomic events/projections and equivalent adapter
behavior; it does not require whole-history replay on each read.
[ADR-160](../../adr/decisions/governance/ADR-160-oauth-connection-authorization-and-reauthorization-lifecycle-boundary.md)
requires replayable evidence and exact lifecycle/currentness checks. Changing
their implementation does not permit removing those guarantees. Any actual
change to ownership, durable contracts or lifecycle semantics must follow the
ADR workflow before implementation; this plan does not authorize such a change.

## Adversarial checks and remaining uncertainty

- Do not meet the count by omitting revocation, exact recipient, DNS, lease,
  grant, history or runtime checks. Test changes before dispatch and before
  publication, including concurrent writers and recognized history replacement.
- Do not treat a cached read as authority across a command, mutation, Core restart
  or presenter change. Test own-write visibility, rollback, savepoints and cache
  invalidation against the same transaction's facts.
- Do not replace 8,000 cheap statements with an unbounded history scan or a join
  whose result multiplies every operation by every effect. Measure rows,
  execution plans, CPU, round trips and elapsed time alongside query count.
- Unknown effects and unknown commits remain unknown. The 4 ms latency probe
  must become a successful single refresh after the correction, without adding
  a second token request or extending its deadline to hide the cost.
- Existing query-count tests cover individual graph/memo helpers, including
  effective batching there. They did not constrain the whole composed refresh.
  Focused functional passes therefore did not establish acceptable work budgets.
- The current checkpoint distinguishes complete disposable refreshes on SQLite,
  PostgreSQL, Oracle, MySQL and SQL Server from later focused identity/queue checks.
  The SQL Server native workflow now passes, while its read budget remains unmet.
  Real network contention,
  live multi-tab SQL traces, complete compaction, vector search and production
  load remain unmeasured in this audit.

The diagnostic packet retains the scripts, normalized counts, query plans, Shell
probes, source hashes and exact run commands. It is disposable R&D evidence, not
canonical release evidence. The packet's local path is recorded in the work
handoff; it contains no private conversation text, live credentials or callback
parameters.
