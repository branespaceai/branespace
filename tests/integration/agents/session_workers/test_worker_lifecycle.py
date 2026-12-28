from __future__ import annotations

import asyncio
import unittest
from contextlib import ExitStack, closing, contextmanager
from functools import partial
from threading import Event
from types import SimpleNamespace

from branespace.app.server.features.agents.agent_sessions import (
    AppAgentSessionEndpoint,
)
from branespace.app.server.features.agents.agent_sessions.polling import AgentWorkPolling
from branespace.app.services.agents.sessions import AgentSessionService
from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionTurnState,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from tests.integration.agents.session_workers.worker_fixtures import (
    _running,
    _worker,
)
from tests.support.agents.runs.session_service import (
    AUTHORITY_SCOPE,
    CORE_PLUGIN_SOURCE_ROOT,
    _BlockingSuccessfulAgentRunCommand,
    _SuccessfulAgentRunCommand,
    create_and_submit,
    managed_session_service,
)


@contextmanager
def _service_with_submit():
    with managed_session_service() as (service, preset_id, preset_revision):
        submit = partial(
            create_and_submit, service, preset_id=preset_id, preset_revision=preset_revision
        )
        yield service, submit


def _reopen(service):
    return closing(
        AgentSessionService(
            app_home=service.app_home, plugin_source_roots=(CORE_PLUGIN_SOURCE_ROOT,)
        )
    )


class DurableAgentSessionWorkerTests(unittest.TestCase):
    def _exercise_thread_wake(self, *, shared):
        with (
            managed_session_service() as (service, preset_id, preset_revision),
            ExitStack() as cleanup,
        ):
            created = service.create_session(
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="thread-wake-create",
            )
            command = _SuccessfulAgentRunCommand(app_home=service.app_home)

            polling = AgentWorkPolling(service._execution.provider) if shared else None
            if polling is not None:
                cleanup.callback(polling.stop)
            worker = _worker(
                service,
                command,
                poll_seconds=30.0,
                work_poll=None if polling is None else polling.subscribe(),
            )
            endpoint = AppAgentSessionEndpoint(service=service, worker=worker)

            async def exercise() -> str:
                # Construct outside the loop, but stop polling before the loop closes.
                with cleanup.pop_all():
                    if polling is not None:
                        polling.start()
                    async with _running(worker):
                        await asyncio.sleep(0.05)
                        submitted = await asyncio.to_thread(
                            endpoint.submit_turn,
                            session_id=created.session.session_id,
                            preset_id=preset_id,
                            preset_revision=preset_revision,
                            model_id=None,
                            text_blocks=("Wake Core from the HTTP worker thread.",),
                            authority_scope=AUTHORITY_SCOPE,
                            idempotency_key="thread-wake-submit",
                        )
                        for _ in range(100):
                            current = service.get_turn(
                                session_id=created.session.session_id,
                                turn_id=submitted.turn.turn_id,
                            )
                            if current.state == AgentSessionTurnState.COMPLETED.value:
                                return submitted.turn.turn_id
                            await asyncio.sleep(0.01)
                        self.fail("cross-thread wake did not dispatch before the 30s poll")

            turn_id = asyncio.run(exercise())
            completed = service.get_turn(
                session_id=created.session.session_id,
                turn_id=turn_id,
            )

        self.assertEqual(command.invocation_count, 1)
        self.assertEqual(completed.state, AgentSessionTurnState.COMPLETED.value)

    def test_running_cancellation_fences_output_and_settles_after_provider_returns(self) -> None:
        with _service_with_submit() as (service, submit):
            submitted = submit(suffix="running-cancel")
            command = _BlockingSuccessfulAgentRunCommand(app_home=service.app_home)
            worker = _worker(service, command)

            async def exercise() -> None:
                async with _running(worker, release=command.release):
                    started = await asyncio.to_thread(command.started.wait, 1.0)
                    self.assertTrue(started, "provider call did not start")
                    requested = await asyncio.to_thread(
                        service.cancel_turn,
                        session_id=submitted.session_id,
                        turn_id=submitted.turn_id,
                        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                        authority_scope=AUTHORITY_SCOPE,
                        idempotency_key="running-cancel-command",
                    )
                    self.assertEqual(
                        requested.turn.state,
                        AgentSessionTurnState.CANCELLATION_REQUESTED.value,
                    )
                    command.release.set()
                    for _ in range(100):
                        current = service.get_turn(
                            session_id=submitted.session_id,
                            turn_id=submitted.turn_id,
                        )
                        if current.state == AgentSessionTurnState.CANCELLED.value:
                            return
                        await asyncio.sleep(0.01)
                    self.fail("running cancellation did not settle")

            asyncio.run(exercise())
            current = service.get_turn(
                session_id=submitted.session_id,
                turn_id=submitted.turn_id,
            )

        self.assertEqual(current.state, AgentSessionTurnState.CANCELLED.value)
        self.assertEqual(current.output_text_blocks, ())
        self.assertIsNone(current.output_message_id)
        self.assertEqual(current.job_id, command.job_id)

    def test_worker_shutdown_waits_for_an_in_flight_provider_call_to_settle(self) -> None:
        with _service_with_submit() as (service, submit):
            submitted = submit(suffix="shutdown")
            command = _BlockingSuccessfulAgentRunCommand(app_home=service.app_home)
            worker = _worker(service, command)

            async def exercise() -> None:
                stopping = None
                try:
                    await worker.start()
                    started = await asyncio.to_thread(command.started.wait, 1.0)
                    self.assertTrue(started, "provider call did not start")
                    stopping = asyncio.create_task(worker.stop())
                    await asyncio.sleep(0.02)
                    self.assertFalse(stopping.done(), "shutdown abandoned active provider custody")
                finally:
                    command.release.set()
                    await asyncio.wait_for(
                        stopping if stopping is not None else worker.stop(), timeout=1.0
                    )

            asyncio.run(exercise())
            with _reopen(service) as reader:
                reopened = reader.get_turn(
                    session_id=submitted.session_id, turn_id=submitted.turn_id
                )

        self.assertEqual(reopened.state, AgentSessionTurnState.COMPLETED.value)
        self.assertEqual(reopened.output_text_blocks, ("durable model output",))


