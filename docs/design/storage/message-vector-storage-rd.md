# Conversation message vectors in selected storage — R&D checkpoint

Date: 2026-10-16. This is focused implementation evidence, not architecture
authority, runtime cutover or release qualification. It implements part of the
owner-directed amendment to
[ADR-175](../../adr/decisions/substrate/ADR-175-startup-selected-core-storage-adapters.md).
The [ownership audit](ownership-audit.md) remains the inventory of unfinished work.

## Implemented boundary

The existing selected conversation-storage session now supplies a
[MessageVectorStore](../../../branespace/kernel/ports/relevance/message_vectors.py).
Its two typed operations publish a bounded batch and read a bounded page. SQLite,
PostgreSQL, Oracle, MySQL and SQL Server implement the same interface in the data
layer. SQL, native types, cursors, savepoints, migrations and database selection
are not exposed through that interface. The shared encoding helper has no driver
or SQL dependency.

This is an internal persistence participant for the single `message.text` facet
of the Core conversation-message corpus. It is not a plugin database facade,
capability grant, model call, checkpoint advance, generation promotion or ANN
query. The maintenance/query owner must retain those responsibilities. A scoped
storage interface is necessary to add same-database relationships without giving
feature plugins raw access to Core tables. No generic SQL/EAV extension is added.

Publication uses the caller's existing selected writer and a savepoint. It checks
the active indexing Job, source/corpus/facet identities and exact vector-space
descriptor, and verifies all requested message/content references in one bounded
query. Version and vector inserts use native bulk operations. It does not reopen
storage per vector. Repeated identical bytes are idempotent; conflicting facts
fail without overwriting a previous publication. A caught, known failure rolls
back this batch. Uncertain native transaction outcomes retain their existing
classification and do not trigger an automatic retry.

Reads require the caller's coherent database snapshot, return at most 32 vectors,
and filter through current source eligibility. A page uses two native SELECTs:
one for the descriptor and one for the eligible vector rows. This bounded readback
is for custody/integration work; it is not the final similarity-search algorithm.

## Relational model

| Table | Key and relationship |
| --- | --- |
| `relevance_text_vector_spaces` | One row per exact descriptor digest; model/provider revision, preprocessing, dimension and normalization fields are separate columns. |
| `relevance_message_vector_generations` | One row per indexing Job; foreign keys reference the existing coordination Job and retained descriptor. The adapter checks their exact descriptor agreement. |
| `relevance_vector_message_versions` | One immutable message/content pair per message; composite foreign keys reference both the conversation source's exact content and the structured-content reference. |
| `relevance_message_vectors` | One vector per Job/message pair; foreign keys reference the generation and message version. |

Descriptor facts and source versions are retained once rather than repeated in
every vector row. These tables are derived projections; they do not introduce
canonical truth independent of the existing branes, events and typed Job owner.
Native update guards prevent relabeling a stored descriptor, generation, source
version or vector. A native insert guard enforces byte length against the Job's
descriptor dimension. The typed writer additionally rejects non-finite, zero and
incorrectly normalized values. Finite/unit-norm validation is not claimed as a
native SQL constraint.

The source/content foreign keys prevent associating a vector with another body,
even when that body has an additional valid reference from the message brane.
Removing the structured-content reference cascades to the message-vector version
and its vectors in the same transaction. Archiving a source hides its vectors
without changing their bytes; restoration exposes retained eligible rows again.

The initial representation preserves exact IEEE float32 little-endian bytes,
bounded to 8,192 dimensions per vector and 32 vectors per operation. These small
numerical values belong in the selected DB. Physical uploads, PDFs, images and
videos continue to belong in the file store. Native ANN types, indexes and query
operators are still outstanding; a binary vector column alone does not establish
Oracle/PostgreSQL/MySQL/SQL Server ANN support or performance.

## Model-dependent dimensions

