# Selected-database Memory corpus — R&D checkpoint

Date: 2026-10-17. This is implementation evidence, not architecture authority,
live plugin cutover or release qualification. It implements the physical
custody correction already accepted in
[ADR-175](../../adr/decisions/substrate/ADR-175-startup-selected-core-storage-adapters.md)
and its amendment to
[ADR-121](../../adr/decisions/memory/ADR-121-plugin-owned-memory-observation-recall-private-corpus-and-vector-space-boundary.md).

## Implemented slice

The selected conversation-storage session now supplies a typed
[MemoryCorpusStore](../../../branespace/kernel/ports/memory/corpus.py). SQLite,
PostgreSQL, Oracle, MySQL and SQL Server have native implementations. This first
slice reserves observations, records declined or retained results, atomically
publishes initial generation/text/revision/vector facts, and reads bounded
snapshot pages. The owner is the exact plugin and logical Memory scope.

The interface exists because the selected storage adapter must enforce actual
same-database relationships without exposing SQL to the feature plugin. It does
not select propositions, call a model, choose an embedding target, rank recall
results, grant access or decide when to promote a revectorization. Those remain with their
existing plugin and application owners. Logical Memory privacy remains intact;
this does not create a new Core-canonical Memory graph.

All writes require the caller's active selected transaction. A savepoint keeps
generation establishment, text, vectors and the retention receipt atomic even
if the caller catches a known failure. A per-owner row lock and exact generation
precondition reject stale writes. Native transaction failures retain the existing
transaction manager's classification; this store performs no automatic retry.
Model calls do not occur in this participant or inside its transaction.

Reads require a coherent selected snapshot. Keyset pages carry an explicit
mutation high-water mark and causal exclusion, return at most 32 candidates, and
confirm the current generation. Initial retention remains bounded to eight
propositions, 8,192 characters each and 8,192 float32 dimensions. The plugin's
existing recall scan/ranking bound is not changed by this storage port.

## Relational model

| Relation | Fact and native references |
| --- | --- |
| `memory_corpus_scopes` | Exact plugin/scope ownership, with a unique natural key and an internal digest key for bounded foreign keys. |
| `memory_corpus_observations` | Observation identity, operation binding, causal exclusion and reserved/retained/declined disposition. |
| `memory_corpus_generations` | Immutable generation pin, exact embedding descriptor and desired-settings revision; references either the establishing observation or the rebuild Job, with an exclusive-origin check. |
| `memory_corpus_active` | One current generation pointer per owner, referencing that owner's generation. |
| `memory_corpus_retentions` | Observation result: generation, expected proposition count and mutation order. References both the observation and generation. |
| `memory_corpus_revisions` | Versioned proposition text with a unique observation ordinal and a foreign key to its retention result. |
| `memory_corpus_items` | Current revision pointer with an exact same-owner revision foreign key. |
| `memory_corpus_vectors` | Exact generation/revision vector with foreign keys to both records. |
| `memory_corpus_forget_actions` | Immutable exact-action receipts, scoped to one plugin and requested owner/item/revision. Stable missing/conflict outcomes do not invent a retained item. |
| `memory_corpus_tombstones` | Logical removal, referencing both the exact source revision and its matching successful forget receipt. |
| `memory_corpus_rebuilds` | Existing Job-owned shadow-generation lifecycle, bounded checkpoint and promotion marker. References the Job, same-owner source, exact Job-owned target and checkpoint item. |
| `memory_corpus_write_fences` | The existing rebuild interlock, referencing the selected-store Job and exact corpus owner. This is not a new Job lifecycle. |

The existing normalized `relevance_vector_spaces` relation retains the embedding
descriptor once; Memory generations reference it rather than copying its model,
dimension and preprocessing columns. Text is a database value. No proposition,
receipt or vector file is created. Physical attachment/artifact storage is
unaffected.

Oracle stores these vectors as `VECTOR(*, FLOAT32)`. The other implementations
currently preserve exact float32 bytes in their selected database. Native insert
constraints enforce descriptor dimensions; the typed writer also rejects
non-finite, zero and incorrectly normalized values. Generation, retention,
revision and vector facts have native update guards. Receipt reads reject a
missing vector rather than returning a smaller successful batch. These checks
are persistence guarantees, not a claim of native ANN or plugin readiness.

The PostgreSQL migrations now have a cohesive Memory directory. Moving its three
existing Memory scripts changes neither their versions, names nor checksums.
The new migration and all new native tables participate in the usual schema
inventory, runtime grants and native mutation tracking where applicable.

## Focused verification

The shared contract is
[`test_selected_corpus.py`](../../../tests/integration/memory/provider_database/test_selected_corpus.py).
Its checks exercise real selected sessions and native relations, not mocked SQL:

- committed Unicode proposition text, exact vector bytes and receipts after reopening;
- decline and identical replay, conflicting operation binding and retained facts;
- rollback after text/vector insertion, before successful publication;
- plugin/scope isolation even when operation and item IDs are identical;
- keyset paging, causal exclusion and a stable high-water bound;
- stale generation and expired transaction rejection;
- orphan revision/vector and wrong-dimension rejection by the actual database;
- refusal of a partial receipt after a deliberately removed test vector;
- 3-, 768-, 1,536- and 8,192-dimensional spaces in the same database, without runtime DDL.

Commands use the project Python 3.14 interpreter and this isolated Core worktree:

```sh
python -B -m unittest tests.integration.memory.provider_database.test_selected_corpus.SQLiteMemoryCorpusTests -v
python -B /private/tmp/branespace-storage-ownership-audit-20261016/run_postgresql_content.py tests.integration.memory.provider_database.test_selected_corpus.PostgreSQLMemoryCorpusTests
PYTHONPATH="$PWD" python -B /private/tmp/brane-run-oracle-record-vectors.py tests.integration.memory.provider_database.test_selected_corpus.OracleMemoryCorpusTests
PYTHONPATH="$PWD" python -B /private/tmp/brane-run-mysql-record-2g.py tests.integration.memory.provider_database.test_selected_corpus.MySQLMemoryCorpusTests
```

The first ten cases passed on each of SQLite, PostgreSQL, Oracle and MySQL.
The mixed-dimension case also passed separately through those same runners:
11 distinct cases on each of the four databases, 44 contract checks in total. Logs are `/private/tmp/brane-memory-corpus-{sqlite,postgresql,oracle,mysql}.log`
and `/private/tmp/brane-memory-dimensions-{boundaries,postgresql,oracle,mysql}.log`.
The latter SQLite run also covers the kernel and data-layer import boundaries.
The native runners create and remove only their disposable containers or users.
The MySQL fixture uses the previously established 2 GiB test allocation.
SQL Server has source/schema coverage here but no native execution evidence.

Final review replaced per-item native inserts with bounded driver batches. The
Oracle batch initially failed because its driver requires a list of parameter
rows; converting the bounded tuple to that documented input shape corrected it.
The original failure is retained in `/private/tmp/brane-memory-batches-oracle.log`.
Publication with maximum-length Unicode text, post-insert rollback and mixed
dimensions then passed again on Oracle and MySQL (three focused cases each).
Their final logs are `/private/tmp/brane-memory-batches-oracle-fixed.log` and
`/private/tmp/brane-memory-batches-mysql.log`.

The two import-boundary checks passed. Ruff check/format and AST parsing covered
all 23 changed/new Python files. All 23 affected source/schema directory scopes
passed the strict structure checker without exceptions; the report is
`/private/tmp/brane-memory-corpus-structure.json`. Source review covered owner
isolation, exact receipt cardinality, active transaction/snapshot custody,
foreign keys, native dimensions and bounded parameterized writes. This evidence
does not cover a plugin runtime cutover or native SQL Server behavior.

## Scoped plugin rehearsal

The scoped R&D slice exposes a public
[`MemoryCorpusContext`](../../../branespace/plugin_api/memory/corpus_v1.py), composed by
[`SelectedMemoryCorpusController`](../../../branespace/app/services/memory/provider_databases/corpus_controller.py).
The host captures the exact provider plugin, logical scope, observation binding,
causal exclusion, generation and operation purpose. The plugin view has no owner
argument, database path, SQL method, native connection or DDL. A pin-only view
cannot read propositions; recall cannot reserve or retain observations. Observation
reads are restricted to the captured observation and reject conflicting bindings.

One worker-thread selected session remains open for an operation. Each callback
gets a short transaction/snapshot; no transaction remains open across a model
call. Views expire on callback return, reject other threads and nested use, and
cannot escape through deferred coroutine/generator results. The first read fixes
the recall mutation high-water mark. New retention during query embedding appears
only in a subsequent recall operation. This is a visibility bound, not a cache of
permission answers or a permanently open transaction.

Composition must supply the current authority/history check. The controller checks
it around callbacks and result release, sanitizes failures and revokes access on
denial. The existing application outcome DTOs distinguish acknowledged commit,
proven rollback and unknown outcome. A lost commit acknowledgement is not retried;
a post-commit denial cannot rewrite a known commit as rollback. Interrupting an
in-flight callback freezes conservative unknown evidence and fences further use;
this does not claim native driver interruption or in-process plugin containment.

The plugin's `memory_runtime/selected_corpus.py` implements structured retention,
first generation establishment, receipt replay, active-generation pin projection
and bounded cosine recall through that view. Model-space confirmation and replay's
existing embedding call remain plugin behavior. SQL and model credentials are not
part of the new interface. The initial rehearsal did not change registration.
The subsequent runtime integration below switches the isolated plugin source;
no live activation or old-home migration is included.

### Evidence for this slice

[`test_corpus_controller.py`](../../../tests/integration/memory/provider_database/test_corpus_controller.py)
has 12 focused real-SQLite boundary cases. They cover commit/rollback and lost
acknowledgements, authority loss before and after commit, denial sanitization,
proven admission contention, callback expiry, thread/reentrancy restrictions,
read/write separation, stale generations and revocation during a callback.

[`test_selected_plugin.py`](../../../tests/integration/memory/provider_database/test_selected_plugin.py)
executes the actual new plugin module with deterministic synthetic model callbacks
and real selected databases. Five shared cases pass on SQLite, PostgreSQL, Oracle
and MySQL: retained/replayed observation plus pin/recall/causal exclusion; declined
replay without embedding; mismatched model space; scope isolation; and concurrent
retention after recall's snapshot. These are **32 distinct focused checks**, not
full mounted-runtime, grant-ceremony, HTTP, installed-package or release evidence.
SQL Server native execution remains unrun.

Commands use Python 3.14 in this isolated Core worktree. Set
`BRANESPACE_MEMORY_PLUGIN_SOURCE` to the isolated `memory` plugin directory. The
SQLite command is:

```sh
python -B -m unittest tests.integration.memory.provider_database.test_corpus_controller tests.integration.memory.provider_database.test_selected_plugin.SQLiteSelectedPluginTests -v
```

