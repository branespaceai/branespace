"""Durable state and transitions for ADR-123 sequential Run approval."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, final

from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_REQUEST_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_CONTEXTUAL_REQUEST_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_REQUEST_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_OPTIONAL_CONTEXTUAL_REQUEST_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_REQUEST_SCHEMA_ID,
)
from branespace.kernel.domain.agents.sequential.admission.remote_channels import (
    REMOTE_RUN_CHALLENGE_SCHEMA_ID,
    require_per_operation_run_plan,
    validate_remote_presenter_fields,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenge_plans import (
    _MEMORY_PLAN_FIELDS,
    SequentialRunApprovalDecision,
    SequentialRunPrepareResult,
    _validate_decision_prepare_result,
    _validate_packet_plan_correlation,
    sequential_run_cli_approval_phrase_matches,
    sequential_run_plan_commitment_matches,
    sequential_run_plan_fingerprint,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenge_primitives import (
    SEQUENTIAL_RUN_ACTOR_ID,
    SEQUENTIAL_RUN_APPROVAL_DECISION_RESULT_SCHEMA_ID,
    SEQUENTIAL_RUN_CHALLENGE_LIFETIME_SECONDS,
    SEQUENTIAL_RUN_COMMAND_NAME,
    SEQUENTIAL_RUN_MAX_DELEGATION_LIFETIME_SECONDS,
    SEQUENTIAL_RUN_PRINCIPAL_CLASS,
    SEQUENTIAL_RUN_SUPERVISED_CHALLENGE_SCHEMA_ID,
    SequentialRunApprovalDecisionResultState,
    SequentialRunApprovalDecisionValue,
    SequentialRunChallengeValidationError,
    SequentialRunSupervisedChallengeInvalidationCode,
    SequentialRunSupervisedChallengeState,
    _authority_scope,
    _canonical_base64url_32,
    _command_origin,
    _fingerprint,
    _format_time,
    _hmac_sha256,
    _optional_time,
    _parse_enum,
    _require_exact_type,
    _time,
    _validate_memory_group,
    _validate_model_class_pair,
    _validate_presenter_shape,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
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
    integer,
    literal,
    optional_uuid,
    profile,
    schema,
    sha256,
    strict_json_snapshot,
    text,
    uuid,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_worker_contracts import (
    AGENT_RUN_SEQUENTIAL_MAX_COMPUTER_ALLOWANCE,
    AGENT_RUN_SEQUENTIAL_MAX_PREDICATES,
)

__all__ = (
    "SequentialRunApprovalDecisionResult",
    "SequentialRunSupervisedChallenge",
    "approve_sequential_run_challenge",
    "approve_sequential_run_challenge_without_effect_delegation",
    "consume_sequential_run_challenge",
    "decide_sequential_run_challenge_cli",
    "decide_sequential_run_challenge_verified_web",
    "deny_sequential_run_challenge",
    "expire_sequential_run_challenge",
    "invalidate_sequential_run_challenge",
    "new_prepared_sequential_run_challenge",
    "new_sequential_run_approval_decision_result",
    "parse_sequential_run_supervised_challenge",
    "revalidate_sequential_run_supervised_challenge",
    "validate_sequential_run_approval_decision_result_challenge",
    "validate_sequential_run_approval_decision_result_payload",
    "validate_sequential_run_challenge_prepare_result",
    "validate_sequential_run_supervised_challenge_payload",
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
    *_MEMORY_PLAN_FIELDS,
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
)


@final
@dataclass(frozen=True, slots=True, repr=False)
class SequentialRunApprovalDecisionResult:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_sequential_run_approval_decision_result_payload(self.payload),
        )

    @property
    def state(self) -> SequentialRunApprovalDecisionResultState:
        return SequentialRunApprovalDecisionResultState(self.payload["state"])

    def __repr__(self) -> str:
        return f"<SequentialRunApprovalDecisionResult state={self.state.value}>"


@final
@dataclass(frozen=True, slots=True, repr=False)
class SequentialRunSupervisedChallenge:
    payload: Mapping[str, Any] = field(repr=False)

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_sequential_run_supervised_challenge_payload(self.payload),
        )

    @property
    def challenge_id(self) -> str:
        return self.payload["challenge_id"]

    @property
    def state(self) -> SequentialRunSupervisedChallengeState:
        return SequentialRunSupervisedChallengeState(self.payload["state"])

    @property
    def invalidation_code(self) -> SequentialRunSupervisedChallengeInvalidationCode | None:
        value = self.payload["invalidation_code"]
        return None if value is None else SequentialRunSupervisedChallengeInvalidationCode(value)

    def __repr__(self) -> str:
        return f"<SequentialRunSupervisedChallenge state={self.state.value}>"


def validate_sequential_run_approval_decision_result_payload(
    value: Any,
) -> Mapping[str, Any]:
    payload = exact_object(
        strict_json_snapshot(value, "approval decision result"),
        frozenset({"schema_id", "schema_version", "challenge_id", "state"}),
        "approval decision result",
    )
    schema(payload, SEQUENTIAL_RUN_APPROVAL_DECISION_RESULT_SCHEMA_ID)
    uuid("challenge_id", payload["challenge_id"])
    _parse_enum("state", payload["state"], SequentialRunApprovalDecisionResultState)
    return freeze(payload)


def validate_sequential_run_supervised_challenge_payload(
    value: Any,
) -> Mapping[str, Any]:
    snapshot = strict_json_snapshot(value, "sequential Run supervised challenge")
    remote = (
        isinstance(snapshot, Mapping)
        and snapshot.get("schema_id") == REMOTE_RUN_CHALLENGE_SCHEMA_ID
    )
    payload = exact_object(
        snapshot,
        _CHALLENGE_FIELDS | {"remote_channel"} if remote else _CHALLENGE_FIELDS,
        "sequential Run supervised challenge",
    )
    schema(
        payload,
        REMOTE_RUN_CHALLENGE_SCHEMA_ID if remote else SEQUENTIAL_RUN_SUPERVISED_CHALLENGE_SCHEMA_ID,
    )
    for field_name in ("challenge_id", "invocation_id", "host_generation_id"):
        uuid(field_name, payload[field_name])
    profile(payload)
    state = _parse_enum(
        "state",
        payload["state"],
        SequentialRunSupervisedChallengeState,
    )
    if remote:
        try:
            validate_remote_presenter_fields(payload)
        except ValueError, KeyError, TypeError:
            raise SequentialRunChallengeValidationError("remote presenter is invalid.") from None
    else:
        literal("actor_id", payload["actor_id"], SEQUENTIAL_RUN_ACTOR_ID)
        _command_origin(payload["command_origin"])
        _validate_presenter_shape(payload)
    literal("command_name", payload["command_name"], SEQUENTIAL_RUN_COMMAND_NAME)
    _authority_scope(payload["authority_scope"])
    literal("warning_id", payload["warning_id"], SEQUENTIAL_RUN_COMPUTER_WARNING_ID)
    _canonical_base64url_32("presenter_nonce", payload["presenter_nonce"])
    for field_name in (
        "agent_provider_id",
        "agent_provider_plugin_id",
        "model_provider_id",
        "model_provider_plugin_id",
        "model_id",
    ):
        text(field_name, payload[field_name])
    sha256("agent_runtime_artifact_revision", payload["agent_runtime_artifact_revision"])
    if payload["agent_provider_plugin_id"] == payload["model_provider_plugin_id"]:
        raise SequentialRunChallengeValidationError(
            "agent and model providers must be owned by different plugins."
        )
    _validate_model_class_pair(payload)
    _validate_memory_group(payload, fields=_MEMORY_PLAN_FIELDS)
    uuid("resource_reference", payload["resource_reference"])
    for field_name in (
        "resource_descriptor_digest",
        "agent_binding_digest",
        "computer_binding_digest",
        "physical_resource_lock_id",
        "policy_digest",
        "limits_digest",
    ):
        sha256(field_name, payload[field_name])
    literal("principal_class", payload["principal_class"], SEQUENTIAL_RUN_PRINCIPAL_CLASS)
    integer(
        "predicate_count",
        payload["predicate_count"],
        minimum=1,
        maximum=AGENT_RUN_SEQUENTIAL_MAX_PREDICATES,
    )
    literal(
        "computer_output_flow_id",
        payload["computer_output_flow_id"],
        SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
    )
    literal("concurrency", payload["concurrency"], 1)
    _hmac_sha256("plan_commitment", payload["plan_commitment"])
    _fingerprint(payload["fingerprint"])
    if payload["fingerprint"] != sequential_run_plan_fingerprint(payload["plan_commitment"]):
        raise SequentialRunChallengeValidationError(
            "challenge fingerprint does not match plan commitment."
        )
    if payload["request_schema_id"] not in {
        AGENT_RUN_REQUEST_SCHEMA_ID,
        AGENT_RUN_SEQUENTIAL_CONTEXTUAL_REQUEST_SCHEMA_ID,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_REQUEST_SCHEMA_ID,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_REQUEST_SCHEMA_ID,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_OPTIONAL_CONTEXTUAL_REQUEST_SCHEMA_ID,
    }:
        raise SequentialRunChallengeValidationError("request_schema_id is unsupported.")
    integer(
        "computer_allowance",
        payload["computer_allowance"],
        minimum=1,
        maximum=AGENT_RUN_SEQUENTIAL_MAX_COMPUTER_ALLOWANCE,
    )
    integer(
        "delegation_lifetime_seconds",
        payload["delegation_lifetime_seconds"],
        minimum=1,
        maximum=SEQUENTIAL_RUN_MAX_DELEGATION_LIFETIME_SECONDS,
    )
    issued = _time("issued_at", payload["issued_at"])
    expires = _time("expires_at", payload["expires_at"])
    if expires != issued + timedelta(seconds=SEQUENTIAL_RUN_CHALLENGE_LIFETIME_SECONDS):
        raise SequentialRunChallengeValidationError(
            "expires_at must be exactly 300 seconds after issued_at."
        )
    changed = _time("state_changed_at", payload["state_changed_at"])
    if changed < issued:
        raise SequentialRunChallengeValidationError("state_changed_at must not precede issued_at.")
    approved = _optional_time("approved_at", payload["approved_at"])
    consumed = _optional_time("consumed_at", payload["consumed_at"])
    for field_name in ("job_id", "run_id", "delegation_id"):
        optional_uuid(field_name, payload[field_name])
    invalidation = (
        None
        if payload["invalidation_code"] is None
        else _parse_enum(
            "invalidation_code",
            payload["invalidation_code"],
            SequentialRunSupervisedChallengeInvalidationCode,
        )
    )
    _validate_challenge_state_shape(
        payload,
        state=state,
        invalidation=invalidation,
        issued=issued,
        expires=expires,
        changed=changed,
        approved=approved,
        consumed=consumed,
    )
    return freeze(payload)


def new_prepared_sequential_run_challenge(
    prepare_result: SequentialRunPrepareResult,
    *,
    physical_resource_lock_id: str,
) -> SequentialRunSupervisedChallenge:
    """Project one verified transient prepare result into content-free state."""

    _require_exact_type("prepare_result", prepare_result, SequentialRunPrepareResult)
    sha256("physical_resource_lock_id", physical_resource_lock_id)
    plan = prepare_result.plan.payload
    remote = plan["command_origin"] == "remote.channel"
    payload = {
        "schema_id": REMOTE_RUN_CHALLENGE_SCHEMA_ID
        if remote
        else SEQUENTIAL_RUN_SUPERVISED_CHALLENGE_SCHEMA_ID,
        "schema_version": 1,
        **({"remote_channel": plan["remote_channel"]} if remote else {}),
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
    challenge = SequentialRunSupervisedChallenge(payload)
    validate_sequential_run_challenge_prepare_result(
        challenge,
        prepare_result=prepare_result,
    )
    return challenge


def validate_sequential_run_challenge_prepare_result(
    challenge: SequentialRunSupervisedChallenge,
    *,
    prepare_result: SequentialRunPrepareResult,
) -> None:
    """Reconstruct and verify every durable/transient duplicated plan field."""

    exact_challenge = _revalidate_challenge(challenge)
    _require_exact_type("prepare_result", prepare_result, SequentialRunPrepareResult)
    plan = prepare_result.plan.payload
    _validate_packet_plan_correlation(prepare_result.challenge_packet, prepare_result.plan)
    if not sequential_run_plan_commitment_matches(
        prepare_result.plan,
        challenge_token=prepare_result.challenge_packet.challenge_token,
        plan_commitment=prepare_result.plan_commitment,
    ):
        raise SequentialRunChallengeValidationError(
            "prepare result no longer authenticates its plan."
        )
    pairs = [
        (exact_challenge.payload[field_name], plan[field_name])
        for field_name in _PLAN_TO_CHALLENGE_FIELDS
    ]
    if plan["command_origin"] == "remote.channel":
        pairs.append((exact_challenge.payload["remote_channel"], plan["remote_channel"]))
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
            "durable challenge and transient prepare result do not correlate."
        )


def decide_sequential_run_challenge_cli(
    challenge: SequentialRunSupervisedChallenge,
    *,
    prepare_result: SequentialRunPrepareResult,
    decision: SequentialRunApprovalDecision,
    approval_phrase: str | None,
    transitioned_at: str,
) -> SequentialRunSupervisedChallenge:
    """Apply the exact CLI decision ceremony without normalizing its phrase."""

    current = _require_state(challenge, SequentialRunSupervisedChallengeState.PREPARED)
    validate_sequential_run_challenge_prepare_result(
        current,
        prepare_result=prepare_result,
    )
    _require_exact_type("decision", decision, SequentialRunApprovalDecision)
    _validate_decision_prepare_result(decision, prepare_result)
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
        and sequential_run_cli_approval_phrase_matches(
            current.payload["plan_commitment"],
            approval_phrase,
        )
    ):
        return _replace_challenge(
            current,
            state=SequentialRunSupervisedChallengeState.INVALIDATED.value,
            state_changed_at=_format_time(transitioned),
            invalidation_code=(
                SequentialRunSupervisedChallengeInvalidationCode.PRESENTER_DENIED.value
            ),
        )
    return _replace_challenge(
        current,
        state=SequentialRunSupervisedChallengeState.APPROVED.value,
        state_changed_at=_format_time(transitioned),
        approved_at=_format_time(transitioned),
    )


def decide_sequential_run_challenge_verified_web(
    challenge: SequentialRunSupervisedChallenge,
    *,
    prepare_result: SequentialRunPrepareResult,
    decision: SequentialRunApprovalDecisionValue,
    transitioned_at: str,
) -> SequentialRunSupervisedChallenge:
    """Apply a Web decision only after its presenter proof was verified externally.

    This transition deliberately has no presenter-proof, session-key, bearer, or
    request-Origin input. The application layer owns presenter-session and proof
    verification before selecting this domain operation.
    """

    current = _require_state(challenge, SequentialRunSupervisedChallengeState.PREPARED)
    validate_sequential_run_challenge_prepare_result(
        current,
        prepare_result=prepare_result,
    )
    _require_exact_type("decision", decision, SequentialRunApprovalDecisionValue)
    if decision not in {
        SequentialRunApprovalDecisionValue.APPROVE,
        SequentialRunApprovalDecisionValue.DENY,
    }:
        raise SequentialRunChallengeValidationError("decision is unsupported.")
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
    return _replace_challenge(
        current,
        state=SequentialRunSupervisedChallengeState.INVALIDATED.value,
        state_changed_at=_format_time(transitioned),
        invalidation_code=(SequentialRunSupervisedChallengeInvalidationCode.PRESENTER_DENIED.value),
    )


def approve_sequential_run_challenge(
    challenge: SequentialRunSupervisedChallenge,
    *,
    prepare_result: SequentialRunPrepareResult,
    decision: SequentialRunApprovalDecision,
    approval_phrase: str,
    transitioned_at: str,
) -> SequentialRunSupervisedChallenge:
    _require_exact_type("decision", decision, SequentialRunApprovalDecision)
    if decision.decision is not SequentialRunApprovalDecisionValue.APPROVE:
        raise SequentialRunChallengeValidationError("decision must be approve.")
    return decide_sequential_run_challenge_cli(
        challenge,
        prepare_result=prepare_result,
        decision=decision,
        approval_phrase=approval_phrase,
        transitioned_at=transitioned_at,
    )


def approve_sequential_run_challenge_without_effect_delegation(
    challenge: SequentialRunSupervisedChallenge,
    *,
    prepare_result: SequentialRunPrepareResult,
    transitioned_at: str,
) -> SequentialRunSupervisedChallenge:
    """Approve only a Web Run whose every effect still requires one-use approval."""
    return _approve_without_effect_delegation(
        challenge,
        prepare_result=prepare_result,
        transitioned_at=transitioned_at,
        remote=False,
    )


def approve_remote_run_challenge_without_effect_delegation(
    challenge,
    *,
    prepare_result,
    transitioned_at,
):
    """Pure candidate; the original host CAS must prove the paired route's live consent."""
    return _approve_without_effect_delegation(
        challenge,
        prepare_result=prepare_result,
        transitioned_at=transitioned_at,
        remote=True,
    )


