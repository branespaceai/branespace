from __future__ import annotations

import re
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any

from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
from branespace.kernel.domain.model_context.compaction import validate_compaction_selection
from branespace.kernel.domain.substrate.events import Event, validate_payload

AGENT_RUN_COMPOSITION_PRESET_FAMILY = "agent.run.composition_preset.model_only.v1"
AGENT_RUN_COMPOSITION_PRESET_EXECUTION_PROFILE = "agent.run.single_move.model_only.v1"
AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE = "kernel.agent_run.composition_presets"
AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE = "kernel.agent_run.composition_preset.created"
AGENT_RUN_COMPOSITION_PRESET_REPLACED_EVENT_TYPE = "kernel.agent_run.composition_preset.replaced"
AGENT_RUN_COMPOSITION_PRESET_DELETED_EVENT_TYPE = "kernel.agent_run.composition_preset.deleted"
AGENT_RUN_COMPOSITION_PRESET_DEFAULT_SET_EVENT_TYPE = (
    "kernel.agent_run.composition_preset.default_set"
)
AGENT_RUN_COMPOSITION_PRESET_DEFAULT_CLEARED_EVENT_TYPE = (
    "kernel.agent_run.composition_preset.default_cleared"
)

PRESET_ID_PATTERN = re.compile(r"^preset_[0-9a-f]{32}$")
PRESET_REVISION_PATTERN = re.compile(r"^rev_[0-9a-f]{32}$")
TIMESTAMP_PATTERN = re.compile(
    r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z$"
)
MAX_DISPLAY_NAME_BYTES = 128
MAX_SELECTION_BYTES = 255
ALLOWED_COMMAND_ORIGINS = frozenset({LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN})


class AgentRunCompositionPresetStatus(StrEnum):
    ACTIVE = "active"
    DELETED = "deleted"


class AgentRunCompositionPresetValidationError(ValueError):
    """Raised when a model-only composition preset violates its closed contract."""


@dataclass(frozen=True, slots=True)
class AgentRunCompositionPresetDocument:
    display_name: str
    agent_provider_id: str
    agent_provider_plugin_id: str
    model_provider_id: str
    model_provider_plugin_id: str
    model_id: str
    compaction_provider_id: str | None = field(default=None, kw_only=True)
    compaction_provider_plugin_id: str | None = field(default=None, kw_only=True)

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


@dataclass(frozen=True, slots=True)
class AgentRunCompositionPresetRecord:
    preset_id: str
    document: AgentRunCompositionPresetDocument
    revision: str
    status: AgentRunCompositionPresetStatus
    created_at: str
    updated_at: str
    deleted_at: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "preset_id", validate_preset_id(self.preset_id))
        if not isinstance(self.document, AgentRunCompositionPresetDocument):
            raise AgentRunCompositionPresetValidationError(
                "document must be an AgentRunCompositionPresetDocument."
            )
        object.__setattr__(self, "revision", validate_preset_revision(self.revision))
        try:
            status = AgentRunCompositionPresetStatus(self.status)
        except (TypeError, ValueError) as exc:
            raise AgentRunCompositionPresetValidationError("status is invalid.") from exc
        object.__setattr__(self, "status", status)
        object.__setattr__(self, "created_at", validate_timestamp(self.created_at))
        object.__setattr__(self, "updated_at", validate_timestamp(self.updated_at))
        if self.updated_at < self.created_at:
            raise AgentRunCompositionPresetValidationError(
                "updated_at must not precede created_at."
            )
        if status is AgentRunCompositionPresetStatus.ACTIVE:
            if self.deleted_at is not None:
                raise AgentRunCompositionPresetValidationError(
                    "active preset must not have deleted_at."
                )
        else:
            deleted_at = validate_timestamp(self.deleted_at)
            if deleted_at < self.created_at:
                raise AgentRunCompositionPresetValidationError(
                    "deleted_at must not precede created_at."
                )
            object.__setattr__(self, "deleted_at", deleted_at)


@dataclass(frozen=True, slots=True)
class AgentRunCompositionPresetDefault:
    preset_id: str
    preset_revision: str
    set_at: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "preset_id", validate_preset_id(self.preset_id))
        object.__setattr__(
            self,
            "preset_revision",
            validate_preset_revision(self.preset_revision),
        )
        object.__setattr__(self, "set_at", validate_timestamp(self.set_at))


def new_preset_id() -> str:
    return "preset_" + uuid.uuid4().hex


def new_preset_revision() -> str:
    return "rev_" + uuid.uuid4().hex


def validate_preset_id(value: Any) -> str:
    if not isinstance(value, str) or PRESET_ID_PATTERN.fullmatch(value) is None:
        raise AgentRunCompositionPresetValidationError(
            "preset_id must use preset_ plus 32 lowercase hex chars."
        )
    return value


def validate_preset_revision(value: Any) -> str:
    if not isinstance(value, str) or PRESET_REVISION_PATTERN.fullmatch(value) is None:
        raise AgentRunCompositionPresetValidationError(
            "revision must use rev_ plus 32 lowercase hex chars."
        )
    return value


