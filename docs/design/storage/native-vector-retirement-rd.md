# Native vector retirement — R&D checkpoint

This implements a bounded part of the already accepted retirement boundary in
[ADR-175](../../adr/decisions/substrate/ADR-175-startup-selected-core-storage-adapters.md)
and [ADR-161](../../adr/decisions/relevance/ADR-161-durable-relevance-projection-maintenance-authority-boundary.md).
It adds no architecture authority or release eligibility. The live development
home remains untouched; all executed mutations used disposable schemas.

## Observable behavior and boundary

The existing [logical retirement](selected-projection-retirement-rd.md) removes
an unfinished generation's vector rows while preserving its frozen operation and
uncertain effect. The trusted PostgreSQL and Oracle storage adapters now also
implement `NativeVectorLayoutProvisioner.retire_message_layout` for the physical
message-vector table and its native index. The request reuses the exact typed
`ProjectionRetirementRecord`; callers provide no SQL, table name or model handle.

The method requires the exact selected instance/history, a completed canonical
abandonment, its matching provider retirement digest, a terminal failed Job, a
frozen unpublished coordination record, and no remaining message vectors. Every
retained preparation step must be settled. A provider receipt alone, an active or
promoted generation, a different request/history, or unresolved preparation
cannot authorize cleanup. A generation with no native preparation intent returns
no physical receipt; unexpected native objects still fail inspection.

The adapter verifies its own table, FK, grants, index recipe and canonical
preparation events. Separate operator credentials, the general-maintenance lock
and the exact object lock remain required. Ordinary runtime credentials gain no
DDL or native-journal writes; feature plugins never receive this port.

Cleanup appends a `retire` intent and optional completion to the existing protected
native step relation and canonical event history. Its payload also binds the
logical retirement digest and abandonment event. Preparation facts are retained
unchanged. No new object identity, competing history or private database is added.

