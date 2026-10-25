from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, fields, replace
from enum import StrEnum
from typing import Any

from branespace.kernel.domain.agents.presets.composition_presets import (
    AgentRunCompositionPresetDefault,
    AgentRunCompositionPresetStatus,
    validate_command_origin,
    validate_preset_id,
    validate_preset_revision,
    validate_timestamp,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AGENT_RUN_FUNCTION_TOOL_EXECUTION_PROFILES,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V3,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V4,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V3,
)
from branespace.kernel.domain.computer.resources.resource_selections import (
    ComputerSelectionId,
    revalidate_computer_selection_id,
)
from branespace.kernel.domain.model_context.compaction import validate_compaction_selection
from branespace.kernel.domain.substrate.events import validate_payload
from branespace.kernel.domain.tools.agent.declarations.bindings import (
    SavedToolBinding,
    SavedToolBindingSet,
)

SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY = (
    "agent.run.composition_preset.sequential_trusted_host.v1"
)
SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EXECUTION_PROFILE = "agent.run.sequential.trusted_host.v1"
SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V2 = (
    "agent.run.composition_preset.sequential_trusted_host.v2"
)
SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EXECUTION_PROFILE_V2 = (
    AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V3
)
SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_CONTEXTUAL_EXECUTION_PROFILE_V2 = (
    AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V3
)
SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V3 = (
    "agent.run.composition_preset.sequential_trusted_host.v3"
)
SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EXECUTION_PROFILE_V3 = (
    AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE
)
SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_CONTEXTUAL_EXECUTION_PROFILE_V3 = (
    AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V4
)
SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V4 = (
    "agent.run.composition_preset.sequential_trusted_host.v4"
)
SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EXECUTION_PROFILE_V4 = (
    AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE
)
SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_CONTEXTUAL_EXECUTION_PROFILE_V4 = (
    AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE
)
SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V5 = (
    "agent.run.composition_preset.sequential_trusted_host.v5"
)
SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY = (
    "agent.run.composition_preset.sequential_function_tools_trusted_host.v1"
)
SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EXECUTION_PROFILE_V5 = (
    AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE
)
SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_CONTEXTUAL_EXECUTION_PROFILE_V5 = (
    AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE
)
SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE = (
    "kernel.agent_run.sequential_composition_presets"
)
SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE = (
    "kernel.agent_run.sequential_composition_preset.created"
)
SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_REPLACED_EVENT_TYPE = (
    "kernel.agent_run.sequential_composition_preset.replaced"
)
SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_DELETED_EVENT_TYPE = (
    "kernel.agent_run.sequential_composition_preset.deleted"
)
SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_DEFAULT_SET_EVENT_TYPE = (
    "kernel.agent_run.sequential_composition_preset.default_set"
)
SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_DEFAULT_CLEARED_EVENT_TYPE = (
    "kernel.agent_run.sequential_composition_preset.default_cleared"
)

MAX_DISPLAY_NAME_BYTES = 128
MAX_SELECTION_BYTES = 255


class SequentialAgentRunMemoryMode(StrEnum):
    DISABLED = "disabled"
    BOUND = "bound"


class SequentialAgentRunCompositionPresetValidationError(ValueError):
    """Raised when a sequential trusted-host preset violates its closed contract."""


