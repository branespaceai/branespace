"""One Run waiting for selected storage cannot strand another Run's snapshot."""

import unittest
from dataclasses import replace
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, patch

from branespace.app.services.agents.runs.function_tools.execution.selected_currentness import (
    SelectedFunctionToolCurrentness,
)
from branespace.app.services.agents.tools.preparation.index import ProfilePreparationStale
from branespace.kernel.ports.substrate.transactions import TransactionAdmissionBusy
from tests.unit.app.services.agent_tools import test_profile_preparation_index as fixture


class ConcurrentProfileObservationTests(unittest.TestCase):
    def setUp(self):
        self.case = fixture.ProfilePreparationIndexTests()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        self.config = self.case.prepare()

    def test_snapshot_holder_can_finish_while_profile_check_is_waiting_for_storage(self):
        entered, released = Event(), Event()
        reader = self.case.index._tracker.changes_since

        def blocked_read(cursor):
            entered.set()
            self.assertTrue(released.wait(3))
            return reader(cursor)

        lease = self.config.lease
        with patch.object(self.case.index._tracker, "changes_since", blocked_read):
            task = self.case.start(lease.require_current)
            try:
                self.assertTrue(entered.wait(2))
                observation = lease.capture_storage_observation(self.config)
                facts = reader(observation.cursor)
                lease.reconcile_observation(observation, facts, publish=False)
            finally:
                released.set()
            self.case.result(task)

    def test_refused_move_read_keeps_other_runs_live_and_actual_changes_still_invalidate(self):
        lease = self.config.lease
        observation = lease.capture_observation(self.config)
        busy = TransactionAdmissionBusy("no connection admitted")
        selected = SimpleNamespace(storage=Mock())
        selected.storage.currentness_facts.side_effect = busy
        profile = SimpleNamespace(_configuration=self.config)
        with self.assertRaises(TransactionAdmissionBusy) as refusal:
            SelectedFunctionToolCurrentness._acquire_configuration_facts(
                selected, profile, None, observation, object()
            )
        self.assertIs(refusal.exception, busy)
        with self.assertRaises(ProfilePreparationStale):
            lease.discard_unstarted_observation(observation)
        lease.require_current()
        self.case.profile_changed()
        with self.assertRaises(ProfilePreparationStale):
            lease.require_current()

    def test_waiting_for_configuration_history_cannot_retire_a_shared_profile(self):
        lease = self.config.lease
        with (
            patch.object(
                self.case.index._tracker,
                "changes_since",
                side_effect=TransactionAdmissionBusy("no snapshot"),
            ),
            self.assertRaises(TransactionAdmissionBusy),
        ):
            lease.require_current()
        lease.require_current()
        self.case.profile_changed()
        with self.assertRaises(ProfilePreparationStale):
            lease.require_current()

    def test_malformed_observation_still_retires_the_profile(self):
        lease, index = self.config.lease, self.case.index
        observed = index._tracker.changes_since(index._cursor)
        with (
            patch.object(
                index._tracker, "changes_since", return_value=replace(observed, changed_keys=None)
            ),
            self.assertRaises(ProfilePreparationStale),
        ):
            lease.require_current()
        with self.assertRaises(ProfilePreparationStale):
            lease.require_current()
