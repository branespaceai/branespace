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

_VIEWS_BEFORE_MESSAGE_EMBEDDING_SPACES = (
    "RELEVANCE_VECTOR_INDEX_METADATA",
    "MEMORY_VECTOR_INDEX_METADATA",
    "PLUGIN_RECORD_OBJECT_METADATA",
    "RELEVANCE_VECTOR_MEMBERS",
    "RELEVANCE_MESSAGE_VECTORS",
    "RELEVANCE_RECORD_VECTORS",
    "RELEVANCE_MESSAGE_LEXICAL_TERMS",
    "RELEVANCE_RECORD_LEXICAL_TERMS",
)


@unittest.skipUnless(importlib.util.find_spec("oracledb"), "requires the optional Oracle driver")
class OracleNotificationCatalogTests(unittest.TestCase):
    def test_compiled_backup_profile_tracks_current_migrations(self):
        import json

        from branespace.data_layer.common.native_files import resources
        from branespace.data_layer.oracle.database.migrations import manifest_digest

        profile = json.loads(
            resources.files("branespace.data_layer.oracle.database")
            .joinpath("fingerprint_profile.json")
            .read_text(encoding="utf-8")
        )
        self.assertEqual(profile["migration_digest"], manifest_digest())
        # Migration 0054 installs this view with its owner table. The partial
        # catalog used for the column checks below has no such table.
        with self.assertRaisesRegex(CoreStorageUnavailable, "unsupported view inventory"):
            self.read(
                self.columns,
                views=(*_VIEWS_BEFORE_MESSAGE_EMBEDDING_SPACES, "MESSAGE_EMBEDDING_INDEXES"),
            )

    def setUp(self):
        from branespace.data_layer.oracle.database import catalog

        self.catalog = catalog
        self.connection = SimpleNamespace(version="23.26.3.0.0")
        self.columns = [
            {
                "table_name": "NOTIFICATION_ATTENTION",
                "column_name": name,
                "data_type": "NUMBER",
                "virtual_column": "YES",
                "vector_info": None,
                "data_default": expression,
            }
            for name, expression in (
                ("INBOX_STATE", 'CASE WHEN "DISMISSED_EVENT_SEQUENCE" IS NULL THEN 1 ELSE 0 END'),
                (
                    "UNREAD_STATE",
                    'CASE WHEN "READ_EVENT_SEQUENCE" IS NULL AND '
                    '"DISMISSED_EVENT_SEQUENCE" IS NULL THEN 1 ELSE 0 END',
                ),
            )
        ]

    def read(
        self,
        columns,
        *,
        table="NOTIFICATION_ATTENTION",
        views=_VIEWS_BEFORE_MESSAGE_EMBEDDING_SPACES,
    ):
        def rows(_connection, query):
            if "FROM user_views" in query:
                return [
                    dict(view_name=name, text="synthetic", bequeath="DEFINER", read_only="Y")
                    for name in views
                ]
            if "FROM user_tables" in query:
                return [
                    dict(
                        table_name=table,
                        temporary="N",
                        partitioned="NO",
                        iot_type=None,
                        nested="NO",
                        secondary="N",
                    )
                ]
            if "FROM user_tab_cols" in query:
                return columns
            return []

        with (
            patch.object(self.catalog, "read_native_objects", return_value=([], set())),
            patch.object(self.catalog, "read_record_objects", return_value=[]),
            patch.object(self.catalog, "row", return_value={"name": "OWNER", "ns": "OWNER"}),
            patch.object(self.catalog, "rows", side_effect=rows),
        ):
            return self.catalog.read_catalog(self.connection, fixed_tables={table})

    def test_exact_notification_columns_keep_expression_in_admission_fingerprint(self):
        observed = self.read(self.columns)
        self.assertCountEqual(observed["columns"], self.columns)
        profile = self.catalog.catalog_profile(observed)
        changed = self.read([{**self.columns[0], "data_default": "1"}, self.columns[1]])
        with (
            patch.object(self.catalog, "require_migration_history"),
            patch.object(self.catalog, "read_catalog", return_value=changed),
            self.assertRaisesRegex(CoreStorageUnavailable, "admitted recovery profile"),
        ):
            self.catalog.require_catalog(self.connection, expected_profile=profile)

    def test_other_notification_virtual_columns_and_types_remain_refused(self):
        for name in ("INBOX_STATE", "UNREAD_STATE"):
            for difference in (
                {"table_name": "NOTIFICATIONS"},
                {"column_name": "ADDITIONAL_STATE"},
                {"data_type": "VARCHAR2"},
                {"virtual_column": "UNKNOWN"},
            ):
                with (
                    self.subTest(name=name, difference=difference),
                    self.assertRaisesRegex(CoreStorageUnavailable, "unsupported native value type"),
                ):
                    self.read([{**self.columns[0], "column_name": name, **difference}])


