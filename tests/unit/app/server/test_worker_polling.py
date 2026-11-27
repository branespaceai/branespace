"""Shared polling carries advisory facts, never a work claim or permission."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Condition, Event, RLock
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, Mock, patch

from branespace.app.server.features.agents.agent_sessions.polling import AgentWorkPolling
from branespace.app.server.features.agents.agent_sessions.worker import (
    AgentSessionWorker,
    _QueuedTurnOffers,
)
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

    def test_only_an_incremental_single_conversation_hint_can_direct_a_queue_claim(self):
        from uuid import uuid4

        subscriber = self.polling.subscribe("pending")
        session = str(uuid4())
        current = replace(facts(), pending_inputs=True, pending_revision=3, pending_session=session)
        self.provider.agent_work_availability.return_value = current
        self.polling._observe(reconcile=True)
        self.assertIsNone(subscriber.incremental_pending_session(subscriber.read()))
        self.provider.agent_work_availability.return_value = later = replace(
            current, pending_revision=4
        )
        self.polling._observe()
        self.assertEqual(subscriber.incremental_pending_session(subscriber.read()), session)
        self.assertIsNone(subscriber.incremental_pending_session(current))
        self.polling._observe(reconcile=True)
        self.assertIsNone(subscriber.incremental_pending_session(later))
        self.assertIsNone(subscriber.incremental_pending_session(subscriber.read()))
        self.provider.agent_work_availability.return_value = replace(
            later, pending_revision=5, pending_session=None
        )
        self.polling._observe()
        self.assertIsNone(subscriber.incremental_pending_session(subscriber.read()))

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

    def test_settlement_acknowledges_only_the_drained_conversation_and_revision(self):
        from uuid import uuid4

        subscriber = self.polling.subscribe("pending")
        current = replace(
            facts(), pending_inputs=True, pending_revision=12, pending_session=str(uuid4())
        )
        self.provider.agent_work_availability.return_value = current
        self.polling._observe(reconcile=True)
        self.assertIs(subscriber.read(), current)
        settled = replace(current, pending_revision=13)
        subscriber.acknowledge_pending(settled)
        self.provider.agent_work_availability.return_value = settled
        self.polling._observe()
        subscriber.wake()
        self.assertIsNone(subscriber.read_nowait())
        # A later commit, a reconciler or an explicit wake still reaches the worker.
        later = replace(settled, pending_revision=14)
        self.provider.agent_work_availability.return_value = later
        self.polling._observe()
        self.assertIs(subscriber.read_nowait(), later)
        subscriber.acknowledge_pending(later)
        self.polling._observe(reconcile=True)
        self.assertIs(subscriber.read_nowait(), later)
        subscriber.acknowledge_pending(later)
        subscriber.wake()
        self.assertIsNone(subscriber.read())
        self.assertFalse(subscriber._interrupted)

    def test_commit_during_shared_observation_remains_pending(self):
        def observe(**_kwargs):
            self.polling._wake.set()
            return facts()

        self.provider.agent_work_availability.side_effect = observe
        self.polling._observe()
        self.assertTrue(self.polling._wake.is_set())

    def test_explicit_scan_consumes_only_the_already_published_revision(self):
        subscriber = self.polling.subscribe("pending")
        self.assertIsNone(subscriber.read_nowait())
        value = replace(facts(), pending_inputs=True, pending_revision=1)
        self.provider.agent_work_availability.return_value = value
        self.polling._observe()
        self.assertIs(subscriber.read_nowait(), value)
        self.assertIsNone(subscriber.read_nowait())
        # A commit's observation arriving after the command scan still wakes
        # the next cycle, including a foreign-write reconciliation with no new
        # projected event marker.
        self.provider.agent_work_availability.return_value = replace(value, pending_revision=2)
        self.polling._observe()
        self.assertEqual(subscriber.read().pending_revision, 2)
        self.polling._observe(reconcile=True)
        self.assertEqual(subscriber.read().pending_revision, 2)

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

    def test_explicit_consume_preserves_failure_and_update_stop_semantics(self):
        subscriber = self.polling.subscribe("pending")
        subscriber.wake()
        self.assertIsNone(subscriber.read_nowait())
        self.provider.agent_work_availability.side_effect = OSError("unavailable")
        self.polling._observe()
        with self.assertRaises(CoreStorageUnavailable):
            subscriber.read_nowait()
        self.provider.agent_work_availability.side_effect = None
        self.polling._observe()
        subscriber.read_nowait()
        self.polling.pause_for_update()
        with self.assertRaises(CoreStorageUnavailable):
            subscriber.read_nowait()
        self.polling.stop()
        with self.assertRaises(CoreStorageUnavailable):
            subscriber.read_nowait()

    def test_local_custody_wake_releases_waiter_without_republishing_facts(self):
        subscriber = self.polling.subscribe("pending")
        self.polling._observe()
        subscriber.read()
        with ThreadPoolExecutor(max_workers=1) as pool:
            waiting = pool.submit(subscriber.read)
            subscriber.wake()
            self.assertIsNone(waiting.result(timeout=1))
        self.provider.agent_work_availability.assert_called_once()

    def test_pending_handoff_has_no_initial_or_success_backoff(self):
        from branespace.app.server.features.agents.agent_sessions.pending_inputs import (
            AppPendingInputEndpoint,
        )

        owner = object.__new__(AppPendingInputEndpoint)
        owner._condition, owner._stop, owner._wake = Condition(), Event(), Event()
        owner._starting, owner._retry_offered_work, owner._update_pause = False, False, None
        owner._work_poll = Mock()
        owner._poll_once = Mock(side_effect=owner._stop.set)
        owner._stop.wait = Mock(side_effect=AssertionError("Successful handoff must not sleep"))
        owner._run()
        owner._poll_once.assert_called_once()
        owner._stop.wait.assert_not_called()

    def test_pending_failed_observation_has_bounded_backoff(self):
        from branespace.app.server.features.agents.agent_sessions.pending_inputs import (
            AppPendingInputEndpoint,
        )

        owner = object.__new__(AppPendingInputEndpoint)
        owner._condition, owner._stop, owner._wake = Condition(), Event(), Event()
        owner._starting, owner._retry_offered_work, owner._update_pause = False, False, None
        owner._work_poll, owner._poll_once = Mock(), Mock(return_value=False)
        owner._stop.wait = Mock(side_effect=lambda _delay: owner._stop.set())
        owner._run()
        owner._stop.wait.assert_called_once_with(0.1)

    def test_failed_work_read_wakes_filtered_consumers_without_an_old_marker(self):
        value = replace(facts(), pending_revision=1, relevance_revision=(1, 1, 1))
        self.provider.agent_work_availability.return_value = value
        subscriber, callback = self.polling.subscribe("pending"), Mock()
        self.polling.subscribe_relevance(callback)
        self.polling._observe()
        subscriber.read()
        self.provider.agent_work_availability.side_effect = RuntimeError("unavailable")
        self.polling._observe()
        with self.assertRaises(CoreStorageUnavailable):
            subscriber.read()
        callback.assert_called_with(True, reconcile=False)

    def test_transient_read_failure_retries_consumed_wake_once(self):
        recovered = Event()

        def observe(**_kwargs):
            if self.provider.agent_work_availability.call_count == 1:
                raise CoreStorageUnavailable("temporary contention")
            recovered.set()
            return facts(queued=True)

        self.provider.agent_work_availability.side_effect = observe
        self.polling.start()
        self.assertTrue(recovered.wait(1))
        self.polling.stop()
        self.assertEqual(self.provider.agent_work_availability.call_count, 2)

    def test_signal_wakes_without_polling_and_deadline_shortens_shared_reconciliation(self):
        from datetime import UTC, datetime, timedelta
        from types import SimpleNamespace
        from unittest.mock import patch

        from branespace.data_layer.common.transactions.connections import LocalStorageChanges
        from branespace.kernel.domain.agents.scheduling.contract import timestamp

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
        with patch(
            "branespace.app.server.features.agents.agent_sessions.polling.monotonic",
            return_value=100.0,
        ):
            polling._value = SimpleNamespace(
                next_due_at=timestamp(datetime.now(UTC) + timedelta(seconds=2))
            )
            self.assertLessEqual(polling._delay(110.0), 2.0)
            self.assertGreater(polling._delay(110.0), 1.0)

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
        worker._queued_offers = _QueuedTurnOffers()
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
        self.assertTrue(worker._queue_may_have_work)
        worker._work_poll.read.side_effect = AssertionError("Lost positive wake")
        worker._service.claim_next_turn.side_effect = [second]
        self.assertIs(worker._poll_next_turn(), second)

    def test_offer_arriving_during_shared_read_goes_directly_to_one_claim(self):
        from branespace.app.server.features.agents.agent_sessions import worker as module

        worker = object.__new__(AgentSessionWorker)
        worker._queued_offers = _QueuedTurnOffers()
        worker._queue_may_have_work = worker._shutdown_started = worker._stopping = False
        worker._generation_id, worker._event_loop = "fixture", Mock()
        worker._work_poll = Mock()
        turn = Mock(spec=module.AgentSessionTurnRecord)
        turn.turn_id = "committed-turn"
        turn.accepted_event_sequence = 13
        claimed = Mock(return_value=(turn, False))

        class Service:
            def claim_next_turn(self, **args):
                return claimed(**args)

        def interrupted():
            worker.notify_queued(turn.turn_id)
            return facts(queued=False)

        worker._service = Service()
        worker._work_poll.read.side_effect = interrupted
        with patch.object(module, "_CLAIM_NEXT_TURN", Service.claim_next_turn):
            self.assertIs(worker._poll_next_turn(), turn)
            worker.notify_queued(turn.turn_id)  # the same receipt after a shared positive claim
            worker._work_poll.read.side_effect = None
            worker._work_poll.read.return_value = facts(queued=False)
            self.assertIsNone(worker._poll_next_turn())
        claimed.assert_called_once_with(
            generation_id="fixture", _return_backlog=True, _work_observed=True
        )
        worker._work_poll.wake.assert_called_once()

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

    def test_exhausted_native_claim_waits_for_new_work_before_opening_another_writer(self):
        from branespace.app.server.features.agents.agent_sessions import worker as module

        first, second = object(), object()
        claimed = Mock(side_effect=[(first, True), (second, False)])

        class Service:
            def claim_next_turn(self, **arguments):
                return claimed(**arguments)

        worker = object.__new__(AgentSessionWorker)
        worker._queued_offers = _QueuedTurnOffers()
        worker._service, worker._work_poll = Service(), Mock()
        worker._generation_id, worker._shutdown_started = "fixture", False
        worker._queue_may_have_work = False
        worker._work_poll.read.return_value = facts()
        with patch.object(module, "_CLAIM_NEXT_TURN", Service.claim_next_turn):
            self.assertIs(worker._poll_next_turn(notified=True, queued_offer=True), first)
            self.assertIs(worker._poll_next_turn(), second)
            self.assertIsNone(worker._poll_next_turn())
        worker._work_poll.read_nowait.assert_called_once()
        worker._work_poll.read.assert_called_once()
        self.assertEqual(claimed.call_count, 2)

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
        scheduler._executions["owned"] = object()
        self.assertFalse(scheduler._idle_work_absent())
        scheduler._work_poll.read.assert_not_called()
        scheduler._executions.clear()
        self.assertTrue(scheduler._idle_work_absent())


class WorkerPollingLifespanTests(IsolatedAsyncioTestCase):
    async def test_shared_worker_waits_only_after_failed_observation(self):
        import asyncio

        worker = object.__new__(AgentSessionWorker)
        worker._claim_lock, worker._wake = asyncio.Lock(), asyncio.Event()
        worker._stopping, worker._update_hold, worker._active_claims = False, None, 0
        worker._work_poll = Mock()
        worker._poll_next_turn = Mock(return_value=None)
        worker._wait_for_work = AsyncMock()
        self.assertIsNone(await worker._next_claim())
        worker._wait_for_work.assert_not_awaited()
        worker._poll_next_turn.side_effect = CoreStorageUnavailable("temporary read failure")
        self.assertIsNone(await worker._next_claim())
        worker._wait_for_work.assert_awaited_once()
        self.assertEqual(worker._active_claims, 0)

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
