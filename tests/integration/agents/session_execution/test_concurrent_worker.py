"""Independent conversations overlap while claims and settlement stay bounded."""

from __future__ import annotations

import asyncio
import tempfile
import unittest
from contextlib import suppress
from pathlib import Path
from threading import Event, Lock
from unittest.mock import patch

from httpx import ASGITransport, AsyncClient

from branespace.app.server.features.agents.agent_sessions import (
    AgentSessionWorker,
    AppAgentSessionEndpoint,
)
from branespace.kernel.domain.agents.sessions.session_turns import new_worker_generation_id
from tests.integration.agents.sessions.http_session_fixtures import AUTHORIZATION, PATH, route_app
from tests.support.agents.runs.session_service import (
    AUTHORITY_SCOPE,
    _SuccessfulAgentRunCommand,
    configured_service,
)


class _ControlledModelCalls:
    """Canonical test Run facts with a separately controlled wait for each call."""

    def __init__(self, home, *, storage_provider=None, before_wait=lambda: None):
        self.home = home
        self.storage_provider = storage_provider
        self.before_wait = before_wait
        self.started = [Event() for _ in range(6)]
        self.release = [Event() for _ in range(6)]
        self.lock = Lock()
        self.calls = []
        self.active = self.peak = 0
        self.uncertain = set()

    def invoke(self, **arguments):
        index = int(arguments["request_payload"]["goal"][0]["text"])
        command = _SuccessfulAgentRunCommand(
            app_home=self.home, storage_provider=self.storage_provider
        )

        def controlled_wait():
            self.before_wait()
            self.started[index].set()
            if not self.release[index].wait(10):
                raise AssertionError("Controlled model call was not released.")
            if index in self.uncertain:
                raise RuntimeError("Synthetic lost model response after dispatch.")

        command._after_history_selected = controlled_wait
        with self.lock:
            self.calls.append(index)
            self.active += 1
            self.peak = max(self.peak, self.active)
        try:
            return command.invoke(**arguments)
        finally:
            with self.lock:
                self.active -= 1

    def release_all(self):
        for event in self.release:
            event.set()


class ConcurrentSessionWorkerTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.service, self.preset_id, self.revision = configured_service(Path(self.directory.name))
        self.addCleanup(self.service.close)
        self.command = _ControlledModelCalls(self.service.app_home)
        self.app = route_app(AppAgentSessionEndpoint(service=self.service, worker=None))

    def worker(self):
        return AgentSessionWorker(
            service=self.service,
            command=self.command,
            authority_scope=AUTHORITY_SCOPE,
            generation_id=new_worker_generation_id(),
            poll_seconds=0.01,
        )

    def body(self, index):
        return {
            "preset_id": self.preset_id,
            "preset_revision": self.revision,
            "model_id": None,
            "goal": [{"type": "text", "text": str(index)}],
        }

    async def submit(self, client, index):
        created = await client.post(
            PATH, headers={**AUTHORIZATION, "Idempotency-Key": f"create-{index}"}, json={}
        )
        self.assertEqual(created.status_code, 201, created.text)
        session_id = created.json()["session"]["session_id"]
        submitted = await client.post(
            f"{PATH}/{session_id}/turns",
            headers={**AUTHORIZATION, "Idempotency-Key": f"submit-{index}"},
            json=self.body(index),
        )
        self.assertEqual(submitted.status_code, 202, submitted.text)
        return session_id, submitted.json()["turn"]["turn_id"]

    async def wait_started(self, index):
        self.assertTrue(
            await asyncio.to_thread(self.command.started[index].wait, 3),
            f"Independent session {index} did not start while earlier calls were blocked.",
        )

    async def states(self, client, turns):
        result = []
        for session_id, turn_id in turns:
            response = await client.get(f"{PATH}/{session_id}", headers=AUTHORIZATION)
            self.assertEqual(response.status_code, 200, response.text)
            result.append(
                next(t["state"] for t in response.json()["turns"] if t["turn_id"] == turn_id)
            )
        return result

    async def wait_states(self, client, turns, expected):
        async with asyncio.timeout(10):
            while (actual := await self.states(client, turns)) != expected:
                await asyncio.sleep(0.01)
        self.assertEqual(actual, expected)

    def test_four_sessions_overlap_excess_queue_and_same_session_stays_exclusive(self):
        async def exercise():
            async with AsyncClient(
                transport=ASGITransport(self.app), base_url="http://test"
            ) as client:
                turns = [await self.submit(client, index) for index in range(6)]
                worker = self.worker()
                await worker.start()
                try:
                    for index in range(4):
                        await self.wait_started(index)
                    self.assertEqual(
                        await self.states(client, turns), ["running"] * 4 + ["queued"] * 2
                    )
                    self.assertEqual(self.command.peak, 4)
                    conflict = await client.post(
                        f"{PATH}/{turns[0][0]}/turns",
                        headers={**AUTHORIZATION, "Idempotency-Key": "same-session-conflict"},
                        json=self.body(0),
                    )
                    self.assertEqual(conflict.status_code, 409, conflict.text)
                    self.command.release[0].set()
                    await self.wait_started(4)
                    self.assertFalse(self.command.started[5].is_set())
                    self.command.release_all()
                    await self.wait_states(client, turns, ["completed"] * 6)
                    self.assertEqual(sorted(self.command.calls), list(range(6)))
                    self.assertEqual(self.command.peak, 4)
                finally:
                    self.command.release_all()
                    await worker.stop()

        asyncio.run(exercise())

    def test_stop_drains_every_claim_and_cancellation_unknown_and_queued_restart_remain_exact(self):
        async def exercise():
            async with AsyncClient(
                transport=ASGITransport(self.app), base_url="http://test"
            ) as client:
                turns = [await self.submit(client, index) for index in range(6)]
                self.command.uncertain.add(1)
                worker = self.worker()
                await worker.start()
                try:
                    for index in range(4):
                        await self.wait_started(index)
                    for index in (0, 4):
                        self.service.cancel_turn(
                            session_id=turns[index][0],
                            turn_id=turns[index][1],
                            command_origin="local.http",
                            authority_scope=AUTHORITY_SCOPE,
                            idempotency_key=f"cancel-{index}",
                        )
                    stopping = asyncio.create_task(worker.stop())
                    await asyncio.sleep(0)
                    self.assertFalse(stopping.done(), "Shutdown abandoned active model calls.")
                    self.command.release_all()
                    await asyncio.wait_for(stopping, 10)
                    expected = [
                        "cancelled",
                        "outcome_unknown",
                        "completed",
                        "completed",
                        "cancelled",
                        "queued",
                    ]
                    self.assertEqual(await self.states(client, turns), expected)
                    self.assertEqual(sorted(self.command.calls), [0, 1, 2, 3])
                    successor = self.worker()
                    await successor.start()
                    try:
                        await self.wait_states(client, turns, expected[:-1] + ["completed"])
                        self.assertEqual(sorted(self.command.calls), [0, 1, 2, 3, 5])
                    finally:
                        await successor.stop()
                finally:
                    self.command.release_all()
                    await worker.stop()

        asyncio.run(exercise())

    def test_consumer_failure_fences_claims_without_cancelling_sibling_effects(self):
        async def exercise():
            async with AsyncClient(
                transport=ASGITransport(self.app), base_url="http://test"
            ) as client:
                turns = [await self.submit(client, index) for index in range(6)]
                worker = self.worker()
                await worker.start()
                try:
                    for index in range(4):
                        await self.wait_started(index)
                    with patch.object(
                        self.service,
                        "poll_next_turn",
                        side_effect=RuntimeError("claim unavailable"),
                    ) as poll:
                        self.command.release[0].set()
                        async with asyncio.timeout(10):
                            while not worker._stopping:
                                await asyncio.sleep(0.01)
                        poll.assert_called_once()
                        self.assertEqual(
                            await self.states(client, turns),
                            ["completed", "running", "running", "running", "queued", "queued"],
                        )
                        self.assertFalse(worker._task.done())
                        self.command.release_all()
                        with self.assertRaisesRegex(RuntimeError, "claim unavailable"):
                            await worker.stop()
                    self.assertEqual(
                        await self.states(client, turns), ["completed"] * 4 + ["queued"] * 2
                    )
                    self.assertEqual(sorted(self.command.calls), [0, 1, 2, 3])
                finally:
                    self.command.release_all()
                    with suppress(RuntimeError):
                        await worker.stop()

        asyncio.run(exercise())
