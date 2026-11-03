"""Shared polling carries advisory facts, never a work claim or permission."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event, RLock
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import Mock

from branespace.app.server.features.agents.agent_sessions.polling import AgentWorkPolling
from branespace.app.server.features.agents.agent_sessions.worker import AgentSessionWorker
from branespace.app.server.features.agents.scheduling.endpoint import AppSchedulerEndpoint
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

    def test_positive_hint_drains_queue_through_fresh_claims_without_polling_each_turn(self):
        worker = object.__new__(AgentSessionWorker)
        worker._service, worker._work_poll = Mock(), Mock()
        worker._generation_id, worker._shutdown_started = "fixture-generation", False
        worker._queue_may_have_work = False
        worker._work_poll.read.return_value = facts(queued=True)
        first, second = object(), object()
        worker._service.claim_next_turn.side_effect = [first, second, None]
        self.assertIs(worker._poll_next_turn(), first)
        self.assertIs(worker._poll_next_turn(), second)
        self.assertIsNone(worker._poll_next_turn())
        worker._work_poll.read.assert_called_once()
        self.assertEqual(worker._service.claim_next_turn.call_count, 3)
        worker._service.poll_next_turn.assert_not_called()
        worker._work_poll.read.return_value = facts()
        self.assertIsNone(worker._poll_next_turn())
        self.assertEqual(worker._service.claim_next_turn.call_count, 3)
        worker._service.claim_next_turn.side_effect = CoreStorageUnavailable("revoked")
        with self.assertRaises(CoreStorageUnavailable):
            worker._poll_next_turn(notified=True)

    def test_clock_jump_and_owned_executions_cannot_be_skipped_by_an_earlier_idle_hint(self):
        scheduler = object.__new__(AppSchedulerEndpoint)
        scheduler._lock = RLock()
        scheduler._executions, scheduler._futures = {}, {}
        scheduler._missed_pending = True
        scheduler._work_poll = Mock()
        scheduler._work_poll.read.return_value = facts()
        self.assertFalse(scheduler._idle_work_absent())
        self.assertTrue(scheduler._missed_pending)
        scheduler._work_poll.read.assert_not_called()
        scheduler._missed_pending = False
        scheduler._executions['owned'] = object()
        self.assertFalse(scheduler._idle_work_absent())
        scheduler._work_poll.read.assert_not_called()
        scheduler._executions.clear()
        self.assertTrue(scheduler._idle_work_absent())


class WorkerPollingLifespanTests(IsolatedAsyncioTestCase):
    def lifespan(self, **kwargs):
        from branespace.app.server.application.lifespan import AppServerLifespan
        from tests.system.computer.executions.lifespan_fixtures import (
            _LifecycleComputerExecution,
            _LifecycleRuntime,
        )

        self.events = []
        return AppServerLifespan(mounted_runtime=_LifecycleRuntime(self.events),
            memory_wake_worker=None, computer_executions=_LifecycleComputerExecution(self.events),
            storage_close=lambda: self.events.append("storage.close"), **kwargs)

    async def test_failed_polling_stop_keeps_storage_open_until_retry_settles(self):
        polling = Mock()
        polling.stop.side_effect = [RuntimeError("still observing"), None]
        lifecycle = self.lifespan(agent_work_polling=polling)
        await lifecycle.start()
        with self.assertRaises(RuntimeError):
            await lifecycle.stop()
        self.assertNotIn("storage.close", self.events)
        await lifecycle.stop()
        self.assertEqual(self.events.count("storage.close"), 1)
        self.assertEqual(polling.stop.call_count, 2)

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

