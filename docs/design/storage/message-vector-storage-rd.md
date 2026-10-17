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

These changes target fresh R&D schemas only. Branespace's native ANN query path
and supported server/feature admission remain unfinished. Vector-aware catalog
capture, serialization and replacement were subsequently exercised in the
[Oracle recovery checkpoint](#native-oracle-vector-backup-and-restoration) below.
Canonical recovery profiles remain unchanged; this adapter is not yet eligible
for dev cutover or qualification.

## Normalized lexical terms alongside message vectors

The selected-storage message-vector port now retains the ranking owner's bounded
hashed unigram/bigram counts as rows in `relevance_message_lexical_terms`. Its
composite primary key is `(job_id, message_id, token)`; `term_count` depends on
that key. A native composite foreign key references the vector publication and
cascades when its source content is deleted. Token-format/count checks and an
update guard apply in all five adapters. Empty term sets are valid. The adapter
does not tokenize, select a model or change the ranking formula.

Publication writes vectors and terms in the caller's transaction/savepoint.
Idempotent publication compares both; a conflict or late lexical write failure
rolls the whole batch back. Reads fetch one term set for the bounded page rather
than issuing a query per vector. The port admits at most 2,048 terms per message;
SQL caps the read at 65,537 rows (32 messages times 2,048, plus one overflow row),
and decoding rejects an overfull message. Native constraints do not themselves
enforce per-message cardinality; the adapter rejects such direct-database
corruption rather than silently returning an incomplete term set.

Focused R&D runs on 2026-10-16 used
`/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B`, the worktree root
as working directory, and the following exact suffixes:

| Command suffix | Result |
| --- | --- |
| `-m unittest tests.integration.relevance.storage.test_message_vectors.SQLiteMessageVectorTests -v` | 17 passed in 9.8 s; two later SQLite-only boundary checks passed in the architecture rerun below. |
| `/private/tmp/branespace-storage-ownership-audit-20261016/run_postgresql_content.py tests.integration.relevance.storage.test_message_vectors.PostgreSQLMessageVectorTests` | 17 passed in 25.7 s against a disposable PostgreSQL 17 container. |
| `/private/tmp/brane_oracle_vector_diagnostic.py tests.integration.relevance.storage.test_message_vectors.OracleMessageVectorTests` | 19 passed in 32.4 s against an isolated Oracle schema, with `PYTHONPATH` set to this worktree. |
| `/private/tmp/run_mysql_generations_2gb.py tests.integration.relevance.storage.test_message_vectors.MySQLMessageVectorTests` | 17 passed in 99.1 s against a disposable MySQL 8.4 container. The runner's 90-second stack diagnostic fired; the run completed within its 120-second test deadline and cleaned up its container. This is correctness evidence, not a performance qualification. |

Logs are `/private/tmp/brane-lexical-{sqlite,postgresql,oracle,mysql}.log`.
Coverage includes maximum and empty term sets, exact readback, conflict handling,
late-write rollback, native foreign keys/duplicates/token/count constraints,
immutable updates, source filtering and cascading physical row deletion.

`-m unittest tests.architecture.governance.test_policy_storage_composition tests.architecture.repository.test_import_and_core_boundaries tests.integration.relevance.storage.test_projection_journal.SQLiteProjectionJournalTests.test_vectors_and_receipt_share_commit_and_rollback tests.integration.relevance.storage.test_projection_generations.SQLiteProjectionGenerationTests.test_vectors_journal_and_progress_commit_or_roll_back_together -v`
ran 64 checks. Storage composition and both atomic integration checks passed;
eight import-guard fixture errors were sandbox write denials, not passing checks.
The permission-enabled rerun used
`-m unittest tests.architecture.repository.test_import_and_core_boundaries tests.integration.relevance.storage.test_message_vectors.SQLiteMessageVectorTests.test_lexical_representation_rejects_invalid_and_ambiguous_terms tests.integration.relevance.storage.test_message_vectors.SQLiteMessageVectorTests.test_overfull_native_term_set_is_rejected_on_read -v`:
all 45 passed. Logs are `/private/tmp/brane-lexical-boundaries.log` and
`/private/tmp/brane-lexical-boundaries-writeable.log`.

Ruff check/format and diff whitespace checks passed. The unchanged structure
checker passed all 17 affected parent scopes;
`/private/tmp/brane-lexical-structure.json`. SQL Server native execution,
current-version recovery, live plugin cutover, full integrated workflows and
release qualification were not run in this lexical-term checkpoint. The existing
private store is still active in the development instance; this slice alone does
not remove that split.

## Native ANN dimensionality: proposed provisioning boundary

R&D design notes, not an accepted runtime schema authority or a claim of ANN
implementation. Native vector storage and native ANN execution are distinct.
The current typed message-vector page operation does not perform nearest-neighbor
search. Binary float32 transport through a port does not imply that a database
can create an ANN index over an arbitrary binary column.

Dimensions are unknown when Branespace is released, but become known when an
exact embedding model/configuration is selected. The proposed adapter lifecycle
would validate that descriptor, provision storage for that embedding space, and
build its native ANN index when the engine's data/resource prerequisites hold.
The descriptor must identify the provider, model/revision, preprocessing,
normalization, dimensions and metric; equal dimensions do not make two models'
vectors comparable. A changed model/configuration builds a separate generation;
it never silently pads, truncates or relabels existing vectors.

The selected adapter should choose its physical representation. A shared native
variable-width column can use an index restricted to one exact space where the
engine supports that. A fixed-width engine can provision a vector child table
with the selected dimension and native foreign keys to normalized source/space
metadata. All tables and indexes remain in the same selected database. Stable
logical ports must not expose dynamic table names or let embedding plugins issue
DDL. Any extension-maintained ANN representation is a derived index over
referentially constrained source rows, with tested transactional maintenance and
deletion semantics; it is not a second source of truth.

Current primary documentation establishes these important distinctions:

| Adapter | Native representation and ANN constraint |
| --- | --- |
| Oracle | `VECTOR(*, FLOAT32)` stores varying dimensions; an HNSW index needs uniform indexed dimensions. Current documentation also describes conditional/function-based HNSW indexes, requiring online creation. The disposable probe above has not proved HNSW execution because the container has no vector memory allocated. |
| PostgreSQL with pgvector | Unparameterized `vector` permits varying dimensions; expression/partial indexes can cast and restrict to one space. Float32 HNSW indexes have a 2,000-dimension limit. Storage capacity and index capacity differ. |
| SQL Server | Native `VECTOR(n)` declares a fixed width. Float32 is limited to 1,998 dimensions. Native vector indexing remains preview on SQL Server 2025; hosted Azure products have different availability. The exact supported server build and index prerequisites must be admitted explicitly. |
| MySQL | Native `VECTOR` storage does not establish portable ANN support. The 9.7 manual reserves `DISTANCE()` for HeatWave on OCI and MySQL AI, excluding ordinary Community and Commercial distributions. These products must not be treated as interchangeable capabilities. |
| SQLite | ANN requires a selected extension. The SQLite project's Vec1 supports ANN through virtual tables, but is not part of this implementation or qualified packaging. Its encoding, dimension, training, deletion and recovery behavior must be tested before adoption. |

Sources checked on 2026-10-16:
[Oracle vector declarations](https://docs.oracle.com/en/database/oracle/oracle-database/26/vecse/create-tables-using-vector-data-type.html),
[Oracle HNSW syntax](https://docs.oracle.com/en/database/oracle/oracle-database/26/vecse/hierarchical-navigable-small-world-index-syntax-and-parameters.html),
[pgvector dimensions and partial indexes](https://github.com/pgvector/pgvector#can-i-store-vectors-with-different-dimensions-in-the-same-column),
[SQL Server vector type](https://learn.microsoft.com/en-us/sql/t-sql/data-types/vector-data-type?view=sql-server-ver17),
[SQL Server vector index availability](https://learn.microsoft.com/en-us/sql/t-sql/statements/create-vector-index-transact-sql?view=sql-server-ver17),
[MySQL vector functions](https://dev.mysql.com/doc/refman/9.7/en/vector-functions.html),
[SQLite Vec1](https://www.sqlite.org/vec1.html).

The owner-approved [native vector provisioning boundary](native-vector-space-provisioning.md)
specifies how trusted storage maintenance may prepare these objects without
extending ordinary runtime/feature-plugin schema privileges. It addresses
interrupted builds, existing query availability and exact space/generation
identity. It remains proposed: online product provisioning has not been added.
Capability checks must cover version, edition, extension, dimension, metric and
required resources. An unsupported pairing must be reported during setup;
silently switching its data to SQLite is forbidden. Choosing an extension,
reduced precision or a different search algorithm is a separate explicit
decision, not an automatic compatibility workaround.

## Disposable Oracle native ANN layout

On 2026-10-16, the opt-in
`tests.integration.relevance.storage.test_oracle_ann_layout` fixture passed
against Oracle Free `23.26.3.0.0`. It created one random synthetic schema in the
existing local container and removed that schema on completion. It did not use
the dev instance's credentials, data or schema, or change server settings.

Three native `VECTOR(n, FLOAT32)` child tables used independent spaces at 768,
1,536 and 1,536 dimensions. Each had a native cosine IVF index, 512 synthetic
vectors, a space constraint and a cascading foreign key to the source table.
The two equal-width spaces represented different synthetic models. Actual
executed plans used each index's `IVF_FLAT_CENTROIDS` and
`IVF_FLAT_CENTROID_PARTITIONS` structures. All three approximate top-ten results
matched the exact top-ten set in this small synthetic corpus. Query times were
0.0056, 0.0077 and 0.0115 seconds; these are feasibility observations, not scale,
recall or performance qualification.

The same test rejected wrong-space rows, missing sources and wrong-width
vectors. Deleting a source cascaded to all three vector tables and removed it
from native ANN results; rolling back restored it. Reopening the database
connection retained vectors, dimensions and working indexes. Writes used the
current storage port's 32-vector batch bound.

Exact command, from the isolated worktree root:

```sh
BRANESPACE_TEST_ORACLE_ANN_CONTAINER=oracle-free \
  /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest \
  tests.integration.relevance.storage.test_oracle_ann_layout -v
```

One test passed in 1.944 seconds;
`/private/tmp/brane-oracle-ann-layout-test.log`. Without the explicit fixture
environment variable, this test skips rather than discovering a database.
The reusable fixture followed a successful standalone layout probe recorded in
`/private/tmp/brane-oracle-ivf-spaces-probe-3.log`.

`ruff check --no-cache tests/integration/relevance/storage/test_oracle_ann_layout.py`
and `ruff format --no-cache --check` on that file passed. The unchanged structure
checker reported no violations in `tests/integration/relevance/storage` or
`docs/design/storage`; Markdown local links, fenced blocks and diff whitespace
checks passed. The default no-environment unittest invocation reported one skip,
as intended. No application runtime code changed, and no exhaustive suite or
release qualification was run for this R&D fixture and proposal.

Earlier probe evidence is retained. The first probe's plan-inspection bind name
collided with a driver argument; correcting the test's bind name resolved that
test error. The second probe lost its connection with `DPY-4011` during a
512-vector insert at 1,536 dimensions. The container did not restart or report
OOM. Restricting writes to the existing 32-vector contract passed; this does not
explain or resolve the separate bulk-insert failure. Logs are
`/private/tmp/brane-oracle-ivf-spaces-probe.log` and
`/private/tmp/brane-oracle-ivf-spaces-probe-2.log`.

The container has no HNSW vector pool allocated. IVF demonstrated native ANN
without modifying that server configuration; it does not change the relevance
provider's existing HNSW recipe or prove HNSW behavior. This test also does not
exercise Branespace's provisioning authority, generation lifecycle, filtered
candidate completeness, backup/recovery or live selected-adapter query path.
Those remain required integration work.

## Native Oracle vector backup and restoration

The current-schema recovery path now understands the selected adapter's dense
float32 vector values. Previously its scalar encoder rejected `array('f', ...)`
with `CoreStorageUnavailable: Oracle snapshot contains an unsupported value`.
The initial closed vector archive format was `branespace-oracle-logical-v2`.
The subsequent [native-object recovery checkpoint](oracle-native-vector-recovery-rd.md)
uses v3 for dynamic vector objects and does not import v2 archives. The vector tag
retains canonical little-endian float32 bits, not decimal approximations.
Snapshot fingerprints and archive verification use the same encoding. The
decoder rejects nonfinite components, wrong types, noncanonical encodings and
dimensions outside the current 1–8,192 bound before replacement starts.

Native catalog capture includes `USER_TAB_COLS.VECTOR_INFO`, so exact schema
comparison covers dimensions, float format and dense representation. Only
`VECTOR(*,FLOAT32,DENSE)` or a bounded fixed-width float32 declaration is accepted.
Sparse, float64 and unspecified-precision vector columns are not silently
converted. The database still owns dimensions and foreign-key enforcement.

The disposable integrated test creates a private conversation, messages, vector
spaces, Jobs, vectors and lexical terms through their existing owners. It retains
3-, 1,536- and 8,192-dimensional vectors, including negative zero and a subnormal
component. Earlier builds are invalidated through their owner before another
build uses the same source. After a backup, the fixture simulates vector loss,
captures the newer tail, performs actual native replacement, publishes the new
history and reopens through the selected storage interface. Exact vectors and
terms return; the newer synthetic event is absent, and the old history cannot
reopen. No model call or re-embedding is involved. A separate check rejects
catalog drift; another rejects an unsupported vector format.

R&D uses a profile generated from that disposable schema and kept in its private
temporary directory. Every later catalog inspection still requires that exact
profile. The bundled `fingerprint_profile.json` is unchanged; this is not a
qualification repin or admission of the current branch for live recovery. Native
ANN index catalogs and index rebuild/recovery are still outside this test.

Focused commands on 2026-10-16, from the isolated worktree:

```sh
PYTHONPATH=/Users/ivansivak/.codex/worktrees/unified-instance-storage/branespace \
  /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/branespace-storage-ownership-audit-20261016/run_oracle_content.py \
  tests.integration.substrate.restore.oracle.test_vector_archive

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest \
  tests.unit.substrate.storage.test_oracle_archive_vectors \
  tests.architecture.governance.test_policy_storage_composition \
  tests.architecture.repository.test_import_and_core_boundaries -v
```

The native run passed 3 tests in 42.107 seconds, and the value/boundary run passed
69 tests in 40.199 seconds. Logs are
`/private/tmp/brane-oracle-vector-archive-final.log` and
`/private/tmp/brane-oracle-vector-archive-boundaries.log`. Ruff check/format,
diff whitespace, local-link checks and the unchanged structure policy passed;
the five structure reports are in
`/private/tmp/brane-oracle-vector-archive-structure.json`.

Earlier failure logs remain available as
`/private/tmp/brane-oracle-vector-archive.log`,
`/private/tmp/brane-oracle-vector-archive-diagnostic.log` and
`/private/tmp/brane-oracle-vector-archive-2.log`. They exposed incomplete test
setup: simultaneous active builds for one source, absent private conversation
ownership, and a catalog-drift assertion reached before DDL-invalidated triggers
were recompiled. Correcting those fixture obligations did not weaken production
guards. The corrected full replacement first passed in 21.973 seconds in
`/private/tmp/brane-oracle-vector-archive-3.log`, before the final combined run.

Other engines' native recovery suites, whole-feature runtime cutover, native ANN
recovery and release qualification were not run. No existing home, dev Core
process, model grant, release profile or public deployment was changed.

## Bounded candidate reads — 2026-10-17

The selected-session `MessageVectorStore.read_candidates` now retrieves up to
32 nominated message/content references in the caller's existing coherent
snapshot or writer. All five adapters implement it. Each nonempty batch checks
the exact stored embedding space, reads only the nominated vector rows and
their hashed lexical counts, and preserves the request's order. It does not
walk corpus pages or reopen a connection for each message. Missing or currently
ineligible sources are omitted; conflicting content references and a different
model with the same dimensions are rejected. An empty candidate set requires no
retained vector rows, so an empty generation remains representable.

This is an internal storage participant, not a plugin grant or a ranking API.
The query owner still checks source, permission, generation and release
authority. TF-IDF, blending and final ordering remain provider behavior. The
method returns the original float32 vectors and lexical counts, with no source
bodies, DDL, model invocation, checkpoint advance or promotion.

The focused contract passed seven cases on each of SQLite, PostgreSQL and MySQL.
Oracle passed the same seven plus a native ANN-to-candidate retrieval scenario
inside one snapshot. These 29 cases cover sparse selection from 64 stored
vectors, input order, exact content/model identity, missing references, archive
and restore, source deletion, writer visibility, rollback, reopening, input
bounds and a batch of 32 vectors at 8,192 dimensions. The maximum lexical count
and 2,048-term boundary are exercised too. Oracle's additional scenario used
64 synthetic 768-dimensional vectors and the ordinary runtime credentials.

Commands from the isolated worktree:

```sh
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest \
  tests.integration.relevance.storage.test_vector_candidates.SQLiteVectorCandidateTests -v

PYTHONPATH="$PWD" /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/brane-run-oracle-vector-query.py \
  tests.integration.relevance.storage.test_vector_candidates.OracleVectorCandidateTests \
  tests.integration.relevance.storage.test_native_vector_query.OracleNativeVectorQueryTests.test_native_candidates_hydrate_exact_vectors_in_same_snapshot

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/branespace-storage-ownership-audit-20261016/run_postgresql_content.py \
  tests.integration.relevance.storage.test_vector_candidates.PostgreSQLVectorCandidateTests

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/run_mysql_generations_2gb.py \
  tests.integration.relevance.storage.test_vector_candidates.MySQLVectorCandidateTests
```

SQLite completed in 4.031 seconds; Oracle in 24.661 seconds; PostgreSQL in
9.316 seconds; MySQL in 36.321 seconds. The latter three logs are retained at
`/private/tmp/brane-vector-candidate-{oracle,postgresql,mysql}.log`. Each native
runner removed its disposable principals or container. SQL Server has the same
implementation and contract, but native execution remains unrun: this host has
no installed SQL Server ODBC driver (`pyodbc.drivers()` returned `[]`). These
storage tests do not establish live Semantic Space behavior or release readiness.

The three focused kernel/data-layer/consumer import checks passed in 3.352
seconds using:

```sh
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest \
  tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_kernel_does_not_import_concrete_layers \
  tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_data_layer_does_not_import_app_bootstrap_or_surfaces \
  tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_core_consumers_receive_ports_instead_of_native_storage -v
```

Ruff check/format and AST parsing passed for the nine changed Python files. The
default structure checker passed for all nine affected directories; the report
is `/private/tmp/brane-vector-candidate-structure.json`. No schema, dependency,
runtime artifact, live home or canonical recovery profile changed in this slice.

## Scoped provider publication — 2026-10-17

`projection_storage_v1` now defines a typed provider-facing transaction view for
one captured maintenance Job and operation. Its host controller uses only the
selected `ConversationStorageProvider`; native SQL, connection objects, schema
authority and other Jobs are not part of this API. The provider can retain its
operation journal, generation progress and exact admitted message-vector batch
in one selected-database transaction. Checkpoint advance, promotion, ranking,
model calls and receipt validation remain with their existing owners.

The host supplies the exact history, coordination record, request digest, vector
space and admitted message/content references. Current owner authority is a
required callback inside that same snapshot or writer, before and after work.
This avoids opening a second database transaction merely to validate the first.
The callback still has to be connected to the actual worker's grants and source
authority; the contract tests use explicitly synthetic authority.

The controller rejects stale acquisition, wrong operation/request identity,
foreign message references, writes through snapshots, nested transactions,
cross-thread access and reuse of a callback view. Caught participant failures
abort the whole writer. A native uncertain outcome fences the controller and
remains uncertain even if provider code catches it or raises a different error.
Recovery can retain an abort/unresolved receipt without vector or model access.
An outside-transaction hook is available for the host's model/provisioning entry;
this checkpoint does not yet connect that hook to the real worker.

Seven shared contract cases passed on SQLite, PostgreSQL, Oracle and MySQL.
SQLite additionally passed a lost-commit-acknowledgement check and a caught
participant-uncertainty check. Oracle also passed an integrated scenario using
16 synthetic 768-dimensional vectors: prepare the native layout, reserve and
record dispatch, atomically publish vectors/receipt/progress through the new
facade, settle through the coordination owner, build the native index outside
the writer, finalize and promote, then run native ANN and hydrate its exact
candidates. No model was called, and the fixture owner settled only synthetic
receipts. These are 31 distinct focused persistence cases, not live plugin or
release qualification.

Commands from the isolated worktree:

```sh
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest \
  tests.integration.relevance.storage.test_provider_state.SQLiteProviderStateTests \
  tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_kernel_does_not_import_concrete_layers \
  tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_data_layer_does_not_import_app_bootstrap_or_surfaces \
  tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_core_consumers_receive_ports_instead_of_native_storage -v

PYTHONPATH="$PWD" /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/brane-run-oracle-vector-query.py \
  tests.integration.relevance.storage.test_provider_state.OracleProviderStateTests

PYTHONPATH="$PWD" /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/brane-run-oracle-vector-query.py \
  tests.integration.relevance.storage.test_provider_state.OracleNativeProviderPublicationTests

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/branespace-storage-ownership-audit-20261016/run_postgresql_content.py \
  tests.integration.relevance.storage.test_provider_state.PostgreSQLProviderStateTests

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/run_mysql_generations_2gb.py \
  tests.integration.relevance.storage.test_provider_state.MySQLProviderStateTests
```

The nine SQLite cases and three import-boundary checks passed together in
8.467 seconds. PostgreSQL passed seven in 9.163 seconds; Oracle's seven isolated
cases took 60.400 seconds; MySQL passed seven in 39.499 seconds. The first native
Oracle integrated run passed in 12.056 seconds. Logs are
`/private/tmp/brane-provider-state-{sqlite-boundaries,postgresql,oracle-isolated,mysql,oracle-native}.log`.
After the uncertainty correction, the native Oracle integrated scenario passed
again in 9.378 seconds; its log is
`/private/tmp/brane-provider-state-oracle-native-final.log`.
SQL Server execution remains unrun because the local ODBC driver is unavailable.

Initial Oracle failures exposed shared fixture state: one deliberately retained
in-flight operation prevented the next canonical-source build. Each case now
uses its own disposable schema, and cleanup removes that schema without inventing
a recovery outcome. The original failure log is
`/private/tmp/brane-provider-state-oracle.log`. The challenge review found the
caught-uncertainty gap; its regression covers both a normal callback return and
a replacement exception. Ruff, AST parsing and the default structure checks
passed for the three affected code directories; the structure report is
`/private/tmp/brane-provider-state-structure.json`.

## Real text-worker integration checkpoint — 2026-10-17

The actual host maintenance worker and first-party Local Vector plugin now use
an operation-scoped typed view over the selected database for text-message
indexing. The view exposes captured source references, journal records,
generation progress, bounded vector publication and seed copying. It exposes no
SQL executor, native session, credentials, DDL or other Job. The real composition
validates the exact current operation, maintenance grant and message ownership in
the same selected snapshot/writer. Full route and model authority remain checked
at dispatch and receipt release.

The model is called outside database transactions. After its response is
validated, the bounded vector batch, lexical terms, provider receipt and generation
progress commit together. The plugin retains ranking and recovery-proof behavior;
Core retains checkpoint and promotion authority. Recovery contexts have no model
or vector access, and an uncertain transaction cannot release a successful
receipt even when plugin code catches the exception. Incremental generation
seeding reuses the exact captured published base and currently eligible messages.

The worker context is separate from the query context. A regression makes the
old private SQLite controller raise if the real indexing worker enters it. The
scenario still passes and reads the resulting vectors, receipts and progress
from the selected database. This proves the worker path only: the query path and
legacy plugin activation schema are still pending replacement.

Focused results, using the isolated plugin checkout through
`BRANESPACE_RELEVANCE_PLUGIN_ROOT=/private/tmp/branespace-unified-plugin-storage-20261017`:

- SQLite: all 11 `SQLiteSelectedWorkerTests` passed in 38.879 seconds. They cover
  initial indexing, incremental reuse, lost provider replies, uncertain Core
  checkpoint acknowledgement, contention, revoked authority, foreign sources,
  deletion, atomic rollback and model dispatch outside a writer.
- PostgreSQL: three real-worker cases (initial, incremental and lost response)
  plus the vector-count/eligibility case passed in 118.119 seconds.
- MySQL: two real-worker cases (initial and incremental) plus the
  vector-count/eligibility case passed in 82.974 seconds.
- The three new worker-context cases, nine SQLite provider-state cases, three
  worker-binding cases and one import-boundary check passed together: 16 tests
  in 8.515 seconds. A separate five-test effects/boundary run passed in 11.173
  seconds; three of those worker scenarios overlap the final SQLite run.

The model is deterministic test infrastructure; these runs send no real
conversation content to a model provider. Server-engine runs use disposable
namespaces or containers and do not change the live development database.

Commands from the isolated Core checkout:

```sh
BRANESPACE_RELEVANCE_PLUGIN_ROOT=/private/tmp/branespace-unified-plugin-storage-20261017 \
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v \
  tests.integration.relevance.runtime.test_selected_worker.SQLiteSelectedWorkerTests

BRANESPACE_RELEVANCE_PLUGIN_ROOT=/private/tmp/branespace-unified-plugin-storage-20261017 \
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/branespace-storage-ownership-audit-20261016/run_postgresql_content.py \
  tests.integration.relevance.runtime.test_selected_worker.PostgreSQLSelectedWorkerTests.test_real_worker_embeds_private_message_and_promotes_durable_job \
  tests.integration.relevance.runtime.test_selected_worker.PostgreSQLSelectedWorkerTests.test_incremental_generation_reuses_prior_vectors_and_embeds_only_new_message \
  tests.integration.relevance.runtime.test_selected_worker.PostgreSQLSelectedWorkerTests.test_lost_provider_response_recovers_receipt_with_a_fresh_service \
  tests.integration.relevance.storage.test_message_vectors.PostgreSQLMessageVectorTests.test_source_archive_filters_and_content_deletion_removes_vectors

BRANESPACE_RELEVANCE_PLUGIN_ROOT=/private/tmp/branespace-unified-plugin-storage-20261017 \
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/run_mysql_generations_2gb.py \
  tests.integration.relevance.runtime.test_selected_worker.MySQLSelectedWorkerTests.test_real_worker_embeds_private_message_and_promotes_durable_job \
  tests.integration.relevance.runtime.test_selected_worker.MySQLSelectedWorkerTests.test_incremental_generation_reuses_prior_vectors_and_embeds_only_new_message \
  tests.integration.relevance.storage.test_message_vectors.MySQLMessageVectorTests.test_source_archive_filters_and_content_deletion_removes_vectors
```

Logs are `/private/tmp/brane-selected-worker-sqlite-final.log`,
`/private/tmp/brane-selected-worker-postgresql-final.log`,
`/private/tmp/brane-selected-worker-mysql.log`,
`/private/tmp/brane-worker-context-boundaries.log`, and
`/private/tmp/brane-worker-effects-boundaries.log`.

The first real SQLite run exposed a nested source snapshot; current-source checks
now participate in the existing selected transaction. A second exposed an overly
narrow facet-declaration check: a text-message generation can declare other
facets, although this slice still rejects non-text materials before model
dispatch. PostgreSQL caught a Boolean predicate copied from integer-backed
adapters; the corrected native query passed the final run. These failures remain
in the earlier `brane-selected-worker-{first,second,postgresql}.log` logs.

Oracle's real worker workflow is **not verified**. Repeated disposable runs
failed at different setup/permission stages with listener connection refusal;
the protected diagnostic retained only error codes `DPY-6005`, `DPY-6000` and
`ORA-12516` in `/private/tmp/brane-selected-worker-oracle-cause.log`. No database
configuration was changed. Earlier native-vector and facade checks do not prove
this longer workflow. SQL Server execution remains unrun without a local ODBC
driver.

The existing query-context synthetic fixture also fails before provider entry
with `route_no_longer_current`. The same selected test fails with the committed
query-context source restored temporarily, so it is not caused by this worker
extraction. Evidence is `/private/tmp/brane-query-context-baseline.log`. Query
fixtures and older maintenance tests that stub private SQL still need conversion;
this checkpoint does not claim those suites pass.

Ruff, AST parsing and diff whitespace checks passed for the touched code. The
15 affected Core directory scopes pass the default structure checker
(`/private/tmp/brane-worker-core-structure.json`). The Local Vector package has an
existing mixed files/subdirectories layout violation, recorded in
`/private/tmp/brane-plugin-worker-structure.json`; it is unresolved and is not
claimed compliant or silently exempted.

## Real selected-database query checkpoint — 2026-10-17

The real Local Vector HTTP query now reads the same selected database as the
indexing worker. Its scoped interface supplies immutable publication facts,
eligible vector counts and pages of at most 32 message vectors. It exposes no SQL,
writer, session, DDL or source-body access. The host captures exact history,
promotion, model space and maintenance authority. It rechecks those facts inside
coherent snapshots and fences results again before release. Connections are
reused within one invocation; authorizations are not cached across transactions.

The callback view is read-only, owner-thread-bound and invalid after return.
Model dispatch cannot occur inside it. A caught invalid read poisons the callback;
revocation prevents later reads or result release without claiming native driver
cancellation. The real scenario runs with the former private SQLite controller
patched to raise and still returns the indexed related message.

The plugin's private SQL store, migrations, compaction and old recovery modules
were removed. Its ranking helpers now consume typed selected-storage records.
The current integration supports canonical text-message corpora of at most 4,096
eligible vectors. The planner rejects a larger fresh generation before model
effects; query rejects an oversized captured corpus before loading vectors.
Native ANN composition is unfinished and there is no unbounded/private-store
fallback. This temporary R&D limit is not a final product capacity claim.

### Focused verification

Using the isolated plugin checkout through
`BRANESPACE_RELEVANCE_PLUGIN_ROOT=/private/tmp/branespace-unified-plugin-storage-20261017`:

- Ten existing SQLite retrieval transitions passed in 47.938 seconds, covering
  the real target, restart, fresh promotion, model-upgrade reuse, changed source,
  grant revocation, foreign history and scoped connection reuse.
- Three added SQLite callback/oversize boundary cases passed in 12.938 seconds.
  After the final exact-history type check, the real-target and foreign-history
  cases passed again in 8.828 seconds.
- PostgreSQL and MySQL each passed the real-target and revoked-before-release
  cases: 67.234 and 65.603 seconds respectively, using disposable containers.
- Eighteen pure plugin ranking/accelerator cases passed in 0.040 seconds. Twelve
  planner cases and three manifest/registration cases passed in 0.007 seconds.
- The three kernel, persistence and consumer import/port checks passed in
  3.253 seconds.

The SQLite test class is
`tests.integration.relevance.runtime.test_selected_retrieval.SQLiteSelectedRetrievalTests`.
The three added cases are
`test_selected_query_view_is_readonly_scoped_and_excludes_model_dispatch`,
`test_caught_invalid_vector_read_cannot_release_a_query_snapshot`, and
`test_oversized_exact_query_rejects_before_loading_vectors`.
Native commands from the isolated Core checkout were:

```sh
BRANESPACE_RELEVANCE_PLUGIN_ROOT=/private/tmp/branespace-unified-plugin-storage-20261017 \
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/branespace-storage-ownership-audit-20261016/run_postgresql_content.py \
  tests.integration.relevance.runtime.test_selected_retrieval.PostgreSQLSelectedRetrievalTests.test_real_query_returns_indexed_private_target \
  tests.integration.relevance.runtime.test_selected_retrieval.PostgreSQLSelectedRetrievalTests.test_maintenance_revocation_after_provider_response_withholds_results

BRANESPACE_RELEVANCE_PLUGIN_ROOT=/private/tmp/branespace-unified-plugin-storage-20261017 \
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/run_mysql_generations_2gb.py \
  tests.integration.relevance.runtime.test_selected_retrieval.MySQLSelectedRetrievalTests.test_real_query_returns_indexed_private_target \
  tests.integration.relevance.runtime.test_selected_retrieval.MySQLSelectedRetrievalTests.test_maintenance_revocation_after_provider_response_withholds_results
```

The pure plugin command used its directory and `tests` directory plus this Core
checkout on `PYTHONPATH`, running `python -B -m unittest` with
`test_hybrid_relevance test_conversation_ranking test_accelerator
test_accelerator_generations`, followed by `test_planner` and the three selected
`ContractAndRegistrationTests` for manifest validation, registration and missing
accelerator refusal.

Evidence is retained in `/private/tmp/brane-selected-query-transitions.log`,
`/private/tmp/brane-selected-query-boundaries-final.log`,
`/private/tmp/brane-selected-query-history-final.log`,
`/private/tmp/brane-selected-query-postgresql.log`,
`/private/tmp/brane-selected-query-mysql.log`,
`/private/tmp/brane-query-plugin-ranking.log`, and
`/private/tmp/brane-selected-query-planner.log`.
The initial missing-result reproduction is
`/private/tmp/brane-selected-query-before.log`. An initial implementation run
caught use of a nonexistent authorization payload field; the final view uses the
validated operation's target-authority binding. The first callback-boundary
fixture recursively entered its own patch; the corrected fixture invokes its
captured original method and has a bounded child-thread wait. Product guards
were not weakened for either correction.

Older Core query fixtures still construct private SQL bindings and already had
an independent stale-route failure at the preceding checkpoint. Older plugin
maintenance tests also target removed private-SQL fixtures. They require porting;
neither complete suite is claimed passing. The Local Vector runtime package's
mixed-layout violation is now removed; oversized legacy test files remain
unresolved. Ruff check, format check, AST parsing and `git diff --check` passed
for the six changed Core and twelve changed plugin Python files. The five Core
directory scopes and plugin runtime scope passed the default structure checker
(`/private/tmp/brane-selected-query-core-structure.json` and
`/private/tmp/brane-selected-query-plugin-structure.json`). These are focused
R&D results, not whole-product or release evidence.

## Oracle read-connection reuse checkpoint — 2026-10-17

The same real worker/query scenario initially failed before search while opening
an Oracle connection during receipt settlement. Its retained driver codes were
`DPY-6000`, `DPY-6005` and `ORA-12516`
(`/private/tmp/brane-selected-query-oracle.log`). A subsequent resource sample
showed process/session peaks below their configured limits; that sample does not
establish the listener's internal cause. No Oracle configuration, existing user
or live development schema was changed.

A disposable probe replaced repeated runtime connections with a small native
pool. The complete scenario passed. A narrower probe pooled only read sessions:
425 acquisitions used at most three physical sessions and the workflow passed
in 34.644 seconds. This is a workflow elapsed time, not ANN-query latency.
The probe is retained in `/private/tmp/brane-run-oracle-read-pool-probe.py`, with
results in `/private/tmp/brane-selected-query-oracle-read-pool-probe.log`.

The concrete Oracle conversation adapter now owns a lazy pool for its read
sessions. It admits at most four physical connections, waits at most two seconds
for an occupied pool, and has bounded idle/lifetime settings. It has no global
connection registry, creates no native pool or credential reads at construction,
and returns neither a pool nor a native connection through the plugin interface.
Write and operator/DDL paths keep their standalone connection custody.

Each acquisition resolves the credential reference and validates TLS material.
Changed credential/trust inputs cannot reuse a previous authenticated pool;
replacement requires its existing leases to end. Each acquired lease still
resets session settings and checks namespace, exact revision/history and current
authority through the existing adapter operations. The pool retains no permission
answer. This does not claim that an already authenticated session reauthenticates
on every statement when a database password changes independently of its
configured credential reference.

Only clean, healthy, transaction-free read leases are returned. Caught rollback
uncertainty, active transactions and exceptional exits discard the physical
session. Native `close` on a pooled read connection also discards it, so a failed
session-lock release cannot leave that lock for another caller. A clean release
uses the public base `Connection.close` operation. The first implementation used
`ConnectionPool.release`, which calls the overridden `close` and consequently
discarded every lease; the native reuse assertion caught this, and the corrected
implementation passed. Initial failures remain in
`/private/tmp/brane-oracle-read-pool-first.log` and
`/private/tmp/brane-selected-query-oracle-read-reuse-observed.log`.

Explicit adapter resource close refuses active leases. Abandoned idle ownership
has a finalizer whose failure reports only a content-free warning. Native test
fixtures explicitly close their provider resources before removing their own
principals. These choices implement connection ownership inside the existing
adapter and do not change storage admission or effect authority.

### Verification

Seven native cases passed in **49.724 seconds**:

```sh
PYTHONPATH="$PWD" /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/brane-run-oracle-read-reuse-observed.py \
  tests.integration.substrate.restore.oracle.test_read_reuse.OracleReadReuseTests
```

They cover physical reuse with revoked old handles, independent active leases,
close refusal during use, swallowed rollback acknowledgement loss, failed native
lock release, actual SQL-grant revocation, changed credentials and bounded pool
exhaustion. The expected invalid-login and exhausted-pool cases retain only
`ORA-01017` and `DPY-4005` codes. Evidence:
`/private/tmp/brane-oracle-read-pool-boundaries.log`.

The actual indexing/query and post-response grant-revocation cases both passed
in **70.632 seconds**, with no listener refusal:

```sh
PYTHONPATH="$PWD" \
BRANESPACE_RELEVANCE_PLUGIN_ROOT=/private/tmp/branespace-unified-plugin-storage-20261017 \
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/brane-run-oracle-read-reuse-observed.py \
  tests.integration.relevance.runtime.test_selected_retrieval.OracleSelectedRetrievalTests.test_real_query_returns_indexed_private_target \
  tests.integration.relevance.runtime.test_selected_retrieval.OracleSelectedRetrievalTests.test_maintenance_revocation_after_provider_response_withholds_results
```

The first case had 425 pooled read acquisitions, one pool owner and 45 remaining
standalone runtime connections. The second case withheld the prepared result
after grant revocation. Each uses a deterministic model, fresh temporary users
and a disposable namespace. Evidence:
`/private/tmp/brane-selected-query-oracle-read-pool-final.log`. These two passing
runs support this bounded text workflow; they do not establish a general Oracle
load/availability guarantee or prove native ANN composition.

Three no-database ownership/logging cases passed in **0.523 seconds**:

```sh
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest \
  tests.unit.substrate.storage.test_oracle_read_reuse -v
```

They prove inert construction, refusal to pool an operator connection, and
content-free finalizer failure reporting. The native TLS handshake path, the
whole Oracle suite and release qualification were not run for this read-reuse
slice. Existing schema/recovery profile fingerprints and release artifacts remain
unchanged.

The three import/port architecture checks passed in **3.337 seconds**
(`/private/tmp/brane-oracle-read-reuse-boundaries.log`): kernel layer independence,
data-layer independence from application/bootstrap/surfaces, and port-only Core
consumers. Ruff check, format check and AST parsing passed for the six changed
Python files. The five affected source/test directory scopes passed the default
structure checker (`/private/tmp/brane-oracle-read-reuse-structure.json`), and
`git diff --check` passed. Final diff review found no change to admission,
credential disclosure, feature SQL access or release coordinates.

## Record-vector storage checkpoint — 2026-10-17

The selected session now has a bounded
[`RecordVectorStore`](../../../branespace/kernel/ports/relevance/record_vectors.py)
participant implemented by SQLite, PostgreSQL, Oracle, MySQL and SQL Server.
It persists exact vectors and hashed lexical counts for immutable Core-local
record versions and declared facets on the selected database's existing
connection, writer and coherent snapshot. Model execution, source authorization,
ranking, checkpoint settlement and promotion retain their existing owners.
Feature plugins receive no SQL, driver, connection or DDL authority.

At this foundation checkpoint, the real record maintenance worker still rejected
non-message sources before embedding. Publication and query integration were
unfinished; the later record-worker checkpoint below records their connection.
The initial reproduction was:

```sh
BRANESPACE_RELEVANCE_PLUGIN_ROOT=/private/tmp/branespace-unified-plugin-storage-20261017 \
PYTHONPATH="$PWD" /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest \
  tests.integration.relevance.runtime.test_selected_record_retrieval.SQLiteSelectedRecordRetrievalTests.test_real_record_index_and_query_use_selected_private_storage
```

It failed in 2.829 seconds with `provider_outcome_unresolved` at the existing
worker guard before a model call (`/private/tmp/brane-record-vector-current.log`).
That end-to-end failure is not claimed as fixed by these adapter checks.

### Normalized relationships and lifecycle

Message and record vectors now share `relevance_vector_spaces` and
`relevance_vector_generations`. These replace the original message-specific
names in fresh schemas only; no old-schema migration or compatibility alias is
added. Their descriptor/Job relationships are unchanged. Added tables have these
functional dependencies:

| Table | Key and dependent facts |
| --- | --- |
| `relevance_vector_facets` | Exact declaration digest determines source plugin and facet ID. The existing digest includes the plugin and full declaration. |
| `relevance_vector_generation_facets` | Job/facet membership; foreign keys reference the generation and exact facet. |
| `relevance_vector_record_versions` | Immutable version ID determines stable record ID and exact content object; foreign keys reference the stable brane and version/body pair in `structured_content_references`. |
| `relevance_record_vectors` | Job/version/facet determines the original vector; composite membership and version foreign keys retain descriptor/source integrity in the same DB. |
| `relevance_record_lexical_terms` | Job/version/facet/token determines the bounded count; its parent is the exact vector row. |

Descriptors, source facts and facet facts are retained once. These are
rebuildable projections of the existing record graph, declaration and indexing
Job. Before retaining a version, the adapter checks the active current record,
source plugin, version and structured body reference in one bounded query. This
current-record pairing is a transactional adapter check, not an additional
native composite constraint. Reads join the exact current pairing. Replacement
or tombstoning excludes old versions while retaining history. Releasing the
source's structured-content reference cascades through version, vectors and
lexical terms. Physical artifact bytes remain in the file store.

The writer requires the active Core-local record Job, its exact facet set and
vector space. Each call admits at most 32 distinct version/facet pairs. Wrong
records, bodies, facets, plugins, widths, normalization and conflicting bytes
or counts fail. One savepoint covers descriptors, memberships, sources, vectors
and terms, including caught late failures. Original bytes survive reopening;
identical publication is idempotent. Reads require a coherent snapshot and
return at most 32 ordered vectors. These are storage reads, not record ANN or
query authorization.

Oracle uses native `VECTOR(*,FLOAT32)` with native dimension checks. Other
adapters retain their exact-byte representation and width guards. This addition
does not claim record ANN eligibility. Existing Oracle message-vector online
provisioning and indexed search retain their separate, tested boundary.

### Focused verification and findings

The shared contract covers multi-facet publication, 3- and 5-dimensional spaces,
pagination, idempotency, conflicts, injected late-write failure, native foreign
keys, width guards, immutable updates, source deletion, replacement, tombstones,
foreign plugins, identifiers longer than 4,000 characters and transaction/read
participant custody. SQL Server implements
the same port and schema; native SQL Server execution was not run here.

Oracle testing corrected native CLOB comparison in the new ownership joins and
the batch parameter representation required by its driver. It also exposed an
existing record defect: direct text fetching represented empty CLOB summaries as
`None`. Reads now retain native CLOB lengths and reconstruct only proven empty
values; actual `NULL` still fails validation. The Oracle regression covers
creation, point read, listing and semantic snapshots with empty summary and
semantic text. Final contract review also removed an accidental 255-character
limit from the new identifier fields; the existing declarations allow longer
identifiers. CLOB/LONGTEXT/NVARCHAR(MAX) preserve the full contract on Oracle,
MySQL and SQL Server respectively. Initial failures and content-free diagnostics are retained in
`/private/tmp/brane-record-vector-oracle-final.log`,
`/private/tmp/brane-record-vector-oracle-corrected.log`,
`/private/tmp/brane-record-vector-oracle-diagnostic.log`, and
`/private/tmp/brane-record-vector-oracle-bind-diagnostic.log`.

From this isolated Core checkout, the final focused commands were:

```sh
PYTHONPATH="$PWD" /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest \
  tests.integration.relevance.runtime.test_selected_record_retrieval.SQLiteRecordVectorTests \
  tests.integration.relevance.storage.test_message_vectors.SQLiteMessageVectorTests.test_models_and_dimensions_coexist_without_cross_space_reuse \
  tests.architecture.governance.test_policy_storage_composition.MessageVectorStorageCompositionTests \
  tests.architecture.governance.test_policy_storage_composition.RecordVectorStorageCompositionTests

PYTHONPATH="$PWD" /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/branespace-storage-ownership-audit-20261016/run_postgresql_content.py \
  tests.integration.relevance.runtime.test_selected_record_retrieval.PostgreSQLRecordVectorTests

PYTHONPATH="$PWD" /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/branespace-storage-ownership-audit-20261016/run_mysql_content.py \
  tests.integration.relevance.runtime.test_selected_record_retrieval.MySQLRecordVectorTests

PYTHONPATH="$PWD" /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/brane-run-oracle-record-vectors.py \
  tests.integration.relevance.runtime.test_selected_record_retrieval.OracleRecordVectorTests

PYTHONPATH="$PWD" /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/brane-run-oracle-record-vectors.py \
  tests.integration.relevance.storage.test_message_vectors.OracleMessageVectorTests.test_models_and_dimensions_coexist_without_cross_space_reuse

PYTHONPATH="$PWD" /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest \
  tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_kernel_does_not_import_concrete_layers \
  tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_data_layer_does_not_import_app_bootstrap_or_surfaces
```

The long-identifier checks were added after the initial SQLite/PostgreSQL runs:

```sh
PYTHONPATH="$PWD" /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest \
  tests.integration.relevance.runtime.test_selected_record_retrieval.SQLiteRecordVectorTests.test_long_source_and_facet_identities_are_not_truncated

PYTHONPATH="$PWD" /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/branespace-storage-ownership-audit-20261016/run_postgresql_content.py \
  tests.integration.relevance.runtime.test_selected_record_retrieval.PostgreSQLRecordVectorTests.test_long_source_and_facet_identities_are_not_truncated
```

SQLite's seven record cases, message-space regression and two port checks passed
**10 tests in 4.530 seconds**. Its added long-identifier check passed in
**0.526 seconds** (`/private/tmp/brane-record-vector-long-id-sqlite.log`).
PostgreSQL's seven record cases passed in **8.867 seconds**; its added long-ID
case passed in **1.225 seconds**
(`/private/tmp/brane-record-vector-postgresql-long-id.log`).
Oracle's complete nine-case contract passed in **15.602 seconds**. MySQL's
complete eight-case contract passed in **43.513 seconds**.

The wrappers create disposable native fixtures and remove only those fixtures.
Diagnostics contain static-statement hashes and native error codes, not
credentials or source bodies. Results are in
`/private/tmp/brane-record-vector-sqlite-current.log`,
`/private/tmp/brane-record-vector-postgresql-current.log`,
`/private/tmp/brane-record-vector-mysql-contract.log`, and
`/private/tmp/brane-record-vector-oracle-contract.log`.
The Oracle message-space regression passed **1 test in 7.560 seconds**
(`/private/tmp/brane-record-vector-oracle-message-regression.log`), and the two
layer-import checks passed in **1.090 seconds**
(`/private/tmp/brane-record-vector-import-boundaries.log`).

Final review covered native joins, source/body relationships, rollback,
replacement, CLOB handling and existing message-space semantics. Ruff
check/format, AST parsing, affected-directory structure and diff whitespace
checks passed for 28 changed/new Python files and 28 affected directory scopes
(`/private/tmp/brane-record-vector-final-structure.json`). It does not change the live development home,
activate a plugin, grant a permission, call a model, repin a release dependency
or qualify a distribution.

## Record worker and retrieval checkpoint — 2026-10-17

The real Local Vector worker now consumes `RecordVectorStore` through the same
operation-scoped publication interface as canonical messages. Core captures the
exact current private record version, content object and declared facet before
provider dispatch. The provider retains embedding, ranking and receipt behavior;
the selected adapter retains SQL, source relationships and atomic publication.
Vectors, hashed terms, operation receipt and generation progress commit together.
Copying an eligible published base does not call the model again.

The query controller now provides distinct message and record views. The record
view exposes bounded read-only pages and checks ownership before giving values
to the provider. Its exact facet declarations must match the promoted facet
digests. The provider reconstructs target/version references and the declared
presentable-source relationship, then performs the existing ranking. Separate
facets retain separate vectors; ordinary ranking still returns one result per
record. Filtering a facet does not truncate later pages.

The initial real scenario failed at the host's message-only guard
(`/private/tmp/brane-record-worker-before.log`). After worker publication was
connected, the next attempt reached promotion and failed at the old message-only
query controller (`/private/tmp/brane-record-worker-connected.log`). After query
integration, the same create/index/promote/HTTP-retrieve scenario passed in
**5.143 seconds** (`/private/tmp/brane-record-worker-query-connected.log`).

### Focused verification

From this Core worktree, with the real plugin R&D source selected:

```sh
export BRANESPACE_RELEVANCE_PLUGIN_ROOT=/private/tmp/branespace-unified-plugin-storage-20261017
export PYTHONPATH="$PWD"
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest \
  tests.integration.relevance.runtime.test_selected_record_retrieval.SQLiteSelectedRecordRetrievalTests

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/branespace-storage-ownership-audit-20261016/run_postgresql_content.py \
  tests.integration.relevance.runtime.test_selected_record_retrieval.PostgreSQLSelectedRecordRetrievalTests

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/brane-run-oracle-record-vectors.py \
  tests.integration.relevance.runtime.test_selected_record_retrieval.OracleSelectedRecordRetrievalTests.test_real_record_index_and_query_use_selected_private_storage

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/brane-run-mysql-record-2g.py \
  tests.integration.relevance.runtime.test_selected_record_retrieval.MySQLSelectedRecordRetrievalTests.test_real_record_index_and_query_use_selected_private_storage

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest \
  tests.integration.relevance.storage.test_native_query_context.SQLiteRecordQueryContextTests \
  tests.integration.relevance.storage.test_provider_state.SQLiteProviderStateTests \
  tests.integration.relevance.runtime.test_selected_retrieval.SQLiteSelectedRetrievalTests.test_real_query_returns_indexed_private_target \
  tests.integration.relevance.runtime.test_selected_retrieval.SQLiteSelectedRetrievalTests.test_selected_query_view_is_readonly_scoped_and_excludes_model_dispatch

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest \
  tests.integration.relevance.storage.test_provider_state.SQLiteRecordProviderStateTests \
  tests.integration.relevance.runtime.test_selected_record_retrieval.SQLiteSelectedRecordRetrievalTests.test_multiple_record_facets_keep_distinct_vectors_and_a_valid_record_claim \
  tests.integration.relevance.runtime.test_selected_retrieval.SQLiteSelectedRetrievalTests.test_large_source_catalog_reuses_parsing_during_real_retrieval

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest \
  tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_kernel_does_not_import_concrete_layers \
  tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_data_layer_does_not_import_app_bootstrap_or_surfaces
```

The first SQLite and PostgreSQL runs each executed the eight then-existing real
workflow cases: create/retrieve, replacement/tombstone, foreign owner, forged
ownership projection, wrong history, ownership loss before model dispatch and
before result release, and receipt recovery without re-embedding. SQLite passed
in **30.799 seconds**; PostgreSQL passed in **210.566 seconds**. Logs are
`/private/tmp/brane-record-workflow-sqlite.log` and
`/private/tmp/brane-record-workflow-postgresql.log`.

Oracle's real record workflow passed in **36.930 seconds** using disposable
owner/runtime users and the normal runtime reader
(`/private/tmp/brane-record-workflow-oracle.log`). MySQL passed in
**32.398 seconds** on the isolated TLS-only 8.4 fixture with 2 GiB
(`/private/tmp/brane-record-workflow-mysql-2g.log`). The preceding 1-GiB attempts
timed out during retrieval and lost listener/cleanup responsiveness. An observed
run reached **1,016 MiB / 1 GiB**, with `Running=true` and `OOMKilled=false`.
Giving the disposable server 2 GiB resolved this run without changing application
timeouts or SQL. This supports fixture memory pressure, not a universal minimum
memory requirement. Failure and resource evidence remain in
`/private/tmp/brane-record-workflow-mysql-observed.log` and
`/private/tmp/brane-record-mysql-resource-observation.txt`. Both runners removed
their own disposable containers; no development database was used.

The read-view, publication and existing message regressions passed **14 cases in
25.818 seconds** (`/private/tmp/brane-record-query-boundaries.log`). Two additional
record-publication cases passed: vectors/receipt/progress commit together, and a
valid but unsealed facet poisons and rolls back the entire callback. Their first
run accompanied an incorrect new multi-facet HTTP expectation, retained in
`/private/tmp/brane-record-facet-publication.log`. After correcting that
expectation to the existing one-result-per-record contract, the multi-facet
workflow passed in **4.653 seconds**
(`/private/tmp/brane-record-multifacet-retrieval.log`). The existing 65-extra-plugin
catalog case passed in **5.348 seconds**, retaining zero manifest reparses on a
warm query (`/private/tmp/brane-record-query-catalog-regression.log`). The two
import-boundary checks passed in **1.147 seconds**
(`/private/tmp/brane-record-workflow-import-boundaries.log`).

From the plugin's `relevance.local_vector` directory:

```sh
PYTHONPATH="/Users/ivansivak/.codex/worktrees/unified-instance-storage/branespace:$PWD:$PWD/tests" \
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest \
  tests.test_hybrid_relevance.RecordProjectionReadTests \
  tests.test_hybrid_relevance.NativeLexicalCacheTests
```

These **six checks passed in 0.017 seconds**, covering filtered-facet pagination,
distinct facet evidence, unknown facets, bounded reads and the existing lexical
cache rules (`/private/tmp/brane-record-plugin-scoped.log`). A broader attempt at
that module exposed its older private-SQLite fixture: `WorkerContext` has no
`projection_storage`. The exact legacy case still fails and is not counted as
passing (`/private/tmp/brane-record-plugin-legacy-harness.log`). Porting that
fixture to selected storage remains part of integration work; no compatibility
facade was added to production.

SQL Server has a guarded real-workflow fixture but was not executed. Record ANN,
image facets, full plugin lifecycle/retirement, Memory, fresh-instance integration
and release qualification are not established by these checks. This checkpoint
does not cut over or restart the development home.

The affected-scope structure check found eight clean directory scopes and one
existing violation in the plugin test directory: the unchanged
`tests/test_projection_lifecycle.py` has 2,180 physical lines. That file still
belongs to the old fixture migration work; no exception or relaxed policy was
created. Changed files remain below 1,000 lines and affected directories at or
below 15 entries. The report is
`/private/tmp/brane-record-workflow-structure.json`; it is not a clean whole-plugin
structure result. Final review covered captured source/facet membership, atomic
publication, inherited generation copying, current ownership, result lineage,
read-view poisoning/lifetime and source replacement. Ruff check/format, AST parsing
and diff-whitespace checks passed for the 12 changed/new Core Python files and
three changed plugin Python files. No source release version or dependency pin
was changed.

## Outstanding before dev cutover

The canonical text-message maintenance and query paths now use selected storage.
Ordinary plugin activation still needs removal of its private schema records.
Operator retirement and other facets must also move to selected storage. Canonical
record text facets now use selected storage through the real maintenance and
retrieval path, with the evidence and limits above. The [native provisioning checkpoint](native-vector-space-provisioning.md)
now connects Oracle's admitted operator port, inert capability discovery, the
provider's distinct native-IVF recipe, the actual worker, and scoped nomination
and exact hydration through HTTP retrieval. The regular Conversations source is
accepted for a text-only model. Disposable checks cover lost DDL acknowledgement,
incremental vector reuse, an existing published generation during replacement
preparation, and refusal of a missing native index.

Native queries now separate lexical metadata from dense-vector reads. A cold
query derives full-corpus lexical statistics from hashed counts and identities;
a current cache hit skips that corpus read, and dense values are hydrated only
for focus and ranking candidates. Cache reuse still requires fresh history,
generation, source-revision/count and authority checks. The sealed 4,096-source-item
admission limit remains, conservatively counting declared source facets. Cold
lexical construction beyond that bound is unfinished; no large-corpus performance
claim is established.
PostgreSQL/MySQL evidence above covers bounded exact text retrieval, not their
native ANN profiles. Managed native provisioning is not connected.

Memory's proposition/version/vector/forget state, skill operation ledgers and
remaining relational normalization in the audit are unfinished. SQL Server native
execution, complete fresh-instance integration,
coordinated deletion/rebuild and current-version recovery remain required.
Native recovery profiles are intentionally not repinned during R&D. No old-home
import, compatibility shim, dev reset, Core restart, public deployment or release
qualification is part of this checkpoint.
