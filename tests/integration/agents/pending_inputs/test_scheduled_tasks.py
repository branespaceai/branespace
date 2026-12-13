"""Durable future inputs: real SQLite, canonical replay and concurrent admission."""

import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.scheduling.service import ScheduledTasks
from branespace.kernel.domain.agents.scheduling.contract import timestamp, utc_time
from branespace.kernel.domain.agents.scheduling.records import ScheduleConflict
from tests.support.agents.runs.session_service import (
    AUTHORITY_SCOPE,
    CORE_PLUGIN_SOURCE_ROOT,
    configured_service,
)


class Calendar:
    def next(self, provider, rule, after):
        if rule["frequency"] == "once":
            return rule["once_at"] if rule["once_at"] > after else None
        return timestamp(utc_time(after) + timedelta(hours=1))


def selected_availability_provider(service):
    from dataclasses import replace

    provider = service.execution.provider
    with provider.session(readonly=True) as session, session.read_snapshot():
        history = session.history.current()
    return replace(provider, expected_history=history)


class ScheduledTaskTests(unittest.TestCase):
    def test_calendar_history_change_cannot_advance_in_the_replacement_history(self):
        from tests.support.agents.scheduling.history import (
            calendar_history_change_does_not_pause_new_history,
        )

        calendar_history_change_does_not_pause_new_history(self, advance=True)

    def test_generic_initial_provider_claim_keeps_its_observed_history(self):
        from tests.support.agents.scheduling.claims import (
            generic_initial_provider_claims_observed_history,
        )

        generic_initial_provider_claims_observed_history(self)

    def test_calendar_history_change_cannot_pause_or_claim_in_the_replacement_history(self):
        from tests.support.agents.scheduling.history import (
            calendar_history_change_does_not_pause_new_history,
        )

        calendar_history_change_does_not_pause_new_history(self)

    def test_fixed_claim_validates_every_historical_active_chunk_before_exclusion(self):
        from tests.support.agents.scheduling.history import historical_chunks_are_complete

        historical_chunks_are_complete(self)

    def test_uncertain_fixed_schedule_commit_never_returns_a_dispatchable_claim(self):
        from tests.support.agents.scheduling.claims import uncertain_commit_is_not_dispatchable

        uncertain_commit_is_not_dispatchable(self)

    def test_fixed_schedule_claim_preserves_canonical_claim_and_busy_skip(self):
        from tests.support.agents.scheduling.claims import preserves_claim_and_busy_skip

        preserves_claim_and_busy_skip(self)

    def test_fixed_schedule_claim_rejects_substitution_and_changed_writer(self):
        from tests.support.agents.scheduling.claims import rejects_substitution_and_changed_writer

        rejects_substitution_and_changed_writer(self)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.sessions, self.profile, self.revision = configured_service(Path(self.tmp.name))
        self.addCleanup(self.sessions.close)
        self.now = datetime(2026, 10, 4, 9, tzinfo=UTC)
        self.service = ScheduledTasks(
            self.sessions.app_home,
            Calendar(),
            execution=self.sessions._execution,
            clock=lambda: self.now,
        )
        self.schedule = str(uuid4())

    def save(self, *, once=False, mode="new"):
        return self.service.save(
            schedule_id=self.schedule,
            expected_revision=0,
            active=True,
            definition=dict(
                title="Morning task",
                provider_id="calendar.fixture",
                rule=dict(
                    frequency="once" if once else "hourly",
                    timezone="Europe/Warsaw",
                    hour=9,
                    minute=0,
                    weekday=0,
                    monthday=1,
                    once_at=timestamp(self.now + timedelta(hours=1)) if once else "",
                ),
                conversation_mode=mode,
                family="ordinary",
                submission=dict(
                    preset_id=self.profile,
                    preset_revision=self.revision,
                    goal=[dict(type="text", text="Hello from the scheduler")],
                ),
            ),
        )[0]

    def due(self):
        self.now += timedelta(hours=1)
        return self.service.claim_due()

    def test_detached_schedule_collection_matches_native_history(self):
        from branespace.kernel.domain.agents.scheduling.collections import (
            ScheduleCollectionRequest,
        )
        from branespace.kernel.domain.substrate.json_values import to_json_compatible

        self.save()
        for after_claim in (False, True):
            expected = self.service.snapshot()
            with self.service.transaction(readonly=True) as store:
                request = ScheduleCollectionRequest(store.context.principal_scope)
                result = store.store.read_collection(request)
            actual = [
                dict(
                    **item.schedule.payload(),
                    definition=to_json_compatible(item.definition),
                    requires_review=not result.definition_is_current(
                        item.definition_event_sequence
                    ),
                    occurrences=[
                        dict(
                            **child.occurrence.payload(),
                            historical=not result.definition_is_current(
                                child.definition_event_sequence
                            ),
                            conversation_deleted=child.conversation_deleted,
                        )
                        for child in item.occurrences
                    ],
                )
                for item in result.schedules
            ]
            self.assertEqual(actual, expected)
            with self.assertRaises(TypeError):
                result.schedules[0].definition["title"] = "changed"
            if not after_claim:
                self.due()

    def test_detached_collection_does_not_hide_missing_occurrence_projection(self):
        from branespace.kernel.domain.agents.scheduling.collections import (
            ScheduleCollectionRequest,
        )

        self.save()
        self.due()
        with self.service.execution.provider.session() as session, session.transaction():
            session._connection.execute("DELETE FROM scheduled_occurrences")
        with self.service.transaction(readonly=True) as store, self.assertRaises(ScheduleConflict):
            store.store.read_collection(ScheduleCollectionRequest(store.context.principal_scope))

    def test_scheduler_availability_includes_canonical_and_projected_work(self):
        provider = selected_availability_provider(self.service)

        def available():
            result = provider.scheduler_work_availability(due_at=timestamp(self.now))
            return result.due, result.active

        self.assertEqual(available(), (False, False))
        self.save()
        self.assertEqual(available(), (False, False))
        self.now += timedelta(hours=1)
        self.assertEqual(available(), (True, False))
        self.service.claim_due()
        self.assertEqual(available(), (False, True))
        with self.service.execution.provider.session() as session, session.transaction():
            session._connection.execute("DELETE FROM scheduled_occurrences")
        self.assertEqual(available(), (False, True))

    def test_native_scheduler_availability_preserves_due_and_active_presence(self):
        provider = selected_availability_provider(self.service)
        available = provider.scheduler_work_availability
        self.assertFalse(available(due_at=timestamp(self.now)).due)
        self.save()
        self.assertFalse(available(due_at=timestamp(self.now)).due)
        self.now += timedelta(hours=1)
        self.assertTrue(available(due_at=timestamp(self.now)).due)
        self.service.claim_due()
        result = available(due_at=timestamp(self.now))
        self.assertFalse(result.due)
        self.assertTrue(result.active)

    def test_idle_observations_do_not_open_writers_or_call_calendar(self):
        self.save()
        with (
            patch.object(self.service, "transaction", wraps=self.service.transaction) as opened,
            patch.object(self.service.planner, "next", side_effect=AssertionError("idle calendar")),
        ):
            self.service.reconcile()
            self.assertEqual(self.service.claim_due(), [])
            self.service.advance_missed()
            self.service.recover()
        self.assertEqual(len(opened.call_args_list), 5)
        self.assertTrue(all(call.kwargs == {"readonly": True} for call in opened.call_args_list))

    def test_definition_revisions_stay_in_database(self):
        from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore

        with patch.object(LocalObjectStore, "put", side_effect=AssertionError("file write")):
            first = self.save()
            changed = {**first["definition"], "title": "Changed task"}
            latest = self.service.save(
                schedule_id=self.schedule,
                expected_revision=first["revision"],
                definition=changed,
                active=True,
            )[0]
        reopened = ScheduledTasks(
            self.service.home,
            Calendar(),
            execution=self.service.execution,
            clock=lambda: self.now,
        )
        from branespace.data_layer.sqlite.substrate.content.store import (
            SQLiteStructuredContentStore,
        )

        with patch.object(
            SQLiteStructuredContentStore,
            "read",
            side_effect=AssertionError("Serialized schedule read"),
        ):
            self.assertEqual(reopened.definition(first["definition_id"]), first["definition"])
            self.assertEqual(reopened.definition(latest["definition_id"]), changed)

    def test_definition_failure_rolls_back_schedule_and_event(self):
        from branespace.app.services.agents.scheduling.storage import PrivateSchedules

        publish = PrivateSchedules.save

        def fail(store, *args, **kwargs):
            publish(store, *args, **kwargs)
            raise RuntimeError("Synthetic failure after schedule body insertion")

        with (
            patch.object(PrivateSchedules, "save", fail),
            self.assertRaises(RuntimeError),
        ):
            self.save()
        self.assertEqual(self.service.snapshot(), [])
        with self.service.transaction(readonly=True) as store:
            self.assertIsNone(store.context.session.branes.get_brane(self.schedule))

    def test_definition_edit_failure_retains_previous_schedule(self):
        from branespace.app.services.agents.scheduling.storage import PrivateSchedules

        first = self.save()
        save = PrivateSchedules.save

        def fail(store, *args, **kwargs):
            save(store, *args, **kwargs)
            raise RuntimeError("Synthetic failure after replacement definition")

        with patch.object(PrivateSchedules, "save", fail), self.assertRaises(RuntimeError):
            self.service.save(
                schedule_id=self.schedule,
                expected_revision=first["revision"],
                definition={**first["definition"], "title": "Aborted replacement"},
                active=True,
            )
        self.assertEqual(self.service.snapshot()[0], first)

    def test_concurrent_tick_reserves_exactly_one_occurrence(self):
        self.save()
        self.now += timedelta(hours=1)
        with ThreadPoolExecutor(max_workers=4) as pool:
            claims = list(pool.map(lambda _: self.service.claim_due(), range(4)))
        self.assertEqual(sum(len(items) for items in claims), 1)
        self.assertEqual(len(self.service.snapshot()[0]["occurrences"]), 1)

    def test_restart_skips_missed_times_and_never_replays_claims(self):
        self.save()
        self.now += timedelta(days=3)
        self.service.recover()
        self.assertEqual(self.service.claim_due(), [])
        self.assertGreater(self.service.snapshot()[0]["next_at"], timestamp(self.now))
        self.assertEqual(len(self.due()), 1)
        self.service.recover()
        task = self.service.snapshot()[0]
        self.assertEqual(task["state"], "paused")
        self.assertEqual(task["occurrences"][0]["state"], "outcome_unknown")
        self.assertEqual(self.service.claim_due(), [])

    def test_one_shot_becomes_visibly_missed(self):
        self.save(once=True)
        self.now += timedelta(hours=2)
        self.service.recover()
        task = self.service.snapshot()[0]
        self.assertEqual(task["state"], "missed")
        self.assertIsNone(task["next_at"])

    def test_overlapping_occurrence_is_skipped(self):
        self.save()
        self.assertEqual(len(self.due()), 1)
        self.assertEqual(self.due(), [])
        self.assertEqual(self.service.snapshot()[0]["occurrences"][0]["state"], "skipped")

    def test_projection_rebuild_restores_definition_and_occurrences(self):
        self.save()
        self.due()
        before = self.service.snapshot()
        with self.service.transaction() as store:
            store.rebuild()
        self.assertEqual(before, self.service.snapshot())

    def test_stale_revision_cannot_resume_or_delete(self):
        task = self.save()
        self.service.control(
            schedule_id=self.schedule, expected_revision=task["revision"], action="pause"
        )
        with self.assertRaises(ScheduleConflict):
            self.service.control(
                schedule_id=self.schedule, expected_revision=task["revision"], action="resume"
            )

    def test_actual_turn_submission_links_occurrence_in_acceptance_transaction(self):
        self.save()
        (occurrence,) = self.due()
        session = self.sessions.create_session(
            command_origin="local.http",
            authority_scope=AUTHORITY_SCOPE,
            idempotency_key="scheduled-test-session",
        ).session
        occurrence = self.service.bind_session(occurrence, session.session_id)
        submission = self.sessions.submit_turn(
            command_origin="local.http",
            authority_scope=AUTHORITY_SCOPE,
            session_id=session.session_id,
            preset_id=self.profile,
            preset_revision=self.revision,
            model_id=None,
            text_blocks=("Hello from the scheduler",),
            idempotency_key="scheduled-" + occurrence.occurrence_id,
        )
        with self.service.transaction() as store:
            recorded = store.occurrence(occurrence.occurrence_id)
        self.assertEqual(recorded.state, "running")
        self.assertEqual(recorded.turn_id, submission.turn.turn_id)
        self.assertEqual(
            self.service.acknowledge(recorded.occurrence_id, recorded.turn_id), recorded
        )

    def test_projection_tampering_is_not_authority(self):
        self.save()
        with self.service.execution.provider.session() as session, session.transaction():
            session._connection.execute("UPDATE scheduled_tasks SET state = 'paused'")
        with self.assertRaises(ScheduleConflict):
            self.service.snapshot()

    def test_full_capacity_skips_instead_of_running_late(self):
        self.save()
        self.now += timedelta(hours=1)
        self.assertEqual(self.service.claim_due(maximum=0), [])
        task = self.service.snapshot()[0]
        self.assertEqual(task["occurrences"][0]["state"], "skipped")
        self.assertGreater(task["next_at"], timestamp(self.now))
        self.assertEqual(self.service.claim_due(), [])

    def test_unavailable_provider_at_restart_pauses_its_task(self):
        from unittest.mock import patch

        self.save()
        self.now += timedelta(hours=2)
        with patch.object(
            self.service.planner, "next", side_effect=RuntimeError("provider stopped")
        ):
            self.service.recover()
        self.assertEqual(self.service.snapshot()[0]["state"], "paused")

    def test_rewinding_projection_to_a_valid_old_event_is_rejected(self):
        saved = self.save()
        with self.service.execution.provider.session() as session, session.transaction():
            old_event = session._connection.execute(
                "SELECT latest_event_id FROM scheduled_tasks"
            ).fetchone()[0]
        self.service.control(
            schedule_id=self.schedule, expected_revision=saved["revision"], action="pause"
        )
        with self.service.execution.provider.session() as session, session.transaction():
            session._connection.execute(
                "UPDATE scheduled_tasks SET state = 'active', revision = 1, latest_event_id = ?",
                (old_event,),
            )
        # Idle ticks select only due work; explicit inspection still validates
        # future tasks, and either side of the due union must expose a rewind.
        self.assertEqual(self.service.claim_due(), [])
        with self.assertRaises(ScheduleConflict):
            self.service.snapshot()
        self.now += timedelta(hours=1)
        with self.assertRaises(ScheduleConflict):
            self.service.claim_due()


