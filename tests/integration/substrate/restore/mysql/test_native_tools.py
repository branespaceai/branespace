"""Real MySQL utilities in an explicitly owned fixture; process checks need no database."""

import os
import sys
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.data_layer.mysql.runtime import archive
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from tests.integration.substrate.restore.mysql import test_core_storage as core_tests
from tests.integration.substrate.restore.mysql import test_record_archive as record_tests
from tests.integration.substrate.restore.mysql.test_record_lifecycle import disposable_profile
from tests.support.substrate.mysql import MYSQL_AVAILABLE

NATIVE_AVAILABLE = bool(
    MYSQL_AVAILABLE
    and os.environ.get("BRANESPACE_TEST_MYSQL_CONTAINER")
    and os.environ.get("BRANESPACE_TEST_DOCKER_HOST")
)


class ContainerMySQLTools(archive.MySQLTools):
    """Test-only transport; production invokes the selected native executable directly."""

    def _command(self, kind, arguments):
        stage = Path(os.environ["BRANESPACE_TEST_MYSQL_FIXTURE"])
        command = super()._command(kind, arguments)
        return [
            "/usr/local/bin/docker",
            "--config",
            str(stage / "docker-config"),
            "--host",
            os.environ["BRANESPACE_TEST_DOCKER_HOST"],
            "exec",
            "-i",
            os.environ["BRANESPACE_TEST_MYSQL_CONTAINER"],
            *command[:3],
            "--port=3306",
            *command[3:],
        ]


def native_fixture(test):
    stage = Path(os.environ["BRANESPACE_TEST_MYSQL_FIXTURE"])
    (stage / "docker-config").mkdir(mode=0o700, exist_ok=True)
    tools = ContainerMySQLTools(Path("/usr/bin/mysqldump"), Path("/usr/bin/mysql"))
    test.enterContext(patch.object(archive, "_tools", return_value=tools))
    disposable_profile(test)


