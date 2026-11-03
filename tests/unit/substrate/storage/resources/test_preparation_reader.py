"""Reserved preparation-frontier capacity through the actual adapter entry point.

The Oracle ownership fixture supplies synthetic native handles; this checks pool
role and read-only UOW composition, not native database SQL behavior.
"""

import importlib.util
import unittest
from contextlib import nullcontext
from unittest.mock import patch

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
        from branespace.data_layer.oracle.extensions import preparation_changes
        from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork

        reader = preparation_changes.OracleProfilePreparationChangeReader(
            self.destination, "synthetic-store", connection_owner=self.owner
        )
        expected = object()
        observed = []

        def read(connection, *args, transactions, **kwargs):
            self.assertEqual(self.owner.state().active, 3)
            self.assertTrue(transactions._readonly)
            observed.append(connection.native_for_validation())
            return expected

        with (
            patch.object(OracleUnitOfWork, "read_snapshot", return_value=nullcontext()),
            patch.object(preparation_changes, "_read", side_effect=read),
            self.owner.lease(readonly=False) as root,
        ):
            with self.owner.lease(readonly=True) as nested:
                self.assertIs(reader.read(), expected)
                self.assertIsNot(observed[0], root.connection)
                self.assertIsNot(observed[0], nested.connection)
                self.assertEqual(self.owner.state().active, 2)
                self.owner.finish(nested, self.unit(nested.connection))
            self.owner.finish(root, self.unit(root.connection))
        self.assertIsNone(reader._connection)
        self.assertEqual(self.owner.state().active, 0)
        reader.close()
        self.owner.close()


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
