"""Transient ADR-125 plans and packets for constructed sequential responses."""

from __future__ import annotations

import hmac
import secrets
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, final

from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_plan_validation import (
    SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_DISPLAYED_PLAN_SCHEMA_ID,
    SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_PLAN_COMMITMENT_PROTOCOL,
    SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_PREPARE_REQUEST_SCHEMA_ID,
    SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_WARNING_ID,
    SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_WARNING_TEXT,
    validate_sequential_run_response_construction_displayed_plan_payload,
    validate_sequential_run_response_construction_prepare_request_payload,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenge_plans import (
    _validate_predicates_against_descriptor,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenge_primitives import (
    SEQUENTIAL_RUN_MAX_CHALLENGE_PACKET_BYTES,
    SEQUENTIAL_RUN_MAX_INITIAL_APPROVAL_DECISION_BYTES,
    SEQUENTIAL_RUN_MAX_PREPARE_RESULT_BYTES,
    SEQUENTIAL_RUN_PRINCIPAL_CLASS,
    SequentialRunApprovalDecisionValue,
    SequentialRunChallengeToken,
    SequentialRunChallengeValidationError,
    _fingerprint,
    _hmac_bytes,
    _hmac_sha256,
    _parse_descriptor,
    _parse_enum,
    _require_exact_type,
    _revalidate_descriptor,
    _token,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_contract_primitives import (
    canonical_limit,
    exact_object,
    freeze,
    literal,
    strict_json_snapshot,
    uuid,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.capabilities.contract_primitives import CANONICAL_JSON_PROTOCOL
from branespace.kernel.domain.computer.resources.resource_descriptors import (
    ComputerResourceDescriptor,
)

__all__ = (
    "SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_APPROVAL_DECISION_SCHEMA_ID",
    "SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_CHALLENGE_PACKET_SCHEMA_ID",
    "SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_DISPLAYED_PLAN_SCHEMA_ID",
    "SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_PLAN_COMMITMENT_PROTOCOL",
    "SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_PREPARE_REQUEST_SCHEMA_ID",
    "SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_PREPARE_RESULT_SCHEMA_ID",
    "SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_WARNING_ID",
    "SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_WARNING_TEXT",
    "SequentialRunResponseConstructionApprovalDecision",
    "SequentialRunResponseConstructionChallengePacket",
    "SequentialRunResponseConstructionDisplayedPlan",
    "SequentialRunResponseConstructionPrepareRequest",
    "SequentialRunResponseConstructionPrepareResult",
    "build_sequential_run_response_construction_prepare_result",
    "new_sequential_run_response_construction_challenge_packet",
    "parse_sequential_run_response_construction_approval_decision",
    "parse_sequential_run_response_construction_challenge_packet",
    "parse_sequential_run_response_construction_displayed_plan",
    "parse_sequential_run_response_construction_prepare_request",
    "parse_sequential_run_response_construction_prepare_result",
    "sequential_run_response_construction_cli_approval_phrase",
    "sequential_run_response_construction_cli_approval_phrase_matches",
    "sequential_run_response_construction_plan_commitment",
    "sequential_run_response_construction_plan_commitment_matches",
    "sequential_run_response_construction_plan_fingerprint",
    "validate_sequential_run_response_construction_displayed_plan_payload",
    "validate_sequential_run_response_construction_prepare_request_payload",
)

SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_CHALLENGE_PACKET_SCHEMA_ID = (
    "agent.run.challenge_packet.sequential_trusted_host.v2"
)
SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_PREPARE_RESULT_SCHEMA_ID = (
    "agent.run.prepare_result.sequential_trusted_host.v2"
)
SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_APPROVAL_DECISION_SCHEMA_ID = (
    "agent.run.approval_decision.sequential_trusted_host.v2"
)
_PACKET_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "challenge_id",
        "challenge_token",
        "safe_computer_resource_descriptor",
        "prepare_request",
    }
)
_RESULT_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "challenge_packet",
        "plan",
        "plan_commitment",
        "fingerprint",
    }
)
_DECISION_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "challenge_packet",
        "decision",
        "presenter_proof",
    }
)


@final
@dataclass(frozen=True, slots=True, repr=False)
class SequentialRunResponseConstructionPrepareRequest:
    payload: Mapping[str, Any] = field(repr=False)

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_sequential_run_response_construction_prepare_request_payload(self.payload),
        )

    def __repr__(self) -> str:
        return "<SequentialRunResponseConstructionPrepareRequest>"


