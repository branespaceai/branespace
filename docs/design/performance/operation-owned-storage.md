# Operation-owned storage: implementation and measurement

R&D, 2026-11-03. This is implementation evidence, not architecture authority.
ADR-175 owns selected storage; ADR-123 and its exact companion own Run admission,
settlement and cancellation. The owner approved this direction after the manual
Recall → model → Observe walkthrough.

**2026-11-05 standing:** the latest complete SQLite action is 30 operations,
614 executes and six batches. The ratchet follows that measured baseline; the
19-operation target remains open. Native request release retains one fresh
model/Context authority read without repeating the role resolution already owned
by provider entry. The [consolidated results](storage-performance-results-2026-10-31.md)
record verification scope and manual retest limits. The dated checkpoints below
retain their original evidence; earlier lower counts without native-consumption
authority do not establish a correct final implementation.

## 2026-11-05 consolidation checkpoint

Profile preparation now has one selected admitted reader. The duplicate ordinary
reader and test-only routing switch are removed. Native Web/Image currentness
uses one implementation: acquire complete facts, release the lease, run required
participant callbacks, then acquire fresh facts. Its parallel generic/candidate
implementations are removed. Native claim composition supplies an explicit command
factory and writer callback; it no longer recognizes a fast path through exact
private method identities. Command preparation stays outside the transaction.
The fixed command, canonical writes and receipt validation stay inside one writer.

The unchanged actual Web worker launch measures 18 acquisitions/21 database units
and 224 executes before, versus 14 acquisitions/15 units and 201 executes after;
both use two batches. Fixture setup and assertions are excluded. This is a launch,
not the full conversation-publication scenario. The pristine `911daeb20` baseline
has 8,355 verified blobs and no mismatches. Memory remains 30/614/6.

Evidence is `/private/tmp/brane-owner-consolidation-z1prd2qq/`. Profile checks pass
11/11; shared lifecycle, Memory handoff and Computer checks pass 24/24; the callback
phase module passes 13/13 with canonical delegations restored in its two native
fixtures. Web/Memory composition passes seven checks after allowing its synthetic
loopback server. Web/Image initially had 33 passes and one stale append-hook error;
the retargeted rollback check and added unowned-ledger-write check both pass.
Five native checks pass on each engine. PostgreSQL/MySQL ran before the subsequent
pure-command preparation move outside the writer; that final placement is also
checked on SQLite, Oracle and SQL Server. These are focused R&D checks.

Consolidation remains open. The native pre-claim delegation read is now removed
by the 2026-11-05 checkpoint below. Uncached Profile metadata now uses the same owned
observation path. Model compatibility branches and the older sequential
currentness composition still need closure before claiming one implementation.
The later `de361d1a7` checkpoint removes the lifecycle and Computer composition's
raw-participant paths; `6347aac53` removes the runtime-change model fallback, and
`071140281` checks phase ownership pins locally. The [review record](review-2026-11-05.md)
lists verification and remaining work. SQL density inside surviving writers remains open.

## Native claim and reporting checkpoint, 2026-11-05

Native Web/Image claim reads the delegation revision in its own serialized writer
and binds only that revision into the prepared inert command. A real intervening
delegation transition is covered; no separate pre-claim observation remains.
Native failure-report construction uses the invocation's captured history and the
same host reporter as model/embedding. The actual failure writer still admits
that history; connection scope and unknown-result classification are unchanged.

The same Web worker launch now measures **12 acquisitions/12 database units,
185 executes and two batches**, with no unattributed acquisition or observer error.
The earlier pristine `911daeb20` result was 18 acquisitions/21 units and 224 executes;
`482b7f027` measured 14 acquisitions/15 units and 201 executes. These are the same
launch action, excluding fixtures and assertions, not full conversation publication.
Memory was not remeasured for this checkpoint; its latest result remains 30/614/6.

Evidence: `/private/tmp/brane-native-claim-zl3csepg/`. Whole SQLite Web-search and
callback-phase modules pass 40/40; operational reporter checks pass 26/26; the new
real-worker reporter test passes after correcting its connection-free fixture
assertion. Three claim/reporting/rollback checks pass on each native engine.
Architecture checks pass 60/60. ADR-148's pre-existing 311-versus-300 line failure
was repaired by paragraph reflow only; normalized words are identical, now 283 lines.
Earlier failed diagnostics are retained. These are focused R&D checks, not release
qualification or a claim that all operation ownership is finished.

## Uncached Profile ownership checkpoint, 2026-11-05

Generation retention and operation ownership are now separate. An oversized
configuration retains only a cold recipe in the generation index; each prepared
consumer captures an immutable witness outside storage. The witness comparison
budget is derived from the already prepared data. Cached and uncached consumers
then share the same in-phase dependency observation, with no provider preparation
or nested storage acquisition. The model's cacheability fallback is removed.

Evidence: `/private/tmp/brane-profile-ownership-9i7kq5nj/`. The new regression first
reproduced provider preparation inside a read phase. The complete configuration
module passes 21/21 after repair. A real public model launch forced beyond the
retention budget passes through the same closed observations and Context path.
The combined launch/model/preparation/architecture run had 103 passes and one stale
`admitted_profile_reads` fixture hook left by `482b7f027`; the hook is removed and
that exact case plus 60 architecture checks pass. Whole-module reruns are tracked
with the subsequent November 5 regression review. No new performance claim follows.

## Reference and accounting

Use `SQLiteMemoryTests.test_memory_corpus_and_conversation_use_the_same_selected_database`.
Measure only `execute_function_tool_cli_turn`, after fixture/custody preparation
and before assertions. The synthetic worker recalls one seeded proposition,
invokes one embedding child and one main model, and declines new Memory during
Observe. The compactor uses the real context journal. No Computer effect occurs.

The trace at `/private/tmp/brane-sql-walkthrough-gm7pwgiz/execution.json` contains
2,017 Python executes and 22 batches. Its nine workflow steps are not database
operation measurements. It contains 158 explicit transaction starts and 356
SELECT/CTE submissions outside explicit transactions. The latter count names
submissions, not engine-internal table access or a claim about cursor overlap.

One logical storage operation is one coherent read acquisition or one transaction.
Count independent confirmation, nested sessions and receipt acquisitions separately;
a facade name cannot hide them. Native statements and transport protocol work stay
visible within their owner. Driver submissions are not wire round trips. Record
batch cardinality, opens/closes/live connections and uninstrumented latency
separately. Fixture work and exceptional reconciliation have separate budgets.

The census calls its measured counter `database_units`: each acquisition counts
at least once, plus any additional transaction/snapshot starts within it. Earlier
captures named this field `logical_operations`; those counts describe implemented
database boundaries, not distinct business operations or justified budget rows.

## Target normal-path operation map

The initial ceiling is 19 operations for this exact bounded scenario, on every
adapter, with the independently observable work below. This is a design budget,
not an achieved measurement or the theoretical minimum. Ordinary acknowledgements
and pure validation add zero operations. Combine adjacent writes where semantics
permit, then tighten the ceiling instead of adding categories.

| Owner operation | Reads | Transactions | Purpose |
| --- | ---: | ---: | --- |
| Worker admission | 1 | 0 | Run, turn, dependencies and input authority |
| Seal supplied text | 0 | 0 | In-memory handles under the worker/cancellation gate |
| Recall claim | 0 | 1 | Admit Move and Memory invocation; capture required facts |
| Recall generation callback | 1 | 0 | Provider-requested coherent generation snapshot |
| Query embedding claim / settle | 0 | 2 | Child admission, then known outcome and provenance |
| Recall corpus page callback | 1 | 0 | Snapshot metadata and bounded memory rows together |
| Recall settle and delivery | 0 | 1 | Outcome, trace, relation, Move terminal; serialized release |
| Model context inputs | 1 | 0 | Context and authority facts shared by pure validators |
| Context journal begin / progress / publish | 0 | 3 | Existing durable transitions around this fixture's compactor |
| Main model claim / settle and delivery | 0 | 2 | Admission and exact outcome; serialized release |
| Worker/Run terminal | 0 | 1 | Canonical terminal facts and Job/Run projection changes |
| Observe claim | 0 | 1 | Claim the one mandatory observation lane |
| Observe generation callback | 1 | 0 | Provider-requested coherent snapshot |
| Observe reserve / decline callback | 0 | 1 | Reservation and declined outcome in one transaction |
| Observe settle | 0 | 1 | Observation-lane terminal and invocation provenance |
| Turn publication | 0 | 1 | Output, graph and completed turn atomically |
| **Total** | **5** | **14** | **19 logical operations** |

Context journal transitions remain explicit until their publication semantics are
reviewed; the budget must not erase durable progress to lower a number. Additional
provider database callbacks, genuine child effects or pages have declared costs.
Changing this fixture's callback sequence to meet the budget is not an improvement.
Independent plugin apps use the same storage contracts without manufacturing a Run.

Review correction: the first version also placed notification publication in the
last transaction. ADR-169 says a missed best-effort notice cannot rewrite a
completed operation. Completion proof and publication now share one independent
writer. Its integration or separate justified operation budget is unresolved;
the 19-operation table is therefore not yet a complete accepted closeout budget.
Do not silently put notification failure into the completed turn's transaction,
or omit its database work from the measured total.

## Contract and migration rules

RunStorage owns Agent operations; selected-storage contracts own native realization.
Pass scoped detached facts explicitly. Pure validators perform no I/O. Never carry
a transaction through an embedding/model/network call, implicitly join arbitrary
plugin callbacks, or export raw Core SQL. Provider writes update/invalidate affected
facts within the operation.

Claim predicates include every applicable authority dependency, not just delegation
revision. Revocation after claim does not erase an admitted outcome. Settle records
it while preserving revocation and decides subsequent eligibility. Preserve the
cancellation/delivery gate through bounded enqueue. Retained settlement results do
not independently authorize later callbacks or disclosures.

Exact results become available only after acknowledged commit and scope cleanup.
Commit acknowledgement, logical cleanup and safe transport disposal are separate
facts. Unknown commit does not imply rollback. Known commit plus failed cleanup
permits neither replay nor unsafe continuation. Remove normal receipt rereads only
with the corresponding contract amendment; measure remaining distinct receipts
honestly until their owners are converted.

Complete an operation through all participants and remove its superseded path.
Do not add private structural fingerprints, silent fast-path fallbacks, ambient
transactions or permission-decision caches. Per-engine statement budgets remain
necessary: hundreds of queries inside one transaction still fail the objective.

## First converted storage operation

Shared canonical-event append serves embedding and inference provenance, including
Memory's embedding child. Memory's own conditional event writer remains to migrate.
Its budget is one writer acquisition and zero independent receipt snapshots on
normal success. ADR-175 permits its exact validated event after acknowledged
commit and confirmed cleanup. Remove the old receipt reader. This slice does not
yet convert whole Move claim/settle or meet the turn's 19-operation budget.

## Implemented and measured checkpoint, 2026-11-03

The same action now executes **1,810 statements plus 22 batches**, compared with
**2,017 statements plus 22 batches** in the manual walkthrough. The reduction is
207 executes (10.3%). This is an intermediate result, not an acceptable final
turn cost or completion of the operation plan. In particular, Observe is unchanged.

| Workflow step | Original executes | Current executes | Current batches |
| --- | ---: | ---: | ---: |
| Before first worker request | 139 | 128 | 0 |
| Seal text and deliver its handle | 35 | 0 | 0 |
| Recall request | 514 | 485 | 2 |
| Recall delivery | 35 | 29 | 0 |
| Model request, including context preparation | 487 | 446 | 4 |
| Model delivery | 35 | 29 | 0 |
| Worker completion and Run finalization | 126 | 116 | 0 |
| Automatic Observe | 345 | 345 | 0 |
| Turn publication and cleanup | 301 | 232 | 16 |
| **Total** | **2,017** | **1,810** | **22** |

Each execute is a Python native-driver submission, including transaction and
admission protocol statements. It is neither a table-access count nor an assertion
that each statement is a separate transaction. Batch cardinalities were not
captured by this walkthrough; 22 batches does not mean 22 affected rows.

The native-boundary ledger records 158 → 141 explicit transaction starts and
356 → 263 autocommit read submissions, with no unclosed transaction in either
action trace. The trace lacks named acquisition ownership, so these are not a
measured portable logical-operation total. Lowering statements within a surviving
acquisition does not establish that a whole operation has been converted.

The action opens/closes four physical connections, starts and ends with seven live
fixture-prepared connections, and peaks at nine. The original action opened five,
closed four, and increased live connections from seven to eight, peaking at ten.
Fixture preparation and cleanup are excluded from these figures. The full test's
115 opens/closes are not per-turn connection counts. Fixture ResourceWarnings
remain; this checkpoint does not establish that every connection leak is fixed.

The source-preserving capture and native-boundary analysis are in
`/private/tmp/brane-operation-ownership-7e2athsb/capture-reviewed/` and
`/private/tmp/brane-operation-ownership-7e2athsb/reviewed-metrics.json`.
The capture completed successfully, with no template/observer errors or source
changes during measurement. Subsequent changes before the native checkpoint were
limited to tests and documentation, not product code. Temporary raw evidence may
expire; this report preserves the measured totals and scope.

### What changed structurally

- Canonical-event commands return the exact validated Event after acknowledged
  commit and confirmed cleanup. Inference and embedding consumers no longer open
  a normal-success receipt snapshot. Unknown commit and failed cleanup remain
  distinct; neither authorizes replay or unsafe continuation.
- Pure worker text sealing and its handle delivery acquire no storage. Actual
  disclosure and effect callbacks retain their authority and cancellation gates.
- Model start now has one shared selected-storage writer for authority facts,
  Move allocation, selection, intent and child-start provenance. The parallel
  generic/closed implementations and their eligibility fingerprints were removed.
  Normal start no longer opens its own receipt snapshot; terminal receipts remain.
- Recall and Observe pair validation obtains one complete raw fact set. When
  invoked inside a Run operation, it uses that operation's session and exact scope
  rather than opening nested storage. Standalone consumers retain an owned read.
  Uncommitted facts cannot advance retained publication frontiers.
- The pure configured-model route check uses the existing Run storage operation
  for Profile facts. Its observation ends before participant callbacks. The
  Computer resource resolver is an actual plugin callback, so the surrounding
  currentness checks remain fresh and separate from this reuse.
- Turn publication proves the selected history and completed Run once, inside
  its existing writer. The duplicate read-only completion proof and independent
  configuration read were removed. Cancellation and contradictory terminal
  evidence still prevent publication.
- PostgreSQL, MySQL, SQL Server and Oracle allocate a Move sequence through the
  parent join rather than fetching the Run separately. Missing parents and native
  value fidelity retain focused contract coverage.

These changes use shared application/data-layer contracts. No feature behavior
moved into the kernel, no plugin gained a raw Core table interface, and no
standalone plugin app was made dependent on Agent Run custody.

### Latency and verification

After the native test runners finished, three fresh SQLite runs without the SQL
profiler took **1.898, 1.880 and 1.954 seconds** for the action only (median 1.898).
Lightweight wall-clock wrappers separate these phases; fixture work is excluded.

| Phase | Observed seconds, three samples |
| --- | ---: |
| Recall | 0.366–0.382 |
| Main model and context preparation | 0.581–0.611 |
| Observe | 0.205–0.215 |
| Recall and model delivery together | 0.059–0.063 |
| Other orchestration and publication | 0.643–0.686 |

These are synthetic-provider action timings, not Web Shell refresh or real model
latency. No comparable unprofiled original 2,017-execute baseline was captured,
so this report makes no latency-improvement claim. SQL-profiler elapsed times
must not substitute for these measurements. Samples and runner are
`/private/tmp/brane-operation-ownership-7e2athsb/latency.json` and `latency.py`.

The complete Memory workflow and the actual Computer-resolver observation-scope
regression passed on **SQLite, PostgreSQL, MySQL, SQL Server and Oracle**. The four
native engines each ran both tests against the final product source. Their
statements were not instrumented in this checkpoint; this establishes shared
behavior, not equal statement counts. The disposable runner, results and logs
are `run_native_reviewed.py`, `native-reviewed-results.json`, and
`native-reviewed/` under the same temporary evidence directory. No timeout was
increased. The native checkpoint is focused conformance, not release qualification.

Exact final commands, from the repository root:

```sh
.venv/bin/python /private/tmp/brane-operation-ownership-7e2athsb/capture-reviewed/capture.py
.venv/bin/python -m unittest tests.integration.agents.function_tools.native_storage.test_memory.SQLiteMemoryTests.test_profile_observation_ends_before_computer_resource_resolver
.venv/bin/python /private/tmp/brane-operation-ownership-7e2athsb/run_native_reviewed.py
.venv/bin/python /private/tmp/brane-operation-ownership-7e2athsb/latency.py
.venv/bin/python -m unittest tests.integration.agents.function_tool_preparation.profiles.test_profile_configuration tests.integration.agents.function_tools.storage.test_launch.SQLiteLaunchTests.test_public_launch_denies_compaction_revoked_between_context_observations tests.integration.agents.function_tools.storage.test_launch.SQLiteLaunchTests.test_public_launch_uses_closed_context_without_empty_retention_writer tests.architecture.governance.test_storage_baseline_adr tests.architecture.governance.test_accepted_identity_storage_adrs.AcceptedIdentityStorageAdrTests.test_decisions_pass_admission_and_reciprocal_spine tests.architecture.governance.test_accepted_identity_storage_adrs.AcceptedIdentityStorageAdrTests.test_storage_retains_semantics_without_sqlite_neutralization tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_core_consumers_receive_ports_instead_of_native_storage tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_kernel_does_not_import_concrete_layers tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_data_layer_does_not_import_app_bootstrap_or_surfaces tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_executable_plugin_sources_do_not_import_app_or_data_layer tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_executable_plugins_do_not_import_sibling_entrypoint_modules tests.integration.extensions.authorization.costs.test_sqlite_operations
.venv/bin/python -m unittest tests.architecture.governance.test_storage_baseline_adr tests.architecture.governance.test_accepted_identity_storage_adrs.AcceptedIdentityStorageAdrTests.test_decisions_pass_admission_and_reciprocal_spine
```

The combined focused command passed 37 of 38 tests. Its sole failure was the
ADR-175 text length limit; a redundant review instruction was removed, and the
final six-test ADR command passed. Full Profile behavior (20 tests), the two
real compaction checks, import/plugin boundaries and ledger tests passed. Earlier
slice checks covered the canonical-event outcome/cleanup matrix, atomic model
start, pair revocation and rollback, and publication cancellation/receipt faults.
The earlier pair/index regression run passed 47 tests.

Ruff passed for all 79 changed Python files. The scoped structural check passed
for those files and their 52 containing directories: no changed source exceeds
1,000 physical lines and no affected source directory exceeds 15 entries or mixes
files and subdirectories except the conventional package marker. This is not a
repository-wide structural or exhaustive-suite claim. No release artifacts,
dependent repository pins or canonical qualification evidence were generated.

### Review findings retained in the next work

An initial Profile reuse block covered all of `_read_composition`. Review traced
its Computer check to `resource_resolver.resolve()` and removed that reuse. The
corrected capture is 1,810, not the earlier 1,806. The new regression exercises
the real resolver and verifies that the reusable Profile observation has ended
before it runs. This does not claim that the resolver itself is outside all DB
transactions: that older boundary remains to be corrected.

A concurrent mutation probe could not establish a revocation result because its
independent writer failed while that read lease remained open. The failed probe
was preserved as diagnostic evidence, not counted as a passing authority test.
Separate real grant-revocation, cancellation, provisional rollback and callback
mutation tests remain the authority evidence for this slice.

Two compaction-revocation tests had patched a retired context-only acquisition
method and injected no mutation. They now patch the actual composed acquisition,
assert the mutation happened and verify that model dispatch is blocked. The
Profile model fixture also now initializes canonical Run/session provenance;
production admission was not relaxed to accept its formerly incomplete setup.

The next operation conversions must address:

1. Memory lane admission and corpus callbacks: the current trace still has 26
   scoped-grant snapshot acquisitions across Recall and Observe (156 executes
   including acquisition protocol and grant reads), plus runtime checks. Collect
   the required authority and generation facts once per actual operation and pass
   them to pure validators. Keep real provider callbacks outside host transactions.
2. Model request preparation and settlement: repeated complete currentness
   acquisitions, context journal work and terminal receipts remain. Preserve each
   real child effect and durable transition; remove repeated proofs within their
   owners. Authority at settle belongs in the serialized writer predicates.
3. Computer metadata preparation: move the actual resolver/readiness callbacks
   before native acquisition, then validate their returned identity and fresh
   durable facts inside the admitting operation. Publication-lock ordering must
   be checked together with native lease ordering; successful single-turn tests
   do not prove contention behavior.
4. Notification publication and complete accounting: resolve its best-effort
   transaction semantics, assign every acquisition to an operation, and keep all
   remaining database work visible in the portable budget.

Do not close this plan on the current reduction. The final gates remain the
complete operation map, small justified per-engine execute counts, meaningful
authority/failure tests, and uninstrumented consumer latency.

## Acquisition fence checkpoint — 2026-11-03

R&D only. The whole prior working tree was preserved in local WIP commit
`dd129000a` before installing this observer. The new product code is limited to
the default-off `BRANESPACE_RND_SQLITE_ACQUISITIONS=1` audit hook at SQLite's
managed and standalone acquisition entries. The listener, policy, phase naming,
native-call backstop and diagnostics live entirely in test support. The flag
alone emits audit events; enforcement requires the test listener. No production
storage contract, authority rule, plugin interface or transaction was changed.

The unchanged Memory fixture was measured from `execute_function_tool_cli_turn`
entry through return, including work before and between RunStorage phases.
Fixture setup, consent consumption and post-turn inspection are outside this
window. Two complete captures agreed:

| Counter | Verified ceiling |
| --- | ---: |
| Operation requests | 404 |
| Acquisitions: managed borrows plus direct native opens | 384 |
| Independent read/transaction starts | 404 |
| Acquisitions without diagnostic owner attribution | 0 |
| Acquisitions outside a named budget row | 308 |
| Python `execute()` | 1,810 |
| Python `executemany()` | 22 |

An operation request counts at least once per acquisition, plus every additional
explicit transaction start or autocommit SELECT/mutation submission on that
acquisition. Nested savepoints do not add a transaction; a top-level savepoint
does. Autocommit submissions are requests, not claims about SQLite's internal
cursor/snapshot lifetime. Protocol statements remain in the execute count.
Scripts and autocommit batches cannot establish a valid census. Independent
mutation actors have explicit attribution and are reported separately from Run
work; this baseline contains no such actor.

This is an accounting correction, not a product performance reduction. Four
direct SQLite coordination-file connections contribute eight operation requests
and 44 executes. They remain in both totals and are fence violations. Filtering
to the selected Core database would incorrectly report only 1,766 executes.

The largest actual consumer owners are:

| Acquisition consumer | Acquisitions |
| --- | ---: |
| `permission_read_session` | 76 |
| `observe_runtime_publications` | 70 |
| Mounted `require_current` | 63 |
| Memory `__observe_pair` | 32 |
| Profile `changes_since` | 23 |

The complete census has 304 unbudgeted managed acquisitions, four unmanaged
acquisitions, 40 additional acquisitions inside already-used operation instances,
21 repeated budget-row occurrences and 20 additional snapshots. These categories
overlap; adding them is not an operation count. Named phases do not grant an
unlimited acquisition allowance or hide helper-owned reads.

The committed ratchet asserts operation requests, acquisitions, read/transaction
starts, executes and batches against the ceilings above. Lower the constants in
`memory_operations.py` at every verified improvement checkpoint. It also asserts
successful completion of the original fixture, zero observer errors, zero missing
coverage, zero unattributed acquisitions, and the unchanged real corpus callback
sequence. The separate 19-operation test is an ordinary failing assertion: it is
neither skipped nor marked as an expected failure. Notification semantics remain
unresolved as described above; the target cannot be met by excluding that work.

Strict execution rejects the first acquisition, Profile `changes_since`, before
any turn SQL runs. Application error handling attempts two more acquisitions;
those are also rejected, and the latched violation fails the outer turn. Its
three attempted acquisitions and zero executes are incomplete failure evidence,
not a new performance baseline. Diagnostic stacks survive swallowed exceptions.

Focused checks:

