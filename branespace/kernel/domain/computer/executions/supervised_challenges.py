from __future__ import annotations

import hashlib
import hmac
from dataclasses import (
    dataclass,
    replace,
)
from datetime import (
    datetime,
    timedelta,
)
from typing import Any

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.capabilities.contract_primitives import (
    CANONICAL_JSON_PROTOCOL,
)
from branespace.kernel.domain.computer.executions.supervision_plans import (
    ComputerExecutionChallengeToken,
    ComputerExecutionPlan,
    computer_execution_plan_commitment,
    computer_execution_plan_fingerprint,
)
from branespace.kernel.domain.computer.executions.supervision_primitives import (
    COMPUTER_EXECUTION_ACTOR_ID,
    COMPUTER_EXECUTION_APPROVAL_METHOD,
    COMPUTER_EXECUTION_CHALLENGE_LIFETIME_SECONDS,
    COMPUTER_EXECUTION_COMMAND_NAME,
    COMPUTER_EXECUTION_DIRECT_PROFILE_ID,
    COMPUTER_EXECUTION_HTTP_REQUEST_DIGEST_PROTOCOL,
    COMPUTER_EXECUTION_PRESENTER_ID,
    COMPUTER_EXECUTION_WARNING_ID,
    COMPUTER_SUPERVISED_AUTHORITY_DIGEST_PROTOCOL,
    COMPUTER_SUPERVISED_AUTHORITY_SCHEMA_ID,
    COMPUTER_SUPERVISED_CHALLENGE_SCHEMA_ID,
    ComputerExecutionSupervisionValidationError,
    ComputerSupervisedChallengeInvalidationCode,
    ComputerSupervisedChallengeState,
    _parse_enum,
    _require_authority_scope,
    _require_enum,
    _require_exact_object,
    _require_exact_type,
    _require_fingerprint,
    _require_literal,
    _require_optional_timestamp,
    _require_optional_uuid,
    _require_origin,
    _require_plan_commitment,
    _require_sha256,
    _require_timestamp,
    _require_uuid,
    _timestamp_value,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_REQUEST_SCHEMA_ID,
)


