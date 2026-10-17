# Selected-database projection retirement — R&D checkpoint

This implements the existing explicit-retirement choice in Accepted
[ADR-161](../../adr/decisions/relevance/ADR-161-durable-relevance-projection-maintenance-authority-boundary.md)
under [ADR-175's selected-storage ownership](../../adr/decisions/substrate/ADR-175-startup-selected-core-storage-adapters.md).
It adds no new architecture authority, public eligibility or release qualification.
The live development home has not been reset, migrated, restarted or activated.

## Observed failure and change

The real Local Vector worker could freeze an indexing Job after an unconfirmed
model effect, and HTTP exposed **Discard unfinished index and rebuild**. The
selected-database worker adapter nevertheless rejected every retirement request.
The baseline HTTP scenario failed in 3.470 seconds; its preserved log is
`/private/tmp/brane-selected-retirement-baseline.log`.

The host now supplies an exact `abandon_generation` storage view after the existing
operator-recovery checks. The plugin returns its existing retirement receipt only
after that view retains retirement. The host independently checks committed
selected-database custody before accepting the receipt. Neither a shaped response
nor a caught uncertain commit can release quarantine by itself.

`RelevanceProjectionGenerationStore` owns the persistence operation. Its new
normalized relation, `relevance_projection_retirements`, contains only a Job key
and exact request digest. The Job key references the frozen Core coordination
record; that record retains the operation and target coordinates. Update/delete
triggers keep the retirement fact immutable. It is not a second canonical event
history or a JSON copy of the frozen Job.

Within the caller's existing serialized transaction, each adapter:

- requires an unfinished `outcome_unknown` Job with its retained operation;
- records the exact retirement request, rejecting a conflicting request;
- abandons existing building or unsettled-ready publication state;
- preserves an already abandoned state after a lost abort response;
- removes only that Job's message and record vectors, cascading through their
  lexical/native child rows;
- preserves source content, operation journal, promoted base, provisioning facts
  and the original uncertainty; and
- rejects later generation or operation-journal writes for the retired Job.

No generation or operation reservation is invented when none exists. Vector
space, source material, model access and DDL authority are absent from retirement.
A lookup-only context refuses a writer before opening a database session. Lost
replies and unconfirmed commit acknowledgements recover only an existing exact
receipt; an absent receipt remains unresolved. Core's existing abandonment event
and terminal Job transition still commit together, followed by a fresh Job with
new identities and current authorization.

## Focused evidence

The actual HTTP/plugin path passes on SQLite and PostgreSQL. It covers preserved
uncertainty, a fresh successful successor, lost response, read-only receipt lookup,
lost request without receipt, atomic Core abandonment/Job failure, stale recovery
revision, wrong home/history, forged receipt custody, and lost selected-store
commit acknowledgement. SQLite exercises the wider failure matrix; PostgreSQL
exercises the normal recovery and lost-response path.

The shared generation and scoped-storage tests exercise SQLite, PostgreSQL and
Oracle, including missing reservations, immutable receipts, late-write rejection,
rollback, already aborted state and preservation of promoted bases. Oracle tests
that retain source-wide uncertainty now use separate schemas; cleanup never
clears uncertainty merely to make the next synthetic test admissible.

The native PostgreSQL HNSW and Oracle IVF check creates and populates an actual
index, loses finalization, then retires the frozen generation. Both engines retain
16 native rows after transaction rollback and zero after commit. The native index
and all three provisioning-step records remain intact, and source bodies remain
readable. This verifies row retirement, not physical DDL cleanup.

Commands used (from the isolated Core checkout, using Python 3.14):

```bash
BRANESPACE_RELEVANCE_PLUGIN_ROOT=/private/tmp/branespace-unified-plugin-storage-20261017 \
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v \
  tests.integration.relevance.storage.test_projection_generations.SQLiteProjectionGenerationTests \
  tests.integration.relevance.storage.test_provider_state.SQLiteProviderStateTests.test_retirement_cannot_write_journal_or_acquire_vector_authority \
  tests.integration.relevance.storage.test_provider_state.SQLiteProviderStateTests.test_retirement_lookup_opens_no_writer_and_cannot_fabricate_missing_receipt \
  tests.integration.relevance.runtime.test_selected_worker_recovery.SQLiteSelectedWorkerRecoveryTests

BRANESPACE_RELEVANCE_PLUGIN_ROOT=/private/tmp/branespace-unified-plugin-storage-20261017 \
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B /private/tmp/brane-run-native-postgresql.py \
  tests.integration.relevance.storage.test_projection_generations.PostgreSQLProjectionGenerationTests \
  tests.integration.relevance.storage.test_provider_state.PostgreSQLProviderStateTests.test_retirement_cannot_write_journal_or_acquire_vector_authority \
  tests.integration.relevance.storage.test_provider_state.PostgreSQLProviderStateTests.test_retirement_lookup_opens_no_writer_and_cannot_fabricate_missing_receipt \
  tests.integration.relevance.runtime.test_selected_worker_recovery.PostgreSQLSelectedWorkerRecoveryTests.test_http_retirement_preserves_uncertainty_and_admits_a_fresh_generation \
  tests.integration.relevance.runtime.test_selected_worker_recovery.PostgreSQLSelectedWorkerRecoveryTests.test_lost_retirement_response_is_reconciled_by_read_only_receipt_lookup

PYTHONPATH=. /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/brane-run-oracle-worker-observed.py \
  tests.integration.relevance.storage.test_projection_generations.OracleProjectionGenerationTests \
  tests.integration.relevance.storage.test_provider_state.OracleProviderStateTests.test_retirement_cannot_write_journal_or_acquire_vector_authority \
  tests.integration.relevance.storage.test_provider_state.OracleProviderStateTests.test_retirement_lookup_opens_no_writer_and_cannot_fabricate_missing_receipt

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/brane-run-native-postgresql.py \
  tests.integration.relevance.native_vectors.test_retirement.PostgreSQLNativeRetirementTests

PYTHONPATH=. /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/brane-run-oracle-worker-observed.py \
  tests.integration.relevance.storage.test_projection_generations.OracleProjectionGenerationTests.test_retirement_and_vector_removal_roll_back_and_receipt_is_immutable \
  tests.integration.relevance.storage.test_projection_generations.OracleProjectionGenerationTests.test_retirement_removes_derived_vectors_and_preserves_uncertain_history \
  tests.integration.relevance.storage.test_projection_generations.OracleProjectionGenerationTests.test_vectors_journal_and_progress_commit_or_roll_back_together \
  tests.integration.relevance.native_vectors.test_retirement.OracleNativeRetirementTests
```

These are accumulated focused checks, not a repeated full product suite. The first
SQLite batch caught a missing test import; its corrected test and the additional
lost-abort case passed separately. Oracle first rejected the new table because it
was missing from its exact runtime inventory; that entry was corrected. The next
Oracle batch exposed interference between frozen synthetic sources; two affected
cases passed after schema isolation, alongside rollback and real IVF retirement.

Logs use `/private/tmp/brane-selected-retirement-` with suffixes `sqlite.log`,
`sqlite-followup.log`, `boundaries.log`, `postgresql.log`, `native-postgresql.log`,
`oracle.log`, `oracle-followup.log` and `oracle-isolated.log`. Oracle runners retain
exact disposable-user cleanup records. PostgreSQL containers are removed by the
owned runner. Tests use synthetic data and no external model calls.

## Closeout evidence

Across the focused runs, **75 distinct checks passed**: 28 SQLite behavior
checks, 19 PostgreSQL checks, 17 Oracle checks, eight MySQL checks and three
architecture checks. Ruff, Python parsing, whitespace checks and 23 scoped
structure checks passed, without new exclusions. This is accumulated R&D evidence,
not a single clean integrated rehearsal or release gate.

The remaining SQLite follow-ups used `python -B -m unittest -v` with these exact
selectors (the runtime cases also use the plugin-root environment above):

```text
tests.integration.relevance.storage.test_projection_generations.SQLiteProjectionGenerationTests.test_retirement_preserves_existing_abort_when_core_never_received_it
tests.integration.relevance.storage.test_provider_state.SQLiteProviderStateTests.test_retirement_lookup_opens_no_writer_and_cannot_fabricate_missing_receipt
tests.integration.relevance.runtime.test_selected_worker_recovery.SQLiteSelectedWorkerRecoveryTests.test_retirement_receipt_requires_committed_selected_store_record
tests.integration.relevance.runtime.test_selected_worker_recovery.SQLiteSelectedWorkerRecoveryTests.test_unknown_retirement_commit_recovers_receipt_without_second_write
tests.integration.relevance.storage.test_provider_state.SQLiteRecordProviderStateTests.test_explicit_retirement_removes_record_vectors_and_preserves_content
tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_sqlite_code_lives_only_in_data_layer
tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_kernel_does_not_import_concrete_layers
tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_data_layer_does_not_import_app_bootstrap_or_surfaces
```

MySQL used the same Python with the disposable runner
`/private/tmp/brane-run-mysql-retirement-observed.py`. These generation methods
were selected on `tests.integration.relevance.storage.test_projection_generations.MySQLProjectionGenerationTests`:

```text
test_retirement_accepts_unsettled_ready_but_never_promoted_generation
test_retirement_and_vector_removal_roll_back_and_receipt_is_immutable
test_retirement_never_invents_missing_generation_or_replaces_receipt
test_retirement_preserves_existing_abort_when_core_never_received_it
test_retirement_removes_derived_vectors_and_preserves_uncertain_history
test_seed_references_exact_published_base_without_copying_its_identity
```

The two `test_retirement_*` methods on
`tests.integration.relevance.storage.test_provider_state.MySQLProviderStateTests`
completed its scoped-facade checks. All eight scenarios passed in bounded runs.
A diagnostic rerun confirmed the larger batch's server failure: Docker reported
`OOMKilled=true` and exit 137 at the fixture's 1 GiB memory limit. The same eight
checks then passed together in 49.342 seconds with a 2 GiB disposable-container
limit. Peak sampled cgroup usage was 1,319,428,096 bytes; the server remained
running with no OOM and exit code zero before cleanup. A delayed 45-second stack
dump caught normal final-test schema setup; the test subsequently completed.
This establishes adequate resources for this fixture, not a universal product
memory minimum or MySQL stress qualification. Application timeouts are unchanged.
The diagnostic logs are `/private/tmp/brane-mysql-batch-memory-observation.log`
and `/private/tmp/brane-mysql-retirement-2gb.log`. The eight checks are the same
checks counted above, not eight additional checks. All owned containers were
removed and the live development home remained untouched.

Preserved MySQL logs use the same prefix with `mysql.log`, `mysql-observed.log`,
`mysql-diagnostic.log`, `mysql-seed.log` and `mysql-facade.log`. The original runner's
buffered timeout lost per-case progress, so its temporary diagnostic replacement
streams sanitized output and records delayed stacks and final container state.
All owned containers are removed in its cleanup. The added record/facet check is
in `record.log`; it verifies that retiring vectors preserves canonical records
and their version branes.

The substantive review covered exact target binding, normalized ownership,
transaction rollback, native FK cascades, absent reservations, late writes,
forged receipts, stale operator authority and uncertain commits. It found and
covered the lost-abort case; no independent architecture choice was introduced.

## Remaining scope

Physical removal is now exercised through a separate, closed adapter operation;
see [the native cleanup checkpoint](native-vector-retirement-rd.md) for its bounded
scope and outstanding Shell integration. Logical retirement does not replay,
settle or erase uncertain native DDL and grants no feature-plugin DDL access. SQL Server execution has not been run for this change. Native
engine admission, managed online provisioning, exhaustive qualification, shipping
artifacts and public release are not established by these focused checks.
