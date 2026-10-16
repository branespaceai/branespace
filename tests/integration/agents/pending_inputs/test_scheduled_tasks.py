"""Durable future inputs: real SQLite, canonical replay and concurrent admission."""

import os
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.server.features.agents.scheduling.endpoint import AppSchedulerEndpoint
from branespace.app.services.agents.scheduling.service import ScheduledTasks
from branespace.kernel.domain.agents.scheduling.contract import timestamp, utc_time
from branespace.kernel.domain.agents.scheduling.records import ScheduleConflict
from tests.support.agents.runs.session_service import AUTHORITY_SCOPE, configured_service


class Calendar:
    def next(self, provider, rule, after):
        if rule["frequency"] == "once":
            return rule["once_at"] if rule["once_at"] > after else None
        return timestamp(utc_time(after) + timedelta(hours=1))


class ScheduledTaskTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.sessions, self.profile, self.revision = configured_service(Path(self.tmp.name))
        self.now = datetime(2026, 10, 4, 9, tzinfo=UTC)
        self.service = ScheduledTasks(
            self.sessions.app_home,
            Calendar(),
            execution=self.sessions._execution,
            clock=lambda: self.now,
        )
        self.schedule = str(uuid4())

    def save(self, *, once=False):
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
                conversation_mode="new",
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
        with self.service.transaction() as store:
            store.context.session._connection.execute("UPDATE scheduled_tasks SET state = 'paused'")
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
        with self.service.transaction() as store:
            old_event = store.context.session._connection.execute(
                "SELECT latest_event_id FROM scheduled_tasks"
            ).fetchone()[0]
        self.service.control(
            schedule_id=self.schedule, expected_revision=saved["revision"], action="pause"
        )
        with self.service.transaction() as store:
            store.context.session._connection.execute(
                "UPDATE scheduled_tasks SET state = 'active', revision = 1, latest_event_id = ?",
                (old_event,),
            )
        with self.assertRaises(ScheduleConflict):
            self.service.claim_due()


