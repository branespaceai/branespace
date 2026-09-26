"""Closed per-operation T0 approval values for the ADR-123 sequential profile."""

from __future__ import annotations

import base64
import binascii
import hmac
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from branespace.kernel.domain.agents.sequential.admission.remote_channels import (
    REMOTE_COMPUTER_PACKET_SCHEMA_ID,
    REMOTE_COMPUTER_PLAN_SCHEMA_ID,
    REMOTE_RUN_APPROVAL_METHOD,
    REMOTE_RUN_PRESENTER_ID,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
    SequentialRunDelegation,
    SequentialRunDelegationState,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD,
    SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID,
    SEQUENTIAL_RUN_COMPUTER_WEB_APPROVAL_METHOD,
    SEQUENTIAL_RUN_COMPUTER_WEB_PRESENTER_ID,
    sequential_run_computer_operation_request_commitment_matches,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_contract_primitives import (
    AgentRunSequentialContractValidationError,
    canonical_limit,
    exact_object,
    freeze,
    integer,
    literal,
    schema,
    strict_json_snapshot,
    timestamp,
    uuid,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.capabilities.contract_primitives import CANONICAL_JSON_PROTOCOL
from branespace.kernel.domain.computer.resources.computer_resources import (
    ComputerExecutionContractValidationError,
    ComputerExecutionRequest,
)
from branespace.kernel.domain.governance.computer_delegation_policy import MAX_EXACT_INTEGER
from branespace.kernel.domain.governance.remote_channels import require_remote_approval_context

__all__ = (
    "SEQUENTIAL_COMPUTER_OPERATION_APPROVAL_COMMITMENT_PROTOCOL",
    "SEQUENTIAL_COMPUTER_OPERATION_APPROVAL_LIFETIME_SECONDS",
    "SEQUENTIAL_COMPUTER_OPERATION_APPROVAL_MAX_PLAN_OR_PACKET_BYTES",
    "SEQUENTIAL_COMPUTER_OPERATION_APPROVAL_PACKET_SCHEMA_ID",
    "SEQUENTIAL_COMPUTER_OPERATION_APPROVAL_PLAN_SCHEMA_ID",
    "SEQUENTIAL_COMPUTER_OPERATION_APPROVAL_SCHEMA_ID",
    "SequentialComputerOperationApprovalPacket",
    "SequentialComputerOperationApprovalPlan",
    "SequentialComputerOperationApprovalValidationError",
    "build_sequential_computer_operation_approval_packet",
    "build_sequential_computer_operation_approval_plan",
    "sequential_computer_operation_approval_expires_at",
    "sequential_computer_operation_approval_fingerprint",
    "sequential_computer_operation_approval_plan_commitment",
    "sequential_computer_operation_approval_plan_commitment_matches",
    "validate_sequential_computer_operation_approval_packet_commitments",
    "validate_sequential_computer_operation_approval_plan_delegation",
    "validate_sequential_computer_operation_approval_plan_payload",
)

SEQUENTIAL_COMPUTER_OPERATION_APPROVAL_PLAN_SCHEMA_ID = (
    "agent.run.computer_operation_approval_plan.v1"
)
SEQUENTIAL_COMPUTER_OPERATION_APPROVAL_PACKET_SCHEMA_ID = (
    "agent.run.computer_operation_approval_packet.v1"
)
SEQUENTIAL_COMPUTER_OPERATION_APPROVAL_SCHEMA_ID = "agent.run.computer_operation_approval.v1"
SEQUENTIAL_COMPUTER_OPERATION_APPROVAL_COMMITMENT_PROTOCOL = (
    "agent.run.computer_operation_approval_commitment.hmac_sha256.v1"
)
SEQUENTIAL_COMPUTER_OPERATION_APPROVAL_LIFETIME_SECONDS = 300
SEQUENTIAL_COMPUTER_OPERATION_APPROVAL_MAX_PLAN_OR_PACKET_BYTES = 262_144

_PLAN_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "approval_id",
        "invocation_id",
        "job_id",
        "run_id",
        "delegation_id",
        "worker_generation_id",
        "callback_ordinal",
        "predicate_ordinal",
        "approval_requirement",
        "expected_delegation_revision",
        "operation_id",
        "prospective_allowance_ordinal",
        "operation_request_commitment",
        "resource_reference",
        "principal_class",
        "computer_output_flow_id",
        "presenter_session_id",
        "presenter_nonce",
        "issued_at",
        "expires_at",
        "request",
    }
)
_PACKET_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "plan",
        "approval_plan_commitment",
        "fingerprint",
    }
)

