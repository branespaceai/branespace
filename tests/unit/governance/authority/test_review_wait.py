"""A live review waits for hints without retaining facts or losing a wake."""

import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Condition, Event
from unittest.mock import patch

from branespace.app.services.governance.local_access.web_shell_presenter.waiting import ReviewWake
from branespace.data_layer.common.transactions.connections import LocalStorageChanges


class ReviewWakeTests(unittest.TestCase):
    def setUp(self):
        self.changes = LocalStorageChanges()
        self.condition = Condition()
        self.wake = ReviewWake(self.condition, changes=self.changes, dependencies=("permissions",))
        self.addCleanup(self.wake.close)

    def commit(self, dependency):
        token = self.changes.begin()
        self.changes.settle(token, outcome="committed", dependencies=(dependency,))

    def test_commit_during_fresh_read_cannot_be_lost_before_parking(self):
        checkpoint = self.wake.checkpoint()
        self.commit("permissions")
        self.assertEqual(self.wake.wait(checkpoint, time.monotonic() + 1), ("local_commit",))

    def test_unrelated_commit_and_spurious_condition_notification_do_not_wake(self):
        checkpoint = self.wake.checkpoint()
        self.commit("unrelated")
        with self.condition:
            self.condition.notify_all()
        self.assertEqual(self.wake.version(), checkpoint)
        self.assertEqual(self.wake.wait(checkpoint, time.monotonic()), ("deadline",))

    def test_failed_read_retries_on_unchanged_shared_reconciliation(self):
        self.changes.reconcile(1)
        checkpoint = self.wake.checkpoint()
        self.changes.reconcile(1)
        self.assertEqual(self.wake.version(), checkpoint)
        self.wake.failed()
        # Transport observations cannot clear the owner's failed-read state.
        self.wake.version()
        self.changes.reconcile(1)
        self.assertEqual(self.wake.wait(checkpoint, time.monotonic() + 1), ("observation_retry",))

    def test_reconciliation_recovers_a_suppressed_local_commit_signal(self):
        self.changes.reconcile(1)
        checkpoint = self.wake.checkpoint()
        with patch.object(self.changes, "_notify"):
            self.commit("permissions")
        self.assertEqual(self.wake.version(), checkpoint)
        self.changes.reconcile(2)
        self.assertEqual(self.wake.wait(checkpoint, time.monotonic() + 1), ("reconciliation",))

    def test_direct_lifecycle_wakes_need_no_commit_signal(self):
        for cause in ("cancellation", "presenter_retired", "decision", "closed"):
            with self.subTest(cause=cause), patch.object(self.changes, "_notify"):
                parked = Event()
                original = self.condition.wait

                def wait(*args, _parked=parked, _original=original, **kwargs):
                    _parked.set()
                    return _original(*args, **kwargs)

                checkpoint = self.wake.checkpoint()
                with (
                    ThreadPoolExecutor(max_workers=1) as pool,
                    patch.object(self.condition, "wait", wait),
                ):
                    future = pool.submit(self.wake.wait, checkpoint, time.monotonic() + 2)
                    self.assertTrue(parked.wait(1))
                    self.wake.signal(cause)
                    self.assertEqual(future.result(timeout=1), (cause,))

    def test_own_deadline_wakes_without_a_signal(self):
        checkpoint = self.wake.checkpoint()
        with patch.object(self.changes, "_notify"):
            self.assertEqual(self.wake.wait(checkpoint, time.monotonic() + 0.01), ("deadline",))

    def test_disposed_waiter_releases_commit_and_reconciliation_subscriptions(self):
        self.wake.close()
        self.assertEqual(self.changes._listeners, set())
        self.assertEqual(self.changes._reconciliation_listeners, set())