def _approve_without_effect_delegation(challenge, *, prepare_result, transitioned_at, remote):
    current = _require_state(challenge, SequentialRunSupervisedChallengeState.PREPARED)
    validate_sequential_run_challenge_prepare_result(
        current,
        prepare_result=prepare_result,
    )
    plan = prepare_result.plan.payload
    require_per_operation_run_plan(plan, remote=remote)
    transitioned = _active_transition_time(current, transitioned_at)
    return _replace_challenge(
        current,
        state=SequentialRunSupervisedChallengeState.APPROVED.value,
        state_changed_at=_format_time(transitioned),
        approved_at=_format_time(transitioned),
    )


def deny_sequential_run_challenge(
    challenge: SequentialRunSupervisedChallenge,
    *,
    prepare_result: SequentialRunPrepareResult,
    decision: SequentialRunApprovalDecision,
    transitioned_at: str,
) -> SequentialRunSupervisedChallenge:
    _require_exact_type("decision", decision, SequentialRunApprovalDecision)
    if decision.decision is not SequentialRunApprovalDecisionValue.DENY:
        raise SequentialRunChallengeValidationError("decision must be deny.")
    return decide_sequential_run_challenge_cli(
        challenge,
        prepare_result=prepare_result,
        decision=decision,
        approval_phrase=None,
        transitioned_at=transitioned_at,
    )


