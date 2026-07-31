from __future__ import annotations

import hmac

from branespace.kernel.domain.computer.executions.execution_fact_primitives import (
    _INTENT_FIELDS,
    COMPUTER_EXECUTION_INTENT_FACT_SCHEMA_ID,
    ComputerExecutionFactValidationError,
    ComputerExecutionIntentFact,
    _closed_object,
    _new_intent_fact,
    _require_authority_scope,
    _require_false,
    _require_literal,
    _require_origin,
    _require_plan_commitment,
    _require_sha256,
    _require_timestamp,
    _require_uuid,
    _revalidate_authority,
    _revalidate_binding,
    _revalidate_challenge,
    _revalidate_limits,
    _revalidate_operation,
    _revalidate_policy,
    _timestamp,
)
from branespace.kernel.domain.computer.executions.execution_operations import (
    ComputerExecutionOperationRecord,
)
from branespace.kernel.domain.computer.executions.supervised_challenges import (
    ComputerSupervisedAuthority,
    ComputerSupervisedChallenge,
    computer_execution_http_idempotency_request_digest,
)
from branespace.kernel.domain.computer.executions.supervision_primitives import (
    COMPUTER_EXECUTION_ACTOR_ID,
    COMPUTER_EXECUTION_COMMAND_NAME,
    COMPUTER_EXECUTION_DIRECT_PROFILE_ID,
    COMPUTER_EXECUTION_WARNING_ID,
    ComputerSupervisedChallengeState,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_REQUEST_SCHEMA_ID,
)
from branespace.kernel.domain.computer.resources.execution_bindings import (
    ComputerExecutionBinding,
    computer_execution_binding_digest,
    parse_computer_execution_binding,
)
from branespace.kernel.domain.computer.resources.execution_limits_policies import (
    ComputerExecutionDirectPolicy,
    ComputerExecutionLimits,
    computer_execution_limits_digest,
    computer_execution_policy_digest,
    parse_computer_execution_direct_policy,
    parse_computer_execution_limits,
)
from branespace.kernel.domain.computer.resources.resource_primitives import (
    ComputerResourceBindingValidationError,
)


def build_computer_execution_intent_fact(
    *,
    challenge: ComputerSupervisedChallenge,
    authority: ComputerSupervisedAuthority,
    binding: ComputerExecutionBinding,
    policy: ComputerExecutionDirectPolicy,
    limits: ComputerExecutionLimits,
    http_idempotency_request_digest: str | None,
    recorded_at: str,
) -> ComputerExecutionIntentFact:
    """Build T1's full immutable binding/policy/limits fact.

    The consumed challenge and authority supply the already admitted operation
    identity. No request, displayed plan, token, runtime callable, or provider
    object can be represented by this API.
    """

    exact_challenge = _revalidate_challenge(challenge)
    exact_authority = _revalidate_authority(authority)
    exact_binding = _revalidate_binding(binding)
    exact_policy = _revalidate_policy(policy)
    exact_limits = _revalidate_limits(
        limits,
        platform_family=exact_binding.platform_family,
    )
    _validate_authority_binding_links(
        authority=exact_authority,
        binding=exact_binding,
        policy=exact_policy,
        limits=exact_limits,
    )
    _validate_challenge_authority_binding_links(
        challenge=exact_challenge,
        authority=exact_authority,
        binding=exact_binding,
        policy=exact_policy,
        limits=exact_limits,
    )
    recorded = _require_timestamp("recorded_at", recorded_at)
    if recorded < _timestamp(exact_authority.consumed_at):
        raise ComputerExecutionFactValidationError(
            "intent recorded_at must not precede authority consumption."
        )

    fact = _new_intent_fact(
        schema_id=COMPUTER_EXECUTION_INTENT_FACT_SCHEMA_ID,
        operation_id=exact_authority.operation_id,
        profile_id=exact_binding.profile_id,
        command_name=COMPUTER_EXECUTION_COMMAND_NAME,
        actor_id=exact_authority.actor_id,
        command_origin=exact_authority.command_origin,
        authority_scope=exact_authority.authority_scope,
        challenge_id=exact_authority.challenge_id,
        authority_id=exact_authority.authority_id,
        authority_digest=exact_authority.authority_digest,
        binding=exact_binding,
        policy=exact_policy,
        limits=exact_limits,
        plan_commitment=exact_authority.plan_commitment,
        physical_resource_lock_id=exact_binding.physical_resource_lock_id,
        request_schema_id=COMPUTER_EXECUTE_REQUEST_SCHEMA_ID,
        warning_id=COMPUTER_EXECUTION_WARNING_ID,
        http_idempotency_request_digest=http_idempotency_request_digest,
        request_content_persisted=False,
        response_content_persisted=False,
        recorded_at=recorded_at,
    )
    _validate_intent_fact(fact)
    validate_computer_execution_intent_authority(
        fact,
        challenge=exact_challenge,
        authority=exact_authority,
    )
    return fact


