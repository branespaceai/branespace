"""Correlated event reads preserve the complete selected history and caller snapshot."""

from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    load_migrations,
    run_migrations,
)
from branespace.data_layer.sqlite.substrate.events import store as event_store
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
from branespace.kernel.domain.substrate.events import EventValidationError
from branespace.kernel.domain.substrate.secrets import SECRET_EVENT_SOURCE, SECRET_STORED_EVENT_TYPE


def _event_database(directory):
    path = Path(directory) / "events.sqlite3"
    with closing(connect_database(path)) as connection:
        # This repository boundary needs only the canonical event schema.
        run_migrations(connection, load_migrations())
    return path


class CorrelatedEventHistoryTests(unittest.TestCase):
    def test_matches_full_ledger_filter_without_duplicates_or_type_actor_filter(self):
        with tempfile.TemporaryDirectory() as directory:
            path = _event_database(directory)
            with closing(connect_database(path)) as connection:
                store = SQLiteEventStore(connection)
                rows = [
                    ({"job_id": "another"}, "foreign", None),
                    ({"job_id": "selected-job"}, "job.created", "initiator"),
                    ({"run_id": "selected-run"}, "unexpected.event", "foreign-actor"),
                    ({"job_id": "selected-job", "run_id": "selected-run"}, "both", None),
                    ({"run_id": "selected-run", "job_id": "another"}, "cross-job", "actor"),
                    ({"nested": {"job_id": "selected-job"}}, "nested", None),
                    ({"job_id": ["selected-job"], "run_id": None}, "wrong-types", None),
                ]
                for payload, kind, actor in rows:
                    store.append(event_type=kind, actor_id=actor, source="test", payload=payload)
                expected = tuple(
                    event
                    for event in store.list_events()
                    if event.payload.get("job_id") == "selected-job"
                    or event.payload.get("run_id") == "selected-run"
                )
                with patch.object(
                    event_store, "_decode_event_row", wraps=event_store._decode_event_row
                ) as decode:
                    selected = store.list_events_for_job_or_run(
                        job_id="selected-job", run_id="selected-run"
                    )
                self.assertEqual(selected, expected)
                self.assertEqual(decode.call_count, 4)
                self.assertEqual(
                    tuple(event.event_type for event in selected),
                    ("job.created", "unexpected.event", "both", "cross-job"),
                )
                self.assertEqual(
                    store.list_events_for_job_or_run(job_id="absent", run_id="absent"), ()
                )

    def test_text_identity_comparison_does_not_coerce_json_values(self):
        with tempfile.TemporaryDirectory() as directory:
            path = _event_database(directory)
            with closing(connect_database(path)) as connection:
                store = SQLiteEventStore(connection)
                for value in (1, True, None, [1], {"key": 1}, "1", "[1]", '{"key":1}'):
                    store.append(
                        event_type="fixture",
                        actor_id=None,
                        source="test",
                        payload={"job_id": value, "run_id": value},
                    )
                for identity in ("1", "[1]", '{"key":1}'):
                    with self.subTest(identity=identity):
                        selected = store.list_events_for_job_or_run(
                            job_id=identity, run_id=identity
                        )
                        self.assertEqual(len(selected), 1)
                        self.assertEqual(selected[0].payload["job_id"], identity)
                for invalid in (None, 1, "", " padded "):
                    for key in ("job_id", "run_id"):
                        with (
                            self.subTest(key=key, invalid=invalid),
                            self.assertRaises(EventValidationError),
                        ):
                            store.list_events_for_job_or_run(
                                **{"job_id": "job", "run_id": "run", key: invalid}
                            )

    def test_selected_malformed_payloads_still_use_full_event_validation(self):
        with tempfile.TemporaryDirectory() as directory:
            path = _event_database(directory)
            with closing(connect_database(path)) as connection:
                store = SQLiteEventStore(connection)
                for payload, event_type, source in (
                    ('{"job_id":"selected","job_id":"other"}', "fixture", "test"),
                    ('{"run_id":"selected","other":1,"other":2}', "fixture", "test"),
                    ('{"job_id":"selected"}', SECRET_STORED_EVENT_TYPE, SECRET_EVENT_SOURCE),
                ):
                    with self.subTest(payload=payload):
                        connection.execute("SAVEPOINT malformed")
                        try:
                            connection.execute(
                                "INSERT INTO events (id,event_type,source,payload_json) VALUES (?,?,?,?)",
                                ("malformed", event_type, source, payload),
                            )
                            with self.assertRaises(EventValidationError):
                                store.list_events_for_job_or_run(
                                    job_id="selected", run_id="selected"
                                )
                        finally:
                            connection.execute("ROLLBACK TO malformed")
                            connection.execute("RELEASE malformed")

    def test_unrelated_invalid_domain_record_does_not_block_selected_history(self):
        with tempfile.TemporaryDirectory() as directory:
            path = _event_database(directory)
            with closing(connect_database(path)) as connection:
                store = SQLiteEventStore(connection)
                expected = store.append(
                    event_type="fixture",
                    actor_id=None,
                    source="test",
                    payload={"job_id": "selected"},
                )
                connection.execute(
                    "INSERT INTO events (id,event_type,source,payload_json) VALUES (?,?,?,?)",
                    (
                        "unrelated-invalid",
                        SECRET_STORED_EVENT_TYPE,
                        SECRET_EVENT_SOURCE,
                        '{"job_id":"unrelated"}',
                    ),
                )
                with self.assertRaises(EventValidationError):
                    store.list_events()
                self.assertEqual(
                    store.list_events_for_job_or_run(job_id="selected", run_id="run"), (expected,)
                )
                connection.execute(
                    "INSERT INTO events (id,event_type,source,payload_json) VALUES (?,?,?,?)",
                    ("ambiguous", "fixture", "test", '{"job_id":"unrelated","job_id":"selected"}'),
                )
                # Indexed correlation is not a global corruption audit. This row is
                # not a valid Event: exact materialization must still reject it.
                self.assertEqual(
                    store.list_events_for_job_or_run(job_id="selected", run_id="run"),
                    (expected,),
                )
                with self.assertRaises(EventValidationError):
                    store.get_event("ambiguous")

    def test_read_joins_snapshot_and_observes_append_after_snapshot_ends(self):
        with tempfile.TemporaryDirectory() as directory:
            path = _event_database(directory)
            with (
                closing(connect_database(path)) as connection,
                closing(connect_database(path)) as other,
            ):
                # Disposable WAL fixture permits an actual commit during the read snapshot.
                connection.execute("PRAGMA journal_mode=WAL")
                store = SQLiteEventStore(connection)
                first = store.append(
                    event_type="first", actor_id=None, source="test", payload={"job_id": "job"}
                )
                with sqlite_read_snapshot(connection):
                    self.assertEqual(
                        store.list_events_for_job_or_run(job_id="job", run_id="run"), (first,)
                    )
                    second = SQLiteEventStore(other).append(
                        event_type="later", actor_id=None, source="test", payload={"run_id": "run"}
                    )
                    self.assertEqual(
                        store.list_events_for_job_or_run(job_id="job", run_id="run"), (first,)
                    )
                    self.assertTrue(connection.in_transaction)
                self.assertFalse(connection.in_transaction)
                self.assertEqual(
                    store.list_events_for_job_or_run(job_id="job", run_id="run"), (first, second)
                )
                connection.execute("SAVEPOINT rolled_back")
                store.append(
                    event_type="discarded", actor_id=None, source="test", payload={"job_id": "job"}
                )
                self.assertEqual(
                    len(store.list_events_for_job_or_run(job_id="job", run_id="run")), 3
                )
                connection.execute("ROLLBACK TO rolled_back")
                connection.execute("RELEASE rolled_back")
                self.assertEqual(
                    store.list_events_for_job_or_run(job_id="job", run_id="run"), (first, second)
                )


if __name__ == "__main__":
    unittest.main()
