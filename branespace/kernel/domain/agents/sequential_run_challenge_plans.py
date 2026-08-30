"""Transient plans and transport packets for ADR-123 sequential Run approval."""

from __future__ import annotations

import hmac
import secrets
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any, final

from branespace.kernel.domain.agents.agent_run_primitives import (
    AGENT_RUN_REQUEST_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_CONTEXTUAL_REQUEST_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_REQUEST_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_REQUEST_SCHEMA_ID_V1,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_REQUEST_SCHEMA_ID_V2,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_REQUEST_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_REQUEST_SCHEMA_ID_V1,
)
from branespace.kernel.domain.agents.sequential_computer_execution_authority import (
    SEQUENTIAL_RUN_COMPUTER_WARNING_ID,
)
from branespace.kernel.domain.agents.sequential_contract_primitives import (
    AGENT_RUN_SEQUENTIAL_COMPUTER_PREDICATE_SCHEMA_ID,
    AgentRunSequentialContractValidationError,
    canonical_limit,
    exact_array,
    exact_object,
    freeze,
    integer,
    literal,
    optional_uuid,
    profile,
    required_true,
    schema,
    sha256,
    strict_json_snapshot,
    text,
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
    SEQUENTIAL_RUN_ACTOR_ID,
    SEQUENTIAL_RUN_AGENT_WORKER_CONTAINMENT,
    SEQUENTIAL_RUN_AGENT_WORKER_TRUST_CLASS,
    SEQUENTIAL_RUN_APPROVAL_DECISION_SCHEMA_ID,
    SEQUENTIAL_RUN_CHALLENGE_LIFETIME_SECONDS,
    SEQUENTIAL_RUN_CHALLENGE_PACKET_SCHEMA_ID,
    SEQUENTIAL_RUN_COMMAND_NAME,
    SEQUENTIAL_RUN_DISPLAYED_PLAN_SCHEMA_ID,
    SEQUENTIAL_RUN_MAX_CHALLENGE_PACKET_BYTES,
    SEQUENTIAL_RUN_MAX_DELEGATION_LIFETIME_SECONDS,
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
    _authority_scope,
    _canonical_base64url_32,
    _command_origin,
    _fingerprint,
    _hmac_bytes,
    _hmac_sha256,
    _parse_descriptor,
    _parse_enum,
    _require_exact_type,
    _revalidate_descriptor,
    _time,
    _token,
    _validate_agent_request,
    _validate_memory_group,
    _validate_model_class_pair,
    _validate_presenter_shape,
)
from branespace.kernel.domain.agents.sequential_run_delegations import (
    SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
)
from branespace.kernel.domain.agents.sequential_worker_contracts import (
    AGENT_RUN_SEQUENTIAL_MAX_COMPUTER_ALLOWANCE,
    AGENT_RUN_SEQUENTIAL_MAX_PREDICATES,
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

_PREPARE_REQUEST_V1_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "agent_provider_id",
        "model_provider_id",
        "model_id",
        "presenter_session_id",
        "memory_mode",
        "memory_recall_provider_id",
        "memory_observe_provider_id",
        "memory_scope_id",
        "resource_reference",
        "computer_cwd",
        "computer_predicates",
        "computer_allowance",
        "delegation_lifetime_seconds",
        "request",
    }
)
_TOOL_PREPARE_FIELDS = frozenset(
    {
        "image_generation_provider_id",
        "image_generation_provider_plugin_id",
        "image_generation_model_id",
        "web_search_provider_id",
        "web_search_provider_plugin_id",
        "web_search_model_id",
    }
)
_PREPARE_REQUEST_V2_FIELDS = _PREPARE_REQUEST_V1_FIELDS | _TOOL_PREPARE_FIELDS
# Private compatibility alias used by the frozen response-construction validator.
_PREPARE_REQUEST_FIELDS = _PREPARE_REQUEST_V1_FIELDS
_DISPLAYED_PLAN_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "execution_profile",
        "challenge_id",
        "invocation_id",
        "host_generation_id",
        "command_name",
        "command_origin",
        "actor_id",
        "authority_scope",
        "presenter_id",
        "approval_method",
        "warning_id",
        "presenter_nonce",
        "presenter_session_id",
        "agent_worker_trust_class",
        "agent_worker_containment",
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
        "computer_cwd",
        "computer_predicates",
        "computer_allowance",
        "delegation_lifetime_seconds",
        "concurrency",
        "agent_binding_digest",
        "computer_binding_digest",
        "policy_digest",
        "limits_digest",
        "computer_output_flow_id",
        "issued_at",
        "challenge_expires_at",
        "request_schema_id",
        "request",
    }
)

