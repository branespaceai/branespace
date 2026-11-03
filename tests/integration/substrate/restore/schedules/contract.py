"""Exact historical schedule content belongs to the selected database archive."""

import tempfile
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID, uuid5

from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from tests.integration.agents.pending_inputs.test_scheduled_tasks import (
    ScheduledTaskTests,
    SelectedSchedulingContract,
)


class ScheduleBackupContract:
    def prepare_schedules(self):
        self.schedule_fixture = SimpleNamespace(provider=self.storage, home=self.home)
        SelectedSchedulingContract.prepare_schedule(self.schedule_fixture)
        self.schedule = self.schedule_fixture.schedule
        self.service = self.schedule_fixture.service

    def save(self):
        return ScheduledTaskTests.save(self.schedule_fixture)

    def edit(self, task):
        return self.service.save(
            schedule_id=self.schedule,
            expected_revision=task["revision"],
            active=True,
            definition={**task["definition"], "title": "Revised scheduled task"},
        )[0]

    def mutate(self, statement, values):
        with self.storage.session() as session, session.transaction():
            self.fixture_execute(session, statement, values)

    def require_rejected(self):
        with self.assertRaises(CoreStorageUnavailable), self.snapshot() as snapshot:
            self.capture_roster(snapshot)

    def test_active_edited_and_deleted_schedules_are_database_only(self):
        first = self.save()
        second = self.edit(first)
        # Deleting a task retains both historical definitions in the native backup.
        self.service.control(
            schedule_id=self.schedule,
            expected_revision=second["revision"],
            action="delete",
        )
        with self.snapshot() as snapshot:
            self.assertEqual(self.capture_roster(snapshot), ())

    def test_active_schedule_is_database_only(self):
        self.save()
        with self.snapshot() as snapshot:
            self.assertEqual(self.capture_roster(snapshot), ())

    def test_missing_historical_relation_cannot_be_ignored(self):
        first = self.save()
        self.edit(first)
        relation = str(uuid5(UUID(self.schedule), "definition:" + first["definition_id"]))
        self.mutate("DELETE FROM relation_participants WHERE relation_id=?", (relation,))
        self.mutate("DELETE FROM relations WHERE id=?", (relation,))
        self.require_rejected()

    def test_missing_historical_definition_projection_cannot_be_ignored(self):
        first = self.save()
        self.edit(first)
        self.mutate(
            "DELETE FROM scheduled_task_definitions WHERE definition_id=?",
            (first["definition_id"],),
        )
        self.require_rejected()

    def test_changed_historical_fields_cannot_be_ignored(self):
        first = self.save()
        with self.service.transaction(readonly=True) as store:
            object_id = store.definition(first["definition_id"])["content_object_id"]
        self.edit(first)
        self.mutate(
            "UPDATE scheduled_definition_metadata SET title=? WHERE object_id=?",
            ("Tampered historical instruction", object_id),
        )
        self.require_rejected()

    def test_missing_private_owner_cannot_be_ignored(self):
        self.save()
        self.mutate("DELETE FROM resource_ownerships WHERE resource_id=?", (self.schedule,))
        self.require_rejected()

    def test_unexpected_object_relation_is_still_rejected(self):
        self.save()
        with self.storage.session() as session, session.transaction():
            from uuid import uuid4

            from branespace.kernel.domain.substrate.branes import (
                RelationParticipant,
                RelationTargetType,
            )

            event = session.events.append(
                event_type="fixture.unknown", source="fixture", actor_id=None, payload={}
            )
            session.relations.create_relation(
                relation_id=str(uuid4()),
                relation_type="fixture.unknown",
                source_event_id=event.id,
                participants=(
                    RelationParticipant("source", RelationTargetType.BRANE, self.schedule, 1),
                    RelationParticipant(
                        "content", RelationTargetType.OBJECT, "sha256:" + "a" * 64, 2
                    ),
                ),
            )
        self.require_rejected()


class NativeScheduleBackupContract(ScheduleBackupContract):
    def setUp(self):
        super().setUp()
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        self.home.mkdir()
        self.storage = self.provider()
        self.prepare_schedules()

    @contextmanager
    def snapshot(self):
        history = self.enroll()
        namespace = self.bound_namespace(history)
        departed = namespace.drain()
        with (
            namespace.capture(expected_history=history, departed=departed) as lease,
            lease.snapshot() as snapshot,
        ):
            yield snapshot


