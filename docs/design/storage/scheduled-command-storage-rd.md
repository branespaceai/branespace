# Scheduled command storage — R&D checkpoint

Date: 2026-10-17. This is focused implementation evidence under the accepted
single-database/3NF amendment to [ADR-175](../../adr/decisions/substrate/ADR-175-startup-selected-core-storage-adapters.md),
not release qualification. The [ownership audit](ownership-audit.md) and
[structured-content checkpoint](structured-content-rd.md) retain the wider backlog.

## Change and boundaries

Scheduled definitions now reconstruct their complete submission from native rows
through each selected adapter. They reuse the queue's typed command-field store:
ordered text, exact historical profile revisions, tool binding alternatives,
limits, request arguments and response selections. Schedule metadata references
the command row with a native FK. Its former duplicate `family` column is removed;
the family derives from the command kind. A scheduled definition keeps its own
content identity and schema, without a second serialized-command body or store.

The exact original definition remains in the same database for identity checks
and explicit rebuild. Normal reads inspect reference metadata, reconstruct fields,
and verify the complete definition's hash and byte length without reading its
serialized body. The selected-storage interfaces and existing owner authority
remain unchanged. Historical profile proofs do not grant execution permissions.

Schedule save now has an inner native savepoint. A caller catching an insertion
failure inside a larger writer cannot commit a partial parent, content body,
profile capture or schedule event. SQLite/PostgreSQL rebuilds gain equivalent
savepoint protection to the other adapters. Rebuild restores every retained
revision, including repeated definition events pointing to the same content.

The approved conversation-deletion semantics, finite occurrence admission and
no-replay behavior are preserved. No live home was reset, restarted, migrated or
activated. No legacy importer, release repin or production qualification ran.

## Focused checks

The initial real scheduler read failed with `AssertionError: Serialized schedule
read`; `/private/tmp/brane-schedule-command-before.log` preserves that result.
The corrected four-case probe passes in `brane-schedule-command-after.log`.

Commands below use the main checkout's Python 3.14 executable with `PYTHONPATH=.`
and `-B`. The following selectors in
`tests.integration.substrate.objects.test_object_store.<Engine>StructuredContentTests`
pass on SQLite, PostgreSQL, Oracle and MySQL:

- `test_database_enforces_schedule_parent_content_and_current_definition`
- `test_rejected_schedule_save_leaves_no_partial_parent`
- `test_schedule_command_capture_failure_rolls_back_inside_writer`
- `test_schedule_command_corruption_and_rebuild_keep_history`
- `test_schedule_command_failed_rebuild_restores_old_projection`
- `test_schedule_command_families_read_relationally`
- `test_schedule_metadata_native_constraints_protect_shape_and_custody`
- `test_schedule_metadata_retains_revisions_and_rebuilds_native_fields`
- `test_schedule_metadata_rollback_and_admission_leave_no_partial_parent`
- `test_scheduled_definition_uses_selected_database_without_files`

SQLite selected these ten methods with `unittest.defaultTestLoader` and
`TextTestRunner(verbosity=2)`. Each native runner received these selectors plus `test_router_command_reopens_without_serialized_command_reads`,
`test_router_command_failed_capture_rolls_back_all_candidate_references` and
`test_tool_command_failed_or_unknown_binding_capture_leaves_no_partial_rows`:
`/private/tmp/brane-run-native-postgresql.py`, `brane-run-schedule-oracle.py`, and
`brane-run-mysql-retirement-observed.py`. Each passes 13 cases. Logs are
`/private/tmp/brane-schedule-command-{sqlite,postgresql,oracle,mysql}.log`.
All 23 SQLite `test_ordinary_*`, `test_contextual_*`, `test_tool_*` and
`test_router_*` cases also pass: `brane-schedule-command-queue-regressions.log`.

`-m unittest -v` on `ScheduledTaskTests`, `SelectedSQLiteScheduledTasks` and
`SQLiteScheduledDeletionTests` in
`tests.integration.agents.pending_inputs.test_scheduled_tasks` passed 39 workflow
cases. The two `ScheduledApprovalTests` in the adjacent `test_scheduled_approval`
module passed after allowing their disposable localhost MCP server to bind.
The first two errors were sandbox socket restrictions, before the worker ran.
Both runs used `BRANESPACE_TEST_ENGINE_ROOT=/private/tmp/branespace-unified-plugin-storage-20261017`.
Logs: `brane-schedule-command-workflows.log` and `brane-schedule-command-approvals.log`.

`python -B /private/tmp/brane-run-schedule-postgresql-restore.py
/private/tmp/brane-scheduled-restore-profile-rehearsal.py` passed four cases:
three `PostgreSQLOrdinaryCommandRestoreTests` and the existing
`PostgreSQLScheduledHistoryRestoreTests` in
`tests.integration.substrate.restore.native.test_record_objects`. The latter now
forbids serialized schedule reads after native archive replacement and after
rebuilding, while preserving deleted-target history and the reuse pause.
Expected schema/archive profiles come from an independent disposable fresh
schema; release profiles are unchanged. Log: `brane-schedule-command-restore-postgresql.log`.

The three import-boundary checks named in the preceding checkpoint pass again
(`brane-schedule-command-architecture.log`). Ruff check/format, AST parsing,
whitespace checks and the default structural checker pass without exceptions.
Common command and schedule-definition logic is AST-equivalent across adapters
after native placeholder normalization. Oracle cleanup independently found zero
retained fixture principals (three): `brane-schedule-command-oracle-cleanup-check.txt`.

## Challenge and remaining scope

The challenge pass traced the full definition envelope, unresolved router choices,
profile proofs versus grants, shared-content references, omitted fields, atomic
failures, duplicate definitions, deletion, reconstruction and native restoration.
No further material defect was established in this slice. SQL Server has matching
source/schema but no native execution evidence here. This does not qualify all
command families for backup, production queue intake or post-restore execution.
Profile/domain-record owner normalization, complete Memory/relevance integration,
plugin/skill ledgers and fresh-instance recovery remain in the wider correction.