def parse_computer_execution_intent_fact(
    value: object,
    *,
    challenge: ComputerSupervisedChallenge,
    authority: ComputerSupervisedAuthority,
) -> ComputerExecutionIntentFact:
    """Parse a canonical intent with its exact consumed admission records."""

    fact = _parse_computer_execution_intent_fact_structure(value)
    validate_computer_execution_intent_authority(
        fact,
        challenge=challenge,
        authority=authority,
    )
    return fact


def _parse_computer_execution_intent_fact_structure(
    value: object,
) -> ComputerExecutionIntentFact:
    payload = _closed_object(value, _INTENT_FIELDS, "computer execution intent fact")
    try:
        binding = parse_computer_execution_binding(payload["binding"])
        policy = parse_computer_execution_direct_policy(payload["policy"])
        limits = parse_computer_execution_limits(
            payload["limits"],
            platform_family=binding.platform_family,
        )
    except ComputerResourceBindingValidationError as exc:
        raise ComputerExecutionFactValidationError(
            "computer execution intent nested provenance is invalid."
        ) from exc
    fact = _new_intent_fact(
        schema_id=payload["schema_id"],
        operation_id=payload["operation_id"],
        profile_id=payload["profile_id"],
        command_name=payload["command_name"],
        actor_id=payload["actor_id"],
        command_origin=payload["command_origin"],
        authority_scope=payload["authority_scope"],
        challenge_id=payload["challenge_id"],
        authority_id=payload["authority_id"],
        authority_digest=payload["authority_digest"],
        binding=binding,
        policy=policy,
        limits=limits,
        plan_commitment=payload["plan_commitment"],
        physical_resource_lock_id=payload["physical_resource_lock_id"],
        request_schema_id=payload["request_schema_id"],
        warning_id=payload["warning_id"],
        http_idempotency_request_digest=payload["http_idempotency_request_digest"],
        request_content_persisted=payload["request_content_persisted"],
        response_content_persisted=payload["response_content_persisted"],
        recorded_at=payload["recorded_at"],
    )
    _validate_intent_fact(fact)
    return fact


def revalidate_computer_execution_intent_fact(
    value: object,
    *,
    challenge: ComputerSupervisedChallenge,
    authority: ComputerSupervisedAuthority,
) -> ComputerExecutionIntentFact:
    if type(value) is not ComputerExecutionIntentFact:
        raise ComputerExecutionFactValidationError(
            "intent fact must be an exact ComputerExecutionIntentFact."
        )
    parsed = parse_computer_execution_intent_fact(
        value.payload,
        challenge=challenge,
        authority=authority,
    )
    if parsed != value:
        raise ComputerExecutionFactValidationError("computer execution intent fact is invalid.")
    return value


def _revalidate_intent_fact_structure(value: object) -> ComputerExecutionIntentFact:
    if type(value) is not ComputerExecutionIntentFact:
        raise ComputerExecutionFactValidationError(
            "intent fact must be an exact ComputerExecutionIntentFact."
        )
    parsed = _parse_computer_execution_intent_fact_structure(value.payload)
    if parsed != value:
        raise ComputerExecutionFactValidationError("computer execution intent fact is invalid.")
    return value


