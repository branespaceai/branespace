# Native vector space provisioning

Status: owner approved on 2026-10-17; supporting R&D design, not architecture authority.

Governing decisions: [ADR-175](../../adr/decisions/substrate/ADR-175-startup-selected-core-storage-adapters.md)
and [ADR-161](../../adr/decisions/relevance/ADR-161-durable-relevance-projection-maintenance-authority-boundary.md).

## User outcome

Selecting an embedding model configures its dimensions before its vectors are
written. Branespace prepares compatible native vector storage and search indexes
in the instance's selected database. The user does not write DDL or perform a
separate manual schema migration for every new model. Existing searches continue
against their promoted generation while a replacement is prepared.

The same-database correction is already authorized. This design concerns the
additional authority needed for automatic, bounded physical index provisioning
while Core is running, and the planner's knowledge of storage capabilities.

## Approved bounded amendment

ADR-175 separates runtime DML credentials from operator DDL credentials and
excludes ordinary runtime work during general schema maintenance. The amendment
preserves that rule and adds one narrower operation for preparing or
retiring adapter-owned derived vector objects while unrelated runtime work
continues. It must not alter canonical application tables, grant ordinary runtime
DDL privileges or expose operator credentials to feature plugins.

The selected trusted storage adapter performs the operation through a closed
host-owned maintenance interface using the existing operator credential reference.
It receives a verified instance/history, exact embedding-space descriptor,
owner/generation scope and admitted native index specification. Identifiers come
from the adapter, never SQL or object names supplied by a feature plugin.
An explicitly configured embedding/indexing workflow authorizes preparation for
that exact configuration; read-only queries, plugin discovery and ordinary
activation cannot provision schema objects or start embedding work.

Provisioning has durable intent and inspectable progress in the existing Job/event
system, with normalized adapter-owned state in the selected database. It is not
a new scheduler or separate ledger file. Only one maintenance owner may prepare
an exact object set. DDL runs outside content publication transactions because
some engines commit DDL implicitly. An interrupted or timed-out attempt is
reconciled against exact catalog definitions and retained intent before another
attempt. Object-name existence or lease expiry alone does not prove success,
absence or permission to replay.

An index specification includes dimensions, representation, distance metric and
the engine's supported search algorithm/version. A provider keeps ownership of
its ranking recipe and final exact reranking. ADR-161's pure planner may receive
a bounded, host-validated description of supported storage/index capabilities;
it receives no database handle, DDL callback or credentials. The chosen index
semantics are sealed into the existing ranking descriptor. Switching from HNSW
to IVF, changing precision or changing model dimensions is never an invisible
fallback behind an unchanged descriptor.

## Physical representation and referential integrity

The adapter can use a native variable-width column with an index restricted to
one exact space, or a native fixed-width child table provisioned after the
descriptor is known. All source/version/space/generation metadata, vectors,
indexes, tombstones and receipts remain in the same selected database. Native
foreign keys bind vector rows to the normalized source and generation records.
Extension-managed index structures are derived projections of those rows and
must follow tested publication, deletion and recovery semantics.

Equal dimensions alone do not identify a space. Provider/model/revision,
preprocessing, normalization and metric matter too. The layout must isolate
incompatible models and retain the owner/privacy/generation scope required by
the query contract. It must not mix old and new generations or rely on an
unbounded application scan to repair inadequate index filtering.

New storage is prepared before publication. Data and receipt publication retain
their existing atomic writer; model calls retain separate effect custody. A new
index becomes query-eligible only through the existing generation promotion
rules. Old usable generations stay available until their replacement is ready.
Retirement waits for query/writer custody to be released and cannot erase
unresolved model-effect or operation history.

## Compatibility and visible failure

Setup checks the database version/edition, admitted extension, dimension range,
metric, index-build prerequisites and available resource configuration. An
unsupported pairing is explained before indexing starts. It does not create a
private SQLite database, truncate vectors or silently reduce precision.

Small-corpus exact search remains possible only where the provider's declared
recipe explicitly supports it. It must not be advertised as native ANN, and
cannot become an unbounded fallback when an ANN index is unavailable.

This approval does not select or admit a SQLite extension, approve a preview
database feature, change database licensing, allocate Oracle instance memory or
qualify every database/model pairing. Those engine profiles require concrete
implementation and evidence. The initial empirical Oracle test uses IVF; it
does not authorize silently replacing the current provider's HNSW recipe.

## Evidence and tradeoff

The [message-vector R&D record](message-vector-storage-rd.md) distinguishes native
storage from ANN and records current engine constraints. A disposable Oracle
23.26.3 probe has now created three independent IVF indexes at 768, 1,536 and
1,536 dimensions, verified the executed native index plans and checked cascading
source deletion. This demonstrates physical feasibility, not execution under the
approved maintenance boundary or a complete Branespace workflow.

The tradeoff is a small, auditable online DDL operation inside the trusted storage
adapter. Keeping all DDL behind the existing offline maintenance gate would
require stopping instances and performing schema maintenance when users select
new embedding models. Giving the ordinary runtime broad schema privileges would
weaken the established boundary. The approved operation confines authority to
exact adapter-owned vector objects and retains the independent DDL credential.

ADR-175's maintenance exclusion and ADR-161's pure-planner input boundary are
amended in place, with reciprocal metadata, the decision spine, security policy
and focused structural checks. No new numbered ADR or normative companion was
created. The original disposable Oracle layout probe is feasibility evidence;
the implementation checkpoint below is a separate, focused R&D result.

## Oracle preparation checkpoint — 2026-10-17

The closed `NativeVectorLayoutProvisioner` port now has a concrete personal
Oracle implementation. It accepts a captured storage revision and an acquired
maintenance Job with the exact embedding space and admitted index recipe. It
checks canonical identity/history, acquisition and lifecycle before entering or
settling each operation. A different space, history, or HNSW descriptor cannot
be treated as the admitted Oracle IVF recipe.

The implementation prepares one native `VECTOR(n,FLOAT32,DENSE)` child table per
Job. The table's fixed Job constraint and composite foreign key reference the
normalized selected-database message vectors. Preparation records use two
normalized tables: a layout identity keyed by Job, and entered/settled steps
keyed by Job and step. Their foreign keys point to the existing Job coordination
and canonical events. There are no sidecar files or separate databases.

The operator connection holds a shared initialization barrier and an exclusive
exact-Job session lock across DDL commits. General schema maintenance and a
second preparation owner are excluded; ordinary runtime transactions can
continue. Runtime credentials are checked for their restricted privilege profile
and receive only SELECT/INSERT/DELETE on the derived table. Preparation metadata
remains operator-owned and read-only to the runtime.