def verify_native_schedule_heads(test, *, dialect, runtime, operator):
    """Actual native head maintenance/protection; caller owns the disposable schema."""
    import json
    from importlib import import_module
    from uuid import uuid4

    from tests.integration.relevance.performance.message_cardinality import (
        _begin,
        _bind,
        _commit,
        _execute,
        _rollback,
        _row,
        _savepoint,
    )

    driver = {
        "postgresql": "psycopg",
        "mysql": "pymysql",
        "oracle": "oracledb",
        "sqlserver": "pyodbc",
    }
    native_error = getattr(
        import_module(driver[dialect]), "MySQLError" if dialect == "mysql" else "Error"
    )
    due = "2026-10-31T12:00:00.000Z"
    key = str(uuid4())

    def append(connection, value_id, *, state="active", kind="schedule", **values):
        event_id = str(uuid4())
        payload = {
            kind + "_id": value_id,
            "state": state,
            "next_at" if kind == "schedule" else "due_at": due,
            **values,
        }
        arguments = {
            "id": event_id,
            "kind": "kernel.scheduling." + kind,
            "payload": json.dumps(payload),
        }
        _execute(
            connection,
            dialect,
            "INSERT INTO events(id,event_type,actor_id,source,payload_json) VALUES("
            + _bind(dialect, "id")
            + ","
            + _bind(dialect, "kind")
            + ",'fixture.wrong_actor','fixture.wrong_source',"
            + _bind(dialect, "payload")
            + ")",
            arguments,
        )
        return event_id

    def head(connection, value_id=key):
        return _row(
            connection,
            dialect,
            "SELECT latest_event_id,event_sequence,state FROM scheduled_current_events "
            "WHERE kind='schedule' AND record_id=" + _bind(dialect, "key"),
            {"key": value_id},
        )

    with runtime() as connection:
        _begin(connection, dialect)
        first = append(connection, key, revision=999)
        _commit(connection, dialect)
        original = head(connection)
        test.assertEqual(original["latest_event_id"], first)
        _begin(connection, dialect)
        _savepoint(connection, dialect)
        second = append(connection, key, state="paused", revision=1)
        test.assertEqual(head(connection)["latest_event_id"], second)
        test.assertGreater(head(connection)["event_sequence"], original["event_sequence"])
        _savepoint(connection, dialect, rollback=True)
        test.assertEqual(head(connection), original)
        append(connection, key, state="completed")
        _rollback(connection, dialect)
        test.assertEqual(head(connection), original)
        for statement in (
            "UPDATE scheduled_current_events SET state='paused'",
            "DELETE FROM scheduled_current_events",
            "INSERT INTO scheduled_current_events SELECT * FROM scheduled_current_events",
        ):
            _begin(connection, dialect)
            try:
                with test.assertRaises(native_error):
                    _execute(connection, dialect, statement)
            finally:
                _rollback(connection, dialect)
            test.assertEqual(head(connection), original)

    with operator() as connection:
        _begin(connection, dialect)
        _execute(
            connection,
            dialect,
            "DELETE FROM scheduled_current_events WHERE kind='schedule' AND record_id="
            + _bind(dialect, "key"),
            {"key": key},
        )
        try:
            with test.assertRaises(native_error):
                append(connection, key)
        finally:
            _rollback(connection, dialect)
        test.assertEqual(head(connection), original)
        before = _row(connection, dialect, "SELECT COUNT(*) AS n FROM events")["n"]
        _begin(connection, dialect)
        for value in (None, "null", 0, "0", "", [], {}):
            append(connection, value)
        malformed = _row(
            connection,
            dialect,
            "SELECT COUNT(*) AS n FROM scheduled_current_events WHERE kind='schedule' AND "
            "(record_id IS NULL OR record_id<>" + _bind(dialect, "key") + ")",
            {"key": key},
        )["n"]
        test.assertEqual(malformed, 6 if dialect == "postgresql" else 1)
        test.assertEqual(
            _row(connection, dialect, "SELECT COUNT(*) AS n FROM events")["n"], before + 7
        )
        _rollback(connection, dialect)

    if dialect == "postgresql":
        with runtime() as connection:
            _begin(connection, dialect)
            long_key = "ż" * 4096
            long_state = "s" * 4096
            appended = append(
                connection,
                long_key,
                state=long_state,
                next_at=due + "x" * 4096,
                definition_id="d" * 4096,
                turn_id="t" * 4096,
            )
            test.assertEqual(head(connection, long_key)["latest_event_id"], appended)
            test.assertEqual(head(connection, long_key)["state"], long_state)
            boundary_key = str(uuid4())
            append(connection, boundary_key, next_at=due + "x" * 4096)
            test.assertEqual(
                _row(
                    connection,
                    dialect,
                    "SELECT COUNT(*) AS n FROM scheduled_current_events WHERE kind='schedule' "
                    "AND record_id=%(key)s AND left(state,64)='active' AND state='active' "
                    "AND left(ordering,64)<=%(due)s AND ordering<=%(due)s",
                    {"key": boundary_key, "due": due},
                )["n"],
                0,
            )
            _rollback(connection, dialect)