@final
@dataclass(frozen=True, slots=True, repr=False)
class SequentialRunResponseConstructionDisplayedPlan:
    payload: Mapping[str, Any] = field(repr=False)

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_sequential_run_response_construction_displayed_plan_payload(self.payload),
        )

    @property
    def commitment_envelope(self) -> Mapping[str, Any]:
        return freeze(
            {
                "canonical_json_protocol": CANONICAL_JSON_PROTOCOL,
                "digest_protocol": (SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_PLAN_COMMITMENT_PROTOCOL),
                "plan": self.payload,
            }
        )

    def __repr__(self) -> str:
        return "<SequentialRunResponseConstructionDisplayedPlan>"


@final
@dataclass(frozen=True, slots=True, repr=False)
class SequentialRunResponseConstructionChallengePacket:
    challenge_id: str
    challenge_token: SequentialRunChallengeToken = field(repr=False)
    safe_computer_resource_descriptor: ComputerResourceDescriptor = field(repr=False)
    prepare_request: SequentialRunResponseConstructionPrepareRequest = field(repr=False)
    schema_id: str = SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_CHALLENGE_PACKET_SCHEMA_ID
    schema_version: int = 2

    def __post_init__(self) -> None:
        _schema_v2(
            {"schema_id": self.schema_id, "schema_version": self.schema_version},
            SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_CHALLENGE_PACKET_SCHEMA_ID,
        )
        uuid("challenge_id", self.challenge_id)
        _require_exact_type(
            "challenge_token",
            self.challenge_token,
            SequentialRunChallengeToken,
        )
        _require_exact_type(
            "safe_computer_resource_descriptor",
            self.safe_computer_resource_descriptor,
            ComputerResourceDescriptor,
        )
        _require_exact_type(
            "prepare_request",
            self.prepare_request,
            SequentialRunResponseConstructionPrepareRequest,
        )
        descriptor = _revalidate_descriptor(self.safe_computer_resource_descriptor)
        request = self.prepare_request.payload
        if (
            descriptor.principal_class != SEQUENTIAL_RUN_PRINCIPAL_CLASS
            or descriptor.trust_class != "trusted_host"
            or descriptor.containment != "none"
        ):
            raise SequentialRunChallengeValidationError(
                "challenge packet requires a trusted current-user resource without containment."
            )
        if descriptor.resource_reference != request["resource_reference"]:
            raise SequentialRunChallengeValidationError(
                "challenge descriptor and prepare request resources differ."
            )
        _validate_predicates_against_descriptor(
            request["computer_predicates"],
            cwd=request["computer_cwd"],
            allowance=request["computer_allowance"],
            descriptor=descriptor,
        )
        canonical_limit(
            self.to_transport_payload(),
            maximum=SEQUENTIAL_RUN_MAX_CHALLENGE_PACKET_BYTES,
            label="response-construction challenge packet",
        )

    def to_transport_payload(self) -> Mapping[str, Any]:
        return freeze(
            {
                "schema_id": self.schema_id,
                "schema_version": self.schema_version,
                "challenge_id": self.challenge_id,
                "challenge_token": self.challenge_token.to_transport_value(),
                "safe_computer_resource_descriptor": (
                    self.safe_computer_resource_descriptor.payload
                ),
                "prepare_request": self.prepare_request.payload,
            }
        )

    def __repr__(self) -> str:
        return "<SequentialRunResponseConstructionChallengePacket token=redacted>"