@dataclass(frozen=True, slots=True)
class SequentialAgentRunCompositionPresetDocument:
    display_name: str
    agent_provider_id: str
    agent_provider_plugin_id: str
    model_provider_id: str
    model_provider_plugin_id: str
    model_id: str
    compaction_provider_id: str | None = field(default=None, kw_only=True)
    compaction_provider_plugin_id: str | None = field(default=None, kw_only=True)
    memory_mode: SequentialAgentRunMemoryMode
    memory_plugin_id: str | None
    memory_recall_provider_id: str | None
    memory_observe_provider_id: str | None
    memory_scope_id: str | None
    computer_resource_reference: str

    def __post_init__(self) -> None:
        validate_compaction_selection(
            self.compaction_provider_id, self.compaction_provider_plugin_id
        )
        object.__setattr__(
            self,
            "display_name",
            _bounded_text("display_name", self.display_name, MAX_DISPLAY_NAME_BYTES),
        )
        for field_name in (
            "agent_provider_id",
            "agent_provider_plugin_id",
            "model_provider_id",
            "model_provider_plugin_id",
            "model_id",
        ):
            object.__setattr__(
                self,
                field_name,
                _bounded_text(field_name, getattr(self, field_name), MAX_SELECTION_BYTES),
            )
        try:
            memory_mode = SequentialAgentRunMemoryMode(self.memory_mode)
        except (TypeError, ValueError) as exc:
            raise SequentialAgentRunCompositionPresetValidationError(
                "memory_mode is invalid."
            ) from exc
        object.__setattr__(self, "memory_mode", memory_mode)
        memory_fields = (
            "memory_plugin_id",
            "memory_recall_provider_id",
            "memory_observe_provider_id",
            "memory_scope_id",
        )
        if memory_mode is SequentialAgentRunMemoryMode.DISABLED:
            if any(getattr(self, field_name) is not None for field_name in memory_fields):
                raise SequentialAgentRunCompositionPresetValidationError(
                    "disabled Memory requires every Memory selection to be null."
                )
        else:
            for field_name in memory_fields:
                value = getattr(self, field_name)
                if value is None:
                    raise SequentialAgentRunCompositionPresetValidationError(
                        "bound Memory requires every Memory selection."
                    )
                object.__setattr__(
                    self,
                    field_name,
                    _bounded_text(field_name, value, MAX_SELECTION_BYTES),
                )
        object.__setattr__(
            self,
            "computer_resource_reference",
            _canonical_uuid(
                "computer_resource_reference",
                self.computer_resource_reference,
            ),
        )


@dataclass(frozen=True, slots=True)
class SequentialAgentRunCompositionPresetDocumentV2(SequentialAgentRunCompositionPresetDocument):
    image_generation_provider_id: str | None
    image_generation_provider_plugin_id: str | None
    image_generation_model_id: str | None
    web_search_provider_id: str | None
    web_search_provider_plugin_id: str | None
    web_search_model_id: str | None

    def __post_init__(self) -> None:
        SequentialAgentRunCompositionPresetDocument.__post_init__(self)
        _validate_optional_provider_selection(
            self,
            role="image generation",
            field_names=(
                "image_generation_provider_id",
                "image_generation_provider_plugin_id",
                "image_generation_model_id",
            ),
        )
        _validate_optional_provider_selection(
            self,
            role="web search",
            field_names=(
                "web_search_provider_id",
                "web_search_provider_plugin_id",
                "web_search_model_id",
            ),
        )


@dataclass(frozen=True, slots=True)
class SequentialAgentRunCompositionPresetDocumentV3(SequentialAgentRunCompositionPresetDocumentV2):
    """Historical tool-capable preset family; v2 remains durable historical truth."""

    def __post_init__(self) -> None:
        SequentialAgentRunCompositionPresetDocumentV2.__post_init__(self)


@dataclass(frozen=True, slots=True)
class SequentialAgentRunCompositionPresetDocumentV4(SequentialAgentRunCompositionPresetDocumentV2):
    """Current artifact-custody preset family; prior families remain durable truth."""

    def __post_init__(self) -> None:
        SequentialAgentRunCompositionPresetDocumentV2.__post_init__(self)