@dataclass(frozen=True, slots=True, repr=False)
class ComputerSupervisedChallenge:
    schema_id: str
    challenge_id: str
    profile_id: str
    state: ComputerSupervisedChallengeState
    actor_id: str
    command_name: str
    command_origin: str
    authority_scope: str
    presenter_id: str
    approval_method: str
    host_generation_id: str
    resource_reference: str
    physical_resource_lock_id: str
    binding_digest: str
    policy_digest: str
    limits_digest: str
    plan_commitment: str
    fingerprint: str
    request_schema_id: str
    warning_id: str
    issued_at: str
    expires_at: str
    state_changed_at: str
    approved_at: str | None
    consumed_at: str | None
    authority_id: str | None
    operation_id: str | None
    invalidation_code: ComputerSupervisedChallengeInvalidationCode | None

    def __post_init__(self) -> None:
        _require_literal("schema_id", self.schema_id, COMPUTER_SUPERVISED_CHALLENGE_SCHEMA_ID)
        _require_uuid("challenge_id", self.challenge_id)
        _require_literal("profile_id", self.profile_id, COMPUTER_EXECUTION_DIRECT_PROFILE_ID)
        _require_enum("state", self.state, ComputerSupervisedChallengeState)
        _require_literal("actor_id", self.actor_id, COMPUTER_EXECUTION_ACTOR_ID)
        _require_literal("command_name", self.command_name, COMPUTER_EXECUTION_COMMAND_NAME)
        _require_origin(self.command_origin)
        _require_authority_scope(self.authority_scope)
        _require_literal("presenter_id", self.presenter_id, COMPUTER_EXECUTION_PRESENTER_ID)
        _require_literal(
            "approval_method", self.approval_method, COMPUTER_EXECUTION_APPROVAL_METHOD
        )
        _require_uuid("host_generation_id", self.host_generation_id)
        _require_uuid("resource_reference", self.resource_reference)
        for field_name in (
            "physical_resource_lock_id",
            "binding_digest",
            "policy_digest",
            "limits_digest",
        ):
            _require_sha256(field_name, getattr(self, field_name))
        _require_plan_commitment(self.plan_commitment)
        _require_fingerprint(self.fingerprint)
        if self.fingerprint != computer_execution_plan_fingerprint(self.plan_commitment):
            raise ComputerExecutionSupervisionValidationError(
                "challenge fingerprint does not match its plan commitment."
            )
        _require_literal(
            "request_schema_id", self.request_schema_id, COMPUTER_EXECUTE_REQUEST_SCHEMA_ID
        )
        _require_literal("warning_id", self.warning_id, COMPUTER_EXECUTION_WARNING_ID)

        issued = _require_timestamp("issued_at", self.issued_at)
        expires = _require_timestamp("expires_at", self.expires_at)
        changed = _require_timestamp("state_changed_at", self.state_changed_at)
        if expires != issued + timedelta(seconds=COMPUTER_EXECUTION_CHALLENGE_LIFETIME_SECONDS):
            raise ComputerExecutionSupervisionValidationError(
                "expires_at must be exactly 300 seconds after issued_at."
            )
        if changed < issued:
            raise ComputerExecutionSupervisionValidationError(
                "state_changed_at must not precede issued_at."
            )
        approved = _require_optional_timestamp("approved_at", self.approved_at)
        consumed = _require_optional_timestamp("consumed_at", self.consumed_at)
        _require_optional_uuid("authority_id", self.authority_id)
        _require_optional_uuid("operation_id", self.operation_id)
        if self.invalidation_code is not None:
            _require_enum(
                "invalidation_code",
                self.invalidation_code,
                ComputerSupervisedChallengeInvalidationCode,
            )
        _validate_challenge_state_shape(
            self,
            issued=issued,
            expires=expires,
            changed=changed,
            approved=approved,
            consumed=consumed,
        )

    def to_payload(self) -> dict[str, Any]:
        return {
            "schema_id": self.schema_id,
            "challenge_id": self.challenge_id,
            "profile_id": self.profile_id,
            "state": self.state.value,
            "actor_id": self.actor_id,
            "command_name": self.command_name,
            "command_origin": self.command_origin,
            "authority_scope": self.authority_scope,
            "presenter_id": self.presenter_id,
            "approval_method": self.approval_method,
            "host_generation_id": self.host_generation_id,
            "resource_reference": self.resource_reference,
            "physical_resource_lock_id": self.physical_resource_lock_id,
            "binding_digest": self.binding_digest,
            "policy_digest": self.policy_digest,
            "limits_digest": self.limits_digest,
            "plan_commitment": self.plan_commitment,
            "fingerprint": self.fingerprint,
            "request_schema_id": self.request_schema_id,
            "warning_id": self.warning_id,
            "issued_at": self.issued_at,
            "expires_at": self.expires_at,
            "state_changed_at": self.state_changed_at,
            "approved_at": self.approved_at,
            "consumed_at": self.consumed_at,
            "authority_id": self.authority_id,
            "operation_id": self.operation_id,
            "invalidation_code": (
                None if self.invalidation_code is None else self.invalidation_code.value
            ),
        }


