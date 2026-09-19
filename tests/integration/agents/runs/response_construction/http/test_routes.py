from __future__ import annotations

import unittest

from fastapi import HTTPException

from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunApprovalDecisionResultState,
    new_sequential_run_approval_decision_result,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_WEB_APPROVAL_METHOD,
    SEQUENTIAL_RUN_COMPUTER_WEB_PRESENTER_ID,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.surfaces.http.features.agents.agent_runs.sequential.contracts import (
    SequentialRunResponseConstructionChallengePreparationProjection,
    SequentialRunResponseConstructionChallengePreparationState,
)
from branespace.surfaces.http.features.agents.agent_runs.sequential.routes import (
    _post_response_construction_challenge,
    _post_response_construction_initial_approval_decision,
    _post_response_construction_start,
)
from tests.integration.agents.runs.sequential.http.test_routes import (
    AUTHORITY_SCOPE,
    AUTHORIZATION,
    CHALLENGES,
    START,
    _Endpoint,
    _prepare_result,
    _Verifier,
)
from tests.unit.agents.run_contracts.test_sequential_response_construction_challenge_states import (
    _fixture,
    _id,
)

ORIGIN = "http://127.0.0.1:8766"
_CANONICAL_BODY = (
    b'{"schema_id":"agent.run.sequential.command_result.v2","schema_version":2,'
    b'"state":"duplicate_in_progress"}'
)
_V1_CANONICAL_BODY = (
    b'{"schema_id":"agent.run.sequential.command_result.v1","schema_version":1,'
    b'"state":"succeeded","lifecycle_present":true,'
    b'"challenge_id":"00000000-0000-4000-8000-000000000001",'
    b'"invocation_id":"00000000-0000-4000-8000-000000000002",'
    b'"job_id":"00000000-0000-4000-8000-000000000003",'
    b'"run_id":"00000000-0000-4000-8000-000000000004",'
    b'"delegation_id":"00000000-0000-4000-8000-000000000005",'
    b'"reason_code":null,"duplicate_state":null,"resource_quarantined":false,'
    b'"response":{"schema_id":"agent.run.sequential.response.v1",'
    b'"schema_version":1,"job_id":"00000000-0000-4000-8000-000000000003",'
    b'"run_id":"00000000-0000-4000-8000-000000000004","move_count":0,'
    b'"final_move_id":null,"output":[{"type":"text","text":"done"}]},'
    b'"observation_lane_state":"disabled"}'
)
_PREPARE_PRIVATE_CANARY = "PRIVATE_SELECTED_V2_PREPARE_TRACEBACK_CANARY"
_APPROVAL_PRIVATE_CANARY = "PRIVATE_SELECTED_V2_APPROVAL_TRACEBACK_CANARY"
_START_PRIVATE_CANARY = "PRIVATE_SELECTED_V2_START_TRACEBACK_CANARY"
_PREPARE_BODY_CANARY = "PRIVATE_SELECTED_V2_PREPARE_BODY_CANARY"
_APPROVAL_BODY_CANARY = "PRIVATE_SELECTED_V2_APPROVAL_BODY_CANARY"
_START_BODY_CANARY = "PRIVATE_SELECTED_V2_START_BODY_CANARY"


def _selected_fixture():
    return _fixture(
        command_origin="local.http",
        presenter_id=SEQUENTIAL_RUN_COMPUTER_WEB_PRESENTER_ID,
        approval_method=SEQUENTIAL_RUN_COMPUTER_WEB_APPROVAL_METHOD,
        presenter_session_id=_id(14),
    )


def _selected_prepare_payload() -> dict[str, object]:
    packet, _plan, _result, _challenge = _selected_fixture()
    return to_json_compatible(packet.prepare_request.payload)


def _selected_decision_payload() -> dict[str, object]:
    packet, plan, result, _challenge = _selected_fixture()
    return {
        "schema_id": "agent.run.approval_decision.sequential_trusted_host.v2",
        "schema_version": 2,
        "challenge_packet": to_json_compatible(packet.to_transport_payload()),
        "decision": "approve",
        "presenter_proof": {
            "schema_id": "agent.run.web_shell_presenter_proof.v1",
            "schema_version": 1,
            "presenter_session_id": _id(14),
            "target_kind": "run_plan",
            "target_id": packet.challenge_id,
            "decision": "approve",
            "target_commitment": result.plan_commitment,
            "fingerprint": result.fingerprint,
            "actor_id": plan.payload["actor_id"],
            "authority_scope": AUTHORITY_SCOPE,
            "shell_origin": ORIGIN,
            "presenter_nonce": plan.payload["presenter_nonce"],
            "issued_at": plan.payload["issued_at"],
            "expires_at": plan.payload["challenge_expires_at"],
            "mac": "hmac-sha256:" + ("0" * 64),
        },
    }


class _Transport:
    status_code = 202
    body = _CANONICAL_BODY
    content_type = "application/json"
    cache_control = "no-store"


