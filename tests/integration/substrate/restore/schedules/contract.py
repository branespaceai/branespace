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
