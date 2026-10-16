# Projection generation publication in selected storage

R&D checkpoint, 2026-10-16, implementing the accepted
[ADR-175 storage amendment](../../adr/decisions/substrate/ADR-175-startup-selected-core-storage-adapters.md).
This is focused storage evidence, not runtime cutover or release qualification.

## Plugin and adapter responsibilities

Embedding providers implement `model.embed` (or its admitted multimodal contract)
and return vectors with their exact vector-space descriptor. They do not choose
an instance database or implement its persistence interface. Relevance plugins
retain indexing and ranking behavior; the host mediates their authorized effects
and bounded storage operations. The selected startup storage provider implements
the native repositories behind typed ports. Ordinary feature plugins receive no
raw connection, SQL executor or unrestricted Core writer.

The new ports currently exist on the internal selected conversation-storage
session. Connecting the relevance runtime to them remains work in progress; the
live plugin still uses its existing private SQLite workflow. This checkpoint
does not claim that a new public plugin storage facade is already available.

## Records and integrity

[RelevanceProjectionGenerationStore](../../../branespace/kernel/ports/relevance/projection_generations.py)
provides compare-and-set `save` and exact `get`. All five native adapters implement
it. Core's existing coordination Job keeps source, model, ranking, target and base
generation identity. The new `relevance_projection_generations` row contains only
publication progress: Job/base references, creating/latest operation references,
building/ready/abandoned state, indexed revision, inherited-state materialization
and record revision.

Foreign keys reference the Core Job, the base publication and the exact journal
operations within the same Job. The journal's composite unique key also supports
ordered per-Job pagination, replacing the redundant non-unique index. Creating a
generation requires its reserved operation; advancing it requires the exact
completed operation and watermark. A seed requires its exact Core-promoted,
publication-ready base. An abort may abandon a building generation; unresolved
model dispatch cannot authorize that transition. Native guards retain history,
identity and monotonic revision/progress.

Publication, journal completion and message vectors use the caller's selected
transaction. Publication readiness alone does not settle Core's checkpoint or
promote query eligibility. Receipt validation, grants, recovery proofs and source
quarantine remain with their existing owners under ADR-161. There is no model
call inside these storage transactions.

## Focused verification

The nine shared cases in
[test_projection_generations.py](../../../tests/integration/relevance/storage/test_projection_generations.py)
cover exact operation/base relationships, reopen/idempotence, stale writers,
immutable progress, abort/uncertainty, native foreign keys/guards, snapshot scope,
and atomic rollback of vectors, receipts and publication. They also verify that
publication readiness leaves Core's operation unsettled and unpromoted.

Commands use `/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B` from
the isolated `codex/unified-instance-storage-rnd` worktree. Each class below lives
in `tests.integration.relevance.storage.test_projection_generations`:

| Engine | Command suffix | Result |
| --- | --- | --- |
| SQLite | `-m unittest tests.integration.relevance.storage.test_projection_generations.SQLiteProjectionGenerationTests -v` | 9 passed. |
| PostgreSQL | `/private/tmp/branespace-storage-ownership-audit-20261016/run_postgresql_content.py tests.integration.relevance.storage.test_projection_generations.PostgreSQLProjectionGenerationTests` | 9 passed. |
| Oracle | `/private/tmp/branespace-storage-ownership-audit-20261016/run_oracle_content.py tests.integration.relevance.storage.test_projection_generations.OracleProjectionGenerationTests` with `PYTHONPATH` set to the worktree | 9 passed after removing a redundant index that caused ORA-01408. |
| MySQL | `/private/tmp/run_mysql_generations_2gb.py tests.integration.relevance.storage.test_projection_generations.MySQLProjectionGenerationTests` | 9 passed in a disposable 2 GiB container. |
| SQL Server | Port signatures/imports only | Native execution unrun: no installed ODBC driver on this Mac. |

Logs are `/private/tmp/brane-projection-generations-{sqlite,postgresql,oracle-final,mysql-2gb}.log`.
The first MySQL run timed out; a traced run in a 1 GiB fixture was killed by the
container memory limit (Docker recorded OOM and exit 137). The 2 GiB rerun passed
without an OOM. Only the disposable fixture limit changed. Failure logs remain in
`/private/tmp/brane-projection-generations-{mysql,mysql-traced,oracle}.log`.

The selected-storage composition and SQL/kernel/data-layer boundaries passed 22
checks (`/private/tmp/brane-projection-generations-boundaries.log`). SQLite journal
pagination/reopen also passed after the index change. Changed Python files pass
Ruff and parsing; affected parent scopes pass the structural checker. No exhaustive
product suite, compatibility repin, release gate or live dev reset was performed.

Remaining work includes scoped runtime access, document/lexical/tombstone and
retirement storage, native similarity search, and the final removal of private
SQLite paths. The [ownership audit](ownership-audit.md) tracks other unfinished
splits. These storage tests do not establish end-to-end Semantic Space recovery.