@final
@dataclass(frozen=True, slots=True, repr=False)
class SequentialRunResponseConstructionPrepareResult:
    challenge_packet: SequentialRunResponseConstructionChallengePacket = field(repr=False)
    plan: SequentialRunResponseConstructionDisplayedPlan = field(repr=False)
    plan_commitment: str
    fingerprint: str
    schema_id: str = SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_PREPARE_RESULT_SCHEMA_ID
    schema_version: int = 2

    def __post_init__(self) -> None:
        _schema_v2(
            {"schema_id": self.schema_id, "schema_version": self.schema_version},
            SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_PREPARE_RESULT_SCHEMA_ID,
        )
        _require_exact_type(
            "challenge_packet",
            self.challenge_packet,
            SequentialRunResponseConstructionChallengePacket,
        )
        _require_exact_type(
            "plan",
            self.plan,
            SequentialRunResponseConstructionDisplayedPlan,
        )
        _hmac_sha256("plan_commitment", self.plan_commitment)
        _fingerprint(self.fingerprint)
        _validate_response_construction_packet_plan_correlation(
            self.challenge_packet,
            self.plan,
        )
        if not sequential_run_response_construction_plan_commitment_matches(
            self.plan,
            challenge_token=self.challenge_packet.challenge_token,
            plan_commitment=self.plan_commitment,
        ):
            raise SequentialRunChallengeValidationError(
                "plan commitment does not match the token and plan."
            )
        if self.fingerprint != sequential_run_response_construction_plan_fingerprint(
            self.plan_commitment
        ):
            raise SequentialRunChallengeValidationError(
                "fingerprint does not match the plan commitment."
            )
        canonical_limit(
            self.to_transport_payload(),
            maximum=SEQUENTIAL_RUN_MAX_PREPARE_RESULT_BYTES,
            label="response-construction prepare result",
        )

    def to_transport_payload(self) -> Mapping[str, Any]:
        return freeze(
            {
                "schema_id": self.schema_id,
                "schema_version": self.schema_version,
                "challenge_packet": self.challenge_packet.to_transport_payload(),
                "plan": self.plan.payload,
                "plan_commitment": self.plan_commitment,
                "fingerprint": self.fingerprint,
            }
        )

    def __repr__(self) -> str:
        return "<SequentialRunResponseConstructionPrepareResult token=redacted>"


@final
@dataclass(frozen=True, slots=True, repr=False)
class SequentialRunResponseConstructionApprovalDecision:
    challenge_packet: SequentialRunResponseConstructionChallengePacket = field(repr=False)
    decision: SequentialRunApprovalDecisionValue
    presenter_proof: None = None
    schema_id: str = SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_APPROVAL_DECISION_SCHEMA_ID
    schema_version: int = 2

    def __post_init__(self) -> None:
        _schema_v2(
            {"schema_id": self.schema_id, "schema_version": self.schema_version},
            SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_APPROVAL_DECISION_SCHEMA_ID,
        )
        _require_exact_type(
            "challenge_packet",
            self.challenge_packet,
            SequentialRunResponseConstructionChallengePacket,
        )
        object.__setattr__(
            self,
            "decision",
            _parse_enum("decision", self.decision, SequentialRunApprovalDecisionValue),
        )
        if self.presenter_proof is not None:
            raise SequentialRunChallengeValidationError(
                "presenter_proof is unavailable in the CLI-only domain slice."
            )
        if self.challenge_packet.prepare_request.payload["presenter_session_id"] is not None:
            raise SequentialRunChallengeValidationError(
                "the CLI approval decision requires a null presenter session."
            )
        canonical_limit(
            self.to_transport_payload(),
            maximum=SEQUENTIAL_RUN_MAX_INITIAL_APPROVAL_DECISION_BYTES,
            label="initial response-construction approval decision",
        )

    def to_transport_payload(self) -> Mapping[str, Any]:
        return freeze(
            {
                "schema_id": self.schema_id,
                "schema_version": self.schema_version,
                "challenge_packet": self.challenge_packet.to_transport_payload(),
                "decision": self.decision.value,
                "presenter_proof": None,
            }
        )

    def __repr__(self) -> str:
        return (
            "<SequentialRunResponseConstructionApprovalDecision "
            f"decision={self.decision.value} token=redacted>"
        )


def parse_sequential_run_response_construction_prepare_request(
    value: Any,
) -> SequentialRunResponseConstructionPrepareRequest:
    return SequentialRunResponseConstructionPrepareRequest(value)


def parse_sequential_run_response_construction_displayed_plan(
    value: Any,
) -> SequentialRunResponseConstructionDisplayedPlan:
    return SequentialRunResponseConstructionDisplayedPlan(value)


def parse_sequential_run_response_construction_challenge_packet(
    value: Any,
) -> SequentialRunResponseConstructionChallengePacket:
    payload = exact_object(
        strict_json_snapshot(value, "response-construction challenge packet"),
        _PACKET_FIELDS,
        "response-construction challenge packet",
    )
    return SequentialRunResponseConstructionChallengePacket(
        schema_id=payload["schema_id"],
        schema_version=payload["schema_version"],
        challenge_id=payload["challenge_id"],
        challenge_token=SequentialRunChallengeToken.from_transport_value(
            payload["challenge_token"]
        ),
        safe_computer_resource_descriptor=_parse_descriptor(
            payload["safe_computer_resource_descriptor"]
        ),
        prepare_request=SequentialRunResponseConstructionPrepareRequest(payload["prepare_request"]),
    )


