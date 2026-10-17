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

The operation is now connected to explicit discard-and-rebuild recovery. Logical
abandonment still resolves the original indexing incident; a separate, exact-Job
operational episode retains any unsuccessful native cleanup. The registered
cleanup capability has High risk. It uses the trusted storage operator and exact
canonical abandonment, independently of feature-plugin activation. No feature
plugin gains database authority.

The existing status dialog displays **Remove unused index** when no cleanup DDL
has entered, or **Check index cleanup** for an unconfirmed outcome. Status reads
project retained facts and never inspect native objects or invoke cleanup. An
exact repeated recovery request inspects its earlier outcome without another
drop. A fresh request cannot replay an already entered DDL step either.

Startup inventories incomplete, canonically retired native layouts in bounded
pages through the selected adapter. It can record a missed operational episode or
publish available completion proof. Read-only native inspection changes neither
journal nor objects; explicit reconciliation can settle retained intent against
confirmed absence but cannot start DDL. Completed layouts are excluded from the
pending inventory; active operational episodes are checked separately to recover
a missed resolution. Receipts and conditional resolution remain bound to the
Job, retirement digest, abandonment, selected history and observation revision.

Managed online cleanup, Memory cleanup, arbitrary obsolete promoted-generation
cleanup, reconciliation of incomplete preparation, and post-restoration cleanup
admission remain outside this slice. SQL Server native execution and the broader
packaging goal remain open. No compatibility profiles, dependency coordinates or
release artifacts were regenerated. The live development home is unchanged.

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


## Operator workflow follow-up

Seven real database scenarios per engine exercise non-mutating inspection,
explicit authenticated HTTP cleanup, stale revision refusal, lost replies,
repeated HTTP request reconciliation, missed startup resolution, unexecuted DDL
intent, forged receipt identity and conditional resolution after a newer
observation. Saved source/uncertain Job history remains intact. A narrow test
substitutes the already completed logical-abandonment call to isolate the rule
that native cleanup failure cannot invalidate successful logical recovery; the
logical workflow itself is checked separately with the actual relevance plugin.

The first PostgreSQL adapter check failed for the missing inspection/inventory
methods, then passed in 1.498 seconds. The first owner checks exposed incomplete
fixture identity setup and an evidence encoder that did not normalize immutable
event mappings. Both were corrected. The later negative test expected the adapter
exception directly; it now verifies the application's declared wrapper **and**
its exact underlying adapter exception. No product guard or assertion was relaxed.

All commands run from this isolated Core checkout with the Python 3.14 venv.
Database batches use the same disposable runners documented above and these
classes (individual failing/new selectors were rerun, not successful whole suites):

```text
tests.integration.relevance.native_vectors.test_cleanup_workflow.PostgreSQLNativeCleanupWorkflowTests
tests.integration.relevance.native_vectors.test_cleanup_workflow.OracleNativeCleanupWorkflowTests
```

The PostgreSQL owner follow-up passed four checks in 11.162 seconds; the two
receipt/repeated-request checks passed in 5.689 seconds. Oracle's initial
inspection check passed, then its corrected owner batch passed four checks;
its final two receipt/repeated-request checks passed in 31.125 seconds. Preserved
logs use `/private/tmp/brane-cleanup-workflow-` with suffixes `baseline.log`,
`port.log`, `postgresql.log`, `postgresql-followup.log`, `postgresql-owner.log`,
`oracle.log`, `oracle-owner.log`, `proof.log`, `proof-followup.log` and
`oracle-proof.log`. Intermediate failed batches are retained as failure evidence.

The existing operational relevance checks passed 17 cases. Four obsolete rebuild
fixtures failed because they patched the removed private-database controller.
Their coverage now lives in the actual selected-database/HTTP contract, including
a newly ported pending-request-without-dispatch case; the obsolete fixture file
was removed. The four corresponding current checks passed in 16.240 seconds:

```bash
BRANESPACE_RELEVANCE_PLUGIN_ROOT=/private/tmp/branespace-unified-plugin-storage-20261017 \
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v \
  tests.integration.relevance.runtime.test_selected_worker_recovery.SQLiteSelectedWorkerRecoveryTests.test_pending_request_without_dispatch_can_only_inspect \
  tests.integration.relevance.runtime.test_selected_worker_recovery.SQLiteSelectedWorkerRecoveryTests.test_http_retirement_preserves_uncertainty_and_admits_a_fresh_generation \
  tests.integration.relevance.runtime.test_selected_worker_recovery.SQLiteSelectedWorkerRecoveryTests.test_lost_retirement_response_is_reconciled_by_read_only_receipt_lookup \
  tests.integration.relevance.runtime.test_selected_worker_recovery.SQLiteSelectedWorkerRecoveryTests.test_stale_incident_revision_cannot_dispatch_retirement
```

The initial invocation without the plugin-root variable skipped those four tests;
that run is not counted as passing evidence. `selected-real.log` records the actual
run; `indexing.log` retains the earlier 17 passes and four obsolete fixture errors.
These tests use synthetic model output and disposable user data. No external
embedding request or live-home activation was performed. This is focused R&D
conformance, not release qualification or a complete installation rehearsal.

**38 distinct follow-up checks passed across the completed runs:** 14 native
workflow checks, 17 existing operational relevance checks, four current
selected-store/plugin recovery checks and three architecture guards (7.385 seconds).
The architecture command is the same three-selector command recorded above;
`architecture.log` under the follow-up prefix preserves its result. Ruff check and
format verification passed for all 11 changed/new Python files, as did Python
parsing, local documentation links and whitespace checks. Eleven changed-parent
scopes passed the unchanged skill structure policy with no added exclusions or
exceptions (`structure.json` under the same prefix). All 27 exact disposable
Oracle principals were confirmed absent and no native PostgreSQL test container
remained (`resources.json`). Broader product suites, browser rendering, SQL Server
native execution, live-home activation and release qualification were not run.