@dataclass(frozen=True, slots=True)
class SequentialAgentRunCompositionPresetDocumentV5:
    """Current preset family with restart-stable computer selection intent."""

    display_name: str
    agent_provider_id: str
    agent_provider_plugin_id: str
    model_provider_id: str
    model_provider_plugin_id: str
    model_id: str
    compaction_provider_id: str | None = field(default=None, kw_only=True)
    compaction_provider_plugin_id: str | None = field(default=None, kw_only=True)
    memory_mode: SequentialAgentRunMemoryMode
    memory_plugin_id: str | None
    memory_recall_provider_id: str | None
    memory_observe_provider_id: str | None
    memory_scope_id: str | None
    computer_selection_id: ComputerSelectionId
    image_generation_provider_id: str | None
    image_generation_provider_plugin_id: str | None
    image_generation_model_id: str | None
    web_search_provider_id: str | None
    web_search_provider_plugin_id: str | None
    web_search_model_id: str | None

    def __post_init__(self) -> None:
        validate_compaction_selection(
            self.compaction_provider_id, self.compaction_provider_plugin_id
        )
        object.__setattr__(
            self,
            "display_name",
            _bounded_text("display_name", self.display_name, MAX_DISPLAY_NAME_BYTES),
        )
        for field_name in (
            "agent_provider_id",
            "agent_provider_plugin_id",
            "model_provider_id",
            "model_provider_plugin_id",
            "model_id",
        ):
            object.__setattr__(
                self,
                field_name,
                _bounded_text(field_name, getattr(self, field_name), MAX_SELECTION_BYTES),
            )
        try:
            memory_mode = SequentialAgentRunMemoryMode(self.memory_mode)
        except (TypeError, ValueError) as exc:
            raise SequentialAgentRunCompositionPresetValidationError(
                "memory_mode is invalid."
            ) from exc
        object.__setattr__(self, "memory_mode", memory_mode)
        memory_fields = (
            "memory_plugin_id",
            "memory_recall_provider_id",
            "memory_observe_provider_id",
            "memory_scope_id",
        )
        if memory_mode is SequentialAgentRunMemoryMode.DISABLED:
            if any(getattr(self, field_name) is not None for field_name in memory_fields):
                raise SequentialAgentRunCompositionPresetValidationError(
                    "disabled Memory requires every Memory selection to be null."
                )
        else:
            for field_name in memory_fields:
                value = getattr(self, field_name)
                if value is None:
                    raise SequentialAgentRunCompositionPresetValidationError(
                        "bound Memory requires every Memory selection."
                    )
                object.__setattr__(
                    self,
                    field_name,
                    _bounded_text(field_name, value, MAX_SELECTION_BYTES),
                )
        try:
            selection_id = revalidate_computer_selection_id(self.computer_selection_id)
        except ValueError as exc:
            raise SequentialAgentRunCompositionPresetValidationError(
                "computer_selection_id is invalid."
            ) from exc
        object.__setattr__(self, "computer_selection_id", selection_id)
        _validate_optional_provider_selection(
            self,
            role="image generation",
            field_names=(
                "image_generation_provider_id",
                "image_generation_provider_plugin_id",
                "image_generation_model_id",
            ),
        )
        _validate_optional_provider_selection(
            self,
            role="web search",
            field_names=(
                "web_search_provider_id",
                "web_search_provider_plugin_id",
                "web_search_model_id",
            ),
        )


@dataclass(frozen=True, slots=True)
class SequentialAgentRunFunctionToolPresetDocument(SequentialAgentRunCompositionPresetDocumentV5):
    """Host-owned selection intent; bindings carry no Run, grant, or approval."""

    function_tool_bindings: SavedToolBindingSet
    execution_profile: str

    def __post_init__(self) -> None:
        SequentialAgentRunCompositionPresetDocumentV5.__post_init__(self)
        if (
            type(self.execution_profile) is not str
            or self.execution_profile not in AGENT_RUN_FUNCTION_TOOL_EXECUTION_PROFILES
        ):
            raise SequentialAgentRunCompositionPresetValidationError(
                "function tools require an exact text or contextual execution profile."
            )
        if type(self.function_tool_bindings) is not SavedToolBindingSet:
            raise SequentialAgentRunCompositionPresetValidationError(
                "function tools require one exact saved binding set."
            )


SequentialAgentRunCompositionPresetAnyDocument = (
    SequentialAgentRunCompositionPresetDocument
    | SequentialAgentRunCompositionPresetDocumentV2
    | SequentialAgentRunCompositionPresetDocumentV3
    | SequentialAgentRunCompositionPresetDocumentV4
    | SequentialAgentRunCompositionPresetDocumentV5
    | SequentialAgentRunFunctionToolPresetDocument
)