The existing disposable runners listed above ran
`tests.integration.memory.provider_database.test_selected_plugin.PostgreSQLSelectedPluginTests`,
`OracleSelectedPluginTests` and `MySQLSelectedPluginTests` respectively. Each
native runner first passed the initial four cases; the concurrent-retention case
then passed separately under the same class. Logs are
`/private/tmp/brane-memory-facade-{sqlite,postgresql,oracle,mysql}.log`,
`/private/tmp/brane-memory-facade-review-sqlite.log` and
`/private/tmp/brane-memory-snapshot-{postgresql,oracle,mysql}.log`.
The initial SQLite mismatch test failed because its synthetic generation confirmer
used the deliberately wrong response space instead of the captured active space.
Correcting that fixture exposed and verified the intended post-reservation model
mismatch. The original diagnostic is `/private/tmp/brane-memory-facade-first.log`.

Source review found an unsanitized authority error before transaction entry; that
path now revokes access and has an explicit regression. No native adapter or schema
changed in this slice. Native fixtures clean up only their disposable users or
containers; no live dev home or activation was changed. Two focused import-boundary
checks also pass. Ruff, AST parsing, manifest paths and diff/link checks cover the
new code. Three affected Core directory scopes pass the strict structure checker.
The plugin scope has two pre-existing violations: `strategy.py` (1,411 lines)
and `revectorization.py` (1,358 lines); neither was changed or granted an exception.
The new plugin module is 280 lines. The report is
`/private/tmp/brane-memory-facade-structure.json`.

## Mounted runtime integration

The isolated Core branch now supplies the scoped corpus view through existing
Memory admission, current-history checks, operation outcome tracking and profile
lane custody. `MemoryCorpusOperationBinding` captures the exact plugin, logical
scope, operation digest, observation identity, causal exclusion and admitted
generation. Coordinates are checked against the current participant before a
selected database session opens. Active-generation reads use that same selected
provider, including profile and revectorization pin discovery.

The staged plugin's `runtime.py` registers `selected_corpus.py` for observe, recall
and generation resolution. No plugin SQL or concrete storage adapter crosses this
interface. The manager conversion below follows this slice; rebuild entrypoints
still await conversion. This remains **an incomplete plugin cutover**. Failed
selected-store access never falls back to private SQLite.

The mounted runtime exposed a first-generation bug: the new handler confirmed
both an empty generation and its established successor in one callback. Existing
host rules permit one confirmation per callback. The handler now confirms only
the establishment, and the shared native workflow fixture enforces that rule.
The host guard was preserved. Diagnostic:
`/private/tmp/brane-memory-mounted-first.log`.

### Runtime evidence

Seven new SQLite checks cover retention and recall through a mounted runtime,
declined observations, missing permission with no receipt, profile writes and
revocation, substituted plugin/scope/binding rejection without consuming the lane,
and the actual first-party structured-retention handler with host-mediated local
test models. Each removes only its disposable legacy private database before the
operation and checks that it is not recreated. The actual-plugin test copies the
first-party strategy modules into a disposable registered provider; it does not
qualify an installed plugin package.

Five shared SQLite plugin workflow cases and eight active-generation custody
cases also pass. The latter preserve callback failure sanitization, one-shot
reads, deferred-result rejection, authority/lifecycle revalidation and frozen
outcome checks. The corrected retention/replay/pin/recall/causal-exclusion case
passes again on PostgreSQL, Oracle and MySQL. This is **23 focused behavior checks**
for this integration, plus two import-boundary checks. Full mounted-runtime
execution on remote engines and native SQL Server execution remain unrun.

Commands (Python 3.14, isolated Core worktree; set
`BRANESPACE_MEMORY_PLUGIN_SOURCE` to the isolated `memory` source):

```sh
python -B -m unittest tests.integration.memory.provider_database.test_selected_runtime tests.integration.memory.provider_database.test_selected_profile tests.integration.memory.provider_database.test_selected_actual_plugin tests.integration.memory.provider_database.test_selected_plugin.SQLiteSelectedPluginTests -v
python -B -m unittest tests.integration.memory.active_generation.test_memory_active_generation_pin_database_custody -v
python -B -m unittest tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_kernel_does_not_import_concrete_layers tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_data_layer_does_not_import_app_bootstrap_or_surfaces -v
```

The existing native runners each ran
`tests.integration.memory.provider_database.test_selected_plugin.<Engine>SelectedPluginTests.test_retention_replay_pin_recall_and_causal_exclusion`,
with `<Engine>` set to `PostgreSQL`, `Oracle` and `MySQL`. Logs:
`/private/tmp/brane-memory-runtime-focused.log` (initial ten cases),
`/private/tmp/brane-memory-runtime-denials.log` (two added denial cases),
`/private/tmp/brane-memory-actual-custody-fixed.log` (eight custody cases and the
actual-plugin case), `/private/tmp/brane-memory-runtime-boundaries.log` (the eight
custody cases plus two import boundaries), and
`/private/tmp/brane-memory-generation-{postgresql,oracle,mysql}.log`.

Ruff checks/formatting, AST parsing and diff checks pass on all changed Python
sources. Seven affected Core directory scopes pass the strict structure checker.
The plugin runtime still has the same two pre-existing size violations in
`strategy.py` and `revectorization.py`; neither was changed or excepted. Report:
`/private/tmp/brane-memory-runtime-structure.json`.

## Manager and logical-forget integration

The selected storage port now includes bounded manager pages, exact forget facts
and receipt publication. The plugin still owns search filtering, cursor encoding,
response bounds and the forget decision. Its manager module contains no SQL.
The public [`MemoryManagerContext`](../../../branespace/plugin_api/memory/management_v1.py)
exposes a callback-lifetime view captured by the host: listing is restricted to
the selected provider plugin, and forgetting is restricted to the exact incoming
action, scope, item and expected revision. It has no SQL or writable owner argument.

Core's existing `MemoryManagerService` supplies that view through the existing
route validation and outcome tracking. Corpus and manager views share transaction
custody; callback expiry, revocation, model/transaction separation and unknown
commit outcomes retain the earlier checks. A failed selected-store operation
cannot reopen private SQLite. The SQL Server adapter has the same methods/schema,
but native SQL Server execution is still unverified.

A successful forget atomically records an immutable action and tombstone. Native
foreign keys tie the tombstone to the exact retained revision and matching
successful receipt. Listing and recall exclude it; observation replay still reads
its original receipt/vector facts. Missing and revision-conflict outcomes are
stable receipts; repeating an action with different coordinates fails. Forget
remains logical removal, not physical history/vector erasure.

The existing rebuild write interlock now has a typed selected-store representation
linked to a real Job. Forget defers while it is `building` or `ready`, without a
stable forget receipt. `ready` blocks new retained content; completed receipt
replay and decline remain allowed, matching the previous plugin behavior.
The interlock transitions and forget/retention publication serialize on the exact
scope row. The future rebuilt-generation lifecycle must use these ports before
activation; manager plugins cannot acquire or release this interlock.

These changes amend only the unpublished fresh R&D schema baselines. No old-home
migration or maintenance/admission against the dev database was performed.

### Manager evidence

Seven shared selected-store scenarios pass on SQLite, PostgreSQL, Oracle and
MySQL: bounded plugin-scoped paging; exact forget/replay and recall exclusion;
stable negative outcomes; caught-error rollback; tombstone reference integrity;
Job-linked rebuild interlocks; and immutable forget history. Three mounted SQLite
checks execute the actual first-party manager: query/search/forget/replay without
the private file, deferred forget followed by explicit retry, and purpose/plugin
substitution rejection. The fixture's initial contract-key and registration API
mistakes are preserved in the host diagnostic logs; they required fixture fixes,
not relaxing runtime validation.

The shared controller's 12 checks, three mounted retention/recall checks, actual
structured-retention check, three profile-custody checks and two import-boundary
checks also pass. In total this slice has **50 distinct focused behavior checks
and two import-boundary checks**, not release qualification or a full product suite.

The final SQLite command (Python 3.14; `BRANESPACE_MEMORY_PLUGIN_SOURCE` points to
the paired isolated plugin source) was:

```sh
python -B -m unittest tests.integration.memory.provider_database.test_selected_management.SQLiteMemoryManagementTests tests.integration.memory.manager.test_selected_manager -v
```

The existing native runners ran
`tests.integration.memory.provider_database.test_selected_management.<Engine>MemoryManagementTests`
for `PostgreSQL`, `Oracle` and `MySQL` (the initial six cases). Each then ran
`.test_forget_receipts_and_tombstones_are_immutable` and the refined
`.test_rebuild_fence_links_job_and_blocks_forget_and_ready_retention` separately.
The custody command was:

```sh
python -B -m unittest tests.integration.memory.provider_database.test_corpus_controller tests.integration.memory.provider_database.test_selected_runtime tests.integration.memory.provider_database.test_selected_actual_plugin -v
python -B -m unittest tests.integration.memory.provider_database.test_selected_profile tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_kernel_does_not_import_concrete_layers tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_data_layer_does_not_import_app_bootstrap_or_surfaces -v
```

Logs: `/private/tmp/brane-memory-manager-final-sqlite.log`,
`/private/tmp/brane-memory-management-{postgresql,oracle,mysql}.log`,
`/private/tmp/brane-memory-forget-immutable-{postgresql,oracle,mysql}.log`,
`/private/tmp/brane-memory-manager-ready-replay-{sqlite,postgresql,oracle,mysql}.log`,
`/private/tmp/brane-memory-management-custody.log` and
`/private/tmp/brane-memory-manager-profile-architecture.log`.

Ruff, formatting, AST parsing and diff/link checks pass. All 20 affected Core
source-directory scopes pass the strict structure checker. The plugin runtime
still has the same two unchanged size violations: `strategy.py` (1,411 lines) and
`revectorization.py` (1,358 lines); no exception was added. Structure report:
`/private/tmp/brane-memory-management-structure.json`.

## Job-owned rebuild integration — 2026-10-17

The selected adapter now implements the existing rebuild lifecycle through typed
[`MemoryRebuildRecord`](../../../branespace/kernel/ports/memory/rebuild.py) values
and the scoped
[`rebuild_v1`](../../../branespace/plugin_api/memory/rebuild_v1.py) transaction view.
The plugin still selects its page strategy, validates model output, checkpoints
with the host, and requests promotion or abandonment. It receives no SQL, path,
connection, owner selector or DDL permission. The view captures the exact
reacquired Job and checks its current authorization and acquisition generation in
the selected transaction. Promotion requires the host's existing cutover
reservation; a provider cannot obtain it by calling a transaction method early.
The selected callback also binds a vector commit to the page that it returned.

Initial generations retain their observation reference. Shadow generations use
an exclusive Job origin, and the rebuild's target foreign key includes that Job
and logical owner. The active generation remains unchanged while bounded pages
are built. A short owner lock serializes final coverage checks with retention;
ready state fences new retention, but allows completed receipt replay and decline.
Forget remains deferred during building/ready. Atomic promotion changes the active
pointer and records the promotion watermark before releasing the interlock.
Abandonment preserves the old generation and releases the fence. Native guards
reject identity changes, backward checkpoints, illegal transitions and terminal
receipt rewrites. These are fresh R&D schema amendments, not old-home migrations.

