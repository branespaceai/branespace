"""The existing scheduler admission rule shared by application and fixed command."""

import unittest
from dataclasses import replace
from uuid import uuid4

from branespace.kernel.domain.agents.scheduling.claims import (
    ScheduleActiveOccurrence,
    ScheduleClaimFacts,
    ScheduleClaimPlan,
    ScheduleClaimRequest,
    plan_claim,
)
from branespace.kernel.domain.agents.scheduling.records import (
    Occurrence,
    Schedule,
    ScheduleConflict,
)
from branespace.kernel.domain.governance.identity import PrincipalScope


class ScheduleClaimPolicyTests(unittest.TestCase):
    def setUp(self):
        self.task = Schedule(str(uuid4()), 1, str(uuid4()), "active", "2026-10-31T09:00:00Z")
        self.request = ScheduleClaimRequest(
            PrincipalScope(str(uuid4()), str(uuid4())),
            self.task,
            "2026-10-31T10:00:00Z",
            4,
            0,
        )
        self.facts = ScheduleClaimFacts(self.request, self.task, (), 5, None, None)

    def active(self, *, same_task=False):
        return ScheduleActiveOccurrence(
            Occurrence(str(uuid4()), str(uuid4()), 1, self.task.next_at, "claimed"),
            self.task.schedule_id if same_task else str(uuid4()),
        )

    def test_claim_preserves_due_identity_and_advances_time(self):
        plan = plan_claim(self.facts)
        self.assertEqual(plan.schedule, self.task.advance(next_at=self.request.next_at))
        self.assertEqual(plan.occurrence.occurrence_id, self.request.occurrence_id)
        self.assertEqual(
            (plan.occurrence.state, plan.occurrence.due_at), ("claimed", self.task.next_at)
        )
        exhausted = plan_claim(replace(self.facts, request=replace(self.request, next_at=None)))
        self.assertEqual(
            (exhausted.schedule.state, exhausted.schedule.next_at), ("completed", None)
        )

    def test_busy_precedes_full_and_every_skip_consumes_its_time(self):
        active = (self.active(same_task=True), *(self.active() for _ in range(3)))
        plan = plan_claim(replace(self.facts, active=active))
        self.assertEqual(plan.occurrence.state, "skipped")
        self.assertEqual(plan.occurrence.reason, "Previous run is still active.")
        self.assertEqual(plan.schedule.next_at, self.request.next_at)
        for facts in (
            replace(self.facts, active=tuple(self.active() for _ in range(4))),
            replace(self.facts, request=replace(self.request, maximum=0)),
            replace(self.facts, request=replace(self.request, maximum=2, already_claimed=2)),
        ):
            self.assertEqual(
                plan_claim(facts).occurrence.reason, "All scheduled run slots are busy."
            )

    def test_stale_task_does_not_write_and_old_history_never_claims(self):
        self.assertIsNone(plan_claim(replace(self.facts, current=None)))
        self.assertIsNone(
            plan_claim(replace(self.facts, current=self.task.advance(state="paused")))
        )
        for cutoff in (5, 6):
            with self.subTest(cutoff=cutoff), self.assertRaises(ScheduleConflict):
                plan_claim(replace(self.facts, history_cutoff=cutoff))
        self.assertEqual(
            plan_claim(replace(self.facts, history_cutoff=4)).occurrence.state, "claimed"
        )

    def test_collision_and_malformed_facts_are_rejected(self):
        occurrence = plan_claim(self.facts).occurrence
        with self.assertRaises(ScheduleConflict):
            plan_claim(replace(self.facts, existing_occurrence=occurrence))
        active = self.active()
        for changes in (
            {"active": [active]},
            {"active": (active, active)},
            {"definition_sequence": None},
        ):
            with self.subTest(changes=tuple(changes)), self.assertRaises(ScheduleConflict):
                replace(self.facts, **changes)
        for value in (True, -1, 5):
            with self.assertRaises(ScheduleConflict):
                replace(self.request, maximum=value)
        with self.assertRaises(ScheduleConflict):
            ScheduleClaimPlan(replace(self.task, reason=object()), occurrence)


if __name__ == "__main__":
    unittest.main()