class _SelectedSchedulingUniqueContract:
    save = ScheduledTaskTests.save
    due = ScheduledTaskTests.due

    def prepare_schedule(self):
        from branespace.app.services.agents.sessions.personal.storage import (
            PersonalExecutionStorage,
        )
        from branespace.app.services.governance.identity.local import (
            initialize_local_identity_in_session,
        )

        with self.provider.session() as session, session.transaction() as scope:
            initialize_local_identity_in_session(session, scope=scope)
        self.now = datetime(2026, 10, 4, 9, tzinfo=UTC)
        (self.home / "objects").mkdir(exist_ok=True)
        from tests.support.substrate.structured_content import create_managed_command

        with self.provider.session() as session, session.transaction() as scope:
            command = create_managed_command(session, scope)
        self.profile, self.revision = command.preset_id, command.preset_revision
        self.schedule = str(uuid4())
        self.service = ScheduledTasks(
            self.home,
            Calendar(),
            execution=PersonalExecutionStorage(self.provider),
            clock=lambda: self.now,
        )

    def test_selected_schedule_claim_and_restart_do_not_replay(self):
        self.save()
        (claim,) = self.due()
        self.assertEqual(claim.state, "claimed")
        self.service.recover()
        (task,) = self.service.snapshot()
        self.assertEqual(task["state"], "paused")
        self.assertEqual(task["occurrences"][0]["state"], "outcome_unknown")
        self.assertEqual(self.service.claim_due(), [])

    def test_capacity_comes_from_existing_occurrences(self):
        for _ in range(4):
            self.schedule = str(uuid4())
            self.save()
        self.assertEqual(len(self.due()), 4)
        self.schedule = str(uuid4())
        self.save()
        self.assertEqual(self.due(), [])
        with self.service.transaction() as store:
            self.assertEqual(len(store.occurrences(active=True)), 4)

    def test_exact_transaction_scope_is_required(self):
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        with self.provider.session() as first, self.provider.session() as second:
            with first.transaction() as scope, self.assertRaises(TransactionScopeError):
                second.schedules.save(
                    self.schedule, b"{}", state="paused", next_at=None, scope=scope
                )
            with self.assertRaises(TransactionScopeError):
                first.schedules.save(
                    self.schedule, b"{}", state="paused", next_at=None, scope=scope
                )

    def test_missing_active_projection_cannot_release_capacity(self):
        self.save()
        self.due()
        with self.provider.session() as session, session.transaction():
            session._connection.execute("DELETE FROM scheduled_occurrences")
        self.now += timedelta(hours=1)
        self.assertEqual(self.service.claim_due(), [])
        with self.assertRaises(ScheduleConflict):
            self.service.snapshot()

    def test_rebuild_rejects_invalid_canonical_revision(self):
        from branespace.kernel.domain.agents.scheduling.records import SOURCE

        self.save()
        with self.provider.session() as session, session.transaction():
            value = session.schedules.get(self.schedule)
            session.events.append(
                event_type=SOURCE + ".schedule",
                source=SOURCE,
                actor_id="local.node.operator",
                payload=value.payload() | {"revision": value.revision + 2},
            )
        with self.assertRaises(ScheduleConflict), self.service.transaction() as store:
            store.rebuild()

    def test_missing_occurrence_relation_is_rejected(self):
        from uuid import UUID, uuid5

        self.save()
        (claim,) = self.due()
        relation_id = str(uuid5(UUID(claim.occurrence_id), "schedule"))
        with self.provider.session() as session, session.transaction():
            # Explicit disposable corruption, not an application mutation seam.
            marker = "%s" if hasattr(self, "destination") else "?"
            session._connection.execute(
                f"DELETE FROM relation_participants WHERE relation_id = {marker}", (relation_id,)
            )
            session._connection.execute(
                f"DELETE FROM relations WHERE id = {marker}", (relation_id,)
            )
        with self.assertRaises(ScheduleConflict):
            self.service.snapshot()

    def test_foreign_schedule_is_not_disclosed_or_recovered(self):
        self.save()
        with self.provider.session() as session, session.transaction():
            # Remove the exact caller-owned projection in this disposable
            # fixture. Both individual and set readers must prove real owner
            # evidence rather than depend on a mocked per-row lookup method.
            marker = "%s" if hasattr(self, "destination") else "?"
            session._connection.execute(
                f"DELETE FROM resource_ownerships WHERE resource_id = {marker}", (self.schedule,)
            )
        with self.assertRaises(ScheduleConflict):
            self.service.snapshot()
        self.service.recover()
        self.assertEqual(self.service.claim_due(), [])
        self.now += timedelta(hours=1)
        with self.assertRaises(ScheduleConflict):
            self.service.recover()

    test_fixed_schedule_claim_preserves_canonical_claim_and_busy_skip = (
        ScheduledTaskTests.test_fixed_schedule_claim_preserves_canonical_claim_and_busy_skip
    )
    test_fixed_schedule_claim_rejects_substitution_and_changed_writer = (
        ScheduledTaskTests.test_fixed_schedule_claim_rejects_substitution_and_changed_writer
    )
    test_detached_schedule_collection_matches_native_history = (
        ScheduledTaskTests.test_detached_schedule_collection_matches_native_history
    )
    test_native_scheduler_availability_preserves_due_and_active_presence = (
        ScheduledTaskTests.test_native_scheduler_availability_preserves_due_and_active_presence
    )
    test_definition_failure_rolls_back_schedule_and_event = (
        ScheduledTaskTests.test_definition_failure_rolls_back_schedule_and_event
    )
    test_concurrent_tick_reserves_exactly_one_occurrence = (
        ScheduledTaskTests.test_concurrent_tick_reserves_exactly_one_occurrence
    )


