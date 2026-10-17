# Oracle native vector recovery R&D

This is implementation evidence for Accepted ADR-175, not a new architecture
choice or release qualification. It covers fresh schemas in the isolated
`codex/unified-instance-storage-rnd` worktree. No development home was opened,
reset, migrated, restarted or activated.

## Recovered state

The Oracle logical archive now captures adapter-owned message, initial Memory
and rebuilt Memory vector tables, their exact float32 values, model-space
geometry, observed runtime grants, IVF recipe and entered/settled provisioning
records. All remain in the selected Oracle database, related to their canonical
source/generation records. Restoration uses the existing closed maintenance
lease; it does not invoke the online provisioner or settle an uncertain step.

The archive is `branespace-oracle-logical-v3`. Its authenticated header includes
the normalized catalog. Fixed schema definitions must still match the adapter's
admitted migration profile. Derived objects must match canonical intent and the
adapter's physical templates. An archive cannot supply executable DDL or choose
an arbitrary table, index, runtime user or vector dimension. No older archive
format is accepted by this fresh-schema slice.

Restoration re-creates the captured native object set from locally generated SQL,
then restores typed rows and observed narrow grants. It checks the complete
logical fingerprint before publishing a new history. Recreating a table does not
use cascading constraint removal. A dispatched failure remains closed and cannot
be automatically retried. Archive authentication holds a private copy through
replacement, so changing the original path after preparation changes no input to
the replacement.

An entered but unacknowledged table, grant or index remains unacknowledged.
Captured absence stays absent. Static privilege refresh validates and preserves
native grants without broadening them or granting access to IVF internal tables.

## Oracle IVF internals

The exercised Oracle 23.26.3 global IVF implementation creates centroid and
centroid-partition tables. Oracle describes these internal structures in its
[IVF documentation](https://docs.oracle.com/en/database/oracle/oracle-database/26/vecse/understand-local-inverted-file-flat-vector-indexes.html).
That page also discusses local partitioned indexes, which this R&D profile does
not admit.

Capture reads the exact owner's `DBMS_METADATA.GET_XML('VECTOR_INDEX', ...)`
metadata and binds the index, base-table object IDs, owner, dimensions, metric,
accuracy and target partition count. The centroid table is named and identified
in that metadata. Its paired partition table uses the tested global-IVF naming
rule containing those same object IDs; both table shapes are inspected. Catalog
links identify their indexes and LOBs. Only those exact internal objects are
omitted from the logical archive. A similarly named `VECTOR$...` table is rejected.
This is a bounded engine profile, not a general Oracle-internals API guarantee.

The connected owner does not need access to the global `VECSYS.VECTOR$INDEX`
catalog. Physical IVF pages and trained centroids are rebuilt rather than copied.
Vector bits, the admitted index recipe, target partition count and relational
eligibility remain exact; byte identity of index internals is not claimed. The
empty-built one-partition index is recreated before row restoration; a populated
eight-partition recipe is recreated after restoration.

## Focused verification

The tests use random, disposable users in the existing local Oracle test
container. Only their owned schemas are created and removed. The fixed recovery
profile is pinned in a temporary fixture directory; the bundled qualification
profile is unchanged.

The native scenarios cover actual row loss and replacement, exact signed-zero
and subnormal components, initial and promoted Memory, message IVF, narrow grants,
uncertain and absent effects, arbitrary prefix objects, archive authentication,
held-copy custody and refusal to dispatch replacement twice. Native Memory recall
is exercised after replacement, including a forgotten item excluded by its
restored tombstone. Forgetting records an exclusion; this check does not claim
immediate physical erasure of the retained vector.

**22 distinct focused checks passed:** 11 real Oracle recovery checks, eight
archive/manifest boundary checks and three architecture checks. The first native
batch passed six scenarios; its seventh reached successful recall but incorrectly
asserted immediate physical vector erasure. After correcting that test to inspect
the existing tombstone contract, it passed alongside held-copy custody and three
static-vector regression checks. No production change was needed for forgetting.

The initial replacement probe also exposed static privilege refresh rejecting
valid derived tables; it now recognizes only inspected native objects. A later
assertion expected the older generic Oracle privilege error, while this engine
correctly returns ORA-41900 for forbidden UPDATE. The final test checks that exact
result. Earlier failure logs remain under `/private/tmp/brane-oracle-native-restore-rd*.log`.

Commands ran from the Core worktree with its Python 3.14 environment. The
Oracle runner supplies disposable credentials in memory and records exact schema
cleanup; it never reads application credentials. A read-only final inspection of
all 44 accounts named in this investigation's cleanup records found zero remaining.

```bash
PYTHONPATH="$PWD:/private/tmp" /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/brane-run-oracle-worker-observed.py \
  tests.integration.substrate.restore.oracle_native.test_recovery.OracleNativeRecoveryTests \
  tests.integration.substrate.restore.oracle_native.test_generations.OracleRebuildRecoveryTests \
  tests.integration.substrate.restore.oracle_native.test_generations.OracleMessageRecoveryTests
```

The seven-scenario first batch took 175.980 seconds. Its log is
`/private/tmp/brane-oracle-native-recovery-scenarios.log`. The subsequent five-check
closeout, including the corrected assertion and the added held-copy check, passed
in 95.661 seconds:

```bash
PYTHONPATH="$PWD:/private/tmp" /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/brane-run-oracle-worker-observed.py \
  tests.integration.substrate.restore.oracle_native.test_recovery.OracleNativeRecoveryTests.test_restored_native_recall_excludes_forgotten_rows \
  tests.integration.substrate.restore.oracle_native.test_recovery.OracleNativeRecoveryTests.test_archive_authentication_and_held_copy_precede_native_replacement \
  tests.integration.substrate.restore.oracle.test_vector_archive.OracleVectorArchiveTests

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v \
  tests.integration.substrate.restore.oracle_native.test_manifest \
  tests.integration.substrate.restore.custody.test_backup_archive

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v \
  tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_sqlite_code_lives_only_in_data_layer \
  tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_kernel_does_not_import_concrete_layers \
  tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_data_layer_does_not_import_app_bootstrap_or_surfaces
```

Logs are `/private/tmp/brane-oracle-native-recovery-{closeout,boundaries,architecture}.log`.
The eight boundary checks passed in 0.086 seconds; the three architecture checks
passed in 7.513 seconds. Ruff check and format-check passed for all 29 changed
Python files. `git diff --check` passed.

The strict structure checker passed for the complete Oracle adapter and the
restore test subtree, with no exceptions. Reports are
`/private/tmp/brane-oracle-native-recovery-{structure,test-structure}.json`.
Oracle Memory implementation modules moved under `oracle/agents/memory`, matching
the existing PostgreSQL ownership grouping and keeping the Oracle root within its
15-entry limit. This is an internal import-path change, not a storage interface
or schema change.

## Remaining scope

This is same-deployment recovery under the existing excluded maintenance path.
Unknown or drifted native definitions refuse admission and require inspection.
The work does not add cloning, cross-version import, missing-tail disaster
recovery, managed online provisioning or an index-retirement workflow. It does
not repin release profiles, qualify distribution artifacts or authorize public
release. Other native database profiles and the remaining installation/lifecycle
work continue separately.
