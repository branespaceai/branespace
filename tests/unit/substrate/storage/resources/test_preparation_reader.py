"""Reserved preparation-frontier capacity through the actual adapter entry point.

The Oracle ownership fixture supplies synthetic native handles; this checks pool
role and read-only UOW composition, not native database SQL behavior.
"""

import importlib.util
import multiprocessing
import os
import pickle
import secrets
import sqlite3
import tempfile
import unittest
from contextlib import contextmanager
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import uuid4

from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.runtime.initialization import SQLiteCoreStorageBootstrap
from branespace.data_layer.sqlite.substrate.events.profile_preparation_changes import (
    SQLiteProfilePreparationChangeReader,
)
from branespace.data_layer.sqlite.transactions.resources import SQLiteConnectionOwner
from branespace.kernel.domain.extensions.preparation_changes import (
    ProfilePreparationChangeCursor,
    ProfilePreparationChanges,
    ProfilePreparationChangesUnavailable,
)
from branespace.kernel.domain.substrate.storage import (
    CoreHistoryAdmission,
    CoreStorageRevision,
    CoreStorageUnavailable,
    CoreStoreIdentity,
)
from tests.support.substrate.database import process_destination
from tests.unit.substrate.storage.native import test_oracle_read_reuse as fixtures


@unittest.skipUnless(importlib.util.find_spec("oracledb"), "requires the optional Oracle driver")
class OraclePreparationReservationTests(unittest.TestCase):
    def setUp(self):
        fixture = fixtures.OracleConnectionOwnershipTests("runTest")
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.owner = fixture.owner
        self.destination = fixture.destination
        self.unit = fixture.unit
        self.addCleanup(self.owner.close)

    def test_public_preparation_read_reserves_confirmation_inside_writer_and_child(self):
        from branespace.data_layer.common.transactions.admission import CurrentStorageObservation
        from branespace.data_layer.oracle.extensions import preparation_changes
        from branespace.data_layer.oracle.runtime import history
        from branespace.data_layer.oracle.transactions import fixed_reads

        identity = CoreStoreIdentity(str(uuid4()), str(uuid4()), str(uuid4()), "a" * 64)
        admitted = CoreHistoryAdmission(identity, identity.history_id)
        cursor = ProfilePreparationChangeCursor(
            identity.store_id, identity.history_id, 0, None, None, None
        )
        reader = preparation_changes.OracleProfilePreparationChangeReader(
            self.destination,
            identity.store_id,
            expected_history=admitted,
            connection_owner=self.owner,
        )
        observed = []

        def begin(connection, statement):
            self.assertEqual(statement, "SET TRANSACTION READ ONLY")
            native = connection.native_for_validation()
            self.assertFalse(native.transaction_in_progress)
            native.transaction_in_progress = True
            native.rollback = Mock(
                side_effect=lambda: setattr(native, "transaction_in_progress", False)
            )

        def read(connection, **inputs):
            self.assertEqual(self.owner.state().active, 3)
            self.assertEqual(inputs["expected_history"], admitted)
            self.assertEqual(inputs["expected_identity"], identity)
            self.assertEqual(inputs["expected_store_id"], identity.store_id)
            self.assertIsNone(inputs["cursor"])
            native = connection.native_for_validation()
            self.assertTrue(native.transaction_in_progress)
            observed.append(native)
            return CurrentStorageObservation(admitted, None, cursor)

        with (
            patch.object(fixed_reads, "execute", side_effect=begin),
            patch.object(history, "_read_current_admission", side_effect=read) as query,
            self.owner.lease(readonly=False) as root,
        ):
            with self.owner.lease(readonly=True) as nested:
                self.assertEqual(
                    reader.read(),
                    ProfilePreparationChanges(cursor, frozenset(), True, "initial_snapshot"),
                )
                query.assert_called_once()
                self.assertIsNot(observed[0], root.connection)
                self.assertIsNot(observed[0], nested.connection)
                observed[0].rollback.assert_called_once()
                self.assertFalse(observed[0].transaction_in_progress)
                self.assertEqual(self.owner.state().active, 2)
                self.owner.finish(nested, self.unit(nested.connection))
            self.owner.finish(root, self.unit(root.connection))
        self.assertIsNone(reader._connection)
        self.assertEqual(self.owner.state().active, 0)
        reader.close()
        self.owner.close()