@dataclass(frozen=True, slots=True)
class SequentialAgentRunCompositionPresetRecord:
    preset_id: str
    document: SequentialAgentRunCompositionPresetAnyDocument
    revision: str
    status: AgentRunCompositionPresetStatus
    created_at: str
    updated_at: str
    deleted_at: str | None = None

    def __post_init__(self) -> None:
        try:
            object.__setattr__(self, "preset_id", validate_preset_id(self.preset_id))
            object.__setattr__(self, "revision", validate_preset_revision(self.revision))
            object.__setattr__(self, "created_at", validate_timestamp(self.created_at))
            object.__setattr__(self, "updated_at", validate_timestamp(self.updated_at))
        except ValueError as exc:
            raise SequentialAgentRunCompositionPresetValidationError(str(exc)) from exc
        if type(self.document) not in {
            SequentialAgentRunCompositionPresetDocument,
            SequentialAgentRunCompositionPresetDocumentV2,
            SequentialAgentRunCompositionPresetDocumentV3,
            SequentialAgentRunCompositionPresetDocumentV4,
            SequentialAgentRunCompositionPresetDocumentV5,
            SequentialAgentRunFunctionToolPresetDocument,
        }:
            raise SequentialAgentRunCompositionPresetValidationError(
                "document must be a supported sequential composition preset document."
            )
        try:
            status = AgentRunCompositionPresetStatus(self.status)
        except (TypeError, ValueError) as exc:
            raise SequentialAgentRunCompositionPresetValidationError("status is invalid.") from exc
        object.__setattr__(self, "status", status)
        if self.updated_at < self.created_at:
            raise SequentialAgentRunCompositionPresetValidationError(
                "updated_at must not precede created_at."
            )
        if status is AgentRunCompositionPresetStatus.ACTIVE:
            if self.deleted_at is not None:
                raise SequentialAgentRunCompositionPresetValidationError(
                    "active preset must not have deleted_at."
                )
            return
        try:
            deleted_at = validate_timestamp(self.deleted_at)
        except ValueError as exc:
            raise SequentialAgentRunCompositionPresetValidationError(str(exc)) from exc
        if deleted_at < self.created_at:
            raise SequentialAgentRunCompositionPresetValidationError(
                "deleted_at must not precede created_at."
            )
        object.__setattr__(self, "deleted_at", deleted_at)


def replay_function_tool_preset_transition(
    current: SequentialAgentRunCompositionPresetRecord | None,
    *,
    event_type: str,
    payload: Mapping[str, Any],
) -> SequentialAgentRunCompositionPresetRecord:
    """Recover exact saved intent from one closed event, without consulting runtime state."""
    try:
        if current is not None and (
            type(current.document)
            not in {
                SequentialAgentRunCompositionPresetDocumentV4,
                SequentialAgentRunCompositionPresetDocumentV5,
                SequentialAgentRunFunctionToolPresetDocument,
            }
            or current.status is not AgentRunCompositionPresetStatus.ACTIVE
            or payload["preset_id"] != current.preset_id
            or payload["revision"] == current.revision
        ):
            raise ValueError
        if event_type == SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_DELETED_EVENT_TYPE:
            if current is None:
                raise ValueError
            result = replace(
                current,
                revision=payload["revision"],
                status=AgentRunCompositionPresetStatus.DELETED,
                updated_at=payload["deleted_at"],
                deleted_at=payload["deleted_at"],
            )
            expected = sequential_preset_deleted_payload(
                result,
                previous_revision=current.revision,
                command_origin=payload["command_origin"],
            )
        else:
            expected_type = (
                SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE
                if current is None
                else SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_REPLACED_EVENT_TYPE
            )
            document_type = {
                SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V4: SequentialAgentRunCompositionPresetDocumentV4,
                SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V5: SequentialAgentRunCompositionPresetDocumentV5,
                SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY: SequentialAgentRunFunctionToolPresetDocument,
            }[payload["family"]]
            if event_type != expected_type:
                raise ValueError
            if current is not None:
                transition = (type(current.document), document_type)
                if transition[0] is not transition[1] and transition not in {
                    (
                        SequentialAgentRunCompositionPresetDocumentV4,
                        SequentialAgentRunCompositionPresetDocumentV5,
                    ),
                    (
                        SequentialAgentRunCompositionPresetDocumentV5,
                        SequentialAgentRunFunctionToolPresetDocument,
                    ),
                }:
                    raise ValueError
            document_fields = {
                field.name: payload[field.name]
                for field in fields(document_type)
                if field.name not in {"computer_selection_id", "function_tool_bindings"}
            }
            if document_type is not SequentialAgentRunCompositionPresetDocumentV4:
                document_fields["computer_selection_id"] = ComputerSelectionId(
                    payload["computer_selection_id"]
                )
            if document_type is SequentialAgentRunFunctionToolPresetDocument:
                raw = payload["function_tool_bindings"]
                if not isinstance(raw, Sequence) or isinstance(raw, str | bytes) or len(raw) > 32:
                    raise ValueError
                document_fields["function_tool_bindings"] = SavedToolBindingSet(
                    tuple(SavedToolBinding(item) for item in raw)
                )
            result = SequentialAgentRunCompositionPresetRecord(
                document=document_type(**document_fields),
                **{
                    key: payload[key]
                    for key in (
                        "preset_id",
                        "revision",
                        "status",
                        "created_at",
                        "updated_at",
                        "deleted_at",
                    )
                },
            )
            if result.created_at != (current.created_at if current else result.updated_at):
                raise ValueError
            expected = sequential_preset_snapshot_payload(
                result, command_origin=payload["command_origin"]
            )
        if payload != expected:
            raise ValueError
        return result
    except KeyError, TypeError, ValueError:
        raise SequentialAgentRunCompositionPresetValidationError(
            "function tool preset event lineage is invalid."
        ) from None


