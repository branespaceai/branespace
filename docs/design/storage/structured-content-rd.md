# Structured content in selected storage — R&D checkpoint

Date: 2026-10-16. This is implementation evidence, not architecture authority or
release qualification. The governing ownership decision is the 2026-10-16
amendment to [ADR-175](../../adr/decisions/substrate/ADR-175-startup-selected-core-storage-adapters.md).
The [ownership audit](ownership-audit.md) remains the baseline inventory for the
full correction. The checkpoints below do not resolve its remaining splits.

The subsequent [message-vector storage checkpoint](message-vector-storage-rd.md)
adds native vector custody through the same selected-storage interfaces. It does
not yet connect the relevance plugin or replace its private database workflow.
[Scheduled command storage](scheduled-command-storage-rd.md) records the next
completed normalization slice and its native recovery rehearsal.

Latest scope: fresh databases and a reset dev home. The owner explicitly removed
legacy imports and backward compatibility from this pre-release correction.
Historical migration/checksum observations below are evidence already gathered,
not additional work or cutover gates. Finish the relational correction and its
focused fresh-instance workflow, then return to the approved five-part packaging
and instance-lifecycle plan.

The owner's subsequent 3NF clarification also requires a field/key/relationship
review of each relational owner. This branch's exact-byte JSON preservation is
an intermediate placement/atomicity correction, **not completion of that schema
review**. Normalized command fields, typed profile/version and attachment
references, content blocks, domain-record relationships and vector/source
integrity must be inspected before cutover. A generic JSON row is not sufficient
evidence of relational correctness. Canonical event encodings and genuinely
opaque text remain distinct from structured entities that need native constraints.

## Implemented in the isolated branch

`codex/unified-instance-storage-rnd` adds a transaction-bound structured-content
port to the existing selected storage session and native implementations for
SQLite, PostgreSQL, Oracle, MySQL and SQL Server. No feature SQL moves into the
kernel or application layer. The port retains exact UTF-8 JSON bytes and their
existing content hashes; it does not reserialize old identities. Caller-owned
schemas and authorization remain outside the storage adapter.

Versioned business documents now publish their complete bodies alongside their
brane, relations, lifecycle event, projection and idempotency receipt in the
same database transaction. Reads use the same selected snapshot and exact
brane/schema/content reference. Foreign keys prevent dangling parents and
content references. Removing the final reference prunes its body in that
transaction; rollback restores both. Tombstoning a business record still retains
its immutable historical versions.

Physical uploads, media, PDFs and generated files continue to use the file store.
No S3/R2 implementation, account, upload or public deployment is part of this
change. The database owns structured records and references; this port does not
turn a video or other physical file into a database BLOB.

Native backup object inventories verify historical business-document bytes in
the database and omit them from the physical-file copy manifest. A missing
database reference is an error even if an identical local file exists. Historical
canonical graph and private ownership checks remain required; current plugin
files are unnecessary for this custody check.

All pre-existing migration version/name/checksum triples are retained. Oracle,
MySQL and SQL Server append new mutation guards after their existing guard
receipts. SQLite migration files were grouped by graph, identity, operational
state and content to stay within directory limits; their bytes and receipt names
are unchanged. Package data already includes SQL resources recursively.

## Focused observations

- The 12-case structured-content contract passed on real SQLite, PostgreSQL 17,
  Oracle 23.26.3 and MySQL 8.4. Cases cover exact Unicode/whitespace and hashes,
  bounded reads, long text, parent/schema isolation, malformed JSON, transaction
  custody, rollback, immutable schema binding, shared-body deletion and native
  foreign keys. SQL Server source exists but its native contract has **not run**;
  this Mac has pyodbc but no registered Microsoft ODBC driver.
- SQLite selected-record, physical-object and focused content checks passed
  together (45 tests at that point). The additional foreign-key case passed on
  SQLite and Oracle. The final SQLite content class passed all 12 cases.
- Oracle HTTP create/read and replace/tombstone/idempotency tests passed.
- Three Oracle backup-custody cases passed in their final module, including
  missing historical body and graph rejection. Three PostgreSQL backup-custody
  cases passed, including historical/tombstoned content with plugin files gone.
- 61 focused application and architecture tests passed. The separate private
  principal-retargeting check passed using the existing CRM/ERP source catalogs
  copied into its disposable fixture; its read spy now observes database content
  instead of the obsolete local-object read.
- Five immutable migration-prefix checks and one representative older SQLite
  upgrade test passed. Native upgrades of populated existing databases have not
  yet been rehearsed.
- Ruff and the structural checker passed for the changed source scopes. The
  new contract lives in shared test support with cases in existing test lanes;
  the pre-existing oversized test-tier registry was not changed.

The MySQL fixture initially missed the documented trigger-creation prerequisite
(`log_bin_trust_function_creators=ON` with binary logging), then exposed a new
cross-column CHECK incorrectly declared at column scope. The fixture prerequisite
was enabled only in the disposable container and the new CHECK was corrected to
table scope. No global setting was changed on an existing database.

## Conversation-body checkpoint

Conversation text now uses the selected database across ordinary message
commands, personal and managed turns, sequential Agent completion, router
context, bounded history, context preview, indexing materialization and Semantic
Space presentation. Preparation validates bytes in memory; acceptance publishes
the message brane, exact body reference, graph and lifecycle facts together in
the caller's transaction. No message file is created. The existing content hash,
message schema and public response shape remain unchanged.

Reads identify the exact message parent, schema and content digest in an admitted
snapshot. Reference metadata supports bounds without loading every history body.
A missing reference fails even when identical legacy bytes exist on disk. Text
indexing batches share one storage snapshot; image decoding retains its existing
file-custody checks. Conversation deletion removes references in the same writer;
a shared body survives until its last reference is removed. Native backup
inventories validate message bodies in the database and omit them from the file
copy roster. Pending-input files are still included until their own correction.

Focused R&D observations for this checkpoint:

- 31 conversation command/read checks passed, including failure after body
  insertion, exact-schema reads and rejection of a legacy-file fallback.
- The SQLite content/history/context-preview/deletion run passed 59 of 60 cases.
  Its remaining assertion expected text history to require a physical file
  store. The corrected test passed: history remains readable without that store,
  and draining the namespace still blocks reads before materialization.
- 22 actual Semantic Space HTTP/CLI and message-workflow cases passed. The final
  HTTP content-read adjustment was rechecked with successful pagination and
  revocation-after-materialization tests. Three generated-image materialization
  cases passed with image bytes remaining in the physical file store.
- Seven worker/recovery/private-read checks passed. They include an injected
  failure after the real database body insert, lost completion acknowledgment,
  no model replay, and reopened two-turn HTTP history.
- The 61-case agent acceptance/publication run had 57 passes and four failures.
  The obsolete file-read assertion was corrected to read the selected database
  and passed on rerun. Three currentness checks fail identically in the unchanged
  dev checkout: the five-full-preparations expectation, profile change at the
  old prewrite hook, and provider-source drift after claim. Their failures are
  preserved; this checkpoint does not claim that suite is green.
- Three new message/metadata contract cases passed on actual PostgreSQL,
  Oracle and MySQL: atomic publication without a file directory, rollback, and
  exact-parent/schema/snapshot metadata. PostgreSQL also passed the corrected
  historical pending-file roster check and two retained-history checks. The
  other 14 PostgreSQL object-roster checks passed in the preceding run.