def validate_computer_execution_intent_authority(
    fact: ComputerExecutionIntentFact,
    *,
    challenge: ComputerSupervisedChallenge,
    authority: ComputerSupervisedAuthority,
) -> None:
    """Cross-check an intent against its consumed challenge and authority."""

    exact_fact = _revalidate_intent_fact_structure(fact)
    exact_challenge = _revalidate_challenge(challenge)
    exact_authority = _revalidate_authority(authority)
    comparisons = (
        (exact_fact.operation_id, exact_authority.operation_id),
        (exact_fact.actor_id, exact_authority.actor_id),
        (exact_fact.command_origin, exact_authority.command_origin),
        (exact_fact.authority_scope, exact_authority.authority_scope),
        (exact_fact.challenge_id, exact_authority.challenge_id),
        (exact_fact.authority_id, exact_authority.authority_id),
        (exact_fact.authority_digest, exact_authority.authority_digest),
        (exact_fact.binding.digest, exact_authority.binding_digest),
        (exact_fact.policy.digest, exact_authority.policy_digest),
        (exact_fact.limits.digest, exact_authority.limits_digest),
        (exact_fact.plan_commitment, exact_authority.plan_commitment),
        (exact_fact.binding.host_generation_id, exact_authority.host_generation_id),
    )
    if any(left != right for left, right in comparisons):
        raise ComputerExecutionFactValidationError(
            "computer execution intent does not match its supervised authority."
        )
    _validate_authority_binding_links(
        authority=exact_authority,
        binding=exact_fact.binding,
        policy=exact_fact.policy,
        limits=exact_fact.limits,
    )
    _validate_challenge_authority_binding_links(
        challenge=exact_challenge,
        authority=exact_authority,
        binding=exact_fact.binding,
        policy=exact_fact.policy,
        limits=exact_fact.limits,
    )
    challenge_comparisons = (
        (exact_fact.operation_id, exact_challenge.operation_id),
        (exact_fact.actor_id, exact_challenge.actor_id),
        (exact_fact.command_name, exact_challenge.command_name),
        (exact_fact.command_origin, exact_challenge.command_origin),
        (exact_fact.authority_scope, exact_challenge.authority_scope),
        (exact_fact.challenge_id, exact_challenge.challenge_id),
        (exact_fact.authority_id, exact_challenge.authority_id),
        (exact_fact.binding.digest, exact_challenge.binding_digest),
        (exact_fact.policy.digest, exact_challenge.policy_digest),
        (exact_fact.limits.digest, exact_challenge.limits_digest),
        (exact_fact.plan_commitment, exact_challenge.plan_commitment),
        (
            exact_fact.physical_resource_lock_id,
            exact_challenge.physical_resource_lock_id,
        ),
        (exact_fact.request_schema_id, exact_challenge.request_schema_id),
        (exact_fact.warning_id, exact_challenge.warning_id),
    )
    if any(left != right for left, right in challenge_comparisons):
        raise ComputerExecutionFactValidationError(
            "computer execution intent does not match its consumed challenge."
        )
    if _timestamp(exact_fact.recorded_at) < _timestamp(exact_authority.consumed_at):
        raise ComputerExecutionFactValidationError(
            "computer execution intent precedes its authority consumption."
        )


