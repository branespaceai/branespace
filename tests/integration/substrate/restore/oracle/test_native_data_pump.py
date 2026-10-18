"""Current-source Oracle recovery through Data Pump; no qualification profile repin."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.substrate.namespace import NamespaceAdmissionError
from tests.integration.substrate.restore.oracle import test_core_storage as existing
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.oracle.test_record_lifecycle import disposable_profile


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_ORACLE_PUMP_DIRECTORY"),
    "requires a disposable Data Pump directory",
)
class OracleNativeDataPumpTests(OracleRestoreFixture):
    def setUp(self):
        super().setUp()
        disposable_profile(self)

    def prepare(self):
        history = self.enroll()
        namespace = self.bound_namespace(history)
        return history, namespace, namespace.drain()

    def test_exact_archive_custody_and_once_only_replacement(self):
        existing.OracleNativeRecoveryTests.test_corrupt_archive_fails_before_replacement_and_correct_archive_is_held_once(
            self
        )

    def test_restoration_history_and_no_replay(self):
        existing.OracleNativeRecoveryTests.test_replacement_publishes_new_history_and_never_replays_newer_work(
            self
        )

    def test_entered_unknown_replacement_stays_closed(self):
        existing.OracleNativeRecoveryTests.test_unknown_native_replacement_cannot_retry_or_reopen(
            self
        )

    def capture(self, history, namespace, departed):
        from branespace.data_layer.oracle.runtime.archive import export_core

        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "core.archive"
        with (
            namespace.capture(expected_history=history, departed=departed) as lease,
            lease.snapshot(timeout=300) as snapshot,
        ):
            return path, export_core(snapshot, path)

    def test_completed_replacement_is_inspected_without_replay(self):
        from branespace.data_layer.oracle.runtime import archive

        history, namespace, departed = self.prepare()
        path, backup = self.capture(history, namespace, departed)
        from branespace.data_layer.oracle.runtime.restoration import OracleRestoreLease

        uncertain = []

        def lose(lease, fingerprint, **options):
            uncertain.append(fingerprint)
            raise TimeoutError("synthetic lost acknowledgement after database replacement")

        with (
            namespace.restoration(expected_history=history, departed=departed) as lease,
            archive.prepare_replacement(
                lease,
                archive_path=path,
                expected_archive_digest=backup.archive_digest,
                expected_fingerprint=backup.fingerprint,
            ) as prepared,
            patch.object(OracleRestoreLease, "confirm_replacement", lose),
            self.assertRaises(archive.NativeRestoreOutcomeUnknown),
        ):
            prepared.replace()
        self.assertEqual(len(uncertain), 1)
        with (
            namespace.restoration(
                expected_history=history, departed=departed, recovery=True
            ) as lease,
            patch.object(
                archive._Pump, "run", side_effect=AssertionError("inspection repeated replacement")
            ),
        ):
            self.assertEqual(
                lease.confirm_replacement(backup.fingerprint, timeout=300), backup.fingerprint
            )
        self.assertEqual(namespace.inspect()[1], "draining")
        with self.assertRaises(NamespaceAdmissionError):
            namespace.start_service()

    def test_failed_export_cleans_only_its_readonly_job_and_preserves_source(self):
        from branespace.data_layer.oracle.database.statements import row
        from branespace.data_layer.oracle.runtime import archive

        history, namespace, departed = self.prepare()
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "failed.archive"
        with (
            namespace.capture(expected_history=history, departed=departed) as lease,
            lease.snapshot(timeout=300) as snapshot,
        ):
            before = snapshot.fingerprint()
            with (
                patch.object(
                    archive._Pump, "wait", side_effect=TimeoutError("synthetic export interruption")
                ),
                self.assertRaises((CoreStorageUnavailable, TimeoutError)),
            ):
                archive.export_core(snapshot, path)
            self.assertEqual(
                row(snapshot._connection, "SELECT COUNT(*) AS n FROM user_datapump_jobs"), {"n": 0}
            )
            self.assertEqual(snapshot.fingerprint(), before)
            pump = archive._pump_for(lease, snapshot._connection, snapshot._deadline)
            self.assertFalse(pump.exists(archive._job(before, "E").lower() + ".dmp"))
