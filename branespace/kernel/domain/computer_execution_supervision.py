from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import re
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any, final
from uuid import RFC_4122, UUID

from branespace.kernel.domain.capability_contracts import (
    CANONICAL_JSON_PROTOCOL,
    canonical_json_bytes,
)
from branespace.kernel.domain.computer_resource_bindings import (
    ComputerExecutionBinding,
    ComputerExecutionDirectPolicy,
    ComputerExecutionLimits,
    ComputerResourceBindingValidationError,
    computer_execution_binding_digest,
    computer_execution_limits_digest,
    computer_execution_policy_digest,
    parse_computer_execution_binding,
    parse_computer_execution_direct_policy,
    parse_computer_execution_limits,
    revalidate_computer_execution_limits,
)
from branespace.kernel.domain.computer_resources import (
    COMPUTER_EXECUTE_MAX_ARGUMENT_COUNT,
    COMPUTER_EXECUTE_REQUEST_SCHEMA_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID,
    COMPUTER_EXECUTION_PROVIDER_OUTCOMES,
    ComputerExecutionRequest,
    ComputerExecutionResponse,
)
from branespace.kernel.domain.json_values import to_json_compatible

COMPUTER_EXECUTION_DIRECT_PROFILE_ID = "computer.execute.direct_supervised.v1"
COMPUTER_EXECUTION_PREPARE_REQUEST_SCHEMA_ID = (
    "computer.execute.prepare_request.direct_supervised.v1"
)
COMPUTER_EXECUTION_CHALLENGE_PACKET_SCHEMA_ID = (
    "computer.execute.challenge_packet.direct_supervised.v1"
)
COMPUTER_EXECUTION_PREPARE_RESULT_SCHEMA_ID = "computer.execute.prepare_result.direct_supervised.v1"
COMPUTER_EXECUTION_PLAN_SCHEMA_ID = "computer.execute.plan.direct_supervised.v1"
COMPUTER_SUPERVISED_CHALLENGE_SCHEMA_ID = "computer.execute.supervised_challenge.v1"
COMPUTER_SUPERVISED_AUTHORITY_SCHEMA_ID = "computer.execute.supervised_authority.v1"
COMPUTER_EXECUTION_OPERATION_RECORD_SCHEMA_ID = "computer.execute.operation_record.v1"
COMPUTER_RESOURCE_QUARANTINE_SCHEMA_ID = "computer.execute.resource_quarantine.v1"
COMPUTER_EXECUTION_OPERATION_INSPECTION_SCHEMA_ID = "computer.execute.operation_inspection.v1"
COMPUTER_EXECUTION_DIRECT_RESULT_SCHEMA_ID = "computer.execute.direct_result.v1"

COMPUTER_EXECUTION_COMMAND_NAME = "kernel.computer_executions.execute_supervised"
COMPUTER_EXECUTION_ACTOR_ID = "local.node.operator"
COMPUTER_EXECUTION_PRESENTER_ID = "computer.execute.presenter.local_cli_controlling_tty.v1"
COMPUTER_EXECUTION_APPROVAL_METHOD = "computer.execute.approval.controlling_tty_exact_phrase.v1"
COMPUTER_EXECUTION_WARNING_ID = "computer.execute.warning.trusted_host.v1"

COMPUTER_EXECUTION_PLAN_COMMITMENT_PROTOCOL = "computer.execute.plan_commitment.hmac_sha256.v1"
COMPUTER_SUPERVISED_AUTHORITY_DIGEST_PROTOCOL = "computer.execute.supervised_authority_digest.v1"
COMPUTER_EXECUTION_HTTP_REQUEST_DIGEST_PROTOCOL = (
    "computer.execute.http_idempotency_request_digest.v1"
)

COMPUTER_EXECUTION_CHALLENGE_TOKEN_BYTES = 32
COMPUTER_EXECUTION_CHALLENGE_TOKEN_CHARACTERS = 43
COMPUTER_EXECUTION_CHALLENGE_LIFETIME_SECONDS = 300
COMPUTER_EXECUTION_MAX_AUTHORITY_SCOPE_UTF8_BYTES = 8_192
COMPUTER_EXECUTION_MAX_PREPARE_REQUEST_BYTES = 131_072
COMPUTER_EXECUTION_MAX_CHALLENGE_PACKET_BYTES = 131_072
COMPUTER_EXECUTION_MAX_PREPARE_RESULT_BYTES = 262_144
COMPUTER_EXECUTION_MAX_PLAN_BYTES = 65_536

_TOKEN_PATTERN = re.compile(r"^[A-Za-z0-9_-]{43}$", re.ASCII)
_SHA256_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$", re.ASCII)
_HMAC_SHA256_PATTERN = re.compile(r"^hmac-sha256:[0-9a-f]{64}$", re.ASCII)
_FINGERPRINT_PATTERN = re.compile(r"^[0-9a-f]{16}$", re.ASCII)
_REASON_CODE_PATTERN = re.compile(r"^[a-z][a-z0-9_]{0,63}$", re.ASCII)
_UTC_TIMESTAMP_PATTERN = re.compile(
    r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$",
    re.ASCII,
)


class ComputerExecutionSupervisionValidationError(ValueError):
    """Raised when direct-supervised computer execution data is invalid."""


class ComputerSupervisedChallengeState(StrEnum):
    PREPARED = "prepared"
    APPROVED = "approved"
    CONSUMED = "consumed"
    EXPIRED = "expired"
    INVALIDATED = "invalidated"


class ComputerSupervisedChallengeInvalidationCode(StrEnum):
    EXPIRED = "expired"
    GENERATION_CHANGED = "generation_changed"
    BINDING_CHANGED = "binding_changed"
    POLICY_CHANGED = "policy_changed"
    LIMITS_CHANGED = "limits_changed"
    PRESENTER_DENIED = "presenter_denied"
    REPLACED = "replaced"


class ComputerExecutionOperationState(StrEnum):
    INTENT_RECORDED = "intent_recorded"
    TERMINAL_RECORDED = "terminal_recorded"


class ComputerExecutionDirectResultState(StrEnum):
    COMMAND_DENIED = "command_denied"
    UNAVAILABLE = "unavailable"
    CHALLENGE_REQUIRED = "challenge_required"
    CHALLENGE_EXPIRED = "challenge_expired"
    APPROVAL_DENIED = "approval_denied"
    DUPLICATE_IN_PROGRESS = "duplicate_in_progress"
    DUPLICATE_COMPLETED = "duplicate_completed"
    IDEMPOTENCY_CONFLICT = "idempotency_conflict"
    RESOURCE_QUARANTINED = "resource_quarantined"
    OUTCOME_UNKNOWN = "outcome_unknown"
    SUCCEEDED = "succeeded"


class ComputerExecutionDuplicateState(StrEnum):
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"


