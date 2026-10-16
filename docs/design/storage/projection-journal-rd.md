# Projection operation journal in selected storage

R&D checkpoint, 2026-10-16. This implements part of the accepted
[ADR-175 storage amendment](../../adr/decisions/substrate/ADR-175-startup-selected-core-storage-adapters.md).
It is not architecture authority, runtime cutover or release qualification.

The selected conversation-storage session exposes a typed
[RelevanceProjectionJournalStore](../../../branespace/kernel/ports/relevance/projection_journal.py)
with three operations: compare-and-set `save`, exact `get`, and bounded
`list_page`. SQLite, PostgreSQL, Oracle, MySQL and SQL Server implement that
interface inside the data layer. Native SQL, cursors, connection selection,
savepoints and large-value bindings remain private adapter details.

## Ownership and integrity

`relevance_projection_operation_journal` retains the existing owner's operation
identity and state. Its primary key is the operation ID, its operation digest is
unique, and a foreign key references the existing Core coordination Job. The
adapter requires the exact Core-opened operation for a new write. Opening
revisions, operation kind, batch identity and state are separate typed columns.
Target/base generation facts remain on the parent Job; reads reconstruct and
verify the retained operation digest rather than storing another generation copy.

The exact response encoding is immutable protocol evidence, not a replacement for
normalized operation relationships. It is bounded to 64 KiB and a valid JSON object
by the port. The port rejects duplicate keys, non-finite numbers and invalid
Unicode. Adapters preserve its exact UTF-8 bytes, including whitespace. Native
JSON checks differ by engine; the full port validation is not claimed as a native
constraint. Oracle uses a temporary CLOB locator for large response binding.

Writes use the caller's selected transaction and a savepoint. Revision checks
prevent stale updates. Native guards preserve identity, legal state transitions
and retained history. A reservation can be replayed as an idempotent read;
recording `embedding_dispatched` must win once, and repeating it fails. Completed,
aborted and unresolved outcomes cannot be overwritten. Detached recovery can
retain an abort/unresolved record even when no vector generation was created.

The journal does not authorize model dispatch, validate a provider's receipt,
infer safe recovery from an absent row, settle a checkpoint or release source
quarantine. Those remain responsibilities of the existing workflow owners under
ADR-161. No model request takes place inside these storage transactions.

## Focused verification

The shared contract is
[test_projection_journal.py](../../../tests/integration/relevance/storage/test_projection_journal.py).
Eleven synthetic cases cover exact reopening and Unicode responses, dispatch
replay prevention, stale updates, immutable uncertainty, detached recovery,
receipt retention after Core settlement, pagination, native foreign keys and
transition/delete guards, bounded record shapes, and writer/snapshot scope.
One case publishes message vectors and their completion receipt in the same
writer: an injected interruption rolls both back; successful completion retains
both. It exercises the selected-storage interfaces without calling a model.

Commands used `/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B` in
the isolated `codex/unified-instance-storage-rnd` worktree:

| Engine | Command suffix | Result |
| --- | --- | --- |
| SQLite | `-m unittest tests.integration.relevance.storage.test_projection_journal.SQLiteProjectionJournalTests -v` | 11 passed. The expanded native-FK case passed separately afterward. |
| PostgreSQL | `/private/tmp/branespace-storage-ownership-audit-20261016/run_postgresql_content.py tests.integration.relevance.storage.test_projection_journal.PostgreSQLProjectionJournalTests` | 11 passed. |
| Oracle | `/private/tmp/branespace-storage-ownership-audit-20261016/run_oracle_content.py tests.integration.relevance.storage.test_projection_journal.OracleProjectionJournalTests` with `PYTHONPATH` set to the worktree | 11 passed. |
| MySQL | `/private/tmp/branespace-storage-ownership-audit-20261016/run_mysql_content.py tests.integration.relevance.storage.test_projection_journal.MySQLProjectionJournalTests` | 11 passed. |
| SQL Server | Port signature/import checks only | Native execution unrun: no installed ODBC driver on this Mac. |

Logs are `/private/tmp/brane-projection-journal-{sqlite,postgresql,oracle,mysql}.log`.
The native fixtures create and remove their own disposable schemas/containers.
The selected-storage composition module and three SQL/kernel/data-layer import
boundary cases passed 21 checks; see
`/private/tmp/brane-projection-journal-boundaries.log`. Shared signatures are
checked for all five adapters, including absence of a raw SQL method on the port.
Changed Python files pass Ruff and parsing; the unchanged structural policy passes
all 24 affected parent scopes, recorded in
`/private/tmp/brane-projection-journal-structure.json`. The two SQLite cases whose
context-manager formatting changed also pass in
`/private/tmp/brane-projection-journal-sqlite-final.log`. No exhaustive product
suite or release gate was run.

## Remaining integration

This checkpoint adds custody; the live relevance plugin still uses its private
SQLite workflow. The subsequent [generation checkpoint](projection-generations-rd.md)
adds selected-storage publication progress and exact receipt/base relationships.
Sealed owner access, document/tombstone/retirement operations and native similarity
search still need integration before that path can be removed. Memory and the other
splits in the [ownership audit](ownership-audit.md) also remain unfinished. No existing dev home
was imported, reset, migrated or restarted; no recovery profile or release
artifact was repinned.
