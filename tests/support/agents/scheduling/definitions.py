"""Schedule-owned metadata: real native constraints, captured history and replay."""

from uuid import uuid4

from branespace.kernel.domain.agents.scheduling.records import ScheduleConflict
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.substrate.objects import ObjectId


def schedule_definition_payload(command, *, title, once=False):
    return dict(
        title=title,
        provider_id="test.calendar",
        conversation_mode="new",
        family="ordinary",
        rule=dict(
            frequency="once" if once else "hourly",
            timezone="Europe/Prague",
            hour=9,
            minute=31,
            weekday=4,
            monthday=17,
            once_at="2030-01-01T00:00:00Z" if once else "",
        ),
        submission=dict(
            preset_id=command.preset_id,
            preset_revision=command.preset_revision,
            goal=[dict(type="text", text="Synthetic scheduled command")],
        ),
    )


class ScheduleDefinitionContract:
    def schedule_definition(self, *, title="Relational scheduled task", once=False):
        from tests.support.substrate.structured_content import create_managed_command

        if not hasattr(self, "_schedule_model"):
            with self.provider.session() as session, session.transaction() as scope:
                self._schedule_model = create_managed_command(session, scope)

        return schedule_definition_payload(self._schedule_model, title=title, once=once)

    def capture_schedule(self, definition, *, previous=None, schedule_id=None):
        with self.provider.session() as session, session.transaction() as scope:
            saved = session.schedules.save(
                schedule_id or (str(uuid4()) if previous is None else previous.schedule_id),
                canonical_json_bytes(definition),
                state="paused",
                next_at=None,
                previous=previous,
                scope=scope,
            )
        if previous is None:
            self.addCleanup(self.retire_schedule_fixture, saved.schedule_id)
        return saved

    def retire_schedule_fixture(self, schedule_id):
        with self.provider.session() as session, session.transaction() as scope:
            current = session.schedules.get(schedule_id)
            if current is not None and current.state != "deleted":
                session.schedules.put(
                    current.advance(state="deleted"), previous=current, scope=scope
                )

    def read_schedule(self, saved):
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            return session.schedules.definition_content(saved.definition_id)

    def test_schedule_metadata_retains_revisions_and_rebuilds_native_fields(self):
        first_body = self.schedule_definition(title="  " + "🧠" * 156 + "  ")
        first = self.capture_schedule(first_body)
        same = self.capture_schedule(first_body, previous=first)
        changed_body = self.schedule_definition(title="Once in Ostrava 🌦️", once=True)
        changed_body.update(conversation_mode="reuse")
        latest = self.capture_schedule(changed_body, previous=same)
        for value, expected in ((first, first_body), (same, first_body), (latest, changed_body)):
            self.assertEqual(self.read_schedule(value), expected)
        object_id = ObjectId.from_bytes(canonical_json_bytes(changed_body)).value
        # Intact immutable JSON cannot conceal a wrong typed projection.
        with self.provider.session() as session, session.transaction():
            self.native_update(
                session, "scheduled_definition_metadata", "title", "Changed", "object_id", object_id
            )
        with self.assertRaises(ScheduleConflict):
            self.read_schedule(latest)
        with self.provider.session() as session, session.transaction() as scope:
            session.schedules.rebuild(scope=scope)
        for value, expected in ((first, first_body), (same, first_body), (latest, changed_body)):
            self.assertEqual(self.read_schedule(value), expected)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.schedules.get(latest.schedule_id), latest)
        self.assertFalse((self.home / "objects").exists())

    def test_schedule_metadata_native_constraints_protect_shape_and_custody(self):
        definition = self.schedule_definition(once=True)
        saved = self.capture_schedule(definition)
        object_id = ObjectId.from_bytes(canonical_json_bytes(definition)).value
        for column, value in (
            ("hour", 24),
            ("minute", 60),
            ("weekday", 7),
            ("monthday", 0),
            ("frequency", "never"),
            ("conversation_mode", "other"),
            ("title", ""),
            ("provider_id", ""),
            ("timezone", ""),
            ("once_at", None),
            ("once_at", "nonsense"),
        ):
            with (
                self.subTest(column=column),
                self.provider.session() as session,
                self.assertRaises(getattr(self, "check_constraint_error", self.constraint_error)),
                session.transaction(),
            ):
                self.native_update(
                    session, "scheduled_definition_metadata", column, value, "object_id", object_id
                )
        with (
            self.provider.session() as session,
            self.assertRaises(self.constraint_error),
            session.transaction(),
        ):
            self.native_delete(session, "scheduled_definition_metadata", "object_id", object_id)
        with (
            self.provider.session() as session,
            self.assertRaises(self.constraint_error),
            session.transaction(),
        ):
            self.native_update(
                session,
                "scheduled_definition_metadata",
                "object_id",
                "f" * 64,
                "object_id",
                object_id,
            )
        self.assertEqual(self.read_schedule(saved), definition)

    def test_schedule_metadata_rollback_and_admission_leave_no_partial_parent(self):
        definition = self.schedule_definition()
        raw = canonical_json_bytes(definition)
        object_id = ObjectId.from_bytes(raw)
        identity = str(uuid4())
        with (
            self.assertRaises(LookupError),
            self.provider.session() as session,
            session.transaction() as scope,
        ):
            session.schedules.save(identity, raw, state="paused", next_at=None, scope=scope)
            raise LookupError("Synthetic schedule writer abort")
        self.assertEqual(self.body_count(object_id), 0)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(session.schedules.get(identity))
            self.assertIsNone(session.branes.get_brane(identity))
        for body in (
            definition | {"title": "x" * 161},
            definition | {"rule": definition["rule"] | {"hour": True}},
            definition | {"rule": definition["rule"] | {"once_at": "2030-01-01T00:00:00Z"}},
            definition | {"unexpected": "field"},
            definition | {"family": []},
            definition | {"rule": definition["rule"] | {"frequency": []}},
        ):
            with self.provider.session() as session, session.transaction() as scope:
                with self.assertRaises(ValueError):
                    session.schedules.save(
                        identity,
                        canonical_json_bytes(body),
                        state="paused",
                        next_at=None,
                        scope=scope,
                    )
                self.assertIsNone(session.branes.get_brane(identity))
        saved = self.capture_schedule(definition, schedule_id=identity)
        self.assertEqual(self.read_schedule(saved), definition)

    def test_scheduled_definition_uses_selected_database_without_files(self):
        from datetime import UTC, datetime
        from types import SimpleNamespace
        from unittest.mock import patch

        from branespace.app.services.agents.scheduling.service import ScheduledTasks
        from branespace.app.services.agents.sessions.personal.storage import (
            PersonalExecutionStorage,
        )
        from branespace.app.services.governance.identity.local import (
            initialize_local_identity_in_session,
        )
        from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore

        with self.provider.session() as session, session.transaction() as scope:
            initialize_local_identity_in_session(session, scope=scope)
        tasks = ScheduledTasks(
            self.home,
            SimpleNamespace(next=lambda *_: "2030-01-01T00:00:00Z"),
            execution=PersonalExecutionStorage(self.provider),
            clock=lambda: datetime(2026, 10, 16, tzinfo=UTC),
        )
        definition = {
            "title": "Native database schedule",
            "provider_id": "test.calendar",
            "conversation_mode": "new",
            "family": "ordinary",
            "rule": {
                "frequency": "once",
                "timezone": "UTC",
                "hour": 0,
                "minute": 0,
                "weekday": 0,
                "monthday": 1,
                "once_at": "2030-01-01T00:00:00Z",
            },
            "submission": {
                "preset_id": "preset_" + "a" * 32,
                "preset_revision": "rev_" + "b" * 32,
                "goal": [{"type": "text", "text": "Scheduled native command"}],
            },
        }
        definition["submission"] = self.schedule_definition()["submission"]
        with patch.object(LocalObjectStore, "put", side_effect=AssertionError("file write")):
            first = tasks.save(
                schedule_id=str(uuid4()), expected_revision=0, definition=definition, active=True
            )[0]
            self.assertEqual(tasks.definition(first["definition_id"]), definition)
        self.assertFalse((self.home / "objects").exists())

    def test_database_enforces_schedule_parent_content_and_current_definition(self):
        from branespace.kernel.domain.agents.scheduling.records import Occurrence

        first_definition = self.schedule_definition(title="First")
        other_definition = self.schedule_definition(title="Other")
        with self.provider.session() as session, session.transaction() as scope:
            first = session.schedules.save(
                str(uuid4()),
                canonical_json_bytes(first_definition),
                state="paused",
                next_at=None,
                scope=scope,
            )
            other = session.schedules.save(
                str(uuid4()),
                canonical_json_bytes(other_definition),
                state="paused",
                next_at=None,
                scope=scope,
            )
            occurrence = session.schedules.put(
                Occurrence(str(uuid4()), first.definition_id, 1, "2030-01-01T00:00:00Z", "claimed"),
                scope=scope,
            )
        for table, column, value, key, selected in (
            (
                "scheduled_task_definitions",
                "schedule_id",
                str(uuid4()),
                "definition_id",
                first.definition_id,
            ),
            (
                "scheduled_task_definitions",
                "content_object_id",
                "a" * 64,
                "definition_id",
                first.definition_id,
            ),
            (
                "scheduled_tasks",
                "definition_id",
                other.definition_id,
                "schedule_id",
                first.schedule_id,
            ),
            (
                "scheduled_occurrences",
                "occurrence_id",
                str(uuid4()),
                "occurrence_id",
                occurrence.occurrence_id,
            ),
        ):
            with (
                self.subTest(table=table, column=column),
                self.provider.session() as session,
                self.assertRaises(self.constraint_error),
                session.transaction(),
            ):
                self.native_update(session, table, column, value, key, selected)
        with (
            self.provider.session() as session,
            self.assertRaises(self.constraint_error),
            session.transaction(),
        ):
            self.native_delete(
                session, "structured_content_references", "brane_id", first.schedule_id
            )
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.schedules.get(first.schedule_id), first)
            self.assertEqual(session.schedules.occurrence(occurrence.occurrence_id), occurrence)
        # Native fixtures may share their disposable namespace between cases.
        # Retire the deliberately ownerless low-level records before an app test.
        with self.provider.session() as session, session.transaction() as scope:
            session.schedules.put(
                occurrence.advance(state="cancelled"), previous=occurrence, scope=scope
            )
            for value in (first, other):
                session.schedules.put(value.advance(state="deleted"), previous=value, scope=scope)

    def test_rejected_schedule_save_leaves_no_partial_parent(self):
        for content, state, due in (
            (b"[]", "paused", None),
            (b"{}", "active", None),
            (b"{}", "paused", "not-a-date"),
            (b"{}", "deleted", None),
        ):
            identity = str(uuid4())
            with self.provider.session() as session, session.transaction() as scope:
                with self.assertRaises(ValueError):
                    session.schedules.save(identity, content, state=state, next_at=due, scope=scope)
                self.assertIsNone(session.branes.get_brane(identity))
                self.assertIsNone(session.schedules.get(identity))
