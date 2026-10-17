# PostgreSQL native message and Memory vectors — R&D checkpoint

Date: 2026-10-17. This is implementation evidence for the approved
[online provisioning design](native-vector-space-provisioning.md), not a new
architecture decision or release qualification. Accepted ADR-175/161 remain the
ownership authority. The development home has not been migrated or activated.

## Implemented workflow

The selected PostgreSQL adapter now implements the existing native message-vector
maintenance port. In a supported personal namespace, the real relevance plugin
captures a distinct HNSW recipe, and Core prepares a fixed-width native table for
the exact embedding generation before model dispatch. Finalization builds its
index before promotion. HTTP retrieval uses that promoted generation through the
same selected-database interface. The plugin receives neither SQL nor credentials.

Native tables have foreign keys to the exact selected-database message vectors;
those in turn reference current message/content versions. Native publication,
base vectors, lexical terms and the existing operation receipt share the content
transaction. Rollback and source deletion affect both representations together.
Original float32 values survive native storage without a precision conversion.
Equal dimensions do not merge different model spaces or generations.

Preparation uses a separate operator connection, a shared barrier against general
schema maintenance and one exclusive owner for the exact native object set.
Canonical entered/settled events and normalized operator-owned receipts preserve
uncertain outcomes. A lost acknowledgement reconciles exact native definitions;
an entered but absent object never authorizes automatic DDL replay. Ordinary
content writes continue during preparation. Runtime credentials cannot execute
DDL or mutate these receipts. Offline grant refresh preserves completed native
grants and does not grant access to an unfinished layout.

## Explicit profile and limits

The R&D profile requires PostgreSQL 17 with pgvector 0.8.7 already installed by
its administrator. Its extension schema and Core schema have the same trusted
owner. The extension schema permits no other role to create objects; the runtime
needs usage of that schema and vector type. Online preparation never installs or
upgrades extensions. Managed namespace preparation is not exposed in this slice.

