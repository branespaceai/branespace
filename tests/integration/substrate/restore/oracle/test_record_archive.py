"""Disposable native-field recovery, including Oracle's empty CLOB distinction."""

import tempfile
from dataclasses import replace
from pathlib import Path

from tests.integration.substrate.restore.oracle.test_record_fields import (
    OracleNativeRecordFieldFixture,
)
from tests.integration.substrate.restore.oracle.test_record_lifecycle import disposable_profile
from tests.unit.extensions.test_native_record_fields import sample_document


class OracleRecordArchiveTests(OracleNativeRecordFieldFixture):
    def test_backup_restore_preserves_native_fields_without_plugin_sources(self):
        from branespace.data_layer.oracle.database.connection import open_connection
        from branespace.data_layer.oracle.database.statements import execute
        from branespace.data_layer.oracle.extensions.record_schema import identifier
        from branespace.data_layer.oracle.runtime.archive import export_core, prepare_replacement
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        document = sample_document()
        document["label"] = "Archive"
        first = self.publish(document)
        empty = {"label": "Empty", "text": "", "detail": {}, "tags": []}
        second = self.publish(empty)
        disposable_profile(self)
        history = self.enroll()
        self.storage.close()
        self.storage = self.provider(history)
        namespace = self.bound_namespace(history)
        departed = namespace.drain()
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        archive = directory / "oracle.archive"
        with (
            namespace.capture(expected_history=history, departed=departed) as lease,
            lease.snapshot(timeout=300) as snapshot,
        ):
            artifact = export_core(snapshot, archive)
        self.assertTrue(
            any(name.startswith("DR_") for name, _ in artifact.fingerprint.table_counts)
        )
        # No plugin manifest or source file is present anywhere in this fixture.
        with open_connection(self.operator) as connection:
            execute(connection, f"ALTER TRIGGER {identifier(self.layout.root.name + '_g')} DISABLE")
            label = next(field.column for field in self.layout.root.fields if field.name == "label")
            execute(
                connection,
                f"UPDATE {identifier(self.layout.root.name)} SET {identifier(label)}=TO_CLOB('Changed') "
                "WHERE version_id=:1",
                (first.version_id,),
            )
            connection.commit()
            execute(connection, f"ALTER TRIGGER {identifier(self.layout.root.name + '_g')} ENABLE")
        transition = replace(
            self.transition(history, departed),
            backup_digest=artifact.archive_digest,
            fingerprint_digest=artifact.fingerprint.digest,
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
