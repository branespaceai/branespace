from __future__ import annotations

import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from types import MappingProxyType, SimpleNamespace
from typing import Any, cast

from fastapi import HTTPException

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


class SequentialHttpRouteResponseTests(unittest.TestCase):
    setUp = route_tests.SequentialHttpRouteTests.setUp
    assert_no_store = route_tests.SequentialHttpRouteTests.assert_no_store
    _headers = route_tests.SequentialHttpRouteTests._headers
    _client = route_tests.SequentialHttpRouteTests._client

    def test_second_live_tab_reads_absence_but_cannot_read_another_tabs_pending_packet(self):
        fixture = presenter_tests.SequentialWebComputerOperationApprovalTests()
        fixture.setUp()
        self.addCleanup(fixture.tearDown)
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

        operation_query = self.client.get(
            f"{CHALLENGES}/{_id(1)}/computer-operation-approval",
            headers={
                "Authorization": AUTHORIZATION,
                "Branespace-Presenter-Session-Id": _id(15),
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
        oversized = self._client(oversized_endpoint, _Verifier()).get(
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


if __name__ == "__main__":
    unittest.main()