def validate_computer_execution_intent_operation(
    fact: ComputerExecutionIntentFact,
    *,
    operation: ComputerExecutionOperationRecord,
    intent_event_id: str,
) -> None:
    """Cross-check the metadata projection against its canonical intent fact."""

    exact_fact = _revalidate_intent_fact_structure(fact)
    exact_operation = _revalidate_operation(operation)
    _require_uuid("intent_event_id", intent_event_id)
    comparisons = (
        (exact_fact.operation_id, exact_operation.operation_id),
        (exact_fact.profile_id, exact_operation.profile_id),
        (exact_fact.command_name, exact_operation.command_name),
        (exact_fact.actor_id, exact_operation.actor_id),
        (exact_fact.command_origin, exact_operation.command_origin),
        (exact_fact.authority_scope, exact_operation.authority_scope),
        (exact_fact.challenge_id, exact_operation.challenge_id),
        (exact_fact.authority_id, exact_operation.authority_id),
        (exact_fact.authority_digest, exact_operation.authority_digest),
        (exact_fact.binding.digest, exact_operation.binding_digest),
        (exact_fact.policy.digest, exact_operation.policy_digest),
        (exact_fact.limits.digest, exact_operation.limits_digest),
        (exact_fact.plan_commitment, exact_operation.plan_commitment),
        (exact_fact.physical_resource_lock_id, exact_operation.physical_resource_lock_id),
        (exact_fact.request_schema_id, exact_operation.request_schema_id),
        (exact_fact.warning_id, exact_operation.warning_id),
        (
            exact_fact.http_idempotency_request_digest,
            exact_operation.http_idempotency_request_digest,
        ),
        (exact_fact.recorded_at, exact_operation.created_at),
        (intent_event_id, exact_operation.intent_event_id),
    )
    if any(left != right for left, right in comparisons):
        raise ComputerExecutionFactValidationError(
            "computer execution operation does not match its canonical intent fact."
        )


def _validate_intent_fact(fact: ComputerExecutionIntentFact) -> None:
    _require_literal("schema_id", fact.schema_id, COMPUTER_EXECUTION_INTENT_FACT_SCHEMA_ID)
    _require_uuid("operation_id", fact.operation_id)
    _require_literal("profile_id", fact.profile_id, COMPUTER_EXECUTION_DIRECT_PROFILE_ID)
    _require_literal("command_name", fact.command_name, COMPUTER_EXECUTION_COMMAND_NAME)
    _require_literal("actor_id", fact.actor_id, COMPUTER_EXECUTION_ACTOR_ID)
    _require_origin(fact.command_origin)
    _require_authority_scope(fact.authority_scope)
    _require_uuid("challenge_id", fact.challenge_id)
    _require_uuid("authority_id", fact.authority_id)
    _require_sha256("authority_digest", fact.authority_digest)
    exact_binding = _revalidate_binding(fact.binding)
    exact_policy = _revalidate_policy(fact.policy)
    exact_limits = _revalidate_limits(
        fact.limits,
        platform_family=exact_binding.platform_family,
    )
    _require_plan_commitment(fact.plan_commitment)
    _require_sha256("physical_resource_lock_id", fact.physical_resource_lock_id)
    _require_literal(
        "request_schema_id",
        fact.request_schema_id,
        COMPUTER_EXECUTE_REQUEST_SCHEMA_ID,
    )
    _require_literal("warning_id", fact.warning_id, COMPUTER_EXECUTION_WARNING_ID)
    _require_false("request_content_persisted", fact.request_content_persisted)
    _require_false("response_content_persisted", fact.response_content_persisted)
    _require_timestamp("recorded_at", fact.recorded_at)

    binding_digest = computer_execution_binding_digest(exact_binding)
    policy_digest = computer_execution_policy_digest(exact_policy)
    limits_digest = computer_execution_limits_digest(exact_limits)
    comparisons = (
        (fact.profile_id, exact_binding.profile_id),
        (fact.actor_id, exact_policy.actor_id),
        (fact.command_origin in exact_policy.allowed_origins, True),
        (fact.physical_resource_lock_id, exact_binding.physical_resource_lock_id),
        (binding_digest, exact_binding.binding_digest),
        (policy_digest, exact_binding.policy_digest),
        (policy_digest, exact_policy.digest),
        (limits_digest, exact_binding.limits_digest),
        (limits_digest, exact_policy.limits_digest),
        (limits_digest, exact_limits.digest),
    )
    if any(left != right for left, right in comparisons):
        raise ComputerExecutionFactValidationError(
            "computer execution intent nested provenance is inconsistent."
        )

    if fact.command_origin == "local.cli":
        if fact.http_idempotency_request_digest is not None:
            raise ComputerExecutionFactValidationError(
                "CLI intent cannot carry an HTTP idempotency request digest."
            )
    else:
        digest = _require_sha256(
            "http_idempotency_request_digest",
            fact.http_idempotency_request_digest,
        )
        expected = computer_execution_http_idempotency_request_digest(
            binding_digest=binding_digest,
            challenge_id=fact.challenge_id,
            plan_commitment=fact.plan_commitment,
            request_schema_id=fact.request_schema_id,
            authority_scope=fact.authority_scope,
        )
        if not hmac.compare_digest(digest, expected):
            raise ComputerExecutionFactValidationError(
                "HTTP intent idempotency request digest is inconsistent."
            )