def validate_timestamp(value: Any) -> str:
    if not isinstance(value, str) or TIMESTAMP_PATTERN.fullmatch(value) is None:
        raise AgentRunCompositionPresetValidationError(
            "timestamp must be canonical UTC milliseconds."
        )
    try:
        datetime.strptime(value, "%Y-%m-%dT%H:%M:%S.%fZ")
    except ValueError as exc:
        raise AgentRunCompositionPresetValidationError(
            "timestamp must be canonical UTC milliseconds."
        ) from exc
    return value


def validate_command_origin(value: Any) -> str:
    if not isinstance(value, str) or value not in ALLOWED_COMMAND_ORIGINS:
        raise AgentRunCompositionPresetValidationError("command_origin is not supported.")
    return value


def preset_snapshot_payload(
    record: AgentRunCompositionPresetRecord,
    *,
    command_origin: str,
) -> Mapping[str, Any]:
    if record.status is not AgentRunCompositionPresetStatus.ACTIVE:
        raise AgentRunCompositionPresetValidationError("snapshot event requires an active preset.")
    document = record.document
    return _event_payload(
        {
            "family": AGENT_RUN_COMPOSITION_PRESET_FAMILY,
            "execution_profile": AGENT_RUN_COMPOSITION_PRESET_EXECUTION_PROFILE,
            "preset_id": record.preset_id,
            "display_name": document.display_name,
            "agent_provider_id": document.agent_provider_id,
            "agent_provider_plugin_id": document.agent_provider_plugin_id,
            "model_provider_id": document.model_provider_id,
            "model_provider_plugin_id": document.model_provider_plugin_id,
            "model_id": document.model_id,
            "compaction_provider_id": document.compaction_provider_id,
            "compaction_provider_plugin_id": document.compaction_provider_plugin_id,
            "revision": record.revision,
            "status": record.status.value,
            "created_at": record.created_at,
            "updated_at": record.updated_at,
            "deleted_at": None,
            "command_origin": validate_command_origin(command_origin),
        }
    )


def preset_deleted_payload(
    record: AgentRunCompositionPresetRecord,
    *,
    previous_revision: str,
    command_origin: str,
) -> Mapping[str, Any]:
    if record.status is not AgentRunCompositionPresetStatus.DELETED:
        raise AgentRunCompositionPresetValidationError("deleted event requires a deleted preset.")
    return _event_payload(
        {
            "family": AGENT_RUN_COMPOSITION_PRESET_FAMILY,
            "preset_id": record.preset_id,
            "previous_revision": validate_preset_revision(previous_revision),
            "revision": record.revision,
            "deleted_at": record.deleted_at,
            "command_origin": validate_command_origin(command_origin),
        }
    )


def preset_default_set_payload(
    default: AgentRunCompositionPresetDefault,
    *,
    command_origin: str,
) -> Mapping[str, Any]:
    return _event_payload(
        {
            "family": AGENT_RUN_COMPOSITION_PRESET_FAMILY,
            "preset_id": default.preset_id,
            "preset_revision": default.preset_revision,
            "set_at": default.set_at,
            "command_origin": validate_command_origin(command_origin),
        }
    )


def preset_default_cleared_payload(
    default: AgentRunCompositionPresetDefault,
    *,
    cleared_at: str,
    command_origin: str,
) -> Mapping[str, Any]:
    return _event_payload(
        {
            "family": AGENT_RUN_COMPOSITION_PRESET_FAMILY,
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
        raise AgentRunCompositionPresetValidationError(
            "composition preset event payload is invalid."
        ) from exc
    return value


def _bounded_text(field_name: str, value: Any, maximum_bytes: int) -> str:
    if (
        not isinstance(value, str)
        or not value
        or value != value.strip()
        or any(ord(character) < 0x20 or ord(character) == 0x7F for character in value)
    ):
        raise AgentRunCompositionPresetValidationError(
            f"{field_name} must not be empty, padded, or contain control characters."
        )
    try:
        encoded = value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise AgentRunCompositionPresetValidationError(
            f"{field_name} must contain valid Unicode scalar values."
        ) from exc
    if len(encoded) > maximum_bytes:
        raise AgentRunCompositionPresetValidationError(
            f"{field_name} exceeds {maximum_bytes} UTF-8 bytes."
        )
    return value


def require_current_preset(
    record: AgentRunCompositionPresetRecord | None, event: Event | None
) -> AgentRunCompositionPresetRecord:
    """Require the current projection to agree with its canonical mutation fact."""
    if record is None or event is None or event.source != AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE:
        raise AgentRunCompositionPresetValidationError("Canonical preset is unavailable.")
    origin = validate_command_origin(event.payload.get("command_origin"))
    if event.event_type in {
        AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE,
        AGENT_RUN_COMPOSITION_PRESET_REPLACED_EVENT_TYPE,
    }:
        expected = preset_snapshot_payload(record, command_origin=origin)
    elif event.event_type == AGENT_RUN_COMPOSITION_PRESET_DELETED_EVENT_TYPE:
        previous = validate_preset_revision(event.payload.get("previous_revision"))
        if previous == record.revision:
            raise AgentRunCompositionPresetValidationError("Deleted preset revision is invalid.")
        expected = preset_deleted_payload(record, previous_revision=previous, command_origin=origin)
    else:
        raise AgentRunCompositionPresetValidationError("Canonical preset event is unavailable.")
    if dict(event.payload) != dict(expected):
        raise AgentRunCompositionPresetValidationError("Preset projection differs from its fact.")
    return record
