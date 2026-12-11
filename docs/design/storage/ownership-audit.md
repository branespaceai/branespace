# Instance storage ownership audit — 2026-10-16

R&D investigation, not release qualification or architecture authority. The owner
requires one selected database for instance-owned relational data. Physical
uploads, PDFs, images, videos and generated files remain in a dedicated file store;
that store may gain an explicitly selected remote implementation later.

**Finding: the current implementation does not satisfy that requirement.**
The split includes Memory content and structured application content, not just
embeddings. No data loss or unauthorized disclosure was established by this audit.
Existing application-level checks do not substitute for database constraints or a
complete, coordinated recovery boundary.

Scope update, 2026-10-16: the owner requires at least 3NF and database-enforced
relationships and explicitly removes legacy imports and backward compatibility
from the correction. Fresh databases and a reset dev environment are approved.
The baseline migration-preservation obligations below are superseded for this
pre-release reset; they are not work items. Existing implementation and evidence
remain useful for locating every split. Current-version recovery still matters.

## Scope and method

Source baseline: Core `0ab3ceef`, official plugins `83ed19c311438909c342f33d98fb4c680670a855`
plus their current working tree. The plugin checkout has unrelated edits and new
skills; inventory findings describe inspected local source, not published release
contents. These edits were not changed. The source catalog contains 13 repo-local
and 52 non-fixture external manifests; only two declare private SQL migrations.

The investigation enumerated native database openers, plugin migration declarations,
file-write/open calls, object-store construction, browser persistence, adapter
factories and backup boundaries. A Python AST pass parsed 2,952 Core and 247
external-plugin Python files without syntax failures after excluding tools,
scripts and test directories. Follow-up searches included executable helper and
skill sources, JavaScript/TypeScript storage calls, and the plugin-local/external
authority declarations. This is source tracing, not a proof about arbitrary
third-party programs launched by a skill or every runtime branch.

The developer home's file/schema inventory was read without reading message,
Memory, attachment, credential or vector values. It contained two private SQLite
databases and 45 content-object files (3,499,221 bytes). Both private databases
contained their expected migration and feature tables. No migration, network/model
call, grant, replay, deletion or service restart was performed for this audit.

## Current placement

Paths in the table are relative to the Branespace home unless stated otherwise.

| State | Current persistence | Consequence and required correction |
| --- | --- | --- |
| Events, branes, relations, ownership, permissions, settings, profiles, sessions, Jobs, Runs, Moves and Core coordination records | Selected adapter: SQLite, PostgreSQL, Oracle, SQL Server or MySQL | Correct placement; preserve owner contracts and atomic invariants. Some content referenced by these records is elsewhere, as below. |
| Canonical message bodies | JSON content objects under `objects/sha256/`; graph and indexed message metadata in selected DB | Message content is structured application data. Move its durable payload into selected storage while retaining exact content identity and message/version relationships. It is not an uploaded physical file. |
| Core-local domain-record documents, including CRM/ERP local mode | JSON content objects under `objects/sha256/`; record graph, current row and summary/semantic projections in selected DB | Complete business documents depend on the local object directory. Move structured record payloads into selected storage without changing declared record authority or version identities. |
| Uploads, generated images/videos, PDFs and other physical artifacts | File bytes under `objects/`; graph, ownership and references in selected DB | This is the owner's intended separation. Keep files outside relational rows; retain authoritative metadata and relationships in the DB. Backup and deletion must coordinate both stores. |
| Local Vector relevance | `data/plugins/ai.branespace.relevance.local_vector/plugin.sqlite3` | Vectors, generations, document claims, tombstones, operation/batch receipts, recovery outcomes and retirement records must move together into selected storage. Moving only vectors leaves an ownership split. |
| Local Vector Memory | `data/plugins/ai.branespace.memory.local_vector/plugin.sqlite3` | Retained proposition text, revisions, vectors, observation dedupe, generations, mutations, rebuild state and forget records must move together. This is user content, not a disposable cache. |
| Ordinary plugin migration ledger | Each declared plugin's `plugin.sqlite3` | Activation unconditionally opens the per-plugin SQLite path, independently of Core selection. Replace this generic source of future splits, not just today's two consumers. Legacy private-SQL facets cannot be pointed at Core with unrestricted SQL. |
| Plugin-local canonical-record authority | Accepted contract permits another plugin-private database; no current production manifest in this catalog selects that mode | Close the latent extension path as well. Logical plugin ownership must not imply another physical instance database. |
| CRM/ERP explicitly selected external mode | Their declared external service authority; default mode is Core-local | An explicit integration is distinct from hidden local persistence. Retain the declared authority boundary; never silently mirror it into the instance DB or switch modes. |
| Skill-owned operation state | Adobe PDF, Mailopoly and Zoom keep local durable receipts/reviews/recovery state; the untracked Higgsfield source does so too | These ledgers are another relational split, sometimes outside the instance home. Move instance-owned operation records behind the selected storage boundary; preserve unresolved outcomes and do not retry effects during migration. Downloaded result files remain files. |
| Signal/WhatsApp linked-device state | Per-OS-user application-support directories outside the home; helper-managed key/session files | Explicit endpoint identity/credential custody, not ordinary message storage. Separate secrets/native protocol requirements from instance-owned routing or operation records; document location and portability. Do not assert this is covered by a database backup. |
| Skill/CLI credential stores | Some skills use OS vaults or native CLI custody; some scripts use private credential files | Do not move secret values into ordinary relational settings. Bring instance integrations under the existing credential-reference/vault contract; external CLI/native identity ownership remains explicit. No credentials were inspected. |
| Agent operation workspaces | `agent-session-workspaces/<turn>/inputs`, `work`, `outputs`; run logs below `runs` | Physical working inputs/outputs and process diagnostics. They are not an alternative conversation/operation ledger. Published output identity and lifecycle remain in selected storage; residual workspace files require retention/cleanup rules. |
| Browser persistence | IndexedDB binding keys/reattachment state; localStorage appearance/selection preferences and bounded operation identifiers | Device-local authentication and presentation/recovery hints. Inspected journals exclude prompts and artifact bytes; they are not authoritative operation outcomes. Server reconciliation must remain possible from selected storage. |
| Startup, service, trust and recovery files | `config/`, installed service records, acquired plugin artifacts/TUF metadata, locks, enrolled history/backup admission files | Necessary boot/execution/trust custody exists before the DB is open, or independently detects its rollback. Keep it explicit and content-free; it is not a second application database. |
| Operational reporting failure marker | Empty `operational-status-unavailable` file | A conservative local health veto when a durable failure report could not be written; it contains no failure record or business data. |

## All five adapters are affected

| Selected engine | Core relational records | Memory/relevance private store | Canonical message/business-document payload | Physical artifact bytes |
| --- | --- | --- | --- | --- |
| SQLite | Selected Core SQLite file | Separate plugin SQLite files | Local object files | Local file store |
| PostgreSQL | Selected PostgreSQL database | Separate plugin SQLite files | Local object files | Local file store |
| Oracle | Selected Oracle database/namespace | Separate plugin SQLite files | Local object files | Local file store |
| SQL Server | Selected SQL Server database/namespace | Separate plugin SQLite files | Local object files | Local file store |
| MySQL | Selected MySQL database | Separate plugin SQLite files | Local object files | Local file store |

The split is in common application composition and plugin infrastructure, not an
Oracle-specific adapter defect. Native connection scanning found the five expected
engine implementations and the explicit private SQLite entry points; it found no
sixth embedded database implementation in inspected Core source. That does not
prove that dependencies or external tools never persist their own state.

The managed HTTP service also composes the local file store. Its current supported
profile defers Memory/relevance, so this audit does not claim those features work
remotely. A future HTTP client must access server-owned content through authenticated
APIs; pointing a server at Oracle must not require a client's local SQLite file.

## Evidence map

- Selected factories and their current finite contract:
  [selection](../../../branespace/app/runtime/storage/selection.py),
  [factory contract](../../../branespace/plugin_api/infrastructure/core_storage_v1.py).
  The contract supplies Core repositories but no provider-independent private
  corpus persistence facility.
- At audit time, [plugin activation](../../../branespace/app/services/extensions/management/lifecycle/commands.py)
  called `plugin_database_path`, `connect_plugin_database`, and `run_plugin_migrations`.
  This execution path is now removed; see the activation checkpoint below.
  [SQLite migration custody](../../../branespace/data_layer/sqlite/extensions/plugins/migrations.py)
  determines the per-plugin physical file and owns its migration ledger.
- At audit time, [Memory database preparation](../../../branespace/app/services/memory/provider_databases/commands.py)
  imported the private SQLite controller directly. It now composes typed
  selected-store corpus operations. At audit time the plugin's
  `memory/migrations/001_memory.sql` stored retained text/vectors and
  `003_memory_manager.sql` stored deletion/idempotency records. Those private
  migrations have since been removed; see the current checkpoint below.
- At audit time, `branespace/app/services/relevance/runtime/database.py` sealed
  a private SQLite file. That helper is now retired; current
  [query composition](../../../branespace/app/services/relevance/query/local_execution.py)
  uses selected-storage interfaces. The original
  `relevance.local_vector/migrations/001_local_vector_relevance.sql` schema
  included vector bytes and exact recovery evidence. Its foreign keys linked
  private generations/operations, not the selected Core message or record tables.
- [Message content writes](../../../branespace/app/services/agents/conversations/messages/message_graph.py)
  use `store_text_blocks_content` and `LocalObjectStore`. The
  [domain-record commands](../../../branespace/app/services/extensions/domain_records/commands.py)
  write canonical JSON to the same file store. Hash checking and canonical source
  validation are present; they are not cross-database foreign keys.
- [Artifact import](../../../branespace/app/services/artifacts/commands.py) and
  [managed service composition](../../../branespace/app/runtime/managed_service/composition.py)
  also use the local file store. This part remains appropriate for physical files.
- [Local snapshot inspection](../../../branespace/data_layer/sqlite/database/snapshot_inspection.py)
  knows about Core and plugin SQLite files. The
  [managed backup format](../../../branespace/app/runtime/storage/backup_archive.py)
  explicitly pairs a native DB archive with an object manifest. Database-only
  restore cannot be advertised as a complete physical-file restore.
- Representative additional durable local records:
  [Adobe PDF](../../../../branespace_plugins/skill.adobe_pdf/skills/adobe-pdf/adobe_pdf.py),
  [Mailopoly](../../../../branespace_plugins/skill.mailopoly/skills/mailopoly/mailopoly_store.py),
  [Zoom](../../../../branespace_plugins/skill.zoom/skills/zoom/zoom_store.py),
  and the audited `skill.higgsfield/skills/higgsfield/hf_store.py` working-tree source
  (not present in this paired plugins checkout).
- Native endpoint custody:
  [Signal](../../../../branespace_plugins/channel.signal/signal_channel/devices.py),
  [WhatsApp](../../../../branespace_plugins/channel.whatsapp/whatsapp_helper/auth_state.mjs).
  Browser custody:
  [bindings](../../../shell/web/src/browserBindings/browserBindingStore.ts),
  [artifact journal](../../../shell/web/src/host/workspace/managed/artifactJournal.ts).

## Integrity and migration obligations

1. Every instance-owned relational record, including plugin-private records, uses
   the selected database. SQLite selection means one instance database, not one
   SQLite database per plugin. Namespaces preserve logical ownership.
2. Persist stable target identities, versions, tenant/space, history and generation
   together with vector rows. Enforce valid references and relational constraints
   through the owning storage adapter; retain fresh authorization and deletion
   checks. Physical co-location alone does not create integrity.
3. Native nearest-neighbor support is an adapter capability with tested version,
   extension/edition, dimension and distance requirements. An unsupported target
   must be reported; it cannot authorize a hidden SQLite fallback.
4. Preserve complete Memory/relevance records, exact vector descriptors and
   unresolved dispatch receipts. A migration must not relabel vectors, re-embed
   data, resend a message, or rerun an external operation.
5. Copy and validate while writers are stopped or fenced. Record migration
   progress and cutover in selected storage. Retain the old material as protected
   recovery input until verified; after cutover it is not another live database.
6. For physical files, the database owns metadata and reference/lifecycle state,
   while the file-store adapter owns byte publication, verification and deletion.
   A database transaction cannot atomically commit a filesystem or future S3/R2
   write. Preserve explicit publication/reconciliation and uncertain outcomes.
7. Test database-only recovery for relational state, and database-plus-file-store
   recovery for the whole instance. Include deletion/tombstones, history fencing,
   missing files, interrupted copy, isolation and duplicate-effect prevention.

## Completion evidence still required

This audit closes the initial ownership inventory, not the correction. At this
baseline none of the five adapters implements the unified boundary end to end.
The correction needs focused fresh-instance and migrated-instance tests on each
engine, followed by a disposable integrated workflow. Static scans or existing
Core-adapter conformance results cannot establish that outcome.

Keep native credentials, external integrations and physical files in the documented
recovery inventory. No blanket claim that all data lives in one database should
hide those intentional boundaries. No source changes, release repins or exhaustive
product suites were part of the read-only inventory.

## Relational review started after the placement audit

The exact-byte database port is a placement/atomicity step, not a normalized
command or domain model. Initial field-level inspection found:

| Owner | Existing relational facts | Missing review or constraint |
| --- | --- | --- |
| Pending inputs | Input/conversation identity, revision, state, position, turn links, event reference | Execution family, exact profile/version selection, text-block order and attachment-version references remain inside captured JSON. Model them through the command owner, including historical revisions and schema constraints. |
| Scheduled tasks | Definition/event identity, current schedule and occurrence rows, unique definition/due time | Definition parent/content and several occurrence session/turn IDs lack native foreign keys. Schedule title, recurrence, captured execution selection and text blocks remain in JSON. |
| Structured content port | Immutable body digest and byte length, parent/body references with foreign keys | Exact representation custody does not define the relationships within a command or business document. Do not mistake its two tables for the completed relational model. |
| Domain records | Stable/version branes, current revision, lifecycle, source-event references | Plugin-declared typed fields and relationships need owner-specific modeling; label/summary search projections do not replace the complete business record. |
| Memory and relevance | Core-owned source identities plus existing private provider tables | Source/version/history/generation relationships must become enforced same-database references, alongside native vector persistence and query paths. |

A disposable SQLite probe inserted a `scheduled_task_definitions` row with a
real event ID but nonexistent schedule and content IDs; the database accepted it.
The probe transaction was rolled back. The corresponding fresh-schema DDL in all
five adapters also lacks those two foreign keys. This is a demonstrated integrity
gap; no live data was inspected or altered by the probe. Native application-level
currentness checks do not make the absent constraints exist.

Proceed with fresh schemas and typed owner contracts, checking candidate keys,
functional dependencies, foreign keys, deletion/retention and transactional write
order. Avoid an EAV replacement for a proper model. Retain canonical event
semantics and explicitly derived projections. Do not build a legacy-data importer
or spend time making the old development home compatible with the new schema.


## Fresh-schema correction checkpoint — 2026-10-16