class _Handoff:
    def __init__(self) -> None:
        self.take_calls = 0

    def take(self) -> _Transport:
        self.take_calls += 1
        if self.take_calls != 1:
            raise RuntimeError("handoff reused")
        return _Transport()


class _SelectedEndpoint(_Endpoint):
    def __init__(self) -> None:
        super().__init__()
        _packet, _plan, self.selected_prepare_result, _challenge = _selected_fixture()
        self.selected_initial_result = new_sequential_run_approval_decision_result(
            challenge_id=_id(1),
            state=SequentialRunApprovalDecisionResultState.APPROVED,
        )
        self.handoff = _Handoff()

    async def prepare_response_construction_challenge(self, **kwargs: object):
        self._record("selected_prepare", kwargs)
        return SequentialRunResponseConstructionChallengePreparationProjection(
            state=SequentialRunResponseConstructionChallengePreparationState.PREPARED,
            prepare_result=self.selected_prepare_result,
        )

    async def decide_response_construction_initial_approval(self, **kwargs: object):
        self._record("selected_initial_decision", kwargs)
        return self.selected_initial_result

    async def start_response_construction(self, **kwargs: object):
        self._record("selected_start", kwargs)
        return self.handoff


class _PrivateFailureEndpoint(_SelectedEndpoint):
    def __init__(self, canary: str) -> None:
        super().__init__()
        self.canary = canary

    def __repr__(self) -> str:
        return f"_PrivateFailureEndpoint({self.canary})"

    async def prepare_response_construction_challenge(self, **kwargs: object):
        private_traceback_local = {"private": self.canary, "request": kwargs}
        raise RuntimeError(private_traceback_local)

    async def decide_response_construction_initial_approval(self, **kwargs: object):
        private_traceback_local = {"private": self.canary, "request": kwargs}
        raise RuntimeError(private_traceback_local)

    async def start_response_construction(self, **kwargs: object):
        private_traceback_local = {"private": self.canary, "request": kwargs}
        raise RuntimeError(private_traceback_local)


class SequentialResponseConstructionHttpRouteTests(unittest.TestCase):
    def setUp(self) -> None:
        self.endpoint = _SelectedEndpoint()
        self.client = self._client(self.endpoint)

    def test_present_selection_uses_only_v2_and_takes_prebuilt_bytes_once(self) -> None:
        packet, _plan, _result, _challenge = _selected_fixture()
        prepare = self.client.post(
            CHALLENGES,
            headers=self._headers(origin=True),
            json=_selected_prepare_payload(),
        )
        approval = self.client.post(
            f"{CHALLENGES}/{_id(1)}/approval-decisions",
            headers=self._headers(origin=True),
            json=_selected_decision_payload(),
        )
        start = self.client.post(
            START,
            headers=self._headers(idempotency_key="selected-start-key"),
            json=to_json_compatible(packet.to_transport_payload()),
        )

        self.assertEqual(prepare.status_code, 201, prepare.text)
        self.assertEqual(approval.status_code, 200, approval.text)
        self.assertEqual(start.status_code, 202, start.text)
        self.assertEqual(start.content, _CANONICAL_BODY)
        self.assertEqual(start.headers["content-type"], "application/json")
        for response in (prepare, approval, start):
            self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(self.endpoint.handoff.take_calls, 1)
        self.assertEqual(
            [name for name, _values in self.endpoint.calls],
            ["selected_prepare", "selected_initial_decision", "selected_start"],
        )

    def test_present_selection_and_v2_envelopes_reject_hybrids_without_fallback(self) -> None:
        selected_prepare = _selected_prepare_payload()
        selected_decision = _selected_decision_payload()
        v1_prepare = {
            **selected_prepare,
            "schema_id": "agent.run.prepare_request.sequential_trusted_host.v1",
            "schema_version": 1,
        }
        v2_without_selection = dict(selected_prepare)
        v2_without_selection.pop("response_construction_selection")
        hybrid_decision = {
            **selected_decision,
            "challenge_packet": to_json_compatible(
                self.endpoint.prepare_result.challenge_packet.to_transport_payload()
            ),
        }

        responses = (
            self.client.post(
                CHALLENGES,
                headers=self._headers(origin=True),
                json=v1_prepare,
            ),
            self.client.post(
                CHALLENGES,
                headers=self._headers(origin=True),
                json=v2_without_selection,
            ),
            self.client.post(
                f"{CHALLENGES}/{_id(1)}/approval-decisions",
                headers=self._headers(origin=True),
                json=hybrid_decision,
            ),
        )
        for response in responses:
            self.assertEqual(response.status_code, 422, response.text)
            self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(self.endpoint.calls, [])

    def test_absent_selection_preserves_exact_v1_start_bytes(self) -> None:
        response = self.client.post(
            START,
            headers=self._headers(idempotency_key="v1-byte-canary"),
            json=to_json_compatible(_prepare_result().challenge_packet.to_transport_payload()),
        )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.content, _V1_CANONICAL_BODY)
        self.assertEqual(response.headers["content-type"], "application/json")
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(self.endpoint.handoff.take_calls, 0)
        self.assertEqual(
            [name for name, _values in self.endpoint.calls],
            ["start"],
        )

    @staticmethod
    def _headers(
        *,
        origin: bool = False,
        idempotency_key: str | None = None,
    ) -> dict[str, str]:
        headers = {"Authorization": AUTHORIZATION}
        if origin:
            headers["Origin"] = ORIGIN
        if idempotency_key is not None:
            headers["Idempotency-Key"] = idempotency_key
        return headers

    @staticmethod
    def _client(endpoint: object):
        from tests.integration.agents.runs.sequential.http.test_routes import (
            SequentialHttpRouteTests,
        )

        return SequentialHttpRouteTests()._client(endpoint, _Verifier())


