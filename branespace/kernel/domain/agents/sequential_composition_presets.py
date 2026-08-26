from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from branespace.kernel.domain.agents.composition_presets import (
    AgentRunCompositionPresetDefault,
    AgentRunCompositionPresetStatus,
    validate_command_origin,
    validate_preset_id,
    validate_preset_revision,
    validate_timestamp,
)
from branespace.kernel.domain.substrate.events import validate_payload

SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY = (
    "agent.run.composition_preset.sequential_trusted_host.v1"
)
SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EXECUTION_PROFILE = "agent.run.sequential.trusted_host.v1"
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
    memory_mode: SequentialAgentRunMemoryMode
    memory_plugin_id: str | None
    memory_recall_provider_id: str | None
    memory_observe_provider_id: str | None
    memory_scope_id: str | None
    computer_resource_reference: str

    def __post_init__(self) -> None:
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
class SequentialAgentRunCompositionPresetRecord:
    preset_id: str
    document: SequentialAgentRunCompositionPresetDocument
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
        if not isinstance(self.document, SequentialAgentRunCompositionPresetDocument):
            raise SequentialAgentRunCompositionPresetValidationError(
                "document must be a SequentialAgentRunCompositionPresetDocument."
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
    return _event_payload(
        {
            "family": SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY,
            "execution_profile": SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EXECUTION_PROFILE,
            "preset_id": record.preset_id,
            "display_name": document.display_name,
            "agent_provider_id": document.agent_provider_id,
            "agent_provider_plugin_id": document.agent_provider_plugin_id,
            "model_provider_id": document.model_provider_id,
            "model_provider_plugin_id": document.model_provider_plugin_id,
            "model_id": document.model_id,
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
            "family": SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY,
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
) -> Mapping[str, Any]:
    return _event_payload(
        {
            "family": SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY,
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
) -> Mapping[str, Any]:
    return _event_payload(
        {
            "family": SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY,
            "preset_id": default.preset_id,
            "preset_revision": default.preset_revision,
            "cleared_at": validate_timestamp(cleared_at),
            "command_origin": validate_command_origin(command_origin),
        }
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