The schedule parent/body gap above now has a focused correction on the isolated
R&D branch: the selected writer creates the parent and retained body before its
definition, and native foreign keys enforce their exact relationship and the
current schedule's definition ownership. Focused cases passed on SQLite,
PostgreSQL, Oracle and MySQL; SQL Server is implemented but not executed here.
See [the R&D checkpoint](structured-content-rd.md#fresh-schedule-relationship-checkpoint--2026-10-16)
for commands and scope.

The relational review also found that schedule history can retain conversation
and turn IDs after the conversation deletion owner removes those branes. Their
lifecycle needs a coordinated correction before enforcing the remaining foreign
keys. This remains part of fresh-schema correctness, alongside command-field
normalization and Memory/vector and operation-ledger ownership. It is not a reason
to build legacy imports or preserve the existing dev database.


The managed queue's command content now has normalized native profile-revision,
text-block and attachment/version relations in all five fresh schemas. Reads
reconstruct those rows instead of reading the JSON encoding. Four focused cases
passed on each of SQLite, PostgreSQL, Oracle and MySQL, plus real HTTP and Engine
workflows; SQL Server remains unexecuted. See the [managed command checkpoint](structured-content-rd.md#normalized-managed-command-checkpoint--2026-10-16).
The shared pending-input current row now has its exact input/content foreign key
in all five fresh schemas. Both personal and managed writers publish the required
content before projecting the input, within the same selected transaction.
Application owners use storage interfaces; database SQL and transaction details
remain in the native adapters. Focused interface, integrity, rollback, HTTP and
Engine checks pass; see the [pending-input checkpoint](structured-content-rd.md#pending-input-reference-checkpoint--2026-10-16)
for native coverage and recovery limits. No dev reset or live migration has
occurred. Personal/scheduled command fields, business records, Memory/vectors and
operation ledgers remain part of the unfinished correction.

The next R&D slice adds a typed message-vector store to all five selected storage
adapters, with native message/content/Job relationships, immutable facts and
transactional bulk publication. Twelve shared cases passed on each of SQLite,
PostgreSQL, Oracle and MySQL; SQL Server native execution remains unrun. This is
storage custody, not a runtime cutover or ANN implementation. The relevance and
Memory plugin splits above still require integration and removal. See the
[message-vector checkpoint](message-vector-storage-rd.md) for exact scope and
verification evidence.

The operation-journal dependency now also has selected-storage implementations
behind one typed interface in all five adapters. It retains operation identity,
dispatch/receipt/recovery state and native Job relationships, and shares the
message-vector writer transaction. Eleven focused cases pass on SQLite,
PostgreSQL, Oracle and MySQL; SQL Server native execution remains unrun. This
still does not switch the relevance runtime away from private SQLite. See the
[journal checkpoint](projection-journal-rd.md) for evidence and remaining work.

Generation publication now also uses a typed selected-storage port, with native
Job, operation and base-generation foreign keys. Vectors, journal completion and
publication progress can commit or roll back together without promoting Core's
query eligibility. Nine focused cases passed on SQLite, PostgreSQL, Oracle and
MySQL; SQL Server remains unexecuted. See the
[generation checkpoint](projection-generations-rd.md), including the embedding
plugin/relevance owner/storage adapter distinction. Runtime cutover and removal
of the private stores remain unfinished.

Oracle's native vector serialization is now exercised through a full disposable
backup/replacement/history transition, retaining exact float32 values and lexical
terms. Its recovery catalog also checks vector dimensions and representation.
The [message-vector recovery checkpoint](message-vector-storage-rd.md#native-oracle-vector-backup-and-restoration)
records the 3 native and 69 value/boundary checks. It uses a disposable schema
profile; canonical recovery profiles, native ANN index recovery and live feature
cutover remain unfinished. The personal/scheduled command and other relational
owners listed above still require their full normalization and integration.

Steering command text and optional presenter coordinates now use normalized
selected-database fields through the personal-input port. The real worker reads
them without JSON, including edits and rollback after a caught publication failure.
Three native storage cases passed on SQLite, PostgreSQL, Oracle and MySQL;
SQL Server remains unexecuted. See the [steering checkpoint](structured-content-rd.md#normalized-steering-command-checkpoint--2026-10-17).
Ordinary/function/routing and scheduled command fields remain unfinished.
The owner also approved bounded online vector provisioning; ADR-175/161 now record
the separate operator boundary and pure-planner capability input. That approval
is not evidence that product ANN provisioning or live relevance cutover is complete.
The first [Oracle preparation checkpoint](native-vector-space-provisioning.md#oracle-preparation-checkpoint--2026-10-17)
now implements the typed operator-only preparation port, same-database Job/event
intent, native catalog reconciliation and transactional child-vector publication.
Fourteen native scenarios pass, including interrupted DDL, concurrent writers, exact
dimensions, source foreign keys and rollback. Native index construction, planner
wiring, dynamic-layout recovery and live feature cutover remain outstanding.


Memory's first selected-store persistence slice now has typed native adapters for
observation receipts, retained propositions/revisions, initial generations and
vectors. Focused real-database checks cover publication, rollback, replay,
referential integrity and scoped reads. A scoped plugin rehearsal now passes
retention, replay, pin reads and recall on SQLite, PostgreSQL, Oracle and MySQL.
The isolated branch now connects those operations to real runtime and profile
custody, and the staged plugin registers the new handlers. Mounted-runtime and
permission checks pass on SQLite without the old private database file.
Manager listing/search and exact-revision forgetting now use the same selected
store, with native tombstone/receipt references and Job-linked rebuild interlocks.
The actual manager passes mounted-runtime checks without its private file.
Revectorization now keeps shadow generations, checkpoints and promotion in the
selected database as well. The actual plugin completes the existing Job workflow
on SQLite, PostgreSQL, Oracle and MySQL; restart and cancellation checks preserve
committed batches and the old searchable generation. The rehearsal also corrected
a missed mounted-runtime argument in child embedding dispatch. Current-version
Memory recovery now has focused snapshot/archive replacement evidence on SQLite,
PostgreSQL, Oracle and MySQL. It preserves exact vector bytes, tombstones,
observation receipts and all rebuild states without settling unfinished Jobs.
This rehearsal corrected missing binary and bounded-text value support in the
PostgreSQL/MySQL archive readers. Actual first-party Memory installation and
activation now use no private migrations; retention, remount/recall and forgetting
pass on all four tested engines without a second database. Binding seals retain
the exact absence of plugin migrations. The plugin's unused private SQL,
migrations and obsolete SQL fixtures have now been removed; typed strategy tests
and selected-store integration replace them. Native Memory ANN, SQL Server
execution/recovery, remaining legacy Core facets and the complete installed
workflow remain unfinished; no live plugin activation or dev-home cutover has occurred. See the
[Memory corpus checkpoint](memory-corpus-storage-rd.md) for exact scope and
verification limits.


## Private SQL activation retirement — 2026-10-17

The ordinary activation command no longer creates or migrates a per-plugin SQLite
file. ADR-175 already requires selected-store contracts; this closes an obsolete
execution path rather than admitting feature SQL into shared tables. A real
selected-storage command test first reproduced the old behavior: a manifest with
`migrations` was activated successfully and could create private storage.

Preflight now rejects any nonempty `migrations` declaration with
`activation_private_storage_unsupported` and tells the caller to install a release
using selected instance storage contracts. Such a release cannot satisfy another
plugin's capability dependency or reuse an earlier activation event as current
runtime authority. Rejection happens before artifact staging. The final activation
owner repeats preflight inside its transaction and stores the failure in the
selected database. The application migration orchestrator and kernel migration
phase parameter are removed, so a supplied phase result cannot bypass rejection.
Manifest parsing retains the inert declaration for identity and useful diagnostics.

SQL files declared only as runtime artifacts remain inert package bytes. Their
filename does not authorize SQL execution or make an external-service integration
an instance-storage provider. The paired official catalog inventory found 13
repo-local and 49 external non-fixture manifests, all without private migration
declarations. Ordinary activation, exact artifact revision checks, stale identity
rejection and the actual Memory/relevance workflows remain covered.

Focused commands and outcomes (disposable homes and database fixtures):

- `python -B -m unittest` for the four selected SQLite activation scenarios plus
  `test_plugin_activation` and `test_plugin_activation_preflight`: 34 passed;
  one obsolete test expectation failed and passed after correction.
- CLI activation/integrity, selected SQLite CLI lifecycle, artifact activation,
  command admission and the activation import-boundary check: 42 passed. Four
  PostgreSQL activity cases were not run without their supplied fixture. Four old
  artifact test setups lacked selected storage bindings and one command fixture
  still required private SQL; all five passed after the fixture correction.
- The corrected artifact/command checks plus actual SQLite Memory and relevance
  retrieval: 8 passed, including those five corrected cases.
- Disposable PostgreSQL selected activation checks and actual Memory installation,
  retention, remount/recall and forgetting: 6 passed.
- Disposable Oracle actual Memory retention/remount/forget and automatic native
  vector preparation/publication/query: 2 passed in 65.874 seconds. All five
  temporary Oracle principals were verified absent afterward; no disposable
  PostgreSQL container remained.
- Kernel filesystem/import and SQL-layer boundaries: 3 passed. Ruff, AST parsing
  of all 15 changed Python files, diff checks, and the unchanged structural policy
  across all 10 affected parent directories passed without exceptions.

That is 95 distinct passing focused checks across the corrective runs. The TLS
PostgreSQL registration/CLI variants and the remaining legacy Memory-fence tests
were not rerun. No MySQL or SQL Server workflow, exhaustive suite, installed
rehearsal or release qualification was run for this slice.

Exact test commands (run in the isolated Core checkout; redirects omitted).
The `/private/tmp` database runners provisioned only disposable fixtures and
cleaned them up; these paths record the R&D session, not a public test interface.

Reproduction, before the correction: 1 expected failure:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest \
  tests.integration.substrate.persistence.test_runtime_storage.SQLiteRuntimeStorageTests.test_private_sql_activation_is_rejected_without_creating_storage
```

Initial focused run: 34 passed, 1 obsolete expectation error:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest \
  tests.integration.substrate.persistence.test_runtime_storage.SQLiteRuntimeStorageTests.test_private_sql_activation_is_rejected_without_creating_storage \
  tests.integration.substrate.persistence.test_runtime_storage.SQLiteRuntimeStorageTests.test_private_sql_preflight_reports_unsupported_without_creating_storage \
  tests.integration.substrate.persistence.test_runtime_storage.SQLiteRuntimeStorageTests.test_sql_runtime_artifact_is_inert_without_private_storage_declaration \
  tests.integration.substrate.persistence.test_runtime_storage.SQLiteRuntimeStorageTests.test_stale_expected_identity_has_no_artifact_or_private_migration_effect \
  tests.integration.extensions.lifecycle.test_plugin_activation \
  tests.integration.extensions.lifecycle.test_plugin_activation_preflight
```

Entrypoint regressions: 42 passed, 5 fixture failures, 4 skipped:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest \
  tests.integration.extensions.lifecycle.test_plugin_activation_preflight.PluginActivationPreflightTests.test_provider_with_missing_migration_does_not_satisfy_downstream_consumer \
  tests.integration.substrate.local_access.test_cli_plugin_activation \
  tests.integration.substrate.local_access.test_cli_plugin_activation_integrity \
  tests.integration.substrate.local_access.test_cli_plugin_lifecycle.SQLiteSelectedPluginCliTests \
  tests.integration.extensions.lifecycle.test_plugin_activation_runtime_artifacts \
  tests.integration.extensions.lifecycle.test_plugin_command_admission \
  tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_plugin_activation_requires_selected_storage_without_private_sql_adapters
```

Corrected fixtures and actual SQLite plugins: 8 passed:

```bash
BRANESPACE_MEMORY_PLUGIN_SOURCE=/private/tmp/branespace-unified-plugin-storage-20261017/memory \
BRANESPACE_RELEVANCE_PLUGIN_ROOT=/private/tmp/branespace-unified-plugin-storage-20261017 \
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest \
  tests.integration.extensions.lifecycle.test_plugin_activation_runtime_artifacts.RuntimeArtifactActivationCommandTests \
  tests.integration.extensions.lifecycle.test_plugin_command_admission.PluginCommandAdmissionTests.test_activate_admits_http_origin_through_the_existing_command \
  tests.integration.memory.provider_database.test_selected_actual_plugin.SelectedActualPluginTests \
  tests.integration.relevance.runtime.test_selected_retrieval.SQLiteSelectedRetrievalTests.test_real_query_returns_indexed_private_target
```

Disposable PostgreSQL: 6 passed:

```bash
BRANESPACE_MEMORY_PLUGIN_SOURCE=/private/tmp/branespace-unified-plugin-storage-20261017/memory \
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B /private/tmp/brane-run-native-postgresql.py \
  tests.integration.substrate.persistence.test_runtime_storage.PostgreSQLRuntimeStorageTests.test_private_sql_activation_is_rejected_without_creating_storage \
  tests.integration.substrate.persistence.test_runtime_storage.PostgreSQLRuntimeStorageTests.test_private_sql_preflight_reports_unsupported_without_creating_storage \
  tests.integration.substrate.persistence.test_runtime_storage.PostgreSQLRuntimeStorageTests.test_sql_runtime_artifact_is_inert_without_private_storage_declaration \
  tests.integration.substrate.persistence.test_runtime_storage.PostgreSQLRuntimeStorageTests.test_stale_expected_identity_has_no_artifact_or_private_migration_effect \
  tests.integration.memory.provider_database.test_selected_actual_plugin.PostgreSQLInstalledMemoryTests
```

Disposable Oracle: 2 passed:

```bash
PYTHONPATH=. \
BRANESPACE_MEMORY_PLUGIN_SOURCE=/private/tmp/branespace-unified-plugin-storage-20261017/memory \
BRANESPACE_RELEVANCE_PLUGIN_ROOT=/private/tmp/branespace-unified-plugin-storage-20261017 \
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B /private/tmp/brane-run-oracle-worker-observed.py \
  tests.integration.memory.provider_database.test_selected_actual_plugin.OracleInstalledMemoryTests.test_installed_plugin_retains_recalls_and_forgets_after_remount \
  tests.integration.relevance.runtime.test_selected_retrieval.OracleNativeSelectedRetrievalTests.test_configured_model_automatically_prepares_publishes_and_queries_native_index
```

Architecture boundaries: 3 passed:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest \
  tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_kernel_plugin_services_perform_no_filesystem_or_json_loading \
  tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_kernel_does_not_import_concrete_layers \
  tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_sqlite_code_lives_only_in_data_layer
```

The retired executor's checksum, private-file repair and migration-fence tests are
removed from activation coverage; there is no longer an admitted action with
those semantics. Standalone legacy SQLite helper coverage remains where those
helpers still have other consumers. This checkpoint does not claim that every
legacy Core facet or standalone skill-owned structured ledger has been retired,
that all adapters have native ANN, or that the installed workflow is qualified.
The live dev home was not reset, migrated, restarted or activated.


## Saved router configuration checkpoint — 2026-10-17

Router scalar configuration, ordered destination references and fallback selection
now use relational fields in all five fresh schemas. They reuse exact captured
profile revisions, with native foreign keys and canonical event verification;
no saved-router JSON read model remains. Focused behavior passes on SQLite,
PostgreSQL, Oracle and MySQL. SQL Server native execution and the wider remaining
owner review are still pending. See the [saved-router checkpoint](saved-router-storage-rd.md)
for tested scenarios, initial failures, commands, cleanup and limits. This follows
the [completed scheduled-command slice](scheduled-command-storage-rd.md); older
inventory statements above describe their earlier baselines, not a reason to
reintroduce split storage or compatibility work.


## Standalone operation-ledger conversion review — 2026-10-17

Source inspection confirms the Adobe PDF, Mailopoly and Zoom packages still
persist their own operation/review ledgers in OS-user directories. They are
skill-plus-script packages without an admitted selected-storage context. The
[conversion proposal](plugin-operation-storage.md) recommends registered runtime
capabilities and closed same-owner storage facets with per-contract normalized
models. It is proposed architecture, not implemented storage or permission to
execute any external request. The earlier one-database correction does not make
these standalone scripts compliant merely because Core's own storage is unified.


## Current business-record document references — 2026-10-17

The current Core-local business-record projection now has a composite native
foreign key from `(current_version_brane_id, content_object_id)` to its exact
`structured_content_references(brane_id, object_id)` pair in all five fresh
schemas. The existing writer already publishes that document before the current
projection in the same selected transaction. No port or permission changes are
needed. Tombstones retain their documents and historical versions as before.

The closest-interface SQLite probe first demonstrated that a current row accepted
a nonexistent document hash. The corrected shared case rejects that hash, another
retained version's document, a mismatched version/document pair, and deletion of
a current version's reference. The transaction rolls back without changing the
current record or its document. Its second record is replaced first, so an
unrelated current-version uniqueness constraint cannot mask the composite FK.

The existing private-read tests now use a read spy instead of deliberately deleting
a still-referenced document. The spy also asserts after the request that no foreign
read was attempted, so a mapped service error cannot conceal such an attempt.

Focused final results: SQLite 5, PostgreSQL 4, Oracle 3, MySQL 3, and PostgreSQL
recovery 2 distinct passing tests. The shared selectors, in
`tests.integration.domain_records.test_selected_records`, are:

```text
test_current_record_requires_its_exact_retained_content_reference
test_foreign_records_are_excluded_before_paging_counts_and_object_access
test_http_replace_tombstone_replay_and_new_endpoint_recover_durable_state
```

They ran for `SQLiteSelectedRecordTests` and `PostgreSQLSelectedRecordTests`, and
for the respective `OracleDomainRecordContractTests` and
`MySQLDomainRecordContractTests` classes in
`tests.integration.substrate.restore.<engine>.test_application_contracts`.
SQLite and PostgreSQL also passed
`test_forged_owner_projection_is_not_canonical_authority`; SQLite additionally
passed `test_projection_failure_rolls_back_graph_receipt_and_revision`.

Commands ran from this checkout with `PYTHONPATH=.` and the paired Python 3.14
executable, using `-B -m unittest -v <fully-qualified-selectors>` for SQLite and
these bounded temporary runners for the exact native selectors above:

```text
/private/tmp/brane-run-native-postgresql.py
/private/tmp/brane-run-schedule-oracle.py
/private/tmp/brane-run-mysql-retirement-observed.py
```

Database-only recovery ran with:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/brane-run-schedule-postgresql-restore.py \
  /private/tmp/brane-domain-content-restore-rehearsal.py
```

That wrapper selects exactly
`PostgreSQLRecordObjectBackupTests.test_projection_cannot_authorize_an_unattested_object`
and `test_native_restore_preserves_private_records_and_rejects_the_old_history_reader`
in `tests.integration.substrate.restore.native.test_record_objects`. Both passed
in 7.872 seconds. A valid retained document pair still cannot authorize a stale
current projection during backup. Native restore recovers current and historical
documents without physical content files and rejects the departed-history reader.
The initial recovery run correctly rejected a fixture's outdated pre-enrollment
provider; the fixture now uses its admitted operator when damaging disposable
pre-restore data. Recovery expectations were derived from an independent fresh
schema, without regenerating canonical release profiles.

Evidence is `/private/tmp/brane-domain-content-fk-*.log` (including the initial
failure and corrective reruns), `brane-domain-content-fk-structure.json`, and
`brane-domain-content-fk-oracle-cleanup.txt` in the same directory. Ruff check and
format, diff whitespace, and unchanged structural policy passed for the changed
scopes. All disposable PostgreSQL/MySQL containers were removed, and a separate
read-only Oracle query confirmed all seven exact fixture principals were absent.

SQL Server DDL is implemented but native execution remains unverified; its local
fixture startup limitation is recorded in [the router checkpoint](saved-router-storage-rd.md#sql-server-fixture-attempt--2026-10-17).
Plugin-declared business-field normalization and standalone operation-ledger
conversion remain unfinished. This constraint is not a claim that their complete
relational models are implemented. No live home reset, migration, restart,
activation, release repin, artifact rebuild or qualification occurred.


## Plugin business-field preparation review — 2026-10-17

The remaining field review found 14 current CRM/ERP record types, 123 top-level
scalar fields, eight array fields and 17 declared references. Complete local
record reads still decode their retained document. CRM reports additionally hide
query structure in a string and retain historical result identities without an
explicit reference declaration. These are remaining modeling work, not evidence
that database placement finished the correction.

The [bounded preparation proposal](../plugins/local-record-storage.md) keeps
field meaning in inert plugin declarations and places native field tables, keys,
constraints and preparation behind the selected adapter. It uses existing
exclusive maintenance authority, with activation success after exact schema
preparation, and proposes explicit historical references for saved reports.
It requires ADR-150/175 amendments before implementation; this inventory and
proposal perform no schema preparation, plugin activation or external operation.

## Private relevance implementation retirement — 2026-10-17

The unused application binding and private SQLite relevance controller have been
removed. Production indexing and querying already use selected-storage interfaces;
their real workflow tests now also assert that no `data/plugins/**/plugin.sqlite3`
file is created. This is removal of the superseded implementation, not a new
storage contract, schema change or runtime activation.

The invocation fixture had still constructed the removed `open_provider_database`
interface, and its synthetic mounted runtime had no selected-storage publication.
It now publishes a real disposable generation and binds runtime, identity,
connections and query snapshots to that same database. Connection tests retain
canonical creation/default facts and exact binding digests. Diagnostic tests use
the provider-independent storage error family. Permission, deadline, source
currentness, immutable completion evidence and uncertain-effect expectations remain.

The old raw-SQL and private-file custody tests were retired with their implementation.
Their applicable scope/lifetime, rollback, revocation and uncertainty checks are
covered by the selected provider-state and retrieval tests. Four focused replacement
checks exercise promoted-vector reads alongside a selected Core writer, concurrent
readers, mid-snapshot revocation and deadline expiry before result release. Private
SQLite migration seals and private-file hot-journal behavior are no longer relevance
runtime contracts.

Focused results: 69 distinct passing checks, using the paired Python 3.14 executable
with `PYTHONPATH=.` and `-B -m unittest -v` from this isolated checkout:

- 43 tests across `tests.unit.app.services.relevance.test_invocations`,
  `test_provider_context` and `test_authority_local_readiness`.
- One subsequently added exact selector:
  `tests.unit.app.services.relevance.test_invocations.RelevanceQueryInvocationTests.test_runtime_without_selected_storage_cannot_dispatch_or_consume_nonce`.
- Four tests in `tests.integration.relevance.runtime.test_selected_query_concurrency`.
- Eleven in `tests.integration.relevance.storage.test_provider_state.SQLiteProviderStateTests`.
- With `BRANESPACE_RELEVANCE_PLUGIN_ROOT=/private/tmp/branespace-unified-plugin-storage-20261017`,
  three selectors on `tests.integration.relevance.runtime.test_selected_worker.SQLiteSelectedWorkerTests`:
  `test_real_worker_embeds_private_message_and_promotes_durable_job`,
  `test_failed_publication_rolls_back_vectors_receipt_and_progress_together`,
  and `test_model_dispatch_does_not_hold_a_core_writer`.
- Under the same explicit plugin root, four selectors on
  `tests.integration.relevance.runtime.test_selected_retrieval.SQLiteSelectedRetrievalTests`:
  `test_real_query_returns_indexed_private_target`,
  `test_selected_query_view_is_readonly_scoped_and_excludes_model_dispatch`,
  `test_corpus_commit_after_provider_response_withholds_results_without_indexing`,
  and `test_fresh_promotion_rejects_retained_generation_and_new_query_uses_replacement`.
- Three selectors on
  `tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests`:
  `test_core_consumers_receive_ports_instead_of_native_storage`,
  `test_data_layer_does_not_import_app_bootstrap_or_surfaces`, and
  `test_kernel_does_not_import_concrete_layers`. The relevance-specific private
  SQLite import exemption was removed.

Logs are `/private/tmp/brane-retired-relevance-unit-corrected.log`,
`brane-selected-query-concurrency-corrected.log`,
`brane-selected-relevance-retirement-integration.log` and
`brane-relevance-retirement-boundaries.log` in the same directory. Earlier failed
runs are retained beside them. They showed stale fixture APIs and expectations,
not a reason to relax production storage or permission admission.

The explicit test-module map replaces the two retired modules with the selected
concurrency module. Whole-inventory validation remains blocked by **61 missing and
one stale pre-existing module assignments**, independently compared with `HEAD` in
`/private/tmp/brane-relevance-retirement-inventory-drift.json`. This patch adds no
inventory drift and does not regenerate the full inventory hashes. The six affected
code scopes pass the default structural policy; `tools/repository` passes its
existing owner-approved 1,700-line exception for the single test catalog (now 1,684
lines). No limits or exclusions were added. Ruff lint/format, Python parsing and
diff whitespace checks passed for the changed code.

All checks above are disposable SQLite R&D evidence. Native server-engine tests,
release qualification, live-home cutover and the remaining ownership/normalization
work are separate; this cleanup does not establish whole-instance completion.

The complete disposable relevance rehearsal then passed:
`PYTHONPATH=. /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m tools.development.reliability_rehearsal --plugin-root /private/tmp/branespace-unified-plugin-storage-20261017`.
It used real lifecycle/settings/HTTP/storage owners and a deterministic local
embedding fixture. The selected-store hooks replace the deleted private-database
hooks. The rehearsal now follows the existing recovery order: retire the exact
uncertain index before reviewing changed-release permissions; fresh grants and
Jobs may reuse a proved compatible base without rewriting the old uncertain record.
No production recovery or permission semantics were changed.

The run covered indexing and promotion, concurrent source changes, restart,
revocation/regrant, interrupted-operation retirement, dimension changes, query
admission, queued query completion after an indexing commit, plugin disable and
recovery, and nonempty cross-conversation results. The focused concurrency tests
separately prove promoted-vector reads while a selected Core writer remains open.
Three warm HTTP queries took 0.9740, 1.0465 and 0.9813 seconds in this disposable
SQLite fixture; these are diagnostic observations, not native-engine benchmarks.
The successful log is
`/private/tmp/brane-relevance-retirement-rehearsal-ordered.log` (exit 0).
Earlier failures and the focused recovery-order probe are retained in temporary
logs. Final review checked removed-module callers, selected-store custody,
revocation/deadline withholding, uncertainty preservation and verification scope.


## Combined Memory and relevance rehearsal — 2026-10-17

The complete disposable rehearsal now installs the unmodified first-party Memory
plugin beside conversation relevance in the same selected SQLite instance. It
uses the normal lifecycle, settings, permission and mounted-runtime owners; only
embedding and retention models are deterministic local fixtures. A missing Memory
grant rejects observation before a receipt or embedding call. An exact grant
allows retention, and recomposing the server preserves the fact without
re-embedding. Recall and the HTTP management routes read that fact; idempotent
forgetting removes it from both management and subsequent recall. Conversation
search returns the same nonempty results before and after these Memory operations.
The scenario asserts no private plugin SQLite database and no files in the
structured-content object directory.

Two initial fixture failures were preserved rather than relaxing admission. The
existing relevance rehearsal upgrades its model to an 8-dimensional successor,
so Memory setup must use the currently saved embedding selection. The combined
server also captures more plugin roots than the isolated Memory test; the shared
request helper now uses that mounted runtime's exact roots. Production model
selection and runtime-identity checks are unchanged.

The focused continuation passed, followed by a new complete run from an empty
owned directory:

```bash
PYTHONPATH=. /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  -m tools.development.reliability_rehearsal \
  --plugin-root /private/tmp/branespace-unified-plugin-storage-20261017 \
  --work-dir /private/tmp/brane-combined-instance-3b7ebaf97795

PYTHONPATH=. \
BRANESPACE_MEMORY_PLUGIN_SOURCE=/private/tmp/branespace-unified-plugin-storage-20261017/memory \
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v \
  tests.integration.memory.provider_database.test_selected_actual_plugin.SelectedActualPluginTests
```

Both commands exited 0; the focused class ran two tests. Logs are
`/private/tmp/brane-combined-instance-fresh.log` and
`/private/tmp/brane-combined-memory-helper-regression.log`. Earlier setup failures
and the successful continuation remain in `brane-combined-memory-*.log` in that
directory. The full run also retains the preceding indexing, promotion, source
change, permission, uncertain-operation recovery and dimension-change coverage.
Its three warm SQLite queries took 0.9453, 0.9533 and 1.0395 seconds; those are
synthetic diagnostics, not native-engine performance qualification.

Ruff lint/format, Python parsing, diff whitespace and the default structure checks
passed for the changed code scopes. No limits, exclusions or production checks
changed. This is a combined R&D check, not completion of plugin business-field
normalization, standalone operation-ledger conversion, native-engine verification
or release qualification. Both owned disposable instances were removed after
their logs were retained. The live dev home and main checkout were not modified.


## Memory admission fixtures use selected storage — 2026-10-17

The shared admission fixture still declared a private SQLite migration. The
activation owner correctly rejected it, so its later lifetime and identity
assertions could not run. That fixture and the revectorization pin fixture now
activate without private migrations and assert that activation creates no private
plugin database. The affected tests use typed selected-corpus reads, explicit
scope identities and the current selected-store controller. Production admission,
permission and persistence code is unchanged.

The retained checks cover plugin isolation within one database, exact mounted
home/source roots, contract and handler identity, malformed custody snapshots,
provider disable, interruption, async/control-flow failures, source-publication
reuse, read-handle expiry and withholding results after authority changes. A
poisoned unrelated file at the former private database location cannot replace a
selected-store receipt. New private migration identities injected into a sealed
binding still fail. The old private-migration source-drift test and frozen source
hashes were removed with their obsolete assumptions. The one-read and authority
boundaries are tested behaviorally; the number of internal validation calls is
not frozen to the retired SQLite controller implementation.

From this checkout, the following command passed 47 tests in 40.007 seconds:

```bash
PYTHONPATH=. /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v \
  tests.integration.memory.provider_database.test_memory_provider_database_facet \
  tests.integration.memory.provider_database.test_memory_source_discovery_reuse \
  tests.integration.memory.active_generation.test_memory_active_generation_pin_database_custody \
  tests.integration.memory.profile_data.provider_runtime.test_memory_profile_provider_database_seam \
  tests.integration.memory.profile_data.provider_runtime.test_memory_profile_exact_database_seam \
  tests.integration.memory.revectorization_storage.test_memory_revectorization_active_generation_pin_database_custody
```

Two focused `CorpusControllerTests` cases also passed with the same executable,
`PYTHONPATH=.` and `-B -m unittest -v`:
`tests.integration.memory.provider_database.test_corpus_controller.CorpusControllerTests.test_recall_and_pin_cannot_write_or_read_other_observations`
and
`tests.integration.memory.provider_database.test_corpus_controller.CorpusControllerTests.test_native_profile_and_search_are_recall_only`.
They confirm the visible typed methods do not authorize writes from a read pin or
native search from an Observe/pin operation. This is 49 distinct passing checks.
Logs are `/private/tmp/brane-memory-selected-admission-second.log` and
`/private/tmp/brane-memory-selected-read-scope-corrected.log`; the initial activation,
stale facade expectation and mistyped test-selector failures remain beside them.

Ruff lint/format, Python parsing, diff whitespace and the default structure checker
passed for the six changed scopes. No structure-policy exception was introduced.
These are focused SQLite R&D checks, not a full Memory suite or native-engine or
release qualification. Other legacy raw-SQL fixtures and the now-unused private
Memory storage implementation remain to retire. The pending business-field and
standalone-ledger decisions still limit the overall ownership correction. No live
home, main checkout, plugin source, release pin or artifact was changed.


## Agent Memory workflows use selected storage — 2026-10-17

The operation-plan and function-tool Agent fixtures now use the selected adapter's
Memory corpus interface. They no longer declare private migrations, seed private
SQLite tables, or issue SQL from synthetic plugin handlers. Their active-generation
resolvers read typed snapshots; Recall reads typed retained items, and Observe
reserves and settles its receipt through the scoped interface. Activation and the
completed workflow assert that no private plugin SQLite file exists.

The real Agent worker now completes Recall, model invocation, Observe and
conversation publication on both selected SQLite and selected PostgreSQL. The
same reopened database supplies the retained Memory proposition and the completed
Run/Move state. A second path exercises query embedding, retention inference and
document embedding with exact active-generation confirmation. Models and Memory
strategy are deterministic local fixtures; this is execution/storage coverage,
not ANN ranking, external-model or release qualification.

Initial failures are retained in the temporary logs. The old profile fixture was
rejected during activation because it declared retired private migrations. The
converted active-generation fixture then exposed two missing steps in its own
callback sequence: Recall requires one query embedding, and retention inference
invalidates the generation confirmation before document embedding. The fixture
now follows both existing rules. No production permission, currentness or
storage boundary was relaxed. The empty-generation consent fixture also uses the
typed resolver directly instead of patching private SQL source text.

Twenty-one distinct focused tests passed: 16 on SQLite and five on native
PostgreSQL. SQLite commands used `PYTHONPATH=.` and
`/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v`,
with these exact module/class selectors and method suffixes, in bounded batches:

```text
tests.integration.memory.provider_database.test_selected_profile
  (all three tests)

tests.integration.agents.function_tools.native_storage.test_memory.SQLiteMemoryTests
  test_memory_corpus_and_conversation_use_the_same_selected_database
  test_child_models_and_generation_pin_use_selected_authority_and_corpus
  test_revoked_recall_after_consent_starts_no_memory_or_model_effect
  test_lost_observe_intent_acknowledgement_never_dispatches_observe
  test_lost_observe_outcome_acknowledgement_preserves_uncertainty_without_retry
  test_wrong_history_at_observe_intent_refuses_dispatch

tests.integration.agents.function_tool_preparation.coordinators.test_memory.FunctionToolMemoryTests
  test_real_worker_recalls_into_model_then_observes_one_completed_turn
  test_native_generation_and_child_models_use_reviewed_context_consent

tests.integration.memory.operations.planning.test_memory_operation_plans.MemoryOperationPlanTests
  test_zero_one_two_plans_preserve_explicit_execution_order_and_lane_identity
  test_participant_and_plan_rederive_and_revalidate

tests.integration.memory.profile_coordination.test_stable_context_consent.StableMemoryContextConsentTests
  test_empty_review_grant_survives_first_generation_for_fresh_preparation
  test_first_generation_between_review_and_authorization_uses_fresh_exact_preparation
  test_incompatible_embedding_upgrade_cannot_review_or_reuse_stored_generation
```

PostgreSQL used the same Python executable with
`-B /private/tmp/brane-run-native-postgresql.py <fully-qualified-selectors>`.
Its `PostgreSQLMemoryTests` class ran the six native-storage selectors above
except `test_lost_observe_intent_acknowledgement_never_dispatches_observe`.
The runner started a new loopback-only `pgvector/pgvector:0.8.7-pg17` container for
each invocation and removed it in `finally`. The initial two-case run passed the
single-database workflow and exposed the child-model fixture error. The corrected
four-case run passed in 73.761 seconds, including revocation, lost outcome
acknowledgement and changed-history refusal. Unknown outcomes remain unknown;
none of these paths retries an effect automatically.

Passing results and initial failures are retained in
`/private/tmp/brane-selected-profile-*.log` and
`/private/tmp/brane-agent-memory-*.log`. The corrected SQLite child/model/planning
batch passed four tests in 16.889 seconds. Ruff lint/format, Python parsing, diff
whitespace and unchanged structural policy passed for all five changed code
scopes; the structural report is
`/private/tmp/brane-agent-memory-selected-structure.json`. No exception was added.

Other old raw-SQL Core fixtures and unused private Memory storage code remain to
retire. The pending plugin business-field and standalone-ledger decisions, native
SQL Server execution and release qualification remain outstanding. Jump Desktop
again returned `cgWindowNotFound`; no remote command ran. The live dev home, main
checkout, plugin source, release pins and artifacts were not changed.


## Private Memory SQL implementation retirement — 2026-10-17

The old `provider_database.py`, `provider_database_access.py` and
`provider_database_bindings.py` under `data_layer/sqlite/extensions/plugins`
had no production callers. They are now removed (1,724 implementation lines),
including arbitrary-SQL facades, private-file seals and migration-ledger admission.
The architecture-test exemption for that implementation is removed, and a new
check prevents those three files from returning. Ordinary Memory operations retain
the typed selected-corpus controller. Content-free active-generation filesystem
locks remain; they are runtime coordination, not a second relational store.

Five test modules coupled to private databases and two cases coupled to the old
controller's fault/finalization hooks were retired with it. Private filenames,
private migration seals, unrestricted SQL bounds and per-plugin rollback-journal
behavior no longer describe an admitted product interface. Their generic lifetime,
authority, rollback and uncertain-outcome requirements remain covered by selected
storage tests. Remaining fixture imports use `MemoryCorpusUnavailable` from the
current plugin API; no compatibility facade or old exception alias was added.
Some other historical raw-SQL fixtures still need conversion; importing them is
not a claim that their old scenarios pass.

Before removal, three focused selected-store cases passed. They establish real
concurrent reads, retained high-water visibility, control-flow rollback and lost
commit-acknowledgement behavior. After removal, the complete selected controller
and profile modules plus three architecture checks passed **24 tests** in
36.602 seconds:

```bash
PYTHONPATH=. /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v \
  tests.integration.memory.provider_database.test_corpus_controller \
  tests.integration.memory.provider_database.test_selected_profile \
  tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_private_memory_sql_implementation_is_retired \
  tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_core_consumers_receive_ports_instead_of_native_storage \
  tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_data_layer_does_not_import_app_bootstrap_or_surfaces
```

The concurrent-write test holds a real selected-database transaction while three
readers obtain only the committed Memory rows. After commit, the existing
operation still observes its captured high water; a fresh operation sees the new
rows. A separate race interrupts after native commit but before controller
finalization: the receipt persists, the frozen outcome remains unknown and no
retry occurs. At the profile boundary, lost acknowledgement also preserves the
receipt, closes the operation and records only one commit.

The installed first-party plugin and real Agent consumer then passed **four more
tests** in 21.175 seconds (28 distinct passing tests in this checkpoint):

```bash
PYTHONPATH=. \
BRANESPACE_MEMORY_PLUGIN_SOURCE=/private/tmp/branespace-unified-plugin-storage-20261017/memory \
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v \
  tests.integration.memory.provider_database.test_selected_actual_plugin.SelectedActualPluginTests \
  tests.integration.agents.function_tools.native_storage.test_memory.SQLiteMemoryTests.test_memory_corpus_and_conversation_use_the_same_selected_database \
  tests.integration.agents.function_tools.native_storage.test_memory.SQLiteMemoryTests.test_terminal_readback_keeps_independent_readers_live_with_a_waiting_writer
```

Logs are `/private/tmp/brane-memory-retirement-new-boundaries.log`,
`/private/tmp/brane-memory-retired-selected-boundaries.log` and
`/private/tmp/brane-memory-retired-installed-workflows.log`. Source search finds no
remaining imports or references to the removed controller/sealer API in Core,
tests or tools. All 12 modified test modules import; Python parsing, Ruff
lint/format and diff whitespace pass. The import/inventory report is
`/private/tmp/brane-memory-retirement-import-inventory.json`.

Only the five retired modules' inventory assignments were removed. Comparing the
same rooted categories before and after shows the existing **60 missing and one
stale module assignments** unchanged. The first comparison accidentally included
an excluded fixture-catalog test; using the repository's own category definition
corrected that diagnostic. Global test-count/digest reconciliation and the full
suite were not run. The unchanged structure policy passes for all nine changed
Python scopes. `tools/repository/test-tiers.toml` retains a pre-existing line-limit
violation, reduced from 1,684 to 1,679 lines; no exception or limit change was
introduced. See `/private/tmp/brane-memory-retirement-structure.json`.

This removes dead implementation and verifies the selected paths on disposable
SQLite instances. It does not newly qualify Oracle, MySQL, PostgreSQL, SQL Server,
public deployment or release artifacts. Plugin business-field and standalone
operation-ledger corrections remain outstanding, as do the remaining legacy test
fixtures. The live home, main checkout, paired plugin repository and release pins
remain untouched.


## Personal snapshot single-database boundary — 2026-10-17

A disposable reproduction found that local-file snapshot creation, verification
and restoration still accepted a second database at
`data/plugins/ai.branespace.fixture.snapshot_memory/plugin.sqlite3`. The saved
pre-fix observation is
`/private/tmp/brane-single-database-snapshot-before.log`. This path contradicted
ADR-175's accepted single-database correction even though current Memory runtime
operations already use selected storage.

The manifest parser and SQLite snapshot adapter now require exactly the selected
Core database. Creation and verification reject additional `.sqlite3` files under
`data` and every file in the retired `data/plugins/` layout, including renamed
payloads. Native inspection independently refuses missing, duplicate and extra
database inventory before opening any database. Old successful private-migration
history also rejects the snapshot: deleting an old private database must not make
an incomplete home eligible. No old-layout importer, migration or compatibility
shim was added. The retired plugin migration-ledger reader is removed from this
recovery path.

The original whole-home tests now keep their relational fixture in the selected
database. They retain exact row/file rollback, foreign-key integrity, private
custody, no-overwrite publication, tamper detection and source-change checks.
Focused adversarial tests additionally cover explicit and unlisted split-store
archives, renamed private payloads, duplicate/missing inventory and wrong
ownership. Actual SQLite bytes uploaded as an inert physical object still survive
the round trip; file bytes are not mistaken for a second instance store.

The following **36 tests passed** in 21.030 seconds:

```bash
PYTHONPATH=. /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v \
  tests.system.substrate.persistence.test_offline_node_snapshots \
  tests.integration.substrate.restore.custody.test_personal_snapshot_inventory \
  tests.integration.memory.revectorization_storage.test_selected_restore.SQLiteMemorySnapshotTests \
  tests.architecture.application.test_backup_storage_boundary \
  tests.integration.substrate.restore.native.test_history.SQLiteStorageHistoryTests.test_personal_profile_and_local_snapshot_do_not_adopt_operator_enrollment
```

The actual selected Memory test preserves exact corpus/vector facts, tombstones
and an unfinished rebuild, then resumes that rebuild through its normal owner.
The native-history check continues to reject operator-enrolled history under the
initial personal snapshot profile. SQL and SQLite driver calls remain in the data
layer, not the application or CLI.

The public CLI admission class passed **nine more tests** in 76.112 seconds,
including creation/verification/restoration, original local identity, live-runtime
exclusion, settled selection, inert archive handling and unchanged archive bytes:

```bash
PYTHONPATH=. /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v \
  tests.integration.substrate.restore.custody.test_application.PersonalSnapshotAdmissionTests
```

That is **45 distinct passing checks**, with logs at
`/private/tmp/brane-single-database-snapshot-checks.log` and
`/private/tmp/brane-single-database-snapshot-cli.log`. The initial five-case focused
run also passed before the new inventory checks moved into their own integration
module; those cases are not additional distinct evidence. Python parsing, Ruff
lint/format and diff whitespace pass. Ruff's first read-only lint attempt could
not write its worktree cache; rerunning with `--no-cache` passed.

The four affected Python directories and both documentation directories pass the
unchanged structure checker. The new integration module is assigned to its tier.
Existing global inventory debt remains 60 missing and one stale assignment;
full test-count/digest reconciliation was not run. The pre-existing
`tools/repository/test-tiers.toml` line-limit violation remains (1,679 to 1,680
lines for the new assignment); no exception or limit change was introduced.
Reports are `/private/tmp/brane-single-database-snapshot-structure.json` and
`/private/tmp/brane-single-database-snapshot-inventory.json`.

This is R&D evidence for the existing bundled personal SQLite snapshot format.
It does not add personal remote-database backup support or qualify native managed
restore, other database engines, packages or releases. Remaining legacy Core
facets/fixtures, standalone plugin ledgers and plugin business-field ownership
still need completion. The live dev home was not reset, restarted or migrated;
main and paired plugin checkouts, release pins and artifacts were unchanged.

## Retired Memory migration evidence — 2026-10-17

Ordinary Memory database preparation still loaded private migration SQL, and
prepared profile revalidation retained paths and called that loader at every
boundary even for an empty migration set. A focused adversarial reproduction
confirmed that ordinary preparation accepted injected nonempty private migration
evidence. The saved failing check is
`/private/tmp/brane-memory-migration-hooks-rejection-before.log`.

Both preparation paths now reject feature-owned migrations before reading SQL.
Prepared profile reuse retains only the exact provider/publication identity;
schema custody remains with the selected adapter. Each reuse still checks the
live route, activation, publication and sealed binding. The native-storage import
guard no longer exempts the private migration module, and no production consumer
imports that module. This implements the accepted ADR-175 boundary without a new
storage contract or old-layout compatibility path.

The selected-corpus fixture now starts with a migration-free manifest and proves
that no private database is created; it no longer deletes a legacy fixture DB.
The shared dependency fixture now installs its model providers before activating
Memory through the normal lifecycle. Its exact activation assertion remains in
place. Merely writing the dependency source before activation did not satisfy
the enabled-provider preflight; that intermediate failure is preserved in
`/private/tmp/brane-memory-migration-hooks-reuse.log`.

The initial focused command exercised these two modules:

```bash
PYTHONPATH=. /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v \
  tests.integration.memory.provider_database.test_selected_runtime \
  tests.integration.memory.provider_database.test_memory_source_discovery_reuse
```

All three mounted-runtime scenarios and six reuse cases passed; five reuse cases
exposed the stale dependency fixture. After correcting its activation order, the
complete reuse module and profile transaction cases passed **15 tests** in
36.495 seconds:

```bash
PYTHONPATH=. /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v \
  tests.integration.memory.provider_database.test_memory_source_discovery_reuse \
  tests.integration.memory.provider_database.test_selected_profile
```

The actual installed first-party plugin and architecture boundary passed **four
more tests** in 9.503 seconds:

```bash
BRANESPACE_MEMORY_PLUGIN_SOURCE=/private/tmp/branespace-unified-plugin-storage-20261017/memory \
PYTHONPATH=. /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v \
  tests.integration.memory.provider_database.test_selected_actual_plugin.SelectedActualPluginTests \
  tests.integration.memory.revectorization_execution.test_selected_actual_rebuild.SelectedActualRebuildTests.test_actual_plugin_rebuild_promotes_and_reconciles_without_private_database \
  tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_core_consumers_receive_ports_instead_of_native_storage
```

That is **22 distinct passing checks**. Evidence is in
`/private/tmp/brane-memory-migration-hooks-focused.log`,
`/private/tmp/brane-memory-migration-hooks-host.log` and
`/private/tmp/brane-memory-migration-hooks-plugin.log`. Retention, recall,
forgetting after remount and vector rebuild use the selected SQLite database.
Negative cases cover private SQL declarations without SQL reads, revoked
permissions, substituted bindings, changed or unreadable publications and lost
commit acknowledgements without automatic replay.

Python parsing, Ruff lint/format and diff whitespace pass. The five affected
Python directories pass the unchanged structure checker; the report is
`/private/tmp/brane-memory-migration-hooks-structure.json`. No test module was
added or retired, and global test-count/digest reconciliation was not run. The
challenge pass checked that removing SQL checks did not remove live authority
checks or make a foreign prepared release reusable.

This remains focused R&D evidence, not native multi-engine or release
qualification. The now-unreferenced production migration loader still exists
because older test fixtures import it; that fixture/backend retirement remains
open. The sealed empty migration field is also unchanged. Standalone plugin
ledgers and business-record ownership remain separate outstanding work. The live
dev home, main/plugin checkouts, release pins and artifacts were unchanged.

## Selected Memory generation fixtures — 2026-10-17

The active-generation tests still installed a private SQL migration and failed
before reaching the intended currentness checks. Their provider now activates
without migration SQL, seeds generation/vector data through the selected corpus
port, and uses the same bounded snapshot/reserve/retain/decline methods as the
installed Memory plugin. Post-scenario checks reject a private database directory.
The manager fixture no longer creates and then deletes a second database.

The original assertions remain: empty recall discloses no input; stale or revoked
bindings stop dispatch; retained facades expire; exact stored vector spaces
survive compatible release changes; stale confirmation after a committed
observation remains uncertain rather than being replayed. The retention mock now
supplies the registered structured-inference contract instead of an untyped object.
Four related selected-storage modules also stopped importing the retired migration
loader merely to assert the absence of its old database path.

Focused commands (from this isolated worktree):

```bash
PYTHONPATH=. /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v \
  tests.integration.memory.active_generation.test_memory_active_generation_pin_materialization \
  tests.integration.memory.active_generation.test_memory_active_generation_semantic_invocation

PYTHONPATH=. /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v \
  tests.integration.memory.provider_database.test_selected_runtime

BRANESPACE_MEMORY_PLUGIN_SOURCE=/private/tmp/branespace-unified-plugin-storage-20261017/memory \
PYTHONPATH=. /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v \
  tests.integration.memory.manager.test_selected_manager
```

There are **29 distinct passing checks**: 23 generation tests (32.133 seconds),
three selected-runtime cases (run alongside one overlapping generation case,
7.611 seconds), and three actual manager cases (4.082 seconds). Logs are
`/private/tmp/brane-memory-generation-fixtures-final.log`,
`/private/tmp/brane-memory-generation-pin-first.log`, and
`/private/tmp/brane-memory-generation-manager.log`. The original two activation
errors and intermediate stale mock failures are retained in
`/private/tmp/brane-memory-generation-fixtures-before.log` and
`/private/tmp/brane-memory-generation-fixtures-focused.log`.

Ruff lint/format and diff whitespace pass for the nine changed Python files.
The unchanged structure checker passes all five affected Python directories.
No test module was added or removed; no exhaustive suite or global inventory
reconciliation was run. The private migration backend still has other legacy
test consumers and is not yet deleted. This is focused SQLite R&D evidence,
not native multi-engine or release qualification. No live-home, main-checkout,
plugin-checkout, package or publication state changed.

## Tool-result snapshots in the selected database — 2026-10-19

A real typed-worker reproduction found another structured-content split:
`ToolViewResultService` retained its presentation JSON in `objects/`, while its
canonical capture and provenance lived in the selected database. Reading the
same digest through the selected structured-content port failed. A separate
reproduction showed backup rejecting the result's object-reference contract and
conversation deletion retaining the result brane. These failures are preserved
in `/private/tmp/brane-tool-result-storage-before.log` and
`/private/tmp/brane-tool-result-lifecycle-before.log`.

Capture now publishes the exact presentation bytes through
`StructuredContentStore` in the same transaction as its result brane, event and
provenance. Reads use that interface in the selected snapshot, then renew owner,
history and renderer checks before disclosure. Missing database content does
not fall back to a file, and a failed capture never replays the settled tool.
This applies ADR-175's accepted selected-database ownership; no new store,
permission, plugin contract, DDL or compatibility path is introduced.

All five native adapters account for the verified result graph and database body
during backup, without adding it to the physical-file archive. Conversation
deletion removes its result branes and references in the same transaction.
Existing database constraints reclaim the body only after its last reference;
content-free capture history remains. Physical artifacts keep their separate
file-store ownership. The existing bounded presentation contract is unchanged.

Focused verification used `/Users/ivansivak/dev/projects/branespace/.venv/bin/python
-B -m unittest` from the isolated worktree:

- `tests.integration.extensions.plugin_views.test_selected_tool_results.SQLiteCapturedToolResultTests`:
  13 initial cases passed in 60.141 seconds. Four subsequent lifecycle cases
  passed in 19.612 seconds, covering shared-body preservation, deletion rollback,
  damaged backup refusal and full native backup/recovery. The overlapping backup
  case was extended to include restoration; it is not an additional distinct test.
- The same module's `PostgreSQLCapturedToolResultTests`: 12 initial real-worker
  cases passed in 145.849 seconds; the new native roster/shared-body/rollback
  cases passed separately (3 in 35.748 seconds).
- SQLite's new native-roster case plus
  `tests.architecture.plugins.test_accepted_sandboxed_plugin_view_adr.ToolResultStorageBoundaryTests`,
  `tests.architecture.application.test_backup_storage_boundary`, and the
  `ArchitectureBoundaryTests.test_data_layer_does_not_import_app_bootstrap_or_surfaces`
  and `test_kernel_does_not_import_concrete_layers` methods in
  `tests.architecture.repository.test_import_and_core_boundaries`: 12 passed in
  5.679 seconds.
- `tests.integration.extensions.plugin_views.test_tool_result_content_lifecycle`:
  its `SQLiteResultContentTests`, `PostgreSQLResultContentTests`,
  `OracleResultContentTests`, `MySQLResultContentTests` and
  `SQLServerResultContentTests` each passed against its real native engine.
  This smaller test uses a synthetic capture graph to exercise populated native
  inventory, body/reference custody, deletion and the resulting empty inventory;
  it does not claim a full worker run on the latter three engines.

The SQL Server client's first attempt lacked an unrelated HTTP-test dependency;
that dependency was removed from the fixture before the successful run. Existing
application dependencies were not changed. Native runs used disposable containers
or uniquely owned Oracle test schemas; cleanup completed. Logs are under
`/private/tmp/brane-tool-result-*`. There are 48 distinct passing cases across
these focused selections, not an exhaustive suite or release qualification.

The final challenge pass covered same-transaction publication, duplicate and
uncertain capture outcomes, disclosure after revocation, foreign history, shared
content, deletion rollback, missing graph/body backup refusal and restored data.
Scoped Ruff, format, diff and unchanged structure checks passed. The new shared
adapter helper leaves `data_layer` at 14 immediate entries. A focused native test
module was added; global test inventory/digest reconciliation was not run.

The runtime has no remaining consumer of the private plugin SQLite migration
backend, but 18 legacy test/support modules still import it; retirement is still
open. The standalone Adobe PDF/Mailopoly/Zoom operation-ledger conversion remains
pending architecture approval. Browser-coordinated schema preparation and the
complete installed update/recovery rehearsal also remain. No benchmark,
compatibility import, release artifact, public deployment or dev-home reset ran.

## Private-store negative fixtures and activation errors — 2026-10-19

Six more test/support consumers no longer import the obsolete private SQLite
loader just to calculate a forbidden path. They assert that path's absence
directly. Twelve legacy consumers still require conversion before the backend
can be deleted; this is not a backward-compatibility layer.

The focused CLI lifecycle test exposed an unrelated composition regression:
schema-aware activation ran outside its existing CLI error presenter, so
activating a disabled plugin raised an uncaught exception. The complete activation
operation now runs inside that presenter, preserving its error handling and
single-attempt behavior. The maintenance gate, preparation and restart logic are
unchanged.

Focused commands used `/Users/ivansivak/dev/projects/branespace/.venv/bin/python
-B -m unittest -q` with these selections:

- `PluginCommandAdmissionTests.test_activate_admits_http_origin_through_the_existing_command`
  in `tests.integration.extensions.lifecycle.test_plugin_command_admission`;
  `SQLiteSelectedPluginCliTests` in
  `tests.integration.substrate.local_access.test_cli_plugin_lifecycle`;
  `SQLiteRuntimeStorageTests.test_stale_expected_identity_has_no_artifact_or_private_migration_effect`
  in `tests.integration.substrate.persistence.test_runtime_storage`;
  `tests.integration.memory.revectorization_execution.test_initial_profile_context`;
  and `MemoryProviderDatabaseFacetTests.test_source_only_contract_steward_admits_selected_corpus`
  in `tests.integration.memory.provider_database.test_memory_provider_database_facet`:
  seven passed and one exposed the CLI regression, retained in
  `/private/tmp/brane-private-loader-negative-fixtures.log`.
- The failing CLI lifecycle case, then `InstalledRecordPreparationTests` and
  `ServerUpdatePreparationTests` from
  `tests.integration.onboarding.test_server_update_preparation`: all 14 passed
  after the correction, in 19.700 seconds. The log is
  `/private/tmp/brane-plugin-activation-cli-followup.log`.

These are 21 distinct passing local cases. The two embedded PostgreSQL subprocess
programs compile; their native TLS scenario was not rerun for the path/import-only
change. Ruff lint/format, diff checks and the unchanged structure checker pass
for all eight affected Python directories. Review confirmed that errors still
pass through the existing presenter, startup admission remains outermost, and
no failed activation is retried. The Windows eligibility change is awaiting its
native run and is not counted as Windows evidence. No exhaustive suite,
benchmark, release qualification, package repin or live-home change ran.

## Vector and CLI Memory fixtures use selected storage — 2026-10-19

The rebuild-start fixture now seeds a complete synthetic vector descriptor,
observation, generation and item through `MemoryCorpusStore`. Its pin resolver
uses the public scoped snapshot, and its manifest no longer declares private
SQL. The reacquisition tests no longer need to rewrite that fixture at runtime.
The real CLI response-construction scenario now checks its declined observation
in the selected database and refuses a private plugin directory.

The real Local Vector release-reuse scenario now inspects selected message and
record vectors. Its CRM comparison retains exact record version, facet identity,
content identity and vector bytes across the successor generation. Seeded
conversation messages have a valid terminal cancellation instead of orphaned
accepted-turn events; the latter correctly prevented idle schema preparation.
No production idle check was relaxed. These changes remove three more direct
imports of the private migration backend; nine test/support importers remain.

Focused commands used `/Users/ivansivak/dev/projects/branespace/.venv/bin/python
-B -m unittest -q`:

- `tests.integration.memory.revectorization_lifecycle.test_memory_revectorization_start_commands`
  and `tests.integration.memory.revectorization_execution.test_memory_revectorization_reacquisition`:
  **37 passed in 31.916 seconds**.
- With `BRANESPACE_RELEVANCE_PLUGIN_ROOT=/private/tmp/branespace-unified-plugin-storage-20261017`,
  four `EmbeddingReleaseReuseWorkflowTests` cases in
  `tests.integration.relevance.context.test_embedding_release_reuse` passed in
  46.321 seconds: `test_compatible_release_reuses_promoted_vectors_then_incremental_growth_and_restart`,
  `test_unchanged_domain_source_settings_save_reuses_vectors_with_fresh_grants`,
  `test_vector_dimension_change_requires_explicit_reindex`, and
  `test_provider_upgrade_cannot_restart_an_unknown_partial_generation`.
  The CRM case passed again in 16.841 seconds after strengthening the exact
  version/facet comparison. The recovery-required diagnostic in this selection
  belongs to the intentional unknown-outcome scenario.
- `tests.system.agents.runs.response_construction.test_cli_memory_runtime`:
  **one passed in 3.408 seconds** through the real CLI and bound Memory lane.

There are **42 distinct passing cases**, not a whole-suite or release result.
The initial private-table/activation failures, intermediate synthetic-active-turn
failure and final results remain in `/private/tmp/brane-reuse-selected-*`,
`/private/tmp/brane-revector-fixture-*` and `/private/tmp/brane-cli-memory-selected-*`.
Scoped Ruff lint/format, unchanged structure and diff checks pass. The challenge
pass checked precise generation/version comparisons, real selected-store receipt
readback, valid idle evidence and preservation of revoked/unknown outcomes.
No compatibility import, performance measurement, artifact rebuild, native
multi-engine run or live-home change was part of this fixture correction.

## Observation transactions use the selected corpus — 2026-10-19

The Memory Observe invocation fixture now activates without private SQL and uses
the public scoped reserve/retain/decline interface. Its ordinary retained path
stores the deterministic embedding response's exact descriptor and float32 bytes;
fault modes use explicit synthetic vectors without adding model calls. Selected
observation and proposition rows replace assertions against `observed_items` in a
second database. Every inspected outcome rejects a private plugin directory.

All 22 invocation cases pass, preserving denied persistence, callback revocation,
cross-thread and recursive-use rejection, rollback, sticky child failures,
uncertain committed outcomes, exact child inputs and content-free audit facts.
Retained proposition text is deliberately present in the selected corpus; system
instructions, retention candidates and embedding request text are still absent
from durable host facts and unretained database content. This removes one more
private-migration backend importer; eight test/support modules still import it.

The focused reproduction failed before handler dispatch because activation
rejected its old migration declaration. Three initial selected-store cases then
passed in 8.167 seconds, followed by all 22 in 38.730 seconds. Those runs exposed
fixture reader-lifetime warnings. A forced-GC allocation trace located retained
mounted-currentness readers, and the fixture now stops its mounted runtime before
its temporary directory closes. The final runner loaded
`tests.integration.memory.observation.test_memory_observe_invocation` through
`unittest.defaultTestLoader` using the project Python 3.14 with `-B`, captured
`ResourceWarning`, and forced GC after completion: **22 passed in 38.773 seconds,
zero resource warnings**. Logs are `/private/tmp/brane-observe-selected-before.log`,
`/private/tmp/brane-observe-selected-first.log`,
`/private/tmp/brane-observe-selected-all.log`,
`/private/tmp/brane-observe-connection-origin-gc.log`, and
`/private/tmp/brane-observe-selected-final.log`.

Scoped Ruff lint/format, diff whitespace and the unchanged structure checker pass.
The challenge pass checked that uncertain effects are not retried, aborted writes
leave no corpus rows, retained callbacks fail before runtime teardown, and audit
privacy is distinguished from legitimate selected-corpus retention. No production
code, release evidence, benchmark, package, live home or public deployment changed.

## Selected-corpus fanout and scoped runtime checks — 2026-10-19

The two-provider Memory fanout fixture now reserves and retains propositions,
reads them through the selected corpus port, and uses real deterministic
embedding/generation checks. Its setup creates then forgets one synthetic item
to establish an empty generation before admission. Provider isolation is checked
inside the selected database, and no private plugin directory is permitted.
Agent coordinator and sequential callback consumers use the same fixture.

This real-interface rehearsal exposed overbroad invalidation introduced during
the selected-storage conversion: disabling an optional observer also rejected
the healthy observer's permission read, audit capture and embedding options.
Those reads now retain exact database/history custody and fresh grants while
their existing lane/route owners enforce participant currentness. Mounted bound
text embeddings use the existing scoped resolver. Declarative, unmounted
callers retain their original resolver. Generic permission reads are unchanged.
New coverage rejects foreign/missing history and foreign homes, verifies current
revocation, and confirms that the disabled lane never executes while its healthy
sibling succeeds. No approval, effect retry or runtime authority is added.

Verification used the project Python 3.14 with `-B -m unittest -v`:

- `tests.integration.memory.profile_routing.fanout.test_memory_profile_operation_fanout`,
  `tests.integration.agents.memory_aware.test_memory_aware_agent_coordinator`,
  `tests.integration.agents.runs.sequential.memory.test_callback`,
  `tests.integration.memory.operation_authority.test_selected_storage.SQLiteMemoryAuthorityStorageTests`,
  `tests.integration.models.embedding.test_bound_model_embedding_invocations`,
  `tests.integration.models.embedding.test_embedding_dispatch_checkpoint`, and
  `tests.integration.models.provider_options.test_published_model_provider_options`:
  **73 passed**, `/private/tmp/brane-selected-fanout-final.log`.
- Direct embedding's runtime-uncertainty and revoked-authority cases: **2 passed**,
  `/private/tmp/brane-embedding-direct-checks.log`.
- Memory application/runtime architecture: 28 cases passed initially; the one
  stale facade assertion was updated to include the already implemented bounded
  `prepare_initial(generation=...)` interface and passed separately. Bound
  embedding architecture: **5 passed**. Logs are
  `/private/tmp/brane-fanout-architecture.log`,
  `/private/tmp/brane-initial-facade-architecture.log`, and
  `/private/tmp/brane-embedding-architecture.log`.

Scoped Ruff lint/format, diff whitespace and all nine affected parent-directory
structure checks pass. The challenge pass checked that currentness still runs
before child disclosure, grant revocation is read freshly, and audit/storage
ownership cannot move to another history. Seven test/support modules still
import the obsolete private migration backend. Windows native continuation,
the remaining selected-store fixture conversions and the installed lifecycle
rehearsal remain open. These are focused R&D results, not release qualification.

### Sequential Agent selected-corpus rehearsal — 2026-10-19

The real sequential Recall → model → Observe fixture now seeds and reads retained
Memory through the selected corpus interface. It uses an actual deterministic
embedding provider, validates the active generation, invokes the query embedding
child, and preserves the provider's content-free call log. The previous private
`memory_items` insert failed before execution; that setup and its private-path
imports are removed. Fixture seeding happens before the runtime is mounted.

The affected tests exposed one implementation error: the profile database bridge
checked corpus coordinates against the original mutable participant token, while
dispatch and audit used the captured participant snapshot. It now validates the
same captured coordinates. The existing token-substitution, cross-plugin/scope
rejection, fresh grant revocation, cancellation and uncertain-commit checks remain
effective. No new authority or persistence boundary is introduced.

The audit privacy assertion now permits the one explicitly retained proposition
only in its selected corpus column. Every other row/column, inspection result and
log remains checked for all private sentinels; transient data remains absent from
the database files. This does not exclude whole corpus tables from inspection.

Verification with Python 3.14 `-B -m unittest -v` covered:

- `tests.system.agents.runs.runtime.test_bound_memory_spine`;
- `tests.integration.agents.runs.sequential.admission.test_public_bound_preparation`;
- `tests.integration.memory.profile_coordination.test_sequential_seal_validation.SequentialMemoryDispatchSnapshotTests`;
- `tests.system.agents.runs.runtime.test_spine.SequentialAgentRuntimeSpineTests.test_private_content_stays_out_of_audit_inspection_and_logs`;
- `tests.integration.memory.provider_database.test_selected_profile`;
- `tests.architecture.memory.test_memory_operation_app_architecture` and
  `tests.architecture.memory.test_memory_runtime_boundaries`.

**53 passed in 101.030 seconds**, recorded in
`/private/tmp/brane-sequential-selected-final.log`. The earlier failures and their
bounded traces remain in `/private/tmp/brane-sequential-corpus-*.log` and
`/private/tmp/brane-sequential-dispatch-*.log`. Ruff lint/format, whitespace, and
unchanged structure checks for all five affected source parents passed.

Five test/support modules still import the obsolete private migration backend;
runtime consumers remain zero. Their conversion/retirement, Windows native
continuation and the installed lifecycle rehearsal remain open. The Mac was
locked at the latest native-control check. No release qualification, live dev-home
reset, performance benchmark or public deployment was performed.

### Selected Memory transaction lifetime — 2026-10-19

The 24 profile-facet custody, rollback, interruption, release and sibling-isolation
cases now use typed selected-corpus transactions and retained items instead of
private SQL. Their grant setup also uses the selected session interfaces.
The first run passed assertions but exposed idle native sessions left open when
another thread revoked an operation before its next callback. A focused real
SQLite regression reproduced both the before-first-callback and between-callback
cases. Each callback now borrows and returns its session on the same thread;
operation high-water, generation, authority and outcome custody remain intact.
No connection is closed from a foreign thread and no uncertain effect is retried.

Python 3.14 `-B -W always::ResourceWarning -m unittest -v` ran
`tests.integration.memory.profile_data.operation_facets.test_memory_profile_operation_database_facets`,
`tests.integration.memory.provider_database.test_selected_profile`,
`tests.integration.memory.provider_database.test_corpus_controller`, and
`tests.integration.memory.provider_database.test_selected_runtime`:
**49 passed in 181.040 seconds, zero resource warnings or ignored exceptions**.
Evidence is `/private/tmp/brane-profile-facets-lifetime-final.log`; preceding
failures remain in `/private/tmp/brane-profile-facets-*.log` and
`/private/tmp/brane-memory-idle-session-before.log`. Ruff, whitespace, and unchanged
structure checks for the three affected parents pass. The challenge pass retained
commit/rollback uncertainty, current grant checks, callback/thread isolation,
bounded high-water reads, and rejection of substituted coordinates.

Four direct importers of the obsolete private migration module remain: its own
test and three helpers belonging to rejected ADR-120's test-only proof. A separate
active-generation fixture still had indirect private-helper references; its
selected-interface conversion is in progress. These are focused R&D results.

### Selected Memory plan admission — 2026-10-19

Active-generation compatibility and inert-admission cases now seed and inspect
real selected-corpus generations through typed storage interfaces. A retained
facet is checked through `snapshot()` after expiry, without private SQL. The old
byte-for-byte source hash test was retired: it pinned the pre-conversion
implementation rather than a contract. Behavior checks still cover exact routes,
vector-space drift, inert admission, disclosure custody and lifecycle changes.
Two multi-lane cases now commit an actual plugin disable; an unloaded source edit
does not replace the admitted runtime release under ADR-016/118/159.

These checks also reproduced a real exact-route regression. Set membership used
value equality and therefore accepted an identity-distinct provider descriptor.
Revalidation now requires the captured descriptor itself, consistently with the
other captured route references. The Memory and retention-model replacement
cases fail before any semantic callback or external effect.

Python 3.14 `-B -m unittest -v` ran:

- `tests.integration.memory.profile_routing.plan_admission.test_memory_profile_scoped_plan_admission`
- `tests.integration.models.embedding.test_model_embedding_cross_seal_identity`
- `tests.integration.models.embedding.test_model_embedding_profile_scoped_route_currentness`

**43 passed in 75.149 seconds**. Evidence is
`/private/tmp/brane-profile-pin-selected-final.log`; the preceding failures are
in `/private/tmp/brane-profile-pin-selected-regression.log`. Scoped Ruff, format,
whitespace and the unchanged structure checker passed for the runtime loading,
plan-admission and Memory-provider support directories. This is focused R&D;
no release or compatibility evidence was regenerated.

### Private migration backend and rejected prototype retired — 2026-10-19

Removed the unreferenced `data_layer/sqlite/extensions/plugins/migrations.py`
backend, its private-database tests, and ADR-120's isolated Gate-A prototype and
fixtures. ADR-120 is Rejected and explicitly never acquired implementation
authority; its historical decision remains unchanged. Current ADR-121 Memory
behavior is exercised by the selected-corpus admission, transaction, Agent and
runtime tests above. No compatibility bridge or second database is retained.
Repository source/test/tool search now finds no import of the removed backend
or reference to the retired Gate-A modules. Architecture guards that forbid the
old migration entry points remain in place.

The five retired test-module assignments were removed. A read-only inventory
comparison found no stale assignments and no change to the 97 already unassigned
modules; complete inventory/digest reconciliation remains unrun. The unchanged
structure checker passes the affected adapter, lifecycle-test and system-Memory
parents. The existing `tools/repository/test-tiers.toml` line-limit violation
shrinks from 1,706 to 1,701 lines and remains a known repository issue.

Python 3.14 `-B -m unittest -v` ran the loaded-source/publication scenario in
`tests.integration.memory.provider_database.test_memory_source_discovery_reuse.MemorySourceDiscoveryReuseTests.test_source_edits_remain_inert_but_selected_publication_invalidates`,
`tests.architecture.plugins.test_runtime_activation_boundaries`, and
`tests.architecture.memory.test_memory_runtime_boundaries`: **25 passed, two
failed in 11.122 seconds**. The relevant private-migration and Memory boundaries
pass. The failures expose existing unlisted native backup/desktop subprocess
owners and a worker diagnostic importing an application service; neither is
caused by module retirement, and both are tracked for correction next.
Evidence is `/private/tmp/brane-memory-retirement-boundaries.log`.

Standalone integration receipt conversion still awaits its separate architecture
approval. Browser-coordinated schema preparation and the full installed update/
recovery workflow remain unfinished. Native Windows continuation remains blocked
by locked Mac controls. These results are focused R&D, not release qualification.

### Runtime boundary closeout — 2026-10-19

The two architecture failures above are corrected. The subprocess-only allowlist
now names the existing MySQL/SQL Server native archive owners, desktop OS-manager
and bundle helpers, Linux ABI observation and Windows command-line quoting.
Dynamic plugin loading remains forbidden there; no general subtree exemption was
added. These owners implement the already accepted storage and desktop boundaries.

Worker failure diagnostics now belong to `app/runtime/agent_worker/diagnostics.py`.
The parent worker no longer imports the higher-level sequential application
service to log a failure. The service and worker share bounded host-location and
closed database-error capture; application-only stage and Memory interpretation
remain in the service. Diagnostic failure cannot prevent worker termination or
change effect classification. Windows-style paths normalize to relative module
coordinates without disclosing absolute host paths or exception contents.

Python 3.14 `-B -m unittest -v` ran
`tests.architecture.plugins.test_runtime_activation_boundaries`,
`tests.integration.extensions.runtime_agents.test_worker_failure_diagnostics`,
`tests.unit.agents.runs.test_sequential_agent_worker_host_session`, and
`tests.unit.app.services.agent_sessions.test_function_tool_start_diagnostics`:
**61 passed in 7.525 seconds**, recorded in
`/private/tmp/brane-runtime-boundaries-complete.log`. The real worker scenarios
cover callback failure, transport failure, diagnostic failure, terminal evidence
and closed diagnostic content. Windows path syntax is a synthetic check, not a
new native-Windows execution claim. Scoped Ruff, formatting, whitespace and the
unchanged structure checker pass for all six affected parents. No product suite,
benchmark or release-qualification gate was run.

### Installed personal backup lifecycle — 2026-10-19

The public `backup create` command now coordinates an already registered personal
instance through the existing native idle-preparation protocol. It holds exact
registration and selected-store checks, postpones busy/unavailable work before
capture, settles ordinary service shutdown, and retains runner and storage
maintenance exclusion through selected-adapter database/file publication. Only a
previously running instance restarts. A known invalid destination is rejected
before pausing. First installed capture uses independent private recovery custody
beside its native registration; previously enrolled custody is retained. The
stopped unregistered CLI path and separately reviewed restoration remain intact.

The macOS native app has a `Back up…` action with destination selection and an
optional database-tools directory. Its private command binds the exact app
selection and returns closed presentation data. Backup completion and failed
restart remain distinct: the retained manifest is reported even when restart
requires attention. Unknown stop/capture does not replay or report completion.
No SQL, driver or backup format moved into lifecycle/UI code.

Python 3.14 `-B -m unittest -v` ran
`tests.integration.substrate.restore.sqlite.test_personal_cli`,
`tests.unit.app.desktop.test_cli`, and
`tests.architecture.application.test_desktop_service_boundary`:
**59 passed in 73.743 seconds**, recorded in
`/private/tmp/brane-installed-backup-regression.log`. The installed scenarios use
real Core, native control, selected SQLite, physical files and a reopened Core;
the OS service-manager actions and release-file validation are fixture seams.
Checks cover busy intake, changed registration, competing runtime, uncertain
stop/capture, existing destination/custody and failed restart. The subsequent
native-tools forwarding check passed separately in
`/private/tmp/brane-native-backup-tools.log`.

`xcrun swiftc -typecheck -swift-version 5 -framework AppKit
-import-objc-header tools/web_shell/native/application_lease.h
tools/web_shell/distribution/DesktopApp.swift` passed with a disposable module
cache; output is `/private/tmp/brane-desktop-backup-typecheck.log`. Scoped Ruff,
formatting, whitespace and unchanged structure checks pass for all eight code
parents. The challenge pass added pre-stop destination rejection and native-tool
selection without broadening PATH. Actual OS-managed stop/restart and visual app
interaction remain unverified for this slice; Mac controls currently report
locked. No signed bundle, release pin or canonical qualification was rebuilt.

### Code-only selected-storage update admission — 2026-10-19

The native updater can now admit an exact inspected candidate under its already
held exclusive storage custody when the migration catalog has no pending schema
work. The candidate and current selection are revalidated at admission; the typed
inspection binds the same store, destination, namespace, revision and migration
digest. The existing adapter maintenance/publication implementation remains the
only database writer. No engine SQL or driver access was added to the coordinator.

A completed exact admission can be observed without invoking maintenance again.
An unpublished intent remains recovery-required and is not replayed by this
operation. Schema-changing candidates, including reviewed forward migrations,
remain refused here until the update's demonstrated backup/recovery prerequisites
are integrated. This implements one storage step, not a complete Update button or
package-manager workflow; application verification, replacement custody,
registration/restart and their combined rehearsal remain separate outstanding work.

Python 3.14 `-B -m unittest -v
tests.integration.substrate.restore.custody.test_update_inspection.SQLiteUpdateInspectionTests`
ran **17 tests, all passed in 84.412 seconds**. Disposable old/new source copies
and real SQLite admission verify successful code-only updates, exact completed
readback, expired custody, candidate drift, required backup refusal and lost
publication without replay. Explicit separate maintenance reconciles the saved
interrupted intent. Evidence is `/private/tmp/brane-update-admission.log`.
`tests.architecture.application.test_desktop_service_boundary` passed **10 tests
in 0.021 seconds**, recorded in `/private/tmp/brane-update-admission-boundary.log`.
Ruff, formatting, whitespace and unchanged structure checks pass for the two code
parents. The challenge pass checked exact scope/intent consistency, private native
ownership, canonical admission readback and refusal of unsettled work. Other
native database engines and installed package replacement were not exercised by
this slice. These are focused R&D results, with no release or performance gate.

### Native application-update completion — 2026-10-19

The macOS application guard now accepts an explicit completion command after
rechecking the entire replacement bundle against its exact candidate fingerprint.
It durably records the exact update intent before removing the startup hold.
An interrupted acknowledgement can be inspected through the same exact resume
request without repeating replacement or modifying the receipt. A receipt alone
does not override a pending update, altered candidate, changed registration digest
or installation owner. Partial, indirect, writable or conflicting receipts remain
repair-required. Failed persistence reports an unverified result; subsequent
inspection distinguishes a retained hold from an observed completed release.

This is application-file custody only. The trusted owning installer must still
verify publisher/compatibility and settle private consumers and selected storage
before requesting completion. No public Update action or complete package-manager
workflow is connected by this slice. Private runtime/storage handoff, full update
orchestration and restart remain outstanding.

Python 3.14 `-B -m unittest -v
tests.unit.release.web_shell_delivery.test_native_application_guard` passed
**25 tests in 20.021 seconds**, recorded in
`/private/tmp/brane-native-completion-regression-authorized.log`. The test compiles
and executes the actual C/Swift helper with disposable bundles, and exercises
live Core custody, interrupted guards, lost completion acknowledgements, changed
bytes/intent, invalid receipts, later pending updates and injected flush failures.
The first sandboxed run passed 23 cases and could not start the integrated Core
fixture because localhost binding was denied; the rerun used authorized loopback
access. The initial two-scenario smoke passed separately in 2.746 seconds.

The challenge pass added a receipt recheck after its persistence barrier and
tested failures both before and after hold removal. Scoped Ruff, formatting,
whitespace and unchanged structure checks passed for the three affected code
parents. No signed application, compatibility pin, exhaustive suite, benchmark or
release-qualification artifact was built. Native Jump Desktop controls remain
unavailable (`cgWindowNotFound`), so no new Windows result is claimed here.

### Backup interruption reporting — 2026-10-19

A focused regression reproduced a native backup interruption returning exit zero
with `state=stopped` through the desktop command's general foreground-shutdown
handler. Backup now returns its closed attention result on interruption. The
installed coordinator already retains its failure state and does not replay
capture. If interruption occurs during restart after confirmed capture, it now
preserves the manifest result and records `backup_restart_required`, just as for
other unconfirmed restart outcomes. No interrupted capture is promoted to a
retained backup, and no restart interruption repeats database/file publication.

Before correction, the focused native CLI regression failed (`0 != 1`), retained
in `/private/tmp/brane-backup-interruption-before.log`. After correction,
Python 3.14 `-B -m unittest -v tests.unit.app.desktop.test_cli
tests.integration.substrate.restore.sqlite.test_personal_cli.InstalledBackupCLITests`
passed **23 tests in 20.796 seconds**, recorded in
`/private/tmp/brane-backup-interruption-regression.log`. New coverage sends actual
SIGTERM through the native command during the disposable installed capture and
checks attention state, one capture attempt, no restart and restored signal
handling. The restart-interruption case verifies the retained archive through the
normal selected-storage backup verifier. Core/native control and SQLite/files are
real; OS manager and release validation remain fixture seams.

The final diff review checked pre-capture interruption, post-capture uncertainty,
closed presentation, non-replay and unchanged provider boundaries. Scoped Ruff,
formatting, whitespace and unchanged structural checks pass for all four affected
code parents. No performance, native Windows, exhaustive or qualification gate was
run for this correction.

### Exclusive storage custody through native update handoff — 2026-10-19

The settled macOS supervisor now transfers exclusive selected-storage custody
to its native update holder. Ordinary runtime and maintenance admission stay
blocked through helper exec and installer loss. This replaces the earlier R&D
holder's shared storage gate; it does not grant the holder SQL, DDL, candidate
execution or a Python maintenance token. Core/Shell children must settle through
the existing exact update protocol before this transition is attempted.

The transition uses a content-free `core-runtime-admission.lock` alongside the
existing runtime lock. Ordinary POSIX admissions share that interlock only while
obtaining their runtime/maintenance lock. The stopped updater holds it exclusively
while converting the existing storage lock. Existing readers postpone conversion;
failed conversion restores the original shared lock before reopening admission.
If even that restoration fails, admission remains closed and further export is
refused. Failed descriptor export retains exclusive custody. The native C holder
requires an already-exclusive inherited lock and refuses shared handles without
converting them. The previous unused shared-export API is removed.

This is needed because [Apple's documented `flock` conversion semantics](https://developer.apple.com/library/archive/documentation/System/Conceptual/ManPages_iPhoneOS/man2/flock.2.html)
permit releasing the old lock before acquiring the new one. The separate admission
interlock excludes cooperating entrants across that gap without serializing
ordinary runtime readers throughout their lifetime. Blank-home recognition admits
the new empty launcher bookkeeping; unknown/nonempty state remains explicit recovery.

Python 3.14 `-B -m unittest -v` ran
`tests.unit.app.development.test_storage_runtime_admission`,
`tests.integration.governance.authority.test_storage_setup_launch`, and
`tests.unit.release.web_shell_delivery.test_native_application_guard`:
**54 passed in 30.518 seconds**, recorded in
`/private/tmp/brane-native-exclusive-handoff.log`. Coverage includes a controlled
lock-conversion gap challenged by a separate Python process, live competing
readers, changed lock identity, exhausted descriptor export, ordinary setup and
the compiled C/Swift two-Core handoff. After installer loss, both real native
holders exclude new runtime and maintenance admission. No production home or
database was changed.

The challenge pass additionally injected failure of both conversion and shared
lock recovery, then proved admission remained closed. That test plus
`tests.architecture.application.test_desktop_service_boundary` passed **11 tests
in 0.018 seconds**, recorded in `/private/tmp/brane-exclusive-handoff-challenge.log`.
Ruff, formatting, whitespace and unchanged structure checks pass for all seven
affected code parents. Native Windows and Linux execution of this transition,
new-owner handle adoption, storage admission through that owner, automatic restart
and the combined update workflow remain outstanding. No benchmark, release pin,
signed artifact or qualification gate was produced.

### Receiving inherited storage custody — 2026-10-19

The replacement-side bootstrap adapter can now borrow an already-exclusive
native storage handle for one same-thread maintenance scope. It duplicates the
supplied descriptors, verifies their current user, private directory, named lock
identity and existing exclusive custody, and expires the maintenance token when
the scope ends. Closing the receiver's duplicates does not unlock the original
holder. Shared handles, unrelated open descriptions, changed paths, lost
exclusivity and privileged callers are refused. This adapter neither selects a
candidate nor authenticates an update and has no browser or plugin entrypoint.
The owning native update protocol must still serialize and authorize its calls.

Python 3.14 `-B -m unittest -v
tests.unit.app.development.test_storage_runtime_admission
tests.integration.substrate.restore.custody.test_update_inspection.SQLiteUpdateInspectionTests.test_native_code_only_admission_preserves_store_and_reconciles_without_replay`
passed **26 tests in 12.592 seconds**, recorded in
`/private/tmp/brane-native-storage-receiver.log`. A real replacement process
inherits the descriptors; both successful exit and a synthetic failure leave
ordinary runtime and independent maintenance excluded by the original holder.
The disposable old/new SQLite admission test now uses this receiver and confirms
unchanged data and exact completed readback without maintenance replay.

The challenge pass checked shared-handle refusal without implicit promotion,
another holder's lock, changed inodes, token lifetime/thread affinity, lost
exclusivity and caller descriptor ownership. Missing-home errors also remain
typed storage failures. The runtime-admission module and
`tests.architecture.application.test_desktop_service_boundary` subsequently
passed **35 tests**, recorded in
`/private/tmp/brane-native-storage-receiver-challenge.log`. Scoped Ruff,
formatting, whitespace and structure checks pass for the three code parents.
The native holder's replacement-worker transport and automatic restart are not
yet connected. Jump Desktop still returns `cgWindowNotFound`; no new Windows
result, performance measurement or release qualification is claimed.

### Backup verification under retained native custody — 2026-10-19

Personal backup verification now accepts an already-held maintenance scope,
matching capture's existing native-owner entrypoint. The ordinary CLI delegates
to the same verification after obtaining its usual stopped-instance custody.
Neither route releases and reacquires the runtime lock between database/file
capture and verification. Selected-adapter validation, independent backup
provenance, exact configuration, retained review and physical-file digests remain
required. This adds no restoration grant and does not waive schema-changing
updates' separate demonstrated-recovery prerequisite.

A disposable child process inherited the native owner's exclusive handles,
captured a real SQLite database and a 4,194,560-byte physical artifact, then
verified the complete backup. Its exit left both runtime and independent
maintenance admission blocked by the original holder. After that custody ended,
a later explicit prepare/review/apply recovery restored the original message and
file, removed a newer message from the active history and preserved the instance
identity. Corrupted archives fail verification without releasing the inherited
gate; an expired token is rejected before storage selection.

The new scenario initially failed because the inherited-verification entrypoint
was absent (`/private/tmp/brane-inherited-backup-before.log`); its first two focused
checks passed in 3.720 seconds. Python 3.14 `-B -m unittest -v` subsequently ran
`tests.integration.substrate.restore.sqlite.test_inherited_backup.InheritedPersonalBackupTests`,
`tests.integration.substrate.restore.sqlite.test_personal_restore.SQLitePersonalRestoreTests`,
`tests.integration.substrate.restore.sqlite.test_personal_cli.PersonalBackupCLITests`, and
`tests.architecture.application.test_desktop_service_boundary`:
**30 passed in 54.744 seconds**, recorded in
`/private/tmp/brane-inherited-backup-regression.log`. The tightened expired-token
challenge passed separately in `/private/tmp/brane-inherited-backup-challenge.log`.
Scoped Ruff, formatting, whitespace and structure checks pass for both code
parents. Review covered exclusion lifetime, verification-before-return, retained
provenance, separate restore authority and the unchanged adapter interface. The
complete installer handoff/restart and native Windows rehearsal remain unverified;
these are focused R&D results, not release qualification or performance evidence.

### Native holder-to-updater handle transfer — 2026-10-19

The macOS native holder now offers a private, same-user, exact-update transfer
over its existing Unix control socket. It revalidates the six retained roles
(configuration directory, installed-runtime gate, storage gate, control listener,
Core listener and Shell listener), then sends duplicates once using `SCM_RIGHTS`.
The native holder keeps its originals and records `dispatched` before the send.
A lost response, disconnected controller or partial send cannot repeat that
transfer. Read-only inspection distinguishes retained/dispatched/unavailable;
`dispatched` does not claim receipt or completed installation. The native helper
still executes no Python, DDL, file replacement or automatic restart.

The application-side receiver checks the exact generation/update/selection,
closed canonical frame and descriptor count, makes received handles non-inheritable,
and closes every received descriptor on invalid/partial responses or connection
cleanup failure. A finite response deadline bounds fragmented reads. Its owned
duplicates can feed the existing selected-storage maintenance/backup interfaces;
the owning updater must authenticate the candidate and authorize its exact plan
before dispatch. Transfer grants no release trust, storage-selection change,
permission, pairing or effect replay. The original control listener remains with
the holder until a future explicit takeover; a receiver must not start a competing
accept loop on its duplicate.

This follows [Apple's `sendmsg` semantics](https://developer.apple.com/library/archive/documentation/System/Conceptual/ManPages_iPhoneOS/man2/sendmsg.2.html):
send acceptance is not receiver-completion proof. No automatic retry is used.
The receive path explicitly accounts for ancillary truncation and closes the
returned handles before rejecting the frame.

The first native transfer/backup checks passed **4 tests in 4.878 seconds** in
`/private/tmp/brane-native-custody-receiver.log`. Python 3.14 `-B -m unittest -v
tests.unit.release.web_shell_delivery.test_native_custody_receiver
tests.unit.release.web_shell_delivery.test_native_application_guard
tests.architecture.application.test_desktop_service_boundary` then passed
**40 tests in 18.139 seconds**, recorded in
`/private/tmp/brane-native-transfer-regression.log`. The C helper compiles with
`-Wall -Wextra -Werror`; Swift is compiled and executed from disposable outputs.

The combined two-live-Core scenario was extended through native transfer and real
selected-SQLite backup. That exact scenario plus the receiver module subsequently
passed **6 tests in 13.901 seconds** in
`/private/tmp/brane-native-transfer-integrated.log`. Wrong generations/selections
cannot consume the transfer; lost acknowledgement cannot dispatch it again;
receiver closure leaves both gates and loopback ports held. The frame challenge
covers extra/wrong/truncated handles, early EOF, changed identity, invalid typed
fields and failed connection cleanup. Its **2 tests** pass separately in
`/private/tmp/brane-native-transfer-challenge.log`; the expected native ancillary
truncation warning is asserted as fixture evidence. Ruff, formatting, whitespace
and structure checks pass for all four affected code parents. No live home,
release pin, signed artifact, performance or qualification gate was changed.
Candidate-worker execution, final listener takeover, automatic restart and the
full package-manager workflow remain outstanding.

### Native receiver takeover without an acknowledgement gap — 2026-10-19

The exact macOS receiver may now retire the old native holder once it owns the
transferred resources. A private correlation token binds that request to the
single transfer. A seventh transferred descriptor is the read end of a private
completion pipe: the holder writes its completion byte only after leaving its
accept loop and closing all six original handles. The receiver continues to own
their duplicates. A lost socket reply can therefore be reconciled without
repeating takeover or admitting two control servers. EOF without that byte is
unconfirmed, including a holder crash; it never authorizes adoption. The receiver
rejects a writable pipe end, invalid correlation, wrong update and repeat calls.
Neither transfer nor takeover selects a candidate, changes registration, admits
storage, clears an update hold, pairs a browser or starts a process by itself.

The first eight focused native/transport checks passed in 8.790 seconds in
`/private/tmp/brane-native-takeover-focused.log`. Python 3.14 `-B -m unittest -v
tests.unit.release.web_shell_delivery.test_native_custody_receiver
tests.unit.release.web_shell_delivery.test_native_application_guard
tests.architecture.application.test_desktop_service_boundary` then ran 45 checks:
44 passed; the extended integration fixture incorrectly expected the guard's
incomplete-exit status after successful completion. Correcting that fixture to
use its existing successful-completion helper made the exact
`NativeApplicationGuardTests.test_coordinated_core_handoffs_retain_custody_across_installer_exit`
scenario pass in 10.089 seconds. Results are retained in
`/private/tmp/brane-native-takeover-regression.log` and
`/private/tmp/brane-native-takeover-integrated.log`; the unaffected checks were
not repeated.

The integrated scenario settles two real disposable Cores, retains exclusion
across installer loss, captures each selected SQLite backup, completes the exact
application fixture replacement, and retires both native holders while the
receivers still exclude storage admission. The native fixture separately checks
both ports remain bound, lost replies reconcile once, and crash/invalid-handle
paths do not claim success. Scoped Ruff, formatting, whitespace and structure
checks pass. Jump Desktop still reports `cgWindowNotFound`, so no additional
Windows result is claimed. Supervisor adoption/restart and the complete normal
package update remain unfinished; this is focused R&D, not release qualification.

### Confirmed native takeover into the existing supervisor — 2026-10-19

`start_web_shell` can now consume an exact, completed native takeover. It keeps
the existing installed-runtime lock, native control socket, Core port and Shell
port; it requires existing paired metadata and cannot initialize storage or
change the origin. Release verification still precedes consumption. The adopted
storage scope converts exclusive update custody to ordinary shared runtime
custody under the admission interlock, so maintenance cannot enter a non-atomic
`flock` conversion gap. A failed conversion reasserts exclusive custody without
automatically trying the transition again. The replacement can later export
custody for another settled update. Ordinary database reads remain admitted once
runtime resumes; exclusive maintenance remains excluded.

The native receiver's handles are consumed once. The supervisor owns the adopted
resources and its existing child settlement/cleanup afterward. Candidate
authentication, compatible storage admission, exact re-registration and the
update's persistent completion/attention state remain responsibilities of the
owning updater; this private entrypoint does not implement that orchestrator or
an OS-manager restart. Existing child-spawn routines moved into their process
helper module without changing commands or inherited-handle policy, keeping the
supervisor below the repository's file-size limit.

Three focused storage transition checks passed in 0.044 seconds, including a
real subprocess runtime admission, a deliberately exposed conversion gap and
failed-conversion recovery (`/private/tmp/brane-native-runtime-resume-focused.log`).
The live restart scenario uses the actual Core and packaged Shell HTTP server on
their retained listeners. It confirms HTTP and native status, unchanged
installation metadata/control-socket identity, no initial pairing disclosure,
maintenance exclusion and settled cleanup. Its release-verifier input is a
synthetic disposable fixture, so it establishes neither publisher authenticity
nor release qualification.

Python 3.14 `-B -m unittest -v` ran these six affected modules:
`tests.unit.release.web_shell_delivery.test_native_custody_restart`,
`tests.unit.release.web_shell_delivery.test_native_custody_receiver`,
`tests.unit.app.development.test_storage_runtime_admission`,
`tests.unit.app.runtime.test_web_shell_supervisor`,
`tests.unit.app.runtime.test_web_shell_supervisor_restart_safety`, and
`tests.architecture.application.test_desktop_service_boundary`.
Of **86 checks, 84 passed**; two tests still patched a helper at its old module
location. Those references were corrected. The failure-path challenge also
demonstrated that a failed socket constructor could leave an inherited duplicate
open; the Core-listener and native-control paths now close that raw handle and
report a typed launch failure. The original failing evidence remains in
`/private/tmp/brane-native-restart-invalid-listener-before.log`.

The final focused run passed **11 tests in 10.874 seconds**: the complete seven-test
native restart module, both corrected concurrent-cleanup cases, the existing
loopback-adoption test, and the new installed-lock shared-promotion refusal. The
exact case names and outcomes are recorded in
`/private/tmp/brane-native-restart-challenge.log`; the earlier affected-module
run is in `/private/tmp/brane-native-restart-regression.log`. Scoped Ruff,
formatting, whitespace and six-parent structure checks pass. Full candidate
worker orchestration, selected-database schema-changing update prerequisites,
OS service/package-manager integration and the unavailable native Windows check
remain outstanding. No performance benchmark or canonical release gate ran.

### Exact registration publication within a normal update — 2026-10-19

The same-user update owner can now publish an in-place replacement's saved
startup selection after verifying its release and exact admitted selected-store
binding. The existing registration/operator locks and exclusive storage custody
remain required. The plan binds old/new release selections, old/new storage
revisions, update and installation identities, and the inspected prior running
state. It cannot change the home, interpreter path, plugin roots, pairing/setup
options, provider, database destination or history. A Shell-only update may keep
the same admitted storage revision. No database routines or SQL moved outside
the selected storage interfaces.

The native startup definition, paired installation metadata and existing service
failure/retry state remain unchanged. A private bounded operational record is
published before the selection write. It contains hashes and identifiers, not
conversation data, credentials, database destinations or executable commands.
Ordinary login and explicit Start retain its hold; status reports an incomplete
update. A lost selection-write acknowledgement reconciles the exact saved bytes,
and a lost phase-write acknowledgement becomes readback without either write
being repeated. The inventory retains its original inspected digest while
tracking only the exact selections published under its locks, permitting more
than one saved consumer without accepting unrelated inventory drift. Inventory
custody also rejects a forked process, an expired scope and a foreign thread.

The challenge review caught an integration mismatch: ordinary login requires
the registered interpreter path, whereas the verified update worker must run
outside replaceable application files. Registration publication now calls the
existing release verifier directly after checking the paired home; that verifier
still checks the worker's installed Core/runtime against the exact release.
The installation owner remains responsible for candidate authentication and the
native guard over the replacement bundle. Ordinary login's path check is intact.

Using `/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v`:

- The final `tests.unit.app.desktop.test_selection` and
  `tests.architecture.application.test_desktop_service_boundary` run passed
  **51 checks in 1.070 seconds**; log:
  `/private/tmp/brane-registration-update-final.log`.
- `tests.integration.substrate.restore.sqlite.test_registration_update.SelectedDatabaseRegistrationUpdateTests`
  passed **one disposable integrated check in 5.275 seconds**. It uses actual
  selected SQLite inspection/admission, canonical admission receipts and saved
  registrations, including read-only reconciliation from a new inventory scope.
  Release coordinates/verifier are synthetic fixtures; this is not application
  authenticity or release qualification evidence. Log:
  `/private/tmp/brane-registration-update-integrated-final.log`.
- The earlier affected-module run selected `test_selection`, `test_runner`,
  `test_management` and `test_cli` under `tests.unit.app.desktop`, plus
  `tests.unit.release.web_shell_distribution.test_desktop_app`: **87 of 89 passed**,
  with two local socket cases denied by the sandbox. Both exact cases passed
  outside the sandbox in **6.226 seconds**: `DesktopCommandLauncherTests.test_failed_native_exec_keeps_original_gates_and_does_not_repeat`
  and `DesktopCommandLauncherTests.test_stopped_real_core_execs_native_holder_and_preserves_instance_custody`.
  Logs: `/private/tmp/brane-registration-update-regression.log` and
  `/private/tmp/brane-registration-native-regression.log`.
- The initial integration invocation also discovered eleven imported maintenance
  tests; all twelve passed in 119.940 seconds. The fixture import was changed to
  a module alias to keep future runs bounded to the intended single test. Original
  log: `/private/tmp/brane-registration-update-integrated.log`.

Scoped Ruff, format, whitespace and seven affected-parent structure checks pass.
`xcrun swiftc -parse tools/web_shell/distribution/DesktopApp.swift` passes. No
release artifact was rebuilt, no compatibility inputs were repinned, and no
performance benchmark ran. The new publication phase deliberately keeps the
hold until the owning updater can prove complete package completion and managed
restart or explicit repair. That final coordinator, schema-changing update
backup prerequisites and native Windows checks remain outstanding. The dev home
and main checkout were not changed.

### Interrupted-update interference and recovery prerequisite — 2026-10-19

An actual disposable SQLite backup at revision 1 became unverifiable after a
code-only `storage-maintain` admitted revision 2 with zero forward migrations.
`verify_personal_backup` rejected the earlier exact revision; no archive bytes
or selected database identity changed. The reproduction is retained at
`/private/tmp/brane-backup-after-update-before.log`. The bounded forward-recovery
proposal in `../platforms/personal-desktop-lifecycle.md` (section “Restore a
pre-update backup into the selected version”) remains **Proposed** pending owner
approval. No cross-revision restore or schema-update backup gate was relaxed.

Independently, two focused reproductions showed that standalone re-registration
could overwrite an unfinished normal update's selection/state, and ordinary
Resume could stop its foreground before Start eventually rejected the pending
update. The original failures are in
`/private/tmp/brane-update-interference-before.log`.
The existing exact private update record now excludes ordinary desktop
re-registration, storage review, startup registration/removal, standalone app
replacement, backup and registered plugin schema preparation before their
effects. Read-only app status projects the incomplete update instead of offering
the separate standalone review. A missing selection file cannot turn a held
update into an unregistered backup/schema-preparation fallback. Stop remains
available; none of these paths clears the owning update's record or repairs it
implicitly. The update coordinator's eventual completion/repair still owns that
transition.

Using the checkout's Python 3.14 environment with `-B -m unittest -v`, the affected
modules `test_app_update`, `test_application`, `test_management`,
`test_storage_review`, `test_replacement` and `test_selection` under
`tests.unit.app.desktop`, plus
`tests.architecture.application.test_desktop_service_boundary`, passed **123
checks in 1.061 seconds** (`/private/tmp/brane-update-interference-regression.log`).
After the missing-selection challenge, the final `test_app_update` run passed
**20 checks in 0.150 seconds**
(`/private/tmp/brane-update-interference-challenge.log`).

Three disposable integrated scenarios passed in **5.985 seconds**:
`tests.integration.substrate.restore.sqlite.test_personal_cli.InstalledBackupCLITests.test_idle_service_backup_restarts_and_retains_database_and_files`,
`tests.integration.onboarding.test_server_update_preparation.InstalledRecordPreparationTests.test_cli_prepares_idle_service_then_restarts_with_current_activation`, and
`tests.integration.onboarding.test_server_update_preparation.InstalledRecordPreparationTests.test_stopped_instance_needs_no_desktop_registration`.
They confirm normal native-service backup and plugin preparation still settle,
perform selected-database work and restart, while an unregistered stopped
instance remains supported. Log:
`/private/tmp/brane-update-interference-integrated-final.log`.
Scoped Ruff/format, whitespace and three-parent structure checks pass. Jump
Desktop was checked again and returned `cgWindowNotFound`; no Windows execution
is claimed. No dev home, package artifact, compatibility pin, release gate or
performance benchmark changed. The full normal-update coordinator and package
integration remain unfinished.

### Same-process native service continuation — 2026-10-19

The native update holder can now exec the exact replacement command launcher
without changing its PID. A service already owned by launchd therefore keeps
that process relationship instead of handing its replacement supervisor to the
installer. The existing takeover path remains distinct: its completion byte
permits receiver adoption; the service-resume completion byte never does.

Resume binds the original update identifier and selection digest to the exact
completed application intent, current candidate fingerprint and retained six
runtime/storage/listener handles. The native holder pins the candidate image,
and the mapped replacement independently takes its normal application lease
before entering the fixed private Python continuation. Root/set-ID entry is
refused before loading that continuation. No controller-selected executable,
command or Python module is accepted. The control peer stays connected through
native authentication; its EOF is not restart evidence.

The Python continuation checks the same paired home, prepared selection,
startup definition and admitted selected-database binding while retaining
exclusive custody. It starts only a registration recorded as previously running.
The existing supervisor verifies the release, adopts the held ports and starts
Core/Shell without initial pairing. Only after its readiness checks does the
private registration become completed. An interrupted controller can inspect
that durable result; its lost observation pipe does not stop a successfully
restored service. An incomplete/changed registration remains held. Completed
records cannot replay their update and permit a subsequent distinct exact
update. Previously stopped-consumer completion and the full owning coordinator
remain separate unfinished work.

The real native-entry rehearsal also exposed a filename bug: Foundation's
`URL.path` changed composed Unicode path bytes before native canonical-path
validation. The non-ASCII candidate failed even on direct entry, while the
ASCII control passed. Both macOS launchers now pass `realpath`'s filesystem
spelling to custody validation; the validation itself remains intact. Original
failures/control: `/private/tmp/brane-service-resume-entry-only.log` and
`/private/tmp/brane-service-resume-ascii-control.log`. The initial integrated
failure is retained in `/private/tmp/brane-service-resume-first.log`.

Focused verification used the existing Python 3.14 environment with
`-B -m unittest -v`:

- `tests.unit.release.web_shell_delivery.test_native_custody_restart`,
  `test_native_custody_receiver` and `test_native_application_guard`;
  `tests.unit.app.desktop.test_runner`, `test_selection` and `test_tls`; and
  `tests.architecture.application.test_desktop_service_boundary`: **120 checks,
  119 passed and one new test failed from its missing `json_bytes` import**,
  now corrected. Log: `/private/tmp/brane-service-resume-regression.log`.
- The final `NativeServiceResumeTests` class, the corrected
  `NormalUpdateRegistrationTests.test_completed_update_is_not_replayed_and_next_exact_update_gets_a_new_hold`,
  and the desktop architecture module passed **19 checks** in
  `/private/tmp/brane-service-resume-final.log`. These include real native exec,
  real Core/Shell HTTP and control responses on retained ports, unchanged PID
  and paired installation, maintenance exclusion, lost-controller survival,
  and rejection of changed/incomplete application, registration and storage
  evidence or previously stopped consumers.
- `tests.integration.substrate.restore.sqlite.test_registration_update` passed
  its real code-only selected-database admission/registration scenario in
  `/private/tmp/brane-service-resume-storage-regression.log`.
- After removing the temporary native diagnostic, the real service-resume and
  changed-candidate rejection cases passed again (**2 checks**), recorded in
  `/private/tmp/brane-service-resume-final-native.log`. Scoped Ruff and format
  checks, whitespace checks and all eight affected parent-directory structure
  checks passed. `xcrun swiftc -typecheck -swift-version 5
  -module-cache-path /private/tmp/brane-swift-native-typecheck
  -import-objc-header tools/web_shell/native/application_lease.h
  tools/web_shell/distribution/DesktopApp.swift` passed outside the sandbox;
  Swift's helper had reported a sandbox restriction on the earlier attempt.

The native restart fixture substitutes release authentication and installed
package coordinates; it does not qualify a signed release or perform a live
launchd job update. No package-manager hook, cross-user coordinator, automatic
schema-changing update, Windows service restart or performance benchmark is
claimed. The earlier forward-recovery proposal remains Proposed. Jump Desktop
was checked after the owner reported it ready, but its native controls still
returned `cgWindowNotFound`; the pending Windows test changes remain separate.
No dev home, compatibility pin or release artifact was changed.

### Installer guard client and stopped-consumer completion — 2026-10-19

The updater now has a bounded Python client for the existing native
`BranespacePackageGuard` protocol. The typed intent supplies the same canonical
digest used by instance preparation and native service resume. Its helper runs
outside replaced application files with a closed environment. Candidate checks,
completion and exact readback remain distinct. A lost reply or helper exit does
not authorize completion or retry; interrupted updates retain their native hold.
Reconstruction of an exact pending intent also works while application files are
absent between removal and replacement. Helper custody does not authenticate a
release or establish a complete consumer inventory.

Previously stopped registrations can now complete after application completion
without starting a service. The operation requires the live private registration
inventory, exclusive installed-runtime and selected-database custody, runner
exclusion, exact published selection/storage evidence, and a fresh native
completion readback. An existing attention state and pairing remain unchanged.
Originally running registrations still complete only through the native service
continuation after readiness. An already completed stopped journal is inspected
without rewriting it or repeating storage work.

Focused verification with the existing Python 3.14 environment (`-B -m unittest -v`):

- The first real native client replacement/readback and Core/Shell continuation
  passed **2 checks**, `/private/tmp/brane-guard-client-first.log`.
- `tests.unit.release.web_shell_delivery.test_native_application_guard` and
  `test_native_custody_restart.NativeServiceResumeTests` passed **41 checks**,
  `/private/tmp/brane-guard-client-regression.log`. These cover native holds,
  changed candidates, lost replies, strict response parsing and actual service
  continuation. The extracted fixture preserves the existing native tests.
- `NativeStoppedRegistrationTests` initially passed six checks and exposed one
  test cleanup mistake (`StorageMaintenanceCustody` is not an `ExitStack`),
  preserved in `/private/tmp/brane-stopped-update-first.log`. Corrected cleanup
  and separate released-runtime/storage checks, together with
  `tests.unit.app.desktop.test_selection.NormalUpdateRegistrationTests`, passed
  **24 checks**, `/private/tmp/brane-stopped-update-regression.log`.
- The missing-application reconstruction case passed in
  `/private/tmp/brane-guard-client-resume-missing.log` (**1 check**).
- Changed-database and wrong-home runtime-custody rejection, the real SQLite
  code-only admission/registration scenario in
  `tests.integration.substrate.restore.sqlite.test_registration_update`, and
  `tests.architecture.application.test_desktop_service_boundary` passed
  **13 checks**, `/private/tmp/brane-update-completion-final.log`.
- Scoped Ruff, formatting, whitespace and both affected code-directory structure
  checks passed. No exhaustive, performance or qualification gate was run.

The native fixtures still substitute release authentication. The complete
external updater, acquisition/UI integration, package-manager coordination and
schema-changing forward-recovery route remain unfinished. Windows controls
became reachable, but the server closed the CodexBuddy connection during sign-in;
reconnection is requested, and the pending Windows test edit remains separate.
The dev environment, release pins and artifacts remain untouched.

### Coordinated direct macOS update — 2026-10-19

The candidate application now composes the already approved normal-update flow
for the fixed, current-user `~/Applications/Branespace.app` installation. Its
review binds the complete saved private consumer inventory, both applications,
each instance's running state and selected-database admission scope. Apply
rechecks that observation, stages the candidate outside installed files,
prepares every running instance, holds stopped instances and swaps application
files once under native exclusion. Compatible code-only storage admission,
private registration publication and native completion precede restart. Only
previously running instances continue through the retained native service PID;
stopped instances preserve their state, including an existing attention state.
Browser pairing and database identity remain unchanged.

The native installer's Update action now uses this composition instead of the
earlier manual replacement/review/resume sequence. Active work postpones the
update. A database schema change that requires a backup is refused before
staging or stopping until its forward recovery path is available. This is not
automatic restoration or authority for the still-Proposed forward-recovery
design. Lost exchange, registration or restart evidence preserves an incomplete
update; application replacement and effectful commands are not silently retried
or reversed. The private attempt records contain operational coordinates, not
database rows, prompts, file contents or credentials.

Focused verification used the existing Python 3.14 environment with
`-B -m unittest -v`:

- `tests.unit.app.desktop.test_replacement`,
  `tests.unit.app.desktop.test_cli`,
  `tests.unit.release.web_shell_delivery.test_native_custody_restart.NativeServiceResumeTests`
  and `tests.architecture.application.test_desktop_service_boundary` passed
  **55 checks**, `/private/tmp/brane-direct-update-regression.log`. These include
  actual compiled native guards, atomic directory exchange, a running Core and
  Web Shell, unchanged service PID/ports/pairing, a mixed running/stopped update,
  multiple stopped registrations with real code-only SQLite admission, and
  changed-candidate, busy-instance, lost-acknowledgement and partial-publication
  rejection. The private CLI is exercised end to end. Schema-backup refusal
  uses a typed inspected pending-migration fixture; it does not claim an applied
  schema update or recovery.
- Earlier focused fixtures passed in
  `/private/tmp/brane-direct-update-first.log` (4 checks),
  `/private/tmp/brane-direct-update-running-second.log` (1),
  `/private/tmp/brane-direct-update-multiple-first.log` (2), and
  `/private/tmp/brane-direct-update-entry.log` (14). The initial running fixture
  called the pairing metadata helper with incorrect arguments; the preserved
  failure is `/private/tmp/brane-direct-update-running-first.log`.
- Scoped Ruff and formatting, whitespace, all five affected code-directory
  structure checks and Swift GUI typechecking passed. No exhaustive suite,
  benchmark, repin or release-artifact build was run.
- Follow-up: `BRANESPACE_TEST_LAUNCHD=1` with the same unittest command and
  `tests.unit.app.desktop.test_replacement.NormalDirectUpdateTests.test_launchd_keeps_its_job_and_pid_through_the_normal_update`
  plus `test_running_core_and_shell_update_at_the_same_origin_and_pid` passed
  **2 checks** in 44.816 seconds, `/private/tmp/brane-direct-update-launchd-first.log`.
  The opt-in case bootstraps the actual generated plist in this user's GUI
  launchd domain, verifies the same job/PID after the composed update, confirms
  the original control socket and paired origin with a live HTTP response, then
  removes the disposable job and confirms runner exclusion is released. Its
  label and home are unique temporary fixture coordinates; no owner startup
  job is adopted or changed. Scoped lint, formatting, whitespace and the affected
  test-directory structure check passed after extracting shared fixture setup.

This is R&D evidence. Native fixtures substitute packaged runtime coordinates
and release authentication. A live launchd update is now exercised, but the
signed installer UI and full interrupted-update repair are not yet rehearsed.
The entry requires an already authenticated explicit local candidate;
it does not discover or download a trusted update. Shared/package-manager and
cross-user coordination remain separate unfinished work. Windows reconnection
remains pending. The owner's dev home and release artifacts remain untouched.

### Interrupted direct-update continuation — 2026-10-19

The same candidate installer's normal Update flow now recognizes an unfinished
direct update and offers **Finish update** for previously stopped consumers.
Private operational evidence retains the prior release and storage artifact
coordinates needed to reconstruct the exact reviewed plan; no configuration,
credentials or application data is duplicated. The reconstruction must match
the native application intent, original consumer inventory, private registration
journals, selected database bindings and both sides of the retained atomic
exchange. New or changed consumers, a changed candidate/helper/retained bundle,
or missing or different publication evidence cannot complete the update.

A proven old-installed/new-staged pair permits its pending exchange; a proven
new-installed/old-retained pair skips it. Already admitted database revisions
are selected and read back without re-entering maintenance. Partial publication
continues only the exact private journals, and completed native/private receipts
are read without repeating completion. The installer retains exclusive runtime
and storage custody while finishing and leaves these instances stopped. It
neither restores data nor converts an originally running consumer into a stopped
completion. Running-holder reconnection and an unsettled storage-maintenance
publication remain unfinished repair phases; their existing holds stay closed.

Focused verification with the existing Python 3.14 environment (`-B -m unittest -v`):

- Five real native/SQLite fault scenarios passed in
  `/private/tmp/brane-direct-repair-first.log`: interruption before/after exchange,
  registration failure, partial publication after real code-only database
  admission, and lost native/private completion acknowledgements.
- `tests.unit.app.desktop.test_replacement`,
  `tests.unit.app.desktop.test_selection.NormalUpdateRegistrationTests`,
  `tests.unit.app.desktop.test_cli` and
  `tests.architecture.application.test_desktop_service_boundary` ran **70 checks**:
  **69 passed, one opt-in launchd case skipped**, in 66.525 seconds.
  Log: `/private/tmp/brane-direct-repair-regression.log`. This includes a real
  interrupted running holder that stays retained, plus original-inventory
  reconstruction and rejection of missing, changed or foreign private journals.
- The retained-bundle rejection and the two final inventory-reconciliation cases
  passed in `/private/tmp/brane-direct-repair-final.log` (**3 checks**).
- Scoped Ruff, formatting, whitespace, affected directory structure checks and
  Swift GUI typechecking passed. Release authentication remains a fixture seam;
  the signed GUI is not qualified by these checks. No exhaustive suite, benchmark,
  release build, compatibility repin or owner dev-home change was made.

### Running-instance update continuation — 2026-10-19

The exact interrupted direct-update path now reconnects to the original native
instance holders. A fresh custody grant requires both OS facts: the original
receiver process (PID plus start time) has departed, and every reader of its
private completion pipe has closed. A disconnected socket, elapsed timeout,
closed descriptors in a still-live receiver, or a surviving inherited completion
reader is insufficient. Ordinary receive remains single-use. Explicit repair
retires the old correlation and obtains a new grant of the holder's retained
descriptors; it neither reconstructs OS handles from JSON nor creates a new
service process to replace an unproven holder.

Review reads only the closed selected-storage binding while that native holder
owns the exclusive gate. Apply recovers the actual descriptors and reinspects
the selected database under that same exclusive gate. Repair can then continue
an exact update interrupted before custody dispatch, before the application
guard starts, after the atomic exchange, or before service readiness. It still
skips a proven completed exchange or database admission. The previously running
instance resumes through its original PID and listeners; stopped consumers and
their attention state remain stopped. Already completed service readiness is
observed without sending another restart. No held user message or external work
is replayed. Native release authentication remains a fixture seam.

Focused verification used the existing Python 3.14 environment with
`-B -m unittest -v`:

- The two new native peer/pipe proof scenarios passed in
  `/private/tmp/brane-native-receiver-recovery-first.log` (3.372 seconds).
- Four real native/Core/Shell interruption scenarios passed in
  `/private/tmp/brane-running-update-recovery-first.log` (66.287 seconds),
  including a second stopped consumer and real code-only SQLite admission.
- `tests.unit.app.desktop.test_replacement`,
  `tests.unit.app.desktop.test_selection.NormalUpdateRegistrationTests`,
  `tests.unit.app.desktop.test_cli`,
  `tests.unit.release.web_shell_delivery.test_native_custody_receiver`,
  `tests.unit.release.web_shell_delivery.test_native_custody_restart`,
  `tests.architecture.application.test_desktop_service_boundary` and
  `tests.integration.substrate.restore.sqlite.test_registration_update` ran
  **111 checks: 109 passed, one failed, one opt-in launchd case skipped**
  in 192.357 seconds. Log:
  `/private/tmp/brane-running-update-recovery-regression.log`.
  The failure exposed a lost-reply test closing its socket before the native
  holder authenticated the receiver. No transfer had occurred. The test now
  waits for read-only confirmation of dispatch before discarding the reply.
  The production identity check remains intact.
- The complete native custody receiver module and the additional real-service
  interruption before any handles are dispatched then passed **12 checks**
  in 24.556 seconds:
  `/private/tmp/brane-running-update-recovery-final.log`. This reruns the failed
  scenario after correcting its fixture; the entire earlier matrix was not
  repeated. Released storage custody is also rejected by the focused SQLite
  integration check.
- Scoped Ruff, formatting, whitespace, all six affected code-directory
  structure checks and Swift GUI typechecking passed. No exhaustive suite,
  benchmark, release artifact, compatibility repin or dev-home change was made.

This is R&D progress, not release qualification. Missing native holders after
a reboot, unknown service-resume outcomes, and interrupted database-maintenance
publication retain their holds and need their remaining repair paths. Schema
updates requiring a backup still await the proposed forward-recovery boundary.
Trusted update discovery, shared/package-manager coordination and the signed
installer workflow remain unfinished. Windows reconnection remains pending;
the separate Windows test edit is not part of this checkpoint.

### Interrupted selected-database publication — 2026-10-19

Explicit direct-update repair can now finish the boot publication after the
selected database has durably admitted the exact new artifact. The closed boot
binding and retained maintenance intent are captured under one file lock, then
matched to the original reviewed update, migration catalog and already exchanged
application. Under the retained exclusive storage gate, the selected adapter's
existing ports verify database identity, current history, schema readiness and
the canonical admitted revision. Only then is the exact boot binding published.
No SQL or concrete-provider branch was added to the application/bootstrap code.

This path never invokes provider maintenance or repeats database admission.
An uncommitted revision, changed candidate or intent, released custody or
unavailable receipt retains the hold. If boot publication succeeded but its
acknowledgement was lost, a later repair observes the admitted binding and
continues the existing registration/native completion path. This remains an
implementation of ADR-162/175's approved exact repair boundary, not permission
for schema restoration or uncertain maintenance replay.

The affected regression run also exposed the brief interval between a normal
"stopped" reply and the original process's native exec. Normal update and repair
now share a bounded read-only custody observation loop. The descriptor request
is outside that loop and remains single-use, including acknowledgement loss.
Unavailable or different custody cannot authorize a transfer.

Focused verification used the existing Python 3.14 environment with
`-B -m unittest -v`:

- The original real native/SQLite failure is preserved in
  `/private/tmp/brane-update-binding-reproduction.log`: the database admission
  committed, but pending boot publication prevented review of the exact repair.
  The corrected scenario passed in `/private/tmp/brane-update-binding-first.log`.
- `tests.integration.substrate.restore.sqlite.test_registration_update` and
  `tests.unit.app.desktop.test_replacement.NormalDirectUpdateTests.test_running_update_recovers_committed_but_unpublished_database_admission`
  passed **5 checks**, 40.298 seconds,
  `/private/tmp/brane-update-binding-recovery.log`.
- `tests.unit.app.desktop.test_replacement`,
  `tests.integration.substrate.restore.sqlite.test_registration_update`,
  `tests.integration.substrate.restore.custody.test_update_inspection.SQLiteUpdateInspectionTests`,
  `tests.integration.substrate.runtime.test_core_storage_maintenance.CoreStorageMaintenanceTests`
  and `tests.architecture.application.test_desktop_service_boundary` ran
  **81 checks: 79 passed, one error, one opt-in launchd skip**, 401.179 seconds,
  `/private/tmp/brane-update-binding-regression.log`. The error was the native
  handoff observation interval described above; all storage scenarios passed.
- After that correction, `NativeCustodyObservationTests` and the direct-update
  tests for early custody dispatch, same-process update, interrupted database
  publication and lost boot-publication acknowledgement passed **6 checks**,
  52.161 seconds, `/private/tmp/brane-update-binding-final.log`. The early-query
  failure is now injected deterministically before the real native response.
  No complete matrix was rerun just to replace the retained failure log.
- Scoped Ruff, formatting, whitespace and all four affected directory structure
  checks passed. No exhaustive product suite, benchmark, release build, repin or
  owner dev-home change was made.

The actual database exercise here is SQLite. The repair uses the existing
selected-provider contract, but no new live Oracle/PostgreSQL/MySQL/SQL Server
publication rehearsal is claimed. Uncommitted or ambiguous database maintenance,
missing holders after reboot, schema-changing update recovery and the other
previously recorded distribution gaps remain unfinished. Windows reconnection
and the two owner architecture responses remain pending.

### Proven uncommitted update admission — 2026-10-19

The exact interrupted-update repair now also handles a saved maintenance intent
whose database admission has not committed. Under retained exclusive storage
custody, the selected adapter must prove the exact prior canonical revision and
an already complete migration catalog. Only this code-only state continues the
existing bounded admission operation. The intent, candidate and catalog are
revalidated; the resulting canonical revision and boot publication are read back.

Failure to prove the prior state is not treated as proof of failure or permission
to repeat work. Repair instead tries the existing read-only candidate-receipt
proof, which permits only boot publication for an already completed admission.
If neither proof succeeds, no mutation is attempted. Required schema backup,
changed inputs, an unrelated pending intent, released custody and unknown native
schema outcomes remain closed. No new data-layer contract, SQL, schema, provider
selection or credential authority was introduced. This composes ADR-162/175's
existing exact normal-update and receipt-reconciliation boundaries.

Focused verification used the existing Python 3.14 environment with
`-B -m unittest -v`:

- A disposable real native/Core/Shell updater was terminated after its exact
  storage intent was staged but before admission. The old repair could not
  finish because no candidate receipt existed. Failure evidence:
  `/private/tmp/brane-update-before-admission-reproduction.log`.
  The corrected same-process continuation passed in
  `/private/tmp/brane-update-before-admission-first.log` (1 check, 17.696 seconds).
- `tests.integration.substrate.restore.sqlite.test_registration_update`,
  `tests.integration.substrate.restore.custody.test_update_inspection.SQLiteUpdateInspectionTests`,
  the three direct-update cases for interruption before admission, interruption
  after admission, and lost boot-publication acknowledgement, plus
  `tests.architecture.application.test_desktop_service_boundary` passed
  **38 checks in 173.616 seconds**:
  `/private/tmp/brane-update-admission-continuation.log`.
  The new SQLite scenarios verify one canonical admission, no second maintenance
  after a lost commit acknowledgement, unavailable-observation refusal, and
  backup refusal even when a pending schema migration has an explicit forward
  review. Changed intent/candidate and released-custody checks exercise both
  publication-only repair and the composed continuation entry.
- Scoped Ruff, formatting, whitespace and all three affected code-directory
  structure checks passed. The prior full affected regression matrix was not
  repeated; no benchmark, exhaustive suite, release build or repin was run.

These are disposable SQLite/native-macOS R&D results. Live server-provider
continuation, Windows completion, missing native holders after reboot,
schema-changing recovery and package-manager coordination remain to rehearse or
implement. The dev home and the pending Windows test edit remain untouched.