Each table/grant step commits its intent before executing DDL outside the content
writer. Reopening verifies the exact columns, dimensions, representation,
constraints, source foreign keys, indexes, trigger absence and grants against
the retained event. Oracle's own vector LOB index is matched through its native
catalog relationship, not accepted by a name prefix. A lost acknowledgement is
settled only after matching native facts. An absent object after entered DDL
remains unresolved and is never blindly recreated. Existing objects without
intent, altered dimensions, disabled foreign keys and stale acquisition owners
fail closed.

For the explicit native recipe, message-vector publication requires settled
preparation and copies vectors into the child table in the existing writer and
savepoint. Repeated publication verifies exact float32 bytes. Source deletion
cascades through the source-version, base-vector and child-table foreign keys.
Caught late publication failures roll back the base rows as well as the child
projection; an unprepared publication cannot perform DDL.

This prepares storage, not a completed ANN index. Oracle permits IVF creation on
an empty table; a separate build step can instead use populated vectors for
clustering. See Oracle's [vector index guidelines](https://docs.oracle.com/en/database/oracle/oracle-database/26/vecse/guidelines-using-vector-indexes.html)
and [IVF creation parameters](https://docs.oracle.com/en/database/oracle/oracle-database/26/vecse/inverted-file-flat-index-creation-syntax-and-parameters.html).

### Focused verification

The existing isolated Oracle runner creates temporary owner/runtime principals,
installs fresh schemas, and removes only those fixture users afterward:

```sh
PYTHONPATH="$PWD" /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/branespace-storage-ownership-audit-20261016/run_oracle_content.py \
  tests.integration.relevance.storage.test_oracle_vector_provisioning.OracleVectorProvisioningTests
```

All **13 tests passed in 24.073 seconds** on Oracle 23.26.3. The run covers
768/1,536-dimensional layouts, equal-width model separation, interruption and
catalog reconciliation, restricted privileges, concurrent writers and exclusive
maintenance, stale-owner refusal, publication rollback, native keys, and source
deletion. Evidence: `/private/tmp/brane-oracle-vector-provisioning-4.log`.

The review then found that a partial set of grants without a grant intent could
be mistaken for absence. Catalog inspection now rejects that state instead of
extending it. The new regression and the existing complete/lost-acknowledgement
grant cases all passed (**3 cases, 11.234 seconds**), bringing this checkpoint to
14 distinct native scenarios:

```sh
PYTHONPATH="$PWD" /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/branespace-storage-ownership-audit-20261016/run_oracle_content.py \
  tests.integration.relevance.storage.test_oracle_vector_provisioning.OracleVectorProvisioningTests.test_partial_grants_without_an_entered_grant_step_are_not_adopted \
  tests.integration.relevance.storage.test_oracle_vector_provisioning.OracleVectorProvisioningTests.test_exact_layout_is_reinspectable_and_runtime_has_no_ddl_or_journal_authority \
  tests.integration.relevance.storage.test_oracle_vector_provisioning.OracleVectorProvisioningTests.test_lost_grant_acknowledgement_reconciles_without_repeating_any_ddl
```

Evidence: `/private/tmp/brane-oracle-vector-grant-reconciliation.log`. Optional
test discovery also succeeds without an Oracle fixture and skips native cases;
that discovery check is not native execution evidence.

The existing `OracleMessageVectorTests` contract also passed all **19 cases** in
the preceding combined run. That run exposed two failures in the newly added
publication tests because canonical events freeze nested mappings. The correction
uses the established JSON-value conversion before digesting the retained intent;
the final 13-case run includes both corrected publication cases. Initial failure
evidence remains in `/private/tmp/brane-oracle-vector-publication-1.log`.

Three focused import/port boundary checks passed:

```sh
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest \
  tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_kernel_does_not_import_concrete_layers \
  tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_data_layer_does_not_import_app_bootstrap_or_surfaces \
  tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_core_consumers_receive_ports_instead_of_native_storage -v
```

Evidence: `/private/tmp/brane-native-vector-boundaries.log` (3.982 seconds).
Ruff and Python parsing passed for all 12 changed Python files. The default skill
structure check passed the seven affected directories, recorded in
`/private/tmp/brane-native-vector-structure.json`. All 35 local Markdown links
resolve; nine existing sibling-plugin references use the original projects
directory because this isolated worktree has no sibling plugin checkout.
`git diff --check` passed. These are R&D checks, not release qualification.

## Oracle online index checkpoint — 2026-10-17

`build_message_index` now constructs the admitted cosine/float32 IVF index over
the prepared native layout. It uses eight target neighbor partitions, target
accuracy 95 and parallelism one. The minimum admitted version is 23.26.3 within
Oracle's 23-series profile; that is the version exercised here.
The adapter issues `CREATE VECTOR INDEX ... ONLINE` on its separate operator
connection with a 60-second call timeout. A timeout retains uncertainty; it does
not prove that the database stopped building the index.

The index step shares the existing Job, canonical events, normalized preparation
journal and maintenance locks. It requires verified table/grant completion,
records intent before DDL, then verifies the actual native index before recording
completion. Physical construction returns a distinct receipt and cannot promote
the generation or settle the feature owner's finalization operation. An APPLY
operation blocks construction; an exact FINALIZE operation is allowed.

Catalog reconciliation checks the index type, subtype, table, column, validity,
visibility and parallelism. The owner-scoped
`DBMS_METADATA.GET_DDL('VECTOR_INDEX', ...)` result verifies its metric,
algorithm, accuracy and target partition count. Generic `GET_DDL('INDEX', ...)`
omits those vector settings and is insufficient. Returned DDL is inspected, never
executed. No global catalog grants are added to runtime or production operator
credentials. Actual cluster counts may differ from the requested target and are
not confused with the retained recipe.

The native exercise uses 128 synthetic 768-dimensional vectors published through
the selected storage port, then searches through the ordinary runtime user. Its
executed plan reads the exact IVF centroid partitions. Construction took
0.6533 seconds, query execution/fetch took 0.0057 seconds, and all five nearest
neighbors matched the exact comparison. These small-fixture measurements are
R&D evidence, not a throughput or large-corpus latency guarantee. Removing the
source reference removed the vector from ANN results in the same transaction;
rollback restored it and committed deletion survived reopening.

The writer test proves an independent runtime transaction can commit while the
operator holds index custody and has committed build intent. It does not time
concurrent writes against a long-running native CREATE statement. Oracle's
[online IVF documentation](https://docs.oracle.com/en/database/oracle/oracle-database/26/vecse/online-ivf-indexes.html)
documents that engine behavior. The accepted initial recipe still does not
allocate HNSW memory or silently replace another ranking descriptor.

### Focused verification

The disposable runner additionally grants execution-plan observation to its
temporary operator only, and sets `BRANESPACE_TEST_ORACLE_INSPECT_PLANS=1`.
The runtime keeps its restricted privileges. The exact commands were:

```sh
PYTHONPATH="$PWD" /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/brane-run-oracle-vector-indexes.py \
  tests.integration.relevance.storage.test_oracle_vector_indexes.OracleNativeVectorIndexTests

PYTHONPATH="$PWD" /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/brane-run-oracle-vector-indexes.py \
  tests.integration.relevance.storage.test_oracle_vector_indexes.OracleNativeVectorIndexTests.test_online_index_uses_native_plan_and_survives_reopen_and_source_deletion

PYTHONPATH="$PWD" /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/brane-run-oracle-vector-indexes.py \
  tests.integration.relevance.storage.test_oracle_vector_indexes.OracleNativeVectorIndexTests.test_index_build_accepts_finalize_but_not_apply_and_does_not_promote \
  tests.integration.relevance.storage.test_oracle_vector_provisioning.OracleVectorProvisioningTests

PYTHONPATH="$PWD" /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/brane-run-oracle-vector-indexes.py \
  tests.integration.relevance.storage.test_oracle_vector_indexes.OracleNativeVectorIndexTests.test_index_build_accepts_finalize_but_not_apply_and_does_not_promote
```

Seven index scenarios and the 14 existing preparation/publication scenarios have
passing evidence across these focused runs. This includes lost acknowledgement,
absent-after-entered refusal, changed metric/partition rejection, unopened-layout
refusal, writer availability, native search/deletion and finalization isolation.

The initial six-case index run passed five cases; the plan lookup incorrectly
used the login user as the parsing schema. The runtime deliberately selects its
owner namespace. The corrected test constrains both that schema and the actual
runtime parsing user, then inspects the exact SQL child cursor. It passed in
11.719 seconds. The 15-case regression run passed all 14 preparation cases;
the new finalization test passed its assertions but failed fixture cleanup by
leaving its operation in flight. Explicit test-owner settlement corrected cleanup;
that case passed in 9.937 seconds. Production guards were unchanged for both
fixture corrections. Logs retain the initial failures and the passing reruns:
`/private/tmp/brane-oracle-vector-indexes-1.log`,
`/private/tmp/brane-oracle-vector-index-plan-2.log`,
`/private/tmp/brane-oracle-vector-lifecycle-regression.log` and
`/private/tmp/brane-oracle-vector-finalize-2.log`.

The three import/port checks listed in the preceding checkpoint passed again
in 3.426 seconds (`/private/tmp/brane-vector-index-boundaries.log`). Ruff check,
Ruff format check and Python parsing passed for all eight changed Python files.
The default structure checker passed all five affected directories
(`/private/tmp/brane-vector-index-structure.json`), all three local links in this
document resolve, and `git diff --check` passed. Other database native suites,
whole-product suites and release qualification were not run for this Oracle slice.

### Remaining integration

At this checkpoint, the provisioning port was not composed into normal startup
or the embedding planner. The index exercise used test-owned SQL; the typed
native ANN query interface and its promotion/currentness admission were unfinished.
Dynamic-object backup/restore and retirement, managed namespace custody, and the remaining
database adapters must be integrated and tested first. Existing strict recovery
and general-maintenance catalogs reject these dynamic objects; they cannot
silently omit them from a backup or grant an unrecognized table. No canonical
recovery profile, live development schema, plugin lock or release artifact was
regenerated. The live Semantic Space path still requires its selected-database
cutover and an end-to-end test.

## Typed Oracle query checkpoint — 2026-10-17

`MessageVectorStore.search_native` now accepts a typed request containing the
captured generation, authorization digest, complete embedding space, float32
query and candidate limit. It returns bounded message/content references, with
no provider-independent relevance score. The internal port belongs to the
selected database session; plugins receive neither this session nor SQL access.
The ranking owner still owns candidate ranking, source/grant/freshness validation
and result release. A captured generation is not permission to read its sources.

Oracle requires the exact current promoted generation and READY publication,
the same model space and descriptor, and completed native index construction.
A coherent read snapshot or writer is required. Shared custody of the exact
layout excludes its adapter-owned maintenance while a query is running. The
adapter verifies the actual index recipe, then nominates at most 2,048 references
with native cosine ANN. Source eligibility and exact content identity are joined
before the candidate limit. This path issues no DDL and invokes no model.
The other four adapters explicitly report that they have no admitted native ANN
profile yet; they do not silently scan or open a separate SQLite database.

### Restricted metadata and empty indexes

Oracle does not expose full vector-index parameters through `ALL_INDEXES`.
Its [metadata security model](https://docs.oracle.com/en/database/oracle/oracle-database/26/arpls/DBMS_METADATA.html)
also prevents the ordinary runtime user from retrieving the owner's DDL directly.
The adapter therefore creates one static, read-only, definer-rights view exposing
definitions only for completed, Job-derived native indexes. Its function has no
caller-supplied object name. Runtime receives SELECT on that view; the owner now
also needs CREATE VIEW. Direct general metadata access remains denied, and adding
write authority to the view causes runtime admission to fail.

Recovery inspection fingerprints the view's full definition, definer/read-only
properties and constraint. Oracle represents WITH READ ONLY using an enabled,
not-validated constraint of [type O](https://docs.oracle.com/en/database/oracle/oracle-database/26/refrn/ALL_CONSTRAINTS.html).
Only that exact static view receives this exception. Changed definitions alter
the catalog digest; extra views are refused. This does not admit dynamic ANN
tables to backup/restore, which remains separate unfinished work.

The native exercise found that Oracle 23.26.3 rewrites an empty IVF index's
catalog target to one partition. The immutable recipe now records this empty
case explicitly. Admission accepts it only while the physical layout has no
rows; populated layouts still require the target of eight. Wrong metrics,
missing indexes and one-partition substitutions on populated layouts fail.
An empty promoted generation can consequently return an empty candidate set
without query-time provisioning or a substitute search backend.

### Verification and remaining work

The first typed real-interface case passed in 12.500 seconds, including native
plan inspection, transactional source deletion, rollback and reopen. Its full
storage call took 0.265 seconds for 128 synthetic 768-dimensional vectors. This
small fixture does not establish production latency or recall. The actual plan
contains the exact IVF centroid partitions; a hint alone is not treated as proof
that Oracle selected the native index. Oracle documents the
[vector index hints](https://docs.oracle.com/en/database/oracle/oracle-database/26/vecse/vector-index-hints.html)
used by the adapter.

The first rejection run exposed empty-index normalization and the view's native
constraint. After those corrections, the five edge-case scenarios passed in
23.440 seconds. An earlier archive/reopen run also raised a generic storage error
once, without preserving the driver code. The isolated query, preceding-index
sequence and exact five-case rerun passed. The test helper now preserves native
query-execution error codes; the earlier failure's cause has not been established. Initial
failure evidence remains in `/private/tmp/brane-oracle-typed-query-guards.log`
and `/private/tmp/brane-oracle-typed-query-edge-cases.log`; passing rerun evidence
is in `/private/tmp/brane-oracle-typed-query-edge-cases-2.log`.

The combined focused run exercised 33 scenarios. Twenty-five passed; eight
reported errors during a period of listener refusals (`DPY-6000`/`ORA-12516`),
including failed fixture cleanup. All eight passed in smaller reruns: six
preparation/publication cases in 11.129 seconds, and fresh initialization plus
exact vector/lexical recovery in 33.047 seconds. The two leftover disposable
principals were identified through the fixture administrator's creation audit
and removed after confirming they had no sessions. No product retry or database
limit change was introduced. This gives passing evidence for 33 distinct
scenarios across the focused runs, not a clean combined-run or release claim.

The temporary runner grants CREATE VIEW to its fixture administrator with admin
option, in addition to the existing test grants, and retains only test-user names
for cleanup. The exact combined command was:

```sh
PYTHONPATH="$PWD" /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/brane-run-oracle-vector-query.py \
  tests.integration.relevance.storage.test_native_vector_query.OracleNativeVectorQueryTests \
  tests.integration.relevance.storage.test_native_vector_query.OracleVectorMetadataCatalogTests \
  tests.integration.relevance.storage.test_native_vector_query.UnsupportedNativeVectorQueryTests \
  tests.integration.relevance.storage.test_oracle_vector_indexes.OracleNativeVectorIndexTests \
  tests.integration.relevance.storage.test_oracle_vector_provisioning.OracleVectorProvisioningTests \
  tests.integration.substrate.restore.oracle.test_startup.OracleFreshStartupTests.test_personal_initialization_is_immediately_readable_and_idempotent \
  tests.integration.substrate.restore.oracle.test_vector_archive.OracleVectorArchiveTests.test_exact_vectors_and_lexical_terms_survive_native_replacement
```

The exact rerun commands were:

```sh
PYTHONPATH="$PWD" /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/brane-run-oracle-vector-query.py \
  tests.integration.relevance.storage.test_oracle_vector_provisioning.OracleVectorProvisioningTests.test_late_native_publication_failure_rolls_back_base_rows_even_when_caught \
  tests.integration.relevance.storage.test_oracle_vector_provisioning.OracleVectorProvisioningTests.test_lost_grant_acknowledgement_reconciles_without_repeating_any_ddl \
  tests.integration.relevance.storage.test_oracle_vector_provisioning.OracleVectorProvisioningTests.test_lost_table_acknowledgement_reconciles_catalog_without_repeating_create \
  tests.integration.relevance.storage.test_oracle_vector_provisioning.OracleVectorProvisioningTests.test_partial_grants_without_an_entered_grant_step_are_not_adopted \
  tests.integration.relevance.storage.test_oracle_vector_provisioning.OracleVectorProvisioningTests.test_publication_rollback_native_keys_and_source_deletion_remain_one_transaction \
  tests.integration.relevance.storage.test_oracle_vector_provisioning.OracleVectorProvisioningTests.test_unprepared_native_publication_rolls_back_without_ddl

PYTHONPATH="$PWD" /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/brane-run-oracle-vector-query.py \
  tests.integration.substrate.restore.oracle.test_startup.OracleFreshStartupTests.test_personal_initialization_is_immediately_readable_and_idempotent \
  tests.integration.substrate.restore.oracle.test_vector_archive.OracleVectorArchiveTests.test_exact_vectors_and_lexical_terms_survive_native_replacement
```

Logs are `/private/tmp/brane-vector-query-focused-regression.log`,
`/private/tmp/brane-vector-query-provisioning-rerun.log` and
`/private/tmp/brane-vector-query-recovery-rerun.log`. The current typed-call
measurement in the combined run was 0.1305 seconds. The three import/port
boundary checks listed above passed in 3.487 seconds, recorded in
`/private/tmp/brane-vector-query-boundaries.log`. The shared native population
fixture was moved without changing its Python AST; module discovery now finds
the ten query cases without also importing another test class.
Ruff check, Ruff format check and Python parsing passed for all 20 changed
Python files. The default structure checker passed all 16 affected directories
(`/private/tmp/brane-vector-query-structure.json`), all nine local links in the
two changed documents resolved, and `git diff --check` passed. Whole-product
suites, other engines' native ANN suites and release qualification were not run.

The live Semantic Space consumer still needs its selected-database cutover,
bounded candidate hydration and end-to-end integration. Normal planner/startup
composition, dynamic-object recovery/retirement and the remaining native database
profiles are unfinished. The development home, existing plugin sources, canonical
recovery profiles and release artifacts were not changed.


## Selected adapter capabilities reach the pure planner — 2026-10-17

In R&D, the actual ranking-construction and revalidation paths now receive
bounded native index facts from the selected database's typed message-vector
port. The read uses the mounted runtime's exact storage/history publication;
it cannot select a second database. The public value contains only index
identity/digest, algorithm, representation, metric, normalization and dimension
bounds. It has no connection, SQL, callback, object name or credential field.
At most eight uniquely ordered profiles are admitted. The phase request digest
binds the observation without changing the preceding model-selection identity.

The Oracle adapter reports its existing personal cosine/FLOAT32 IVF recipe only
within the admitted 23-series version range, starting at 23.26.3. Preparation
now applies that same version gate before recording DDL intent, rather than
first discovering the online-build incompatibility after vectors are written.
SQLite, PostgreSQL, MySQL and SQL Server explicitly report no admitted native
ANN profile at this checkpoint. This is a statement about these adapter
implementations, not a claim that those database engines lack vector search.
Inspection opens no operator connection and performs no DDL or model call.
It does not guarantee resources or authority for a later build; the existing
exact Job and catalog checks still govern preparation and search.

Review caught an initially overbroad observation: message-index facts were
being supplied for every source. Composition now supplies them only for the
canonical message authority, corpus, declaring plugin and sole `message.text`
facet. Other source/facet combinations receive no message-index facts. The
regression also proves those other sources do not open the message store.
The ordinary Conversations manifest declares text plus four image facets, so it
correctly receives no text-only native profile. A separate fresh text-only source
fixture proves positive delivery to the real planner. Neither test changes the
shipped source manifest or relaxes the adapter's exact-Job guard.

The Local Vector planner validates the new facts but keeps its currently usable
bounded exact recipe. Presence of an IVF capability cannot silently change that
recipe, remove its 4,096-item bound or authorize model work for an unimplemented
query path. Native nomination, lexical candidate/statistics semantics, automatic
host preparation/finalization and dynamic-object recovery/retirement still need
integration. The live development instance has not been reset or changed.

### Focused checks

Commands ran from the isolated Core checkout with Python 3.14; the plugin tests
ran from the isolated plugin checkout. These are disposable R&D checks.

```sh
BRANESPACE_RELEVANCE_PLUGIN_ROOT=/private/tmp/branespace-unified-plugin-storage-20261017 \
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest \
  tests.integration.relevance.runtime.test_selected_planner.SQLiteSelectedPlannerTests.test_ranking_construction_and_revalidation_receive_selected_storage_capabilities \
  tests.unit.app.services.relevance.test_host_projection_planner_protocol \
  tests.integration.relevance.storage.test_native_capabilities.SQLiteCapabilityTests -v

PYTHONPATH=/Users/ivansivak/.codex/worktrees/unified-instance-storage/branespace:relevance.local_vector:relevance.local_vector/tests \
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest test_planner -v

PYTHONPATH="$PWD" \
BRANESPACE_RELEVANCE_PLUGIN_ROOT=/private/tmp/branespace-unified-plugin-storage-20261017 \
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/brane-run-oracle-read-reuse-observed.py \
  tests.integration.relevance.storage.test_native_capabilities.OracleCapabilityTests \
  tests.integration.relevance.storage.test_native_capabilities.OracleCapabilityPlannerTests \
  tests.integration.relevance.runtime.test_selected_retrieval.OracleSelectedRetrievalTests.test_real_query_returns_indexed_private_target

PYTHONPATH="$PWD" /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/brane-run-oracle-read-reuse-observed.py \
  tests.integration.relevance.storage.test_oracle_vector_provisioning.OracleVectorProvisioningTests.test_unadmitted_version_refuses_before_layout_or_intent \
  tests.integration.relevance.storage.test_oracle_vector_provisioning.OracleVectorProvisioningTests.test_exact_layout_is_reinspectable_and_runtime_has_no_ddl_or_journal_authority

PYTHONPATH="$PWD" \
BRANESPACE_RELEVANCE_PLUGIN_ROOT=/private/tmp/branespace-unified-plugin-storage-20261017 \
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/branespace-storage-ownership-audit-20261016/run_postgresql_content.py \
  tests.integration.relevance.storage.test_native_capabilities.PostgreSQLCapabilityTests \
  tests.integration.relevance.runtime.test_selected_planner.PostgreSQLSelectedPlannerTests.test_ranking_construction_and_revalidation_receive_selected_storage_capabilities

PYTHONPATH="$PWD" /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/run_mysql_generations_2gb.py \
  tests.integration.relevance.storage.test_native_capabilities.MySQLCapabilityTests
```

Results: 17 Core/SQLite checks passed in 2.567 seconds; 14 plugin planner checks
passed in 0.008 seconds; five preliminary Oracle discovery/planner/retrieval cases
passed in 57.677 seconds before the source-scope correction; two Oracle preparation cases passed in 10.195 seconds;
two PostgreSQL cases passed in 9.305 seconds; one MySQL case passed in 4.894 seconds.
The Oracle discovery case checks unchanged schema-object, intent and event counts,
retained runtime privilege restrictions, and refusal to open the operator path.
The preparation refusal produces neither a native table nor DDL intent.
Logs are `/private/tmp/brane-native-capabilities-core-final2.log`,
`/private/tmp/brane-native-capabilities-plugin.log`,
`/private/tmp/brane-native-capabilities-oracle.log`,
`/private/tmp/brane-native-capabilities-prepare.log`,
`/private/tmp/brane-native-capabilities-postgresql.log` and
`/private/tmp/brane-native-capabilities-mysql.log`.
The initial missing-port failure is retained in
`/private/tmp/brane-native-capabilities-before.log`.

After source scoping, both the ordinary mixed-facet refusal and explicit text-only
planner acceptance passed on Oracle in **26.253 seconds**:

```sh
PYTHONPATH="$PWD" \
BRANESPACE_RELEVANCE_PLUGIN_ROOT=/private/tmp/branespace-unified-plugin-storage-20261017 \
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/brane-run-oracle-read-reuse-observed.py \
  tests.integration.relevance.storage.test_native_capabilities.OracleCapabilityPlannerTests
```

Evidence is `/private/tmp/brane-native-capabilities-oracle-scope-final2.log`.
The first rerun exposed the mixed-facet fixture assumption
(`/private/tmp/brane-native-capabilities-oracle-final.log`). A subsequent copy
wrapper failed on recursive directory copying; the corrected fixture uses an
explicit text-only option before normal installation/activation. Its initial
failure remains in `/private/tmp/brane-native-capabilities-oracle-scope-final.log`.
No production admission guard was weakened to make the fixtures pass.

The three existing import/port architecture checks passed in 3.050 seconds
(`/private/tmp/brane-native-capabilities-boundaries.log`). All 16 changed Core
Python files and both plugin Python files passed Ruff check, format check and
AST parsing. The twelve affected Core directory scopes and plugin runtime scope
passed the default structure checker. The plugin test directory still fails
because the unchanged `test_projection_lifecycle.py` has 2,180 physical lines;
that legacy remediation remains open. Reports are
`/private/tmp/brane-native-capabilities-core-structure.json` and
`/private/tmp/brane-native-capabilities-plugin-structure.json`.
SQL Server native execution, complete product suites and release qualification
were not run. No release coordinates or recovery-profile fingerprints were repinned.

## R&D checkpoint: scoped native query access (2026-10-17)

The existing selected-database plugin query view now exposes two closed reads:
`native_candidates(query_f32le, limit)` and `candidate_vectors(candidates)`.
The host supplies the captured promoted generation, exact embedding space and
maintenance authorization digest. The caller supplies neither a database nor an
index, Job, SQL statement, operator credential or provisioning callback.

Native nomination returns at most 2,048 exact message/content references; hydration
returns at most 32 original float32 vectors with lexical term counts, preserving
input order and excluding ineligible sources. Conflicting identities fail. Adapter
results are checked for closed types, cardinality, duplicates, content identity,
vector width and requested ordering before crossing the plugin boundary.
Ranking, lexical weighting, score interpretation and candidate budgets remain
provider responsibilities. In particular, corpus-wide lexical document frequencies
must not become candidate-only statistics when native ranking is connected.

Both methods inherit the callback's selected history, current promotion,
publication readiness, thread, deadline and authorization checks. A caught read
failure still poisons the callback. Retained views, revoked authority and missing
indexes cannot release results. Read failures do not start DDL or fall back to a
scan. The existing bounded exact reader remains unchanged.

The new Oracle fixture exercises real native layout preparation, publication,
index construction, promotion, nomination and hydration using disposable
principals and synthetic messages. Its host authority callbacks are deliberately
controlled test guards; this is not a full production native-ranking HTTP flow.
Seven focused Oracle cases passed: the initial six in **21.045 seconds**, then
adapter-output validation in **9.750 seconds**. They cover a 64-vector corpus,
40 nominations and two hydration batches without calling the full-page reader;
malformed requests and adapter results; wrong content/history; expired and
cross-thread invocation; revocation before release; and a removed native index.

```sh
PYTHONPATH="$PWD" /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/brane-run-oracle-read-reuse-observed.py \
  tests.integration.relevance.storage.test_native_query_context.OracleNativeQueryContextTests

PYTHONPATH="$PWD" /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/brane-run-oracle-read-reuse-observed.py \
  tests.integration.relevance.storage.test_native_query_context.OracleNativeQueryContextTests.test_malformed_adapter_results_are_not_released_to_plugin
```

Logs: `/private/tmp/brane-native-query-context-first.log` and
`/private/tmp/brane-native-query-context-output-validation.log`. The initial
fixture incorrectly omitted the history reader's required `None` argument;
that fixture-only failure is retained in
`/private/tmp/brane-native-query-context-before.log`.

Three real SQLite HTTP/query checks passed in **13.078 seconds**: existing private
message retrieval, callback/model separation, and rejection when an exact-only
generation is incorrectly asked for native nomination. The last case deliberately
catches the read error inside the callback and proves that no HTTP results escape.

```sh
BRANESPACE_RELEVANCE_PLUGIN_ROOT=/private/tmp/branespace-unified-plugin-storage-20261017 \
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest \
  tests.integration.relevance.runtime.test_selected_retrieval.SQLiteSelectedRetrievalTests.test_native_query_of_exact_generation_cannot_fall_back_or_release_partial_results \
  tests.integration.relevance.runtime.test_selected_retrieval.SQLiteSelectedRetrievalTests.test_real_query_returns_indexed_private_target \
  tests.integration.relevance.runtime.test_selected_retrieval.SQLiteSelectedRetrievalTests.test_selected_query_view_is_readonly_scoped_and_excludes_model_dispatch
```

Evidence: `/private/tmp/brane-native-query-context-sqlite.log`. Ruff, formatting,
AST parsing and the four affected source/test directory structure checks passed;
the structural report is `/private/tmp/brane-native-query-context-structure.json`.
This checkpoint adds no native-ranking construction choice and does not compose
operator provisioning into the production worker. The plugin's fresh recipe
continues to use bounded exact retrieval. Native ranking and whole-corpus lexical
facts, standard mixed-facet support, retirement/recovery, other native database
profiles and complete fresh-instance rehearsal remain open. The live dev home,
release pins and qualification state are unchanged.

The two layer-import checks passed in **1.125 seconds**, and the Core consumer
port check passed in **1.992 seconds**:

```sh
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest \
  tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_kernel_does_not_import_concrete_layers \
  tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_data_layer_does_not_import_app_bootstrap_or_surfaces

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest \
  tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_core_consumers_receive_ports_instead_of_native_storage
```

Logs: `/private/tmp/brane-native-query-context-boundaries.log` and
`/private/tmp/brane-native-query-context-port-boundary.log`. PostgreSQL, MySQL and
SQL Server native execution, whole-product suites and release qualification were
not run for this query-view slice.

## R&D checkpoint: automatic Oracle native workflow (2026-10-17)

The approved native path is now composed through the real personal indexing and
HTTP query workflow. `CoreStorageServices` may capture the selected adapter's
`NativeVectorLayoutProvisioner`; the personal Oracle adapter supplies it and the
server passes that port to relevance maintenance. Construction is inert. Other
adapters and compositions without this port retain their existing exact profile.
No plugin receives operator credentials, SQL, a native connection or a DDL callback.

The planner sees supported index facts only when that captured port exists.
The standard Conversations source declares text and four generated-image facets.
Under the existing model-modality selection, its text-only model may prepare a
text layout; image declarations produce tombstones, not native image vectors.
The host and Oracle adapter share the same closed source/facet predicate. Unknown
facets, an image-only set or a different source do not acquire this admission.

Local Vector selects a distinct `relevance.local_vector.hybrid_native_ivf.v1`
recipe that captures the exact advertised index identity. Its original float32
vectors, hybrid score, corpus-wide lexical frequencies and norms remain the same.
Native dense nomination uses the scoped selected-database view and hydrates exact
candidates in batches of 32. Independent lexical candidates join the dense set.
Missing or changed native capability cannot revalidate as the exact recipe; a
missing native index during query neither runs DDL nor switches search methods.

Maintenance prepares the exact per-Job layout before any embedding dispatch or
incremental seed. After catch-up, it builds the admitted native index before
entering the provider's finalization operation. The host checks current authority
around these calls; the adapter retains its exact history/Job/space/currentness,
canonical intent, catalog reconciliation and per-Job exclusion rules. Physical
receipts do not promote generations. DDL failure occurs before provider-operation
admission, preserving the distinction between uncertain schema work and uncertain
model work. A lost acknowledgement reconciles the retained catalog intent on the
next attempt without repeating the completed DDL or model dispatch.

Eight disposable Oracle cases passed with synthetic messages and a deterministic
embedding provider. They use real plugin installation, activation, settings,
grants, maintenance, selected-store native DDL and HTTP retrieval. The model does
not contact an external service. Their common invocation was:

```sh
BRANESPACE_RELEVANCE_PLUGIN_ROOT=/private/tmp/branespace-unified-plugin-storage-20261017 \
PYTHONPATH="$PWD" /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/brane-run-oracle-read-reuse-observed.py <test selectors below>
```

Selectors under
`tests.integration.relevance.runtime.test_selected_retrieval.OracleNativeSelectedRetrievalTests`:

- `test_configured_model_automatically_prepares_publishes_and_queries_native_index`
  passed in **39.755 seconds**. The HTTP query called the native adapter for the
  exact promoted Job; table/grant/index completion records existed, and ordinary
  runtime DDL privileges remained absent. Evidence:
  `/private/tmp/brane-native-flow-first.log`.
- `test_lost_layout_reply_reconciles_without_duplicate_ddl_or_embedding`,
  `test_lost_index_reply_reconciles_without_repeating_embedding` and
  `test_incremental_generation_seeds_native_vectors_and_promotes_replacement`
  passed together in **136.048 seconds**. Lost replies were injected after the
  real CREATE succeeded. The replacement generation seeded existing vectors and
  embedded only the new message. Evidence:
  `/private/tmp/brane-native-flow-transitions-first.log`.
- `test_published_generation_remains_queryable_during_native_rebuild_preparation`
  passed in **59.533 seconds**. An explicit HTTP reindex request created a new
  generation. After its layout preparation, while the replacement remained
  unfinished, HTTP still returned the previous published generation. This is a
  lifecycle availability check, not a concurrent DDL load guarantee. Evidence:
  `/private/tmp/brane-native-flow-availability-first.log`.
- `test_missing_promoted_index_does_not_trigger_ddl_embedding_or_exact_fallback`
  passed alongside the two
  `tests.integration.relevance.storage.test_native_capabilities.OracleCapabilityPlannerTests`
  in **63.491 seconds**. Removing only the fixture's native index produced HTTP
  503 without results, provisioning or another document-embedding dispatch.
  The planner cases prove that no captured operator port means no native facts,
  and the standard five-facet source can receive facts without performing DDL.
  Evidence: `/private/tmp/brane-native-flow-refusal.log`.

The protocol unit module plus two SQLite exact-path checks passed **17 tests in
6.713 seconds**. Their exact selectors were:

```sh
BRANESPACE_RELEVANCE_PLUGIN_ROOT=/private/tmp/branespace-unified-plugin-storage-20261017 \
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest \
  tests.unit.app.services.relevance.test_host_projection_planner_protocol \
  tests.integration.relevance.runtime.test_selected_retrieval.SQLiteSelectedRetrievalTests.test_real_query_returns_indexed_private_target \
  tests.integration.relevance.runtime.test_selected_planner.SQLiteSelectedPlannerTests.test_ranking_construction_and_revalidation_receive_selected_storage_capabilities
```

Evidence: `/private/tmp/brane-native-flow-core-first.log`. After adding the closed
source/facet regression, that unit module and the same three import/port
architecture checks named in the preceding checkpoint passed **19 tests in
3.996 seconds**, recorded in `/private/tmp/brane-native-flow-boundaries.log`.
Plugin planner tests passed **14 in 0.008 seconds** and conversation ranking
passed **6 in 0.027 seconds**; logs are
`/private/tmp/brane-native-flow-plugin-planner.log` and
`/private/tmp/brane-native-flow-ranking.log`. These were selected with unittest
discovery for `test_planner.py` and `test_conversation_ranking.py`, with the
isolated Core, plugin directory and plugin test directory on `PYTHONPATH`.

Ruff check, format check and AST parsing passed for all 15 changed Core Python
files and seven plugin Python files. All eleven affected Core directory scopes
and the plugin runtime scope pass the default structural checker. The unchanged
2,180-line `test_projection_lifecycle.py` still fails the 1,000-line test-directory
limit; no exclusion or exception was added. Reports:
`/private/tmp/brane-native-flow-static.log`,
`/private/tmp/brane-native-flow-core-structure.json` and
`/private/tmp/brane-native-flow-plugin-structure.json`.

The sealed source-item bound remains 4,096, conservatively counting declared
facets. Queries still read that bounded corpus for global lexical statistics;
this is not a large-corpus performance result. Managed native provisioning,
other database native profiles, record/image projections, native retirement and
backup/restore, remaining Memory/relational ownership, and complete fresh-instance
integration remain open. Legacy private-SQL plugin fixtures and the full verifier
still need porting. No live-home reset, migration, restart or activation occurred.
No release pins, plugin version, compatibility lock or qualification artifacts
were changed. Whole-product suites and release qualification were not run.

## R&D checkpoint: lexical reads without a dense corpus scan (2026-10-17)

The native query path no longer reads every dense vector to construct its lexical
index. All five selected-storage adapters now implement a bounded typed
`read_lexical_page` returning exact eligible message/content references and hashed
term counts, without selecting vector bytes or source bodies. Existing database
source/version/generation relationships and coherent-read requirements apply.
The SDK exposes these facts through the same revocable query callback; it does
not expose SQL or another persistence owner.

The host supplies a cache revision derived from the currently admitted store
history, exact promoted generation, canonical message-source revision and current
eligible vector count. The count also catches a content-reference cascade that
removes retained vectors. Published vectors/terms are immutable through the
ordinary writer, which accepts only an active building Job. Archive/restore
advances the source revision even when counts return to their prior values.
Provider runtime, authority binding, projection and target classes partition the
provider cache. Every hit requires a fresh authorized snapshot; permission answers
are never cached. Hydration checks the same revision again before combining facts.

Local Vector constructs lexical frequencies and norms from all eligible indexed
messages. Its native cache retains only bounded immutable identities, hashed term
counts and derived lexical weights. Claims are reconstructed under the fresh
snapshot. Dense vectors are read only for native candidates, independent lexical
candidates, exact conversation focus and explicit positive-feedback targets.
Vectors already hydrated by native nomination are reused within that invocation
rather than fetched again. They do not enter the cross-invocation lexical cache.
The ranking recipe, global IDF corpus, exact cosine and feedback ordering are
unchanged. Pure comparison verifies that deferred hydration preserves candidate
and feedback scores/order and rejects substituted candidate identities.

The native cache has four entries at most, with aggregate retained-input budgets
of 4,096 documents, 262,144 terms and 8 MiB of identity/token bytes. This describes
input bounds rather than Python heap bytes. Cold construction still reads bounded
lexical metadata, and the existing 4,096-source-item admission limit remains.
This removes repeated dense transfer and warm lexical scans; it does not complete
large-corpus lexical retrieval or establish an enterprise-scale latency guarantee.

### Focused evidence

All database tests use disposable fixtures. The real native HTTP check forbids
`read_page`, verifies one initial lexical-page read and no additional lexical-page
read on a fresh second query, returns the expected private target, and dispatches
no additional document embedding. Its first standalone pass took **44.446 seconds**
(`/private/tmp/brane-native-lexical-oracle-runtime.log`). After avoiding duplicate
candidate hydration, three checks passed together in **94.487 seconds**:

```sh
BRANESPACE_RELEVANCE_PLUGIN_ROOT=/private/tmp/branespace-unified-plugin-storage-20261017 \
PYTHONPATH="$PWD" /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/brane-run-oracle-read-reuse-observed.py \
  tests.integration.relevance.runtime.test_selected_retrieval.OracleNativeSelectedRetrievalTests.test_native_queries_reuse_lexical_snapshot_without_whole_corpus_vector_reads \
  tests.integration.relevance.runtime.test_selected_retrieval.OracleNativeSelectedRetrievalTests.test_missing_promoted_index_does_not_trigger_ddl_embedding_or_exact_fallback \
  tests.integration.relevance.storage.test_native_query_context.OracleNativeQueryContextTests.test_bad_lexical_adapter_results_and_counts_poison_snapshot
```

Evidence: `/private/tmp/brane-native-lexical-oracle-final.log`. The missing-index
case first warms the cache, then removes only its disposable native index and
requires HTTP 503 without results. Malformed adapter tuples/order/duplicates and
invalid counts poison the scoped callback even when the provider catches an error.

Using the same runner,
`OracleNativeSelectedRetrievalTests.test_revocation_after_warm_lexical_cache_hit_withholds_results`
passed in **41.051 seconds** (`/private/tmp/brane-native-lexical-revocation.log`).
It proves a warm hit occurred, revokes the actual maintenance grant immediately
after that callback, then requires no HTTP results and no model redispatch.

The first Oracle run also passed
`OracleNativeQueryContextTests.test_lexical_revision_fences_change_back_and_never_materializes_vectors`
and `OracleMessageVectorTests.test_lexical_pages_preserve_exact_sources_without_reading_vectors`.
Those cases cover archive/restore revisions, revocation, ordered pagination,
exact content identity, bounds and coherent-read enforcement. That run's HTTP case
failed because the new module was absent from the declared runtime artifacts;
adding it to both manifest artifact lists corrected normal installation/loading.
Failure evidence is retained in `/private/tmp/brane-native-lexical-oracle-first.log`.
The analogous SQLite first run passed its storage contract but failed that same
loading check (`/private/tmp/brane-native-lexical-sqlite-first.log`). Its corrected
`SQLiteSelectedRetrievalTests.test_real_query_returns_indexed_private_target`
passed in **4.608 seconds** (`/private/tmp/brane-native-lexical-sqlite-runtime.log`).

The shared `test_lexical_pages_preserve_exact_sources_without_reading_vectors`
contract also passed on PostgreSQL in **1.280 seconds** and MySQL in
**5.101 seconds**, using the existing disposable `run_postgresql_content.py` and
`run_mysql_content.py` runners with the corresponding
`tests.integration.relevance.storage.test_message_vectors` class selector.
Logs: `/private/tmp/brane-native-lexical-postgresql.log` and
`/private/tmp/brane-native-lexical-mysql.log`. SQL Server's adapter was implemented
and statically checked; its native execution was not run.

The final critic pass found that an overlapping lexical candidate could replace
an already hydrated native candidate, causing a redundant vector read. Preserving
the native candidate fixed this without changing the candidate set or ranking;
a focused regression verifies the original hydrated object reaches scoring.
Plugin `test_conversation_ranking`, `test_hybrid_relevance.HybridRelevanceTests`,
`HybridCosineMathTests`, `NativeLexicalCacheTests` and `CandidateHydrationTests`
then passed **19 tests in 0.048 seconds** with this command from the isolated
plugin worktree:

```sh
PYTHONPATH="/Users/ivansivak/.codex/worktrees/unified-instance-storage/branespace:$PWD/relevance.local_vector:$PWD/relevance.local_vector/tests" \
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest \
  test_hybrid_relevance.CandidateHydrationTests \
  test_hybrid_relevance.NativeLexicalCacheTests \
  test_conversation_ranking \
  test_hybrid_relevance.HybridRelevanceTests \
  test_hybrid_relevance.HybridCosineMathTests
```

Evidence: `/private/tmp/brane-native-lexical-provider-overlap.log`. The three
previously named import/port architecture checks passed in **3.188 seconds**
(`/private/tmp/brane-native-lexical-boundaries.log`). Ruff, format and AST checks
cover 12 Core and five plugin Python files. All eleven affected Core directory
scopes and the plugin runtime scope pass the default structure checker. The
unchanged 2,180-line legacy lifecycle fixture still violates the test-directory
limit; it is not waived. Current reports use the separate
`/private/tmp/brane-native-lexical-{core,plugin}-structure.json` paths and
`/private/tmp/brane-native-lexical-static.log`. The preceding checkpoint's temporary
structure reports were refreshed from its committed Core/plugin source after the
checker reused those filenames; those reports identify the exact source commits.

No live dev home, runtime activation, schema migration, release coordinate,
compatibility lock or qualification artifact was changed. Whole-product suites,
the legacy private-SQL plugin verifier, SQL Server execution and release
qualification were not run. The remaining storage-ownership correction and
installation/lifecycle objective stay open.


## PostgreSQL native message workflow — 2026-10-17

The [PostgreSQL R&D checkpoint](postgresql-native-vectors-rd.md) now covers the
actual plugin planner, online fixed-width layout/index preparation, atomic
publication and HTTP HNSW retrieval in the selected database. It records the
exact extension/profile requirements, failure checks and remaining limits.
This extends the earlier Oracle implementation; it does not admit release
qualification or complete the other native storage workflows.


## Oracle native recovery checkpoint

The [Oracle recovery R&D record](oracle-native-vector-recovery-rd.md) covers
current-schema archives and closed replacement of native message, initial Memory
and rebuilt Memory generations, including uncertain provisioning. It extends the
earlier static vector-value archive support; release qualification remains separate.


## Explicit selected-database retirement checkpoint

The [retirement R&D record](selected-projection-retirement-rd.md) describes the
restored operator recovery path for frozen indexing generations, immutable
selected-store receipt custody, and tested PostgreSQL HNSW/Oracle IVF row cleanup.
Physical native DDL cleanup and release qualification remain separate.

The [native retirement R&D checkpoint](native-vector-retirement-rd.md) records
operator-only physical cleanup and actual backup/replacement of completed and
unsettled cleanup, followed by explicit operator recovery and startup proof
reconciliation on both engines. Its remaining scope is explicit; these focused
checks establish neither release qualification nor a complete installation rehearsal.