def sequential_preset_snapshot_payload(
    record: SequentialAgentRunCompositionPresetRecord,
    *,
    command_origin: str,
) -> Mapping[str, Any]:
    if record.status is not AgentRunCompositionPresetStatus.ACTIVE:
        raise SequentialAgentRunCompositionPresetValidationError(
            "snapshot event requires an active preset."
        )
    document = record.document
    if type(document) in {
        SequentialAgentRunCompositionPresetDocumentV5,
        SequentialAgentRunFunctionToolPresetDocument,
    }:
        return _event_payload(
            {
                "family": sequential_preset_family(document),
                "execution_profile": sequential_preset_execution_profile(document),
                "preset_id": record.preset_id,
                "display_name": document.display_name,
                "agent_provider_id": document.agent_provider_id,
                "agent_provider_plugin_id": document.agent_provider_plugin_id,
                "model_provider_id": document.model_provider_id,
                "model_provider_plugin_id": document.model_provider_plugin_id,
                "model_id": document.model_id,
                "compaction_provider_id": document.compaction_provider_id,
                "compaction_provider_plugin_id": document.compaction_provider_plugin_id,
                "memory_mode": document.memory_mode.value,
                "memory_plugin_id": document.memory_plugin_id,
                "memory_recall_provider_id": document.memory_recall_provider_id,
                "memory_observe_provider_id": document.memory_observe_provider_id,
                "memory_scope_id": document.memory_scope_id,
                "computer_selection_id": document.computer_selection_id.value,
                "image_generation_provider_id": document.image_generation_provider_id,
                "image_generation_provider_plugin_id": (
                    document.image_generation_provider_plugin_id
                ),
                "image_generation_model_id": document.image_generation_model_id,
                "web_search_provider_id": document.web_search_provider_id,
                "web_search_provider_plugin_id": document.web_search_provider_plugin_id,
                "web_search_model_id": document.web_search_model_id,
                "revision": record.revision,
                "status": record.status.value,
                "created_at": record.created_at,
                "updated_at": record.updated_at,
                "deleted_at": None,
                "command_origin": validate_command_origin(command_origin),
            }
            | (
                {
                    "function_tool_bindings": [
                        item.payload for item in document.function_tool_bindings.bindings
                    ],
                    "function_tool_binding_set_digest": document.function_tool_bindings.digest,
                }
                if type(document) is SequentialAgentRunFunctionToolPresetDocument
                else {}
            )
        )
    if type(document) in {
        SequentialAgentRunCompositionPresetDocumentV2,
        SequentialAgentRunCompositionPresetDocumentV3,
        SequentialAgentRunCompositionPresetDocumentV4,
    }:
        return _event_payload(
            {
                "family": sequential_preset_family(document),
                "execution_profile": sequential_preset_execution_profile(document),
                "preset_id": record.preset_id,
                "display_name": document.display_name,
                "agent_provider_id": document.agent_provider_id,
                "agent_provider_plugin_id": document.agent_provider_plugin_id,
                "model_provider_id": document.model_provider_id,
                "model_provider_plugin_id": document.model_provider_plugin_id,
                "model_id": document.model_id,
                "compaction_provider_id": document.compaction_provider_id,
                "compaction_provider_plugin_id": document.compaction_provider_plugin_id,
                "memory_mode": document.memory_mode.value,
                "memory_plugin_id": document.memory_plugin_id,
                "memory_recall_provider_id": document.memory_recall_provider_id,
                "memory_observe_provider_id": document.memory_observe_provider_id,
                "memory_scope_id": document.memory_scope_id,
                "computer_resource_reference": document.computer_resource_reference,
                "image_generation_provider_id": document.image_generation_provider_id,
                "image_generation_provider_plugin_id": (
                    document.image_generation_provider_plugin_id
                ),
                "image_generation_model_id": document.image_generation_model_id,
                "web_search_provider_id": document.web_search_provider_id,
                "web_search_provider_plugin_id": document.web_search_provider_plugin_id,
                "web_search_model_id": document.web_search_model_id,
                "revision": record.revision,
                "status": record.status.value,
                "created_at": record.created_at,
                "updated_at": record.updated_at,
                "deleted_at": None,
                "command_origin": validate_command_origin(command_origin),
            }
        )
    return _event_payload(
        {
            "family": sequential_preset_family(record.document),
            "execution_profile": SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EXECUTION_PROFILE,
            "preset_id": record.preset_id,
            "display_name": document.display_name,
            "agent_provider_id": document.agent_provider_id,
            "agent_provider_plugin_id": document.agent_provider_plugin_id,
            "model_provider_id": document.model_provider_id,
            "model_provider_plugin_id": document.model_provider_plugin_id,
            "model_id": document.model_id,
            "compaction_provider_id": document.compaction_provider_id,
            "compaction_provider_plugin_id": document.compaction_provider_plugin_id,
            "memory_mode": document.memory_mode.value,
            "memory_plugin_id": document.memory_plugin_id,
            "memory_recall_provider_id": document.memory_recall_provider_id,
            "memory_observe_provider_id": document.memory_observe_provider_id,
            "memory_scope_id": document.memory_scope_id,
            "computer_resource_reference": document.computer_resource_reference,
            "revision": record.revision,
            "status": record.status.value,
            "created_at": record.created_at,
            "updated_at": record.updated_at,
            "deleted_at": None,
            "command_origin": validate_command_origin(command_origin),
        }
    )