The first-party `revectorization.py` now uses only the scoped interface and model
callbacks. Its former 1,358-line private-SQL implementation is reduced below the
1,000-line limit. The native rehearsal exposed an existing missed runtime
argument: rebuild embedding preflight rediscovered storage from the home instead
of receiving the acquired mount. The context now requires and forwards that
mount, so model admission, grants, events and receipts stay with its captured
selected provider. Plugin-facing views were extracted into the cohesive
[`access.py`](../../../branespace/app/services/memory/revectorizations/provider/access.py)
module to keep the controller under the source-size limit.

### Focused evidence

**87 distinct behavior checks and two import-boundary checks pass:**

- eight shared adapter scenarios on each of SQLite, PostgreSQL, Oracle and MySQL
  (32): reopened checkpoints, old-generation recall, catch-up, write interlocks,
  exact Job/owner/target identity, atomic rollback, tombstone exclusion and native
  origin/transition constraints;
- six actual-plugin SQLite workflows through HTTP admission and the existing Job
  runner: normal promotion, cancellation before work, cancellation after one
  committed batch, process interruption and restart, lost acknowledgement
  reconciliation, and rejection of promotion before host reservation;
- the actual-plugin promotion/reconciliation workflow on each of PostgreSQL,
  Oracle and MySQL (3), including host-mediated synthetic embedding dispatch;
- 20 existing provider-context checks for exact confirmation, grants, revocation,
  unknown outcomes, terminal proof and cancellation;
- 26 selected retention, manager, profile and transaction-custody regressions,
  plus two kernel/data-layer import-boundary checks.

All model handlers use synthetic local test responses. No user content or live
model account is used. The actual-plugin fixture deletes its legacy private
Memory database before admission and verifies it is not recreated. A committed
batch is not embedded again after restart or a lost acknowledgement. Every
native runner removes only its disposable container/schema users.

Commands, from this isolated Core worktree with Python 3.14:

```sh
python -B -m unittest tests.integration.memory.provider_database.test_selected_rebuild.SQLiteMemoryRebuildTests -v
PYTHONPATH="$PWD" python -B /private/tmp/branespace-storage-ownership-audit-20261016/run_postgresql_content.py tests.integration.memory.provider_database.test_selected_rebuild.PostgreSQLMemoryRebuildTests
PYTHONPATH="$PWD" python -B /private/tmp/brane-run-oracle-record-vectors.py tests.integration.memory.provider_database.test_selected_rebuild.OracleMemoryRebuildTests
PYTHONPATH="$PWD" python -B /private/tmp/brane-run-mysql-record-2g.py tests.integration.memory.provider_database.test_selected_rebuild.MySQLMemoryRebuildTests
```

For actual-plugin cases, set
`BRANESPACE_MEMORY_PLUGIN_SOURCE=/private/tmp/branespace-unified-plugin-storage-20261017/memory`.
The SQLite/context command was:

```sh
python -B -m unittest tests.integration.memory.revectorization_execution.test_selected_actual_rebuild.SelectedActualRebuildTests tests.unit.memory.revectorization_lifecycle.test_memory_revectorization_provider_context -v
```

Each native runner then ran
`tests.integration.memory.revectorization_execution.test_selected_actual_rebuild.<Engine>ActualRebuildTests.test_actual_plugin_rebuild_promotes_and_reconciles_without_private_database`.
The focused regression command was:

```sh
python -B -m unittest tests.integration.memory.provider_database.test_selected_rebuild.SQLiteMemoryRebuildTests tests.integration.memory.provider_database.test_selected_management.SQLiteMemoryManagementTests tests.integration.memory.manager.test_selected_manager tests.integration.memory.provider_database.test_corpus_controller tests.integration.memory.provider_database.test_selected_actual_plugin tests.integration.memory.provider_database.test_selected_profile tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_kernel_does_not_import_concrete_layers tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_data_layer_does_not_import_app_bootstrap_or_surfaces -v
```

Evidence: `/private/tmp/brane-memory-rebuild-{postgresql,oracle,mysql}-guarded.log`,
`/private/tmp/brane-memory-rebuild-regression.log`,
`/private/tmp/brane-memory-rebuild-mounted-custody.log`, and
`/private/tmp/brane-memory-rebuild-native-host-{postgresql,oracle,mysql}-mounted.log`.
The initial PostgreSQL schema failure, the plugin's settings-field typo, the
synthetic model-class fixture mismatch and the native dispatch failure are
preserved in the corresponding `*-first.log`, `*-diagnostic.log`, `*-fixed.log`
and initial `*-native-host-<engine>.log` files. Their exact scenarios were fixed
and rerun; no failed evidence was overwritten as success.

Ruff and format checks pass for all 21 changed/new Core Python files and two
plugin Python files; AST parsing and diff checks pass too. Documentation links
resolve against these isolated checkouts, with the audit's historical references
checked against the original neighboring plugin checkout. Both import-boundary
checks and the final process-stop case pass after the context extraction
(`/private/tmp/brane-memory-rebuild-final-boundaries.log`).

All 22 affected Core source-directory scopes pass the strict structure check
(`/private/tmp/brane-memory-rebuild-structure.json`). The unchanged `strategy.py` remains a pre-existing 1,411-line violation; this
change removes the separate revectorization size violation without adding an
exception. Source formatting, Ruff, AST parsing, diff and local link checks are
recorded separately from runtime evidence.

## Current-version Memory recovery — 2026-10-17

The current-schema rehearsal now backs up all twelve Memory relations together
with embedding-space identities and Core Jobs, changes the live disposable
state, then replaces it from the retained archive. It covers promoted, ready,
partially built and abandoned generations, pending/declined/retained observation
receipts, logical tombstones and exact 3-, 4-, 1,536- and 8,192-dimensional vectors.
The synthetic data includes Unicode propositions and signed-zero float32 bytes.

SQLite uses the actual stopped-node snapshot/create/verify/restore service into
an absent home. Its inventory contains one Core database and no plugin database.
PostgreSQL uses actual native `pg_dump`/`pg_restore`; Oracle and MySQL use their
selected adapters' typed logical archives under namespace exclusion. The server
rehearsals publish a new history and reject both newly opened and already-held
handles bound to the departed history. Restored pending observations and Jobs
stay unresolved. Reading the restored data does not embed, settle or replay
anything. A subsequent explicit storage operation resumes the unfinished rebuild
from its exact persisted checkpoint; this is adapter recovery evidence, not an
automatic host Job restart or an installed-plugin recovery qualification.

This uncovered actual capture failures in the new schemas: PostgreSQL's recovery
catalog rejected `BYTEA` and length-constrained `VARCHAR`; its row fingerprint
could not encode bytes. MySQL's catalog/decoder rejected `BLOB` Memory vectors
and `LONGBLOB` record vectors. The adapters now support those native values with
unambiguous, byte-exact fingerprints/encoding. Exact catalog comparison still
rejects unadmitted columns, even when their value type is supported. No canonical
recovery profile, schema, migration checksum or release compatibility pin changed.

As in the earlier Oracle vector archive experiment, each native test freezes the
actual freshly initialized disposable catalog and then applies real comparisons
against that exact catalog. PostgreSQL also freezes the fixture's native archive
object roster. These temporary resources cannot admit production databases.
Qualified catalog and archive profiles must be regenerated once during the later
authorized qualification phase; current R&D source is not a qualified backup tool.

All **ten focused behavior checks** passed: one SQLite snapshot, three binary/type
checks and two native recovery checks each on PostgreSQL, Oracle and MySQL.
The final native pairs completed in 12.584, 47.531 and 28.783 seconds respectively;
the local four completed in 1.300 seconds. The two existing kernel/data-layer
import-boundary checks also passed (`/private/tmp/brane-memory-recovery-boundaries.log`).

Ruff, format and AST checks passed for all nine changed/new Python files; diff
whitespace and all 85 local documentation links passed. The strict structure
checker passed all five affected source-directory scopes without added exclusions or
exceptions (`/private/tmp/brane-memory-recovery-structure.json`). Both disposable
containers were absent after cleanup, and a native Oracle catalog read confirmed
that all five principals created by the final fixture were removed.

The final focused checks are:

```sh
PYTHONPATH="$PWD" /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest tests.integration.memory.revectorization_storage.test_selected_restore.SQLiteMemorySnapshotTests tests.unit.substrate.storage.recovery.test_binary_recovery_values -v
```

The native runners execute
`tests.integration.memory.revectorization_storage.test_selected_restore.<Engine>MemoryRestoreTests`
for PostgreSQL, Oracle and MySQL. Each class checks actual replacement, corrupt
archive rejection before any mutation, departed-history read/write refusal and
rejection of schema drift. SQL Server has the equivalent scenario but has not
been executed. The PostgreSQL runner supplies its disposable container through
`BRANESPACE_TEST_POSTGRES_CONTAINER` for the existing native-tool test transport.

Commands and logs for the native rehearsals:

```sh
PYTHONPATH="$PWD" /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B /private/tmp/brane-memory-recovery-postgresql.py tests.integration.memory.revectorization_storage.test_selected_restore.PostgreSQLMemoryRestoreTests
PYTHONPATH="$PWD" /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B /private/tmp/brane-run-oracle-record-vectors.py tests.integration.memory.revectorization_storage.test_selected_restore.OracleMemoryRestoreTests
PYTHONPATH="$PWD" /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B /private/tmp/brane-run-mysql-record-2g.py tests.integration.memory.revectorization_storage.test_selected_restore.MySQLMemoryRestoreTests
```

Evidence is retained in `/private/tmp/brane-memory-recovery-local-persisted.log`
and `/private/tmp/brane-memory-recovery-<engine>-final.log`. The initial native
capture failures, the complete native type inventory and fixture corrections are
retained separately in the `*-first.log`, `*-types.log`, `*-complete-types.log`
and earlier local logs. No failure was overwritten as success. Database fixture
cleanup is checked separately from the test outcome.

The substantive challenge pass checked the archive's actual replaced contents,
not just a generated manifest. A bad archive digest leaves the exact pre-attempt
native fingerprint unchanged; a post-baseline extra binary column is still
rejected. The test also preserves nonterminal canonical Jobs alongside private
terminal receipts, so the corpus's promotion/abandonment cannot incorrectly
settle the host's recovery state. Binary codec checks distinguish NULL, text,
numbers and bytes and reject malformed/noncanonical encodings.

## Actual activation without a second database

The first-party manifest still declared three private SQLite migrations after
its handlers moved to selected storage. A disposable installation through the
real install, enable and activate commands reproduced a second database being
created. The manifest now declares no feature-owned migrations. Its selected
adapter supplies the schema during instance initialization.