```text
.venv/bin/python -m unittest tests.integration.extensions.authorization.costs.test_acquisition_fence tests.integration.extensions.authorization.costs.test_sqlite_operations
.venv/bin/python -m unittest tests.integration.extensions.authorization.costs.test_memory_budget
.venv/bin/python -m unittest tests.integration.agents.function_tools.native_storage.test_memory.SQLiteMemoryTests.test_memory_corpus_and_conversation_use_the_same_selected_database
```

The first command passed 21 tests. The budget module's ratchet passed; its
acceptance test failed with `404 > 19`, as required until the structural work is
complete. The original fixture also passes with the R&D flag off. Strict-mode
and census diagnostics are preserved under
`/private/tmp/brane-acquisition-fence-novq0q4p/`. Ruff passed for the five changed
Python files. Native engines and exhaustive suites were not run: no whole
operation has been converted in this instrumentation checkpoint.
The flag-off fixture emitted an unclosed-SQLite-connection `ResourceWarning`;
its passing assertion is not a connection-cleanup qualification.

The behavioral resolver regression is restored in
`test_real_recall_revocation_during_resolver_blocks_following_effect`. After the
real resource resolver executes, its return to the host is held while an
independent thread revokes the exact `memory.recall` grant through
`ScopedPermissionGrantService.revoke`. After writer cleanup, a new snapshot
reconciles the revoked projection with canonical authority and verifies the
increased event revision. Only then may the resolver return. The test proves the
mutation completed at that boundary and asserts that neither Memory nor the
model was invoked and the turn did not complete successfully. No synthetic
Profile event, patched authority result or failed mutation substitutes for this.

```text
.venv/bin/python -m unittest tests.integration.agents.function_tools.native_storage.test_memory.SQLiteMemoryTests.test_real_recall_revocation_during_resolver_blocks_following_effect tests.integration.agents.function_tools.native_storage.test_memory.SQLiteMemoryTests.test_profile_observation_ends_before_computer_resource_resolver
```

Both tests passed on SQLite. This restores behavioral authority coverage; it
does not prove the resolver is outside every native lease. That ownership defect
and the 404-to-19 operation conversion remain open. No native-engine run or
performance reduction is claimed for this test-only follow-up.

## Joint Memory authority and retained embedding checkpoint — 2026-11-03

R&D continuation from `2b5aeb7aa`. The same complete Memory turn, corpus callback
sequence and fixture exclusions remain in force. This checkpoint removes
independent grant acquisitions from the claimed Memory lanes; it does not finish
the 19-operation conversion.

The lane's existing runtime, dependency, settings and exact-grant selectors now
feed one `memory_participant_facts` acquisition. The already-admitted lane validates
its own identity seals against those facts, rather than reconstructing a prepared
plan with different identity tokens. The outer flow callback completes before
this observation. No permission result survives that callback. Changed or absent
retained frontiers still use the full selected read and the same lane validator.

Embedding execution now retains the definition resolved earlier in that same
invocation for profile callers as well as joined-parent callers. Each subsequent
check reads current route, metadata-dependency and exact-grant evidence together.
Provider callbacks remain outside those reads. Historical compatible vector-space
bindings retain their matching currentness seal, so reuse does not reject a
previously valid compatible binding. Request construction moved unchanged into
the existing embedding contract dispatcher to keep the executor within the
source-size limit.

Both changes use existing engine-independent application and storage contracts.
There is no new kernel abstraction, plugin privilege, SQL interface, authority
cache or engine-specific business rule.

Two final-shape census captures agreed:

| Counter | Previous checkpoint | Current fixed ceiling |
| --- | ---: | ---: |
| Logical operation requests | 404 | 316 |
| Acquisitions | 384 | 296 |
| Independent read/transaction starts | 404 | 316 |
| Unbudgeted acquisitions | 308 | 220 |
| Python `execute()` | 1,810 | 1,593 |
| Python `executemany()` | 22 | 22 |
| Unattributed acquisitions / observer errors | 0 / 0 | 0 / 0 |

The intermediate joint-Memory change measured 334 operations, 314 acquisitions
and 1,636 executes. Retaining the embedding definition removed another 18
acquisitions and 43 executes. The permission-reader owner fell from 76 to eight
acquisitions: all 52 separate Memory grant acquisitions disappeared, and two
repeated embedding preparations no longer perform another 16. The initial
embedding preparation still owns eight acquisitions and needs consolidation.
The four direct coordination-file connections, their eight operations and 44
executes remain counted. No timing limit or fixture was relaxed.

The fixed ratchet is lowered to 316/296/316/1,593/22. It passes. The ordinary
19-operation acceptance assertion **fails with `316 > 19`**; it is still neither
skipped nor an expected failure. There remain 216 unbudgeted managed acquisitions,
four unmanaged acquisitions, 40 extra acquisitions inside an operation instance,
21 repeated budget rows and 20 extra snapshots. These categories overlap.

Three alternating, unprofiled runs of the checkpoint and current source measured
only `execute_function_tool_cli_turn` entry through return. Every original
fixture passed. Before: 2.024, 2.125, 2.008 seconds; after: 1.928, 1.854, 1.875
seconds. Median: 2.024 → 1.875 seconds, about 7.4% lower. This is a small local
sample of this turn, not a Web Shell or native-engine latency claim; phase latency
remains to be measured as whole budget rows are converted.

Focused verification used these exact test targets:

```text
.venv/bin/python -m unittest tests.integration.agents.function_tools.native_storage.test_memory.SQLiteMemoryTests.test_profile_lane_authority_shares_facts_without_repreparing_the_lane tests.integration.agents.function_tools.native_storage.test_memory.SQLiteMemoryTests.test_profile_lane_authority_full_read_preserves_admitted_identity_seals tests.integration.agents.function_tools.native_storage.test_memory.SQLiteMemoryTests.test_embedding_definition_is_resolved_once_during_the_turn tests.integration.agents.function_tools.native_storage.test_memory.SQLiteMemoryTests.test_embedding_dependency_settings_change_during_outer_callback_blocks_dispatch tests.integration.agents.function_tools.native_storage.test_memory.SQLiteMemoryTests.test_real_recall_revocation_during_resolver_blocks_following_effect tests.integration.agents.function_tools.native_storage.test_memory.SQLiteMemoryTests.test_profile_observation_ends_before_computer_resource_resolver
BRANESPACE_MEMORY_PLUGIN_SOURCE=/Users/ivansivak/dev/projects/branespace_plugins/memory .venv/bin/python -m unittest tests.integration.memory.profile_coordination.test_closed_participant_read
.venv/bin/python -m unittest tests.integration.memory.profile_data.operation_facets.test_memory_profile_operation_database_facets.MemoryProfileOperationDatabaseFacetTests.test_observe_grant_revocation_blocks_next_transaction_before_callback tests.integration.memory.profile_data.operation_facets.test_memory_profile_operation_database_facets.MemoryProfileOperationDatabaseFacetTests.test_cross_lane_substitution_is_rejected_before_database_open
.venv/bin/python -m unittest tests.integration.models.embedding.test_bound_model_embedding_invocations tests.integration.models.embedding.test_model_embedding_provider_artifact_compatibility.ModelEmbeddingProviderArtifactCompatibilityTests.test_bound_child_inspection_accepts_fresh_legacy_compatible_binding
```

These groups passed six, 16, two and 25 tests respectively. The first regression
triples the pure lane validator and asserts exactly one native read owner and one
fact acquisition, with independent sessions and runtime reads forbidden. A
forced full-read case validates both Recall and Observe identity seals. Normal
owner grant revocation and settings publication prevent the following effect.
The complete budget class ran through `unittest.TextTestRunner` with its census
saved to `final-census.json`; the ratchet passed and acceptance failed as above.

```text
.venv/bin/python -m unittest tests.architecture.models.embedding.test_bound_model_embedding_architecture tests.architecture.memory.test_memory_runtime_boundaries tests.architecture.repository.test_import_and_core_boundaries
.venv/bin/python -m unittest tests.architecture.memory.test_memory_runtime_boundaries.ArchitectureBoundaryTests.test_memory_provider_database_composition_is_confined_to_exact_memory_bridges
```

The architecture group passed 52 of 53 checks initially. The one failure was
reproduced on the unchanged checkpoint: the exact-path bridge allowlist omitted
the existing `plans/participant_facts.py` database-facet consumer. That Memory-only
host owner is now listed explicitly; the failed check passed when rerun. No
cross-plugin, concrete-adapter or public-facet exception was added. Ruff and
scoped structure checks passed for the changed source/test directories.

The broader `test_model_embedding_published_route` module passed nine of 12
tests. Three tests still access the removed private
`SQLiteProfilePreparationChangeReader._connection` attribute. All three failures
were reproduced unchanged against the checkpoint archive. They were not weakened
or counted as passes. The baseline unclosed SQLite `ResourceWarning` also remains
unresolved. Native engines and release qualification were not run: this removes
helper-owned reads but does not yet convert a complete budget row.

Evidence, exact logs, census and alternating latency results are under
`/private/tmp/brane-acquisition-fence-novq0q4p/`. The next ownership targets are the
remaining mounted-currentness consumer (61 acquisitions), runtime observations
(34), Memory pair currentness (32) and Profile preparation (23). Four corpus
callbacks still each take five acquisitions and six cuts; their generic callback
guards and surrounding lane checks must move into the declared operation owner.
The bound callback witnesses and authority rules in ADR-175 still apply; simply
removing those checks is not an operation conversion.

## Memory callback ownership checkpoint — 2026-11-03

R&D continuation from `6f3d9eaa5`. Profile database handles now use the loaded
release's captured canonical coordinates. Construction, activation and local
identity checks open no storage and confer no database access. The first actual
callback checks current authority after the generation fence and native admission.
Profile and standalone Memory operations share the same controller lifetime.

Observe callbacks acquire their exact grant, runtime and metadata facts inside
the existing serialized writer. Competing Core authority changes cannot pass
that writer before its commit. Local custody checks remain before commit and
release. Plugin code receives only its scoped corpus view. No database session,
SQL interface or reusable authorization is added to the plugin contract.

Both Observe callbacks now meet one acquisition and one transaction each.
`observe.generation` uses a writer because the existing Observe callback API
permits writes; it is not reported as a readonly snapshot. Recall still takes
three acquisitions per callback: its original read/confirmation and release
authority are not removed by this checkpoint.

| Counter | Previous checkpoint | Current fixed ceiling |
| --- | ---: | ---: |
| Implemented database units | 316 | 242 |
| Acquisitions | 296 | 228 |
| Read/transaction starts | 316 | 242 |
| Unbudgeted acquisitions | 220 | 164 |
| Python `execute()` | 1,593 | 1,496 |
| Python `executemany()` | 22 | 22 |
| Unattributed acquisitions / observer errors | 0 / 0 | 0 / 0 |

The same complete turn and original corpus action sequence passed. The ratchet
now also asserts one acquisition and one cut for each Observe callback. The
19-operation acceptance assertion remains red (`242 > 19`). The four direct
coordination-file connections and their work remain included. No fixture,
timing limit or acceptance target was reduced.

Native commit outcome is now recorded separately from transport cleanup. A
cleanup failure after acknowledged commit withholds continuation and revokes
the callback context while preserving `known_committed`; it cannot turn the
write into a known rollback or authorize replay. Changed metadata is checked
against the selected embedding dependencies, so unrelated plugin changes remain
valid. Transaction observations never advance retained frontiers. A completed
read publishes only after its original lease closes successfully.

Focused verification:

```text
BRANESPACE_MEMORY_PLUGIN_SOURCE=/Users/ivansivak/dev/projects/branespace_plugins/memory .venv/bin/python -m unittest tests.integration.memory.profile_coordination.test_closed_participant_read tests.architecture.models.embedding.test_bound_model_embedding_architecture tests.architecture.memory.test_memory_runtime_boundaries tests.architecture.repository.test_import_and_core_boundaries tests.architecture.governance.test_storage_baseline_adr
.venv/bin/python -m unittest tests.integration.agents.function_tools.native_storage.test_memory.SQLiteMemoryTests.test_observe_grant_revoked_before_writer_admission_blocks_corpus_callback
.venv/bin/python -m unittest tests.integration.memory.provider_database.test_memory_provider_database_facet.SQLiteMemoryCallbackTests
.venv/bin/python -m unittest tests.integration.substrate.restore.contracts.test_memory_participant_facts.SQLiteMemoryParticipantFactsTests
```

The first group passed 76 checks after correcting the metadata/frontier
regression. Focused callback and writer-fact checks passed. A normal scoped-grant
revocation committed on another thread after lease acquisition, before writer
admission, blocks the first corpus action. Failed cleanup leaves read frontiers
unchanged, and rollback preserves the committed writer frontier. Ruff, diff
whitespace and affected Python directory/file structure checks passed.

The complete Memory workflow, normal revocation-before-writer-admission test and
exact writer-scope/rollback contract each passed on PostgreSQL, MySQL, SQL Server
and Oracle. Three checks per engine took 73.092, 70.720, 94.510 and 103.874 seconds
respectively. PostgreSQL/MySQL preceded the final engine-independent metadata
regression correction; that correction passed the SQLite real-plugin tests.
The disposable SQL Server and Oracle checks used the corrected validator. This
is focused conformance evidence, not release qualification.

The older `test_memory_profile_provider_database_admission` fixture is still
incompatible with the existing required `corpus_binding` argument: twelve errors
and one dependent concurrent-test failure. The missing-argument error was
reproduced on the unchanged `2b5aeb7aa` archive. These failures are not passes;
the new tests exercise the actual selected callback interface. The previously
recorded private-attribute embedding tests and SQLite ResourceWarning remain open.

Evidence is under `/private/tmp/brane-memory-callback-iaemvj19/`: final census,
focused test logs, native launchers/logs and three unprofiled action-only latency
samples. With the native runners stopped, total times were 1.919, 1.934 and
1.870 seconds (median 1.919). Median Recall/model/Observe times were 0.271/0.671/
0.111 seconds. This small local sample establishes current phase costs; it does
not establish a latency improvement over the prior checkpoint. The operation
conversion remains incomplete. The largest remaining
owners include Run reads (40 acquisitions), Memory pair currentness (32), mounted
currentness (25), Profile change readers (23), and Run currentness facts (22).
The next work must compose their pure checks inside the actual operation and
keep real provider callbacks outside its storage lifetime.

## Memory facts join Run currentness — 2026-11-03

R&D continuation from `14c9ae446`. Recall and Observe now contribute their exact
grant selectors and runtime cursor to the existing Run currentness acquisition.
The Memory owner applies its existing policy to those detached raw facts without
opening another session. An earlier shared cursor must cover the complete Memory
dependency suffix; later or contradictory cursors and missing grants fail closed.
The same validation still serves standalone Memory callers.

Both fresh Run observations surrounding a real participant callback include the
Memory facts. A normal grant revocation committed during that callback blocks
the following model effect. The Memory-bound path also uses the existing shared
Run parent facts and mounted-runtime observation; merely attaching Memory no
longer forces those owners back to separate reads. No provider callback receives
a database session or a retained authorization verdict.

| Counter | Previous checkpoint | Current fixed ceiling |
| --- | ---: | ---: |
| Implemented database units | 242 | 209 |
| Acquisitions | 228 | 195 |
| Read/transaction starts | 242 | 209 |
| Unbudgeted acquisitions | 164 | 134 |
| Python `execute()` | 1,496 | 1,269 |
| Python `executemany()` | 22 | 22 |
| Unattributed acquisitions / observer errors | 0 / 0 | 0 / 0 |

The census field `logical_operations` counts implemented database units: each
acquisition counts at least once, with additional snapshots/transactions counted
separately. It does **not** mean 209 distinct business operations. The semantic
target remains the same 19 named budget rows, and acceptance remains red. The
unchanged full fixture and corpus actions passed; the fixed ratchet was lowered
from this verified capture. The four direct coordination-file connections remain
included. These are partial owner-composition changes, not an acceptable final
budget or a latency improvement claim.

Focused checks passed:

```text
.venv/bin/python -m unittest tests.integration.memory.profile_coordination.test_pair_currentness_snapshot
.venv/bin/python -m unittest tests.integration.agents.function_tools.native_storage.test_memory.SQLiteMemoryTests.test_memory_corpus_and_conversation_use_the_same_selected_database tests.integration.agents.function_tools.native_storage.test_memory.SQLiteMemoryTests.test_profile_observation_ends_before_computer_resource_resolver tests.integration.agents.function_tools.native_storage.test_memory.SQLiteMemoryTests.test_real_recall_revocation_during_resolver_blocks_following_effect tests.integration.agents.function_tools.native_storage.test_memory.SQLiteMemoryTests.test_run_facts_recheck_memory_grants_after_real_participant_callbacks
.venv/bin/python -m unittest tests.integration.agents.function_tools.storage.test_launch.SQLiteLaunchTests.test_public_launch_uses_closed_model_observations tests.integration.agents.function_tools.storage.test_launch.SQLiteLaunchTests.test_public_launch_denies_grant_revoked_between_model_observations tests.integration.agents.function_tools.storage.test_launch.SQLiteLaunchTests.test_public_launch_denies_compaction_revoked_between_context_observations tests.architecture.memory.test_memory_runtime_boundaries
```

The groups passed 22, four and seven tests respectively. Malformed composed-fact
coverage was then expanded and rerun separately. Native engines were not rerun
for this partial conversion; all changed composition uses the existing shared
typed fact contracts. Existing fixture failures recorded above remain open.
Evidence is in `/private/tmp/brane-memory-callback-iaemvj19/`, including
`shared-run-census.json` and the `pair-*` / `shared-run-*` test logs.

The remaining 22 combined Run fact acquisitions expose another structural
multiplier: native prompt measurement, Context preparation/journaling and model
dispatch repeatedly invoke the complete Run currentness callback. That callback
acquires facts twice around participant callbacks. Removing independent child
reads alone cannot resolve this: actual effect/commit owners must take custody
of their checks, and pure preparation must consume the operation's facts.

## Pure Context checks and one-snapshot fact acquisition — 2026-11-03

R&D continuation from `99682d5ca`. Pure local Context preparation with no retained
tool-result source now consumes one fresh combined Run/model/Memory/Context read.
It no longer invokes the Computer resource resolver on each preparation check.
Actual model-role admission still brackets its participant callbacks with fresh
authority observations. Remote-parent and retained-source callbacks remain where
selected. The inert RunStorage constructor no longer opens an empty setup phase.

SQLite and PostgreSQL now compare retained dependencies and load any missing facts
inside the same snapshot. The previous warm-probe-then-cold-snapshot path is gone.
PostgreSQL's fixed callback-free reader owns its native transaction directly;
its pure child readers use that owner's witness without repeated transaction-state
SQL. Generic callback phases retain their native transaction/mutation checks.
On both adapters, an unchanged retained fact read costs three driver executes:
BEGIN, the combined admission/change query, and ROLLBACK. Cold reads add their
payload queries within that snapshot. Native cleanup still precedes publication.

| Counter | Previous checkpoint | Current fixed ceiling |
| --- | ---: | ---: |
| Implemented database units | 209 | 195 |
| Acquisitions | 195 | 184 |
| Read/transaction starts | 209 | 195 |
| Unbudgeted acquisitions | 134 | 132 |
| Python `execute()` | 1,269 | 1,260 |
| Python `executemany()` | 22 | 22 |
| Unattributed acquisitions / observer errors | 0 / 0 | 0 / 0 |

The unchanged full SQLite fixture passed. The ratchet now additionally asserts
one acquisition and one cut for every combined currentness-fact read. Cold, warm
and independently revoked facts each pass the strict acquisition fence. The
19-operation acceptance gate remains red; these are database units, not distinct
business operations. Every direct coordination-file acquisition remains counted.

Focused authority checks passed for compaction/model revocation at native
consumption, revocation after a participant callback, and normal Memory-grant
revocation during the actual Computer resolver. PostgreSQL passed nine focused
checks in 54.862 seconds, including the full Memory workflow, the three-execute
retained reads, projection-only invalidation, failed-cleanup rejection, callback
revocation, transaction replacement and rolled-back temporary DML. Its disposable
container was removed. MySQL, Oracle and SQL Server were not rerun for this
checkpoint; their fixed native snapshot paths did not change.

Final focused verification passed 53 checks:

```text
.venv/bin/python -m unittest tests.architecture.governance.test_storage_baseline_adr tests.architecture.repository.test_import_and_core_boundaries tests.integration.models.context.test_currentness.ClosedContextApplicationTests.test_cold_warm_and_changed_context_facts_use_one_native_snapshot tests.integration.agents.function_tools.storage.test_launch.SQLiteLaunchTests.test_public_launch_uses_closed_model_observations
.venv/bin/python /private/tmp/brane-context-owner-9bldau85/native/postgresql.py
```

The second command selects the nine PostgreSQL checks listed in its preserved
launcher. Ruff and diff whitespace passed; the changed Python files and their
immediate directories satisfy the source-line, entry-count and layout limits.

Three alternating unprofiled baseline/current pairs timed only the same complete
turn, excluding fixture construction, assertions and SQL instrumentation. The
exact baseline was an archive of `99682d5ca`. Median total time was 1.797 → 1.645
seconds; median model/context phase was 0.657 → 0.502 seconds. Recall and Observe
were essentially unchanged. These six local samples show an improvement for this
fixture, not a production or Shell latency claim. No containers or other test
runners were active during these timings.

Evidence: `/private/tmp/brane-memory-callback-iaemvj19/context-one-cut-census.json`,
the adjacent `context-one-cut-*` logs, and
`/private/tmp/brane-context-owner-9bldau85/` (paired timing data, archived baseline,
native launcher and logs). The initial PostgreSQL check exposed nine executes
instead of three; its failure log is preserved separately from the corrected run.
Previously recorded fixture failures and SQLite ResourceWarnings remain open.

## Shared Move claim and settlement receipts — 2026-11-03

R&D continuation from `2b51e171c`. Shared Memory/model/Computer/native Move
lifecycle construction and acknowledged-prefix staging now open no database.
The claim writer validates the complete durable prefix. Exact T1/T2 receipt
validation runs inside the original writer, without separate normal readbacks.
Native mutation/transaction witnesses prevent a receipt validator from writing,
including a write hidden behind a savepoint rollback.

Computer and artifact custody acknowledgements are separate local notifications,
sent only after acknowledged commit and confirmed cleanup. Validation cannot set
the flags that release an effect or confirm settlement. A failed T1 validation
rolls back before dispatch. A failed T2 validation preserves the already attempted
effect's uncertainty and forbids replay. Lost acknowledgement and committed work
with failed cleanup withhold continuation. Delivery authority and aggregate Run
receipts retain their distinct owners. ADR-122/123/175 and the exact ADR-123
companion record the coordinated bounded amendment.

| Counter | Previous checkpoint | Current fixed ceiling |
| --- | ---: | ---: |
| Implemented database units | 195 | 187 |
| Acquisitions | 184 | 176 |
| Read/transaction starts | 195 | 187 |
| Unbudgeted acquisitions | 132 | 124 |
| Python `execute()` | 1,260 | 1,238 |
| Python `executemany()` | 22 | 22 |
| Unattributed acquisitions / observer errors | 0 / 0 | 0 / 0 |

The unchanged full SQLite fixture and its lowered ratchet pass. The ratchet also
rejects reintroduction of `move.initial`, `move.prefix`, `move.intent.readback` and
`move.terminal.readback` acquisitions. The target remains 19; it is not met.
Recall claim still contains seven acquisitions: one writer, two Profile checks,
one mounted-runtime check and three prepared-Memory runtime checks. Removing
receipt boundaries does not resolve those nested owners or justify the total.

The same full Memory scenario and a real receipt-validator DML fault pass on
PostgreSQL (2 tests, 25.539 s), MySQL (2, 51.098 s), Oracle (2, 82.563 s) and
SQL Server (2, 70.769 s). All owned disposable containers were removed. No native
timeout or fixture workload was changed. These are focused contract checks,
not per-engine SQL-count captures or release qualification.