def _validate_authority_binding_links(
    *,
    authority: ComputerSupervisedAuthority,
    binding: ComputerExecutionBinding,
    policy: ComputerExecutionDirectPolicy,
    limits: ComputerExecutionLimits,
) -> None:
    comparisons = (
        (authority.binding_digest, binding.digest),
        (authority.policy_digest, policy.digest),
        (authority.limits_digest, limits.digest),
        (binding.policy_digest, policy.digest),
        (binding.limits_digest, limits.digest),
        (policy.limits_digest, limits.digest),
        (binding.host_generation_id, authority.host_generation_id),
        (binding.profile_id, COMPUTER_EXECUTION_DIRECT_PROFILE_ID),
        (policy.profile_id, COMPUTER_EXECUTION_DIRECT_PROFILE_ID),
        (policy.actor_id, authority.actor_id),
        (policy.presenter_id, authority.presenter_id),
        (policy.approval_method, authority.approval_method),
        (authority.command_origin in policy.allowed_origins, True),
    )
    if any(left != right for left, right in comparisons):
        raise ComputerExecutionFactValidationError(
            "supervised authority does not match the sealed binding, policy, and limits."
        )


def _validate_challenge_authority_binding_links(
    *,
    challenge: ComputerSupervisedChallenge,
    authority: ComputerSupervisedAuthority,
    binding: ComputerExecutionBinding,
    policy: ComputerExecutionDirectPolicy,
    limits: ComputerExecutionLimits,
) -> None:
    if challenge.state is not ComputerSupervisedChallengeState.CONSUMED:
        raise ComputerExecutionFactValidationError(
            "intent facts require an exact consumed challenge."
        )
    comparisons = (
        (challenge.challenge_id, authority.challenge_id),
        (challenge.operation_id, authority.operation_id),
        (challenge.authority_id, authority.authority_id),
        (challenge.actor_id, authority.actor_id),
        (challenge.command_origin, authority.command_origin),
        (challenge.authority_scope, authority.authority_scope),
        (challenge.presenter_id, authority.presenter_id),
        (challenge.approval_method, authority.approval_method),
        (challenge.host_generation_id, authority.host_generation_id),
        (challenge.host_generation_id, binding.host_generation_id),
        (challenge.resource_reference, binding.resource_reference),
        (challenge.physical_resource_lock_id, binding.physical_resource_lock_id),
        (challenge.binding_digest, binding.digest),
        (challenge.policy_digest, policy.digest),
        (challenge.limits_digest, limits.digest),
        (challenge.plan_commitment, authority.plan_commitment),
        (challenge.request_schema_id, COMPUTER_EXECUTE_REQUEST_SCHEMA_ID),
        (challenge.warning_id, COMPUTER_EXECUTION_WARNING_ID),
        (challenge.approved_at, authority.approved_at),
        (challenge.consumed_at, authority.consumed_at),
        (challenge.expires_at, authority.expires_at),
    )
    if any(left != right for left, right in comparisons):
        raise ComputerExecutionFactValidationError(
            "consumed challenge, authority, binding, policy, and limits do not match."
        )