_EXACT_EXECUTABLE_PREDICATE_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "predicate_ordinal",
        "approval_requirement",
        "predicate_kind",
        "executable",
    }
)
_ADVERTISED_SHELL_PREDICATE_FIELDS = frozenset(
    _EXACT_EXECUTABLE_PREDICATE_FIELDS
    | {
        "shell_profile_id",
        "executable_revision",
        "dialect_id",
        "arbitrary_shell_script",
    }
)
_MEMORY_PLAN_FIELDS = (
    "memory_plugin_id",
    "memory_recall_provider_id",
    "memory_observe_provider_id",
    "memory_scope_id",
)
_MEMORY_PREPARE_FIELDS = (
    "memory_recall_provider_id",
    "memory_observe_provider_id",
    "memory_scope_id",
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
                "digest_protocol": SEQUENTIAL_RUN_PLAN_COMMITMENT_PROTOCOL,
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
        schema(
            {"schema_id": self.schema_id, "schema_version": self.schema_version},
            SEQUENTIAL_RUN_CHALLENGE_PACKET_SCHEMA_ID,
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
        schema(
            {"schema_id": self.schema_id, "schema_version": self.schema_version},
            SEQUENTIAL_RUN_PREPARE_RESULT_SCHEMA_ID,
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
        schema(
            {"schema_id": self.schema_id, "schema_version": self.schema_version},
            SEQUENTIAL_RUN_APPROVAL_DECISION_SCHEMA_ID,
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


def validate_sequential_run_prepare_request_payload(value: Any) -> Mapping[str, Any]:
    snapshot = strict_json_snapshot(value, "sequential Run prepare request")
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
    for field_name in ("agent_provider_id", "model_provider_id", "model_id"):
        text(field_name, payload[field_name])
    optional_uuid("presenter_session_id", payload["presenter_session_id"])
    _validate_memory_group(payload, fields=_MEMORY_PREPARE_FIELDS)
    if schema_id == SEQUENTIAL_RUN_PREPARE_REQUEST_V2_SCHEMA_ID:
        _validate_optional_tool_provider_group(payload, prefix="image_generation")
        _validate_optional_tool_provider_group(payload, prefix="web_search")
    uuid("resource_reference", payload["resource_reference"])
    payload["computer_cwd"] = text(
        "computer_cwd",
        payload["computer_cwd"],
        maximum=4_096,
    )
    payload["computer_predicates"] = _validate_computer_predicates(payload["computer_predicates"])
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
    payload["request"] = _validate_agent_request(payload["request"])
    request_metadata = payload["request"].get("metadata", {})
    operation_workspace = request_metadata.get("branespace.operation_workspace.v1")
    if (
        operation_workspace is not None
        and operation_workspace["working_directory"] != payload["computer_cwd"]
    ):
        raise SequentialRunChallengeValidationError(
            "operation workspace and approved computer working directory differ."
        )
    canonical_limit(
        payload,
        maximum=SEQUENTIAL_RUN_MAX_PREPARE_REQUEST_BYTES,
        label="prepare request",
    )
    return freeze(payload)


def _validate_optional_tool_provider_group(
    payload: Mapping[str, Any],
    *,
    prefix: str,
) -> None:
    fields = (
        f"{prefix}_provider_id",
        f"{prefix}_provider_plugin_id",
        f"{prefix}_model_id",
    )
    values = tuple(payload[field_name] for field_name in fields)
    if all(value is None for value in values):
        return
    if any(value is None for value in values):
        raise SequentialRunChallengeValidationError(
            f"{prefix} provider selection must be wholly null or wholly populated."
        )
    for field_name, value in zip(fields, values, strict=True):
        text(field_name, value)


def validate_sequential_run_displayed_plan_payload(value: Any) -> Mapping[str, Any]:
    payload = exact_object(
        strict_json_snapshot(value, "sequential Run displayed plan"),
        _DISPLAYED_PLAN_FIELDS,
        "sequential Run displayed plan",
    )
    schema(payload, SEQUENTIAL_RUN_DISPLAYED_PLAN_SCHEMA_ID)
    profile(payload)
    for field_name in ("challenge_id", "invocation_id", "host_generation_id"):
        uuid(field_name, payload[field_name])
    literal("command_name", payload["command_name"], SEQUENTIAL_RUN_COMMAND_NAME)
    _command_origin(payload["command_origin"])
    literal("actor_id", payload["actor_id"], SEQUENTIAL_RUN_ACTOR_ID)
    _authority_scope(payload["authority_scope"])
    _validate_presenter_shape(payload)
    literal("warning_id", payload["warning_id"], SEQUENTIAL_RUN_COMPUTER_WARNING_ID)
    _canonical_base64url_32("presenter_nonce", payload["presenter_nonce"])
    literal(
        "agent_worker_trust_class",
        payload["agent_worker_trust_class"],
        SEQUENTIAL_RUN_AGENT_WORKER_TRUST_CLASS,
    )
    literal(
        "agent_worker_containment",
        payload["agent_worker_containment"],
        SEQUENTIAL_RUN_AGENT_WORKER_CONTAINMENT,
    )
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
    sha256("resource_descriptor_digest", payload["resource_descriptor_digest"])
    literal("principal_class", payload["principal_class"], SEQUENTIAL_RUN_PRINCIPAL_CLASS)
    payload["computer_cwd"] = text(
        "computer_cwd",
        payload["computer_cwd"],
        maximum=4_096,
    )
    payload["computer_predicates"] = _validate_computer_predicates(payload["computer_predicates"])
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
    literal("concurrency", payload["concurrency"], 1)
    for field_name in (
        "agent_binding_digest",
        "computer_binding_digest",
        "policy_digest",
        "limits_digest",
    ):
        sha256(field_name, payload[field_name])
    literal(
        "computer_output_flow_id",
        payload["computer_output_flow_id"],
        SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
    )
    issued = _time("issued_at", payload["issued_at"])
    expires = _time("challenge_expires_at", payload["challenge_expires_at"])
    if expires != issued + timedelta(seconds=SEQUENTIAL_RUN_CHALLENGE_LIFETIME_SECONDS):
        raise SequentialRunChallengeValidationError(
            "challenge_expires_at must be exactly 300 seconds after issued_at."
        )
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
    return SequentialRunChallengePacket(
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


def _validate_computer_predicates(value: Any) -> Sequence[Mapping[str, Any]]:
    predicates = exact_array(value, "computer_predicates")
    if not 1 <= len(predicates) <= AGENT_RUN_SEQUENTIAL_MAX_PREDICATES:
        raise SequentialRunChallengeValidationError("computer_predicates cardinality is invalid.")
    normalized: list[Mapping[str, Any]] = []
    executables: set[str] = set()
    for expected_ordinal, item in enumerate(predicates, start=1):
        if type(item) is not dict:
            # strict_json_snapshot has already reduced accepted JSON objects to dict.
            raise SequentialRunChallengeValidationError(
                "computer_predicates must contain exact objects."
            )
        kind = item.get("predicate_kind")
        if kind == "exact_executable":
            fields = _EXACT_EXECUTABLE_PREDICATE_FIELDS
        elif kind == "advertised_shell":
            fields = _ADVERTISED_SHELL_PREDICATE_FIELDS
        else:
            raise SequentialRunChallengeValidationError("predicate_kind is unsupported.")
        predicate = exact_object(item, fields, "computer predicate")
        schema(predicate, AGENT_RUN_SEQUENTIAL_COMPUTER_PREDICATE_SCHEMA_ID)
        literal("predicate_ordinal", predicate["predicate_ordinal"], expected_ordinal)
        if predicate["approval_requirement"] not in {"run_delegated", "per_operation"}:
            raise SequentialRunChallengeValidationError("approval_requirement is unsupported.")
        executable = text("executable", predicate["executable"], maximum=4_096)
        if executable in executables:
            raise SequentialRunChallengeValidationError("computer_predicates repeat executable.")
        executables.add(executable)
        if kind == "advertised_shell":
            for field_name in ("shell_profile_id", "executable_revision", "dialect_id"):
                text(field_name, predicate[field_name])
            required_true("arbitrary_shell_script", predicate["arbitrary_shell_script"])
        normalized.append(predicate)
    return normalized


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


def _validate_packet_plan_correlation(
    packet: SequentialRunChallengePacket,
    plan: SequentialRunDisplayedPlan,
) -> None:
    _require_exact_type("packet", packet, SequentialRunChallengePacket)
    _require_exact_type("plan", plan, SequentialRunDisplayedPlan)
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