class SQLitePreparationOwnershipTests(unittest.TestCase):
    """Real SQLite preparation readers own bounded, independent native leases."""

    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(directory) / "core.sqlite3"
        self.identity = CoreStoreIdentity(str(uuid4()), str(uuid4()), str(uuid4()), "a" * 64)
        SQLiteCoreStorageBootstrap(self.path).initialize(self.identity)
        self.revision = CoreStorageRevision(self.identity, 1, "b" * 64, "a" * 64)
        self.history = CoreHistoryAdmission(self.identity, self.identity.history_id)
        self.owner = SQLiteConnectionOwner(self.path)
        self.addCleanup(self.owner.close)
        self.provider = SQLiteConversationStorageProvider(
            self.path, expected_identity=self.identity, connection_owner=self.owner
        )

    def test_current_pulse_keeps_two_borrowers_and_reads_only_committed_events(self):
        reader = self.provider.preparation_reader()
        self.addCleanup(reader.close)
        first = reader.observe_current()
        with self.provider.session() as writer, writer.transaction() as scope:
            writer.events.append_in_current_transaction(
                scope=scope,
                event_type="fixture.uncommitted_pulse",
                source="fixture",
                actor_id=None,
                payload={},
            )
            with self.provider.session(readonly=True) as nested, nested.read_snapshot():
                self.assertEqual(self.owner.state().active, 2)
                self.assertEqual(reader.observe_current(cursor=first.cursor).cursor, first.cursor)
                self.assertEqual(self.owner.state().active, 2)
        committed = reader.observe_current(cursor=first.cursor)
        self.assertGreater(committed.cursor.sequence, first.cursor.sequence)
        self.assertEqual(reader.read(cursor=first.cursor).cursor, committed.cursor)
        self.assertEqual(self.owner.state().active, 0)

    def test_current_pulse_never_publishes_after_failed_native_release(self):
        reader = self.provider.preparation_reader()
        self.addCleanup(reader.close)
        original = self.owner._closed_read_connection

        @contextmanager
        def failed_release(**options):
            self.assertTrue(options["confirmation"])
            with original(**options) as connection:
                yield connection
            raise CoreStorageUnavailable("synthetic read release failure")

        with (
            patch.object(self.owner, "_closed_read_connection", failed_release),
            self.assertRaises(ProfilePreparationChangesUnavailable),
        ):
            reader.observe_current()
        self.assertIsNone(reader._identity)
        self.assertEqual(self.owner.state().active, 0)

    def test_readers_borrow_per_call_and_close_does_not_close_shared_runtime(self):
        reader = self.provider.preparation_reader()
        with patch("sqlite3.connect", wraps=sqlite3.connect) as connect:
            first = reader.read()
            self.assertEqual((self.owner.state().active, self.owner.state().owned), (0, 1))
            second = reader.read(cursor=first.cursor)
            self.assertFalse(second.invalidate_all)
            # The initial read and unchanged-frontier reads reuse the reserved
            # read-only connection after each independent observation.
            self.assertEqual((self.owner.state().active, self.owner.state().owned), (0, 1))
            third = reader.read(cursor=second.cursor)
            self.assertFalse(third.invalidate_all)
            self.assertEqual(third.cursor, first.cursor)
            self.assertEqual(connect.call_count, 1)
            self.assertEqual(connect.call_args.args[0], f"{self.path.resolve().as_uri()}?mode=ro")
            reader.close()
            self.assertEqual((self.owner.state().active, self.owner.state().owned), (0, 1))
            with self.assertRaises(ProfilePreparationChangesUnavailable):
                reader.read()
            with self.provider.session(readonly=True) as session, session.read_snapshot():
                self.assertIsNotNone(session.history.require_current(self.history))
            self.assertEqual(connect.call_count, 2)
            self.assertEqual(connect.call_args.args[0], f"{self.path.resolve().as_uri()}?mode=ro")

    def test_preparation_frontier_uses_reserved_readonly_capacity_inside_writer_and_child(self):
        from branespace.data_layer.common.transactions import admission_rows

        reader = self.provider.preparation_reader()
        self.addCleanup(reader.close)
        first = reader.read()
        original = admission_rows.read_current_preparation_frontier
        observed = []

        def inspect(connection, *args, **kwargs):
            self.assertEqual(self.owner.state().active, 3)
            with self.assertRaises(sqlite3.DatabaseError):
                connection.execute("DELETE FROM conversation_relevance_messages WHERE 0")
            observed.append(connection.native_for_validation())
            return original(connection, *args, **kwargs)

        with (
            self.provider.session() as writer,
            writer.transactions.transaction(),
            self.provider.session(readonly=True) as child,
            child.read_snapshot(),
        ):
            with patch.object(
                admission_rows, "read_current_preparation_frontier", side_effect=inspect
            ) as frontier:
                current = reader.read(cursor=first.cursor, runtime_only=True)
            frontier.assert_called_once()
            self.assertFalse(current.invalidate_all)
            self.assertIsNot(observed[0], writer._connection.native_for_validation())
            self.assertIsNot(observed[0], child._connection.native_for_validation())
            self.assertEqual(self.owner.state().active, 2)
        self.assertEqual(self.owner.state().active, 0)

    def test_standalone_reader_uses_explicit_one_shot_connections(self):
        reader = SQLiteProfilePreparationChangeReader(self.path, expected_identity=self.identity)
        self.addCleanup(reader.close)
        from branespace.data_layer.sqlite.transactions import resources

        with patch.object(
            resources.SQLiteDatabaseSessionFactory,
            "readonly",
            wraps=resources.SQLiteDatabaseSessionFactory(self.path).readonly,
        ) as opens:
            reader.read()
            reader.read()
        self.assertEqual(opens.call_count, 2)