_HMAC_SHA256_PATTERN = re.compile(r"^hmac-sha256:[0-9a-f]{64}$", re.ASCII)
_FINGERPRINT_PATTERN = re.compile(r"^[0-9a-f]{16}$", re.ASCII)
_NONCE_PATTERN = re.compile(r"^[A-Za-z0-9_-]{43}$", re.ASCII)


SequentialComputerOperationApprovalValidationError = AgentRunSequentialContractValidationError


@dataclass(frozen=True, slots=True, repr=False)
class SequentialComputerOperationApprovalPlan:
    """One transient exact command plan; ``contract_id`` remains host context."""

    payload: Mapping[str, Any]
    contract_id: str

    def __post_init__(self) -> None:
        exact = validate_sequential_computer_operation_approval_plan_payload(
            self.payload,
            contract_id=self.contract_id,
        )
        object.__setattr__(self, "payload", exact)
        request = _request_from_payload(exact["request"], contract_id=self.contract_id)
        object.__setattr__(self, "contract_id", request.contract_id)

    @classmethod
    def from_payload(
        cls,
        payload: Any,
        *,
        contract_id: str,
    ) -> SequentialComputerOperationApprovalPlan:
        return cls(payload=payload, contract_id=contract_id)

    @property
    def approval_id(self) -> str:
        return self.payload["approval_id"]

    @property
    def request(self) -> ComputerExecutionRequest:
        return _request_from_payload(self.payload["request"], contract_id=self.contract_id)

    def commitment_envelope(self) -> Mapping[str, Any]:
        return freeze(
            {
                "canonical_json_protocol": CANONICAL_JSON_PROTOCOL,
                "digest_protocol": SEQUENTIAL_COMPUTER_OPERATION_APPROVAL_COMMITMENT_PROTOCOL,
                "operation_approval_plan": self.payload,
            }
        )


@dataclass(frozen=True, slots=True, repr=False)
class SequentialComputerOperationApprovalPacket:
    """No-store presenter packet containing no challenge token."""

    plan: SequentialComputerOperationApprovalPlan
    approval_plan_commitment: str
    fingerprint: str
    schema_id: str = SEQUENTIAL_COMPUTER_OPERATION_APPROVAL_PACKET_SCHEMA_ID
    schema_version: int = 1

    def __post_init__(self) -> None:
        if type(self.plan) is not SequentialComputerOperationApprovalPlan:
            raise SequentialComputerOperationApprovalValidationError(
                "approval packet plan is not exact."
            )
        _revalidate_plan(self.plan)
        literal(
            "schema_id",
            self.schema_id,
            REMOTE_COMPUTER_PACKET_SCHEMA_ID
            if "remote_channel" in self.plan.payload
            else SEQUENTIAL_COMPUTER_OPERATION_APPROVAL_PACKET_SCHEMA_ID,
        )
        literal("schema_version", self.schema_version, 1)
        commitment = _require_hmac_sha256(
            "approval_plan_commitment",
            self.approval_plan_commitment,
        )
        fingerprint = _require_fingerprint(self.fingerprint)
        if fingerprint != sequential_computer_operation_approval_fingerprint(commitment):
            raise SequentialComputerOperationApprovalValidationError(
                "approval packet fingerprint does not match its commitment."
            )
        canonical_limit(
            self.payload,
            maximum=SEQUENTIAL_COMPUTER_OPERATION_APPROVAL_MAX_PLAN_OR_PACKET_BYTES,
            label="computer operation approval packet",
        )

    @classmethod
    def from_payload(
        cls,
        value: Any,
        *,
        contract_id: str,
    ) -> SequentialComputerOperationApprovalPacket:
        payload = exact_object(
            strict_json_snapshot(value, "computer operation approval packet"),
            _PACKET_FIELDS,
            "computer operation approval packet",
        )
        return cls(
            schema_id=payload["schema_id"],
            schema_version=payload["schema_version"],
            plan=SequentialComputerOperationApprovalPlan.from_payload(
                payload["plan"],
                contract_id=contract_id,
            ),
            approval_plan_commitment=payload["approval_plan_commitment"],
            fingerprint=payload["fingerprint"],
        )

    @property
    def payload(self) -> Mapping[str, Any]:
        return freeze(
            {
                "schema_id": self.schema_id,
                "schema_version": self.schema_version,
                "plan": self.plan.payload,
                "approval_plan_commitment": self.approval_plan_commitment,
                "fingerprint": self.fingerprint,
            }
        )