Installation DDL does not select an embedding model or fix every vector to one
width. Each exact `ModelEmbeddingVectorSpace` descriptor includes dimensions,
model/provider identity, revision, preprocessing and normalization. The Job
references that descriptor. Binary-vector insert guards require exactly
`4 * dimensions` bytes; typed validation additionally checks the expected space
and numerical values. Equal dimensions alone never authorize another model's
vectors. Changing a model requires another exact space and the existing indexing
lifecycle; it does not relabel earlier rows.

This solves variable-width persistence for the current bounded float32 contract,
not native ANN layout. Oracle documents a flexible `VECTOR(*, FLOAT32)` column,
but a vector index requires the indexed column's values to share one dimension
count; see [column declarations](https://docs.oracle.com/en/database/oracle/oracle-database/26/vecse/create-tables-using-vector-data-type.html)
and [index restrictions](https://docs.oracle.com/en/database/oracle/oracle-database/26/vecse/guidelines-using-vector-indexes.html).
PostgreSQL's pgvector also permits unparameterized vector storage while requiring
uniform dimensions in an index, with expression/partial indexing available; see
[its dimensionality guidance](https://github.com/pgvector/pgvector#can-i-store-vectors-with-different-dimensions-in-the-same-column).

Consequently, adding one native vector column to the current mixed-space table
is not a complete indexed-search implementation. Native adapters still need
space-scoped layout/index lifecycle, supported engine/dimension checks, and tests
of query plans, model changes and recovery. These are unfinished implementation
obligations under ADR-175, not claims of a deployed native search design. DDL and
index management remain trusted storage-adapter responsibilities; embedding
plugins do not gain SQL or schema-management access.

## Focused native evidence

The shared test contract is
[`tests/integration/relevance/storage/test_message_vectors.py`](../../../tests/integration/relevance/storage/test_message_vectors.py).
It creates synthetic conversation content and indexing Jobs in disposable native
schemas. No development home, real message, credential value or model call is used.

Twelve cases cover exact reopening/idempotence and pagination; incorrect/missing
content; conflicting publication; rollback after an injected storage failure;
dimensions, finite values and normalization; native foreign keys and dimension
checks; immutable native facts; archive/deletion behavior; writer/snapshot scope;
32 vectors of 8,192 dimensions; full Unicode descriptor identities; and rejection
of a different Job facet.

All commands used `/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B`
from the isolated `codex/unified-instance-storage-rnd` worktree.

| Engine | Executed command suffix / fixture runner | Result |
| --- | --- | --- |
| SQLite | `-m unittest tests.integration.relevance.storage.test_message_vectors.SQLiteMessageVectorTests -v` | 12 passed; `/private/tmp/brane-message-vectors-sqlite-facet.log`. |
| PostgreSQL | `/private/tmp/branespace-storage-ownership-audit-20261016/run_postgresql_content.py tests.integration.relevance.storage.test_message_vectors.PostgreSQLMessageVectorTests` | 11 passed; the subsequently added `test_text_vector_storage_rejects_a_different_job_facet` also passed. Logs: `/private/tmp/brane-message-vectors-postgresql-{batch,facet}.log`. |
| Oracle | `/private/tmp/branespace-storage-ownership-audit-20261016/run_oracle_content.py tests.integration.relevance.storage.test_message_vectors.OracleMessageVectorTests` with `PYTHONPATH` set to the worktree | 12 passed after the native BLOB correction; `/private/tmp/brane-message-vectors-oracle-final-lob.log`. |
| MySQL | `/private/tmp/branespace-storage-ownership-audit-20261016/run_mysql_content.py tests.integration.relevance.storage.test_message_vectors.MySQLMessageVectorTests` | 11 passed, plus the subsequently added facet case. Logs: `/private/tmp/brane-message-vectors-mysql-{batch,facet}.log`. |
| SQL Server | Port-signature, import and migration-inventory checks only | Native contract unrun: `pyodbc.drivers()` returned no installed driver. |

The native runners provision only random temporary schemas/containers and remove
their own resources. Oracle required a declared unique constraint for its composite
foreign key; an index alone was insufficient. PostgreSQL's eligibility predicate
uses its native Boolean type. SQL Server's Unicode columns allow the full domain
contract measured in Unicode scalars rather than only 255 UTF-16 code units.

The Oracle large-vector test exposed `DPY-4011` with direct bulk byte binding;
explicit BLOB input sizing alone did not resolve it. A disposable probe and the
full contract passed using temporary BLOB locators before the array insert. Their
lifetime follows the owning references/connection, as described by the
[Oracle driver documentation](https://python-oracledb.readthedocs.io/en/latest/user_guide/lob_data.html#temporary-lobs).
Failure evidence remains in `/private/tmp/brane-message-vectors-oracle-batch.log`,
`/private/tmp/brane-message-vectors-oracle-bulk-diagnostic.log` and
`/private/tmp/brane-message-vectors-oracle-facet.log`. No production retry or
fallback path was added. The fixture was also corrected to retire each test Job
through its owner and avoid an inherited Oracle fixture attribute name.

The full selected-storage composition and import/core-boundary modules passed
60 architecture checks (with nine SQLite cases in the same run), recorded in
`/private/tmp/brane-message-vectors-focused-final.log`. After the bulk-write
corrections, the composition module and the three SQL/kernel/data-layer boundary
checks passed 20 checks; `/private/tmp/brane-message-vector-interface-final.log`.
Changed Python files pass Ruff and parsing. The skill's unchanged structure policy
passed all affected parent scopes; its report is
`/private/tmp/brane-message-vector-structure.json`. These are conformance checks,
not exhaustive product testing or release qualification.

An additional focused case,
`test_models_and_dimensions_coexist_without_cross_space_reuse`, passes on SQLite,
PostgreSQL, Oracle and MySQL. It retains one immutable message in three spaces:
768 dimensions, 1,536 dimensions, and a different model with 1,536 dimensions.
Reopening preserves all three exact vectors; a mismatched model or vector width
is rejected while its Job is active. Each build is then closed through its owner
before opening another, preserving the one-building-Job invariant. Retained
storage reads do not claim authorization to query a retired generation. The first
fixture attempt incorrectly opened concurrent builds; the existing unique guard
rejected it, and the fixture was corrected without changing production behavior.

The native command suffixes are the same as above, narrowed to each class's
`.test_models_and_dimensions_coexist_without_cross_space_reuse` method. MySQL uses
`/private/tmp/run_mysql_generations_2gb.py` with that full test name and the
disposable 2 GiB fixture established by the generation-publication checks. Logs
are `/private/tmp/brane-vector-multiple-spaces-{sqlite,postgresql,oracle,mysql}.log`.
SQL Server's corresponding case is present but has not been executed. Ruff,
parsing, diff and affected-scope structure/link checks cover this test/doc update;
product suites and release gates were not repeated.

## Outstanding before dev cutover

The existing relevance plugin still uses its old private database path. This
checkpoint does not claim to fix live Semantic Space or remove that split yet.
The next integration must give its maintenance/query workflow owner-scoped typed
operations, retain receipts/checkpoints/promotion/deletion/recovery semantics,
and remove the raw private-SQL facade. It must cover other facets and record
sources, not silently route them to SQLite. Native similarity-search support must
be exercised through the chosen adapter with explicit supported versions.

Memory's proposition/version/vector/forget state, ordinary plugin activation
records, skill operation ledgers and the remaining relational normalization in
the audit are unfinished. SQL Server native execution, complete fresh-instance
integration, coordinated deletion/rebuild and current-version recovery remain
required. Native recovery profiles are intentionally not repinned during R&D.
No old-home import, compatibility shim, dev reset, Core restart, public deployment
or release qualification is part of this checkpoint.