def verify_native_preparation_batch(case, provider):
    """One portable actual-provider scenario for each disposable native fixture."""
    from branespace.kernel.domain.extensions.plugin_settings import (
        PLUGIN_SETTINGS_EVENT_SOURCE,
        PLUGIN_SETTINGS_REPLACED_EVENT_TYPE,
    )

    reader = provider.preparation_reader()
    try:
        before = reader.read().cursor
        with provider.session() as session, session.transaction():
            for index in range(32):
                session.events.append(
                    event_type=PLUGIN_SETTINGS_REPLACED_EVENT_TYPE,
                    source=PLUGIN_SETTINGS_EVENT_SOURCE,
                    actor_id="fixture",
                    payload={"plugin_id": f"fixture.batch{index}", "text": "界🙂"},
                )
            session.events.append(
                event_type="fixture.unrelated", source="fixture", actor_id=None, payload={}
            )
        observed = reader.read(cursor=before, max_events=32)
        case.assertFalse(observed.invalidate_all)
        case.assertEqual(
            observed.changed_keys, frozenset(("plugin", f"fixture.batch{i}") for i in range(32))
        )
        case.assertEqual(
            reader.read(cursor=before, max_events=31).reason, "configuration_batch_overflow"
        )
        runtime = reader.read(cursor=before, max_events=1, runtime_only=True)
        case.assertFalse(runtime.invalidate_all)
        case.assertFalse(runtime.changed_keys)
        case.assertEqual(runtime.cursor, observed.cursor)
        case.assertFalse(reader.read(cursor=observed.cursor).changed_keys)
    finally:
        reader.close()