def build_sequential_computer_operation_approval_plan(
    *,
    delegation: SequentialRunDelegation,
    approval_id: str,
    worker_generation_id: str,
    callback_ordinal: int,
    predicate_ordinal: int,
    operation_id: str,
    operation_request_commitment: str,
    resource_reference: str,
    presenter_session_id: str | None,
    presenter_nonce: str,
    issued_at: str,
    request: ComputerExecutionRequest,
    presenter_session_expires_at: str | None = None,
) -> SequentialComputerOperationApprovalPlan:
    exact_delegation = _revalidate_delegation(delegation)
    _require_t0_delegation(exact_delegation, observed_at=issued_at)
    exact_request = _revalidate_request(request)
    expires_at = sequential_computer_operation_approval_expires_at(
        issued_at=issued_at,
        delegation_expires_at=exact_delegation.scope.expires_at,
        presenter_session_expires_at=presenter_session_expires_at,
    )
    _require_presenter_session_expiry_pair(
        presenter_session_id=presenter_session_id,
        presenter_session_expires_at=presenter_session_expires_at,
    )
    scope = exact_delegation.scope.payload
    plan = SequentialComputerOperationApprovalPlan(
        {
            "schema_id": REMOTE_COMPUTER_PLAN_SCHEMA_ID
            if "remote_channel" in scope
            else SEQUENTIAL_COMPUTER_OPERATION_APPROVAL_PLAN_SCHEMA_ID,
            **({"remote_channel": scope["remote_channel"]} if "remote_channel" in scope else {}),
            "schema_version": 1,
            "approval_id": approval_id,
            "invocation_id": scope["invocation_id"],
            "job_id": scope["job_id"],
            "run_id": scope["run_id"],
            "delegation_id": scope["delegation_id"],
            "worker_generation_id": worker_generation_id,
            "callback_ordinal": callback_ordinal,
            "predicate_ordinal": predicate_ordinal,
            "approval_requirement": "per_operation",
            "expected_delegation_revision": exact_delegation.revision,
            "operation_id": operation_id,
            "prospective_allowance_ordinal": exact_delegation.next_allowance_ordinal,
            "operation_request_commitment": operation_request_commitment,
            "resource_reference": resource_reference,
            "principal_class": "current_user",
            "computer_output_flow_id": SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
            "presenter_session_id": presenter_session_id,
            "presenter_nonce": presenter_nonce,
            "issued_at": issued_at,
            "expires_at": expires_at,
            "request": exact_request.payload,
        },
        contract_id=exact_request.contract_id,
    )
    validate_sequential_computer_operation_approval_plan_delegation(
        plan,
        delegation=exact_delegation,
        presenter_session_expires_at=presenter_session_expires_at,
    )
    return plan


