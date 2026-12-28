"""Shared polling carries advisory facts, never a work claim or permission."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Event
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import Mock, patch

from branespace.app.server.features.agents.agent_sessions.polling import AgentWorkPolling
from branespace.kernel.domain.agents.scheduling.collections import ScheduleWorkAvailability
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import AgentWorkAvailability


def facts(*, queued=False):
    return AgentWorkAvailability(False, queued, ScheduleWorkAvailability(False, False))


class WorkerPollingTests(TestCase):
    def setUp(self):
        self.provider = Mock()
        self.provider.agent_work_availability.return_value = facts()
        self.polling = AgentWorkPolling(self.provider)
        self.addCleanup(self.polling.stop)

    def test_unrelated_commit_does_not_repeat_pending_or_relevance_work(self):
        value = replace(
            facts(),
            pending_inputs=True,
            pending_revision=4,
            relevance_revision=(3, 2, 1),
            change_clock=(10,),
        )
        subscriber = self.polling.subscribe("pending")
        callback = Mock()
        self.polling.subscribe_relevance(callback)
        self.provider.agent_work_availability.return_value = value
        self.polling._observe()
        self.assertIs(subscriber.read(), value)
        with ThreadPoolExecutor(max_workers=1) as executor:
            waiting = executor.submit(subscriber.read)
            self.provider.agent_work_availability.return_value = replace(value, change_clock=(11,))
            self.polling._observe()
            self.assertFalse(waiting.done())
            callback.assert_called_with(False, reconcile=False)
            self.provider.agent_work_availability.return_value = replace(value, pending_revision=5)
            self.polling._observe()
            self.assertEqual(waiting.result(timeout=1).pending_revision, 5)
        self.provider.agent_work_availability.return_value = replace(
            value, relevance_revision=(3, 3, 1)
        )
        self.polling._observe()
        callback.assert_called_with(True, reconcile=False)
        self.polling._observe(reconcile=True)
        self.assertTrue(subscriber.read().pending_inputs)
        callback.assert_called_with(True, reconcile=True)

    def test_publication_racing_explicit_consume_is_not_acknowledged_early(self):
        subscriber = self.polling.subscribe("pending")
        self.provider.agent_work_availability.return_value = replace(facts(), pending_revision=1)
        self.polling._observe()
        entered, release = Event(), Event()
        original = subscriber._consume

        def consume():
            result = original()
            entered.set()
            self.assertTrue(release.wait(2))
            return result

        from unittest.mock import patch

        with (
            ThreadPoolExecutor(max_workers=2) as pool,
            patch.object(subscriber, "_consume", consume),
        ):
            consuming = pool.submit(subscriber.read_nowait)
            self.assertTrue(entered.wait(2))
            self.provider.agent_work_availability.return_value = replace(
                facts(), pending_revision=2
            )
            publishing = pool.submit(self.polling._observe)
            release.set()
            self.assertEqual(consuming.result(timeout=2).pending_revision, 1)
            self.assertTrue(publishing.result(timeout=2))
            self.assertEqual(subscriber.read_nowait().pending_revision, 2)
        self.assertIsNone(subscriber.read_nowait())

    def test_local_custody_wake_releases_waiter_without_republishing_facts(self):
        subscriber = self.polling.subscribe("pending")
        self.polling._observe()
        subscriber.read()
        with ThreadPoolExecutor(max_workers=1) as pool:
            waiting = pool.submit(subscriber.read)
            subscriber.wake()
            self.assertIsNone(waiting.result(timeout=1))
        self.provider.agent_work_availability.assert_called_once()

    def test_signal_wakes_without_polling_and_deadline_shortens_shared_reconciliation(self):
        from datetime import UTC, datetime

        from branespace.app.server.features.agents.agent_sessions import polling as worker
        from branespace.data_layer.common.transactions.connections import LocalStorageChanges

        changes, observed = LocalStorageChanges(), Event()

        class Provider:
            local_changes = changes
            calls = 0

            def agent_work_availability(self, **_kwargs):
                self.calls += 1
                observed.set()
                return facts()

        provider = Provider()
        polling = AgentWorkPolling(provider)
        self.addCleanup(polling.stop)
        polling.start()
        self.assertTrue(observed.wait(1))
        observed.clear()
        self.assertFalse(observed.wait(0.1))
        self.assertEqual(provider.calls, 1)
        changes.settle(changes.begin(), outcome="committed")
        self.assertTrue(observed.wait(1))
        self.assertEqual(provider.calls, 2)
        polling.stop()
        polling._value = Mock(next_due_at="2026-01-01T00:00:02Z")
        with (
            patch.object(worker, "monotonic", return_value=100),
            patch.object(worker, "datetime") as clock,
        ):
            clock.now.return_value = datetime(2026, 1, 1, microsecond=500000, tzinfo=UTC)
            self.assertEqual(polling._delay(110), 1.5)
            self.assertEqual(polling._delay(101), 1.0)
            clock.now.assert_called_with(UTC)

    def test_three_consumers_share_one_observation_and_never_reuse_their_cycle(self):
        first, second, third = (self.polling.subscribe() for _ in range(3))
        self.polling._observe()
        self.assertIs(first.read(), second.read())
        self.assertIs(third.read(), self.provider.agent_work_availability.return_value)
        self.provider.agent_work_availability.assert_called_once()
        with ThreadPoolExecutor(max_workers=1) as executor:
            waiting = executor.submit(first.read)
            self.assertFalse(waiting.done())
            self.provider.agent_work_availability.return_value = facts(queued=True)
            self.polling._observe()
            self.assertTrue(waiting.result(timeout=2).queued_turns)
        self.assertEqual(self.provider.agent_work_availability.call_count, 2)

    def test_failed_observation_replaces_old_negative_and_a_later_cycle_recovers(self):
        subscriber = self.polling.subscribe()
        self.polling._observe()
        subscriber.read()
        self.provider.agent_work_availability.side_effect = RuntimeError("fixture failure")
        self.polling._observe()
        with self.assertRaises(CoreStorageUnavailable):
            subscriber.read()
        self.provider.agent_work_availability.side_effect = None
        self.provider.agent_work_availability.return_value = facts(queued=True)
        self.polling._observe()
        self.assertTrue(subscriber.read().queued_turns)

    def test_pause_drains_inflight_observation_discards_it_and_requires_fresh_resume(self):
        entered, release = Event(), Event()

        def observe(**_kwargs):
            entered.set()
            if not release.wait(2):
                raise AssertionError("Observation was not released.")
            return facts()

        self.provider.agent_work_availability.side_effect = observe
        subscriber = self.polling.subscribe()
        with ThreadPoolExecutor(max_workers=1) as executor:
            observing = executor.submit(self.polling._observe)
            self.assertTrue(entered.wait(2))
            hold = self.polling.pause_for_update()
            self.assertFalse(self.polling.update_pause_settled(hold))
            release.set()
            observing.result(timeout=2)
        self.assertTrue(self.polling.update_pause_settled(hold))
        with self.assertRaises(CoreStorageUnavailable):
            subscriber.read()
        self.polling._observe()
        self.provider.agent_work_availability.assert_called_once()
        self.polling.resume_after_update(hold)
        self.polling._observe()
        self.assertFalse(subscriber.read().queued_turns)

    def test_stop_releases_waiting_consumer_and_never_restarts(self):
        subscriber = self.polling.subscribe()
        with ThreadPoolExecutor(max_workers=1) as executor:
            waiting = executor.submit(subscriber.read)
            self.polling.stop()
            with self.assertRaises(CoreStorageUnavailable):
                waiting.result(timeout=2)
        with self.assertRaises(RuntimeError):
            self.polling.start()
        self.provider.agent_work_availability.assert_not_called()

    def test_queued_subscription_preserves_new_work_and_reconciliation(self):
        queued = self.polling.subscribe("queued")
        first = replace(facts(queued=True), queued_revision=13)
        self.provider.agent_work_availability.return_value = first
        self.polling._observe()
        self.assertIs(queued.read(), first)
        queued.acknowledge_queued(14)
        self.provider.agent_work_availability.return_value = replace(first, pending_revision=22)
        self.polling._observe()
        self.assertIsNone(queued.read_nowait())
        self.provider.agent_work_availability.return_value = replace(first, queued_revision=14)
        self.polling._observe()
        self.assertIsNone(queued.read_nowait())
        self.polling._observe(reconcile=True)
        self.assertEqual(queued.read().queued_revision, 14)


class WorkerPollingLifespanTests(IsolatedAsyncioTestCase):
    def lifespan(self, **kwargs):
        from branespace.app.server.application.lifespan import AppServerLifespan
        from tests.system.computer.executions.lifespan_fixtures import (
            _LifecycleComputerExecution,
            _LifecycleRuntime,
        )

        self.events = []
        return AppServerLifespan(
            mounted_runtime=_LifecycleRuntime(self.events),
            memory_wake_worker=None,
            computer_executions=_LifecycleComputerExecution(self.events),
            storage_close=lambda: self.events.append("storage.close"),
            **kwargs,
        )

    async def test_startup_failure_releases_a_subscriber_before_its_clock_started(self):
        polling = AgentWorkPolling(Mock())
        channel = Mock()
        channel.start.side_effect = RuntimeError("fixture startup failure")
        lifecycle = self.lifespan(agent_work_polling=polling, channel_host_supervisor=channel)
        with ThreadPoolExecutor(max_workers=1) as executor:
            waiting = executor.submit(polling.subscribe().read)
            with self.assertRaises(RuntimeError):
                await lifecycle.start()
            with self.assertRaises(CoreStorageUnavailable):
                waiting.result(timeout=2)
        self.assertIn("storage.close", self.events)
        polling._provider.agent_work_availability.assert_not_called()