class SelectedSchedulingContract(_SelectedSchedulingUniqueContract):
    test_definition_revisions_stay_in_database = (
        ScheduledTaskTests.test_definition_revisions_stay_in_database
    )
    test_definition_edit_failure_retains_previous_schedule = (
        ScheduledTaskTests.test_definition_edit_failure_retains_previous_schedule
    )
    test_restart_skips_missed_times_and_never_replays_claims = (
        ScheduledTaskTests.test_restart_skips_missed_times_and_never_replays_claims
    )
    test_one_shot_becomes_visibly_missed = ScheduledTaskTests.test_one_shot_becomes_visibly_missed
    test_overlapping_occurrence_is_skipped = (
        ScheduledTaskTests.test_overlapping_occurrence_is_skipped
    )
    test_projection_rebuild_restores_definition_and_occurrences = (
        ScheduledTaskTests.test_projection_rebuild_restores_definition_and_occurrences
    )
    test_stale_revision_cannot_resume_or_delete = (
        ScheduledTaskTests.test_stale_revision_cannot_resume_or_delete
    )
    test_full_capacity_skips_instead_of_running_late = (
        ScheduledTaskTests.test_full_capacity_skips_instead_of_running_late
    )
    test_unavailable_provider_at_restart_pauses_its_task = (
        ScheduledTaskTests.test_unavailable_provider_at_restart_pauses_its_task
    )


