"""HTTP observation waits without retaining presenter waiters or worker threads."""

from __future__ import annotations

import asyncio
import unittest
from dataclasses import replace
from threading import Condition, Event
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import httpx

from branespace.app.server.features.agents.agent_sessions.function_tools import (
    AppFunctionToolWebEndpoint,
)
from branespace.app.services.agents.sessions.runtime.function_tool_web import (
    FunctionToolWebInitialSnapshot,
    FunctionToolWebTurn,
)
from branespace.app.services.governance.local_access.web_shell_presenter.waiting import ReviewWake
from branespace.surfaces.http.application.asgi import create_asgi_app
from tests.integration.agents.artifact_approvals import test_terminal_wait as fixture
from tests.integration.agents.function_tools.profiles.test_http_presets import (
    AUTHORIZATION,
    services,
)
from tests.support.http.fakes import FakeAuthorityVerifier
from tests.support.substrate.home import sqlite_storage_provider


class ApprovalHttpObservationTests(unittest.TestCase):
    setUpClass = classmethod(fixture.ArtifactApprovalTerminalWaitTests.setUpClass.__func__)
    initialize_disposable = fixture.ArtifactApprovalTerminalWaitTests.initialize_disposable
    initialize_runtime = fixture.ArtifactApprovalTerminalWaitTests.initialize_runtime
    storage_arguments = fixture.ArtifactApprovalTerminalWaitTests.storage_arguments
    require_current = fixture.ArtifactApprovalTerminalWaitTests.require_current
    make_owner = fixture.ArtifactApprovalTerminalWaitTests.make_owner

    def setUp(self):
        fixture.ArtifactApprovalTerminalWaitTests.setUp(self)
        self.endpoint = AppFunctionToolWebEndpoint(
            storage_provider=sqlite_storage_provider(self.home),
            app_home=self.home,
            plugin_source_roots=(),
            remote_catalog=None,
            mounted_runtime=SimpleNamespace(
                computer_resources=SimpleNamespace(host_generation_id=self.generation)
            ),
            presenter_registry=self.registry,
            shell_origin=self.parent_session.shell_origin,
            computer_process_gates=None,
        )
        # The actual presenter/authority remains composed; no Run is dispatched.
        self.endpoint._owner = lambda **_: SimpleNamespace(
            artifact_presentation=lambda **_: (self.presenter, self.owner._presenter)
        )
        self.app = create_asgi_app(
            services=replace(
                services(
                    None,
                    verifier=FakeAuthorityVerifier(authority_scope=f"app_home:{self.home}"),
                ),
                function_tool_web_endpoint=self.endpoint,
            )
        )
        self.headers = AUTHORIZATION | {
            "Branespace-Presenter-Session-Id": self.parent_session.presenter_session_id
        }
        self.path = f"/api/v1/agent-runs/{self.job_id}/computer-artifact-approval"
        self.query = {
            "tool_presenter_session_id": self.session.presenter_session_id,
            "after_revision": 0,
            "wait_ms": 2000,
        }

    def client(self):
        return httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app), base_url="http://fixture"
        )

    async def wait_for_calls(self, calls, count):
        async with asyncio.timeout(2):
            while calls.call_count < count:
                await asyncio.sleep(0.001)
        await asyncio.sleep(0.01)

    def test_seventeen_simultaneous_http_waits_leave_snapshot_and_workers_available(self):
        async def scenario():
            async with self.client() as client:
                with patch.object(
                    self.presenter, "wait_for_approval", wraps=self.presenter.wait_for_approval
                ) as reads:
                    pending = [
                        asyncio.create_task(
                            client.get(self.path, headers=self.headers, params=self.query)
                        )
                        for _ in range(17)
                    ]
                    try:
                        await self.wait_for_calls(reads, 17)
                        self.assertTrue(all(not task.done() for task in pending))
                        self.assertEqual(self.presenter._waiters, 0)
                        self.assertTrue(
                            all(call.kwargs["wait_ms"] == 0 for call in reads.call_args_list)
                        )
                        snapshot = await client.get(
                            self.path, headers=self.headers, params=self.query | {"wait_ms": 0}
                        )
                        self.assertEqual(snapshot.status_code, 200, snapshot.text)
                        self.assertEqual(snapshot.json()["state"], "idle")
                    finally:
                        for task in pending:
                            task.cancel()
                        await asyncio.gather(*pending, return_exceptions=True)
                    self.assertEqual(self.presenter._waiters, 0)
                    count = reads.call_count
                    await asyncio.sleep(0.05)
                    self.assertEqual(reads.call_count, count)

        asyncio.run(scenario())

    def test_cancelled_http_reads_leave_no_abandoned_waiter_and_next_read_succeeds(self):
        async def scenario():
            async with self.client() as client:
                with patch.object(
                    self.presenter, "wait_for_approval", wraps=self.presenter.wait_for_approval
                ) as reads:
                    for count in range(1, 18):
                        task = asyncio.create_task(
                            client.get(self.path, headers=self.headers, params=self.query)
                        )
                        await self.wait_for_calls(reads, count)
                        task.cancel()
                        with self.assertRaises(asyncio.CancelledError):
                            await task
                        self.assertEqual(self.presenter._waiters, 0)
                    result = await client.get(
                        self.path, headers=self.headers, params=self.query | {"wait_ms": 0}
                    )
                    self.assertEqual(result.status_code, 200, result.text)
                    self.assertEqual(result.json()["state"], "idle")

        asyncio.run(scenario())

    def test_actual_asgi_disconnect_ends_only_observation(self):
        async def scenario():
            disconnected = asyncio.Event()
            first = True
            sent = []

            async def receive():
                nonlocal first
                if first:
                    first = False
                    return {"type": "http.request", "body": b"", "more_body": False}
                await disconnected.wait()
                return {"type": "http.disconnect"}

            async def send(message):
                sent.append(message)

            request = httpx.Request(
                "GET", "http://fixture" + self.path, headers=self.headers, params=self.query
            )
            scope = {
                "type": "http",
                "asgi": {"version": "3.0"},
                "http_version": "1.1",
                "method": "GET",
                "scheme": "http",
                "path": self.path,
                "raw_path": self.path.encode(),
                "query_string": request.url.query,
                "root_path": "",
                "headers": [(key.lower(), value) for key, value in request.headers.raw],
                "client": ("127.0.0.1", 1),
                "server": ("fixture", 80),
            }
            with patch.object(
                self.presenter, "wait_for_approval", wraps=self.presenter.wait_for_approval
            ) as reads:
                task = asyncio.create_task(self.app(scope, receive, send))
                try:
                    await self.wait_for_calls(reads, 1)
                    disconnected.set()
                    await asyncio.wait_for(task, timeout=1.5)
                    self.assertEqual(reads.call_count, 1)
                finally:
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
            self.assertTrue(all(item.get("status", 200) == 200 for item in sent))
            self.assertFalse(self.presenter._closed)
            self.assertEqual(self.presenter._waiters, 0)
            self.assertIsNotNone(
                self.registry.resolve_tool_operation_session(
                    job_id=self.job_id, presenter_session_id=self.session.presenter_session_id
                )
            )

        asyncio.run(scenario())

    def test_deadline_returns_last_idle_state_and_each_read_rechecks_authority(self):
        async def scenario():
            async with self.client() as client:
                result = await client.get(
                    self.path, headers=self.headers, params=self.query | {"wait_ms": 30}
                )
                self.assertEqual(result.status_code, 200, result.text)
                self.assertEqual(result.json()["state"], "idle")
                with patch.object(
                    self.presenter, "wait_for_approval", wraps=self.presenter.wait_for_approval
                ) as reads:
                    task = asyncio.create_task(
                        client.get(self.path, headers=self.headers, params=self.query)
                    )
                    await self.wait_for_calls(reads, 1)
                    self.registry.close()
                    result = await asyncio.wait_for(task, timeout=1.5)
                    self.assertEqual(result.status_code, 503)
                self.assertEqual(self.presenter._waiters, 0)

        asyncio.run(scenario())

    def test_unchanged_http_wait_does_not_reenter_core_on_a_timer(self):
        async def scenario():
            async with self.client() as client:
                with patch.object(
                    self.presenter, "wait_for_approval", wraps=self.presenter.wait_for_approval
                ) as reads:
                    task = asyncio.create_task(
                        client.get(self.path, headers=self.headers, params=self.query)
                    )
                    try:
                        await self.wait_for_calls(reads, 1)
                        await asyncio.sleep(1.1)
                        self.assertEqual(reads.call_count, 1)
                        self.presenter._publish("unavailable", None)
                        result = await asyncio.wait_for(task, timeout=0.5)
                        self.assertEqual(result.status_code, 200)
                        self.assertEqual(result.json()["state"], "unavailable")
                        self.assertEqual(reads.call_count, 2)
                    finally:
                        task.cancel()
                        await asyncio.gather(task, return_exceptions=True)
                self.assertEqual(self.presenter._wake._listeners, set())

        asyncio.run(scenario())

    def test_nonholding_artifact_and_initial_snapshots_ignore_full_waiter_slots(self):
        self.presenter._waiters = 16
        try:
            result = self.presenter.wait_for_approval(**self.selectors, after_revision=0, wait_ms=0)
            self.assertEqual(result.state, "idle")
            self.assertEqual(self.presenter._waiters, 16)
        finally:
            self.presenter._waiters = 0
        owner = object.__new__(FunctionToolWebTurn)
        owner._condition, owner._finished = Condition(), Event()
        owner._wake = ReviewWake(owner._condition)
        owner._waiters = 16
        owner._snapshot = FunctionToolWebInitialSnapshot(1, "preparing", str(uuid4()))
        owner._require_surface = lambda **_: None
        self.assertEqual(owner.wait_for_initial(after_revision=1, wait_ms=0), owner._snapshot)
        self.assertEqual(owner._waiters, 16)

    def test_initial_http_observation_cancels_and_delivers_terminal_revision(self):
        owner = object.__new__(FunctionToolWebTurn)
        owner._home, owner._presenters = self.home, self.registry
        owner._mounted = self.endpoint._mounted
        owner._surface = dict(
            authority_scope=f"app_home:{self.home}",
            shell_origin=self.parent_session.shell_origin,
            presenter_session_id=self.parent_session.presenter_session_id,
        )
        owner._condition, owner._finished = Condition(), Event()
        owner._wake = ReviewWake(owner._condition)
        owner._waiters = 0
        turn_id, session_id = str(uuid4()), str(uuid4())
        owner._snapshot = FunctionToolWebInitialSnapshot(1, "preparing", turn_id)
        self.endpoint._owner = lambda **_: owner
        path = f"/api/v1/agent-sessions/{session_id}/function-tool-turns/{turn_id}/initial-consent"

        async def scenario():
            async with self.client() as client:
                with patch.object(owner, "wait_for_initial", wraps=owner.wait_for_initial) as reads:
                    task = asyncio.create_task(
                        client.get(
                            path,
                            headers=self.headers,
                            params={"after_revision": 1, "wait_ms": 5000},
                        )
                    )
                    await self.wait_for_calls(reads, 1)
                    task.cancel()
                    with self.assertRaises(asyncio.CancelledError):
                        await task
                    self.assertEqual(owner._waiters, 0)
                    task = asyncio.create_task(
                        client.get(
                            path,
                            headers=self.headers,
                            params={"after_revision": 1, "wait_ms": 5000},
                        )
                    )
                    await self.wait_for_calls(reads, 2)
                    owner._snapshot = FunctionToolWebInitialSnapshot(2, "finished", turn_id)
                    owner._finished.set()
                    owner._wake.signal("publication")
                    result = await asyncio.wait_for(task, timeout=2)
                    self.assertEqual(result.status_code, 200, result.text)
                    self.assertEqual(
                        (result.json()["revision"], result.json()["state"]), (2, "finished")
                    )
                    self.assertEqual(owner._waiters, 0)
                    self.assertTrue(
                        all(call.kwargs["wait_ms"] == 0 for call in reads.call_args_list)
                    )

        asyncio.run(scenario())
