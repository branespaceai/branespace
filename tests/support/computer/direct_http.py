from __future__ import annotations

import base64
from dataclasses import dataclass

from branespace.kernel.domain.computer.executions.execution_results import (
    ComputerExecutionDirectResult,
)
from branespace.kernel.domain.computer.executions.supervision_plans import (
    ComputerExecutionChallengePacket,
    ComputerExecutionChallengeToken,
    ComputerExecutionPrepareResult,
    computer_execution_plan_commitment,
    computer_execution_plan_fingerprint,
)
from branespace.kernel.domain.computer.executions.supervision_primitives import (
    COMPUTER_EXECUTION_CHALLENGE_PACKET_SCHEMA_ID,
    COMPUTER_EXECUTION_DIRECT_RESULT_SCHEMA_ID,
    COMPUTER_EXECUTION_PREPARE_RESULT_SCHEMA_ID,
    ComputerExecutionDirectResultState,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    ComputerExecutionResponse,
)
from branespace.kernel.domain.governance.http_command_authority import (
    LocalHttpCommandAuthorityDecision,
)
from branespace.kernel.domain.substrate.status import (
    KernelStatus,
    StatusCheck,
    StatusState,
)
from tests.support.computer.direct_supervision import OPERATION_ID, _plan

AUTHORIZATION = {"Authorization": "Bearer computer-http-test"}
IDEMPOTENCY = {"Idempotency-Key": "computer-http-attempt-1"}
AUTHORITY_SCOPE = "app_home:/tmp/computer-http-test"
PRIVATE_MARKER = "PRIVATE_COMPUTER_HTTP_MARKER"


@dataclass(frozen=True, slots=True)
class _Verifier:
    allowed: bool = True

    @property
    def authority_scope(self) -> str:
        return AUTHORITY_SCOPE

    def verify(
        self,
        *,
        authorization_header: str | None,
    ) -> LocalHttpCommandAuthorityDecision:
        allowed = self.allowed and authorization_header == AUTHORIZATION["Authorization"]
        return LocalHttpCommandAuthorityDecision(
            allowed=allowed,
            reason="allowed" if allowed else PRIVATE_MARKER,
            authority_scope=AUTHORITY_SCOPE if allowed else None,
        )

    def idempotency_key_collides_with_authority(
        self,
        *,
        idempotency_key: str,
    ) -> bool:
        return idempotency_key in {
            AUTHORIZATION["Authorization"],
            AUTHORIZATION["Authorization"].removeprefix("Bearer "),
        }


def _status() -> KernelStatus:
    return KernelStatus(checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),))


def _prepare_result() -> ComputerExecutionPrepareResult:
    plan = _plan(command_origin="local.http", authority_scope=AUTHORITY_SCOPE)
    token = ComputerExecutionChallengeToken(bytes(range(32)))
    packet = ComputerExecutionChallengePacket(
        schema_id=COMPUTER_EXECUTION_CHALLENGE_PACKET_SCHEMA_ID,
        challenge_id=plan.challenge_id,
        challenge_token=token,
        resource_reference=plan.resource_reference,
        request=plan.request,
    )
    commitment = computer_execution_plan_commitment(plan, token)
    return ComputerExecutionPrepareResult(
        schema_id=COMPUTER_EXECUTION_PREPARE_RESULT_SCHEMA_ID,
        challenge_packet=packet,
        plan=plan,
        plan_commitment=commitment,
        fingerprint=computer_execution_plan_fingerprint(commitment),
    )


def _succeeded_result() -> ComputerExecutionDirectResult:
    response = ComputerExecutionResponse.from_payload(
        {
            "schema_version": 1,
            "outcome": "completed",
            "termination": {"kind": "exit_code", "code": 0},
            "stdout": {
                "data_base64": base64.b64encode(b"hello").decode("ascii"),
                "byte_count": 5,
                "complete": True,
            },
            "stderr": {
                "data_base64": "",
                "byte_count": 0,
                "complete": True,
            },
        },
        contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    )
    return ComputerExecutionDirectResult(
        schema_id=COMPUTER_EXECUTION_DIRECT_RESULT_SCHEMA_ID,
        state=ComputerExecutionDirectResultState.SUCCEEDED,
        challenge_id=_prepare_result().plan.challenge_id,
        operation_id=OPERATION_ID,
        reason_code=None,
        resource_quarantined=False,
        duplicate_state=None,
        provider_response=response,
    )
