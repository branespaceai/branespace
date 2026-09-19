from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.substrate.events.store import (
    EventReadError,
    SQLiteEventStore,
    read_event_result_by_id,
    read_event_results_by_type_after,
    read_event_results_by_types_after,
    read_events_by_type,
    read_events_by_type_after,
    read_latest_event_sequence,
)
from branespace.kernel.domain.substrate.events import (
    Event,
    EventValidationError,
)
from branespace.kernel.domain.substrate.secrets import (
    SECRET_DELETED_EVENT_TYPE,
    SECRET_EVENT_SOURCE,
    SECRET_STORED_EVENT_TYPE,
    SECRET_UPDATED_EVENT_TYPE,
    SecretOrigin,
    secret_deleted_payload,
    secret_stored_payload,
    secret_updated_payload,
)

SECRET_REF = "os:conn_0123456789abcdef0123456789abcdef.api_key"
CONNECTION_ID = "conn_0123456789abcdef0123456789abcdef"
REQUIREMENT_NAME = "api_key"
ORIGIN = SecretOrigin(surface="cli", authority="trusted_local_command")


class EventRepositoryTests(unittest.TestCase):
    def test_event_accepts_valid_secret_lifecycle_payloads_for_secret_source(self) -> None:
        cases = (
            (
                SECRET_STORED_EVENT_TYPE,
                secret_stored_payload(
                    secret_ref=SECRET_REF,
                    connection_id=CONNECTION_ID,
                    requirement_name=REQUIREMENT_NAME,
                    origin=ORIGIN,
                ),
            ),
            (
                SECRET_UPDATED_EVENT_TYPE,
                secret_updated_payload(
                    secret_ref=SECRET_REF,
                    connection_id=CONNECTION_ID,
                    requirement_name=REQUIREMENT_NAME,
                    origin=ORIGIN,
                ),
            ),
            (
                SECRET_DELETED_EVENT_TYPE,
                secret_deleted_payload(
                    secret_ref=SECRET_REF,
                    connection_id=CONNECTION_ID,
                    requirement_name=REQUIREMENT_NAME,
                    origin=ORIGIN,
                ),
            ),
        )

        for event_type, payload in cases:
            with self.subTest(event_type=event_type):
                event = Event(
                    sequence=1,
                    id=f"{event_type}.event",
                    event_type=event_type,
                    actor_id="system",
                    source=SECRET_EVENT_SOURCE,
                    payload=payload,
                    created_at="2026-07-03T00:00:00Z",
                )

                self.assertEqual(event.payload, payload)

    def test_secret_lifecycle_payload_is_rejected_for_non_secret_event_contexts(self) -> None:
        payload = secret_stored_payload(
            secret_ref=SECRET_REF,
            connection_id=CONNECTION_ID,
            requirement_name=REQUIREMENT_NAME,
            origin=ORIGIN,
        )
        cases = (
            {"event_type": SECRET_STORED_EVENT_TYPE, "source": "test"},
            {"event_type": "kernel.unrelated", "source": SECRET_EVENT_SOURCE},
        )

        for case in cases:
            with self.subTest(case=case), self.assertRaises(EventValidationError):
                Event(
                    sequence=1,
                    id=f"{case['event_type']}.{case['source']}.event",
                    event_type=case["event_type"],
                    actor_id="system",
                    source=case["source"],
                    payload=payload,
                    created_at="2026-07-03T00:00:00Z",
                )

    def test_append_secret_lifecycle_event_persists_and_reads_payload(self) -> None:
        payload = secret_stored_payload(
            secret_ref=SECRET_REF,
            connection_id=CONNECTION_ID,
            requirement_name=REQUIREMENT_NAME,
            origin=ORIGIN,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            connection = self.open_initialized_connection(tmpdir)
            with closing(connection):
                repository = SQLiteEventStore(connection)

                event = repository.append(
                    event_type=SECRET_STORED_EVENT_TYPE,
                    actor_id="system",
                    source=SECRET_EVENT_SOURCE,
                    payload=payload,
                )
                events = repository.list_events()

            self.assertEqual(event.event_type, SECRET_STORED_EVENT_TYPE)
            self.assertEqual(event.source, SECRET_EVENT_SOURCE)
            self.assertEqual(event.payload, payload)
            self.assertEqual(events, (event,))

    def test_append_event_persists_and_reads_payload(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            connection = self.open_initialized_connection(tmpdir)
            with closing(connection):
                repository = SQLiteEventStore(connection)

                event = repository.append(
                    event_type="kernel.started",
                    actor_id="system",
                    source="test",
                    payload={"ok": True, "count": 1},
                )

                self.assertEqual(event.sequence, 1)
                self.assertEqual(event.event_type, "kernel.started")
                self.assertEqual(event.actor_id, "system")
                self.assertEqual(event.source, "test")
                self.assertEqual(event.payload, {"ok": True, "count": 1})
                self.assertTrue(event.id)
                self.assertTrue(event.created_at)

                events = repository.list_events()

            self.assertEqual(events, (event,))

    def test_get_event_returns_exact_materialized_event_or_none(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            connection = self.open_initialized_connection(tmpdir)
            with closing(connection):
                repository = SQLiteEventStore(connection)
                first = repository.append(
                    event_type="first",
                    actor_id="system",
                    source="test",
                    payload={"value": 1},
                )
                repository.append(
                    event_type="second",
                    actor_id=None,
                    source="test",
                    payload={"value": 2},
                )

                self.assertEqual(repository.get_event(first.id), first)
                self.assertIsNone(repository.get_event("missing-event"))

    def test_get_event_applies_event_row_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            connection = self.open_initialized_connection(tmpdir)
            with closing(connection):
                repository = SQLiteEventStore(connection)
                connection.execute(
                    """
                    INSERT INTO events (id, event_type, actor_id, source, payload_json)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        "invalid-event",
                        "kernel.test.event",
                        "system",
                        "test",
                        '{"token":"raw-secret"}',
                    ),
                )

                with self.assertRaises(EventValidationError):
                    repository.get_event("invalid-event")

    def test_events_are_read_back_in_append_order(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            connection = self.open_initialized_connection(tmpdir)
            with closing(connection):
                repository = SQLiteEventStore(connection)

                first = repository.append(
                    event_type="first",
                    actor_id=None,
                    source="test",
                    payload={"value": 1},
                )
                second = repository.append(
                    event_type="second",
                    actor_id=None,
                    source="test",
                    payload={"value": 2},
                )

                events = repository.list_events()

            self.assertEqual([event.id for event in events], [first.id, second.id])
            self.assertEqual([event.sequence for event in events], [1, 2])

    def test_read_events_by_type_returns_only_matching_events_in_sequence_order(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)
            db_path = database_path(app_home)
            with closing(connect_database(db_path)) as connection:
                repository = SQLiteEventStore(connection)
                repository.append(
                    event_type="kernel.plugin.activation.failed",
                    actor_id="system",
                    source="test",
                    payload={"plugin_id": "ai.branespace.a"},
                )
                repository.append(
                    event_type="kernel.unrelated",
                    actor_id="system",
                    source="test",
                    payload={},
                )
                repository.append(
                    event_type="kernel.plugin.activation.succeeded",
                    actor_id="system",
                    source="test",
                    payload={"plugin_id": "ai.branespace.b"},
                )

            events = read_events_by_type(
                db_path,
                event_types=(
                    "kernel.plugin.activation.succeeded",
                    "kernel.plugin.activation.failed",
                ),
            )

        self.assertEqual(
            [event.event_type for event in events],
            [
                "kernel.plugin.activation.failed",
                "kernel.plugin.activation.succeeded",
            ],
        )

    def test_read_events_by_type_empty_filter_does_not_open_database(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            missing_path = Path(tmpdir) / "missing.sqlite3"

            events = read_events_by_type(missing_path, event_types=())

            self.assertEqual(events, ())
            self.assertFalse(missing_path.exists())

    def test_read_latest_event_sequence_returns_zero_for_empty_ledger(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)
            db_path = database_path(app_home)

            sequence = read_latest_event_sequence(db_path)

        self.assertEqual(sequence, 0)

    def test_read_latest_event_sequence_returns_current_max_sequence(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)
            db_path = database_path(app_home)
            with closing(connect_database(db_path)) as connection:
                store = SQLiteEventStore(connection)
                store.append(
                    event_type="kernel.started",
                    actor_id=None,
                    source="test",
                    payload={"n": 1},
                )
                second = store.append(
                    event_type="kernel.finished",
                    actor_id=None,
                    source="test",
                    payload={"n": 2},
                )

            sequence = read_latest_event_sequence(db_path)

        self.assertEqual(sequence, second.sequence)

    def test_read_events_by_type_after_filters_sequence_type_limit_and_order(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)
            db_path = database_path(app_home)
            with closing(connect_database(db_path)) as connection:
                repository = SQLiteEventStore(connection)
                repository.append(
                    event_type="target", actor_id=None, source="test", payload={"n": 1}
                )
                repository.append(
                    event_type="other", actor_id=None, source="test", payload={"n": 2}
                )
                repository.append(
                    event_type="target", actor_id=None, source="test", payload={"n": 3}
                )
                repository.append(
                    event_type="target", actor_id=None, source="test", payload={"n": 4}
                )
                repository.append(
                    event_type="target", actor_id=None, source="test", payload={"n": 5}
                )

            events = read_events_by_type_after(
                db_path,
                event_type="target",
                after_sequence=1,
                limit=2,
            )

        self.assertEqual([event.payload["n"] for event in events], [3, 4])

    def test_read_events_by_type_after_missing_database_raises_without_creating_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "missing.sqlite3"

            with self.assertRaises(EventReadError):
                read_events_by_type_after(
                    db_path,
                    event_type="target",
                    after_sequence=0,
                    limit=1,
                )

            self.assertFalse(db_path.exists())

    def test_read_event_results_by_type_after_returns_row_errors_without_aborting(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)
            db_path = database_path(app_home)
            invalid_event_id = "invalid-target-event"
            raw_payload_json = '{"token":"never-print-this"}'
            with closing(connect_database(db_path)) as connection:
                valid_event = SQLiteEventStore(connection).append(
                    event_type="target",
                    actor_id=None,
                    source="test",
                    payload={"n": 1},
                )
                connection.execute(
                    """
                    INSERT INTO events (id, event_type, actor_id, source, payload_json)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        invalid_event_id,
                        "target",
                        None,
                        "test",
                        raw_payload_json,
                    ),
                )
                invalid_row = connection.execute(
                    """
                    SELECT sequence, created_at
                    FROM events
                    WHERE id = ?
                    """,
                    (invalid_event_id,),
                ).fetchone()

            results = read_event_results_by_type_after(
                db_path,
                event_type="target",
                after_sequence=0,
                limit=10,
            )

        self.assertEqual(len(results), 2)
        self.assertEqual(results[0].event, valid_event)
        self.assertIsNone(results[0].error)
        self.assertIsNone(results[1].event)
        self.assertEqual(results[1].sequence, invalid_row["sequence"])
        self.assertEqual(results[1].event_id, invalid_event_id)
        self.assertEqual(results[1].created_at, invalid_row["created_at"])
        self.assertIn("payload must not contain raw secret values", results[1].error or "")
        self.assertLessEqual(len(results[1].error or ""), 200)
        self.assertNotIn("never-print-this", repr(results))
        self.assertNotIn("token", repr(results))
        self.assertNotIn(raw_payload_json, repr(results))

    def test_read_event_results_by_types_after_reads_multiple_types_in_sequence_order(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)
            db_path = database_path(app_home)
            invalid_event_id = "invalid-permission-event"
            raw_payload_json = '{"token":"never-print-this"}'
            with closing(connect_database(db_path)) as connection:
                store = SQLiteEventStore(connection)
                store.append(
                    event_type="kernel.permission.granted",
                    actor_id="grant-user",
                    source="kernel.permissions",
                    payload={
                        "caller_plugin_id": "core.chat",
                        "capability_name": "filesystem.write",
                        "risk_class": "high",
                    },
                )
                ignored = store.append(
                    event_type="kernel.unrelated",
                    actor_id=None,
                    source="test",
                    payload={"n": 1},
                )
                revoked = store.append(
                    event_type="kernel.permission.revoked",
                    actor_id="revoke-user",
                    source="kernel.permissions",
                    payload={
                        "caller_plugin_id": "core.chat",
                        "capability_name": "filesystem.write",
                        "risk_class": "high",
                    },
                )
                connection.execute(
                    """
                    INSERT INTO events (id, event_type, actor_id, source, payload_json)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        invalid_event_id,
                        "kernel.permission.granted",
                        None,
                        "kernel.permissions",
                        raw_payload_json,
                    ),
                )
                invalid_row = connection.execute(
                    """
                    SELECT sequence, created_at
                    FROM events
                    WHERE id = ?
                    """,
                    (invalid_event_id,),
                ).fetchone()

            results = read_event_results_by_types_after(
                db_path,
                event_types=(
                    "kernel.permission.granted",
                    "kernel.permission.revoked",
                ),
                after_sequence=0,
                limit=10,
            )

        self.assertEqual(len(results), 3)
        self.assertEqual(results[0].event.event_type, "kernel.permission.granted")
        self.assertEqual(results[1].event, revoked)
        self.assertGreater(results[1].sequence, ignored.sequence)
        self.assertIsNone(results[2].event)
        self.assertEqual(results[2].event_id, invalid_event_id)
        self.assertEqual(results[2].event_type, "kernel.permission.granted")
        self.assertEqual(results[2].sequence, invalid_row["sequence"])
        self.assertIn("payload must not contain raw secret values", results[2].error or "")
        self.assertNotIn("never-print-this", repr(results))
        self.assertNotIn("token", repr(results))
        self.assertNotIn(raw_payload_json, repr(results))

    def test_read_event_results_by_types_after_applies_after_sequence_and_limit(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)
            db_path = database_path(app_home)
            with closing(connect_database(db_path)) as connection:
                store = SQLiteEventStore(connection)
                first = store.append(
                    event_type="target.a",
                    actor_id=None,
                    source="test",
                    payload={"n": 1},
                )
                second = store.append(
                    event_type="target.b",
                    actor_id=None,
                    source="test",
                    payload={"n": 2},
                )
                third = store.append(
                    event_type="target.a",
                    actor_id=None,
                    source="test",
                    payload={"n": 3},
                )

            results = read_event_results_by_types_after(
                db_path,
                event_types=("target.a", "target.b"),
                after_sequence=first.sequence,
                limit=1,
            )

        self.assertEqual([result.event for result in results], [second])
        self.assertNotEqual(results[0].event, third)

    def test_read_event_results_by_types_after_empty_filter_does_not_open_database(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "missing.sqlite3"

            results = read_event_results_by_types_after(
                db_path,
                event_types=(),
                after_sequence=0,
                limit=1,
            )

            self.assertEqual(results, ())
            self.assertFalse(db_path.exists())

    def test_read_event_results_by_types_after_rejects_empty_event_type(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "missing.sqlite3"

            with self.assertRaises(EventValidationError):
                read_event_results_by_types_after(
                    db_path,
                    event_types=("target", ""),
                    after_sequence=0,
                    limit=1,
                )
            self.assertFalse(db_path.exists())

    def test_read_event_result_by_id_returns_materialized_event(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = initialized_database_path(tmpdir)
            with closing(connect_database(db_path)) as connection:
                event = SQLiteEventStore(connection).append(
                    event_type="kernel.test.event",
                    actor_id="tester",
                    source="tests",
                    payload={"ok": True},
                )

            result = read_event_result_by_id(db_path, event_id=event.id)

        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(result.event_id, event.id)
        self.assertEqual(result.event_type, "kernel.test.event")
        self.assertEqual(result.sequence, event.sequence)
        self.assertIsNotNone(result.event)
        self.assertIsNone(result.error)

    def test_read_event_result_by_id_returns_bounded_error_for_invalid_payload(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = initialized_database_path(tmpdir)
            invalid_event_id = "invalid-payload-event"
            raw_payload_json = '{"token":"never-print-this"}'
            with closing(connect_database(db_path)) as connection:
                connection.execute(
                    """
                    INSERT INTO events (id, event_type, actor_id, source, payload_json)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        invalid_event_id,
                        "kernel.test.event",
                        "tester",
                        "tests",
                        raw_payload_json,
                    ),
                )

            result = read_event_result_by_id(db_path, event_id=invalid_event_id)

        self.assertIsNotNone(result)
        assert result is not None
        self.assertIsNone(result.event)
        self.assertIsNotNone(result.error)
        self.assertNotIn("{", result.error or "")

    def test_read_event_result_by_id_returns_none_for_missing_event(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = initialized_database_path(tmpdir)

            result = read_event_result_by_id(db_path, event_id="missing-event")

        self.assertIsNone(result)

    def test_store_lists_events_by_type_on_existing_connection(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            connection = self.open_initialized_connection(tmpdir)
            with closing(connection):
                repository = SQLiteEventStore(connection)
                repository.append(
                    event_type="kernel.plugin.activation.failed",
                    actor_id="system",
                    source="test",
                    payload={"plugin_id": "ai.branespace.a"},
                )
                repository.append(
                    event_type="kernel.unrelated",
                    actor_id="system",
                    source="test",
                    payload={},
                )
                repository.append(
                    event_type="kernel.plugin.activation.succeeded",
                    actor_id="system",
                    source="test",
                    payload={"plugin_id": "ai.branespace.b"},
                )

                self.assertTrue(hasattr(repository, "list_events_by_type"))
                events = repository.list_events_by_type(
                    event_types=(
                        "kernel.plugin.activation.succeeded",
                        "kernel.plugin.activation.failed",
                    ),
                )

            self.assertEqual(
                [event.event_type for event in events],
                [
                    "kernel.plugin.activation.failed",
                    "kernel.plugin.activation.succeeded",
                ],
            )

    def test_payload_is_stored_as_canonical_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            connection = self.open_initialized_connection(tmpdir)
            with closing(connection):
                repository = SQLiteEventStore(connection)

                event = repository.append(
                    event_type="payload.test",
                    actor_id="system",
                    source="test",
                    payload={"b": 2, "a": 1},
                )
                raw_payload = connection.execute(
                    "SELECT payload_json FROM events WHERE id = ?",
                    (event.id,),
                ).fetchone()[0]

            self.assertEqual(raw_payload, json.dumps({"a": 1, "b": 2}, separators=(",", ":")))

    def test_payload_arrays_remain_json_list_shaped_when_read(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            connection = self.open_initialized_connection(tmpdir)
            with closing(connection):
                repository = SQLiteEventStore(connection)

                event = repository.append(
                    event_type="payload.test",
                    actor_id="system",
                    source="test",
                    payload={
                        "items": [1, 2],
                        "nested": {"items": [{"value": "a"}, {"value": "b"}]},
                    },
                )

                with self.assertRaises(AttributeError):
                    event.payload["items"].append(3)
                with self.assertRaises(TypeError):
                    event.payload["nested"]["items"][0]["value"] = "changed"

            self.assertEqual(
                event.payload,
                {
                    "items": [1, 2],
                    "nested": {"items": [{"value": "a"}, {"value": "b"}]},
                },
            )

    def test_events_are_append_only_at_database_boundary(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            connection = self.open_initialized_connection(tmpdir)
            with closing(connection):
                repository = SQLiteEventStore(connection)
                event = repository.append(
                    event_type="kernel.started",
                    actor_id="system",
                    source="test",
                    payload={"ok": True},
                )

                with self.assertRaisesRegex(sqlite3.IntegrityError, "append-only"):
                    connection.execute(
                        "UPDATE events SET event_type = ? WHERE id = ?",
                        ("kernel.changed", event.id),
                    )
                with self.assertRaisesRegex(sqlite3.IntegrityError, "append-only"):
                    connection.execute("DELETE FROM events WHERE id = ?", (event.id,))

                events = repository.list_events()

            self.assertEqual(events, (event,))

    def test_invalid_payload_is_rejected_without_writing_event(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            connection = self.open_initialized_connection(tmpdir)
            with closing(connection):
                repository = SQLiteEventStore(connection)

                with self.assertRaises(EventValidationError):
                    repository.append(
                        event_type="bad.payload",
                        actor_id="system",
                        source="test",
                        payload={"not_json": object()},
                    )

                events = repository.list_events()

            self.assertEqual(events, ())

    def test_raw_secret_payload_is_rejected_without_writing_event(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            connection = self.open_initialized_connection(tmpdir)
            with closing(connection):
                repository = SQLiteEventStore(connection)

                invalid_payloads = (
                    {"api_key": "sk-raw-secret"},
                    {"auth": {"token": "raw-token"}},
                    {"auth": {"api_key": {"secret_ref": "local:"}}},
                )
                for payload in invalid_payloads:
                    with self.subTest(payload=payload), self.assertRaises(EventValidationError):
                        repository.append(
                            event_type="secret.payload",
                            actor_id="system",
                            source="test",
                            payload=payload,
                        )

                events = repository.list_events()

            self.assertEqual(events, ())

    def test_secret_reference_payload_is_allowed(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            connection = self.open_initialized_connection(tmpdir)
            with closing(connection):
                repository = SQLiteEventStore(connection)

                event = repository.append(
                    event_type="secret.payload",
                    actor_id="system",
                    source="test",
                    payload={"api_key": {"secret_ref": "local:openai-api-key"}},
                )

            self.assertEqual(event.payload, {"api_key": {"secret_ref": "local:openai-api-key"}})

    def test_non_string_payload_keys_are_rejected_without_writing_event(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            connection = self.open_initialized_connection(tmpdir)
            with closing(connection):
                repository = SQLiteEventStore(connection)

                for payload in ({1: "integer key"}, {"nested": {1: "integer key"}}):
                    with self.subTest(payload=payload), self.assertRaises(EventValidationError):
                        repository.append(
                            event_type="bad.payload",
                            actor_id="system",
                            source="test",
                            payload=payload,
                        )

                events = repository.list_events()

            self.assertEqual(events, ())

    def test_actor_id_must_be_none_or_non_padded_non_empty_string(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            connection = self.open_initialized_connection(tmpdir)
            with closing(connection):
                repository = SQLiteEventStore(connection)

                for actor_id in ("", " user ", 42):
                    with self.subTest(actor_id=actor_id), self.assertRaises(EventValidationError):
                        repository.append(
                            event_type="kernel.started",
                            actor_id=actor_id,  # type: ignore[arg-type]
                            source="test",
                            payload={},
                        )

                system_event = repository.append(
                    event_type="kernel.started",
                    actor_id="system",
                    source="test",
                    payload={},
                )
                anonymous_event = repository.append(
                    event_type="kernel.started",
                    actor_id=None,
                    source="test",
                    payload={},
                )

                events = repository.list_events()

            self.assertEqual(system_event.actor_id, "system")
            self.assertIsNone(anonymous_event.actor_id)
            self.assertEqual(events, (system_event, anonymous_event))

    def test_actor_id_shape_is_enforced_at_database_boundary(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            connection = self.open_initialized_connection(tmpdir)
            with closing(connection):
                for actor_id in ("", " user "):
                    with self.subTest(actor_id=actor_id), self.assertRaises(sqlite3.IntegrityError):
                        connection.execute(
                            """
                            INSERT INTO events (id, event_type, actor_id, source, payload_json)
                            VALUES (?, ?, ?, ?, ?)
                            """,
                            (f"event-{actor_id!r}", "kernel.started", actor_id, "test", "{}"),
                        )

    def test_event_type_and_source_are_required(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            connection = self.open_initialized_connection(tmpdir)
            with closing(connection):
                repository = SQLiteEventStore(connection)

                cases = (
                    {"event_type": "", "source": "test"},
                    {"event_type": " kernel.started ", "source": "test"},
                    {"event_type": "kernel.started", "source": ""},
                    {"event_type": "kernel.started", "source": " test "},
                )
                for case in cases:
                    with self.subTest(case=case), self.assertRaises(EventValidationError):
                        repository.append(
                            event_type=case["event_type"],
                            actor_id="system",
                            source=case["source"],
                            payload={},
                        )

                events = repository.list_events()

            self.assertEqual(events, ())

    def open_initialized_connection(self, tmpdir: str):
        app_home = ensure_home(Path(tmpdir) / ".branespace")
        initialize_database(app_home)
        return connect_database(database_path(app_home))


def initialized_database_path(tmpdir: str) -> Path:
    app_home = Path(tmpdir) / "home"
    ensure_home(app_home)
    initialize_database(app_home)
    return database_path(app_home)


if __name__ == "__main__":
    unittest.main()
