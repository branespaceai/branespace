"""Public out-of-process CLI approval for one ADR-123 initial challenge.

This service owns only the trusted controlling-terminal ceremony and the
durable ``prepared -> approved|invalidated`` compare-and-set.  It deliberately
does not mount a runtime, claim a live owner, create lifecycle rows, consume a
challenge, launch a worker, or attempt restart resumption.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from branespace.app.runtime.computer.execution_terminal import (
    ComputerExecutionControllingTerminalInputError,
    ComputerExecutionControllingTerminalUnavailableError,
    open_local_computer_execution_controlling_terminal,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SEQUENTIAL_RUN_AGENT_WORKER_CONTAINMENT,
    SEQUENTIAL_RUN_AGENT_WORKER_TRUST_CLASS,
    SEQUENTIAL_RUN_DISPLAYED_PLAN_SCHEMA_ID,
    SEQUENTIAL_RUN_MAX_CHALLENGE_PACKET_BYTES,
    SequentialRunApprovalDecisionResult,
    SequentialRunApprovalDecisionResultState,
    SequentialRunChallengePacket,
    SequentialRunDisplayedPlan,
    SequentialRunPrepareResult,
    SequentialRunSupervisedChallenge,
    SequentialRunSupervisedChallengeInvalidationCode,
    SequentialRunSupervisedChallengeState,
    build_sequential_run_prepare_result,
    new_sequential_run_approval_decision_result,
    parse_sequential_run_challenge_packet,
    validate_sequential_run_approval_decision_result_challenge,
    validate_sequential_run_challenge_prepare_result,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD,
    SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.substrate.json_values import (
    json_object_without_duplicate_keys,
)

from .persistence import (
    SequentialRunCliChallengeDecisionReceipt,
    SequentialRunInitialChallengePersistenceOutcomeUnknownError,
    SequentialRunInitialChallengePersistenceUnavailableError,
    access_durable_sequential_run_challenge,
    apply_cli_sequential_run_challenge_decision_with_receipt,
    read_durable_sequential_run_challenge,
)
from .presenter import (
    render_sequential_run_initial_challenge,
)

__all__ = ("approve_sequential_run_challenge_from_local_controlling_terminal",)

_SIGNED_64_MIN = -(2**63)
_SIGNED_64_MAX = (2**63) - 1


def approve_sequential_run_challenge_from_local_controlling_terminal(
    *,
    home: Path | None,
    storage_provider=None,
) -> SequentialRunApprovalDecisionResult | None:
    """Read, present, and decide one pasted challenge through ``/dev/tty`` only."""

    try:
        app_home = resolve_home(home)
    except Exception:
        return None

    challenge_id: str | None = None
    try:
        with open_local_computer_execution_controlling_terminal() as terminal:
            packet_bytes = terminal.read_hidden_sequential_run_challenge_packet()
            packet_payload = _decode_exact_canonical_challenge_packet(packet_bytes)
            packet_bytes = b""
            if packet_payload is None:
                return None
            packet = parse_sequential_run_challenge_packet(packet_payload)
            challenge_id = packet.challenge_id
            packet_payload = {}

            immutable = read_durable_sequential_run_challenge(
                app_home=app_home,
                storage_provider=storage_provider,
                challenge_id=packet.challenge_id,
            )
            if immutable is None:
                return _result(
                    packet.challenge_id,
                    SequentialRunApprovalDecisionResultState.UNAVAILABLE,
                )
            _reconstruct_cli_prepare_result(challenge=immutable, packet=packet)

            accessed = access_durable_sequential_run_challenge(
                app_home=app_home,
                storage_provider=storage_provider,
                challenge_id=packet.challenge_id,
                now=_current_utc_timestamp(),
            )
            if accessed is None:
                return _result(
                    packet.challenge_id,
                    SequentialRunApprovalDecisionResultState.UNAVAILABLE,
                )
            prepare_result = _reconstruct_cli_prepare_result(
                challenge=accessed,
                packet=packet,
            )
            if accessed.state is SequentialRunSupervisedChallengeState.EXPIRED:
                return _result_from_challenge(
                    accessed,
                    SequentialRunApprovalDecisionResultState.EXPIRED,
                )
            if accessed.state is not SequentialRunSupervisedChallengeState.PREPARED:
                return _result_from_challenge(
                    accessed,
                    SequentialRunApprovalDecisionResultState.ALREADY_DECIDED,
                )

            display_bytes, expected_phrase = render_sequential_run_initial_challenge(prepare_result)
            presenter_approved = terminal.present_and_confirm(
                display_bytes=display_bytes,
                expected_phrase=expected_phrase,
            )
            if type(presenter_approved) is not bool:
                raise TypeError("controlling-terminal approval result is invalid.")
    except SequentialRunInitialChallengePersistenceOutcomeUnknownError:
        return _result_if_identified(
            challenge_id,
            state=SequentialRunApprovalDecisionResultState.OUTCOME_UNKNOWN,
        )
    except (
        ComputerExecutionControllingTerminalInputError,
        ComputerExecutionControllingTerminalUnavailableError,
        SequentialRunInitialChallengePersistenceUnavailableError,
    ):
        return _result_if_identified(
            challenge_id,
            state=SequentialRunApprovalDecisionResultState.UNAVAILABLE,
        )
    except Exception:
        return _result_if_identified(
            challenge_id,
            state=SequentialRunApprovalDecisionResultState.UNAVAILABLE,
        )

    try:
        receipt = apply_cli_sequential_run_challenge_decision_with_receipt(
            app_home=app_home,
            storage_provider=storage_provider,
            expected=accessed,
            prepare_result=prepare_result,
            approval_phrase=(expected_phrase.decode("ascii") if presenter_approved else None),
            transitioned_at=_current_utc_timestamp(),
        )
    except SequentialRunInitialChallengePersistenceOutcomeUnknownError:
        return _result(
            packet.challenge_id,
            SequentialRunApprovalDecisionResultState.OUTCOME_UNKNOWN,
        )
    except SequentialRunInitialChallengePersistenceUnavailableError:
        return _result(
            packet.challenge_id,
            SequentialRunApprovalDecisionResultState.UNAVAILABLE,
        )
    except Exception:
        return _result(
            packet.challenge_id,
            SequentialRunApprovalDecisionResultState.UNAVAILABLE,
        )
    return _result_from_receipt(receipt=receipt, presenter_approved=presenter_approved)


def _reconstruct_cli_prepare_result(
    *,
    challenge: SequentialRunSupervisedChallenge,
    packet: SequentialRunChallengePacket,
) -> SequentialRunPrepareResult:
    """Rebuild the exact displayed plan from content-free state plus the packet."""

    if (
        type(challenge) is not SequentialRunSupervisedChallenge
        or type(packet) is not SequentialRunChallengePacket
    ):
        raise TypeError("initial Run approval inputs are invalid.")
    durable = challenge.payload
    transient = packet.prepare_request.payload
    plan = SequentialRunDisplayedPlan(
        {
            "schema_id": SEQUENTIAL_RUN_DISPLAYED_PLAN_SCHEMA_ID,
            "schema_version": 1,
            "execution_profile": durable["execution_profile"],
            "challenge_id": durable["challenge_id"],
            "invocation_id": durable["invocation_id"],
            "host_generation_id": durable["host_generation_id"],
            "command_name": durable["command_name"],
            "command_origin": durable["command_origin"],
            "actor_id": durable["actor_id"],
            "authority_scope": durable["authority_scope"],
            "presenter_id": durable["presenter_id"],
            "approval_method": durable["approval_method"],
            "warning_id": durable["warning_id"],
            "presenter_nonce": durable["presenter_nonce"],
            "presenter_session_id": durable["presenter_session_id"],
            "agent_worker_trust_class": SEQUENTIAL_RUN_AGENT_WORKER_TRUST_CLASS,
            "agent_worker_containment": SEQUENTIAL_RUN_AGENT_WORKER_CONTAINMENT,
            "agent_provider_id": durable["agent_provider_id"],
            "agent_provider_plugin_id": durable["agent_provider_plugin_id"],
            "agent_runtime_artifact_revision": durable["agent_runtime_artifact_revision"],
            "model_provider_id": durable["model_provider_id"],
            "model_provider_plugin_id": durable["model_provider_plugin_id"],
            "model_id": durable["model_id"],
            "model_provider_class": durable["model_provider_class"],
            "model_data_egress_class": durable["model_data_egress_class"],
            "memory_mode": durable["memory_mode"],
            "memory_plugin_id": durable["memory_plugin_id"],
            "memory_recall_provider_id": durable["memory_recall_provider_id"],
            "memory_observe_provider_id": durable["memory_observe_provider_id"],
            "memory_scope_id": durable["memory_scope_id"],
            "resource_reference": durable["resource_reference"],
            "resource_descriptor_digest": durable["resource_descriptor_digest"],
            "principal_class": durable["principal_class"],
            "computer_cwd": transient["computer_cwd"],
            "computer_predicates": transient["computer_predicates"],
            "computer_allowance": durable["computer_allowance"],
            "delegation_lifetime_seconds": durable["delegation_lifetime_seconds"],
            "concurrency": durable["concurrency"],
            "agent_binding_digest": durable["agent_binding_digest"],
            "computer_binding_digest": durable["computer_binding_digest"],
            "policy_digest": durable["policy_digest"],
            "limits_digest": durable["limits_digest"],
            "computer_output_flow_id": durable["computer_output_flow_id"],
            "issued_at": durable["issued_at"],
            "challenge_expires_at": durable["expires_at"],
            "request_schema_id": durable["request_schema_id"],
            "request": transient["request"],
        }
    )
    if (
        plan.payload["presenter_id"] != SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID
        or plan.payload["approval_method"] != SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD
        or plan.payload["presenter_session_id"] is not None
    ):
        raise ValueError("challenge does not select the controlling-terminal presenter.")
    prepare_result = build_sequential_run_prepare_result(packet, plan)
    validate_sequential_run_challenge_prepare_result(
        challenge,
        prepare_result=prepare_result,
    )
    return prepare_result


def _decode_exact_canonical_challenge_packet(value: object) -> dict[str, Any] | None:
    if (
        type(value) is not bytes
        or not value
        or len(value) > SEQUENTIAL_RUN_MAX_CHALLENGE_PACKET_BYTES
    ):
        return None
    try:
        decoded = value.decode("utf-8", errors="strict")
        payload = json.loads(
            decoded,
            object_pairs_hook=json_object_without_duplicate_keys,
            parse_int=_parse_signed_64_bit_integer,
            parse_float=_reject_json_number,
            parse_constant=_reject_json_number,
        )
        if type(payload) is not dict or canonical_json_bytes(payload) != value:
            return None
    except Exception:
        return None
    return payload


def _parse_signed_64_bit_integer(token: str) -> int:
    if type(token) is not str or not token or len(token) > 20:
        raise ValueError("JSON integer is outside the accepted range.")
    value = int(token)
    if not _SIGNED_64_MIN <= value <= _SIGNED_64_MAX:
        raise ValueError("JSON integer is outside the accepted range.")
    return value


def _reject_json_number(token: str) -> int:
    del token
    raise ValueError("JSON number form is not accepted.")


def _result_from_receipt(
    *,
    receipt: SequentialRunCliChallengeDecisionReceipt,
    presenter_approved: bool,
) -> SequentialRunApprovalDecisionResult:
    if (
        type(receipt) is not SequentialRunCliChallengeDecisionReceipt
        or type(presenter_approved) is not bool
    ):
        raise TypeError("CLI challenge decision receipt is invalid.")
    challenge = receipt.challenge
    if receipt.applied:
        if presenter_approved and challenge.state is SequentialRunSupervisedChallengeState.APPROVED:
            return _result_from_challenge(
                challenge,
                SequentialRunApprovalDecisionResultState.APPROVED,
            )
        if (
            not presenter_approved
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
    if challenge.state is SequentialRunSupervisedChallengeState.EXPIRED:
        return _result_from_challenge(
            challenge,
            SequentialRunApprovalDecisionResultState.EXPIRED,
        )
    if challenge.state is not SequentialRunSupervisedChallengeState.PREPARED:
        return _result_from_challenge(
            challenge,
            SequentialRunApprovalDecisionResultState.ALREADY_DECIDED,
        )
    return _result(
        challenge.challenge_id,
        SequentialRunApprovalDecisionResultState.OUTCOME_UNKNOWN,
    )


def _result(
    challenge_id: str,
    state: SequentialRunApprovalDecisionResultState,
) -> SequentialRunApprovalDecisionResult:
    return new_sequential_run_approval_decision_result(
        challenge_id=challenge_id,
        state=state,
    )


def _result_if_identified(
    challenge_id: str | None,
    *,
    state: SequentialRunApprovalDecisionResultState,
) -> SequentialRunApprovalDecisionResult | None:
    if challenge_id is None:
        return None
    return _result(challenge_id, state)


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


def _current_utc_timestamp() -> str:
    return datetime.now(UTC).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")
