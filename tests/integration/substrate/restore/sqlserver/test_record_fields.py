"""Native typed field DML before SQL Server preparation/recovery admission is wired."""

import unittest
from dataclasses import replace
from uuid import uuid4

from branespace.kernel.domain.domain_records.storage import (
    RecordFieldsIntegrityError,
    RecordVersion,
)
from branespace.kernel.domain.governance.identity import PrincipalScope
from tests.integration.substrate.restore.sqlserver import (
    test_personal_restore as personal_restore_tests,
)
from tests.support.substrate.sqlserver import SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED
from tests.unit.extensions.test_native_record_fields import (
    PLUGIN,
    record_declaration,
    sample_document,
)


class _RollbackProbe(Exception):
    pass


@unittest.skipUnless(SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED)
class SQLServerNativeRecordFieldTests(unittest.TestCase):
    def test_native_field_roundtrip_ownership_and_transaction_rollback(self):
        from branespace.app.services.governance.identity.local import (
            initialize_local_identity_in_session,
        )
        from branespace.data_layer.common.domain_record_fields.layout import compile_record_layout
        from branespace.data_layer.common.domain_record_fields.preparation import object_facts
        from branespace.data_layer.common.domain_record_fields.rows import content_identity
        from branespace.data_layer.sqlserver.agents.composition.session import (
            SQLServerConversationProofProvider,
        )
        from branespace.data_layer.sqlserver.database.catalog import read_catalog
        from branespace.data_layer.sqlserver.database.statements import execute, row
        from branespace.data_layer.sqlserver.extensions.domain_records import SQLServerRecordFields
        from branespace.data_layer.sqlserver.extensions.record_recovery import record_catalog
        from branespace.data_layer.sqlserver.extensions.record_schema import record_schema_objects
        from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
        from branespace.kernel.services.branes.resource_ownership import record_resource_ownership
        from branespace.kernel.services.branes.service import BraneRegistryService
        from tests.support.substrate.sqlserver import initialize_fixture

        fixture = initialize_fixture(self)
        provider = SQLServerConversationProofProvider(
            fixture.owner, fixture.identity.store_id, connections=fixture.operator_connections
        )
        layout = compile_record_layout(PLUGIN, record_declaration())
        documents = [
            sample_document(),
            {"label": "Minimal"},
            {"label": "Empty", "detail": {}, "tags": []},
        ]
        with provider.session() as session:
            # The test owns a disposable schema. Native DDL and DML are rolled
            # back together; this does not admit production runtime DDL.
            with self.assertRaises(_RollbackProbe), session.transaction() as scope:
                identity = initialize_local_identity_in_session(session, scope=scope)
                principal = PrincipalScope(identity.principal_id, identity.private_space_id)
                objects = record_schema_objects(layout, declarations=(layout,))
                for obj in objects:
                    execute(session._connection, obj.sql)
                native_catalog = read_catalog(
                    session._connection,
                    record_tables=tuple(obj.name for obj in objects if obj.kind == "table"),
                )
                observed = record_catalog(native_catalog, object_facts(objects))
                self.assertEqual(
                    {row["table_name"] for row in observed["tables"]},
                    {obj.name for obj in objects if obj.kind == "table"},
                )
                registry = BraneRegistryService(
                    branes=session.branes,
                    relations=session.relations,
                    events=session.events,
                    transactions=session.transactions,
                )
                record = registry.create_brane_in_current_transaction(
                    scope=scope,
                    brane_type=layout.declaration.stable_brane_type,
                    actor_id=principal.principal_id,
                )
                record_resource_ownership(
                    registry=registry,
                    ownership=session.ownership,
                    transaction_scope=scope,
                    principal_scope=principal,
                    resource_id=record.id,
                    actor_id=principal.principal_id,
                )
                fields = SQLServerRecordFields(
                    session._connection,
                    transactions=session.transactions,
                    layout=layout,
                    principal=principal,
                )
                versions = []
                for revision, document in enumerate(documents, 1):
                    version = registry.create_brane_in_current_transaction(
                        scope=scope,
                        brane_type=layout.declaration.version_brane_type,
                        actor_id=principal.principal_id,
                    )
                    session.structured_content.publish(
                        brane_id=version.id,
                        schema_id=layout.declaration.record_schema_id,
                        scope=scope,
                        content=canonical_json_bytes(
                            {
                                "record_schema_id": layout.declaration.record_schema_id,
                                "value": document,
                            }
                        ),
                    )
                    event = session.events.append(
                        event_type=layout.declaration.created_event_type,
                        actor_id=principal.principal_id,
                        source="fixture.native",
                        payload={"record_id": record.id},
                    )
                    key = RecordVersion(
                        record.id,
                        revision,
                        version.id,
                        content_identity(layout, document),
                        event.id,
                    )
                    fields.publish(key, document)
                    versions.append(key)
                for version, document in zip(versions, documents, strict=True):
                    self.assertEqual(dict(fields.read(version.key)), document)
                with self.assertRaises(RecordFieldsIntegrityError):
                    fields.read(replace(versions[0].key, content_object_id="f" * 64))
                foreign = SQLServerRecordFields(
                    session._connection,
                    transactions=session.transactions,
                    layout=layout,
                    principal=PrincipalScope(str(uuid4()), str(uuid4())),
                )
                with self.assertRaises(RecordFieldsIntegrityError):
                    foreign.read(versions[0].key)
                with self.assertRaises(RecordFieldsIntegrityError):
                    foreign.publish(versions[0], documents[0])
                raise _RollbackProbe()
            with session.read_snapshot():
                for obj in record_schema_objects(layout, declarations=(layout,)):
                    self.assertIsNone(
                        row(
                            session._connection,
                            "SELECT OBJECT_ID(%(1)s) AS id",
                            (fixture.owner.namespace + "." + obj.name,),
                        )["id"]
                    )
                self.assertIsNone(session.branes.get_brane(record.id))

    def test_operator_prepares_once_and_runtime_can_inspect_without_schema_authority(self):
        self._prepared_roundtrip()

    def _prepared_roundtrip(self):
        import pyodbc

        from branespace.app.services.governance.identity.local import (
            initialize_local_identity_in_session,
        )
        from branespace.data_layer.common.domain_record_fields.layout import compile_record_layout
        from branespace.data_layer.common.domain_record_fields.rows import content_identity
        from branespace.data_layer.sqlserver.agents.composition.session import (
            SQLServerConversationProofProvider,
        )
        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.database.schema import _initialization_lock
        from branespace.data_layer.sqlserver.database.statements import execute, row
        from branespace.data_layer.sqlserver.extensions.record_preparation import (
            prepare_under_custody,
        )
        from branespace.data_layer.sqlserver.runtime.identity import inspect_core_identity
        from branespace.data_layer.sqlserver.runtime.privileges import require_runtime_privileges
        from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
        from branespace.kernel.domain.domain_records.storage import RecordSchemaRequest
        from branespace.kernel.services.branes.resource_ownership import record_resource_ownership
        from branespace.kernel.services.branes.service import BraneRegistryService
        from tests.support.substrate.sqlserver import initialize_fixture

        fixture = initialize_fixture(self)
        request = RecordSchemaRequest(
            PLUGIN,
            "1.0.0",
            "sha256:" + "a" * 64,
            None,
            (record_declaration(reference=True), record_declaration("target")),
        )
        with (
            open_connection(fixture.owner) as connection,
            _initialization_lock(connection, fixture.owner.namespace) as lease,
        ):

            def require_current(transactions):
                lease.require_held()
                self.assertEqual(
                    inspect_core_identity(
                        connection, transactions, expected_store_id=fixture.identity.store_id
                    ),
                    fixture.identity,
                )

            receipt = prepare_under_custody(connection, fixture.runtime, request, require_current)
            before = row(connection, "SELECT COUNT_BIG(*) AS n FROM events")["n"]
            self.assertEqual(
                prepare_under_custody(connection, fixture.runtime, request, require_current),
                receipt,
            )
            self.assertEqual(row(connection, "SELECT COUNT_BIG(*) AS n FROM events")["n"], before)
            revised = replace(request, plugin_version="1.0.1", manifest_digest="sha256:" + "b" * 64)
            progress = []
            revised_receipt = prepare_under_custody(
                connection,
                fixture.runtime,
                revised,
                require_current,
                progress=lambda completed, total: progress.append((completed, total)),
            )
            self.assertNotEqual(revised_receipt, receipt)
            self.assertEqual(progress, [(0, 1), (1, 1)])
        provider = SQLServerConversationProofProvider(
            fixture.runtime, fixture.identity.store_id, connections=fixture.connections
        )
        with provider.session() as session:
            with session.read_snapshot():
                require_runtime_privileges(session._connection, fixture.runtime)
                self.assertEqual(session.record_fields.require_prepared(request), receipt)
                self.assertEqual(session.record_fields.require_prepared(revised), revised_receipt)
            with session.transaction() as scope:
                identity = initialize_local_identity_in_session(session, scope=scope)
                principal = PrincipalScope(identity.principal_id, identity.private_space_id)
                declaration = request.declarations[0]
                layout = compile_record_layout(request.plugin_id, declaration)
                registry = BraneRegistryService(
                    branes=session.branes,
                    relations=session.relations,
                    events=session.events,
                    transactions=session.transactions,
                )
                record = registry.create_brane_in_current_transaction(
                    scope=scope,
                    brane_type=declaration.stable_brane_type,
                    actor_id=principal.principal_id,
                )
                record_resource_ownership(
                    registry=registry,
                    ownership=session.ownership,
                    transaction_scope=scope,
                    principal_scope=principal,
                    resource_id=record.id,
                    actor_id=principal.principal_id,
                )
                version = registry.create_brane_in_current_transaction(
                    scope=scope,
                    brane_type=declaration.version_brane_type,
                    actor_id=principal.principal_id,
                )
                document = sample_document()
                session.structured_content.publish(
                    brane_id=version.id,
                    schema_id=declaration.record_schema_id,
                    scope=scope,
                    content=canonical_json_bytes(
                        {"record_schema_id": declaration.record_schema_id, "value": document}
                    ),
                )
                event = session.events.append(
                    event_type=declaration.created_event_type,
                    actor_id=principal.principal_id,
                    source="fixture.native",
                    payload={"record_id": record.id},
                )
                key = RecordVersion(
                    record.id, 1, version.id, content_identity(layout, document), event.id
                )
                fields = session.record_fields.for_private_scope(principal)
                fields.publish(
                    request=request,
                    record_type_id=declaration.record_type_id,
                    version=key,
                    document=document,
                    scope=scope,
                )
            with session.read_snapshot():
                self.assertEqual(
                    dict(
                        fields.read(
                            request=request,
                            record_type_id=declaration.record_type_id,
                            version=key.key,
                        )
                    ),
                    document,
                )
        from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
        from branespace.kernel.ports.substrate.transactions import (
            TransactionRollbackOutcomeUnknownError,
        )

        for statement in (
            "UPDATE plugin_record_field_layouts SET catalog_digest=catalog_digest",
            "CREATE TABLE [__core__].[unadmitted_runtime_table] (id int)",
        ):
            with self.subTest(statement=statement):
                with (
                    self.assertRaises(
                        (
                            pyodbc.Error,
                            ConversationStorageError,
                            TransactionRollbackOutcomeUnknownError,
                        )
                    ) as denied,
                    provider.session() as session,
                    session.transaction(),
                ):
                    execute(session._connection, statement)
                chain, error = [], denied.exception
                while error is not None and id(error) not in {id(item) for item in chain}:
                    chain.append(error)
                    error = error.__cause__ or error.__context__
                native_errors = [item for item in chain if isinstance(item, pyodbc.Error)]
                self.assertTrue(native_errors, "Denial lost its native failure evidence")
                self.assertTrue(
                    any(code in str(item) for item in native_errors for code in ("(229)", "(262)")),
                    "Expected a native permission denial",
                )
        with provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.record_fields.require_prepared(request), receipt)

        return fixture, request, receipt, key, document, principal

    def test_forward_guard_revision_preserves_data_receipts_and_mixed_layouts(self):
        from contextlib import ExitStack
        from unittest.mock import patch

        from branespace.data_layer.common.transactions.schema_current.maintenance import complete
        from branespace.data_layer.sqlserver.database import migrations, schema
        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.database.statements import row
        from branespace.data_layer.sqlserver.extensions import record_recovery, record_schema
        from branespace.data_layer.sqlserver.extensions.record_preparation import (
            prepare_under_custody,
        )
        from branespace.data_layer.sqlserver.runtime import history, personal, provider_selection
        from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork
        from branespace.kernel.domain.domain_records.storage import RecordSchemaRequest

        current = migrations.load_migrations()
        position = next(
            index for index, item in enumerate(current) if item.name == record_schema.GUARD_REVISION
        )
        predecessor = current[:position]
        revision = current[position]
        guard, verify_guard = record_schema._guard, record_recovery.guard_receipt_catalog

        def old_guard(*args):
            value = guard(*args)
            return replace(value, sql=value.sql.replace("XACT_ABORT ON", "XACT_ABORT OFF", 1))

        # Execute the exact predecessor compiler/validator and migration prefix
        # against a fresh database. No existing receipt or schema is rewritten.
        with ExitStack() as old:
            for module in (migrations, schema, history, personal, provider_selection):
                old.enter_context(patch.object(module, "load_migrations", return_value=predecessor))
            old.enter_context(patch.object(record_schema, "_guard", side_effect=old_guard))
            old.enter_context(
                patch.object(
                    record_recovery,
                    "guard_receipt_catalog",
                    side_effect=lambda catalog, objects, **_: verify_guard(
                        catalog, objects, before_revision=True
                    ),
                )
            )
            fixture, request, receipt, key, document, principal = self._prepared_roundtrip()
            with open_connection(fixture.owner) as connection:
                before = self._preparation_history(connection)
                projection_source = row(
                    connection, "SELECT source_event_id FROM core_schema_current"
                )["source_event_id"]

        fixture.connections.close()
        fixture.operator_connections.close()
        with (
            open_connection(fixture.owner) as connection,
            schema._initialization_lock(connection, fixture.owner.namespace) as lease,
        ):
            from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

            execute_migration = migrations.execute
            dispatches = []
            options = row(connection, "SELECT @@OPTIONS AS options")["options"]

            def lose_reply(target, statement, parameters=None):
                result = execute_migration(target, statement, parameters)
                if statement == revision.source.replace(
                    "[__core__]", "[" + fixture.owner.namespace + "]"
                ):
                    self.assertEqual(row(target, "SELECT @@OPTIONS AS options")["options"], options)
                    dispatches.append(statement)
                    raise CoreStorageUnavailable("Synthetic lost physical guard acknowledgement")
                return result

            with (
                patch.object(migrations, "execute", side_effect=lose_reply),
                self.assertRaises(CoreStorageUnavailable),
            ):
                migrations.run_forward_migrations(connection, require_custody=lease.require_held)
            self.assertEqual(len(dispatches), 1)
            with (
                SQLServerUnitOfWork(connection, readonly=True).read_snapshot(),
                self.assertRaises(CoreStorageUnavailable),
            ):
                record_recovery.SchemaCatalog(connection).require_prepared(request)
            migrations.confirm_migration_repair(
                connection,
                revision.version,
                revision.checksum,
                lambda: record_recovery.verify_guard_revision_repair(connection),
                require_custody=lease.require_held,
            )
            self.assertEqual(len(dispatches), 1)
            self.assertEqual(
                migrations.run_forward_migrations(connection, require_custody=lease.require_held),
                len(current) - position - 1,
            )
            transactions = SQLServerUnitOfWork(connection)
            with transactions.transaction() as scope:
                complete(
                    connection,
                    dialect="sqlserver",
                    identity=fixture.identity,
                    source_event_id=projection_source,
                    transactions=transactions,
                    scope=scope,
                )
            self.assertEqual(self._preparation_history(connection), before)
            with transactions.read_snapshot():
                catalog = record_recovery.admitted_catalog(connection)
            programs = [
                program for program in catalog["programs"] if program["name"].startswith("dr_")
            ]
            self.assertTrue(programs)
            self.assertTrue(all("XACT_ABORT ON" in program["definition"] for program in programs))
            # Current archive facts must describe ON modules while original
            # canonical layout receipts still carry their predecessor digests.
            record_recovery.archive_record_catalog(
                catalog, catalog, runtime_user=fixture.runtime.user
            )
            self.assertTrue(
                any(
                    item["catalog_digest"]
                    != next(
                        old["catalog_digest"]
                        for old in before[0]
                        if old["layout_digest"] == item["layout_digest"]
                    )
                    for item in catalog["record_fields"]
                )
            )

            def require_current(_transactions):
                lease.require_held()

            mixed = RecordSchemaRequest(
                request.plugin_id,
                "1.1.0",
                "sha256:" + "b" * 64,
                None,
                (*request.declarations, record_declaration("later")),
            )
            mixed_receipt = prepare_under_custody(
                connection, fixture.runtime, mixed, require_current
            )
            with transactions.read_snapshot():
                selected = record_recovery.SchemaCatalog(connection, transactions)
                self.assertEqual(selected.require_prepared(request), receipt)
                self.assertEqual(selected.require_prepared(mixed), mixed_receipt)
                selected_plan = selected.plan(mixed)
                self.assertTrue(
                    any(
                        "XACT_ABORT OFF" in obj.sql
                        for objects in selected_plan.objects
                        for obj in objects
                    )
                )
                self.assertTrue(
                    any(
                        "XACT_ABORT ON" in obj.sql
                        for objects in selected_plan.objects
                        for obj in objects
                    )
                )
                record_recovery.admitted_catalog(connection)

        from types import SimpleNamespace

        from branespace.data_layer.sqlserver.agents.composition.session import (
            SQLServerConversationProofProvider,
        )
        from branespace.data_layer.sqlserver.transactions.ownership import (
            SQLServerRuntimeConnections,
        )

        resources = SQLServerRuntimeConnections(fixture.runtime)
        self.addCleanup(resources.close)
        fixture = SimpleNamespace(
            owner=fixture.owner,
            runtime=fixture.runtime,
            identity=fixture.identity,
            connections=resources,
        )
        provider = SQLServerConversationProofProvider(
            fixture.runtime, fixture.identity.store_id, connections=fixture.connections
        )
        with provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                dict(
                    session.record_fields.for_private_scope(principal).read(
                        request=request,
                        record_type_id=request.declarations[0].record_type_id,
                        version=key.key,
                    )
                ),
                document,
            )
        self._assert_guard_clock_failure_is_atomic(fixture, request)

    @staticmethod
    def _preparation_history(connection):
        from branespace.data_layer.common.domain_record_fields.preparation import EVENT_SOURCE
        from branespace.data_layer.sqlserver.database.statements import rows

        return tuple(
            rows(connection, "SELECT * FROM " + table + " ORDER BY " + order)
            for table, order in (
                ("plugin_record_field_layouts", "layout_digest"),
                ("plugin_record_field_objects", "layout_digest,ordinal"),
                ("plugin_record_schema_preparations", "request_digest"),
                ("plugin_record_preparation_layouts", "request_digest,ordinal"),
            )
        ) + (
            rows(
                connection,
                "SELECT * FROM events WHERE source=%(1)s ORDER BY sequence",
                (EVENT_SOURCE,),
            ),
        )

    def _assert_guard_clock_failure_is_atomic(self, fixture, request):
        import pyodbc

        from branespace.data_layer.common.domain_record_fields.layout import compile_record_layout
        from branespace.data_layer.sqlserver.agents.composition.session import (
            SQLServerConversationProofProvider,
        )
        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.database.statements import execute, row
        from branespace.data_layer.sqlserver.extensions.record_schema import qualified
        from branespace.kernel.services.branes.resource_ownership import record_resource_ownership
        from branespace.kernel.services.branes.service import BraneRegistryService

        layout = compile_record_layout(request.plugin_id, request.declarations[0])
        provider = SQLServerConversationProofProvider(
            fixture.runtime, fixture.identity.store_id, connections=fixture.connections
        )
        candidates = []
        with provider.session() as session, session.transaction() as scope:
            identity = session.local_identity.read()
            principal = PrincipalScope(identity.principal_id, identity.private_space_id)
            registry = BraneRegistryService(
                branes=session.branes,
                relations=session.relations,
                events=session.events,
                transactions=session.transactions,
            )
            for _ in range(2):
                record = registry.create_brane_in_current_transaction(
                    scope=scope,
                    brane_type=layout.declaration.stable_brane_type,
                    actor_id=principal.principal_id,
                )
                record_resource_ownership(
                    registry=registry,
                    ownership=session.ownership,
                    transaction_scope=scope,
                    principal_scope=principal,
                    resource_id=record.id,
                    actor_id=principal.principal_id,
                )
                candidates.append(record.id)
        with open_connection(fixture.owner) as operator:
            clock = row(
                operator, "SELECT revision FROM sqlserver_storage_changes WHERE singleton=1"
            )["revision"]
            for mode, target in zip(("overflow", "missing"), candidates, strict=True):
                if mode == "overflow":
                    execute(
                        operator,
                        "UPDATE sqlserver_storage_changes SET revision=9223372036854775807 WHERE singleton=1",
                    )
                else:
                    execute(operator, "DELETE FROM sqlserver_storage_changes WHERE singleton=1")
                try:
                    with open_connection(fixture.runtime) as runtime:
                        execute(runtime, "BEGIN TRANSACTION")
                        with self.assertRaises(pyodbc.Error):
                            execute(
                                runtime,
                                "INSERT INTO "
                                + qualified(layout.root.name + "_id")
                                + "(record_id) VALUES (%(1)s)",
                                (target,),
                            )
                        self.assertIn(
                            row(runtime, "SELECT XACT_STATE() AS state")["state"], (-1, 0)
                        )
                        with self.assertRaises(pyodbc.Error):
                            execute(runtime, "COMMIT TRANSACTION")
                        execute(runtime, "IF @@TRANCOUNT>0 ROLLBACK TRANSACTION")
                        self.assertIsNone(
                            row(
                                runtime,
                                "SELECT record_id FROM "
                                + qualified(layout.root.name + "_id")
                                + " WHERE record_id=%(1)s",
                                (target,),
                            )
                        )
                finally:
                    if mode == "missing":
                        execute(
                            operator,
                            "INSERT INTO sqlserver_storage_changes(singleton,revision) VALUES(1,%(1)s)",
                            (clock,),
                        )
                    else:
                        execute(
                            operator,
                            "UPDATE sqlserver_storage_changes SET revision=%(1)s WHERE singleton=1",
                            (clock,),
                        )


