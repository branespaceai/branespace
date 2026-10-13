"""Thread-affine HTTP approval and already-approved consumption for ADR-123."""

from __future__ import annotations

import hmac
from datetime import UTC, datetime
from pathlib import Path

from branespace.app.services.agents.runs.sequential.preparation.initial.challenge import (
    PreparedSequentialRunInitialChallenge,
    SequentialRunInitialChallengeResult,
    SequentialRunInitialChallengeState,
    _prepare_sequential_run_initial_challenge_common,
    _present_and_initialize_local_cli_sequential_run_common,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.composition import (
    _require_initial_composition,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.currentness import (
    SequentialRunConsumedLiveCustody,
    SequentialRunInitialCurrentnessCustody,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.persistence import (
    SequentialRunInitialChallengePersistenceOutcomeUnknownError,
    SequentialRunInitialChallengePersistenceUnavailableError,
    SequentialRunWebChallengeDecisionReceipt,
    access_durable_sequential_run_challenge,
    apply_verified_web_sequential_run_challenge_decision_with_receipt,
    read_durable_sequential_run_challenge,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.results import (
    PreparedLocalHttpSequentialRun,
)
from branespace.app.services.computer_executions.custody.live_challenge_owners import (
    revoke_live_computer_challenge_owner,
)
from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterProof,
    WebShellPresenterProofRejectedError,
    WebShellPresenterProofTarget,
    WebShellPresenterSessionBinding,
    WebShellPresenterValidationError,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_http_idempotency import (
    SequentialHttpStartIdempotencyInput,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunApprovalDecisionResult,
    SequentialRunApprovalDecisionResultState,
    SequentialRunApprovalDecisionValue,
    SequentialRunChallengePacket,
    SequentialRunPrepareResult,
    SequentialRunSupervisedChallenge,
    SequentialRunSupervisedChallengeInvalidationCode,
    SequentialRunSupervisedChallengeState,
    new_sequential_run_approval_decision_result,
    validate_sequential_run_approval_decision_result_challenge,
    validate_sequential_run_challenge_prepare_result,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SequentialRunComputerLimits,
    SequentialRunComputerPolicy,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunBinding,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes

from .authority_scope import (
    constant_time_text_equal,
)

__all__ = (
    "abandon_prepared_local_http_sequential_run",
    "apply_verified_web_local_http_sequential_run_decision",
    "classify_local_http_sequential_run_initial_approval",
    "consume_approved_local_http_sequential_run",
    "preflight_local_http_sequential_run_start",
)

_CHALLENGE_TRANSITION_FIELDS = frozenset(
    {
        "state",
        "state_changed_at",
        "approved_at",
        "consumed_at",
        "job_id",
        "run_id",
        "delegation_id",
        "invalidation_code",
    }
)


def _prepare_local_http_sequential_run_initial_challenge(
    *,
    app_home: Path,
    authority_scope: str,
    prepare_result: SequentialRunPrepareResult,
    binding: SequentialAgentRunBinding,
    computer_policy: SequentialRunComputerPolicy,
    computer_limits: SequentialRunComputerLimits,
    live_currentness: SequentialRunInitialCurrentnessCustody,
    now: str,
) -> PreparedSequentialRunInitialChallenge:
    """Persist one authority-verified HTTP challenge with live owner custody."""

    result = _prepare_sequential_run_initial_challenge_common(
        app_home=app_home,
        authority_scope=authority_scope,
        prepare_result=prepare_result,
        binding=binding,
        computer_policy=computer_policy,
        computer_limits=computer_limits,
        now=now,
        live_currentness=live_currentness,
        expected_command_origin="local.http",
    )
    if type(result) is not PreparedSequentialRunInitialChallenge:
        raise RuntimeError("production HTTP initial Run preparation lost live custody.")
    return result


def _consume_already_approved_local_http_sequential_run(
    *,
    app_home: Path,
    prepared: PreparedSequentialRunInitialChallenge,
    binding: SequentialAgentRunBinding,
    computer_policy: SequentialRunComputerPolicy,
    computer_limits: SequentialRunComputerLimits,
) -> SequentialRunInitialChallengeResult:
    """Consume one already-approved HTTP challenge without re-presenting it."""

    result = _present_and_initialize_local_cli_sequential_run_common(
        app_home=app_home,
        prepared=prepared,
        binding=binding,
        computer_policy=computer_policy,
        computer_limits=computer_limits,
        fixture_guard=None,
        expected_command_origin="local.http",
        present_with_cli=False,
    )
    if type(result) is not SequentialRunInitialChallengeResult:
        raise RuntimeError("production HTTP initial Run launch returned fixture custody.")
    if (
        result.state is SequentialRunInitialChallengeState.INITIALIZED
        and type(result.live_custody) is not SequentialRunConsumedLiveCustody
    ):
        raise RuntimeError("production HTTP initial Run launch lost live custody.")
    return result


def apply_verified_web_local_http_sequential_run_decision(
    *,
    prepared: PreparedLocalHttpSequentialRun,
    challenge_packet: SequentialRunChallengePacket,
    decision: SequentialRunApprovalDecisionValue,
    presenter_proof: WebShellPresenterProof,
) -> SequentialRunApprovalDecisionResult:
    """Verify one host-Web proof and perform only its initial decision CAS."""

    challenge_id = _identified_challenge_id(prepared, challenge_packet)
    try:
        (
            app_home,
            initial,
            binding,
            policy,
            limits,
            registry,
            presenter_session,
            shell_origin,
        ) = prepared._approval_inputs()
        prepare_result = prepared.prepare_result
        _require_exact_packet(challenge_packet, expected=prepare_result.challenge_packet)
        _require_initial_composition(
            authority_scope=initial.challenge.payload["authority_scope"],
            prepare_result=prepare_result,
            binding=binding,
            computer_policy=policy,
            computer_limits=limits,
            expected_command_origin="local.http",
        )
        receipt = _apply_verified_web_initial_challenge_decision(
            **initial.live_currentness._storage_inputs(app_home),
            app_home=app_home,
            expected=initial.challenge,
            prepare_result=prepare_result,
            registry=registry,
            presenter_session=presenter_session,
            shell_origin=shell_origin,
            decision=decision,
            presenter_proof=presenter_proof,
        )
        return _result_from_web_receipt(receipt=receipt, decision=decision)
    except SequentialRunInitialChallengePersistenceOutcomeUnknownError:
        prepared._fence_initial_approval_outcome_unknown()
        return _result(challenge_id, SequentialRunApprovalDecisionResultState.OUTCOME_UNKNOWN)
    except (
        SequentialRunInitialChallengePersistenceUnavailableError,
        WebShellPresenterProofRejectedError,
        WebShellPresenterValidationError,
    ):
        return _result(challenge_id, SequentialRunApprovalDecisionResultState.UNAVAILABLE)
    except Exception:
        return _result(challenge_id, SequentialRunApprovalDecisionResultState.UNAVAILABLE)


def _apply_verified_web_initial_challenge_decision(
    *,
    app_home,
    expected,
    prepare_result,
    registry,
    presenter_session,
    shell_origin,
    decision,
    presenter_proof,
    storage_provider=None,
    expected_history=None,
):
    """The two live initial owners share proof verification and the bounded CAS.

    Callers retain exact packet, composition and currentness custody. This
    helper never consumes a challenge, starts a Run or calls back into the
    presenter registry from its approval transaction.
    """
    if (
        type(registry) is not InMemoryWebShellPresenterRegistry
        or type(presenter_session) is not WebShellPresenterSessionBinding
        or type(shell_origin) is not str
        or type(decision) is not SequentialRunApprovalDecisionValue
        or type(presenter_proof) is not WebShellPresenterProof
    ):
        raise ValueError("Web presenter decision context is unavailable.")
    validate_sequential_run_challenge_prepare_result(expected, prepare_result=prepare_result)
    target = WebShellPresenterProofTarget(
        presenter_session_id=presenter_session.presenter_session_id,
        target_kind="run_plan",
        target_id=expected.challenge_id,
        decision=decision.value,
        target_commitment=expected.payload["plan_commitment"],
        fingerprint=expected.payload["fingerprint"],
        actor_id=expected.payload["actor_id"],
        authority_scope=expected.payload["authority_scope"],
        shell_origin=shell_origin,
        presenter_nonce=expected.payload["presenter_nonce"],
        issued_at=expected.payload["issued_at"],
        expires_at=expected.payload["expires_at"],
    )

    cas_entered = False

    def approval_cas() -> SequentialRunWebChallengeDecisionReceipt:
        nonlocal cas_entered
        cas_entered = True
        return apply_verified_web_sequential_run_challenge_decision_with_receipt(
            app_home=app_home,
            storage_provider=storage_provider,
            expected_history=expected_history,
            expected=expected,
            prepare_result=prepare_result,
            decision=decision,
            transitioned_at=_current_utc_timestamp(),
        )

    try:
        receipt = registry.apply_verified_proof(
            proof=presenter_proof,
            target=target,
            host_generation_id=presenter_session.host_generation_id,
            approval_cas=approval_cas,
        )
    except (
        SequentialRunInitialChallengePersistenceUnavailableError,
        SequentialRunInitialChallengePersistenceOutcomeUnknownError,
    ):
        raise
    except Exception:
        if cas_entered:
            raise SequentialRunInitialChallengePersistenceOutcomeUnknownError from None
        raise
    try:
        if type(receipt) is not SequentialRunWebChallengeDecisionReceipt:
            raise ValueError
        _require_same_immutable_challenge_snapshot(receipt.challenge, initial=expected)
    except Exception:
        raise SequentialRunInitialChallengePersistenceOutcomeUnknownError from None
    return receipt


def classify_local_http_sequential_run_initial_approval(
    *,
    prepared: PreparedLocalHttpSequentialRun,
    challenge_packet: SequentialRunChallengePacket,
) -> SequentialRunApprovalDecisionResult:
    """Classify a standalone CLI CAS or prior Web CAS without claiming custody."""

    challenge_id = _identified_challenge_id(prepared, challenge_packet)
    try:
        app_home, initial, binding, policy, limits, *_presenter = prepared._approval_inputs()
        prepare_result = prepared.prepare_result
        _require_exact_packet(challenge_packet, expected=prepare_result.challenge_packet)
        _require_initial_composition(
            authority_scope=initial.challenge.payload["authority_scope"],
            prepare_result=prepare_result,
            binding=binding,
            computer_policy=policy,
            computer_limits=limits,
            expected_command_origin="local.http",
        )
        current = access_durable_sequential_run_challenge(
            **initial.live_currentness._storage_inputs(app_home),
            app_home=app_home,
            challenge_id=challenge_id,
            now=_current_utc_timestamp(),
        )
        if current is None:
            return _result(challenge_id, SequentialRunApprovalDecisionResultState.UNAVAILABLE)
        validate_sequential_run_challenge_prepare_result(
            current,
            prepare_result=prepare_result,
        )
        _require_same_immutable_challenge_snapshot(
            current,
            initial=initial.challenge,
        )
        return _classified_result(current)
    except SequentialRunInitialChallengePersistenceOutcomeUnknownError:
        prepared._fence_initial_approval_outcome_unknown()
        return _result(challenge_id, SequentialRunApprovalDecisionResultState.OUTCOME_UNKNOWN)
    except Exception:
        return _result(challenge_id, SequentialRunApprovalDecisionResultState.UNAVAILABLE)


def preflight_local_http_sequential_run_start(
    *,
    prepared: PreparedLocalHttpSequentialRun,
    challenge_packet: SequentialRunChallengePacket,
    verified_authority_scope: str,
) -> SequentialHttpStartIdempotencyInput:
    """Prove one approved live snapshot and derive start input without mutation."""

    (
        app_home,
        initial,
        binding,
        policy,
        limits,
        *_presenter,
    ) = prepared._approval_inputs()
    prepare_result = prepared.prepare_result
    _require_exact_packet(challenge_packet, expected=prepare_result.challenge_packet)
    if not constant_time_text_equal(
        verified_authority_scope,
        initial.challenge.payload["authority_scope"],
    ):
        raise ValueError("local HTTP start authority scope is unavailable.")
    _require_initial_composition(
        authority_scope=verified_authority_scope,
        prepare_result=prepare_result,
        binding=binding,
        computer_policy=policy,
        computer_limits=limits,
        expected_command_origin="local.http",
    )
    current = read_durable_sequential_run_challenge(
        **initial.live_currentness._storage_inputs(app_home),
        app_home=app_home,
        challenge_id=challenge_packet.challenge_id,
    )
    if current is None or current.state is not SequentialRunSupervisedChallengeState.APPROVED:
        raise RuntimeError("local HTTP start challenge is unavailable.")
    validate_sequential_run_challenge_prepare_result(
        current,
        prepare_result=prepare_result,
    )
    _require_same_immutable_challenge_snapshot(
        current,
        initial=initial.challenge,
    )
    if _timestamp(current.payload["expires_at"]) <= _timestamp(_current_utc_timestamp()):
        raise RuntimeError("local HTTP start challenge is unavailable.")
    plan = prepare_result.plan.payload
    return SequentialHttpStartIdempotencyInput(
        {
            "command_origin": "local.http",
            "authority_scope": verified_authority_scope,
            "challenge_id": current.challenge_id,
            "invocation_id": plan["invocation_id"],
            "execution_profile": plan["execution_profile"],
            "binding_digest": plan["agent_binding_digest"],
            "plan_commitment": current.payload["plan_commitment"],
        }
    )


def consume_approved_local_http_sequential_run(
    *,
    prepared: PreparedLocalHttpSequentialRun,
    challenge_packet: SequentialRunChallengePacket,
) -> SequentialRunInitialChallengeResult:
    """Claim once and atomically consume an already-approved HTTP challenge."""

    prepare_result = prepared.prepare_result
    _require_exact_packet(challenge_packet, expected=prepare_result.challenge_packet)
    app_home, initial, binding, policy, limits = prepared._claim_for_start()
    return _consume_already_approved_local_http_sequential_run(
        app_home=app_home,
        prepared=initial,
        binding=binding,
        computer_policy=policy,
        computer_limits=limits,
    )


def abandon_prepared_local_http_sequential_run(
    *,
    prepared: PreparedLocalHttpSequentialRun,
) -> None:
    """Destructively revoke an unconsumed owner; retry the same revocation safely."""

    if type(prepared) is not PreparedLocalHttpSequentialRun:
        raise TypeError("prepared local HTTP sequential Run is unavailable.")
    claimed = prepared._claim_for_abandon()
    if claimed is None:
        return
    app_home, initial = claimed
    challenge = initial.challenge
    if challenge is None:
        raise RuntimeError("prepared local HTTP sequential Run is unavailable.")
    revoke_live_computer_challenge_owner(
        app_home=app_home,
        authority_scope=challenge.payload["authority_scope"],
        physical_resource_lock_id=challenge.payload["physical_resource_lock_id"],
        challenge_id=challenge.challenge_id,
        profile="sequential",
    )
    prepared._complete_abandon()


def _require_exact_packet(
    value: object,
    *,
    expected: SequentialRunChallengePacket,
) -> None:
    if (
        type(value) is not SequentialRunChallengePacket
        or type(expected) is not SequentialRunChallengePacket
    ):
        raise TypeError("initial Run challenge packet is unavailable.")
    supplied_bytes = canonical_json_bytes(value.to_transport_payload())
    expected_bytes = canonical_json_bytes(expected.to_transport_payload())
    if not hmac.compare_digest(supplied_bytes, expected_bytes):
        raise ValueError("initial Run challenge packet does not match live custody.")


def _require_same_immutable_challenge_snapshot(
    value: object,
    *,
    initial: object,
) -> None:
    if (
        type(value) is not SequentialRunSupervisedChallenge
        or type(initial) is not SequentialRunSupervisedChallenge
        or initial.state is not SequentialRunSupervisedChallengeState.PREPARED
        or set(value.payload) != set(initial.payload)
        or any(
            value.payload[field_name] != initial.payload[field_name]
            for field_name in initial.payload
            if field_name not in _CHALLENGE_TRANSITION_FIELDS
        )
    ):
        raise ValueError("initial Run immutable challenge snapshot changed.")


def _identified_challenge_id(
    prepared: object,
    challenge_packet: object,
) -> str:
    del challenge_packet
    if type(prepared) is not PreparedLocalHttpSequentialRun:
        raise TypeError("prepared local HTTP sequential Run is unavailable.")
    return prepared.prepare_result.challenge_packet.challenge_id


def _result_from_web_receipt(
    *,
    receipt: SequentialRunWebChallengeDecisionReceipt,
    decision: SequentialRunApprovalDecisionValue,
) -> SequentialRunApprovalDecisionResult:
    if (
        type(receipt) is not SequentialRunWebChallengeDecisionReceipt
        or type(decision) is not SequentialRunApprovalDecisionValue
    ):
        raise TypeError("Web challenge decision receipt is invalid.")
    challenge = receipt.challenge
    if receipt.applied:
        if (
            decision is SequentialRunApprovalDecisionValue.APPROVE
            and challenge.state is SequentialRunSupervisedChallengeState.APPROVED
        ):
            return _result_from_challenge(
                challenge,
                SequentialRunApprovalDecisionResultState.APPROVED,
            )
        if (
            decision is SequentialRunApprovalDecisionValue.DENY
            and challenge.state is SequentialRunSupervisedChallengeState.INVALIDATED
            and challenge.invalidation_code
            is SequentialRunSupervisedChallengeInvalidationCode.PRESENTER_DENIED
        ):
            return _result_from_challenge(
                challenge,
                SequentialRunApprovalDecisionResultState.DENIED,
            )
        return _result(
            challenge.challenge_id,
            SequentialRunApprovalDecisionResultState.OUTCOME_UNKNOWN,
        )
    return _classified_result(challenge, decided_is_already_decided=True)


def _classified_result(
    challenge: SequentialRunSupervisedChallenge,
    *,
    decided_is_already_decided: bool = False,
) -> SequentialRunApprovalDecisionResult:
    if challenge.state is SequentialRunSupervisedChallengeState.APPROVED:
        state = (
            SequentialRunApprovalDecisionResultState.ALREADY_DECIDED
            if decided_is_already_decided
            else SequentialRunApprovalDecisionResultState.APPROVED
        )
    elif challenge.state is SequentialRunSupervisedChallengeState.EXPIRED:
        state = SequentialRunApprovalDecisionResultState.EXPIRED
    elif (
        challenge.state is SequentialRunSupervisedChallengeState.INVALIDATED
        and challenge.invalidation_code
        is SequentialRunSupervisedChallengeInvalidationCode.PRESENTER_DENIED
    ):
        state = (
            SequentialRunApprovalDecisionResultState.ALREADY_DECIDED
            if decided_is_already_decided
            else SequentialRunApprovalDecisionResultState.DENIED
        )
    elif challenge.state is not SequentialRunSupervisedChallengeState.PREPARED:
        state = SequentialRunApprovalDecisionResultState.ALREADY_DECIDED
    else:
        return _result(
            challenge.challenge_id,
            SequentialRunApprovalDecisionResultState.UNAVAILABLE,
        )
    return _result_from_challenge(challenge, state)


def _result_from_challenge(
    challenge: SequentialRunSupervisedChallenge,
    state: SequentialRunApprovalDecisionResultState,
) -> SequentialRunApprovalDecisionResult:
    result = _result(challenge.challenge_id, state)
    validate_sequential_run_approval_decision_result_challenge(
        result,
        challenge=challenge,
    )
    return result


def _result(
    challenge_id: str,
    state: SequentialRunApprovalDecisionResultState,
) -> SequentialRunApprovalDecisionResult:
    return new_sequential_run_approval_decision_result(
        challenge_id=challenge_id,
        state=state,
    )


def _current_utc_timestamp() -> str:
    return datetime.now(UTC).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


def _timestamp(value: object) -> datetime:
    if type(value) is not str:
        raise ValueError("initial Run timestamp is invalid.")
    try:
        parsed = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except ValueError:
        raise ValueError("initial Run timestamp is invalid.") from None
    if parsed.strftime("%Y-%m-%dT%H:%M:%SZ") != value:
        raise ValueError("initial Run timestamp is invalid.")
    return parsed
