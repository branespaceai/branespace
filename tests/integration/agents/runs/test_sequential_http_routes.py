from __future__ import annotations

import unittest
from dataclasses import replace
from types import MappingProxyType

from fastapi import HTTPException
from fastapi.testclient import TestClient
from httpx import Response
from pydantic import BaseModel

from branespace.kernel.domain.agents.sequential_command_results import (
    AgentRunSequentialCommandNamespace,
    AgentRunSequentialCommandResultState,
    parse_agent_run_sequential_command_result,
)
from branespace.kernel.domain.agents.sequential_computer_execution_authority import (
    SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD,
    SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID,
    SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
    SEQUENTIAL_RUN_COMPUTER_WARNING_ID,
    SEQUENTIAL_RUN_COMPUTER_WEB_APPROVAL_METHOD,
    SEQUENTIAL_RUN_COMPUTER_WEB_PRESENTER_ID,
)
from branespace.kernel.domain.agents.sequential_computer_operation_approvals import (
    SequentialComputerOperationApprovalPlan,
    build_sequential_computer_operation_approval_packet,
)
from branespace.kernel.domain.agents.sequential_run_challenges import (
    SequentialRunApprovalDecisionResultState,
    SequentialRunChallengeToken,
    SequentialRunDisplayedPlan,
    SequentialRunPrepareRequest,
    build_sequential_run_prepare_result,
    new_sequential_run_approval_decision_result,
    new_sequential_run_challenge_packet,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
)
from branespace.kernel.domain.governance.http_command_authority import (
    LocalHttpCommandAuthorityDecision,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.substrate.status import (
    KernelStatus,
    StatusCheck,
    StatusState,
)
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.agent_runs.sequential_contracts import (
    ProfileAwareAgentRunInspectionKind,
    ProfileAwareAgentRunInspectionProjection,
    SequentialComputerOperationApprovalDecisionProjection,
    SequentialComputerOperationApprovalDecisionState,
    SequentialComputerOperationApprovalQueryProjection,
    SequentialComputerOperationApprovalQueryState,
    SequentialRunChallengePreparationProjection,
    SequentialRunChallengePreparationState,
)
from branespace.surfaces.http.features.agent_runs.sequential_routes import (
    approval_decision_status_code,
    no_store_json,
    operation_decision_status_code,
    operation_query_status_code,
    preparation_status_code,
    sequential_command_status_code,
)
from branespace.surfaces.http.features.agent_runs.sequential_schema_primitives import (
    MAX_HTTP_RESPONSE_BYTES,
)
from tests.support.computer.resource_descriptors import _descriptor
from tests.support.http.fakes import StaticStatusService

BASE = "/api/v1/agent-runs"
CHALLENGES = f"{BASE}/sequential/challenges"
START = f"{BASE}/sequential"
ORIGIN = "http://127.0.0.1:8766"
AUTHORIZATION = "Bearer local-secret"
AUTHORITY_SCOPE = "app_home:/tmp/brane"
TOKEN = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8"
NONCE = "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
OPERATION_NONCE = "ICEiIyQlJicoKSorLC0uLzAxMjM0NTY3ODk6Ozw9Pj8"


def _id(ordinal: int) -> str:
    return f"00000000-0000-4000-8000-{ordinal:012d}"


def _predicates(*, web: bool) -> list[dict[str, object]]:
    return [
        {
            "schema_id": "computer.execute.predicate.run_delegated.v1",
            "schema_version": 1,
            "predicate_ordinal": 1,
            "approval_requirement": "per_operation" if web else "run_delegated",
            "predicate_kind": "exact_executable",
            "executable": "/bin/printf",
        }
    ]


def _prepare_request_payload(*, web: bool = True) -> dict[str, object]:
    return {
        "schema_id": "agent.run.prepare_request.sequential_trusted_host.v1",
        "schema_version": 1,
        "agent_provider_id": "agent.example",
        "model_provider_id": "model.example",
        "model_id": "example-model",
        "presenter_session_id": _id(14) if web else None,
        "memory_mode": "disabled",
        "memory_recall_provider_id": None,
        "memory_observe_provider_id": None,
        "memory_scope_id": None,
        "resource_reference": _id(5),
        "computer_cwd": "/tmp",
        "computer_predicates": _predicates(web=web),
        "computer_allowance": 2,
        "delegation_lifetime_seconds": 600,
        "request": {
            "schema_version": 1,
            "goal": [{"type": "text", "text": "transport contract"}],
        },
    }


def _plan_payload(*, web: bool, descriptor_digest: str) -> dict[str, object]:
    request = _prepare_request_payload(web=web)
    return {
        "schema_id": "agent.run.plan.sequential_trusted_host.v1",
        "schema_version": 1,
        "execution_profile": "agent.run.sequential.trusted_host.v1",
        "challenge_id": _id(1),
        "invocation_id": _id(2),
        "host_generation_id": _id(4),
        "command_name": "kernel.agent_runs.invoke",
        "command_origin": "local.http",
        "actor_id": "local.node.operator",
        "authority_scope": AUTHORITY_SCOPE,
        "presenter_id": (
            SEQUENTIAL_RUN_COMPUTER_WEB_PRESENTER_ID
            if web
            else SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID
        ),
        "approval_method": (
            SEQUENTIAL_RUN_COMPUTER_WEB_APPROVAL_METHOD
            if web
            else SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD
        ),
        "warning_id": SEQUENTIAL_RUN_COMPUTER_WARNING_ID,
        "presenter_nonce": NONCE,
        "presenter_session_id": request["presenter_session_id"],
        "agent_worker_trust_class": "trusted_local_plugin",
        "agent_worker_containment": "none",
        "agent_provider_id": "agent.example",
        "agent_provider_plugin_id": "plugin.agent.example",
        "agent_runtime_artifact_revision": "sha256:" + ("1" * 64),
        "model_provider_id": "model.example",
        "model_provider_plugin_id": "plugin.model.example",
        "model_id": "example-model",
        "model_provider_class": "cloud_api",
        "model_data_egress_class": "external_provider",
        "memory_mode": "disabled",
        "memory_plugin_id": None,
        "memory_recall_provider_id": None,
        "memory_observe_provider_id": None,
        "memory_scope_id": None,
        "resource_reference": _id(5),
        "resource_descriptor_digest": descriptor_digest,
        "principal_class": "current_user",
        "computer_cwd": "/tmp",
        "computer_predicates": request["computer_predicates"],
        "computer_allowance": 2,
        "delegation_lifetime_seconds": 600,
        "concurrency": 1,
        "agent_binding_digest": "sha256:" + ("3" * 64),
        "computer_binding_digest": "sha256:" + ("4" * 64),
        "policy_digest": "sha256:" + ("5" * 64),
        "limits_digest": "sha256:" + ("6" * 64),
        "computer_output_flow_id": SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
        "issued_at": "2026-08-02T10:00:00Z",
        "challenge_expires_at": "2026-08-02T10:05:00Z",
        "request_schema_id": "agent.run.request.v1",
        "request": request["request"],
    }


def _prepare_result(*, web: bool = True):
    descriptor = _descriptor()
    request = SequentialRunPrepareRequest(_prepare_request_payload(web=web))
    packet = new_sequential_run_challenge_packet(
        challenge_id=_id(1),
        safe_computer_resource_descriptor=descriptor,
        prepare_request=request,
        challenge_token=SequentialRunChallengeToken.from_transport_value(TOKEN),
    )
    plan = SequentialRunDisplayedPlan(
        _plan_payload(web=web, descriptor_digest=descriptor.descriptor_digest)
    )
    return build_sequential_run_prepare_result(packet, plan)


def _web_proof(
    *,
    target_kind: str,
    target_id: str,
    commitment: str,
    fingerprint: str,
    presenter_nonce: str = NONCE,
) -> dict[str, object]:
    return {
        "schema_id": "agent.run.web_shell_presenter_proof.v1",
        "schema_version": 1,
        "presenter_session_id": _id(14),
        "target_kind": target_kind,
        "target_id": target_id,
        "decision": "approve",
        "target_commitment": commitment,
        "fingerprint": fingerprint,
        "actor_id": "local.node.operator",
        "authority_scope": AUTHORITY_SCOPE,
        "shell_origin": ORIGIN,
        "presenter_nonce": presenter_nonce,
        "issued_at": "2026-08-02T10:00:02Z",
        "expires_at": "2026-08-02T10:05:00Z",
        "mac": "hmac-sha256:" + ("a" * 64),
    }


def _initial_decision_payload() -> dict[str, object]:
    result = _prepare_result()
    return {
        "schema_id": "agent.run.approval_decision.sequential_trusted_host.v1",
        "schema_version": 1,
        "challenge_packet": to_json_compatible(result.challenge_packet.to_transport_payload()),
        "decision": "approve",
        "presenter_proof": _web_proof(
            target_kind="run_plan",
            target_id=result.challenge_packet.challenge_id,
            commitment=result.plan_commitment,
            fingerprint=result.fingerprint,
        ),
    }


def _operation_packet():
    plan = SequentialComputerOperationApprovalPlan.from_payload(
        {
            "schema_id": "agent.run.computer_operation_approval_plan.v1",
            "schema_version": 1,
            "approval_id": _id(12),
            "invocation_id": _id(2),
            "job_id": _id(3),
            "run_id": _id(4),
            "delegation_id": _id(5),
            "worker_generation_id": _id(6),
            "callback_ordinal": 1,
            "predicate_ordinal": 1,
            "approval_requirement": "per_operation",
            "expected_delegation_revision": 1,
            "operation_id": _id(7),
            "prospective_allowance_ordinal": 1,
            "operation_request_commitment": "hmac-sha256:" + ("b" * 64),
            "resource_reference": _id(8),
            "principal_class": "current_user",
            "computer_output_flow_id": SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
            "presenter_session_id": _id(14),
            "presenter_nonce": OPERATION_NONCE,
            "issued_at": "2026-08-02T10:01:00Z",
            "expires_at": "2026-08-02T10:02:00Z",
            "request": {
                "schema_version": 1,
                "executable": "/bin/printf",
                "arguments": ["%s", "hello"],
                "cwd": "/tmp",
            },
        },
        contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    )
    return build_sequential_computer_operation_approval_packet(
        plan,
        challenge_token=TOKEN,
    )


def _operation_decision_payload() -> dict[str, object]:
    packet = _operation_packet()
    return {
        "schema_id": "agent.run.computer_operation_approval_decision.v1",
        "schema_version": 1,
        "approval_id": packet.plan.approval_id,
        "approval_plan_commitment": packet.approval_plan_commitment,
        "decision": "approve",
        "presenter_proof": _web_proof(
            target_kind="computer_operation",
            target_id=packet.plan.approval_id,
            commitment=packet.approval_plan_commitment,
            fingerprint=packet.fingerprint,
            presenter_nonce=OPERATION_NONCE,
        ),
    }


def _command_result(*, cancellation: bool):
    namespace = (
        AgentRunSequentialCommandNamespace.CANCELLATION
        if cancellation
        else AgentRunSequentialCommandNamespace.START
    )
    payload = {
        "schema_id": "agent.run.sequential.command_result.v1",
        "schema_version": 1,
        "state": "cancelled" if cancellation else "succeeded",
        "lifecycle_present": True,
        "challenge_id": None if cancellation else _id(1),
        "invocation_id": _id(2),
        "job_id": _id(3),
        "run_id": _id(4),
        "delegation_id": _id(5),
        "reason_code": "operator_cancelled" if cancellation else None,
        "duplicate_state": None,
        "resource_quarantined": False,
        "response": (
            None
            if cancellation
            else {
                "schema_id": "agent.run.sequential.response.v1",
                "schema_version": 1,
                "job_id": _id(3),
                "run_id": _id(4),
                "move_count": 0,
                "final_move_id": None,
                "output": [{"type": "text", "text": "done"}],
            }
        ),
        "observation_lane_state": "disabled",
    }
    return parse_agent_run_sequential_command_result(
        payload,
        command_namespace=namespace,
    )


def _cancel_payload() -> dict[str, object]:
    return {
        "schema_id": "agent.run.cancel_request.sequential_trusted_host.v1",
        "schema_version": 1,
        "job_id": _id(3),
        "run_id": _id(4),
        "expected_delegation_revision": 2,
    }


def _legacy_inspection(job_id: str) -> ProfileAwareAgentRunInspectionProjection:
    payload = {
        "app_home": "/tmp/brane",
        "job_id": job_id,
        "inspection_state": "invalid",
        "inspection_reason": "agent_lifecycle_invalid",
        "agent_run_invocation_id": None,
        "run_id": None,
        "move_id": None,
        "child_model_invocation_id": None,
        "job_state": None,
        "run_state": None,
        "move_state": None,
        "relation_id": None,
        "outer_trace_event_id": None,
        "failure_closure_event_id": None,
        "errors": ["job row count must be exactly 1; found 0."],
    }
    return ProfileAwareAgentRunInspectionProjection(
        profile_kind=ProfileAwareAgentRunInspectionKind.LEGACY,
        execution_profile=None,
        sequential_payload=None,
        legacy_payload=MappingProxyType(payload),
    )


class _Verifier:
    def __init__(self) -> None:
        self.verify_calls: list[str | None] = []
        self.collision_calls: list[str] = []

    @property
    def authority_scope(self) -> str:
        return AUTHORITY_SCOPE

    def verify(
        self,
        *,
        authorization_header: str | None,
    ) -> LocalHttpCommandAuthorityDecision:
        self.verify_calls.append(authorization_header)
        allowed = authorization_header == AUTHORIZATION
        return LocalHttpCommandAuthorityDecision(
            allowed=allowed,
            reason="accepted" if allowed else "rejected",
            authority_scope=AUTHORITY_SCOPE if allowed else None,
        )

    def idempotency_key_collides_with_authority(self, *, idempotency_key: str) -> bool:
        self.collision_calls.append(idempotency_key)
        return idempotency_key in {"local-secret", AUTHORIZATION}


class _UnboundedResponseModel(BaseModel):
    value: str


class _Endpoint:
    def __init__(self, *, failure: Exception | None = None) -> None:
        self.failure = failure
        self.calls: list[tuple[str, dict[str, object]]] = []
        self.prepare_result = _prepare_result()
        self.initial_result = new_sequential_run_approval_decision_result(
            challenge_id=_id(1),
            state=SequentialRunApprovalDecisionResultState.APPROVED,
        )
        self.start_result = _command_result(cancellation=False)
        self.operation_decision = SequentialComputerOperationApprovalDecisionProjection(
            approval_id=_id(12),
            state=SequentialComputerOperationApprovalDecisionState.APPROVED,
        )
        self.cancel_result = _command_result(cancellation=True)
        self.inspection_result: ProfileAwareAgentRunInspectionProjection | None = None
        operation_packet = _operation_packet()
        self.operation_query = SequentialComputerOperationApprovalQueryProjection(
            state=SequentialComputerOperationApprovalQueryState.PENDING,
            approval_id=operation_packet.plan.approval_id,
            packet_payload=operation_packet.payload,
            computer_contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
        )

    def _record(self, name: str, values: dict[str, object]) -> None:
        self.calls.append((name, values))
        if self.failure is not None:
            raise self.failure

    async def prepare_challenge(self, **kwargs: object):
        self._record("prepare", kwargs)
        return SequentialRunChallengePreparationProjection(
            state=SequentialRunChallengePreparationState.PREPARED,
            prepare_result=self.prepare_result,
        )

    async def decide_initial_approval(self, **kwargs: object):
        self._record("initial_decision", kwargs)
        return self.initial_result

    async def start(self, **kwargs: object):
        self._record("start", kwargs)
        return self.start_result

    async def pending_computer_operation_approval(self, **kwargs: object):
        self._record("operation_query", kwargs)
        return self.operation_query

    async def decide_computer_operation_approval(self, **kwargs: object):
        self._record("operation_decision", kwargs)
        return self.operation_decision

    async def cancel(self, **kwargs: object):
        self._record("cancel", kwargs)
        return self.cancel_result

    async def inspect(self, **kwargs: object):
        self._record("inspect", kwargs)
        return self.inspection_result or _legacy_inspection(str(kwargs["job_id"]))


class SequentialHttpRouteTests(unittest.TestCase):
    def setUp(self) -> None:
        self.endpoint = _Endpoint()
        self.verifier = _Verifier()
        self.client = self._client(self.endpoint, self.verifier)

    def test_all_routes_forward_exact_transport_values_and_return_no_store(self) -> None:
        prepare = self.client.post(
            CHALLENGES,
            headers=self._headers(origin=True),
            json=_prepare_request_payload(),
        )
        initial = self.client.post(
            f"{CHALLENGES}/{_id(1)}/approval-decisions",
            headers=self._headers(origin=True),
            json=_initial_decision_payload(),
        )
        start = self.client.post(
            START,
            headers=self._headers(idempotency_key="start-key"),
            json=to_json_compatible(_prepare_result().challenge_packet.to_transport_payload()),
        )
        operation_query = self.client.get(
            f"{CHALLENGES}/{_id(1)}/computer-operation-approval",
            headers=self._headers(origin=True, presenter_session=True),
        )
        operation_decision = self.client.post(
            f"{CHALLENGES}/{_id(1)}/computer-operation-approvals/{_id(12)}/decisions",
            headers=self._headers(origin=True),
            json=_operation_decision_payload(),
        )
        cancel = self.client.post(
            f"{START}/{_id(3)}/cancellations",
            headers=self._headers(idempotency_key="cancel-key"),
            json=_cancel_payload(),
        )
        inspect = self.client.get(
            f"{BASE}/legacy.job-alpha?after_sequence=5&page_limit=7",
            headers=self._headers(),
        )

        self.assertEqual(
            tuple(
                response.status_code
                for response in (
                    prepare,
                    initial,
                    start,
                    operation_query,
                    operation_decision,
                    cancel,
                    inspect,
                )
            ),
            (201, 200, 200, 200, 200, 200, 200),
        )
        for response in (
            prepare,
            initial,
            start,
            operation_query,
            operation_decision,
            cancel,
            inspect,
        ):
            self.assert_no_store(response)
        self.assertEqual(prepare.json()["challenge_packet"]["challenge_id"], _id(1))
        self.assertEqual(
            initial.json(),
            {
                "schema_id": "agent.run.approval_decision_result.v1",
                "schema_version": 1,
                "challenge_id": _id(1),
                "state": "approved",
            },
        )
        self.assertEqual(start.json()["state"], "succeeded")
        self.assertEqual(operation_query.json()["state"], "pending")
        self.assertEqual(operation_decision.json()["state"], "approved")
        self.assertEqual(cancel.json()["state"], "cancelled")
        self.assertEqual(inspect.json()["job_id"], "legacy.job-alpha")

        calls = dict(self.endpoint.calls)
        self.assertEqual(calls["prepare"]["authority_scope"], AUTHORITY_SCOPE)
        self.assertEqual(calls["prepare"]["shell_origin"], ORIGIN)
        self.assertEqual(calls["initial_decision"]["challenge_id"], _id(1))
        self.assertEqual(calls["start"]["idempotency_key"], "start-key")
        self.assertEqual(calls["operation_query"]["presenter_session_id"], _id(14))
        self.assertEqual(calls["operation_decision"]["approval_id"], _id(12))
        self.assertEqual(calls["cancel"]["job_id"], _id(3))
        self.assertEqual(
            calls["inspect"],
            {"job_id": "legacy.job-alpha", "after_sequence": 5, "page_limit": 7},
        )

    def test_prepare_enforces_exact_origin_presenter_cross_product_and_closed_body(self) -> None:
        self.endpoint.prepare_result = _prepare_result(web=False)
        cli = self.client.post(
            CHALLENGES,
            headers=self._headers(),
            json=_prepare_request_payload(web=False),
        )
        self.assertEqual(cli.status_code, 201, cli.text)

        cases = (
            (self._headers(origin=True), _prepare_request_payload(web=False), 422),
            (self._headers(), _prepare_request_payload(web=True), 401),
            (
                self._headers(),
                {
                    **_prepare_request_payload(web=False),
                    "computer_predicates": _predicates(web=True),
                },
                422,
            ),
            (
                self._headers(origin=True),
                {**_prepare_request_payload(), "approved": True},
                422,
            ),
        )
        before = len(self.endpoint.calls)
        for headers, body, expected in cases:
            with self.subTest(expected=expected, body=body):
                response = self.client.post(CHALLENGES, headers=headers, json=body)
                self.assertEqual(response.status_code, expected, response.text)
                self.assert_no_store(response)
        self.assertEqual(len(self.endpoint.calls), before)

        for origin_headers in (
            [("Authorization", AUTHORIZATION), ("Origin", ORIGIN), ("Origin", ORIGIN)],
            {"Authorization": AUTHORIZATION, "Origin": "null"},
            {"Authorization": AUTHORIZATION, "Origin": "https://example.com:443"},
        ):
            response = self.client.post(
                CHALLENGES,
                headers=origin_headers,
                json=_prepare_request_payload(),
            )
            self.assertEqual(response.status_code, 401, response.text)
            self.assert_no_store(response)

    def test_authority_precedes_private_headers_paths_queries_and_oversized_bodies(self) -> None:
        oversized = b'{"PRIVATE":"' + (b"x" * 4_194_305) + b'"}'
        requests = (
            self.client.post(CHALLENGES, content=oversized),
            self.client.post(
                f"{CHALLENGES}/PRIVATE/approval-decisions",
                headers={"Origin": "PRIVATE"},
                content=oversized,
            ),
            self.client.post(START, headers={"Idempotency-Key": "PRIVATE"}, content=oversized),
            self.client.get(
                f"{CHALLENGES}/PRIVATE/computer-operation-approval",
                headers={
                    "Origin": "PRIVATE",
                    "Branespace-Presenter-Session-Id": "PRIVATE",
                },
            ),
            self.client.post(
                f"{CHALLENGES}/PRIVATE/computer-operation-approvals/PRIVATE/decisions",
                headers={"Origin": "PRIVATE"},
                content=oversized,
            ),
            self.client.post(
                f"{START}/PRIVATE/cancellations",
                headers={"Idempotency-Key": "PRIVATE"},
                content=oversized,
            ),
            self.client.get(f"{BASE}/PRIVATE?PRIVATE=1"),
        )

        for response in requests:
            self.assertEqual(response.status_code, 401, response.text)
            self.assert_no_store(response)
            self.assertNotIn("PRIVATE", response.text)
        self.assertEqual(self.endpoint.calls, [])

    def test_duplicate_authority_and_required_headers_fail_before_endpoint(self) -> None:
        duplicate_authority = [
            ("Authorization", AUTHORIZATION),
            ("Authorization", "Bearer second"),
        ]
        denied = self.client.post(
            CHALLENGES,
            headers=duplicate_authority,
            json=_prepare_request_payload(web=False),
        )
        duplicate_session = self.client.get(
            f"{CHALLENGES}/{_id(1)}/computer-operation-approval",
            headers=[
                ("Authorization", AUTHORIZATION),
                ("Origin", ORIGIN),
                ("Branespace-Presenter-Session-Id", _id(14)),
                ("Branespace-Presenter-Session-Id", _id(15)),
            ],
        )
        duplicate_key = self.client.post(
            START,
            headers=[
                ("Authorization", AUTHORIZATION),
                ("Idempotency-Key", "first-key"),
                ("Idempotency-Key", "second-key"),
            ],
            json=to_json_compatible(_prepare_result().challenge_packet.to_transport_payload()),
        )

        self.assertEqual(denied.status_code, 401, denied.text)
        self.assertEqual(duplicate_session.status_code, 422, duplicate_session.text)
        self.assertEqual(duplicate_key.status_code, 422, duplicate_key.text)
        for response in (denied, duplicate_session, duplicate_key):
            self.assert_no_store(response)
        self.assertEqual(self.endpoint.calls, [])

    def test_idempotency_secret_collisions_and_token_namespace_reject_before_body(self) -> None:
        invalid_keys = (
            "A" * 43,
            "local-secret",
            AUTHORIZATION,
            "x" * 129,
            " padded-key ",
        )
        for route in (START, f"{START}/{_id(3)}/cancellations"):
            for key in invalid_keys:
                with self.subTest(route=route, key=key):
                    response = self.client.post(
                        route,
                        headers=self._headers(idempotency_key=key),
                        content=b"PRIVATE_NOT_JSON",
                    )
                    self.assertEqual(response.status_code, 422, response.text)
                    self.assert_no_store(response)
                    self.assertNotIn("PRIVATE", response.text)
        self.assertEqual(self.endpoint.calls, [])
        self.assertEqual(
            self.verifier.collision_calls,
            ["local-secret", AUTHORIZATION, "local-secret", AUTHORIZATION],
        )

    def test_closed_parsing_duplicate_keys_numeric_and_raw_caps_precede_endpoint(self) -> None:
        duplicate = (
            b'{"schema_id":"agent.run.prepare_request.sequential_trusted_host.v1",'
            b'"schema_id":"duplicate"}'
        )
        duplicate_response = self.client.post(
            CHALLENGES,
            headers=self._headers(),
            content=duplicate,
        )
        float_response = self.client.post(
            CHALLENGES,
            headers=self._headers(),
            content=b'{"schema_version":1.0}',
        )
        non_object = self.client.post(
            CHALLENGES,
            headers=self._headers(),
            content=b"[]",
        )
        prepare_oversized = self.client.post(
            CHALLENGES,
            headers=self._headers(),
            content=b'{"x":"' + (b"a" * 2_000_001) + b'"}',
        )
        initial_oversized = self.client.post(
            f"{CHALLENGES}/{_id(1)}/approval-decisions",
            headers=self._headers(origin=True),
            content=b'{"x":"' + (b"a" * 4_194_305) + b'"}',
        )
        start_oversized = self.client.post(
            START,
            headers=self._headers(idempotency_key="start-key"),
            content=b'{"x":"' + (b"a" * 2_097_153) + b'"}',
        )
        operation_oversized = self.client.post(
            f"{CHALLENGES}/{_id(1)}/computer-operation-approvals/{_id(12)}/decisions",
            headers=self._headers(origin=True),
            content=b'{"x":"' + (b"a" * 16_385) + b'"}',
        )
        cancel_oversized = self.client.post(
            f"{START}/{_id(3)}/cancellations",
            headers=self._headers(idempotency_key="cancel-key"),
            content=b'{"x":"' + (b"a" * 16_385) + b'"}',
        )

        expected = (
            (duplicate_response, 422),
            (float_response, 422),
            (non_object, 422),
            (prepare_oversized, 413),
            (initial_oversized, 413),
            (start_oversized, 413),
            (operation_oversized, 413),
            (cancel_oversized, 413),
        )
        for response, status_code in expected:
            self.assertEqual(response.status_code, status_code, response.text)
            self.assert_no_store(response)
        self.assertEqual(self.endpoint.calls, [])

    def test_path_origin_session_and_body_correlations_fail_closed(self) -> None:
        initial_body = _initial_decision_payload()
        initial_path_mismatch = self.client.post(
            f"{CHALLENGES}/{_id(99)}/approval-decisions",
            headers=self._headers(origin=True),
            json=initial_body,
        )
        initial_origin_mismatch = self.client.post(
            f"{CHALLENGES}/{_id(1)}/approval-decisions",
            headers={"Authorization": AUTHORIZATION, "Origin": "http://localhost:8766"},
            json=initial_body,
        )
        operation_body = _operation_decision_payload()
        operation_approval_mismatch = self.client.post(
            f"{CHALLENGES}/{_id(1)}/computer-operation-approvals/{_id(99)}/decisions",
            headers=self._headers(origin=True),
            json=operation_body,
        )
        cancellation_mismatch = self.client.post(
            f"{START}/{_id(99)}/cancellations",
            headers=self._headers(idempotency_key="cancel-key"),
            json=_cancel_payload(),
        )
        malformed_challenge = self.client.get(
            f"{CHALLENGES}/not-a-uuid/computer-operation-approval",
            headers=self._headers(origin=True, presenter_session=True),
        )
        malformed_session = self.client.get(
            f"{CHALLENGES}/{_id(1)}/computer-operation-approval",
            headers={
                "Authorization": AUTHORIZATION,
                "Origin": ORIGIN,
                "Branespace-Presenter-Session-Id": "not-a-uuid",
            },
        )

        for response in (
            initial_path_mismatch,
            initial_origin_mismatch,
            operation_approval_mismatch,
            cancellation_mismatch,
            malformed_challenge,
            malformed_session,
        ):
            self.assertEqual(response.status_code, 422, response.text)
            self.assert_no_store(response)
        self.assertEqual(self.endpoint.calls, [])

    def test_inspection_preserves_legacy_ids_and_enforces_exact_query_grammar(self) -> None:
        default = self.client.get(
            f"{BASE}/legacy-id",
            headers=self._headers(),
        )
        self.assertEqual(default.status_code, 200, default.text)
        self.assert_no_store(default)
        self.assertEqual(
            self.endpoint.calls[-1],
            (
                "inspect",
                {"job_id": "legacy-id", "after_sequence": 0, "page_limit": 256},
            ),
        )

        before = len(self.endpoint.calls)
        invalid_queries = (
            "?after_sequence=1&after_sequence=2",
            "?page_limit=1&page_limit=2",
            "?unknown=1",
            "?after_sequence=-1",
            "?after_sequence=9223372036854775808",
            "?page_limit=0",
            "?page_limit=257",
            "?page_limit=1.0",
        )
        for query in invalid_queries:
            with self.subTest(query=query):
                response = self.client.get(
                    f"{BASE}/legacy-id{query}",
                    headers=self._headers(),
                )
                self.assertEqual(response.status_code, 422, response.text)
                self.assert_no_store(response)
        self.assertEqual(len(self.endpoint.calls), before)

    def test_malformed_or_failing_endpoint_outputs_are_sanitized_and_no_store(self) -> None:
        failing_endpoint = _Endpoint(failure=RuntimeError("PRIVATE_PROVIDER_FAILURE"))
        client = self._client(failing_endpoint, _Verifier())
        requests = (
            client.post(
                CHALLENGES,
                headers=self._headers(origin=True),
                json=_prepare_request_payload(),
            ),
            client.post(
                f"{CHALLENGES}/{_id(1)}/approval-decisions",
                headers=self._headers(origin=True),
                json=_initial_decision_payload(),
            ),
            client.post(
                START,
                headers=self._headers(idempotency_key="start-key"),
                json=to_json_compatible(_prepare_result().challenge_packet.to_transport_payload()),
            ),
            client.get(
                f"{CHALLENGES}/{_id(1)}/computer-operation-approval",
                headers=self._headers(origin=True, presenter_session=True),
            ),
            client.post(
                f"{CHALLENGES}/{_id(1)}/computer-operation-approvals/{_id(12)}/decisions",
                headers=self._headers(origin=True),
                json=_operation_decision_payload(),
            ),
            client.post(
                f"{START}/{_id(3)}/cancellations",
                headers=self._headers(idempotency_key="cancel-key"),
                json=_cancel_payload(),
            ),
            client.get(f"{BASE}/legacy-id", headers=self._headers()),
        )
        for response in requests:
            self.assertEqual(response.status_code, 503, response.text)
            self.assert_no_store(response)
            self.assertNotIn("PRIVATE", response.text)

        malformed_endpoint = _Endpoint()
        malformed_endpoint.operation_query = replace(
            malformed_endpoint.operation_query,
            packet_payload=MappingProxyType({"PRIVATE": "PACKET"}),
        )
        malformed = self._client(malformed_endpoint, _Verifier()).get(
            f"{CHALLENGES}/{_id(1)}/computer-operation-approval",
            headers=self._headers(origin=True, presenter_session=True),
        )
        self.assertEqual(malformed.status_code, 503, malformed.text)
        self.assert_no_store(malformed)
        self.assertNotIn("PRIVATE", malformed.text)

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
                "Origin": ORIGIN,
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
        missing = self.client.get(
            f"{BASE}/sequential/not/a/route",
            headers=self._headers(),
        )
        self.assertEqual(missing.status_code, 404, missing.text)
        self.assert_no_store(missing)
        self.assertEqual(self.endpoint.calls, [])

    def assert_no_store(self, response: Response) -> None:
        self.assertEqual(response.headers["cache-control"], "no-store")

    def _headers(
        self,
        *,
        origin: bool = False,
        presenter_session: bool = False,
        idempotency_key: str | None = None,
    ) -> dict[str, str]:
        headers = {"Authorization": AUTHORIZATION}
        if origin:
            headers["Origin"] = ORIGIN
        if presenter_session:
            headers["Branespace-Presenter-Session-Id"] = _id(14)
        if idempotency_key is not None:
            headers["Idempotency-Key"] = idempotency_key
        return headers

    def _client(self, endpoint: object | None, verifier: object) -> TestClient:
        status = KernelStatus(
            checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
        )
        return TestClient(
            create_asgi_app(
                services=HttpServices(
                    status_service=StaticStatusService(status),
                    local_http_command_authority_verifier=verifier,
                    sequential_agent_runs_http_endpoint=endpoint,
                )
            )
        )


if __name__ == "__main__":
    unittest.main()