def create_prepared_computer_supervised_challenge(
    *,
    plan: ComputerExecutionPlan,
    physical_resource_lock_id: str,
    token: ComputerExecutionChallengeToken,
) -> ComputerSupervisedChallenge:
    _require_exact_type("plan", plan, ComputerExecutionPlan)
    _require_sha256("physical_resource_lock_id", physical_resource_lock_id)
    _require_exact_type("token", token, ComputerExecutionChallengeToken)
    plan_commitment = computer_execution_plan_commitment(plan, token)
    return ComputerSupervisedChallenge(
        schema_id=COMPUTER_SUPERVISED_CHALLENGE_SCHEMA_ID,
        challenge_id=plan.challenge_id,
        profile_id=plan.profile_id,
        state=ComputerSupervisedChallengeState.PREPARED,
        actor_id=plan.actor_id,
        command_name=plan.command_name,
        command_origin=plan.command_origin,
        authority_scope=plan.authority_scope,
        presenter_id=plan.presenter_id,
        approval_method=plan.approval_method,
        host_generation_id=plan.host_generation_id,
        resource_reference=plan.resource_reference,
        physical_resource_lock_id=physical_resource_lock_id,
        binding_digest=plan.binding_digest,
        policy_digest=plan.policy_digest,
        limits_digest=plan.limits_digest,
        plan_commitment=plan_commitment,
        fingerprint=computer_execution_plan_fingerprint(plan_commitment),
        request_schema_id=plan.request_schema_id,
        warning_id=plan.warning_id,
        issued_at=plan.issued_at,
        expires_at=plan.expires_at,
        state_changed_at=plan.issued_at,
        approved_at=None,
        consumed_at=None,
        authority_id=None,
        operation_id=None,
        invalidation_code=None,
    )


def approve_computer_supervised_challenge(
    challenge: ComputerSupervisedChallenge,
    *,
    transitioned_at: str,
) -> ComputerSupervisedChallenge:
    _require_challenge_state(challenge, ComputerSupervisedChallengeState.PREPARED)
    transitioned = _require_transition_timestamp(challenge, transitioned_at)
    if transitioned >= _timestamp_value(challenge.expires_at):
        raise ComputerExecutionSupervisionValidationError(
            "an expired challenge cannot be approved."
        )
    return replace(
        challenge,
        state=ComputerSupervisedChallengeState.APPROVED,
        state_changed_at=transitioned_at,
        approved_at=transitioned_at,
    )


def consume_computer_supervised_challenge(
    challenge: ComputerSupervisedChallenge,
    *,
    transitioned_at: str,
    authority_id: str,
    operation_id: str,
) -> ComputerSupervisedChallenge:
    _require_challenge_state(challenge, ComputerSupervisedChallengeState.APPROVED)
    transitioned = _require_transition_timestamp(challenge, transitioned_at)
    if transitioned >= _timestamp_value(challenge.expires_at):
        raise ComputerExecutionSupervisionValidationError(
            "an expired challenge cannot be consumed."
        )
    _require_uuid("authority_id", authority_id)
    _require_uuid("operation_id", operation_id)
    return replace(
        challenge,
        state=ComputerSupervisedChallengeState.CONSUMED,
        state_changed_at=transitioned_at,
        consumed_at=transitioned_at,
        authority_id=authority_id,
        operation_id=operation_id,
    )


def expire_computer_supervised_challenge(
    challenge: ComputerSupervisedChallenge,
    *,
    transitioned_at: str,
) -> ComputerSupervisedChallenge:
    _require_active_challenge(challenge)
    transitioned = _require_transition_timestamp(challenge, transitioned_at)
    if transitioned < _timestamp_value(challenge.expires_at):
        raise ComputerExecutionSupervisionValidationError(
            "a challenge cannot expire before expires_at."
        )
    return replace(
        challenge,
        state=ComputerSupervisedChallengeState.EXPIRED,
        state_changed_at=transitioned_at,
        consumed_at=None,
        authority_id=None,
        operation_id=None,
        invalidation_code=ComputerSupervisedChallengeInvalidationCode.EXPIRED,
    )