def validate_sequential_computer_operation_approval_plan_payload(
    value: Any,
    *,
    contract_id: str,
) -> Mapping[str, Any]:
    value = strict_json_snapshot(value, "computer operation approval plan")
    remote = isinstance(value, Mapping) and value.get("schema_id") == REMOTE_COMPUTER_PLAN_SCHEMA_ID
    payload = exact_object(
        value,
        _PLAN_FIELDS | ({"remote_channel"} if remote else set()),
        "computer operation approval plan",
    )
    schema(
        payload,
        REMOTE_COMPUTER_PLAN_SCHEMA_ID
        if remote
        else SEQUENTIAL_COMPUTER_OPERATION_APPROVAL_PLAN_SCHEMA_ID,
    )
    if remote:
        require_remote_approval_context(payload["remote_channel"])
        uuid("presenter_session_id", payload["presenter_session_id"])
    for field_name in (
        "approval_id",
        "invocation_id",
        "job_id",
        "run_id",
        "delegation_id",
        "worker_generation_id",
        "operation_id",
        "resource_reference",
    ):
        uuid(field_name, payload[field_name])
    integer("callback_ordinal", payload["callback_ordinal"], minimum=1)
    integer("predicate_ordinal", payload["predicate_ordinal"], minimum=1, maximum=16)
    literal("approval_requirement", payload["approval_requirement"], "per_operation")
    integer(
        "expected_delegation_revision",
        payload["expected_delegation_revision"],
        minimum=1,
    )
    integer(
        "prospective_allowance_ordinal",
        payload["prospective_allowance_ordinal"],
        minimum=1,
        maximum=MAX_EXACT_INTEGER,
    )
    _require_hmac_sha256(
        "operation_request_commitment",
        payload["operation_request_commitment"],
    )
    literal("principal_class", payload["principal_class"], "current_user")
    literal(
        "computer_output_flow_id",
        payload["computer_output_flow_id"],
        SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
    )
    _require_optional_uuid("presenter_session_id", payload["presenter_session_id"])
    _require_nonce("presenter_nonce", payload["presenter_nonce"])
    issued = _time("issued_at", payload["issued_at"])
    expires = _time("expires_at", payload["expires_at"])
    if (
        not issued + timedelta(seconds=1)
        <= expires
        <= issued + timedelta(seconds=SEQUENTIAL_COMPUTER_OPERATION_APPROVAL_LIFETIME_SECONDS)
    ):
        raise SequentialComputerOperationApprovalValidationError(
            "operation approval lifetime must be between one and 300 seconds."
        )
    request = _request_from_payload(payload["request"], contract_id=contract_id)
    payload["request"] = request.payload
    envelope = {
        "canonical_json_protocol": CANONICAL_JSON_PROTOCOL,
        "digest_protocol": SEQUENTIAL_COMPUTER_OPERATION_APPROVAL_COMMITMENT_PROTOCOL,
        "operation_approval_plan": payload,
    }
    canonical_limit(
        envelope,
        maximum=SEQUENTIAL_COMPUTER_OPERATION_APPROVAL_MAX_PLAN_OR_PACKET_BYTES,
        label="computer operation approval plan envelope",
    )
    return freeze(payload)