The same rehearsal then exposed an obsolete binding assumption: Memory required
at least one private migration even when its selected-store facade needed none.
The existing binding validator now accepts an exact empty tuple and includes that
absence in the seal. It still validates every declared path/checksum, uniqueness,
release identity, scope, contract and operation custody. Tests reject replacing
the sealed empty tuple with another migration inventory. There is no new SQL
interface and no change to selected storage admission or permission policy.

The replacement actual-plugin fixture copies the complete manifest and every
declared runtime artifact unchanged. Only the separate model/caller fixtures
are synthetic. It no longer deletes a private database before invoking Memory.
Two tests pass on each of SQLite, PostgreSQL, Oracle and MySQL:

- install/enable/activate, retain through structured inference and embedding,
  read the selected-store receipt, stop/remount, recall, query, forget/reconcile,
  and verify exclusion from both manager and recall;
- activate without granting Memory observation permission and verify refusal
  without a retained observation.

Neither case creates a private database at activation or afterward. These are
real mounted plugin lifecycles using deterministic local model providers. They
are not a packaged installation, a whole-process restart, an external model test
or release qualification. SQL Server has the same defined cases but was not run.
The final native pairs took PostgreSQL 22.515 seconds, Oracle 22.756 seconds and
MySQL 31.531 seconds. Oracle's fixture reads its current settings revision because
its two tests share one disposable namespace; it does not bypass revision checks.

The six existing SQLite HTTP/Job rebuild checks now also declare no private
migrations and assert that no sidecar is created. They cover promotion, restart
at the saved checkpoint, cancellation before/after a batch, a lost committed-batch
acknowledgement and premature-promotion rejection. They use the actual rebuilding
handler in a synthetic capability fixture, not the complete first-party manifest.
The 22 binding-domain tests and two import-boundary checks passed alongside those
six and the two actual-plugin SQLite cases: **32 local Core checks** in 17.081
seconds. The two focused plugin manifest/import checks and six server-database
activation cases also passed, for **40 focused checks in this slice**.

