"""Transient plans and transport packets for ADR-123 sequential Run approval."""

from __future__ import annotations

import hmac
import secrets
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, final

from branespace.kernel.domain.agent_tools.initial_consent import (
    FUNCTION_TOOL_PLAN_COMMITMENT_PROTOCOL,
    FUNCTION_TOOL_PLAN_SCHEMA_ID,
    FUNCTION_TOOL_PREPARE_REQUEST_SCHEMA_ID,
    function_tool_challenge_schema,
    validate_function_tool_displayed_plan_payload,
    validate_function_tool_packet_plan_correlation,
    validate_function_tool_prepare_request_payload,
)
from branespace.kernel.domain.agents.agent_run_primitives import (
    AGENT_RUN_REQUEST_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_CONTEXTUAL_REQUEST_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_REQUEST_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_REQUEST_SCHEMA_ID_V1,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_REQUEST_SCHEMA_ID_V2,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_REQUEST_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_REQUEST_SCHEMA_ID_V1,
)
from branespace.kernel.domain.agents.sequential_contract_primitives import (
    AgentRunSequentialContractValidationError,
    canonical_limit,
    exact_object,
    freeze,
    schema,
    strict_json_snapshot,
    uuid,
)
from branespace.kernel.domain.agents.sequential_requirements import (
    AGENT_RUN_SEQUENTIAL_CONTEXTUAL_TRUSTED_HOST_EXECUTION_PROFILE,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V2,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V3,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V4,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TRUSTED_HOST_EXECUTION_PROFILE,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V2,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V3,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_TRUSTED_HOST_EXECUTION_PROFILE,
    AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
)
from branespace.kernel.domain.agents.sequential_run_challenge_primitives import (
    _DISPLAYED_PLAN_FIELDS as _DISPLAYED_PLAN_FIELDS,
)
from branespace.kernel.domain.agents.sequential_run_challenge_primitives import (
    _MEMORY_PLAN_FIELDS as _MEMORY_PLAN_FIELDS,
)
from branespace.kernel.domain.agents.sequential_run_challenge_primitives import (
    _MEMORY_PREPARE_FIELDS as _MEMORY_PREPARE_FIELDS,
)
from branespace.kernel.domain.agents.sequential_run_challenge_primitives import (
    _PREPARE_REQUEST_FIELDS as _PREPARE_REQUEST_FIELDS,
)
from branespace.kernel.domain.agents.sequential_run_challenge_primitives import (
    _PREPARE_REQUEST_V1_FIELDS,
    _PREPARE_REQUEST_V2_FIELDS,
    SEQUENTIAL_RUN_APPROVAL_DECISION_SCHEMA_ID,
    SEQUENTIAL_RUN_CHALLENGE_PACKET_SCHEMA_ID,
    SEQUENTIAL_RUN_DISPLAYED_PLAN_SCHEMA_ID,
    SEQUENTIAL_RUN_MAX_CHALLENGE_PACKET_BYTES,
    SEQUENTIAL_RUN_MAX_DISPLAYED_PLAN_ENVELOPE_BYTES,
    SEQUENTIAL_RUN_MAX_INITIAL_APPROVAL_DECISION_BYTES,
    SEQUENTIAL_RUN_MAX_PREPARE_REQUEST_BYTES,
    SEQUENTIAL_RUN_MAX_PREPARE_RESULT_BYTES,
    SEQUENTIAL_RUN_PLAN_COMMITMENT_PROTOCOL,
    SEQUENTIAL_RUN_PREPARE_REQUEST_SCHEMA_ID,
    SEQUENTIAL_RUN_PREPARE_REQUEST_V2_SCHEMA_ID,
    SEQUENTIAL_RUN_PREPARE_RESULT_SCHEMA_ID,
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
    _validate_agent_request,
    _validate_common_displayed_plan_fields,
    _validate_common_prepare_fields,
)
from branespace.kernel.domain.agents.sequential_run_challenge_primitives import (
    _validate_computer_predicates as _validate_computer_predicates,
)
from branespace.kernel.domain.agents.sequential_run_delegations import (
    SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
)
from branespace.kernel.domain.agents.sequential_worker_contracts import (
    validate_agent_run_sequential_computer_plan_payload,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.capabilities.contract_primitives import CANONICAL_JSON_PROTOCOL
from branespace.kernel.domain.computer.resources.resource_descriptors import (
    ComputerResourceDescriptor,
)

__all__ = (
    "SequentialRunApprovalDecision",
    "SequentialRunChallengePacket",
    "SequentialRunDisplayedPlan",
    "SequentialRunPrepareRequest",
    "SequentialRunPrepareResult",
    "build_sequential_run_prepare_result",
    "new_sequential_run_challenge_packet",
    "parse_sequential_run_approval_decision",
    "parse_sequential_run_challenge_packet",
    "parse_sequential_run_displayed_plan",
    "parse_sequential_run_prepare_request",
    "parse_sequential_run_prepare_result",
    "sequential_run_cli_approval_phrase",
    "sequential_run_cli_approval_phrase_matches",
    "sequential_run_plan_commitment",
    "sequential_run_plan_commitment_matches",
    "sequential_run_plan_fingerprint",
    "validate_sequential_run_displayed_plan_payload",
    "validate_sequential_run_prepare_request_payload",
)


@final
@dataclass(frozen=True, slots=True, repr=False)
class SequentialRunPrepareRequest:
    payload: Mapping[str, Any] = field(repr=False)

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_sequential_run_prepare_request_payload(self.payload),
        )

    def __repr__(self) -> str:
        return "<SequentialRunPrepareRequest>"