def invalidate_computer_supervised_challenge(
    challenge: ComputerSupervisedChallenge,
    *,
    transitioned_at: str,
    invalidation_code: ComputerSupervisedChallengeInvalidationCode,
) -> ComputerSupervisedChallenge:
    _require_active_challenge(challenge)
    transitioned = _require_transition_timestamp(challenge, transitioned_at)
    _require_enum(
        "invalidation_code",
        invalidation_code,
        ComputerSupervisedChallengeInvalidationCode,
    )
    if invalidation_code is ComputerSupervisedChallengeInvalidationCode.EXPIRED:
        raise ComputerExecutionSupervisionValidationError(
            "expired is not an invalidated-state reason."
        )
    prepared_codes = {
        ComputerSupervisedChallengeInvalidationCode.PRESENTER_DENIED,
        ComputerSupervisedChallengeInvalidationCode.REPLACED,
    }
    approved_codes = {
        ComputerSupervisedChallengeInvalidationCode.GENERATION_CHANGED,
        ComputerSupervisedChallengeInvalidationCode.BINDING_CHANGED,
        ComputerSupervisedChallengeInvalidationCode.POLICY_CHANGED,
        ComputerSupervisedChallengeInvalidationCode.LIMITS_CHANGED,
    }
    expected_codes = (
        prepared_codes
        if challenge.state is ComputerSupervisedChallengeState.PREPARED
        else approved_codes
    )
    if invalidation_code not in expected_codes:
        raise ComputerExecutionSupervisionValidationError(
            "invalidation_code is not legal from the challenge state."
        )
    if transitioned >= _timestamp_value(challenge.expires_at):
        raise ComputerExecutionSupervisionValidationError(
            "an expired challenge must transition to expired."
        )
    return replace(
        challenge,
        state=ComputerSupervisedChallengeState.INVALIDATED,
        state_changed_at=transitioned_at,
        consumed_at=None,
        authority_id=None,
        operation_id=None,
        invalidation_code=invalidation_code,
    )


@dataclass(frozen=True, slots=True, repr=False)
class ComputerSupervisedAuthority:
    schema_id: str
    authority_id: str
    authority_form: str
    actor_id: str
    command_origin: str
    authority_scope: str
    presenter_id: str
    approval_method: str
    challenge_id: str
    operation_id: str
    host_generation_id: str
    binding_digest: str
    policy_digest: str
    limits_digest: str
    plan_commitment: str
    approved_at: str
    consumed_at: str
    expires_at: str
    authority_digest: str

    def __post_init__(self) -> None:
        _require_literal("schema_id", self.schema_id, COMPUTER_SUPERVISED_AUTHORITY_SCHEMA_ID)
        _require_uuid("authority_id", self.authority_id)
        _require_literal("authority_form", self.authority_form, "supervised")
        _require_literal("actor_id", self.actor_id, COMPUTER_EXECUTION_ACTOR_ID)
        _require_origin(self.command_origin)
        _require_authority_scope(self.authority_scope)
        _require_literal("presenter_id", self.presenter_id, COMPUTER_EXECUTION_PRESENTER_ID)
        _require_literal(
            "approval_method", self.approval_method, COMPUTER_EXECUTION_APPROVAL_METHOD
        )
        for field_name in ("challenge_id", "operation_id", "host_generation_id"):
            _require_uuid(field_name, getattr(self, field_name))
        for field_name in ("binding_digest", "policy_digest", "limits_digest"):
            _require_sha256(field_name, getattr(self, field_name))
        _require_plan_commitment(self.plan_commitment)
        approved = _require_timestamp("approved_at", self.approved_at)
        consumed = _require_timestamp("consumed_at", self.consumed_at)
        expires = _require_timestamp("expires_at", self.expires_at)
        if not approved <= consumed < expires:
            raise ComputerExecutionSupervisionValidationError(
                "authority approval, consumption, and expiry timestamps are incoherent."
            )
        _require_sha256("authority_digest", self.authority_digest)
        if not hmac.compare_digest(
            self.authority_digest,
            _computer_supervised_authority_digest_from_payload(self.to_payload()),
        ):
            raise ComputerExecutionSupervisionValidationError(
                "authority_digest does not match the authority record."
            )

    def to_payload(self) -> dict[str, Any]:
        return {
            "schema_id": self.schema_id,
            "authority_id": self.authority_id,
            "authority_form": self.authority_form,
            "actor_id": self.actor_id,
            "command_origin": self.command_origin,
            "authority_scope": self.authority_scope,
            "presenter_id": self.presenter_id,
            "approval_method": self.approval_method,
            "challenge_id": self.challenge_id,
            "operation_id": self.operation_id,
            "host_generation_id": self.host_generation_id,
            "binding_digest": self.binding_digest,
            "policy_digest": self.policy_digest,
            "limits_digest": self.limits_digest,
            "plan_commitment": self.plan_commitment,
            "approved_at": self.approved_at,
            "consumed_at": self.consumed_at,
            "expires_at": self.expires_at,
            "authority_digest": self.authority_digest,
        }

    @property
    def digest(self) -> str:
        return computer_supervised_authority_digest(self)


