"""Personal restoration retains schedules without reviving dispatch authority."""

import os
import unittest
from datetime import timedelta
from uuid import uuid4

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.agents.scheduling.service import ScheduledTasks
from branespace.app.services.agents.sessions.personal.storage import PersonalExecutionStorage
from branespace.kernel.domain.agents.scheduling.records import ScheduleConflict
from branespace.kernel.domain.agents.sessions.pending_inputs import PendingInputConflict
from tests.integration.agents.pending_inputs import test_scheduled_tasks as scheduled
from tests.integration.substrate.restore.sqlite import test_personal_restore as restore
from tests.support.agents.inputs.recovery import remove_intake_projection


@unittest.skipUnless(os.name == "posix", "personal recovery currently requires POSIX custody")
class PersonalScheduledRecoveryTests(unittest.TestCase):
    save = scheduled.ScheduledTaskTests.save
    due = scheduled.ScheduledTaskTests.due
    capture = restore.SQLitePersonalRestoreTests.create
    prepare = restore.SQLitePersonalRestoreTests.prepare
    apply = restore.SQLitePersonalRestoreTests.apply

    def setUp(self):
        restore.SQLitePersonalRestoreTests.setUp(self)
        self.provider = self.selected.conversation_storage()
        scheduled.SelectedSchedulingContract.prepare_schedule(self)

    def restore(self):
        self.capture()
        self.apply(self.prepare())
        self.provider = self.enterContext(select_core_storage(self.home)).conversation_storage()
        self.service = ScheduledTasks(
            self.home,
            scheduled.Calendar(),
            execution=PersonalExecutionStorage(self.provider),
            clock=lambda: self.now,
        )

    def test_restored_schedule_waits_for_explicit_review_without_rewriting_occurrence(self):
        self.save()
        (historical,) = self.due()
        with self.service.transaction(readonly=True) as store:
            old_task = store.get(self.schedule)
        self.restore()
        with self.service.transaction(readonly=True) as store:
            self.assertEqual(store.occurrence(historical.occurrence_id), historical)
            self.assertEqual(store.occurrences(active=True), ())
        self.service.recover()
        self.now += timedelta(hours=2)
        self.service.advance_missed()
        self.assertEqual(self.service.claim_due(), [])
        (snapshot,) = self.service.snapshot()
        self.assertTrue(snapshot["requires_review"])
        with self.service.transaction(readonly=True) as store:
            self.assertEqual(store.get(self.schedule), old_task)
            self.assertEqual(store.occurrence(historical.occurrence_id), historical)
        (resumed,) = self.service.control(
            schedule_id=self.schedule,
            expected_revision=old_task.revision,
            action="resume",
        )
        self.assertFalse(resumed["requires_review"])
        self.assertNotEqual(resumed["definition_id"], old_task.definition_id)
        (fresh,) = self.due()
        self.assertNotEqual(fresh.occurrence_id, historical.occurrence_id)
        with self.service.transaction(readonly=True) as store:
            self.assertEqual(store.occurrences(active=True), (fresh,))
            self.assertEqual(store.occurrence(historical.occurrence_id), historical)

    def test_old_occurrence_cannot_mutate_through_the_native_port(self):
        self.save()
        (historical,) = self.due()
        self.restore()
        with self.assertRaises(ScheduleConflict), self.service.transaction() as store:
            store.context.session.schedules.put(
                historical.advance(state="outcome_unknown", reason="Synthetic settlement"),
                previous=historical,
                scope=store.context.scope,
            )
        with self.service.transaction(readonly=True) as store:
            self.assertEqual(store.occurrence(historical.occurrence_id), historical)

    def test_restored_claim_does_not_block_manual_intake_or_authorize_scheduled_intake(self):
        self.save()
        (claim,) = self.due()
        claim = self.service.bind_session(claim, self.message.conversation_id)
        self.restore()
        with self.provider.session() as session, session.transaction() as scope:
            session.intake.require_direct_submission_available(
                claim.session_id,
                "fresh-after-restore",
                scope=scope,
            )
            with self.assertRaises(PendingInputConflict):
                session.intake.require_scheduled_submission_available(claim, scope=scope)
        with self.provider.session() as session, session.transaction():
            remove_intake_projection(
                session,
                table="scheduled_occurrences",
                key="occurrence_id",
                identity=claim.occurrence_id,
            )
        with (
            self.assertRaises(ScheduleConflict),
            self.provider.session() as session,
            session.transaction() as scope,
        ):
            session.intake.require_direct_submission_available(
                claim.session_id, "fresh-after-restore", scope=scope
            )

    def test_historical_claims_do_not_consume_the_current_inventory_limit(self):
        for _ in range(3):
            self.schedule = str(uuid4())
            self.save()
        historical = self.due()
        self.assertEqual(len(historical), 3)
        self.restore()
        task = next(t for t in self.service.snapshot() if t["schedule_id"] == self.schedule)
        self.service.control(
            schedule_id=self.schedule, expected_revision=task["revision"], action="resume"
        )
        (fresh,) = self.due()
        with self.service.transaction(readonly=True) as store:
            self.assertEqual(store.occurrences(active=True, limit=1), (fresh,))
            for old in historical:
                self.assertEqual(store.occurrence(old.occurrence_id), old)

    def test_rebuild_does_not_reactivate_old_claims(self):
        self.save()
        (historical,) = self.due()
        self.restore()
        with self.service.transaction() as store:
            store.rebuild()
        self.service.recover()
        with self.service.transaction(readonly=True) as store:
            self.assertEqual(store.occurrence(historical.occurrence_id), historical)
            self.assertEqual(store.occurrences(active=True), ())
        self.assertTrue(self.service.snapshot()[0]["requires_review"])

    def test_expired_one_time_task_requires_a_new_future_date(self):
        self.save(once=True)
        self.restore()
        self.now += timedelta(hours=2)
        self.service.advance_missed()
        task = self.service.snapshot()[0]
        with self.assertRaisesRegex(ScheduleConflict, "expired"):
            self.service.control(
                schedule_id=self.schedule, expected_revision=task["revision"], action="resume"
            )
        self.assertEqual(self.service.claim_due(), [])
        self.assertTrue(self.service.snapshot()[0]["requires_review"])

    def test_owner_can_pause_and_delete_a_restored_task_without_resuming_it(self):
        self.save()
        self.restore()
        task = self.service.snapshot()[0]
        (paused,) = self.service.control(
            schedule_id=self.schedule, expected_revision=task["revision"], action="pause"
        )
        self.assertEqual(paused["state"], "paused")
        self.assertTrue(paused["requires_review"])
        self.assertEqual(
            self.service.control(
                schedule_id=self.schedule, expected_revision=paused["revision"], action="delete"
            ),
            [],
        )