Focused SQLite checks cover shared prefix/receipt ownership, real Computer
custody and cancellation, artifact settlement, grant revocation during the real
resource resolver, rolled-back validator DML, lost acknowledgement and failed
cleanup. The final shared-prefix plus Context-fact group passes 11 tests, the
real Computer operation group passes three, and the amended ADR checks pass seven.
Earlier focused groups pass 21 and 10 tests. The adversarial group passed its
12 relevant checks; its three Computer-fixture errors were fixed by assigning
fixture resources to the enclosing test cleanup, then those three tests passed.
The shared-prefix fixture's previously missing `phase_session` delegation was
also repaired. Source mutation, grant and plugin boundaries remain exercised.

Commands and preserved diagnostic logs include:

```text
.venv/bin/python -m unittest tests.integration.agents.runs.sequential.execution.test_shared_move_prefix tests.integration.models.context.test_currentness.ClosedContextApplicationTests.test_cold_warm_and_changed_context_facts_use_one_native_snapshot
.venv/bin/python -m unittest tests.architecture.governance.test_storage_baseline_adr
.venv/bin/python -m unittest tests.integration.extensions.authorization.costs.test_acquisition_fence tests.architecture.governance.test_storage_baseline_adr tests.architecture.repository.test_repository_architecture_policy tests.architecture.repository.test_import_and_core_boundaries
```

The last group ran 78 checks: 76 passed, with two existing repository-wide
failures: unsorted test-tier module assignments, and structural policy violations
including expired exceptions, existing mixed directories and oversized fixtures.
Those unrelated files and policy limits were not changed. Ruff, diff whitespace,
and changed Python file/immediate-directory structural checks pass. Existing
SQLite fixture ResourceWarnings remain. Exhaustive product/release gates were
not run.

Three alternating unprofiled baseline/current pairs used an exact `2b51e171c`
archive and timed only the full turn. Total medians were 1.595 → 1.578 seconds;
Recall medians were 0.246 → 0.241 seconds. This small sample does not establish
a latency improvement. Fixtures, assertions and SQL instrumentation were excluded;
no native containers or other test runners were active during these timings.

Evidence: `/private/tmp/brane-move-owner-census-final.json` and
`/private/tmp/brane-move-owner-*.log`. The native launchers, exact selected tests,
logs, archived baseline and paired timings are under
`/var/folders/wk/6xxrr_7n3d9523zqxkz9trdr0000gn/T/brane-move-receipts-2xkrbefa/`.

## Recall claim owns its metadata observations — 2026-11-03

R&D continuation from `592c83eb4`. Recall's `move.intent` writer now supplies
Profile, mounted-runtime and prepared-Memory metadata observations. Profile
observation contexts close before the Computer resource resolver. The resolver
receives neither storage access nor retained authority; readonly boundaries still
obtain fresh observations around actual callbacks. The Memory claim and its pure
fanout preparation consume one runtime observation in the existing writer.

Joined runtime observations never advance shared publication cursors or sticky
invalidations. An actual activation event inside the writer rejects the affected
participant, but rolling back that writer leaves the published frontier unchanged.
The same metadata composition applies to every selected storage adapter. Each
adapter uses the existing combined admission/frontier program for writer metadata;
immutable read phases reuse their already-proved admission. Generic writers reuse
their exact history proof while native scope and writer exclusion remain held.
No feature-plugin interface or storage-engine selection behavior changes.

| Counter | Previous checkpoint | Current fixed ceiling |
| --- | ---: | ---: |
| Implemented database units | 187 | 172 |
| Acquisitions | 176 | 161 |
| Read/transaction starts | 187 | 172 |
| Unbudgeted acquisitions | 124 | 121 |
| Python `execute()` | 1,238 | 1,229 |
| Python `executemany()` | 22 | 22 |
| Unattributed acquisitions / observer errors | 0 / 0 | 0 / 0 |

The ratchet now asserts one acquisition and one cut for `recall.claim`, formerly
seven. These are physical ownership improvements, not a claim that this row's
statement work is finished: its executes fell only from 56 to 54. It still reads
Run and Move rows four times each and Job and Move-list rows three times each.
Ten composed fact queries also remain in that writer. Shared operation facts and
the mutations that invalidate them must replace these repeated reads; one writer
alone does not satisfy the SQL objective. The full-turn target remains 19 and is
not met. Its remaining 161 acquisitions include 30 Run reads, 15 Profile reads,
13 combined currentness reads and 12 Memory participant-fact reads.

The final SQLite ratchet passes in 37.591 seconds, including SQL instrumentation.
Six focused checks pass for the single claim writer, real grant revocation during
the resource resolver, Profile observation ending before that resolver, receipt
validator DML rollback, provisional publication rollback and exact history reuse.
The import/plugin-boundary and acquisition-fence group passes 65 checks:

```text
.venv/bin/python -m unittest tests.integration.extensions.authorization.costs.test_memory_budget.MemoryOperationBudgetTests.test_memory_turn_does_not_regress
.venv/bin/python -m unittest tests.integration.substrate.restore.native.test_history.SQLiteStorageHistoryTests.test_history_reader_reuses_only_its_live_admitted_owner tests.integration.agents.function_tools.native_storage.test_memory.SQLiteMemoryTests.test_recall_claim_uses_only_its_writer tests.integration.agents.function_tools.native_storage.test_memory.SQLiteMemoryTests.test_real_recall_revocation_during_resolver_blocks_following_effect tests.integration.agents.function_tools.native_storage.test_memory.SQLiteMemoryTests.test_profile_observation_ends_before_computer_resource_resolver tests.integration.agents.function_tools.native_storage.test_memory.SQLiteMemoryTests.test_receipt_validator_write_rolls_back_before_recall_effect tests.integration.extensions.runtime_core.test_published_currentness.PublishedCurrentnessTests.test_writer_observation_neither_borrows_nor_publishes_rolled_back_changes tests.integration.extensions.authorization.costs.test_memory_budget.MemoryOperationBudgetTests.test_memory_turn_does_not_regress
.venv/bin/python -m unittest tests.architecture.repository.test_import_and_core_boundaries tests.architecture.memory.test_memory_runtime_boundaries tests.integration.extensions.authorization.costs.test_acquisition_fence
```

The first grouped run passed the six behavior checks but failed its instrumented
ratchet during observer teardown. The actual turn succeeded. Diagnostics traced
three already-closed native handles to the fixture seed helper, which created a
selected storage owner without closing it explicitly. Generator cleanup could
then close its transports while native profiling was reentrant. The helper now
uses `conversation_storage_scope`; no scenario input, callback, assertion, budget
or product-call exclusion changes. Two subsequent ratchet runs pass with zero
observer errors. The test now exposes incomplete-capture diagnostics instead of
hiding them behind a generic assertion.

All four native adapters pass the full Memory turn, single-writer claim, real
resolver-time grant revocation, and receipt-validator DML fault. PostgreSQL also
passes exact history reuse (5 tests, 53.568 s), as do MySQL (5, 125.976 s) and
Oracle (5, 186.301 s). SQL Server passes the four Memory checks, then its history
check fails in existing restore preparation after the new writer assertions
passed (5 checks, 171.219 s). The exact `592c83eb4` baseline independently fails
at the same restore preparation: snapshot admission rejects the drained namespace
(1 check, 14.803 s). This separate issue remains open. All disposable containers
were removed. These are native contract checks, not native SQL-count captures or
release qualification; no timing limit was raised.

Additional focused preparation coverage ran 45 checks: 20 passed, 24 native-only
checks skipped, and one outdated deferred-owner shape assertion failed. That
failure also reproduces on the baseline. The broader runtime/Profile group ran
56 checks with eight errors, all independently reproduced on the same baseline:
seven publication fixtures and one obsolete private coordination hook. Their
diagnostics remain preserved; they are not reported as passing. Ruff, diff
whitespace, and changed Python file/immediate-directory structural checks pass.
Other previously recorded fixture ResourceWarnings and repository policy failures
remain open; exhaustive suites and release gates were not run.

Three alternating baseline/current timing pairs excluded fixture construction,
assertions and SQL instrumentation. With native test containers removed, median
full-turn time was 1.685 → 1.681 seconds and Recall was 0.261 → 0.258 seconds.
These essentially unchanged samples establish no latency improvement. The exact
baseline remained `592c83eb4`; its fixture was not rewritten for the comparison.

Evidence: `/private/tmp/brane-claim-owner-s14p8adr/` contains paired baseline/current
call captures, final acquisition evidence, observer failure and correction logs,
native launchers and tests, the exact baseline archive, and baseline-failure
reproductions. Focused logs are `/private/tmp/brane-claim-owned-*.log`.

## Observe writers own their receipts — 2026-11-03

R&D continuation from `8379c03f9`. Four Observe persistence writes now validate
their exact receipts inside their owning serialized transaction. Memory intent
and outcome writes each use one acquisition instead of a writer, confirmation,
receipt reader and confirmation. Observation claim no longer opens a subsequent
receipt snapshot. Observation terminal validates its supplied Memory facts and
its receipt inside its own writer. No transaction spans provider execution.

| Persistence command | Previous acquisitions | Current acquisitions |
| --- | ---: | ---: |
| Memory Observe intent | 4 | 1 |
| Memory Observe outcome | 4 | 1 |
| Observation-lane claim | 3 | 1 |
| Observation-lane terminal, including Memory-fact validation | 5 | 1 |
| **Total** | **16** | **4** |

Native mutation checkpoints bracket the precondition and receipt validators;
even savepoint-rolled-back writes reject the command. Exact receipts cannot
escape before acknowledged commit and confirmed cleanup. Missing cleanup proof
withholds continuation; a committed fact is not relabeled rollback or retried.
The coordinated ADR-123/175 amendment, decision spine, exact companion and
executable governance checks record the observation-receipt ownership change.
The same code serves every selected adapter and independent Memory callers.

One native-guarded invocation interval also retains its combined parent rows
instead of querying them twice. Consumers receive detached copies; changed
native state, storage revision, reader, scope or thread rejects reuse. The copy
routine already used by storage retention now lives with the inert value types
for both consumers. No permission verdict or fact survives into a later interval.

The unchanged full Memory turn now measures:

| Counter | Previous checkpoint | Current fixed ceiling |
| --- | ---: | ---: |
| Implemented database units | 172 | 160 |
| Acquisitions | 161 | 149 |
| Read/transaction starts | 172 | 160 |
| Unbudgeted acquisitions | 121 | 109 |
| Python `execute()` | 1,229 | 1,194 |
| Python `executemany()` | 22 | 22 |
| Unattributed acquisitions / observer errors | 0 / 0 | 0 / 0 |

The fixed ratchet passes and rejects reintroduced observation receipt sessions
or more than one acquisition per Memory event write. The 19-operation acceptance
gate remains unmet. Four writes owning four transactions does not yet merge the
Memory intent/outcome with the surrounding observation claim/terminal budget
rows. Nor does it eliminate repeated authority or dispatch observations.

Focused SQLite evidence: 41 Memory event, observation, storage-phase and ADR
checks pass; one additional missing-cleanup check passes; three real full-turn
ownership/mutation checks pass. The earlier invocation-fact and retained-value
group passes 33 checks. The ratchet, acquisition-fence and import/plugin-boundary
group passes 66 checks. All four new selected-engine contracts pass on PostgreSQL
(53.068 s), MySQL (120.107 s), Oracle (168.414 s) and SQL Server (153.575 s): owned
normal writes, Memory receipt-validator mutation rollback, terminal receipt
mutation rollback without replay, and real resolver-time grant revocation. All
owned native containers were removed; no timeout was increased. These are
focused conformance checks, not native statement-count captures or qualification.

The older production-launch failure module still has five failures and three
errors (three native-only skips). All eight reproduce on the exact `8379c03f9`
archive before these changes. Their evidence remains separate from passing
checks. An initial deep-copy experiment could not copy frozen mapping backing;
its failed full-turn capture was discarded, and the existing inert-value copier
resolved it. Existing broader fixture and qualification gaps remain open.

Three alternating uninstrumented baseline/current pairs, after native runners
stopped, measured median total time 1.711 → 1.615 seconds, Recall 0.285 → 0.243,
model 0.529 → 0.499 and Observe 0.100 → 0.090. These are small local samples,
not a production latency guarantee. Fixture activity and assertions are excluded.

Evidence and exact commands are under `/private/tmp/brane-invocation-facts-jxdg1d2f/`:
`observation-owner-calls.json`, `ratchet-boundaries.log`, `owned-focused.log`,
`real-owner-checks.log`, `rows-final.log`, `missing-cleanup.log`, native launchers
and logs, paired latency JSON, and the unchanged baseline failure reproduction.
Ruff, diff whitespace and affected Python file/immediate-directory checks pass.
Seven ADR structure, reference, spine and companion checks pass after restoring
ADR-175's missing required Context section; its existing decision is unchanged.

Remaining owners include 24 Run-read acquisitions, 15 Profile reads, 13 combined
currentness reads and 12 Memory participant reads. Observe still enters four
`memory_observation_dispatch` transactions to recheck its terminal Run and claim.
The next ownership question is which immutable claim facts can belong to the
live at-most-once custodian while actual Memory authority remains with each
effect/corpus owner. A retained claim must never substitute for fresh grants.

## Observe claim custody checkpoint — 2026-11-03

R&D continuation from `39322cfb9`. The issuing observation ledger now retains its
exact acknowledged claim for local, thread-affine checks. Four dispatch checks
no longer open transactions to reread immutable terminal Run/Job and claim
facts. Copied facts, another ledger, another thread, a closed Run owner and any
second settlement attempt are rejected. Settlement retires custody before
storage; rollback or uncertainty cannot restore it. Actual Memory effect and
corpus admission still check current authority and selected history.

The exact full Memory capture is 156 database units, 145 acquisitions, 156 cuts,
1,157 Python executes and 22 batches, down from 160/149/160/1,194/22. There are
105 unbudgeted acquisitions, zero unattributed acquisitions and zero observer
errors. The fixed ratchet is lowered; the 19-operation acceptance remains
unmet. These units count implemented database boundaries, not distinct business
actions. Observe claim/intent and outcome/terminal still require consolidation.

Adversarial review also reproduced two payload-substitution defects on the
unchanged baseline: a claim payload for a different Run and a terminal payload
for another claim were accepted. Both now fail before acquiring storage by
comparing the payload to the exact requested live identity/result. This adds
no SQL. A normal owner-path grant revocation committed immediately after claim
acknowledgement still blocks the Observe provider.

Evidence is under `/private/tmp/brane-observe-custody-hd3mqyiu/`:
`payload-before.log` contains the two baseline failures; `first-checks.log`
has 21 passing observation/full-turn checks; `custody-checks.log` has 14 passing
custody and real revocation checks; `custody-faults.log` has five passing lost-ack,
history, mutation and resolver-revocation checks; `custody-ratchet.log` has 75
passing ratchet/fence/boundary/governance checks; `final-custody-checks.log`
has 19 passing storage-phase and ADR structure checks. The complete census is
`custody-calls.json`. No native engine or latency comparison was rerun for this
local-custody change; the next complete Observe ownership conversion requires
selected-engine evidence. No release qualification is claimed.

## Observe claim and settlement own Memory facts — 2026-11-03

R&D continuation from `c72379793`. Observe now prepares its content-free intent
inside the claim writer, using that writer's runtime and grant facts. The claim
and Memory intent commit atomically. Only acknowledged commit and confirmed
cleanup deliver the exact intent receipt to the live owner; preparation itself
does not claim the lane or disclose input. The owner no longer retains a session
or event reader with which to open an independent provider-fact readback.

The existing caller-owned Memory intent/outcome mechanism now serves Observe as
well as Recall. The plugin still runs outside storage. It returns an outcome
draft to the caller; the settlement transaction validates canonical cardinality,
appends the Memory outcome and observation terminal together, and derives their
exact event references before commit. A known pre-effect denial after claim
records a failed Memory outcome in that same settlement. Actual effect and corpus
authority remain fresh. Standalone Memory callers retain their own writers,
using the same provisional append/receipt validator. No adapter-specific SQL,
plugin contract or kernel abstraction was added.

| Observe persistence work | Previous acquisitions | Current acquisitions |
| --- | ---: | ---: |
| Observation claim plus Memory intent | 2 | 1 |
| Independent provider-fact readback | 2 | 0 |
| Memory outcome plus observation terminal | 2 | 1 |
| **Total** | **6** | **2** |

Each of the four named Observe rows (claim, generation, reserve/decline,
settlement) now has one acquisition and one cut. Surrounding authority helpers
still appear separately in the whole-turn census; these rows do not conceal them.

| Whole-turn counter | Previous checkpoint | Current fixed ceiling |
| --- | ---: | ---: |
| Implemented database boundaries | 156 | 152 |
| Acquisitions | 145 | 141 |
| Read/transaction starts | 156 | 152 |
| Unbudgeted acquisitions | 105 | 101 |
| Python `execute()` | 1,157 | 1,139 |
| Python `executemany()` | 22 | 22 |
| Unattributed acquisitions / observer errors | 0 / 0 | 0 / 0 |

The unchanged complete turn and fixed ratchet pass. The ratchet forbids the
independent provider-fact readback and Memory intent/outcome sessions, and asserts
one acquisition/cut for both claim and settlement. The 19-operation acceptance
assertion still fails (`152 > 19`). This remains an incomplete structural refactor.

Eight selected SQLite ownership/fault checks pass, including real grant
revocation after claim, substituted outcome rejection before settlement,
wrong-history admission, lost claim/settlement acknowledgement and rollback of
both facts when a receipt validator writes. Lost acknowledgement prevents
continuation/replay. A failed observation command can leave the surrounding turn
unfinalized (`outcome_unknown`) while the already canonical Agent Run remains
`completed`; the tests assert that distinction. The 23 observation/storage checks,
seven additional fault/child-model checks, 83 ratchet/boundary/ADR checks and four
standalone/profile-dispatch checks pass. Existing unclosed SQLite ResourceWarnings
remain in the older profile fixture.

Four contracts per native engine pass: the unchanged full turn with only owned
Observe writers, claim receipt-validator mutation rollback, terminal-validator
mutation rollback without replay, and real grant revocation during the resolver.
PostgreSQL/MySQL/Oracle/SQL Server took 52.723/117.729/174.530/163.513 seconds.
All owned fixtures were removed. No timeout was changed. These are behavioral
conformance checks, not native statement-count captures or release qualification.

The broader shared-event group has 37 passes, ten native skips and four errors in
the old event-history fixture. All four errors reproduce on the exact unchanged
`c72379793` archive: obsolete private-method signatures, an additional-read lease
violation and an escaped SQLite runtime profile. They were not weakened or
counted as passes; existing broader fixture/qualification gaps remain open.

Three alternating uninstrumented baseline/current pairs, after native runners
stopped, measured medians: total 1.698 → 1.648 s, Recall 0.246 → 0.247 s, model
0.510 → 0.500 s and Observe 0.084 → 0.079 s. These small local samples do not
establish a production latency guarantee. Fixture work and assertions are excluded.

Evidence is under `/private/tmp/brane-observe-atomic-7taai8ln/`, including the
complete `atomic-calls.json`, `owned-contracts-final.log`, `ratchet-boundaries.log`,
`history-baseline.log`, native launchers/logs, `latency-medians.json` and exact
verification commands. Ruff, diff whitespace and affected source/directory
structure checks pass. The next ownership target is model/context preparation:
13 combined currentness acquisitions still repeat around its callbacks and
journal transitions. Other remaining owners include 22 Run-read acquisitions,
15 Profile checks, 12 Memory participant reads and eight permission reads.

## Context writers own their authority — 2026-11-03

R&D continuation from `717c4e557`. Context begin and publication now acquire
their private owner, turn/routing, Profile, runtime, settings and exact grant
facts inside their serialized writer. The host applies policy once before the
fixed writes. The journal no longer holds a callback that opens a separate
currentness read. Source validators share the writer and native guards reject
unexpected mutations, including writes rolled back to a callback savepoint.
Commit acknowledgement and confirmed cleanup still precede result release.

The shared admitted-writer implementation also validates storage admission in
its own serialized transaction, removing its independent confirmation transport.
Read-phase confirmation and actual model/provider disclosure authority remain
unchanged. The shared fact reader and fixed Context begin command serve all five
adapters through the existing session contract. Ordinary tool-retention writers
use the same raw-fact interface. No plugin receives a Core session, reusable
authorization or new SQL access. ADR-095/175 and the register record the decision.

Context begin and publication now each use one acquisition and one transaction;
the portable ownership test asserts both the acquisition count and one host
authority decision. Its confirmation factory fails if a writer tries to open a
second transport. The whole-turn ratchet also asserts one cut for each row.

| Whole-turn counter | Previous checkpoint | Current fixed ceiling |
| --- | ---: | ---: |
| Implemented database boundaries | 152 | 147 |
| Acquisitions | 141 | 136 |
| Read/transaction starts | 152 | 147 |
| Unbudgeted acquisitions | 101 | 100 |
| Python `execute()` | 1,139 | 1,129 |
| Python `executemany()` | 22 | 22 |
| Unattributed acquisitions / observer errors | 0 / 0 | 0 / 0 |

The unchanged complete Memory turn and fixed regression ratchet pass. The
19-operation acceptance assertion still fails (`147 > 19`); these are implemented
database boundaries, not 147 distinct business operations. Remaining owners
include 22 Run-read acquisitions, 15 Profile change reads, 12 Memory participant
reads, 11 combined currentness acquisitions, ten mounted-runtime checks, ten
Memory-pair observations and eight permission reads. Their separate ownership
remains the structural defect. The four corpus callbacks and all surrounding
coordination work remain in the measurement.

All seven new SQLite Context writer contracts pass: one acquisition/decision for
both writers, real scoped-grant revocation before each writer, unexpected
authority-callback mutation rollback, and lost acknowledgement after a real
commit. The latter withholds model dispatch and Observe without replay; a known
failed Run still retains its separately authorized Observe lane. The currentness,
Run/Memory phase and real resolver-revocation group has 48 passes and nine native
skips. Basic Context and the two tool-retention consumers also pass. The two
standard-Agent checks fail during runtime-facts fixture setup; both failures
reproduce on the exact unchanged `717c4e557` archive with the same plugin catalog.

Four contracts per native engine pass: ownership/count, real revocation before
publication, begin authority-mutation rollback and publication acknowledgement
loss. PostgreSQL/MySQL/Oracle took 50.470/131.559/163.230 seconds. SQL Server passed
three checks in its first run; the ownership case failed before the operation
with a fixture login timeout. That case passed alone in 41.749 seconds with the
same timeout. The initial failure is retained. All owned native containers were
removed. These are focused behavioral checks, not native statement measurements
or release qualification; no timeout was tuned.

Broader focused groups retain known failures: Context journal/source checks have
57 passes, 40 skips and two failures; selected-owner checks have 44 passes, one
failure and one error; architecture/ADR checks have 36 passes and three failures.
Every failure/error reproduces on the exact baseline archive. They concern old
read-count/observation assertions, selected-owner fixtures and the existing
managed-recipient route allowlist. They were not weakened or counted as passes.

After native runners stopped, three alternating uninstrumented baseline/current
pairs measured medians: total 1.704 → 1.728 s, Recall 0.263 → 0.257 s, model
0.535 → 0.544 s and Observe 0.083 → 0.082 s. This small local sample shows no
latency improvement. Fixture work and assertions are excluded.

Evidence is under
`/private/var/folders/wk/6xxrr_7n3d9523zqxkz9trdr0000gn/T/brane-context-writers-cnq5ngqt/`:
`serialized-calls.json`, `ratchet-final.log`, `target-acceptance.log`,
`writer-contracts-final.log`, focused and baseline failure logs, native
launchers/logs, `latency-medians.json`, and repeat commands. Ruff, diff whitespace
and affected Python file/directory structure checks pass. This checkpoint closes
two Context rows; the full ownership conversion remains incomplete.

## Delivery fact ownership checkpoint — 2026-11-03

R&D continuation from `c406ea067`. A delivery observation previously acquired
Run storage, Profile changes, mounted-runtime currentness, Profile changes again,
and Run confirmation separately. The shared Move owner and worker delivery owner
each repeated that sequence. These are database boundaries, not distinct business
operations. The earlier 242 count comprised 228 acquisitions and 14 additional
snapshots/transactions; it did not represent 242 useful Memory actions.