class SelectedSQLiteScheduledTasks(_SelectedSchedulingUniqueContract, unittest.TestCase):
    def setUp(self):
        from tests.integration.substrate.persistence.test_conversation_storage import (
            SQLiteConversationStorageTests,
        )

        SQLiteConversationStorageTests.setUp(self)
        self.prepare_schedule()

    def reopen(self):
        from tests.integration.substrate.persistence.test_conversation_storage import (
            SQLiteConversationStorageTests,
        )

        return SQLiteConversationStorageTests.reopen(self)


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class SelectedPostgreSQLScheduledTasks(SelectedSchedulingContract, unittest.TestCase):
    def setUp(self):
        from tests.integration.substrate.persistence.test_conversation_storage import (
            PostgreSQLConversationStorageTests,
        )

        PostgreSQLConversationStorageTests.setUp(self)
        self.prepare_schedule()

    def reopen(self):
        from tests.integration.substrate.persistence.test_conversation_storage import (
            PostgreSQLConversationStorageTests,
        )

        return PostgreSQLConversationStorageTests.reopen(self)


class _ScheduledDeletionUniqueContract:
    """The same real save/submit/cancel/delete workflow on every selected adapter."""

    def test_admitted_schedule_writer_preserves_definitions_and_rebuild(self):
        from tests.support.agents.scheduling.claims import preserves_admitted_schedule_writes

        preserves_admitted_schedule_writes(self)

    def test_admitted_schedule_writer_refuses_unowned_changes(self):
        from tests.support.agents.scheduling.claims import rejects_unowned_schedule_writes

        rejects_unowned_schedule_writes(self)

    def test_admitted_schedule_writer_rolls_back_failed_capture(self):
        from tests.support.agents.scheduling.claims import (
            failed_admitted_schedule_capture_rolls_back,
        )

        failed_admitted_schedule_capture_rolls_back(self)

    save = ScheduledTaskTests.save
    due = ScheduledTaskTests.due

    def prepare_deletion(self, provider):
        from branespace.app.services.agents.composition_presets import (
            create_agent_run_composition_preset,
        )
        from branespace.app.services.agents.sessions import AgentSessionService
        from branespace.bootstrap.home.paths import ensure_home

        ensure_home(self.home)
        from branespace.app.services.governance.identity.local import (
            initialize_local_identity_in_session,
        )

        with provider.session() as session, session.transaction() as scope:
            initialize_local_identity_in_session(session, scope=scope)
        self.deletion_storage = provider
        self.sessions = AgentSessionService(
            app_home=self.home,
            plugin_source_roots=(CORE_PLUGIN_SOURCE_ROOT,),
            storage_provider=provider,
        )
        profile = create_agent_run_composition_preset(
            home=self.home,
            storage_provider=provider,
            display_name="Schedule deletion test",
            agent_provider_id="example.agent",
            agent_provider_plugin_id="example.agent",
            model_provider_id="example.model",
            model_provider_plugin_id="example.model",
            model_id="synthetic",
            command_origin="local.cli",
            actor_id="local.node.operator",
        )
        self.profile, self.revision = profile.preset.preset_id, profile.preset.revision
        self.now = datetime(2026, 10, 4, 9, tzinfo=UTC)
        self.schedule = str(uuid4())
        self.service = ScheduledTasks(
            self.home, Calendar(), execution=self.sessions._execution, clock=lambda: self.now
        )

    def cancelled_occurrence(self, mode="new", *, unknown=False):
        self.save(mode=mode)
        (occurrence,) = self.due()
        session_id = self.sessions.create_session(
            command_origin="local.http",
            authority_scope=AUTHORITY_SCOPE,
            idempotency_key="deletion-create",
        ).session.session_id
        occurrence = self.service.bind_session(occurrence, session_id)
        accepted = self.sessions.submit_turn(
            command_origin="local.http",
            authority_scope=AUTHORITY_SCOPE,
            session_id=session_id,
            preset_id=self.profile,
            preset_revision=self.revision,
            model_id=None,
            text_blocks=("Hello from the scheduler",),
            idempotency_key="scheduled-" + occurrence.occurrence_id,
        )
        self.sessions.cancel_turn(
            **self.command_scope(session_id),
            turn_id=accepted.turn.turn_id,
            idempotency_key="deletion-cancel",
        )
        if unknown:
            self.service.fail(occurrence.occurrence_id)
        else:
            self.service.reconcile()
        task = self.service.snapshot()[0]
        self.service.control(
            schedule_id=self.schedule, expected_revision=task["revision"], action="resume"
        )
        return task["occurrences"][0]

    def command_scope(self, session_id):
        return dict(
            session_id=session_id, command_origin="local.http", authority_scope=AUTHORITY_SCOPE
        )

    def delete_conversation(self, occurrence):
        values = self.command_scope(occurrence["session_id"])
        self.sessions.archive_session(**values, idempotency_key="deletion-archive")
        return self.sessions.delete_archived_session(**values, idempotency_key="deletion-delete")

    def test_deleted_new_conversation_keeps_history_rebuild_and_future_admission(self):
        occurrence = self.cancelled_occurrence()
        result = self.delete_conversation(occurrence)
        self.assertFalse(result.content_cleanup_pending)
        before = self.service.snapshot()
        self.assertEqual(before[0]["state"], "active")
        self.assertEqual(before[0]["occurrences"][0], occurrence | {"conversation_deleted": True})
        duplicate = self.sessions.delete_archived_session(
            **self.command_scope(occurrence["session_id"]), idempotency_key="deletion-delete"
        )
        self.assertTrue(duplicate.duplicate)
        with self.service.transaction() as store:
            store.rebuild()
        reopened = ScheduledTasks(
            self.home, Calendar(), execution=self.sessions._execution, clock=lambda: self.now
        )
        self.assertEqual(reopened.snapshot(), before)
        self.assertEqual(len(self.due()), 1)

    def test_deleted_reuse_requires_explicit_save_and_preserves_profile(self):
        occurrence = self.cancelled_occurrence("reuse")
        definition = self.service.snapshot()[0]["definition"]
        self.delete_conversation(occurrence)
        task = self.service.snapshot()[0]
        self.assertEqual(task["state"], "paused")
        self.assertIn("Conversation deleted", task["reason"])
        with self.assertRaisesRegex(ScheduleConflict, "Edit and save"):
            self.service.control(
                schedule_id=self.schedule, expected_revision=task["revision"], action="resume"
            )
        saved = self.service.save(
            schedule_id=self.schedule,
            expected_revision=task["revision"],
            definition=definition,
            active=True,
        )[0]
        self.assertIsNone(saved["conversation_id"])
        self.assertEqual(saved["definition"], definition)
        with self.service.transaction() as store:
            store.rebuild()
        self.assertEqual(self.service.snapshot()[0], saved)
        self.assertEqual(len(self.due()), 1)

    def test_deletion_preserves_unknown_occurrence_without_replay(self):
        occurrence = self.cancelled_occurrence(unknown=True)
        self.delete_conversation(occurrence)
        self.assertEqual(self.service.snapshot()[0]["occurrences"][0]["state"], "outcome_unknown")
        self.assertEqual(self.service.claim_due(), [])

    def test_unbound_reuse_claim_blocks_deletion_atomically(self):
        from branespace.app.services.agents.sessions.contracts.errors import AgentSessionBusy

        occurrence = self.cancelled_occurrence("reuse")
        (claim,) = self.due()
        self.assertIsNone(claim.session_id)
        before = self.service.snapshot()
        with self.assertRaises(AgentSessionBusy):
            self.delete_conversation(occurrence)
        self.assertEqual(self.service.snapshot(), before)
        with self.service.transaction() as store:
            self.assertFalse(store.conversation_deleted(occurrence["session_id"]))
        # The rolled-back receipt and tombstone do not strand a later valid deletion.
        self.service.fail(claim.occurrence_id)
        self.sessions.delete_archived_session(
            **self.command_scope(occurrence["session_id"]), idempotency_key="deletion-delete"
        )
        records = {
            value["occurrence_id"]: value for value in self.service.snapshot()[0]["occurrences"]
        }
        self.assertTrue(records[occurrence["occurrence_id"]]["conversation_deleted"])

    def test_failure_after_reference_retirement_rolls_back_deletion_and_pause(self):
        occurrence = self.cancelled_occurrence("reuse")
        before = self.service.snapshot()
        with self.deletion_storage.session(readonly=True) as session:
            owner = type(session.schedules)
        retire = owner.retire_conversation

        def fail(store, *args, **kwargs):
            retire(store, *args, **kwargs)
            raise RuntimeError("Synthetic failure after reference retirement")

        with patch.object(owner, "retire_conversation", fail), self.assertRaises(RuntimeError):
            self.delete_conversation(occurrence)
        self.assertEqual(self.service.snapshot(), before)
        self.sessions.delete_archived_session(
            **self.command_scope(occurrence["session_id"]), idempotency_key="deletion-delete"
        )
        self.assertEqual(self.service.snapshot()[0]["state"], "paused")

    def test_concurrent_deletion_and_reuse_admission_cannot_orphan_a_claim(self):
        from threading import Event

        occurrence = self.cancelled_occurrence("reuse")
        self.now += timedelta(hours=1)
        entered, release, admission_started = Event(), Event(), Event()
        with self.deletion_storage.session(readonly=True) as session:
            owner = type(session.schedules)
        retire = owner.retire_conversation

        def held_retirement(store, *args, **kwargs):
            retire(store, *args, **kwargs)
            entered.set()
            if not release.wait(10):
                raise RuntimeError("Disposable deletion barrier timed out")

        def claim():
            admission_started.set()
            return self.service.claim_due()

        with (
            patch.object(owner, "retire_conversation", held_retirement),
            ThreadPoolExecutor(max_workers=2) as pool,
        ):
            deletion = pool.submit(self.delete_conversation, occurrence)
            try:
                self.assertTrue(entered.wait(10))
                admission = pool.submit(claim)
                self.assertTrue(admission_started.wait(5))
            finally:
                release.set()
            deletion.result(15)
            self.assertEqual(admission.result(15), [])
        task = self.service.snapshot()[0]
        self.assertEqual(task["state"], "paused")
        self.assertEqual(len(task["occurrences"]), 1)
        self.assertTrue(task["occurrences"][0]["conversation_deleted"])

    def constraint_rejects(self, sql, values):
        with (
            self.assertRaises(Exception) as raised,
            self.deletion_storage.session() as session,
            session.transaction(),
        ):
            self.fixture_execute(session, sql, values)
        current, names, codes = raised.exception, [], []
        while current:
            names.append(type(current).__name__)
            codes.extend(str(current).splitlines())
            current = current.__context__
        self.assertTrue(
            any(
                name in {"IntegrityError", "ForeignKeyViolation", "CheckViolation"}
                for name in names
            )
            or any("ORA-0229" in line for line in codes),
            names,
        )

    def test_native_references_reject_orphans_cross_conversation_and_forged_retirement(self):
        occurrence = self.cancelled_occurrence()
        other = self.sessions.create_session(
            command_origin="local.http", authority_scope=AUTHORITY_SCOPE, idempotency_key="other"
        ).session.session_id
        with self.service.transaction() as store:
            task = store.get(self.schedule)
            store.put(task.advance(conversation_id=other), previous=task)
        self.constraint_rejects(
            "UPDATE scheduled_occurrences SET session_id = ? WHERE occurrence_id = ?",
            (str(uuid4()), occurrence["occurrence_id"]),
        )
        self.constraint_rejects(
            "UPDATE scheduled_occurrences SET session_id = ? WHERE occurrence_id = ?",
            (other, occurrence["occurrence_id"]),
        )
        self.constraint_rejects(
            "UPDATE scheduled_turn_refs SET conversation_id = ? WHERE turn_id = ?",
            (other, occurrence["turn_id"]),
        )
        self.constraint_rejects(
            "UPDATE scheduled_conversation_refs SET live_conversation_id = NULL, "
            "deletion_event_id = ? WHERE conversation_id = ?",
            (str(uuid4()), occurrence["session_id"]),
        )
        self.constraint_rejects(
            "DELETE FROM conversation_agent_turns WHERE turn_id = ?",
            (occurrence["turn_id"],),
        )
        self.constraint_rejects(
            "DELETE FROM conversation_agent_sessions WHERE conversation_id = ?",
            (occurrence["session_id"],),
        )
        self.delete_conversation(occurrence)
        self.constraint_rejects(
            "DELETE FROM private_conversation_deletions WHERE conversation_id = ?",
            (occurrence["session_id"],),
        )
        # A valid event FK is insufficient: these identities must still prove
        # the original conversation creation and turn acceptance. Each rejected
        # substitution rolls back so retained history remains readable.
        for sql, target in (
            (
                "UPDATE scheduled_turn_refs SET accepted_event_id = ? WHERE turn_id = ?",
                occurrence["turn_id"],
            ),
            (
                "UPDATE scheduled_conversation_refs SET creation_event_id = ? "
                "WHERE conversation_id = ?",
                occurrence["session_id"],
            ),
        ):
            with (
                self.assertRaises(ScheduleConflict),
                self.deletion_storage.session() as session,
                session.transaction(),
            ):
                self.fixture_execute(session, sql, (occurrence["definition_id"], target))
                session.schedules.occurrence(occurrence["occurrence_id"])
        self.assertTrue(self.service.snapshot()[0]["occurrences"][0]["conversation_deleted"])

    def fixture_execute(self, session, statement, values):
        return session._connection.execute(statement.replace("?", self.marker), values)