Commands (run from Core, with `BRANESPACE_MEMORY_PLUGIN_SOURCE` pointing to the
staged plugin's `memory` directory):

```sh
PYTHONPATH="$PWD" /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest tests.integration.memory.provider_database.test_selected_actual_plugin.SelectedActualPluginTests tests.integration.memory.provider_database.test_memory_provider_database_domain tests.unit.memory.active_generation.test_memory_active_generation_pin_domain tests.unit.memory.revectorization_lifecycle.test_memory_revectorization_active_generation_pin_domain tests.integration.memory.revectorization_execution.test_selected_actual_rebuild.SelectedActualRebuildTests tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_kernel_does_not_import_concrete_layers tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_data_layer_does_not_import_app_bootstrap_or_surfaces -v
PYTHONPATH="$PWD" /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B /private/tmp/brane-memory-recovery-postgresql.py tests.integration.memory.provider_database.test_selected_actual_plugin.PostgreSQLInstalledMemoryTests
PYTHONPATH="$PWD" /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B /private/tmp/brane-run-oracle-record-vectors.py tests.integration.memory.provider_database.test_selected_actual_plugin.OracleInstalledMemoryTests
PYTHONPATH="$PWD" /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B /private/tmp/brane-run-mysql-record-2g.py tests.integration.memory.provider_database.test_selected_actual_plugin.MySQLInstalledMemoryTests
```

The plugin checks are
`test_local_vector_memory_contract.LocalVectorMemoryContractTests.test_manifest_declares_exact_memory_and_model_contracts`
and
`test_local_vector_memory_contract.LocalVectorMemoryContractTests.test_runtime_has_no_core_provider_storage_network_or_hashing_imports`.
Run them with the staged `memory`, `memory/tests` and Core on `PYTHONPATH`.
Logs are `/private/tmp/brane-memory-activation-local-final.log`,
`/private/tmp/brane-memory-activation-postgresql.log`,
`/private/tmp/brane-memory-activation-oracle-final.log` and
`/private/tmp/brane-memory-activation-mysql.log`. The initial reproduced sidecar
is recorded in `/private/tmp/brane-memory-activation-before.log`; sanitized
exception-site and fixture-correction logs are retained separately.

AST, Ruff and formatting checks passed for the seven changed/new Core Python
files and the changed plugin contract test; diff whitespace and all 85 Core
local documentation links passed. The structure checker passed all six affected
Core source/test directory scopes without new exceptions or exclusions
(`/private/tmp/brane-memory-activation-structure.json`). The changed plugin test
is 939 lines; pre-existing oversized legacy files are part of the pending cleanup,
not evidence of a clean whole-plugin structure check. Both disposable containers
were absent afterward, and a native Oracle catalog query confirmed all three
principals from the final fixture were removed.

The challenge pass tested denial after activation and checked the binding seal,
not just the happy path. The selected adapter still owns the relational schema;
plugin migration absence does not authorize model access, SQL, DDL or automatic
replay. Legacy private-SQL test fixtures and unused strategy implementations remain
separate cleanup work, with no claim that the full plugin verifier now passes.

## Private-SQL plugin retirement — 2026-10-17

The paired R&D coordinates are Core `ab044a593` and plugins `5c95ff4`; this
Core follow-up changes documentation only. The plugin's registered handlers
already used the selected database. This slice
removes the unregistered legacy SQL implementation from `strategy.py`, the three
unused private migrations, ordinary-retention compatibility parsing, and the
obsolete SQL fixtures and process probes. The remaining strategy value helpers
preserve their existing validation and ranking semantics. No plugin SQL or driver
imports remain. No old-home importer or alternative storage path is introduced.

The new corpus/rebuild fixtures supply only typed callback facts. They model the
plugin's strategy inputs, not foreign keys, permissions, transactions or durable
recovery. The actual selected adapter and Core tests continue to prove those
boundaries. Plugin checks cover replay identity, content-free decline, exact model
space, generation drift, vector shape/finiteness/normalization, bounded pages,
manager byte limits, exact forget outcomes and host-owned rebuild reconciliation.
The source acceptance module now calls eight current Core scenarios through four
explicit tests: full-manifest activation/retention/recall/forgetting and permission
denial, plus actual-handler rebuild promotion, remount, lost acknowledgement,
cancellation before/after a batch and rejection of early promotion. Rebuild cases
use a synthetic capability fixture; they do not claim full-manifest or fresh-process
installation/recovery coverage.

Run the following from the plugins checkout, with Python 3.14. `CORE` and
`PLUGIN` below mean the isolated Core checkout and its paired `memory` folder;
they are documentation placeholders, not environment variables used by the product:

```sh
PYTHONPATH="$CORE:$PLUGIN:$PLUGIN/tests" python -B -m unittest test_local_vector_memory_strategy -v
PYTHONPATH="$CORE:$PLUGIN:$PLUGIN/tests" python -B -m unittest test_local_vector_memory_revectorization test_local_vector_memory_management -v
PYTHONPATH="$CORE:$PLUGIN:$PLUGIN/tests" python -B -m unittest test_local_vector_memory_contract test_local_vector_memory_structured_retention test_local_vector_memory_verification -v
PYTHONPATH="$CORE:$PLUGIN:$PLUGIN/tests" python -B -m unittest test_local_vector_memory_core_acceptance -v
```

Results: 14 strategy checks, 24 rebuild/manager checks, 22 contract/structured/
verifier checks and four source integration checks all passed, with no skips.
Those are 64 distinct plugin inventory tests; the four integration tests execute
eight Core cases and passed in 17.570 seconds. Logs are
`/private/tmp/brane-memory-cleanup-strategy.log`,
`/private/tmp/brane-memory-cleanup-rebuild-manager.log`,
`/private/tmp/brane-memory-cleanup-final-contracts.log` and
`/private/tmp/brane-memory-cleanup-integration.log`.
The obsolete-fixture failure is preserved in
`/private/tmp/brane-memory-cleanup-before.log`. Native PostgreSQL, Oracle and MySQL
checks were not repeated for this removal of unused code; their earlier evidence
above remains bounded to the commits tested then. SQL Server was not run.

The exact test count is unchanged by coincidence; the verifier inventory test now
also checks discovered test counts, preventing an AST-only count from treating a
nested non-test function as an executable check. Frozen historical evidence and
compatibility coordinates remain unchanged. Full candidate/installed verification
was not run: the parent verifier still requires a standalone `.git` directory at
the Memory folder and rejects managed worktrees, so monorepo adaptation is pending.
Direct source tests are not a substitute for that gate.

Review confirmed that every retained production helper has an identical AST to
its previous definition. Ruff check and formatting pass for all 20 current Python
files under the plugin (frozen history remains excluded by its existing policy).
Both runtime and current test directory scopes pass the strict structure checker
without exceptions; their largest files are 449 and 466 lines respectively.
Reports are `/private/tmp/brane-memory-cleanup-runtime-structure.json` and
`/private/tmp/brane-memory-cleanup-tests-structure.json`. This is not a whole-plugin
structural claim: the unchanged release script remains oversized. Final review
also checked that removed migration files have no current manifest declaration,
that current tests discover the expected inventory, and that permissions, model
calls, generation fences and storage outcomes have not moved into test doubles
in place of their real Core integration coverage.

## Native Oracle Memory layout experiment — 2026-10-17

This is a disposable physical-layout/query probe, not the production Memory
provisioner. The fixture publishes through the selected `MemoryCorpusStore`,
creates native derived objects with a separate temporary operator, and queries
with the restricted runtime principal. It introduces no production API, ordinary
runtime DDL grant, plugin SQL callback or live-home change.

Fixed-width `VECTOR(n,FLOAT32,DENSE)` tables at 768 and 1,536 dimensions can
reference the existing flexible-width Memory vectors through the complete
`(scope_key, generation_pin, memory_id, revision)` foreign key. Equal-width models
use separate layouts; fixed owner/generation constraints reject cross-layout
insertion even when the source foreign key and dimensions are otherwise valid.
The tests also reject missing source revisions and wrong vector dimensions.
Source-vector deletion cascades into the native child table.

The candidate statement joins the current generation, current item revision,
retention/observation records and tombstones before its result bound. It applies
the captured retention high-water mark and causal exclusion in that same query.
The rebuild test uses the actual selected-store begin/page/commit/ready/promote
operations: the shadow layout remains ineligible until promotion, after which
the old generation is ineligible. A rolled-back forget remains visible; a
committed forget is excluded without deleting the vector first.

### Filtered IVF finding

A deliberately filtered fixture has 88 vectors: 64 eligible rows and 24 closer
rows excluded by causal identity, forgetting or the captured high-water mark.
Plain approximate IVF returned zero candidates in the recorded combined run.
The initial hint-only iteration experiment passed alone but later returned zero;
that query is not accepted as reliable. The final probe uses both `IVF_ITERATION`
and explicit `FETCH FIRST :count TO :count ROWS ONLY WITH TARGET ACCURACY 95`.
It returned eight eligible candidates and its executed plan contains the exact
index's `VECTOR INDEX IVF ITERATOR` and centroid partitions. Three additional
runs with fresh layouts also returned eight eligible candidates.

Oracle documents that ordinary IVF can underestimate the required centroid
probes, and [terminable IVF iteration](https://docs.oracle.com/en/database/oracle/oracle-database/26/vecse/terminable-iteration-ivf.html)
can extend the search. Iteration may visit all partitions; this fixture does not
establish a scale bound or a production latency guarantee. The recorded query
was approximately 60 ms on the small local fixture. Native index use is checked
from the executed plan, not inferred from the presence of an index or a hint.

An independent `FETCH EXACT FIRST` query confirms the eligible result count.
Approximate and exact candidate identities need not match, so the test checks
eligibility and cardinality rather than falsely requiring exact recall from ANN.
An earlier equality assertion failed and was corrected accordingly. This exact
query is only a test reference, never an implicit runtime fallback. Any production
Memory ANN recipe must explicitly seal the iterative semantics and retain its
own ranking/reranking policy; the existing message-vector recipe is unchanged.

Oracle also rejected a read snapshot opened immediately after DDL with ORA-01466.
The fixture follows the established adapter readiness rule: retry only a fresh
read snapshot for that code within five seconds. It never replays DDL or content
publication. See Oracle's [ORA-01466 explanation](https://docs.oracle.com/en/error-help/db/ora-01466/).

### Focused evidence and limits

With the existing disposable Oracle runner and local Oracle Free 23.26.3:

```sh
PYTHONPATH="$PWD" /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/brane-run-oracle-record-vectors.py \
  tests.integration.memory.revectorization_storage.test_oracle_native_layout.OracleNativeMemoryLayoutTests
```

All four cases passed in **16.481 seconds**, recorded in
`/private/tmp/brane-memory-native-layout-bounded.log`. Repeating the exact filtered
case three times with fresh layouts passed in **16.602 seconds** in
`/private/tmp/brane-memory-native-layout-repeatability.log`. Initial failures are
retained in `/private/tmp/brane-memory-native-layout-final.log` and
`/private/tmp/brane-memory-native-layout-reproduce.log`. Cleanup verification
checked the 42 exact principals from all 14 experiment records: none remained.
Ruff check/formatting and the strict directory-scoped structure check passed for
`tests/integration/memory/revectorization_storage`, with no exceptions.

The operator's fixture copy is not the production atomic publication path. The
existing production provisioner owns relevance maintenance Jobs and message
references; Memory needs its own verified scope, generation, Job and recipe.
Initial model configuration and rebuild must prepare storage before publication,
then maintain native rows in the existing atomic writer. Exact catalog recovery,
DDL ownership, ready/promotion checks, retirement and complete installed recovery
still require implementation and testing. No first-generation observation,
read-only query or ordinary plugin activation is authorized to perform DDL.

## Selected-store operation entry only — 2026-10-17

Both generic and profile Memory operation openers now require an explicit typed
corpus, manager or rebuild binding. Missing, `None` and foreign binding values are
rejected before a runtime scope opens. The former no-binding branch that sealed
and opened a private SQLite database is removed, along with its SQLite snapshot
translation. The operation boundary now uses the existing provider-independent
corpus error and validates only its application-owned outcome snapshot.

Observe/recall, profile lanes, management and revectorization already supplied
these exact host bindings. Their authority checks, worker-thread session custody,
short transactions, revocation and unknown-outcome handling are preserved. A
selected-store failure cannot choose the legacy database. This removes an old
entry path; it does not add a compatibility adapter or retarget plugin SQL at Core.

The directly affected synthetic entry tests now use typed reserve/receipt/snapshot
operations. They prove that removing an old private file does not recreate it,
replacing or modifying that obsolete file does not control selected-corpus access,
and identical observation IDs remain isolated by plugin/scope in one database.
Source release/currentness, revoked authority, asynchronous callbacks, in-flight
interruption and all transaction outcomes remain covered. Source-hash snapshots
of superseded implementation functions were replaced with behavioral checks for
required typed entry, rather than repinned to new implementation bytes.

The reacquisition fixture now publishes a real source generation through
`MemoryCorpusStore`, reads it through the typed pin view, and arranges replacement
state through selected-store rebuild/promotion operations. Its deliberate
missing-pointer corruption affects only the disposable selected database. The
synthetic plugin declares no private migrations. The tests still verify exact
Job acquisition, settings/artifact/model drift, source/target classification,
child-grant revocation and runtime-stop exclusion before handler invocation.

### Focused verification

From the isolated Core checkout, using Python 3.14:

```sh
python -B -m unittest \
  tests.integration.memory.provider_database.test_memory_provider_database_facet \
  tests.integration.memory.profile_data.provider_runtime.test_memory_profile_provider_database_seam \
  tests.integration.memory.provider_database.test_memory_source_discovery_reuse \
  tests.integration.memory.provider_database.test_corpus_controller \
  tests.integration.memory.provider_database.test_selected_profile \
  tests.integration.memory.provider_database.test_selected_runtime -v
python -B -m unittest tests.integration.memory.revectorization_execution.test_memory_revectorization_reacquisition -v
```

The first group passed **48 cases in 59.412 seconds** in
`/private/tmp/brane-memory-selected-entry-first.log`; the reacquisition module
passed **23 cases in 21.149 seconds** in
`/private/tmp/brane-memory-reacquisition-selected-final.log`.
The two `SelectedActualPluginTests` and six `SelectedActualRebuildTests` also
passed with `BRANESPACE_MEMORY_PLUGIN_SOURCE` pointing to paired plugin commit
`5c95ff4`. Their log, `/private/tmp/brane-memory-selected-entry-integration.log`,
is an initially failing combined run: its 23 legacy reacquisition setups failed
before conversion. Those failures are resolved by the separate final run above;
the eight actual-plugin successes are not presented as a green 31-case run.
Full-manifest installation covers observe/recall/forget and denial; rebuild uses
the actual plugin handler with synthetic contract/model fixtures. It does not
claim full installed-artifact recovery qualification.

The same two actual-plugin cases passed on Oracle Free 23.26.3 in **24.613 seconds**:

```sh
BRANESPACE_MEMORY_PLUGIN_SOURCE=/private/tmp/branespace-unified-plugin-storage-20261017/memory \
  PYTHONPATH="$PWD" /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/brane-run-oracle-record-vectors.py \
  tests.integration.memory.provider_database.test_selected_actual_plugin.OracleInstalledMemoryTests
```

Evidence: `/private/tmp/brane-memory-selected-entry-oracle.log`. All three exact
temporary Oracle principals were removed. No real model or network egress is
used by these Memory fixtures. The three focused kernel/data-layer/consumer import
boundary checks passed in **3.196 seconds**, recorded in
`/private/tmp/brane-memory-selected-entry-boundaries.log`. Ruff, formatting,
Python parsing and strict structural checks passed for all five affected directory
scopes, without exceptions. Initial stale source-API/hash test failures remain in
`/private/tmp/brane-memory-legacy-entry-baseline.log`.

This is focused R&D evidence. PostgreSQL/MySQL and SQL Server were not rerun for
this entry-path change. Unused private-SQL adapter implementations and older
unconverted fixtures still require retirement; no claim is made that the entire
historical Memory suite passes. Native Memory index provisioning and the full
installed backup/restore workflow remain separate outstanding work.

## Remaining before dev activation

The converted runtime, actual activation and plugin SQL retirement now have
focused evidence. The ordinary operation entry is selected-store-only. Unused private-SQL adapter
implementations and remaining historical fixtures still require retirement. The
current-version adapter archive/snapshot checks above
do not replace the full installed-plugin backup/restore rehearsal.
Server-database Job recovery/cancellation workflows beyond the tested promotion
path still need coverage before qualification.

Native Memory ANN layouts/provisioning, SQL Server execution/recovery, qualified
recovery profiles and the complete disposable installed workflow remain unverified.
No live dev home, plugin activation, Core process, compatibility pin or release
artifact was changed. No old-home import or backward-compatibility layer is added.

## Oracle Memory native preparation and atomic mirror (R&D, 2026-10-17)

This implements another bounded slice of accepted ADR-175/ADR-161 online
provisioning. It is not release qualification or completion of automatic Memory
ANN setup. No configured development home was reset, migrated or activated.

The selected-storage factory now has an optional, closed
`MemoryNativeVectorLayoutProvisioner` port. The personal Oracle adapter implements
it using the separately captured operator/runtime principals. The request contains
only an existing Memory rebuild Job, its authorization digest/acquisition fence,
and the target generation pin. The adapter resolves dimensions and the complete
vector-space identity from the selected database; plugins receive no SQL, DDL or
operator credential. Managed Oracle composition does not expose this port yet.

Before every intent/settlement transaction, the adapter checks selected
store/history admission, personal namespace custody, the live acquired Job and
its metadata, the exact source and target embedding spaces, the selected source
generation and the rebuild write fence. Preparation precedes shadow publication.
Reinspection of a settled layout remains possible after atomic publication while
the rebuild is still building. Changing acquisition invalidates the old caller;
a newly acquired caller can reconcile the same retained intent.

The physical table has `VECTOR(n,FLOAT32,DENSE)` with the model's actual width,
a complete `(scope_key,generation_pin,memory_id,revision)` foreign key to
`memory_corpus_vectors`, and a constraint fixing its owner and generation. Native
catalog inspection checks column shape, constraints, references, indexes, absence
of triggers and exact runtime grants. Both 768 and 1,536 dimensions were exercised,
including an identifier containing a quote and rejection of another same-width
generation. The runtime receives SELECT/INSERT/DELETE on this derived table, no DDL
or writes to the preparation ledger.

Preparation intent and completion are canonical events with protected, normalized
projections in the same selected database. Those projections reference the existing
Memory authorization, rebuild and event records. Reconciliation adopts only the
exact entered object/grant; an absent object after an entered step remains unknown
and is never automatically recreated. Shared Oracle catalog/journal mechanics are
also used by existing message-vector provisioning, with separate concrete corpus
definitions and authority checks.

Oracle Memory publication now mirrors new vectors into a prepared table inside
the existing corpus savepoint. The native values are checked against the validated
bytes. An unresolved table/grant blocks publication without advancing the rebuild
checkpoint. Rollback removes both base and derived rows, including when a caller
catches a failure after the second copy and commits the surrounding transaction.
After promotion, subsequent ordinary retention continues the same atomic mirror.
Generations with no native preparation intent retain their existing declared path;
this change does not silently change ranking or select an ANN index.

### Focused evidence

All 14 Oracle cases in
`tests.integration.memory.revectorization_storage.test_oracle_native_provisioning.OracleMemoryNativeProvisioningTests`
and the closed-request validation case passed across focused disposable runs.
The first combined run passed nine Memory cases, then Oracle's listener refused
new connections with ORA-12516. Its failures remain recorded; it is not reported
as a green run. A read-only resource inspection did not show exhaustion of the
configured process/session limits, so the precise transient listener cause remains
unestablished. Smaller fresh-namespace batches passed without database-setting
changes, automatic DDL retries or touching application sessions.

Commands use Python 3.14 from the isolated worktree, with `PYTHONPATH="$PWD"` and
`/private/tmp/brane-run-oracle-record-vectors.py` followed by exact unittest names.
The module-wide command and the existing
`tests.integration.relevance.storage.test_oracle_vector_provisioning` module were
captured in `/private/tmp/brane-memory-native-preparation-regression.log`.
The four interrupted Memory cases, the new caught-failure test and request
validation passed as six cases in 15.777 seconds in
`/private/tmp/brane-memory-native-preparation-remainder.log`.

All 15 existing message provisioning cases passed across that combined log and
the eight rerun cases in `/private/tmp/brane-memory-native-message-regression-a.log`
(four cases, 15.181 seconds) and
`/private/tmp/brane-memory-native-message-regression-b.log` (four cases plus the
existing native-index plan/reopen/deletion check, five cases in 33.570 seconds).
The latter still executed Oracle's native IVF plan on its disposable 128-vector
fixture. This is a regression check, not a performance or recall guarantee.

Three import-boundary checks and the 21 storage-composition checks ran in
`/private/tmp/brane-memory-native-boundaries.log`. The only failure was an existing
ADR sentence assertion sensitive to line wrapping; whitespace normalization
preserves its requirement. That corrected case, two existing SQLite authorization
fixture checks and request validation passed as four cases in 1.189 seconds in
`/private/tmp/brane-memory-native-focused-contracts.log`. Ruff, formatting, diff
checks and five strict structure scopes passed without exceptions. All 22 exact
temporary Oracle principals were verified absent afterward; see
`/private/tmp/brane-memory-native-cleanup-check.txt`.

Remaining: automatic host invocation from the configured-model/rebuild workflow,
initial-generation preparation, a sealed Memory index recipe and index-construction
phase, native candidate search under the existing eligibility/ranking contract,
managed composition and the other selected adapters. This slice neither promotes
an index nor claims full installed-plugin, mixed-engine or release qualification.


## Memory host invocation with native preparation (R&D, 2026-10-17)

The existing Memory rebuild workflow now invokes the captured selected-adapter
preparation port. Both the server wake worker and the CLI foreground driver pass
that host-owned port to the acquired Job runner. It is not published on plugin
runtime metadata, rediscovered from a path, or exposed as operator credentials.
This is implementation of the approved bounded provisioning decision, not a new
maintenance authority or release-qualified workflow.

The first-party Memory handler commits its source confirmation and shadow rebuild
record, then calls the argument-free `prepare_generation()` context operation
before its first embedding batch. The host checks the exact acquired authorization,
vector space and settings revision from the selected store, ends that read snapshot,
and asks the captured adapter to prepare the target. The adapter revalidates its
own store/history, acquisition, source and write-fence custody around DDL. Content
transactions and ordinary runtime credentials do not perform schema changes.

Preparation is confined to the build phase and current owner thread. Nested calls,
caller-supplied arguments, missing source confirmation, cancellation and retained
contexts cannot reach the maintenance callback. Embedding is blocked until native
preparation succeeds. An interruption or lost acknowledgement retains an unknown
outcome; it cannot release embedding success or manufacture a terminal rebuild
proof. Existing cancellation/cutover/promotion reconciliation keeps its own lanes.

The existing driver's bounded reacquisition can reconcile a previously created
exact table and continue without repeating CREATE. If entered DDL has no matching
object, later wakeups retain the unresolved outcome, do not repeat the DDL and do
not embed. A partially committed batch resumes from its durable checkpoint rather
than embedding it again. The old generation remains active until normal promotion.

### Focused host-workflow evidence

All runs used the isolated Core/plugin worktrees and disposable homes/schemas.
The real plugin was selected with
`BRANESPACE_MEMORY_PLUGIN_SOURCE=/private/tmp/branespace-unified-plugin-storage-20261017/memory`.
No external embedding service was called; the fixture model records each synthetic
batch while the actual Memory strategy, host runner and selected adapter execute.

- The native Oracle happy path prepared before model dispatch, mirrored all ten
  vectors, and completed without a private database. It passed in
  `/private/tmp/brane-memory-native-host-oracle-isolated.log`.
- Lost-acknowledgement reconciliation and unresolved-absence/no-replay checks
  passed as two cases in 32.741 seconds in
  `/private/tmp/brane-memory-native-host-oracle-recovery.log`.
- Restart after a committed batch, cancellation after a batch, and cancellation
  before a shadow generation passed as three cases in 42.448 seconds in
  `/private/tmp/brane-memory-native-host-oracle-lifecycle.log`.
- The six existing actual-plugin SQLite rebuild cases passed in 11.301 seconds
  in `/private/tmp/brane-memory-native-host-sqlite.log`.
- Twenty-six context checks, twelve wake-worker checks and three import/SQL
  boundary checks passed as 41 cases in 14.900 seconds in
  `/private/tmp/brane-memory-native-host-focused.log`.
- Twelve CLI lifecycle/composition checks passed in 0.287 seconds in
  `/private/tmp/brane-memory-native-host-cli.log`. The existing start/cancel tests
  now assert that the exact captured port reaches the foreground driver.
- Fourteen first-party Memory strategy checks passed in 0.012 seconds in
  `/private/tmp/brane-memory-native-plugin-strategy-final.log`.

The Oracle commands used `PYTHONPATH="$PWD"` and the existing
`/private/tmp/brane-run-oracle-record-vectors.py` runner followed by exact methods
on `tests.integration.memory.revectorization_execution.test_selected_native_rebuild.OracleNativeActualRebuildTests`.
The SQLite, context, wake-worker and CLI commands used Python 3.14
`-B -m unittest` with the corresponding test modules/classes. Plugin tests used
`PYTHONPATH=<isolated-core>:memory:memory/tests` and
`-B -m unittest discover -s memory/tests -p test_local_vector_memory_revectorization.py -v`.

Initial failure evidence is retained. One context test exposed interruption losing
its unknown outcome and passed after correction. The first combined Oracle run
reused plugin settings across scenarios; the fixture now owns a fresh schema per
test. The first lost-ack assertion expected a wakeup to stop after one attempt,
but the existing driver correctly reacquired and reconciled the exact table.
The replacement test explicitly verifies the higher acquisition generation,
exactly one CREATE, one grant and no model dispatch before reconciliation. Those
initial runs are not described as green module-wide runs.

Ruff checks, formatting and diff checks passed for every changed Python file.
Eleven affected directory scopes passed the strict structure checker with no
exceptions; the detailed output is
`/private/tmp/brane-memory-native-host-structure.json`. All twenty exact temporary
Oracle principals from the four host-workflow runs were verified absent; see
`/private/tmp/brane-memory-native-host-cleanup-check.txt`.

The implementation review also found and connected the CLI foreground path, which
otherwise would have omitted the captured preparation port. Native readiness is
still narrower than ANN readiness: this slice prepares/mirrors a rebuild table,
but does not select an ANN recipe or make an index query-eligible. Initial model
selection, a sealed Memory index recipe, index construction, native candidate
querying, managed composition and other native adapters remain outstanding.
No full installed workflow, live dev-home reset/activation, compatibility repin,
release artifact or release qualification was performed.


## Memory rebuild index construction and promotion gate (R&D, 2026-10-17)

The captured preparation adapter now also builds the native Oracle Memory IVF
index after every shadow vector has committed and before cutover. The argument-free
`prepare_index()` context operation uses the current acquired Job, settings,
vector space and ready shadow. Plugins receive no SQL, object names, operator
credentials or general DDL facility. The ordinary selected-store connection
retains no DDL privilege.

The canonical layout intent seals the existing admitted float32/cosine IVF
recipe (eight requested partitions and target accuracy 95). Index intent,
construction and catalog reconciliation reuse the bounded maintenance custody
mechanism. Table, grants, vector coverage and the exact catalog recipe must match.
The content transaction ends before construction. Both the invocation context
and selected Oracle corpus adapter prevent promotion without a settled index
receipt. The fresh schema permits the additional index step; no legacy migration
was added.

The old generation stays active and readable during construction. A lost
acknowledgement can reconcile the exact existing index without re-embedding or
reissuing CREATE. If entered DDL has no matching object, later wakeups preserve
the unresolved outcome and cannot promote. Cancellation during construction
retains the unsettled intent and leaves the source generation available.
Oracle's [ONLINE IVF documentation](https://docs.oracle.com/en/database/oracle/oracle-database/26/vecse/online-ivf-indexes.html)
provides the platform operation; the implemented admission remains the tested
Oracle 23.26.3+ profile, not a claim about all Oracle versions.

An empty build may be catalog-normalized to one partition. Memory records the
empty-at-build fact through its immutable ready checkpoint, checks that fact
against actual native population before construction, and keeps accepting that
exact normalized definition after later retention. An initial test found that
the Memory wrapper omitted this flag; the corrected test passed. The initial
failure remains in `/private/tmp/brane-memory-native-index-adapter.log`.

### Focused evidence

All scenarios used disposable schemas/homes and synthetic embedding vectors.
The actual first-party Memory strategy was selected with
`BRANESPACE_MEMORY_PLUGIN_SOURCE=/private/tmp/branespace-unified-plugin-storage-20261017/memory`.
The Oracle runner command was Python 3.14 `-B` with
`PYTHONPATH="$PWD" /private/tmp/brane-run-oracle-record-vectors.py` followed by
exact methods on `tests.integration.memory.revectorization_execution.test_selected_native_rebuild.OracleNativeActualRebuildTests`
or `tests.integration.memory.revectorization_storage.test_oracle_native_provisioning.OracleMemoryNativeProvisioningTests`.

- Eight distinct Memory Oracle cases passed across the happy-path, adapter,
  recovery and cancellation runs. They cover complete coverage and settled
  receipt gates, missing vectors, atomic publication/retention, empty index
  normalization, actual plugin ordering, lost acknowledgement, unresolved absent
  index, and cancellation. The happy-path log is
  `/private/tmp/brane-memory-native-index-oracle-first.log`; the adapter log
  contains three passing cases and the initial empty-index failure. The corrected
  empty case and two recovery cases passed in 46.083 seconds in
  `/private/tmp/brane-memory-native-index-recovery.log`. Cancellation and a repeat
  unresolved-index case with typed source-read assertions passed in 33.823 seconds
  in `/private/tmp/brane-memory-native-index-cancel.log`.
- Twenty-nine context checks passed in 0.017 seconds using `-B -m unittest` on
  `tests.unit.memory.revectorization_lifecycle.test_native_preparation_context`
  and `test_memory_revectorization_provider_context`. See
  `/private/tmp/brane-memory-native-index-context.log`.
- Six actual-plugin SQLite rebuild cases and three SQL/import boundary checks
  passed in 19.549 seconds in
  `/private/tmp/brane-memory-native-index-sqlite-boundaries.log`.
- All seven existing `tests.integration.relevance.storage.test_oracle_vector_indexes`
  cases passed in 23.452 seconds. This includes the executed native IVF query
  plan and changed-recipe rejection for the shared adapter helpers. See
  `/private/tmp/brane-memory-native-index-message-regression.log`.
- Sixteen plugin checks passed in 0.014 seconds with
  `PYTHONPATH=<isolated-core>:memory:memory/tests` and
  `-B -m unittest discover -s memory/tests -p test_local_vector_memory_revectorization.py -v`.
  See `/private/tmp/brane-memory-native-index-plugin.log`.

Ruff checks, formatting, diff checks and twelve affected strict directory scopes
passed. Detailed structural results are in
`/private/tmp/brane-memory-native-index-structure.json`. All 21 exact temporary
Oracle principals were verified absent in
`/private/tmp/brane-memory-native-index-cleanup-check.txt`.

This completes index construction for acquired native Memory rebuilds, not
native Memory search or initial model setup. Recall still uses its existing
bounded candidate scan until the native candidate query is connected. Initial
model selection, native eligibility/ranking queries, managed composition, other
adapters and a complete disposable installed workflow remain outstanding. No
live home, release artifact, dependency pin or canonical qualification changed.


## Native Memory recall through selected-store interfaces (R&D, 2026-10-17)

Native Oracle candidate nomination now reaches the actual Memory plugin through
its existing callback-scoped selected-store view. The host captures the owner,
active generation, causal exclusion and snapshot high water. The plugin receives
only an immutable native-search profile and bounded candidates; it cannot supply
SQL, object names, another owner, credentials or a DDL callback. This implements
the accepted selected-database/native-provisioning boundary. The additional port
value is a persistence fact needed to keep the admitted index recipe explicit,
not a kernel ranking service.

The active generation's canonical preparation facts seal the exact index-kind
identity and digest. A generation with no native intent explicitly retains the
existing bounded 4,096-candidate scan. A native generation cannot fall back to
that scan when its index is missing, unsettled or changed. The first-party plugin
admits the tested float32/cosine IVF profile, requests at most 32 candidates, and
keeps its existing exact cosine reranking, 0.20 threshold, text deduplication and
eight-item output limit. Unsupported profiles fail before embedding the query.
Approximate nomination can return fewer than eight distinct propositions; this
is not an exact global top-eight guarantee.

The adapter checks exact native catalog metadata through a read-only definer
view limited to completed adapter-owned indexes. The restricted runtime has
SELECT access, not DDL, view mutation or a catalog-wide role. Query custody shares
the exact object's maintenance lock. Owner, active generation, current revision,
high water, tombstones and causal exclusion are predicates inside the native
query, before its candidate limit. Text and vectors are hydrated in that same
bounded statement. No second database or application-wide corpus scan is used.

The query uses Oracle's explicit lower/upper candidate bounds for
[terminable IVF iteration](https://docs.oracle.com/en/database/oracle/oracle-database/26/vecse/terminable-iteration-ivf.html).
An actual restricted-runtime execution plan included `VECTOR INDEX / IVF ITERATOR`.
The source and embedding-generation checks still surround model use and result
release through the scoped host controller.

### Post-DDL read readiness correction

The ordered real-Oracle cases exposed `ORA-01466` immediately after construction
of a fresh index. Repeating the failing cases independently could pass, so the
ordered failure was reproduced with sanitized error-code/stack-site diagnostics.
The native candidate query was the failing operation. The earlier feasibility
fixture had a readiness wait; the actual provisioner did not.

The provisioner now waits at most five seconds for a fresh read-only native query
snapshot before returning its construction receipt to the host. Only ORA-01466
read snapshots retry; DDL, model calls and content publication are outside that
loop. Other errors propagate, the driver timeout is restored, and exact Job
custody is rechecked before returning. Failed readiness cannot permit the
invocation's promotion step. This is the same bounded read-settling principle as
the existing Oracle schema readiness path, not a query fallback or effect retry.

### Focused verification

All runs used isolated worktrees, fresh disposable schemas and synthetic model
responses. The successful Oracle commands used Python 3.14 `-B`,
`BRANESPACE_MEMORY_PLUGIN_SOURCE=/private/tmp/branespace-unified-plugin-storage-20261017/memory`,
and `PYTHONPATH=<isolated-core>:<isolated-plugin>/memory`.

- The native query module's six new cases and seventeen existing preparation
  cases passed as **23 checks in 49.692 seconds** in
  `/private/tmp/brane-memory-native-search-final.log`. The imported preparation
  test class was initially discovered too; the test now imports its module so
  later module-only runs remain scoped. The executed native plans were verified
  for eligible top-k filtering, empty-then-populated indexes and actual-plugin
  recall through the scoped host controller. The other cases reject wrong
  owner/generation/profile, oversized limits, missing indexes, changed physical
  recipes and runtime metadata mutation; revoked authority stops the plugin.
- A targeted readiness regression plus the actual-plugin rebuild happy path
  and cancellation during index construction passed as **three checks in
  42.140 seconds** in
  `/private/tmp/brane-memory-native-search-readiness-lifecycle.log`. The injected
  readiness case proves one ORA-01466 read retry, no retry of another native
  error, and timeout restoration. The rebuild still embeds exactly its committed
  batches and cancellation preserves the old generation.
- `-B -m unittest tests.integration.memory.provider_database.test_corpus_controller
  tests.integration.memory.provider_database.test_selected_corpus.SQLiteMemoryCorpusTests -v`
  passed **25 checks in 13.139 seconds** in
  `/private/tmp/brane-memory-native-search-scoped.log`. Added checks prove exact
  host-bound scope forwarding, expired view rejection and recall-only access.
- `PYTHONPATH=<isolated-core>:memory:memory/tests` with
  `-B -m unittest discover -s memory/tests -p test_local_vector_memory_strategy.py -v`
  passed **17 checks in 0.179 seconds** in
  `/private/tmp/brane-memory-native-search-plugin-preflight.log`. They include
  native reranking/deduplication, no scan after native failure and no embedding
  for an unsupported native profile.
- The three `ArchitectureBoundaryTests` SQL/kernel/data-layer checks passed in
  **7.537 seconds** in `/private/tmp/brane-memory-native-search-boundaries.log`.
  Ruff, formatting, diff checks and twelve affected strict directory scopes
  passed; the structure report is
  `/private/tmp/brane-memory-native-search-structure.json`.

Oracle used the existing disposable runner
`/private/tmp/brane-run-oracle-record-vectors.py`, or its temporary diagnostic
copy, with the exact module/methods above. Initial failed fixture wiring, the
ordered ORA-01466 evidence and one invalid test selector are retained in the
`brane-memory-native-search-*` logs and are not counted as successful runs.
All 27 exact temporary Oracle principals from this slice were verified absent;
see `/private/tmp/brane-memory-native-search-cleanup-check.txt`.

Native Memory recall is now connected for promoted Oracle rebuilds. Initial
embedding-model setup still needs native provisioning before the first active
Memory generation; managed composition and the other native adapters remain
outstanding. The complete fresh-instance/installed workflow, backup/restore and
release qualification are not claimed. The live dev home was not reset,
restarted, migrated or activated, and no release artifact or dependent pin changed.

## Initial Memory native storage adapter (R&D, 2026-10-17)

The Oracle adapter can now prepare the first Memory generation through a closed
host-only request anchored to an existing canonical Observe intent and its exact
reserved observation. This implements the accepted ADR-175 online-provisioning
boundary; it does not introduce an empty active generation or a synthetic rebuild
Job. The host must supply the verified successful embedding space, captured owner,
settings revision and intended generation. Ordinary plugin contexts have not yet
been connected to this initial preparation port.

The separate operator connection verifies the selected namespace/history,
unended Observe intent, plugin/binding/causal identity and reserved observation.
It holds the existing shared general-maintenance barrier and exact-layout owner
lock. Adapter-derived table names and the typed space determine native fixed-width
FLOAT32 columns. No caller-supplied SQL, name, credential or DDL callback is added.
The shared Journal now supports an operator-owned operation identifier as well as
the existing rebuild Job identifier; message and rebuild behavior is unchanged.

Three normalized operator-owned tables retain initial origin, request digest and
step references in the selected database. Canonical events retain entered and
settled facts. The space has its existing normalized descriptor; native rows keep
a foreign key to the corresponding corpus vector revision. Runtime credentials
can read preparation evidence but cannot mutate it or perform DDL. A second
Observe operation cannot take over an earlier observation's unresolved preparation.
Ended observations and unadmitted storage revisions cannot continue preparation.
Lost acknowledgements are reconciled against exact native definitions; an absent
object after entered DDL remains unresolved and is not recreated automatically.

Preparation creates an empty native table and the explicitly admitted IVF index;
it does not retain propositions or activate a generation. The existing first
retention transaction then inserts the generation, text, vectors, native mirror
and receipt together. Its savepoint rolls all of them back if the native copy
fails. Once preparation intent exists for an observation, changing its generation,
model or settings cannot bypass that intent and select the scan path. Publication
requires settled table, grants and index receipts. Native recall uses the same
scoped port and filtering as a rebuilt corpus. The metadata view covers both
origins without giving the runtime broad catalog privileges.

The executed first-retention query used `VECTOR INDEX / IVF ITERATOR`. An index
built empty uses Oracle's admitted one-partition normalization, sealed by the
existing recipe; this is not evidence of scalable search performance for a large
growing corpus. Training/rebuilding for larger corpora needs its own empirical
work. No claim of optimal recall, latency or general engine qualification follows
from these bounded tests.

### Focused verification

All Oracle runs used fresh disposable test namespaces in the local Oracle Free
23.26.3 container. No live dev home or model service was used. Their command prefix
from the isolated Core worktree was:

```sh
BRANESPACE_MEMORY_PLUGIN_SOURCE=/private/tmp/branespace-unified-plugin-storage-20261017/memory \
PYTHONPATH="$PWD:/private/tmp/branespace-unified-plugin-storage-20261017/memory" \
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
/private/tmp/brane-run-oracle-record-vectors.py
```

The plugin environment was needed only for the actual-plugin recall regression.
The initial adapter runs used `PYTHONPATH="$PWD"` without that extra environment.
Exact selectors and outcomes:

- `tests.integration.memory.revectorization_storage.test_oracle_initial_native.OracleInitialMemoryNativeTests.test_prepares_exact_dimensions_without_activating_or_retaining`:
  **one check passed in 14.374 seconds**, covering 768 and 1,536 dimensions and
  reinspection without DDL. Log: `brane-memory-initial-preparation-first.log`.
- The same class's `test_first_retention_is_atomic_and_native_recall_uses_index`
  and `test_failed_native_copy_rolls_back_generation_items_and_receipt`, plus
  `tests.integration.memory.revectorization_storage.test_oracle_native_search.OracleNativeMemorySearchTests.test_empty_index_remains_searchable_after_retention`:
  **three checks passed in 21.011 seconds**.
  Log: `brane-memory-initial-publication-first.log`.
- The original nine-case `test_oracle_initial_native` module run passed seven
  cases and exposed two fixture assumptions. A dimension of 8,193 is rejected
  by the public embedding descriptor before the adapter; that case now checks
  an unadmitted engine profile. Oracle's runtime DELETE rejection is 41900,
  rather than the assumed older 1031. The corrected class selectors
  `test_wrong_intent_owner_binding_and_engine_cannot_enter_ddl` and
  `test_prepared_generation_cannot_be_substituted_and_runtime_cannot_mutate_intent`
  both passed in **10.838 seconds**. Logs:
  `brane-memory-initial-adversarial.log` and
  `brane-memory-initial-adversarial-corrected.log`.
- The regression command ran the seven-case `test_oracle_native_search` module;
  `OracleMemoryNativeProvisioningTests` methods
  `test_index_requires_complete_shadow_and_settled_receipt_before_promotion`,
  `test_native_publication_rollback_and_subsequent_retention_remain_atomic` and
  `test_reacquisition_reconciles_same_intent_but_refuses_the_stale_attempt` in
  `tests.integration.memory.revectorization_storage.test_oracle_native_provisioning`;
  and `OracleVectorProvisioningTests` methods
  `test_exact_layout_is_reinspectable_and_runtime_has_no_ddl_or_journal_authority`,
  `test_lost_table_acknowledgement_reconciles_catalog_without_repeating_create`
  and `test_absent_object_after_entered_step_is_unresolved_and_never_replayed`
  in `tests.integration.relevance.storage.test_oracle_vector_provisioning`.
  All **13 existing regressions passed**, including actual-plugin recall.
  The same invocation passed the new initial case
  `test_another_valid_observe_cannot_take_over_unresolved_preparation`.
  Its remaining fixture initially changed only revision-one's raw artifact field,
  which is not a new database admission receipt. The corrected selector
  `OracleInitialMemoryNativeTests.test_unadmitted_storage_revision_stops_before_ddl`
  tests an unadmitted revision two and passed in **7.885 seconds**. The original
  15-case invocation took **56.407 seconds**; its failed fixture is not counted
  as a successful check. Logs: `brane-memory-initial-regressions.log` and
  `brane-memory-initial-revision-corrected.log`.
- `-B -m unittest` with the three
  `tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests`
  selectors `test_sqlite_code_lives_only_in_data_layer`,
  `test_kernel_does_not_import_concrete_layers` and
  `test_data_layer_does_not_import_app_bootstrap_or_surfaces` passed in
  **7.483 seconds**. Log: `brane-memory-initial-boundaries.log`.

There are **27 distinct passing focused checks** across those runs: eleven
initial-adapter cases, thirteen existing regressions and three architecture
checks. The named logs are in `/private/tmp`. Ruff, formatting and diff checks
passed. Seven affected strict directory scopes passed; see
`/private/tmp/brane-memory-initial-structure.json`. All 26 exact temporary Oracle
principals were verified absent in `/private/tmp/brane-memory-initial-cleanup-check.txt`.

Next is host composition and the actual first-retention plugin workflow: capture
this maintenance port independently of ordinary runtime DML, bind it to the live
Observe context and its validated embedding result, and complete preparation
outside the content transaction. No initial setup UI or automatic invocation is
claimed here. Managed composition, other native adapters, large-corpus index
training, full fresh-instance rehearsal and backup/restore of this new initial
origin remain outstanding. This is R&D evidence, not release qualification; no
release artifacts or dependent pins changed.

## First-generation preparation through the actual Memory runtime (R&D, 2026-10-17)

The installed first-party Memory handler now requests preparation after receiving
one successful, host-validated embedding response and before entering its first
retention transaction. The request uses the existing embedding-generation context
and the public immutable corpus generation value. It exposes no SQL, object name,
operator credential or general DDL callback. The plugin still owns extraction,
generation selection and ranking; the trusted selected adapter owns physical
storage. Engines without an admitted native port keep their existing declared
bounded recipe rather than acquiring another database.

The host captures the maintenance port with the selected runtime publication.
HTTP composition shares one captured port between Observe and the existing rebuild
worker. CLI Memory invocation and channel mounting pass the selected port too;
normal loader selection and onboarding expansion preserve the same capture.
Startup, discovery and permission review do not invoke preparation. The context
checks its canonical Observe intent, storage/history, owner/binding and causal
identity. It permits one preparation for an empty corpus, using exactly the space
returned by the successful child embedding and the admitted settings revision.
Native preparation is excluded from content callbacks and other in-flight work.
Current permission and runtime checks surround the adapter operation. Native
first-generation confirmation must match the prepared generation.

The real plugin now completes this sequence on disposable Oracle storage:
installation and activation without a private database, reservation, synthetic
retention inference and embedding, native preparation, atomic first retention,
runtime remount, native recall, and another observation without further DDL.
The existing adapter checks continue to establish the executed IVF plan; this
runtime test observes the actual native-search port and returned proposition.
The empty-built index's one-partition limitation remains unchanged: this result
is not evidence of scalable search for a large growing corpus.

A permission revoked after preparation prevents first publication. A lost index
acknowledgement leaves the entered step unsettled and is not retried. Both leave
an empty active corpus and its original reserved observation. Observe's existing
outcome rule remains conservative once a storage callback has committed: a later
handler failure is `outcome_unknown`, even when the test can separately prove no
Memory publication. No state was weakened to fit a test expectation and no failed
observation is automatically replayed. Equal-width foreign models, missing
preparation and preparation inside a content transaction are rejected before
maintenance or publication. Profile observers retain isolated selected-store
receipts, and an interrupted lane does not block the next valid lane.

### Focused verification

There are **43 distinct passing focused checks** at this checkpoint: 26 Core
checks and 17 plugin strategy checks. They are separate R&D runs, not an exhaustive
suite or installed release qualification. Commands run from the isolated Core
worktree use Python 3.14 and `PYTHONPATH="$PWD"` unless shown otherwise:

```sh
BRANESPACE_MEMORY_PLUGIN_SOURCE=/private/tmp/branespace-unified-plugin-storage-20261017/memory \
PYTHONPATH="$PWD:/private/tmp/branespace-unified-plugin-storage-20261017/memory" \
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
/private/tmp/brane-run-oracle-record-vectors.py \
  tests.integration.memory.revectorization_execution.test_initial_native_observation.OracleInitialMemoryObservationTests
```

All three actual-plugin Oracle cases passed in **58.198 seconds**. Evidence:
`/private/tmp/brane-initial-runtime-oracle-lifecycle-final.log`. The first native
happy-path run also passed independently; it is not counted twice. Initial
failure logs retain the corrected fixture grant, tuple comparison and outcome
expectations. Read-only cleanup verification found **zero of the 20 exact
fixture principals remaining**, including principals from failed runs:
`/private/tmp/brane-initial-runtime-cleanup-check.txt`.

```sh
BRANESPACE_MEMORY_PLUGIN_SOURCE=/private/tmp/branespace-unified-plugin-storage-20261017/memory \
python -B -m unittest \
  tests.integration.memory.revectorization_execution.test_initial_generation_context -v
python -B -m unittest \
  tests.integration.memory.revectorization_execution.test_initial_profile_context -v
```

The three preparation guards passed in **5.997 seconds** and the two selected-store
profile cases in **14.179 seconds**. Logs: `brane-initial-runtime-scoped-final.log`
and `brane-initial-runtime-selected-profile.log`. Eight existing SQLite checks
also passed in the earlier combined 11-case run: `SelectedActualPluginTests` in
`tests.integration.memory.provider_database.test_selected_actual_plugin`, plus
`test_selected_runtime` and `test_selected_profile` in that package. Its other
three cases initially asserted the wrong outer outcome and are covered by the
corrected guard run above. Evidence: `brane-initial-runtime-scoped.log`.

```sh
python -B -m unittest \
  tests.integration.memory.revectorization_execution.test_initial_runtime_composition.InitialMemoryRuntimeCompositionTests.test_server_captures_maintenance_once_without_provisioning_on_start \
  tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_sqlite_code_lives_only_in_data_layer \
  tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_kernel_does_not_import_concrete_layers \
  tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_data_layer_does_not_import_app_bootstrap_or_surfaces -v
python -B -m unittest \
  tests.integration.memory.revectorization_execution.test_initial_runtime_composition.InitialMemoryRuntimeCompositionTests.test_foreground_runtime_keeps_the_cli_captured_maintenance_port \
  tests.unit.app.channels.test_host_cli -v
python -B -m unittest \
  tests.integration.agents.memory_aware.test_cli_memory_aware_surfaces.MemoryAwareCliSurfaceTests.test_memory_aware_invoke_reads_only_stdin_and_preserves_selector_order \
  tests.integration.agents.memory_aware.test_cli_memory_aware_surfaces.MemoryAwareCliSurfaceTests.test_memory_aware_invoke_never_echoes_prompt_on_foreground_failure -v
```

These groups passed **4 checks in 9.967 seconds**, **4 in 0.915 seconds** and
**2 in 0.049 seconds**, respectively. Logs: `brane-initial-runtime-server-boundaries.log`,
`brane-initial-runtime-cli-composition.log` and `brane-initial-runtime-cli.log`.
The server check uses real selected SQLite composition and starts its ASGI
lifespan. The foreground check uses a real mounted runtime. Channel coverage here
is composition review and existing command checks, not a live remote message.

The plugin command, with the Core checkout and plugin/test directories on
`PYTHONPATH`, was `python -B -m unittest test_local_vector_memory_strategy -v`:
**17 passed in 0.177 seconds**, recorded in `brane-initial-runtime-plugin.log`.
Changed Python files pass Ruff and formatting. The strict structure checker
passes all **12 affected source/test directory scopes**, including both plugin
directories (`brane-initial-runtime-structure.json`).

The challenge pass caught an extra server-constructor argument and missing CLI
maintenance propagation; both are corrected and covered above. Two exploratory
legacy profile fan-out checks still call the removed private-SQL interface; they
also fail with the pre-change Observe implementation. Their logs are
`brane-initial-runtime-profile.log` and `brane-initial-runtime-profile-baseline.log`.
The equivalent current selected-interface behavior is covered by the new profile
checks. The old mocked selected-server fixture also lacks current storage
interfaces; the real-server regression avoids that stale fixture. These facts
remain limitations on claiming a green full historical suite, not reasons to
restore a private database or compatibility path.

Other native engine implementations, larger-corpus index training, full fresh-node
onboarding, packaged update/recovery and release qualification remain unfinished.
This checkpoint does not reset, migrate or activate the live dev home, refresh a
compatibility lock, rebuild release artifacts or authorize public release.
