"""Native typed field DML before SQL Server preparation/recovery admission is wired."""

import unittest
from dataclasses import replace
from uuid import uuid4

from branespace.kernel.domain.domain_records.storage import (
    RecordFieldsIntegrityError,
    RecordVersion,
)
from branespace.kernel.domain.governance.identity import PrincipalScope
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
        from branespace.data_layer.domain_record_fields.layout import compile_record_layout
        from branespace.data_layer.domain_record_fields.preparation import object_facts
        from branespace.data_layer.domain_record_fields.rows import content_identity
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
        provider = SQLServerConversationProofProvider(fixture.owner, fixture.identity.store_id)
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
        import pyodbc

        from branespace.app.services.governance.identity.local import (
            initialize_local_identity_in_session,
        )
        from branespace.data_layer.domain_record_fields.layout import compile_record_layout
        from branespace.data_layer.domain_record_fields.rows import content_identity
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
        provider = SQLServerConversationProofProvider(fixture.runtime, fixture.identity.store_id)
        with provider.session() as session:
            with session.read_snapshot():
                require_runtime_privileges(session._connection, fixture.runtime)
                self.assertEqual(session.record_fields.require_prepared(request), receipt)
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
            for statement in (
                "UPDATE plugin_record_field_layouts SET catalog_digest=catalog_digest",
                "CREATE TABLE [__core__].[unadmitted_runtime_table] (id int)",
            ):
                with (
                    self.subTest(statement=statement),
                    self.assertRaises(pyodbc.Error),
                    session.transaction(),
                ):
                    execute(session._connection, statement)
            with session.read_snapshot():
                self.assertEqual(session.record_fields.require_prepared(request), receipt)
