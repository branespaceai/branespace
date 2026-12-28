from __future__ import annotations

import asyncio
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import patch

from branespace.app.server.features.agents.agent_runs import (
    sequential_execution_lanes as lanes_module,
)
from branespace.app.server.features.agents.agent_runs.sequential_composition import (
    AppSequentialAgentRunsHttpEndpoint,
)
from branespace.app.server.features.agents.agent_runs.sequential_execution_lanes import (
    SequentialHttpServerExecutionLanes,
)
from branespace.app.services.agents.runs.sequential.callbacks.computer.approval.approval import (
    SequentialComputerOperationApprovalDenied,
)
from branespace.app.services.governance.local_access.web_shell_presenter import (
    WebShellPresenterBootstrap,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunApprovalDecisionValue,
)
from tests.integration.agents.runs.sequential.computer import (
    test_web_operation_approval as presenter_tests,
)
from tests.integration.agents.runs.sequential.computer import (
    web_operation_fixtures as presenter_fixtures,
)
from tests.integration.agents.runs.sequential.http import (
    test_endpoint_composition as endpoint_tests,
)
from tests.integration.agents.runs.sequential.http import test_routes as route_tests
from tests.integration.agents.runs.sequential.http.challenge_custody_fixtures import _id
from tests.integration.agents.runs.sequential.http.test_routes import (
    AUTHORIZATION,
    CHALLENGES,
    _Verifier,
)
from tests.support.substrate.home import sqlite_storage_provider


class SequentialHttpRouteResponseTests(unittest.TestCase):
    _setup_routes = route_tests.SequentialHttpRouteTests.setUp
    assert_no_store = route_tests.SequentialHttpRouteTests.assert_no_store
    _headers = route_tests.SequentialHttpRouteTests._headers
    _client = route_tests.SequentialHttpRouteTests._client

    def test_second_live_tab_reads_absence_but_cannot_read_another_tabs_pending_packet(self):
        fixture = presenter_tests.SequentialWebComputerOperationApprovalTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        presenter = fixture._presenter()
        self.addCleanup(presenter.close)
        other = fixture.registry.redeem(
            bootstrap=WebShellPresenterBootstrap(handoff_code=fixture.registry.issue_handoff()),
            shell_origin=presenter_fixtures._ORIGIN,
            actor_id=fixture.session.actor_id,
            authority_scope=fixture.session.authority_scope,
            host_generation_id=fixture.context.session.host_generation_id,
        )
        challenge_id = fixture.delegation.scope.challenge_id
        lanes = SequentialHttpServerExecutionLanes(start_max_workers=1)
        self.addCleanup(lanes.close_after_custody_settlement)
        endpoint = AppSequentialAgentRunsHttpEndpoint(
            app_home=fixture.app_home,
            storage_provider=sqlite_storage_provider(fixture.app_home),
            plugin_source_roots=(),
            mounted_runtime=cast(Any, object()),
            authority_scope=route_tests.AUTHORITY_SCOPE,
            challenge_custody=cast(Any, object()),
            command_coordinator=cast(Any, object()),
            execution_lanes=lanes,
            shell_origin=presenter_fixtures._ORIGIN,
            function_tool_control=SimpleNamespace(
                computer_presenter_for_challenge=lambda selected: (
                    presenter if selected == challenge_id else None
                ),
            ),
        )
        client = self._client(endpoint, _Verifier())
        self.addCleanup(client.close)
        path = f"{CHALLENGES}/{challenge_id}/computer-operation-approval"

        def read(selector):
            return client.get(
                path,
                headers={
                    "Authorization": AUTHORIZATION,
                    "Branespace-Presenter-Session-Id": selector,
                },
            )

        initial = read(other.presenter_session_id)
        self.assertEqual(initial.status_code, 200, initial.text)
        self.assertEqual(initial.json()["state"], "none")
        self.assert_no_store(initial)
        self.assertEqual(client.get(path).status_code, 401)
        self.assertEqual(read(_id(914)).json()["state"], "unavailable")

        def inspect_then_deny():
            packet = fixture._wait_for_packet(presenter)
            blocked = read(other.presenter_session_id)
            allowed = read(fixture.session.presenter_session_id)
            presenter.decide_computer_operation_approval(
                fixture._command(packet, SequentialRunApprovalDecisionValue.DENY)
            )
            return blocked, allowed

        with ThreadPoolExecutor(max_workers=1) as executor:
            observation = executor.submit(inspect_then_deny)
            with self.assertRaises(SequentialComputerOperationApprovalDenied):
                fixture._ceremony(presenter).approve_operation(
                    delegation=fixture.delegation,
                    preparation=fixture._preparation(_id(109)),
                    request=presenter_fixtures._request(),
                    callback_ordinal=1,
                    predicate_ordinal=1,
                )
            blocked, allowed = observation.result(timeout=5)
        self.assertEqual(blocked.status_code, 503, blocked.text)
        self.assertEqual(blocked.json()["state"], "unavailable")
        self.assertIsNone(blocked.json()["packet"])
        self.assertEqual(allowed.status_code, 200, allowed.text)
        self.assertEqual(allowed.json()["state"], "pending")
        self.assert_no_store(blocked)
        self.assert_no_store(allowed)
        self.assertEqual(read(other.presenter_session_id).json()["state"], "none")
        fixture._assert_no_t1_facts()


class SequentialHttpApprovalQueryAdmissionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        with patch.object(lanes_module, "process_cpu_count", return_value=2):
            self.lanes = SequentialHttpServerExecutionLanes()
        self.tasks = []
        self.release = threading.Event()

    async def asyncTearDown(self):
        self.release.set()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        self.lanes.close_after_custody_settlement()

    def query(self, operation):
        task = asyncio.create_task(self.lanes.run_query(operation))
        self.tasks.append(task)
        return task

    async def occupy_workers(self, admit=None):
        admit = self.lanes.run_query if admit is None else admit
        entered = [threading.Event(), threading.Event()]

        def blocked(marker):
            marker.set()
            if not self.release.wait(2):
                raise AssertionError("read fixture did not release")
            return "finished"

        tasks = [
            asyncio.create_task(admit(lambda marker=marker: blocked(marker))) for marker in entered
        ]
        self.tasks.extend(tasks)
        for marker in entered:
            self.assertTrue(await asyncio.to_thread(marker.wait, 1))
        return tasks

    async def drained(self):
        async def wait():
            while self.lanes._query.in_flight:
                await asyncio.sleep(0)

        await asyncio.wait_for(wait(), 1)

    async def test_four_simultaneous_healthy_approval_reads_all_resolve_absence(self):
        custody = endpoint_tests._Custody()
        endpoint = endpoint_tests._endpoint(
            custody=custody, commands=endpoint_tests._Commands(), execution_lanes=self.lanes
        )
        outcomes = await asyncio.gather(
            *(
                endpoint.pending_computer_operation_approval(
                    authority_scope=endpoint_tests._AUTHORITY_SCOPE,
                    shell_origin=None,
                    challenge_id=_id(number),
                    presenter_session_id=_id(20),
                )
                for number in range(1, 5)
            )
        )
        self.assertEqual([result.state.value for result in outcomes], ["none"] * 4)
        self.assertEqual(len(custody.calls), 4)
        self.assertTrue(all(call["thread_id"] != threading.get_ident() for call in custody.calls))

    async def test_cancelled_waiting_reads_are_removed_without_executor_tombstones(self):
        await self.occupy_workers()
        cancelled = [
            self.query(lambda: self.fail("cancelled waiting read executed")) for _ in range(32)
        ]
        await asyncio.sleep(0)
        self.assertEqual(len(self.lanes._query.waiters), 32)
        for request in cancelled:
            request.cancel()
        results = await asyncio.gather(*cancelled, return_exceptions=True)
        self.assertTrue(all(type(result) is asyncio.CancelledError for result in results))
        self.assertEqual(len(self.lanes._query.waiters), 0)
        self.assertEqual(self.lanes._query.in_flight, 2)
        self.release.set()
        await self.drained()
        self.assertEqual(await self.lanes.run_query(lambda: "next read"), "next read")

    async def test_timeout_retains_running_capacity_and_expired_queued_reads_never_run(self):
        with patch.object(lanes_module, "SEQUENTIAL_HTTP_QUERY_TIMEOUT_SECONDS", 0.04):
            running = await self.occupy_workers()
            queued = [
                self.query(lambda: self.fail("expired queued read executed")) for _ in range(16)
            ]
            results = await asyncio.gather(*running, *queued, return_exceptions=True)
        self.assertTrue(all(type(result) is TimeoutError for result in results), results)
        self.assertEqual(self.lanes._query.in_flight, 2)
        self.assertEqual(len(self.lanes._query.waiters), 0)
        with (
            patch.object(lanes_module, "SEQUENTIAL_HTTP_QUERY_TIMEOUT_SECONDS", 0.02),
            self.assertRaises(TimeoutError),
        ):
            await self.lanes.run_query(lambda: self.fail("timed-out read released too early"))
        self.release.set()
        await self.drained()
        self.assertEqual(await self.lanes.run_query(lambda: "next read"), "next read")

    async def test_cancelled_running_read_keeps_capacity_until_late_failure_is_observed(self):
        loop = asyncio.get_running_loop()
        previous_handler, unhandled = loop.get_exception_handler(), []
        loop.set_exception_handler(lambda _loop, context: unhandled.append(context))
        self.addCleanup(loop.set_exception_handler, previous_handler)
        entered = threading.Event()

        def failing_read():
            entered.set()
            if not self.release.wait(2):
                raise AssertionError("read fixture did not release")
            raise RuntimeError("late read failure")

        request = self.query(failing_read)
        self.assertTrue(await asyncio.to_thread(entered.wait, 1))
        request.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await request
        self.assertEqual(self.lanes._query.in_flight, 1)
        self.release.set()
        await self.drained()
        await asyncio.sleep(0)
        self.assertEqual(unhandled, [])
        self.assertEqual(await self.lanes.run_query(lambda: "next read"), "next read")

    async def test_shutdown_rejects_queued_reads_without_revoking_running_reads(self):
        running = await self.occupy_workers()
        queued = self.query(lambda: self.fail("queued read executed after admission fence"))
        await asyncio.sleep(0)
        self.lanes.begin_shutdown()
        with self.assertRaisesRegex(RuntimeError, "capacity is unavailable"):
            await self.lanes.run_query(lambda: self.fail("read admitted after shutdown"))
        self.release.set()
        self.assertEqual(await asyncio.gather(*running), ["finished", "finished"])
        with self.assertRaisesRegex(RuntimeError, "lanes are closed"):
            await queued
        await self.drained()

    async def test_healthy_control_and_start_bursts_wait_instead_of_rejecting_by_count(self):
        for admit in (self.lanes.run_control, self.lanes.run_start):
            outcomes = await asyncio.gather(*(admit(lambda: "completed") for _ in range(32)))
            self.assertEqual(outcomes, ["completed"] * 32)

    async def test_effect_admission_cancellation_and_timeout_never_dispatch_queued_work(self):
        for name in ("control", "start"):
            with self.subTest(lane=name):
                admit = getattr(self.lanes, f"run_{name}")
                lane = getattr(self.lanes, f"_{name}")
                self.release.clear()
                with patch.object(lanes_module, "SEQUENTIAL_HTTP_ADMISSION_TIMEOUT_SECONDS", 0.04):
                    running = await self.occupy_workers(admit)
                    cancelled = asyncio.create_task(admit(lambda: self.fail("cancelled effect")))
                    await asyncio.sleep(0)
                    cancelled.cancel()
                    with self.assertRaises(asyncio.CancelledError):
                        await cancelled
                    self.assertEqual(len(lane.waiters), 0)
                    with self.assertRaises(TimeoutError):
                        await admit(lambda: self.fail("effect after admission deadline"))
                    self.assertEqual(len(lane.waiters), 0)
                    self.assertEqual(lane.in_flight, 2)
                    self.assertTrue(all(not task.done() for task in running))
                self.release.set()
                self.assertEqual(await asyncio.gather(*running), ["finished", "finished"])

    async def test_effect_caller_cancellation_keeps_running_work_and_shutdown_rejects_waiters(self):
        for name in ("control", "start"):
            # Separate owners let each lane exercise an actual shutdown fence.
            lanes = SequentialHttpServerExecutionLanes(start_max_workers=1, control_max_workers=1)
            entered, release = threading.Event(), threading.Event()
            calls = []

            def effect(entered=entered, release=release, calls=calls):
                entered.set()
                if not release.wait(1):
                    raise AssertionError("effect fixture did not release")
                calls.append("completed once")

            admit = getattr(lanes, f"run_{name}")
            running = asyncio.create_task(admit(effect))
            queued = None
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 1))
                running.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await running
                self.assertEqual(getattr(lanes, f"_{name}").in_flight, 1)
                queued = asyncio.create_task(admit(lambda: self.fail("effect after shutdown")))
                await asyncio.sleep(0)
                lanes.begin_shutdown()
                with self.assertRaisesRegex(RuntimeError, "lanes are closed"):
                    await queued
            finally:
                release.set()
                await asyncio.to_thread(lanes.close_after_custody_settlement)
            self.assertEqual(calls, ["completed once"])


if __name__ == "__main__":
    unittest.main()