@unittest.skipUnless(importlib.util.find_spec("oracledb"), "requires the optional Oracle driver")
class OracleProjectionSourceCatalogTests(unittest.TestCase):
    read = OracleNotificationCatalogTests.read
    table = "RELEVANCE_HOST_PROJECTION_COORDINATION"

    def setUp(self):
        from branespace.data_layer.oracle.database import catalog

        self.catalog = catalog
        self.connection = SimpleNamespace(version="23.26.3.0.0")
        self.column = {
            "table_name": self.table,
            "column_name": "SOURCE_PLUGIN_KEY",
            "data_type": "RAW",
            "data_length": 32,
            "virtual_column": "YES",
            "vector_info": None,
            "data_default": "synthetic full source-plugin coordinate",
        }

    def test_exact_plugin_coordinate_retains_expression_in_admission_fingerprint(self):
        observed = self.read([self.column], table=self.table)
        self.assertEqual(observed["columns"], [self.column])
        profile = self.catalog.catalog_profile(observed)
        changed = self.read(
            [{**self.column, "data_default": "changed coordinate"}], table=self.table
        )
        with (
            patch.object(self.catalog, "require_migration_history"),
            patch.object(self.catalog, "read_catalog", return_value=changed),
            self.assertRaisesRegex(CoreStorageUnavailable, "admitted recovery profile"),
        ):
            self.catalog.require_catalog(self.connection, expected_profile=profile)

    def test_plugin_coordinate_admits_only_exact_table_name_type_length_and_virtual_state(self):
        for difference in (
            {"table_name": "EVENTS"},
            {"column_name": "OTHER_PLUGIN_KEY"},
            {"data_type": "VARCHAR2"},
            {"data_type": "NUMBER"},
            {"data_length": 31},
            {"data_length": 33},
            {"virtual_column": "NO"},
            {"virtual_column": "UNKNOWN"},
        ):
            with (
                self.subTest(difference=difference),
                self.assertRaisesRegex(CoreStorageUnavailable, "unsupported native value type"),
            ):
                self.read([{**self.column, **difference}], table=self.table)


@unittest.skipUnless(importlib.util.find_spec("oracledb"), "requires the optional Oracle driver")
class OracleNativeArchiveTests(unittest.TestCase):
    def setUp(self):
        from branespace.data_layer.oracle.runtime import archive

        self.archive = archive

    def pump(self):
        return self.archive._Pump(
            MagicMock(), "TEST_DIRECTORY", "TEST_OWNER", Mock(), time.monotonic() + 5
        )

    def test_owned_staging_cleanup_uses_database_file_presence(self):
        for present in (0, 1):
            with self.subTest(present=present):
                pump = self.pump()
                cursor = pump.connection.cursor.return_value.__enter__.return_value
                cursor.execute.return_value.fetchone.return_value = (present,)
                pump.owned_files.add("owned.dmp")
                pump.remove("owned.dmp")
                if present:
                    cursor.callproc.assert_called_once_with(
                        "UTL_FILE.FREMOVE", ["TEST_DIRECTORY", "owned.dmp"]
                    )
                else:
                    cursor.callproc.assert_not_called()
                self.assertFalse(pump.owned_files)

    def test_incomplete_staging_evidence_preserves_ownership_without_removal(self):
        for result in (None, (), (None,), (False,), ("0",), (2,), (1, 0)):
            with self.subTest(result=result):
                pump = self.pump()
                cursor = pump.connection.cursor.return_value.__enter__.return_value
                cursor.execute.return_value.fetchone.return_value = result
                pump.owned_files.add("owned.dmp")
                with self.assertRaises(CoreStorageUnavailable):
                    pump.remove("owned.dmp")
                cursor.callproc.assert_not_called()
                self.assertEqual(pump.owned_files, {"owned.dmp"})

    def test_export_checks_both_staging_names_before_dispatch(self):
        snapshot = Mock()
        regular, safety = "br_e_test.dmp", "br_e_test_safety.dmp"
        for occupied in (None, regular, safety):
            with self.subTest(occupied=occupied):
                pump = Mock()
                pump.exists.side_effect = lambda name, occupied=occupied: name == occupied
                pump.run.side_effect = CoreStorageUnavailable("synthetic dispatch stop")
                with (
                    patch.object(self.archive, "sequence_states", return_value=()),
                    patch.object(self.archive, "_job", return_value="BR_E_TEST") as job,
                    patch.object(self.archive, "_archive", return_value=nullcontext()),
                    patch.object(self.archive, "_staging_pump", return_value=nullcontext(pump)),
                    self.assertRaisesRegex(
                        CoreStorageUnavailable,
                        "prior-job inspection" if occupied else "synthetic dispatch stop",
                    ),
                ):
                    self.archive.export_core(snapshot, "unrelated-path")
                job.assert_called_once_with(snapshot.fingerprint.return_value, "E")
                if occupied:
                    pump.run.assert_not_called()
                else:
                    pump.run.assert_called_once_with("EXPORT", "BR_E_TEST", regular)
                pump.remove.assert_not_called()

    def test_inspection_does_not_claim_a_matching_replacement_file(self):
        pump = Mock()
        with (
            patch.object(self.archive, "_native_connection", return_value=nullcontext(Mock())),
            patch.object(self.archive, "_pump_for", return_value=pump),
            patch.object(self.archive, "_job", return_value="BR_R_TEST"),
            patch.object(self.archive, "compile_recovered_schema"),
        ):
            self.archive.inspect_native_replacement(Mock(), Mock(), time.monotonic() + 5)
        pump.inspect.assert_called_once_with("BR_R_TEST", "IMPORT")
        pump.remove.assert_not_called()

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