def seal_computer_supervised_authority(
    challenge: ComputerSupervisedChallenge,
) -> ComputerSupervisedAuthority:
    _require_challenge_state(challenge, ComputerSupervisedChallengeState.CONSUMED)
    assert challenge.authority_id is not None
    assert challenge.operation_id is not None
    assert challenge.approved_at is not None
    assert challenge.consumed_at is not None
    payload = {
        "schema_id": COMPUTER_SUPERVISED_AUTHORITY_SCHEMA_ID,
        "authority_id": challenge.authority_id,
        "authority_form": "supervised",
        "actor_id": challenge.actor_id,
        "command_origin": challenge.command_origin,
        "authority_scope": challenge.authority_scope,
        "presenter_id": challenge.presenter_id,
        "approval_method": challenge.approval_method,
        "challenge_id": challenge.challenge_id,
        "operation_id": challenge.operation_id,
        "host_generation_id": challenge.host_generation_id,
        "binding_digest": challenge.binding_digest,
        "policy_digest": challenge.policy_digest,
        "limits_digest": challenge.limits_digest,
        "plan_commitment": challenge.plan_commitment,
        "approved_at": challenge.approved_at,
        "consumed_at": challenge.consumed_at,
        "expires_at": challenge.expires_at,
    }
    return ComputerSupervisedAuthority(
        **payload,
        authority_digest=_computer_supervised_authority_digest_from_payload(payload),
    )


def computer_supervised_authority_digest(authority: ComputerSupervisedAuthority) -> str:
    _require_exact_type("authority", authority, ComputerSupervisedAuthority)
    return _computer_supervised_authority_digest_from_payload(authority.to_payload())


def computer_execution_http_idempotency_request_digest(
    *,
    binding_digest: str,
    challenge_id: str,
    plan_commitment: str,
    request_schema_id: str,
    authority_scope: str,
) -> str:
    _require_sha256("binding_digest", binding_digest)
    _require_uuid("challenge_id", challenge_id)
    _require_plan_commitment(plan_commitment)
    _require_literal("request_schema_id", request_schema_id, COMPUTER_EXECUTE_REQUEST_SCHEMA_ID)
    _require_authority_scope(authority_scope)
    envelope = {
        "canonical_json_protocol": CANONICAL_JSON_PROTOCOL,
        "digest_protocol": COMPUTER_EXECUTION_HTTP_REQUEST_DIGEST_PROTOCOL,
        "request": {
            "binding_digest": binding_digest,
            "challenge_id": challenge_id,
            "plan_commitment": plan_commitment,
            "request_schema_id": request_schema_id,
        },
        "scope": {
            "authority_scope": authority_scope,
            "command_name": COMPUTER_EXECUTION_COMMAND_NAME,
            "command_origin": "local.http",
            "profile_id": COMPUTER_EXECUTION_DIRECT_PROFILE_ID,
        },
    }
    return "sha256:" + hashlib.sha256(canonical_json_bytes(envelope)).hexdigest()


def parse_computer_supervised_challenge(value: object) -> ComputerSupervisedChallenge:
    fields = {
        "schema_id",
        "challenge_id",
        "profile_id",
        "state",
        "actor_id",
        "command_name",
        "command_origin",
        "authority_scope",
        "presenter_id",
        "approval_method",
        "host_generation_id",
        "resource_reference",
        "physical_resource_lock_id",
        "binding_digest",
        "policy_digest",
        "limits_digest",
        "plan_commitment",
        "fingerprint",
        "request_schema_id",
        "warning_id",
        "issued_at",
        "expires_at",
        "state_changed_at",
        "approved_at",
        "consumed_at",
        "authority_id",
        "operation_id",
        "invalidation_code",
    }
    payload = _require_exact_object(value, fields, "supervised challenge")
    invalidation_code = payload["invalidation_code"]
    return ComputerSupervisedChallenge(
        **{key: payload[key] for key in fields if key not in {"state", "invalidation_code"}},
        state=_parse_enum("state", payload["state"], ComputerSupervisedChallengeState),
        invalidation_code=(
            None
            if invalidation_code is None
            else _parse_enum(
                "invalidation_code",
                invalidation_code,
                ComputerSupervisedChallengeInvalidationCode,
            )
        ),
    )