@unittest.skipUnless(NATIVE_AVAILABLE, "requires explicitly owned MySQL container/native utilities")
class MySQLNativeToolRecoveryTests(core_tests.MySQLNativeRecoveryTests):
    def setUp(self):
        super().setUp()
        native_fixture(self)

    def test_fingerprint_row_reader_bounds_memory_and_allows_custody_checks(self):
        import tracemalloc

        from branespace.data_layer.mysql.database.connection import open_connection
        from branespace.data_layer.mysql.database.snapshot import table_rows
        from branespace.data_layer.mysql.database.statements import execute, execute_many, row

        table = "native_backup_stream_probe"
        names = ("partition_id", "row_id", "body")
        catalog = {
            "columns": [
                dict(table_name=table, column_id=index, column_name=name)
                for index, name in enumerate(names, 1)
            ]
        }
        payload = b"s" * 32768
        with open_connection(self.operator) as connection:
            execute(
                connection,
                f"CREATE TABLE {table} (partition_id BIGINT NOT NULL,row_id BIGINT NOT NULL,"
                "body LONGBLOB NOT NULL,PRIMARY KEY(partition_id,row_id))",
            )
            execute_many(
                connection,
                f"INSERT INTO {table} VALUES (%s,%s,%s)",
                [(index // 100, index % 100, payload) for index in range(1000)],
            )
            tracemalloc.start()
            try:
                count = 0
                for partition, position, body in table_rows(connection, catalog, table):
                    self.assertEqual((partition, position), divmod(count, 100))
                    self.assertEqual(body, payload)
                    if count % 23 == 0:
                        self.assertEqual(row(connection, "SELECT 1 AS custody")["custody"], 1)
                    count += 1
                _current, peak = tracemalloc.get_traced_memory()
            finally:
                tracemalloc.stop()
        self.assertEqual(count, 1000)
        self.assertLess(peak, 6 * 1024 * 1024)

    def test_native_restore_preserves_unrelated_database(self):
        from branespace.data_layer.mysql.database.connection import open_connection
        from branespace.data_layer.mysql.database.statements import execute, row
        from tests.support.substrate.mysql import initialize_fixture

        other = initialize_fixture(self, initialize=False)
        with open_connection(other.owner, namespace_required=False) as connection:
            execute(connection, "CREATE TABLE sentinel (id BIGINT PRIMARY KEY, value VARCHAR(40))")
            execute(connection, "INSERT INTO sentinel VALUES (1,'unrelated data')")
        super().test_replacement_publishes_new_history_and_never_replays_newer_work()
        with open_connection(other.owner, namespace_required=False) as connection:
            self.assertEqual(
                row(connection, "SELECT value FROM sentinel")["value"], "unrelated data"
            )


@unittest.skipUnless(NATIVE_AVAILABLE, "requires explicitly owned MySQL container/native utilities")
class MySQLNativeToolRecordTests(record_tests.MySQLRecordArchiveTests):
    def setUp(self):
        super().setUp()
        native_fixture(self)

    def test_completed_restore_with_lost_ack_preserves_record_permissions(self):
        from branespace.kernel.ports.substrate.namespace import NamespaceAdmissionError
        from tests.unit.extensions.test_native_record_fields import sample_document

        document = sample_document()
        version = self.publish(document)
        history = self.enroll()
        namespace = self.bound_namespace(history)
        departed = namespace.drain()
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "native.sql"
        with (
            namespace.capture(expected_history=history, departed=departed) as capture,
            capture.snapshot() as snapshot,
        ):
            backup = archive.export_core(snapshot, path)
        native_run = archive.MySQLTools._run
        calls = []

        def lose_ack(tools, kind, arguments, **kwargs):
            calls.append(kind)
            native_run(tools, kind, arguments, **kwargs)
            raise OSError("synthetic completed-native acknowledgement loss")

        with (
            namespace.restoration(expected_history=history, departed=departed) as lease,
            archive.prepare_replacement(
                lease,
                archive_path=path,
                expected_archive_digest=backup.archive_digest,
                expected_fingerprint=backup.fingerprint,
            ) as prepared,
            patch.object(archive.MySQLTools, "_run", autospec=True, side_effect=lose_ack),
        ):
            with self.assertRaises(archive.NativeRestoreOutcomeUnknown):
                prepared.replace()
            with self.assertRaises((CoreStorageUnavailable, NamespaceAdmissionError)):
                prepared.replace()
        self.assertEqual(calls, ["mysql"])
        with self.assertRaises(NamespaceAdmissionError):
            namespace.start_service()
        transition = replace(
            self.transition(history, departed),
            backup_digest=backup.archive_digest,
            fingerprint_digest=backup.fingerprint.digest,
            backup_event_id=backup.fingerprint.event_id,
            backup_event_sequence=backup.fingerprint.event_sequence,
        )
        with (
            patch.object(archive.MySQLTools, "_run", side_effect=AssertionError("replay")),
            namespace.restoration(
                expected_history=history, departed=departed, recovery=True
            ) as recovered,
        ):
            self.assertEqual(recovered.confirm_replacement(backup.fingerprint), backup.fingerprint)
            with recovered.transaction() as (_session, scope):
                current = recovered.publish_history(transition, scope=scope)
        namespace.finish_restoration(transition, current)
        self.storage = self.provider(current)
        self.assertEqual(dict(self.read(version)), document)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            session.record_fields.require_prepared(self.request)
        self.assertEqual(dict(self.read(self.publish(document))), document)


class NativeMySQLProcessTests(unittest.TestCase):
    def tools(self, code):
        tools = archive.MySQLTools(Path(sys.executable), Path(sys.executable))
        self.enterContext(
            patch.object(
                archive.MySQLTools,
                "_command",
                return_value=[sys.executable, "-B", "-c", code],
            )
        )
        return tools

    def test_native_failure_reports_codes_without_sql_or_credentials(self):
        tools = self.tools(
            'import sys;sys.stderr.write("ERROR 1045 (28000): synthetic-private-content");sys.exit(2)'
        )
        with self.assertRaises(CoreStorageUnavailable) as failed:
            tools._run("mysql", [], deadline=time.monotonic() + 5)
        self.assertIn("1045", str(failed.exception))
        self.assertNotIn("synthetic-private-content", str(failed.exception))

    def test_timed_out_child_is_terminated_and_reaped(self):
        with tempfile.TemporaryDirectory() as root:
            pid_file = Path(root) / "pid"
            tools = self.tools(
                "import os,time;from pathlib import Path;"
                f"Path({str(pid_file)!r}).write_text(str(os.getpid()));time.sleep(30)"
            )
            with self.assertRaises(CoreStorageUnavailable):
                tools._run("mysql", [], deadline=time.monotonic() + 0.5)
            self.assertTrue(pid_file.exists())
            with self.assertRaises(ProcessLookupError):
                os.kill(int(pid_file.read_text()), 0)

    def test_output_uses_supplied_file_and_excess_metadata_is_refused(self):
        tools = self.tools("import sys;sys.stdout.buffer.write(b'x'*20000)")
        with tempfile.TemporaryFile() as output:
            self.assertEqual(
                tools._run(
                    "mysqldump",
                    [],
                    deadline=time.monotonic() + 5,
                    output=output,
                ),
                b"",
            )
            output.seek(0)
            self.assertEqual(len(output.read()), 20000)
        with self.assertRaises(CoreStorageUnavailable):
            tools._run("mysql", [], deadline=time.monotonic() + 5)

    def test_connection_file_is_private_escaped_ephemeral_and_not_in_arguments(self):
        credential = 'synthetic-only"\\\n#not-an-option'
        destination = SimpleNamespace(
            host="127.0.0.1",
            port=3306,
            user="test_operator",
            local_tcp=True,
            password=lambda: credential,
        )
        with archive._configuration(destination) as arguments:
            self.assertEqual(len(arguments), 2)
            path = Path(arguments[0].split("=", 1)[1])
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            content = path.read_text()
            self.assertIn("password=" + archive._quote(credential), content)
            self.assertNotIn("\n#not-an-option", content)
            self.assertNotIn(credential, " ".join(arguments))
        self.assertFalse(path.exists())

    def test_native_version_accepts_an_absolute_client_program_name(self):
        tools = archive.MySQLTools(Path("/native/mysqldump"), Path("/native/mysql"))
        with patch.object(
            archive.MySQLTools,
            "_run",
            side_effect=[
                b"mysqldump  Ver 8.4.11 for Linux on aarch64\n",
                b"/usr/bin/mysql  Ver 8.4.11 for Linux on aarch64\n",
            ],
        ):
            self.assertEqual(tools.version(deadline=time.monotonic() + 5), "8.4.11")

    def test_missing_tools_and_mismatched_tool_versions_are_explicit(self):
        with (
            patch.object(archive.shutil, "which", return_value=None),
            self.assertRaisesRegex(CoreStorageUnavailable, "Install MySQL client tools"),
        ):
            archive._tools()
        tools = archive.MySQLTools(Path("/native/mysqldump"), Path("/native/mysql"))
        with (
            patch.object(
                archive.MySQLTools,
                "_run",
                side_effect=[
                    b"mysqldump  Ver 8.4.11 for Linux\n",
                    b"mysql  Ver 8.4.10 for Linux\n",
                ],
            ),
            self.assertRaises(CoreStorageUnavailable),
        ):
            tools.version(deadline=time.monotonic() + 5)


class NativeMySQLCatalogTests(unittest.TestCase):
    def definition(self, value):
        from branespace.data_layer.mysql.database import catalog

        with patch.object(catalog, "row", return_value={"Create Table": value}):
            return catalog._definition(None, "TABLE", "synthetic")

    def test_only_redundant_column_charset_is_normalized(self):
        before = (
            'CREATE TABLE "synthetic" (\n'
            '  "body" varchar(60) COLLATE utf8mb4_0900_bin NOT NULL,\n'
            '  "other" longtext COLLATE utf8mb4_0900_bin,\n'
            "  \"literal\" varchar(60) DEFAULT 'CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_bin'\n"
            ") ENGINE=InnoDB AUTO_INCREMENT=42 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin"
        )
        after = before.replace(
            "varchar(60) COLLATE", "varchar(60) CHARACTER SET utf8mb4 COLLATE"
        ).replace("longtext COLLATE", "longtext CHARACTER SET utf8mb4 COLLATE")
        self.assertEqual(self.definition(before), self.definition(after))
        self.assertIn("DEFAULT 'CHARACTER SET utf8mb4", self.definition(after))
        self.assertNotEqual(
            self.definition(before), self.definition(after.replace("0900_bin", "0900_ai_ci"))
        )