The message profile uses float32, unit-L2 normalization, cosine and HNSW for
dimensions 1–2,000. Memory also admits its existing unnormalized cosine spaces;
the stored float32 values are unchanged. This matches the documented float32 HNSW limit in
[pgvector](https://github.com/pgvector/pgvector#hnsw). A message-indexing configuration that
cannot represent the selected model is rejected before embedding or DDL. There
is no automatic truncation, half-precision conversion or switch to exact search.

Index construction uses `m=16`, `ef_construction=64`, 64 MiB maintenance memory,
no parallel build workers and a 60-second statement budget. Queries use
`ef_search=64`, strict-order iterative scans, `max_scan_tuples=20000`, a scan-memory
multiplier of one and 4 MiB work memory. pgvector's scan-tuple setting is an
approximate algorithmic work bound, not an exact count or latency guarantee.
Queries may return fewer candidates when native scan limits are reached.

The first SQL form chose a primary-key scan and sort. Removing a redundant Job
predicate alone still allowed a hash join above the native scan. The final query
keeps source eligibility in a correlated filter; its result limit directly drives
an ordered HNSW scan. The adapter verifies that plan before execution and refuses
another access path. Planner/index settings are restored inside the caller's
snapshot. A real `EXPLAIN ANALYZE` with 96 vectors and 75% ineligible sources
confirmed the ordered index scan, five eligible results and the result bound.
This small rehearsal does not establish large-corpus performance.

The plugin retains its existing 4,096 source-item bound for lexical statistics.
Record ANN, managed online provisioning, retirement integration and the remaining
database ANN profiles remain open. The recovery checkpoint below covers native
PostgreSQL database replacement in disposable closed maintenance.
No claim is made that a native vector column alone completes those workflows.

## Focused verification

The disposable runner starts the downloaded image
`pgvector/pgvector:0.8.7-pg17` (digest
`sha256:ac08538c6f8b9904c33c8224c5e5706dbe760aca29db1d096972b4052c22a75d`),
installs its extension into an owner-controlled schema, and creates separate
random Core/runtime roles per test. Credentials remain in memory/a mode-0600
scratch environment file. Its `finally` block removes only its random container.
The configured development database is never selected.

From the isolated Core checkout:

```sh
BRANESPACE_RELEVANCE_PLUGIN_ROOT=/private/tmp/branespace-unified-plugin-storage-20261017 \
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/brane-run-native-postgresql.py \
  tests.integration.relevance.native_vectors.test_postgresql \
  tests.integration.relevance.native_vectors.test_postgresql_plugin \
  tests.integration.relevance.storage.test_native_capabilities.PostgreSQLCapabilityTests \
  tests.integration.relevance.storage.test_message_vectors.PostgreSQLMessageVectorTests.test_exact_bytes_reopen_and_idempotent_publication
```

The group covers dimension/model isolation, exact bytes and foreign keys,
publication rollback, inert discovery, runtime restrictions, extension custody,
concurrent writers, interrupted DDL, grant refresh, executed ANN plans, ordinary
plugin/HTTP retrieval and pre-dispatch rejection of an incompatible model.
All **16 checks passed in 78.669 seconds**.
Evidence: `/private/tmp/brane-pg-native-closeout.log`.
Earlier query-plan failures are retained in `brane-pg-query-plan-before.log` and
`brane-pg-query-plan-direct.log`; the corrected direct-limit plan is recorded in
`brane-pg-query-plan-bounded.log`. All these logs are under `/private/tmp`.

The plugin's planner checks run with the Core worktree and plugin runtime/test
folders on `PYTHONPATH`:

```sh
python -B -m unittest test_planner -v
```

The 15 checks passed, including a distinct HNSW identity, exact revalidation,
algorithm drift and unsupported width. Evidence: `brane-pg-plugin-planner-final.log`.
Two existing Oracle checks passed in 57.279 seconds using temporary test users:

```text
tests.integration.relevance.storage.test_native_vector_query.OracleNativeVectorQueryTests.test_native_candidates_hydrate_exact_vectors_in_same_snapshot
tests.integration.relevance.runtime.test_selected_retrieval.OracleNativeSelectedRetrievalTests.test_configured_model_automatically_prepares_publishes_and_queries_native_index
```

Evidence: `brane-pg-oracle-regressions.log`. The three repository checks for SQL
placement, kernel imports and data-layer imports passed in 7.807 seconds:
`brane-pg-architecture.log`. In total, **36 distinct focused checks passed**.
Ruff, formatting and AST parsing passed for all 19 changed Core Python files and
six changed plugin Python files. The strict structure checker passed ten affected
Core/plugin runtime and test/document directory scopes. Its wider plugin-root and
test-directory scans still report the unchanged metadata/files-at-root layout and
2,180-line `test_projection_lifecycle.py`; neither is waived or hidden. Report:
`/private/tmp/brane-pg-native-structure.json`. Final diff checks passed.

Read-only cleanup verification found none of the five exact Oracle fixture
principals remaining (`/private/tmp/brane-pg-oracle-cleanup.json`). The disposable
PostgreSQL runner completed its container cleanup. Whole-product suites, canonical
release evidence and release qualification were not run. Fresh-schema work introduces no import path for the abandoned private
plugin databases.


## Native Memory workflow

PostgreSQL now implements the existing `MemoryNativeVectorLayoutProvisioner`
port for both first retention and an acquired revectorization Job. The personal
startup factory captures it without opening a connection or reading credentials.
The adapter implementation lives under `postgresql/agents/memory`; the Memory
plugin continues to use only its scoped corpus and generation interfaces.

After a successful first embedding response supplies its exact space, the host
prepares an empty, fixed-width `vector(n)` table and HNSW index before the initial
retention transaction. The parent Observe intent, reserved observation, owner,
binding, space and generation must match. Separate operator-only tables retain
normalized initial and rebuild origins and entered/settled events. Runtime roles
can read these records but cannot modify them or execute DDL.

Both base vectors and the native projection remain in the selected PostgreSQL
database. A composite foreign key binds each native row to the exact Memory
scope, generation, item and revision. Native insertion, proposition retention,
generation publication and the observation receipt share the existing atomic
transaction. Changing an initial generation after preparation cannot silently
omit the native projection. Failed native insertion rolls the retention back.

For model changes, the existing host Job prepares a shadow table before embedding,
publishes each completed batch with its checkpoint, and constructs the index only
after readiness. The old generation stays active until the existing authorized
promotion. A completed index with a lost acknowledgement can be inspected and
settled by a reacquired owner without embedding or constructing it again. An
entered but absent index remains unresolved and cannot promote or be retried.

Recall admits a distinct HNSW profile through the existing typed interface. Its
ordered native scan applies current revision, tombstone, causal-exclusion and
high-water predicates before the result limit. The adapter checks the ordered
HNSW plan and hydrates only the exact nominated revisions, in the same snapshot,
with at most 32 candidates. The plugin still performs exact cosine ranking,
thresholding, deduplication and its eight-result limit. Failure cannot select the
bounded exact-scan recipe. Oracle's existing IVF recipe remains supported.

This slice retains the PostgreSQL 17 / preinstalled pgvector 0.8.7 profile and
1–2,000 float32 dimensions. Memory accepts both `none` and `unit_l2` normalization
because both are existing Memory contract values and cosine HNSW supports their
unchanged values. No extension installation, dimension truncation, precision
conversion, managed provisioning, dynamic restore or retirement is introduced.

### Memory verification commands

The following selected group exercises first retention, actual plugin remount and
recall, model-changing rebuild, source eligibility, interrupted DDL, runtime grants,
foreign keys, rollback and shared PostgreSQL message-vector regressions:

```sh
BRANESPACE_MEMORY_PLUGIN_SOURCE=/private/tmp/branespace-unified-plugin-storage-20261017/memory \
BRANESPACE_RELEVANCE_PLUGIN_ROOT=/private/tmp/branespace-unified-plugin-storage-20261017 \
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/brane-run-native-postgresql.py \
  tests.integration.memory.operations.native_vectors.test_postgresql \
  tests.integration.memory.operations.native_vectors.test_actual_plugin \
  tests.integration.memory.operations.native_vectors.test_rebuild.PostgreSQLNativeMemoryRebuildTests.test_native_rebuild_prepares_before_embedding_indexes_then_promotes \
  tests.integration.memory.operations.native_vectors.test_rebuild.PostgreSQLNativeMemoryRebuildTests.test_lost_index_ack_reconciles_without_reembedding_or_ddl_replay \
  tests.integration.memory.operations.native_vectors.test_rebuild.PostgreSQLNativeMemoryRebuildTests.test_unknown_absent_index_keeps_source_active_and_is_not_retried \
  tests.integration.relevance.native_vectors.test_postgresql \
  tests.integration.relevance.native_vectors.test_postgresql_plugin
```

The plugin strategy checks use Core, `memory` and `memory/tests` on `PYTHONPATH`:

```sh
python -B -m unittest discover -s memory/tests -p test_local_vector_memory_strategy.py -v
```

The existing Oracle real-plugin initial-observation workflow is also rerun with
only temporary test users:

```text
tests.integration.memory.revectorization_execution.test_initial_native_observation.OracleInitialMemoryObservationTests.test_first_retention_prepares_native_index_before_publication_and_recall
```


The final PostgreSQL group passed **29 checks in 136.629 seconds**
(`/private/tmp/brane-pg-memory-closeout.log`). The 17 Memory strategy checks passed
in 0.180 seconds, including both IVF and HNSW nomination and failure handling
(`/private/tmp/brane-pg-memory-strategy.log`). Oracle's actual-plugin scenario
passed in 30.948 seconds (`/private/tmp/brane-pg-memory-oracle-regression.log`).
Read-only verification found none of its three exact temporary principals left
(`/private/tmp/brane-pg-memory-oracle-cleanup.json`). The PostgreSQL runner also
completed cleanup of its own disposable container.

Three architecture checks passed in 7.731 seconds: SQL remains in data adapters,
the kernel does not import concrete layers, and data adapters do not import app,
bootstrap or surfaces (`/private/tmp/brane-pg-memory-architecture.log`). This turn
therefore passed **50 distinct focused checks**. Ruff, formatting and AST parsing
passed for all 24 changed/new Core Python files; strict structure checks passed
for the PostgreSQL adapter and affected test subtrees
(`/private/tmp/brane-pg-memory-structure-closeout.json`). Plugin runtime/test lint
and formatting passed too.

Failure evidence is retained: `brane-pg-memory-plugin-first.log` records the initial
overly narrow reuse of the message normalization requirement. Memory's existing
raw-vector contract is now preserved, with the real plugin scenario passing.
`brane-pg-memory-adversarial.log` records a test's incorrect expectation that an
acknowledged-lost index would remain ready: the existing Job owner can reacquire,
verify it and promote within the same recovery call. The corrected test checks
that no DDL or embedding repeats; a separate absent-index case remains blocked.
These are disposable R&D observations, not canonical release evidence.

Full product suites, complete packaged installation/recovery, remaining database
ANN profiles, public release and release qualification were not run. The live dev
home was neither reset nor activated, and no backward-compatibility path was added.


## Native vector backup and restore checkpoint

This is focused R&D under ADR-175's existing closed recovery boundary. The source
failure is retained in `/private/tmp/brane-pg-vector-backup-baseline.log`: a real
initial Memory observation prepared and retained native vectors successfully, but
the recovery catalog rejected its vector column as an unsupported value type.

The adapter now inspects all three journaled layouts: message generations,
initial Memory generations and Memory rebuild generations. Canonical entered and
settled events are checked against the normalized journal; native columns,
constraints, foreign keys, indexes and grants are inspected against the adapter's
closed templates. Only those verified objects are separated from the fixed
migration profile. Unknown tables, altered definitions, untracked grants and
missing settled effects still prevent capture. Native snapshot fingerprints use
exact float32 bytes, preserving negative zero and subnormal values.

A versioned archive envelope contains a bounded, canonical, inert native-object
manifest followed by the existing PostgreSQL custom archive. This is backup
metadata, not a runtime ledger or another database. The complete envelope remains
bound to the existing authenticated backup digest. Its manifest records actual
object/grant/index presence independently of journal completion, including
entered-but-absent effects. It cannot choose SQL, arbitrary object identifiers,
foreign runtime roles or an unqualified extension. The current pre-release format
requires this envelope; no legacy raw-archive compatibility path was added.

Replacement retains the existing closed namespace and independent application
intent. After entry, it removes only the currently inspected derived tables using
`DROP TABLE` with `RESTRICT`, replaces the native archive, and restores only the
observed SELECT/INSERT/DELETE grants for the exact runtime role. Current derived
objects can therefore be removed even when they were created after the backup.
Each cleanup/grant statement shares the remaining bounded replacement budget.
A failure after entry remains outcome-unknown and closed; it never retries the
replacement. Foreign dependent objects are not cascaded away. Final fingerprint
readback must match before the existing canonical history transition can proceed.

`pg_restore` rebuilds the native HNSW indexes from the captured vector rows and
index definitions. This preserves vector values and the admitted index recipe;
it does not claim byte-identical HNSW graph pages or re-embed any content. Existing
provisioning and model-effect records are restored unchanged, including unresolved
attempts. Capturing/restoring an object does not settle its earlier DDL receipt,
promote a generation, replay a model call or reopen a product session.

### Verification and limits

The already downloaded `pgvector/pgvector:0.8.7-pg17` image supplied PostgreSQL
17.11 tools with the exact suffix `Debian 17.11-1.pgdg12+2`. The fixture explicitly
checks that build and creates temporary catalog/archive profiles for the fresh
schema. Bundled tool admission, qualification profiles and release artifacts were
not changed. The fixture prepares native objects under the existing personal
profile, then enters operator-owned managed maintenance; it does not bypass the
current managed online-provisioning deferral.

The final native group passed **11 tests in 40.004 seconds**:

```sh
BRANESPACE_MEMORY_PLUGIN_SOURCE=/private/tmp/branespace-unified-plugin-storage-20261017/memory \
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/brane-run-native-postgresql.py \
  tests.integration.substrate.restore.native_vectors.test_postgresql.PostgreSQLVectorRecoveryTests \
  tests.integration.memory.operations.native_vectors.test_rebuild.PostgreSQLNativeMemoryRebuildTests.test_promoted_native_rebuild_survives_closed_database_replacement
```

Evidence: `/private/tmp/brane-pg-vector-recovery-closeout.log`. It covers initial
Memory, simultaneous message/Memory spaces, an actual plugin's promoted rebuild,
exact vector bytes, restored tombstones enforced by a real native recall, all
three lost-acknowledgement and entered-but-absent steps, a schema without dynamic
vectors, unknown/missing objects, authenticated held archive bytes, failure after
native removal and a foreign-schema dependency that must survive.

Another **14 checks passed in 0.358 seconds**:

```sh
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest \
  tests.integration.substrate.restore.native_vectors.test_manifest \
  tests.integration.substrate.restore.native.test_native_process \
  tests.integration.substrate.restore.custody.test_backup_archive -v
```

Evidence: `/private/tmp/brane-pg-vector-recovery-boundaries.log`. These exercise
manifest size, truncation, duplicate/noncanonical JSON, exact names/roles/object
sets, finite copy deadlines, existing subprocess credential/cancellation custody
and authenticated outer backup provenance. The new truncation test found a missing
comparison between the declared manifest length and bytes actually read; that
check is now explicit.

Three architecture checks passed in **7.724 seconds**:

```sh
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest \
  tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_sqlite_code_lives_only_in_data_layer \
  tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_kernel_does_not_import_concrete_layers \
  tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_data_layer_does_not_import_app_bootstrap_or_surfaces -v
```

Evidence: `/private/tmp/brane-pg-vector-recovery-architecture.log`. Ruff and format
checks passed for all 12 affected Python files; the strict structure checker
passed for the PostgreSQL adapter and recovery-test subtree without exceptions
(`/private/tmp/brane-pg-vector-recovery-structure.json` and
`/private/tmp/brane-pg-vector-recovery-test-structure.json`).

This checkpoint does not qualify production utilities, large datasets, managed
online provisioning, native object retirement, Oracle's dynamic-vector archive,
or a complete packaged application recovery workflow. The remaining database ANN
profiles and release qualification are still open. No live development home was
reset, migrated, restarted or activated.
