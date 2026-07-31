from __future__ import annotations

import base64
import binascii
import hmac
from dataclasses import dataclass
from datetime import timedelta
from typing import (
    Any,
    final,
)

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.capabilities.contract_primitives import (
    CANONICAL_JSON_PROTOCOL,
)
from branespace.kernel.domain.computer.executions.supervision_primitives import (
    _TOKEN_PATTERN,
    COMPUTER_EXECUTION_ACTOR_ID,
    COMPUTER_EXECUTION_APPROVAL_METHOD,
    COMPUTER_EXECUTION_CHALLENGE_LIFETIME_SECONDS,
    COMPUTER_EXECUTION_CHALLENGE_PACKET_SCHEMA_ID,
    COMPUTER_EXECUTION_CHALLENGE_TOKEN_BYTES,
    COMPUTER_EXECUTION_CHALLENGE_TOKEN_CHARACTERS,
    COMPUTER_EXECUTION_COMMAND_NAME,
    COMPUTER_EXECUTION_DIRECT_PROFILE_ID,
    COMPUTER_EXECUTION_MAX_CHALLENGE_PACKET_BYTES,
    COMPUTER_EXECUTION_MAX_PLAN_BYTES,
    COMPUTER_EXECUTION_MAX_PREPARE_REQUEST_BYTES,
    COMPUTER_EXECUTION_MAX_PREPARE_RESULT_BYTES,
    COMPUTER_EXECUTION_PLAN_COMMITMENT_PROTOCOL,
    COMPUTER_EXECUTION_PLAN_SCHEMA_ID,
    COMPUTER_EXECUTION_PREPARE_REQUEST_SCHEMA_ID,
    COMPUTER_EXECUTION_PREPARE_RESULT_SCHEMA_ID,
    COMPUTER_EXECUTION_PRESENTER_ID,
    COMPUTER_EXECUTION_WARNING_ID,
    ComputerExecutionSupervisionValidationError,
    _plan_commitment_bytes,
    _request_payload,
    _require_authority_scope,
    _require_canonical_byte_limit,
    _require_exact_contract_id,
    _require_exact_object,
    _require_exact_request_transport,
    _require_exact_type,
    _require_fingerprint,
    _require_literal,
    _require_origin,
    _require_plan_commitment,
    _require_sha256,
    _require_timestamp,
    _require_uuid,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_REQUEST_SCHEMA_ID,
    ComputerExecutionRequest,
)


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