class PreparationPayloadBatchTests(unittest.TestCase):
    """Bound/decoder parity with synthetic rows; native SQL needs native fixtures."""

    def adapters(self):
        import importlib

        for dialect, driver in (
            ("sqlite", None),
            ("postgresql", "psycopg"),
            ("mysql", "pymysql"),
            ("oracle", "oracledb"),
            ("sqlserver", "pyodbc"),
        ):
            if driver and not importlib.util.find_spec(driver):
                continue
            path = (
                "substrate.events.profile_preparation_changes"
                if dialect == "sqlite"
                else "extensions.preparation_changes"
            )
            yield dialect, importlib.import_module(f"branespace.data_layer.{dialect}.{path}")

    def read(self, dialect, module, metadata, payloads, *, maximum=512, budget=4096):
        from types import SimpleNamespace
        from unittest.mock import Mock

        from branespace.kernel.domain.extensions.preparation_changes import (
            ProfilePreparationChangeCursor,
        )

        before = ProfilePreparationChangeCursor("store", "history", 0, None, None, None)
        current = ProfilePreparationChangeCursor(
            "store", "history", 100, "tail", "fixture", "fixture"
        )
        observation = SimpleNamespace(
            history=SimpleNamespace(
                identity=SimpleNamespace(store_id="store"), history_id="history"
            ),
            cursor=current,
        )
        calls = []

        def rows(*args, **kwargs):
            sql, parameters = args[-2:]
            calls.append((sql, parameters))
            return payloads if sql.startswith("SELECT sequence, payload_json ") else metadata

        connection = SimpleNamespace(
            execute=lambda *args: SimpleNamespace(fetchall=lambda: rows(*args))
        )
        with patch.object(module, "MAX_PREPARATION_PAYLOAD_BYTES", budget):
            if dialect == "sqlite":
                result = module._read(connection, before, maximum, False, observation=observation)
            elif dialect == "postgresql":
                result = module._read(
                    connection, "store", before, maximum, False, None, observation=observation
                )
            else:
                with patch.object(module, "native_rows", side_effect=rows):
                    result = module._read(
                        connection,
                        "store",
                        before,
                        maximum,
                        False,
                        None,
                        transactions=Mock(),
                        observation=observation,
                    )
        return result, calls

    def records(self, count=3, *, text=None):
        import json

        from branespace.kernel.domain.extensions.plugin_settings import (
            PLUGIN_SETTINGS_EVENT_SOURCE,
            PLUGIN_SETTINGS_REPLACED_EVENT_TYPE,
        )

        metadata, payloads = [], []
        for index in range(count):
            payload = text or json.dumps(
                {"plugin_id": f"fixture.p{index}", "text": "界🙂"}, ensure_ascii=False
            )
            metadata.append(
                dict(
                    sequence=index + 1,
                    id=str(index),
                    event_type=PLUGIN_SETTINGS_REPLACED_EVENT_TYPE,
                    source=PLUGIN_SETTINGS_EVENT_SOURCE,
                    payload_bytes=len(payload.encode()),
                    payload_characters=len(payload),
                )
            )
            payloads.append(dict(sequence=index + 1, payload_json=payload))
        return metadata, payloads

    def test_one_bounded_payload_query_and_exact_same_suffix_for_every_adapter(self):
        metadata, payloads = self.records(32)
        for dialect, module in self.adapters():
            with self.subTest(dialect=dialect):
                result, calls = self.read(dialect, module, metadata, payloads)
                self.assertFalse(result.invalidate_all)
                self.assertEqual(len(result.changed_keys), 32)
                self.assertEqual(len(calls), 2)
                self.assertEqual(
                    calls[0][0].split("FROM events", 1)[1], calls[1][0].split("FROM events", 1)[1]
                )
                self.assertEqual(calls[0][1], calls[1][1])

    def test_empty_count_and_metadata_overflow_do_not_fetch_payloads(self):
        metadata, payloads = self.records()
        for dialect, module in self.adapters():
            for rows, maximum, budget, reason in (
                ([], 512, 4096, None),
                (metadata, 2, 4096, "configuration_batch_overflow"),
                (metadata, 512, 1, "configuration_batch_overflow"),
                (
                    [dict(metadata[0], payload_bytes=-1, payload_characters=-1)],
                    512,
                    4096,
                    "configuration_invalid",
                ),
            ):
                with self.subTest(dialect=dialect, reason=reason, rows=len(rows)):
                    result, calls = self.read(
                        dialect, module, rows, payloads, maximum=maximum, budget=budget
                    )
                    self.assertEqual(result.reason, reason)
                    self.assertEqual(len(calls), 1)

    def test_payload_missing_reordered_duplicate_or_noninteger_sequence_fails_closed(self):
        metadata, payloads = self.records()
        for dialect, module in self.adapters():
            for altered in (
                payloads[:-1],
                list(reversed(payloads)),
                [payloads[0]] * 3,
                [dict(payloads[0], sequence=True), *payloads[1:]],
            ):
                with self.subTest(dialect=dialect):
                    result, calls = self.read(dialect, module, metadata, altered)
                    self.assertEqual(result.reason, "configuration_invalid")
                    self.assertEqual(len(calls), 2)

    def test_strict_payload_decoder_and_exact_utf8_overflow_are_preserved(self):
        for dialect, module in self.adapters():
            for text in ('{"plugin_id":"a","plugin_id":"b"}', "{", "[]"):
                with self.subTest(dialect=dialect, invalid_payload=text):
                    result, _ = self.read(dialect, module, *self.records(1, text=text))
                    self.assertEqual(result.reason, "configuration_invalid")
            metadata, payloads = self.records(3)
            exact_bytes = sum(row["payload_bytes"] for row in metadata)
            result, _ = self.read(dialect, module, metadata, payloads, budget=exact_bytes)
            self.assertFalse(result.invalidate_all)
            result, _ = self.read(dialect, module, metadata, payloads, budget=exact_bytes - 1)
            self.assertEqual(result.reason, "configuration_batch_overflow")
            character_bound = sum(row["payload_characters"] for row in metadata)
            with self.subTest(dialect=dialect, unicode_overflow=True):
                result, _ = self.read(dialect, module, metadata, payloads, budget=character_bound)
                self.assertEqual(result.reason, "configuration_batch_overflow")


