import asyncio
import threading
import unittest
from unittest.mock import patch

from branespace.app.server.application.lifespan import AppServerLifespan
from branespace.app.server.features.agents.agent_runs.sequential_execution_lanes import (
    SequentialHttpServerExecutionLanes,
)
from tests.system.computer.executions.lifespan_fixtures import (
    _LifecycleComputerExecution,
    _LifecycleRuntime,
    _RecoveringAgentSessionWorker,
    _RetryableSequentialHttpCustody,
)


class _Channels:
    def __init__(self, events):
        self.events, self.incomplete = events, False

    def start(self):
        self.events.append("channels.start")

    def begin_shutdown(self):
        self.events.append("channels.fence")

    def stop(self):
        self.events.append("channels.stop")
        if self.incomplete:
            raise RuntimeError("channel_shutdown_unconfirmed")


class ChannelServerLifespanTests(unittest.IsolatedAsyncioTestCase):
    def compose(self, events, channels):
        return AppServerLifespan(
            mounted_runtime=_LifecycleRuntime(events),
            memory_wake_worker=None,
            agent_session_worker=_RecoveringAgentSessionWorker(events),
            computer_executions=_LifecycleComputerExecution(events),
            channel_host_supervisor=channels,
        )

    async def test_channels_start_after_turn_recovery_and_stop_before_runtime(self):
        events = []
        lifespan = self.compose(events, _Channels(events))
        await lifespan.start()
        self.assertEqual(
            events, ["runtime.start", "agent.recover", "agent.dispatch", "channels.start"]
        )
        await lifespan.stop()
        self.assertLess(events.index("channels.fence"), events.index("computer.begin_shutdown"))
        self.assertLess(events.index("channels.stop"), events.index("runtime.stop"))

    async def test_unsettled_channel_blocks_teardown_and_can_be_observed_again(self):
        events = []
        channels = _Channels(events)
        lifespan = self.compose(events, channels)
        await lifespan.start()
        channels.incomplete = True
        with self.assertRaisesRegex(RuntimeError, "channel_shutdown_unconfirmed"):
            await lifespan.stop()
        self.assertNotIn("runtime.stop", events)
        self.assertNotIn("agent.stop", events)
        channels.incomplete = False
        await lifespan.stop()
        self.assertEqual(events.count("channels.fence"), 1)
        self.assertEqual(events.count("channels.stop"), 2)
        self.assertEqual(events[-1], "runtime.stop")

    async def test_request_drain_fences_admission_without_settling_active_custody(self):
        events = []
        lanes = SequentialHttpServerExecutionLanes(start_max_workers=1, control_max_workers=1)
        custody = _RetryableSequentialHttpCustody(events)
        custody.complete = True
        lifespan = AppServerLifespan(
            mounted_runtime=_LifecycleRuntime(events),
            memory_wake_worker=None,
            computer_executions=_LifecycleComputerExecution(events),
            channel_host_supervisor=_Channels(events),
            sequential_http_challenge_custody=custody,
            sequential_http_execution_lanes=lanes,
        )
        self.addAsyncCleanup(lifespan.stop)
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def already_admitted():
            entered.set()
            if not release.wait(2):
                raise AssertionError("fixture request was not released")
            return "original completed"

        await lifespan.start()
        request = asyncio.create_task(lanes.run_start(already_admitted))
        self.assertTrue(await asyncio.to_thread(entered.wait, 1))
        with patch.object(
            SequentialHttpServerExecutionLanes,
            "begin_shutdown",
            autospec=True,
            side_effect=SequentialHttpServerExecutionLanes.begin_shutdown,
        ) as fence:
            lifespan.begin_request_drain()
            lifespan.begin_request_drain()
            self.assertEqual(
                events,
                ["runtime.start", "channels.start", "channels.fence", "computer.begin_shutdown"],
            )
            self.assertFalse(request.done())
            for admit in (lanes.run_start, lanes.run_control, lanes.run_query):
                with self.assertRaisesRegex(RuntimeError, "capacity is unavailable"):
                    await admit(lambda: self.fail("new work was admitted during drain"))
            with self.assertRaisesRegex(RuntimeError, "already stopped"):
                await lifespan.start()
            release.set()
            self.assertEqual(await request, "original completed")
            await lifespan.stop()
            self.assertEqual(fence.call_count, 1)
        self.assertEqual(events.count("channels.fence"), 1)
        self.assertEqual(events.count("computer.begin_shutdown"), 1)
        self.assertEqual(events.count("sequential.begin_shutdown"), 1)
        self.assertLess(events.index("sequential.begin_shutdown"), events.index("channels.stop"))
        self.assertEqual(events[-1], "runtime.stop")

    async def test_failed_early_fence_still_fences_other_admission_and_is_retryable(self):
        for participant in ("channel", "computer"):
            with self.subTest(participant=participant):
                events = []
                channels = _Channels(events)
                computer = _LifecycleComputerExecution(events)
                lifespan = AppServerLifespan(
                    mounted_runtime=_LifecycleRuntime(events),
                    memory_wake_worker=None,
                    computer_executions=computer,
                    channel_host_supervisor=channels,
                )
                self.addAsyncCleanup(lifespan.stop)
                await lifespan.start()
                target = channels if participant == "channel" else computer
                original = target.begin_shutdown
                attempts = 0

                def fail_once(original=original):
                    nonlocal attempts
                    attempts += 1
                    original()
                    if attempts == 1:
                        raise RuntimeError("fixture admission fence failed")

                with patch.object(target, "begin_shutdown", side_effect=fail_once):
                    with self.assertRaisesRegex(RuntimeError, "fixture admission fence failed"):
                        lifespan.begin_request_drain()
                    self.assertIn("channels.fence", events)
                    self.assertIn("computer.begin_shutdown", events)
                    self.assertNotIn("channels.stop", events)
                    self.assertNotIn("computer.finish_shutdown", events)
                    self.assertNotIn("runtime.stop", events)
                    await lifespan.stop()
                self.assertEqual(attempts, 2)
                other_event = (
                    "computer.begin_shutdown" if participant == "channel" else "channels.fence"
                )
                self.assertEqual(events.count(other_event), 1)
                self.assertEqual(events[-1], "runtime.stop")