- The 63-case focused architecture run has 60 passes and three pre-existing
  managed-route inventory failures involving `inputs/recipient`. Those three
  failures were reproduced in the unchanged dev checkout. No architecture
  allowlist was broadened to hide them.
- Ruff, Python syntax, checkpoint links and diff whitespace passed. The skill's
  structural checker passed for all 49 changed Python directories (82 files),
  using its default policy; this is scoped evidence, not a whole-repository claim.

No full native archive replacement, legacy import, SQL Server execution or live
dev cutover was performed. These are disposable R&D observations, not release
qualification.

## Repeatable checks

From this worktree, use its source with the repository's Python 3.14 environment:

```bash
python -B -m unittest \
  tests.integration.substrate.objects.test_object_store.SQLiteStructuredContentTests \
  tests.integration.substrate.objects.test_object_store.StructuredContentMigrationContinuityTests \
  tests.system.substrate.persistence.test_database_migrations.DatabaseMigrationTests.test_migration_0008_home_upgrades_to_current_with_representative_data -q

python -B -m unittest \
  tests.architecture.repository.test_import_and_core_boundaries \
  tests.architecture.application.test_backup_storage_boundary \
  tests.integration.domain_records.test_domain_record_commands \
  tests.integration.domain_records.test_http_domain_records -q
```

Native tests use the existing explicitly supplied disposable database fixtures:
`PostgreSQLStructuredContentTests`, `OracleStructuredContentTests`,
`MySQLStructuredContentTests` and `SQLServerStructuredContentTests` in
`tests.integration.substrate.objects.test_object_store`. Oracle backup cases are
`tests.integration.substrate.restore.oracle.test_application_contracts.OracleRecordContentBackupTests`.
PostgreSQL backup cases remain in `tests.integration.substrate.restore.native.test_record_objects`.
The temporary runners used local cached containers or disposable Oracle users;
their generated credentials were not committed, and their resources were removed.

Conversation checkpoint commands, run with the same Python environment:

```bash
python -B -m unittest -v \
  tests.integration.conversations.test_conversation_commands \
  tests.integration.conversations.test_conversation_queries

python -B -m unittest -v \
  tests.integration.substrate.objects.test_object_store.SQLiteStructuredContentTests \
  tests.integration.conversations.test_conversation_context_preview \
  tests.integration.conversations.test_private_history.SQLitePrivateHistoryTests \
  tests.integration.conversations.test_private_deletions.SQLitePrivateDeletionTests

BRANESPACE_RELEVANCE_PLUGIN_ROOT=/Users/ivansivak/dev/projects/branespace_plugins \
python -B -m unittest -v \
  tests.integration.relevance.runtime.test_selected_message_pages.SQLiteSelectedMessagePagesTests \
  tests.integration.relevance.context.test_message_workflow \
  tests.integration.spatial.test_cli_spatial_semantic_neighborhoods.SQLiteSelectedSpatialCliTests

python -B -m unittest -v \
  tests.architecture.repository.test_import_and_core_boundaries \
  tests.architecture.application.test_backup_storage_boundary \
  tests.architecture.conversations.test_conversation_context_boundaries
```

The corrected SQLite history case was rerun by its final name,
`test_database_history_does_not_need_file_custody_but_drain_blocks_reads`.
The new native cases are `test_message_graph_publishes_body_in_same_database_without_files`,
`test_message_graph_abort_leaves_no_body_or_reference` and
`test_reference_metadata_requires_exact_parent_schema_and_snapshot` on each
configured native `StructuredContentTests` class. The separate worker checks used
`test_model_publication`, the selected personal worker's
`test_authenticated_worker_reopens_two_turn_history_in_selected_storage`, and
the two selected-intake denial checks for cancellation and a lost/foreign Web
presenter. Engine fixtures used the explicitly supplied official plugin catalog;
no fixture wrote to that catalog or the dev instance.

## Command-content checkpoint

Personal queued and steering inputs, managed queue inputs and scheduled-task
definitions now store their exact captured bodies in selected database storage.
Their event, graph, state and body changes share one writer. Reads retain the
existing private authority checks and use the same snapshot as the metadata.
Schedule listing no longer opens an extra transaction per definition. Promoting
an input consumes that stored body; attachment bytes remain physical files.

Native backup inventories verify historical managed-input bodies in the DB and
omit them from the physical-file roster. Their canonical content coverage is
separate from that roster, so database-owned message/turn references are still
verified. This does not broaden the backup profile to schedules or file artifacts.
The existing full native recovery schema profiles remain unfinished.

Focused observations:

- The initial queue/schedule/managed-HTTP run exercised 69 tests, with 48 native
  cases skipped: 67 passed and two obsolete fixture assertions failed. The
  deletion assertion now inspects database references; the reconciliation race
  hooks the new shared record/content transaction. Both passed on rerun.
- The follow-up 44-case run passed 42 cases; two missing-content tests expected
  the adapter's inner exception instead of the SQLite session's public storage
  error. Both corrected assertions passed. The tests still require failure even
  when matching bytes exist in the old file location.
- Four actual local/managed workflows passed: scheduled dispatch, queue edit/FIFO
  with reopened HTTP receipts, managed sign-out/duplicate inspection without
  effect replay, and managed edited input with a real file-backed attachment.
  Fixtures use the explicitly supplied official Engine source catalog; initial
  missing-source fixture failures were corrected without changing production code.
- Two shared fresh-instance cases passed on SQLite, PostgreSQL, Oracle and
  MySQL: queue create/edit/reopen and scheduled definition storage, with file
  writes forbidden. SQL Server has the same application composition but was not
  executed on this host.
- PostgreSQL passed 17 native backup inventory cases and two new managed HTTP
  command cases. Three schedule revision/rollback/missing-reference cases also
  passed across the initial run and its corrected exception assertion.
- A disposable schema probe demonstrated the missing schedule-parent/content
  foreign keys described in the ownership audit. That gap remains open and is
  not disguised by the successful application-level tests.
- The 94-case architecture/metadata run passed 92 cases. ADR-175's missing Context
  section was repaired and its structural check passed alongside the three
  ownership-policy checks. The other failure, ADR-133's closed-runtime wording
  assertion, fails identically in the unchanged dev checkout; it was not hidden
  or broadened. Ruff and the default structural checker passed for 17 changed
  Python directories (23 files at that check).

The relevant commands use `tests.integration.agents.pending_inputs.test_queue`,
`test_scheduled_tasks`, the two new cases on
`tests.integration.governance.managed_service.test_queue_http`, and
`tests.integration.substrate.restore.native.test_object_roster`.
The shared native cases are `test_personal_queue_publishes_and_reopens_commands_in_selected_database`
and `test_scheduled_definition_uses_selected_database_without_files` on each
configured `StructuredContentTests` class. Schedule revision coverage is named
`test_definition_revisions_stay_in_database`. Workflow cases are the selected
queue's `test_scheduled_dispatch_executes_once_and_is_inspected_over_http` and
`test_http_edits_order_actual_worker_and_reloaded_receipts`, plus the managed
queue's `test_fifo_real_engine_signout_and_duplicate_inspection_never_repeat_effect`
and contextual queue's `test_edited_intent_keeps_exact_material_and_one_canonical_completion`.