@final
@dataclass(frozen=True, slots=True, repr=False)
class SequentialRunDisplayedPlan:
    payload: Mapping[str, Any] = field(repr=False)

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_sequential_run_displayed_plan_payload(self.payload),
        )

    @property
    def commitment_envelope(self) -> Mapping[str, Any]:
        return freeze(
            {
                "canonical_json_protocol": CANONICAL_JSON_PROTOCOL,
                "digest_protocol": (
                    FUNCTION_TOOL_PLAN_COMMITMENT_PROTOCOL
                    if self.payload["schema_id"] == FUNCTION_TOOL_PLAN_SCHEMA_ID
                    else SEQUENTIAL_RUN_PLAN_COMMITMENT_PROTOCOL
                ),
                "plan": self.payload,
            }
        )

    def __repr__(self) -> str:
        return "<SequentialRunDisplayedPlan>"


@final
@dataclass(frozen=True, slots=True, repr=False)
class SequentialRunChallengePacket:
    challenge_id: str
    challenge_token: SequentialRunChallengeToken = field(repr=False)
    safe_computer_resource_descriptor: ComputerResourceDescriptor = field(repr=False)
    prepare_request: SequentialRunPrepareRequest = field(repr=False)
    schema_id: str = SEQUENTIAL_RUN_CHALLENGE_PACKET_SCHEMA_ID
    schema_version: int = 1

    def __post_init__(self) -> None:
        _require_exact_type("prepare_request", self.prepare_request, SequentialRunPrepareRequest)
        schema(
            {"schema_id": self.schema_id, "schema_version": self.schema_version},
            function_tool_challenge_schema(
                "challenge_packet",
                function_tools=self.prepare_request.payload["schema_id"]
                == FUNCTION_TOOL_PREPARE_REQUEST_SCHEMA_ID,
                legacy=SEQUENTIAL_RUN_CHALLENGE_PACKET_SCHEMA_ID,
            ),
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
        _require_exact_type("prepare_request", self.prepare_request, SequentialRunPrepareRequest)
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
            label="challenge packet",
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
        return "<SequentialRunChallengePacket token=redacted>"


@final
@dataclass(frozen=True, slots=True, repr=False)
class SequentialRunPrepareResult:
    challenge_packet: SequentialRunChallengePacket = field(repr=False)
    plan: SequentialRunDisplayedPlan = field(repr=False)
    plan_commitment: str
    fingerprint: str
    schema_id: str = SEQUENTIAL_RUN_PREPARE_RESULT_SCHEMA_ID
    schema_version: int = 1

    def __post_init__(self) -> None:
        _require_exact_type("plan", self.plan, SequentialRunDisplayedPlan)
        schema(
            {"schema_id": self.schema_id, "schema_version": self.schema_version},
            function_tool_challenge_schema(
                "prepare_result",
                function_tools=self.plan.payload["schema_id"] == FUNCTION_TOOL_PLAN_SCHEMA_ID,
                legacy=SEQUENTIAL_RUN_PREPARE_RESULT_SCHEMA_ID,
            ),
        )
        _require_exact_type(
            "challenge_packet",
            self.challenge_packet,
            SequentialRunChallengePacket,
        )
        _require_exact_type("plan", self.plan, SequentialRunDisplayedPlan)
        _hmac_sha256("plan_commitment", self.plan_commitment)
        _fingerprint(self.fingerprint)
        _validate_packet_plan_correlation(self.challenge_packet, self.plan)
        if not sequential_run_plan_commitment_matches(
            self.plan,
            challenge_token=self.challenge_packet.challenge_token,
            plan_commitment=self.plan_commitment,
        ):
            raise SequentialRunChallengeValidationError(
                "plan commitment does not match the token and plan."
            )
        if self.fingerprint != sequential_run_plan_fingerprint(self.plan_commitment):
            raise SequentialRunChallengeValidationError(
                "fingerprint does not match the plan commitment."
            )
        canonical_limit(
            self.to_transport_payload(),
            maximum=SEQUENTIAL_RUN_MAX_PREPARE_RESULT_BYTES,
            label="prepare result",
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
        return "<SequentialRunPrepareResult token=redacted>"


@final
@dataclass(frozen=True, slots=True, repr=False)
class SequentialRunApprovalDecision:
    challenge_packet: SequentialRunChallengePacket = field(repr=False)
    decision: SequentialRunApprovalDecisionValue
    presenter_proof: None = None
    schema_id: str = SEQUENTIAL_RUN_APPROVAL_DECISION_SCHEMA_ID
    schema_version: int = 1

    def __post_init__(self) -> None:
        _require_exact_type("challenge_packet", self.challenge_packet, SequentialRunChallengePacket)
        schema(
            {"schema_id": self.schema_id, "schema_version": self.schema_version},
            function_tool_challenge_schema(
                "approval_decision",
                function_tools=self.challenge_packet.prepare_request.payload["schema_id"]
                == FUNCTION_TOOL_PREPARE_REQUEST_SCHEMA_ID,
                legacy=SEQUENTIAL_RUN_APPROVAL_DECISION_SCHEMA_ID,
            ),
        )
        _require_exact_type(
            "challenge_packet",
            self.challenge_packet,
            SequentialRunChallengePacket,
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
            label="initial approval decision",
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
        return f"<SequentialRunApprovalDecision decision={self.decision.value} token=redacted>"


def parse_sequential_run_challenge_packet(value: Any) -> SequentialRunChallengePacket:
    payload = exact_object(
        strict_json_snapshot(value, "challenge packet"),
        frozenset(
            {
                "schema_id",
                "schema_version",
                "challenge_id",
                "challenge_token",
                "safe_computer_resource_descriptor",
                "prepare_request",
            }
        ),
        "challenge packet",
    )
    return SequentialRunChallengePacket(
        schema_id=payload["schema_id"],
        schema_version=payload["schema_version"],
        challenge_id=payload["challenge_id"],
        challenge_token=SequentialRunChallengeToken.from_transport_value(
            payload["challenge_token"]
        ),
        safe_computer_resource_descriptor=_parse_descriptor(
            payload["safe_computer_resource_descriptor"]
        ),
        prepare_request=SequentialRunPrepareRequest(payload["prepare_request"]),
    )


def parse_sequential_run_prepare_request(value: Any) -> SequentialRunPrepareRequest:
    return SequentialRunPrepareRequest(value)


def parse_sequential_run_displayed_plan(value: Any) -> SequentialRunDisplayedPlan:
    return SequentialRunDisplayedPlan(value)


def parse_sequential_run_prepare_result(value: Any) -> SequentialRunPrepareResult:
    payload = exact_object(
        strict_json_snapshot(value, "prepare result"),
        frozenset(
            {
                "schema_id",
                "schema_version",
                "challenge_packet",
                "plan",
                "plan_commitment",
                "fingerprint",
            }
        ),
        "prepare result",
    )
    return SequentialRunPrepareResult(
        schema_id=payload["schema_id"],
        schema_version=payload["schema_version"],
        challenge_packet=parse_sequential_run_challenge_packet(payload["challenge_packet"]),
        plan=SequentialRunDisplayedPlan(payload["plan"]),
        plan_commitment=payload["plan_commitment"],
        fingerprint=payload["fingerprint"],
    )


def parse_sequential_run_approval_decision(
    value: Any,
    *,
    expected_challenge_id: str | None = None,
) -> SequentialRunApprovalDecision:
    payload = exact_object(
        strict_json_snapshot(value, "approval decision"),
        frozenset(
            {
                "schema_id",
                "schema_version",
                "challenge_packet",
                "decision",
                "presenter_proof",
            }
        ),
        "approval decision",
    )
    decision = SequentialRunApprovalDecision(
        schema_id=payload["schema_id"],
        schema_version=payload["schema_version"],
        challenge_packet=parse_sequential_run_challenge_packet(payload["challenge_packet"]),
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


def new_sequential_run_challenge_packet(
    *,
    challenge_id: str,
    safe_computer_resource_descriptor: ComputerResourceDescriptor,
    prepare_request: SequentialRunPrepareRequest,
    challenge_token: SequentialRunChallengeToken | None = None,
    random_bytes: Callable[[int], bytes] = secrets.token_bytes,
) -> SequentialRunChallengePacket:
    token = (
        SequentialRunChallengeToken.generate(random_bytes)
        if challenge_token is None
        else challenge_token
    )
    _require_exact_type("prepare_request", prepare_request, SequentialRunPrepareRequest)
    return SequentialRunChallengePacket(
        schema_id=function_tool_challenge_schema(
            "challenge_packet",
            function_tools=prepare_request.payload["schema_id"]
            == FUNCTION_TOOL_PREPARE_REQUEST_SCHEMA_ID,
            legacy=SEQUENTIAL_RUN_CHALLENGE_PACKET_SCHEMA_ID,
        ),
        challenge_id=challenge_id,
        challenge_token=token,
        safe_computer_resource_descriptor=safe_computer_resource_descriptor,
        prepare_request=prepare_request,
    )


def build_sequential_run_prepare_result(
    packet: SequentialRunChallengePacket,
    plan: SequentialRunDisplayedPlan,
) -> SequentialRunPrepareResult:
    _require_exact_type("packet", packet, SequentialRunChallengePacket)
    _require_exact_type("plan", plan, SequentialRunDisplayedPlan)
    commitment = sequential_run_plan_commitment(
        plan,
        challenge_token=packet.challenge_token,
    )
    return SequentialRunPrepareResult(
        schema_id=function_tool_challenge_schema(
            "prepare_result",
            function_tools=plan.payload["schema_id"] == FUNCTION_TOOL_PLAN_SCHEMA_ID,
            legacy=SEQUENTIAL_RUN_PREPARE_RESULT_SCHEMA_ID,
        ),
        challenge_packet=packet,
        plan=plan,
        plan_commitment=commitment,
        fingerprint=sequential_run_plan_fingerprint(commitment),
    )


def sequential_run_plan_commitment(
    plan: SequentialRunDisplayedPlan,
    *,
    challenge_token: SequentialRunChallengeToken | str,
) -> str:
    _require_exact_type("plan", plan, SequentialRunDisplayedPlan)
    token = _token(challenge_token)
    digest = token._hmac_sha256(canonical_json_bytes(plan.commitment_envelope)).hex()
    return f"hmac-sha256:{digest}"


def sequential_run_plan_commitment_matches(
    plan: SequentialRunDisplayedPlan,
    *,
    challenge_token: SequentialRunChallengeToken | str,
    plan_commitment: str,
) -> bool:
    exact_commitment = _hmac_sha256("plan_commitment", plan_commitment)
    computed = sequential_run_plan_commitment(plan, challenge_token=challenge_token)
    return hmac.compare_digest(_hmac_bytes(computed), _hmac_bytes(exact_commitment))


def sequential_run_plan_fingerprint(plan_commitment: str) -> str:
    commitment = _hmac_sha256("plan_commitment", plan_commitment)
    return commitment[len("hmac-sha256:") :][:16]


def sequential_run_cli_approval_phrase(plan_commitment: str) -> str:
    return f"run {sequential_run_plan_fingerprint(plan_commitment)}"


def sequential_run_cli_approval_phrase_matches(
    plan_commitment: str,
    phrase: Any,
) -> bool:
    expected = sequential_run_cli_approval_phrase(plan_commitment)
    return type(phrase) is str and phrase == expected


def _validate_packet_plan_correlation(
    packet: SequentialRunChallengePacket,
    plan: SequentialRunDisplayedPlan,
) -> None:
    _require_exact_type("packet", packet, SequentialRunChallengePacket)
    _require_exact_type("plan", plan, SequentialRunDisplayedPlan)
    prepare = packet.prepare_request.payload
    displayed = plan.payload
    validate_function_tool_packet_plan_correlation(prepare, displayed)
    descriptor = _revalidate_descriptor(packet.safe_computer_resource_descriptor)
    pairs = (
        (packet.challenge_id, displayed["challenge_id"]),
        (prepare["agent_provider_id"], displayed["agent_provider_id"]),
        (prepare["model_provider_id"], displayed["model_provider_id"]),
        (prepare["model_id"], displayed["model_id"]),
        (prepare["presenter_session_id"], displayed["presenter_session_id"]),
        (prepare["memory_mode"], displayed["memory_mode"]),
        (prepare["memory_recall_provider_id"], displayed["memory_recall_provider_id"]),
        (prepare["memory_observe_provider_id"], displayed["memory_observe_provider_id"]),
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


def _validate_decision_prepare_result(
    decision: SequentialRunApprovalDecision,
    prepare_result: SequentialRunPrepareResult,
) -> None:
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


def validate_sequential_run_prepare_request_payload(value: Any) -> Mapping[str, Any]:
    snapshot = strict_json_snapshot(value, "sequential Run prepare request")
    if (
        isinstance(snapshot, Mapping)
        and snapshot.get("schema_id") == FUNCTION_TOOL_PREPARE_REQUEST_SCHEMA_ID
    ):
        return validate_function_tool_prepare_request_payload(snapshot)
    if not isinstance(snapshot, Mapping):
        raise SequentialRunChallengeValidationError(
            "sequential Run prepare request must be an object."
        )
    schema_id = snapshot.get("schema_id")
    if schema_id == SEQUENTIAL_RUN_PREPARE_REQUEST_SCHEMA_ID:
        fields = _PREPARE_REQUEST_V1_FIELDS
    elif schema_id == SEQUENTIAL_RUN_PREPARE_REQUEST_V2_SCHEMA_ID:
        fields = _PREPARE_REQUEST_V2_FIELDS
    else:
        raise SequentialRunChallengeValidationError(
            "sequential Run prepare request schema is unsupported."
        )
    payload = exact_object(
        snapshot,
        fields,
        "sequential Run prepare request",
    )
    schema(payload, schema_id)
    _validate_common_prepare_fields(
        payload, native_tools=schema_id == SEQUENTIAL_RUN_PREPARE_REQUEST_V2_SCHEMA_ID
    )
    canonical_limit(
        payload,
        maximum=SEQUENTIAL_RUN_MAX_PREPARE_REQUEST_BYTES,
        label="prepare request",
    )
    return freeze(payload)


def validate_sequential_run_displayed_plan_payload(value: Any) -> Mapping[str, Any]:
    snapshot = strict_json_snapshot(value, "sequential Run displayed plan")
    if isinstance(snapshot, Mapping) and snapshot.get("schema_id") == FUNCTION_TOOL_PLAN_SCHEMA_ID:
        return validate_function_tool_displayed_plan_payload(snapshot)
    payload = exact_object(
        snapshot,
        _DISPLAYED_PLAN_FIELDS,
        "sequential Run displayed plan",
    )
    schema(payload, SEQUENTIAL_RUN_DISPLAYED_PLAN_SCHEMA_ID)
    _validate_common_displayed_plan_fields(payload)
    if payload["request_schema_id"] not in {
        AGENT_RUN_REQUEST_SCHEMA_ID,
        AGENT_RUN_SEQUENTIAL_CONTEXTUAL_REQUEST_SCHEMA_ID,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_REQUEST_SCHEMA_ID,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_REQUEST_SCHEMA_ID_V1,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_REQUEST_SCHEMA_ID,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_REQUEST_SCHEMA_ID_V1,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_REQUEST_SCHEMA_ID_V2,
    }:
        raise SequentialRunChallengeValidationError("request_schema_id is unsupported.")
    payload["request"] = _validate_agent_request(payload["request"])
    request_has_attachments = "attachments" in payload["request"]
    conversation = bool(payload["request"].get("metadata"))
    execution_profile = payload["execution_profile"]
    expected_request_schema = {
        AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE: AGENT_RUN_REQUEST_SCHEMA_ID,
        AGENT_RUN_SEQUENTIAL_CONTEXTUAL_TRUSTED_HOST_EXECUTION_PROFILE: (
            AGENT_RUN_SEQUENTIAL_CONTEXTUAL_REQUEST_SCHEMA_ID
        ),
        AGENT_RUN_SEQUENTIAL_CONVERSATION_TRUSTED_HOST_EXECUTION_PROFILE: (
            AGENT_RUN_SEQUENTIAL_CONVERSATION_REQUEST_SCHEMA_ID_V1
        ),
        AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TRUSTED_HOST_EXECUTION_PROFILE: (
            AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_REQUEST_SCHEMA_ID_V1
        ),
        AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V2: (
            AGENT_RUN_SEQUENTIAL_CONVERSATION_REQUEST_SCHEMA_ID_V1
        ),
        AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V2: (
            AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_REQUEST_SCHEMA_ID_V1
        ),
        AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V3: (
            AGENT_RUN_SEQUENTIAL_CONVERSATION_REQUEST_SCHEMA_ID_V1
        ),
        AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V3: (
            AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_REQUEST_SCHEMA_ID_V1
        ),
        AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE: (
            AGENT_RUN_SEQUENTIAL_CONVERSATION_REQUEST_SCHEMA_ID
        ),
        AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V4: (
            AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_REQUEST_SCHEMA_ID_V2
        ),
        AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE: (
            AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_REQUEST_SCHEMA_ID
        ),
    }.get(execution_profile)
    contextual_profiles = {
        AGENT_RUN_SEQUENTIAL_CONTEXTUAL_TRUSTED_HOST_EXECUTION_PROFILE,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TRUSTED_HOST_EXECUTION_PROFILE,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V2,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V3,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V4,
    }
    conversation_profiles = {
        AGENT_RUN_SEQUENTIAL_CONVERSATION_TRUSTED_HOST_EXECUTION_PROFILE,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TRUSTED_HOST_EXECUTION_PROFILE,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V2,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V2,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V3,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V3,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V4,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
    }
    custody_contextual = (
        execution_profile
        == AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE
    )
    if (
        expected_request_schema is None
        or payload["request_schema_id"] != expected_request_schema
        or conversation != (execution_profile in conversation_profiles)
        or request_has_attachments != (execution_profile in contextual_profiles)
        or (custody_contextual and request_has_attachments)
    ):
        raise SequentialRunChallengeValidationError(
            "request, request_schema_id, and execution_profile differ."
        )
    envelope = {
        "canonical_json_protocol": CANONICAL_JSON_PROTOCOL,
        "digest_protocol": SEQUENTIAL_RUN_PLAN_COMMITMENT_PROTOCOL,
        "plan": payload,
    }
    canonical_limit(
        envelope,
        maximum=SEQUENTIAL_RUN_MAX_DISPLAYED_PLAN_ENVELOPE_BYTES,
        label="displayed plan envelope",
    )
    return freeze(payload)


def _validate_predicates_against_descriptor(
    predicates: Any,
    *,
    cwd: str,
    allowance: int,
    descriptor: ComputerResourceDescriptor,
) -> None:
    try:
        validate_agent_run_sequential_computer_plan_payload(
            {
                "schema_id": "agent.run.sequential.computer_plan.v1",
                "schema_version": 1,
                "role_alias": "computer",
                "safe_resource_descriptor": descriptor.payload,
                "approved_cwd": cwd,
                "approved_predicates": predicates,
                "allowance_total": allowance,
                "delegation_expires_at": "9999-12-31T23:59:59Z",
                "principal_class": "current_user",
                "computer_output_flow_id": SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
                "mediated_callbacks_only": True,
                "agent_worker_containment": "none",
            }
        )
    except AgentRunSequentialContractValidationError as exc:
        raise SequentialRunChallengeValidationError(
            "computer cwd or predicates do not match the safe descriptor."
        ) from exc