def consume_sequential_run_challenge(
    challenge: SequentialRunSupervisedChallenge,
    *,
    prepare_result: SequentialRunPrepareResult,
    job_id: str,
    run_id: str,
    delegation_id: str,
    transitioned_at: str,
) -> SequentialRunSupervisedChallenge:
    current = _require_state(challenge, SequentialRunSupervisedChallengeState.APPROVED)
    validate_sequential_run_challenge_prepare_result(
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


def expire_sequential_run_challenge(
    challenge: SequentialRunSupervisedChallenge,
    *,
    transitioned_at: str,
) -> SequentialRunSupervisedChallenge:
    current = _require_active_challenge(challenge)
    transitioned = _ordered_transition_time(current, transitioned_at)
    if transitioned < _time("expires_at", current.payload["expires_at"]):
        raise SequentialRunChallengeValidationError("challenge cannot expire before expires_at.")
    return _replace_challenge(
        current,
        state=SequentialRunSupervisedChallengeState.EXPIRED.value,
        state_changed_at=_format_time(transitioned),
        invalidation_code=SequentialRunSupervisedChallengeInvalidationCode.EXPIRED.value,
    )


def invalidate_sequential_run_challenge(
    challenge: SequentialRunSupervisedChallenge,
    *,
    invalidation_code: SequentialRunSupervisedChallengeInvalidationCode,
    transitioned_at: str,
) -> SequentialRunSupervisedChallenge:
    current = _require_active_challenge(challenge)
    code = _parse_enum(
        "invalidation_code",
        invalidation_code,
        SequentialRunSupervisedChallengeInvalidationCode,
    )
    if code is SequentialRunSupervisedChallengeInvalidationCode.EXPIRED:
        raise SequentialRunChallengeValidationError(
            "expired requires the explicit expiry transition."
        )
    if (
        code is SequentialRunSupervisedChallengeInvalidationCode.MEMORY_OWNER_UNAVAILABLE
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


def new_sequential_run_approval_decision_result(
    *,
    challenge_id: str,
    state: SequentialRunApprovalDecisionResultState,
) -> SequentialRunApprovalDecisionResult:
    parsed_state = _parse_enum("state", state, SequentialRunApprovalDecisionResultState)
    return SequentialRunApprovalDecisionResult(
        {
            "schema_id": SEQUENTIAL_RUN_APPROVAL_DECISION_RESULT_SCHEMA_ID,
            "schema_version": 1,
            "challenge_id": challenge_id,
            "state": parsed_state.value,
        }
    )


def validate_sequential_run_approval_decision_result_challenge(
    result: SequentialRunApprovalDecisionResult,
    *,
    challenge: SequentialRunSupervisedChallenge,
) -> None:
    """Correlate one read-backed decision result to its exact durable state."""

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
            is SequentialRunSupervisedChallengeInvalidationCode.PRESENTER_DENIED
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


def parse_sequential_run_supervised_challenge(
    value: Any,
) -> SequentialRunSupervisedChallenge:
    return SequentialRunSupervisedChallenge(value)


def revalidate_sequential_run_supervised_challenge(
    value: Any,
) -> SequentialRunSupervisedChallenge:
    return _revalidate_challenge(value)


def _validate_challenge_state_shape(
    payload: Mapping[str, Any],
    *,
    state: SequentialRunSupervisedChallengeState,
    invalidation: SequentialRunSupervisedChallengeInvalidationCode | None,
    issued: datetime,
    expires: datetime,
    changed: datetime,
    approved: datetime | None,
    consumed: datetime | None,
) -> None:
    ids = (payload["job_id"], payload["run_id"], payload["delegation_id"])
    if state is SequentialRunSupervisedChallengeState.PREPARED:
        if changed != issued or any(
            value is not None for value in (approved, consumed, *ids, invalidation)
        ):
            raise SequentialRunChallengeValidationError(
                "prepared challenge transition fields are invalid."
            )
        return
    if state is SequentialRunSupervisedChallengeState.APPROVED:
        if (
            approved is None
            or approved != changed
            or not issued <= approved < expires
            or any(value is not None for value in (consumed, *ids, invalidation))
        ):
            raise SequentialRunChallengeValidationError(
                "approved challenge transition fields are invalid."
            )
        return
    if state is SequentialRunSupervisedChallengeState.CONSUMED:
        if (
            approved is None
            or consumed is None
            or not issued <= approved <= consumed == changed < expires
            or any(value is None for value in ids)
            or invalidation is not None
        ):
            raise SequentialRunChallengeValidationError(
                "consumed challenge transition fields are invalid."
            )
        return
    if consumed is not None or any(value is not None for value in ids):
        raise SequentialRunChallengeValidationError(
            "terminal unconsumed challenges cannot contain launch ids."
        )
    if approved is not None and not (issued <= approved < expires and approved <= changed):
        raise SequentialRunChallengeValidationError("retained approved_at is incoherent.")
    if state is SequentialRunSupervisedChallengeState.EXPIRED:
        if (
            invalidation is not SequentialRunSupervisedChallengeInvalidationCode.EXPIRED
            or changed < expires
        ):
            raise SequentialRunChallengeValidationError(
                "expired challenge transition fields are invalid."
            )
        return
    if (
        state is not SequentialRunSupervisedChallengeState.INVALIDATED
        or invalidation is None
        or invalidation is SequentialRunSupervisedChallengeInvalidationCode.EXPIRED
        or changed >= expires
    ):
        raise SequentialRunChallengeValidationError(
            "invalidated challenge transition fields are invalid."
        )
    if (
        invalidation is SequentialRunSupervisedChallengeInvalidationCode.MEMORY_OWNER_UNAVAILABLE
        and payload["memory_mode"] != "bound"
    ):
        raise SequentialRunChallengeValidationError(
            "memory_owner_unavailable requires bound Memory mode."
        )


def _replace_challenge(
    challenge: SequentialRunSupervisedChallenge,
    **updates: Any,
) -> SequentialRunSupervisedChallenge:
    payload = dict(challenge.payload)
    payload.update(updates)
    return SequentialRunSupervisedChallenge(payload)


def _require_state(
    challenge: SequentialRunSupervisedChallenge,
    expected: SequentialRunSupervisedChallengeState,
) -> SequentialRunSupervisedChallenge:
    exact = _revalidate_challenge(challenge)
    if exact.state is not expected:
        raise SequentialRunChallengeValidationError(f"challenge must be {expected.value}.")
    return exact


def _require_active_challenge(
    challenge: SequentialRunSupervisedChallenge,
) -> SequentialRunSupervisedChallenge:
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
) -> SequentialRunSupervisedChallenge:
    _require_exact_type("challenge", value, SequentialRunSupervisedChallenge)
    snapshot = SequentialRunSupervisedChallenge(value.payload)
    if snapshot.payload != value.payload:
        raise SequentialRunChallengeValidationError("challenge failed exact revalidation.")
    return value


def _ordered_transition_time(
    challenge: SequentialRunSupervisedChallenge,
    transitioned_at: str,
) -> datetime:
    transitioned = _time("transitioned_at", transitioned_at)
    if transitioned < _time("state_changed_at", challenge.payload["state_changed_at"]):
        raise SequentialRunChallengeValidationError(
            "transitioned_at must not precede state_changed_at."
        )
    return transitioned


def _active_transition_time(
    challenge: SequentialRunSupervisedChallenge,
    transitioned_at: str,
) -> datetime:
    transitioned = _ordered_transition_time(challenge, transitioned_at)
    if transitioned >= _time("expires_at", challenge.payload["expires_at"]):
        raise SequentialRunChallengeValidationError(
            "active challenge transition must precede expires_at."
        )
    return transitioned