class SequentialResponseConstructionHttpRouteErrorGraphTests(unittest.IsolatedAsyncioTestCase):
    async def test_selected_v2_helpers_scrub_private_exception_graphs(self) -> None:
        packet, _plan, _result, _challenge = _selected_fixture()

        await self._assert_private_failure_is_scrubbed(
            _post_response_construction_challenge(
                body=_selected_prepare_payload(),
                authority_scope=AUTHORITY_SCOPE,
                shell_origin=ORIGIN,
                endpoint=_PrivateFailureEndpoint(_PREPARE_PRIVATE_CANARY),
            ),
            canary=_PREPARE_PRIVATE_CANARY,
            expected_detail=(
                "Sequential agent Run response-construction challenge preparation is unavailable."
            ),
        )
        await self._assert_private_failure_is_scrubbed(
            _post_response_construction_initial_approval_decision(
                body=_selected_decision_payload(),
                authority_scope=AUTHORITY_SCOPE,
                shell_origin=ORIGIN,
                challenge_id=_id(1),
                endpoint=_PrivateFailureEndpoint(_APPROVAL_PRIVATE_CANARY),
            ),
            canary=_APPROVAL_PRIVATE_CANARY,
            expected_detail=(
                "Sequential agent Run response-construction initial approval is unavailable."
            ),
        )
        await self._assert_private_failure_is_scrubbed(
            _post_response_construction_start(
                body=to_json_compatible(packet.to_transport_payload()),
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="selected-v2-error-graph",
                endpoint=_PrivateFailureEndpoint(_START_PRIVATE_CANARY),
            ),
            canary=_START_PRIVATE_CANARY,
            expected_detail="Sequential agent Run response construction is unavailable.",
        )

    async def test_selected_v2_helpers_scrub_invalid_raw_bodies(self) -> None:
        endpoint = _SelectedEndpoint()

        await self._assert_private_failure_is_scrubbed(
            _post_response_construction_challenge(
                body={"private": _PREPARE_BODY_CANARY},
                authority_scope=AUTHORITY_SCOPE,
                shell_origin=ORIGIN,
                endpoint=endpoint,
            ),
            canary=_PREPARE_BODY_CANARY,
            expected_status_code=422,
            expected_detail=None,
        )
        await self._assert_private_failure_is_scrubbed(
            _post_response_construction_initial_approval_decision(
                body={"private": _APPROVAL_BODY_CANARY},
                authority_scope=AUTHORITY_SCOPE,
                shell_origin=ORIGIN,
                challenge_id=_id(1),
                endpoint=endpoint,
            ),
            canary=_APPROVAL_BODY_CANARY,
            expected_status_code=422,
            expected_detail=None,
        )
        await self._assert_private_failure_is_scrubbed(
            _post_response_construction_start(
                body={"private": _START_BODY_CANARY},
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="selected-v2-invalid-error-graph",
                endpoint=endpoint,
            ),
            canary=_START_BODY_CANARY,
            expected_status_code=422,
            expected_detail=None,
        )
        self.assertEqual(endpoint.calls, [])

    async def _assert_private_failure_is_scrubbed(
        self,
        operation,
        *,
        canary: str,
        expected_detail: str | None,
        expected_status_code: int = 503,
    ) -> None:
        try:
            await operation
        except HTTPException as error:
            self.assertEqual(error.status_code, expected_status_code)
            if expected_detail is None:
                self.assertIsInstance(error.detail, list)
            else:
                self.assertEqual(error.detail, expected_detail)
            self.assertEqual(error.headers, {"Cache-Control": "no-store"})
            self.assertIsNone(error.__cause__)
            self.assertIsNone(error.__context__)
            self.assertNotIn(canary, repr(error))

            traceback = error.__traceback__
            route_frame_seen = False
            while traceback is not None:
                frame = traceback.tb_frame
                if frame.f_globals.get("__name__") in {
                    "branespace.surfaces.http.features.agents.agent_runs.sequential.routes",
                    (
                        "branespace.surfaces.http.features.agents.agent_runs.sequential.response_construction_routes"
                    ),
                }:
                    route_frame_seen = True
                    self.assertNotIn(canary, repr(frame.f_locals))
                traceback = traceback.tb_next
            self.assertTrue(route_frame_seen)
        else:
            self.fail("selected-v2 helper did not raise a sanitized HTTP error")


if __name__ == "__main__":
    unittest.main()
