"""Closed ADR-125 sequential response-construction contract values."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, final

from branespace.kernel.domain.agents.sequential.contracts.sequential_contract_primitives import (
    AGENT_RUN_SEQUENTIAL_RESPONSE_SCHEMA_ID,
    AgentRunSequentialContractValidationError,
    canonical_limit,
    exact_array,
    exact_object,
    freeze,
    integer,
    literal,
    require_unicode_scalars,
    sha256,
    uuid,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_lifecycle_contracts import (
    AgentRunSequentialResponse,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.capabilities.contract_primitives import (
    CANONICAL_JSON_PROTOCOL,
    IDENTIFIER_PATTERN,
    MAX_CAPABILITY_CONTRACT_IDENTIFIER_BYTES,
)
from branespace.kernel.domain.construction_flows.primitives import (
    ConstructionExecutionId,
    ConstructionOperationId,
    Sha256Digest,
    require_opaque_id,
)
from branespace.kernel.domain.governance.permissions import RiskClass

from .sequential_response_construction_host_roles import (
    AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_AUTHORITY_CONTRACT_ID,
    AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_HOST_ROLE_REVISION,
    AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_HOST_ROLE_REVISION_DIGEST_PROTOCOL,
    AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_HOST_ROLES,
    AGENT_RUN_SEQUENTIAL_RESPONSE_SOURCE_RESULT_COMMITMENT_PROTOCOL,
    agent_run_sequential_response_construction_adapter_identity,
    agent_run_sequential_response_construction_authority_binding,
    agent_run_sequential_response_construction_contract_identity,
    agent_run_sequential_response_construction_host_initiator_binding,
    agent_run_sequential_response_construction_host_role_revision,
    agent_run_sequential_response_construction_profile_identity,
)

__all__ = (
    "AGENT_RUN_SEQUENTIAL_CONSTRUCTED_COMMAND_RESULT_SCHEMA_ID",
    "AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_DISCLOSURE_SCHEMA_ID",
    "AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_GATE_ID",
    "AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_LOCAL_CLI_SINK_ADAPTER_ID",
    "AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_LOCAL_HTTP_SINK_ADAPTER_ID",
    "AGENT_RUN_SEQUENTIAL_PUBLIC_TEXT_MAX_BLOCKS",
    "AGENT_RUN_SEQUENTIAL_PUBLIC_TEXT_MAX_SUBJECT_BYTES",
    "AGENT_RUN_SEQUENTIAL_PUBLIC_TEXT_SUBJECT_SCHEMA_ID",
    "AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_DISPLAY_DIGEST_PROTOCOL",
    "AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_DISPLAY_SCHEMA_ID",
    "AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_EXPLICIT_PROFILE_ID",
    "AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_HOST_ROLES",
    "AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_HOST_ROLE_REVISION",
    "AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_HOST_ROLE_REVISION_DIGEST_PROTOCOL",
    "AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_MAX_DISPLAY_BYTES",
    "AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_MAX_SELECTION_BYTES",
    "AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_MAX_STAGES",
    "AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_PORT_ID",
    "AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_PROFILE",
    "AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_PROFILE_REVISION",
    "AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_PROFILE_REVISION_DIGEST_PROTOCOL",
    "AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_PURPOSE",
    "AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_SELECTION_DIGEST_PROTOCOL",
    "AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_SELECTION_SCHEMA_ID",
    "AGENT_RUN_SEQUENTIAL_RESPONSE_SOURCE_RESULT_COMMITMENT_PROTOCOL",
    "AGENT_RUN_SEQUENTIAL_RESPONSE_SOURCE_ADAPTER_ID",
    "AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CAPABILITY_NAME",
    "AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONFIGURATION",
    "AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONFIGURATION_DIGEST",
    "AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONFIGURATION_DIGEST_PROTOCOL",
    "AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_DIGEST",
    "AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_ID",
    "AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_STEWARD_PLUGIN_ID",
    "AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_HANDLER_SHAPE",
    "AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_REQUEST_SCHEMA_DIGEST",
    "AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_REQUEST_SCHEMA_ID",
    "AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_RESPONSE_SCHEMA_DIGEST",
    "AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_RESPONSE_SCHEMA_ID",
    "AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_SEMANTIC_PROFILE_DIGEST",
    "AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_SEMANTIC_PROFILE_ID",
    "AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_AUTHORITY_CONTRACT_ID",
    "AgentRunSequentialPublicResponseDisclosure",
    "AgentRunSequentialPublicTextSubject",
    "AgentRunSequentialResponseConstructionDisplay",
    "AgentRunSequentialResponseConstructionSelection",
    "AgentRunSequentialResponseConstructionStageDisplay",
    "AgentRunSequentialResponseConstructionValidationError",
    "agent_run_sequential_response_construction_display_digest",
    "agent_run_sequential_response_construction_adapter_identity",
    "agent_run_sequential_response_construction_authority_binding",
    "agent_run_sequential_response_construction_contract_identity",
    "agent_run_sequential_response_construction_host_initiator_binding",
    "agent_run_sequential_response_construction_host_role_revision",
    "agent_run_sequential_response_construction_profile_identity",
    "agent_run_sequential_response_construction_profile_revision",
    "agent_run_sequential_response_construction_selection_digest",
    "agent_run_sequential_response_construction_execution_id",
    "agent_run_sequential_response_construction_operation_id",
    "agent_run_sequential_response_construction_stage_id",
    "agent_run_sequential_response_source_result_commitment",
    "agent_run_sequential_response_transform_configuration_digest",
    "parse_agent_run_sequential_public_response_disclosure",
    "parse_agent_run_sequential_public_text_subject",
    "parse_agent_run_sequential_response_construction_display",
    "parse_agent_run_sequential_response_construction_selection",
    "parse_agent_run_sequential_response_construction_stage_display",
    "serialize_agent_run_sequential_public_text_subject",
    "validate_agent_run_sequential_public_response_disclosure_payload",
    "validate_agent_run_sequential_public_text_subject_payload",
    "validate_agent_run_sequential_response_construction_display_payload",
    "validate_agent_run_sequential_response_construction_selection_payload",
    "validate_agent_run_sequential_response_construction_stage_display_payload",
    "validate_agent_run_sequential_response_transform_request_payload",
    "validate_agent_run_sequential_response_transform_response_payload",
)

AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CAPABILITY_NAME = "agent.run.sequential.response.transform"
AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_STEWARD_PLUGIN_ID = (
    "ai.branespace.core.agent_runtime"
)
AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_ID = (
    "agent.run.sequential.response.transform.public_text.v1"
)
AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_SEMANTIC_PROFILE_ID = (
    "agent.run.sequential.response.transform.semantics.public_text.v1"
)
AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_REQUEST_SCHEMA_ID = (
    "agent.run.sequential.response.transform.request.public_text.v1"
)
AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_RESPONSE_SCHEMA_ID = (
    "agent.run.sequential.response.transform.response.public_text.v1"
)
AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_DIGEST = (
    "sha256:7ed9728c3260937476d825bd7b03d7756ca33e2e44fd264272e4039a1c0f716b"
)
AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_LOCAL_CLI_SINK_ADAPTER_ID = (
    "agent.run.sequential.public_response_sink.local_cli.v1"
)
AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_LOCAL_HTTP_SINK_ADAPTER_ID = (
    "agent.run.sequential.public_response_sink.local_http.v1"
)

AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_SELECTION_SCHEMA_ID = (
    "agent.run.sequential.response_construction_selection.v1"
)
AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_SELECTION_DIGEST_PROTOCOL = (
    "agent.run.sequential.response_construction_selection_digest.v1"
)
AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_EXPLICIT_PROFILE_ID = (
    "agent.run.sequential.response_construction.explicit.v1"
)
AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_PROFILE_REVISION_DIGEST_PROTOCOL = (
    "agent.run.sequential.response_construction_profile_revision.v1"
)
AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_PROFILE_REVISION = (
    "sha256:794fa721ff2d1c64b192363c414a4b94b81be43c606edc39114f560f55d59596"
)
AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_DISPLAY_SCHEMA_ID = (
    "agent.run.sequential.response_construction_display.v1"
)
AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_DISPLAY_DIGEST_PROTOCOL = (
    "agent.run.sequential.response_construction_display_digest.v1"
)
AGENT_RUN_SEQUENTIAL_RESPONSE_SOURCE_ADAPTER_ID = "agent.run.sequential.response_source.v1"
AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_PORT_ID = (
    "agent.run.sequential.response.before_disclosure.v1"
)
AGENT_RUN_SEQUENTIAL_PUBLIC_TEXT_SUBJECT_SCHEMA_ID = "agent.run.sequential.public_text_subject.v1"
AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_GATE_ID = "agent.run.sequential.public_response_gate.v1"
AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_DISCLOSURE_SCHEMA_ID = (
    "agent.run.sequential.public_response_disclosure.v1"
)
AGENT_RUN_SEQUENTIAL_CONSTRUCTED_COMMAND_RESULT_SCHEMA_ID = "agent.run.sequential.command_result.v2"

AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_HANDLER_SHAPE = "immutable_subject_transform.v1"
AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_SEMANTIC_PROFILE_DIGEST = (
    "sha256:422c56f5c3ca02a73402e67435112f0375b45a6747bec52e51b2c3abfd1ffcde"
)
AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_REQUEST_SCHEMA_DIGEST = (
    "sha256:750f2b313471a0c8eb28576af2e55e73e49230c7d863e3aaaef5ca1dbb95e854"
)
AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_RESPONSE_SCHEMA_DIGEST = (
    "sha256:175d73f65fef7828582f320264a276a0c0a43dfa01f8438dcefb0f828d73fcbe"
)
AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONFIGURATION_DIGEST_PROTOCOL = (
    "agent.run.sequential.response.transform.configuration_digest.public_text.v1"
)
AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONFIGURATION_DIGEST = (
    "sha256:74535188a345f2109e368d691b2507e0aceb6fbac9211f4b2dd3285e1a1044a7"
)

AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_MAX_STAGES = 32
AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_MAX_SELECTION_BYTES = 16_384
AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_MAX_DISPLAY_BYTES = 262_144
AGENT_RUN_SEQUENTIAL_PUBLIC_TEXT_MAX_BLOCKS = 4_096
AGENT_RUN_SEQUENTIAL_PUBLIC_TEXT_MAX_SUBJECT_BYTES = 1_048_576
AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_PURPOSE = (
    "Transform the current public response candidate before mandatory host disclosure gating."
)

AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONFIGURATION: Mapping[str, Any] = freeze({})
AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_PROFILE: Mapping[str, Any] = freeze(
    {
        "profile_id": AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_EXPLICIT_PROFILE_ID,
        "construction_port_id": AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_PORT_ID,
        "subject_id": AGENT_RUN_SEQUENTIAL_PUBLIC_TEXT_SUBJECT_SCHEMA_ID,
        "operator_contract_id": AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_ID,
        "stage_cardinality": {
            "minimum": 0,
            "maximum": AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_MAX_STAGES,
        },
        "stage_order": "selection_order",
        "stage_requirement": "required",
        "configuration": {},
        "gate_id": AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_GATE_ID,
        "sink_contract_id": AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_DISCLOSURE_SCHEMA_ID,
        "failure_policy": "withhold",
        "fallback_policy": "none",
        "retry_policy": "none",
    }
)
AgentRunSequentialResponseConstructionValidationError = AgentRunSequentialContractValidationError

_SELECTION_FIELDS = frozenset({"schema_id", "schema_version", "operator_provider_ids"})
_SUBJECT_FIELDS = frozenset({"schema_version", "blocks"})
_TEXT_BLOCK_FIELDS = frozenset({"type", "text"})
_STAGE_DISPLAY_FIELDS = frozenset(
    {
        "ordinal",
        "provider_id",
        "provider_plugin_id",
        "capability_name",
        "risk_class",
        "activated_manifest_digest",
        "runtime_artifact_revision",
        "steward_plugin_id",
        "contract_id",
        "contract_digest",
        "handler_shape",
        "configuration_digest",
    }
)
_DISPLAY_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "profile_id",
        "profile_revision",
        "selection",
        "selection_digest",
        "source_adapter_id",
        "source_response_schema_id",
        "construction_port_id",
        "subject_id",
        "operator_capability_name",
        "operator_contract_id",
        "operator_contract_digest",
        "operator_request_schema_id",
        "operator_response_schema_id",
        "stages",
        "execution_location",
        "mediated_nested_effects",
        "containment",
        "purpose",
        "gate_id",
        "sink_contract_id",
        "sink_adapter_id",
        "command_result_schema_id",
        "failure_policy",
        "fallback_policy",
        "retry_policy",
    }
)
_DISCLOSURE_FIELDS = frozenset({"schema_id", "schema_version", "blocks"})
_SINK_ADAPTER_IDS = frozenset(
    {
        AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_LOCAL_CLI_SINK_ADAPTER_ID,
        AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_LOCAL_HTTP_SINK_ADAPTER_ID,
    }
)
_RISK_CLASSES = frozenset(item.value for item in RiskClass)


@dataclass(frozen=True, slots=True, repr=False)
class _ClosedConstructionValue:
    payload: Mapping[str, Any] = field(repr=False)

    def __repr__(self) -> str:
        return f"<{type(self).__name__}>"


@final
@dataclass(frozen=True, slots=True, repr=False)
class AgentRunSequentialResponseConstructionSelection(_ClosedConstructionValue):
    """The sole caller-selected response-construction value."""

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_agent_run_sequential_response_construction_selection_payload(self.payload),
        )

    @property
    def operator_provider_ids(self) -> tuple[str, ...]:
        return tuple(self.payload["operator_provider_ids"])

    @property
    def digest_envelope(self) -> Mapping[str, Any]:
        return freeze(
            {
                "canonical_json_protocol": CANONICAL_JSON_PROTOCOL,
                "digest_protocol": (
                    AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_SELECTION_DIGEST_PROTOCOL
                ),
                "selection": self.payload,
            }
        )


@final
@dataclass(frozen=True, slots=True, repr=False)
class AgentRunSequentialPublicTextSubject(_ClosedConstructionValue):
    """One immutable public-text candidate generation."""

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_agent_run_sequential_public_text_subject_payload(self.payload),
        )

    @property
    def blocks(self) -> tuple[Mapping[str, Any], ...]:
        return tuple(self.payload["blocks"])


@final
@dataclass(frozen=True, slots=True, repr=False)
class AgentRunSequentialResponseConstructionStageDisplay(_ClosedConstructionValue):
    """One content-free, host-resolved operator-stage display."""

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_agent_run_sequential_response_construction_stage_display_payload(self.payload),
        )

    @property
    def ordinal(self) -> int:
        return self.payload["ordinal"]

    @property
    def provider_id(self) -> str:
        return self.payload["provider_id"]


@final
@dataclass(frozen=True, slots=True, repr=False)
class AgentRunSequentialResponseConstructionDisplay(_ClosedConstructionValue):
    """The exact content-free response-construction consent display."""

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_agent_run_sequential_response_construction_display_payload(self.payload),
        )

    @property
    def selection(self) -> AgentRunSequentialResponseConstructionSelection:
        return AgentRunSequentialResponseConstructionSelection(self.payload["selection"])

    @property
    def stages(self) -> tuple[AgentRunSequentialResponseConstructionStageDisplay, ...]:
        return tuple(
            AgentRunSequentialResponseConstructionStageDisplay(item)
            for item in self.payload["stages"]
        )

    @property
    def digest_envelope(self) -> Mapping[str, Any]:
        return freeze(
            {
                "canonical_json_protocol": CANONICAL_JSON_PROTOCOL,
                "digest_protocol": (
                    AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_DISPLAY_DIGEST_PROTOCOL
                ),
                "display": self.payload,
            }
        )


@final
@dataclass(frozen=True, slots=True, repr=False)
class AgentRunSequentialPublicResponseDisclosure(_ClosedConstructionValue):
    """The only public released representation of a constructed response."""

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_agent_run_sequential_public_response_disclosure_payload(self.payload),
        )

    @property
    def blocks(self) -> tuple[Mapping[str, Any], ...]:
        return tuple(self.payload["blocks"])


def validate_agent_run_sequential_response_construction_selection_payload(
    payload: Any,
) -> Mapping[str, Any]:
    value = exact_object(payload, _SELECTION_FIELDS, "response-construction selection")
    _schema(value, AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_SELECTION_SCHEMA_ID)
    provider_ids = exact_array(value["operator_provider_ids"], "operator_provider_ids")
    if len(provider_ids) > AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_MAX_STAGES:
        raise AgentRunSequentialResponseConstructionValidationError(
            "operator_provider_ids exceeds its item limit."
        )
    value["operator_provider_ids"] = [
        _identifier("operator_provider_ids item", item) for item in provider_ids
    ]
    canonical_limit(
        value,
        maximum=AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_MAX_SELECTION_BYTES,
        label="response-construction selection",
    )
    return freeze(value)


def validate_agent_run_sequential_public_text_subject_payload(
    payload: Any,
) -> Mapping[str, Any]:
    value = exact_object(payload, _SUBJECT_FIELDS, "public-text subject")
    literal("schema_version", value["schema_version"], 1)
    blocks = exact_array(value["blocks"], "public-text subject blocks")
    if len(blocks) > AGENT_RUN_SEQUENTIAL_PUBLIC_TEXT_MAX_BLOCKS:
        raise AgentRunSequentialResponseConstructionValidationError(
            "public-text subject blocks exceeds its item limit."
        )
    normalized: list[dict[str, Any]] = []
    for item in blocks:
        block = exact_object(item, _TEXT_BLOCK_FIELDS, "public-text subject block")
        literal("type", block["type"], "text")
        block_text = block["text"]
        if type(block_text) is not str or not block_text:
            raise AgentRunSequentialResponseConstructionValidationError(
                "public-text subject block text must be a non-empty exact string."
            )
        require_unicode_scalars("public-text subject block text", block_text)
        normalized.append(block)
    value["blocks"] = normalized
    canonical_limit(
        value,
        maximum=AGENT_RUN_SEQUENTIAL_PUBLIC_TEXT_MAX_SUBJECT_BYTES,
        label="public-text subject",
    )
    return freeze(value)


def validate_agent_run_sequential_response_transform_request_payload(
    payload: Any,
) -> Mapping[str, Any]:
    return validate_agent_run_sequential_public_text_subject_payload(payload)


def validate_agent_run_sequential_response_transform_response_payload(
    payload: Any,
) -> Mapping[str, Any]:
    return validate_agent_run_sequential_public_text_subject_payload(payload)


def validate_agent_run_sequential_response_construction_stage_display_payload(
    payload: Any,
) -> Mapping[str, Any]:
    value = exact_object(payload, _STAGE_DISPLAY_FIELDS, "construction stage display")
    value["ordinal"] = integer(
        "ordinal",
        value["ordinal"],
        minimum=1,
        maximum=AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_MAX_STAGES,
    )
    for field_name in ("provider_id", "provider_plugin_id"):
        value[field_name] = _identifier(field_name, value[field_name])
    literal(
        "capability_name",
        value["capability_name"],
        AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CAPABILITY_NAME,
    )
    if type(value["risk_class"]) is not str or value["risk_class"] not in _RISK_CLASSES:
        raise AgentRunSequentialResponseConstructionValidationError("risk_class is unsupported.")
    for field_name in ("activated_manifest_digest", "runtime_artifact_revision"):
        value[field_name] = sha256(field_name, value[field_name])
    literal(
        "steward_plugin_id",
        value["steward_plugin_id"],
        AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_STEWARD_PLUGIN_ID,
    )
    literal(
        "contract_id",
        value["contract_id"],
        AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_ID,
    )
    literal(
        "contract_digest",
        value["contract_digest"],
        AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_DIGEST,
    )
    literal(
        "handler_shape",
        value["handler_shape"],
        AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_HANDLER_SHAPE,
    )
    literal(
        "configuration_digest",
        value["configuration_digest"],
        AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONFIGURATION_DIGEST,
    )
    return freeze(value)


def validate_agent_run_sequential_response_construction_display_payload(
    payload: Any,
) -> Mapping[str, Any]:
    value = exact_object(payload, _DISPLAY_FIELDS, "response-construction display")
    _schema(value, AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_DISPLAY_SCHEMA_ID)
    _fixed_display_fields(value)

    selection = AgentRunSequentialResponseConstructionSelection(value["selection"])
    selection_digest = sha256("selection_digest", value["selection_digest"])
    if selection_digest != agent_run_sequential_response_construction_selection_digest(selection):
        raise AgentRunSequentialResponseConstructionValidationError(
            "selection_digest does not match selection."
        )
    value["selection"] = selection.payload

    stages = exact_array(value["stages"], "construction display stages")
    if len(stages) > AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_MAX_STAGES:
        raise AgentRunSequentialResponseConstructionValidationError(
            "construction display stages exceeds its item limit."
        )
    normalized_stages = [
        AgentRunSequentialResponseConstructionStageDisplay(item) for item in stages
    ]
    if len(normalized_stages) != len(selection.operator_provider_ids):
        raise AgentRunSequentialResponseConstructionValidationError(
            "construction display stages do not match selection cardinality."
        )
    for expected_ordinal, (provider_id, stage) in enumerate(
        zip(selection.operator_provider_ids, normalized_stages, strict=True),
        start=1,
    ):
        if stage.ordinal != expected_ordinal or stage.provider_id != provider_id:
            raise AgentRunSequentialResponseConstructionValidationError(
                "construction display stage order does not match selection."
            )
    value["stages"] = [stage.payload for stage in normalized_stages]
    canonical_limit(
        value,
        maximum=AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_MAX_DISPLAY_BYTES,
        label="response-construction display",
    )
    return freeze(value)


def validate_agent_run_sequential_public_response_disclosure_payload(
    payload: Any,
) -> Mapping[str, Any]:
    value = exact_object(payload, _DISCLOSURE_FIELDS, "public-response disclosure")
    _schema(value, AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_DISCLOSURE_SCHEMA_ID)
    subject = AgentRunSequentialPublicTextSubject({"schema_version": 1, "blocks": value["blocks"]})
    value["blocks"] = subject.payload["blocks"]
    return freeze(value)


def parse_agent_run_sequential_response_construction_selection(
    value: Any,
) -> AgentRunSequentialResponseConstructionSelection:
    return AgentRunSequentialResponseConstructionSelection(value)


def parse_agent_run_sequential_public_text_subject(
    value: Any,
) -> AgentRunSequentialPublicTextSubject:
    return AgentRunSequentialPublicTextSubject(value)


def parse_agent_run_sequential_response_construction_stage_display(
    value: Any,
) -> AgentRunSequentialResponseConstructionStageDisplay:
    return AgentRunSequentialResponseConstructionStageDisplay(value)


def parse_agent_run_sequential_response_construction_display(
    value: Any,
) -> AgentRunSequentialResponseConstructionDisplay:
    return AgentRunSequentialResponseConstructionDisplay(value)


def parse_agent_run_sequential_public_response_disclosure(
    value: Any,
) -> AgentRunSequentialPublicResponseDisclosure:
    return AgentRunSequentialPublicResponseDisclosure(value)


def agent_run_sequential_response_construction_selection_digest(
    value: AgentRunSequentialResponseConstructionSelection,
) -> str:
    exact = _revalidate_value(
        "response-construction selection",
        value,
        AgentRunSequentialResponseConstructionSelection,
    )
    return _sha256(exact.digest_envelope)


def agent_run_sequential_response_construction_display_digest(
    value: AgentRunSequentialResponseConstructionDisplay,
) -> str:
    exact = _revalidate_value(
        "response-construction display",
        value,
        AgentRunSequentialResponseConstructionDisplay,
    )
    return _sha256(exact.digest_envelope)


def agent_run_sequential_response_source_result_commitment(
    value: AgentRunSequentialResponse,
) -> Sha256Digest:
    exact = _revalidate_value("sequential response", value, AgentRunSequentialResponse)
    if exact != value:
        raise AgentRunSequentialResponseConstructionValidationError(
            "sequential response revalidation is inconsistent."
        )
    return Sha256Digest(
        _sha256(
            {
                "canonical_json_protocol": CANONICAL_JSON_PROTOCOL,
                "digest_protocol": (
                    AGENT_RUN_SEQUENTIAL_RESPONSE_SOURCE_RESULT_COMMITMENT_PROTOCOL
                ),
                "response": exact.payload,
            }
        )
    )


def agent_run_sequential_response_construction_operation_id(
    invocation_id: str,
) -> ConstructionOperationId:
    return ConstructionOperationId(uuid("invocation_id", invocation_id))


def agent_run_sequential_response_construction_execution_id(
    value: AgentRunSequentialResponse,
    *,
    expected_run_id: str,
) -> ConstructionExecutionId:
    exact = _revalidate_value("sequential response", value, AgentRunSequentialResponse)
    expected = uuid("expected_run_id", expected_run_id)
    if exact != value or exact.payload["run_id"] != expected:
        raise AgentRunSequentialResponseConstructionValidationError(
            "sequential response run correlation is inconsistent."
        )
    return ConstructionExecutionId(expected)


def agent_run_sequential_response_construction_stage_id(ordinal: int) -> str:
    exact = integer(
        "ordinal",
        ordinal,
        minimum=1,
        maximum=AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_MAX_STAGES,
    )
    return require_opaque_id("stage_id", f"stage:{exact}")


def agent_run_sequential_response_construction_profile_revision() -> str:
    return _sha256(
        {
            "canonical_json_protocol": CANONICAL_JSON_PROTOCOL,
            "digest_protocol": (
                AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_PROFILE_REVISION_DIGEST_PROTOCOL
            ),
            "profile": AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_PROFILE,
        }
    )


def agent_run_sequential_response_transform_configuration_digest() -> str:
    return _sha256(
        {
            "canonical_json_protocol": CANONICAL_JSON_PROTOCOL,
            "configuration": AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONFIGURATION,
            "digest_protocol": (
                AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONFIGURATION_DIGEST_PROTOCOL
            ),
        }
    )


def serialize_agent_run_sequential_public_text_subject(
    value: AgentRunSequentialPublicTextSubject,
) -> bytes:
    exact = _revalidate_value(
        "public-text subject",
        value,
        AgentRunSequentialPublicTextSubject,
    )
    return canonical_json_bytes(exact.payload)


def _fixed_display_fields(value: dict[str, Any]) -> None:
    fixed = {
        "profile_id": AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_EXPLICIT_PROFILE_ID,
        "profile_revision": AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_PROFILE_REVISION,
        "source_adapter_id": AGENT_RUN_SEQUENTIAL_RESPONSE_SOURCE_ADAPTER_ID,
        "source_response_schema_id": AGENT_RUN_SEQUENTIAL_RESPONSE_SCHEMA_ID,
        "construction_port_id": AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_PORT_ID,
        "subject_id": AGENT_RUN_SEQUENTIAL_PUBLIC_TEXT_SUBJECT_SCHEMA_ID,
        "operator_capability_name": AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CAPABILITY_NAME,
        "operator_contract_id": AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_ID,
        "operator_contract_digest": AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_DIGEST,
        "operator_request_schema_id": AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_REQUEST_SCHEMA_ID,
        "operator_response_schema_id": AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_RESPONSE_SCHEMA_ID,
        "execution_location": "local_same_process",
        "mediated_nested_effects": "none",
        "containment": "none",
        "purpose": AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_PURPOSE,
        "gate_id": AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_GATE_ID,
        "sink_contract_id": AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_DISCLOSURE_SCHEMA_ID,
        "command_result_schema_id": AGENT_RUN_SEQUENTIAL_CONSTRUCTED_COMMAND_RESULT_SCHEMA_ID,
        "failure_policy": "withhold",
        "fallback_policy": "none",
        "retry_policy": "none",
    }
    for field_name, expected in fixed.items():
        literal(field_name, value[field_name], expected)
    if type(value["sink_adapter_id"]) is not str or value["sink_adapter_id"] not in (
        _SINK_ADAPTER_IDS
    ):
        raise AgentRunSequentialResponseConstructionValidationError(
            "sink_adapter_id is unsupported."
        )


def _schema(value: Mapping[str, Any], schema_id: str) -> None:
    literal("schema_id", value["schema_id"], schema_id)
    literal("schema_version", value["schema_version"], 1)


def _identifier(field_name: str, value: Any) -> str:
    if (
        type(value) is not str
        or IDENTIFIER_PATTERN.fullmatch(value) is None
        or len(value.encode("utf-8")) > MAX_CAPABILITY_CONTRACT_IDENTIFIER_BYTES
    ):
        raise AgentRunSequentialResponseConstructionValidationError(
            f"{field_name} must be a bounded lowercase dotted identifier."
        )
    return value


def _revalidate_value(field_name: str, value: Any, expected_type: type[Any]) -> Any:
    if type(value) is not expected_type:
        raise AgentRunSequentialResponseConstructionValidationError(
            f"{field_name} must be an exact closed value."
        )
    return expected_type(value.payload)


def _sha256(envelope: Mapping[str, Any]) -> str:
    return "sha256:" + hashlib.sha256(canonical_json_bytes(envelope)).hexdigest()
