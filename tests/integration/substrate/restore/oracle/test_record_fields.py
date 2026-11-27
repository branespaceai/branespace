"""Real Oracle record fields through admitted maintenance and selected storage."""

from contextlib import contextmanager
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from branespace.kernel.domain.domain_records.storage import RecordFieldsIntegrityError
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.unit.extensions.test_native_record_fields import (
    PLUGIN,
    record_declaration,
    sample_document,
)


class OracleNativeRecordFieldFixture(OracleRestoreFixture):
    def setUp(self):
        super().setUp()
        from branespace.app.services.governance.identity.local import (
            initialize_local_identity_in_session,
        )
        from branespace.data_layer.common.domain_record_fields.layout import compile_record_layout
        from branespace.kernel.domain.governance.identity import PrincipalScope

        self.layout = compile_record_layout(PLUGIN, record_declaration(reference=True))
        self.target = compile_record_layout(PLUGIN, record_declaration("target"))
        layouts = (self.layout, self.target)
        self.prepare_layouts(layouts)
        self.storage = self.provider()
        with self.storage.session() as session, session.transaction() as scope:
            identity = initialize_local_identity_in_session(session, scope=scope)
            self.principal = PrincipalScope(identity.principal_id, identity.private_space_id)

    def prepare_layouts(self, layouts):
        from branespace.data_layer.oracle.extensions.record_schema import schema_plan
        from branespace.kernel.domain.domain_records.storage import RecordSchemaRequest

        self.request = RecordSchemaRequest(
            PLUGIN,
            "1.0.0",
            "sha256:" + "a" * 64,
            None,
            tuple(layout.declaration for layout in layouts),
        )
        self.namespace.drain()
        with self.namespace.maintenance() as custody:
            self.receipt = custody.prepare_record_schema(self.request)
        self.objects = tuple(obj for group in schema_plan(self.request).objects for obj in group)

    def publish(self, document, *, layout=None, principal=None, fail_child=False):
        from oracledb import DatabaseError

        from branespace.data_layer.common.domain_record_fields.rows import (
            content_identity,
            decompose_record,
        )
        from branespace.data_layer.oracle.extensions import domain_records as native
        from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
        from branespace.kernel.domain.domain_records.storage import RecordVersion
        from branespace.kernel.services.branes.resource_ownership import record_resource_ownership
        from branespace.kernel.services.branes.service import BraneRegistryService

        layout, principal = layout or self.layout, principal or self.principal
        with self.storage.session() as session, session.transaction() as scope:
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
                    {"record_schema_id": layout.declaration.record_schema_id, "value": document}
                ),
            )
            event = session.events.append(
                event_type=layout.declaration.created_event_type,
                actor_id=principal.principal_id,
                source="fixture.native",
                payload={"record_id": record.id},
            )
            key = RecordVersion(
                record.id, 1, version.id, content_identity(layout, document), event.id
            )
            store = session.record_fields.for_private_scope(principal)
            kwargs = dict(
                request=self.request,
                record_type_id=layout.declaration.record_type_id,
                version=key,
                document=document,
                scope=scope,
            )
            try:
                if fail_child:
                    original = decompose_record(layout, document)
                    corrupt = replace(
                        original,
                        rows=(*original.rows[:-1], replace(original.rows[-1], values=("x" * 90,))),
                    )
                    with patch.object(native, "decompose_record", return_value=corrupt):
                        store.publish(**kwargs)
                else:
                    store.publish(**kwargs)
            except DatabaseError:
                self.native_integrity_failure = True
                raise
        return key

    @contextmanager
    def native_failure(self):
        from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError

        self.native_integrity_failure = False
        with self.assertRaises(ConversationStorageError):
            yield
        self.assertTrue(self.native_integrity_failure)

    def read(self, version, *, layout=None):
        from branespace.data_layer.oracle.substrate.content import OracleStructuredContentStore

        with (
            self.storage.session(readonly=True) as session,
            session.read_snapshot(),
            patch.object(
                OracleStructuredContentStore,
                "read",
                side_effect=AssertionError("document fallback"),
            ),
        ):
            return session.record_fields.for_private_scope(self.principal).read(
                request=self.request,
                record_type_id=(layout or self.layout).declaration.record_type_id,
                version=version.key,
            )


