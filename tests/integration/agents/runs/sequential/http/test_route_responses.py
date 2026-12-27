from __future__ import annotations

import asyncio
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from types import MappingProxyType, SimpleNamespace
from typing import Any, cast
from unittest.mock import patch

from fastapi import HTTPException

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
from branespace.kernel.domain.agents.sequential.admission.sequential_command_results import (
    AgentRunSequentialCommandResultState,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunApprovalDecisionResultState,
    SequentialRunApprovalDecisionValue,
    new_sequential_run_approval_decision_result,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.surfaces.http.features.agents.agent_runs.sequential.contracts import (
    ProfileAwareAgentRunInspectionKind,
    ProfileAwareAgentRunInspectionProjection,
    SequentialComputerOperationApprovalDecisionProjection,
    SequentialComputerOperationApprovalDecisionState,
    SequentialComputerOperationApprovalQueryState,
    SequentialRunChallengePreparationState,
)
from branespace.surfaces.http.features.agents.agent_runs.sequential.routes import (
    approval_decision_status_code,
    no_store_json,
    operation_decision_status_code,
    operation_query_status_code,
    preparation_status_code,
    sequential_command_status_code,
)
from branespace.surfaces.http.features.agents.agent_runs.sequential.schema_primitives import (
    MAX_HTTP_RESPONSE_BYTES,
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
from tests.integration.agents.runs.sequential.http.test_routes import (
    AUTHORIZATION,
    BASE,
    CHALLENGES,
    START,
    _cancel_payload,
    _command_result,
    _Endpoint,
    _id,
    _initial_decision_payload,
    _legacy_inspection,
    _operation_decision_payload,
    _prepare_request_payload,
    _prepare_result,
    _UnboundedResponseModel,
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

    def test_endpoint_response_identities_and_response_ceiling_fail_closed(self) -> None:
        self._setup_routes()
        self.endpoint.prepare_result = _prepare_result(web=False)
        prepare = self.client.post(
            CHALLENGES,
            headers=self._headers(origin=True),
            json=_prepare_request_payload(),
        )

        self.endpoint.initial_result = new_sequential_run_approval_decision_result(
            challenge_id=_id(99),
            state=SequentialRunApprovalDecisionResultState.APPROVED,
        )
        initial = self.client.post(
            f"{CHALLENGES}/{_id(1)}/approval-decisions",
            headers=self._headers(origin=True),
            json=_initial_decision_payload(),
        )

        self.endpoint.start_result = replace(
            _command_result(cancellation=False),
            challenge_id=_id(99),
        )
        start = self.client.post(
            START,
            headers=self._headers(idempotency_key="start-key"),
            json=to_json_compatible(_prepare_result().challenge_packet.to_transport_payload()),
        )

        self.endpoint.operation_query = replace(self.endpoint.operation_query, approval_id=_id(99))
        operation_query = self.client.get(
            f"{CHALLENGES}/{_id(1)}/computer-operation-approval",
            headers={
                "Authorization": AUTHORIZATION,
                "Branespace-Presenter-Session-Id": _id(14),
            },
        )

        self.endpoint.operation_decision = SequentialComputerOperationApprovalDecisionProjection(
            approval_id=_id(99),
            state=SequentialComputerOperationApprovalDecisionState.APPROVED,
        )
        operation_decision = self.client.post(
            f"{CHALLENGES}/{_id(1)}/computer-operation-approvals/{_id(12)}/decisions",
            headers=self._headers(origin=True),
            json=_operation_decision_payload(),
        )

        self.endpoint.cancel_result = replace(
            _command_result(cancellation=True),
            job_id=_id(99),
        )
        cancel = self.client.post(
            f"{START}/{_id(3)}/cancellations",
            headers=self._headers(idempotency_key="cancel-key"),
            json=_cancel_payload(),
        )

        self.endpoint.inspection_result = _legacy_inspection("another-job")
        inspection = self.client.get(
            f"{BASE}/legacy-id",
            headers=self._headers(),
        )

        for response in (
            prepare,
            initial,
            start,
            operation_query,
            operation_decision,
            cancel,
            inspection,
        ):
            self.assertEqual(response.status_code, 503, response.text)
            self.assert_no_store(response)

        oversized_payload = dict(_legacy_inspection("legacy-id").legacy_payload or {})
        oversized_payload["errors"] = ["PRIVATE" + ("x" * MAX_HTTP_RESPONSE_BYTES)]
        oversized_endpoint = _Endpoint()
        oversized_endpoint.inspection_result = ProfileAwareAgentRunInspectionProjection(
            profile_kind=ProfileAwareAgentRunInspectionKind.LEGACY,
            execution_profile=None,
            sequential_payload=None,
            legacy_payload=MappingProxyType(oversized_payload),
        )
        oversized_client = self._client(oversized_endpoint, _Verifier())
        self.addCleanup(oversized_client.close)
        oversized = oversized_client.get(
            f"{BASE}/legacy-id",
            headers=self._headers(),
        )
        self.assertEqual(oversized.status_code, 503, oversized.text)
        self.assert_no_store(oversized)
        self.assertLessEqual(len(oversized.content), MAX_HTTP_RESPONSE_BYTES)
        self.assertNotIn("PRIVATE", oversized.text)

        with self.assertRaises(HTTPException) as raised:
            no_store_json(
                _UnboundedResponseModel(value="x" * MAX_HTTP_RESPONSE_BYTES),
                status_code=200,
            )
        self.assertEqual(raised.exception.status_code, 503)
        self.assertEqual(raised.exception.headers, {"Cache-Control": "no-store"})

    def test_status_mappings_are_closed_for_every_result_state(self) -> None:
        self.assertEqual(
            {
                state.value: sequential_command_status_code(state)
                for state in AgentRunSequentialCommandResultState
            },
            {
                "command_denied": 422,
                "unavailable": 503,
                "challenge_required": 409,
                "challenge_expired": 410,
                "approval_denied": 403,
                "duplicate_in_progress": 202,
                "duplicate_completed": 200,
                "duplicate_failed": 200,
                "idempotency_conflict": 409,
                "already_running": 409,
                "cancellation_in_progress": 409,
                "revision_conflict": 409,
                "already_terminal": 409,
                "cancelled": 200,
                "failed": 200,
                "outcome_unknown": 503,
                "succeeded": 200,
            },
        )
        self.assertEqual(
            {
                state.value: preparation_status_code(state)
                for state in SequentialRunChallengePreparationState
            },
            {
                "prepared": 201,
                "resource_quarantined": 423,
                "approved_exists": 409,
                "active_limit_reached": 409,
                "unavailable": 503,
                "outcome_unknown": 503,
            },
        )
        self.assertEqual(
            {
                state.value: approval_decision_status_code(state)
                for state in SequentialRunApprovalDecisionResultState
            },
            {
                "approved": 200,
                "denied": 200,
                "expired": 410,
                "already_decided": 409,
                "unavailable": 503,
                "outcome_unknown": 503,
            },
        )
        self.assertEqual(
            {
                state.value: operation_query_status_code(state)
                for state in SequentialComputerOperationApprovalQueryState
            },
            {"pending": 200, "none": 200, "unavailable": 503, "outcome_unknown": 503},
        )
        self.assertEqual(
            {
                state.value: operation_decision_status_code(state)
                for state in SequentialComputerOperationApprovalDecisionState
            },
            {
                "approved": 200,
                "denied": 200,
                "expired": 410,
                "already_decided": 409,
                "unavailable": 503,
                "outcome_unknown": 503,
            },
        )

    def test_framework_redirects_and_method_errors_are_no_store_and_do_no_work(self) -> None:
        self._setup_routes()
        route_paths = (
            CHALLENGES,
            f"{CHALLENGES}/{_id(1)}/approval-decisions",
            START,
            f"{CHALLENGES}/{_id(1)}/computer-operation-approval",
            f"{CHALLENGES}/{_id(1)}/computer-operation-approvals/{_id(12)}/decisions",
            f"{START}/{_id(3)}/cancellations",
            f"{BASE}/legacy-id",
        )
        for route_path in route_paths:
            with self.subTest(route_path=route_path):
                redirect = self.client.get(
                    f"{route_path}/",
                    headers=self._headers(),
                    follow_redirects=False,
                )
                self.assertEqual(redirect.status_code, 307, redirect.text)
                self.assert_no_store(redirect)
        wrong_method = self.client.put(START, headers=self._headers())
        self.assertEqual(wrong_method.status_code, 405, wrong_method.text)
        self.assert_no_store(wrong_method)
        for reserved_profile_path in (START, f"{BASE}/memory-aware"):
            with self.subTest(reserved_profile_path=reserved_profile_path):
                reserved_get = self.client.get(
                    reserved_profile_path,
                    headers=self._headers(),
                )
                self.assertEqual(reserved_get.status_code, 405, reserved_get.text)
                self.assertEqual(reserved_get.headers["allow"], "POST")
                self.assert_no_store(reserved_get)
        missing = self.client.get(
            f"{BASE}/sequential/not/a/route",
            headers=self._headers(),
        )
        self.assertEqual(missing.status_code, 404, missing.text)
        self.assert_no_store(missing)
        self.assertEqual(self.endpoint.calls, [])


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

    async def test_saturated_read_lane_cannot_starve_cancellation_or_start(self):
        await self.occupy_workers()
        for _ in range(16):
            self.query(lambda: "queued read")
        await asyncio.sleep(0)
        commands = endpoint_tests._Commands()
        endpoint = endpoint_tests._endpoint(
            custody=endpoint_tests._Custody(), commands=commands, execution_lanes=self.lanes
        )
        await asyncio.wait_for(
            endpoint.cancel(
                authority_scope=endpoint_tests._AUTHORITY_SCOPE,
                idempotency_key="cancel-during-read-burst",
                job_id=_id(3),
                cancel_request_payload={
                    "schema_id": "agent.run.cancel_request.sequential_trusted_host.v1",
                    "schema_version": 1,
                    "job_id": _id(3),
                    "run_id": _id(4),
                    "expected_delegation_revision": 1,
                },
            ),
            0.5,
        )
        self.assertEqual([call["operation"] for call in commands.calls], ["cancel"])
        self.assertEqual(
            await asyncio.wait_for(self.lanes.run_start(lambda: "start"), 0.5), "start"
        )
        self.assertEqual(len(self.lanes._query.waiters), 16)
        self.assertEqual(self.lanes._query.in_flight, 2)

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

    async def test_cancellation_during_capacity_handoff_releases_exactly_one_reserved_slot(self):
        await self.occupy_workers()
        request = self.query(lambda: self.fail("cancelled handoff read executed"))
        await asyncio.sleep(0)
        admission = next(iter(self.lanes._query.waiters))
        notification_entered, notification_release = threading.Event(), threading.Event()
        original = admission.ready.set_result

        def delayed_notification(result):
            notification_entered.set()
            if not notification_release.wait(1):
                raise AssertionError("admission fixture did not release")
            original(result)

        with patch.object(admission.ready, "set_result", side_effect=delayed_notification):
            try:
                self.release.set()
                self.assertTrue(await asyncio.to_thread(notification_entered.wait, 1))
                request.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await request
                await self.drained()
            finally:
                notification_release.set()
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