def validate_sequential_computer_operation_approval_plan_delegation(
    plan: SequentialComputerOperationApprovalPlan,
    *,
    delegation: SequentialRunDelegation,
    presenter_session_expires_at: str | None = None,
) -> None:
    exact_plan = _revalidate_plan(plan)
    exact_delegation = _revalidate_delegation(delegation)
    payload = exact_plan.payload
    _require_t0_delegation(exact_delegation, observed_at=payload["issued_at"])
    _require_presenter_session_expiry_pair(
        presenter_session_id=payload["presenter_session_id"],
        presenter_session_expires_at=presenter_session_expires_at,
    )
    scope = exact_delegation.scope.payload
    comparisons = (
        (payload.get("remote_channel"), scope.get("remote_channel")),
        (payload["invocation_id"], scope["invocation_id"]),
        (payload["job_id"], scope["job_id"]),
        (payload["run_id"], scope["run_id"]),
        (payload["delegation_id"], scope["delegation_id"]),
        (payload["expected_delegation_revision"], exact_delegation.revision),
        (
            payload["prospective_allowance_ordinal"],
            exact_delegation.next_allowance_ordinal,
        ),
        (payload["computer_output_flow_id"], scope["computer_output_flow_id"]),
        (
            payload["expires_at"],
            sequential_computer_operation_approval_expires_at(
                issued_at=payload["issued_at"],
                delegation_expires_at=scope["expires_at"],
                presenter_session_expires_at=presenter_session_expires_at,
            ),
        ),
    )
    if any(left != right for left, right in comparisons):
        raise SequentialComputerOperationApprovalValidationError(
            "operation approval plan does not match its delegation."
        )
    if payload["predicate_ordinal"] > scope["predicate_count"]:
        raise SequentialComputerOperationApprovalValidationError(
            "operation approval predicate ordinal exceeds the sealed predicate count."
        )


def sequential_computer_operation_approval_expires_at(
    *,
    issued_at: str,
    delegation_expires_at: str,
    presenter_session_expires_at: str | None = None,
) -> str:
    issued = _time("issued_at", issued_at)
    delegation_expires = _time("delegation_expires_at", delegation_expires_at)
    candidates = [
        issued + timedelta(seconds=SEQUENTIAL_COMPUTER_OPERATION_APPROVAL_LIFETIME_SECONDS),
        delegation_expires,
    ]
    if presenter_session_expires_at is not None:
        candidates.append(_time("presenter_session_expires_at", presenter_session_expires_at))
    expires = min(candidates)
    if expires < issued + timedelta(seconds=1):
        raise SequentialComputerOperationApprovalValidationError(
            "operation approval expiry must be at least one second after issuance."
        )
    return expires.strftime("%Y-%m-%dT%H:%M:%SZ")


def sequential_computer_operation_approval_plan_commitment(
    plan: SequentialComputerOperationApprovalPlan,
    *,
    challenge_token: str,
) -> str:
    exact_plan = _revalidate_plan(plan)
    token_bytes = _decode_challenge_token(challenge_token)
    return (
        "hmac-sha256:"
        + hmac.digest(
            token_bytes,
            canonical_json_bytes(exact_plan.commitment_envelope()),
            "sha256",
        ).hex()
    )


def sequential_computer_operation_approval_plan_commitment_matches(
    plan: SequentialComputerOperationApprovalPlan,
    *,
    challenge_token: str,
    approval_plan_commitment: str,
) -> bool:
    expected = _require_hmac_sha256(
        "approval_plan_commitment",
        approval_plan_commitment,
    )
    computed = sequential_computer_operation_approval_plan_commitment(
        plan,
        challenge_token=challenge_token,
    )
    return _commitments_equal(computed, expected)


def sequential_computer_operation_approval_fingerprint(
    approval_plan_commitment: str,
) -> str:
    commitment = _require_hmac_sha256(
        "approval_plan_commitment",
        approval_plan_commitment,
    )
    return commitment.removeprefix("hmac-sha256:")[:16]


def build_sequential_computer_operation_approval_packet(
    plan: SequentialComputerOperationApprovalPlan,
    *,
    challenge_token: str,
) -> SequentialComputerOperationApprovalPacket:
    exact_plan = _revalidate_plan(plan)
    commitment = sequential_computer_operation_approval_plan_commitment(
        exact_plan,
        challenge_token=challenge_token,
    )
    return SequentialComputerOperationApprovalPacket(
        schema_id=REMOTE_COMPUTER_PACKET_SCHEMA_ID
        if "remote_channel" in exact_plan.payload
        else SEQUENTIAL_COMPUTER_OPERATION_APPROVAL_PACKET_SCHEMA_ID,
        plan=exact_plan,
        approval_plan_commitment=commitment,
        fingerprint=sequential_computer_operation_approval_fingerprint(commitment),
    )