class WorkerUpdatePauseTests(unittest.IsolatedAsyncioTestCase):
    def worker(self, claim=lambda **_kwargs: None):
        service = SimpleNamespace(
            reconcile_pending_content_deletions=lambda: None,
            reconcile_interrupted_turns=lambda: SimpleNamespace(outcome_unknown_turn_ids=()),
            poll_next_turn=claim,
        )
        return _worker(service, None)

    async def settled(self, worker, hold):
        async with asyncio.timeout(2):
            while not worker.update_pause_settled(hold):
                await asyncio.sleep(0.001)

    async def test_cancelled_consumer_cannot_report_idle_while_its_database_call_is_live(self):
        entered, release, completed = Event(), Event(), Event()

        def claim(**_kwargs):
            entered.set()
            if not release.wait(2):
                raise AssertionError("claim was not released")
            completed.set()
            return None

        worker = self.worker(claim)
        await worker.start()
        try:
            self.assertTrue(await asyncio.to_thread(entered.wait, 1))
            hold = worker.pause_for_update()
            worker._task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await worker._task
            self.assertFalse(completed.is_set())
            with self.assertRaises(RuntimeError):
                worker.update_pause_settled(hold)
            with self.assertRaises(RuntimeError):
                worker.resume_after_update(hold)
        finally:
            release.set()
            self.assertTrue(await asyncio.to_thread(completed.wait, 1))
            with self.assertRaises(asyncio.CancelledError):
                await worker.stop()


if __name__ == "__main__":
    unittest.main()