@final
class ComputerExecutionChallengeToken:
    """A transient 256-bit challenge token with one explicit transport encoding."""

    __slots__ = ("__key",)
    __hash__ = None

    def __new__(cls, token_bytes: bytes) -> ComputerExecutionChallengeToken:
        if cls is not ComputerExecutionChallengeToken:
            raise TypeError("ComputerExecutionChallengeToken cannot be subclassed.")
        if (
            type(token_bytes) is not bytes
            or len(token_bytes) != COMPUTER_EXECUTION_CHALLENGE_TOKEN_BYTES
        ):
            raise ComputerExecutionSupervisionValidationError(
                "challenge token must contain exactly 32 bytes."
            )
        instance = super().__new__(cls)
        object.__setattr__(instance, "_ComputerExecutionChallengeToken__key", token_bytes)
        return instance

    def __setattr__(self, name: str, value: object) -> None:
        del name, value
        raise AttributeError("ComputerExecutionChallengeToken is immutable.")

    def __repr__(self) -> str:
        return "<ComputerExecutionChallengeToken redacted>"

    def __str__(self) -> str:
        return "<redacted>"

    def __eq__(self, other: object) -> bool:
        if type(other) is not ComputerExecutionChallengeToken:
            return False
        return hmac.compare_digest(self.__key, other.__key)

    def __reduce__(self) -> object:
        raise TypeError("ComputerExecutionChallengeToken cannot be pickled.")

    def __reduce_ex__(self, protocol: int) -> object:
        del protocol
        raise TypeError("ComputerExecutionChallengeToken cannot be pickled.")

    def __getstate__(self) -> object:
        raise TypeError("ComputerExecutionChallengeToken cannot be serialized.")

    @classmethod
    def from_transport_value(cls, value: str) -> ComputerExecutionChallengeToken:
        if (
            type(value) is not str
            or len(value) != COMPUTER_EXECUTION_CHALLENGE_TOKEN_CHARACTERS
            or _TOKEN_PATTERN.fullmatch(value) is None
        ):
            raise ComputerExecutionSupervisionValidationError(
                "challenge token transport value is not canonical base64url."
            )
        try:
            decoded = base64.b64decode(value + "=", altchars=b"-_", validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ComputerExecutionSupervisionValidationError(
                "challenge token transport value is not canonical base64url."
            ) from exc
        token = cls(decoded)
        if token.to_transport_value() != value:
            raise ComputerExecutionSupervisionValidationError(
                "challenge token transport value is not canonical base64url."
            )
        return token

    def to_transport_value(self) -> str:
        return base64.urlsafe_b64encode(self.__key).rstrip(b"=").decode("ascii")

    def _hmac_sha256(self, message: bytes) -> bytes:
        return hmac.digest(self.__key, message, "sha256")


@dataclass(frozen=True, slots=True, repr=False)
class ComputerExecutionPrepareRequest:
    schema_id: str
    resource_reference: str
    request: ComputerExecutionRequest

    def __post_init__(self) -> None:
        _require_literal("schema_id", self.schema_id, COMPUTER_EXECUTION_PREPARE_REQUEST_SCHEMA_ID)
        _require_uuid("resource_reference", self.resource_reference)
        _require_exact_type("request", self.request, ComputerExecutionRequest)
        _require_canonical_byte_limit(
            self.to_transport_payload(),
            COMPUTER_EXECUTION_MAX_PREPARE_REQUEST_BYTES,
            "prepare request",
        )

    def to_transport_payload(self) -> dict[str, Any]:
        return {
            "schema_id": self.schema_id,
            "resource_reference": self.resource_reference,
            "request": _request_payload(self.request),
        }


@dataclass(frozen=True, slots=True, repr=False)
class ComputerExecutionPlan:
    schema_id: str
    profile_id: str
    challenge_id: str
    host_generation_id: str
    command_name: str
    command_origin: str
    actor_id: str
    authority_scope: str
    presenter_id: str
    approval_method: str
    resource_reference: str
    binding_digest: str
    policy_digest: str
    limits_digest: str
    issued_at: str
    expires_at: str
    warning_id: str
    request_schema_id: str
    request: ComputerExecutionRequest

    def __post_init__(self) -> None:
        _require_literal("schema_id", self.schema_id, COMPUTER_EXECUTION_PLAN_SCHEMA_ID)
        _require_literal("profile_id", self.profile_id, COMPUTER_EXECUTION_DIRECT_PROFILE_ID)
        for field_name in ("challenge_id", "host_generation_id", "resource_reference"):
            _require_uuid(field_name, getattr(self, field_name))
        _require_literal("command_name", self.command_name, COMPUTER_EXECUTION_COMMAND_NAME)
        _require_origin(self.command_origin)
        _require_literal("actor_id", self.actor_id, COMPUTER_EXECUTION_ACTOR_ID)
        _require_authority_scope(self.authority_scope)
        _require_literal("presenter_id", self.presenter_id, COMPUTER_EXECUTION_PRESENTER_ID)
        _require_literal(
            "approval_method", self.approval_method, COMPUTER_EXECUTION_APPROVAL_METHOD
        )
        for field_name in ("binding_digest", "policy_digest", "limits_digest"):
            _require_sha256(field_name, getattr(self, field_name))
        issued = _require_timestamp("issued_at", self.issued_at)
        expires = _require_timestamp("expires_at", self.expires_at)
        if expires != issued + timedelta(seconds=COMPUTER_EXECUTION_CHALLENGE_LIFETIME_SECONDS):
            raise ComputerExecutionSupervisionValidationError(
                "expires_at must be exactly 300 seconds after issued_at."
            )
        _require_literal("warning_id", self.warning_id, COMPUTER_EXECUTION_WARNING_ID)
        _require_literal(
            "request_schema_id", self.request_schema_id, COMPUTER_EXECUTE_REQUEST_SCHEMA_ID
        )
        _require_exact_type("request", self.request, ComputerExecutionRequest)
        _require_canonical_byte_limit(
            self.commitment_envelope(),
            COMPUTER_EXECUTION_MAX_PLAN_BYTES,
            "displayed plan",
        )

    def to_payload(self) -> dict[str, Any]:
        return {
            "schema_id": self.schema_id,
            "profile_id": self.profile_id,
            "challenge_id": self.challenge_id,
            "host_generation_id": self.host_generation_id,
            "command_name": self.command_name,
            "command_origin": self.command_origin,
            "actor_id": self.actor_id,
            "authority_scope": self.authority_scope,
            "presenter_id": self.presenter_id,
            "approval_method": self.approval_method,
            "resource_reference": self.resource_reference,
            "binding_digest": self.binding_digest,
            "policy_digest": self.policy_digest,
            "limits_digest": self.limits_digest,
            "issued_at": self.issued_at,
            "expires_at": self.expires_at,
            "warning_id": self.warning_id,
            "request_schema_id": self.request_schema_id,
            "request": _request_payload(self.request),
        }

    def commitment_envelope(self) -> dict[str, Any]:
        return {
            "canonical_json_protocol": CANONICAL_JSON_PROTOCOL,
            "digest_protocol": COMPUTER_EXECUTION_PLAN_COMMITMENT_PROTOCOL,
            "plan": self.to_payload(),
        }


@dataclass(frozen=True, slots=True, repr=False)
class ComputerExecutionChallengePacket:
    schema_id: str
    challenge_id: str
    challenge_token: ComputerExecutionChallengeToken
    resource_reference: str
    request: ComputerExecutionRequest

    def __post_init__(self) -> None:
        _require_literal("schema_id", self.schema_id, COMPUTER_EXECUTION_CHALLENGE_PACKET_SCHEMA_ID)
        _require_uuid("challenge_id", self.challenge_id)
        _require_exact_type(
            "challenge_token", self.challenge_token, ComputerExecutionChallengeToken
        )
        _require_uuid("resource_reference", self.resource_reference)
        _require_exact_type("request", self.request, ComputerExecutionRequest)
        _require_canonical_byte_limit(
            self.to_transport_payload(),
            COMPUTER_EXECUTION_MAX_CHALLENGE_PACKET_BYTES,
            "challenge packet",
        )

    def to_transport_payload(self) -> dict[str, Any]:
        return {
            "schema_id": self.schema_id,
            "challenge_id": self.challenge_id,
            "challenge_token": self.challenge_token.to_transport_value(),
            "resource_reference": self.resource_reference,
            "request": _request_payload(self.request),
        }


@dataclass(frozen=True, slots=True, repr=False)
class ComputerExecutionPrepareResult:
    schema_id: str
    challenge_packet: ComputerExecutionChallengePacket
    plan: ComputerExecutionPlan
    plan_commitment: str
    fingerprint: str

    def __post_init__(self) -> None:
        _require_literal("schema_id", self.schema_id, COMPUTER_EXECUTION_PREPARE_RESULT_SCHEMA_ID)
        _require_exact_type(
            "challenge_packet", self.challenge_packet, ComputerExecutionChallengePacket
        )
        _require_exact_type("plan", self.plan, ComputerExecutionPlan)
        _require_plan_commitment(self.plan_commitment)
        _require_fingerprint(self.fingerprint)
        if self.challenge_packet.challenge_id != self.plan.challenge_id:
            raise ComputerExecutionSupervisionValidationError(
                "challenge packet and plan challenge ids must match."
            )
        if self.challenge_packet.resource_reference != self.plan.resource_reference:
            raise ComputerExecutionSupervisionValidationError(
                "challenge packet and plan resource references must match."
            )
        if self.challenge_packet.request != self.plan.request:
            raise ComputerExecutionSupervisionValidationError(
                "challenge packet and plan requests must match."
            )
        expected_commitment = computer_execution_plan_commitment(
            self.plan,
            self.challenge_packet.challenge_token,
        )
        if not hmac.compare_digest(
            _plan_commitment_bytes(self.plan_commitment),
            _plan_commitment_bytes(expected_commitment),
        ):
            raise ComputerExecutionSupervisionValidationError(
                "plan commitment does not match the challenge token and plan."
            )
        if self.fingerprint != computer_execution_plan_fingerprint(self.plan_commitment):
            raise ComputerExecutionSupervisionValidationError(
                "fingerprint does not match the plan commitment."
            )
        _require_canonical_byte_limit(
            self.to_transport_payload(),
            COMPUTER_EXECUTION_MAX_PREPARE_RESULT_BYTES,
            "prepare result",
        )

    def to_transport_payload(self) -> dict[str, Any]:
        return {
            "schema_id": self.schema_id,
            "challenge_packet": self.challenge_packet.to_transport_payload(),
            "plan": self.plan.to_payload(),
            "plan_commitment": self.plan_commitment,
            "fingerprint": self.fingerprint,
        }


def parse_computer_execution_prepare_request(
    value: object,
    *,
    contract_id: str,
) -> ComputerExecutionPrepareRequest:
    _require_exact_contract_id(contract_id)
    payload = _require_exact_object(
        value,
        {"schema_id", "resource_reference", "request"},
        "prepare request",
    )
    request_payload = _require_exact_request_transport(payload["request"])
    return ComputerExecutionPrepareRequest(
        schema_id=payload["schema_id"],
        resource_reference=payload["resource_reference"],
        request=ComputerExecutionRequest.from_payload(request_payload, contract_id=contract_id),
    )


def parse_computer_execution_plan(
    value: object,
    *,
    contract_id: str,
) -> ComputerExecutionPlan:
    _require_exact_contract_id(contract_id)
    expected_fields = {
        "schema_id",
        "profile_id",
        "challenge_id",
        "host_generation_id",
        "command_name",
        "command_origin",
        "actor_id",
        "authority_scope",
        "presenter_id",
        "approval_method",
        "resource_reference",
        "binding_digest",
        "policy_digest",
        "limits_digest",
        "issued_at",
        "expires_at",
        "warning_id",
        "request_schema_id",
        "request",
    }
    payload = _require_exact_object(value, expected_fields, "computer execution plan")
    request_payload = _require_exact_request_transport(payload["request"])
    return ComputerExecutionPlan(
        **{key: payload[key] for key in expected_fields if key != "request"},
        request=ComputerExecutionRequest.from_payload(request_payload, contract_id=contract_id),
    )


def parse_computer_execution_challenge_packet(
    value: object,
    *,
    contract_id: str,
) -> ComputerExecutionChallengePacket:
    _require_exact_contract_id(contract_id)
    payload = _require_exact_object(
        value,
        {"schema_id", "challenge_id", "challenge_token", "resource_reference", "request"},
        "challenge packet",
    )
    request_payload = _require_exact_request_transport(payload["request"])
    return ComputerExecutionChallengePacket(
        schema_id=payload["schema_id"],
        challenge_id=payload["challenge_id"],
        challenge_token=ComputerExecutionChallengeToken.from_transport_value(
            payload["challenge_token"]
        ),
        resource_reference=payload["resource_reference"],
        request=ComputerExecutionRequest.from_payload(request_payload, contract_id=contract_id),
    )


def parse_computer_execution_prepare_result(
    value: object,
    *,
    contract_id: str,
) -> ComputerExecutionPrepareResult:
    _require_exact_contract_id(contract_id)
    payload = _require_exact_object(
        value,
        {"schema_id", "challenge_packet", "plan", "plan_commitment", "fingerprint"},
        "prepare result",
    )
    return ComputerExecutionPrepareResult(
        schema_id=payload["schema_id"],
        challenge_packet=parse_computer_execution_challenge_packet(
            payload["challenge_packet"],
            contract_id=contract_id,
        ),
        plan=parse_computer_execution_plan(payload["plan"], contract_id=contract_id),
        plan_commitment=payload["plan_commitment"],
        fingerprint=payload["fingerprint"],
    )


def computer_execution_plan_commitment(
    plan: ComputerExecutionPlan,
    token: ComputerExecutionChallengeToken,
) -> str:
    _require_exact_type("plan", plan, ComputerExecutionPlan)
    _require_exact_type("token", token, ComputerExecutionChallengeToken)
    digest = token._hmac_sha256(canonical_json_bytes(plan.commitment_envelope())).hex()
    return f"hmac-sha256:{digest}"


def computer_execution_plan_commitment_matches(
    plan: ComputerExecutionPlan,
    token: ComputerExecutionChallengeToken,
    plan_commitment: str,
) -> bool:
    _require_plan_commitment(plan_commitment)
    return hmac.compare_digest(
        _plan_commitment_bytes(computer_execution_plan_commitment(plan, token)),
        _plan_commitment_bytes(plan_commitment),
    )


def computer_execution_plan_fingerprint(plan_commitment: str) -> str:
    return _require_plan_commitment(plan_commitment)[len("hmac-sha256:") :][:16]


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


@dataclass(frozen=True, slots=True, repr=False)
class ComputerExecutionOperationRecord:
    schema_id: str
    operation_id: str
    profile_id: str
    state: ComputerExecutionOperationState
    actor_id: str
    command_name: str
    command_origin: str
    authority_scope: str
    challenge_id: str
    authority_id: str
    authority_digest: str
    binding_digest: str
    policy_digest: str
    limits_digest: str
    plan_commitment: str
    physical_resource_lock_id: str
    request_schema_id: str
    warning_id: str
    http_idempotency_request_digest: str | None
    intent_event_id: str
    terminal_event_id: str | None
    provider_outcome: str | None
    created_at: str
    updated_at: str

    def __post_init__(self) -> None:
        _require_literal(
            "schema_id",
            self.schema_id,
            COMPUTER_EXECUTION_OPERATION_RECORD_SCHEMA_ID,
        )
        _require_uuid("operation_id", self.operation_id)
        _require_literal("profile_id", self.profile_id, COMPUTER_EXECUTION_DIRECT_PROFILE_ID)
        _require_enum("state", self.state, ComputerExecutionOperationState)
        _require_literal("actor_id", self.actor_id, COMPUTER_EXECUTION_ACTOR_ID)
        _require_literal("command_name", self.command_name, COMPUTER_EXECUTION_COMMAND_NAME)
        _require_origin(self.command_origin)
        _require_authority_scope(self.authority_scope)
        for field_name in ("challenge_id", "authority_id", "intent_event_id"):
            _require_uuid(field_name, getattr(self, field_name))
        for field_name in (
            "authority_digest",
            "binding_digest",
            "policy_digest",
            "limits_digest",
            "physical_resource_lock_id",
        ):
            _require_sha256(field_name, getattr(self, field_name))
        _require_plan_commitment(self.plan_commitment)
        _require_literal(
            "request_schema_id", self.request_schema_id, COMPUTER_EXECUTE_REQUEST_SCHEMA_ID
        )
        _require_literal("warning_id", self.warning_id, COMPUTER_EXECUTION_WARNING_ID)
        if self.command_origin == "local.cli":
            if self.http_idempotency_request_digest is not None:
                raise ComputerExecutionSupervisionValidationError(
                    "CLI operations cannot carry an HTTP idempotency request digest."
                )
        else:
            digest = _require_sha256(
                "http_idempotency_request_digest",
                self.http_idempotency_request_digest,
            )
            expected_digest = computer_execution_http_idempotency_request_digest(
                binding_digest=self.binding_digest,
                challenge_id=self.challenge_id,
                plan_commitment=self.plan_commitment,
                request_schema_id=self.request_schema_id,
                authority_scope=self.authority_scope,
            )
            if not hmac.compare_digest(digest, expected_digest):
                raise ComputerExecutionSupervisionValidationError(
                    "HTTP idempotency request digest does not match the operation."
                )
        _require_optional_uuid("terminal_event_id", self.terminal_event_id)
        if self.provider_outcome is not None and (
            type(self.provider_outcome) is not str
            or self.provider_outcome not in COMPUTER_EXECUTION_PROVIDER_OUTCOMES
        ):
            raise ComputerExecutionSupervisionValidationError("provider_outcome is unsupported.")
        created = _require_timestamp("created_at", self.created_at)
        updated = _require_timestamp("updated_at", self.updated_at)
        if updated < created:
            raise ComputerExecutionSupervisionValidationError(
                "updated_at must not precede created_at."
            )
        if self.state is ComputerExecutionOperationState.INTENT_RECORDED:
            if self.terminal_event_id is not None or self.provider_outcome is not None:
                raise ComputerExecutionSupervisionValidationError(
                    "intent-recorded operations cannot carry terminal fields."
                )
            if self.updated_at != self.created_at:
                raise ComputerExecutionSupervisionValidationError(
                    "an intent-recorded operation must retain its creation timestamp."
                )
        elif self.terminal_event_id is None or self.provider_outcome is None:
            raise ComputerExecutionSupervisionValidationError(
                "terminal-recorded operations require terminal identity and outcome."
            )

    def to_payload(self) -> dict[str, Any]:
        return {
            "schema_id": self.schema_id,
            "operation_id": self.operation_id,
            "profile_id": self.profile_id,
            "state": self.state.value,
            "actor_id": self.actor_id,
            "command_name": self.command_name,
            "command_origin": self.command_origin,
            "authority_scope": self.authority_scope,
            "challenge_id": self.challenge_id,
            "authority_id": self.authority_id,
            "authority_digest": self.authority_digest,
            "binding_digest": self.binding_digest,
            "policy_digest": self.policy_digest,
            "limits_digest": self.limits_digest,
            "plan_commitment": self.plan_commitment,
            "physical_resource_lock_id": self.physical_resource_lock_id,
            "request_schema_id": self.request_schema_id,
            "warning_id": self.warning_id,
            "http_idempotency_request_digest": self.http_idempotency_request_digest,
            "intent_event_id": self.intent_event_id,
            "terminal_event_id": self.terminal_event_id,
            "provider_outcome": self.provider_outcome,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


# The shorter name is the domain-facing operation identity; both names denote
# the same exact type rather than two interoperable record shapes.
ComputerExecutionOperation = ComputerExecutionOperationRecord


def create_intent_computer_execution_operation(
    *,
    challenge: ComputerSupervisedChallenge,
    authority: ComputerSupervisedAuthority,
    intent_event_id: str,
    http_idempotency_request_digest: str | None,
    recorded_at: str,
) -> ComputerExecutionOperationRecord:
    _require_challenge_state(challenge, ComputerSupervisedChallengeState.CONSUMED)
    _require_exact_type("authority", authority, ComputerSupervisedAuthority)
    _validate_challenge_authority_link(challenge, authority)
    recorded = _require_timestamp("recorded_at", recorded_at)
    if recorded < _timestamp_value(authority.consumed_at):
        raise ComputerExecutionSupervisionValidationError(
            "intent recorded_at must not precede authority consumption."
        )
    assert challenge.operation_id is not None
    return ComputerExecutionOperationRecord(
        schema_id=COMPUTER_EXECUTION_OPERATION_RECORD_SCHEMA_ID,
        operation_id=challenge.operation_id,
        profile_id=challenge.profile_id,
        state=ComputerExecutionOperationState.INTENT_RECORDED,
        actor_id=challenge.actor_id,
        command_name=challenge.command_name,
        command_origin=challenge.command_origin,
        authority_scope=challenge.authority_scope,
        challenge_id=challenge.challenge_id,
        authority_id=authority.authority_id,
        authority_digest=authority.authority_digest,
        binding_digest=challenge.binding_digest,
        policy_digest=challenge.policy_digest,
        limits_digest=challenge.limits_digest,
        plan_commitment=challenge.plan_commitment,
        physical_resource_lock_id=challenge.physical_resource_lock_id,
        request_schema_id=challenge.request_schema_id,
        warning_id=challenge.warning_id,
        http_idempotency_request_digest=http_idempotency_request_digest,
        intent_event_id=intent_event_id,
        terminal_event_id=None,
        provider_outcome=None,
        created_at=recorded_at,
        updated_at=recorded_at,
    )


def terminalize_computer_execution_operation(
    operation: ComputerExecutionOperationRecord,
    *,
    terminal_event_id: str,
    provider_outcome: str,
    recorded_at: str,
) -> ComputerExecutionOperationRecord:
    _require_operation_state(operation, ComputerExecutionOperationState.INTENT_RECORDED)
    _require_uuid("terminal_event_id", terminal_event_id)
    if (
        type(provider_outcome) is not str
        or provider_outcome not in COMPUTER_EXECUTION_PROVIDER_OUTCOMES
    ):
        raise ComputerExecutionSupervisionValidationError("provider_outcome is unsupported.")
    recorded = _require_timestamp("recorded_at", recorded_at)
    if recorded < _timestamp_value(operation.updated_at):
        raise ComputerExecutionSupervisionValidationError(
            "terminal recorded_at must not precede the operation timestamp."
        )
    return replace(
        operation,
        state=ComputerExecutionOperationState.TERMINAL_RECORDED,
        terminal_event_id=terminal_event_id,
        provider_outcome=provider_outcome,
        updated_at=recorded_at,
    )


@dataclass(frozen=True, slots=True, repr=False)
class ComputerResourceQuarantine:
    schema_id: str
    physical_resource_lock_id: str
    operation_id: str
    intent_event_id: str
    reason: str
    since: str

    def __post_init__(self) -> None:
        _require_literal("schema_id", self.schema_id, COMPUTER_RESOURCE_QUARANTINE_SCHEMA_ID)
        _require_sha256("physical_resource_lock_id", self.physical_resource_lock_id)
        _require_uuid("operation_id", self.operation_id)
        _require_uuid("intent_event_id", self.intent_event_id)
        _require_literal("reason", self.reason, "intent_without_terminal")
        _require_timestamp("since", self.since)

    def to_payload(self) -> dict[str, Any]:
        return {
            "schema_id": self.schema_id,
            "physical_resource_lock_id": self.physical_resource_lock_id,
            "operation_id": self.operation_id,
            "intent_event_id": self.intent_event_id,
            "reason": self.reason,
            "since": self.since,
        }


def computer_resource_quarantine_for_operation(
    operation: ComputerExecutionOperationRecord,
) -> ComputerResourceQuarantine:
    _require_operation_state(operation, ComputerExecutionOperationState.INTENT_RECORDED)
    return ComputerResourceQuarantine(
        schema_id=COMPUTER_RESOURCE_QUARANTINE_SCHEMA_ID,
        physical_resource_lock_id=operation.physical_resource_lock_id,
        operation_id=operation.operation_id,
        intent_event_id=operation.intent_event_id,
        reason="intent_without_terminal",
        since=operation.created_at,
    )


@dataclass(frozen=True, slots=True, repr=False)
class ComputerExecutionOperationInspection:
    schema_id: str
    operation: ComputerExecutionOperationRecord
    authority: ComputerSupervisedAuthority
    binding: ComputerExecutionBinding
    policy: ComputerExecutionDirectPolicy
    limits: ComputerExecutionLimits
    quarantine: ComputerResourceQuarantine | None
    terminal_present: bool

    def __post_init__(self) -> None:
        _require_literal(
            "schema_id",
            self.schema_id,
            COMPUTER_EXECUTION_OPERATION_INSPECTION_SCHEMA_ID,
        )
        _require_exact_type("operation", self.operation, ComputerExecutionOperationRecord)
        _require_exact_type("authority", self.authority, ComputerSupervisedAuthority)
        _require_exact_type("binding", self.binding, ComputerExecutionBinding)
        _require_exact_type("policy", self.policy, ComputerExecutionDirectPolicy)
        _require_exact_type("limits", self.limits, ComputerExecutionLimits)
        if self.quarantine is not None:
            _require_exact_type("quarantine", self.quarantine, ComputerResourceQuarantine)
        if type(self.terminal_present) is not bool:
            raise ComputerExecutionSupervisionValidationError("terminal_present must be a Boolean.")
        _validate_operation_inspection(self)

    def to_payload(self) -> dict[str, Any]:
        return {
            "schema_id": self.schema_id,
            "operation": self.operation.to_payload(),
            "authority": self.authority.to_payload(),
            "binding": dict(to_json_compatible(self.binding.payload)),
            "policy": dict(to_json_compatible(self.policy.payload)),
            "limits": dict(to_json_compatible(self.limits.payload)),
            "quarantine": None if self.quarantine is None else self.quarantine.to_payload(),
            "terminal_present": self.terminal_present,
        }


@dataclass(frozen=True, slots=True, repr=False)
class ComputerExecutionDirectResult:
    schema_id: str
    state: ComputerExecutionDirectResultState
    challenge_id: str | None
    operation_id: str | None
    reason_code: str | None
    resource_quarantined: bool
    duplicate_state: ComputerExecutionDuplicateState | None
    provider_response: ComputerExecutionResponse | None

    def __post_init__(self) -> None:
        _require_literal("schema_id", self.schema_id, COMPUTER_EXECUTION_DIRECT_RESULT_SCHEMA_ID)
        _require_enum("state", self.state, ComputerExecutionDirectResultState)
        _require_optional_uuid("challenge_id", self.challenge_id)
        _require_optional_uuid("operation_id", self.operation_id)
        if self.reason_code is not None and (
            type(self.reason_code) is not str
            or len(self.reason_code) > 64
            or _REASON_CODE_PATTERN.fullmatch(self.reason_code) is None
        ):
            raise ComputerExecutionSupervisionValidationError(
                "reason_code must be a bounded lowercase diagnostic code."
            )
        if type(self.resource_quarantined) is not bool:
            raise ComputerExecutionSupervisionValidationError(
                "resource_quarantined must be a Boolean."
            )
        if self.duplicate_state is not None:
            _require_enum("duplicate_state", self.duplicate_state, ComputerExecutionDuplicateState)
        if self.provider_response is not None:
            _require_exact_type(
                "provider_response", self.provider_response, ComputerExecutionResponse
            )
        _validate_direct_result_shape(self)

    def to_payload(self) -> dict[str, Any]:
        return {
            "schema_id": self.schema_id,
            "state": self.state.value,
            "challenge_id": self.challenge_id,
            "operation_id": self.operation_id,
            "reason_code": self.reason_code,
            "resource_quarantined": self.resource_quarantined,
            "duplicate_state": None if self.duplicate_state is None else self.duplicate_state.value,
            "provider_response": (
                None
                if self.provider_response is None
                else dict(to_json_compatible(self.provider_response.payload))
            ),
        }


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


def parse_computer_execution_operation_record(
    value: object,
) -> ComputerExecutionOperationRecord:
    fields = {
        "schema_id",
        "operation_id",
        "profile_id",
        "state",
        "actor_id",
        "command_name",
        "command_origin",
        "authority_scope",
        "challenge_id",
        "authority_id",
        "authority_digest",
        "binding_digest",
        "policy_digest",
        "limits_digest",
        "plan_commitment",
        "physical_resource_lock_id",
        "request_schema_id",
        "warning_id",
        "http_idempotency_request_digest",
        "intent_event_id",
        "terminal_event_id",
        "provider_outcome",
        "created_at",
        "updated_at",
    }
    payload = _require_exact_object(value, fields, "computer execution operation")
    return ComputerExecutionOperationRecord(
        **{key: payload[key] for key in fields if key != "state"},
        state=_parse_enum("state", payload["state"], ComputerExecutionOperationState),
    )


def revalidate_computer_execution_operation_record(
    value: object,
) -> ComputerExecutionOperationRecord:
    _require_exact_type("operation", value, ComputerExecutionOperationRecord)
    snapshot = parse_computer_execution_operation_record(value.to_payload())
    if snapshot != value:
        raise ComputerExecutionSupervisionValidationError(
            "computer execution operation failed exact revalidation."
        )
    return value


def parse_computer_resource_quarantine(value: object) -> ComputerResourceQuarantine:
    fields = {
        "schema_id",
        "physical_resource_lock_id",
        "operation_id",
        "intent_event_id",
        "reason",
        "since",
    }
    payload = _require_exact_object(value, fields, "computer resource quarantine")
    return ComputerResourceQuarantine(**payload)


def revalidate_computer_resource_quarantine(
    value: object,
) -> ComputerResourceQuarantine:
    _require_exact_type("quarantine", value, ComputerResourceQuarantine)
    snapshot = parse_computer_resource_quarantine(value.to_payload())
    if snapshot != value:
        raise ComputerExecutionSupervisionValidationError(
            "computer resource quarantine failed exact revalidation."
        )
    return value


def parse_computer_execution_operation_inspection(
    value: object,
) -> ComputerExecutionOperationInspection:
    fields = {
        "schema_id",
        "operation",
        "authority",
        "binding",
        "policy",
        "limits",
        "quarantine",
        "terminal_present",
    }
    payload = _require_exact_object(value, fields, "computer execution inspection")
    quarantine_payload = payload["quarantine"]
    try:
        binding = parse_computer_execution_binding(payload["binding"])
        policy = parse_computer_execution_direct_policy(payload["policy"])
        limits = parse_computer_execution_limits(
            payload["limits"],
            platform_family=binding.platform_family,
        )
    except ComputerResourceBindingValidationError as exc:
        raise ComputerExecutionSupervisionValidationError(
            "computer execution inspection contains invalid resource provenance."
        ) from exc
    return ComputerExecutionOperationInspection(
        schema_id=payload["schema_id"],
        operation=parse_computer_execution_operation_record(payload["operation"]),
        authority=parse_computer_supervised_authority(payload["authority"]),
        binding=binding,
        policy=policy,
        limits=limits,
        quarantine=(
            None
            if quarantine_payload is None
            else parse_computer_resource_quarantine(quarantine_payload)
        ),
        terminal_present=payload["terminal_present"],
    )


def revalidate_computer_execution_operation_inspection(
    value: object,
) -> ComputerExecutionOperationInspection:
    _require_exact_type("inspection", value, ComputerExecutionOperationInspection)
    snapshot = parse_computer_execution_operation_inspection(value.to_payload())
    if snapshot != value:
        raise ComputerExecutionSupervisionValidationError(
            "computer execution inspection failed exact revalidation."
        )
    return value


def parse_computer_execution_direct_result(
    value: object,
    *,
    contract_id: str,
) -> ComputerExecutionDirectResult:
    _require_exact_contract_id(contract_id)
    fields = {
        "schema_id",
        "state",
        "challenge_id",
        "operation_id",
        "reason_code",
        "resource_quarantined",
        "duplicate_state",
        "provider_response",
    }
    payload = _require_exact_object(value, fields, "computer execution direct result")
    duplicate_state = payload["duplicate_state"]
    provider_response = payload["provider_response"]
    if provider_response is not None:
        _require_exact_json_tree(provider_response, "provider_response")
    return ComputerExecutionDirectResult(
        schema_id=payload["schema_id"],
        state=_parse_enum("state", payload["state"], ComputerExecutionDirectResultState),
        challenge_id=payload["challenge_id"],
        operation_id=payload["operation_id"],
        reason_code=payload["reason_code"],
        resource_quarantined=payload["resource_quarantined"],
        duplicate_state=(
            None
            if duplicate_state is None
            else _parse_enum(
                "duplicate_state",
                duplicate_state,
                ComputerExecutionDuplicateState,
            )
        ),
        provider_response=(
            None
            if provider_response is None
            else ComputerExecutionResponse.from_payload(
                provider_response,
                contract_id=contract_id,
            )
        ),
    )


def revalidate_computer_execution_direct_result(
    value: object,
) -> ComputerExecutionDirectResult:
    _require_exact_type("result", value, ComputerExecutionDirectResult)
    contract_id = None if value.provider_response is None else value.provider_response.contract_id
    if contract_id is None:
        # Metadata-only states have no provider contract. Revalidation can still
        # prove their exact shape without inventing one.
        payload = value.to_payload()
        payload["provider_response"] = None
        snapshot = ComputerExecutionDirectResult(
            schema_id=payload["schema_id"],
            state=_parse_enum("state", payload["state"], ComputerExecutionDirectResultState),
            challenge_id=payload["challenge_id"],
            operation_id=payload["operation_id"],
            reason_code=payload["reason_code"],
            resource_quarantined=payload["resource_quarantined"],
            duplicate_state=(
                None
                if payload["duplicate_state"] is None
                else _parse_enum(
                    "duplicate_state",
                    payload["duplicate_state"],
                    ComputerExecutionDuplicateState,
                )
            ),
            provider_response=None,
        )
    else:
        snapshot = parse_computer_execution_direct_result(
            value.to_payload(),
            contract_id=contract_id,
        )
    if snapshot != value:
        raise ComputerExecutionSupervisionValidationError(
            "computer execution direct result failed exact revalidation."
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


def _require_operation_state(
    operation: ComputerExecutionOperationRecord,
    expected: ComputerExecutionOperationState,
) -> None:
    _require_exact_type("operation", operation, ComputerExecutionOperationRecord)
    if operation.state is not expected:
        raise ComputerExecutionSupervisionValidationError(f"operation must be {expected.value}.")


def _validate_operation_inspection(inspection: ComputerExecutionOperationInspection) -> None:
    operation = inspection.operation
    authority = inspection.authority
    binding = inspection.binding
    policy = inspection.policy
    limits = inspection.limits

    try:
        revalidate_computer_execution_limits(
            limits,
            platform_family=binding.platform_family,
        )
    except ComputerResourceBindingValidationError as exc:
        raise ComputerExecutionSupervisionValidationError(
            "inspection limits do not match the bound platform."
        ) from exc

    if authority.authority_digest != computer_supervised_authority_digest(authority):
        raise ComputerExecutionSupervisionValidationError("inspection authority digest is invalid.")
    if binding.digest != computer_execution_binding_digest(binding):
        raise ComputerExecutionSupervisionValidationError("inspection binding digest is invalid.")
    if policy.digest != computer_execution_policy_digest(policy):
        raise ComputerExecutionSupervisionValidationError("inspection policy digest is invalid.")
    if limits.digest != computer_execution_limits_digest(limits):
        raise ComputerExecutionSupervisionValidationError("inspection limits digest is invalid.")

    authority_operation_pairs = (
        (operation.authority_id, authority.authority_id),
        (operation.authority_digest, authority.authority_digest),
        (operation.operation_id, authority.operation_id),
        (operation.challenge_id, authority.challenge_id),
        (operation.actor_id, authority.actor_id),
        (operation.command_origin, authority.command_origin),
        (operation.authority_scope, authority.authority_scope),
        (operation.binding_digest, authority.binding_digest),
        (operation.policy_digest, authority.policy_digest),
        (operation.limits_digest, authority.limits_digest),
        (operation.plan_commitment, authority.plan_commitment),
    )
    if any(left != right for left, right in authority_operation_pairs):
        raise ComputerExecutionSupervisionValidationError(
            "inspection operation and authority do not cross-link."
        )
    if _timestamp_value(operation.created_at) < _timestamp_value(authority.consumed_at):
        raise ComputerExecutionSupervisionValidationError(
            "inspection operation predates authority consumption."
        )

    binding_payload = binding.payload
    policy_payload = policy.payload
    binding_pairs = (
        (operation.binding_digest, binding.digest),
        (operation.policy_digest, binding_payload["policy_digest"]),
        (operation.limits_digest, binding_payload["limits_digest"]),
        (operation.physical_resource_lock_id, binding_payload["physical_resource_lock_id"]),
        (authority.host_generation_id, binding_payload["host_generation_id"]),
    )
    if any(left != right for left, right in binding_pairs):
        raise ComputerExecutionSupervisionValidationError(
            "inspection binding references do not cross-link."
        )
    if operation.policy_digest != policy.digest or operation.limits_digest != limits.digest:
        raise ComputerExecutionSupervisionValidationError(
            "inspection policy or limits references do not cross-link."
        )
    if policy_payload["limits_digest"] != limits.digest:
        raise ComputerExecutionSupervisionValidationError(
            "inspection policy does not bind the returned limits."
        )
    if operation.command_origin not in policy_payload["allowed_origins"]:
        raise ComputerExecutionSupervisionValidationError(
            "operation origin is outside the returned policy."
        )
    policy_authority_pairs = (
        (operation.profile_id, policy_payload["profile_id"]),
        (operation.actor_id, policy_payload["actor_id"]),
        (authority.presenter_id, policy_payload["presenter_id"]),
        (authority.approval_method, policy_payload["approval_method"]),
    )
    if any(left != right for left, right in policy_authority_pairs):
        raise ComputerExecutionSupervisionValidationError(
            "inspection policy authority references do not cross-link."
        )

    if inspection.terminal_present:
        if (
            operation.state is not ComputerExecutionOperationState.TERMINAL_RECORDED
            or operation.terminal_event_id is None
            or inspection.quarantine is not None
        ):
            raise ComputerExecutionSupervisionValidationError(
                "terminal inspection shape is invalid."
            )
        return

    quarantine = inspection.quarantine
    if (
        operation.state is not ComputerExecutionOperationState.INTENT_RECORDED
        or operation.terminal_event_id is not None
        or quarantine is None
    ):
        raise ComputerExecutionSupervisionValidationError(
            "unterminated inspection shape is invalid."
        )
    if (
        quarantine.operation_id != operation.operation_id
        or quarantine.intent_event_id != operation.intent_event_id
        or quarantine.physical_resource_lock_id != operation.physical_resource_lock_id
        or quarantine.since != operation.created_at
    ):
        raise ComputerExecutionSupervisionValidationError(
            "inspection quarantine does not cross-link to the operation."
        )


def _validate_direct_result_shape(result: ComputerExecutionDirectResult) -> None:
    operation_required = {
        ComputerExecutionDirectResultState.DUPLICATE_IN_PROGRESS,
        ComputerExecutionDirectResultState.DUPLICATE_COMPLETED,
        ComputerExecutionDirectResultState.RESOURCE_QUARANTINED,
        ComputerExecutionDirectResultState.OUTCOME_UNKNOWN,
        ComputerExecutionDirectResultState.SUCCEEDED,
    }
    if result.state in operation_required and result.operation_id is None:
        raise ComputerExecutionSupervisionValidationError("result state requires an operation_id.")

    expected_duplicate = {
        ComputerExecutionDirectResultState.DUPLICATE_IN_PROGRESS: (
            ComputerExecutionDuplicateState.IN_PROGRESS
        ),
        ComputerExecutionDirectResultState.DUPLICATE_COMPLETED: (
            ComputerExecutionDuplicateState.COMPLETED
        ),
    }.get(result.state)
    if result.duplicate_state is not expected_duplicate:
        raise ComputerExecutionSupervisionValidationError("result duplicate_state is incoherent.")

    if result.state is ComputerExecutionDirectResultState.SUCCEEDED:
        if result.provider_response is None:
            raise ComputerExecutionSupervisionValidationError(
                "succeeded requires a provider response."
            )
    elif result.provider_response is not None:
        raise ComputerExecutionSupervisionValidationError(
            "only succeeded may carry a provider response."
        )

    quarantined_states = {
        ComputerExecutionDirectResultState.DUPLICATE_IN_PROGRESS,
        ComputerExecutionDirectResultState.RESOURCE_QUARANTINED,
        ComputerExecutionDirectResultState.OUTCOME_UNKNOWN,
    }
    if result.resource_quarantined is not (result.state in quarantined_states):
        raise ComputerExecutionSupervisionValidationError(
            "resource_quarantined is incoherent with the result state."
        )


def _request_payload(request: ComputerExecutionRequest) -> dict[str, Any]:
    _require_exact_type("request", request, ComputerExecutionRequest)
    payload = to_json_compatible(request.payload)
    if type(payload) is not dict:
        raise ComputerExecutionSupervisionValidationError(
            "computer execution request payload is invalid."
        )
    return payload


def _require_exact_object(
    value: object,
    expected_fields: set[str],
    field_name: str,
) -> dict[str, Any]:
    if type(value) is not dict:
        raise ComputerExecutionSupervisionValidationError(
            f"{field_name} must be an exact JSON object."
        )
    if len(value) != len(expected_fields):
        raise ComputerExecutionSupervisionValidationError(f"{field_name} fields are invalid.")
    if any(type(key) is not str for key in value):
        raise ComputerExecutionSupervisionValidationError(
            f"{field_name} keys must be exact strings."
        )
    if any(key not in expected_fields for key in value):
        raise ComputerExecutionSupervisionValidationError(f"{field_name} fields are invalid.")
    return value


def _require_exact_request_transport(value: object) -> dict[str, Any]:
    payload = _require_exact_object(
        value,
        {"schema_version", "executable", "arguments", "cwd"},
        "computer execution request",
    )
    if type(payload["schema_version"]) is not int:
        raise ComputerExecutionSupervisionValidationError(
            "request schema_version must be an exact integer."
        )
    if type(payload["executable"]) is not str or type(payload["cwd"]) is not str:
        raise ComputerExecutionSupervisionValidationError("request paths must be exact strings.")
    arguments = payload["arguments"]
    if type(arguments) is not list:
        raise ComputerExecutionSupervisionValidationError(
            "request arguments must be an exact array of strings."
        )
    if len(arguments) > COMPUTER_EXECUTE_MAX_ARGUMENT_COUNT:
        raise ComputerExecutionSupervisionValidationError(
            "request argument count exceeds the supported limit."
        )
    if any(type(argument) is not str for argument in arguments):
        raise ComputerExecutionSupervisionValidationError(
            "request arguments must be an exact array of strings."
        )
    return payload


def _require_exact_type(field_name: str, value: object, expected: type[Any]) -> None:
    if type(value) is not expected:
        raise ComputerExecutionSupervisionValidationError(
            f"{field_name} must be an exact {expected.__name__}."
        )


def _require_exact_contract_id(value: object) -> str:
    if type(value) is not str or value not in (
        COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
        COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID,
    ):
        raise ComputerExecutionSupervisionValidationError(
            "contract_id must be an exact supported string."
        )
    return value


def _require_literal(field_name: str, value: object, expected: str) -> str:
    if type(value) is not str or value != expected:
        raise ComputerExecutionSupervisionValidationError(f"{field_name} must be {expected}.")
    return value


def _require_origin(value: object) -> str:
    if type(value) is not str or value not in ("local.cli", "local.http"):
        raise ComputerExecutionSupervisionValidationError(
            "command_origin must be local.cli or local.http."
        )
    return value


def _require_authority_scope(value: object) -> str:
    if type(value) is not str:
        raise ComputerExecutionSupervisionValidationError("authority_scope must be a string.")
    if (
        not value
        or len(value) > COMPUTER_EXECUTION_MAX_AUTHORITY_SCOPE_UTF8_BYTES
        or value != value.strip()
        or "\x00" in value
        or any(0xD800 <= ord(character) <= 0xDFFF for character in value)
        or len(value.encode("utf-8")) > COMPUTER_EXECUTION_MAX_AUTHORITY_SCOPE_UTF8_BYTES
    ):
        raise ComputerExecutionSupervisionValidationError("authority_scope is invalid.")
    return value


def _require_sha256(field_name: str, value: object) -> str:
    if type(value) is not str or len(value) != 71 or _SHA256_PATTERN.fullmatch(value) is None:
        raise ComputerExecutionSupervisionValidationError(
            f"{field_name} must be a canonical sha256 digest."
        )
    return value


def _require_plan_commitment(value: object) -> str:
    if type(value) is not str or len(value) != 76 or _HMAC_SHA256_PATTERN.fullmatch(value) is None:
        raise ComputerExecutionSupervisionValidationError(
            "plan_commitment must be a canonical hmac-sha256 value."
        )
    return value


def _plan_commitment_bytes(value: object) -> bytes:
    commitment = _require_plan_commitment(value)
    return bytes.fromhex(commitment[len("hmac-sha256:") :])


def _require_fingerprint(value: object) -> str:
    if type(value) is not str or len(value) != 16 or _FINGERPRINT_PATTERN.fullmatch(value) is None:
        raise ComputerExecutionSupervisionValidationError(
            "fingerprint must contain exactly 16 lowercase hexadecimal characters."
        )
    return value


def _require_uuid(field_name: str, value: object) -> str:
    if type(value) is not str or len(value) != 36:
        raise ComputerExecutionSupervisionValidationError(
            f"{field_name} must be a canonical RFC 4122 UUID."
        )
    try:
        parsed = UUID(value)
    except (AttributeError, ValueError) as exc:
        raise ComputerExecutionSupervisionValidationError(
            f"{field_name} must be a canonical RFC 4122 UUID."
        ) from exc
    if str(parsed) != value or parsed.variant != RFC_4122:
        raise ComputerExecutionSupervisionValidationError(
            f"{field_name} must be a canonical RFC 4122 UUID."
        )
    return value


def _require_optional_uuid(field_name: str, value: object) -> str | None:
    if value is None:
        return None
    return _require_uuid(field_name, value)


def _require_timestamp(field_name: str, value: object) -> datetime:
    if (
        type(value) is not str
        or len(value) != 20
        or _UTC_TIMESTAMP_PATTERN.fullmatch(value) is None
    ):
        raise ComputerExecutionSupervisionValidationError(
            f"{field_name} must be a UTC RFC 3339 timestamp with second precision."
        )
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except ValueError as exc:
        raise ComputerExecutionSupervisionValidationError(
            f"{field_name} must be a UTC RFC 3339 timestamp with second precision."
        ) from exc


def _timestamp_value(value: str) -> datetime:
    return _require_timestamp("timestamp", value)


def _require_optional_timestamp(field_name: str, value: object) -> datetime | None:
    if value is None:
        return None
    return _require_timestamp(field_name, value)


def _require_enum(field_name: str, value: object, expected: type[StrEnum]) -> None:
    if type(value) is not expected:
        raise ComputerExecutionSupervisionValidationError(
            f"{field_name} must be an exact {expected.__name__}."
        )


def _parse_enum(field_name: str, value: object, expected: type[StrEnum]) -> Any:
    if type(value) is not str or len(value) > 64:
        raise ComputerExecutionSupervisionValidationError(
            f"{field_name} must be a supported exact string."
        )
    try:
        return expected(value)
    except ValueError as exc:
        raise ComputerExecutionSupervisionValidationError(f"{field_name} is unsupported.") from exc


def _require_exact_json_tree(value: object, field_name: str) -> None:
    if value is None or type(value) in {str, int, bool}:
        return
    if type(value) is list:
        for item in value:
            _require_exact_json_tree(item, field_name)
        return
    if type(value) is dict:
        if any(type(key) is not str for key in value):
            raise ComputerExecutionSupervisionValidationError(
                f"{field_name} keys must be exact strings."
            )
        for item in value.values():
            _require_exact_json_tree(item, field_name)
        return
    raise ComputerExecutionSupervisionValidationError(
        f"{field_name} must contain only exact JSON transport values."
    )


def _require_canonical_byte_limit(
    payload: dict[str, Any],
    maximum_bytes: int,
    field_name: str,
) -> None:
    if len(canonical_json_bytes(payload)) > maximum_bytes:
        raise ComputerExecutionSupervisionValidationError(
            f"{field_name} exceeds its canonical byte limit."
        )