def parse_sequential_run_response_construction_prepare_result(
    value: Any,
) -> SequentialRunResponseConstructionPrepareResult:
    payload = exact_object(
        strict_json_snapshot(value, "response-construction prepare result"),
        _RESULT_FIELDS,
        "response-construction prepare result",
    )
    return SequentialRunResponseConstructionPrepareResult(
        schema_id=payload["schema_id"],
        schema_version=payload["schema_version"],
        challenge_packet=parse_sequential_run_response_construction_challenge_packet(
            payload["challenge_packet"]
        ),
        plan=SequentialRunResponseConstructionDisplayedPlan(payload["plan"]),
        plan_commitment=payload["plan_commitment"],
        fingerprint=payload["fingerprint"],
    )


def parse_sequential_run_response_construction_approval_decision(
    value: Any,
    *,
    expected_challenge_id: str | None = None,
) -> SequentialRunResponseConstructionApprovalDecision:
    payload = exact_object(
        strict_json_snapshot(value, "response-construction approval decision"),
        _DECISION_FIELDS,
        "response-construction approval decision",
    )
    decision = SequentialRunResponseConstructionApprovalDecision(
        schema_id=payload["schema_id"],
        schema_version=payload["schema_version"],
        challenge_packet=parse_sequential_run_response_construction_challenge_packet(
            payload["challenge_packet"]
        ),
        decision=_parse_enum(
            "decision",
            payload["decision"],
            SequentialRunApprovalDecisionValue,
        ),
        presenter_proof=payload["presenter_proof"],
    )
    if expected_challenge_id is not None and (
        uuid("expected_challenge_id", expected_challenge_id)
        != decision.challenge_packet.challenge_id
    ):
        raise SequentialRunChallengeValidationError("path and packet challenge ids must match.")
    return decision


def new_sequential_run_response_construction_challenge_packet(
    *,
    challenge_id: str,
    safe_computer_resource_descriptor: ComputerResourceDescriptor,
    prepare_request: SequentialRunResponseConstructionPrepareRequest,
    challenge_token: SequentialRunChallengeToken | None = None,
    random_bytes: Callable[[int], bytes] = secrets.token_bytes,
) -> SequentialRunResponseConstructionChallengePacket:
    token = (
        SequentialRunChallengeToken.generate(random_bytes)
        if challenge_token is None
        else challenge_token
    )
    return SequentialRunResponseConstructionChallengePacket(
        challenge_id=challenge_id,
        challenge_token=token,
        safe_computer_resource_descriptor=safe_computer_resource_descriptor,
        prepare_request=prepare_request,
    )


def build_sequential_run_response_construction_prepare_result(
    packet: SequentialRunResponseConstructionChallengePacket,
    plan: SequentialRunResponseConstructionDisplayedPlan,
) -> SequentialRunResponseConstructionPrepareResult:
    _require_exact_type(
        "packet",
        packet,
        SequentialRunResponseConstructionChallengePacket,
    )
    _require_exact_type(
        "plan",
        plan,
        SequentialRunResponseConstructionDisplayedPlan,
    )
    commitment = sequential_run_response_construction_plan_commitment(
        plan,
        challenge_token=packet.challenge_token,
    )
    return SequentialRunResponseConstructionPrepareResult(
        challenge_packet=packet,
        plan=plan,
        plan_commitment=commitment,
        fingerprint=sequential_run_response_construction_plan_fingerprint(commitment),
    )


def sequential_run_response_construction_plan_commitment(
    plan: SequentialRunResponseConstructionDisplayedPlan,
    *,
    challenge_token: SequentialRunChallengeToken | str,
) -> str:
    _require_exact_type(
        "plan",
        plan,
        SequentialRunResponseConstructionDisplayedPlan,
    )
    token = _token(challenge_token)
    digest = token._hmac_sha256(canonical_json_bytes(plan.commitment_envelope)).hex()
    return f"hmac-sha256:{digest}"


def sequential_run_response_construction_plan_commitment_matches(
    plan: SequentialRunResponseConstructionDisplayedPlan,
    *,
    challenge_token: SequentialRunChallengeToken | str,
    plan_commitment: str,
) -> bool:
    exact_commitment = _hmac_sha256("plan_commitment", plan_commitment)
    computed = sequential_run_response_construction_plan_commitment(
        plan,
        challenge_token=challenge_token,
    )
    return hmac.compare_digest(_hmac_bytes(computed), _hmac_bytes(exact_commitment))


