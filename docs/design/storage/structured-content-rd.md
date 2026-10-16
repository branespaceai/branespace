# Structured content in selected storage — R&D checkpoint

Date: 2026-10-16. This is implementation evidence, not architecture authority or
release qualification. The governing ownership decision is the 2026-10-16
amendment to [ADR-175](../../adr/decisions/substrate/ADR-175-startup-selected-core-storage-adapters.md).
The [ownership audit](ownership-audit.md) remains the baseline inventory for the
full correction. The checkpoints below do not resolve its remaining splits.

## Implemented in the isolated branch

`codex/unified-instance-storage-rnd` adds a transaction-bound structured-content
port to the existing selected storage session and native implementations for
SQLite, PostgreSQL, Oracle, MySQL and SQL Server. No feature SQL moves into the
kernel or application layer. The port retains exact UTF-8 JSON bytes and their
existing content hashes; it does not reserialize old identities. Caller-owned
schemas and authorization remain outside the storage adapter.

Versioned business documents now publish their complete bodies alongside their
brane, relations, lifecycle event, projection and idempotency receipt in the
same database transaction. Reads use the same selected snapshot and exact
brane/schema/content reference. Foreign keys prevent dangling parents and
content references. Removing the final reference prunes its body in that
transaction; rollback restores both. Tombstoning a business record still retains
its immutable historical versions.

Physical uploads, media, PDFs and generated files continue to use the file store.
No S3/R2 implementation, account, upload or public deployment is part of this
change. The database owns structured records and references; this port does not
turn a video or other physical file into a database BLOB.

Native backup object inventories verify historical business-document bytes in
the database and omit them from the physical-file copy manifest. A missing
database reference is an error even if an identical local file exists. Historical
canonical graph and private ownership checks remain required; current plugin
files are unnecessary for this custody check.

All pre-existing migration version/name/checksum triples are retained. Oracle,
MySQL and SQL Server append new mutation guards after their existing guard
receipts. SQLite migration files were grouped by graph, identity, operational
state and content to stay within directory limits; their bytes and receipt names
are unchanged. Package data already includes SQL resources recursively.

## Focused observations

- The 12-case structured-content contract passed on real SQLite, PostgreSQL 17,
  Oracle 23.26.3 and MySQL 8.4. Cases cover exact Unicode/whitespace and hashes,
  bounded reads, long text, parent/schema isolation, malformed JSON, transaction
  custody, rollback, immutable schema binding, shared-body deletion and native
  foreign keys. SQL Server source exists but its native contract has **not run**;
  this Mac has pyodbc but no registered Microsoft ODBC driver.
- SQLite selected-record, physical-object and focused content checks passed
  together (45 tests at that point). The additional foreign-key case passed on
  SQLite and Oracle. The final SQLite content class passed all 12 cases.
- Oracle HTTP create/read and replace/tombstone/idempotency tests passed.
- Three Oracle backup-custody cases passed in their final module, including
  missing historical body and graph rejection. Three PostgreSQL backup-custody
  cases passed, including historical/tombstoned content with plugin files gone.
- 61 focused application and architecture tests passed. The separate private
  principal-retargeting check passed using the existing CRM/ERP source catalogs
  copied into its disposable fixture; its read spy now observes database content
  instead of the obsolete local-object read.
- Five immutable migration-prefix checks and one representative older SQLite
  upgrade test passed. Native upgrades of populated existing databases have not
  yet been rehearsed.
- Ruff and the structural checker passed for the changed source scopes. The
  new contract lives in shared test support with cases in existing test lanes;
  the pre-existing oversized test-tier registry was not changed.

The MySQL fixture initially missed the documented trigger-creation prerequisite
(`log_bin_trust_function_creators=ON` with binary logging), then exposed a new
cross-column CHECK incorrectly declared at column scope. The fixture prerequisite
was enabled only in the disposable container and the new CHECK was corrected to
table scope. No global setting was changed on an existing database.

## Conversation-body checkpoint

Conversation text now uses the selected database across ordinary message
commands, personal and managed turns, sequential Agent completion, router
context, bounded history, context preview, indexing materialization and Semantic
Space presentation. Preparation validates bytes in memory; acceptance publishes
the message brane, exact body reference, graph and lifecycle facts together in
the caller's transaction. No message file is created. The existing content hash,
message schema and public response shape remain unchanged.

Reads identify the exact message parent, schema and content digest in an admitted
snapshot. Reference metadata supports bounds without loading every history body.
A missing reference fails even when identical legacy bytes exist on disk. Text
indexing batches share one storage snapshot; image decoding retains its existing
file-custody checks. Conversation deletion removes references in the same writer;
a shared body survives until its last reference is removed. Native backup
inventories validate message bodies in the database and omit them from the file
copy roster. Pending-input files are still included until their own correction.

Focused R&D observations for this checkpoint:

- 31 conversation command/read checks passed, including failure after body
  insertion, exact-schema reads and rejection of a legacy-file fallback.
- The SQLite content/history/context-preview/deletion run passed 59 of 60 cases.
  Its remaining assertion expected text history to require a physical file
  store. The corrected test passed: history remains readable without that store,
  and draining the namespace still blocks reads before materialization.
- 22 actual Semantic Space HTTP/CLI and message-workflow cases passed. The final
  HTTP content-read adjustment was rechecked with successful pagination and
  revocation-after-materialization tests. Three generated-image materialization
  cases passed with image bytes remaining in the physical file store.
- Seven worker/recovery/private-read checks passed. They include an injected
  failure after the real database body insert, lost completion acknowledgment,
  no model replay, and reopened two-turn HTTP history.