def revalidate_computer_supervised_challenge(
    value: object,
) -> ComputerSupervisedChallenge:
    _require_exact_type("challenge", value, ComputerSupervisedChallenge)
    snapshot = parse_computer_supervised_challenge(value.to_payload())
    if snapshot != value:
        raise ComputerExecutionSupervisionValidationError(
            "supervised challenge failed exact revalidation."
        )
    return value


def parse_computer_supervised_authority(value: object) -> ComputerSupervisedAuthority:
    fields = {
        "schema_id",
        "authority_id",
        "authority_form",
        "actor_id",
        "command_origin",
        "authority_scope",
        "presenter_id",
        "approval_method",
        "challenge_id",
        "operation_id",
        "host_generation_id",
        "binding_digest",
        "policy_digest",
        "limits_digest",
        "plan_commitment",
        "approved_at",
        "consumed_at",
        "expires_at",
        "authority_digest",
    }
    payload = _require_exact_object(value, fields, "supervised authority")
    return ComputerSupervisedAuthority(**payload)


def revalidate_computer_supervised_authority(
    value: object,
) -> ComputerSupervisedAuthority:
    _require_exact_type("authority", value, ComputerSupervisedAuthority)
    snapshot = parse_computer_supervised_authority(value.to_payload())
    if snapshot != value:
        raise ComputerExecutionSupervisionValidationError(
            "supervised authority failed exact revalidation."
        )
    return value


def _validate_challenge_state_shape(
    challenge: ComputerSupervisedChallenge,
    *,
    issued: datetime,
    expires: datetime,
    changed: datetime,
    approved: datetime | None,
    consumed: datetime | None,
) -> None:
    state = challenge.state
    invalidation_code = challenge.invalidation_code
    authority_id = challenge.authority_id
    operation_id = challenge.operation_id

    if state is ComputerSupervisedChallengeState.PREPARED:
        if changed != issued or any(
            value is not None
            for value in (approved, consumed, authority_id, operation_id, invalidation_code)
        ):
            raise ComputerExecutionSupervisionValidationError(
                "prepared challenge transition fields are invalid."
            )
        return

    if state is ComputerSupervisedChallengeState.APPROVED:
        if (
            approved is None
            or approved != changed
            or approved >= expires
            or any(
                value is not None
                for value in (consumed, authority_id, operation_id, invalidation_code)
            )
        ):
            raise ComputerExecutionSupervisionValidationError(
                "approved challenge transition fields are invalid."
            )
        return

    if state is ComputerSupervisedChallengeState.CONSUMED:
        if (
            approved is None
            or consumed is None
            or not approved <= consumed == changed < expires
            or authority_id is None
            or operation_id is None
            or invalidation_code is not None
        ):
            raise ComputerExecutionSupervisionValidationError(
                "consumed challenge transition fields are invalid."
            )
        return

    if consumed is not None or authority_id is not None or operation_id is not None:
        raise ComputerExecutionSupervisionValidationError(
            "expired or invalidated challenges cannot carry consumption fields."
        )
    if approved is not None and not (issued <= approved < expires and approved <= changed):
        raise ComputerExecutionSupervisionValidationError("retained approved_at is incoherent.")
    if state is ComputerSupervisedChallengeState.EXPIRED:
        if (
            invalidation_code is not ComputerSupervisedChallengeInvalidationCode.EXPIRED
            or changed < expires
        ):
            raise ComputerExecutionSupervisionValidationError(
                "expired challenge fields are invalid."
            )
        return
    if (
        state is not ComputerSupervisedChallengeState.INVALIDATED
        or invalidation_code is None
        or invalidation_code is ComputerSupervisedChallengeInvalidationCode.EXPIRED
        or changed >= expires
    ):
        raise ComputerExecutionSupervisionValidationError(
            "invalidated challenge fields are invalid."
        )
    prepared_codes = {
        ComputerSupervisedChallengeInvalidationCode.PRESENTER_DENIED,
        ComputerSupervisedChallengeInvalidationCode.REPLACED,
    }
    approved_codes = {
        ComputerSupervisedChallengeInvalidationCode.GENERATION_CHANGED,
        ComputerSupervisedChallengeInvalidationCode.BINDING_CHANGED,
        ComputerSupervisedChallengeInvalidationCode.POLICY_CHANGED,
        ComputerSupervisedChallengeInvalidationCode.LIMITS_CHANGED,
    }
    if (approved is None and invalidation_code not in prepared_codes) or (
        approved is not None and invalidation_code not in approved_codes
    ):
        raise ComputerExecutionSupervisionValidationError(
            "invalidated challenge state and reason are incoherent."
        )