def validate_sequential_computer_operation_approval_packet_commitments(
    packet: SequentialComputerOperationApprovalPacket,
    *,
    challenge_token: str,
) -> None:
    exact_packet = _revalidate_packet(packet)
    plan = exact_packet.plan
    if not sequential_computer_operation_approval_plan_commitment_matches(
        plan,
        challenge_token=challenge_token,
        approval_plan_commitment=exact_packet.approval_plan_commitment,
    ):
        raise SequentialComputerOperationApprovalValidationError(
            "operation approval packet does not match its plan commitment."
        )
    payload = plan.payload
    if not sequential_run_computer_operation_request_commitment_matches(
        challenge_token=challenge_token,
        operation_id=payload["operation_id"],
        delegation_id=payload["delegation_id"],
        allowance_ordinal=payload["prospective_allowance_ordinal"],
        request=plan.request,
        operation_request_commitment=payload["operation_request_commitment"],
    ):
        raise SequentialComputerOperationApprovalValidationError(
            "operation approval packet does not match its request commitment."
        )


def _require_t0_delegation(
    delegation: SequentialRunDelegation,
    *,
    observed_at: str,
) -> None:
    if delegation.state is not SequentialRunDelegationState.ACTIVE:
        raise SequentialComputerOperationApprovalValidationError(
            "T0 requires an active delegation."
        )
    if delegation.active_operation_id is not None:
        raise SequentialComputerOperationApprovalValidationError(
            "T0 requires no active computer operation."
        )
    if delegation.allowance_reserved >= delegation.scope.allowance_total:
        raise SequentialComputerOperationApprovalValidationError(
            "T0 requires remaining computer allowance."
        )
    observed = _time("observed_at", observed_at)
    if observed < _time("state_changed_at", delegation.state_changed_at):
        raise SequentialComputerOperationApprovalValidationError(
            "T0 host time cannot move backwards."
        )
    if observed >= _time("delegation_expires_at", delegation.scope.expires_at):
        raise SequentialComputerOperationApprovalValidationError(
            "expired delegation cannot create an operation approval."
        )


def _require_presenter_session_expiry_pair(
    *,
    presenter_session_id: str | None,
    presenter_session_expires_at: str | None,
) -> None:
    session_id = _require_optional_uuid("presenter_session_id", presenter_session_id)
    if (session_id is None) != (presenter_session_expires_at is None):
        raise SequentialComputerOperationApprovalValidationError(
            "presenter session id and expiry must appear together."
        )
    if presenter_session_expires_at is not None:
        timestamp("presenter_session_expires_at", presenter_session_expires_at)


def _presenter_pair(presenter_session_id: str | None, *, remote=False) -> tuple[str, str]:
    if remote:
        uuid("presenter_session_id", presenter_session_id)
        return REMOTE_RUN_PRESENTER_ID, REMOTE_RUN_APPROVAL_METHOD
    if presenter_session_id is None:
        return (
            SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID,
            SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD,
        )
    return (
        SEQUENTIAL_RUN_COMPUTER_WEB_PRESENTER_ID,
        SEQUENTIAL_RUN_COMPUTER_WEB_APPROVAL_METHOD,
    )


def _revalidate_plan(
    value: Any,
) -> SequentialComputerOperationApprovalPlan:
    if type(value) is not SequentialComputerOperationApprovalPlan:
        raise SequentialComputerOperationApprovalValidationError(
            "operation approval plan is not exact."
        )
    snapshot = SequentialComputerOperationApprovalPlan(
        value.payload,
        contract_id=value.contract_id,
    )
    if snapshot != value:
        raise SequentialComputerOperationApprovalValidationError(
            "operation approval plan is invalid."
        )
    return value