- The 61-case agent acceptance/publication run had 57 passes and four failures.
  The obsolete file-read assertion was corrected to read the selected database
  and passed on rerun. Three currentness checks fail identically in the unchanged
  dev checkout: the five-full-preparations expectation, profile change at the
  old prewrite hook, and provider-source drift after claim. Their failures are
  preserved; this checkpoint does not claim that suite is green.
- Three new message/metadata contract cases passed on actual PostgreSQL,
  Oracle and MySQL: atomic publication without a file directory, rollback, and
  exact-parent/schema/snapshot metadata. PostgreSQL also passed the corrected
  historical pending-file roster check and two retained-history checks. The
  other 14 PostgreSQL object-roster checks passed in the preceding run.
- The 63-case focused architecture run has 60 passes and three pre-existing
  managed-route inventory failures involving `inputs/recipient`. Those three
  failures were reproduced in the unchanged dev checkout. No architecture
  allowlist was broadened to hide them.
- Ruff, Python syntax, checkpoint links and diff whitespace passed. The skill's
  structural checker passed for all 49 changed Python directories (82 files),
  using its default policy; this is scoped evidence, not a whole-repository claim.

No full native archive replacement, legacy import, SQL Server execution or live
dev cutover was performed. These are disposable R&D observations, not release
qualification.

## Repeatable checks

From this worktree, use its source with the repository's Python 3.14 environment:

```bash
python -B -m unittest \
  tests.integration.substrate.objects.test_object_store.SQLiteStructuredContentTests \
  tests.integration.substrate.objects.test_object_store.StructuredContentMigrationContinuityTests \
  tests.system.substrate.persistence.test_database_migrations.DatabaseMigrationTests.test_migration_0008_home_upgrades_to_current_with_representative_data -q

python -B -m unittest \
  tests.architecture.repository.test_import_and_core_boundaries \
  tests.architecture.application.test_backup_storage_boundary \
  tests.integration.domain_records.test_domain_record_commands \
  tests.integration.domain_records.test_http_domain_records -q
```

Native tests use the existing explicitly supplied disposable database fixtures:
`PostgreSQLStructuredContentTests`, `OracleStructuredContentTests`,
`MySQLStructuredContentTests` and `SQLServerStructuredContentTests` in
`tests.integration.substrate.objects.test_object_store`. Oracle backup cases are
`tests.integration.substrate.restore.oracle.test_application_contracts.OracleRecordContentBackupTests`.
PostgreSQL backup cases remain in `tests.integration.substrate.restore.native.test_record_objects`.
The temporary runners used local cached containers or disposable Oracle users;
their generated credentials were not committed, and their resources were removed.

Conversation checkpoint commands, run with the same Python environment:

```bash
python -B -m unittest -v \
  tests.integration.conversations.test_conversation_commands \
  tests.integration.conversations.test_conversation_queries

python -B -m unittest -v \
  tests.integration.substrate.objects.test_object_store.SQLiteStructuredContentTests \
  tests.integration.conversations.test_conversation_context_preview \
  tests.integration.conversations.test_private_history.SQLitePrivateHistoryTests \
  tests.integration.conversations.test_private_deletions.SQLitePrivateDeletionTests

BRANESPACE_RELEVANCE_PLUGIN_ROOT=/Users/ivansivak/dev/projects/branespace_plugins \
python -B -m unittest -v \
  tests.integration.relevance.runtime.test_selected_message_pages.SQLiteSelectedMessagePagesTests \
  tests.integration.relevance.context.test_message_workflow \
  tests.integration.spatial.test_cli_spatial_semantic_neighborhoods.SQLiteSelectedSpatialCliTests

python -B -m unittest -v \
  tests.architecture.repository.test_import_and_core_boundaries \
  tests.architecture.application.test_backup_storage_boundary \
  tests.architecture.conversations.test_conversation_context_boundaries
```

The corrected SQLite history case was rerun by its final name,
`test_database_history_does_not_need_file_custody_but_drain_blocks_reads`.
The new native cases are `test_message_graph_publishes_body_in_same_database_without_files`,
`test_message_graph_abort_leaves_no_body_or_reference` and
`test_reference_metadata_requires_exact_parent_schema_and_snapshot` on each
configured native `StructuredContentTests` class. The separate worker checks used
`test_model_publication`, the selected personal worker's
`test_authenticated_worker_reopens_two_turn_history_in_selected_storage`, and
the two selected-intake denial checks for cancellation and a lost/foreign Web
presenter. Engine fixtures used the explicitly supplied official plugin catalog;
no fixture wrote to that catalog or the dev instance.

## Required before dev cutover

This branch is **not ready to merge into a running instance**. Existing file-backed
business documents require an explicit, writer-fenced import preserving exact
bytes, every historical version and all identities. There is intentionally no
runtime fallback to their old files. Original files must remain until import and
recovery validation complete.

Existing file-backed message bodies also require the explicit import before
cutover. Fresh message bodies now use the new port; queued, routing and scheduled
command documents do not yet. Memory and relevance vectors, generations,
receipts, tombstones and recovery state still use the old private SQLite stores.
Generic plugin activation and skill operation ledgers also remain to be corrected.
None is disposable merely because it is outside the selected database today.

The native recovery catalog profiles still describe the old schema and reject
full backup/restore of this candidate. They must be updated and actual archive
replacement rehearsed after the new native schema is settled. Passing object
inventory checks is not a successful database backup/restore rehearsal. SQL
Server native execution, populated native upgrades, data import, all five
providers' integrated recovery and the remaining ownership audit items are
outstanding. No live data was migrated and no dev Core restart was performed.