Delivery now consumes the existing bounded Run fact contract for its exact
acknowledged tail. Current Run/delegation/private-turn/Profile/runtime/grant and
Memory facts share one acquisition. Pure Computer binding/runtime validation no
longer prepares a resource again while releasing an already settled result.
Actual effects retain resource resolution and fresh post-resolver authority;
remote destination callbacks retain their own checks. The cancellation lock
still spans final validation and bounded enqueue. ADR-123/175, the current spine
and the existing exact companion record this ownership clarification.

| Counter | Previous checkpoint | Current fixed ceiling |
| --- | ---: | ---: |
| Implemented database boundaries | 147 | 131 |
| Acquisitions | 136 | 120 |
| Read/transaction starts | 147 | 131 |
| Python `execute()` | 1,129 | 1,090 |
| Python `executemany()` | 22 | 22 |

The unchanged complete Memory turn passes with zero unattributed acquisitions
and zero observer errors. Four delivery observations each use one acquisition
and one snapshot. All four remain explicitly **unbudgeted** `callback.delivery`
rows; they are not relabelled as `model.context.inputs`. There remain 84
unbudgeted acquisitions. The ratchet is lowered from the verified complete
capture; the unchanged acceptance assertion still fails (`131 > 19`). This is
partial consolidation, not closure of a complete row in the 19-operation budget.

Three focused SQLite contracts pass: one acquisition per delivery without a
resource resolver or nested Run read; real grant revocation after model staging
withholds the frame; and real grant revocation during a resource resolver blocks
the following effect. Two closed Web Search currentness checks and two shared
Move lifecycle checks pass. The Web Search release test initially failed because
its injection targeted the removed `move.delivery` read. Moving the same normal
grant-owner revocation to the actual delivery entry preserves all its effect,
withheld-result and durable-state assertions; it passes. That check plus the
storage ADR and six register/companion checks pass as an 18-test group.

The broader delivery group ran 103 tests with 12 failure records, 15 errors and
33 skips. Every failure/error reproduces on the exact unchanged checkpoint:
13 old host fixtures supply a session where Run storage is required, a
participant-substitution test still patches the old read/write entry points,
and lock-order tests refer to removed helpers or their previous source shape.
Five unified Computer tests first could not bind their disposable loopback
server in the sandbox. With loopback access, all five fail during initial-consent
fixture preparation, identically on the baseline. They do not verify the changed
delivery path and remain open verification gaps; none is counted as a pass.

Known repeat commands for this checkpoint include:

```text
.venv/bin/python -m unittest tests.integration.agents.function_tools.native_storage.test_memory.SQLiteMemoryTests.test_callback_delivery_owns_one_acquisition_without_resource_resolution tests.integration.agents.function_tools.native_storage.test_memory.SQLiteMemoryTests.test_revocation_after_model_staging_withholds_memory_turn_frame tests.integration.agents.function_tools.native_storage.test_memory.SQLiteMemoryTests.test_real_recall_revocation_during_resolver_blocks_following_effect
.venv/bin/python -m unittest tests.integration.agents.function_tools.native_storage.test_web_search.SQLiteWebSearchTests.test_closed_native_currentness_preserves_actual_worker_result tests.integration.agents.function_tools.native_storage.test_web_search.SQLiteWebSearchTests.test_closed_native_currentness_observes_callback_native_grant_revocation tests.integration.agents.function_tools.native_storage.test_web_search.SQLiteWebSearchTests.test_revocation_after_settlement_withholds_search_result
.venv/bin/python -m unittest tests.integration.agents.runs.sequential.execution.test_move_lifecycle.SequentialAgentMoveLifecycleTests.test_memory_is_at_most_once_and_can_precede_repeated_model_moves tests.integration.agents.runs.sequential.execution.test_move_lifecycle.SequentialAgentMoveLifecycleTests.test_callback_first_then_cancel_terminalizes_but_suppresses_delivery
.venv/bin/python -m unittest tests.integration.agents.function_tools.unified.test_computer
.venv/bin/python -m unittest tests.architecture.governance.test_storage_baseline_adr
```

With other test runners stopped, three alternating uninstrumented pairs measured
median full-turn latency 1.758 → 1.631 s. Recall/model/Observe medians were
0.263/0.537/0.085 → 0.257/0.495/0.083 s. The two worker delivery windows fell from
0.036/0.037 to 0.012/0.011 s. Fixture setup and assertions are excluded. This is
a small local sample, not a Shell or native-engine latency claim.

All five adapters use the same existing fact reader and typed request; no
engine-specific policy or SQL was added. The portable delivery tests are inherited
by all five Memory test classes. Native engines were not rerun for this partial
conversion; their updated delivery contracts remain unverified. No timeout was
tuned and no release qualification was run. Remaining large owners are combined
Run facts (15 acquisitions), Run reads (14), Memory participant facts (12), Memory
pair checks (10), permission reads (8), and Profile checks (7).

Evidence is under
`/private/var/folders/wk/6xxrr_7n3d9523zqxkz9trdr0000gn/T/brane-delivery-owner-oaqq3_1q/`:
`final-census.json`, `owned-delivery-contracts.log`, `delivery-regressions.log`,
`consumer-regressions.log`, `final-focused.log`, baseline comparison logs and
`latency-medians.json`. The exact capture used
`/private/tmp/brane-claim-owner-s14p8adr/capture.py` with the repository root and
`final-census.json` destination. Applying `assert_ratchet` to that complete capture
passes; applying the target comparison fails as above. Ruff, diff whitespace and
affected Python file/directory limits pass.

## Acceptance

- Extra pure validators add zero acquisitions and zero repeated fact reads.
- Repeated access to unchanged facts in one operation adds zero SQL.
- Rows within one page add no per-row authority reads; extra pages are explicit.
- Real effects add their declared claim/settle work; unrelated history and inactive
  plugins do not multiply authority work.
- Cold and warm paths meet the same logical budget, with explicit statement costs.
- Fault cases cover revocation before claim and during an effect, cancellation
  before enqueue, known rollback, lost commit acknowledgement, and cleanup failure
  after known commit. None replays an uncertain external effect.
- Use SQLite for the rapid loop, then verify the completed operation contract on
  all adapters. Timeout tuning and exhaustive release gates are outside this loop.


## Aggregate terminal ownership checkpoint — 2026-11-03

R&D continuation from `23d9a3945`. The normal completion path previously opened
eight database boundaries: cancellation observation (two), delegation selection
(two), local lifecycle freeze/readback (two), terminal commit and independent
terminal readback (one each). The shared Run terminal writer now owns cancellation,
the current delegation CAS revision, canonical acknowledged-prefix validation,
terminal writes and receipt validation in one acquisition and transaction.

Local freeze seals already acknowledged records without reopening storage. It
cannot reconstruct a missing acknowledgement. An observed private-turn cancellation
rolls back completion and transfers to the existing cancellation owner. A later
cancellation CAS loser must settle its local handoff before result publication.
If cancellation wins after local freeze, the frozen snapshot reflects revocation
without changing its acknowledged records. Explicit cancellation revisions remain
exact. Actual-effect resource resolution is preserved; completion checks only
captured Computer binding/runtime metadata. Computer artifact cancellation polling
retains its independent observation outside a terminal writer.

The fixed terminal command is now the selected Run path. The separate terminal
readback writer and candidate-only command wrapper are removed. Receipt validation
runs before commit, with guards against both acknowledged callback writes and
rolled-back savepoints. Release requires acknowledged commit and confirmed cleanup.
Unknown acknowledgement or failed cleanup withholds the response and forbids replay;
a known commit remains committed. ADR-123/175, their current spine and the existing
exact companion record this bounded amendment. Feature/plugin contracts, raw SQL
access and canonical ownership do not change.

| Counter | Previous checkpoint | Current fixed ceiling |
| --- | ---: | ---: |
| Implemented database boundaries | 131 | 124 |
| Acquisitions | 120 | 113 |
| Read/transaction starts | 131 | 124 |
| Unbudgeted acquisitions | 84 | 77 |
| Python `execute()` | 1,090 | 1,066 |
| Python `executemany()` | 22 | 22 |
| Unattributed acquisitions / observer errors | 0 / 0 | 0 / 0 |

The unchanged complete Memory fixture passes. Its single `worker.terminal` row
has one acquisition and one transaction; the ratchet asserts that and rejects
the obsolete normal completion helpers. The full-turn ceiling is lowered from
this exact capture. The original 19-operation assertion remains red (`124 > 19`),
including the unresolved notification work described above. No fixture action,
batch, callback, authority predicate or timing limit was removed to meet the count.

Five portable completion contracts pass on SQLite, PostgreSQL, MySQL, Oracle and
SQL Server: one acquisition without nested Run reads or resource resolution;
normal turn-owner cancellation before completion; late live-cancellation loss
and handoff; receipt mutation rollback; and lost commit acknowledgement without
provider replay. Additional SQLite assertions exercise the no-argument polling
consumer before and after the normal turn-owner mutation.

Eleven public-launch terminal-owner tests pass, covering canonical terminal facts,
foreign private scope, partial-write rollback, receipt callback failures, savepoint
mutation, concurrent reader/writer visibility and unconfirmed cleanup. The
independent reader now sees the committed running Run during provisional receipt
validation; completion becomes visible after the writer commits. All 12 standard
sequential-terminal tests, 18 storage-ADR/register checks and 44 package-boundary
checks pass. A separate Memory concurrent reader/writer test also passes.

The older delayed Recall-cancellation test fails with `outcome_unknown` instead
of `revoked` on both this tree and the exact unchanged checkpoint. The three-test
artifact-callback module has one pass, one failure and one error, reproduced on
the same baseline: its expectations still refer to independent receipt behavior.
These remain verification gaps, not passes. The terminal-specific tests above
exercise actual owner mutation and durable state; no structural substitute or
expected-failure marker was used. Exhaustive suites and release qualification
were not run.

Repeat commands, exact baseline archive, native launchers, test logs, before/after
completion attribution and the complete action-only SQL census are under
`/private/var/folders/wk/6xxrr_7n3d9523zqxkz9trdr0000gn/T/brane-terminal-owner-jzdaylfq/`.
The principal repeat commands are:

```text
.venv/bin/python -m unittest tests.integration.agents.runs.sequential.execution.test_terminalization
.venv/bin/python -m unittest tests.architecture.governance.test_storage_baseline_adr tests.architecture.repository.test_import_and_core_boundaries
.venv/bin/python -m unittest tests.integration.agents.function_tools.native_storage.test_memory.SQLiteMemoryTests.test_run_terminal_owns_one_acquisition_without_helper_reads_or_resolution tests.integration.agents.function_tools.native_storage.test_memory.SQLiteMemoryTests.test_turn_cancellation_before_terminal_writer_wins_without_replaying_effects tests.integration.agents.function_tools.native_storage.test_memory.SQLiteMemoryTests.test_completion_drains_late_cancellation_loser_without_replaying_effects tests.integration.agents.function_tools.native_storage.test_memory.SQLiteMemoryTests.test_run_terminal_receipt_mutation_rolls_back_without_replaying_effects tests.integration.agents.function_tools.native_storage.test_memory.SQLiteMemoryTests.test_run_terminal_commit_ack_loss_withholds_publication_without_replay
.venv/bin/python -m unittest tests.integration.extensions.authorization.costs.test_memory_budget
```

For this checkpoint the budget assertions were applied directly to the saved
complete census, avoiding another instrumented run of the identical fixture.
The last command reproduces both the passing ratchet and outstanding target failure.


With all other test runners stopped, three alternating uninstrumented pairs
measured median full-turn latency **1.582 → 1.494 s**, excluding fixtures and
assertions. Recall/model/Observe medians were 0.244/0.481/0.079 →
0.241/0.486/0.078 s. This small local sample supports only this synthetic turn;
it is not a Shell, remote-provider or native-engine latency claim.

The five-test native groups took 69.7 s on PostgreSQL, 168.4 s on MySQL, 240.0 s
on Oracle and 208.5 s on SQL Server. Because Oracle's group ended at its diagnostic
alarm boundary, its last lost-acknowledgement case was also run alone: it passed
in 39.6 s with the unchanged limit. All task-owned disposable native containers
were removed. Ruff, diff whitespace and the affected 13 Python files/six immediate
directories pass the existing file/structure limits. Review found and corrected
the frozen-cancellation transition, late cancellation handoff, and standalone
artifact-poll consumer before this checkpoint. Remaining Memory, permission,
Profile, runtime and turn-publication ownership work remains outside this row;
this checkpoint does not establish whole-turn closure.


## Bound query-embedding ownership checkpoint — 2026-11-04

R&D continuation from `f8bc333f0`. The complete Memory fixture's single query
embedding previously acquired storage 24 times. It repeated provider-options
resolution, child grants, parent pair/participant authority and metadata reads,
then independently wrote its start, terminal outcome and generic trace.

The parent now supplies its already sealed metadata and explicit in-session
authority validator. One embedding claim obtains current parent/child facts,
captures optional prior operational-failure evidence and appends the started
event. One settlement checks release authority and appends the actual outcome
and invocation trace. Both use the selected provider's existing interfaces; no
SQL, database dependency or storage handle was added to a plugin contract.
Provider execution occurs after acknowledged claim commit and cleanup. Any
later credential callback retains a separate current-authority observation.

The writer validates metadata without advancing a provisional frontier. Native
mutation guards cover its pure validation interval. A revocation or unavailable
parent at settlement withholds vectors while preserving the actual provider
outcome. Lost acknowledgement or cleanup cannot release a response or replay
the effect. Optional prior-failure lookup failure loses recovery proof only; it
must preserve the reporter for new failures. ADR-121/175 and the register record
this bounded clarification.

| Counter | Previous checkpoint | Current fixed ceiling |
| --- | ---: | ---: |
| Database boundaries | 124 | 102 |
| Acquisitions | 113 | 91 |
| Read/transaction starts | 124 | 102 |
| Unbudgeted acquisitions | 77 | 53 |
| Python `execute()` | 1,066 | 1,005 |
| Python `executemany()` | 22 | 22 |

The complete unchanged scenario passes with zero unattributed acquisitions and
zero observer errors. `embedding.claim` and `embedding.settle` each own exactly
one acquisition and transaction; both rows are required by the ratchet. The
original acceptance target remains red (`102 > 19`). Error/recovery operations
are not hidden inside the successful-turn budget. Non-sequential standalone
callers still use their existing callback-bearing path; that conversion and the
remaining full-turn owners are unfinished. The largest remaining owner is Run
currentness facts (15 acquisitions), followed by participant facts (11), pair
checks (8) and Run reads (8).

Evidence and the exact unchanged source archive are under
`/var/folders/wk/6xxrr_7n3d9523zqxkz9trdr0000gn/T/brane-embedding-owner-s30476u8/`. `final-census.json`, `comparison.json`,
`target-acceptance.log`, focused logs and the native launchers preserve the
measurements. This is focused R&D evidence, not release qualification.

Six portable embedding contracts passed on SQLite, PostgreSQL, MySQL, Oracle and
SQL Server: one acquisition for each writer with no legacy metadata read; real
child-grant revocation before claim; real revocation after provider return; lost
claim acknowledgement; lost settlement acknowledgement; and validator mutation
rollback. The four native groups ran six tests each in 73.449, 183.417, 222.523
and 205.231 seconds. All disposable containers were removed. No timeout was
changed. Native coverage establishes those operation contracts; the full-turn
1,005-execute measurement above is SQLite, not a claimed native statement count.

Additional SQLite checks prove settlement still records the actual outcome when
parent validation becomes unavailable, and optional prior-failure reads preserve
revision-specific recovery and new-failure reporting without helper sessions.
Both acknowledgement checks also assert the enclosing turn remains
`outcome_unknown`. The final four-test review group passes. Sixty focused Memory,
package-boundary and storage-ADR checks passed; the amended 13-test storage-ADR
module and five embedding architecture checks also pass. Ruff and scoped
structure checks pass for 20 changed Python files and 13 parent directories.

The 61-test bound-embedding/dispatch/architecture group initially had two
structural-contract failures for the newly explicit private inputs; both were
corrected and their five-test module passes. Its remaining model-space-drift
behavioral failure reproduces on the exact unchanged baseline:
`MountedEmbeddingDispatchTests.test_mounted_child_rechecks_model_space_after_outer_revalidation`
returns `succeeded` rather than `unavailable` after the fixture mutates its
provider's model-revision file. This is a real unresolved verification gap, not
a pass or an expected-failure exemption. Existing unclosed SQLite warnings also
remain. Exhaustive suites and release qualification were not run.

Repeat commands for the exact scenario and focused owners:

```text
.venv/bin/python /private/tmp/brane-claim-owner-s14p8adr/capture.py /Users/ivansivak/dev/projects/branespace OUTPUT.json
.venv/bin/python -m unittest tests.integration.extensions.authorization.costs.test_memory_budget.MemoryOperationBudgetTests.test_memory_turn_does_not_regress
.venv/bin/python -m unittest tests.integration.agents.function_tools.native_storage.test_memory.SQLiteMemoryTests.test_embedding_owns_claim_and_settlement_without_helper_acquisitions tests.integration.agents.function_tools.native_storage.test_memory.SQLiteMemoryTests.test_embedding_revoked_before_claim_never_dispatches tests.integration.agents.function_tools.native_storage.test_memory.SQLiteMemoryTests.test_embedding_revoked_during_provider_call_preserves_outcome_and_withholds_vectors tests.integration.agents.function_tools.native_storage.test_memory.SQLiteMemoryTests.test_embedding_claim_ack_loss_never_dispatches tests.integration.agents.function_tools.native_storage.test_memory.SQLiteMemoryTests.test_embedding_settlement_ack_loss_never_replays tests.integration.agents.function_tools.native_storage.test_memory.SQLiteMemoryTests.test_embedding_claim_validator_mutation_rolls_back
.venv/bin/python -m unittest tests.integration.agents.function_tools.native_storage.test_memory.SQLiteMemoryTests.test_embedding_settlement_authority_error_preserves_outcome tests.integration.substrate.status.test_operational_fallback.OperationalFallbackTests.test_owned_model_capture_keeps_exact_prior_revision_without_another_session tests.integration.substrate.status.test_operational_fallback.OperationalFallbackTests.test_owned_model_prior_read_failure_still_reports_new_failures
.venv/bin/python -m unittest tests.architecture.memory.test_memory_runtime_boundaries tests.architecture.repository.test_import_and_core_boundaries tests.architecture.governance.test_storage_baseline_adr tests.architecture.models.embedding.test_bound_model_embedding_architecture
```

With all native test containers stopped, three alternating uninstrumented
baseline/current pairs measured Recall medians of 0.241 → 0.213 s and full-turn
medians of 1.500 → 1.518 s. This small local sample shows no overall latency
improvement; reduced query-embedding work is not yet a faster complete turn.
Fixture setup and assertions are excluded. The samples and exact commands are
in `latency-medians.json`, `latency-*.json`, `latency.py` and `latency_pairs.py`.

A further SQLite callback check admits the child, commits a real exact grant
revocation, and proves the subsequent authority callback refuses access. The
claim supplies no reusable credential/effect permission. Final recapture after
review still reports 102 boundaries, 91 acquisitions and 1,005 executes; the
ratchet passes and the original target assertion fails.

## Model settlement and Context lineage ownership — 2026-11-04

R&D continuation from `5db8ece60`. Model settlement previously used five database
boundaries: its writer, an independent receipt reader, two acquisitions to fetch
the terminal event again, and a separate Context-use writer. It now appends the
model terminal, trace, relation, Move terminal and Context-use lineage inside one
writer, then validates the exact receipt before commit. The Context owner receives
the terminal event from that writer. Native mutation guards keep receipt validation
read-only; local acknowledgement follows confirmed commit and cleanup. Failure
cannot replay the already attempted model call.

The old independent model-receipt acquisition API is removed from Run storage,
the provider interface, the managed-history wrapper and all five adapters. The
bounded fact query now requires the caller's exact live writer and history.
Standalone Context consumers retain their explicit journal writer; they are not
silently joined to an ambient transaction. ADR-123/095/175, the current spine and
the existing ADR-123 companion record the coordinated ownership amendment. Product
Python source shrinks by 20 lines; no new kernel abstraction or plugin facet is
introduced.

| Counter | Previous checkpoint | Current fixed ceiling |
| --- | ---: | ---: |
| Database boundaries | 102 | 98 |
| Acquisitions | 91 | 87 |
| Read/transaction starts | 102 | 98 |
| Unbudgeted acquisitions | 53 | 49 |
| Python `execute()` | 1,005 | 999 |
| Python `executemany()` | 22 | 22 |

The unchanged complete Memory fixture passes with zero unattributed acquisitions
and zero observer errors. The ratchet requires one `model.settle` acquisition and
cut, forbids the removed receipt/terminal-read phases, and passes. The original
acceptance assertion still fails (`98 > 19`). This is a modest statement reduction
and an atomicity correction, not completion of the operation-ownership goal.

Six portable settlement checks pass on SQLite, PostgreSQL, MySQL, Oracle and
SQL Server: one acquisition including Context lineage; invalid receipt rollback;
receipt-validator mutation rollback; lineage-write failure rolling back the model
terminal; lost acknowledgement preserving both committed facts without replay;
and a real grant revocation after provider return withholding delivery while
preserving the actual model outcome and lineage. PostgreSQL/MySQL/SQL Server ran
the six checks in 78.143/168.998/229.721 seconds. Oracle passed five in its initial
group; the sixth failed during fixture preparation at the unchanged 240-second
group deadline. That case passed alone in 38.640 seconds. The initial failure is
preserved, no timeout was changed, and every disposable container was removed.

The revocation case retains an existing limitation: the worker classifies the
enclosing withheld callback as `outcome_unknown` although model completion and
Context use are durably known. An expectation of a known failed turn fails on both
this tree and the exact unchanged archive. The new regression checks preserve the
current worker classification while proving no output delivery and exact durable
model/Context evidence. It does not claim that classification problem is fixed.

Focused verification additionally passed six updated receipt-integrity checks,
36 launch/history-lifecycle checks, and the Basic Inference three-turn compaction
workflow. The Context-journal/package/ADR group passed 101 of 102 checks. Its
ownership-read-count failure (`7 != 4`) reproduces on the unchanged archive; no
assertion was weakened. The final model-ownership/storage-ADR group passed all
15 checks. These are focused R&D results, not release qualification or a native
full-turn statement measurement.

Exact commands, source archive, failure evidence, per-engine launchers/logs and
the complete final census are under
`/var/folders/wk/6xxrr_7n3d9523zqxkz9trdr0000gn/T/brane-context-ownership-t7slnqkg/`.
`final-budget.log` contains both the passing ratchet and failing 19-operation test;
`final-census.json` and `comparison.json` retain the full attribution. Ruff, diff
whitespace and scoped source/test structure checks pass.

With all native runners stopped, three alternating uninstrumented baseline/current
pairs measured medians of 1.490 → 1.499 seconds for the complete action and
0.474 → 0.456 seconds for the model phase. Fixtures and assertions are excluded.
This small local sample establishes no whole-turn latency improvement; it is not
a Shell or native-engine latency claim.

The next whole owner is final turn publication: its writer consumes 124 executes
and is followed by an independent 51-execute Run inspection. Completion already
validates the Run inside its writer; the later normal-path receipt needs ownership
there, rather than another full inspection. The 15 Run currentness acquisitions
(11 around model/Context), 11 Memory participant reads and eight pair checks also
remain. Provider preparation may disclose data, so removing its authority reads
requires explicit disclosure ownership, not treating every preparation callback
as pure host computation.

## Turn publication ownership and plugin checks — 2026-11-04

R&D continuation from `7c78993fb`. Final conversation publication now owns its
completed Run proof, cancellation observation, output graph and exact turn receipt
in one writer. It reuses the immutable Run facts proven in that transaction and
validates only the newly written turn facts afterward. Pure validators retain
native mutation guards. Acknowledged commit and confirmed cleanup replace the
normal post-publication full Run inspection. Exceptional failure/uncertainty
classification retains its explicit reads and permits no effect replay.

The selected writer enters through the existing deferred session contract,
without a separate admission probe. Known commit with failed cleanup remains
distinguishable from unknown commit, including through the application error's
cause. No kernel abstraction, provider-specific SQL, plugin database access or
permission cache is added. ADR-123/175, the current spine and the existing exact
companion record the ownership amendment.