def sequential_preset_deleted_payload(
    record: SequentialAgentRunCompositionPresetRecord,
    *,
    previous_revision: str,
    command_origin: str,
) -> Mapping[str, Any]:
    if record.status is not AgentRunCompositionPresetStatus.DELETED:
        raise SequentialAgentRunCompositionPresetValidationError(
            "deleted event requires a deleted preset."
        )
    return _event_payload(
        {
            "family": sequential_preset_family(record.document),
            "preset_id": record.preset_id,
            "previous_revision": validate_preset_revision(previous_revision),
            "revision": record.revision,
            "deleted_at": record.deleted_at,
            "command_origin": validate_command_origin(command_origin),
        }
    )


def sequential_preset_default_set_payload(
    default: AgentRunCompositionPresetDefault,
    *,
    command_origin: str,
    family: str = SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY,
) -> Mapping[str, Any]:
    return _event_payload(
        {
            "family": validate_sequential_preset_family(family),
            "preset_id": default.preset_id,
            "preset_revision": default.preset_revision,
            "set_at": default.set_at,
            "command_origin": validate_command_origin(command_origin),
        }
    )


def sequential_preset_default_cleared_payload(
    default: AgentRunCompositionPresetDefault,
    *,
    cleared_at: str,
    command_origin: str,
    family: str = SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY,
) -> Mapping[str, Any]:
    return _event_payload(
        {
            "family": validate_sequential_preset_family(family),
            "preset_id": default.preset_id,
            "preset_revision": default.preset_revision,
            "cleared_at": validate_timestamp(cleared_at),
            "command_origin": validate_command_origin(command_origin),
        }
    )


