"""Durable ADR-125 v2 sequential Run construction challenge state."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any, final

from branespace.kernel.domain.agents.construction.sequential_response_construction import (
    AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_LOCAL_CLI_SINK_ADAPTER_ID,
    AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_LOCAL_HTTP_SINK_ADAPTER_ID,
    AgentRunSequentialResponseConstructionDisplay,
    agent_run_sequential_response_construction_display_digest,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_plans import (
    SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_WARNING_ID,
    SequentialRunResponseConstructionApprovalDecision,
    SequentialRunResponseConstructionPrepareResult,
    _validate_response_construction_decision_prepare_result,
    _validate_response_construction_packet_plan_correlation,
    sequential_run_response_construction_cli_approval_phrase_matches,
    sequential_run_response_construction_plan_commitment_matches,
    sequential_run_response_construction_plan_fingerprint,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenge_primitives import (
    SEQUENTIAL_RUN_SUPERVISED_CHALLENGE_SCHEMA_ID,
    SequentialRunApprovalDecisionResultState,
    SequentialRunApprovalDecisionValue,
    SequentialRunChallengeValidationError,
    SequentialRunSupervisedChallengeInvalidationCode,
    SequentialRunSupervisedChallengeState,
    _format_time,
    _parse_enum,
    _require_exact_type,
    _time,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenge_states import (
    SequentialRunApprovalDecisionResult,
    validate_sequential_run_supervised_challenge_payload,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_execution_authority import (
    SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD,
    SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID,
    SEQUENTIAL_RUN_COMPUTER_WARNING_ID,
    SEQUENTIAL_RUN_COMPUTER_WEB_APPROVAL_METHOD,
    SEQUENTIAL_RUN_COMPUTER_WEB_PRESENTER_ID,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_contract_primitives import (
    exact_object,
    freeze,
    literal,
    sha256,
    strict_json_snapshot,
    uuid,
)

__all__ = (
    "SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_SUPERVISED_CHALLENGE_SCHEMA_ID",
    "SequentialRunResponseConstructionSupervisedChallenge",
    "SequentialRunResponseConstructionSupervisedChallengeInvalidationCode",
    "approve_sequential_run_response_construction_challenge",
    "consume_sequential_run_response_construction_challenge",
    "decide_sequential_run_response_construction_challenge_cli",
    "decide_sequential_run_response_construction_challenge_verified_web",
    "deny_sequential_run_response_construction_challenge",
    "expire_sequential_run_response_construction_challenge",
    "invalidate_sequential_run_response_construction_challenge",
    "new_prepared_sequential_run_response_construction_challenge",
    "parse_sequential_run_response_construction_supervised_challenge",
    "revalidate_sequential_run_response_construction_supervised_challenge",
    "validate_sequential_run_response_construction_approval_result_challenge",
    "validate_sequential_run_response_construction_challenge_prepare_result",
    "validate_sequential_run_response_construction_supervised_challenge_payload",
)

SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_SUPERVISED_CHALLENGE_SCHEMA_ID = (
    "agent.run.supervised_challenge.sequential_trusted_host.v2"
)

_CHALLENGE_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "challenge_id",
        "invocation_id",
        "execution_profile",
        "state",
        "actor_id",
        "command_name",
        "command_origin",
        "authority_scope",
        "presenter_id",
        "approval_method",
        "warning_id",
        "presenter_nonce",
        "presenter_session_id",
        "host_generation_id",
        "agent_provider_id",
        "agent_provider_plugin_id",
        "agent_runtime_artifact_revision",
        "model_provider_id",
        "model_provider_plugin_id",
        "model_id",
        "model_provider_class",
        "model_data_egress_class",
        "memory_mode",
        "memory_plugin_id",
        "memory_recall_provider_id",
        "memory_observe_provider_id",
        "memory_scope_id",
        "resource_reference",
        "resource_descriptor_digest",
        "principal_class",
        "agent_binding_digest",
        "computer_binding_digest",
        "physical_resource_lock_id",
        "policy_digest",
        "limits_digest",
        "predicate_count",
        "computer_output_flow_id",
        "concurrency",
        "plan_commitment",
        "fingerprint",
        "request_schema_id",
        "computer_allowance",
        "delegation_lifetime_seconds",
        "issued_at",
        "expires_at",
        "state_changed_at",
        "approved_at",
        "consumed_at",
        "job_id",
        "run_id",
        "delegation_id",
        "invalidation_code",
        "response_construction",
        "response_construction_display_digest",
    }
)

_PLAN_TO_CHALLENGE_FIELDS = (
    "challenge_id",
    "invocation_id",
    "execution_profile",
    "actor_id",
    "command_name",
    "command_origin",
    "authority_scope",
    "presenter_id",
    "approval_method",
    "warning_id",
    "presenter_nonce",
    "presenter_session_id",
    "host_generation_id",
    "agent_provider_id",
    "agent_provider_plugin_id",
    "agent_runtime_artifact_revision",
    "model_provider_id",
    "model_provider_plugin_id",
    "model_id",
    "model_provider_class",
    "model_data_egress_class",
    "memory_mode",
    "memory_plugin_id",
    "memory_recall_provider_id",
    "memory_observe_provider_id",
    "memory_scope_id",
    "resource_reference",
    "resource_descriptor_digest",
    "principal_class",
    "agent_binding_digest",
    "computer_binding_digest",
    "policy_digest",
    "limits_digest",
    "computer_output_flow_id",
    "concurrency",
    "request_schema_id",
    "computer_allowance",
    "delegation_lifetime_seconds",
    "issued_at",
    "response_construction",
    "response_construction_display_digest",
)


class SequentialRunResponseConstructionSupervisedChallengeInvalidationCode(StrEnum):
    """The unchanged v1 codes plus the sole ADR-125 construction code."""

    EXPIRED = "expired"
    GENERATION_CHANGED = "generation_changed"
    AGENT_BINDING_CHANGED = "agent_binding_changed"
    COMPUTER_BINDING_CHANGED = "computer_binding_changed"
    POLICY_CHANGED = "policy_changed"
    LIMITS_CHANGED = "limits_changed"
    PREDICATE_CHANGED = "predicate_changed"
    PRESENTER_DENIED = "presenter_denied"
    REPLACED = "replaced"
    MEMORY_OWNER_UNAVAILABLE = "memory_owner_unavailable"
    RESPONSE_CONSTRUCTION_CHANGED = "response_construction_changed"


@final
@dataclass(frozen=True, slots=True, repr=False)
class SequentialRunResponseConstructionSupervisedChallenge:
    """One immutable content-free durable v2 challenge generation."""

    payload: Mapping[str, Any] = field(repr=False)

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_sequential_run_response_construction_supervised_challenge_payload(
                self.payload
            ),
        )

    @property
    def challenge_id(self) -> str:
        return self.payload["challenge_id"]

    @property
    def state(self) -> SequentialRunSupervisedChallengeState:
        return SequentialRunSupervisedChallengeState(self.payload["state"])

    @property
    def invalidation_code(
        self,
    ) -> SequentialRunResponseConstructionSupervisedChallengeInvalidationCode | None:
        value = self.payload["invalidation_code"]
        return (
            None
            if value is None
            else SequentialRunResponseConstructionSupervisedChallengeInvalidationCode(value)
        )

    def __repr__(self) -> str:
        return f"<SequentialRunResponseConstructionSupervisedChallenge state={self.state.value}>"


def validate_sequential_run_response_construction_supervised_challenge_payload(
    value: Any,
) -> Mapping[str, Any]:
    payload = exact_object(
        strict_json_snapshot(value, "sequential Run response-construction challenge"),
        _CHALLENGE_FIELDS,
        "sequential Run response-construction challenge",
    )
    literal(
        "schema_id",
        payload["schema_id"],
        SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_SUPERVISED_CHALLENGE_SCHEMA_ID,
    )
    literal("schema_version", payload["schema_version"], 2)
    literal(
        "warning_id",
        payload["warning_id"],
        SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_WARNING_ID,
    )
    invalidation = (
        None
        if payload["invalidation_code"] is None
        else _parse_enum(
            "invalidation_code",
            payload["invalidation_code"],
            SequentialRunResponseConstructionSupervisedChallengeInvalidationCode,
        )
    )
    display = AgentRunSequentialResponseConstructionDisplay(payload["response_construction"])
    sha256(
        "response_construction_display_digest",
        payload["response_construction_display_digest"],
    )
    if payload["response_construction_display_digest"] != (
        agent_run_sequential_response_construction_display_digest(display)
    ):
        raise SequentialRunChallengeValidationError(
            "response construction display digest does not match the display."
        )
    expected_sink = {
        "local.cli": AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_LOCAL_CLI_SINK_ADAPTER_ID,
        "local.http": AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_LOCAL_HTTP_SINK_ADAPTER_ID,
    }.get(payload["command_origin"])
    if expected_sink is None or display.payload["sink_adapter_id"] != expected_sink:
        raise SequentialRunChallengeValidationError(
            "response construction sink adapter and command origin do not correlate."
        )
    _validate_v1_challenge_projection(payload, invalidation=invalidation)
    return freeze(payload)


def new_prepared_sequential_run_response_construction_challenge(
    prepare_result: SequentialRunResponseConstructionPrepareResult,
    *,
    physical_resource_lock_id: str,
) -> SequentialRunResponseConstructionSupervisedChallenge:
    """Project one verified transient v2 prepare result into content-free state."""

    _require_exact_type(
        "prepare_result",
        prepare_result,
        SequentialRunResponseConstructionPrepareResult,
    )
    sha256("physical_resource_lock_id", physical_resource_lock_id)
    plan = prepare_result.plan.payload
    payload = {
        "schema_id": SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_SUPERVISED_CHALLENGE_SCHEMA_ID,
        "schema_version": 2,
        **{field_name: plan[field_name] for field_name in _PLAN_TO_CHALLENGE_FIELDS},
        "state": SequentialRunSupervisedChallengeState.PREPARED.value,
        "physical_resource_lock_id": physical_resource_lock_id,
        "predicate_count": len(plan["computer_predicates"]),
        "plan_commitment": prepare_result.plan_commitment,
        "fingerprint": prepare_result.fingerprint,
        "expires_at": plan["challenge_expires_at"],
        "state_changed_at": plan["issued_at"],
        "approved_at": None,
        "consumed_at": None,
        "job_id": None,
        "run_id": None,
        "delegation_id": None,
        "invalidation_code": None,
    }
    challenge = SequentialRunResponseConstructionSupervisedChallenge(payload)
    validate_sequential_run_response_construction_challenge_prepare_result(
        challenge,
        prepare_result=prepare_result,
    )
    return challenge


def validate_sequential_run_response_construction_challenge_prepare_result(
    challenge: SequentialRunResponseConstructionSupervisedChallenge,
    *,
    prepare_result: SequentialRunResponseConstructionPrepareResult,
) -> None:
    """Reconstruct and verify every durable/transient duplicated v2 plan field."""

    exact_challenge = _revalidate_challenge(challenge)
    _require_exact_type(
        "prepare_result",
        prepare_result,
        SequentialRunResponseConstructionPrepareResult,
    )
    plan = prepare_result.plan.payload
    _validate_response_construction_packet_plan_correlation(
        prepare_result.challenge_packet,
        prepare_result.plan,
    )
    if not sequential_run_response_construction_plan_commitment_matches(
        prepare_result.plan,
        challenge_token=prepare_result.challenge_packet.challenge_token,
        plan_commitment=prepare_result.plan_commitment,
    ):
        raise SequentialRunChallengeValidationError(
            "prepare result no longer authenticates its v2 plan."
        )
    pairs = [
        (exact_challenge.payload[field_name], plan[field_name])
        for field_name in _PLAN_TO_CHALLENGE_FIELDS
    ]
    pairs.extend(
        (
            (exact_challenge.payload["predicate_count"], len(plan["computer_predicates"])),
            (exact_challenge.payload["plan_commitment"], prepare_result.plan_commitment),
            (exact_challenge.payload["fingerprint"], prepare_result.fingerprint),
            (exact_challenge.payload["expires_at"], plan["challenge_expires_at"]),
        )
    )
    if any(left != right for left, right in pairs):
        raise SequentialRunChallengeValidationError(
            "durable v2 challenge and transient prepare result do not correlate."
        )
    if exact_challenge.payload["fingerprint"] != (
        sequential_run_response_construction_plan_fingerprint(
            exact_challenge.payload["plan_commitment"]
        )
    ):
        raise SequentialRunChallengeValidationError(
            "durable v2 challenge fingerprint does not match its commitment."
        )


def decide_sequential_run_response_construction_challenge_cli(
    challenge: SequentialRunResponseConstructionSupervisedChallenge,
    *,
    prepare_result: SequentialRunResponseConstructionPrepareResult,
    decision: SequentialRunResponseConstructionApprovalDecision,
    approval_phrase: str | None,
    transitioned_at: str,
) -> SequentialRunResponseConstructionSupervisedChallenge:
    """Apply the exact v2 CLI decision ceremony without phrase normalization."""

    current = _require_state(challenge, SequentialRunSupervisedChallengeState.PREPARED)
    validate_sequential_run_response_construction_challenge_prepare_result(
        current,
        prepare_result=prepare_result,
    )
    _require_exact_type(
        "decision",
        decision,
        SequentialRunResponseConstructionApprovalDecision,
    )
    _validate_response_construction_decision_prepare_result(decision, prepare_result)
    plan = prepare_result.plan.payload
    if (
        plan["presenter_id"] != SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID
        or plan["approval_method"] != SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD
        or plan["presenter_session_id"] is not None
    ):
        raise SequentialRunChallengeValidationError(
            "this domain slice admits only the controlling-TTY presenter."
        )
    transitioned = _active_transition_time(current, transitioned_at)
    if decision.decision is SequentialRunApprovalDecisionValue.DENY or not (
        decision.decision is SequentialRunApprovalDecisionValue.APPROVE
        and sequential_run_response_construction_cli_approval_phrase_matches(
            current.payload["plan_commitment"],
            approval_phrase,
        )
    ):
        return _replace_challenge(
            current,
            state=SequentialRunSupervisedChallengeState.INVALIDATED.value,
            state_changed_at=_format_time(transitioned),
            invalidation_code=(
                SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.PRESENTER_DENIED.value
            ),
        )
    return _replace_challenge(
        current,
        state=SequentialRunSupervisedChallengeState.APPROVED.value,
        state_changed_at=_format_time(transitioned),
        approved_at=_format_time(transitioned),
    )


def decide_sequential_run_response_construction_challenge_verified_web(
    challenge: SequentialRunResponseConstructionSupervisedChallenge,
    *,
    prepare_result: SequentialRunResponseConstructionPrepareResult,
    decision: SequentialRunApprovalDecisionValue,
    transitioned_at: str,
) -> SequentialRunResponseConstructionSupervisedChallenge:
    """Apply a Web decision only after external presenter-proof verification."""

    current = _require_state(challenge, SequentialRunSupervisedChallengeState.PREPARED)
    validate_sequential_run_response_construction_challenge_prepare_result(
        current,
        prepare_result=prepare_result,
    )
    _require_exact_type("decision", decision, SequentialRunApprovalDecisionValue)
    plan = prepare_result.plan.payload
    presenter_session_id = plan["presenter_session_id"]
    if (
        plan["command_origin"] != "local.http"
        or plan["presenter_id"] != SEQUENTIAL_RUN_COMPUTER_WEB_PRESENTER_ID
        or plan["approval_method"] != SEQUENTIAL_RUN_COMPUTER_WEB_APPROVAL_METHOD
        or presenter_session_id is None
        or current.payload["presenter_session_id"] != presenter_session_id
    ):
        raise SequentialRunChallengeValidationError(
            "this domain slice admits only a correlated verified Web presenter decision."
        )
    transitioned = _active_transition_time(current, transitioned_at)
    if decision is SequentialRunApprovalDecisionValue.APPROVE:
        return _replace_challenge(
            current,
            state=SequentialRunSupervisedChallengeState.APPROVED.value,
            state_changed_at=_format_time(transitioned),
            approved_at=_format_time(transitioned),
        )
    if decision is not SequentialRunApprovalDecisionValue.DENY:
        raise SequentialRunChallengeValidationError("decision is unsupported.")
    return _replace_challenge(
        current,
        state=SequentialRunSupervisedChallengeState.INVALIDATED.value,
        state_changed_at=_format_time(transitioned),
        invalidation_code=(
            SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.PRESENTER_DENIED.value
        ),
    )


def approve_sequential_run_response_construction_challenge(
    challenge: SequentialRunResponseConstructionSupervisedChallenge,
    *,
    prepare_result: SequentialRunResponseConstructionPrepareResult,
    decision: SequentialRunResponseConstructionApprovalDecision,
    approval_phrase: str,
    transitioned_at: str,
) -> SequentialRunResponseConstructionSupervisedChallenge:
    _require_exact_type(
        "decision",
        decision,
        SequentialRunResponseConstructionApprovalDecision,
    )
    if decision.decision is not SequentialRunApprovalDecisionValue.APPROVE:
        raise SequentialRunChallengeValidationError("decision must be approve.")
    return decide_sequential_run_response_construction_challenge_cli(
        challenge,
        prepare_result=prepare_result,
        decision=decision,
        approval_phrase=approval_phrase,
        transitioned_at=transitioned_at,
    )


def deny_sequential_run_response_construction_challenge(
    challenge: SequentialRunResponseConstructionSupervisedChallenge,
    *,
    prepare_result: SequentialRunResponseConstructionPrepareResult,
    decision: SequentialRunResponseConstructionApprovalDecision,
    transitioned_at: str,
) -> SequentialRunResponseConstructionSupervisedChallenge:
    _require_exact_type(
        "decision",
        decision,
        SequentialRunResponseConstructionApprovalDecision,
    )
    if decision.decision is not SequentialRunApprovalDecisionValue.DENY:
        raise SequentialRunChallengeValidationError("decision must be deny.")
    return decide_sequential_run_response_construction_challenge_cli(
        challenge,
        prepare_result=prepare_result,
        decision=decision,
        approval_phrase=None,
        transitioned_at=transitioned_at,
    )


def consume_sequential_run_response_construction_challenge(
    challenge: SequentialRunResponseConstructionSupervisedChallenge,
    *,
    prepare_result: SequentialRunResponseConstructionPrepareResult,
    job_id: str,
    run_id: str,
    delegation_id: str,
    transitioned_at: str,
) -> SequentialRunResponseConstructionSupervisedChallenge:
    current = _require_state(challenge, SequentialRunSupervisedChallengeState.APPROVED)
    validate_sequential_run_response_construction_challenge_prepare_result(
        current,
        prepare_result=prepare_result,
    )
    for field_name, value in (
        ("job_id", job_id),
        ("run_id", run_id),
        ("delegation_id", delegation_id),
    ):
        uuid(field_name, value)
    transitioned = _active_transition_time(current, transitioned_at)
    return _replace_challenge(
        current,
        state=SequentialRunSupervisedChallengeState.CONSUMED.value,
        state_changed_at=_format_time(transitioned),
        consumed_at=_format_time(transitioned),
        job_id=job_id,
        run_id=run_id,
        delegation_id=delegation_id,
    )


def expire_sequential_run_response_construction_challenge(
    challenge: SequentialRunResponseConstructionSupervisedChallenge,
    *,
    transitioned_at: str,
) -> SequentialRunResponseConstructionSupervisedChallenge:
    current = _require_active_challenge(challenge)
    transitioned = _ordered_transition_time(current, transitioned_at)
    if transitioned < _time("expires_at", current.payload["expires_at"]):
        raise SequentialRunChallengeValidationError("challenge cannot expire before expires_at.")
    return _replace_challenge(
        current,
        state=SequentialRunSupervisedChallengeState.EXPIRED.value,
        state_changed_at=_format_time(transitioned),
        invalidation_code=(
            SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.EXPIRED.value
        ),
    )


def invalidate_sequential_run_response_construction_challenge(
    challenge: SequentialRunResponseConstructionSupervisedChallenge,
    *,
    invalidation_code: SequentialRunResponseConstructionSupervisedChallengeInvalidationCode,
    transitioned_at: str,
) -> SequentialRunResponseConstructionSupervisedChallenge:
    current = _require_active_challenge(challenge)
    code = _parse_enum(
        "invalidation_code",
        invalidation_code,
        SequentialRunResponseConstructionSupervisedChallengeInvalidationCode,
    )
    if code is SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.EXPIRED:
        raise SequentialRunChallengeValidationError(
            "expired requires the explicit expiry transition."
        )
    if (
        code
        is SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.MEMORY_OWNER_UNAVAILABLE
        and current.payload["memory_mode"] != "bound"
    ):
        raise SequentialRunChallengeValidationError(
            "memory_owner_unavailable requires bound Memory mode."
        )
    transitioned = _active_transition_time(current, transitioned_at)
    return _replace_challenge(
        current,
        state=SequentialRunSupervisedChallengeState.INVALIDATED.value,
        state_changed_at=_format_time(transitioned),
        invalidation_code=code.value,
    )


def validate_sequential_run_response_construction_approval_result_challenge(
    result: SequentialRunApprovalDecisionResult,
    *,
    challenge: SequentialRunResponseConstructionSupervisedChallenge,
) -> None:
    """Correlate the unchanged v1 approval result to exact v2 durable state."""

    _require_exact_type("result", result, SequentialRunApprovalDecisionResult)
    exact_challenge = _revalidate_challenge(challenge)
    if result.payload["challenge_id"] != exact_challenge.challenge_id:
        raise SequentialRunChallengeValidationError(
            "approval result and challenge ids do not match."
        )
    result_state = result.state
    challenge_state = exact_challenge.state
    if result_state is SequentialRunApprovalDecisionResultState.APPROVED:
        matches = challenge_state is SequentialRunSupervisedChallengeState.APPROVED
    elif result_state is SequentialRunApprovalDecisionResultState.DENIED:
        matches = (
            challenge_state is SequentialRunSupervisedChallengeState.INVALIDATED
            and exact_challenge.invalidation_code
            is SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.PRESENTER_DENIED
        )
    elif result_state is SequentialRunApprovalDecisionResultState.EXPIRED:
        matches = challenge_state is SequentialRunSupervisedChallengeState.EXPIRED
    elif result_state is SequentialRunApprovalDecisionResultState.ALREADY_DECIDED:
        matches = challenge_state is not SequentialRunSupervisedChallengeState.PREPARED
    else:
        raise SequentialRunChallengeValidationError(
            "unavailable and outcome_unknown do not assert a canonical challenge state."
        )
    if not matches:
        raise SequentialRunChallengeValidationError(
            "approval result does not match the canonical challenge state."
        )


def parse_sequential_run_response_construction_supervised_challenge(
    value: Any,
) -> SequentialRunResponseConstructionSupervisedChallenge:
    return SequentialRunResponseConstructionSupervisedChallenge(value)


def revalidate_sequential_run_response_construction_supervised_challenge(
    value: Any,
) -> SequentialRunResponseConstructionSupervisedChallenge:
    return _revalidate_challenge(value)


def _validate_v1_challenge_projection(
    payload: Mapping[str, Any],
    *,
    invalidation: SequentialRunResponseConstructionSupervisedChallengeInvalidationCode | None,
) -> None:
    """Apply the unchanged v1 grammar to the unchanged challenge fields."""

    projected = dict(payload)
    projected.pop("response_construction")
    projected.pop("response_construction_display_digest")
    projected["schema_id"] = SEQUENTIAL_RUN_SUPERVISED_CHALLENGE_SCHEMA_ID
    projected["schema_version"] = 1
    projected["warning_id"] = SEQUENTIAL_RUN_COMPUTER_WARNING_ID
    if (
        invalidation
        is SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.RESPONSE_CONSTRUCTION_CHANGED
    ):
        # The new code has the same terminal shape as every non-expiry v1
        # invalidation. This substitution is used only to reuse v1 validation;
        # the v2 payload retains and exposes the exact new code.
        projected["invalidation_code"] = (
            SequentialRunSupervisedChallengeInvalidationCode.GENERATION_CHANGED.value
        )
    validate_sequential_run_supervised_challenge_payload(projected)


def _replace_challenge(
    challenge: SequentialRunResponseConstructionSupervisedChallenge,
    **updates: Any,
) -> SequentialRunResponseConstructionSupervisedChallenge:
    payload = dict(challenge.payload)
    payload.update(updates)
    return SequentialRunResponseConstructionSupervisedChallenge(payload)


def _require_state(
    challenge: SequentialRunResponseConstructionSupervisedChallenge,
    expected: SequentialRunSupervisedChallengeState,
) -> SequentialRunResponseConstructionSupervisedChallenge:
    exact = _revalidate_challenge(challenge)
    if exact.state is not expected:
        raise SequentialRunChallengeValidationError(f"challenge must be {expected.value}.")
    return exact


def _require_active_challenge(
    challenge: SequentialRunResponseConstructionSupervisedChallenge,
) -> SequentialRunResponseConstructionSupervisedChallenge:
    exact = _revalidate_challenge(challenge)
    if exact.state not in {
        SequentialRunSupervisedChallengeState.PREPARED,
        SequentialRunSupervisedChallengeState.APPROVED,
    }:
        raise SequentialRunChallengeValidationError(
            "only a prepared or approved challenge may transition."
        )
    return exact


def _revalidate_challenge(
    value: Any,
) -> SequentialRunResponseConstructionSupervisedChallenge:
    _require_exact_type(
        "challenge",
        value,
        SequentialRunResponseConstructionSupervisedChallenge,
    )
    snapshot = SequentialRunResponseConstructionSupervisedChallenge(value.payload)
    if snapshot.payload != value.payload:
        raise SequentialRunChallengeValidationError("challenge failed exact revalidation.")
    return value


def _ordered_transition_time(
    challenge: SequentialRunResponseConstructionSupervisedChallenge,
    transitioned_at: str,
) -> datetime:
    transitioned = _time("transitioned_at", transitioned_at)
    if transitioned < _time("state_changed_at", challenge.payload["state_changed_at"]):
        raise SequentialRunChallengeValidationError(
            "transitioned_at must not precede state_changed_at."
        )
    return transitioned


def _active_transition_time(
    challenge: SequentialRunResponseConstructionSupervisedChallenge,
    transitioned_at: str,
) -> datetime:
    transitioned = _ordered_transition_time(challenge, transitioned_at)
    if transitioned >= _time("expires_at", challenge.payload["expires_at"]):
        raise SequentialRunChallengeValidationError(
            "active challenge transition must precede expires_at."
        )
    return transitioned