def _require_challenge_state(
    challenge: ComputerSupervisedChallenge,
    expected: ComputerSupervisedChallengeState,
) -> None:
    _require_exact_type("challenge", challenge, ComputerSupervisedChallenge)
    if challenge.state is not expected:
        raise ComputerExecutionSupervisionValidationError(f"challenge must be {expected.value}.")


def _require_active_challenge(challenge: ComputerSupervisedChallenge) -> None:
    _require_exact_type("challenge", challenge, ComputerSupervisedChallenge)
    if challenge.state not in {
        ComputerSupervisedChallengeState.PREPARED,
        ComputerSupervisedChallengeState.APPROVED,
    }:
        raise ComputerExecutionSupervisionValidationError(
            "only a prepared or approved challenge may transition."
        )


def _require_transition_timestamp(
    challenge: ComputerSupervisedChallenge,
    transitioned_at: str,
) -> datetime:
    transitioned = _require_timestamp("transitioned_at", transitioned_at)
    if transitioned < _timestamp_value(challenge.state_changed_at):
        raise ComputerExecutionSupervisionValidationError(
            "transitioned_at must not precede state_changed_at."
        )
    return transitioned


def _validate_challenge_authority_link(
    challenge: ComputerSupervisedChallenge,
    authority: ComputerSupervisedAuthority,
) -> None:
    expected_pairs = (
        (challenge.authority_id, authority.authority_id),
        (challenge.operation_id, authority.operation_id),
        (challenge.challenge_id, authority.challenge_id),
        (challenge.host_generation_id, authority.host_generation_id),
        (challenge.actor_id, authority.actor_id),
        (challenge.command_origin, authority.command_origin),
        (challenge.authority_scope, authority.authority_scope),
        (challenge.presenter_id, authority.presenter_id),
        (challenge.approval_method, authority.approval_method),
        (challenge.binding_digest, authority.binding_digest),
        (challenge.policy_digest, authority.policy_digest),
        (challenge.limits_digest, authority.limits_digest),
        (challenge.plan_commitment, authority.plan_commitment),
        (challenge.approved_at, authority.approved_at),
        (challenge.consumed_at, authority.consumed_at),
        (challenge.expires_at, authority.expires_at),
    )
    if any(left != right for left, right in expected_pairs):
        raise ComputerExecutionSupervisionValidationError(
            "challenge and authority records do not cross-link."
        )


def _computer_supervised_authority_digest_from_payload(payload: dict[str, Any]) -> str:
    authority_payload = dict(payload)
    authority_payload.pop("authority_digest", None)
    envelope = {
        "canonical_json_protocol": CANONICAL_JSON_PROTOCOL,
        "digest_protocol": COMPUTER_SUPERVISED_AUTHORITY_DIGEST_PROTOCOL,
        "authority": authority_payload,
    }
    return "sha256:" + hashlib.sha256(canonical_json_bytes(envelope)).hexdigest()
