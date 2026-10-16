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
version or vector. A native insert guard enforces the Job's descriptor dimension:
Oracle checks `VECTOR_DIMENSION_COUNT`, and the other adapters check byte length.
The typed writer additionally rejects non-finite, zero and
incorrectly normalized values. Finite/unit-norm validation is not claimed as a
native SQL constraint.

The source/content foreign keys prevent associating a vector with another body,
even when that body has an additional valid reference from the message brane.
Removing the structured-content reference cascades to the message-vector version
and its vectors in the same transaction. Archiving a source hides its vectors
without changing their bytes; restoration exposes retained eligible rows again.

The storage contract preserves exact IEEE float32 little-endian bytes,
bounded to 8,192 dimensions per vector and 32 vectors per operation. These small
numerical values belong in the selected DB. Physical uploads, PDFs, images and
videos continue to belong in the file store. Oracle now uses a native
`VECTOR(*, FLOAT32)` column behind this contract; the other adapters still use
binary columns. Native ANN indexing and application query integration remain
outstanding. Storage and exact SQL distance checks do not establish ANN support
or performance.

## Model-dependent dimensions

Installation DDL does not select an embedding model or fix every vector to one
width. Each exact `ModelEmbeddingVectorSpace` descriptor includes dimensions,
model/provider identity, revision, preprocessing and normalization. The Job
references that descriptor. Oracle's native insert guard compares the actual
vector dimension count to it; binary-vector insert guards require exactly
`4 * dimensions` bytes. Typed validation additionally checks the expected space
and numerical values. Equal dimensions alone never authorize another model's
vectors. Changing a model requires another exact space and the existing indexing
lifecycle; it does not relabel earlier rows.

This solves variable-width persistence for the current bounded float32 contract,
not native ANN layout. Oracle's flexible `VECTOR(*, FLOAT32)` column accepts the
tested widths without DDL changes; see
[column declarations](https://docs.oracle.com/en/database/oracle/oracle-database/26/vecse/create-tables-using-vector-data-type.html).
A direct HNSW index over mixed dimensions fails with `ORA-51902`. The current
[HNSW syntax reference](https://docs.oracle.com/en/database/oracle/oracle-database/26/vecse/hierarchical-navigable-small-world-index-syntax-and-parameters.html)
also documents conditional function-based indexes with `ONLINE`, which could
isolate compatible rows. That mechanism has not yet passed index creation in
the disposable fixture and is not an implemented layout choice.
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

### Oracle native-vector follow-up

The Oracle adapter now binds `array('f')` values directly to native
`VECTOR(*, FLOAT32)` storage. Conversion stays inside the Oracle data layer;
the port still carries exact little-endian float32 bytes. Native reads validate
the returned type and restore that byte encoding. Native dimensions replace the
earlier BLOB-length guard. No feature plugin receives SQL or schema access, and
no temporary BLOB is needed for vector publication. Driver behavior follows
[the native vector binding interface](https://python-oracledb.readthedocs.io/en/latest/user_guide/vector_data_type.html).

A disposable probe on Oracle `23.26.3.0.0`, python-oracledb `26.0.1`, confirmed
native round trips at 768 and 1,536 dimensions and exact cosine SQL top-three
results at both widths. A direct mixed-dimension HNSW index failed with
`ORA-51902`. Uniform and conditional HNSW creation failed with `ORA-51962`:
the existing container has `vector_memory_size=0`. No server setting was changed.
The probe removed its temporary schema. The final log is
`/private/tmp/brane-oracle-native-vector-probe-final.log`; its earlier positional
bind error is retained in `/private/tmp/brane-oracle-native-vector-probe.log`.
The corrected query uses a named bind when referencing the query vector twice.

Two Oracle-specific regressions check native dimension/format and exact cosine
SQL, plus exact float32 preservation including signed zero, subnormal values,
rounding and the largest finite values. The initial precision fixture retained
the wrong normalization in its Job descriptor; the existing guard correctly
rejected it before storage. The fixture now copies the full selected descriptor's
normalization. Evidence is retained in
`/private/tmp/brane-oracle-native-vector-contract.log` and the passing precision
rerun in `/private/tmp/brane-oracle-native-vector-precision.log`.

The final instrumented native run passed all 15 Oracle message-vector cases
in 16.5 seconds. It used
`/private/tmp/brane_oracle_vector_diagnostic.py` followed by
`tests.integration.relevance.storage.test_message_vectors.OracleMessageVectorTests`,
with the same Python and worktree `PYTHONPATH` as above. The wrapper records only
native operation names and error codes around connection setup, then invokes the
existing disposable Oracle runner. No diagnostic exception was recorded in this
passing run; `/private/tmp/brane-oracle-native-vector-diagnostic.log`.

The journal's `test_vectors_and_receipt_share_commit_and_rollback` and the
generation store's
`test_vectors_journal_and_progress_commit_or_roll_back_together` also passed on
Oracle. That combined 17-test run is **not a passing run overall**: the vector
class encountered a connection-setup failure after its large-vector publication,
followed by cleanup and one-building-Job failures. Its native cause was masked
by the existing connection error boundary and did not recur with instrumentation.
The container had not restarted or been OOM-killed, and its recent output
contained no native error code. The unexplained intermittent connection failure
is retained in `/private/tmp/brane-oracle-native-vector-final.log`; no production
retry, timeout or connection policy was changed to conceal it.

`-m unittest tests.architecture.governance.test_policy_storage_composition
tests.integration.relevance.storage.test_message_vectors.SQLiteMessageVectorTests.test_native_keys_and_dimensions_reject_orphan_or_mismatched_rows -v`
passed 20 checks; `/private/tmp/brane-native-vector-boundaries.log`. Ruff check
and format checks, Python parsing, diff whitespace checks and document local-link
checks passed. The unchanged structure policy passed the four affected parent
scopes; `/private/tmp/brane-oracle-native-vector-structure.json`. Other engines'
native suites and exhaustive/release checks were not repeated for this Oracle
representation change.

These changes target fresh R&D schemas only. Native ANN query plans, supported
server/feature admission and vector-aware current-version backup/restore remain
unfinished. Recovery catalogs, serialization and profiles must recognize native
vectors before this adapter is eligible for dev cutover or qualification.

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