| Counter | Previous checkpoint | Current fixed ceiling |
| --- | ---: | ---: |
| Database boundaries | 98 | 95 |
| Acquisitions | 87 | 86 |
| Read/transaction starts | 98 | 95 |
| Unbudgeted acquisitions | 49 | 47 |
| Python `execute()` | 999 | 949 |
| Python `executemany()` | 22 | 22 |

Publication and its former normal readback fall from two acquisitions, four
boundaries and 175 executes to one acquisition, one boundary and 125 executes.
The former writer used 124 executes and the separate inspection 51. The new
writer's receipt adds turn-fact work; its SQL is not claimed to be minimal. The
complete unchanged Memory fixture and corpus actions pass with zero unattributed
acquisitions and observer errors. The ratchet now asserts one `turn.publish`
acquisition/cut and forbids independent normal Run inspection. The unchanged
19-boundary acceptance assertion still fails (`95 > 19`). Notifications and the
four coordination-file connections remain included.

Seven new SQLite checks cover one acquisition/one full Run proof, validator
mutation before and after output writes, forged returned receipt, normal-owner
late cancellation, lost commit acknowledgement and failed cleanup. Together with
the existing publication contract, 18 checks pass. The standard sequential and
architecture group passes 60 checks. Three image publication/rollback/acknowledgement
checks, five plain/Memory construction checks, the complete ten-case remote channel
host module, contextual Web construction and unified input-artifact construction
pass. These exercise actual plugin/worker/capability paths and original authority
and output assertions.

The broader checks first reproduced five failures and one stale object-store
assertion on the unchanged baseline. Public-turn fixtures had reused a worker
that removes history, omitted the selected Context provider/native preparation,
or read structured message content from the old object store. The fixtures now
use the existing public Context contracts and selected message store. The remote
fixture retains its original tool result rather than the compaction stress input.
This exposed an actual leftover in remote approval: it referenced the removed
`self._store`. It now obtains the approval source event through the already-owned
phase's `tool_approvals` port, implemented by every adapter, without a new
acquisition. The real remote approval/continuation test passes; authority was not
bypassed. The separately measured Memory fixture was not changed.

The six portable publication contracts pass on all five engines. PostgreSQL and
MySQL ran all six in 82.819 and 185.150 seconds. Oracle passed five before the
unchanged 240-second group deadline interrupted the last fixture's migration;
the isolated cleanup case passed in 45.538 seconds. SQL Server passed five, then
the last case failed to reach its injected cleanup fault as the group reached
244.130 seconds. That case passed alone in 41.427 seconds with no source or limit
change. Both original group failures are preserved. All owned disposable engines
and clients were removed. This is focused conformance evidence, not qualification;
the remote-approval application fix has end-to-end SQLite coverage, not a new
four-engine remote-channel rehearsal.

With native runners stopped, three alternating uninstrumented baseline/current
pairs measured complete-action medians of 1.513 → 1.482 seconds. Model medians were
0.486 → 0.470 seconds, Recall 0.220 → 0.216 and Observe 0.080 → 0.079. Fixtures and
assertions are excluded. This small local sample is not a Shell/native-engine
latency guarantee. Existing unclosed SQLite fixture warnings remain unresolved.

Evidence and exact command selectors are under
`/private/var/folders/wk/6xxrr_7n3d9523zqxkz9trdr0000gn/T/brane-turn-publication-7rewf2ds/`:
`final-census.json`, `final-budget.log`, `comparison.json`, `commands.txt`, native
logs, baseline failure logs, `latency-medians.json` and `structure.json`. Ruff,
diff whitespace and the 12 affected Python files/nine directories pass their
scope checks. No exhaustive or release-qualification suite was run.

The next concentration remains the 11 model/Context currentness acquisitions
plus four delivery acquisitions, followed by 11 Memory participant reads and
eight pair-currentness reads. Their exact caller stacks are preserved. Provider
preparation can disclose data; consolidation must assign those disclosures to
their actual owners, not retain a permission decision across provider execution.
The full operation and statement-reduction goal remains incomplete.
## Model preparation ownership checkpoint — 2026-11-04

R&D continuation from `dc72ebc44`. Model claim now observes local steering in
its existing writer. Empty steering and host-only transcript materialization
open no preparation snapshot. Nonempty input application retains its own atomic
writer and selection receipt. Input committed after the claim's observation is
eligible for a later round; it is not silently included in the current request.

Native measurement and compactor result handling now validate internal data
locally. Each subsequent provider disclosure, credential callback and Context
publication retains fresh authority. Revocation during native preparation can
leave a valid internal measurement but cannot authorize another disclosure.
Returned custom mappings also grant no authority. ADR-071/095 record the bounded
result-validation amendment; ADR-123/175 and the exact companion record steering
ownership. No provider contract, database port, SQL dialect or plugin facet changes.

| Counter | Previous checkpoint | Current fixed ceiling |
| --- | ---: | ---: |
| Database boundaries | 95 | 90 |
| Acquisitions | 86 | 81 |
| Read/transaction starts | 95 | 90 |
| Unbudgeted acquisitions | 47 | 47 |
| Python `execute()` | 949 | 931 |
| Python `executemany()` | 22 | 22 |

The unchanged complete Memory turn passes. The ratchet passes at these ceilings;
the original acceptance assertion still fails (`90 > 19`). Attribution and observer
errors remain zero. The model/Context currentness group falls from 11 acquisitions
and 66 executes to six and 36. The model claim remains one acquisition, but its
existing private-input reader adds 12 executes (39 → 51) inside that writer.
This explicitly leaves statement-density work; moving an observation into its
owner does not by itself make its SQL minimal. The net reduction is 18 executes.

Focused checks:

- 74 Context unit checks pass, including independent disclosure admission,
  exact plan ownership, custom mapping mutation, lifetime and uncertain outcomes.
- 65 preparation/integration/architecture checks pass.
- Five changed-boundary checks pass: real grant revocation during native
  preparation, revocation after compactor return, revocation between participant
  callbacks and model dispatch, empty steering, and nonempty steering provenance.
- Eight steering/preparation checks pass, including an input committed through
  the normal owner after model claim, which does not enter that round.
- The additional authority/plugin group initially had 14 passes and one stale
  callback-wrapper failure. Both affected launch wrappers omitted the existing
  `resolve_computer` keyword. The observation wrapper failed unchanged on the
  baseline archive. Updated wrappers forward that keyword; observation counting
  distinguishes existing one-read delivery from two-read resolver admission.
  Both corrected behavioral cases pass. The ten remote-channel host checks,
  start acknowledgement/cleanup failures and private steering check passed.

The model-grant revocation test exposes an existing conservative classification:
the outer worker reports `outcome_unknown` despite zero main-model requests.
The identical normal-owner revocation on the baseline archive produces that same
state. This checkpoint proves no following disclosure or Context publication;
it does not claim to fix the outer failure classification.

Three alternating uninstrumented baseline/current samples, excluding fixtures and
assertions, measured medians: whole turn 1.410 → 1.338 s, model 0.456 → 0.367 s,
Recall 0.209 → 0.208 s and Observe 0.080 → 0.078 s. These small local samples are
not a Shell or native-engine latency guarantee. No native-engine, exhaustive or
release-qualification suite was run for this checkpoint. Shared application code
uses the same existing transaction/private-input ports on every adapter; new
portable revocation cases are inherited by all five engine fixtures.

Evidence, exact commands, initial failures, baseline reproductions, complete
census and latency samples are under
`/var/folders/wk/6xxrr_7n3d9523zqxkz9trdr0000gn/T/brane-model-boundaries-h3t8_yiz/`.
Ruff, diff whitespace and affected Python structure checks pass. Remaining Memory
owners include 11 participant-fact acquisitions and eight pair-currentness
acquisitions. Their saved stacks show outer lane checks immediately before corpus
callbacks that already own in-transaction authority; the required parent and
participant facts must be composed under those callback owners before removing
the outer reads. The full operation and SQL-density goals remain incomplete.

## Memory frontend authority ownership — 2026-11-04

R&D continuation from `556e62aa4`. The earlier 242 figure counted implemented
database boundaries, not 242 distinct business operations. The preserved census
at `/private/tmp/brane-memory-callback-iaemvj19/final-census.json` breaks down as:

| Acquisition owner family | Acquisitions |
| --- | ---: |
| Run reads and Run currentness facts | 62 |
| Memory pair currentness | 32 |
| Mounted-runtime checks and runtime-publication observations | 33 |
| Profile change readers | 23 |
| Memory participant facts | 12 |
| Separate permission readers | 8 |
| All other acquisition owners | 58 |
| **Acquisitions** | **228** |
| Additional snapshot/transaction starts inside those acquisitions | **14** |
| **Implemented database boundaries** | **242** |

The first six reader/check families account for 170 acquisitions; this is an
attribution, not a claim that every fact they read is unnecessary. Acquisitions
81–85 read Run, Profile changes, mounted currentness, Profile changes again, and
Run again. Acquisitions 86–90 repeat the same sequence in the worker delivery
layer. One result delivery therefore induced ten separate acquisitions. These
are platform orchestration costs. A plugin boundary does not require each
helper to reacquire all its facts. The fixture includes query embedding, main
model inference, Context journaling, mandatory Observe and turn publication;
Observe declines retention in this particular fixture.

This checkpoint removes the initial independent profile observation while
constructing inert Recall/Observe handles from an exact committed caller-owned
intent. Actual provider entry and Recall result release retain fresh authority;
standalone intent owners retain their existing admission. Profile Observe's
frontend no longer rereads participant facts immediately before its selected
corpus writer admits those facts after generation-fence and native admission.
The frontend still checks outer custody, operation lifetime and the exact bound
corpus context. Standalone Observe and model/embedding child gates retain their
existing checks. No permission verdict is cached and no transaction spans a
provider effect. ADR-121/175 and the decision spine record this ownership.

| Counter | Previous checkpoint | Current fixed ceiling |
| --- | ---: | ---: |
| Implemented database boundaries | 90 | 84 |
| Acquisitions | 81 | 75 |
| Read/transaction starts | 90 | 84 |
| Unbudgeted acquisitions | 47 | 41 |
| Python `execute()` | 931 | 921 |
| Python `executemany()` | 22 | 22 |

The unchanged complete Memory workflow passes with zero unattributed
acquisitions or observer errors. The ratchet passes at the lowered ceiling;
the unchanged target remains red (`84 > 19`). The four coordination-file
connections remain in the census. Each Observe frontend plus corpus writer
uses one selected-provider acquisition; that assertion does not erase the
separately counted generation-coordination work.

Six selected SQLite behavioral tests pass: frontend/writer ownership, foreign
context rejection, Recall revocation during inert preparation, Observe revocation
after claim, Observe revocation before native writer admission, and participant
fact sharing. Revocations use the normal scoped-grant owner. The three standalone
Observe tests pass, as do 64 focused architecture/ADR checks. Eleven older
standalone Recall tests produce twelve `StopIteration` error records during
plugin-activation fixture setup, identically on the unchanged baseline. They
are not passes and do not verify the changed profile path. Ruff, diff whitespace
and structure checks pass for seven changed Python files and five directories.

Three alternating uninstrumented baseline/current pairs, with fixtures and
assertions excluded, measured medians: total 1.287 → 1.269 s, Recall 0.206 →
0.195 s, model 0.362 → 0.356 s and Observe 0.076 → 0.064 s. These small local
samples do not establish a general latency improvement. Native engines and
release qualification were not rerun. All changed product code is in the
shared application layer; the new behavioral cases are inherited by all five
engine fixtures. SQL density and the remaining 41 unbudgeted acquisitions still
prevent closure of the objective.

Evidence, repeat commands, baseline archive, complete before/after counts,
failure reproductions and timing samples are under
`/var/folders/wk/6xxrr_7n3d9523zqxkz9trdr0000gn/T/brane-memory-boundaries-i_3byl3_/`.

## One admitted read, one snapshot — 2026-11-04

R&D continuation from `cf876fdb8`. Ordinary `admitted_read()` unnecessarily
opened a second acquisition after ending its snapshot, solely to reread the
storage-admission header. That observation checked identity, revision, history
and cursor nonregression; it did not reauthorize the caller or refresh the
original snapshot's facts. The shared deferred owner now admits an ordinary
read at one fresh coherent snapshot. Its captured pins remain fixed, its native
mutation/scope and maintenance guards remain active, and cleanup must succeed.
Explicit `admitted_read_with_completion()` and caller-supplied confirmation
retain their independent observation. Writers still confirm within their
serialized transaction. ADR-175, its spine entry and the storage port now make
that distinction explicit. No plugin access or authority verdict is retained
across effects, and no business operation or measured fixture was removed.

| Counter | Previous checkpoint | Current fixed ceiling |
| --- | ---: | ---: |
| Implemented database boundaries | 84 | 75 |
| Acquisitions | 75 | 66 |
| Read/transaction starts | 84 | 75 |
| Unbudgeted acquisitions | 41 | 35 |
| Python `execute()` | 921 | 912 |
| Python `executemany()` | 22 | 22 |

Both complete SQLite captures agree, with zero unattributed acquisitions or
observer errors. The lowered ratchet passes; the unchanged target fails
(`75 > 19`). The nine removed acquisitions belonged to Run reads (three),
Memory pair observations (three), corpus reads (two) and Context construction
(one). Four separately counted generation-coordination connections remain.
Current defects still include seven acquisitions inside worker initialization,
six Context currentness acquisitions, two-layer callback delivery, separate
Memory participant/publication observations, and unconverted notification
ownership. SQL density remains a separate unresolved obligation.

The complete unchanged Memory turn also passes on PostgreSQL, MySQL, Oracle
and SQL Server. Fixture and assertion work are outside the native Python-driver
measurement window; all four driver reports are valid. These are external
Python `execute()` entries, including local generation coordination, not engine
internal table reads, transaction counts, or new physical connections:

| Selected database | Whole-turn Python `execute()` entries |
| --- | ---: |
| SQLite | 912 |
| PostgreSQL | 1,289 |
| MySQL | 2,078 |
| Oracle | 1,905 |
| SQL Server | 1,657 |

Native counts are current observations, not before/after improvement claims.
They remain too high; passing behavioral contracts does not close the cost goal.
The native fixtures used existing time limits, disposable owned instances and
locally available images; no timeout or infrastructure qualification changed.

Focused verification: 108 SQLite/shared unit, phase-lifetime and ADR checks pass;
a separate 66-check architecture/negative-writer group passes (with overlap in
ADR coverage). The real resolver grant-revocation and pre-writer Observe grant
revocation tests both pass. Across the four native fixtures, all new ordinary
read, explicit completion, captured-pin and retained-miss snapshot cases pass,
as do explicit committed-revocation observation and the complete Memory turn.
MySQL's maintenance-hidden-by-old-snapshot and failed-cleanup-profile tests pass.

One older SQL Server history-transition case fails after its fixture drains the
namespace and then tries to acquire an ordinary session to construct its
transition. The exact unchanged baseline reproduces the same snapshot-admission
failure at the same source line. It is not counted as a pass; this run does not
verify that case's post-transition stale-history assertion. The initial SQLite
retained-miss test also failed on the unchanged baseline because it still
expected the retired warm-probe/cold-snapshot design. Its assertion now requires
one coherent snapshot on every engine, with a competing real committed write
remaining invisible until the next read; all five adapters pass it. Initial
new concurrent-write fixtures were corrected to reserve writer transports
before starting the read, following the existing history contract.

The challenge review checked explicit confirmation, writer admission, captured
pins, snapshot expiry, maintenance, result release and plugin boundaries. No new
product defect was found in this bounded change; that does not cover the known
remaining ownership and SQL-density defects. Ruff, diff whitespace and affected
Python structure checks pass: seven sources and seven immediate directories,
without new product abstractions or dependencies. No exhaustive or release
qualification suite was run.

Evidence, exact commands, baseline source, initial failures, native driver
reports and failure reproductions are under
`/var/folders/wk/6xxrr_7n3d9523zqxkz9trdr0000gn/T/brane-read-boundaries-gc9hp2im/`.

Three alternating uninstrumented baseline/current pairs, excluding fixtures and
assertions, measured total medians 1.362 → 1.419 s, Recall 0.213 → 0.212 s,
model 0.385 → 0.380 s and Observe 0.074 → 0.071 s. Total samples were
`[1.547, 1.362, 1.360]` and `[1.409, 1.419, 1.477]` seconds respectively.
The total median is higher; these small samples do not demonstrate end-to-end
latency improvement or establish its cause. CPU and Shell latency remain open.

## Worker initialization owns its observation — 2026-11-04

R&D continuation from `12420e660`. The 242 figure discussed above was a count
of implemented storage boundaries, not distinct Memory actions. The repeated
checks reflect independent storage ownership in nested platform helpers. The
target still concerns complete business operations, with SQL calls measured
separately; reducing one counter does not close the other obligation.

Within `run.initialize`, inert Run/model constructors no longer open independent
Profile observations. The initial admission gate reads Profile dependencies,
Run, participant and runtime facts through its existing coherent phase, after
Computer resource preparation. It validates the prepared Computer identity
without invoking the resolver again. Later effects retain their current
admission, and native cleanup precedes initial definition disclosure. ADR-123,
ADR-175 and the exact ADR-123 companion record this ownership. Uncached Profile
preparation retains its existing independent observations around provider
callbacks; this checkpoint does not claim one acquisition for every plugin
configuration or the entire worker-admission sequence.

| Counter | Previous checkpoint | Current fixed ceiling |
| --- | ---: | ---: |
| Implemented database boundaries | 75 | 69 |
| Acquisitions | 66 | 60 |
| Read/transaction starts | 75 | 69 |
| Unbudgeted acquisitions | 35 | 35 |
| Python `execute()` | 912 | 906 |
| Python `executemany()` | 22 | 22 |

The complete unchanged SQLite Memory fixture passes. The initialization row now
asserts one acquisition and one snapshot, down from seven acquisitions. The
ratchet passes; the unchanged full-turn target remains red (`69 > 19`). Final
captures agree, with zero unattributed acquisitions or observer errors. Seven
acquisitions still occur before initialization, and remain in the census. Other
remaining owners include ten Run-currentness fact acquisitions, seven Memory
participant observations and five runtime-publication observations. No fixture
work was moved across the measurement window.

Focused checks pass for initialization ownership, real grant revocation during
the Computer resolver, Observe revocation before writer admission, six worker
authority/lifetime cases and six selected model/typed-tool cases. Six binding
integrity cases and fourteen execution-fact cases pass. The final two observation
guard cases pass, including rejection of customized composition methods. The
66 focused architecture/ADR checks pass. The review found and corrected an
early binding-rejection ordering regression and extended the existing raw-fact
sharing guard to cover the moved composition methods. These are bounded
conformance checks, not release qualification.

Verification also exposed unresolved baseline failures. Two older MCP grouping
fixtures fail during initial-consent preparation; ten legacy admission tests
fail in their shared constructor setup, reproduced with a representative case
on the baseline. Two older invocation-observation assertions fail identically
on the baseline and remain unchanged. More significantly, all three public
MCP, MCP/OAuth and typed-OAuth launch checks fail on both the candidate and the
unchanged checkpoint: the plain MCP path fails in model execution, while the
OAuth paths reject invocation facts for an invalid original phase. These are
not passes, and full plugin-workflow verification remains open. Their exact
before/after traces are preserved. Initial missing fixture arguments, artifact
changes during development and a loopback sandbox denial were corrected or
rerun separately; they are not counted as successful evidence.

Three alternating uninstrumented baseline/current pairs, excluding fixture and
assertion activity, measured medians: total 1.258 → 1.284 s, Recall 0.194 →
0.192 s, model 0.357 → 0.355 s and Observe 0.065 → 0.065 s. No end-to-end latency
gain is demonstrated. The six eliminated acquisitions were inexpensive checks;
SQL density, CPU cost and the remaining operation ownership are still open.

Ruff, diff whitespace and affected structure checks pass for twenty Python
files and twelve immediate directories. No database adapter, plugin interface,
dependency or timeout was changed. This application-layer change uses the
existing shared storage ports, and the initialization contract is inherited by
all five engine fixtures; native engines were not rerun for this checkpoint.
No exhaustive or release-qualification suite was run.

Evidence, exact commands, final census, baseline source, failure reproductions
and timing samples are under
`/var/folders/wk/6xxrr_7n3d9523zqxkz9trdr0000gn/T/brane-worker-admission-ybdus36h/`.

## Memory handles do not acquire authority — 2026-11-04

R&D continuation from `361f41f27`. The remaining Memory participant census
showed independent authority reads while preparing and activating inert
database handles. Those steps only establish local custody; they neither
invoke the semantic provider nor access the corpus. The shared profile-lane
implementation now keeps preparation, token validation and lifetime activation
local. Provider entry, Recall release and each corpus transaction retain their
fresh authority owners. ADR-121/175 and the decision spine clarify the existing
handle rule. No adapter, plugin API, transaction lifetime or timeout changed.

| Counter | Previous checkpoint | Current fixed ceiling |
| --- | ---: | ---: |
| Implemented database boundaries | 69 | 65 |
| Acquisitions | 60 | 56 |
| Read/transaction starts | 69 | 65 |
| Unbudgeted acquisitions | 35 | 31 |
| Python `execute()` | 906 | 902 |
| Python `executemany()` | 22 | 22 |

The complete unchanged SQLite Memory fixture passes with zero unattributed
acquisitions or observer errors. Its new assertion prohibits storage acquisition
anywhere beneath handle preparation or local lifetime validation. The ratchet
passes against the lowered ceilings using the preserved complete census; the
unchanged target remains red (`65 > 19`). All four generation-coordination
connections remain counted. The eliminated reads were inexpensive retained-fact
head checks; this does not resolve the remaining SQL density or operation count.

Five selected-corpus tests pass, including both Recall and Observe with an exact
grant revoked through the normal owner before handle preparation: inert handles
can be created, but no corpus callback can run. Foreign coordinates still fail,
and a lost commit acknowledgement preserves the durable receipt and uncertainty
without retry. The latter test initially failed on both the candidate and the
unchanged baseline because its old fake provider lacked selected-provider
identity. Fault injection now wraps the real owned writer's acknowledgement,
leaving native transaction admission intact. Two full-turn cases also pass:
real Recall revocation during the Computer resolver and Observe revocation
before native writer admission. The 66 focused architecture/ADR tests pass.

The previous checkpoint's public MCP/OAuth verification gap is resolved on
SQLite. Its OAuth fixture replaced normally selected storage with a raw provider
that omitted the captured adapter revision; it now keeps the normal runtime
selection. Public conversation launch also lacked a registered Context compactor;
the fixture now activates and selects the same ordinary Context provider used by
the working Agent fixture. All three public workflows (MCP, MCP/OAuth and typed
OAuth) complete through worker, model, tool and durable publication. Their three
real post-settlement revocation cases prevent the following model disclosure.
No product phase or authority guard was weakened to obtain these results.

Three alternating uninstrumented baseline/current pairs, excluding fixtures and
assertions, measured total medians 1.197 → 1.189 s, Recall 0.180 → 0.174 s,
model 0.331 → 0.329 s and Observe 0.061 → 0.053 s. These small local differences
do not establish a general latency improvement. CPU, Shell latency and statement
density remain open. Native engines, exhaustive suites and release qualification
were not rerun; the product change is shared application code through the
existing selected-storage contracts.

Final review found no new provider-disclosure or corpus-access path without its
existing fresh authority owner. Ruff, diff whitespace and structure checks pass
for six changed Python files and five immediate directories. Exact commands,
baseline failures, complete counts/stacks/statements and timing pairs are under
`/var/folders/wk/6xxrr_7n3d9523zqxkz9trdr0000gn/T/brane-plugin-ownership-61v5py_5/`.

## Recall claim and corpus-read ownership — 2026-11-04

R&D continuation from `aa98deb97`. Recall's claim writer now binds the current
delegation revision already admitted in that transaction and validates its exact
Memory intent. Only acknowledged commit and confirmed cleanup hand the immutable
intent to the one-use invocation owner. This removes the separate delegation
pre-read and post-claim intent lookup. No permission decision is retained for a
later effect. Each selected corpus read admits authority in its own coherent
snapshot, then returns after successful cleanup and local lifetime validation;
it no longer opens a separate runtime observation after the callback. Actual
provider entry and destination disclosure retain their fresh authority owners.
ADR-121/123/175, the decision spine and the exact ADR-123 companion record this
ownership. No adapter, plugin API, dependency or timeout changed.