class SchedulerUpdatePauseTests(unittest.TestCase):
    """Real selected storage; controlled dispatch only at the execution boundary."""

    setUp = ScheduledTaskTests.setUp
    save = ScheduledTaskTests.save

    def scheduler(self):
        endpoint = AppSchedulerEndpoint(
            home=self.sessions.app_home,
            roots=(),
            mounted=None,
            sessions=SimpleNamespace(_service=self.sessions),
            tools=SimpleNamespace(),
            routing=None,
        )
        endpoint.service = self.service
        self.addCleanup(endpoint.stop)
        return endpoint

    def test_idle_update_pause_leaves_due_occurrences_and_storage_untouched(self):
        self.save(once=True)
        self.now += timedelta(hours=1)
        scheduler = self.scheduler()
        before = self.service.snapshot()
        hold = scheduler.pause_for_update()
        with patch.object(self.service, "transaction", side_effect=AssertionError("paused I/O")):
            for _ in range(3):
                scheduler.tick()
                self.assertTrue(scheduler.update_pause_settled(hold))
        self.assertEqual(self.service.snapshot(), before)
        scheduler.resume_after_update(hold)
        with patch.object(self.service, "claim_due", wraps=self.service.claim_due) as claim:
            with patch(
                "branespace.app.server.features.agents.scheduling.endpoint.ScheduledExecution",
                side_effect=RuntimeError("fixture dispatch unavailable"),
            ):
                scheduler.tick()
            claim.assert_called_once()
        task = self.service.snapshot()[0]
        self.assertEqual(len(task["occurrences"]), 1)
        self.assertEqual(task["occurrences"][0]["state"], "outcome_unknown")
        scheduler.tick()
        self.assertEqual(self.service.snapshot(), [task])

    def test_pause_during_claim_preserves_admitted_dispatch_until_settlement(self):
        self.save()
        self.now += timedelta(hours=1)
        scheduler = self.scheduler()
        claim_entered, claim_release = threading.Event(), threading.Event()
        dispatch_entered, dispatch_release = threading.Event(), threading.Event()
        original = self.service.claim_due
        executions = []

        def claim(**kwargs):
            claim_entered.set()
            if not claim_release.wait(3):
                raise AssertionError("claim was not released")
            return original(**kwargs)

        class Execution:
            def __init__(self, owner, occurrence):
                self.owner, self.occurrence = owner, occurrence
                self.closed = False
                executions.append(self)

            def dispatch(self):
                dispatch_entered.set()
                if not dispatch_release.wait(3):
                    raise AssertionError("dispatch was not released")
                self.owner.service.fail(self.occurrence.occurrence_id, "Fixture uncertain outcome.")

            def poll(self):
                pass

            def close(self):
                self.closed = True

        with (
            ThreadPoolExecutor(max_workers=1) as pool,
            patch.object(self.service, "claim_due", side_effect=claim),
            patch(
                "branespace.app.server.features.agents.scheduling.endpoint.ScheduledExecution",
                Execution,
            ),
        ):
            future = pool.submit(scheduler.tick)
            try:
                self.assertTrue(claim_entered.wait(2))
                hold = scheduler.pause_for_update()
                self.assertFalse(scheduler.update_pause_settled(hold))
                claim_release.set()
                self.assertTrue(dispatch_entered.wait(2))
                future.result(timeout=2)
                self.assertFalse(scheduler.update_pause_settled(hold))
                self.assertFalse(executions[0].closed)
                self.now += timedelta(hours=1)
                before = self.service.snapshot()
                scheduler.tick()
                self.assertEqual(self.service.snapshot(), before)
                dispatch_release.set()
                with scheduler._lock:
                    dispatched = tuple(scheduler._futures.values())
                for dispatched_future in dispatched:
                    dispatched_future.result(timeout=2)
                scheduler.tick()
                self.assertTrue(scheduler.update_pause_settled(hold))
                self.assertTrue(executions[0].closed)
                task = self.service.snapshot()[0]
                self.assertEqual(task["state"], "paused")
                self.assertEqual(task["occurrences"][0]["state"], "outcome_unknown")
                scheduler.resume_after_update(hold)
                scheduler.tick()
                self.assertEqual(self.service.snapshot(), [task])
                self.assertEqual(len(executions), 1)
            finally:
                claim_release.set()
                dispatch_release.set()

    def test_unsettled_execution_close_keeps_update_busy(self):
        self.save(once=True)
        self.now += timedelta(hours=1)
        scheduler = self.scheduler()
        (occurrence,) = self.service.claim_due()
        self.service.fail(occurrence.occurrence_id)
        execution = SimpleNamespace(
            occurrence=occurrence,
            poll=lambda: None,
            close=lambda: None,
        )
        scheduler._executions[occurrence.occurrence_id] = execution
        hold = scheduler.pause_for_update()
        with patch.object(execution, "close", side_effect=RuntimeError("still settling")):
            with self.assertRaisesRegex(RuntimeError, "still settling"):
                scheduler.tick()
            self.assertFalse(scheduler.update_pause_settled(hold))
        scheduler.tick()
        self.assertTrue(scheduler.update_pause_settled(hold))

    def test_clock_jump_while_paused_is_applied_before_new_admission(self):
        self.save(once=True)
        scheduler = self.scheduler()
        hold = scheduler.pause_for_update()
        self.now += timedelta(hours=2)
        with patch.object(self.service, "transaction", side_effect=AssertionError("paused I/O")):
            scheduler.tick(advance_missed=True)
            scheduler.tick()
            self.assertTrue(scheduler.update_pause_settled(hold))
        scheduler.resume_after_update(hold)
        scheduler.tick()
        task = self.service.snapshot()[0]
        self.assertEqual(task["state"], "missed")
        self.assertEqual(task["occurrences"], [])

    def test_paused_clock_does_not_clear_an_unresolved_scheduler_error(self):
        scheduler = self.scheduler()
        hold = scheduler.pause_for_update()
        scheduler._error = "Scheduling needs attention. Review active tasks."
        with patch.object(scheduler._stop, "wait", side_effect=(False, True)):
            scheduler._run()
        self.assertEqual(scheduler._error, "Scheduling needs attention. Review active tasks.")
        scheduler.resume_after_update(hold)
        with patch.object(scheduler._stop, "wait", side_effect=(False, True)):
            scheduler._run()
        self.assertIsNone(scheduler._error)

    def test_pause_ownership_cannot_be_reused_or_reverse_shutdown(self):
        first, second = self.scheduler(), self.scheduler()
        hold, foreign = first.pause_for_update(), second.pause_for_update()
        for invalid in (None, object(), foreign):
            with self.assertRaises(RuntimeError):
                first.update_pause_settled(invalid)
            with self.assertRaises(RuntimeError):
                first.resume_after_update(invalid)
        with self.assertRaises(RuntimeError):
            first.pause_for_update()
        with (
            patch.object(self.service, "recover", side_effect=AssertionError("paused recovery")),
            self.assertRaises(RuntimeError),
        ):
            first.start()
        first.resume_after_update(hold)
        later = first.pause_for_update()
        with self.assertRaises(RuntimeError):
            first.resume_after_update(hold)
        self.assertTrue(first.update_pause_settled(later))
        first.begin_shutdown()
        for operation in (
            first.pause_for_update,
            lambda: first.update_pause_settled(later),
            lambda: first.resume_after_update(later),
            first.start,
        ):
            with self.assertRaises(RuntimeError):
                operation()
        second.resume_after_update(foreign)

    def test_pause_during_startup_waits_for_admitted_recovery(self):
        scheduler = self.scheduler()
        entered, release = threading.Event(), threading.Event()
        original = self.service.recover

        def recover():
            entered.set()
            if not release.wait(3):
                raise AssertionError("startup was not released")
            original()

        with (
            ThreadPoolExecutor(max_workers=1) as pool,
            patch.object(self.service, "recover", side_effect=recover),
        ):
            starting = pool.submit(scheduler.start)
            try:
                self.assertTrue(entered.wait(2))
                hold = scheduler.pause_for_update()
                self.assertFalse(scheduler.update_pause_settled(hold))
                release.set()
                starting.result(timeout=2)
                self.assertTrue(scheduler.update_pause_settled(hold))
                self.assertTrue(scheduler._thread.is_alive())
                scheduler.resume_after_update(hold)
            finally:
                release.set()


class SelectedSchedulingContract:
    save = ScheduledTaskTests.save
    due = ScheduledTaskTests.due
    test_concurrent_tick_reserves_exactly_one_occurrence = (
        ScheduledTaskTests.test_concurrent_tick_reserves_exactly_one_occurrence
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
        self.profile, self.revision = "preset_" + "a" * 32, "rev_" + "b" * 32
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
                second.schedules.define(self.schedule, "sha256:" + "a" * 64, scope=scope)
            with self.assertRaises(TransactionScopeError):
                first.schedules.define(self.schedule, "sha256:" + "a" * 64, scope=scope)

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
        from unittest.mock import patch

        self.save()
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            store_type = type(session.ownership)
        with patch.object(store_type, "get_owned", return_value=None):
            with self.assertRaises(ScheduleConflict):
                self.service.snapshot()
            with self.assertRaises(ScheduleConflict):
                self.service.recover()


class SelectedSQLiteScheduledTasks(SelectedSchedulingContract, unittest.TestCase):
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