class SQLitePreparationPayloadBatchTests(unittest.TestCase):
    def setUp(self):
        from tests.integration.substrate.persistence import test_preparation_changes as fixtures

        self.fixture = fixtures.SQLiteCurrentAdmissionTests("runTest")
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def test_actual_selected_provider_bounded_suffix_and_runtime_filter(self):
        provider = self.fixture.provider()
        verify_native_preparation_batch(self, provider)

    def test_actual_sqlite_payload_query_count_stays_one_as_suffix_grows(self):
        import json

        from branespace.data_layer.sqlite.substrate.events.profile_preparation_changes import _read
        from branespace.kernel.domain.extensions.plugin_settings import (
            PLUGIN_SETTINGS_EVENT_SOURCE,
            PLUGIN_SETTINGS_REPLACED_EVENT_TYPE,
        )

        db = self.fixture.db
        db.execute("BEGIN")
        cursor = self.fixture.read().cursor
        db.rollback()
        prior = 0
        for count in (1, 32, 512):
            for index in range(prior, count):
                db.execute(
                    "INSERT INTO events (id,event_type,actor_id,source,payload_json) VALUES (?,?,?,?,?)",
                    (
                        f"fixture-{index}",
                        PLUGIN_SETTINGS_REPLACED_EVENT_TYPE,
                        "fixture",
                        PLUGIN_SETTINGS_EVENT_SOURCE,
                        json.dumps({"plugin_id": f"fixture.p{index}"}),
                    ),
                )
            prior = count
            db.commit()
            db.execute("BEGIN")
            observation = self.fixture.read()
            reads = []

            def trace(sql, reads=reads):
                if sql.startswith("SELECT"):
                    reads.append(sql.startswith("SELECT sequence, payload_json "))

            db.set_trace_callback(trace)
            try:
                result = _read(db, cursor, 512, False, observation=observation)
            finally:
                db.set_trace_callback(None)
                db.rollback()
            with self.subTest(events=count):
                self.assertEqual(len(result.changed_keys), count)
                self.assertEqual(len(reads), 3)
                self.assertEqual(sum(reads), 1)


def _read_in_child(destination, digest, result):
    result.put(sha256(destination.password().encode()).hexdigest() == digest)


class ProcessDestinationTests(unittest.TestCase):
    @unittest.skipUnless(
        all(
            importlib.util.find_spec(name) for name in ("psycopg", "oracledb", "pymysql", "pyodbc")
        ),
        "requires native driver fixtures",
    )
    def test_every_native_destination_keeps_only_a_temporary_reference(self):
        from branespace.data_layer.mysql.database.connection import MySQLDestination
        from branespace.data_layer.oracle.database.connection import OracleDestination
        from branespace.data_layer.postgresql.database.connection import PostgreSQLDestination
        from branespace.data_layer.sqlserver.database.connection import SQLServerDestination

        secret = secrets.token_urlsafe(24)

        def password():
            return secret

        destinations = (
            PostgreSQLDestination("127.0.0.1", 5432, "fixture", "fixture", "fixture", password),
            OracleDestination("127.0.0.1", 1522, "FREEPDB1", "FIXTURE", "FIXTURE", password),
            MySQLDestination("127.0.0.1", 3306, "fixture", "fixture", password),
            SQLServerDestination("127.0.0.1", 1433, "fixture", "dbo", "fixture", password),
        )
        process = multiprocessing.get_context("spawn")
        before = {key for key in os.environ if key.startswith("BRANESPACE_TEST_CHILD_PASSWORD_")}
        for original in destinations:
            with self.subTest(engine=type(original).__name__):
                results = process.Queue()
                with process_destination(original) as destination:
                    self.assertNotIn(secret.encode(), pickle.dumps(destination))
                    self.assertEqual(replace(destination, password=original.password), original)
                    child = process.Process(
                        target=_read_in_child,
                        args=(destination, sha256(secret.encode()).hexdigest(), results),
                    )
                    child.start()
                child.join(10)
                if child.is_alive():
                    child.terminate()
                    child.join(5)
                    self.fail("Fixture child did not settle")
                self.assertEqual(child.exitcode, 0)
                self.assertIs(results.get(timeout=5), True)
                results.close()
                self.assertEqual(
                    {
                        key
                        for key in os.environ
                        if key.startswith("BRANESPACE_TEST_CHILD_PASSWORD_")
                    },
                    before,
                )

    @unittest.skipUnless(importlib.util.find_spec("pymysql"), "requires the MySQL driver fixture")
    def test_exception_retires_the_parent_reference(self):
        from branespace.data_layer.mysql.database.connection import MySQLDestination

        destination = MySQLDestination("127.0.0.1", 3306, "fixture", "fixture", lambda: "unused")
        with (
            self.assertRaisesRegex(RuntimeError, "fixture"),
            process_destination(destination) as forwarded,
        ):
            reference = forwarded.password.args[0]
            raise RuntimeError("fixture")
        self.assertNotIn(reference, os.environ)