| Counter | Previous checkpoint | Current fixed ceiling |
| --- | ---: | ---: |
| Implemented database boundaries | 65 | 61 |
| Acquisitions | 56 | 52 |
| Read/transaction starts | 65 | 61 |
| Unbudgeted acquisitions | 31 | 29 |
| Python `execute()` | 902 | 890 |
| Python `executemany()` | 22 | 22 |

The complete unchanged SQLite Memory fixture passes, with zero unattributed
acquisitions and observer errors. The lowered ratchet prohibits the removed
delegation/intent phases and requires one acquisition and one snapshot for each
Recall corpus callback. The acceptance test remains red (`61 > 19`). Generation
coordination, notifications and the complete turn remain inside the measurement.
Recall still has redundant outer pair/participant checks and separate Move and
worker delivery observations; this checkpoint does not claim the whole Recall
budget is met. Model/context boundaries and statement density also remain open.

The full Memory workflow plus claim-revision and real pre-admission grant
revocation tests pass on all four native engines, without skips. Measurements
wrap only the product turn; fixture work and subsequent guard cases are excluded.
Driver-internal delegation is reported separately and is not counted twice.

| Engine | Product Python `execute()` calls |
| --- | ---: |
| SQLite | 890 |
| PostgreSQL | 1,249 |
| MySQL | 1,998 |
| Oracle | 1,776 |
| SQL Server | 1,587 |

These counts remain excessive. Native verification establishes consistent
behavior for this ownership change, not achievement of the operation or SQL
budget. Disposable fixtures were removed; no existing database was modified.

Focused checks: 36 Recall/storage-phase/Move lifecycle tests pass, including
real one-use intent handoff, rejection of unacknowledged/foreign/duplicate
receipts, and cleanup failure withholding acknowledgement and invocation.
Twenty-six corpus-controller tests and five selected-profile tests pass. The
two complete SQLite corpus revocation cases pass; the existing real resolver
revocation case also passes. Three dispatch snapshot/revocation cases pass
after replacing a test's reference to the removed retained connection with a
scoped selected-storage read. Sixty-six existing architecture checks and the
new Recall decision-consistency check pass.

Two stale test expectations were corrected against the current Accepted
contract, with baseline failures preserved: T2 receipt-validation failure rolls
back the terminal write, and a known commit/rollback remains known when cleanup
fails. The latter tests now assert unconfirmed cleanup, withheld continuation,
preserved primary interruption and no repeated callback; lost commit
acknowledgement retains its separate unknown-outcome coverage.

Three alternating uninstrumented baseline/current timing pairs, excluding
fixtures and assertions, measured total medians 1.200 → 1.175 s, Recall
0.175 → 0.159 s, model 0.336 → 0.330 s and Observe 0.054 → 0.054 s. This small
sample does not establish a general latency improvement. CPU, Shell latency,
the remaining boundaries and SQL density are unresolved. No exhaustive suite
or release qualification was run.

The dispatch fixture emitted unclosed SQLite transport warnings. A trace on
the unchanged baseline reproduces them and identifies connection-pool checkout
allocations; this does not establish a production leak or resolve fixture
shutdown ownership. The warning and allocation evidence remain open. Ruff,
diff whitespace and affected structure checks pass for eighteen Python files
and fourteen immediate directories.

Evidence, complete SQL/acquisition stacks, native driver records, baseline
source and failures, exact commands and timing pairs are under
`/var/folders/wk/6xxrr_7n3d9523zqxkz9trdr0000gn/T/brane-recall-owner-5rhfsyxq/`.

## Committed result handoff owns no database observation — 2026-11-04

R&D continuation from `5ea596d5c`. The shared Move lifecycle and function-tool
model owner now pass their exact acknowledged terminal Move to local session
bookkeeping. They do not reopen storage merely to return that result to their
host caller. ADR-123/159/175, the decision spine and ADR-123's exact companion
record the distinction between an internal handoff and destination disclosure.

Actual worker delivery still observes the current authority and acknowledged
Move prefix before enqueue. The standalone immediate model adapter performs
that check before materializing its frame. The classic sequential predicate
retains the committed Move locally; its actual frame observation compares the
current delegation scope and allowed state instead of requiring equality with
an intermediate cached delegation revision. This preserves normal Computer
allowance transitions without concealing revocation. No transaction spans a
provider effect and no plugin receives the host's storage session.

| Counter | Previous checkpoint | Current fixed ceiling |
| --- | ---: | ---: |
| Implemented database boundaries | 61 | 59 |
| Acquisitions | 52 | 50 |
| Read/transaction starts | 61 | 59 |
| Unbudgeted acquisitions | 29 | 27 |
| Python `execute()` | 890 | 884 |
| Python `executemany()` | 22 | 22 |

The unchanged full Memory workflow completes. Four budget/ownership assertions
pass, including zero storage acquisition from internal handoffs and exactly two
actual frame observations, for Recall and model results. The unchanged target
fails (`59 > 19`); attribution has zero gaps or observer errors. Coordination
connections and their additional cuts remain counted. This small removal does
not close the remaining operation ownership or SQL density defects.

Three selected SQLite Memory cases pass: zero-acquisition handoff with fresh
frame delivery, rejection of a substituted acknowledged Move at the actual
frame boundary, and a normal-owner grant revocation after model settlement
that withholds the frame. Three selected-worker cases pass for successful
delivery, real revocation after settlement, and cancellation. Thirty-six
classic Computer/session/phase tests pass. Twenty-three model/session tests
pass, including lost commit acknowledgements, no replay, and terminal-validation
rollback. The immediate adapter separately rejects a destination closed after
the internal handoff; that case uses fixture destination state, not a real grant.
Sixty-eight focused ADR and architecture checks pass.

The model test harness previously created a Job and Run without their required
delegation/prefix projection. The unchanged baseline fails before starting its
model Move. The fixture now uses canonical session initialization with distinct
challenge/invocation identities, and its acknowledgement faults target the
current writer boundary instead of a retired readback. The sequential model
test likewise injects terminal validation failure inside the real settle writer.

Two older test groups remain red on both baseline and candidate: the standalone
live-currentness fixture fails before its intended model effect, and the legacy
lock-order suite expects retired transaction helpers and a removed Context
selection method. Their failures are preserved and are not conformance evidence.
Existing unclosed SQLite fixture-transport warnings remain unresolved.

The product change is in shared application code and uses the existing selected
storage ports. Native engines were not rerun for this internal-handoff slice;
their preceding complete Recall checkpoint does not qualify this new change.
No exhaustive suite or release qualification was run. Evidence and complete
before/after SQL/acquisition records are under
`/var/folders/wk/6xxrr_7n3d9523zqxkz9trdr0000gn/T/brane-delivery-owner-lkw6won4/`.

Three alternating uninstrumented baseline/current samples, excluding fixtures
and assertions, measured total medians 1.177 → 1.109 s. Recall measured
0.160 → 0.134 s, model 0.335 → 0.304 s and Observe 0.054 → 0.053 s. Actual
Recall/model frame windows increased from about 0.009/0.010 to 0.026/0.025 s
as they became the first result-currentness observations. These small samples
do not establish a general latency improvement. Ruff, diff whitespace and
affected source/directory structure checks pass.

## Memory fanout metadata stays local — 2026-11-04

R&D continuation from `72dc9ff95`. Claiming a prepared Memory plan and collecting
its sealed lanes no longer reopen storage to observe runtime publication. These
operations check exact local custody, host identity and one-use state; when the
claim writer supplies runtime facts, they validate those facts in place. Actual
participant entry, corpus transactions and result disclosure still own current
authority. The shared change applies above the selected adapter interface and
adds no plugin privilege or database access. ADR-121/175 and the decision spine
record the ownership clarification.

| Counter | Previous checkpoint | Current fixed ceiling |
| --- | ---: | ---: |
| Implemented database boundaries | 59 | 56 |
| Acquisitions | 50 | 47 |
| Read/transaction starts | 59 | 56 |
| Unbudgeted acquisitions | 27 | 24 |
| Python `execute()` | 884 | 881 |
| Python `executemany()` | 22 | 22 |

The complete unchanged SQLite Memory fixture succeeds, with no unattributed
acquisitions or observer errors. Five budget/ownership assertions pass;
the acceptance assertion remains red (`56 > 19`). Four generation-coordination
connections and their additional transaction starts remain counted. This small
change eliminates three metadata acquisitions; it does not complete a whole
Recall/Observe budget row or resolve SQL density.

Focused coverage exercises zero, one and two Recall/Observe lanes, local plan
corruption and actual participant admission. A live handler substitution blocks
the provider; normal-owner grant revocation after Observe claim and during
Recall handle preparation still prevents the effect. The complete native-storage
contract now also forbids acquisition during fanout claim/metadata collection.
Only its SQLite implementation was run for this slice. All 27 focused fanout,
revocation and ADR checks pass.

One old test expected an unactivated source edit to replace or invalidate the
already loaded plugin release. The unchanged baseline fails that assertion.
ADR-016/118 retain the loaded release until an explicit lifecycle change; the
test now proves that behavior through actual invocation and separately rejects
live handler substitution. No runtime source scan was added to satisfy the old
expectation. The local host-identity check is shared by metadata collection and
the existing full revalidation path without changing its predicate.

Three alternating uninstrumented baseline/current timing pairs, excluding
fixtures and assertions, measured total medians 1.154 → 1.108 s, Recall
0.134 → 0.134 s, model 0.305 → 0.307 s and Observe 0.053 → 0.044 s. This small
sample does not establish a general latency improvement. Ruff, diff whitespace
and affected structure checks pass for seven Python files and five directories.

Native engines, exhaustive suites and release qualification were not rerun.
Existing fixture-transport warnings and previously recorded stale standalone
test groups remain unresolved. Complete counts, acquisition/SQL stacks, baseline
source, preserved failures and exact verification commands are under
`/var/folders/wk/6xxrr_7n3d9523zqxkz9trdr0000gn/T/brane-fanout-owner-dckmf6cx/`.

### 2026-11-04 — one admitted Run writer and canonical command ownership

R&D checkpoint against `d2992a4d9`. Ordinary Run writes now use the same admitted
writer as model start, native intent and terminal completion. Conversation
publication uses that writer too. Adapter-owned Runtime and graph commands keep
the existing kernel domain rules, materialize inputs before fixed writes, and
share the writer's admitted history. Scoped event, approval, content and pending
input mutations preserve the same ownership. The tool journal's duplicate
generic write implementation is removed; authority callbacks still precede the
fixed commands. All five adapter compositions implement the same ports.

The unchanged complete SQLite Memory turn measures **56 database boundaries,
47 acquisitions, 56 visibility cuts, 854 executes and 22 batches**, compared with
56 / 47 / 56 / 881 / 22 at the checkpoint. There are 24 unbudgeted acquisitions,
zero unattributed acquisitions and no observer errors. The execute ratchet is
854; other ceilings are unchanged. Five budget/ownership tests pass and the
19-boundary target deliberately remains failing. The reductions are in native
intent (53 → 50), model settlement (53 → 44) and conversation publication
(125 → 110), not fewer logical boundaries.

The full Memory workflow and two authority/atomicity guards pass on disposable
PostgreSQL, MySQL, Oracle and SQL Server. Current Python execute counts for that
workflow are 1,255 / 1,916 / 1,640 / 1,480 respectively. These are current
observations, not a native before/after comparison with `d2992a4d9`. Owned native
fixtures were removed. Optional native steering/queue paths were not exercised.

Focused SQLite evidence includes 83 writer/journal/phase/ADR checks, six
canonical-command checks, six Memory authority/atomicity checks, the real
normal-owner resolver-revocation test, and three final pending-input checks.
The real relevance HTTP retry test was attempted but skipped because its
explicit plugin source was not configured; it supplies no passing evidence.
Broader exploratory groups retain reproduced baseline failures involving retired
leases, pool exclusion, old exact-SQL expectations, old raw-connection fixtures,
and hosted steering state. Fixture ResourceWarnings also remain unresolved.

Three alternating uninstrumented baseline/current timing pairs, excluding
fixtures and assertions, measured median totals **1.157 → 1.184 s**; Recall
0.137 → 0.140 s, model 0.308 → 0.308 s and Observe 0.044 → 0.045 s. This sample
shows no latency improvement. Boundary ownership, statement density and Python
cost remain open; this checkpoint does not close the performance goal.

Exact captures, timing samples, native reports, preserved failures and source
evidence are under
`/var/folders/wk/6xxrr_7n3d9523zqxkz9trdr0000gn/T/brane-writer-owner-mf8etaf9/`.
No exhaustive suite or release qualification was run.

### 2026-11-04 — Context selection and failure-reporter construction stay local

R&D checkpoint against `4d5731a84`. A compaction provider now consumes the
Context owner's captured Profile metadata without opening storage. Its first
real preparation or retention boundary selects current compactor settings and
validates exact grants in the same observation. Later effects retain fresh
authority and configuration checks. Creating an invocation-specific failure
reporter likewise uses its captured reporting history without a read when it
has no prior recovery episode to resolve. Any failure write still admits that
history; recovery still captures and compares the prior episode revision.
These changes are shared application code above all selected storage adapters.

The unchanged complete SQLite Memory turn measures **53 database boundaries,
45 acquisitions, 53 visibility cuts, 830 executes and 22 batches**, compared
with 56 / 47 / 56 / 854 / 22 at the checkpoint. There are 22 unbudgeted
acquisitions, zero unattributed acquisitions and no observer errors. The fixed
ratchets are lowered to those measured counts; the 19-boundary target remains
failing. One constructor acquisition and a reporter acquisition containing two
cuts were removed. This does not close the ownership or SQL-density goals.

All 56 final focused Context, reporter and ADR checks pass, including normal
owner revocation after construction, foreign reporting-history refusal, actual
two-turn summarization, settled-tool retention, and rollback on authority loss.
The broader checks exposed three missed scoped event-append callers from the
preceding writer change; those summary/retention callers now supply their
existing writer scope. Two stale reporter tests now patch the actual provider
normalization owner. Three-turn Basic compaction and the onboarded first-party
Basic workflow also pass. The standard-Agent fixture fails at runtime setup on
both baseline and current source. The remote Context workflow fails during
turn settlement on both; its underlying phase reports an unacknowledged write.
Those failures are preserved and remain open, not passing conformance evidence.

Three alternating uninstrumented baseline/current samples, excluding fixtures
and assertions, measured total medians **1.138 → 1.132 s**, Recall
0.134 → 0.133 s, model 0.302 → 0.293 s and Observe 0.045 → 0.045 s. Other
focused tests ran concurrently; this is diagnostic timing, not evidence of a
latency improvement. Native engines were not rerun for this constructor slice,
and their previous checkpoint does not qualify it. No exhaustive suite or
release qualification was run. Exact captures, commands, timing samples,
baseline source and preserved failures are under
`/var/folders/wk/6xxrr_7n3d9523zqxkz9trdr0000gn/T/brane-context-selection-uacf2r1_/`.

### 2026-11-04 — Direct remote-turn settlement retains its writer scope

R&D correction against `f08b47933`. The broader remote Context consumer exposed
an actual composition defect: local turns supplied their admitted writer through
`PersonalTurnAccess`, whereas remote turns used the direct turn port without
passing that scope. Their terminal update was consequently rejected as an
unacknowledged write. The common completion, failure and cancellation owners now
pass their existing scope; all five direct adapters validate that exact owner
and acknowledge only their fixed update. SQL values are detached before entering
the fixed write. Existing canonical validation, transition predicates and CAS
remain in place. This implements the existing ADR-123/175 writer-ownership rule;
it adds no acquisition, cached permission or cross-plugin access.

The unchanged complete SQLite Memory census still measures **53 boundaries,
45 acquisitions, 53 visibility cuts, 830 executes and 22 batches**. Complete
coverage and fixed ratchets pass; the 19-boundary assertion still fails
(`53 > 19`). The 22 unbudgeted acquisitions remain visible. This correctness
repair makes no claim of further call-count or latency reduction.

Focused evidence:

- `.venv/bin/python -m unittest -v tests.integration.models.context.test_remote_runtime`
  passed the two existing real remote Context workflows. The subsequently added
  `RemoteContextRuntimeTests.test_remote_late_owner_cancellation_settles_in_the_admitted_writer`
  also passes: normal owner cancellation between model completion and publication
  persists cancellation and withholds the answer.
- The two new `SQLiteMemoryTests.test_direct_turn_settlement_*` checks plus
  `SQLitePublicationTests.test_late_cancellation_wins_before_answer_storage` and
  `test_known_model_failure_closes_turn_without_an_answer` pass. A foreign scope
  is refused, and a terminal write cannot acknowledge an earlier unowned write;
  the entire writer rolls back.
- Each disposable PostgreSQL, MySQL, Oracle and SQL Server launcher ran the
  unchanged full Memory workflow followed by both new direct-writer checks;
  all twelve native cases pass. Fixture-excluded product execute counts are
  **1,222 / 1,865 / 1,594 / 1,443**, respectively. These captures include the
  preceding Context/reporter changes and are not attributed to this repair.
  Driver observers report valid coverage; driver-internal entries are reported
  separately. Owned disposable fixtures were removed.
- Changed-file Ruff and `git diff --check` pass. The affected source files and
  immediate directories satisfy the skill's structural limits. No exhaustive
  suite, release qualification or latency comparison was run.

Commands, native launchers, complete captures and initial failure evidence are
preserved under
`/var/folders/wk/6xxrr_7n3d9523zqxkz9trdr0000gn/T/brane-remote-turn-writer-wjx484vn/`.
Boundary consolidation, statement density, the standard-Agent fixture's
pre-existing runtime setup failure and the overall performance goal remain open.

### 2026-11-04 — Consumed launch handoff shares worker initialization

R&D checkpoint against `fdb00983f`. The already-consumed launch handoff no longer
rebinds its Profile through independent live readers or rereads its captured
turn. It validates the same captured binding, Computer resource/presenter custody,
storage pins, expiry, thread and one-use claim locally. The existing owned
initialization read validates current Profile, runtime, grants and canonical turn
before semantic request disclosure. Initial consent consumption and its strict
readback remain unchanged; bootstrap still conveys no semantic request or callback
authority. Ordinary Profile preparation retains its current-source checks.

Transferring the consumed Run's presealed Memory pair also acquires no storage.
Its exact host, pair, plan and lane-custody checks remain local; initialization
validates current pair authority in its own snapshot. Standalone pair minting
retains its fresh authority observation after structural validation. No feature
behavior moves into Core, and these ownership changes use the common application
path above every selected adapter. ADR-121/123/175, the decision spine and the
existing ADR-123 companion record the clarified ownership.

| Counter | Previous checkpoint | Verified current ceiling |
| --- | ---: | ---: |
| Implemented database boundaries | 53 | 47 |
| Acquisitions | 45 | 40 |
| Visibility cuts | 53 | 47 |
| Unbudgeted acquisitions | 22 | 17 |
| Python `execute()` | 830 | 783 |
| Python `executemany()` | 22 | 22 |

The unchanged complete Memory turn passes with zero unattributed acquisitions
and no observer errors. Fixed ratchets are lowered to the verified counts. The
19-boundary acceptance assertion remains failing (`47 > 19`). The removed work
was five acquisitions, one containing a second visibility cut; no measured
fixture activity or business action was removed.

Focused verification uses `.venv/bin/python -m unittest -v` with the exact
case names recorded in the preserved logs:

- Five SQLite launch/initialization checks pass, including normal owner
  cancellation, a committed dependency settings change, and a real grant
  revocation during Computer resolution. The worker receives no semantic request
  after cancellation or the dependency change, and no Memory/model effect follows
  the resolver-time revocation. A direct fence asserts zero acquisitions during
  the local launch handoff.
- Six local/remote consumer and binding checks pass, including real remote
  two-turn compaction, remote cancellation and substituted-binding refusal.
- The extended Memory-construction fence and resolver revocation check pass.
  Five pair-custody checks pass for joining an existing read/writer, real grant
  revocation, uncommitted revocation with rollback, identity replacement and
  entry rejection before grant reads. Two other standalone currentness cases pass.
  `test_pair_checks_structure_once_and_preserves_exact_identity_fences` fails on
  both this tree and the isolated unchanged `fdb00983f` baseline: mutation of the
  consumer participant DTO does not raise the exception that test expects. Its
  failure is preserved, not counted as passing evidence or weakened here.
- All 24 storage ADR checks and five register/companion structural checks pass.
  Changed-file Ruff, diff whitespace and affected source/directory structure pass.
  Native engines were not rerun for this application-only ownership checkpoint;
  the preceding native captures are not evidence for this exact source.

Three alternating action-only baseline/current samples, without concurrent
tests, measured total medians **1.025 → 1.035 s**; Recall **0.124 → 0.124 s**,
model **0.274 → 0.273 s**, Observe **0.042 → 0.042 s**. This small sample shows
no latency improvement. One separate action-only profile reproduces 783 executes;
SQLite execute self time is 0.229 s of 1.725 profiled seconds. Recursive JSON
conversion, metadata comparison and retention-size traversal remain material
Python work. Profiled time is not compared with unprofiled wall time.

The exact source baseline, complete captures, timing samples, profile, commands
and preserved failures are under
`/var/folders/wk/6xxrr_7n3d9523zqxkz9trdr0000gn/T/brane-launch-custody-_kf2942r/`.
No exhaustive suite or release qualification was run. The full performance goal,
remaining acquisition ownership and SQL density remain incomplete.

### 2026-11-04 — Generation fence acquisition owns its identity read

R&D checkpoint against `59bb3a3a5`. An established Memory coordination file now
starts its held transaction before reading schema or identity. That schema read
is reused within the same transaction; the pre-lock probe is removed. Empty files
release their initial reader before serialized initialization and reacquire the
actual fence afterwards. A competing initializer that finds an already-created
identity rolls back its read-only work instead of requesting an unnecessary
exclusive lock through COMMIT. A forced concurrent-first-use test exposed and
verifies that contention case. These are shared host coordination routines used
above all selected storage adapters; no plugin contract or authority changes.

| Counter | Previous checkpoint | Verified current ceiling |
| --- | ---: | ---: |
| Implemented database boundaries / visibility cuts | 47 | 43 |
| Acquisitions | 40 | 40 |
| Unbudgeted acquisitions | 17 | 17 |
| Python `execute()` | 783 | 779 |
| Python `executemany()` | 22 | 22 |

The unchanged complete Memory capture passes with zero unattributed acquisitions
or observer errors. Its fixed regression ceilings are lowered; the actual
19-boundary assertion still fails (`43 > 19`). The four coordination-file
connections remain measured. This checkpoint removes four redundant observations,
not four connections, and makes no latency improvement claim.

The cross-process fence module runs 19 cases: 16 pass and three native Windows
cases are skipped on this host. Four writer/revocation checks pass, including
normal grant revocation while blocked on a generation fence and before writer
admission. The profile test's old zero-provider-transaction expectation fails
identically on the isolated unchanged baseline. It now requires exactly one
writer entry, consistent with the accepted writer-owned authority rule; its
assertions of no plugin callback, no retained memory and released fence remain.
The existing unclosed-database ResourceWarnings remain unresolved. Changed-file
Ruff, whitespace and affected source/directory structure checks pass. Native
server engines, Windows execution, latency comparisons and exhaustive/release
qualification were not run for this checkpoint.

Exact captures, baseline, initial failures and verification logs are preserved
under `/var/folders/wk/6xxrr_7n3d9523zqxkz9trdr0000gn/T/brane-generation-fence-5d9ngviy/`.
Commands were `.venv/bin/python -m unittest -v` for
`tests.integration.memory.active_generation.test_memory_active_generation_cross_process_fences`,
`tests.integration.memory.active_generation.test_memory_active_generation_writer_path_fences`
and `tests.integration.agents.function_tools.native_storage.test_memory.SQLiteMemoryTests.test_observe_grant_revoked_before_writer_admission_blocks_corpus_callback`;
the census uses the unchanged `capture_memory_turn()` plus `assert_ratchet()` and
the existing `test_memory_turn_reaches_19_operations()` assertion. The operation
ownership, SQL density and full performance objective remain open.

## Completion proof and publication share one writer — 2026-11-04

