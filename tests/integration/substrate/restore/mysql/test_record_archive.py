"""Disposable native-field recovery, with exact values, catalog and grants."""

import tempfile
from dataclasses import replace
from pathlib import Path

from tests.integration.substrate.restore.mysql.test_record_fields import (
    MySQLNativeRecordFieldFixture,
)
from tests.integration.substrate.restore.mysql.test_record_lifecycle import disposable_profile
from tests.unit.extensions.test_native_record_fields import sample_document


class MySQLRecordArchiveTests(MySQLNativeRecordFieldFixture):
    def test_backup_restore_preserves_native_fields_without_plugin_sources(self):
        from branespace.data_layer.mysql.database.connection import open_connection
        from branespace.data_layer.mysql.database.statements import execute
        from branespace.data_layer.mysql.extensions.record_schema import identifier
        from branespace.data_layer.mysql.runtime.archive import export_core, prepare_replacement
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        document = sample_document()
        document["label"] = "Archive"
        first = self.publish(document)
        empty = {"label": "Empty", "text": "", "detail": {}, "tags": []}
        second = self.publish(empty)
        disposable_profile(self)
        history = self.enroll()
        self.storage = self.provider(history)
        namespace = self.bound_namespace(history)
        departed = namespace.drain()
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        archive = directory / "mysql.archive"
        with (
            namespace.capture(expected_history=history, departed=departed) as lease,
            lease.snapshot() as snapshot,
        ):
            artifact = export_core(snapshot, archive)
        self.assertTrue(
            any(name.startswith("dr_") for name, _ in artifact.fingerprint.table_counts)
        )
        # No plugin manifest or source file is present anywhere in this fixture.
        guard = next(obj for obj in self.objects if obj.name == self.layout.root.name + "_upd")
        with open_connection(self.operator) as connection:
            execute(connection, f"DROP TRIGGER {identifier(guard.name)}")
            label = next(field.column for field in self.layout.root.fields if field.name == "label")
            execute(
                connection,
                f"UPDATE {identifier(self.layout.root.name)} SET {identifier(label)}='Changed' "
                "WHERE version_id=%s",
                (first.version_id,),
            )
            connection.commit()
            execute(connection, guard.sql)
        transition = replace(
            self.transition(history, departed),
            backup_digest=artifact.archive_digest,
            fingerprint_digest=artifact.fingerprint.digest,
            backup_event_id=artifact.fingerprint.event_id,
            backup_event_sequence=artifact.fingerprint.event_sequence,
        )
        with namespace.restoration(expected_history=history, departed=departed) as lease:
            with prepare_replacement(
                lease,
                archive_path=archive,
                expected_archive_digest=artifact.archive_digest,
                expected_fingerprint=artifact.fingerprint,
            ) as prepared:
                self.assertEqual(prepared.replace(), artifact.fingerprint)
            with lease.transaction() as (_session, scope):
                current = lease.publish_history(transition, scope=scope)
        namespace.finish_restoration(transition, current)
        with (
            self.assertRaisesRegex(CoreStorageUnavailable, "history differs"),
            self.storage.session(),
        ):
            pass
        self.storage = self.provider(current)
        self.assertEqual(dict(self.read(first)), document)
        self.assertEqual(dict(self.read(second)), empty)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            session.record_fields.require_prepared(self.request)

    def test_restore_removes_later_native_shapes_and_their_table_grants(self):
        from branespace.data_layer.mysql.database.connection import open_connection
        from branespace.data_layer.mysql.database.statements import rows
        from branespace.data_layer.mysql.extensions.record_schema import schema_plan
        from branespace.data_layer.mysql.runtime.archive import export_core, prepare_replacement
        from branespace.data_layer.mysql.runtime.privileges import require_runtime_privileges
        from branespace.kernel.domain.domain_records.storage import RecordSchemaRequest
        from tests.unit.extensions.test_native_record_fields import PLUGIN, record_declaration

        document = sample_document()
        version = self.publish(document)
        disposable_profile(self)
        history = self.enroll()
        self.storage = self.provider(history)
        namespace = self.bound_namespace(history)
        departed = namespace.drain()
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        archive = directory / "native-shapes.archive"
        with (
            namespace.capture(expected_history=history, departed=departed) as lease,
            lease.snapshot() as snapshot,
        ):
            artifact = export_core(snapshot, archive)
        later = RecordSchemaRequest(
            PLUGIN, "1.0.1", "sha256:" + "b" * 64, None, (record_declaration("later"),)
        )
        with namespace.maintenance() as custody:
            custody.prepare_record_schema(later)
        later_tables = {
            obj.name for group in schema_plan(later).objects for obj in group if obj.kind == "table"
        }
        departed = namespace.drain()
        transition = replace(
            self.transition(history, departed),
            backup_digest=artifact.archive_digest,
            fingerprint_digest=artifact.fingerprint.digest,
            backup_event_id=artifact.fingerprint.event_id,
            backup_event_sequence=artifact.fingerprint.event_sequence,
        )
        with namespace.restoration(expected_history=history, departed=departed) as lease:
            with prepare_replacement(
                lease,
                archive_path=archive,
                expected_archive_digest=artifact.archive_digest,
                expected_fingerprint=artifact.fingerprint,
            ) as prepared:
                self.assertEqual(prepared.replace(), artifact.fingerprint)
            with lease.transaction() as (_session, scope):
                current = lease.publish_history(transition, scope=scope)
        namespace.finish_restoration(transition, current)
        self.storage = self.provider(current)
        self.assertEqual(dict(self.read(version)), document)
        with open_connection(self.runtime) as connection:
            require_runtime_privileges(connection, self.runtime)
            grants = rows(connection, "SHOW GRANTS FOR CURRENT_USER")
            self.assertFalse(
                any(
                    name in value
                    for record in grants
                    for value in record.values()
                    for name in later_tables
                )
            )
        with open_connection(self.operator) as connection:
            names = {
                row["name"]
                for row in rows(
                    connection,
                    "SELECT TABLE_NAME AS name FROM information_schema.TABLES WHERE TABLE_SCHEMA=DATABASE()",
                )
            }
            self.assertFalse(names & later_tables)

    def test_archive_catalog_rejects_changed_or_unowned_native_coordinates(self):
        from copy import deepcopy

        from branespace.data_layer.mysql.database.catalog import read_catalog
        from branespace.data_layer.mysql.database.connection import (
            _SUBSTRATE_TABLES,
            open_connection,
        )
        from branespace.data_layer.mysql.extensions.record_recovery import validate_record_catalog
        from branespace.kernel.domain.domain_records.storage import RecordSchemaUnavailable

        with open_connection(self.operator) as connection:
            catalog = read_catalog(connection, runtime=self.runtime)
        runtime_account = self.runtime.user + "@" + self.runtime.account_host
        validate_record_catalog(catalog, _SUBSTRATE_TABLES, runtime_account=runtime_account)
        native = self.layout.root.name
        cases = []
        missing = deepcopy(catalog)
        missing["tables"] = tuple(
            item for item in missing["tables"] if item["table_name"] != native
        )
        cases.append(missing)
        duplicate = deepcopy(catalog)
        duplicate["tables"] = (
            *duplicate["tables"],
            next(item for item in duplicate["tables"] if item["table_name"] == native),
        )
        cases.append(duplicate)
        columns = deepcopy(catalog)
        next(item for item in columns["columns"] if item["table_name"] == native)["column_type"] = (
            "longtext"
        )
        cases.append(columns)
        foreign = deepcopy(catalog)
        foreign["foreign"] = tuple(
            item for item in foreign["foreign"] if item["table_name"] != native
        )
        cases.append(foreign)
        trigger = deepcopy(catalog)
        next(item for item in trigger["triggers"] if item["table_name"] == native)[
            "definition"
        ] += " SELECT 1"
        cases.append(trigger)
        owner = deepcopy(catalog)
        owner["record_fields"][0]["runtime_account"] = "foreign@%"
        cases.append(owner)
        for index, case in enumerate(cases):
            with self.subTest(case=index), self.assertRaises(RecordSchemaUnavailable):
                validate_record_catalog(case, _SUBSTRATE_TABLES, runtime_account=runtime_account)
