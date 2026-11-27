"""Real MySQL record fields through admitted maintenance and selected storage."""

from contextlib import contextmanager
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from branespace.kernel.domain.domain_records.storage import RecordFieldsIntegrityError
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.unit.extensions.test_native_record_fields import (
    PLUGIN,
    record_declaration,
    sample_document,
)


class MySQLNativeRecordFieldFixture(MySQLRestoreFixture):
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
        from branespace.data_layer.mysql.extensions.record_schema import schema_plan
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
        from pymysql import MySQLError as DatabaseError

        from branespace.data_layer.common.domain_record_fields.rows import (
            content_identity,
            decompose_record,
        )
        from branespace.data_layer.mysql.extensions import domain_records as native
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
        from branespace.data_layer.mysql.substrate.content import MySQLStructuredContentStore

        with (
            self.storage.session(readonly=True) as session,
            session.read_snapshot(),
            patch.object(
                MySQLStructuredContentStore,
                "read",
                side_effect=AssertionError("document fallback"),
            ),
        ):
            return session.record_fields.for_private_scope(self.principal).read(
                request=self.request,
                record_type_id=(layout or self.layout).declaration.record_type_id,
                version=version.key,
            )


class MySQLNativeRecordFieldTests(MySQLNativeRecordFieldFixture):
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
        from branespace.data_layer.mysql.database.statements import row
        from branespace.data_layer.mysql.extensions.record_schema import identifier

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

    def test_catalog_and_exact_runtime_grants_are_verified(self):
        from branespace.data_layer.mysql.database.connection import open_connection
        from branespace.data_layer.mysql.database.statements import execute, rows
        from branespace.data_layer.mysql.extensions.record_recovery import (
            inspect_grants,
            inspect_object,
        )
        from branespace.data_layer.mysql.extensions.record_schema import identifier
        from branespace.kernel.domain.domain_records.storage import RecordSchemaUnavailable

        for destination in (self.operator, self.runtime):
            with open_connection(destination) as connection:
                triggers = rows(connection, "CALL core_trigger_inventory()")
                for obj in self.objects:
                    with self.subTest(kind=obj.kind, name=obj.name):
                        self.assertTrue(inspect_object(connection, obj, triggers=triggers))
                        if obj.kind == "table" and destination is self.runtime:
                            self.assertTrue(
                                inspect_grants(
                                    connection,
                                    obj.name,
                                    self.runtime.user + "@" + self.runtime.account_host,
                                )
                            )
        with open_connection(self.operator) as connection:
            with self.assertRaises(RecordSchemaUnavailable):
                inspect_grants(
                    connection,
                    self.layout.root.name,
                    self.runtime.user + "@" + self.runtime.account_host,
                )
            table = next(obj for obj in self.objects if obj.name == self.layout.root.name)
            execute(
                connection,
                f"ALTER TABLE {identifier(table.name)} ADD CONSTRAINT fixture_extra CHECK (revision<9)",
            )
            with self.assertRaises(RecordSchemaUnavailable):
                inspect_object(connection, table)

    def test_changed_trigger_and_excess_runtime_grants_refuse(self):
        from branespace.data_layer.mysql.database.connection import open_connection
        from branespace.data_layer.mysql.database.statements import execute
        from branespace.data_layer.mysql.extensions.record_recovery import (
            inspect_grants,
            inspect_object,
        )
        from branespace.data_layer.mysql.extensions.record_schema import identifier
        from branespace.data_layer.mysql.runtime.privileges import _account
        from branespace.kernel.domain.domain_records.storage import RecordSchemaUnavailable

        guard = next(obj for obj in self.objects if obj.name == self.layout.root.name + "_ins")
        with open_connection(self.operator) as connection:
            execute(connection, f"DROP TRIGGER {identifier(guard.name)}")
            self.assertFalse(inspect_object(connection, guard))
            execute(
                connection, guard.sql.replace("Native record shape differs", "Changed record shape")
            )
            with self.assertRaises(RecordSchemaUnavailable):
                inspect_object(connection, guard)
            execute(
                connection,
                f"GRANT UPDATE ON {identifier(self.layout.root.name)} TO {_account(self.runtime)}",
            )
        with (
            open_connection(self.runtime) as connection,
            self.assertRaises(RecordSchemaUnavailable),
        ):
            inspect_grants(
                connection,
                self.layout.root.name,
                self.runtime.user + "@" + self.runtime.account_host,
            )

    def test_missing_child_refuses_even_with_retained_encoding(self):
        from branespace.data_layer.mysql.database.connection import open_connection
        from branespace.data_layer.mysql.database.statements import execute
        from branespace.data_layer.mysql.extensions.record_schema import identifier

        version = self.publish({"label": "Child", "tags": ["a", "b"]})
        array = next(field.child for field in self.layout.root.fields if field.name == "tags")
        items = array.fields[0].child.name
        guard = next(obj for obj in self.objects if obj.name == items + "_del")
        with open_connection(self.operator) as connection:
            execute(connection, f"DROP TRIGGER {identifier(guard.name)}")
            execute(
                connection,
                f"DELETE FROM {identifier(items)} WHERE version_id=%s AND i0=1",
                (version.version_id,),
            )
            execute(connection, guard.sql)
        with self.assertRaises(RecordFieldsIntegrityError):
            self.read(version)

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

    def test_native_writes_update_committed_and_nonrollback_mutation_observations(self):
        from branespace.data_layer.mysql.database.statements import row
        from branespace.data_layer.mysql.extensions.domain_records import MySQLRecordFields

        original = MySQLRecordFields.publish
        observed = []

        def capture(store, version, document):
            query = (
                "SELECT revision,COALESCE(@branespace_mutation_count,0) AS activity "
                "FROM mysql_storage_changes WHERE singleton=1"
            )
            before = row(store.connection, query)
            original(store, version, document)
            after = row(store.connection, query)
            self.assertGreater(after["revision"], before["revision"])
            self.assertEqual(
                after["revision"] - before["revision"], after["activity"] - before["activity"]
            )
            observed.append(after)

        with patch.object(MySQLRecordFields, "publish", capture):
            version = self.publish(sample_document())
        self.assertEqual(len(observed), 1)
        self.assertEqual(dict(self.read(version)), sample_document())

    def test_native_guard_missing_or_altered_cannot_prove_cache_validity(self):
        from branespace.data_layer.mysql.database.change_tracking import _GUARD_BODY
        from branespace.data_layer.mysql.database.connection import open_connection
        from branespace.data_layer.mysql.database.statements import execute
        from branespace.data_layer.mysql.extensions.record_schema import identifier

        guard = next(obj for obj in self.objects if obj.name == self.layout.root.name + "_ins")
        clock = _GUARD_BODY.removeprefix("BEGIN ").removesuffix(" END")
        # The clock remains verbatim in the SQL but no longer executes.
        altered = guard.sql.replace(clock, "/* " + clock + " */ SET @ignored_mutation=1;")
        with open_connection(self.operator) as operator, self.storage.session() as session:
            for replacement in (None, altered):
                with self.subTest(replacement="missing" if replacement is None else "altered"):
                    before = session.relevance_queries.capture_availability_revision()
                    with session.transaction():
                        self.assertTrue(
                            session.relevance_queries.availability_revision_matches(before)
                        )
                    execute(operator, f"DROP TRIGGER {identifier(guard.name)}")
                    try:
                        if replacement is not None:
                            execute(operator, replacement)
                        after = session.relevance_queries.capture_availability_revision()
                        with session.transaction():
                            self.assertFalse(
                                session.relevance_queries.availability_revision_matches(before)
                            )
                            self.assertFalse(
                                session.relevance_queries.availability_revision_matches(after)
                            )
                    finally:
                        execute(operator, f"DROP TRIGGER IF EXISTS {identifier(guard.name)}")
                        execute(operator, guard.sql)
            restored = session.relevance_queries.capture_availability_revision()
            with session.transaction():
                self.assertTrue(session.relevance_queries.availability_revision_matches(restored))