## Fresh schedule relationship checkpoint — 2026-10-16

The selected schedule port now saves its canonical parent, retained definition
body, definition record and current schedule in one writer. The application no
longer creates a definition that refers to a parent/body it will publish later.
Invalid state, date and content fail before any parent is created. Ownership is
recorded in that same application transaction. Failed create/edit transactions
leave no partial schedule and retain the prior revision respectively.

All five fresh schemas now constrain a definition to its exact retained
parent/body pair, constrain a current schedule to one of its own definitions,
and constrain an occurrence identity to its brane. Removing content still used
by a definition is rejected by the database. This closes the demonstrated
schedule parent/content constraint gap; it does not normalize the fields within
the captured command JSON.

Focused checks:

- `python -B -m unittest
  tests.integration.agents.pending_inputs.test_scheduled_tasks.ScheduledTaskTests
  tests.integration.agents.pending_inputs.test_scheduled_tasks.SelectedSQLiteScheduledTasks
  tests.integration.substrate.objects.test_object_store.SQLiteStructuredContentTests.test_database_enforces_schedule_parent_content_and_current_definition -v`:
  33 passed, including revisions, rollback, restart, projection rebuild,
  concurrent claims and turn acceptance. The final SQLite shared contract cases
  were rerun with the architecture checks after the review refinement.
- The shared `StructuredContentTests` cases
  `test_database_enforces_schedule_parent_content_and_current_definition`,
  `test_scheduled_definition_uses_selected_database_without_files`, and
  `test_rejected_schedule_save_leaves_no_partial_parent` passed on PostgreSQL,
  Oracle and MySQL using the disposable native runners. The initial MySQL test
  reached a separate CHECK constraint before the intended foreign key; the
  fixture now isolates the tested relationship. The initial Oracle app case
  found ownerless records left by the preceding low-level test in its shared
  disposable namespace; those test records are now explicitly retired.
- `python -B -m unittest
  tests.architecture.conversations.test_accepted_scheduling_adr
  tests.architecture.governance.test_policy_storage_composition
  tests.architecture.repository.test_import_and_core_boundaries` plus the three
  SQLite shared cases: 62 passed.
- With `BRANESPACE_TEST_ENGINE_ROOT` pointing to the local official source catalog,
  `python -B -m unittest
  tests.integration.agents.pending_inputs.test_selected_queue.SQLiteSelectedQueueTests.test_scheduled_dispatch_executes_once_and_is_inspected_over_http -v`:
  one passed through the real scheduled dispatch and HTTP inspection path.
- Ruff, diff whitespace validation and the default skill structural policy were
  checked over the affected source: 25 directories, with no structural violations.

The lifecycle review found another existing constraint gap: conversation deletion
physically removes conversation/turn branes, while schedule history retains their
IDs. Some native current-schedule references already prevent that deletion;
other occurrence references are unconstrained. Resolve this through the owning
schedule/deletion lifecycle before adding those foreign keys. Do not add a
cascade that loses occurrence outcome evidence or suppress the constraints.
SQL Server native execution and complete current-version recovery remain unrun.
No live dev data was reset, migrated or modified for this checkpoint.

## Normalized managed command checkpoint — 2026-10-16

The managed queue now captures a typed command and reconstructs it from native
relational rows for HTTP detail, editing and Engine promotion. The selected
session exposes this bounded content port to those consumers; SQL remains in the
five storage adapters. This is existing command ownership, not a new generic
plugin database or a second durable object model.

The fresh schema separates the following functional dependencies:

- A captured profile revision identifies its profile, canonical source event and
  typed selection fields. Commands reference the revision; they do not duplicate
  its profile ID. Later profile edits do not retarget previously captured intent.
- A physical content digest determines byte length. An artifact version references
  its artifact brane and content digest. Captured attachment labels remain on the
  command attachment, since display name and media type are supplied at capture.
- Each command identifies a profile revision and optional exact attachment
  recipient. Text blocks and attachment selections have ordered composite keys.
  Each attachment version is unique within a command. Egress confirmation is
  derived from the validated nonempty attachment selection, not duplicated state.

Native foreign keys enforce these parent relationships. Reads use an admitted
snapshot, verify the exact input/schema/content reference, bound materialization,
then compare the reconstructed command's size and digest to its captured identity.
An intact JSON encoding does not hide a missing normalized projection. The exact
encoding remains in selected storage for canonical content identity; it is not
used to serve this command read path. Physical attachment bytes remain files.
Removing the last retained content reference prunes the command and its child
rows atomically; rollback and shared references preserve them. Captured profile
revisions remain tied to their retained canonical events.

Text retains the existing 64-block/16-KiB bounds. Embedded NUL is rejected as an
invalid request before persistence so PostgreSQL's native text limitation does
not become a provider-specific server error. No old-home importer, conversion or
backward compatibility path was added. The unreleased R&D schema was changed in
place.