R&D continuation from `7bef7377b`. Core completion adapters now check the exact
committed turn/Job evidence and publish the notice through one selected generic
writer. Previously the proof reader and the publisher opened independently,
producing two acquisitions and four snapshots/transactions for one notice.
Core publication and attention also use the existing deferred writer entry;
admission occurs inside the transaction. No adapter, kernel port or plugin
contract was added. Plugin lifecycle publication keeps its original final
callback-lifetime check. A failed notice still cannot change completed work or
replay its effects. ADR-169/175 and the decision spine record this ownership.

| Counter | Previous checkpoint | Current fixed ceiling |
| --- | ---: | ---: |
| Implemented database boundaries | 43 | 40 |
| Acquisitions | 40 | 39 |
| Read/transaction starts | 43 | 40 |
| Unbudgeted acquisitions | 17 | 16 |
| Python `execute()` | 779 | 761 |
| Python `executemany()` | 22 | 22 |

The unchanged complete SQLite Memory scenario passes, now also asserting that
the exact turn completion notice exists. That assertion is outside the measured
action; a swallowed publication failure cannot masquerade as a reduction. The
ratchet additionally asserts exactly one acquisition and one transaction for
completion proof/publication. Zero acquisitions are unattributed and no observer
error occurred. The full target still fails (`40 > 19`); notification work remains
in the total, and its unresolved budget is not silently increased or hidden.

The complete Memory workflow also passes on every native engine. Fixture and
post-action assertion work are excluded; driver-internal forwarding is reported
separately, and the local coordination-file work remains included:

| Selected adapter | Application Python `execute()` entries |
| --- | ---: |
| SQLite | 761 |
| PostgreSQL | 1,112 |
| MySQL | 1,686 |
| Oracle | 1,389 |
| SQL Server | 1,297 |

These are actual application driver entries, not transactions or engine-internal
table accesses. Native logical-boundary censuses were not rerun. Their previous
statement measurements predate several shared application changes; the full
native difference must not be attributed only to this notification correction.

Forty-three focused SQLite inbox, Agent/Index completion and plugin-publication
tests pass. Thirty focused ADR/import checks pass. One-writer publication and
lost-acknowledgement checks pass on all four native engines. Their initial fixture
omitted local-operator initialization; inspection confirmed the missing identity,
and the follow-up uses the normal initialization owner. No product fallback was
introduced. Two existing SQLite batch tests patched the retired readiness seam;
both fail on the unchanged baseline. They now patch the actual readiness method,
retaining the exact call-count and rollback assertions. Projection-fault tests
also assert that the injected fault was reached.

Three older `SQLiteCompletionTests` still fail before producing a completed
turn, identically on the isolated unchanged baseline. They remain failures. The
same three test methods pass when composed with the working Memory fixture:
completion deduplication and durable HTTP attention, refusal after private
ownership loss, and notice failure without replaying the model. This does not
repair or qualify the older fixture. Existing unclosed-database ResourceWarnings
also remain unresolved.

Three alternating uninstrumented baseline/current pairs exclude fixtures and
assertions. Total medians are 1.071 → 1.096 seconds; Recall 0.135 → 0.133, model
0.298 → 0.295 and Observe 0.045 → 0.044 seconds. These small samples demonstrate
no total latency improvement. SQL density remains excessive: the current SQLite
capture includes 498 SELECT/CTE entries, 78 PRAGMAs and repeated metadata reads
inside the remaining owners. Lower acquisition counts alone do not close that
problem. No exhaustive or release-qualification gate ran.

Evidence, isolated baseline, commands, all initial failures, native reports,
statement breakdown and timing samples are preserved under
`/var/folders/wk/6xxrr_7n3d9523zqxkz9trdr0000gn/T/brane-notification-owner-5pr4vsma/`.
`sqlite-command.txt` names the four focused suites; `architecture.log` records
the 30 architecture cases. The existing `capture_memory_turn()` and
`assert_ratchet()` produce `after-census.json` and `ratchet.log`; `sqlite-driver.json`
and `sql-breakdown.json` preserve SQL attribution. Native launchers and their exact
test selections are in `native/`, with original failures in `native/initial/`.
`memory-completion-checks.py` reuses the three unchanged completion test methods
with the Memory fixture, and `run-latency.py` repeats the six timing commands.
Changed-file Ruff, whitespace and the four affected Python directory structure
checks pass. The full operation, SQL density and performance objective is open.

## Aggregate terminal prefix reuse — 2026-11-04

R&D continuation from `7933fda4d`. The terminal writer now validates the canonical
Move/provenance prefix once, retains a detached copy for that writer, and consumes
it once with the exact native terminal command results. It no longer reconstructs
the unchanged prefix or fetches the just-returned event, delegation, Job and Run
again. Relation validation uses the complete bounded inventory it already read.
The fixed command validates its returned records; scope, cancellation, CAS,
mutation guards, commit acknowledgement and cleanup still gate release. No
permission verdict or cross-transaction prefix is retained. ADR-123/175 and the
exact companion record this ownership.

The existing cancellation-before-terminal test exposed a separate baseline
defect: delegation revocation wrote successfully, but the admitted phase treated
that fixed repository write as unowned and rolled it back. The same test failed
on the isolated unchanged `7933fda4d`. All five delegation adapters now acknowledge
their own successful CAS through the existing repository-write boundary. The
terminal command removes its redundant outer CAS wrapper. Currentness and
replacement checks precede that boundary; arbitrary callback writes are not
acknowledged. The normal Memory cancellation handoff now passes on all engines.

| Counter | Previous checkpoint | Current fixed ceiling |
| --- | ---: | ---: |
| Implemented database boundaries | 40 | 40 |
| Acquisitions | 39 | 39 |
| Read/transaction starts | 40 | 40 |
| Unbudgeted acquisitions | 16 | 16 |
| Python `execute()` | 761 | 733 |
| Python `executemany()` | 22 | 22 |

The unchanged complete SQLite Memory turn passes with zero unattributed
acquisitions and zero observer errors. Its lowered ratchet passes. Applying the
six existing budget assertions to that saved complete capture gives five passes
and the unchanged acceptance failure (`40 > 19`). No fixture, coordination-file
work or notification was removed from the count. This checkpoint reduces reads
inside an existing writer; it removes no logical boundary.

The complete Memory workflow and three focused terminal cases pass on each
native engine: one prefix scan without returned-row lookups, rollback of a
malformed native event result without effect replay, and real turn cancellation
before the terminal writer. Fixture and post-action assertions are excluded from
the following application driver counts; local coordination work remains included
and driver-internal forwarding is separate:

| Selected adapter | Previous Python `execute()` | Current Python `execute()` |
| --- | ---: | ---: |
| SQLite | 761 | 733 |
| PostgreSQL | 1,112 | 1,082 |
| MySQL | 1,686 | 1,658 |
| Oracle | 1,389 | 1,361 |
| SQL Server | 1,297 | 1,269 |

SQLite's ten focused cases pass, including altered parent results, foreign
scope, changed local acknowledgements, consumed-prefix reuse, validator mutation,
lost commit acknowledgement and the late cancellation loser. The final review
also preserves the relation inventory's exact tuple requirement; the complete
SQLite ownership case passes after that refinement. The native runs preceded
that final rejection-only tuple guard. Twenty-nine focused ADR/register/link
checks pass. Writer tests are kept together in `write_ownership.py`, renamed
from `context_commands.py`, so the directory remains at fifteen entries; all
25 existing Context cases and six new terminal cases remain inherited. Changed
Python Ruff, whitespace and structure checks pass for 14 files and 11 directories.

Two broader Computer cancellation tests still fail before their intended
cancellation scenario, identically on the isolated baseline. They expose other
unowned Computer writes and remain open; their failures were not turned into
passes. A broader approval-write experiment was preserved outside the tree and
not accepted into this checkpoint. The first Oracle launcher attempt stopped
before running tests because of an obsolete selector requirement; its evidence
was retained, the fixed-scope launcher was corrected, and the four intended
cases then passed. All owned native containers were removed. No timeout changed.

Three alternating, unprofiled baseline/current action samples exclude fixtures
and assertions. Median total is 1.075 → 1.095 s, Recall 0.134 → 0.134 s,
model 0.299 → 0.295 s and Observe 0.045 → 0.045 s. These samples establish no
total latency improvement. SQL density, the remaining sixteen unbudgeted
acquisitions, Computer paths and the previously recorded connection-cleanup
warnings still prevent closure. No exhaustive or release-qualification gate ran.

Evidence, baseline, failures, captures, assertions and exact repeat scripts are
under `/var/folders/wk/6xxrr_7n3d9523zqxkz9trdr0000gn/T/brane-terminal-facts-2i7accbh/`.
`capture.py` runs the unchanged Memory capture and ratchet; `sqlite-checks.py`
names the ten cases; `native/agent-and-contracts.py` names the complete workflow
and three native checks. The four `native/*launch.py` scripts provide bounded,
disposable engine runs. `budget-assertions.log`, `architecture.log`,
`adr-format-links.log`, `structure.json`, `ruff.log` and the six `latency-*.json`
files preserve the reported checks. The full performance objective remains open.

## Native inference admission and local request handoff — 2026-11-04

R&D continuation from `77017a2c5`. The model provider's consumption of its own
prepared native request was incorrectly opening another currentness acquisition.
Actual provider entry now owns the fresh model/Context check, after the last host
callback. Function-tool admission includes Context facts in its final existing
model observation and still resolves Computer participants between observations.
Ordinary inference, summary children and strict model children also admit native
requests before entering their provider. Credential and source callbacks retain
their fresh authority checks. No SQL, adapter contract or plugin API changed.

The subsequent native-request handoff validates exact payload/model identity,
single use, live scope and thread custody without opening storage. Its private
registration accepts only the exact native custody type; it is not a generic
unguarded callback facility. ADR-071/095 and the decision spine clarify this
ownership. Two existing revocation tests retain the same normal-owner mutation
and no-provider-call assertions; their names now correctly identify the last
host callback before provider entry as the mutation point.

| Counter | Previous checkpoint | Current fixed ceiling |
| --- | ---: | ---: |
| Implemented database boundaries | 40 | 39 |
| Acquisitions | 39 | 38 |
| Read/transaction starts | 40 | 39 |
| Unbudgeted acquisitions | 16 | 16 |
| Python `execute()` | 733 | 730 |
| Python `executemany()` | 22 | 22 |

The unchanged complete SQLite Memory turn passes. The lowered ratchet passes,
with zero unattributed acquisitions and zero observer errors. Seven budget
assertions applied to the saved complete capture yield six passes and the
unchanged target failure (`39 > 19`). The new assertion rejects any acquisition
from prepared native-request consumption. The model still owns five currentness
acquisitions across preparation, compaction and actual entry. This removes one
redundant boundary; it does not close the model budget row or SQL-density gap.

Thirty-nine focused custody/preparation and Memory authority cases pass. They
include a complete turn with storage acquisitions forbidden during handoff and
a real Context grant revocation committed by the normal owner inside the actual
model-entry Computer resolver. The latter blocks inference after the resolver
returns. Fourteen Context application cases pass, including three Basic turns
with real registered compaction/summary providers. The existing strict-child
success case passes. Forty-six provider-boundary and ADR/register checks pass.
Changed Python Ruff, whitespace and structure checks pass for 16 files and ten
directories. No native-engine or release-qualification suite ran; the changed
application paths are shared, and the new Memory cases are inherited by all five
engine fixtures. A whole model budget row has not yet been converted.

Two old unit fixtures produced ten error records on both the working tree and
the isolated unchanged baseline: their hand-built compactor omitted already
required runtime publication and selected configuration fields. Supplying those
fixture fields repairs the tests without changing their assertions or product
fallbacks. The Standard Agent Context test still fails during selected-runtime
setup before reaching this change, identically on the baseline with the same
external plugin catalog. The first baseline attempt lacked that catalog and is
preserved separately. That Standard Agent case remains unverified, not a pass.

Three alternating, unprofiled baseline/current action samples exclude fixture
and assertion activity. Median total is 1.064 → 1.080 s, Recall 0.135 → 0.133 s,
model 0.302 → 0.281 s and Observe 0.044 → 0.044 s. These small samples show a
lower model-phase time but no total-turn improvement. The sixteen unbudgeted
acquisitions, repeated SQL within remaining owners, broader Computer failures
and previously recorded connection-cleanup warnings still prevent closure.

Evidence, unchanged baseline, initial failures, exact captures and repeat scripts
are under `/var/folders/wk/6xxrr_7n3d9523zqxkz9trdr0000gn/T/brane-native-custody-r828grin/`.
`capture.py`, `after-census.json` and `sqlite-driver.json` preserve the complete
measurement; `budget-assertions.log` retains the red target. `ownership-checks.log`,
`consumer-checks.log`, `additional-consumers.log`, `architecture.log` and the
baseline failure logs preserve the reported coverage. `run-latency.py` and six
timing files preserve the comparisons. No timeout, target or fixture scope changed.

## Recall settlement handoff owns no disclosure read — 2026-11-04

R&D continuation from `8a2c0f336`. A Run-owned Recall result was opening two
acquisitions between the semantic provider's return and the Run's settlement:
Memory pair currentness and participant facts. The actual worker delivery
already observes the current Run, Profile, Memory pair and permissions. The
intermediate handoff now consumes its exact caller-owned intent custody without
another reveal read. Standalone fanout retains its final reveal observation;
provider entry, corpus reads and child-effect admission are unchanged. ADR-121,
ADR-123, its exact companion and the decision spine record this ownership.

| Counter | Previous checkpoint | Current fixed ceiling |
| --- | ---: | ---: |
| Implemented database boundaries | 39 | 37 |
| Acquisitions | 38 | 36 |
| Read/transaction starts | 39 | 37 |
| Unbudgeted acquisitions | 16 | 14 |
| Python `execute()` | 730 | 723 |
| Python `executemany()` | 22 | 22 |

The complete unchanged SQLite Memory workflow passes with zero unattributed
acquisitions or observer errors. The fixed ceilings are lowered from the saved
capture. Rerunning the full budget module confirms the same counts: six checks
pass and the unchanged target fails (`37 > 19`). Its handoff assertion now also
rejects acquisitions from the internal Memory reveal helper. The two independent
reads at actual Recall provider entry remain; this does not close the Recall row.

Three portable ownership cases pass on SQLite. One forbids the internal reveal
helper during a complete turn. The other two use normal owner commands after
the provider returns: revoke the exact Recall grant, or change Memory's retention
model selection to the already installed main model. Both reach the actual
delivery attempt but enqueue no Memory result, dispatch no main inference, and
retain the successful canonical Recall outcome and completed Move. The existing
standalone final-reveal revocation case, corpus-admission revocation case and
receipt-validator rollback case also pass. A separate empty-corpus diagnostic
passes with a worker that accepts empty Recall; the measured fixture is unchanged.
Its first attempt failed because the synthetic worker explicitly requires a
nonempty Recall, and that failure is preserved.

The broader Recall cancellation case still expects `revoked` but receives
`outcome_unknown`, identically on the isolated unchanged baseline. It remains an
open failure. Fifty-nine storage-ADR and repository metadata checks pass; changed
Python Ruff, whitespace and structural checks pass for five files and four
directories. The three new ownership cases are inherited by all five native
fixtures, but the four native engines were not rerun for this partial budget-row
conversion. No exhaustive or release-qualification gate ran.

Three alternating, unprofiled action samples exclude fixtures and assertions.
Median total is 1.092 → 1.069 s, Recall 0.135 → 0.123 s, model 0.291 → 0.284 s
and Observe 0.045 → 0.044 s. These are small local samples, not a Shell latency
claim. Fourteen unbudgeted acquisitions, SQL density, the recorded cancellation
and Computer failures, and connection-cleanup warnings still prevent closure.

Evidence and the unchanged baseline are under
`/var/folders/wk/6xxrr_7n3d9523zqxkz9trdr0000gn/T/brane-recall-handoff-4e_l2jwn/`.
`verification-commands.json` lists the exact checks; `after-census.json` and
`sqlite-driver.json` preserve attribution and statements. `final-ownership.log`,
`focused-checks.log`, `baseline-cancellation.log`, `empty-recall.log`,
`final-budget.log`, `architecture.log`, `structure.json` and the timing files
retain the outcomes above. No target, timeout or measured workflow changed.

## Canonical relation sets in the publication writer — 2026-11-04

R&D continuation from `f03b65d4d`. The detailed action-only driver trace exposed
110 `execute()` and ten `executemany()` calls inside the already shared turn
publication acquisition. Its five related graph records were persisted one by
one, repeatedly fetching the same brane endpoints and opening per-relation
savepoints. This is statement density within one operation, separate from the
remaining excess acquisitions described above.

The existing selected `BraneCommands` port now accepts a bounded relation set
(100 relations / 1,000 participants). Message publication submits its two
relations together; turn execution provenance submits its three together.
One adapter command validates the distinct brane targets, appends the original
ordered canonical events, and batches the projection and adjacency rows inside
the caller's writer. The endpoint rule is shared with the existing single-relation
kernel service. A failed set rolls back its events and projections; an admitted
writer cannot acknowledge a caught partial-command failure. Application factories
and three direct test fixtures use the selected command port. No plugin permission,
callback lifetime, event meaning, or external-effect boundary changes. ADR-175
and the decision spine record the bounded command contract.

| Counter | Previous checkpoint | Current fixed ceiling |
| --- | ---: | ---: |
| Implemented database boundaries | 37 | 37 |
| Acquisitions | 36 | 36 |
| Read/transaction starts | 37 | 37 |
| Unbudgeted acquisitions | 14 | 14 |
| Python `execute()` | 723 | 715 |
| Python `executemany()` | 22 | 12 |
| Publication `execute()` | 110 | 102 |
| Publication `executemany()` | 10 | 0 |

The unchanged complete SQLite Memory turn passes, with zero unattributed
acquisitions or observer errors. The lower SQL ceilings pass. The unchanged
19-boundary acceptance assertion remains red (`37 > 19`); no operation was
removed by this change. The full budget module has six passing checks and that
one outstanding target failure.

The same five relation-command cases pass on SQLite, PostgreSQL, MySQL, Oracle
and SQL Server (25 native cases): canonical order/duplicates/adjacency, the
declared set bounds, rejected scope/endpoints/values, partial-projection rollback,
and rejection of input-callback mutations. All four newly created native fixtures
were removed. The final extraction of the unchanged endpoint predicate into the
shared kernel function was checked on SQLite and the original domain/service
tests; native SQL did not change afterward. Nine domain tests, eight existing
SQLite graph tests, nine CLI message tests, one Context source-loop case, one
managed queue HTTP case and three publication ownership/rollback/cancellation
cases also pass. Sixty-three architecture/metadata checks pass, including the
updated ADR invariant. Changed Python lint, whitespace and structural checks pass.

Seventeen broader consumer checks fail identically on the isolated unchanged
baseline: five managed-completion cases fail at transaction entry before graph
publication, and twelve turn-binding cases reject fixture request metadata.
Their test identities and exception signatures match exactly. These remain open
failures, not conformance evidence. The queue HTTP fixture initially could not
bind localhost in the sandbox; its authorized local-only rerun passed. Early
new-test failures were fixture pinning/composition mistakes and were corrected.
No complete native Memory turn, exhaustive suite or release gate was rerun.

Three alternating unprofiled samples exclude fixtures and assertions. Median
total action time is 1.072 → 1.082 s; Recall 0.126 → 0.125 s, model 0.290 →
0.289 s and Observe 0.044 → 0.045 s. There is no demonstrated latency gain.
The 19-boundary target, remaining statement density, earlier cancellation and
Computer failures, these broader consumer failures, and connection-cleanup
warnings remain unresolved. This checkpoint does not close the overall goal.

Evidence, an isolated baseline, full statement traces, publication deltas,
focused native runners, failure comparisons and exact verification commands are
under `/var/folders/wk/6xxrr_7n3d9523zqxkz9trdr0000gn/T/brane-statement-ownership-u2866151/`.

## Computer preparation shares its runtime and quarantine read — 2026-11-04

R&D continuation from `320537016`. Before worker initialization, Computer
preparation independently acquired runtime currentness and quarantine readers.
The quarantine reader also opened a warm admission probe before its snapshot.
The preparation owner now reads both facts through one selected-provider
admitted phase, with acknowledged cleanup before the resource resolver. The
existing worker-initialization read still observes changes committed by that
resolver before disclosing the request. Cancellation's exact-operation exclusion
and the full runtime reload on an actual namespace change remain unchanged.
This composes the existing ADR-123/175 contracts; it introduces no new port,
permission cache, native SQL, plugin authority or transaction across a callback.

| Counter | Previous checkpoint | Current fixed ceiling |
| --- | ---: | ---: |
| Implemented database boundaries | 37 | 35 |
| Acquisitions | 36 | 35 |
| Read/transaction starts | 37 | 35 |
| Unbudgeted acquisitions | 14 | 13 |
| Python `execute()` | 715 | 709 |
| Python `executemany()` | 12 | 12 |

The unchanged complete SQLite Memory turn passes with zero unattributed
acquisitions or observer errors. The fixed ratchet is lowered; the unchanged
target remains red (`35 > 19`). The preparation acquisition remains an explicit
unbudgeted owner rather than being relabelled as worker initialization. All four
generation-coordination connections and completion notification remain counted.

Seven Computer runtime-observation cases pass, including the new shared-read and
cleanup-failure checks. Four complete-turn cases pass for callback separation,
real grant revocation during the resolver, Profile dependency change before
initial disclosure and Context revocation during model preparation. Twelve
existing lifecycle/currentness tests pass, including quarantine denial, policy
tightening, cancellation-thread checks and worker-generation drift. Their
quarantine fixture now supplies the storage-port result instead of mocking the
retired separate reader; the behavioral assertions are unchanged. Four package
boundary checks pass. The budget module has six passes and the outstanding
19-boundary failure. Initial test-instrumentation failures and the old fixture's
failure are retained in the evidence. Changed-file Ruff, whitespace and affected
Python file/directory structure checks pass.

Three alternating unprofiled baseline/current pairs exclude fixtures and
assertions. Median total action time is 1.091 → 1.073 s; Recall 0.128 → 0.124 s,
model 0.292 → 0.289 s and Observe 0.045 → 0.045 s. These small local samples do
not establish a latency improvement. The code uses the common selected-provider
phase contract on all five adapters; native full-turn scenarios were not rerun
for this partial boundary conversion. No exhaustive or release gate ran.
Previously recorded cancellation/consumer failures and connection-cleanup
warnings remain open. The overall operation-count and statement-density goals
are not complete.

Evidence, exact commands, baseline archive, full census and statement traces,
failure logs and timings are under
`/var/folders/wk/6xxrr_7n3d9523zqxkz9trdr0000gn/T/brane-preparation-owner-rjpro0lw/`.

## Native file locks replace Memory coordination databases — 2026-11-04

R&D continuation from `51ac9d48a`. Each Observe corpus callback opened two
SQLite databases solely to obtain provider/scope exclusion. The same SQLite
coordination ran even when Core and the corpus used a native engine. These
were real connections and SQL submissions, not corpus queries.

The common Memory coordination owner now uses native shared/exclusive file
locks: `flock` on POSIX and `LockFileEx` on Windows. Persistent private files
contain a bounded, content-free hashed identity. Provider-before-scope ordering,
shared preflight, exclusive scope writers, provider-wide exclusion, owner-thread
inspection, cross-thread cleanup and process-death release remain. Existing
Windows ancestor/ACL/reparse custody is retained. Established files are never
rewritten or replaced; foreign or partial nonempty identity content fails closed.
Native corpus generation predicates, mutations and post-wait authority checks
are unchanged. No kernel or plugin contract is added. ADR-121/175 and the spine
record this coordination change; the old SQLite implementation is removed.

The coordination files use a new format/directory. Only one code generation may
run against a home; old/new concurrent processes are unsupported. Existing old
coordination files are left untouched. This does not migrate or reset corpus data.

| Counter, unchanged complete Memory turn | Before | After |
| --- | ---: | ---: |
| Database boundaries / acquisitions / cuts | 35 / 35 / 35 | 31 / 31 / 31 |
| Unbudgeted acquisitions | 13 | 9 |
| Python `execute()` | 709 | 669 |
| Python `executemany()` | 12 | 12 |
| New physical database connections during the action | 4 | 0 |
| Live database connections, start / peak / end | 6 / 8 / 6 | 6 / 6 / 6 |
| Provider/scope coordination locks during the action | 4 | 4 |