DDL executes outside the content writer. The exact table drop removes its owned
index; unrelated dependencies are refused. PostgreSQL uses `RESTRICT`; Oracle
uses `PURGE` and rejects dependent views before entering the step. This follows
the documented [PostgreSQL DROP TABLE](https://www.postgresql.org/docs/17/sql-droptable.html)
and [Oracle DROP TABLE](https://docs.oracle.com/en/database/oracle/oracle-database/26/sqlrf/DROP-TABLE.html)
behavior. It does not clean up arbitrary old promoted generations or Memory
indexes. Only an already abandoned, unpublished message generation is admitted.

A lost drop acknowledgement retains intent. An explicit later invocation can
reconcile that exact intent with the object's confirmed absence without issuing
another drop. If the object still exists, cleanup remains unresolved and never
replays DDL. Missing objects without retirement intent, changed definitions and
objects recreated after completion are rejected. Original model uncertainty is
never rewritten.

## Recovery and implementation scope

The closed native recovery catalogs accept missing objects only with verified
retirement intent. They preserve whether cleanup completion was recorded.
Actual backup and replacement checks cover both completed cleanup and a drop
whose acknowledgement was lost. Neither case resurrects the native objects;
the latter remains unsettled after restoration. Source data, canonical abandonment
and preparation records remain in the chosen database. Oracle's restricted
metadata view excludes retired layouts rather than asking for a removed index.

This is an exercised storage-adapter operation, **not yet wired into the Shell's
operator recovery workflow**. That integration must retain a visible cleanup
outcome and must not give read-only status polling authority to start DDL. The
existing logical discard-and-rebuild path is unchanged. Managed online cleanup,
Memory cleanup, arbitrary obsolete promoted-generation cleanup, reconciliation
of incomplete preparation, and post-restoration cleanup admission remain outside
this slice. SQL Server native execution and the broader packaging goal remain
open. No compatibility profiles, dependency coordinates or release artifacts were
regenerated.

## Focused evidence

The initial real PostgreSQL scenario failed because the provisioner had no
retirement operation (`/private/tmp/brane-native-cleanup-baseline-followup.log`,
1.112 seconds). An earlier baseline launch found and corrected a test import.

Eight cleanup scenarios per engine cover successful cleanup and repeated calls,
source preservation, active/promoted refusal, missing canonical abandonment,
foreign request/history, lost drop reply, unexecuted drop intent, unresolved
preparation and external-view protection. Each uses an actual populated native
index and the existing selected-store methods; no external embedding model runs.
Two additional cases per engine exercise actual backup and replacement after
completed or uncertain cleanup. Three existing architecture checks cover SQL and
package boundaries.

Commands use Python 3.14 from the isolated Core checkout:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/brane-run-native-postgresql.py \
  tests.integration.relevance.native_vectors.test_cleanup.PostgreSQLNativeCleanupTests

PYTHONPATH=. /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/brane-run-oracle-worker-observed.py \
  tests.integration.relevance.native_vectors.test_cleanup.OracleNativeCleanupTests
```

The first batches contained seven cases, before the dependent-view regression was
added. PostgreSQL passed seven in 9.606 seconds. Oracle passed six of seven in
85.203 seconds; the preservation assertion compared a list to Oracle's tuple.
The corrected assertion, new dependency case and real recovery cases then passed:
PostgreSQL four in 10.963 seconds; Oracle four in 80.318 seconds. Follow-up selectors
used those same runners:

```text
tests.integration.relevance.native_vectors.test_cleanup.PostgreSQLNativeCleanupTests.test_dependent_view_prevents_retirement_without_changing_other_objects
tests.integration.relevance.native_vectors.test_cleanup.PostgreSQLNativeCleanupTests.test_closed_operator_port_removes_only_retired_native_objects
tests.integration.substrate.restore.native_vectors.test_cleanup.PostgreSQLNativeCleanupRecoveryTests
tests.integration.relevance.native_vectors.test_cleanup.OracleNativeCleanupTests.test_dependent_view_prevents_retirement_without_changing_other_objects
tests.integration.relevance.native_vectors.test_cleanup.OracleNativeCleanupTests.test_closed_operator_port_removes_only_retired_native_objects
tests.integration.substrate.restore.native_vectors.test_cleanup.OracleNativeCleanupRecoveryTests
```

Preserved logs use `/private/tmp/brane-native-cleanup-` and suffixes
`postgresql-contract.log`, `oracle-contract.log`, `postgresql-recovery.log` and
`oracle-recovery.log`. The review identified the dependent-view risk; its regression
passes on both engines. The Oracle fixture now retains its per-test operator target
as well as its runtime target. No real home, release evidence or canonical schema
profile was modified for the disposable rehearsal.

The three unchanged Oracle query/catalog scenarios used the Oracle runner with:

```text
tests.integration.relevance.storage.test_native_vector_query.OracleNativeVectorQueryTests.test_typed_runtime_query_uses_ivf_and_source_deletion_is_transactional
tests.integration.relevance.storage.test_native_vector_query.OracleNativeVectorQueryTests.test_runtime_metadata_view_cannot_confer_catalog_or_write_authority
tests.integration.relevance.storage.test_native_vector_query.OracleVectorMetadataCatalogTests.test_only_exact_static_metadata_view_is_admitted_to_recovery
```

The native query and restricted-view checks passed. The catalog assertion still
expected only the message metadata view, predating the existing Memory view.
Its exact inventory expectation now includes both admitted views; the corrected
case passed in 9.288 seconds, including changed-definition and unknown-view
rejection. Logs are `oracle-query-regression.log` and
`oracle-catalog-followup.log` under the same prefix. The 128-row synthetic IVF
query took 0.3182 seconds; this is a focused observation, not a production latency
or capacity claim.

The three architecture checks used `python -B -m unittest -v` with the
`tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests`
selectors `test_kernel_does_not_import_concrete_layers`,
`test_data_layer_does_not_import_app_bootstrap_or_surfaces`, and
`test_sqlite_code_lives_only_in_data_layer`. All three passed in 7.550 seconds.

**26 distinct focused checks passed across these runs:** 16 cleanup checks, four
actual recovery checks, three Oracle regressions and three architecture checks.
Ruff check/format, Python parsing, local documentation links and whitespace checks
passed. Eleven changed-parent structure scopes passed the unchanged skill policy,
with no new exclusions (`/private/tmp/brane-native-cleanup-structure.json`). All
32 exact disposable Oracle principals were verified absent, and no owned
PostgreSQL/MySQL test container remained (`/private/tmp/brane-native-cleanup-resources.json`).
The earlier MySQL eight-case batch also passed with the corrected disposable
memory allocation; that separate evidence is recorded in the logical-retirement
checkpoint and is not counted again here. This is R&D conformance evidence,
not a full integrated product rehearsal or release qualification.
