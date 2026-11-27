# Plugin-declared relational record storage

Status: owner approved on 2026-10-17, including optional plugin-owned external
databases. ADR-150/175 and coordinated ADR-013/154 metadata record the accepted
boundary. This design remains non-authoritative implementation material, not
release qualification.

## Current implementation and remaining gaps

SQLite, PostgreSQL, Oracle and MySQL record writes and reads use prepared native
fields through a typed selected-session port. The actual CRM worker now creates
contacts, saves a typed query report, replaces its source and tombstones it while
preserving the report's exact historical references on each of those providers.
Create/replace publish fields atomically with the canonical graph and retained
encoding; reads no longer decode that encoding. SQLite, PostgreSQL, Oracle and
MySQL also have actual CRM recovery evidence from disposable rehearsals. The native archive
checks use fresh-schema test profiles; release fingerprints remain unchanged.

SQL Server now also has disposable fresh-schema native recovery evidence, including
restoration of native field values without decoding retained documents, removal of
later layouts and reconstruction of missing historical layouts. The
[SQL Server reconstruction checkpoint](../platforms/personal-desktop-lifecycle.md#rd-checkpoint-sql-server-native-record-reconstruction-2026-10-19)
records exact commands, interruption coverage and limitations. Canonical release
fingerprints remain unchanged; this is R&D evidence. It has no serialized fallback. The existing
`DomainRecordProjectionStore` remains an identity, lifecycle and derived display
projection, separate from complete native business fields. Native CLI activation
now coordinates idle-service schema preparation through the existing preparation
and exclusive-maintenance gates. The current CRM/ERP field review is recorded
below. Browser-triggered coordination, real OS-manager rehearsal and the complete
disposable installation/update/recovery workflow remain open. Logical deletion is
implemented; physical erasure remains outside ADR-150's accepted contract.

The initial audit of official plugin commit
`95e152f568246b74e8f56c3da6d28b28c5bc6c6c` found these consumers:

| Plugin | Record types | Top-level scalar fields | Array fields | Declared references |
| --- | ---: | ---: | ---: | ---: |
| Simple CRM | 6 | 54 | 5 | 8 |
| Simple ERP | 8 | 69 | 3 | 9 |

Each plugin owns its inert `plugin.json` field declarations. Most arrays contain
ordered tags. The audit also identified CRM's serialized query and undeclared
historical report references. Plugin commit `17d5b3e` replaces those with
`crm.query_report.v2`: typed query conditions and ordered result rows with exact
historical references. The checkpoints below preserve the implementation and
verification history. Native field compilation alone does not prove every
plugin's model satisfies its business normalization requirements.

The two real consumers justify shared schema handling. Copying their field names
into Core would break ADR-150's plugin ownership; using a generic EAV or JSON
value table would not implement the required relational model.

## Approved durable boundary

The trusted selected storage adapter materializes the admitted inert record
schema into native relational tables. The plugin continues to define domain
names, fields, bounded value shapes, references and behavior. Core supplies the
existing record identity, immutable revision lifecycle, ownership, events and
idempotency. Native SQL, type mapping, identifiers, constraints and transactions
remain behind data-layer interfaces for SQLite, PostgreSQL, Oracle, MySQL and
SQL Server.

Plugins may also choose an external database for their separately owned data.
That remains optional; the selected instance database governs Branespace-managed
state. External ownership and data location are explicit through the applicable
connection and capability contracts, with secrets and effects governed normally.
ADR-154 remains the record authority boundary: selecting an external dataset does
not create a local mirror or fall back to Core when unavailable. This work grants
no external schema authority and does not turn independent data into Core state.

Introduce one typed, host-only record-fields port on the selected storage session.
It reads or publishes a complete version against an exact prepared declaration;
it is not a raw connection, table selector or arbitrary document writer. The
host supplies record/version/event/owner identities and a validated immutable
field tree. Plugins continue through the existing closed CRUD or same-plugin
`DomainRecordServiceV1` boundary. The kernel cannot import the compiler or an
engine adapter, and feature runtimes receive no DDL or operator credential.

Native tables are specific to one admitted record shape. Scalar business facts
use typed columns, nested records use owned child relations, and arrays use child
rows with explicit order and keys. Candidate keys, functional dependencies,
optional-value semantics and references are reviewed with the record owner;
mechanical JSON-schema conversion alone is not proof of 3NF. The adapter rejects
unsupported shapes or constraints before activation rather than retaining a
serialized fallback. A missing field table or child row is an integrity failure,
even if the old exact document encoding still exists.

The initial supported shapes cover the two concrete manifests: bounded strings,
closed enums, exact bounded integers, booleans, closed objects and bounded arrays
of those values. Type/length/range constraints use engine-native enforcement.
Absent, empty and null remain distinguishable wherever the admitted schema
permits them, including Oracle's empty-string behavior. Table, column and index
names come from the adapter's deterministic mapping of validated identities;
plugin strings never become executable SQL or unchecked identifiers.

No business uniqueness rule is inferred from a label such as `sku`,
`invoice_number` or `email`. The existing demonstrations do not promise such
uniqueness. Explicit candidate keys and foreign keys establish the declared model;
new business rules require their owner's declared schema change.

### Current CRM/ERP field review — 2026-10-19

Reviewed official plugin commit `17d5b3e`, including both manifests, their
`AGENTS.md`/README domain definitions, CRM report construction and both DML delete
dispatchers. The review concerns these demonstration models, not an inferred
accounting, deduplication or enterprise business model.

The stable record identity identifies an entity; `version_id` and
`(record_id, revision)` are candidate keys of its immutable field row. Scalar
business facts depend on that version. Owned nested objects retain that key;
ordered collections add their positions to the parent key and use parent foreign
keys. Optional-presence markers preserve absence independently of empty or null
values. They are encoding metadata, not independent business entities.

| Declared records | Dependencies and references reviewed |
| --- | --- |
| CRM account and contact | Account/contact attributes belong to their own versions. A contact references its primary account; it does not copy account attributes. Email and phone are attributes, not declared candidate keys. |
| CRM contact/account relationship | The relationship is an independently versioned role/status record with both target foreign keys. No uniqueness of a contact/account pair is promised. |
| CRM opportunity and activity | Explicit references identify the related account, contact or opportunity. Their own stage, amount, probability, due date and notes are independently supplied facts; no inferred equality of the referenced accounts is imposed. |
| CRM saved report | Query conditions, operands, ordering, selected fields and result order use typed child rows. Each result references the exact contact revision. Captured labels and summaries are explicitly named historical projections (`crm.contact.summary.v1`), constructed in `crm_dml/reports.py`; they do not replace contact truth or claim a transactionally complete query. |
| ERP partner, item and warehouse | Each owns its descriptive attributes. Partner/SKU/warehouse codes are not declared unique. Item prices and default reorder values are supplied facts. |
| ERP stock position | Item and warehouse foreign keys identify its subjects. Quantity, bin and position-specific reorder value belong to the position; the latter is not a duplicated derived item default. The demo promises no unique item/warehouse/bin business key. |
| ERP order and line | Lines reference their order, item and optional warehouse. Quantity and agreed unit price belong to each line, not to the current item price. Line numbers have no promised uniqueness constraint. |
| ERP invoice and payment | Invoice partner/order and payment invoice references remain explicit. Invoice totals, status and payment amounts are supplied register facts. The demo implements no accounting settlement or rule deriving invoice partner/currency/total from its order. |

No additional functional dependencies follow from these currently declared
business rules. Adding a uniqueness, posting or settlement rule would require
the plugin owner to declare and enforce it; field names alone cannot establish
such a rule. Historical report projections and generic display/semantic indexes
remain explicitly derived state under the event/projection model. They are not
evidence that every stored projection is a canonical 3NF business relation.

An inert declaration/DDL-plan review through `load_plugin_manifest`,
`compile_record_layout`, `materialization_layouts` and each adapter's
`record_schema_objects` passed for all 14 types. CRM has 23 field/child tables and
nine declared references; ERP has 14 and nine. Native object names were unique
within and across both plugins for SQLite, PostgreSQL, Oracle, MySQL and SQL
Server. This read-only check executed no SQL and is not an additional native
database or release qualification result. Existing native write/reference/
recovery checkpoints supply that separate behavior evidence.

Both plugins already map their legitimate DML `delete` operation to the public
`DomainRecordServiceV1.tombstone` operation. It removes the record from active
results while retaining immutable history and inbound historical references.
The selected database commits the lifecycle event, current projection and
idempotency outcome together. Permanent purge is not needed to close this storage
placement change and must not be added silently as a different deletion policy.

## Native preparation and activation

Preparation uses ADR-175's existing exclusive maintenance authority and separate
operator credentials. It consumes an exact installation candidate and its bounded
validated declarations. Discovery still reads inert data and performs no effect.
Activation orchestrates or verifies preparation before recording success, using
the existing lifecycle maintenance path. It cannot succeed with missing native
objects, mismatched declaration receipts or unverified partial DDL.

This does not extend the online-vector exception to arbitrary record DDL.
Ordinary runtime sessions are fenced while native record schema changes occur;
active work postpones the maintenance phase through the approved normal-update
workflow. Users need no new manual database provisioning step. A managed operator
may prepare the same exact schema before allowing the feature to activate.

Persist normalized preparation identity, exact declaration/artifact/compiler
coordinates, expected catalog objects and outcome in the selected database.
Reconcile partial native DDL against that finite plan before retrying. Database
engines do not all provide transactional multi-statement DDL. An expired lease
alone cannot prove completion or authorize deletion of unexplained objects.
Activation is successful only after catalog verification and the existing receipt
commit. Failure remains inspectable without starting a private store.

Already prepared exact schemas are reused across restart. An ordinary record
write performs DML only. Declaration meaning is immutable: changed meanings use a
new record type as ADR-150 requires. Retained versions keep their old prepared
shape available for inspection and recovery after plugin disable or uninstall.
No destructive cleanup of historical schema follows merely from uninstall.

## Version and reference integrity

For each admitted type, native record and version identities have explicit keys
and foreign keys to their branes and canonical lifecycle events. Every complete
version references its exact retained content encoding. Typed business fields
and child rows reference that version. Replacement creates a new version; it
does not overwrite the prior version's fields or reference targets.

Existing same-manifest record references become native relationships to the
correct stable record type. The host still checks private ownership, selected
authority and active-target status inside the writer transaction. A foreign key
proves existence and type, not permission or current admissibility. Tombstoning a
target preserves inbound historical references and forbids new current references
according to the existing command contract.

Create/replace commit the exact canonical encoding, native fields and children,
brane graph, lifecycle event, current projection and idempotency outcome in one
selected transaction. Failure in any participant rolls back the whole mutation.
Reads reconstruct fields through the new port and verify the exact canonical
version identity/digest. Historical reads and explicit projection reconstruction
use the same prepared declaration; an intact JSON encoding never substitutes for
missing native fields during an ordinary read.

The existing display/semantic rows remain named rebuildable projections. They
are verified against canonical versions and do not become the authoritative
business tables. Canonical event and exact-document custody remain explicit.

## CRM historical report correction

The CRM owner must declare the report's structure instead of concealing a query
inside a string. A new immutable report type will carry a bounded query object
with normalized conditions/order/selection fields and ordered result references.
Each result points to an exact retained contact version, not whichever contact
is current when the report is opened. Reference metadata must state the target
type and historical revision binding explicitly; Core must not infer references
from names such as `record_id`.

Result labels may be a documented historical projection of that exact captured
version. Store its provenance and reconstruction rule, rather than claiming the
snapshot is a second authoritative contact. The saved report retains its original
coverage counts, partial-result status and ordering. Reading it does not rerun
the query or overwrite source contacts. Preserve the existing authority separation
for explicitly selected external datasets; this local correction is not a remote
synchronization or migration.

## Smallest implementation and proof

1. Use disposable CRM Account/Contact declarations, including an ordered tag
   list and exact account reference. Demonstrate through real install/activation
   and HTTP CRUD that complete reads require no JSON document decode.
2. Exercise native missing/wrong-type reference rejection, optional/empty values,
   replacement history, tombstone retention, private scope, duplicate action and
   rollback of a failed child write. Inspect native keys and field custody.
3. Repeat the same port/HTTP behavior on the five engine adapters. Start with
   SQLite and the available PostgreSQL/Oracle/MySQL fixtures; record SQL Server
   as unverified until a native fixture actually runs.
4. Cover the ERP reference graph and the revised historical report using the
   same schema mechanism. Audit each owner's functional dependencies and record
   explicit projection exceptions rather than declaring the compiler sufficient.
5. Rehearse database-only native backup/restore with exact declaration/table
   inventory, historical versions and old-history rejection. Native dynamic
   objects must participate in the existing recovery catalog validation and
   mutation guards; a broad table-name prefix is not an admission rule.

These are focused R&D scenarios. Fresh schemas are the target; no legacy importer,
release repin, public publication or live development-home reset is authorized by
this design alone.

## Authority review and alternatives

The approved amendments replace ADR-150's former no-table activation rule and
extend ADR-175's normalized selected storage to native plugin-declared record
shapes, coordinated with ADR-013's activation ordering. The generic current
display projection still has no domain columns. The nested exact historical
reference extends ADR-150's top-level active-target reference grammar; existing
reference meanings are not reinterpreted. ADR-159's service remains the execution
boundary and receives no storage writer.

The concrete consumers, durable schema/authority/recovery consequences and two
alternatives are established. Embedding CRM/ERP tables directly in Core would
sacrifice independent schema ownership. Retaining generic JSON/EAV storage would
leave the required relational correction unfinished. The existing owners cover
the decision, so no new ADR identity or normative companion is warranted.

Reciprocal amendment metadata, the Current Decision Spine and executable boundary
checks accompany the approval before implementation of preparation or references.
This design is separate from the pending conversion of
standalone integration operation ledgers in
[plugin-operation-storage.md](../storage/plugin-operation-storage.md).


## Approval checkpoint — 2026-10-17

The owner approved this boundary and clarified that independently owned external
plugin databases must remain optional. ADR-150/175, coordinated ADR-013/154
metadata and the Current Decision Spine now record both choices. No ADR identity
retired and no companion was introduced. ADR-158's pre-existing 306-line metadata
was compacted without a semantic change to meet its unchanged 300-line check;
ADR-175 also retains its existing size limit.

The focused record/storage ADR tests and eleven corpus structural checks passed
**27 checks** in 0.301 seconds. Evidence:
`/private/tmp/brane-record-storage-adr-final.log`. The initial run exposed only
those two document-length failures, retained in
`/private/tmp/brane-record-storage-adr-focused.log`. This records architecture
approval and structural conformance, not implementation or engine qualification.


## Native SQLite field foundation — 2026-10-17

The first adapter slice is implemented in `data_layer/common/domain_record_fields` and
`data_layer/sqlite/extensions/domain_records`. It compiles an already validated
inert declaration into bounded, deterministic per-shape field/child tables and
explicit reference keys. The compiler performs no DDL. SQLite schema construction
returns an exact plan; the DML adapter neither creates tables nor commits. Only
disposable tests apply the plan at this checkpoint. No runtime eligibility follows
from constructing either component.

The selected Core SQLite transaction now has a tested internal adapter path for
native scalar/child writes, exact historical reads, native target-type foreign
keys, owner equality and canonical version identity verification. The test builds
real Core branes, ownership, retained encoding and lifecycle events, then publishes
fields in that same transaction. A failing child write rolls it all back. Reads
succeed while JSON-document decoding is disabled and fail on missing native rows
instead of reading the retained encoding. Optional, absent, empty, null, Unicode,
embedded NUL, ordered/duplicate array items and exact 64-bit integers are covered.

Focused command, using the development Python 3.14 interpreter with `-B` and
`PYTHONPATH=.` from this isolated checkout:

```sh
python -B -m unittest -v \
  tests.unit.extensions.test_native_record_fields \
  tests.integration.domain_records.test_selected_records.SQLiteNativeRecordFieldsTests \
  tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_core_consumers_receive_ports_instead_of_native_storage \
  tests.architecture.repository.test_accepted_plugin_domain_record_adrs.AcceptedPluginDomainRecordAdrTests.test_generic_core_and_shell_implementation_has_no_domain_vocabulary
```

**17 checks passed** in 7.594 seconds; evidence:
`/private/tmp/brane-native-record-fields-final-verified.log`. Initial failures
revealed a tuple used in the compiler's canonical identity and fixture assertions
that expected a raw SQLite exception outside the deliberately sanitized Core
session. Their logs remain in `/private/tmp/brane-native-record-fields-unit-before.log`,
`/private/tmp/brane-native-record-fields-first.log` and
`/private/tmp/brane-native-record-fields-wrapped-errors.log`. A disposable test
connection warning was corrected before the final run.

A separate probe parsed the actual unchanged CRM/ERP manifests at plugin commit
`95e152f568246b74e8f56c3da6d28b28c5bc6c6c`, generated schema-valid synthetic values,
and round-tripped all **14 types**, **30 field/child tables** and **17 declared
references** through this native adapter in disposable Core databases. Evidence:
`/private/tmp/brane-native-record-manifest-probe.py` and `.log`. This preserves the
current declarations mechanically; it does not normalize the opaque legacy CRM
report query or establish that the business schemas satisfy 3NF.

Ruff lint/format and the four affected Python structure scopes pass. Parent
`data_layer` and SQLite extension directories remain within the 15-entry limit.
The explicit test inventory adds the new unit module and removes one assignment
whose module no longer exists; ordering is intact, 60 pre-existing unassigned
modules remain, and the inventory's pre-existing 1,680-line violation is unchanged.
No size exception or limit was added. Full test inventory or exhaustive suites
were not run.

At this foundation checkpoint, still required were the host-only session port and
ordinary CRUD composition; exact catalog intent/reconciliation, controlled
maintenance and activation; native mutation/recovery guards;
PostgreSQL/Oracle/MySQL/SQL Server implementations; the
new CRM historical report/reference grammar and each owner's functional-dependency
review. Presence/cardinality fields in this prototype are structural projections
of an exact version, not a claim that schema conversion proves 3NF. Application
reads still used the old document decoder at this checkpoint; the next checkpoint
records its replacement. This is focused R&D evidence, not release qualification, a live-home migration or
permission to activate an incomplete schema.


## SQLite activation, ordinary records and recovery — 2026-10-17

The host-only `DomainRecordFieldStore` and separate `RecordSchemaMaintenance`
ports are now connected to the selected SQLite adapter. A preparation request
contains one exact release/artifact/declaration set. It conveys no operator
permission by itself. Maintenance retains the existing exclusive home custody
and native SQLite exclusion, verifies the selected revision, records canonical
brane/event intent and normalized catalog projections, then applies only the
missing objects from that exact plan. SQLite DDL and completion are transactional;
confirmed absence can be reconciled after interruption, while a lost response
requires exact readback. Missing objects from a completed plan and unexplained
existing objects are refused rather than rebuilt or adopted.

Normal CLI activation prepares missing fields when stopped-node custody is
available, then verifies them before activation success. Already prepared schemas
are reused. Native admission runs again before plugin runtime loading on restart;
a prior activation event cannot admit a missing constraint. The runtime session
exposes DML only, keeps fields in the caller's selected transaction and checks
private ownership. It reuses only pure layout compilation within a session,
never permission or history observations. All native details stay in data-layer
packages, and feature handlers retain the closed record service.

HTTP create, replace, read and tombstone flows now use the port. Native fields,
ordered children, the canonical version and the action receipt commit together.
Readback works when retained-document reads are deliberately disabled. Replacement
preserves old fields; tombstone preserves its preceding version coordinate.
Native update/delete guards protect immutable versions and child tables; insert
guards enforce declared parent membership and array bounds. Missing rows remain
integrity failures rather than a reason to decode a saved document.

Stopped-node snapshot creation and archive verification now inspect every
retained preparation and native object against canonical intent, exact definition
digests and completion facts, independently of currently installed manifests.
Unresolved intent survives as unresolved. A disposable database-only snapshot
and restore preserved both native record versions after plugin disable. Missing
constraints, an extra dependent index, changed object rosters and deleted journal
projections were rejected even after updating the archive's outer file hashes.
No restoration executes saved SQL or admits objects from a name prefix.

Focused commands used the development Python 3.14 interpreter, `-B`, and
`PYTHONPATH=.` from this isolated checkout:

```sh
python -B -m unittest -v \
  tests.integration.domain_records.test_plugin_record_activation \
  tests.integration.domain_records.test_selected_records.SQLiteSelectedRecordTests \
  tests.integration.domain_records.test_selected_records.SQLiteNativeRecordFieldsTests \
  tests.integration.domain_records.test_domain_record_commands \
  tests.unit.extensions.test_native_record_fields

python -B -m unittest -v \
  tests.integration.substrate.restore.custody.test_personal_snapshot_inventory \
  tests.integration.domain_records.test_selected_records.SQLiteNativeRecordFieldsTests.test_native_versions_and_child_membership_reject_ordinary_mutation \
  tests.integration.domain_records.test_plugin_record_activation.SQLiteRecordSchemaPreparationTests

python -B -m unittest -v \
  tests.integration.substrate.restore.custody.test_personal_snapshot_inventory.NativeRecordSnapshotTests.test_database_only_restore_preserves_historical_native_versions_after_disable \
  tests.integration.substrate.local_access.test_cli_plugin_activation \
  tests.integration.substrate.local_access.test_cli_plugin_activation_integrity \
  tests.integration.substrate.persistence.test_conversation_storage.SQLiteConversationStorageTests.test_foreign_scope_and_connection_cannot_join_session \
  tests.integration.substrate.persistence.test_conversation_storage.SQLiteConversationStorageTests.test_foreign_read_participants_cannot_escape_selected_snapshot

python -B -m unittest -v \
  tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_core_consumers_receive_ports_instead_of_native_storage \
  tests.architecture.repository.test_accepted_plugin_domain_record_adrs
```

Across these commands and the targeted reruns below, **82 distinct focused checks
passed**; overlapping runs are not added to that count. Exact test IDs and passing
logs are in `/private/tmp/brane-native-record-focused-checks.json`. The principal
logs are `/private/tmp/brane-native-record-lifecycle-fields.log` (48 passes),
`/private/tmp/brane-native-record-lifecycle-consumers.log` (12 passes), and
`/private/tmp/brane-native-record-lifecycle-boundaries.log` (12 passes).
The recovery run, `/private/tmp/brane-native-record-recovery-first.log`, had 18
passes and a fixture lookup error; its corrected restore case passed in the
consumer run. An editing error in the activation test module was caught by the
restart run; its 13 HTTP checks passed. The restored full activation module,
including the restart check, then passed all 18 cases in 9.382 seconds:

```sh
python -B -m unittest -v \
  tests.integration.domain_records.test_plugin_record_activation.SQLiteRecordSchemaPreparationTests.test_restart_rejects_changed_native_schema_before_loading_plugin_code \
  tests.integration.domain_records.test_selected_records.SQLiteSelectedRecordTests
python -B -m unittest -v tests.integration.domain_records.test_plugin_record_activation
```

Those logs remain at `/private/tmp/brane-native-record-runtime-admission.log` and
`/private/tmp/brane-native-record-activation-corrected.log`. Earlier failures also
remain in `brane-native-record-lifecycle-first.log`, `...-corrected.log` and
`...-workflow.log`: they exposed fixture custody path spelling, integrity-error
translation, a missing synthetic preparation receipt and an old corruption fixture
now prevented by a native FK. No test module was removed or skipped. `ruff check --no-cache` and
`ruff format --no-cache --check` pass for all 33 changed Python files. The skill's
read-only structure checker passes all 21 affected source/test scopes, using its
unchanged default policy; details are in
`/private/tmp/brane-native-record-lifecycle-structure.json`. No structural exception
was introduced. A final import-boundary rerun also passed.

This completes the SQLite implementation slice, not the five-engine change or
release qualification. PostgreSQL, Oracle, MySQL and SQL Server still need their
native record preparation/field adapters and real-interface verification. The
normal installed lifecycle must still coordinate idle stop/prepare/resume and
postpone active work. CLI preparation currently requires exclusive custody;
running Core is not stopped implicitly. The revised CRM historical report grammar,
exact historical references, owner-level normalization review and cross-engine
integrated rehearsal remain. No live home was reset, migrated, restarted or
activated, and no package artifact, compatibility lock or public release was made.


## PostgreSQL R&D checkpoint — 2026-10-18

The same selected-session field contract now has an independently native
PostgreSQL implementation. Pure declaration/layout and plan facts are shared;
PostgreSQL DDL, drivers, grants, catalog inspection and transactions remain in its
adapter. Ordinary create/replace/read/tombstone requests use native scalar and
child tables in their existing writer or snapshot. Fields do not read the
retained document as a fallback. Foreign keys tie versions to their exact content
reference, canonical event, stable record type and private owner; triggers retain
immutable versions and enforce child membership and same-owner references.

PostgreSQL TEXT cannot contain a zero octet. Its adapter therefore uses a
reversible scalar escape for NUL and backslash, with native checks over logical
character length. This is a scalar TEXT column, not a JSON document or EAV value
store. Empty, absent and null values, Unicode, order and exact 64-bit integers
survive real native round trips. See PostgreSQL's
[binary and character data distinction](https://www.postgresql.org/docs/current/datatype-binary.html).

Personal preparation is exposed through the admitted factory's maintenance port
and verifies the captured database revision under the existing initialization
lock and host maintenance custody. Managed preparation is available only inside
an explicitly drained native maintenance session. A real admitted service reader
prevents that session from entering. Neither path implicitly stops active work.
Ordinary runtime roles have SELECT/INSERT on native field tables, no record DDL,
and no mutation rights over schema journals. General grant maintenance preserves
those narrower rights.

Canonical intent commits before preparation. PostgreSQL then commits the generated
DDL, exact native-catalog digest, grants and completion together. Transaction
failure leaves intent with no partial objects; explicit reconciliation can retry
that known absence. Already completed exact layouts are reused across plugin
releases, while changed meaning under an existing record type is refused.
Unexplained pre-existing objects and altered native guards cannot acquire a receipt.
The hot field path checks its current preparation and relevant layout; it does
not repeatedly inspect unrelated layouts or scan the native catalog.

Native recovery verifies retained schemas against canonical events and normalized
journals without requiring plugin source files. The version-2 archive envelope
carries separate closed native-vector and record-field manifests. Restore drops
only inspected native tables/functions under existing exclusion, uses the exact
native archive roster, restores the narrow grants and confirms the fingerprint.
Unknown native-replacement outcomes remain unknown and are never replayed. No
legacy archive converter was added. Fresh-schema fingerprint and archive-roster
fixtures were refreshed for the cumulative R&D schema; no distribution bundle,
compatibility lock or canonical release evidence was rebuilt.

Focused evidence used Python 3.14 with `-B` and `PYTHONPATH=.` in the isolated
checkout. Actual database checks used new bounded local containers, separate
operator/runtime roles, random private credentials and synthetic data. The
initial backup probe rejected the Debian packaging suffix in the tool banner;
record recovery then used the cached Alpine 17.11 tools matching the existing
contract. Vector recovery used its existing exact Debian-tool R&D fixture.

```sh
python -B -m unittest -v \
  tests.integration.domain_records.test_plugin_record_activation.PostgreSQLRecordPreparationTests \
  tests.integration.domain_records.test_plugin_record_activation.PostgreSQLPersonalRecordPreparationTests \
  tests.integration.domain_records.test_selected_records.PostgreSQLSelectedRecordTests \
  tests.integration.substrate.restore.native.test_record_objects.PostgreSQLRecordObjectBackupTests \
  tests.integration.substrate.restore.native.test_record_objects.PostgreSQLNativeFieldTests

python -B -m unittest -v \
  tests.integration.substrate.restore.native.test_native_tools.PostgreSQLNativeToolsTests.test_actual_archive_reproduces_packaged_object_roster \
  tests.integration.substrate.restore.native.test_fingerprint.PostgreSQLFingerprintTests.test_actual_initializer_reproduces_packaged_catalog_contract \
  tests.integration.substrate.restore.native_vectors.test_postgresql.PostgreSQLVectorRecoveryTests.test_native_memory_values_receipts_and_catalog_survive_actual_replacement \
  tests.integration.substrate.restore.native_vectors.test_postgresql.PostgreSQLVectorRecoveryTests.test_failure_after_native_removal_stays_unknown_and_never_replays

python -B -m unittest -v \
  tests.integration.substrate.restore.native_vectors.test_manifest \
  tests.unit.extensions.test_native_record_fields \
  tests.integration.substrate.restore.custody.test_personal_snapshot_inventory.NativeRecordSnapshotTests \
  tests.architecture.repository.test_accepted_plugin_domain_record_adrs \
  tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_core_consumers_receive_ports_instead_of_native_storage
```

These targets and the eighteen shared SQLite activation cases passed **94 distinct
focused checks**, exercised in cohorts with only failed or changed scenarios
repeated. Old corruption fixtures were corrected to assert that new
foreign keys prevent removal of referenced owners/content. Actual restore
preserved native values and rejected old-history readers. Shared SQLite plan and
recovery checks also passed. Ruff and eleven affected structure scopes passed;
this is focused R&D conformance, not complete product or release qualification.

The remaining work is native fields on Oracle/MySQL/SQL Server, automatic
running-service maintenance coordination, and the saved-report/historical-reference
and domain-normalization work above. The live development instance, primary
checkout and plugin checkout were not changed by this checkpoint.


## Oracle R&D checkpoint — 2026-10-18

Oracle now implements the selected-session native-field port, personal factory
maintenance port and drained managed-maintenance path. Plugins retain inert
field declarations and call the existing record contracts. SQL, DDL, grants,
catalog inspection and recovery remain inside the Oracle adapter. Ordinary
record reads reconstruct typed scalar and child rows; a real HTTP regression
makes retained-document reads fail and still retrieves the complete record.
Foreign keys retain stable record type, exact content/version identity and the
lifecycle event; native guards enforce same-owner references. Runtime access to the native tables is
SELECT/INSERT only, with immutable-version and child-membership enforcement.

Oracle treats an empty scalar VARCHAR2 as NULL. Native business text therefore
uses individual CLOB columns with explicit optional-presence columns; these are
scalar fields, not a serialized record. The native guard counts Unicode code
points despite Oracle LOB offsets using UCS2. Empty text, absent fields, null,
embedded NUL, astral characters, ordered duplicates and large exact integers
survive native round trips. Snapshot capture also distinguishes an empty CLOB
from NULL, preserving that distinction through actual archive replacement.

Oracle commits DDL independently. Each planned object or grant has committed
canonical intent before dispatch and exact catalog readback before settlement.
After a lost acknowledgement, an existing exact effect can settle without being
repeated. An entered operation whose effect is absent remains unresolved; absence
never authorizes replay. Completed layouts are reused across exact releases;
changed definitions, guards or incomplete journal projections refuse admission.
The runtime role reads recorded trigger compilation metadata through a restricted
read-only view; no dictionary-wide or schema-maintenance privilege was added.

The fresh version-4 logical archive carries inert, closed record declarations and
per-object outcome facts. Recovery reconstructs DDL only through the trusted
adapter compiler, verifies the complete table inventory, restores narrow grants,
retains exact content values and rejects old-history readers. Plugin source files
are not needed. Unknown replacement outcomes keep the existing closed recovery
behavior. The shipped Oracle fingerprint fixture was not repinned: recovery tests
used the existing disposable-profile pattern. This is not release qualification.

Focused evidence used Python 3.14, `-B` and `PYTHONPATH=.` in the isolated checkout.
Native checks ran against new random owner/runtime schemas in the local Oracle
container with synthetic records and cleanup of those test users. They did not
reset the development home or change its Oracle namespace. Test modules/scenarios:

```sh
python -B -m unittest -v \
  tests.integration.substrate.restore.oracle.test_record_fields.OracleNativeRecordFieldTests \
  tests.integration.substrate.restore.oracle.test_record_lifecycle.OracleRecordPreparationTests \
  tests.integration.substrate.restore.oracle.test_record_lifecycle.OraclePersonalRecordPreparationTests \
  tests.integration.substrate.restore.oracle.test_application_contracts.OracleDomainRecordContractTests \
  tests.integration.substrate.restore.oracle.test_application_contracts.OracleRecordContentBackupTests \
  tests.integration.substrate.restore.oracle.test_record_archive.OracleRecordArchiveTests \
  tests.integration.substrate.restore.oracle.test_vector_archive.OracleVectorArchiveTests.test_exact_vectors_and_lexical_terms_survive_native_replacement

python -B -m unittest -v \
  tests.unit.extensions.test_native_record_fields \
  tests.unit.substrate.storage.test_oracle_archive_vectors \
  tests.integration.substrate.restore.oracle_native.test_manifest
```

The 29 distinct native scenarios and 24 pure checks passed in bounded cohorts;
reruns followed the catalog-inventory, empty-CLOB and first-install corrections.
The following focused architecture command covered imports, record authority,
identity/storage authority, backup boundaries and activation:

```sh
python -B -m unittest -v \
  tests.architecture.repository.test_import_and_core_boundaries \
  tests.architecture.repository.test_accepted_plugin_domain_record_adrs \
  tests.architecture.governance.test_accepted_identity_storage_adrs \
  tests.architecture.application.test_backup_storage_boundary \
  tests.architecture.plugins.test_runtime_activation_boundaries
```

Those five modules produced 107 passes
and three failures already present in unchanged baseline files: one stale ADR-175
wording assertion and two runtime-loading/worker-composition assertions. All
reported inputs were compared byte-for-byte with HEAD. These remain explicit
closeout work; this checkpoint does not claim a green architecture suite.

The three new modules are registered in the existing test inventory. Global
inventory reconciliation was attempted and found 60 previously unassigned
modules, so whole-suite count/digest values were left unchanged. A full inventory
refresh and reconciliation of the existing structural allowance remain pending;
no suite was hidden or excluded. Ruff and strict structure checks passed for the
eight affected source/test directories, without new exclusions or exceptions.

Remaining product work is unchanged: MySQL/SQL Server native fields and recovery,
automatic idle-service activation maintenance, the CRM historical-report schema
and declared historical references, and owner-level normalization review of the
CRM/ERP models. The external plugin-database option remains separately selected
under ADR-154; this adapter adds no external mirror or fallback.


## MySQL R&D checkpoint — 2026-10-18

MySQL 8.4 now implements the same typed native record-field and schema-maintenance
ports as SQLite, PostgreSQL and Oracle. Each admitted declaration produces native
scalar columns and ordered child tables in the selected database. Generated names
include the plugin identity and exact declaration; two plugins may reuse logical
record names without choosing or sharing physical table names. The adapter creates
explicit InnoDB foreign keys, immutable-version guards and bounded field checks.
Ordinary records and the HTTP read path reconstruct native fields without a
serialized-document fallback.

Preparation runs under existing personal or managed maintenance custody. Five
normalized journals retain projections of canonical branes and events. Each DDL
or grant intent commits before MySQL's implicit DDL commit. A lost acknowledgement
may settle an observed exact effect without repeating it; an entered operation
with an absent effect remains unresolved. Existing names are never adopted merely
because their spelling matches. Runtime grants on native fields are SELECT/INSERT
only; the journals are read-only. A separate connection using the existing runtime
binding observes its own grants because a database-scoped MySQL operator cannot
inspect another account's table grants. No system-table authority was added.

Native inserts participate in both the committed mutation clock and the session's
nonrollback activity counter. Cache eligibility compares the complete native
insert-trigger definition with the operator-owned journal. An altered trigger
cannot pass merely by retaining the clock text inside a comment.

The version-2 logical archive includes closed inert declarations and exact native
catalog facts. Recovery compiles native DDL through the trusted adapter, verifies
references, restores narrow grants and checks the resulting fingerprint before
publishing a new history. Restoring an earlier archive removes later native tables
and explicitly revokes their grants; MySQL would otherwise retain grants after a
table is dropped. Recovery requires no installed plugin source. Unknown replacement
outcomes remain closed and cannot be silently retried.

The 36 distinct native scenarios below passed in bounded cohorts against a fresh
cached `mysql:8.4` container limited to two CPUs and 2 GiB, with verified loopback
TLS and random disposable database/owner/runtime accounts. Containers and fixture
accounts were removed after each cohort. No development-home or existing Oracle
data was changed.

```sh
python -B -m unittest -v \
  tests.integration.substrate.restore.mysql.test_record_fields.MySQLNativeRecordFieldTests \
  tests.integration.substrate.restore.mysql.test_record_lifecycle.MySQLRecordPreparationTests \
  tests.integration.substrate.restore.mysql.test_record_lifecycle.MySQLPersonalRecordPreparationTests \
  tests.integration.substrate.restore.mysql.test_application_contracts.MySQLDomainRecordContractTests \
  tests.integration.substrate.restore.mysql.test_record_archive.MySQLRecordArchiveTests \
  tests.integration.substrate.restore.mysql.test_guards.MySQLAvailabilityGuardTests

python -B -m unittest -v \
  tests.integration.substrate.restore.mysql.test_core_storage.MySQLNativeRecoveryTests.test_catalog_and_snapshot_are_complete_exact_and_lifetime_bound \
  tests.integration.substrate.restore.mysql.test_core_storage.MySQLNativeRecoveryTests.test_corrupt_archive_fails_before_replacement_and_correct_archive_is_held_once \
  tests.integration.substrate.restore.mysql.test_core_storage.MySQLNativeRecoveryTests.test_replacement_publishes_new_history_and_never_replays_newer_work \
  tests.integration.substrate.restore.mysql.test_core_storage.MySQLNativeRecoveryTests.test_unknown_native_replacement_cannot_retry_or_reopen
```

The existing recovery cases used the test-only `disposable_profile` helper during
setup, as did the new archive cases. The shipped fingerprint profile was not
repinned. A trigger-header quoting mismatch was corrected after observing actual
MySQL metadata; its stored body is still compared exactly. The mixed-schema test
fixture was also corrected to bind the backup's event head rather than a later
preparation event. These are R&D findings, not release evidence.

The following pure/architecture checks passed: 26 cases in the first command and
49 in the second. Python 3.14, `-B` and `PYTHONPATH=.` were used in the isolated
checkout. The second command needed ordinary write access to its temporary
repository fixtures; the initial restricted run could not create them.

```sh
python -B -m unittest -q \
  tests.unit.extensions.test_native_record_fields \
  tests.architecture.repository.test_accepted_plugin_domain_record_adrs

python -B -m unittest -q \
  tests.architecture.repository.test_import_and_core_boundaries \
  tests.architecture.application.test_backup_storage_boundary \
  tests.architecture.capabilities.test_domain_record_external_authority_invocation_architecture
```

Ruff checks, formatting and `git diff --check` passed. Structural checks passed for
the eight affected source/test/tool directories. The test inventory uses its
existing owner-approved line allowance; no exception or exclusion was added.
The three new MySQL modules are registered, while the previously reported global
inventory count/digest reconciliation and baseline architecture failures remain
open. No exhaustive suite, complete product rehearsal, release repin or live
activation was performed.

Remaining product work is SQL Server native fields/recovery, automatic idle-service
activation maintenance, CRM historical-report references, and owner-level
normalization review of the CRM/ERP models. Optional explicitly configured
plugin-owned external databases remain available under ADR-154. This checkpoint
adds no hidden alternate store or fallback.


## SQL Server schema R&D checkpoint — 2026-10-18

An inert SQL Server compiler now generates native scalar columns, ordered child
tables, foreign keys and guards from the same admitted record declarations. The
physical names remain scoped to the declaring plugin and exact record shape.
This compiler is not yet connected to record sessions, activation maintenance,
catalog admission, runtime grants or recovery. SQL Server record preparation
continues to refuse admission; this checkpoint does not claim usable native
business-record persistence on that adapter.

The first 24 generated cases passed on SQL Server 2025 Express 64-bit
`17.0.1000.7` in the authorized Windows test VM, through the existing local
integrated identity and .NET SqlClient. The probe created a random schema in
`tempdb` inside one transaction, used a savepoint per case and rolled everything
back. Readback confirmed that the temporary schema was absent afterward. It
created no login or persistent grant and changed no existing application schema.
The minimal graph fixture is not the complete provider schema or a privilege,
ODBC/TLS, activation, backup or recovery rehearsal.

The tested cases covered nested/ordered native values, absent/empty/null fields,
NUL and supplementary Unicode characters, exact integers, field bounds,
foreign-key existence, private ownership, exact stable/version types, child
membership, immutable versions and set-based trigger rejection. SQL Server's
binary `nvarchar` collation counts supplementary characters as two units; native
field-length checks therefore use its supplementary-character-aware collation,
while stored values retain binary collation. The probe's initial generated JSON
SHA-256 was `fc08d62aada5adf839e1eb61f112a6ee95d26b34ba4035a3adfe7e6acc39bac7`.

Final source review added explicit byte-length equality alongside binary equality
and five terminal-NUL cases. The resulting 29-case probe has SHA-256
`64ec29a3521e9aae0c48fc88bd20206fc65c918cfe601f64017ab5f37af6fa65`.
Its native rerun is pending because the Mac locked after the initial successful
probe. The initial 24 passes must not be reported as validation of this later
revision. The registered ODBC integration test itself has not run in this session.
The probe SQL comes from
`tests.integration.substrate.restore.sqlserver.test_record_shapes.probe_plan`.

Local Python 3.14 checks passed: 28 cases from the following command, plus Ruff,
formatting, `git diff --check` and structural checks on the four changed
source/test/tool directories. No new structural allowance was added.

```sh
PYTHONPATH=. python -B -m unittest -q \
  tests.unit.extensions.test_native_record_fields \
  tests.architecture.repository.test_accepted_plugin_domain_record_adrs
```

The 44 import/core-boundary checks also passed:

```sh
PYTHONPATH=. python -B -m unittest -q \
  tests.architecture.repository.test_import_and_core_boundaries
```

Their initial restricted run could not create temporary source fixtures; the
rerun used ordinary write access to the isolated checkout. The new integration
module is registered in the existing test-tier inventory; the previously
documented global inventory reconciliation remains open. No release artifact,
compatibility profile or development home was changed.

## Deletion API gap

The current typed record API supports `tombstone()`. It removes a record from
active use but retains its versions and content. It is not physical deletion.
The owner's 2026-10-18 question correctly identifies permanent deletion as a
legitimate operation that is absent from the present implementation. A separate
bounded design must specify its references, retained history and deletion
semantics before changing the accepted immutable-version boundary. This note
records the gap and does not authorize a purge or reinterpret tombstoning as one.


## Selected-storage and update integration checkpoint — 2026-10-18

R&D only. The isolated storage branch incorporates the already approved update
work from `codex/windows-desktop-inputs-rnd` at `70bfb33af`. The merge preserves
ADR-175's selected-database/native-record decisions and ADR-162/175's compatible
normal-update delegation. It does not itself add the complete coordinator for
automatic idle record-schema preparation or package replacement.

The affected scheduling tests now separate background lifecycle coverage from
record/occurrence storage coverage without exceeding the existing directory or
source-file limits. The explicit architecture inventory includes the selected
Memory/relevance composition modules and conversation deletion owner. The shared
plugin fixture follows the production CLI order: activation stages exact input,
then requests exclusive schema preparation only for the specific missing-schema
result. Source-only contract stewards do not request preparation.

The new update test runs the actual Memory plugin against a disposable selected
SQLite database. It holds one committed vector-rebuild batch, verifies an update
cannot acquire an idle hold, releases the batch, and checks canonical completion,
vector-generation promotion and later reversible update holds. Exactly two
synthetic embedding batches run; no private plugin database is created. The HTTP
case refuses new work during the hold while accepting and deduplicating the
already admitted Job's cancellation. Scheduled consent remains usable and
produces one durable turn and one effect.

Focused verification used Python 3.14 with `PYTHONPATH=.`. External-plugin cases
used `BRANESPACE_TEST_ENGINE_ROOT` pointing at the existing isolated plugin
checkout `95e152f568246b74e8f56c3da6d28b28c5bc6c6c`; actual Memory cases also used
`BRANESPACE_MEMORY_PLUGIN_SOURCE` pointing at its `memory` directory. These are
R&D inputs, not release repins.

The following focused commands established the corrected behavior:

```sh
python -B -m unittest -q \
  tests.architecture.repository.test_accepted_plugin_domain_record_adrs \
  tests.architecture.application.test_desktop_service_boundary \
  tests.architecture.application.test_app_service_package_layout
# 22 passed.

python -B -m unittest -q \
  tests.integration.memory.revectorization_execution.test_memory_revectorization_wake_worker \
  tests.unit.app.server.test_http_shutdown_diagnostics
# 35 passed.

python -B -m unittest -q \
  tests.integration.agents.pending_inputs.test_scheduled_approval.ScheduledApprovalTests
# 3 passed.

python -B -m unittest -q \
  tests.integration.memory.revectorization_execution.test_selected_actual_rebuild.SelectedActualRebuildTests.test_update_waits_for_real_rebuild_and_durable_terminal_before_sealing \
  tests.integration.memory.revectorization_execution.test_selected_actual_rebuild.SelectedActualRebuildTests.test_cancelled_http_job_reconciles_without_embedding_or_shadow_generation \
  tests.integration.agents.pending_inputs.test_scheduler_lifecycle.SchedulerPluginTests \
  tests.architecture.application.test_app_service_package_layout
# Three behavior cases passed. The inventory test failed here, then passed
# after inventory repair in the 22-check command above. No native-engine claim.
```

The broader focused scheduling/activation runs initially exposed a missing
isolated plugin-root setting, stale architecture inventories and an eager test
fixture preparation call. Those causes were corrected and failing scenarios
rerun. Existing `test_selected_workflow` tests still use the retired private-SQL
Memory fixture and fail under the new storage boundary; new update coverage was
moved to the actual selected-corpus workflow above. Retiring the older fixture
and reconciling the full inventory remain open; no complete-suite pass is claimed.
Ruff checked/formatted the changed Python sources, focused structure checks and
`git diff --check` passed. No development home, application package, live service,
release coordinate or public deployment changed. SQL Server's revised native
probe, its typed runtime/preparation/recovery path and automatic idle preparation
remain unfinished.

## SQL Server native field DML checkpoint — 2026-10-18

R&D only. The SQL Server adapter now has an internal typed field reader/writer
for generated native record tables. It requires caller-owned transaction custody
and the exact private owner, verifies the version/content coordinate, binds field
values through the existing ODBC parameter path, and bounds reconstructed rows.
Native write errors propagate without a retry. This class is not wired into
production runtime sessions: exact schema preparation, catalog admission,
privilege checks and recovery are still required. Activation continues to reject
record schemas that SQL Server cannot yet prepare.

Python 3.14 focused verification used `PYTHONPATH=.`:

```sh
python -B -m unittest -q \
  tests.unit.extensions.test_sqlserver_record_fields \
  tests.unit.extensions.test_native_record_fields \
  tests.integration.substrate.restore.sqlserver.test_record_fields
# 27 collected: 26 passed, 1 native integration test skipped.

python -B -m unittest -q \
  tests.architecture.repository.test_import_and_core_boundaries \
  tests.architecture.repository.test_accepted_plugin_domain_record_adrs
# 55 passed.
```

The registered native integration case exercises real field DML, private owner
checks, exact reconstructed values, and rollback of both generated tables and
record data. It has not run: it requires the explicit SQL Server TLS/ODBC fixture.
Local mocked driver-boundary checks are not native database validation, and the
Windows SQL compiler probe is separate from this integration case. Ruff,
formatting, changed-directory structure checks and `git diff --check` passed.
No development home, running service, release coordinate or public deployment
changed. The permanent-deletion gap above remains separate from immutable field
publication.

## SQL Server recovery-validation checkpoint — 2026-10-18

R&D only. SQL Server now has adapter-local readers for exact record preparation
receipts, canonical layout/preparation events, retained object definitions and
native catalog digests. The checks require the complete preparation-event set,
reject unreferenced layouts and partial native objects, and verify exactly the
runtime account's SELECT/INSERT object grants. Read identifiers are compared
again as exact Python strings where native SQL string equality could admit a
padded identity. No retained SQL is executed during recovery inspection.

Native catalog observation accepts an explicitly enumerated generated-table plan.
That parameter only bounds inspection; it does not itself admit the tables.
Receipt, object hash and grant verification must follow. Ordinary catalog callers
still require the existing fixed inventory. A closed record manifest separates
only its exact table/trigger objects for the later recovery integration; arbitrary
prefix matches cannot hide additional Core objects.

This is implementation of the verification portion, not working SQL Server
activation or restore. The normalized journal migration, operator preparation,
selected-session wiring and backup/restore integration remain unfinished. The
new readers are not connected to production startup. The pending native field
integration case now also observes the generated catalog inside its disposable
transaction, but has not run against the SQL Server fixture.

Focused verification, Python 3.14 with `PYTHONPATH=.`:

```sh
python -B -m unittest -q \
  tests.unit.extensions.test_sqlserver_record_recovery \
  tests.unit.extensions.test_sqlserver_record_fields \
  tests.unit.extensions.test_native_record_fields \
  tests.integration.substrate.restore.sqlserver.test_record_fields
# 46 collected: 45 passed, 1 native integration test skipped.

python -B -m unittest -q \
  tests.architecture.repository.test_import_and_core_boundaries \
  tests.architecture.repository.test_accepted_plugin_domain_record_adrs
# 55 passed.
```

The initial local recovery run exposed a synthetic fixture that returned trigger
rows for a table-only query; the fixture was corrected and the complete focused
command above passed. These mocked catalog/receipt checks do not prove native
SQL Server behavior. The revised Windows compiler probe also remains pending:
Jump Desktop's window became visible, but input failed with `noWindowsAvailable`.
Ruff, formatting, four changed-directory structure checks and `git diff --check`
passed. No live database, grants, service, package or release coordinate changed.

## SQL Server preparation and selected-session checkpoint — 2026-10-18

R&D only. Four normalized journal tables now bind layouts and object definitions
to canonical branes/events and preparation requests. Native foreign keys enforce
their relationships. A fixed binary type key indexes the exact plugin/type/compiler
identity without truncating plugin identifiers; receipt validation rechecks it.
Filtered unique completion-event indexes allow multiple pending preparations.
The fresh migration inventory has 586 statements, including ten journal-table,
index and mutation-clock statements; all four journal tables are runtime read-only.

Operator preparation commits intent first, then creates field tables, grants
SELECT/INSERT, inspects native definitions and commits completion in one owned
SQL Server transaction. Stable target tables precede dependent foreign keys.
Custody is checked before and after each phase. Native failures do not retry,
and an unknown transaction commit remains unknown. Personal preparation retains
the native initialization lock and exact selected revision; managed preparation
uses the existing drain/barrier maintenance session.

The selected-session field port now binds private ownership, exact prepared
request/layout receipts and native field publication/read. It reuses only pure
layout compilation. Ordinary record writes retain their caller's transaction;
plugins receive no connection or DDL capability. Runtime privilege inspection
recognizes only canonically prepared tables and rejects UPDATE/DELETE/ALTER on
immutable fields or mutation of preparation metadata.

Catalog recovery now separates verified record objects from the fixed Core
fingerprint. This is not a complete backup/restore claim. Before this change,
inspection already showed that the checked-in SQL Server fingerprint covered 89
tables and did not match the unified-schema migration digest. It has not been
regenerated without a native observation. Fresh initialization, prepared runtime
record writes, grant enforcement, restart and dynamic-schema restoration still
need native execution. Restoring across differing prepared catalogs remains a
separate unfinished integration case. No historical data importer is added.

Focused Python 3.14 verification used `PYTHONPATH=.`:

```sh
python -B -m unittest -q \
  tests.unit.extensions.test_sqlserver_record_preparation \
  tests.unit.extensions.test_sqlserver_record_fields \
  tests.unit.extensions.test_sqlserver_record_recovery \
  tests.unit.extensions.test_native_record_fields \
  tests.integration.substrate.restore.sqlserver.test_record_fields
# 68 collected: 66 passed, 2 native integration tests skipped.

python -B -m unittest -q \
  tests.architecture.repository.test_import_and_core_boundaries \
  tests.architecture.repository.test_accepted_plugin_domain_record_adrs
# 55 passed.
```

The pending native case prepares two related declarations, reuses their exact
receipt without additional events, writes/reads native values through the runtime
session's typed port, and checks runtime journal mutation and DDL denial. It was
collected but not executed; the local mock-based checks do not replace that
proof. Ruff, formatting, migration inventory, structural checks and
`git diff --check` passed. No running instance, database, account grant, package
artifact or release coordinate changed. Automatic idle service orchestration,
the real CRM historical-report correction and broader integrated rehearsal remain.

## Exact historical version lookup checkpoint — 2026-10-18

R&D only. The selected-session field port can now resolve a captured record ID
and positive revision to its retained version, content identity and lifecycle
event. SQLite, PostgreSQL, Oracle, MySQL and SQL Server implement the same typed
operation in their data-layer adapters. Lookup retains transaction custody,
private ownership and exact prepared declaration checks; it never substitutes
the current revision or grants graph/read authority by itself. This read-only
primitive introduces no schema change or plugin connection access.

The real CRM worker rehearsal creates a contact, replaces its fields and
logically deletes it. The active query then excludes it, while exact revisions
1 and 2 retain their original values in the selected database. Missing revisions
and a different declared record type cannot resolve to the current record.
The fixture now uses actual activation and admitted schema preparation instead
of fabricating a successful activation event. PostgreSQL uses separate operator
and runtime credentials in a disposable namespace.

Focused Python 3.14 checks passed (99 distinct tests):

```sh
PYTHONPATH=. python -B -m unittest -q \
  tests.unit.extensions.test_sqlserver_record_fields \
  tests.unit.extensions.test_native_record_fields
# 35 passed, including invalid/mismatched coordinates, ownership, transaction
# custody, bound SQL Server parameters and unsettled preparation refusal.

BRANESPACE_TEST_BUSINESS_PLUGIN_ROOT=/private/tmp/branespace-unified-plugin-storage-20261017 \
BRANESPACE_TEST_ENGINE_ROOT=/private/tmp/branespace-unified-plugin-storage-20261017 \
PYTHONPATH=. python -B -m unittest -q \
  tests.integration.domain_records.test_selected_tool_service.SQLiteRecordToolTests
# 8 passed; the injected lost-commit case retains outcome_unknown without replay.

BRANESPACE_TEST_BUSINESS_PLUGIN_ROOT=/private/tmp/branespace-unified-plugin-storage-20261017 \
BRANESPACE_TEST_ENGINE_ROOT=/private/tmp/branespace-unified-plugin-storage-20261017 \
PYTHONPATH=. python -B /private/tmp/brane-run-schedule-postgresql-restore.py \
  tests.integration.domain_records.test_selected_tool_service.PostgreSQLRecordToolTests.test_captured_contact_revision_resolves_after_replacement_and_tombstone
# 1 passed against disposable PostgreSQL 17; its temporary container was removed.

PYTHONPATH=. python -B -m unittest -q \
  tests.architecture.repository.test_import_and_core_boundaries \
  tests.architecture.repository.test_accepted_plugin_domain_record_adrs
# 55 passed.
```

Ruff, formatting, ten changed-directory structural checks and `git diff --check`
passed. The new lookup was not executed on native Oracle, MySQL or SQL Server in
this checkpoint. This is a prerequisite for the approved saved-report correction:
its explicit historical-reference declarations, native foreign keys and bounded
query model remain unfinished. Permanent record deletion also remains the
separate gap documented above; this rehearsal exercises tombstoning only. No
running development home, release artifact or public deployment changed.


## Declared historical references checkpoint — 2026-10-18

R&D only. The approved exact historical-reference boundary now has an inert
manifest representation, host graph validation and native composite foreign
keys. A declaration supplies `record_id_path`, `revision_path`,
`target_record_type_id` and `relation_type`. Paths contain named fields and
`null` array-item steps; they never contain SQL or executable selectors. For
example, `["rows", null, "record_id"]` and `["rows", null, "revision"]` describe
one required ID/revision pair in each bounded report row. Root and nested
object pairs are supported too. The target must be declared by the same plugin.

The selected adapter stores the source pair in its normalized root or child
table and creates a foreign key to the target's retained `(record_id, revision)`
key. Native owner guards require the same private owner. Core resolves and
checks the exact version, content relation and lifecycle event in the caller's
transaction; it never substitutes the latest version. Repeated captures retain
their source array positions, including repeated references to one revision.
The relation roles encode only those ordinals. A request-local lookup cache
avoids re-resolving duplicate targets; it does not cache authorization across
requests or transactions. Read and mutation share the typed history check.

All five adapters emit these constraints. Preparation creates stable identity
tables first, version-root tables next, and remaining children/guards afterward.
The dependency order is separate from canonical receipt order. Historical
references between child arrays may form cycles. Mutually dependent historical
root-table references currently fail before a preparation intent is recorded;
this bounded implementation does not silently disable foreign keys or retry
partial DDL. PostgreSQL recovery recognizes the additional generated owner-guard
function while retaining exact catalog and journal comparisons.

The Web Shell validates both reference forms. Historical references have a
separate typed catalog field and are not passed to editable stable-record
selectors. This checkpoint does not change visual presentation.

Observed focused results:

```sh
PYTHONPATH=. python -B -m unittest -q \
  tests.unit.extensions.test_domain_records \
  tests.unit.extensions.test_historical_record_references \
  tests.unit.extensions.test_sqlserver_record_fields \
  tests.unit.extensions.test_sqlserver_record_preparation \
  tests.unit.extensions.test_sqlserver_record_recovery \
  tests.unit.extensions.test_native_record_fields \
  tests.integration.domain_records.test_domain_record_commands
# 93 passed before the final root-dependency regression below was added.

PYTHONPATH=. python -B -m unittest -q \
  tests.unit.extensions.test_historical_record_references
# 9 passed, including the one additional root-dependency/cycle case.
# Together these two commands cover 94 distinct backend checks.

PYTHONPATH=. python -B /private/tmp/brane-run-schedule-postgresql-restore.py \
  tests.integration.substrate.restore.native.test_object_roster.PostgreSQLHistoricalFieldTests.test_native_exact_version_foreign_key_through_selected_port
# 1 passed on disposable PostgreSQL 17.

PYTHONPATH=. python -B /private/tmp/brane-run-oracle-worker-observed.py \
  tests.integration.substrate.restore.oracle.test_record_fields.OracleNativeRecordFieldTests.test_exact_historical_child_foreign_key_and_selected_resolution
# 1 passed using isolated temporary schemas in the local Oracle fixture.

PYTHONPATH=. python -B /private/tmp/brane-run-mysql-record-2g.py \
  tests.integration.substrate.restore.mysql.test_record_fields.MySQLNativeRecordFieldTests.test_exact_historical_child_foreign_key_and_selected_resolution
# 1 passed on disposable MySQL 8.4. Native missing-revision FK refusal was 1452.

PYTHONPATH=. python -B -m unittest -q \
  tests.architecture.repository.test_import_and_core_boundaries \
  tests.architecture.repository.test_accepted_plugin_domain_record_adrs
# 55 passed with fixture-write access to the isolated worktree.

cd shell/web
npm run typecheck
npm run test:interaction -- src/bridge/records/domainRecordClient.test.ts
# TypeScript passed; 21 interaction checks passed.
```

The actual command rehearsal creates two target revisions, tombstones the
target, and records captures of revisions 1, 2 and 1. Their order and duplicate
positions survive reads. An absent revision rejects the whole mutation without
committing its events; a removed canonical relation makes inspection fail.
SQLite native checks also reject foreign ownership, wrong target types and
removal of a referenced retained version. Native PostgreSQL, Oracle and MySQL
checks exercise prepared selected storage and real database FK refusal.

Two PostgreSQL failures during implementation exposed canonical receipt-order
drift and the new guard function's recovery allowlist. Both were corrected
before the final native pass. An architecture invocation without worktree-write
permission failed to create its temporary fixtures; the properly authorized
rerun passed all 55 cases. Successful native runners removed only their owned
containers or temporary schemas. Ruff, formatting, 17 changed-directory
structural checks and `git diff --check` passed.

No native SQL Server run or complete integrated rehearsal was performed for
this slice. The actual CRM report still uses its previous report schema and
`query_json`; replacing it with the bounded structured query and historical
reference model is the next feature slice. Plugin-owner normalization review,
idle-service preparation coordination, backup/restore integration and the
permanent-deletion contract remain unfinished. The dev home, official plugin
source checkout, release artifacts and public deployments were not changed.

## Typed CRM report and cache checkpoint — 2026-10-18

R&D only. The real CRM plugin now declares `crm.query_report.v2` with bounded
query conditions, typed scalar operands and ordered sort fields. It no longer
stores `query_json`. The input query still has its existing 4-KiB bound, and the
saved report retains the 24-KiB/50-row bounds. Boolean expressions use ordered
postfix terms; there are no unbound parent IDs. Finite floating-point operands
use exact binary64 sign/coefficient/exponent fields within the current native
integer vocabulary. Unsupported structured operands fail before selection or
write; ordinary SELECT syntax is unchanged.

`crm.contact.summary.v1` names the captured row projection. Each row explicitly
references the captured contact ID/revision through the historical declaration.
The actual installed CRM worker can create a contact and report, replace the
contact, tombstone it, and still read the original report and exact source
revision through selected storage. The report view validates the typed query
and does not execute it. The general DML contract advances to
`crm.records.dml.v4`; the development package coordinate remains 0.7.0, with
manifest/contract/artifact digests identifying these unqualified sources.

The actual rehearsal exposed an unrelated but consequential metadata-cache
regression: the newly admitted historical-reference declaration was absent
from the cache's explicit inert-type vocabulary. That forced a cold Profile
metadata rebuild on each currentness check. The fix adds only that existing
Core declaration type. It changes no lease, history, permission or invalidation
rule. The integration scenario fails if the cold fallback occurs. One local
SQLite observation fell from about 52 seconds before the fix to about 12 seconds
after it; this is an R&D observation, not a performance qualification.

The plugin's optional external Supabase authority remains separate and singular.
Its explicit generation-3 schema adds a private child table with composite
foreign keys to exact retained contact versions. An invoker trigger creates
those references atomically with each report write. The existing service role
keeps read/insert-only access to immutable versions; native FK enforcement
provides referential locking without granting UPDATE. No public RPC or Core
mirror was added. A new summary facet retains old facet/generation identities.
The schema refuses an authority containing old v1 reports; no importer or
reinterpretation is supplied. This plugin-owned external database keeps its
existing canonical document representation, independent of Core's normalized
native field layout.

Focused verification commands and outcomes:

```sh
# In the Core worktree; both plugin-root variables name the isolated plugin checkout.
BRANESPACE_TEST_BUSINESS_PLUGIN_ROOT=/private/tmp/branespace-unified-plugin-storage-20261017 \
BRANESPACE_TEST_ENGINE_ROOT=/private/tmp/branespace-unified-plugin-storage-20261017 \
PYTHONPATH=. python -B -m unittest -q \
  tests.integration.domain_records.test_selected_tool_service.SQLiteRecordToolTests.test_actual_crm_report_preserves_typed_query_and_exact_source_version
# 1 passed against the final plugin manifest.

PYTHONPATH=. python -B -m unittest -q \
  tests.integration.agents.function_tool_preparation.profiles.test_profile_configuration
# 15 passed. Its fixture now uses its bound selected storage, without a raw connection.

PYTHONPATH=. python -B -m unittest -q \
  tests.architecture.repository.test_import_and_core_boundaries \
  tests.architecture.repository.test_accepted_plugin_domain_record_adrs
# 55 passed; the last run's output was saved after an earlier output was lost.

# In crm.simple; prepend the isolated Core checkout to sys.path before runpy
# when using -I, since isolated Python ignores PYTHONPATH.
python -I -B scripts/verify.py --ruff /path/to/ruff
# 114 passed; Ruff and formatting passed for all 27 Python files.

python -I -B scripts/rehearse_report_authority.py
# Passed on an owned disposable PostgreSQL 17/pgvector container, then removed it.
# Exercises RPC create/replay/replace/tombstone; unchanged historical labels;
# exact native FK refusal; missing/wrong-type revision rollback; repeated/empty
# captures; idempotent schema reapply; and anon/authenticated access refusal.

# In crm.simple/ui:
npm run typecheck
npm test -- tests/query_report.test.tsx
npm run build
# Typecheck and 30 view cases passed. Only the query-report runtime bundle changed.
```

The existing PostgreSQL selected-store runner also passed the real installed
worker scenario against the final plugin manifest (one case, 51.607 seconds),
separate from the optional external-authority SQL rehearsal. The command was:

```sh
BRANESPACE_TEST_BUSINESS_PLUGIN_ROOT=/private/tmp/branespace-unified-plugin-storage-20261017 \
BRANESPACE_TEST_ENGINE_ROOT=/private/tmp/branespace-unified-plugin-storage-20261017 \
PYTHONPATH=. python -B /private/tmp/brane-run-schedule-postgresql-restore.py \
  tests.integration.domain_records.test_selected_tool_service.PostgreSQLRecordToolTests.test_actual_crm_report_preserves_typed_query_and_exact_source_version
```

Native Oracle, MySQL and SQL Server execution of this complete CRM report flow
remains unrun; the preceding checkpoint covers the generic historical-reference
constraints on Oracle and MySQL. Hosted Supabase/PostgREST/Edge Function delivery,
full integrated rehearsal and release qualification remain unrun.

Seven scoped structure checks passed. Two existing scopes remain noncompliant:
CRM's tests directory has 18 entries, and its unchanged baseline SQL files have
1,759 and 2,332 lines. No exception was invented, no existing migration was
rewritten, and the new files remain below the limits. Permanent record deletion,
remaining plugin-owner normalization, dynamic backup/restore and idle-service
preparation coordination are still unfinished. No dev-home data, main checkout,
release pin, public deployment or remote Supabase database changed.


## Actual CRM report recovery checkpoint — 2026-10-18

R&D only. The actual CRM worker's create/report/replace/tombstone scenario now
also passes two focused recovery paths. The shared fixture keeps the existing
command and report assertions unchanged.

The stopped personal SQLite snapshot contains one database,
`data/branespace.sqlite3`. Restoring into a separate disposable home preserves
the saved report, its exact original contact revision, the prepared native
field schema and the private principal. The original home is retained by this
snapshot workflow; this does not claim in-place history fencing.

Native PostgreSQL capture/restore preserves the same actual report and exact
historical reference. The test prepares another plugin schema after capture,
then restores the earlier archive and verifies that those later tables and
runtime grants disappear. The prior history-bound reader is rejected; a newly
bound reader resolves the original report and contact revision. The restoration
transition uses the archive's event head, independent of the later preparation.
This scenario has no external object payloads, and its captured object roster
is empty. It proves the adapter recovery path, not the complete installed
service's user-facing backup coordinator.

Focused commands (both plugin-root variables select the isolated checkout):

```sh
BRANESPACE_TEST_BUSINESS_PLUGIN_ROOT=/private/tmp/branespace-unified-plugin-storage-20261017 \
BRANESPACE_TEST_ENGINE_ROOT=/private/tmp/branespace-unified-plugin-storage-20261017 \
PYTHONPATH=. python -B -m unittest -q \
  tests.integration.domain_records.test_selected_tool_service.SQLiteRecordToolTests.test_actual_crm_report_preserves_typed_query_and_exact_source_version
# 1 passed, 11.935 seconds after extracting the shared scenario.

BRANESPACE_TEST_BUSINESS_PLUGIN_ROOT=/private/tmp/branespace-unified-plugin-storage-20261017 \
BRANESPACE_TEST_ENGINE_ROOT=/private/tmp/branespace-unified-plugin-storage-20261017 \
PYTHONPATH=. python -B /private/tmp/brane-run-schedule-postgresql-restore.py \
  tests.integration.domain_records.test_selected_tool_service.PostgreSQLRecordToolTests.test_native_restore_preserves_report_history_and_removes_later_prepared_tables
# 1 passed, 56.152 seconds; the runner removed its owned container.

BRANESPACE_TEST_BUSINESS_PLUGIN_ROOT=/private/tmp/branespace-unified-plugin-storage-20261017 \
BRANESPACE_TEST_ENGINE_ROOT=/private/tmp/branespace-unified-plugin-storage-20261017 \
PYTHONPATH=. python -B -m unittest -q \
  tests.integration.domain_records.test_selected_tool_service.SQLiteRecordToolTests.test_personal_snapshot_restores_report_history_from_one_database
# 1 passed, 12.837 seconds.
```

The first PostgreSQL attempt failed in the test's object-name enumeration after
successful capture: the schema plan groups objects by layout. The corrected
fixture enumerates those groups; no production change was needed. Ruff,
formatting, the scoped directory structure check and `git diff --check` pass.
No broader suite was rerun for these test-only changes. Native CRM recovery on
Oracle, MySQL and SQL Server, full service orchestration, the complete disposable
integrated rehearsal and release qualification remain unrun. Permanent deletion
and idle-service schema preparation remain separate unfinished work.


## Native declaration and actual-worker corrections — 2026-10-18

R&D only. Extending the actual CRM worker scenario to Oracle and MySQL exposed
two preparation defects which simpler record fixtures had not exercised. Saved
events contain Core's frozen JSON arrays; historical reference paths now accept
that existing inert representation under the same 1..16-component and field
validation. The native layout compiler now consumes the same normalized schema
used by the declaration digest. Reordering an enum therefore cannot change the
SQL definition beneath an unchanged declaration/table identity. Regression
checks cover equivalent definitions across all five compilers and raw/frozen
preparation-event recovery on Oracle and MySQL.

The MySQL worker then exposed a separate existing transaction-clock mismatch:
`ConversationStorageSession.transaction_utc_timestamp` promises whole UTC
seconds, but MySQL returned milliseconds. SQL Server had the same mismatch.
Both implementations now match that port. Other stores' higher-precision update
timestamps are unchanged. A shared native contract checks the returned value.

The next MySQL attempt reached model execution and exposed unbound percent
wildcards in two parameterized event queries. Personal run lookup and managed
queue review now pass the event pattern as a bound value. The existing managed
review scenario is reused to check that a running or unrelated turn cannot be
acknowledged. Failure evidence used disposable data and content-free exception
families/sites; no production diagnostic logging was added.

Focused verification:

```sh
PYTHONPATH=. python -B -m unittest -q \
  tests.unit.extensions.test_historical_record_references \
  tests.unit.extensions.test_native_record_fields
# 29 passed. Before correction, the three new cases failed with 7 subtest
# failures and 3 errors, reproducing both declaration problems.

PYTHONPATH=. python -B -m unittest -q \
  tests.unit.extensions.test_sqlserver_record_preparation \
  tests.unit.extensions.test_sqlserver_record_fields \
  tests.unit.extensions.test_sqlserver_record_recovery
# 53 passed; these are adapter conformance checks, not a native SQL Server run.

PYTHONPATH=. python -B -m unittest -q \
  tests.architecture.repository.test_import_and_core_boundaries \
  tests.architecture.repository.test_accepted_plugin_domain_record_adrs
# 55 passed after the declaration fixes.

PYTHONPATH=. python -B -m unittest -q \
  tests.integration.substrate.restore.native.test_history.SQLiteStorageHistoryTests.test_transaction_clock_returns_canonical_utc_seconds
# 1 passed.
```

The following use both plugin-root variables shown in the preceding checkpoint,
pointing to the isolated plugin checkout:

```sh
PYTHONPATH=. python -B /private/tmp/brane-run-oracle-worker-observed.py \
  tests.integration.domain_records.test_selected_tool_service.OracleRecordToolTests.test_actual_crm_report_preserves_typed_query_and_exact_source_version
# 1 passed, 103.420 seconds, including fresh schema/plugin setup and cleanup.

PYTHONPATH=. python -B -m unittest -q \
  tests.integration.domain_records.test_selected_tool_service.SQLiteRecordToolTests.test_personal_snapshot_restores_report_history_from_one_database
# 1 passed, 13.530 seconds after canonicalizing the layout input.

PYTHONPATH=. python -B /private/tmp/brane-run-schedule-postgresql-restore.py \
  tests.integration.domain_records.test_selected_tool_service.PostgreSQLRecordToolTests.test_native_restore_preserves_report_history_and_removes_later_prepared_tables
# 1 passed, 57.271 seconds after canonicalizing the layout input.
```

The MySQL command below passed the clock and actual CRM worker cases (88.214
seconds for the initial three-case run), but exposed an incomplete synthetic
terminal event in the reused managed-review fixture. The fixture now records
the same four execution IDs as its projected turn. Its corrected review case
passes on SQLite, PostgreSQL and MySQL. PostgreSQL's old HTTP fixture initially
failed admission because its hand-written grants included newer maintenance
tables; it now uses the adapter's existing `provision_runtime_access()` routine.
Production authority checks were preserved throughout.

```sh
# With the two isolated plugin-root variables:
PYTHONPATH=. python -B /private/tmp/brane-run-mysql-record-2g.py \
  tests.integration.substrate.restore.mysql.test_core_storage.MySQLHistoryCompositionTests.test_transaction_clock_returns_canonical_utc_seconds \
  tests.integration.substrate.restore.mysql.test_application_contracts.MySQLManagedQueueReviewTests.test_review_cannot_acknowledge_running_or_unrelated_future_turn \
  tests.integration.domain_records.test_selected_tool_service.MySQLRecordToolTests.test_actual_crm_report_preserves_typed_query_and_exact_source_version
# Clock and actual CRM scenario passed; review fixture failed as described above.

PYTHONPATH=. python -B /private/tmp/brane-run-mysql-record-2g.py \
  tests.integration.substrate.restore.mysql.test_application_contracts.MySQLManagedQueueReviewTests.test_review_cannot_acknowledge_running_or_unrelated_future_turn
# Corrected fixture: 1 passed, 5.644 seconds.

PYTHONPATH=. python -B -m unittest -q \
  tests.integration.agents.pending_inputs.test_managed_storage.SQLiteManagedQueueStorageTests.test_review_cannot_acknowledge_running_or_unrelated_future_turn
# 1 passed, 0.807 seconds.

PYTHONPATH=. python -B /private/tmp/brane-run-schedule-postgresql-restore.py \
  tests.integration.agents.pending_inputs.test_managed_storage.PostgreSQLManagedQueueStorageTests.test_review_cannot_acknowledge_running_or_unrelated_future_turn
# Current runtime grants: 1 passed, 1.524 seconds.
```

Ruff, formatting, all eleven changed source/test directory structure checks and
`git diff --check` pass. Native runners cleaned up their owned disposable
resources. The main checkout, dev home, plugin coordinate, release artifacts
and public deployments were not changed. Fresh schemas were used; no legacy
conversion was added. The actual CRM flow now has selected-database evidence on
SQLite, PostgreSQL, Oracle and MySQL. Complete CRM archive recovery on Oracle and
MySQL remains unrun. SQL Server's corrected transaction clock and current native
schema still need a native run: Jump Desktop's picture was available, but input
returned `noWindowsAvailable`; the prior local emulated server had failed during
startup, so it was not rerun unchanged. Full lifecycle integration, permanent
record deletion and release qualification remain unfinished.


## Actual CRM archive recovery on Oracle and MySQL — 2026-10-18

R&D only. Two focused integration cases now run the installed CRM worker through
contact creation, a saved typed query report, source replacement and logical
deletion, followed by the selected adapter's native archive and restore. They
verify the original report and its exact retained contact revision, prepared
native fields, private owner, and rejection of a provider bound to the departed
database history. The historical reference remains valid after its source leaves
active use. These checks exercise logical deletion; permanent deletion remains
the separate gap documented above.

The initial runs reached archive capture and refused the checked-in recovery
fingerprints, which predate the fresh unified schema. Failure evidence is retained
in `/private/tmp/brane-crm-oracle-archive-20261018.log` and
`/private/tmp/brane-crm-mysql-archive-20261018.log`. The tests now use the existing
provider-specific `disposable_profile` fixture, captured from a newly created
schema before the worker scenario. Catalog checks and native-object validation
remain active. No runtime implementation or release fingerprint changed.

Both corrected scenarios passed:

```sh
export BRANESPACE_TEST_BUSINESS_PLUGIN_ROOT=/private/tmp/branespace-unified-plugin-storage-20261017
export BRANESPACE_TEST_ENGINE_ROOT=/private/tmp/branespace-unified-plugin-storage-20261017
PYTHONPATH=. /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/brane-run-oracle-worker-observed.py \
  tests.integration.domain_records.test_selected_tool_service.OracleRecordToolTests.test_native_archive_restores_report_and_exact_contact_history
# 1 passed, 139.908 seconds.

PYTHONPATH=. /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/brane-run-mysql-record-2g.py \
  tests.integration.domain_records.test_selected_tool_service.MySQLRecordToolTests.test_native_archive_restores_report_and_exact_contact_history
# 1 passed, 106.836 seconds.
```

The corrected outputs are retained in
`/private/tmp/brane-crm-oracle-archive-profile-20261018.log` and
`/private/tmp/brane-crm-mysql-archive-profile-20261018.log`. Both disposable runners
completed successfully, including their owned-resource cleanup paths. Ruff,
formatting, the affected test-directory structure check and `git diff --check`
passed. No exhaustive suite or release qualification was run for this test-only
change.

SQL Server's fresh native schema and recovery remain unverified. Jump Desktop
returned `cgWindowNotFound` on this turn's access check; no remote action ran.
The complete installation/update/recovery workflow, automatic idle schema
preparation, plugin-owner normalization review and permanent deletion remain
open. These focused archive results do not establish complete release readiness.


## Native SQL Server record constraints and UTC clock — 2026-10-18

R&D only. After Jump Desktop input became available, the current generated
`tests.integration.substrate.restore.sqlserver.test_record_shapes.probe_plan()`
ran through the inspected .NET SQL client runner on Windows Server 2025 and
SQL Server 2025 Express (`17.00.1000`). The plan was generated from Core commit
`b62a8f3c4`; its JSON SHA-256 was verified on Windows before execution:

```text
0051e67cfffe302dca90dc5253880ca4b3db0ddfbcd0344aaf72a79bf478cf05
```

The runner used local shared-memory transport and the existing integrated account,
created one random schema in `tempdb` inside a transaction, and ran 49 setup
statements followed by 29 cases. It checked exact values, expected native error
numbers, foreign references, private ownership, immutable revisions, nested field
positions, Unicode and terminal-NUL handling. Each case rolled back to its
savepoint; the final transaction rollback removed the complete probe schema.
The observed command and final output were:

```powershell
Test-BraneRecordProbe '0051e67cfffe302dca90dc5253880ca4b3db0ddfbcd0344aaf72a79bf478cf05'
# Native cases passed: 29
# CLEANUP: transaction rolled back; probe schema absent
```

A separate read-only command exercised the exact SQL expression used by
`SQLServerConversationSession.transaction_utc_timestamp`:

```sql
SELECT CONVERT(nvarchar(19),SYSUTCDATETIME(),126)+N'Z' AS value
```

It returned `2026-10-18T10:31:59Z` and passed the case-sensitive whole-second UTC
format check. The connection and command were disposed. No existing application
database, IIS configuration, server login or permission was changed.

These results close the pending native record-shape and timestamp-expression
checks. They do not prove the full Python/ODBC/TLS path, complete fresh schema,
CRM worker flow, maintenance admission, backup/recovery or Windows service
lifecycle. Those remain separate native integration work. No release profile,
artifact, qualification evidence or development home changed.

## R&D checkpoint: native activation coordinates idle preparation (2026-10-19)

The ordinary `plugins activate` command now completes a missing record schema
while an installed service is running. It captures the exact selected database,
declaration and plugin artifact, then uses the existing native idle-preparation
protocol to fence intake. After the OS manager confirms graceful shutdown, the
coordinator holds the runner gate and exclusive storage custody, revalidates those
coordinates, calls the selected adapter's preparation port, activates the exact
plugin and restarts the registered service. No plugin receives SQL or maintenance
authority. A stopped registered instance remains stopped; an unregistered stopped
instance uses the existing offline path.

Active work, an incomplete startup or pending application-update review prevents
maintenance. A changed declaration, another runtime taking storage custody or an
unconfirmed stop prevents DDL/restart. An uncertain restart preserves the canonical
activation and records `plugin_preparation_failed` for explicit inspection, without
replaying preparation or clearing the failure on a later login.

The focused command was:

```text
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -q
  tests.integration.onboarding.test_server_update_preparation
  tests.integration.domain_records.test_plugin_record_activation.SQLiteRecordSchemaPreparationTests
  tests.integration.substrate.local_access.test_cli_plugin_activation_integrity
```

Result: **26 passed in 28.848 seconds**. The new cases use the public CLI, real
SQLite preparation/activation, assembled Core HTTP admission and the two-hop
native control protocol. OS-manager stop/start and release-file verification are
explicit test seams; a fresh assembled Core verifies the resulting activation.
This is not an actual launchd/systemd/Task Scheduler restart rehearsal.

The same command prefix with `tests.unit.app.desktop.test_runner`,
`tests.architecture.application.test_desktop_service_boundary` and
`tests.unit.release.linux_runtime.test_desktop_window` ran **34 tests: 18 passed,
16 skipped on macOS**. Scoped Ruff, formatting, structure, diff checks and
`xcrun swiftc -frontend -parse tools/web_shell/distribution/DesktopApp.swift`
passed. Review addressed startup races, exact identity, pending update custody,
failure latches and no replay after uncertain effects.

Browser-triggered coordination and actual OS-manager preparation/restart remain,
along with the other gaps listed at the top. No performance benchmark, release
build/repin, qualification or modification of the owner's development home ran.

### Native Windows stopped-instance checks

The same `InstalledRecordPreparationTests` class ran under the non-administrator
CodexBuddy account on Windows Server 2025 with Python 3.14. Its test setup now
creates the disposable service directory through the native private-directory
API and selects Windows service paths. The earlier setup attempt rejected the
ordinary `mkdir` directory's permissions before exercising activation; production
permission checks were preserved.

```text
python.exe -B -m unittest -v
  tests.integration.onboarding.test_server_update_preparation.InstalledRecordPreparationTests
```

Result: **4 passed, 6 Unix-control cases skipped, 15.533 seconds**. The successful
cases cover unregistered offline activation, registered stopped-instance
preparation, exclusion of a competing startup, and pending-update review. Windows
logs remain in the disposable `recovery-native-20261019/attempt12.stdout` and
`attempt12.stderr` files. No existing application database or service changed.
The ten cases also passed on macOS in 14.313 seconds. The Windows running-service
named-pipe and actual Task Scheduler lifecycle remain unverified by this fixture.