The measurement explicitly records the four file locks separately and asserts
both Observe callbacks retain their original exclusion. It includes all corpus
callbacks and completion notification. Database counts exclude no remaining SQL
owner; attribution and observer errors are zero. The ratchet is lowered to
31/669/12. The unmodified target remains red (`31 > 19`), with six other budget
checks passing. The six pre-existing fixture-prepared connections are reused;
this does not establish that all application connection lifetimes are correct.

Seventeen lock tests pass on each of macOS and Linux, including process contention,
crash release, concurrent first use, hostile identity and file replacement,
thread/fork custody, zero SQLite use and the portable Windows call/ABI check.
Three Windows-only tests are skipped on each host: native Windows behavior is
not verified. The disposable Linux container used an existing image, no network
and a read-only source mount, and was removed. Three real writer-path tests pass
for standalone Observe, profile Observe and revectorization, including revocation
after waiting. Fifteen consumer lifecycle/cleanup cases pass. One Memory pair
identity-mutation assertion fails identically on the isolated unchanged baseline;
it remains open. Sixty-four architecture/metadata checks pass. Ruff, whitespace
and affected source/directory structure checks pass.

Three alternating unprofiled baseline/current pairs measure median action time
1.311 → 1.297 s, Recall 0.162 → 0.159 s, model 0.343 → 0.343 s and Observe
0.056 → 0.054 s. This does not demonstrate a general latency gain. The common
coordination implementation serves every selected database; full native-engine
Memory workflows, native Windows and release qualification were not rerun.
The remaining boundary/statement defects and previously recorded failures remain
open; this is not completion of the overall objective.

Exact commands, complete census/driver traces, baseline failure reproduction,
macOS/Linux results and timings are under
`/var/folders/wk/6xxrr_7n3d9523zqxkz9trdr0000gn/T/brane-generation-file-locks-2dtxza9r/`.

## Inert retention-model child construction — 2026-11-04

R&D continuation from `68ec2f7ce`. The remaining Observe runtime observation was
inside `_preseal_model_inference_child`, before any model callback. The measured
Observe declines retention and never invokes that child. Constructing its optional
capability nevertheless opened a database acquisition to validate runtime
currentness. This was constructor-owned work, not an effect admission.

Bound inference-child construction now retains the exact loaded publication and
binding locally. Existing checked-publication consumers still explicitly observe
currentness. The shared binding implementation validates local mount, runtime,
source-root and participant identity; it neither reads storage nor advances the
publication frontier. Actual child invocation still acquires current runtime and
exact grant facts before disclosure. The implementation is common to all selected
adapters, and no plugin interface or database routine changes. ADR-071/121/175 and
the spine clarify this existing ownership rule.

| Counter, unchanged complete Memory turn | Before | After |
| --- | ---: | ---: |
| Database boundaries / acquisitions / cuts | 31 / 31 / 31 | 30 / 30 / 30 |
| Unbudgeted acquisitions | 9 | 8 |
| Python `execute()` | 669 | 668 |
| Python `executemany()` | 12 | 12 |
| Unattributed acquisitions / observer errors | 0 / 0 | 0 / 0 |

The fixed ratchet is lowered to 30/668/12 and forbids acquisitions from the inert
model-child constructor. The full unchanged scenario passes. Six budget checks
pass; the original 19-boundary acceptance test remains red (`30 > 19`).

Eighteen inference tests pass, including storage-free construction, a normal
grant revocation or plugin disable before construction blocking actual invocation,
change-back detection, and participant/mount closure during grant acquisition.
The construction test fences the underlying connection borrower as well as the
session ports; the original constructor behavior fails that test. Its initial
session-port-only fence was insufficient and was corrected before acceptance.
Both Memory revocation-after-preparation/claim tests pass. Seventy-eight focused
architecture checks pass. Ruff, whitespace and affected structure checks pass.
Three additional shared-publication cases produce one pass and two errors: the
older tests access a removed reader-owned `_connection` field. Both errors
reproduce on the isolated unchanged `68ec2f7ce` archive. They remain open and
are not counted as passes or used to claim connection-lifetime conformance.

Exact verification commands:

```text
.venv/bin/python -m unittest tests.integration.models.inference.test_model_inference_revalidation.PublishedBoundModelCurrentnessTests tests.integration.models.inference.test_bound_structured_inference
.venv/bin/python -m unittest tests.integration.agents.function_tools.native_storage.test_memory.SQLiteMemoryTests.test_recall_revocation_during_inert_handle_preparation_blocks_provider tests.integration.agents.function_tools.native_storage.test_memory.SQLiteMemoryTests.test_observe_grant_revoked_after_claim_still_blocks_provider
.venv/bin/python -m unittest tests.architecture.models.embedding.test_bound_model_embedding_architecture tests.architecture.memory.test_memory_runtime_boundaries tests.architecture.repository.test_import_and_core_boundaries tests.architecture.governance.test_storage_baseline_adr
.venv/bin/python -m unittest tests.integration.extensions.authorization.costs.test_memory_budget
.venv/bin/python -m unittest tests.integration.models.embedding.test_model_embedding_published_route.PublishedEmbeddingRouteTests.test_publication_proof_custody_and_foreign_roots_fail_closed tests.integration.models.embedding.test_model_embedding_published_route.PublishedEmbeddingRouteTests.test_mounted_reader_is_shared_without_standalone_downgrade tests.integration.models.embedding.test_model_embedding_published_route.PublishedEmbeddingRouteTests.test_mounted_reader_owner_generation_and_database_identity_fail_closed
```

Three alternating unprofiled baseline/current action samples, excluding fixture
setup and assertions, give medians of 1.225 → 1.226 s total, 0.150 → 0.149 s Recall,
0.343 → 0.328 s model, and 0.050 → 0.053 s Observe. They establish no general
latency improvement. Full native-engine Memory runs and release qualification
were not rerun for this local construction change. Remaining model-preparation,
provider-entry, delivery and notification owners, SQL density and the previously
recorded failures are still open; the overall goal is incomplete.

The census, complete Python driver trace, regression failure, exact verification
logs, isolated baseline and timing samples are under
`/var/folders/wk/6xxrr_7n3d9523zqxkz9trdr0000gn/T/brane-memory-entry-irnr488c/`.


### 2026-11-04 — bounded event and Move-page reads

R&D follow-up to `5eecccc86`; evidence:
`/private/tmp/brane-event-windows-7jtaijhd/`. This checkpoint includes the five
previously pending Recall files and retains the restored native-consumption guard.

The selected event port now reads aligned independent windows in chunks of 16,
each at most 256 rows. All five adapters preserve exact typed JSON-string
correlations, order, overlaps, empty groups and duplicate witnesses. There is no
new cache or lease; a later writer call observes preceding writes. Native queries
union bounded sequence keys and join payloads afterward, preserving Oracle CLOBs.
The infrastructure API digest automatically changes with the kernel port.

Terminal inventory groups root, Memory and child evidence, and reads cited IDs
as a set. Standard and function-tool inspection acquire a Move page's event and
relation evidence once, then pass it through the existing role validators.
Computer custody, prefix ordering, authority, cancellation, cardinality and
publication checks remain. The measured complete SQLite turn falls from 674 to
**660 executes**, with **31 operations and 12 batches** unchanged. Run terminal
falls 61 → 59; publication falls 102 → 90. Bounded role evidence for 1/8/32 model
Moves takes 3/3/6 queries. The remaining 56 conservative same-snapshot duplicate
reads are still present; this checkpoint does not claim to remove them.

Three unprofiled action samples are 1.1640/1.2698/1.1624 seconds (median 1.1640).
No latency improvement is claimed. Zero physical opens occur during the action;
complete fixture teardown closes 105/105 handles. Fresh budgets replayed against
`census.json` produce five passes and the same two failures: operation ratchet 29
and target 19. The execute ceiling is lowered from 668 to 660, not raised.

Verification is recorded in `sqlite-regression.json`, `terminal-final.json`,
`scaling-context.json`, `standard-context-final.json`, `http-inspection-final.json`,
`final-focused.json`, `adr-final.json`, `terminal-legacy-paths.json`,
`launch-readback-verified.json`, and the native directories. Complete SQLite model (23),
shared Move prefix (10), cancellation (9), terminal (9), event inventory/scaling
(9), turn observations (10), Standard Context (5), live HTTP inspection (9) and
selected prefix (2) groups pass across the recorded runs. The first Standard
Context attempt could not bind its loopback fixture in the sandbox; the explicit
local-fixture rerun passes all five. Architecture, Ruff and scoped strict
structure checks are recorded separately.

The native launcher runs two event-window contracts, the complete Memory turn
and terminal-corruption rollback on PostgreSQL, MySQL, Oracle and SQL Server.
All behavior passes. The initial Oracle/SQL Server count assertion omitted one
existing ordinary-snapshot lifetime query; its corrected assertion separately
counts data and protocol SQL and passes on both. Empty batches return without
SQL on every adapter. Original failure evidence is
preserved. Test selectors and launch commands are in `native/commands.json` and
`native-count-check/commands.json` and `native-empty-check/commands.json`; each
launcher removes only its own fixtures. The final empty-batch checks pass on all
three affected native adapters, with zero data or protocol SQL for empty input.
No native full-suite or release-qualification claim follows.

Pristine `git archive 5eecccc86` comparisons are in `pristine/` and the four
`baseline-*.json` reports, with zero foreign-source modules. They reproduce seven
stale terminal/index failures and nine older HTTP/prefix errors. Repaired tests
now reach current ownership boundaries instead of missing attributes; no failing
assertion is skipped. Terminal readback is provisional, so a readback exception
must roll back terminal state. Commit-acknowledgement loss remains unknown after
commit. The lower terminalizer's known rollback and the coordinator's unclosed
Run classification are asserted separately.

The additional legacy launch-failure test also fails on pristine `5eecccc86`:
it called a provisional closure read “postcommit” and expected failed durable
parents after rollback. Its current assertion proves the fault is reached, the
lower terminalizer is unavailable, Job/Run/delegation remain unchanged and no
closure event commits. All three launch-failure tests pass; the other thirteen
sequential terminal/native-fact cases pass without changes. No product result
classification was altered by this test repair.

Final capture confirms 31/660/12 with zero observer errors. All measured product
hashes match the final tree. Ruff, diff checks and strict structure checks pass
for 21 affected scopes; ADR-175 is 399 lines and its 58 directly relevant ADR
checks pass. No disposable `brane-event-windows-*` containers remain. The two
explicit performance budget failures remain the outstanding measured gates.

## 2026-11-04 follow-up: captured policy and OAuth receipt correctness

R&D based on `3c06ca103`. Evidence is retained in
`/private/tmp/brane-run-policy-oj06paai/`; this section supersedes the current
counts above without rewriting the earlier checkpoints. No ADR, authority
boundary, plugin contract or external-outcome classification changes here.

Captured Run policy now reads its Run, Job and canonical creation roots in one
bounded data query, shared across all five adapters. The two root-key selections
retain duplicate witnesses and join event payloads afterward, avoiding a payload
Cartesian product or Oracle CLOB union. Exact typed identities, source, payload,
chronology, required capture and historical fallback validation remain. SQLite
uses its existing identity indexes; PostgreSQL uses its existing typed Run and
Job indexes with parameterized root lookups. No cross-transaction cache is added.
The query-count contract records ordinary snapshot protocol separately: SQLite
and MySQL add zero, PostgreSQL two, and Oracle/SQL Server one statement.

The broader checks exposed an additional admitted-writer defect: OAuth reflected
recipient rejection and credential-custody closure still used unregistered event
appends. Phase exit rolled them back. The local attempt could reject a response
without leaving the required durable rejection for subsequent owners. All five
adapters now use the existing scoped event command. A callback's unrelated write
still fails the phase and rolls back; the correction acknowledges only the
validated command, never arbitrary participant writes. Unknown external effects
remain unknown, and custody closure does not remove recipient rejection.

Native verification exposed a separate MySQL combined-read failure: the result
contained a relation key with null relation columns, although direct and simpler
joined reads found the exact row. The primary-key relation query now has an
explicit one-row bound, preserving its result in the combined read without an
extra database call. MySQL documents that `LIMIT` prevents derived-table/CTE
merging ([optimizer documentation](https://dev.mysql.com/doc/refman/8.4/en/derived-table-optimization.html)).
The observed before/after result supports this bounded correction; it is not a
claim that every other combined native query has been audited. All existing
canonical relation and participant validation remains.

Final focused verification:

- `oauth-module-readback-final.log`: the complete SQLite OAuth execution module
  passes **12/12**, including reflection, expiry, revocation and closure evidence.
- `receipt-journal-final.log`: complete SQLite participant-lifetime and selected
  journal classes pass **51/51**. `resource-fixture-fixed.log` records **4/4**
  formerly broken resource-custody cases passing with an explicit session owner.
- `oauth-final/<engine>/test-result.json`: both new receipt contracts pass on
  **PostgreSQL, MySQL, Oracle and SQL Server**, with zero skipped cases or foreign
  source imports. Each exercises real canonical invocation readback, committed
  rejection/closure, and rollback after an unrelated callback write.
- `postgres-verified/` records **15/15** policy/Memory checks. `native-final/`
  records **5/5** on each of MySQL, Oracle and SQL Server, including the complete
  Memory action and exact query-count/currentness contracts. Initial query-plan,
  fixture-owner and protocol-count failures are retained separately, not hidden.
- `model-policy-final.log`: **3/3** model-policy cases pass. The fixture persists
  the requested policy before canonical Run capture; it no longer substitutes
  only an in-memory snapshot. `architecture-final.log`: **24/24** ADR composition
  checks pass against equivalent current Accepted wording; no invariant is dropped.

Pristine comparisons use `git archive 3c06ca103` with both imports and working
directory inside that archive. `pristine-cwd-check.log`, `baseline-oauth/` and
`baseline-resource/` reproduce the old policy/ADR, OAuth and custody-fixture
failures. All **8,348 tracked blobs** still match the checkpoint after testing,
and the runners report no foreign project modules. The earlier incorrectly
located `pristine-check.log` is not baseline evidence. The inventory records
source-history attribution separately from verified first-failing-commit proof.

Final complete Memory census: **31 operations/acquisitions/cuts, 647 executes,
12 batches**, zero unattributed and seven unbudgeted acquisitions. It contains
424 reads, 88 mutations, 82 transaction controls and 53 PRAGMAs. The captured-policy
change removes 13 executes: initialization 37→32, main model claim 51→46 and
turn publication 90→87. Conservative identical reads within an observed,
unmutated transaction fall from 56 to **50**. The operation count is unchanged.

The unchanged seven budget assertions replayed against the fresh census produce
five passes and two failures. The execute ceiling tightens **660→647**; the
operation ratchet remains **29** and the target **19**. Neither is raised,
skipped or made green by changing the scenario. The measurement still declines
new Memory retention and cannot establish that full user workflow.

Three unprofiled action samples are **1.0689 / 1.0588 / 1.0741 seconds**. These use
controlled providers and exclude setup; they are not Shell latency or a paired
old-source speedup measurement. The measured action opens zero physical
connections; teardown closes **105/105**, leaving zero. No ResourceWarnings
occur in the final capture, timing or affected SQLite workflow logs.

The final scoped Ruff, diff and structure checks are recorded with the source
manifest. Nineteen affected directories satisfy the strict default structure
policy without exceptions; ADR-175 remains 399 lines. All disposable
`brane-run-policy-*` containers were removed. Full native product suites, populated
Shell latency, native Windows locking and release qualification remain unrun.
The [current report](storage-performance-results-2026-10-31.md) collects the
manual retest sequence and remaining performance owners.

## 2026-11-04 follow-up: publication fact reuse and broader workflow evidence

R&D from `7c0800cc9`. Evidence and source manifests are in
`/private/tmp/brane-turn-publication-e1_bjr6x/`. The publication writer now supplies
its already admitted canonical personal turn and private principal to output
publication. It retains the pre-publication mutation guard, terminal revision CAS,
canonical validation of new facts and acknowledged cleanup. No authority lifetime,
plugin boundary, kernel contract or ADR changes. A focused test prohibits the
publisher from calling its turn reader again inside the admitted writer.

The same complete Memory action passes at **31 operations, 645 executes and
12 batches**: publication falls 87→85 and every other measured phase is unchanged.
There are zero unattributed and seven unbudgeted acquisitions. The action contains
422 reads, 88 mutations, 82 transaction/savepoint controls and 53 PRAGMAs.
Conservative same-transaction repeated reads fall 50→48. This is a small statement
correction, not progress on the remaining operation count. The statement ceiling
tightens 647→645; the 29-operation ratchet and 19-operation target remain red.
All seven actual budget test methods were replayed against this fresh census:
five pass and those two fail. No budget or assertion was weakened.

Focused correctness evidence:

- `publication-artifacts.log`: **28/28**, the complete SQLite publication class
  and artifact-custody module.
- `publication-boundaries.log`: **15/15**, seven Memory publication adversarial
  cases plus the complete sequential-publication module. Mutation, forged facts,
  late cancellation, lost commit acknowledgement and cleanup failure remain covered.
- `actual-memory-plugin.log`: **3/3**, using the unchanged first-party Memory 0.2.4
  package. Retention, remount, Recall, forgetting and subsequent empty Recall pass;
  missing grants and a real metadata-callback revocation still deny use. The Memory
  package is clean at external repository `938578331ddef12e16617c51ef4e7c3c56152a5e`;
  its ten declared source files are hashed in `installed-memory-source.json`.
  Unrelated external-repository working changes were neither used nor modified.

Final log review found ResourceWarnings in the passing sequential-worker fixture
module: its configured session services were never closed. All seven construction
sites now register `service.close` with a local `ExitStack`, before temporary-home
deletion. The allocation-trace reproducer is clean afterward, and all **8/8**
worker tests pass with zero ResourceWarnings after forced collection
(`worker-cleanup-final.json`). No product lifetime rule changes. An attempted
whole-module native meter capture reported `observer_disarm_failed`; it is retained
as invalid diagnostic evidence and supplies no trustworthy handle-count claim.

The separately measured **public model → MCP → model launch** passes with one
remote dispatch, two model responses, three completed Moves and a completed Run.
It uses **1,273 executes and 18 batches**, including 918 read executes. Exclusive
counts are 647 executes/16 batches in the two model callbacks, 255 executes in
surrounding tool orchestration, 185 executes/two batches inside the MCP executor,
and 186 executes in remaining launch/terminal work. The older 193-call MCP figure
described an inner invocation in another harness; it was not the full workflow.

The MCP native ledger records 66 transactions and 87 autocommit read submissions,
with no unclosed transaction. These are physical observations, not a claim of
153 distinct logical operations or independent snapshots. Of the standalone
reads, 83 check runtime publication and four check Profile changes. Saved-source
observations bracket their metadata reads with publication reads and repeat that
work inside authority materialization. This identifies a concrete next owner for
consolidation; callback-bearing branches must retain their fresh observations.
No MCP product correction is included here. The capture uses the actual public
launch with its normal checks; only local model replies, human confirmation and
the loopback MCP destination are fixture seams. Setup and verification SQL are
excluded. The action opens no physical connection; teardown closes all 56 handles.

The Memory action also opens no physical connection and closes all 105 fixture
handles at teardown. Three fresh unprofiled action samples are **1.2374 / 1.2820 /
1.1853 seconds**; no paired timing comparison or speedup is claimed. The earlier
timings remain historical. The actual plugin check establishes retention behavior
separately; the timed Memory fixture still declines retention.

`verification.json` records repeatable selectors, outcomes and validation limits.
Ruff, diff whitespace, linked local targets and strict structure checks pass for
the five affected source/test directories. No exhaustive native suite, populated
Shell latency, native Windows locking or release qualification was run. The four
native adapters were not rerun for the two-read publication change; the prior
all-engine repair evidence retains its documented scope. The consolidated report
is ready for functional manual retesting and keeps the performance goal open.


## Saved MCP source observation and expiry repair — 2026-11-04

Evidence: `/private/tmp/brane-saved-source-aSmrAg/`. Base: `03123a00f`.
Mode: R&D; existing ADR-175 observation ownership, with no ADR, kernel port,
plugin API or database schema change.

The ordinary published saved-source reader now acquires runtime changes in its
existing admitted metadata snapshot and passes that observation to the catalog
participant materializer. It no longer surrounds that cut with independent
publication reads or opens another read inside that pure materializer. The
existing materializer is extracted from `authority.py` into `participants.py`;
its caller/client/policy validation is retained. Eligibility still requires the
original implementation and complete published inputs. Custom callbacks and
supplied-session/source-input paths retain their preceding protocol. No lease
crosses a provider effect and no permission result is cached between operations.

Restoring the old cleanup-delay test exposed a separate product bug: the owned
read closed after readiness had already been checked. The check now follows
cleanup, using the same original wall/monotonic deadline. A lost cleanup still
withholds the result; a slow cleanup cannot release an expired observation.
This correction adds no SQL.

The identical public model → MCP → model launch passes at **1,248 executes,
18 batches and 893 read executes**, versus the preceding 1,273/18/918 capture.
The driver ledger records **66 transactions and 48 standalone read submissions**,
versus 66 and 87. These are native observations, not a business-operation budget.
Exclusive execute counts reconcile: model callbacks 637, tool orchestration 243,
inner MCP invocation 183, remaining launch/terminal 185. The two model callbacks
contain 16 batches and the inner MCP invocation two. Runtime publication accounts
for 44 remaining standalone reads; Profile configuration accounts for four.
The unchanged full Memory count is still its last measured **31/645/12**;
it was not rerun for this catalog-only product change. Its 29-operation ratchet
and 19-operation target remain red.

The MCP profiler is valid, with zero untraced executions or observer errors and
no unclosed transactions. Setup/consent and verification are excluded. The action
opens zero physical connections; six fixture-owned handles remain live through
the action. Complete teardown closes all 56 opened handles. Source hashes match
before and after the capture. The profiled elapsed time is not a latency claim.
The failed DNS-proxy capture is retained separately and contributes no counts.

Verification and fixture corrections:

- The four new saved-source cases pass on SQLite, PostgreSQL, MySQL, Oracle and
  SQL Server: exactly one phase with no independent reader, real disconnect,
  real caller-plugin revocation, and unavailable cleanup. Native runs verify
  behavior, not whole-workflow cost. PostgreSQL/MySQL/SQL Server precede the final
  DNS fixture correction; Oracle follows it, with identical product code and
  contract assertions. All owned disposable containers are removed.
- The final catalog/CLI/HTTP/public-launch replay passes **50/50**. It includes
  static credential confinement and revocation after settlement before model
  disclosure. Final caller/runtime adversaries pass **20/20**. The independent
  complete authority/discovery modules pass **29/29**; direct fixture consumers
  pass **22/22**. These groups overlap and are not summed as unique tests.
- Eight older catalog failures reproduce from pristine `03123a00f`. Reader
  instrumentation now follows the actual phase, and legacy runtime fixtures pin
  their admitted history. The expiry failure is preserved before its repair.
- The two complete catalog modules reproduce 27 errors on that pristine source:
  each reused storage already closed by its first test. Each test now owns its
  runtime. Oracle's initial setup failure was a fixture resolver intercepting
  native driver DNS. Loopback resolution now delegates to the real resolver,
  including its six-argument call. The initial proxy-only correction failed to
  reach the gateway's other modules and was discarded; its failures are preserved.
- Final warning review found two independently loaded test runtimes without
  cleanup. Both now close explicitly; the 20 runtime-boundary cases pass with
  zero ResourceWarnings after forced garbage collection (`runtime-cleanup.json`).
  This test-only cleanup followed the MCP capture; measured product code is unchanged.
- Exact package inventories are updated without weakening package assertions.
  The layout test passes. The separate runtime-loading import guard remains red
  with the same 95 references on pristine and current source; its complete set
  comparison is recorded, and the issue remains in the single repair inventory.

`verification.json` records selectors, source hashes, commands, checks and limits.
No full native product suite, native Windows run, Shell latency measurement,
release qualification or dependency repin was performed. The full MCP workflow's
1,248 executions still require further owner-level consolidation; this checkpoint
is not completion of the performance goal.