@unittest.skipUnless(SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED)
class SQLServerHistoricalRecordGuardRecoveryTests(unittest.TestCase):
    """Restore actual predecessor media through the declared physical guard revision."""

    create = personal_restore_tests.SQLServerPersonalRestoreTests.create
    prepare = personal_restore_tests.SQLServerPersonalRestoreTests.prepare
    apply = personal_restore_tests.SQLServerPersonalRestoreTests.apply
    reconcile = personal_restore_tests.SQLServerPersonalRestoreTests.reconcile
    later_message = personal_restore_tests.SQLServerPersonalRestoreTests.later_message
    prepare_record_schema = (
        personal_restore_tests.SQLServerPersonalRestoreTests.prepare_record_schema
    )

    def setUp(self):
        import json
        from contextlib import ExitStack
        from unittest.mock import patch

        from branespace.data_layer.sqlserver.database import catalog, migrations, schema
        from branespace.data_layer.sqlserver.extensions import record_recovery, record_schema
        from branespace.data_layer.sqlserver.runtime import history, personal, provider_selection

        self._selections = []
        self._current = migrations.load_migrations()
        self._position = next(
            index
            for index, item in enumerate(self._current)
            if item.name == record_schema.GUARD_REVISION
        )
        self._predecessor = self._current[: self._position]
        self._old = self.enterContext(ExitStack())
        guard, validate = record_schema._guard, record_recovery.guard_receipt_catalog

        def historical_guard(*args):
            value = guard(*args)
            return replace(value, sql=value.sql.replace("XACT_ABORT ON", "XACT_ABORT OFF", 1))

        for module in (migrations, schema, history, personal, provider_selection):
            self._old.enter_context(
                patch.object(module, "load_migrations", return_value=self._predecessor)
            )
        self._old.enter_context(patch.object(record_schema, "_guard", historical_guard))
        self._old.enter_context(
            patch.object(
                record_recovery,
                "guard_receipt_catalog",
                side_effect=lambda observed, objects, **_: validate(
                    observed, objects, before_revision=True
                ),
            )
        )
        personal_restore_tests.SQLServerPersonalRestoreTests.setUp(self)
        self._source_profile = json.loads(
            catalog.resources.files("branespace.data_layer.sqlserver.database")
            .joinpath("fingerprint_profile.json")
            .read_text()
        )

    def select(self):
        selected = personal_restore_tests.SQLServerPersonalRestoreTests.select(self)
        self._selections.append(selected)
        self.addCleanup(selected.close)
        return selected

    def _close_selections(self):
        for selected in reversed(self._selections):
            selected.close()
        self._selections.clear()

    def test_old_native_archive_restores_forward_with_original_receipts_and_data(self):
        from unittest.mock import patch

        from branespace.app.runtime.storage.maintenance import (
            maintain_selected_core_under_maintenance,
        )
        from branespace.app.runtime.storage.selection import admitted_provider
        from branespace.bootstrap.storage.runtime import personal_storage_maintenance
        from branespace.data_layer.sqlserver.database import catalog, migrations
        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.extensions import record_recovery
        from branespace.data_layer.sqlserver.runtime import personal
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
        from branespace.plugin_api.infrastructure.maintenance_v1 import CoreStorageMigration
        from tests.integration.substrate.restore.sqlserver.test_native_tools import (
            disposable_profile,
            publish_native_record,
        )

        declaration, target = record_declaration(reference=True), record_declaration("target")
        request, receipt = self.prepare_record_schema((declaration, target))
        provider = self.selected.conversation_storage()
        principal, target_key = publish_native_record(
            provider, request, target, {"label": "Target"}
        )
        document = {**sample_document(), "target": target_key.record_id}
        _, key = publish_native_record(provider, request, declaration, document)
        with open_connection(self.operator) as connection:
            before = SQLServerNativeRecordFieldTests._preparation_history(connection)
            old_catalog = catalog.require_catalog(connection)
            old_programs = [
                item for item in old_catalog["programs"] if item["name"].startswith("dr_")
            ]
            self.assertTrue(old_programs)
            self.assertTrue(all("XACT_ABORT OFF" in item["definition"] for item in old_programs))
        self._close_selections()
        backup = self.create()
        self.assertEqual(
            backup.fingerprint.migration_digest, self._source_profile["migration_digest"]
        )
        self._old.close()

        transformations = tuple(
            CoreStorageMigration(item.version, item.name, item.checksum)
            for item in self._current[self._position :]
        )
        declared = migrations.SQLServerRecoverySource(
            self._source_profile["migration_digest"],
            self._source_profile["catalog_digest"],
            tuple(self._source_profile["tables"]),
            transformations,
        )
        self.enterContext(patch.object(migrations, "APPROVED_RECOVERY_SOURCES", (declared,)))
        self.enterContext(
            patch.object(personal, "APPROVED_NORMAL_UPDATE_MIGRATIONS", transformations)
        )
        candidate = replace(admitted_provider(engine="sqlserver"), artifact_digest="4" * 64)

        def admitted(*, engine):
            self.assertEqual(engine, "sqlserver")
            return candidate

        admitted.__wrapped__ = admitted
        self.enterContext(
            patch("branespace.app.runtime.storage.selection.admitted_provider", admitted)
        )
        # Current admission rejects the predecessor; only the exact declared
        # historical catalog is inspectable before its forward transformation.
        with open_connection(self.operator) as connection:
            with self.assertRaises(CoreStorageUnavailable):
                catalog.require_catalog(connection)
            self.assertEqual(
                catalog.require_catalog(
                    connection,
                    migrations=self._predecessor,
                    expected_profile=declared.catalog_profile,
                ),
                old_catalog,
            )
        with personal_storage_maintenance(self.home) as custody:
            updated = maintain_selected_core_under_maintenance(
                self.home, custody=custody, vault=self.vault
            )
        self.assertEqual(updated.applied_count, len(transformations))
        disposable_profile(self)
        current = self.select().binding
        later = self.later_message()
        self._close_selections()
        from branespace.data_layer.sqlserver.database.locks import _lock_key, _lock_state
        from branespace.data_layer.sqlserver.runtime import archive, personal
        from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork
        from branespace.kernel.ports.substrate.transactions import TransactionAdmissionBusy

        migration, restore = migrations.run_forward_migrations, archive._restore
        open_personal = personal.open_connection
        workspace_connections = []

        def open_workspace(destination, **kwargs):
            if destination.database != self.operator.database:
                self.assertTrue(kwargs.get("maintenance"))
                self.assertTrue(kwargs.get("namespace_required", True))
            return open_personal(destination, **kwargs)

        def migrate_workspace(connection, **kwargs):
            self.assertNotEqual(connection.destination.database, self.operator.database)
            self.assertEqual(
                _lock_state(
                    connection, _lock_key(connection.destination.namespace, "initialization")
                )["mode"],
                "Exclusive",
            )
            # Original Core exclusion remains active while workspace DDL runs.
            with (
                open_connection(self.operator) as ordinary,
                self.assertRaises(TransactionAdmissionBusy),
                SQLServerUnitOfWork(ordinary).transaction(defer_unstarted=True),
            ):
                self.fail("Original Core writer entered during workspace transformation")
            workspace_connections.append(connection)
            return migration(connection, **kwargs)

        def restore_workspace(connection, database, *args):
            if workspace_connections and database == workspace_connections[0].destination.database:
                import pyodbc

                with self.assertRaises(pyodbc.ProgrammingError):
                    workspace_connections[0].cursor()
            return restore(connection, database, *args)

        with (
            patch.object(migrations, "run_forward_migrations", migrate_workspace),
            patch.object(archive, "_restore", restore_workspace),
            patch.object(personal, "open_connection", open_workspace),
        ):
            prepared = self.prepare()
        self.assertEqual(len(workspace_connections), 1)
        self.assertTrue(prepared.intent.recovery.requires_preparation)
        self.assertTrue(prepared.intent.recovery.prepared)
        self.assertNotEqual(
            prepared.intent.recovery.prepared_fingerprint_digest, backup.fingerprint.digest
        )
        finished = self.apply(prepared)
        self.assertEqual(finished.phase, "settled")
        selected = self.select()
        self.assertEqual(selected.binding, current)
        with (
            selected.conversation_storage().session(readonly=True) as session,
            session.read_snapshot(),
        ):
            self.assertEqual(session.history.current(), finished.admission)
            self.assertEqual(session.record_fields.require_prepared(request), receipt)
            actual = session.record_fields.for_private_scope(principal).read(
                request=request, record_type_id=declaration.record_type_id, version=key.key
            )
            self.assertEqual(dict(actual), document)
            self.assertIsNotNone(session.branes.get_brane(self.message.message_id))
            self.assertIsNone(session.branes.get_brane(later.message_id))
        with open_connection(self.operator) as connection:
            self.assertEqual(
                SQLServerNativeRecordFieldTests._preparation_history(connection), before
            )
            restored = catalog.require_catalog(connection)
            programs = [item for item in restored["programs"] if item["name"].startswith("dr_")]
            self.assertTrue(all("XACT_ABORT ON" in item["definition"] for item in programs))
            record_recovery.archive_record_catalog(
                restored, restored, runtime_user=self.runtime.user
            )
        publish_native_record(selected.conversation_storage(), request, target, {"label": "Fresh"})
        self._close_selections()
        self.assertEqual(self.reconcile(prepared), finished)
