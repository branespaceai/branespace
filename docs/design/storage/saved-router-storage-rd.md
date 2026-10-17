# Saved router fields in selected storage — R&D checkpoint

This is implementation evidence under Accepted ADR-175's one-database, 3NF and
fresh-schema correction. It is not a new architecture decision, release
qualification, compatibility promise or permission grant. ADR-171's routing and
destination authority rules remain unchanged.

## Change

The five native adapters now store saved router configuration in relational
fields, replacing `routing_profiles.record_json`:

- `routing_profiles` holds the current scalar configuration, lifecycle timestamps
  and exact source-event foreign key. Profile ID, current revision and source
  event are candidate keys.
- `routing_profile_candidates` holds ordered aliases and descriptions. A row
  references exactly one existing captured Basic Inference or Agent revision.
  It has `(profile_id, position)` and `(profile_id, alias)` keys, with position
  bounded to 1–32. Target identity and family are resolved through the existing
  revision owner rather than copied into every candidate row.
- `routing_profile_fallbacks` has one optional row per router. Its composite
  foreign key requires an alias in that same router's candidate set.

Destination revisions are captured when saving a router, including their native
references to saved profiles and canonical events. Later queue capture reuses
them. Editing or deleting a destination does not erase its historical reference;
current execution still goes through the existing profile and permission review.
Deleting a router retains its configuration history and removes it from the
ordinary active-profile list, without creating permission events or replaying work.

The existing `RoutingProfileStore` port is unchanged. SQL and native transaction,
LOB and mutation-clock details remain in each data-layer adapter. The field
adapter reuses that engine's existing historical profile-capture operations;
it does not publish command bodies or perform effects.

Reads reconstruct the normalized fields and verify them against canonical
lineage and a complete exact event witness. Missing children, corrupt fields,
an incomplete event envelope or conflicting target revisions fail closed.
Explicit projection repair saves the exact canonical record in the selected
writer. There is no fallback to a serialized router projection. Immutable
canonical event payloads retain their existing role.

Oracle represents descriptions as bounded CLOB values because the contract
admits 4,096 UTF-8 bytes. Its native trigger checks the bound, and writes bind
the description as a CLOB. Empty descriptions round-trip as empty application
strings despite Oracle's empty-string/NULL behavior. SQL Server uses
`nvarchar(max)` with a UTF-8 byte-length check for this field. Other adapters
enforce the same contract with their native text types and constraints.

## Focused checks

Run from the isolated Core checkout with its paired Python 3.14 environment and
`PYTHONPATH=.`. The shared cases live in
`tests.support.agents.inputs.router_profiles.RouterProfileContract` and
`tests.support.agents.inputs.routing.RoutingCommandContract`. The native classes
are `tests.integration.substrate.objects.test_object_store.<Engine>StructuredContentTests`.

The seven saved-router selectors are:

```text
test_saved_router_uses_relational_fields_and_exact_destinations
test_saved_router_all_families_unicode_and_historical_reopen
test_saved_router_foreign_keys_order_and_fallback_are_enforced
test_saved_router_corruption_fails_and_exact_rebuild_repairs
test_saved_router_invalid_destination_and_partial_replace_roll_back
test_saved_router_delete_retains_destinations_without_permission_events
test_saved_router_rejects_incomplete_event_witness_and_missing_candidates
```

All seven pass on SQLite, PostgreSQL, Oracle and MySQL. The native engine runs
also passed these existing queue cases:

```text
test_router_command_keeps_historical_candidate_binding_alternatives
test_router_command_failed_capture_rolls_back_all_candidate_references
```

Commands used the disposable runners below, passing each fully qualified
selector explicitly. `<tests>` denotes the selectors listed above, not a full
suite or discovery command:

```sh
PYTHONPATH=. /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/brane-run-native-postgresql.py <tests>
PYTHONPATH=. /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/brane-run-schedule-oracle.py <tests>
PYTHONPATH=. /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/brane-run-mysql-retirement-observed.py <tests>
```

SQLite's final focused run passed all thirteen saved-router/queued-router cases,
plus these three existing workflows (16 total, 9.96 seconds):

```text
tests.integration.agents.routing.test_profiles.RoutingProfilesTests.test_http_crud_review_authorize_and_closed_input
tests.integration.agents.routing.test_selected_storage.SQLiteRoutingStorageTests.test_lifecycle_reopen_and_historical_receipts
tests.integration.agents.routing.test_selected_storage.SQLiteRoutingStorageTests.test_competing_replacements_commit_one_revision
```

PostgreSQL additionally passed the same selected-storage lifecycle and competing
replacement cases. The earlier existing router-profile run passed 19 of 21 cases;
its two stale fixture assumptions were corrected and their exact cases rerun
successfully: `test_profile_projection_document_tampering_does_not_change_canonical_intent`
and `test_failed_projection_rolls_back_event`. The fixtures now use real saved
destination profiles and corrupt the relational field rather than a removed
JSON column.

A final SQLite check also covered the explicit non-null fallback primary key and
`test_schedule_command_families_read_relationally`; both passed. The complete
structure check covered 22 changed directories and parsed 18 changed Python files.

All three focused import/SQL placement checks passed:

```sh
PYTHONPATH=. /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v \
  tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_sqlite_code_lives_only_in_data_layer \
  tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_kernel_does_not_import_concrete_layers \
  tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_data_layer_does_not_import_app_bootstrap_or_surfaces
```

Ruff, Python parsing, diff whitespace and the default repository-structure policy
passed for the changed scopes, with no structure exceptions. The new native
tables are in the structured-content mutation-clock cohort, after their parents
are created. Initial Oracle/MySQL runs caught their accidental placement in the
earlier cohort; those initialization failures were corrected before the native
behavior results above.

The adversarial review preserved a failing SQLite probe for an event containing
the right record but missing its canonical envelope. The corrected reader rejects
it and missing candidate rows; that scenario passes on all four executed engines.
Oracle's shared fixture initially exposed an assertion that wrongly assumed no
other profiles existed; the correction scopes the assertion to the deleted
profile and passed the remaining four native cases. MySQL completed nine cases
in 62.63 seconds; its 45-second diagnostic stack dump was not a process timeout
or OOM failure.

Local evidence files:

```text
/private/tmp/brane-router-fields-before.log
/private/tmp/brane-router-fields-witness-before.log
/private/tmp/brane-router-fields-sqlite-complete.log
/private/tmp/brane-router-fields-corrected-fixtures.log
/private/tmp/brane-router-fields-final-constraints.log
/private/tmp/brane-router-fields-postgresql.log
/private/tmp/brane-router-fields-postgresql-witness.log
/private/tmp/brane-router-fields-oracle-complete.log
/private/tmp/brane-router-fields-oracle-remaining.log
/private/tmp/brane-router-fields-mysql-complete.log
/private/tmp/brane-router-fields-architecture.log
/private/tmp/brane-router-fields-structure.json
/private/tmp/brane-router-fields-oracle-cleanup.txt
```

Disposable PostgreSQL/MySQL containers were removed. A separate read-only Oracle
catalog check confirmed all twelve recorded fixture principals from the four
attempts were absent after cleanup.

## Remaining scope

SQL Server has matching native source and constraints but application tests
have not executed there. Router-specific database-only recovery has now passed
on PostgreSQL as detailed below; the other native recovery paths, complete
fresh-instance workflow, other relational owners and packaged lifecycle
integration remain.
No live development home was reset, restarted, migrated or activated. No legacy
import, release artifact, dependency repin or qualification result was produced.

## Database-only router recovery checkpoint — 2026-10-17

A focused native PostgreSQL backup/replacement/history-publication rehearsal now
preserves a saved router's current fields, candidate order, all three supported
destination families, fallback, Unicode descriptions and historical revision.
It uses the real `export_core`, `prepare_replacement` and restored-session paths,
with no physical object files. The physical-file roster is empty. The provider
bound to the departed storage history is rejected after replacement.

The restored database still rejects deletion of a referenced captured model
revision through its native foreign key. A corrupted candidate description is
rejected by canonical verification; explicit projection reconstruction repairs
it without changing the router's captured destination revisions.

Command, from this checkout:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/brane-run-schedule-postgresql-restore.py \
  /private/tmp/brane-router-restore-profile-rehearsal.py
```

The temporary wrapper derives schema/archive expectations from an independent
fresh disposable schema. It does not change canonical recovery profiles or
qualify the release. It selects exactly:

```text
tests.integration.substrate.restore.native.test_record_objects.PostgreSQLRouterProfileRestoreTests.test_native_restore_retains_router_history_and_destination_constraints
```

One test passed in 4.889 seconds. The initial run passed the recovery behavior but
failed its final assertion because ordinary home initialization creates an empty
`objects/` directory. The corrected assertion checks that it contains no files.
Evidence: `/private/tmp/brane-router-native-restore-before.log` and
`/private/tmp/brane-router-native-restore.log`. Ruff check/format and the default
structure policy passed for the changed test scope. Both disposable PostgreSQL
containers were removed.

## SQL Server fixture attempt — 2026-10-17

The cached SQL Server 2025 x86-64 image was tried twice in a disposable container
on this Apple Silicon host, using a separate Python 3.14/ODBC 18 client,
per-attempt TLS certificates and generated credentials. The containers had no
external network or published ports. The first attempt timed out during login
while system databases were still initializing; its server log also reported a
password-evaluation error. The second terminated in SQL Server's startup loader
(`Failed to load LSA: 0xc0070102`) before login. Neither attempt reached a
Branespace application test. No product timeout, TLS policy or SQL was changed.

Microsoft lists emulation/translation environments as unsupported in its
[Linux installation guidance](https://learn.microsoft.com/sql/linux/install-upgrade/setup).
These failed fixture attempts provide no SQL Server conformance result and do
not establish a Branespace storage defect. A responding x86-64 test environment
is still needed. Jump Desktop displayed the offered Windows session, but input
became unavailable, so no remote database command was executed.

The bounded commands were:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/brane-run-native-sqlserver.py
```

The second attempt added a wait for initial system-database recovery. Local
diagnostics are `/private/tmp/brane-router-fields-sqlserver-first.log`,
`/private/tmp/brane-router-fields-sqlserver-after-startup.log` and
`/private/tmp/brane-sqlserver-startup-crash.log`. Both server containers, the
client containers and their temporary credential/certificate directories were
removed. The reusable test-client image contains no fixture credentials or certificates.
