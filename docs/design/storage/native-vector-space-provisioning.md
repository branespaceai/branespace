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

The provisioning port is deliberately not composed into normal startup or the
embedding planner yet. The index exercise uses test-owned SQL; the typed native
ANN query interface and its promotion/currentness admission remain unfinished.
Dynamic-object backup/restore and retirement, managed namespace custody, and the remaining
database adapters must be integrated and tested first. Existing strict recovery
and general-maintenance catalogs reject these dynamic objects; they cannot
silently omit them from a backup or grant an unrecognized table. No canonical
recovery profile, live development schema, plugin lock or release artifact was
regenerated. The live Semantic Space path still requires its selected-database
cutover and an end-to-end test.