def sequential_run_response_construction_plan_fingerprint(plan_commitment: str) -> str:
    commitment = _hmac_sha256("plan_commitment", plan_commitment)
    return commitment[len("hmac-sha256:") :][:16]


def sequential_run_response_construction_cli_approval_phrase(
    plan_commitment: str,
) -> str:
    return f"run {sequential_run_response_construction_plan_fingerprint(plan_commitment)}"


def sequential_run_response_construction_cli_approval_phrase_matches(
    plan_commitment: str,
    phrase: Any,
) -> bool:
    expected = sequential_run_response_construction_cli_approval_phrase(plan_commitment)
    return type(phrase) is str and phrase == expected


def _schema_v2(payload: Mapping[str, Any], schema_id: str) -> None:
    literal("schema_id", payload["schema_id"], schema_id)
    literal("schema_version", payload["schema_version"], 2)


def _validate_response_construction_packet_plan_correlation(
    packet: SequentialRunResponseConstructionChallengePacket,
    plan: SequentialRunResponseConstructionDisplayedPlan,
) -> None:
    _require_exact_type(
        "packet",
        packet,
        SequentialRunResponseConstructionChallengePacket,
    )
    _require_exact_type(
        "plan",
        plan,
        SequentialRunResponseConstructionDisplayedPlan,
    )
    prepare = packet.prepare_request.payload
    displayed = plan.payload
    descriptor = _revalidate_descriptor(packet.safe_computer_resource_descriptor)
    pairs = (
        (packet.challenge_id, displayed["challenge_id"]),
        (prepare["agent_provider_id"], displayed["agent_provider_id"]),
        (prepare["model_provider_id"], displayed["model_provider_id"]),
        (prepare["model_id"], displayed["model_id"]),
        (prepare["presenter_session_id"], displayed["presenter_session_id"]),
        (prepare["memory_mode"], displayed["memory_mode"]),
        (prepare["memory_recall_provider_id"], displayed["memory_recall_provider_id"]),
        (
            prepare["memory_observe_provider_id"],
            displayed["memory_observe_provider_id"],
        ),
        (prepare["memory_scope_id"], displayed["memory_scope_id"]),
        (prepare["resource_reference"], displayed["resource_reference"]),
        (prepare["computer_cwd"], displayed["computer_cwd"]),
        (prepare["computer_predicates"], displayed["computer_predicates"]),
        (prepare["computer_allowance"], displayed["computer_allowance"]),
        (
            prepare["delegation_lifetime_seconds"],
            displayed["delegation_lifetime_seconds"],
        ),
        (prepare["request"], displayed["request"]),
        (
            prepare["response_construction_selection"],
            displayed["response_construction"]["selection"],
        ),
        (descriptor.resource_reference, displayed["resource_reference"]),
        (descriptor.descriptor_digest, displayed["resource_descriptor_digest"]),
        (descriptor.principal_class, displayed["principal_class"]),
    )
    if any(left != right for left, right in pairs):
        raise SequentialRunChallengeValidationError(
            "challenge packet and displayed plan do not correlate."
        )
    if descriptor.trust_class != "trusted_host" or descriptor.containment != "none":
        raise SequentialRunChallengeValidationError(
            "sequential Run requires a trusted-host resource without containment."
        )
    _validate_predicates_against_descriptor(
        displayed["computer_predicates"],
        cwd=displayed["computer_cwd"],
        allowance=displayed["computer_allowance"],
        descriptor=descriptor,
    )


def _validate_response_construction_decision_prepare_result(
    decision: SequentialRunResponseConstructionApprovalDecision,
    prepare_result: SequentialRunResponseConstructionPrepareResult,
) -> None:
    _require_exact_type(
        "decision",
        decision,
        SequentialRunResponseConstructionApprovalDecision,
    )
    _require_exact_type(
        "prepare_result",
        prepare_result,
        SequentialRunResponseConstructionPrepareResult,
    )
    decision_packet = decision.challenge_packet
    result_packet = prepare_result.challenge_packet
    if decision_packet.challenge_token != result_packet.challenge_token:
        raise SequentialRunChallengeValidationError(
            "approval decision and prepare result packets differ."
        )
    decision_payload = dict(decision_packet.to_transport_payload())
    result_payload = dict(result_packet.to_transport_payload())
    decision_payload.pop("challenge_token")
    result_payload.pop("challenge_token")
    if decision_payload != result_payload:
        raise SequentialRunChallengeValidationError(
            "approval decision and prepare result packets differ."
        )