def sequential_preset_family(
    document: SequentialAgentRunCompositionPresetAnyDocument,
) -> str:
    if type(document) is SequentialAgentRunCompositionPresetDocument:
        return SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY
    if type(document) is SequentialAgentRunCompositionPresetDocumentV2:
        return SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V2
    if type(document) is SequentialAgentRunCompositionPresetDocumentV3:
        return SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V3
    if type(document) is SequentialAgentRunCompositionPresetDocumentV4:
        return SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V4
    if type(document) is SequentialAgentRunCompositionPresetDocumentV5:
        return SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V5
    if type(document) is SequentialAgentRunFunctionToolPresetDocument:
        return SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY
    raise SequentialAgentRunCompositionPresetValidationError(
        "sequential composition preset document family is invalid."
    )


def validate_sequential_preset_family(value: Any) -> str:
    if value not in {
        SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY,
        SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V2,
        SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V3,
        SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V4,
        SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V5,
        SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY,
    }:
        raise SequentialAgentRunCompositionPresetValidationError(
            "sequential composition preset family is invalid."
        )
    return value


def sequential_preset_execution_profile(
    document: SequentialAgentRunCompositionPresetAnyDocument,
) -> str:
    if type(document) is SequentialAgentRunCompositionPresetDocument:
        return SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EXECUTION_PROFILE
    if type(document) is SequentialAgentRunCompositionPresetDocumentV2:
        return SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EXECUTION_PROFILE_V2
    if type(document) is SequentialAgentRunCompositionPresetDocumentV3:
        return SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EXECUTION_PROFILE_V3
    if type(document) is SequentialAgentRunCompositionPresetDocumentV4:
        return SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EXECUTION_PROFILE_V4
    if type(document) is SequentialAgentRunCompositionPresetDocumentV5:
        return SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EXECUTION_PROFILE_V5
    if type(document) is SequentialAgentRunFunctionToolPresetDocument:
        return document.execution_profile
    raise SequentialAgentRunCompositionPresetValidationError(
        "sequential composition preset document family is invalid."
    )


def _event_payload(value: dict[str, Any]) -> Mapping[str, Any]:
    try:
        validate_payload(value)
    except Exception as exc:
        raise SequentialAgentRunCompositionPresetValidationError(
            "sequential composition preset event payload is invalid."
        ) from exc
    return value


def _bounded_text(field_name: str, value: Any, maximum_bytes: int) -> str:
    if (
        not isinstance(value, str)
        or not value
        or value != value.strip()
        or any(ord(character) < 0x20 or ord(character) == 0x7F for character in value)
        or len(value.encode("utf-8")) > maximum_bytes
    ):
        raise SequentialAgentRunCompositionPresetValidationError(
            f"{field_name} must be bounded, unpadded text without control characters."
        )
    return value


def _validate_optional_provider_selection(
    document: SequentialAgentRunCompositionPresetDocumentV2
    | SequentialAgentRunCompositionPresetDocumentV3
    | SequentialAgentRunCompositionPresetDocumentV4
    | SequentialAgentRunCompositionPresetDocumentV5,
    *,
    role: str,
    field_names: tuple[str, str, str],
) -> None:
    values = tuple(getattr(document, field_name) for field_name in field_names)
    if all(value is None for value in values):
        return
    if any(value is None for value in values):
        raise SequentialAgentRunCompositionPresetValidationError(
            f"{role} provider selection must be entirely null or entirely selected."
        )
    for field_name, value in zip(field_names, values, strict=True):
        object.__setattr__(
            document,
            field_name,
            _bounded_text(field_name, value, MAX_SELECTION_BYTES),
        )


def _canonical_uuid(field_name: str, value: Any) -> str:
    if not isinstance(value, str):
        raise SequentialAgentRunCompositionPresetValidationError(
            f"{field_name} must be a canonical UUID."
        )
    try:
        parsed = uuid.UUID(value)
    except (ValueError, AttributeError) as exc:
        raise SequentialAgentRunCompositionPresetValidationError(
            f"{field_name} must be a canonical UUID."
        ) from exc
    if str(parsed) != value:
        raise SequentialAgentRunCompositionPresetValidationError(
            f"{field_name} must be a canonical UUID."
        )
    return value
