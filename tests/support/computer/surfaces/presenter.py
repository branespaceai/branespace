from __future__ import annotations

from pathlib import Path

from branespace.app.services.computer_executions.approvals import presenter
from branespace.app.services.computer_executions.approvals.packets import (
    parse_unique_computer_execution_challenge_packet,
    verify_computer_execution_challenge_packet,
)
from branespace.app.services.computer_executions.persistence.operations import (
    ComputerChallengePresenterDecisionReceipt,
    ComputerChallengePresenterDecisionResult,
    ComputerChallengePresenterDecisionState,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.computer.executions.supervised_challenges import (
    ComputerSupervisedChallenge,
    approve_computer_supervised_challenge,
    create_prepared_computer_supervised_challenge,
    expire_computer_supervised_challenge,
    invalidate_computer_supervised_challenge,
)
from branespace.kernel.domain.computer.executions.supervision_plans import (
    ComputerExecutionChallengePacket,
    ComputerExecutionChallengeToken,
    ComputerExecutionPlan,
)
from branespace.kernel.domain.computer.executions.supervision_primitives import (
    COMPUTER_EXECUTION_ACTOR_ID,
    COMPUTER_EXECUTION_APPROVAL_METHOD,
    COMPUTER_EXECUTION_CHALLENGE_PACKET_SCHEMA_ID,
    COMPUTER_EXECUTION_COMMAND_NAME,
    COMPUTER_EXECUTION_DIRECT_PROFILE_ID,
    COMPUTER_EXECUTION_PLAN_SCHEMA_ID,
    COMPUTER_EXECUTION_PRESENTER_ID,
    COMPUTER_EXECUTION_WARNING_ID,
    ComputerSupervisedChallengeInvalidationCode,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_REQUEST_SCHEMA_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    ComputerExecutionRequest,
)

APP_HOME = Path("/tmp/brane-presenter-app-home")
CHALLENGE_ID = "00000000-0000-4000-8000-000000000301"
HOST_GENERATION_ID = "00000000-0000-4000-8000-000000000302"
RESOURCE_REFERENCE = "00000000-0000-4000-8000-000000000303"
PHYSICAL_RESOURCE_LOCK_ID = "sha256:" + ("1" * 64)
BINDING_DIGEST = "sha256:" + ("2" * 64)
POLICY_DIGEST = "sha256:" + ("3" * 64)
LIMITS_DIGEST = "sha256:" + ("4" * 64)
ISSUED_AT = "2026-07-22T12:00:00Z"
ACCESS_AT = "2026-07-22T12:00:01Z"
DECIDED_AT = "2026-07-22T12:00:02Z"
EXPIRES_AT = "2026-07-22T12:05:00Z"
AUTHORITY_SCOPE = "bearer:computer-execution-presenter"
TOKEN_BYTES = bytes(range(32))


def _fixture(
    *,
    command_origin: str = "local.http",
    request_payload: dict[str, object] | None = None,
    challenge_id: str = CHALLENGE_ID,
) -> tuple[
    bytes,
    ComputerExecutionChallengePacket,
    ComputerExecutionPlan,
    ComputerSupervisedChallenge,
]:
    request = ComputerExecutionRequest.from_payload(
        (
            {
                "schema_version": 1,
                "executable": "/bin/printf",
                "arguments": ["hello", "world"],
                "cwd": "/tmp",
            }
            if request_payload is None
            else request_payload
        ),
        contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    )
    token = ComputerExecutionChallengeToken(TOKEN_BYTES)
    plan = ComputerExecutionPlan(
        schema_id=COMPUTER_EXECUTION_PLAN_SCHEMA_ID,
        profile_id=COMPUTER_EXECUTION_DIRECT_PROFILE_ID,
        challenge_id=challenge_id,
        host_generation_id=HOST_GENERATION_ID,
        command_name=COMPUTER_EXECUTION_COMMAND_NAME,
        command_origin=command_origin,
        actor_id=COMPUTER_EXECUTION_ACTOR_ID,
        authority_scope=AUTHORITY_SCOPE,
        presenter_id=COMPUTER_EXECUTION_PRESENTER_ID,
        approval_method=COMPUTER_EXECUTION_APPROVAL_METHOD,
        resource_reference=RESOURCE_REFERENCE,
        binding_digest=BINDING_DIGEST,
        policy_digest=POLICY_DIGEST,
        limits_digest=LIMITS_DIGEST,
        issued_at=ISSUED_AT,
        expires_at=EXPIRES_AT,
        warning_id=COMPUTER_EXECUTION_WARNING_ID,
        request_schema_id=COMPUTER_EXECUTE_REQUEST_SCHEMA_ID,
        request=request,
    )
    packet = ComputerExecutionChallengePacket(
        schema_id=COMPUTER_EXECUTION_CHALLENGE_PACKET_SCHEMA_ID,
        challenge_id=challenge_id,
        challenge_token=token,
        resource_reference=RESOURCE_REFERENCE,
        request=request,
    )
    prepared = create_prepared_computer_supervised_challenge(
        plan=plan,
        physical_resource_lock_id=PHYSICAL_RESOURCE_LOCK_ID,
        token=token,
    )
    return (
        canonical_json_bytes(packet.to_transport_payload()),
        packet,
        plan,
        prepared,
    )


def _verified(
    *,
    request_payload: dict[str, object] | None = None,
    command_origin: str = "local.http",
) -> presenter.VerifiedComputerExecutionChallengePacket:
    packet_bytes, _, _, challenge = _fixture(
        request_payload=request_payload,
        command_origin=command_origin,
    )
    payload = presenter._decode_exact_canonical_packet(packet_bytes)
    assert payload is not None
    parsed = parse_unique_computer_execution_challenge_packet(payload)
    assert parsed is not None
    verified = verify_computer_execution_challenge_packet(
        parsed=parsed,
        challenge=challenge,
    )
    assert verified is not None
    return verified


def _decision_result(
    *,
    state: ComputerChallengePresenterDecisionState,
    expected: ComputerSupervisedChallenge,
    presenter_approved: bool,
    transitioned_at: str,
) -> ComputerChallengePresenterDecisionResult:
    receipt: ComputerChallengePresenterDecisionReceipt | None = None
    if state is ComputerChallengePresenterDecisionState.APPROVED:
        if presenter_approved is not True:
            raise ValueError("approved fixture requires approval.")
        challenge = approve_computer_supervised_challenge(
            expected,
            transitioned_at=transitioned_at,
        )
        receipt = ComputerChallengePresenterDecisionReceipt(challenge=challenge)
    elif state is ComputerChallengePresenterDecisionState.PRESENTER_DENIED:
        if presenter_approved is not False:
            raise ValueError("denied fixture requires rejection.")
        challenge = invalidate_computer_supervised_challenge(
            expected,
            transitioned_at=transitioned_at,
            invalidation_code=(ComputerSupervisedChallengeInvalidationCode.PRESENTER_DENIED),
        )
        receipt = ComputerChallengePresenterDecisionReceipt(challenge=challenge)
    elif state is ComputerChallengePresenterDecisionState.EXPIRED:
        challenge = expire_computer_supervised_challenge(
            expected,
            transitioned_at=transitioned_at,
        )
        receipt = ComputerChallengePresenterDecisionReceipt(challenge=challenge)
    return ComputerChallengePresenterDecisionResult(
        state=state,
        receipt=receipt,
    )