class OracleNativeRecordFieldTests(OracleNativeRecordFieldFixture):
    def test_exact_historical_child_foreign_key_and_selected_resolution(self):
        from branespace.data_layer.common.domain_record_fields.layout import compile_record_layout
        from tests.unit.extensions.test_historical_record_references import report_declaration

        self.layout = compile_record_layout(PLUGIN, report_declaration())
        self.prepare_layouts((self.layout, self.target))
        target = self.publish({"label": "Target"}, layout=self.target)
        document = {"label": "Report", "captures": [{"record_id": target.record_id, "revision": 1}]}
        report = self.publish(document)
        self.assertEqual(dict(self.read(report)), document)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                session.record_fields.for_private_scope(self.principal).resolve_version(
                    request=self.request,
                    record_type_id=self.target.declaration.record_type_id,
                    record_id=target.record_id,
                    revision=1,
                ),
                target,
            )
        with self.native_failure():
            self.publish(document | {"captures": [{"record_id": target.record_id, "revision": 2}]})

    def test_native_values_preserve_empty_null_unicode_order_and_exact_numbers(self):
        for document in (
            sample_document(),
            {"label": "Empty", "text": "", "detail": {}, "tags": []},
            {"label": "Absent"},
        ):
            version = self.publish(document)
            self.assertEqual(dict(self.read(version)), document)

    def test_foreign_keys_reject_missing_wrong_type_and_foreign_owner(self):
        from types import SimpleNamespace

        from tests.integration.substrate.persistence.test_conversation_storage import (
            ConversationStorageContract,
        )

        target = self.publish({"label": "Correct"}, layout=self.target)
        wrong = self.publish({"label": "Wrong type"})
        linked = self.publish({"label": "Linked", "target": target.record_id})
        self.assertEqual(self.read(linked)["target"], target.record_id)
        foreign = ConversationStorageContract.provision_scope(
            SimpleNamespace(provider=self.storage)
        )
        other = self.publish({"label": "Foreign"}, layout=self.target, principal=foreign)
        for record_id in (str(uuid4()), wrong.record_id, other.record_id):
            with self.native_failure():
                self.publish({"label": "Invalid", "target": record_id})
        with self.assertRaises(RecordFieldsIntegrityError):
            self.read(other, layout=self.target)

    def test_child_failure_rolls_back_graph_encoding_and_native_rows(self):
        from branespace.data_layer.oracle.database.statements import row
        from branespace.data_layer.oracle.extensions.record_schema import identifier

        with self.storage.session(readonly=True) as session, session.read_snapshot():
            before = len(session.events.list_events())
        with self.native_failure():
            self.publish({"label": "Rollback", "tags": ["ok"]}, fail_child=True)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(len(session.events.list_events()), before)
            for table in self.layout.tables:
                self.assertEqual(
                    row(session._connection, f"SELECT COUNT(*) AS n FROM {identifier(table.name)}")[
                        "n"
                    ],
                    0,
                )

    def test_missing_child_refuses_even_with_retained_encoding(self):
        from branespace.data_layer.oracle.database.connection import open_connection
        from branespace.data_layer.oracle.database.statements import execute
        from branespace.data_layer.oracle.extensions.record_schema import identifier

        version = self.publish({"label": "Child", "tags": ["a", "b"]})
        array = next(field.child for field in self.layout.root.fields if field.name == "tags")
        items = array.fields[0].child.name
        with open_connection(self.operator) as connection:
            execute(connection, f"ALTER TRIGGER {identifier(items + '_g')} DISABLE")
            execute(
                connection,
                f"DELETE FROM {identifier(items)} WHERE version_id=:1 AND i0=1",
                (version.version_id,),
            )
            connection.commit()
            execute(connection, f"ALTER TRIGGER {identifier(items + '_g')} ENABLE")
        with self.assertRaises(RecordFieldsIntegrityError):
            self.read(version)

    def test_catalog_reconciles_exact_objects_and_refuses_changed_constraint(self):
        from branespace.data_layer.oracle.database.connection import open_connection
        from branespace.data_layer.oracle.database.statements import execute
        from branespace.data_layer.oracle.extensions.record_recovery import (
            inspect_grants,
            inspect_object,
        )
        from branespace.data_layer.oracle.extensions.record_schema import identifier
        from branespace.kernel.domain.domain_records.storage import RecordSchemaUnavailable

        with open_connection(self.operator) as connection:
            for obj in self.objects:
                with self.subTest(kind=obj.kind, name=obj.name):
                    self.assertTrue(inspect_object(connection, obj))
                    if obj.kind == "table":
                        self.assertTrue(inspect_grants(connection, obj.name, self.runtime.user))
            table = next(obj for obj in self.objects if obj.name == self.layout.root.name.upper())
            execute(
                connection,
                f"ALTER TABLE {identifier(table.name)} ADD CONSTRAINT fixture_extra CHECK (revision<9)",
            )
            with self.assertRaises(RecordSchemaUnavailable):
                inspect_object(connection, table)

    def test_text_constraints_preserve_empty_constants_and_full_unicode_lengths(self):
        from branespace.data_layer.common.domain_record_fields.layout import compile_record_layout

        base = record_declaration("constants")
        schema = dict(base.record_schema)
        schema["properties"] = dict(schema["properties"]) | {
            "empty": {"type": "string", "const": ""},
            "choice": {"type": "string", "enum": ["", "x\x00😀", "x'); DROP TABLE branes; --"]},
            "long": {"type": "string", "maxLength": 5000},
        }
        schema["required"] = ["label", "empty", "choice"]
        layout = compile_record_layout(PLUGIN, replace(base, record_schema=schema))
        self.storage.close()
        self.prepare_layouts((layout,))
        self.storage = self.provider()
        for choice in schema["properties"]["choice"]["enum"]:
            document = {
                "label": "Constants",
                "empty": "",
                "choice": choice,
                "text": "😀" * 8,
                "long": "😀ž" * 2200,
            }
            version = self.publish(document, layout=layout)
            self.assertEqual(dict(self.read(version, layout=layout)), document)
