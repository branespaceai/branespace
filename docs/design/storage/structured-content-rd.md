# Structured content in selected storage — R&D checkpoint

Date: 2026-10-16. This is implementation evidence, not architecture authority or
release qualification. The governing ownership decision is the 2026-10-16
amendment to [ADR-175](../../adr/decisions/substrate/ADR-175-startup-selected-core-storage-adapters.md).
The [ownership audit](ownership-audit.md) remains the inventory for the full
correction. Its remaining splits are not resolved by this first slice.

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

## Required before dev cutover

This branch is **not ready to merge into a running instance**. Existing file-backed
business documents require an explicit, writer-fenced import preserving exact
bytes, every historical version and all identities. There is intentionally no
runtime fallback to their old files. Original files must remain until import and
recovery validation complete.

Message bodies and queued-command documents are not yet wired to the new port.
Memory and relevance vectors, generations, receipts, tombstones and recovery
state still use the old private SQLite stores. Generic plugin activation and
skill operation ledgers also remain to be corrected. None is disposable merely
because it is outside the selected database today.

The native recovery catalog profiles still describe the old schema and reject
full backup/restore of this candidate. They must be updated and actual archive
replacement rehearsed after the new native schema is settled. Passing object
inventory checks is not a successful database backup/restore rehearsal. SQL
Server native execution, populated native upgrades, data import, all five
providers' integrated recovery and the remaining ownership audit items are
outstanding. No live data was migrated and no dev Core restart was performed.