Focused R&D verification (Python is the main checkout's Python 3.14 virtualenv):

- The following shared cases in
  `tests.integration.substrate.objects.test_object_store.<Engine>StructuredContentTests`
  passed for SQLite, PostgreSQL, Oracle and MySQL (four per engine):
  `test_managed_commands_read_ordered_relations_without_json_or_files`,
  `test_managed_commands_retain_exact_profile_revision_after_profile_edit`,
  `test_managed_command_foreign_keys_protect_profile_and_attachment_identity`,
  `test_managed_command_rollback_and_last_reference_cleanup_are_atomic`.
  Commands used `python -B -m unittest <case names> -v` through the existing
  disposable native runners. Logs are
  `/private/tmp/branespace-normalized-command-{sqlite,postgresql,oracle,mysql}.log`.
- `python -B -m unittest
  tests.integration.governance.managed_service.test_queue_http.SQLiteQueueHttpTests -v`
  passed the 14 existing HTTP cases. The subsequently added
  `test_nul_text_is_rejected_before_native_storage` passed separately.
  PostgreSQL HTTP publication, publication rollback and NUL validation passed
  through the same disposable runner (three cases).
- The two real Engine cases in `test_managed_queue_execution`,
  `SQLiteManagedQueueExecutionTests.test_fifo_real_engine_signout_and_duplicate_inspection_never_repeat_effect`
  and
  `SQLiteManagedContextualQueueExecutionTests.test_edited_intent_keeps_exact_material_and_one_canonical_completion`,
  passed with the official source catalog supplied to their fixture. They use a
  deterministic model, not real model egress. See
  `/private/tmp/branespace-normalized-command-engine.log`.
- `python -B -m unittest
  tests.architecture.governance.test_policy_storage_composition
  tests.architecture.repository.test_import_and_core_boundaries -v` supplied 57
  passing architecture checks. The combined first run also included the new NUL
  test, whose expected HTTP status was corrected from 400 to the existing 422
  contract and passed on rerun; no implementation failure was concealed.
- Ruff, diff whitespace and the skill's default structural policy passed for the
  changed source scopes. SQL Server code and schema are present, but native
  execution is unrun: `pyodbc.drivers()` still returns an empty list on this host.

The review at this checkpoint identified the shared input/content foreign-key
gap addressed below. Schedule deletion/retention coordination, personal/scheduled
command fields, business-record fields, Memory/vectors and skill ledgers remain
open. This is not a completed database correction or a dev-cutover gate.

## Pending-input reference checkpoint — 2026-10-16

The five fresh native schemas now enforce
`conversation_pending_inputs(input_id, command_object_id)` against the exact
retained pair in `structured_content_references`. Referencing another input's
existing content is rejected, as is deleting a current input's reference. This
does not replace the remaining command-field normalization work.

Personal `put`/`advance` receive changed content through their existing typed
storage port. Managed `create` requires a `ManagedInputCommand` through
`PendingInputStore`. Native adapters create the input brane and publish its
content before projecting the queue row, inside the existing operation savepoint.
Managed edits publish before advancing the current reference in the same outer
transaction. Caught publication failures roll back the new content, graph and
queue facts. Conversation deletion removes queue rows before retained content.

Application command owners import no native adapter. Added architecture checks
exercise the same port-call signatures on SQLite, PostgreSQL, Oracle, MySQL and
SQL Server. SQL, driver details, foreign keys and savepoints remain in the data
layer. No old-schema importer, conversion path or compatibility shim was added.

Focused commands and results (main-checkout Python 3.14, `-B -m unittest`, `-v`):

- `tests.integration.agents.pending_inputs.test_queue.SQLitePersonalPendingTests`,
  `tests.integration.agents.pending_inputs.test_managed_storage.SQLiteManagedQueueStorageTests`
  and the three shared cases below passed 42 checks. Log:
  `/private/tmp/branespace-pending-owner-sqlite.log`.
- `tests.integration.substrate.objects.test_object_store.<Engine>StructuredContentTests`:
  `test_database_rejects_pending_input_without_its_exact_content_reference`,
  `test_caught_personal_publication_failure_rolls_back_content_and_input`, and
  `test_personal_queue_publishes_and_reopens_commands_in_selected_database`
  passed on SQLite, PostgreSQL, Oracle and MySQL. The Oracle rollback fixture was
  corrected to use unique content because its class shares a disposable schema;
  a body retained by a preceding case must survive rollback. Logs:
  `/private/tmp/branespace-pending-owner-{postgresql,oracle,mysql}.log` and
  `/private/tmp/branespace-pending-owner-oracle-rerun.log`.
- PostgreSQL additionally passed the managed store's caught-publication-failure
  and deletion cases, `PostgreSQLObjectRosterTests` and
  `PostgreSQLQueueCohortTests` in `tests.integration.substrate.restore.native`
  (26 checks including the three shared cases). The reference-deletion fixture
  was corrected to catch the expected constraint error before session teardown
  wraps driver exceptions; its rerun passed. Log:
  `/private/tmp/branespace-pending-owner-postgresql-rerun.log`.
- `tests.architecture.governance.test_policy_storage_composition`,
  `tests.architecture.repository.test_import_and_core_boundaries`,
  `tests.integration.governance.managed_service.test_queue_http.SQLiteQueueHttpTests`
  and `tests.integration.substrate.restore.custody.test_backup_objects.BackupObjectsTests`
  passed 79 checks. Log: `/private/tmp/branespace-pending-interface-http.log`.
- The two deterministic Engine cases named in the preceding checkpoint, plus
  `PendingInputTests.test_idempotent_enqueue_and_projection_rebuild` and
  `PendingInputTests.test_command_revisions_reopen_from_database_without_file_writes`,
  passed four checks. Log: `/private/tmp/branespace-pending-command-engine.log`.
- Three `StorageSetupOperationsTests` cases passed: transport validation,
  rejection of unadopted secret references, and reconciliation after entered
  initializer failure. These cover a separate fresh managed CLI initialization
  correction exposed by recovery testing: wrap its fallback vault in the
  existing `BootCredentialResolver` before passing it to the setup interface.
  Existing home ownership and secret-custody checks remain in effect.

Recovery fixtures now assert database-owned command/message bytes, with zero
physical command files in the backup roster. Physical-file publication and
acknowledgement-loss coverage remains in `BackupObjectsTests`. PostgreSQL's
checked-in native schema/archive profiles deliberately remain unchanged during
this R&D iteration, so the ordinary backup gate rejects the new schema. The
disposable rehearsal uses exact temporary profiles derived from a separate fresh
database, not the database under test. Four recovery cases passed with that
fixture: CLI backup/restore with renewed private access, interrupted finalization
without replaying native replacement, deletion exclusions, and completed-turn
history read through HTTP after restore and renewed membership. The history
fixture explicitly removes its queued input before admitting the separate direct
turn; it does not bypass the single-intake-owner rule. Logs:
`/private/tmp/branespace-pending-disposable-restore.log` and
`/private/tmp/branespace-pending-disposable-restore-lifecycle.log`, with the history
rerun in `/private/tmp/branespace-pending-disposable-history.log`.

Final Ruff formatting/lint, Python parsing and diff whitespace checks passed.
The skill's default structural checker passed all 26 changed parent scopes;
`/private/tmp/branespace-pending-structure.json` records their coverage.

These are disposable conformance checks, not native recovery qualification.
SQL Server native execution, the complete fresh-instance workflow and final
recovery-profile reconciliation remain outstanding. The dev home is unchanged.

## Normalized steering command checkpoint — 2026-10-17

Steering updates now use typed relational content in all five selected adapters.
The existing personal-input port reads text and the optional presenter surface
from native columns under the caller's snapshot. It reconstructs and verifies the
captured content identity without reading the retained JSON representation.
Absent and empty surfaces remain distinct; Unicode is bounded by UTF-8 bytes.
Native keys and constraints bind the normalized command to its retained content,
while input ownership, exact revision, turn targeting and lifecycle stay with the
existing personal-input owner. The pending-input writer publishes both records
under its existing savepoint; ordinary/function/routing and scheduled command
fields remain separate unfinished work.

The closest real-interface check runs the existing hosted worker/model/tool loop
with deterministic local providers. It enqueues steering, catches an injected
failure after content publication, verifies that no input/event survived, retries
that proved-aborted local transaction, edits the pending update and delivers the
edited text at the next model boundary. Both edit and model-context reads reject
any attempt to read JSON. A late update remains held rather than replayed.
The fixture's old hook targeted a method the current worker no longer calls; the
test now hooks the current caller-owned transaction and requires two invocations.
The failed-insert fixture also uses distinct content per attempt so an existing
idempotent body cannot skip the injected insert failure.

Focused commands use the main checkout's Python 3.14 with `-B -m unittest` and `-v`:

- `tests.unit.agents.sessions.test_steering_content` and the three SQLite cases
  below passed eight checks in 1.730 seconds. Log:
  `/private/tmp/brane-steering-relational-sqlite-2.log`.
- `tests.integration.substrate.objects.test_object_store.<Engine>StructuredContentTests`:
  `test_steering_reads_native_fields_with_exact_unicode_and_surface`,
  `test_steering_native_constraints_and_captured_digest_are_enforced`, and
  `test_steering_rollback_and_last_reference_cleanup_are_atomic` passed on
  SQLite, PostgreSQL, Oracle and MySQL. They cover missing normalized rows despite
  intact JSON, native FK/shape/byte constraints, corrupted fields, rollback,
  shared-content retention and last-reference cleanup. Logs:
  `/private/tmp/brane-steering-relational-postgresql.log`,
  `/private/tmp/brane-steering-relational-oracle-2.log`,
  `/private/tmp/brane-steering-relational-mysql.log` and
  `/private/tmp/brane-steering-relational-mysql-checks.log`.
  Native errors are asserted before public session teardown translates them.
  MySQL CHECK violations require its specific `3819` OperationalError; FK failures
  use IntegrityError. Oracle runtime grants now admit the new table explicitly.
- The two steering delivery/late-update cases in
  `tests.integration.agents.pending_inputs.test_steering.SteeringTests` passed,
  as did 63 selected-storage/import architecture checks. Logs:
  `/private/tmp/brane-steering-relational-boundaries.log` and
  `/private/tmp/brane-steering-relational-worker-final.log`; the latter resolves
  the first run's delivery-fixture failure. Nine focused ADR checks passed in
  `/private/tmp/brane-native-vector-provisioning-adr-final.log`.

Review covered exact ownership/currentness, no JSON fallback, bounded reads,
savepoint participation, native grants and deletion. The default structural
checker passed 26 affected source parent scopes. SQL Server has the same typed
implementation and fresh schema but no native execution evidence on this host.
These checks are R&D evidence; no live dev restart/reset, release qualification
or canonical recovery-profile repin occurred.

## Scheduled conversation deletion checkpoint — 2026-10-17

The owner-approved ADR-172 amendment now coordinates permanent conversation
removal with retained scheduling history. Native keys in all five fresh schemas
link scheduled targets to live conversation/turn projections or exact content-free
deletion tombstones. Reuse tasks pause for deliberate edit/save; new-conversation
tasks keep their state. Historical outcomes remain unchanged and no work replays.
SQL and DDL remain in the selected adapters behind the scheduling port.

The [focused checkpoint](scheduled-conversation-deletion.md#implementation-checkpoint--2026-10-17)
records the reproduced defect, 53 passing Python checks across SQLite, PostgreSQL,
Oracle and MySQL, five Web Shell interactions, type checking, and the disposable
PostgreSQL native backup/restore rehearsal. SQL Server native execution remains
outstanding. Release profiles remain unchanged; the native rehearsal uses exact
temporary profiles from an independent fresh schema. Command and schedule-field
normalization and standalone skill ledgers are still unfinished. No live dev
home reset, storage migration, runtime activation or release build occurred.

## Normalized schedule metadata checkpoint — 2026-10-17

The schedule owner now reads title, calendar-provider selection, conversation
mode, execution family and the closed recurrence fields from native relational
columns in the selected database. `scheduled_definition_metadata` has the exact
captured content identity as its candidate key. A foreign key from each retained
schedule definition requires that metadata; another key binds it to the immutable
content object. Native constraints enforce bounded text, supported enum values,
calendar ranges and the distinction between one-time and recurring schedules.
There is no EAV representation or second database.

`ScheduleStore.definition_content` keeps this behind the existing storage port.
Private reads retain their ownership check, and conversation deletion uses the
same port. The shared deterministic `ScheduleMetadata` value is consumed by
application admission and all five adapters; it adds no provider behavior or SQL
to the kernel. Saving validates metadata before creating a parent, then captures
it in the existing writer transaction. Titles retain whitespace and Unicode
within a maximum of 160 characters including whitespace.

A read reconstructs metadata from typed fields and checks the resulting exact
encoding against the retained definition. It cannot silently use the JSON copy
if fields are missing or altered. Rebuild restores all historical metadata from
canonical definition events and their retained bodies in the existing writer.
Identical content across revisions shares one metadata row. **The captured
execution submission is still read from its exact JSON encoding.** Normalizing
its profile selections, text and family-specific controls is the next separate
owner task; this checkpoint does not claim the full schedule command is 3NF.

Focused R&D verification, using the main checkout's Python 3.14 with `-B`, passed
37 distinct checks (32 behavior/recovery checks and five architecture checks):

- `PYTHONPATH=. python -B -m unittest
  tests.integration.substrate.objects.test_object_store.<Engine>StructuredContentTests.<case>`
  ran these six cases on SQLite, PostgreSQL, Oracle and MySQL:
  `test_scheduled_definition_uses_selected_database_without_files`,
  `test_database_enforces_schedule_parent_content_and_current_definition`,
  `test_rejected_schedule_save_leaves_no_partial_parent`,
  `test_schedule_metadata_retains_revisions_and_rebuilds_native_fields`,
  `test_schedule_metadata_native_constraints_protect_shape_and_custody`, and
  `test_schedule_metadata_rollback_and_admission_leave_no_partial_parent`.
  Native fixtures ran through `/private/tmp/brane-run-native-postgresql.py`,
  `/private/tmp/brane-run-schedule-oracle.py` and
  `/private/tmp/brane-run-mysql-retirement-observed.py` with those exact selectors.
  Logs: `/private/tmp/brane-schedule-metadata-{sqlite,postgresql,oracle,mysql}.log`.
  These use disposable databases/schemas. The last case was strengthened with
  malformed enum types and rerun on SQLite; its final log is
  `/private/tmp/brane-schedule-metadata-admission-final.log`.
- `tests.integration.agents.pending_inputs.test_scheduled_tasks.ScheduledTaskTests`
  cases `test_definition_revisions_stay_in_database` and
  `test_projection_rebuild_restores_definition_and_occurrences` passed in
  `/private/tmp/brane-schedule-metadata-first.log`. Its two injected save/edit
  rollback cases also passed, alongside `SQLiteScheduledDeletionTests` cases
  `test_deleted_reuse_requires_explicit_save_and_preserves_profile` and
  `test_deleted_new_conversation_keeps_history_rebuild_and_future_admission`,
  and `test_selected_queue.SQLiteSelectedQueueTests.test_scheduled_dispatch_executes_once_and_is_inspected_over_http`.
  The latter uses the existing deterministic local Engine fixture. Log:
  `/private/tmp/brane-schedule-metadata-integration.log`.
- `PYTHONPATH=. python -B /private/tmp/brane-run-schedule-postgresql-restore.py
  /private/tmp/brane-schedule-restore-profile-rehearsal.py` passed the native
  `PostgreSQLScheduledHistoryRestoreTests` scenario, including reading retained
  definitions, rebuilding, and keeping reuse paused after restoration. Log:
  `/private/tmp/brane-schedule-metadata-restore.log`. Expected native profiles
  come from an independent fresh disposable schema; release profiles are unchanged.
- `tests.architecture.conversations.test_accepted_scheduling_adr` passed both
  checks. Three selected `ArchitectureBoundaryTests` in
  `tests.architecture.repository.test_import_and_core_boundaries` passed:
  `test_sqlite_code_lives_only_in_data_layer`,
  `test_kernel_does_not_import_concrete_layers`, and
  `test_data_layer_does_not_import_app_bootstrap_or_surfaces`. Log:
  `/private/tmp/brane-schedule-metadata-boundaries.log`.

The review challenged JSON fallback, shared-content identity, rebuild order under
foreign keys, transaction rollback, invalid input types, read ownership and native
grants. Ruff, changed-file AST parsing and whitespace checks pass. The default
structure checker passes all 21 affected parent scopes; the report is
`/private/tmp/brane-schedule-metadata-structure.json`. Oracle cleanup was verified
with zero remaining principals from this disposable fixture. SQL Server's statement and schema changes are present but have not run on
its native engine. Its predicate syntax was checked against the
[SQL Server REGEXP_LIKE reference](https://learn.microsoft.com/en-us/sql/t-sql/functions/regexp-like-transact-sql?view=sql-server-ver17);
this is not execution evidence. Fresh full-instance rehearsal and release
qualification are still outstanding. No live dev reset/restart, legacy migration,
plugin activation, release build or compatibility repin occurred.

## Normalized ordinary queued commands checkpoint — 2026-10-17

Ordinary text commands now read their captured profile revision, ordered text
blocks, model override and presenter context from native relational rows through
`PersonalPendingInputReader.command`. All five adapters implement this port in
the same selected database and snapshot as the queue. The exact command encoding
remains in that database for canonical digest comparison and rebuilding; it is
not the ordinary read path. Missing or altered normalized fields cannot silently
fall back to JSON or an old command file. Explicit field-presence flags preserve
omitted values versus null/default/empty values exactly.

Fresh schemas add `personal_command_kinds`, `personal_text_commands` and
`personal_command_text_blocks`. Candidate keys and foreign keys connect commands
to their retained content, exact captured model-profile revision and ordered
text children. The captured profile projection is checked against its canonical
creation/replacement event, including historical revisions selected before a
profile edit. This is historical identity, not permission to execute: the current
profile, presenter and grants are still reviewed at admission. Application read paths
contain no provider-specific SQL; native routines stay in the data-layer adapters.

`BoundPersonalPendingInputs.rebuild_commands` reconstructs every retained revision
for one owned input in its existing writer/savepoint. Injecting a failure after
the second revision is repaired rolls back both repairs, even when the caller
catches the error and commits. Rebuilding neither submits nor replays work.
Managed queued commands reuse the strengthened exact-profile proof.

The initial closest-interface probe failed when a structured JSON read was
forbidden. The same enqueue/read probe now succeeds. Focused commands use
`PYTHONPATH=.` and the main checkout's Python 3.14 with `-B -m unittest`:

- `tests.integration.substrate.objects.test_object_store.<Engine>StructuredContentTests`
  cases `test_ordinary_command_preserves_presence_and_unicode_without_json_reads`,
  `test_ordinary_command_corruption_missing_rows_and_rebuild_preserve_revisions`,
  `test_ordinary_command_native_constraints_and_exact_profile_fact`,
  `test_ordinary_capture_after_profile_edit_retains_exact_historical_selection`,
  `test_ordinary_rebuild_failure_rolls_back_every_revision`,
  `test_caught_personal_publication_failure_rolls_back_content_and_input`,
  `test_managed_commands_retain_exact_profile_revision_after_profile_edit`, and
  `test_managed_commands_read_ordered_relations_without_json_or_files` pass on
  SQLite, PostgreSQL, Oracle and MySQL. Native fixtures use
  `/private/tmp/brane-run-native-postgresql.py`, `/private/tmp/brane-run-schedule-oracle.py`
  and `/private/tmp/brane-run-mysql-retirement-observed.py` with those exact selectors.
  Logs: `/private/tmp/brane-ordinary-native-{postgresql,oracle,mysql}.log` and
  `/private/tmp/brane-ordinary-rebuild-{oracle,mysql}.log`; SQLite fixture corrections
  are in `/private/tmp/brane-ordinary-sqlite-followup.log` and the final boundary log.
- `test_queue.PendingInputTests` passes its 14 focused queue scenarios. Its old
  missing-reference fixture attempted a deletion now correctly rejected by a
  foreign key. It now verifies that rejection and rejection of missing typed
  fields despite intact JSON and a legacy file. Final exact-case log:
  `/private/tmp/brane-ordinary-worker-sqlite.log`.
- `test_selected_queue.<Engine>SelectedQueueTests` cases
  `test_http_edits_order_actual_worker_and_reloaded_receipts`,
  `test_restart_pauses_until_authenticated_resume_retaining_captured_profile`, and
  `test_revoked_model_grant_prevents_queued_prompt_egress` pass on SQLite and
  PostgreSQL through the deterministic local HTTP/Engine fixture, with
  `BRANESPACE_TEST_ENGINE_ROOT=/private/tmp/branespace-unified-plugin-storage-20261017`.
  Logs: `/private/tmp/brane-ordinary-worker-{sqlite,postgresql}.log`.
- `tests.unit.agents.sessions.test_ordinary_content` passes four shape, encoding,
  Unicode/byte-bound and family-separation checks. The three selected queue-reader
  checks `test_reader_has_no_write_authority_and_expires_with_its_context`,
  `test_reader_rejects_foreign_principal_participants_and_thread`, and
  `test_input_graph_event_and_projection_are_atomic` pass on SQLite and PostgreSQL.
  Logs: `/private/tmp/brane-ordinary-final-boundaries.log` and
  `/private/tmp/brane-ordinary-recovery-boundaries-postgresql.log`.

The native backup rehearsal exposed a real pre-existing restriction: PostgreSQL's
object-roster reader treated every queued input as managed-user intent. It now
recognizes the bounded local ordinary-text contract only after validating the
canonical local binding, private conversation owner and absence of managed-origin
facts. It retains every content-changing revision and never includes database
command bodies in the physical-file archive. `PostgreSQLObjectRosterTests` passes
18 custody/negative checks, including a forged local actor label under another
private owner. The corrected adversarial fixture appends a forged graph; it does
not rewrite immutable events. Its final log is
`/private/tmp/brane-ordinary-actor-boundary-final.log`.

`PYTHONPATH=. python -B /private/tmp/brane-run-schedule-postgresql-restore.py
/private/tmp/brane-ordinary-restore-profile-rehearsal.py` passes all three
`PostgreSQLOrdinaryCommandRestoreTests`: native archive replacement retains both
edited command revisions and their relational reads, missing local binding denies
capture, and managed lineage cannot be reinterpreted as local. Exact expected
profiles come from an independent disposable fresh schema; release profiles are
unchanged. Log: `/private/tmp/brane-ordinary-native-restore-final.log`.
**The existing personal-queue restriction to initial storage history remains.**
The restored data is inspectable through the native storage contract, while old
runtime readers and replacement-history personal execution remain fenced. This
is data-recovery evidence, not a completed desktop restore/resume experience.

The challenge pass covered missing normalized rows, wrong historical profile
facts, writer failure, immutable event protection, cross-owner capture and native
restoration. SQL Server has the matching implementation and fresh schema but no
native execution evidence here. The three `ArchitectureBoundaryTests` in
`tests.architecture.repository.test_import_and_core_boundaries` pass again after
the backup correction: `test_sqlite_code_lives_only_in_data_layer`,
`test_kernel_does_not_import_concrete_layers`, and
`test_data_layer_does_not_import_app_bootstrap_or_surfaces`. Log:
`/private/tmp/brane-ordinary-imports-final.log`. Ruff check/format and AST parsing
pass for all 38 changed Python files, and `git diff --check` is clean. The default
structure checker passes all 32 affected parent scopes without added exceptions;
report: `/private/tmp/brane-ordinary-structure-final.json`. Both disposable Oracle
fixture cleanups were independently verified with zero retained test principals.
No live dev reset, Core restart, legacy migration, plugin activation, release
build or qualification occurred.

Ordinary commands with Agent controls/attachments, function-tool and routing
commands, captured schedule submissions, remaining owner normalization and
standalone skill ledgers still require work. This checkpoint completes only the
ordinary text queue slice and does not claim the whole structured-data correction
or desktop recovery is ready for cutover.

## Normalized queued Agent/contextual commands checkpoint — 2026-10-17

R&D extends the ordinary queue contract to saved Agent selections, attachments,
attachment consent and captured Run limits. `OrdinaryCommand` retains explicit
presence, null/empty response selections, ordered operators and text, and both
exact profile revisions. `personal_text_commands` is now named
`personal_ordinary_commands` in the fresh schemas. Its model/Agent revision keys,
`personal_command_attachments`, `personal_command_run_defaults`, and
`personal_command_response_operators` hold those host-owned fields relationally.
Attachment versions/file identities are shared captured references, not copied
file bodies. `captured_sequential_profile_revisions` connects each revision to its
profile identity and exact canonical snapshot event. Historical selection proof
is separate from current permission and execution admission.

All five adapters read these fields through the existing bound personal-input
port. Missing or altered rows fail; no ordinary command can fall back to JSON.
The exact encoding remains in the selected database for digest validation and
rebuild. Rebuild repairs every retained command revision in the existing writer;
new-child failure rolls back the command, graph, profile capture and exact body,
even when the caller catches the failure. SQL and driver details remain in the
native adapters. Function-tool/routing bodies still take their explicitly
unfinished path. The selected-runtime intake gate has not been widened.

The initial native port reproduction failed with `AssertionError: JSON read`.
The corrected scenario and focused native checks use the main checkout's Python
3.14, `PYTHONPATH=.` and `-B -m unittest -v`. These exact cases on
`tests.integration.substrate.objects.test_object_store.<Engine>StructuredContentTests`
passed on SQLite, PostgreSQL, Oracle and MySQL:

- `test_contextual_command_reads_native_limits_attachments_and_selections`
- `test_contextual_command_preserves_historical_agent_revision`
- `test_contextual_command_constraints_and_canonical_agent_reference`
- `test_contextual_command_missing_or_changed_children_fail_until_rebuilt`
- `test_contextual_command_caught_insert_failure_rolls_back_capture`

The native runs also passed
`test_ordinary_command_preserves_presence_and_unicode_without_json_reads`.
Their bounded disposable runners are `/private/tmp/brane-run-native-postgresql.py`,
`/private/tmp/brane-run-schedule-oracle.py` and
`/private/tmp/brane-run-mysql-retirement-observed.py`, with the six fully qualified
selectors. Logs are `/private/tmp/brane-contextual-{postgresql,oracle,mysql}.log`.
SQLite logs are `/private/tmp/brane-contextual-after.log` and
`/private/tmp/brane-contextual-boundaries.log`; the five
`tests.unit.agents.sessions.test_ordinary_content.OrdinaryContentTests` cases pass.
Oracle cleanup was independently checked: zero retained fixture users.

The 14 `tests.integration.agents.pending_inputs.test_queue.PendingInputTests`
scenarios passed, along with the three import/storage architecture checks named
in the previous checkpoint. The restart fixture now supplies a real saved Agent
and complete captured limits; its former placeholder could never pass the HTTP
request contract. Initial log: `/private/tmp/brane-contextual-queue.log`; the
corrected restart check is `/private/tmp/brane-contextual-intake-sqlite.log`.

A disposable integrated scenario uploads a physical file through HTTP, captures
a queued Agent command, reopens it with JSON command reads disabled, and submits
the recovered fields through the real HTTP turn endpoint. The accepted turn
retains its exact artifact version and Run limits. This is
`tests.integration.agents.session_workers.test_selected_sequential_intake.<Engine>SelectedSequentialIntakeTests.test_queued_contextual_intent_reopens_relationally_before_http_acceptance`,
which passed on SQLite and PostgreSQL. Logs are
`/private/tmp/brane-contextual-intake-{sqlite,postgresql}.log`. The existing fixture
uses synthetic presenter readiness and explicitly admitted test execution profiles;
this verifies persistence and acceptance, not a model/tool run or production
admission.

`PYTHONPATH=. python -B /private/tmp/brane-run-schedule-postgresql-restore.py
/private/tmp/brane-ordinary-restore-profile-rehearsal.py` passed the three ordinary
backup/restore cases again against independent disposable schema profiles. Log:
`/private/tmp/brane-contextual-restore-postgresql.log`. The backup scope remains
ordinary text: contextual commands need their file-reference closure implemented
before that scope can widen. Restored personal execution remains fenced as noted
above. No checked-in release profile changed.

The challenge pass inspected exact optional values, canonical revision proofs,
rollback after a caught failure, native keys/constraints, JSON fallback, schema
custody/grants, and backup eligibility. Ruff, changed-file AST parsing, whitespace
checks and the default structure checker pass without exceptions; the latter
report is `/private/tmp/brane-contextual-structure.json`. SQL Server has equivalent
source/schema changes but no native execution evidence. No live-home reset,
restart, migration, activation, release build or qualification occurred.

Remaining work includes function-tool/routing commands, captured schedule
submissions, the other owner-normalization work, backup closure for the newly
normalized command families, and the full fresh-instance rehearsal. This is one
completed persistence slice, not completion of the single-database correction.

## Normalized queued function-tool commands checkpoint — 2026-10-17

R&D now captures function-tool command fields in the selected database through
all five native adapters. `personal_tool_commands` holds the exact Agent revision,
Run limits, optional-field presence and surface context. Shared ordered text and
attachment rows reference `personal_command_kinds`.
`personal_tool_read_requests`, `personal_tool_read_arguments` and
`personal_tool_response_operators` retain request/argument order, call limits and
response selections. `captured_tool_binding_references` connects each exact
binding digest to a canonical saved-profile event and binding position; reuse of
a binding ID after a profile edit cannot redirect an older request. Historical
proof remains distinct from current grants or execution admission.

Plugin-defined argument objects remain bounded canonical JSON values inside their
own rows: their internal keys are opaque to Core. Host-owned relationships and
controls are relational. The exact command encoding remains in the same database
for identity verification and rebuild; normal function-tool reads cannot use it.
Missing or changed children fail closed. Rebuild retains every captured revision,
and a caught child-insertion failure rolls back profile/binding capture, command
rows, exact encoding and graph changes together. Argument reads stop at 33 rows
and reject totals above the existing 32-argument contract.

The initial port reproduction failed with `AssertionError: JSON read`. Focused
native tests then exposed Oracle's eager JSON-CLOB decoding and a supplementary
Unicode boundary error in fixed-size CLOB slices. The adapter now reads bounded
CLOB locators, and the argument/shared-text triggers count UTF-8 bytes with
[Oracle's documented LOB conversion](https://docs.oracle.com/en/database/oracle/oracle-database/19/arpls/DBMS_LOB.html).
The temporary conversion buffer is freed on success and failure; it is not a new
persistent file or content store.

Using the main checkout's Python 3.14 with `PYTHONPATH=.` and `-B -m unittest -v`,
these seven methods on
`tests.integration.substrate.objects.test_object_store.<Engine>StructuredContentTests`
pass on SQLite, PostgreSQL, Oracle and MySQL:

- `test_tool_command_reopens_without_serialized_command_reads`
- `test_tool_command_large_opaque_arguments_and_explicit_empty_selection`
- `test_tool_command_historical_binding_survives_profile_edit`
- `test_tool_command_native_constraints_and_binding_witness`
- `test_tool_command_missing_children_rebuild_every_retained_revision`
- `test_tool_command_failed_or_unknown_binding_capture_leaves_no_partial_rows`
- `test_tool_command_corrupt_argument_fanout_is_bounded`

The native runners from the preceding checkpoint were called with these explicit
selectors, plus `test_contextual_command_reads_native_limits_attachments_and_selections`.
Logs: `/private/tmp/brane-tools-postgresql.log`, `brane-tools-mysql.log`,
`brane-tools-oracle-final.log`, and `brane-tools-{postgresql,oracle,mysql}-bounds.log`
in the same temporary directory. Earlier Oracle failures remain in
`brane-tools-oracle.log` and `brane-tools-oracle-after.log`.
`/private/tmp/brane-tools-local-final.log` records 15 passing SQLite, typed-command,
ordinary rebuild and import-boundary checks. The three typed cases are
`tests.unit.agents.sessions.test_tool_content.ToolContentTests`; the three
architecture selectors are the same `ArchitectureBoundaryTests` named above.
Independent Oracle cleanup inspection found zero remaining fixture users across
all four runs (12 principals): `brane-tools-oracle-cleanup-check.txt`.

The existing deterministic background queue scenario was strengthened to forbid
serialized-command reads while the actual hosted model/tool/model worker runs:
`tests.integration.agents.pending_inputs.test_steering.SteeringTests.test_background_queue_starts_real_hosted_turn_without_browser_submission`.
It passes with `BRANESPACE_TEST_ENGINE_ROOT=/private/tmp/branespace-unified-plugin-storage-20261017`;
log: `/private/tmp/brane-tools-worker-after.log`. The initial run exposed the
existing selected-storage intake fence (`brane-tools-worker.log`). The rehearsal
now explicitly supplies complete test-host admission. **This proves the relational
storage-to-worker path, not production eligibility for queued function-tool intake.**
That boundary remains unchanged and unfinished.

`PYTHONPATH=. python -B /private/tmp/brane-run-schedule-postgresql-restore.py
/private/tmp/brane-ordinary-restore-profile-rehearsal.py` passed all three existing
ordinary-text recovery cases against independent disposable schema profiles.
Log: `/private/tmp/brane-tools-restore-postgresql.log`. Backup eligibility remains
ordinary text; function-tool/contextual file closure and restored personal
execution remain unfinished. No release profile was repinned.

The challenge pass checked exact historical proofs, native FKs, optional-field
semantics, corrupted argument fanout, Unicode bounds, rollback, rebuild, adapter
boundaries and backup admission. Ruff, AST parsing, whitespace checks, and the
default structure checker pass without exceptions; report:
`/private/tmp/brane-tools-structure.json`. Common command logic is AST-equivalent
across the five adapters after native placeholder normalization. SQL Server source
and schema are implemented but its native execution remains unverified.

Next: routing commands and captured schedule submissions, followed by remaining
owner normalization and fresh-instance/recovery integration. This is a completed
storage slice, not completion of the single-database correction. No live dev-home
reset, restart, migration, activation, release build or qualification occurred.

## Normalized queued router commands checkpoint — 2026-10-17

Router commands now read relational rows in all five adapters. The exact saved
router revision references its canonical event. Agent and router commands share
execution controls, ordered read requests, opaque argument values and response
selections; separate typed rows retain the exact selected profile revision.
This replaces the preceding checkpoint's tool-only table names. Profile-owner
normalization remains separate unfinished work.

A router has not chosen its destination at capture time. One binding ID can name
different exact bindings in its candidate Agents, so each request references all
matching saved bindings. Missing even one alternative fails verification, although
the serialized command still contains the same binding ID. These are historical
references, not grants or destination selection. Reads use no serialized command
fallback; rebuild retains edited revisions, and failed captures roll back together.

With the main checkout's Python 3.14, `PYTHONPATH=.` and `-B -m unittest -v`, these
six methods on `<Engine>StructuredContentTests` in
`tests.integration.substrate.objects.test_object_store` pass on all four tested DBs:

- `test_router_command_reopens_without_serialized_command_reads`
- `test_router_command_preserves_optional_fields_and_basic_destination`
- `test_router_command_keeps_historical_candidate_binding_alternatives`
- `test_router_command_constraints_and_exact_router_witness`
- `test_router_command_missing_alternative_and_children_fail_until_rebuilt`
- `test_router_command_failed_capture_rolls_back_all_candidate_references`

The preceding checkpoint's native runners received these six selectors and its
seven function-tool selectors: 13 cases pass per native database. Logs are
`/private/tmp/brane-router-{postgresql,oracle,mysql}.log`; SQLite and typed cases
are in `brane-router-sqlite.log` and `brane-router-tool-regressions.log` there.
All ten `test_ordinary_*`/`test_contextual_*` SQLite methods pass too.
The initial `brane-router-before.log` preserves the forbidden JSON-read failure.

The three cases in `tests.integration.agents.pending_inputs.test_routing_queue`,
`QueuedFunctionToolHttpTests.test_routed_queue_receipt_is_readable_but_its_key_cannot_submit_or_cancel`
in `test_function_tool_queue`, and the preceding hosted-worker selector pass with
`BRANESPACE_TEST_ENGINE_ROOT=/private/tmp/branespace-unified-plugin-storage-20261017`.
Log: `/private/tmp/brane-router-handoffs.log`. Production intake restrictions remain.
The preceding PostgreSQL restore command passes its three ordinary-text cases
with disposable schema profiles: `brane-router-restore-postgresql.log`.

The challenge pass covered unresolved alternatives, historical/current authority,
missing children, rollback and rebuild. Three preceding import-boundary checks,
Ruff, whitespace checks, AST-equivalent common adapter logic, and the default
structure checker pass (20 scopes, no exceptions; `brane-router-structure.json`).
Oracle cleanup independently confirmed zero retained fixture principals (three).
SQL Server native execution is unverified. No live-home change, compatibility
migration, release repin or qualification occurred. Next: captured schedule
submissions and remaining owner normalization before fresh-instance integration.

## Required before resetting the dev environment

This branch is **not ready for dev cutover**. Finish the normalized owner schemas
and constraints, Memory/relevance vectors and state, plugin activation/migration
records and skill operation ledgers in the selected database. The next work is
fresh-schema correctness; no legacy importer, compatibility shim or old-home
repair is required. The captured JSON representation is an intermediate step,
not a completed 3NF model.

Run the smallest fresh-instance integrated workflow across the supported adapters
and current-version database/file-store recovery once the schema is settled.
SQL Server native execution remains unverified on this host. Reconcile native
recovery schema profiles for the new model; successful inventory checks alone do
not prove restore. Reset only the approved development environment when the
replacement is ready. No dev reset, live data migration or Core restart has yet
been performed. Release qualification and public publication remain separate.

The captured schedule submissions named as next work in the earlier checkpoint
are now implemented; see [the scheduled-command checkpoint](scheduled-command-storage-rd.md).
Saved router fields are also normalized; see [the saved-router checkpoint](saved-router-storage-rd.md).
The remaining plugin business-field and standalone operation-ledger decisions
are tracked in [the ownership audit](ownership-audit.md).