def _revalidate_packet(
    value: Any,
) -> SequentialComputerOperationApprovalPacket:
    if type(value) is not SequentialComputerOperationApprovalPacket:
        raise SequentialComputerOperationApprovalValidationError(
            "operation approval packet is not exact."
        )
    snapshot = SequentialComputerOperationApprovalPacket.from_payload(
        value.payload,
        contract_id=value.plan.contract_id,
    )
    if snapshot != value:
        raise SequentialComputerOperationApprovalValidationError(
            "operation approval packet is invalid."
        )
    return value


def _revalidate_delegation(value: Any) -> SequentialRunDelegation:
    if type(value) is not SequentialRunDelegation:
        raise SequentialComputerOperationApprovalValidationError("delegation is not exact.")
    try:
        snapshot = SequentialRunDelegation.from_payload(value.to_payload())
    except Exception as exc:
        raise SequentialComputerOperationApprovalValidationError("delegation is invalid.") from exc
    if snapshot != value:
        raise SequentialComputerOperationApprovalValidationError("delegation is invalid.")
    return value


def _revalidate_request(value: Any) -> ComputerExecutionRequest:
    if type(value) is not ComputerExecutionRequest:
        raise SequentialComputerOperationApprovalValidationError("computer request is not exact.")
    snapshot = _request_from_payload(value.payload, contract_id=value.contract_id)
    if snapshot != value:
        raise SequentialComputerOperationApprovalValidationError("computer request is invalid.")
    return value


def _request_from_payload(value: Any, *, contract_id: str) -> ComputerExecutionRequest:
    try:
        return ComputerExecutionRequest.from_payload(value, contract_id=contract_id)
    except ComputerExecutionContractValidationError as exc:
        raise SequentialComputerOperationApprovalValidationError(
            "computer operation approval request is invalid."
        ) from exc


def _require_optional_uuid(field_name: str, value: Any) -> str | None:
    return None if value is None else uuid(field_name, value)


def _require_hmac_sha256(field_name: str, value: Any) -> str:
    if type(value) is not str or _HMAC_SHA256_PATTERN.fullmatch(value) is None:
        raise SequentialComputerOperationApprovalValidationError(
            f"{field_name} must be a canonical HMAC-SHA-256 commitment."
        )
    return value


def _require_fingerprint(value: Any) -> str:
    if type(value) is not str or _FINGERPRINT_PATTERN.fullmatch(value) is None:
        raise SequentialComputerOperationApprovalValidationError(
            "approval fingerprint must be 16 lowercase hexadecimal characters."
        )
    return value


def _require_nonce(field_name: str, value: Any) -> str:
    if type(value) is not str or _NONCE_PATTERN.fullmatch(value) is None:
        raise SequentialComputerOperationApprovalValidationError(
            f"{field_name} must be canonical 32-byte base64url."
        )
    try:
        decoded = base64.b64decode(value + "=", altchars=b"-_", validate=True)
    except (binascii.Error, UnicodeEncodeError, ValueError) as exc:
        raise SequentialComputerOperationApprovalValidationError(
            f"{field_name} must be canonical 32-byte base64url."
        ) from exc
    canonical = base64.urlsafe_b64encode(decoded).rstrip(b"=").decode("ascii")
    if len(decoded) != 32 or canonical != value:
        raise SequentialComputerOperationApprovalValidationError(
            f"{field_name} must be canonical 32-byte base64url."
        )
    return value


def _decode_challenge_token(value: Any) -> bytes:
    _require_nonce("challenge_token", value)
    return base64.b64decode(value + "=", altchars=b"-_", validate=True)


def _commitments_equal(left: str, right: str) -> bool:
    return hmac.compare_digest(
        bytes.fromhex(left.removeprefix("hmac-sha256:")),
        bytes.fromhex(right.removeprefix("hmac-sha256:")),
    )


def _time(field_name: str, value: Any) -> datetime:
    timestamp(field_name, value)
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)


def _optional_time(field_name: str, value: Any) -> datetime | None:
    return None if value is None else _time(field_name, value)
