"""Bounded Oracle native archive validation and non-replaying job observation."""

import hashlib
import importlib.util
import io
import time
import traceback
import unittest
import zipfile
from contextlib import contextmanager, nullcontext
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable


@unittest.skipUnless(importlib.util.find_spec("oracledb"), "requires the optional Oracle driver")
class OracleNativeArchiveTests(unittest.TestCase):
    def setUp(self):
        from branespace.data_layer.oracle.runtime import archive

        self.archive = archive

    def pump(self):
        return self.archive._Pump(
            MagicMock(), "TEST_DIRECTORY", "TEST_OWNER", Mock(), time.monotonic() + 5
        )

    def test_terminal_success_does_not_erase_earlier_job_errors(self):
        pump = self.pump()
        pump.status = Mock(side_effect=[("EXECUTING", 1), ("COMPLETED", 0)])
        with self.assertRaisesRegex(CoreStorageUnavailable, "without errors"):
            pump.wait(1, "JOB", "IMPORT")

    def test_nonterminal_or_incomplete_status_is_never_success(self):
        for state, errors in (
            ("STOPPED", 0),
            ("NOT RUNNING", 0),
            ("UNKNOWN", 0),
            ("COMPLETED", None),
            ("COMPLETED", -1),
        ):
            with self.subTest(state=state, errors=errors):
                pump = self.pump()
                pump.status = Mock(return_value=(state, errors))
                with self.assertRaises(CoreStorageUnavailable):
                    pump.wait(1, "JOB", "IMPORT")

    def test_dispatch_failure_does_not_restart_job(self):
        pump = self.pump()
        cursor = pump.connection.cursor.return_value.__enter__.return_value
        cursor.execute.return_value.fetchone.return_value = None
        cursor.callfunc.return_value = 123
        cursor.callproc.side_effect = lambda name, args: (
            (_ for _ in ()).throw(TimeoutError("lost acknowledgement"))
            if name == "DBMS_DATAPUMP.START_JOB"
            else None
        )
        with self.assertRaises(TimeoutError):
            pump.run("IMPORT", "JOB", "archive.dmp")
        starts = [
            call
            for call in cursor.callproc.call_args_list
            if call.args[0] == "DBMS_DATAPUMP.START_JOB"
        ]
        self.assertEqual(len(starts), 1)

    def test_inspection_attaches_without_starting_or_resuming(self):
        pump = self.pump()
        cursor = pump.connection.cursor.return_value.__enter__.return_value
        cursor.execute.return_value.fetchone.return_value = ("IMPORT", "SCHEMA")
        cursor.callfunc.return_value = 123
        pump.wait, pump.finish = Mock(), Mock()
        pump.inspect("JOB", "IMPORT")
        cursor.callfunc.assert_called_once_with("DBMS_DATAPUMP.ATTACH", int, ["JOB"])
        cursor.callproc.assert_not_called()
        pump.wait.assert_called_once_with(123, "JOB", "IMPORT")

    def test_only_readonly_jobs_are_eligible_for_failure_cleanup(self):
        for operation, verify, expected in (
            ("EXPORT", False, {"JOB": "EXPORT"}),
            ("IMPORT", True, {"JOB": "IMPORT"}),
            ("IMPORT", False, {}),
        ):
            with self.subTest(operation=operation, verify=verify):
                pump = self.pump()
                cursor = pump.connection.cursor.return_value.__enter__.return_value
                cursor.execute.return_value.fetchone.return_value = None
                cursor.callfunc.return_value = 123
                cursor.callproc.side_effect = lambda name, args: (
                    (_ for _ in ()).throw(TimeoutError("lost acknowledgement"))
                    if name == "DBMS_DATAPUMP.START_JOB"
                    else None
                )
                with self.assertRaises(TimeoutError):
                    pump.run(operation, "JOB", "archive.dmp", verify=verify)
                self.assertEqual(pump.cleanup_jobs, expected)

    def test_directory_is_scoped_to_operator_and_excludes_runtime(self):
        operator = SimpleNamespace(namespace="TEST_OWNER", backup_directory="TEST_DIRECTORY")
        for owner_access, runtime_access in (({"READ"}, set()), ({"READ", "WRITE"}, {"READ"})):
            with (
                patch.object(
                    self.archive,
                    "row",
                    return_value={"principal": "TEST_OWNER", "namespace": "TEST_OWNER"},
                ),
                patch.object(
                    self.archive, "_directory_access", side_effect=[owner_access, runtime_access]
                ),
                patch.object(self.archive, "_native_connection", return_value=nullcontext(Mock())),
                self.assertRaises(CoreStorageUnavailable),
            ):
                self.archive._require_directory(Mock(), operator, Mock())

    def test_optional_directory_coordinate_roundtrips_but_is_not_a_path_or_sql(self):
        from dataclasses import replace

        from branespace.data_layer.oracle.database.destination import OracleCoreDestination

        target = OracleCoreDestination(
            host="localhost",
            port=1521,
            service_name="FREEPDB1",
            namespace="TEST_OWNER",
            runtime_user="TEST_RUNTIME",
            operator_user="TEST_OWNER",
            runtime_secret_ref="env:BRANE_RUNTIME",
            operator_secret_ref="env:BRANE_OPERATOR",
        )
        self.assertEqual(target.backup_directory, "")
        configured = replace(target, backup_directory="BRANE_BACKUPS")
        self.assertEqual(OracleCoreDestination.from_bytes(configured.to_bytes()), configured)
        for invalid in ("/tmp", "backup; DROP", "lowercase", "X" * 31, None):
            with self.subTest(value=invalid), self.assertRaises(CoreStorageUnavailable):
                replace(target, backup_directory=invalid)

    def test_raw_driver_message_does_not_escape_connection_boundary(self):
        error = self.archive.oracledb.DatabaseError(
            SimpleNamespace(code=942, message="private SQL")
        )
        with (
            patch.object(self.archive, "open_connection", return_value=nullcontext(Mock())),
            self.assertRaisesRegex(CoreStorageUnavailable, "native code 942") as caught,
            self.archive._native_connection(Mock()),
        ):
            raise error
        self.assertNotIn("private SQL", str(caught.exception))

    def test_identity_counters_require_complete_unique_bounded_integer_coordinates(self):
        declaration = {
            "table_name": "HISTORY",
            "column_name": "REVISION",
            "min_value": 1,
            "max_value": 1000,
        }
        metadata = {
            "catalog": {"identities": [declaration]},
            "sequences": [{"table_name": "HISTORY", "column_name": "REVISION", "last_number": 21}],
        }
        self.assertEqual(self.archive._sequence_counters(metadata), {("HISTORY", "REVISION"): 21})
        for value in (True, 0, 1001, "21; SQL", None):
            with self.subTest(value=value), self.assertRaises(CoreStorageUnavailable):
                self.archive._sequence_counters(
                    {**metadata, "sequences": [{**metadata["sequences"][0], "last_number": value}]}
                )
        for states in (
            [],
            metadata["sequences"] * 2,
            [{**metadata["sequences"][0], "table_name": "UNRELATED"}],
        ):
            with self.assertRaises(CoreStorageUnavailable):
                self.archive._sequence_counters({**metadata, "sequences": states})

    def test_unknown_replacement_keeps_safe_native_code_without_raw_driver_text_or_retry(self):
        native_error = self.archive.oracledb.DatabaseError(
            SimpleNamespace(code=942, message="private SQL and confidential record")
        )
        lease, pump = MagicMock(), Mock()
        pump.owner = "OWNER"
        lease.confirm_replacement.side_effect = native_error
        prepared = self.archive.PreparedNativeReplacement(
            lease,
            io.BytesIO(),
            Mock(),
            {"identities": []},
            {"tables": [], "views": []},
            {"catalog": {"identities": []}, "sequences": [], "namespace": "OWNER"},
            time.monotonic() + 5,
        )
        with (
            patch.object(self.archive, "_job", return_value="JOB"),
            patch.object(self.archive, "rows", return_value=[]),
            patch.object(self.archive, "sequence_states", return_value=[]),
            patch.object(self.archive, "_native_connection", return_value=nullcontext(Mock())),
            patch.object(self.archive, "_pump_for", return_value=pump),
            self.assertRaises(self.archive.NativeRestoreOutcomeUnknown) as caught,
        ):
            prepared.replace()
        rendered = "".join(traceback.format_exception(caught.exception))
        self.assertIs(type(caught.exception.__cause__), CoreStorageUnavailable)
        self.assertIn("native code 942", rendered)
        self.assertIn("stage fingerprint", rendered)
        self.assertNotIn("private SQL", rendered)
        self.assertNotIn("confidential record", rendered)
        self.assertIs(lease._unknown, True)
        with self.assertRaises(CoreStorageUnavailable):
            prepared.replace()
        pump.run.assert_called_once_with("IMPORT", "JOB", "job.dmp", source_schema=None)

    def test_post_ddl_snapshot_restart_preserves_deadline_and_nonreplay(self):
        for code, timeout, repeated, succeeds, expected_reads in (
            (1466, 30, False, True, 2),
            (1466, 5, False, False, 1),
            (942, 30, False, False, 1),
            (1466, 30, True, False, 2),
        ):
            with self.subTest(code=code, timeout=timeout, repeated=repeated):
                self.check_readback_restart(code, timeout, repeated, succeeds, expected_reads)

    def check_readback_restart(self, code, timeout, repeated, succeeds, expected_reads):
        from branespace.data_layer.oracle.runtime import restoration

        clock, opened, closed = [0], [], []
        expected = SimpleNamespace(history=Mock())
        error = self.archive.oracledb.DatabaseError(SimpleNamespace(code=code))

        @contextmanager
        def snapshot(*args, **kwargs):
            self.assertEqual(len(opened), len(closed))
            opened.append(1)

            def read():
                # A real full fingerprint can reach a changed table
                # only after its first read has taken over five seconds.
                clock[0] = 5 + len(opened)
                if len(opened) == 1 or repeated:
                    raise error
                return expected

            try:
                yield SimpleNamespace(fingerprint=read)
            finally:
                closed.append(1)

        with (
            patch.object(self.archive, "inspect_native_replacement") as inspect,
            patch.object(self.archive._Pump, "run", side_effect=AssertionError("replay")),
            patch.object(restoration, "native_snapshot", side_effect=snapshot),
            patch.object(restoration.time, "monotonic", side_effect=lambda: clock[0]),
            patch.object(restoration.time, "sleep"),
        ):
            lease = Mock()
            if succeeds:
                self.assertIs(
                    restoration._inspect_replacement(lease, expected, None, timeout),
                    expected,
                )
            else:
                with self.assertRaises(self.archive.oracledb.DatabaseError):
                    restoration._inspect_replacement(lease, expected, None, timeout)
            inspect.assert_called_once()
        self.assertEqual(len(opened), expected_reads)
        self.assertEqual(opened, closed)

    def test_payload_hash_uses_bounded_reads_without_file_size_cap(self):
        class Bounded(io.BytesIO):
            def read(self, size=-1):
                if not 0 < size <= 1024 * 1024:
                    raise AssertionError("unbounded read")
                return super().read(size)

        payload = b"streamed" * 300_000
        with Bounded(payload) as source:
            self.assertEqual(
                self.archive._hash(source, time.monotonic() + 5),
                (hashlib.sha256(payload).hexdigest(), len(payload)),
            )

    def test_archive_inventory_rejects_compression_and_extra_members(self):
        for members, compression in (
            (("core.dmp",), zipfile.ZIP_STORED),
            (("core.dmp", "manifest.json", "unexpected"), zipfile.ZIP_STORED),
            (("core.dmp", "manifest.json"), zipfile.ZIP_DEFLATED),
        ):
            with self.subTest(members=members, compression=compression), io.BytesIO() as stream:
                with zipfile.ZipFile(stream, "w", compression=compression) as target:
                    for name in members:
                        target.writestr(name, b"{}")
                stream.seek(0)
                with (
                    zipfile.ZipFile(stream, "r") as source,
                    self.assertRaises(CoreStorageUnavailable),
                ):
                    self.archive._read_metadata(source, None, None, None, None)
