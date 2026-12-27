"""Fresh operation approval and command result inputs for sequential HTTP tests."""

from __future__ import annotations

from branespace.kernel.domain.agents.sequential.admission.sequential_command_results import (
    AgentRunSequentialCommandNamespace,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_execution_authority import (
    SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_operation_approvals import (
    SequentialComputerOperationApprovalPlan,
    build_sequential_computer_operation_approval_packet,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
)
from tests.support.agents.sequential.challenge_vectors import _id

_TOKEN = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8"
_OPERATION_NONCE = "ICEiIyQlJicoKSorLC0uLzAxMjM0NTY3ODk6Ozw9Pj8"


def _operation_packet(*, web: bool = True):
    request = {
        "schema_version": 1,
        "executable": "/bin/printf",
        "arguments": ["%s", "hello"],
        "cwd": "/tmp",
    }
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
            "presenter_session_id": _id(14) if web else None,
            "presenter_nonce": _OPERATION_NONCE,
            "issued_at": "2026-08-02T10:01:00Z",
            "expires_at": "2026-08-02T10:02:00Z",
            "request": request,
        },
        contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    )
    return build_sequential_computer_operation_approval_packet(
        plan,
        challenge_token=_TOKEN,
    )


def _command_payload(*, namespace: AgentRunSequentialCommandNamespace) -> dict[str, object]:
    cancellation = namespace is AgentRunSequentialCommandNamespace.CANCELLATION
    return {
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