class ScheduledDeletionContract(_ScheduledDeletionUniqueContract):
    test_fixed_schedule_claim_preserves_canonical_claim_and_busy_skip = (
        ScheduledTaskTests.test_fixed_schedule_claim_preserves_canonical_claim_and_busy_skip
    )
    test_fixed_schedule_claim_rejects_substitution_and_changed_writer = (
        ScheduledTaskTests.test_fixed_schedule_claim_rejects_substitution_and_changed_writer
    )
    test_detached_schedule_collection_matches_native_history = (
        ScheduledTaskTests.test_detached_schedule_collection_matches_native_history
    )
    test_native_scheduler_availability_preserves_due_and_active_presence = (
        ScheduledTaskTests.test_native_scheduler_availability_preserves_due_and_active_presence
    )


class SQLiteScheduledDeletionTests(_ScheduledDeletionUniqueContract, unittest.TestCase):
    marker = "?"

    def setUp(self):
        from tests.integration.substrate.persistence.test_conversation_storage import (
            SQLiteConversationStorageTests,
        )

        SQLiteConversationStorageTests.setUp(self)
        self.prepare_deletion(self.provider)

    def reopen(self):
        from tests.integration.substrate.persistence.test_conversation_storage import (
            SQLiteConversationStorageTests,
        )

        return SQLiteConversationStorageTests.reopen(self)


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLScheduledDeletionTests(ScheduledDeletionContract, unittest.TestCase):
    marker = "%s"

    def setUp(self):
        from tests.integration.substrate.persistence.test_conversation_storage import (
            PostgreSQLConversationStorageTests,
        )

        PostgreSQLConversationStorageTests.setUp(self)
        self.prepare_deletion(self.provider)

    def reopen(self):
        from tests.integration.substrate.persistence.test_conversation_storage import (
            PostgreSQLConversationStorageTests,
        )

        return PostgreSQLConversationStorageTests.reopen(self)
