import unittest

from branespace.app.server.application.lifespan import AppServerLifespan
from tests.system.computer.executions.lifespan_fixtures import (
    _LifecycleComputerExecution,
    _LifecycleRuntime,
    _RecoveringAgentSessionWorker,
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
