"""Additive, content-free lifecycle facts for an approved computer snapshot read."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.agents.sequential.contracts.sequential_contract_primitives import (
    AgentRunSequentialContractValidationError,
    common_durable_identity,
    durable_flags,
    enum,
    exact_object,
    freeze,
    integer,
    literal,
    schema,
    sha256,
    text,
    uuid,
)
from branespace.kernel.domain.computer.resources.artifact_acquisition import (
    COMPUTER_ARTIFACT_ACQUISITION_CONTRACT_ID,
    COMPUTER_ARTIFACT_ACQUISITION_MAX_BYTES,
)
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.domain.tools.agent.authority.scopes import (
    INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
    OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
    UNIFIED_FUNCTION_TOOLS_PROFILE,
)

COMPUTER_ARTIFACT_ACQUISITION_MOVE_TYPE = "agent.run.computer_artifact_acquisition.v1"
ACQUISITION_EVENT_SOURCE = "kernel.agent.runtime"
ACQUISITION_MOVE_METADATA_SCHEMA_ID = "agent.run.computer_artifact_acquisition.move_metadata.v1"
ACQUISITION_INTENT_SCHEMA_ID = "agent.run.computer_artifact_acquisition.intent.v1"
ACQUISITION_TERMINAL_SCHEMA_ID = "agent.run.computer_artifact_acquisition.terminal.v1"
ACQUISITION_INTENT_EVENT_TYPE = "kernel.agent.run.computer_artifact_acquisition.intent_recorded"
ACQUISITION_TERMINAL_EVENT_TYPE = "kernel.agent.run.computer_artifact_acquisition.terminal_recorded"
ACQUISITION_RELATION_TYPE = "agent.run.computer_artifact_acquisition.v1"

_METADATA_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "invocation_id",
        "agent_provider_id",
        "agent_provider_plugin_id",
        "execution_profile",
        "binding_digest",
        "authority_scope_schema_id",
        "authority_scope_digest",
        "delegation_id",
        "delegation_scope_digest",
        "delegation_revision_at_admission",
        "move_role",
        "role_binding_digest",
        "computer_provider_id",
        "computer_provider_plugin_id",
        "resource_reference",
        "payload_persisted",
        "response_data_persisted",
    }
)
_INTENT_FIELDS = _METADATA_FIELDS | {
    "job_id",
    "run_id",
    "move_id",
    "operation_id",
    "source_binding_digest",
    "request_commitment",
    "read_approval_id",
    "acquisition_provider_id",
    "acquisition_provider_plugin_id",
    "acquisition_contract_id",
    "acquisition_contract_digest",
    "requested_max_bytes",
}
_TERMINAL_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "invocation_id",
        "job_id",
        "run_id",
        "move_id",
        "operation_id",
        "intent_event_id",
        "execution_profile",
        "binding_digest",
        "source_binding_digest",
        "request_commitment",
        "read_approval_id",
        "state",
        "content_commitment",
        "content_size_bytes",
        "payload_persisted",
        "response_data_persisted",
    }
)


def validate_acquisition_move_metadata(payload: Any) -> Mapping[str, Any]:
    value = exact_object(payload, _METADATA_FIELDS, "computer artifact Move metadata")
    schema(value, ACQUISITION_MOVE_METADATA_SCHEMA_ID)
    common_durable_identity(value)
    enum(
        "execution_profile",
        value["execution_profile"],
        {
            OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
            INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
            UNIFIED_FUNCTION_TOOLS_PROFILE,
        },
    )
    literal("move_role", value["move_role"], "computer_artifact_acquisition")
    for key in ("authority_scope_schema_id", "computer_provider_id", "computer_provider_plugin_id"):
        text(key, value[key])
    for key in ("delegation_id", "resource_reference"):
        uuid(key, value[key])
    for key in ("delegation_scope_digest", "role_binding_digest"):
        sha256(key, value[key])
    integer(
        "delegation_revision_at_admission", value["delegation_revision_at_admission"], minimum=1
    )
    durable_flags(value)
    return freeze(value)


@dataclass(frozen=True, slots=True, repr=False)
class ComputerArtifactAcquisitionMoveMetadata:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(self, "payload", validate_acquisition_move_metadata(self.payload))


@dataclass(frozen=True, slots=True, repr=False)
class ComputerArtifactAcquisitionIntent:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        value = exact_object(self.payload, _INTENT_FIELDS, "computer artifact intent")
        schema(value, ACQUISITION_INTENT_SCHEMA_ID)
        validate_acquisition_move_metadata(
            {key: value[key] for key in _METADATA_FIELDS}
            | {"schema_id": ACQUISITION_MOVE_METADATA_SCHEMA_ID}
        )
        for key in ("job_id", "run_id", "move_id", "operation_id", "read_approval_id"):
            uuid(key, value[key])
        for key in ("source_binding_digest", "request_commitment", "acquisition_contract_digest"):
            sha256(key, value[key])
        for key in ("acquisition_provider_id", "acquisition_provider_plugin_id"):
            text(key, value[key])
        literal(
            "acquisition_contract_id",
            value["acquisition_contract_id"],
            COMPUTER_ARTIFACT_ACQUISITION_CONTRACT_ID,
        )
        literal(
            "source_binding_digest", value["source_binding_digest"], value["role_binding_digest"]
        )
        literal(
            "acquisition_provider_plugin_id",
            value["acquisition_provider_plugin_id"],
            value["computer_provider_plugin_id"],
        )
        integer(
            "requested_max_bytes",
            value["requested_max_bytes"],
            minimum=1,
            maximum=COMPUTER_ARTIFACT_ACQUISITION_MAX_BYTES,
        )
        object.__setattr__(self, "payload", freeze(value))


@dataclass(frozen=True, slots=True, repr=False)
class ComputerArtifactAcquisitionTerminal:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        value = exact_object(self.payload, _TERMINAL_FIELDS, "computer artifact terminal")
        schema(value, ACQUISITION_TERMINAL_SCHEMA_ID)
        enum(
            "execution_profile",
            value["execution_profile"],
            {
                OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
                INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
                UNIFIED_FUNCTION_TOOLS_PROFILE,
            },
        )
        for key in (
            "invocation_id",
            "job_id",
            "run_id",
            "move_id",
            "operation_id",
            "intent_event_id",
            "read_approval_id",
        ):
            uuid(key, value[key])
        for key in ("binding_digest", "source_binding_digest", "request_commitment"):
            sha256(key, value[key])
        state = enum("state", value["state"], {"acquired", "unavailable"})
        if state == "acquired":
            sha256("content_commitment", value["content_commitment"])
            integer(
                "content_size_bytes",
                value["content_size_bytes"],
                minimum=0,
                maximum=COMPUTER_ARTIFACT_ACQUISITION_MAX_BYTES,
            )
        elif value["content_commitment"] is not None or value["content_size_bytes"] is not None:
            raise AgentRunSequentialContractValidationError("unavailable acquisition has content.")
        durable_flags(value)
        object.__setattr__(self, "payload", freeze(value))


def acquisition_relation_participants(
    *, move_id: str, intent_event_id: str, terminal_event_id: str
) -> tuple[RelationParticipant, ...]:
    ids = (move_id, intent_event_id, terminal_event_id)
    for value in ids:
        uuid("acquisition relation target", value)
    if len(set(ids)) != 3:
        raise AgentRunSequentialContractValidationError("acquisition relation targets are reused.")
    return (
        RelationParticipant(
            role="acquisition_move",
            target_type=RelationTargetType.MOVE,
            target_id=move_id,
            position=1,
        ),
        RelationParticipant(
            role="acquisition_intent_event",
            target_type=RelationTargetType.EVENT,
            target_id=intent_event_id,
            position=2,
        ),
        RelationParticipant(
            role="acquisition_terminal_event",
            target_type=RelationTargetType.EVENT,
            target_id=terminal_event_id,
            position=3,
        ),
    )
